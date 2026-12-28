from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path

from src.header import (
    AGENTS_MD_NAME,
    DEFAULT_MAX_CMD_TOKENS,
    SCOPE_SYSTEM,
    SCOPE_USER,
    SPEC_FILE_NAME,
    VALID_SCOPES,
)
from src.core import VAR_NAME_RE, _render_rule_vars, builtin_vars, prog_name
from src.packages import _is_external_bundle_source, _is_local_path_spec, _is_url_spec
from src.rules_engine import (
    _parse_directive_tokens,
    _parse_rule_directive_tokens,
    _qualify_nested_target,
    _resolve_bundle_context,
    conjoin_if_conditions,
    eval_if_condition,
    negate_if_condition,
    parse_bundle_ast,
)
from src.includes import _expand_include
from src.trust import (
    _ensure_root_spec_trusted,
    _extract_directive_shell_template,
    _extract_subshell_command,
    _run_spec_command,
    _split_cmd_directive_raw,
    _split_directive_options_raw,
)


class CmdOptions:
    """Per-directive options for cmd[(...)] <shell command>."""

    def __init__(
        self,
        max_tokens: int = DEFAULT_MAX_CMD_TOKENS,
        max_lines: int = 0,
        nonempty: bool = False,
        scope: str = SCOPE_USER,
    ) -> None:
        self.max_tokens = max_tokens
        self.max_lines = max_lines
        self.nonempty = nonempty
        self.scope = scope

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CmdOptions):
            return NotImplemented
        return (
            self.max_tokens == other.max_tokens
            and self.max_lines == other.max_lines
            and self.nonempty == other.nonempty
            and self.scope == other.scope
        )

    def __repr__(self) -> str:
        return (
            f"CmdOptions(max_tokens={self.max_tokens}, "
            f"max_lines={self.max_lines}, nonempty={self.nonempty}, scope={self.scope!r})"
        )


def _fail_cmd_directive(prog: str, msg: str) -> None:
    sys.stderr.write(f"{prog}: {msg}\n")
    raise SystemExit(2)


def _is_cmd_directive_line(line: str) -> bool:
    return _split_cmd_directive_raw(line)[0]


def _is_file_directive_line(line: str) -> bool:
    return _split_directive_options_raw(line, "file", "missing file target after ')'")[0]


def _is_prompt_directive_line(line: str) -> bool:
    return _split_directive_options_raw(line, "prompt", "missing prompt text after ')'")[0]


def _tokenize_directive_options(
    opts_raw: str,
    directive: str,
    line: str,
    bundle_label: str,
    prog: str,
    expected_hint: str,
) -> list[str]:
    stripped_opts = opts_raw.strip()
    if not stripped_opts:
        _fail_cmd_directive(
            prog,
            f"malformed {directive}(...) directive in {bundle_label}: {line!r} "
            f"(empty options; expected {expected_hint})",
        )
    tokens: list[str] = []
    for comma_part in stripped_opts.split(","):
        seg = comma_part.strip()
        if not seg:
            _fail_cmd_directive(
                prog,
                f"malformed {directive}(...) directive in {bundle_label}: {line!r} (empty option around ',')",
            )
        tokens.extend(seg.split())
    return tokens


def _parse_scope_only_options(
    opts_raw: str,
    directive: str,
    line: str,
    bundle_label: str,
    prog: str,
) -> str:
    tokens = _tokenize_directive_options(
        opts_raw,
        directive,
        line,
        bundle_label,
        prog,
        "'system', 'user', or 'scope=system|user'",
    )
    scope: str | None = None
    for tok in tokens:
        if tok in VALID_SCOPES:
            if scope is not None:
                _fail_cmd_directive(
                    prog,
                    f"duplicate scope option {tok!r} in {directive}(...) directive in {bundle_label}: {line!r}",
                )
            scope = tok
            continue
        if "=" not in tok:
            _fail_cmd_directive(
                prog,
                f"invalid {directive}(...) scope option {tok!r} in {bundle_label}: {line!r} "
                "(expected 'system', 'user', or 'scope=system|user')",
            )
        k, v = tok.split("=", 1)
        if not k:
            _fail_cmd_directive(
                prog,
                f"malformed {directive}(...) option {tok!r} in {bundle_label}: {line!r} (expected key=value)",
            )
        if k == "scope":
            if v not in VALID_SCOPES:
                _fail_cmd_directive(
                    prog,
                    f"invalid scope value {v!r} in {bundle_label}: {line!r} (expected 'system' or 'user')",
                )
            if scope is not None:
                _fail_cmd_directive(
                    prog,
                    f"duplicate scope option {tok!r} in {directive}(...) directive in {bundle_label}: {line!r}",
                )
            scope = v
        else:
            _fail_cmd_directive(
                prog,
                f"unknown {directive}(...) option {k!r} in {bundle_label}: {line!r} (supported: scope)",
            )
    assert scope is not None
    return scope


def _parse_cmd_options(opts_raw: str, line: str, bundle_label: str, prog: str) -> CmdOptions:
    tokens = _tokenize_directive_options(
        opts_raw, "cmd", line, bundle_label, prog, "key=value or 'system'|'user'"
    )
    max_tokens = DEFAULT_MAX_CMD_TOKENS
    max_lines = 0
    nonempty = False
    scope: str | None = None
    for tok in tokens:
        if tok in VALID_SCOPES:
            if scope is not None:
                _fail_cmd_directive(
                    prog,
                    f"duplicate scope option {tok!r} in cmd(...) directive in {bundle_label}: {line!r}",
                )
            scope = tok
            continue
        if "=" not in tok:
            _fail_cmd_directive(
                prog,
                f"malformed cmd(...) option {tok!r} in {bundle_label}: {line!r} "
                "(expected key=value or 'system'|'user')",
            )
        k, v = tok.split("=", 1)
        if not k:
            _fail_cmd_directive(
                prog,
                f"malformed cmd(...) option {tok!r} in {bundle_label}: {line!r} (expected key=value)",
            )
        if k == "scope":
            if v not in VALID_SCOPES:
                _fail_cmd_directive(
                    prog,
                    f"invalid scope value {v!r} in {bundle_label}: {line!r} (expected 'system' or 'user')",
                )
            if scope is not None:
                _fail_cmd_directive(
                    prog,
                    f"duplicate scope option {tok!r} in cmd(...) directive in {bundle_label}: {line!r}",
                )
            scope = v
        elif k in ("max_tokens", "max_lines"):
            if not re.fullmatch(r"[0-9]+", v):
                _fail_cmd_directive(
                    prog,
                    f"invalid {k} value {v!r} in {bundle_label}: {line!r} (expected non-negative integer)",
                )
            ival = int(v)
            if k == "max_tokens":
                max_tokens = ival
            else:
                max_lines = ival
        elif k == "nonempty":
            if v not in ("0", "1"):
                _fail_cmd_directive(
                    prog,
                    f"invalid nonempty value {v!r} in {bundle_label}: {line!r} (expected 0 or 1)",
                )
            nonempty = v == "1"
        else:
            _fail_cmd_directive(
                prog,
                f"unknown cmd(...) option {k!r} in {bundle_label}: {line!r} "
                f"(supported: scope, max_tokens, max_lines, nonempty)",
            )
    return CmdOptions(
        max_tokens=max_tokens,
        max_lines=max_lines,
        nonempty=nonempty,
        scope=scope if scope is not None else SCOPE_USER,
    )


def _parse_cmd_directive(
    raw_line: str,
    bvars: dict[str, str] | None,
    bundle_label: str,
    prog: str,
) -> tuple[str, CmdOptions] | None:
    rendered_line = _render_rule_vars(raw_line, bvars).strip() if bvars is not None else raw_line.strip()
    is_cmd, opts_raw, cmd_str, err = _split_cmd_directive_raw(raw_line)
    if not is_cmd:
        if bvars is None:
            return None
        is_cmd, opts_raw, cmd_str, err = _split_cmd_directive_raw(rendered_line)
        if not is_cmd:
            return None
    if err is not None:
        _fail_cmd_directive(prog, f"malformed cmd(...) directive in {bundle_label}: {rendered_line!r} ({err})")
    assert cmd_str is not None
    final_cmd = _render_rule_vars(cmd_str, bvars).strip() if bvars is not None else cmd_str.strip()
    if opts_raw is None:
        return final_cmd, CmdOptions()
    if not final_cmd:
        _fail_cmd_directive(
            prog,
            f"malformed cmd(...) directive in {bundle_label}: {rendered_line!r} (missing shell command after ')')",
        )
    final_opts = _render_rule_vars(opts_raw, bvars) if bvars is not None else opts_raw
    return final_cmd, _parse_cmd_options(final_opts, rendered_line, bundle_label, prog)


def _parse_file_directive(
    raw_line: str,
    bvars: dict[str, str] | None,
    bundle_label: str,
    prog: str,
) -> tuple[str, str | None] | None:
    rendered_line = _render_rule_vars(raw_line, bvars).strip() if bvars is not None else raw_line.strip()
    miss_err = "missing file target after ')'"
    is_file, opts_raw, arg_raw, err = _split_directive_options_raw(raw_line, "file", miss_err)
    if not is_file:
        if bvars is None:
            return None
        is_file, opts_raw, arg_raw, err = _split_directive_options_raw(rendered_line, "file", miss_err)
        if not is_file:
            return None
    if err is not None:
        _fail_cmd_directive(prog, f"malformed file(...) directive in {bundle_label}: {rendered_line!r} ({err})")
    assert arg_raw is not None
    final_inc = _render_rule_vars(arg_raw, bvars).strip() if bvars is not None else arg_raw.strip()
    if opts_raw is None:
        return final_inc, None
    if not arg_raw.strip():
        _fail_cmd_directive(prog, f"malformed file(...) directive in {bundle_label}: {rendered_line!r} ({miss_err})")
    final_opts = _render_rule_vars(opts_raw, bvars) if bvars is not None else opts_raw
    explicit_scope = _parse_scope_only_options(final_opts, "file", rendered_line, bundle_label, prog)
    if explicit_scope == SCOPE_SYSTEM and (
        _extract_subshell_command(arg_raw) is not None
        or _extract_subshell_command(final_inc) is not None
    ):
        _fail_cmd_directive(
            prog,
            f"cannot use 'system' scope on dynamic 'file $(...)' directive in {bundle_label}: {rendered_line!r}",
        )
    return final_inc, explicit_scope


def _parse_prompt_directive(
    raw_line: str,
    bvars: dict[str, str] | None,
    bundle_label: str,
    prog: str,
) -> tuple[str, str] | None:
    rendered_line = _render_rule_vars(raw_line, bvars).strip() if bvars is not None else raw_line.strip()
    miss_err = "missing prompt text after ')'"
    is_prompt, opts_raw, arg_raw, err = _split_directive_options_raw(raw_line, "prompt", miss_err)
    if not is_prompt:
        if bvars is None:
            return None
        is_prompt, opts_raw, arg_raw, err = _split_directive_options_raw(rendered_line, "prompt", miss_err)
        if not is_prompt:
            return None
    if err is not None:
        _fail_cmd_directive(prog, f"malformed prompt(...) directive in {bundle_label}: {rendered_line!r} ({err})")
    assert arg_raw is not None
    final_prompt = _render_rule_vars(arg_raw, bvars).strip() if bvars is not None else arg_raw.strip()
    if opts_raw is None:
        return final_prompt, SCOPE_USER
    if not arg_raw.strip():
        _fail_cmd_directive(prog, f"malformed prompt(...) directive in {bundle_label}: {rendered_line!r} ({miss_err})")
    final_opts = _render_rule_vars(opts_raw, bvars) if bvars is not None else opts_raw
    scope = _parse_scope_only_options(final_opts, "prompt", rendered_line, bundle_label, prog)
    return final_prompt, scope


def _is_root_whole_agents_md(clean_item: str, cur_wdir: Path) -> bool:
    if any(c in clean_item for c in "*?["):
        return False
    p = Path(clean_item).expanduser()
    if p.name != AGENTS_MD_NAME:
        return False
    cand_norm = os.path.normpath(str(p if p.is_absolute() else (cur_wdir / p)))
    root_agents_norm = os.path.normpath(str(cur_wdir / AGENTS_MD_NAME))
    return cand_norm == root_agents_norm


def _normalize_header_name(raw_key: str) -> str:
    segments = []
    for dot_part in raw_key.strip().split("."):
        parts = [part.capitalize() for part in re.split(r"[-_]+", dot_part) if part]
        if parts:
            segments.append("-".join(parts))
    return ".".join(segments)


_RESERVED_TRANSPORT_HEADERS = frozenset(
    {
        "Bundle-Protocol",
        "Bundle-Boundary",
        "Bundle-Name",
        "Bundle-Command",
    }
)


_HEADER_KEY_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")


def _sanitize_header_value(val: str) -> str:
    return re.sub(r"[\r\n\0]+", " ", val).strip()


def _parse_header_directive(raw_line: str, bundle_label: str, prog: str) -> tuple[str, str]:
    rest = raw_line[len("header") :].strip()
    if not rest:
        raise SystemExit(
            f"{prog}: invalid header directive in {bundle_label}: {raw_line!r} "
            f"(expected 'header <Key>[:] <Value>')"
        )
    parts = rest.split(None, 1)
    raw_key = parts[0]
    if raw_key.endswith(":"):
        raw_key = raw_key[:-1]
    val = _sanitize_header_value(parts[1]) if len(parts) > 1 else ""
    if not raw_key or not _HEADER_KEY_RE.fullmatch(raw_key) or not val:
        raise SystemExit(
            f"{prog}: invalid header directive in {bundle_label}: {raw_line!r} "
            f"(expected 'header <Key>[:] <Value>')"
        )
    return _normalize_header_name(raw_key), val


def _parse_export_keys(raw_args: str, source_label: str, prog: str) -> list[str]:
    tokens = [tok for tok in re.split(r"[\s,]+", raw_args.strip()) if tok]
    keys: list[str] = []
    for tok in tokens:
        if tok.startswith("."):
            raise SystemExit(
                f"{prog}: invalid export {tok!r} in {source_label} "
                f"(leading-dot builtin variables are read-only)"
            )
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", tok):
            raise SystemExit(f"{prog}: invalid variable name {tok!r} in {source_label}")
        hdr_norm = _normalize_header_name(tok)
        if hdr_norm.startswith("Bundle-"):
            raise SystemExit(
                f"{prog}: cannot export reserved 'Bundle-*' system header {tok!r} in {source_label}; "
                f"use 'header' in root {SPEC_FILE_NAME}"
            )
        norm = tok.lower().replace("-", "_")
        if norm and norm not in keys:
            keys.append(norm)
    return keys


def _eval_dynamic_expr(
    expr: str,
    work_dir: Path | None = None,
    subshell_cache: dict[tuple[str, str], str] | None = None,
    scope_key: str = "",
    *,
    show_progress: bool = True,
    tty_path: str | Path = "/dev/tty",
) -> str:
    s = expr.strip()
    cmd = _extract_subshell_command(s)
    if cmd is not None:
        if not cmd:
            return ""
        cache_key = (scope_key, cmd)
        if subshell_cache is not None and cache_key in subshell_cache:
            return subshell_cache[cache_key]
        cwd = (work_dir if work_dir is not None else Path.cwd()).resolve()
        rc, out, _ = _run_spec_command(
            cmd,
            cwd,
            show_progress=show_progress,
            tty_path=tty_path,
        )
        val = out.strip() if rc == 0 else ""
        if subshell_cache is not None:
            subshell_cache[cache_key] = val
        return val
    return s


def _split_file_items(raw_expr: str, is_dynamic: bool) -> list[str]:
    if not raw_expr.strip():
        return []
    if is_dynamic and "\n" in raw_expr:
        return [ln.strip() for ln in raw_expr.splitlines() if ln.strip()]
    try:
        return [tok.strip() for tok in shlex.split(raw_expr) if tok.strip()]
    except ValueError:
        return [tok.strip() for tok in raw_expr.split() if tok.strip()]


def _static_inspect_root_trust_ast(
    nodes: list[tuple[str, object]],
    bvars: dict[str, str],
    spec_file: Path,
    trust_state: dict[str, object],
    in_child_bundle: bool,
    is_external: bool,
    bundle_label: str,
    prog: str,
    inherited_vars: set[str] | None = None,
) -> None:
    if bool(trust_state.get("trusted")):
        return
    sim_vars = dict(bvars)
    frozen_inherited = inherited_vars if inherited_vars is not None else set()
    if is_external:
        origin_suffix = f" in external bundle {bundle_label!r}"
    elif in_child_bundle:
        origin_suffix = f" in local bundle {bundle_label!r}"
    else:
        origin_suffix = ""

    def walk(stmts: list[tuple[str, object]]) -> None:
        for n_kind, payload in stmts:
            if bool(trust_state.get("trusted")):
                return
            if n_kind == "if_chain":
                for b_cond, _b_trace, b_body in payload:  # type: ignore[misc]
                    if b_cond is None or eval_if_condition(b_cond, sim_vars, prog):
                        walk(b_body)
                        break
                continue
            raw_line = str(payload)
            for kw, miss_err, parser_fn in (
                ("cmd", "missing shell command after ')'", _parse_cmd_directive),
                ("file", "missing file target after ')'", _parse_file_directive),
                ("prompt", "missing prompt text after ')'", _parse_prompt_directive),
            ):
                is_kw, kw_opts, _kw_arg, kw_err = _split_directive_options_raw(raw_line, kw, miss_err)
                if is_kw:
                    if kw_err is not None or (kw_opts is not None and "{{" not in kw_opts):
                        parser_fn(raw_line, None, bundle_label, prog)  # type: ignore[operator]
                    break
            line = _render_rule_vars(raw_line, sim_vars).strip()
            shell_info = _extract_directive_shell_template(line)
            if shell_info is not None:
                d_kind, _inner, _tmpl, reason = shell_info
                if d_kind != "header" or (not in_child_bundle and not is_external):
                    _ensure_root_spec_trusted(spec_file, trust_state, f"{reason}{origin_suffix}", prog)
            elif line.startswith("let "):
                assign = line[4:].strip()
                if "=" in assign:
                    k, v_expr = assign.split("=", 1)
                    k_clean = k.strip()
                    s = v_expr.strip()
                    if _extract_subshell_command(s) is None and k_clean not in frozen_inherited:
                        sim_vars[k_clean] = s

    walk(nodes)


def _parse_spec_pass(
    text: str,
    work_dir: Path | None = None,
    cli_vars: dict[str, str] | None = None,
    refresh: bool = False,
    resolved_vars: dict[str, str] | None = None,
    piped: bool = False,
    chain: list[str] | None = None,
    active_bundles: list[tuple[str, str]] | None = None,
    default_pkg: str | None = None,
    pkg_dir: Path | None = None,
    bundle_dir: Path | None = None,
    is_external: bool = False,
    external_chains: dict[tuple[str, ...], str] | None = None,
    session_vars: dict[str, str] | None = None,
    root_spec_file: Path | None = None,
    root_trust_state: dict[str, object] | None = None,
    prepass_only: bool = False,
    subshell_cache: dict[tuple[str, str], str] | None = None,
    spec_dir: Path | None = None,
    runtime_state: dict[str, object] | None = None,
    live_session_vars: dict[str, str] | None = None,
) -> list[tuple[str, str, str | None, list[str]]]:
    prog = prog_name()
    eff_spec_dir = (
        spec_dir
        if spec_dir is not None
        else (
            root_spec_file.parent
            if root_spec_file is not None
            else (work_dir if work_dir is not None else Path.cwd())
        )
    ).resolve()
    rt_state: dict[str, object] = runtime_state if runtime_state is not None else {}
    if "wdir" not in rt_state:
        rt_state["wdir"] = (work_dir if work_dir is not None else eff_spec_dir).resolve()
    cur_wdir: Path = rt_state["wdir"]  # type: ignore[assignment]

    caller_vars: dict[str, str] = {k: v for k, v in (cli_vars or {}).items() if v != ""}
    cur_chain = list(chain) if chain else []
    cur_bdir = bundle_dir if bundle_dir is not None else eff_spec_dir
    root_label = (
        cur_chain[0]
        if (cur_chain and cur_chain[0] == SPEC_FILE_NAME)
        else SPEC_FILE_NAME
    )
    in_child_bundle = bool(cur_chain and cur_chain != [root_label])
    bundle_label = cur_chain[-1] if in_child_bundle else root_label
    scope_key = " -> ".join(cur_chain) if cur_chain else root_label

    live_sess = live_session_vars if live_session_vars is not None else session_vars
    inherited_vars: set[str] = set(caller_vars)
    if in_child_bundle and live_sess is not None:
        for sk, sv in live_sess.items():
            if sv:
                inherited_vars.add(sk)

    active_vars: dict[str, str] = dict(caller_vars)
    if live_sess is not None:
        for sk, sv in live_sess.items():
            if sv and not active_vars.get(sk):
                active_vars[sk] = sv
    if session_vars is not None:
        for sk, sv in session_vars.items():
            if sv and not active_vars.get(sk):
                active_vars[sk] = sv

    bvars = {
        **builtin_vars(cur_wdir, piped=piped, spec_dir=eff_spec_dir),
        **active_vars,
    }
    trust_state = root_trust_state if root_trust_state is not None else {}
    ast_nodes = parse_bundle_ast(text, prog)

    if root_spec_file is not None:
        _static_inspect_root_trust_ast(
            ast_nodes,
            bvars,
            root_spec_file,
            trust_state,
            in_child_bundle,
            is_external,
            bundle_label,
            prog,
            inherited_vars=inherited_vars,
        )

    if is_external and external_chains is not None:
        external_chains[tuple(cur_chain)] = bundle_label

    if is_external:
        origin_s = f" in external bundle {bundle_label!r}"
    elif in_child_bundle:
        origin_s = f" in local bundle {bundle_label!r}"
    else:
        origin_s = ""

    entries: list[tuple[str, str, str | None, list[str]]] = []
    local_exports: list[str] = []
    local_lets: dict[str, str] = {}
    seen_workdir_in_pass = False
    seen_workdir_via_directive = False
    seen_header_keys: set[str] = set()
    seen_mount_directive = False
    warnings_out: list[str] = rt_state.setdefault("warnings", [])  # type: ignore[assignment]
    cmd_options_out: list[CmdOptions] = rt_state.setdefault("cmd_options", [])  # type: ignore[assignment]
    file_scopes_out: list[str] = rt_state.setdefault("file_scopes", [])  # type: ignore[assignment]
    prompt_scopes_out: list[str] = rt_state.setdefault("prompt_scopes", [])  # type: ignore[assignment]

    def apply_workdir_path(raw_wpath: str, via_header: bool, raw_line: str) -> None:
        nonlocal cur_wdir, seen_workdir_in_pass, seen_workdir_via_directive
        if seen_workdir_in_pass:
            if not via_header and seen_workdir_via_directive:
                raise SystemExit(
                    f"{prog}: duplicate 'workdir' directive in {bundle_label}: {raw_line!r} "
                    f"(only one 'workdir' directive is allowed)"
                )
            if not prepass_only:
                warnings_out.append(
                    f"duplicate header 'Bundle-Workdir' in {SPEC_FILE_NAME}; overriding previous value"
                )
        seen_workdir_in_pass = True
        if not via_header:
            seen_workdir_via_directive = True
        seen_header_keys.add("Bundle-Workdir")
        cand_wdir = Path(raw_wpath).expanduser()
        cand_wdir = cand_wdir.resolve() if cand_wdir.is_absolute() else (eff_spec_dir / cand_wdir).resolve()
        if not cand_wdir.exists():
            raise SystemExit(f"{prog}: workdir directory not found: {raw_wpath} (resolved to {cand_wdir})")
        if not cand_wdir.is_dir():
            raise SystemExit(f"{prog}: workdir path is not a directory: {raw_wpath} (resolved to {cand_wdir})")
        cur_wdir = cand_wdir
        rt_state["wdir"] = cand_wdir
        new_bvars = builtin_vars(cand_wdir, piped=piped, spec_dir=eff_spec_dir)
        bvars[".workdir"] = new_bvars[".workdir"]
        bvars[".dir"] = new_bvars[".dir"]
        if ".vcs" not in caller_vars:
            bvars[".vcs"] = new_bvars[".vcs"]
        if not prepass_only:
            entries.append(("workdir", str(cand_wdir), None, list(cur_chain)))

    def apply_mount_paths(raw_mpaths: list[str], via_header: bool, cond_expr: str | None) -> None:
        nonlocal seen_mount_directive
        if via_header:
            if "Bundle-Mount" in seen_header_keys or seen_mount_directive:
                if not prepass_only:
                    warnings_out.append(
                        f"duplicate header 'Bundle-Mount' in {SPEC_FILE_NAME}; overriding previous value"
                    )
                    entries[:] = [e for e in entries if e[0] != "mount"]
            seen_header_keys.add("Bundle-Mount")
        else:
            if "Bundle-Mount" in seen_header_keys and not seen_mount_directive:
                if not prepass_only:
                    warnings_out.append(
                        f"duplicate header 'Bundle-Mount' in {SPEC_FILE_NAME}; overriding previous value"
                    )
                    entries[:] = [e for e in entries if e[0] != "mount"]
                seen_header_keys.discard("Bundle-Mount")
            seen_mount_directive = True
        for raw_mpath in raw_mpaths:
            clean_m = raw_mpath.strip()
            if not clean_m:
                continue
            cand_m = Path(clean_m).expanduser()
            cand_m = cand_m.resolve() if cand_m.is_absolute() else (eff_spec_dir / cand_m).resolve()
            if not cand_m.exists():
                raise SystemExit(f"{prog}: mount path not found: {clean_m} (resolved to {cand_m})")
            if not prepass_only:
                entries.append(("mount", str(cand_m), cond_expr, list(cur_chain)))

    def promote_export(var_key: str) -> None:
        if var_key not in local_exports:
            local_exports.append(var_key)
        val = active_vars.get(var_key, "")
        if val:
            can_write = var_key not in inherited_vars
            if live_sess is not None and (can_write or not live_sess.get(var_key)):
                live_sess[var_key] = val
            if session_vars is not None and (can_write or not session_vars.get(var_key)):
                session_vars[var_key] = val
            if resolved_vars is not None and (can_write or not resolved_vars.get(var_key)):
                resolved_vars[var_key] = val

    def exec_nodes(nodes: list[tuple[str, object]], cond_stack: list[str]) -> None:
        nonlocal cur_wdir, seen_workdir_in_pass
        for n_kind, payload in nodes:
            if n_kind == "if_chain":
                negated_priors: list[str] = []
                for b_cond, _b_trace, b_body in payload:  # type: ignore[misc]
                    if b_cond is None or eval_if_condition(b_cond, bvars, prog):
                        branch_comb = conjoin_if_conditions(
                            [*negated_priors, *([b_cond] if b_cond is not None else [])],
                            prog,
                        )
                        exec_nodes(b_body, [*cond_stack, branch_comb] if branch_comb else cond_stack)
                        break
                    negated_priors.append(negate_if_condition(b_cond, prog))
                continue
            raw_line = str(payload)
            cond_expr = conjoin_if_conditions(cond_stack, prog) or None
            line = _render_rule_vars(raw_line, bvars).strip()
            if not line:
                continue
            shell_info = _extract_directive_shell_template(line)
            if line == "let" or line.startswith("let "):
                assign = line[len("let") :].strip()
                if "=" not in assign:
                    raise SystemExit(
                        f"{prog}: invalid let directive in {bundle_label}: {line!r} (expected 'let key=val')"
                    )
                k, v_expr = assign.split("=", 1)
                k_clean = k.strip()
                if k_clean.startswith("."):
                    raise SystemExit(
                        f"{prog}: invalid let directive in {bundle_label}: {line!r} "
                        f"(leading-dot builtin variables are read-only)"
                    )
                if not VAR_NAME_RE.fullmatch(k_clean):
                    raise SystemExit(f"{prog}: invalid variable name {k_clean!r} in {line!r}")
                if k_clean not in inherited_vars:
                    if shell_info is not None:
                        _ensure_root_spec_trusted(
                            root_spec_file, trust_state, f"{shell_info[3]}{origin_s}", prog
                        )
                    val = _eval_dynamic_expr(
                        v_expr,
                        work_dir=cur_wdir,
                        subshell_cache=subshell_cache,
                        scope_key=scope_key,
                    )
                    local_lets[k_clean] = val
                    active_vars[k_clean] = val
                    bvars[k_clean] = val
                    if not val:
                        if not in_child_bundle:
                            for own_scope in (live_sess, session_vars):
                                if own_scope is not None:
                                    own_scope.pop(k_clean, None)
                            if resolved_vars is not None and k_clean in local_exports:
                                resolved_vars.pop(k_clean, None)
                    else:
                        if not in_child_bundle:
                            if live_sess is not None:
                                live_sess[k_clean] = val
                            if session_vars is not None:
                                session_vars[k_clean] = val
                            if resolved_vars is not None and k_clean in local_exports:
                                resolved_vars[k_clean] = val
                        elif k_clean in local_exports:
                            if live_sess is not None:
                                live_sess[k_clean] = val
                            if session_vars is not None:
                                session_vars[k_clean] = val
                            if resolved_vars is not None:
                                resolved_vars[k_clean] = val
            elif line == "workdir" or line.startswith("workdir "):
                if in_child_bundle or is_external:
                    raise SystemExit(
                        f"{prog}: 'workdir' directive is only allowed in root {SPEC_FILE_NAME} "
                        f"(found in {bundle_label}): {line!r}"
                    )
                try:
                    parts = shlex.split(line)
                except ValueError as exc:
                    raise SystemExit(f"{prog}: invalid workdir directive in {bundle_label}: {line!r}: {exc}")
                if len(parts) != 2 or not parts[1].strip():
                    raise SystemExit(
                        f"{prog}: invalid workdir directive in {bundle_label}: {line!r} (expected 'workdir <path>')"
                    )
                apply_workdir_path(parts[1].strip(), via_header=False, raw_line=line)
            elif line == "mount" or line.startswith("mount "):
                if in_child_bundle or is_external:
                    raise SystemExit(
                        f"{prog}: 'mount' directive is only allowed in root {SPEC_FILE_NAME} "
                        f"(found in {bundle_label}): {line!r}"
                    )
                try:
                    parts = shlex.split(line)
                except ValueError as exc:
                    raise SystemExit(f"{prog}: invalid mount directive in {bundle_label}: {line!r}: {exc}")
                if len(parts) < 2:
                    raise SystemExit(
                        f"{prog}: invalid mount directive in {bundle_label}: {line!r} (expected 'mount <path...>')"
                    )
                apply_mount_paths(parts[1:], via_header=False, cond_expr=cond_expr)
            elif line == "header" or line.startswith("header "):
                if in_child_bundle or is_external:
                    if not prepass_only:
                        b_kind = "external" if is_external else "local"
                        warnings_out.append(
                            f"ignored {line!r} in {b_kind} bundle {bundle_label} "
                            f"(only allowed in root {SPEC_FILE_NAME})"
                        )
                    continue
                if shell_info is not None:
                    _ensure_root_spec_trusted(
                        root_spec_file, trust_state, f"{shell_info[3]}{origin_s}", prog
                    )
                hdr_key, hdr_val = _parse_header_directive(line, bundle_label, prog)
                if hdr_key in _RESERVED_TRANSPORT_HEADERS:
                    if not prepass_only:
                        warnings_out.append(
                            f"ignored reserved transport header {hdr_key!r} in {SPEC_FILE_NAME}"
                        )
                    continue
                if hdr_key == "Bundle-Workdir":
                    try:
                        w_parts = shlex.split(hdr_val)
                    except ValueError as exc:
                        raise SystemExit(
                            f"{prog}: invalid Bundle-Workdir header in {bundle_label}: {line!r}: {exc}"
                        )
                    if len(w_parts) != 1 or not w_parts[0].strip():
                        raise SystemExit(
                            f"{prog}: invalid Bundle-Workdir header in {bundle_label}: {line!r} "
                            f"(expected single directory path)"
                        )
                    apply_workdir_path(w_parts[0].strip(), via_header=True, raw_line=line)
                    continue
                if hdr_key == "Bundle-Mount":
                    try:
                        m_parts = [p for p in shlex.split(hdr_val) if p.strip()]
                    except ValueError as exc:
                        raise SystemExit(
                            f"{prog}: invalid Bundle-Mount header in {bundle_label}: {line!r}: {exc}"
                        )
                    if not m_parts:
                        raise SystemExit(
                            f"{prog}: invalid Bundle-Mount header in {bundle_label}: {line!r} "
                            f"(expected one or more paths)"
                        )
                    apply_mount_paths(m_parts, via_header=True, cond_expr=cond_expr)
                    continue
                if hdr_key in seen_header_keys:
                    if not prepass_only:
                        warnings_out.append(
                            f"duplicate header {hdr_key!r} in {SPEC_FILE_NAME}; overriding previous value"
                        )
                seen_header_keys.add(hdr_key)
                if not prepass_only:
                    entries.append(("header", f"{hdr_key}\0{hdr_val}", cond_expr, list(cur_chain)))
            elif _is_file_directive_line(raw_line) or _is_file_directive_line(line):
                _r_file, raw_opts, _raw_arg, raw_err = _split_directive_options_raw(
                    raw_line, "file", "missing file target after ')'"
                )
                if prepass_only:
                    if raw_err is not None or (raw_opts is not None and "{{" not in raw_opts):
                        _parse_file_directive(raw_line, bvars, bundle_label, prog)
                    continue
                parsed_file = _parse_file_directive(raw_line, bvars, bundle_label, prog)
                assert parsed_file is not None
                inc_expr, explicit_f_scope = parsed_file
                if not inc_expr:
                    continue
                is_dyn = _extract_subshell_command(inc_expr) is not None
                if shell_info is not None:
                    _ensure_root_spec_trusted(
                        root_spec_file, trust_state, f"{shell_info[3]}{origin_s}", prog
                    )
                resolved_inc = _eval_dynamic_expr(
                    inc_expr,
                    work_dir=cur_wdir,
                    subshell_cache=subshell_cache,
                    scope_key=scope_key,
                )
                is_root_static = not in_child_bundle and not is_external and not is_dyn
                for clean_item in _split_file_items(resolved_inc, is_dyn):
                    _expand_include(
                        cur_wdir,
                        clean_item,
                        root_dir=cur_wdir,
                        bundle_label=bundle_label if is_external else None,
                    )
                    if explicit_f_scope is not None:
                        item_scope = explicit_f_scope
                    elif is_root_static and _is_root_whole_agents_md(clean_item, cur_wdir):
                        item_scope = SCOPE_SYSTEM
                    else:
                        item_scope = SCOPE_USER
                    file_scopes_out.append(item_scope)
                    entries.append(("file", clean_item, cond_expr, list(cur_chain)))
            elif _is_cmd_directive_line(raw_line) or _is_cmd_directive_line(line):
                _r_cmd, raw_opts, raw_cmd_tmpl, raw_err = _split_cmd_directive_raw(raw_line)
                if not prepass_only or raw_err is not None or (raw_opts is not None and "{{" not in raw_line):
                    parsed_cmd = _parse_cmd_directive(raw_line, bvars, bundle_label, prog)
                else:
                    parsed_cmd = None
                eff_cmd_str = (
                    parsed_cmd[0]
                    if parsed_cmd is not None
                    else (_render_rule_vars(raw_cmd_tmpl, bvars).strip() if raw_cmd_tmpl else "")
                )
                if eff_cmd_str:
                    _ensure_root_spec_trusted(
                        root_spec_file,
                        trust_state,
                        f"command {eff_cmd_str!r}{origin_s}",
                        prog,
                    )
                if not prepass_only and parsed_cmd is not None and parsed_cmd[0]:
                    cmd_options_out.append(parsed_cmd[1])
                    entries.append(("cmd", parsed_cmd[0], cond_expr, list(cur_chain)))
            elif line == "rule" or line.startswith("rule "):
                parts = shlex.split(line)
                targets, vmap = _parse_rule_directive_tokens(
                    parts[1:],
                    prog,
                    default_pkg=default_pkg,
                    work_dir=eff_spec_dir,
                    refresh=refresh,
                )
                if prepass_only:
                    continue
                eff_vmap = {k: v for k, v in {**active_vars, **vmap, **caller_vars}.items() if v != ""}
                var_tokens = [f"{k}={v}" for k, v in eff_vmap.items()]
                for tgt in targets:
                    new_tgt = _qualify_nested_target(tgt, eff_spec_dir, cur_bdir, default_pkg, pkg_dir, prog, kind="rule")
                    single_line = shlex.join(["rule", new_tgt, *var_tokens])
                    entries.append(("directive", single_line, cond_expr, list(cur_chain)))
            elif line == "bundle" or line.startswith("bundle "):
                parts = shlex.split(line)
                target, vmap = _parse_directive_tokens(parts[1:], prog)
                lookup_target = _qualify_nested_target(target, eff_spec_dir, cur_bdir, default_pkg, pkg_dir, prog, kind="bundle")
                canonical_bundle, inc_text, child_pkg, child_pkg_dir, child_bdir = _resolve_bundle_context(
                    lookup_target,
                    work_dir=eff_spec_dir,
                    refresh=refresh,
                    default_pkg=default_pkg,
                )
                cur_active = list(active_bundles) if active_bundles else []
                if any(cid == canonical_bundle for cid, _ in cur_active):
                    cycle_path = " -> ".join([*(lbl for _, lbl in cur_active), target])
                    raise SystemExit(f"{prog}: circular bundle reference detected: {cycle_path}")
                child_is_external = _is_external_bundle_source(
                    canonical_bundle,
                    child_pkg,
                    child_bdir,
                    eff_spec_dir,
                    parent_is_external=is_external,
                )
                merged_cli = {**(live_sess or {}), **local_lets, **vmap, **caller_vars}
                sub_resolved: dict[str, str] = {}
                child_chain_label = (
                    lookup_target
                    if (
                        default_pkg is not None
                        and ":" not in target
                        and (not _is_local_path_spec(target) or _is_url_spec(default_pkg))
                    )
                    else target
                )
                child_chain = [*cur_chain, child_chain_label]
                for sub_kind, sub_val, sub_cond, sub_chain in _parse_spec_pass(
                    inc_text,
                    work_dir=cur_wdir,
                    cli_vars=merged_cli,
                    refresh=refresh,
                    resolved_vars=sub_resolved,
                    piped=piped,
                    chain=child_chain,
                    active_bundles=[*cur_active, (canonical_bundle, target)],
                    default_pkg=child_pkg,
                    pkg_dir=child_pkg_dir,
                    bundle_dir=child_bdir,
                    is_external=child_is_external,
                    external_chains=external_chains,
                    session_vars=session_vars,
                    root_spec_file=root_spec_file,
                    root_trust_state=trust_state,
                    prepass_only=prepass_only,
                    subshell_cache=subshell_cache,
                    spec_dir=eff_spec_dir,
                    runtime_state=rt_state,
                    live_session_vars=live_sess,
                ):
                    comb_cond = conjoin_if_conditions([c for c in (cond_expr, sub_cond) if c], prog) or None
                    entries.append((sub_kind, sub_val, comb_cond, sub_chain))
                cur_wdir = rt_state["wdir"]  # type: ignore[assignment]
                for rk, rv in sub_resolved.items():
                    if not rv:
                        continue
                    if not active_vars.get(rk):
                        active_vars[rk] = rv
                        bvars[rk] = rv
                    if live_sess is not None and not live_sess.get(rk):
                        live_sess[rk] = rv
                    if resolved_vars is not None and not resolved_vars.get(rk):
                        resolved_vars[rk] = rv
                    if session_vars is not None and not session_vars.get(rk):
                        session_vars[rk] = rv
            elif line == "export" or line.startswith("export "):
                exp_raw = line[len("export") :].strip()
                if not exp_raw:
                    continue
                for var_key in _parse_export_keys(exp_raw, bundle_label, prog):
                    promote_export(var_key)
                    if not prepass_only:
                        entries.append(("export", var_key, cond_expr, list(cur_chain)))
            elif _is_prompt_directive_line(raw_line) or _is_prompt_directive_line(line):
                _r_prompt, raw_opts, _raw_arg, raw_err = _split_directive_options_raw(
                    raw_line, "prompt", "missing prompt text after ')'"
                )
                if prepass_only:
                    if raw_err is not None or (raw_opts is not None and "{{" not in raw_opts):
                        _parse_prompt_directive(raw_line, bvars, bundle_label, prog)
                    continue
                parsed_prompt = _parse_prompt_directive(raw_line, bvars, bundle_label, prog)
                assert parsed_prompt is not None
                p_str, p_scope = parsed_prompt
                if p_str:
                    prompt_scopes_out.append(p_scope)
                    entries.append(("prompt", p_str, cond_expr, list(cur_chain)))
            else:
                raise SystemExit(
                    f"{prog}: invalid line in {bundle_label}: {line!r} (expected 'bundle ...', 'rule ...', "
                    f"'file ...', 'cmd ...', 'prompt ...', 'let ...', 'export ...', 'header ...', 'workdir ...', "
                    f"'mount ...', or 'if ...')"
                )

    exec_nodes(ast_nodes, [])
    return entries


def parse_spec(
    text: str,
    work_dir: Path | None = None,
    cli_vars: dict[str, str] | None = None,
    refresh: bool = False,
    resolved_vars: dict[str, str] | None = None,
    piped: bool = False,
    chain: list[str] | None = None,
    active_bundles: list[tuple[str, str]] | None = None,
    default_pkg: str | None = None,
    pkg_dir: Path | None = None,
    bundle_dir: Path | None = None,
    is_external: bool = False,
    external_chains: dict[tuple[str, ...], str] | None = None,
    session_vars: dict[str, str] | None = None,
    root_spec_file: Path | None = None,
    root_trust_state: dict[str, object] | None = None,
    subshell_cache: dict[tuple[str, str], str] | None = None,
    spec_dir: Path | None = None,
    runtime_state: dict[str, object] | None = None,
    cli_spec_text: str | None = None,
) -> list[tuple[str, str, str | None, list[str]]]:
    init_cli = {k: v for k, v in (cli_vars or {}).items() if v != ""}
    eff_session: dict[str, str] = (
        session_vars
        if session_vars is not None
        else dict(init_cli)
    )
    eff_cache: dict[tuple[str, str], str] = subshell_cache if subshell_cache is not None else {}
    eff_trust: dict[str, object] = root_trust_state if root_trust_state is not None else {}
    eff_spec_dir = (
        spec_dir
        if spec_dir is not None
        else (
            root_spec_file.parent
            if root_spec_file is not None
            else (work_dir if work_dir is not None else Path.cwd())
        )
    ).resolve()
    rt_state: dict[str, object] = runtime_state if runtime_state is not None else {}
    rt_state.setdefault("wdir", (work_dir if work_dir is not None else eff_spec_dir).resolve())

    # Pass 1: session variable, export & workdir pre-pass
    pass1_live: dict[str, str] = dict(init_cli)
    _parse_spec_pass(
        text,
        work_dir=rt_state["wdir"],  # type: ignore[arg-type]
        cli_vars=cli_vars,
        refresh=refresh,
        resolved_vars=resolved_vars,
        piped=piped,
        chain=chain,
        active_bundles=active_bundles,
        default_pkg=default_pkg,
        pkg_dir=pkg_dir,
        bundle_dir=bundle_dir,
        is_external=is_external,
        external_chains=external_chains,
        session_vars=eff_session,
        root_spec_file=root_spec_file,
        root_trust_state=eff_trust,
        prepass_only=True,
        subshell_cache=eff_cache,
        spec_dir=eff_spec_dir,
        runtime_state=rt_state,
        live_session_vars=pass1_live,
    )
    if cli_spec_text:
        _parse_spec_pass(
            cli_spec_text,
            work_dir=rt_state["wdir"],  # type: ignore[arg-type]
            cli_vars=cli_vars,
            refresh=refresh,
            resolved_vars=resolved_vars,
            piped=piped,
            chain=chain,
            active_bundles=active_bundles,
            default_pkg=default_pkg,
            pkg_dir=pkg_dir,
            bundle_dir=bundle_dir,
            is_external=is_external,
            external_chains=external_chains,
            session_vars=eff_session,
            root_spec_file=None,
            root_trust_state={"trusted": True},
            prepass_only=True,
            subshell_cache=eff_cache,
            spec_dir=eff_spec_dir,
            runtime_state=rt_state,
            live_session_vars=pass1_live,
        )

    # Pass 2: declaration-order content collection with resolved session_vars and wdir from Pass 1
    rt_state["cmd_options"] = []
    rt_state["file_scopes"] = []
    rt_state["prompt_scopes"] = []
    pass2_live: dict[str, str] = dict(init_cli)
    out_entries = _parse_spec_pass(
        text,
        work_dir=rt_state["wdir"],  # type: ignore[arg-type]
        cli_vars=cli_vars,
        refresh=refresh,
        resolved_vars=resolved_vars,
        piped=piped,
        chain=chain,
        active_bundles=active_bundles,
        default_pkg=default_pkg,
        pkg_dir=pkg_dir,
        bundle_dir=bundle_dir,
        is_external=is_external,
        external_chains=external_chains,
        session_vars=eff_session,
        root_spec_file=root_spec_file,
        root_trust_state=eff_trust,
        prepass_only=False,
        subshell_cache=eff_cache,
        spec_dir=eff_spec_dir,
        runtime_state=rt_state,
        live_session_vars=pass2_live,
    )
    if cli_spec_text:
        out_entries.extend(
            _parse_spec_pass(
                cli_spec_text,
                work_dir=rt_state["wdir"],  # type: ignore[arg-type]
                cli_vars=cli_vars,
                refresh=refresh,
                resolved_vars=resolved_vars,
                piped=piped,
                chain=chain,
                active_bundles=active_bundles,
                default_pkg=default_pkg,
                pkg_dir=pkg_dir,
                bundle_dir=bundle_dir,
                is_external=is_external,
                external_chains=external_chains,
                session_vars=eff_session,
                root_spec_file=None,
                root_trust_state={"trusted": True},
                prepass_only=False,
                subshell_cache=eff_cache,
                spec_dir=eff_spec_dir,
                runtime_state=rt_state,
                live_session_vars=pass2_live,
            )
        )
    return out_entries
