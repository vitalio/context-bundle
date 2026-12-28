from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from src.header import AGENTS_MD_NAME, SPEC_FILE_NAME
from src.core import prog_name, trust_file_path
from src.tree import _tree_from_args
from src.packages import (
    _find_bundle_file_in_pkg,
    _is_external_bundle_source,
    _is_local_path_spec,
    _resolve_package_rel_file,
)
from src.rules_engine import _qualify_nested_target, _resolve_bundle_context
from src.agents_md import (
    _close_compiled_overlay,
    _compiled_block_of,
    _default_spec_file,
    _open_compiled_overlay,
    _resolve_spec_path,
    compiled_block_digest,
    parse_compiled_block,
)
from src.includes import _is_within_root


def _extract_subshell_command(expr: str) -> str | None:
    s = expr.strip()
    if s.startswith("$(") and s.endswith(")") and len(s) >= 3:
        return s[2:-1].strip()
    return None


def _split_directive_options_raw(
    raw_line: str,
    keyword: str,
    missing_arg_err: str,
) -> tuple[bool, str | None, str | None, str | None]:
    stripped = raw_line.strip()
    kw_len = len(keyword)
    if stripped == keyword:
        return True, None, "", None
    if stripped.startswith(keyword) and len(stripped) > kw_len and stripped[kw_len].isspace():
        return True, None, stripped[kw_len:].strip(), None
    prefix = f"{keyword}("
    if not stripped.startswith(prefix):
        return False, None, None, None
    brace_depth = 0
    close_idx = -1
    idx = len(prefix)
    n = len(stripped)
    while idx < n:
        if stripped[idx : idx + 2] == "{{":
            brace_depth += 1
            idx += 2
            continue
        if brace_depth > 0 and stripped[idx : idx + 2] == "}}":
            brace_depth -= 1
            idx += 2
            continue
        if brace_depth == 0 and stripped[idx] == ")":
            close_idx = idx
            break
        idx += 1
    if close_idx == -1:
        return True, None, None, "missing closing ')'"
    opts_raw = stripped[len(prefix) : close_idx]
    after = stripped[close_idx + 1 :]
    if not after:
        return True, opts_raw, None, missing_arg_err
    if not after[0].isspace():
        return True, opts_raw, None, "expected whitespace after ')'"
    return True, opts_raw, after.strip(), None


def _split_cmd_directive_raw(raw_line: str) -> tuple[bool, str | None, str | None, str | None]:
    return _split_directive_options_raw(raw_line, "cmd", "missing shell command after ')'")


def _extract_directive_shell_template(raw_line: str) -> tuple[str, str, str, str] | None:
    stripped = raw_line.strip()
    is_cmd, opts_raw, cmd_str, cmd_err = _split_cmd_directive_raw(stripped)
    if is_cmd:
        if cmd_err is None and cmd_str and (opts_raw is None or opts_raw.strip()):
            return ("cmd", cmd_str, f"cmd {cmd_str}", f"command {cmd_str!r}")
        return None
    if stripped.startswith("let "):
        assign = stripped[4:].strip()
        if "=" in assign:
            k, v_expr = assign.split("=", 1)
            cmd_str = _extract_subshell_command(v_expr)
            if cmd_str:
                k_clean = k.strip()
                return (
                    "let",
                    cmd_str,
                    f"let {k_clean}=$({cmd_str})",
                    f"command substitution '$({cmd_str})'",
                )
    is_file, f_opts_raw, f_arg, f_err = _split_directive_options_raw(
        stripped, "file", "missing file target after ')'"
    )
    if is_file:
        if f_err is None and f_arg and (f_opts_raw is None or f_opts_raw.strip()):
            cmd_str = _extract_subshell_command(f_arg)
            if cmd_str:
                return (
                    "file",
                    cmd_str,
                    f"file $({cmd_str})",
                    f"command substitution '$({cmd_str})'",
                )
        return None
    elif stripped == "header" or stripped.startswith("header "):
        rest = stripped[len("header") :].strip()
        if rest:
            return ("header", rest, f"header {rest}", f"'header {rest}'")
    return None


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
            shell_info = _extract_directive_shell_template(stripped)
            if shell_info is not None:
                d_kind, _inner, directive_tmpl, _reason = shell_info
                if d_kind == "header" and (in_child or is_external):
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
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str) and v}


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


def _has_stale_trust_digest(
    spec_file: Path,
    current_digest: str | None = None,
    *,
    store: dict[str, str] | None = None,
) -> bool:
    entries = store if store is not None else _load_trusted_store()
    recorded = entries.get(str(spec_file.resolve()))
    if not recorded:
        return False
    return current_digest is None or recorded != current_digest


def is_spec_trusted(
    spec_file: Path,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
    trust_state: dict[str, object] | None = None,
    *,
    store: dict[str, str] | None = None,
) -> bool:
    resolved = str(spec_file.resolve())
    entries = store if store is not None else _load_trusted_store()
    recorded = entries.get(resolved)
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


_TRUST_ORIGIN_SUFFIX_RE = re.compile(
    r"(?: \((?:local|external) bundle [^()\"'`\x24;&|<>\r\n]+\)"
    r"| in (?:local|external) bundle (?:'[^'\r\n]+'|\"[^\"\r\n]+\"))$"
)


def _truncate_trust_diagnostic(text: str, max_len: int = 110) -> str:
    raw = text.strip()
    if not raw:
        return ""
    suffix = ""
    body = raw
    m = _TRUST_ORIGIN_SUFFIX_RE.search(raw)
    if m is not None and m.start() > 0:
        body = raw[: m.start()]
        suffix = " " + " ".join(raw[m.start() :].split())
    compact_body = " ".join(body.split())
    if len(compact_body) > max_len:
        if max_len > 3:
            compact_body = compact_body[: max_len - 3].rstrip() + "..."
        else:
            compact_body = "." * max(0, max_len)
    return f"{compact_body}{suffix}"


def _format_pending_commands(
    spec_file: Path,
    fallback_reason: str,
    prog: str,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
) -> list[str]:
    if snapshot is not None:
        pending = list(snapshot[2])
    else:
        try:
            pending = list(_get_spec_trust_snapshot(spec_file, prog=prog)[2])
        except OSError:
            pending = []
    if not pending and fallback_reason:
        pending.append(fallback_reason)
    return pending


def _prompt_tty_trust(
    spec_file: Path,
    reason: str,
    prog: str,
    snapshot: tuple[set[Path], list[str], list[str], str] | None = None,
    *,
    store: dict[str, str] | None = None,
) -> bool:
    tty_override = os.environ.get("CONTEXT_BUNDLE_TTY", "").strip()
    if not tty_override and not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    tty_path = tty_override or "/dev/tty"
    try:
        snap = snapshot if snapshot is not None else _get_spec_trust_snapshot(spec_file, prog=prog)
        digest = snap[3]
        pending = _format_pending_commands(spec_file, reason, prog, snapshot=snap)
        status_note = (
            " (modified since last --trust)"
            if _has_stale_trust_digest(spec_file, digest, store=store)
            else ""
        )
        cmd_lines = "\n".join(f"  - {item}" for item in pending)
        prompt_msg = (
            f"{prog}: untrusted {spec_file}{status_note} requests permission to execute shell commands:\n"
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
    store = _load_trusted_store()
    if is_spec_trusted(spec_file, snapshot=snapshot, store=store) or _prompt_tty_trust(
        spec_file, reason, prog, snapshot=snapshot, store=store
    ):
        trust_state["trusted"] = True
        return
    pending = _format_pending_commands(spec_file, reason, prog, snapshot=snapshot)
    resolved_spec = spec_file.resolve()
    current_digest = snapshot[3] if snapshot is not None else None
    modified_note = (
        ", modified since last --trust"
        if _has_stale_trust_digest(resolved_spec, current_digest, store=store)
        else ""
    )
    compact_reason = _truncate_trust_diagnostic(reason)
    bullet_lines = "\n".join(f"  - {_truncate_trust_diagnostic(item)}" for item in pending)
    pending_block = (
        f"pending shell commands:\n{bullet_lines}\n"
        if bullet_lines
        else "pending shell commands:\n"
    )
    if resolved_spec.parent != Path.cwd().resolve():
        inspect_target = str(resolved_spec)
        trust_cmd = f"{prog} --trust -C {resolved_spec.parent}"
    else:
        inspect_target = spec_file.name
        trust_cmd = f"{prog} --trust"
    if resolved_spec.name not in (SPEC_FILE_NAME, AGENTS_MD_NAME):
        trust_cmd += f" -f {shlex.quote(str(resolved_spec))}"
    raise SystemExit(
        f"{prog}: untrusted {spec_file.name} ({resolved_spec}{modified_note}): "
        f"refusing to execute {compact_reason}\n"
        f"{pending_block}"
        f"inspect {inspect_target} and run '{trust_cmd}' to trust this file"
    )


class _TrustUsageError(Exception):
    pass


_TRUST_MODE_FLAGS = {"--revoke": "revoke", "--list": "list", "-l": "list", "--check": "check"}


def _parse_trust_args(args: list[str], prog: str) -> tuple[str, Path | None, Path | None]:
    usage_msg = (
        f"{prog}: usage: {prog} --trust [DIR] [--check | --revoke | --list] [-C DIR] [-f FILE]"
    )
    modes: set[str] = set()
    work_dir: Path | None = None
    spec_path: Path | None = None
    i = 0
    while i < len(args):
        a = args[i]
        if a in _TRUST_MODE_FLAGS:
            modes.add(_TRUST_MODE_FLAGS[a])
            i += 1
        elif a in ("-C", "--dir"):
            if i + 1 >= len(args):
                raise _TrustUsageError(f"{prog}: {a} requires a directory path")
            work_dir = Path(args[i + 1]).expanduser()
            i += 2
        elif a in ("-f", "--file"):
            if i + 1 >= len(args):
                raise _TrustUsageError(f"{prog}: {a} requires a file path")
            spec_path = Path(args[i + 1])
            i += 2
        elif not a.startswith("-") and work_dir is None:
            work_dir = Path(a).expanduser()
            i += 1
        else:
            raise _TrustUsageError(usage_msg)
    if len(modes) > 1:
        raise _TrustUsageError(usage_msg)
    return (next(iter(modes)) if modes else "trust"), work_dir, spec_path


def _trust_list(prog: str) -> int:
    tpath = trust_file_path()
    store = _load_trusted_store()
    count = len(store)
    note = (
        f"{count} {'entry' if count == 1 else 'entries'}"
        if store
        else f"no trusted {SPEC_FILE_NAME} files"
    )
    sys.stderr.write(f"{prog}: trust store {tpath} ({note})\n")
    for rpath, digest in sorted(store.items()):
        sys.stdout.write(f"{digest}  {rpath}\n")
    return 0


def _trust_check(spec_file: Path, prog: str) -> int:
    """Report trust of ``spec_file`` via exit status without prompting or writing."""
    resolved = spec_file.resolve()
    overlay = _open_compiled_overlay(_compiled_block_of(spec_file))
    try:
        snapshot = _get_spec_trust_snapshot(spec_file, prog=prog)
    except OSError as exc:
        sys.stderr.write(f"{prog}: cannot read {resolved}: {exc}\n")
        return 2
    finally:
        _close_compiled_overlay(overlay)
    _local_files, external_templates, pending_commands, digest = snapshot
    if not pending_commands and not external_templates:
        sys.stderr.write(f"{prog}: no shell commands in {resolved}\n")
        return 0
    try:
        trust_file_path()
    except SystemExit as exc:
        sys.stderr.write(f"{exc.code}\n")
        return 2
    store = _load_trusted_store()
    if is_spec_trusted(spec_file, snapshot=snapshot, store=store):
        sys.stderr.write(f"{prog}: trusted {resolved} (sha256:{digest})\n")
        return 0
    note = (
        " (modified since last --trust)"
        if _has_stale_trust_digest(resolved, digest, store=store)
        else ""
    )
    sys.stderr.write(f"{prog}: untrusted {resolved}{note}\n")
    return 1


def cmd_trust(argv: list[str] | None = None) -> int:
    prog = prog_name()
    args = list(argv or [])
    try:
        mode, work_dir, spec_path = _parse_trust_args(args, prog)
    except _TrustUsageError as exc:
        if "--check" in args:
            sys.stderr.write(f"{exc}\n")
            return 2
        raise SystemExit(str(exc))
    if mode == "list":
        return _trust_list(prog)
    wdir = (work_dir if work_dir is not None else Path.cwd()).resolve()
    found = (
        (_resolve_spec_path(wdir, spec_path, prog), None)
        if spec_path is not None
        else _default_spec_file(wdir)
    )
    spec_file = found[0] if found is not None else None
    if mode == "check":
        if spec_file is None:
            sys.stderr.write(f"{prog}: {SPEC_FILE_NAME} not found in {wdir}\n")
            return 2
        return _trust_check(spec_file, prog)
    if mode == "revoke":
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
