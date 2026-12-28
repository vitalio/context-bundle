from __future__ import annotations

import json
import os
import re
import shlex
import sys
import textwrap
from pathlib import Path

from src.header import (
    EMBEDDED_RULE_BUNDLE,
    EMBEDDED_RULE_CONTEXT,
    HELP_GAP,
    HELP_INDENT,
    HELP_MAX_LEFT,
    HELP_MAX_WIDTH,
    HELP_PROSE_WIDTH,
    HELP_SECTIONS,
    HELP_USAGE,
    VAR_NAME_PATTERN,
)

def prog_name() -> str:
    raw = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "context"
    for suf in (".py",):
        if raw.lower().endswith(suf) and len(raw) > len(suf):
            raw = raw[:-len(suf)]
            break
    return raw or "context"


def cache_dir_path() -> Path:
    env_c = os.environ.get("CONTEXT_BUNDLE_CACHE_DIR")
    if env_c:
        return Path(env_c).expanduser()
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".cache")
    return base / "context-bundle"


STATE_DIR_ENV = "CONTEXT_BUNDLE_STATE_DIR"


def state_dir_path(strict: bool = True) -> Path:
    """Resolve the state directory: override > $XDG_STATE_HOME > ~/.local/state.

    A relative override raises SystemExit when ``strict`` (store access);
    non-strict callers (help rendering) get the unvalidated path.
    """
    override = os.environ.get(STATE_DIR_ENV, "").strip()
    if override:
        path = Path(override).expanduser()
        if strict and not path.is_absolute():
            raise SystemExit(
                f"{prog_name()}: {STATE_DIR_ENV} must be an absolute path, got {override!r}"
            )
        return path
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "state")
    return base / "context-bundle"


def trust_file_path(strict: bool = True) -> Path:
    return state_dir_path(strict) / "trusted.json"


def render_help_section(title: str, rows, col: int | None = None) -> str:
    max_col = HELP_INDENT + HELP_MAX_LEFT + HELP_GAP
    if col is None:
        max_left = max((min(len(left), HELP_MAX_LEFT) for left, _ in rows), default=0)
        col = HELP_INDENT + max_left + HELP_GAP
    else:
        col = min(col, max_col)
    width = max(min(HELP_PROSE_WIDTH, HELP_MAX_WIDTH - col), 20)
    max_inline_left = col - HELP_INDENT - HELP_GAP
    left_wrap_width = max(HELP_MAX_WIDTH - HELP_INDENT, 20)
    lines = [title]
    for left, right in rows:
        wrapped = textwrap.wrap(right, width=width, break_long_words=True, break_on_hyphens=False) or [""]
        if len(left) <= max_inline_left:
            lines.append(" " * HELP_INDENT + left.ljust(col - HELP_INDENT) + wrapped[0])
            lines.extend(" " * col + part for part in wrapped[1:])
        else:
            left_lines = textwrap.wrap(
                left,
                width=left_wrap_width,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [left]
            lines.extend(" " * HELP_INDENT + lpart for lpart in left_lines)
            lines.extend(" " * col + part for part in wrapped)
    return "\n".join(lines)


def usage_text() -> str:
    fields = {
        "prog": prog_name(),
        "cache_dir": cache_dir_path(),
        "trust_file": trust_file_path(strict=False),
    }
    usage_wrap_width = max(HELP_MAX_WIDTH - HELP_INDENT, 20)
    usage_lines = ["Usage:"]
    for tmpl in HELP_USAGE:
        rendered = tmpl.format(**fields)
        if len(rendered) <= usage_wrap_width:
            usage_lines.append(" " * HELP_INDENT + rendered)
        else:
            wrapped_u = textwrap.wrap(
                rendered,
                width=usage_wrap_width,
                subsequent_indent=" " * HELP_INDENT,
                break_long_words=True,
                break_on_hyphens=False,
            )
            usage_lines.extend(" " * HELP_INDENT + part for part in wrapped_u)
    sections = [
        (title, [(left.format(**fields), right.format(**fields)) for left, right in rows])
        for title, rows in HELP_SECTIONS
    ]
    shared_col = (
        HELP_INDENT
        + max(min(len(left), HELP_MAX_LEFT) for _, rows in sections for left, _ in rows)
        + HELP_GAP
    )
    blocks = ["\n".join(usage_lines)]
    blocks.extend(render_help_section(title, rows, col=shared_col) for title, rows in sections)
    return "\n\n".join(blocks) + "\n"


def embedded_rule_text() -> str:
    if EMBEDDED_RULE_CONTEXT:
        raw = EMBEDDED_RULE_CONTEXT
    else:
        src_rule = Path(__file__).resolve().parent.parent / "agents" / "context.md"
        if not src_rule.is_file():
            raise SystemExit(f"{prog_name()}: embedded rule not found: {src_rule}")
        raw = src_rule.read_text(encoding="utf-8")
    return raw.replace("{{cmd:context}}", f"{{{{cmd:{prog_name()}}}}}")


def embedded_bundle_rule_text() -> str:
    if EMBEDDED_RULE_BUNDLE:
        raw = EMBEDDED_RULE_BUNDLE
    else:
        src_rule = Path(__file__).resolve().parent.parent / "agents" / "bundle.md"
        if not src_rule.is_file():
            raise SystemExit(f"{prog_name()}: embedded rule not found: {src_rule}")
        raw = src_rule.read_text(encoding="utf-8")
    return raw.replace("{{cmd:context}}", f"{{{{cmd:{prog_name()}}}}}")


VAR_NAME_RE = re.compile(VAR_NAME_PATTERN)


RULE_VAR_RE = re.compile(rf"\{{{{({VAR_NAME_PATTERN})(?::([^{{}}]*))?\}}}}")


def _render_rule_vars(text: str, vars_map: dict[str, str]) -> str:
    return RULE_VAR_RE.sub(lambda m: vars_map.get(m.group(1), m.group(2) or ""), text)


def _detect_os_name() -> str:
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _detect_vcs_name(work_dir: Path | None = None) -> str:
    wdir = (work_dir if work_dir is not None else Path.cwd()).resolve()
    cur = wdir
    while True:
        if (cur / ".git").exists():
            return "git"
        if (cur / "CVS").is_dir():
            return "cvs"
        if cur.parent == cur:
            break
        cur = cur.parent
    return ""


def builtin_vars(
    work_dir: Path | None = None,
    piped: bool = False,
    spec_dir: Path | None = None,
) -> dict[str, str]:
    wdir = (work_dir if work_dir is not None else Path.cwd()).resolve()
    sdir = (spec_dir if spec_dir is not None else wdir).resolve()
    return {
        ".os": _detect_os_name(),
        ".vcs": _detect_vcs_name(wdir),
        ".piped": "1" if piped else "",
        ".workdir": str(wdir),
        ".dir": str(sdir),
    }


def env_vars(prog: str | None = None) -> dict[str, str]:
    raw = os.environ.get("CONTEXT_BUNDLE_VARS", "").strip()
    if not raw:
        return {}
    p = prog or prog_name()
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        raise SystemExit(f"{p}: invalid CONTEXT_BUNDLE_VARS={raw!r}: {exc}")
    out: dict[str, str] = {}
    for tok in tokens:
        if "=" not in tok:
            raise SystemExit(f"{p}: invalid entry {tok!r} in CONTEXT_BUNDLE_VARS (expected key=val)")
        k, v = tok.split("=", 1)
        k_clean = k.strip()
        if not VAR_NAME_RE.fullmatch(k_clean):
            raise SystemExit(f"{p}: invalid variable name {k_clean!r} in CONTEXT_BUNDLE_VARS")
        out[k_clean] = v.strip()
    return out


def format_bundle_part_marker(nonce: str, meta: dict[str, object]) -> str:
    payload = json.dumps(meta, ensure_ascii=False).replace("-->", "--\\u003e")
    return f"<!-- bundle:{nonce}:part {payload} -->"


def format_bundle_end_marker(nonce: str) -> str:
    return f"<!-- bundle:{nonce}:end -->"


def wrap_bundle_fragment(nonce: str | None, meta: dict[str, object], content: str) -> str:
    if not nonce:
        return content
    part_line = format_bundle_part_marker(nonce, meta)
    end_line = format_bundle_end_marker(nonce)
    if content:
        return f"{part_line}\n{content}\n{end_line}"
    return f"{part_line}\n{end_line}"
