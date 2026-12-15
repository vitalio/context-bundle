from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from src.header import (
    AGENTS_MD_NAME,
    EMBEDDED_RULE_ID,
    EMBEDDED_RULE_NAME,
    PRODUCER_NAME,
    PROMPT_HEADER,
    PROTOCOL_VERSION,
    RULES_HEADER,
    SPEC_FILE_NAME,
    VAR_NAME_PATTERN,
)
from src.core import embedded_rule_text, prog_name, trust_file_path
from src.agents_md import (
    CompiledBlock,
    compiled_block_digest,
    file_sha256,
    materialize_packages,
    parse_compiled_block,
)
from src.tree import _tree_from_args
from src.rules_engine import (
    VAR_NAME_RE,
    _cond_is_invariant,
    _find_bundle_file_in_pkg,
    _is_external_bundle_source,
    _is_local_path_spec,
    _is_nested_repo_shorthand,
    _is_url_spec,
    _resolve_relative_url_target,
    _rule_template_is_invariant,
    _parse_directive_tokens,
    _parse_md_text,
    _parse_rule_directive_tokens,
    _render_rule_vars,
    _resolve_bundle_context,
    _resolve_package_rel_file,
    builtin_vars,
    collect_directive_items,
    env_vars,
    eval_if_condition,
    format_collected_rules,
    parse_bundle_ast,
    resolve_bundle_source,
    set_package_overlay,
    strip_if_blocks_and_lines,
    wrap_bundle_fragment,
)
from src.includes import IncludeSpan, _expand_include, _is_within_root, display_path, merge_spans, read_span, render_span, span_from_fragment
from src.upstream import (
    PipedInput,
    group_fragments,
    meta_chain,
    parse_stdin_pipe,
    strip_section_header,
)


def default_spec_template(prog: str | None = None) -> str:
    cmd = prog or prog_name()
    lines = [
        f"# {SPEC_FILE_NAME} — root context bundle for '{cmd}'",
        "# Directives:",
        "#   bundle <owner>/<repo>[:<name>] [key=val ...]",
        "#   rule <owner>/<repo>[:<name...>] [key=val ...]",
        "#   file <path|glob|slice...>  (or file $(<shell command>))",
        "#   cmd <shell command>",
        "#   prompt <text>",
        "#   let <name>=<value>  (or let <name>=$(<shell command>); bundle-scoped)",
        "#   export <name...>  (promote to session scope and output preamble)",
        "#   header <Key>[:] <Value>  (root-only system or context header)",
        "#   workdir <path>  (root-only target working directory)",
        "#   mount <path...>  (root-only mounted paths for Bundle-Mount)",
        "#   if <cond> / else if <cond> / else  (4-space indented blocks)",
        "",
        "file AGENTS.md",
        f"cmd {cmd} --tree",
        "cmd git status -sb",
        "cmd git branch -vv",
        "cmd git log --oneline -10",
        "",
    ]
    return "\n".join(lines)


def cmd_init(force: bool = False, target_dir: Path | None = None) -> int:
    prog = prog_name()
    base_dir = (target_dir if target_dir is not None else Path.cwd()).resolve()
    path = base_dir / SPEC_FILE_NAME
    if path.exists() and not force:
        sys.stderr.write(f"{prog}: {path} already exists (use --force to overwrite)\n")
        return 2
    path.write_text(default_spec_template(prog), encoding="utf-8")
    trust_spec_file(path)
    sys.stdout.write(f"{prog}: wrote starter {SPEC_FILE_NAME} to {path}\n")
    return 0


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


def env_plain() -> bool:
    raw = os.environ.get("CONTEXT_BUNDLE_PLAIN", "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def find_spec_file(start_dir: Path | None = None) -> Path | None:
    cur = (start_dir if start_dir is not None else Path.cwd()).resolve()
    candidate = cur / SPEC_FILE_NAME
    return candidate if candidate.is_file() else None


def _has_unsafe_shell_syntax(cmd_str: str) -> bool:
    in_single = False
    in_double = False
    escaped = False
    for ch in cmd_str:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and not in_single:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            continue
        if not in_single and ch in ("$", "`"):
            return True
        if not in_single and not in_double and ch in ("|", "&", ";", "<", ">", "(", ")", "{", "}", "\n", "\r"):
            return True
    return in_single or in_double or escaped


def _extract_directive_shell_template(raw_line: str) -> str | None:
    stripped = raw_line.strip()
    if stripped.startswith("cmd "):
        cmd_str = stripped[4:].strip()
        if cmd_str:
            return f"cmd {cmd_str}"
    elif stripped.startswith("let "):
        assign = stripped[4:].strip()
        if "=" in assign:
            k, v_expr = assign.split("=", 1)
            k_clean = k.strip()
            s = v_expr.strip()
            if s.startswith("$(") and s.endswith(")") and len(s) >= 3:
                cmd_str = s[2:-1].strip()
                if cmd_str:
                    return f"let {k_clean}=$({cmd_str})"
    elif stripped.startswith("file "):
        inc_expr = stripped[5:].strip()
        if inc_expr.startswith("$(") and inc_expr.endswith(")") and len(inc_expr) >= 3:
            cmd_str = inc_expr[2:-1].strip()
            if cmd_str:
                return f"file $({cmd_str})"
    elif stripped == "header" or stripped.startswith("header "):
        rest = stripped[len("header") :].strip()
        if rest:
            return f"header {rest}"
    return None


def _collect_spec_trust_tree(
    spec_file: Path,
    prog: str | None = None,
) -> tuple[set[Path], list[str], list[str]]:
    p = prog or prog_name()
    resolved_spec = spec_file.resolve()
    root_dir = resolved_spec.parent
    local_files: set[Path] = {resolved_spec}
    external_templates: list[str] = []
    seen_external_templates: set[str] = set()
    pending_commands: list[str] = []
    seen_pending: set[str] = set()
    visited_bundles: set[str] = {str(resolved_spec)}

    def add_pending(display_item: str) -> None:
        if display_item not in seen_pending:
            seen_pending.add(display_item)
            pending_commands.append(display_item)

    def walk_bundle(
        text: str,
        bundle_dir: Path | None,
        default_pkg: str | None,
        pkg_dir: Path | None,
        is_external: bool,
        bundle_label: str,
        in_child: bool,
    ) -> None:
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped == "else" or stripped.startswith(("if ", "else if ", "elif ")):
                continue
            directive_tmpl = _extract_directive_shell_template(stripped)
            if directive_tmpl is not None:
                if directive_tmpl.startswith("header ") and (in_child or is_external):
                    continue
                if is_external:
                    qualified_tmpl = f"{bundle_label}\0{directive_tmpl}"
                    if qualified_tmpl not in seen_external_templates:
                        seen_external_templates.add(qualified_tmpl)
                        external_templates.append(qualified_tmpl)
                origin = (
                    f" (external bundle {bundle_label})"
                    if is_external
                    else (f" (local bundle {bundle_label})" if in_child else "")
                )
                add_pending(f"{directive_tmpl}{origin}")
                continue
            if not stripped.startswith("bundle "):
                continue
            try:
                parts = shlex.split(stripped)
            except ValueError:
                continue
            if len(parts) < 2:
                continue
            target = parts[1].strip()
            if not target or "{" in target:
                continue
            cur_bdir = bundle_dir if bundle_dir is not None else root_dir
            try:
                lookup_target = _qualify_nested_target(
                    target, root_dir, cur_bdir, default_pkg, pkg_dir, p, kind="bundle"
                )
                canonical_bundle, inc_text, child_pkg, child_pkg_dir, child_bdir = _resolve_bundle_context(
                    lookup_target,
                    work_dir=root_dir,
                    refresh=False,
                    default_pkg=default_pkg,
                )
            except (SystemExit, OSError):
                if _is_local_path_spec(target):
                    cand = Path(target).expanduser()
                    cand = cand.resolve() if cand.is_absolute() else (cur_bdir / cand).resolve()
                    if not cand.is_file() and not cand.suffix and cand.with_suffix(".bundle").is_file():
                        cand = cand.with_suffix(".bundle").resolve()
                    if cand.is_file() and _is_within_root(cand, root_dir) and str(cand) not in visited_bundles:
                        visited_bundles.add(str(cand))
                        local_files.add(cand)
                        try:
                            c_text = cand.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            continue
                        walk_bundle(c_text, cand.parent, None, None, False, target, True)
                continue
            if canonical_bundle in visited_bundles:
                continue
            visited_bundles.add(canonical_bundle)
            child_is_ext = _is_external_bundle_source(
                canonical_bundle,
                child_pkg,
                child_bdir,
                root_dir,
                parent_is_external=is_external,
            )
            if not child_is_ext:
                cand_path: Path | None = Path(canonical_bundle)
                if not cand_path.is_file() and child_pkg_dir is not None and ":" in canonical_bundle:
                    ik = canonical_bundle.rsplit(":", 1)[1]
                    cand_path = _find_bundle_file_in_pkg(child_pkg_dir, ik)
                    if cand_path is None:
                        rel_m = _resolve_package_rel_file(child_pkg_dir, ik, (".bundle",))
                        cand_path = rel_m[1] if rel_m is not None else None
                if cand_path is not None and cand_path.is_file() and _is_within_root(cand_path.resolve(), root_dir):
                    local_files.add(cand_path.resolve())
            child_label = (
                lookup_target
                if (default_pkg is not None and ":" not in target and not _is_local_path_spec(target))
                else target
            )
            walk_bundle(inc_text, child_bdir, child_pkg, child_pkg_dir, child_is_ext, child_label, True)

    try:
        root_text = _spec_source_text(resolved_spec)
    except OSError:
        return local_files, external_templates, pending_commands
    walk_bundle(root_text, root_dir, None, None, False, resolved_spec.name, False)
    return local_files, external_templates, pending_commands


def _compute_trust_digest(
    resolved_spec: Path,
    local_files: set[Path],
    external_templates: list[str],
) -> str:
    root_dir = resolved_spec.parent
    extra_locals = sorted(local_files - {resolved_spec})
    if not extra_locals and not external_templates:
        return hashlib.sha256(_spec_trust_bytes(resolved_spec)).hexdigest()
    h = hashlib.sha256()
    h.update(hashlib.sha256(_spec_trust_bytes(resolved_spec)).digest())
    for child in extra_locals:
        rel = child.relative_to(root_dir).as_posix()
        h.update(f"\0{rel}\0".encode("utf-8"))
        h.update(hashlib.sha256(child.read_bytes()).digest())
    for tmpl in external_templates:
        h.update(f"\0ext_cmd\0{tmpl}\0".encode("utf-8"))
    return h.hexdigest()


def _get_spec_trust_snapshot(
    spec_file: Path,
    trust_state: dict[str, object] | None = None,
    prog: str | None = None,
) -> tuple[set[Path], list[str], list[str], str]:
    if trust_state is not None:
        cached = trust_state.get("snapshot")
        if isinstance(cached, tuple) and len(cached) == 4:
            return cached  # type: ignore[return-value]
    resolved_spec = spec_file.resolve()
    local_files, external_templates, pending_commands = _collect_spec_trust_tree(
        resolved_spec, prog=prog
    )
    digest = _compute_trust_digest(resolved_spec, local_files, external_templates)
    snapshot = (local_files, external_templates, pending_commands, digest)
    if trust_state is not None:
        trust_state["snapshot"] = snapshot
    return snapshot


def _spec_sha256(
    spec_file: Path,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
) -> str:
    if snapshot is not None:
        return snapshot[3]
    return _get_spec_trust_snapshot(spec_file)[3]


def _load_trusted_store() -> dict[str, str]:
    tpath = trust_file_path()
    if not tpath.is_file():
        return {}
    try:
        raw = json.loads(tpath.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    entries_src = raw.get("trusted") if isinstance(raw.get("trusted"), dict) else raw
    out: dict[str, str] = {}
    for k, v in entries_src.items():
        if not isinstance(k, str):
            continue
        if isinstance(v, str) and v:
            out[k] = v
        elif isinstance(v, dict) and isinstance(v.get("sha256"), str):
            out[k] = str(v["sha256"])
    return out


def _save_trusted_store(store: dict[str, str]) -> Path:
    tpath = trust_file_path()
    tpath.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(dict(sorted(store.items())), indent=2, ensure_ascii=False) + "\n"
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".trusted.", dir=str(tpath.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp_name, tpath)
        os.chmod(tpath, 0o600)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return tpath


def is_spec_trusted(
    spec_file: Path,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
    trust_state: dict[str, object] | None = None,
) -> bool:
    resolved = str(spec_file.resolve())
    store = _load_trusted_store()
    recorded = store.get(resolved)
    if not recorded:
        return False
    try:
        snap = (
            snapshot
            if snapshot is not None
            else _get_spec_trust_snapshot(spec_file, trust_state=trust_state)
        )
        return recorded == snap[3]
    except OSError:
        return False


def trust_spec_file(
    spec_file: Path,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
) -> tuple[str, str]:
    resolved = str(spec_file.resolve())
    digest = _spec_sha256(spec_file, snapshot=snapshot)
    store = _load_trusted_store()
    store[resolved] = digest
    _save_trusted_store(store)
    return resolved, digest


def _format_pending_commands(
    spec_file: Path,
    fallback_reason: str,
    prog: str,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
) -> list[str]:
    snap = snapshot if snapshot is not None else _get_spec_trust_snapshot(spec_file, prog=prog)
    pending = list(snap[2])
    if fallback_reason and fallback_reason not in pending:
        pending.append(fallback_reason)
    return pending


def _prompt_tty_trust(
    spec_file: Path,
    reason: str,
    prog: str,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
) -> bool:
    tty_override = os.environ.get("CONTEXT_BUNDLE_TTY", "").strip()
    if not tty_override and not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    tty_path = tty_override or "/dev/tty"
    try:
        snap = snapshot if snapshot is not None else _get_spec_trust_snapshot(spec_file, prog=prog)
        digest = snap[3]
        pending = _format_pending_commands(spec_file, reason, prog, snapshot=snap)
        cmd_lines = "\n".join(f"  - {item}" for item in pending)
        prompt_msg = (
            f"{prog}: untrusted {spec_file} requests permission to execute shell commands:\n"
            f"{cmd_lines}\n"
            f"Trust {spec_file} (sha256:{digest[:12]})? [y/N]: "
        )
        if tty_override and Path(tty_path).is_file():
            ans = Path(tty_path).read_text(encoding="utf-8", errors="replace").splitlines()[0].strip().lower()
        else:
            with open(tty_path, "w", encoding="utf-8", errors="replace") as tty_out:
                tty_out.write(prompt_msg)
                tty_out.flush()
            with open(tty_path, "r", encoding="utf-8", errors="replace") as tty_in:
                ans = tty_in.readline().strip().lower()
    except (OSError, IndexError):
        return False
    if ans in ("y", "yes"):
        trust_spec_file(spec_file, snapshot=snap)
        return True
    return False


def _ensure_root_spec_trusted(
    spec_file: Path | None,
    trust_state: dict[str, object],
    reason: str,
    prog: str,
) -> None:
    if spec_file is None or bool(trust_state.get("trusted")):
        return
    try:
        snapshot: tuple[set[Path], list[str], list[str], str] | None = _get_spec_trust_snapshot(
            spec_file, trust_state=trust_state, prog=prog
        )
    except OSError:
        snapshot = None
    if is_spec_trusted(spec_file, snapshot=snapshot) or _prompt_tty_trust(
        spec_file, reason, prog, snapshot=snapshot
    ):
        trust_state["trusted"] = True
        return
    pending = _format_pending_commands(spec_file, reason, prog, snapshot=snapshot)
    pending_summary = "; ".join(pending)
    resolved_spec = spec_file.resolve()
    if resolved_spec.parent != Path.cwd().resolve():
        inspect_target = str(resolved_spec)
        trust_cmd = f"{prog} --trust -C {resolved_spec.parent}"
    else:
        inspect_target = spec_file.name
        trust_cmd = f"{prog} --trust"
    if resolved_spec.name not in (SPEC_FILE_NAME, AGENTS_MD_NAME):
        trust_cmd += f" -f {shlex.quote(str(resolved_spec))}"
    raise SystemExit(
        f"{prog}: untrusted {spec_file.name} ({resolved_spec}): refusing to execute {reason} "
        f"(pending shell commands: {pending_summary}); "
        f"inspect {inspect_target} and run '{trust_cmd}' to trust this file"
    )


def cmd_trust(argv: list[str] | None = None) -> int:
    prog = prog_name()
    args = list(argv or [])
    revoke = False
    list_mode = False
    work_dir: Path | None = None
    spec_path: Path | None = None
    usage_msg = f"{prog}: usage: {prog} --trust [DIR] [--revoke | --list] [-C DIR] [-f FILE]"
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--revoke":
            revoke = True
            i += 1
        elif a in ("--list", "-l"):
            list_mode = True
            i += 1
        elif a in ("-C", "--dir"):
            if i + 1 >= len(args):
                raise SystemExit(f"{prog}: {a} requires a directory path")
            work_dir = Path(args[i + 1]).expanduser()
            i += 2
        elif a in ("-f", "--file"):
            if i + 1 >= len(args):
                raise SystemExit(f"{prog}: {a} requires a file path")
            spec_path = Path(args[i + 1])
            i += 2
        elif not a.startswith("-") and work_dir is None:
            work_dir = Path(a).expanduser()
            i += 1
        else:
            raise SystemExit(usage_msg)
    if revoke and list_mode:
        raise SystemExit(usage_msg)
    if list_mode:
        store = _load_trusted_store()
        if not store:
            sys.stdout.write(f"No trusted {SPEC_FILE_NAME} files in {trust_file_path()}\n")
            return 0
        for rpath, digest in sorted(store.items()):
            sys.stdout.write(f"{digest}  {rpath}\n")
        return 0
    wdir = (work_dir if work_dir is not None else Path.cwd()).resolve()
    found = (
        (_resolve_spec_path(wdir, spec_path, prog), None)
        if spec_path is not None
        else _default_spec_file(wdir)
    )
    spec_file = found[0] if found is not None else None
    if revoke:
        store = _load_trusted_store()
        candidates = (
            [str(spec_file.resolve())]
            if spec_file is not None
            else [str((wdir / SPEC_FILE_NAME).resolve())]
        )
        removed = [c for c in candidates if c in store]
        if not removed and spec_file is None:
            sys.stderr.write(f"{prog}: {SPEC_FILE_NAME} not found in {wdir}\n")
            return 2
        for c in removed:
            store.pop(c, None)
        _save_trusted_store(store)
        target_label = removed[0] if removed else str(spec_file.resolve())  # type: ignore[union-attr]
        sys.stdout.write(f"{prog}: revoked trust for {target_label}\n")
        return 0
    if spec_file is None:
        sys.stderr.write(f"{prog}: {SPEC_FILE_NAME} not found in {wdir}\n")
        return 2
    overlay = _open_compiled_overlay(_compiled_block_of(spec_file))
    try:
        resolved, digest = trust_spec_file(spec_file)
    finally:
        _close_compiled_overlay(overlay)
    sys.stdout.write(f"{prog}: trusted {resolved} (sha256:{digest})\n")
    return 0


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
    if s.startswith("$(") and s.endswith(")") and len(s) >= 3:
        cmd = s[2:-1].strip()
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


def _qualify_nested_target(
    target: str,
    work_dir: Path | None,
    bundle_dir: Path | None,
    default_pkg: str | None,
    pkg_dir: Path | None,
    prog: str,
    kind: str = "bundle",
) -> str:
    if (
        default_pkg is not None
        and _is_url_spec(default_pkg)
        and not _is_url_spec(target)
        and ":" not in target
        and not target.strip().startswith(("/", "~/"))
    ):
        return _resolve_relative_url_target(target, default_pkg, kind=kind)
    if _is_local_path_spec(target) and not Path(target).expanduser().is_absolute():
        if default_pkg is not None and pkg_dir is not None and bundle_dir is not None:
            resolved = (bundle_dir / target).resolve()
            try:
                rel = resolved.relative_to(pkg_dir.resolve())
            except ValueError:
                raise SystemExit(f"{prog}: package path escapes package root: {target}")
            return f"{default_pkg}:{rel.as_posix()}"
        if bundle_dir is not None and work_dir is not None and bundle_dir.resolve() != work_dir.resolve():
            return (bundle_dir / target).resolve().as_posix()
    elif (
        ":" not in target
        and not target.startswith(("http://", "https://", "file://"))
        and default_pkg is not None
    ):
        if _is_nested_repo_shorthand(
            target,
            default_pkg,
            pkg_dir=pkg_dir,
            work_dir=work_dir,
            kind=kind,
        ):
            return target
        return f"{default_pkg}:{target}"
    return target


def _static_inspect_root_trust_ast(
    nodes: list[tuple[str, object]],
    bvars: dict[str, str],
    spec_file: Path,
    trust_state: dict[str, object],
    in_child_bundle: bool,
    is_external: bool,
    bundle_label: str,
    work_dir: Path | None,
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
            line = _render_rule_vars(raw_line, sim_vars).strip()
            if line.startswith("cmd "):
                cmd_str = line[4:].strip()
                if cmd_str:
                    _ensure_root_spec_trusted(spec_file, trust_state, f"command {cmd_str!r}{origin_suffix}", prog)
            elif line.startswith("let "):
                assign = line[4:].strip()
                if "=" in assign:
                    k, v_expr = assign.split("=", 1)
                    k_clean = k.strip()
                    s = v_expr.strip()
                    if s.startswith("$(") and s.endswith(")") and len(s) >= 3:
                        cmd_str = s[2:-1].strip()
                        if cmd_str:
                            _ensure_root_spec_trusted(
                                spec_file, trust_state, f"command substitution '$({cmd_str})'{origin_suffix}", prog
                            )
                    elif k_clean not in frozen_inherited and s:
                        sim_vars[k_clean] = s
            elif line.startswith("file "):
                inc_expr = line[5:].strip()
                if inc_expr.startswith("$(") and inc_expr.endswith(")") and len(inc_expr) >= 3:
                    cmd_str = inc_expr[2:-1].strip()
                    if cmd_str:
                        _ensure_root_spec_trusted(
                            spec_file, trust_state, f"command substitution '$({cmd_str})'{origin_suffix}", prog
                        )
            elif (line == "header" or line.startswith("header ")) and not in_child_bundle and not is_external:
                rest = line[len("header") :].strip()
                if rest:
                    _ensure_root_spec_trusted(
                        spec_file, trust_state, f"'header {rest}'{origin_suffix}", prog
                    )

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
            cur_wdir,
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
                prior_conds: list[str] = []
                for b_cond, b_trace, b_body in payload:  # type: ignore[misc]
                    if b_cond is None or eval_if_condition(b_cond, bvars, prog):
                        branch_conds = [*prior_conds, *([b_cond] if b_cond is not None else [])]
                        branch_comb = " and ".join(branch_conds) or "else"
                        exec_nodes(b_body, [*cond_stack, branch_comb if b_cond is None else b_trace])
                        break
                    if b_cond is not None:
                        prior_conds.append(b_cond)
                continue
            raw_line = str(payload)
            cond_expr = " and ".join(c for c in cond_stack if c and c != "else") or None
            line = _render_rule_vars(raw_line, bvars).strip()
            if not line:
                continue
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
                    s_expr = v_expr.strip()
                    if s_expr.startswith("$(") and s_expr.endswith(")") and len(s_expr) >= 3:
                        inner_cmd = s_expr[2:-1].strip()
                        if inner_cmd:
                            _ensure_root_spec_trusted(
                                root_spec_file, trust_state, f"command substitution '$({inner_cmd})'{origin_s}", prog
                            )
                    val = _eval_dynamic_expr(
                        v_expr,
                        work_dir=cur_wdir,
                        subshell_cache=subshell_cache,
                        scope_key=scope_key,
                    )
                    if val:
                        local_lets[k_clean] = val
                        active_vars[k_clean] = val
                        bvars[k_clean] = val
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
                _ensure_root_spec_trusted(root_spec_file, trust_state, f"'{line}'{origin_s}", prog)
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
            elif line == "file" or line.startswith("file "):
                if prepass_only:
                    continue
                inc_expr = line[len("file") :].strip()
                if not inc_expr:
                    continue
                is_dyn = inc_expr.startswith("$(") and inc_expr.endswith(")") and len(inc_expr) >= 3
                if is_dyn:
                    inner_cmd = inc_expr[2:-1].strip()
                    if inner_cmd:
                        _ensure_root_spec_trusted(
                            root_spec_file, trust_state, f"command substitution '$({inner_cmd})'{origin_s}", prog
                        )
                resolved_inc = _eval_dynamic_expr(
                    inc_expr,
                    work_dir=cur_wdir,
                    subshell_cache=subshell_cache,
                    scope_key=scope_key,
                )
                for clean_item in _split_file_items(resolved_inc, is_dyn):
                    _expand_include(
                        cur_wdir,
                        clean_item,
                        root_dir=cur_wdir,
                        bundle_label=bundle_label if is_external else None,
                    )
                    entries.append(("file", clean_item, cond_expr, list(cur_chain)))
            elif line == "cmd" or line.startswith("cmd "):
                cmd_str = line[len("cmd") :].strip()
                if cmd_str:
                    _ensure_root_spec_trusted(root_spec_file, trust_state, f"command {cmd_str!r}{origin_s}", prog)
                    if not prepass_only:
                        entries.append(("cmd", cmd_str, cond_expr, list(cur_chain)))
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
                eff_vmap = {**active_vars, **vmap, **caller_vars}
                var_tokens = [f"{k}={v}" for k, v in eff_vmap.items()]
                for tgt in targets:
                    new_tgt = _qualify_nested_target(tgt, eff_spec_dir, cur_bdir, default_pkg, pkg_dir, prog, kind="rule")
                    single_line = shlex.join(["rule", new_tgt, *var_tokens])
                    entries.append(("directive", single_line, cond_expr, list(cur_chain)))
            elif line == "bundle" or line.startswith("bundle "):
                parts = shlex.split(line)
                target, _excls, vmap = _parse_directive_tokens(parts[1:], prog)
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
                    comb_cond = " and ".join(c for c in (cond_expr, sub_cond) if c) or None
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
            elif line == "prompt" or line.startswith("prompt "):
                p_str = line[len("prompt") :].strip()
                if p_str and not prepass_only:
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


def _open_progress_tty(tty_path: str | Path = "/dev/tty"):
    """Open the controlling terminal for live cmd progress, or fallback to interactive stderr."""
    stderr_tty = False
    try:
        stderr_tty = bool(sys.stderr and sys.stderr.isatty())
    except Exception:
        stderr_tty = False
    if not stderr_tty and str(tty_path) == "/dev/tty":
        return None, False
    if stderr_tty and str(tty_path) == "/dev/tty":
        try:
            sys.stderr.fileno()
        except (AttributeError, OSError, ValueError):
            return sys.stderr, False
    try:
        stream = open(tty_path, "w", encoding="utf-8", errors="replace")
        if str(tty_path) == "/dev/tty":
            try:
                if not stream.isatty():
                    stream.close()
                    return (sys.stderr, False) if stderr_tty else (None, False)
            except Exception:
                stream.close()
                return (sys.stderr, False) if stderr_tty else (None, False)
        return stream, True
    except OSError:
        if stderr_tty:
            return sys.stderr, False
        return None, False


def _format_cmd_progress(cmd_str: str, max_len: int = 72) -> str:
    single = " ".join(cmd_str.strip().split())
    if len(single) > max_len:
        single = single[: max_len - 3] + "..."
    return f"{prog_name()}: $ {single}"


def _write_tty_progress(stream, text: str) -> None:
    if stream is None:
        return
    no_color = bool(os.environ.get("NO_COLOR", "").strip()) or os.environ.get("TERM", "") == "dumb"
    try:
        if no_color:
            stream.write(f"{text}\n")
        else:
            stream.write(f"\033[2m{text}\033[0m\n")
        stream.flush()
    except OSError:
        pass


def _run_spec_command(
    cmd_str: str,
    cwd: Path,
    *,
    show_progress: bool = False,
    tty_path: str | Path = "/dev/tty",
) -> tuple[int, str, int]:
    t0 = time.monotonic()
    prog = prog_name()
    self_dir = str(Path(__file__).resolve().parent)
    progress_stream = None
    close_stream = False
    if show_progress:
        progress_stream, close_stream = _open_progress_tty(tty_path)
        if progress_stream is not None:
            _write_tty_progress(progress_stream, _format_cmd_progress(cmd_str))
    try:
        if not _has_unsafe_shell_syntax(cmd_str) and re.match(rf"^(?:{re.escape(prog)}|context)\s+--tree(?:\s+.*)?$", cmd_str):
            try:
                parts = shlex.split(cmd_str)[2:]
                out = _tree_from_args(parts, default_dir=cwd).rstrip()
                elapsed_ms = max(0, int(round((time.monotonic() - t0) * 1000)))
                return 0, out, elapsed_ms
            except SystemExit as exc:
                elapsed_ms = max(0, int(round((time.monotonic() - t0) * 1000)))
                return 1, str(exc), elapsed_ms

        shell_bin = os.environ.get("CONTEXT_BUNDLE_SHELL", "").strip() or "bash"
        env = {**os.environ, "PYTHONUTF8": "1"}
        env["PATH"] = f"{self_dir}{os.pathsep}{Path.home() / '.local/bin'}{os.pathsep}{env.get('PATH', '')}"
        stderr_fd: int | None = None
        if progress_stream is not None:
            try:
                fd = progress_stream.fileno()
                if isinstance(fd, int) and fd >= 0:
                    stderr_fd = fd
            except (AttributeError, OSError, ValueError):
                stderr_fd = None
        try:
            r = subprocess.run(
                [shell_bin, "-c", cmd_str],
                cwd=str(cwd),
                stdout=subprocess.PIPE,
                stderr=stderr_fd if stderr_fd is not None else subprocess.PIPE,
                env=env,
                check=False,
            )
            elapsed_ms = max(0, int(round((time.monotonic() - t0) * 1000)))
            out_text = (r.stdout or b"").decode("utf-8", errors="replace").rstrip()
            err_raw = (r.stderr or b"").decode("utf-8", errors="replace")
            if progress_stream is not None and stderr_fd is None and err_raw:
                try:
                    progress_stream.write(err_raw)
                    progress_stream.flush()
                except OSError:
                    pass
            if r.returncode != 0 and not out_text and err_raw.rstrip():
                out_text = err_raw.rstrip()
            return r.returncode, out_text, elapsed_ms
        except OSError as exc:
            elapsed_ms = max(0, int(round((time.monotonic() - t0) * 1000)))
            return 1, f"[error running {cmd_str!r}: {exc}]", elapsed_ms
    finally:
        if progress_stream is not None and close_stream:
            try:
                progress_stream.close()
            except OSError:
                pass


def _run_cmd(
    cmd_str: str,
    cwd: Path,
    *,
    show_progress: bool = True,
    tty_path: str | Path = "/dev/tty",
) -> tuple[int, str, int]:
    return _run_spec_command(cmd_str, cwd, show_progress=show_progress, tty_path=tty_path)


def _compiled_block_of(path: Path) -> CompiledBlock | None:
    return parse_compiled_block(path.read_text(encoding="utf-8", errors="replace"), label=path.name)


def _spec_source_text(spec_file: Path) -> str:
    """Root spec text: the compiled block's spec section, or the whole file."""
    text = spec_file.read_text(encoding="utf-8", errors="replace")
    block = parse_compiled_block(text, label=spec_file.name)
    return block.spec_text if block is not None else text


def _spec_trust_bytes(spec_file: Path) -> bytes:
    """Bytes hashed for trust: only the compiled block when present, so user edits keep trust."""
    raw = spec_file.read_bytes()
    digest = compiled_block_digest(raw.decode("utf-8", errors="replace"), label=spec_file.name)
    return digest.encode("ascii") if digest is not None else raw


def _resolve_spec_path(wdir: Path, spec_path: Path, prog: str) -> Path:
    cand = spec_path.expanduser()
    cand = cand if cand.is_absolute() else wdir / cand
    if not cand.is_file():
        sys.stderr.write(f"{prog}: bundle source not found: {spec_path}\n")
        raise SystemExit(2)
    return cand.resolve()


def _default_spec_file(wdir: Path) -> tuple[Path, CompiledBlock | None] | None:
    """Compiled AGENTS.md block when present in wdir, else .context.bundle, else None."""
    agents_md = wdir / AGENTS_MD_NAME
    if agents_md.is_file():
        block = _compiled_block_of(agents_md)
        if block is not None:
            return agents_md.resolve(), block
    spec = find_spec_file(wdir)
    return (spec, None) if spec is not None else None


def _stale_compiled_notes(spec_file: Path, block: CompiledBlock, prog: str) -> list[str]:
    source = block.attrs.get("source", "")
    recorded = block.attrs.get("sha256", "")
    src_path = spec_file.parent / source
    if (
        not source
        or not recorded
        or not src_path.is_file()
        or not _is_within_root(src_path, spec_file.parent)
        or file_sha256(src_path) == recorded
    ):
        return []
    return [f"compiled {spec_file.name} block is stale relative to {source} (run '{prog} --compile')"]


def _select_spec_source(
    wdir: Path,
    spec_path: Path | None,
    prog: str,
) -> tuple[Path, CompiledBlock | None, list[str]]:
    """Pick the root bundle source: -f FILE, else compiled AGENTS.md, else .context.bundle."""
    if spec_path is not None:
        spec_file = _resolve_spec_path(wdir, spec_path, prog)
        block = _compiled_block_of(spec_file)
    else:
        found = _default_spec_file(wdir)
        if found is None:
            sys.stderr.write(
                f"{prog}: {SPEC_FILE_NAME} not found in {wdir} "
                f"(run '{prog} --init' to create a starter template)\n"
            )
            raise SystemExit(2)
        spec_file, block = found
    notes = _stale_compiled_notes(spec_file, block, prog) if block is not None else []
    return spec_file, block, notes


def _open_compiled_overlay(block: CompiledBlock | None) -> tempfile.TemporaryDirectory[str] | None:
    """Materialize embedded packages and resolve remote packages strictly from them."""
    if block is None:
        return None
    tmp = tempfile.TemporaryDirectory(prefix="context-compiled-")
    try:
        materialize_packages(block, Path(tmp.name))
    except BaseException:
        tmp.cleanup()
        raise
    set_package_overlay(Path(tmp.name))
    return tmp


def _close_compiled_overlay(tmp: tempfile.TemporaryDirectory[str] | None) -> None:
    set_package_overlay(None)
    if tmp is not None:
        tmp.cleanup()


def build_bundle(
    work_dir: Path | None = None,
    extra_files: list[str] | None = None,
    prompt_text: str | None = None,
    refresh: bool = False,
    verbose: bool = False,
    cli_vars: dict[str, str] | None = None,
    raw_argv: list[str] | None = None,
    piped: bool = False,
    records: list[dict[str, object]] | None = None,
    plain: bool = False,
    spec_text: str | None = None,
    upstream: PipedInput | None = None,
    spec_path: Path | None = None,
    cli_bundles: list[str] | None = None,
) -> tuple[str, list[str]]:
    prog = prog_name()
    if work_dir is not None:
        resolved_wdir = work_dir.resolve()
        if not resolved_wdir.exists():
            sys.stderr.write(f"{prog}: directory not found: {work_dir}\n")
            raise SystemExit(2)
        if not resolved_wdir.is_dir():
            sys.stderr.write(f"{prog}: not a directory: {work_dir}\n")
            raise SystemExit(2)
        wdir = resolved_wdir
    else:
        wdir = Path.cwd().resolve()
    block: CompiledBlock | None = None
    spec_file: Path | None = None
    notes: list[str] = []
    cli_bundle_lines = "\n".join(f"bundle {shlex.quote(t)}" for t in (cli_bundles or []))
    cli_spec_text: str | None = None
    if spec_text is not None:
        spec_source = spec_text
        if cli_bundle_lines:
            cli_spec_text = cli_bundle_lines
    elif cli_bundles and spec_path is None:
        spec_source = cli_bundle_lines
    else:
        spec_file, block, notes = _select_spec_source(wdir, spec_path, prog)
        spec_source = block.spec_text if block is not None else spec_file.read_text(encoding="utf-8")
        if cli_bundle_lines:
            cli_spec_text = cli_bundle_lines
    overlay = _open_compiled_overlay(block)
    try:
        return _assemble_bundle(
            wdir,
            spec_file,
            spec_source,
            notes,
            extra_files=extra_files,
            prompt_text=prompt_text,
            refresh=refresh,
            verbose=verbose,
            cli_vars=cli_vars,
            raw_argv=raw_argv,
            piped=piped,
            records=records,
            plain=plain,
            upstream=upstream,
            cli_spec_text=cli_spec_text,
        )
    finally:
        _close_compiled_overlay(overlay)


def _assemble_bundle(
    wdir: Path,
    spec_file: Path | None,
    spec_source: str,
    notes: list[str],
    extra_files: list[str] | None,
    prompt_text: str | None,
    refresh: bool,
    verbose: bool,
    cli_vars: dict[str, str] | None,
    raw_argv: list[str] | None,
    piped: bool,
    records: list[dict[str, object]] | None,
    plain: bool,
    upstream: PipedInput | None,
    cli_spec_text: str | None = None,
) -> tuple[str, list[str]]:
    prog = prog_name()
    spec_dir = spec_file.parent if spec_file is not None else wdir
    spec_label = SPEC_FILE_NAME
    root_bundles = [(str(spec_file.resolve()), spec_label)] if spec_file is not None else []
    effective_cli_vars: dict[str, str] = dict(cli_vars or {})
    external_chains: dict[tuple[str, ...], str] = {}
    session_vars: dict[str, str] = dict(effective_cli_vars)
    resolved_vars: dict[str, str] = {}
    root_trust_state: dict[str, object] = {"trusted": spec_file is None}
    runtime_state: dict[str, object] = {"wdir": wdir}
    entries = parse_spec(
        spec_source,
        work_dir=wdir,
        cli_vars=effective_cli_vars,
        refresh=refresh,
        resolved_vars=resolved_vars,
        piped=piped,
        chain=[spec_label] if spec_file is not None else None,
        active_bundles=root_bundles,
        external_chains=external_chains,
        session_vars=session_vars,
        root_spec_file=spec_file,
        root_trust_state=root_trust_state,
        spec_dir=spec_dir,
        runtime_state=runtime_state,
        cli_spec_text=cli_spec_text,
    )
    wdir = runtime_state["wdir"]  # type: ignore[assignment]
    session_vars.update(resolved_vars)
    boundary = secrets.token_hex(16)
    fragment_boundary = None if plain else boundary
    section_blocks: list[str] = []
    rt_warnings: list[str] = runtime_state.get("warnings", [])  # type: ignore[assignment]
    warnings: list[str] = [*notes, *rt_warnings]
    pending_rules: list[tuple[str, str, str, list[str]]] = []
    middle_items: list[tuple[str, object]] = []
    spec_prompts: list[tuple[str, list[str]]] = []
    spec_exports: list[str] = []
    spec_mounts: list[str] = []
    spec_headers: dict[str, str] = {}
    up_groups: dict[str, list[tuple[dict[str, object], str]]] = {
        "rules": [],
        "cmds": [],
        "files": [],
        "prompts": [],
    }
    rule_vars = {
        **builtin_vars(wdir, piped=piped, spec_dir=spec_dir),
        **session_vars,
    }

    def normalize_rule_body(raw_body: str, name: str) -> str:
        return _render_rule_vars(_parse_md_text(raw_body, name)[1], rule_vars).strip()

    upstream_rule_bodies: dict[str, str] = {}
    upstream_rule_entries: list[tuple[str, str, str, list[str]]] = []
    claimed_upstream_rules: set[str] = set()

    if upstream is not None:
        warnings.extend(upstream.warnings)
        up_groups, unknown_kinds = group_fragments(upstream.fragments)
        for unknown in unknown_kinds:
            warnings.append(f"ignored upstream fragment of unknown kind: {unknown}")
        for up_meta, up_body in up_groups["rules"]:
            up_uid = str(up_meta.get("id") or "")
            if not up_uid:
                warnings.append("ignored upstream rule fragment without id")
                continue
            if up_uid not in upstream_rule_bodies:
                upstream_rule_bodies[up_uid] = up_body
            up_rendered = normalize_rule_body(up_body, up_uid)
            if up_rendered:
                upstream_rule_entries.append((up_uid, f"# [upstream rule {up_uid}]", up_rendered, meta_chain(up_meta)))
        for up_meta, up_content in up_groups["cmds"]:
            middle_items.append(("up_cmd", (dict(up_meta), up_content)))
        for up_meta, up_content in up_groups["files"]:
            middle_items.append(("span", span_from_fragment(up_meta, up_content, wdir)))

    for kind, val, _cond_expr, _entry_chain in entries:
        if kind == "export" and val not in spec_exports:
            spec_exports.append(val)
        elif kind == "mount" and val not in spec_mounts:
            spec_mounts.append(val)
        elif kind == "header":
            hk, hv = val.split("\0", 1)
            if hk in spec_headers:
                del spec_headers[hk]
            spec_headers[hk] = hv

    dynamic_vars: set[str] = {
        "role",
        "task",
        "title",
        ".piped",
        *effective_cli_vars.keys(),
        *resolved_vars.keys(),
        *spec_exports,
        *(upstream.vars.keys() if upstream is not None else ()),
    } - {".os", ".vcs", ".workdir", ".dir"}

    spec_rules: list[tuple[str, str, str, list[str]]] = []
    rule_invariance: dict[str, bool] = {}

    for kind, val, cond_expr, entry_chain in entries:
        if kind == "directive":
            parts = shlex.split(val)
            d_kind = parts[0]
            target, excls, vmap = _parse_directive_tokens(parts[1:], prog)
            base_trace = f"if {cond_expr} {d_kind} {target}" if cond_expr else f"{d_kind} {target}"
            trace_chain = [b for b in entry_chain if b != SPEC_FILE_NAME]
            trace_prefix = [*(f"bundle {b}" for b in trace_chain), base_trace]
            merged_vmap = {**rule_vars, **session_vars, **vmap}
            spec_rules.extend(
                collect_directive_items(
                    d_kind,
                    target,
                    excludes=excls,
                    cli_vars=merged_vmap,
                    work_dir=spec_dir,
                    refresh=refresh,
                    trace_prefix=trace_prefix,
                    piped=piped,
                    chain=entry_chain,
                    cond_expr=cond_expr,
                    dynamic_vars=dynamic_vars,
                    rule_invariance=rule_invariance,
                    upstream_rules=upstream_rule_bodies,
                    claimed_upstream_rules=claimed_upstream_rules,
                )
            )
        elif kind == "cmd":
            middle_items.append(("cmd", (val, list(entry_chain))))
        elif kind in ("export", "workdir", "mount", "header"):
            pass
        elif kind == "file":
            clean = val.strip()
            if not clean:
                continue
            ext_label = external_chains.get(tuple(entry_chain))
            slices = _expand_include(
                wdir,
                clean,
                root_dir=wdir,
                bundle_label=ext_label,
            )
            for p, start, end in slices:
                span_item = read_span(p, display_path(p, wdir), start, end, entry_chain)
                if span_item is not None:
                    middle_items.append(("span", span_item))
        elif kind == "prompt":
            spec_prompts.append((val, entry_chain))

    for extra in extra_files or []:
        clean = extra.strip()
        if not clean:
            continue
        slices = _expand_include(wdir, clean)
        if not slices:
            warnings.append(f"missing file: {clean}")
            continue
        for p, start, end in slices:
            span_item = read_span(p, display_path(p, wdir), start, end, [])
            if span_item is not None:
                middle_items.append(("span", span_item))

    spec_rules = [
        r for r in spec_rules
        if r[0] not in (EMBEDDED_RULE_ID, EMBEDDED_RULE_NAME)
    ]
    layer1_rules: list[tuple[str, str, str, list[str]]] = []
    layer2_rules: list[tuple[str, str, str, list[str]]] = []
    seen_spec_uids: set[str] = set()
    for r_item in spec_rules:
        r_uid = r_item[0]
        if r_uid in seen_spec_uids:
            continue
        seen_spec_uids.add(r_uid)
        if rule_invariance.get(r_uid, True):
            layer1_rules.append(r_item)
        else:
            layer2_rules.append(r_item)

    embedded = normalize_rule_body(embedded_rule_text(), EMBEDDED_RULE_ID)
    if embedded:
        layer1_rules.append(
            (EMBEDDED_RULE_ID, f"# [embedded rule {EMBEDDED_RULE_ID}]", embedded, [PRODUCER_NAME])
        )

    for up_item in upstream_rule_entries:
        up_uid = up_item[0]
        if up_uid in (EMBEDDED_RULE_ID, EMBEDDED_RULE_NAME):
            continue
        if up_uid in claimed_upstream_rules or up_uid in seen_spec_uids:
            continue
        layer2_rules.append(up_item)

    pending_rules = [*layer1_rules, *layer2_rules]

    if pending_rules:
        formatted = format_collected_rules(pending_rules, verbose=verbose, boundary=fragment_boundary).strip()
        if formatted:
            section_blocks.append(f"{RULES_HEADER}\n{formatted}\n")
            if records is not None:
                seen_rule_uids: set[str] = set()
                for r_uid, _r_prov, _r_body, r_chain in pending_rules:
                    if r_uid in seen_rule_uids:
                        continue
                    seen_rule_uids.add(r_uid)
                    records.append(
                        {
                            "kind": "rule",
                            "id": r_uid,
                            "chain": list(r_chain),
                        }
                    )

    raw_spans: list[IncludeSpan] = [item[1] for item in middle_items if item[0] == "span"]  # type: ignore[misc]
    merged_span_list = merge_spans(raw_spans)
    merged_by_id = {id(s): s for s in merged_span_list}
    # Map each first-occurrence key/range position to the surviving merged span
    surviving_spans = list(merged_span_list)
    used_merged: set[int] = set()

    for m_kind, m_payload in middle_items:
        if m_kind == "up_cmd":
            up_meta, up_content = m_payload  # type: ignore[misc]
            wrapped_up = wrap_bundle_fragment(fragment_boundary, dict(up_meta), up_content)
            section_blocks.append(f"{wrapped_up}\n")
            if records is not None:
                records.append(dict(up_meta))
        elif m_kind == "cmd":
            cmd_val, cmd_chain = m_payload  # type: ignore[misc]
            rc, out, elapsed_ms = _run_cmd(cmd_val, wdir)
            if rc != 0:
                warnings.append(f"command exited {rc}: {cmd_val}")
            cmd_meta: dict[str, object] = {
                "kind": "cmd",
                "name": cmd_val,
                "chain": list(cmd_chain),
                "rc": rc,
                "ms": elapsed_ms,
            }
            wrapped_cmd = wrap_bundle_fragment(fragment_boundary, cmd_meta, f"===== $ {cmd_val} =====\n{out}")
            section_blocks.append(f"{wrapped_cmd}\n")
            if records is not None:
                records.append(cmd_meta)
        elif m_kind == "span":
            orig_span: IncludeSpan = m_payload  # type: ignore[assignment]
            chosen: IncludeSpan | None = None
            if id(orig_span) in merged_by_id and id(orig_span) not in used_merged:
                chosen = orig_span
            else:
                for cand in surviving_spans:
                    if id(cand) not in used_merged and cand.key == orig_span.key:
                        if cand.whole_text is not None or (
                            orig_span.start is not None
                            and orig_span.end is not None
                            and cand.start is not None
                            and cand.end is not None
                            and cand.start <= orig_span.end
                            and orig_span.start <= cand.end
                        ):
                            chosen = cand
                            break
            if chosen is None:
                continue
            used_merged.add(id(chosen))
            inc_meta, inc_text = render_span(chosen)
            wrapped_inc = wrap_bundle_fragment(fragment_boundary, inc_meta, inc_text)
            section_blocks.append(f"{wrapped_inc}\n")
            if records is not None:
                records.append(inc_meta)

    all_prompt_items = [*spec_prompts]
    if prompt_text and prompt_text.strip():
        all_prompt_items.append((prompt_text.strip(), []))
    prompt_frags: list[tuple[dict[str, object], str]] = [
        (dict(m), strip_section_header(c, PROMPT_HEADER)) for m, c in up_groups["prompts"]
    ]
    n_upstream_prompts = len(prompt_frags)
    if all_prompt_items:
        first_chain = all_prompt_items[0][1]
        shared_chain = list(first_chain) if all(p_chain == first_chain for _p_text, p_chain in all_prompt_items) else []
        prompt_meta: dict[str, object] = {
            "kind": "prompt",
            "chain": shared_chain,
        }
        prompt_frags.append((prompt_meta, "\n\n".join(text for text, _ in all_prompt_items)))
    if prompt_frags:
        wrapped_parts = [
            wrap_bundle_fragment(fragment_boundary, meta, f"{PROMPT_HEADER}\n{body}" if idx == 0 else body)
            for idx, (meta, body) in enumerate(prompt_frags)
        ]
        section_blocks.append(("\n" if fragment_boundary else "\n\n").join(wrapped_parts) + "\n")
        if records is not None:
            for meta, _body in prompt_frags[:n_upstream_prompts]:
                records.append(dict(meta))
            for _p_text, p_chain in all_prompt_items:
                records.append(
                    {
                        "kind": "prompt",
                        "chain": list(p_chain),
                    }
                )

    header_lines: list[str] = []
    if not plain:
        cmd_line = _sanitize_header_value(shlex.join([prog, *raw_argv]) if raw_argv else prog)
        if upstream is not None and upstream.command:
            cmd_line = f"{_sanitize_header_value(upstream.command)} | {cmd_line}"
        header_lines.extend(
            [
                f"Bundle-Command: {cmd_line}",
                f"Bundle-Name: {PRODUCER_NAME}",
                f"Bundle-Boundary: {boundary}",
                f"Bundle-Protocol: {PROTOCOL_VERSION}",
                f"Bundle-Workdir: {_sanitize_header_value(str(wdir))}",
            ]
        )
        if spec_mounts:
            header_lines.append(
                f"Bundle-Mount: {_sanitize_header_value(', '.join(spec_mounts))}"
            )
        for hk, hv in spec_headers.items():
            if hk.startswith("Bundle-"):
                clean_hv = _sanitize_header_value(hv)
                if clean_hv:
                    header_lines.append(f"{hk}: {clean_hv}")
    context_headers: dict[str, str] = {}
    for exp_key in spec_exports:
        val = _sanitize_header_value(session_vars.get(exp_key, ""))
        if val != "":
            hdr_key = _normalize_header_name(exp_key)
            context_headers[hdr_key] = val
    for hk, hv in spec_headers.items():
        if not hk.startswith("Bundle-"):
            clean_hv = _sanitize_header_value(hv)
            if clean_hv:
                if hk in context_headers:
                    del context_headers[hk]
                context_headers[hk] = clean_hv
    for hk, hv in context_headers.items():
        header_lines.append(f"{hk}: {hv}")
    blocks: list[str] = []
    if header_lines:
        blocks.append("\n".join(header_lines) + "\n")
    blocks.extend(section_blocks)
    return "\n".join(blocks), warnings


def _stdin_is_fifo() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def cmd_bundle(
    argv: list[str],
    bundle_target: str | None = None,
    raw_argv: list[str] | None = None,
) -> int:
    prog = prog_name()
    work_dir: Path | None = None
    prompt_parts: list[str] = []
    extra_files: list[str] = []
    cli_vars: dict[str, str] = env_vars(prog)
    refresh = False
    verbose = False
    plain = env_plain()
    spec_path: Path | None = None
    bundle_targets: list[str] = [bundle_target] if bundle_target is not None else []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--refresh":
            refresh = True
            i += 1
        elif a in ("-v", "--verbose"):
            verbose = True
            i += 1
        elif a == "--plain":
            plain = True
            i += 1
        elif a in ("-b", "--bundle"):
            if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                raise SystemExit(
                    f"{prog}: usage: {prog} --bundle <target> [-b|--bundle <target> ...] "
                    f"[-f FILE] [k=v] [-C DIR] [-p TEXT] [--plain] [-v] [--refresh]"
                )
            bundle_targets.append(argv[i + 1])
            i += 2
        elif a in ("-p", "--prompt"):
            if i + 1 >= len(argv):
                raise SystemExit(f"{prog}: {a} requires an argument")
            prompt_parts.append(argv[i + 1])
            i += 2
        elif a in ("-f", "--file"):
            if i + 1 >= len(argv):
                raise SystemExit(f"{prog}: {a} requires a file path")
            spec_path = Path(argv[i + 1])
            i += 2
        elif a in ("-C", "--dir"):
            if i + 1 >= len(argv):
                raise SystemExit(f"{prog}: {a} requires a directory path")
            work_dir = Path(argv[i + 1]).expanduser()
            i += 2
        elif a.startswith("-"):
            raise SystemExit(f"{prog}: unknown option: {a}")
        elif "=" in a and re.fullmatch(rf"{VAR_NAME_PATTERN}=.*", a, flags=re.DOTALL) and not Path(a).exists():
            k, v = a.split("=", 1)
            cli_vars[k.strip()] = v.strip()
            i += 1
        else:
            extra_files.append(a)
            i += 1

    piped_workdir: str | None = None
    has_piped_prompt = False
    upstream: PipedInput | None = None
    if not sys.stdin.isatty():
        try:
            piped_raw = sys.stdin.read()
        except Exception:
            piped_raw = ""
        if not piped_raw.strip() and _stdin_is_fifo():
            sys.stderr.write(f"{prog}: empty piped input on stdin (upstream command failed?)\n")
            return 2
        if piped_raw.strip():
            upstream = parse_stdin_pipe(piped_raw)
            piped_workdir = upstream.workdir
            for ik, iv in upstream.vars.items():
                if not cli_vars.get(ik):
                    cli_vars[ik] = iv
            has_piped_prompt = upstream.has_prompt
            if upstream.prompt:
                prompt_parts.insert(0, upstream.prompt)

    if work_dir is None and piped_workdir is not None:
        if not piped_workdir:
            sys.stderr.write(f"{prog}: empty Workdir in piped input\n")
            return 2
        work_dir = Path(piped_workdir).expanduser()

    prompt_text = "\n\n".join(prompt_parts) if prompt_parts else None
    body, warnings = build_bundle(
        work_dir=work_dir,
        extra_files=extra_files,
        prompt_text=prompt_text,
        refresh=refresh,
        verbose=verbose,
        cli_vars=cli_vars,
        raw_argv=raw_argv if raw_argv is not None else argv,
        piped=has_piped_prompt,
        plain=plain,
        upstream=upstream,
        spec_path=spec_path,
        cli_bundles=bundle_targets or None,
    )
    for w in warnings:
        sys.stderr.write(f"{prog}: warning: {w}\n")
    sys.stdout.write(body)
    return 0
