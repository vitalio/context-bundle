from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

from src.header import (
    AGENTS_MD_NAME,
    EMBEDDED_BUNDLE_RULE_NAME,
    EMBEDDED_RULE_NAME,
    PRODUCER_NAME,
    SPEC_FILE_NAME,
    VAR_NAME_PATTERN,
    VERSION,
)
from src.core import cache_dir_path, embedded_bundle_rule_text, embedded_rule_text, prog_name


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


def default_vars(
    work_dir: Path | None = None,
    piped: bool = False,
    spec_dir: Path | None = None,
) -> dict[str, str]:
    return builtin_vars(work_dir=work_dir, piped=piped, spec_dir=spec_dir)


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


def _split_cond_values(expected: str, tok: str, cond_expr: str, prog: str) -> set[str]:
    if "," in expected:
        raise SystemExit(
            f"{prog}: comma ',' is not supported in condition {tok!r} in 'if {cond_expr}'; "
            f"use '|' to separate values (e.g. '{tok.replace(',', '|')}')"
        )
    parts = [part.strip() for part in expected.split("|")]
    if any(not p for p in parts):
        raise SystemExit(
            f"{prog}: empty value in condition {tok!r} in 'if {cond_expr}'; "
            f"use '|' between non-empty values"
        )
    return set(parts)


def _parse_if_condition_clauses(cond_expr: str, prog: str) -> list[list[tuple[str, str, set[str]]]]:
    s = cond_expr.strip()
    if s.endswith(":"):
        raise SystemExit(f"{prog}: trailing ':' is not allowed in condition {cond_expr!r}")
    try:
        tokens = shlex.split(s)
    except ValueError as exc:
        raise SystemExit(f"{prog}: invalid condition {cond_expr!r}: {exc}")
    if not tokens:
        raise SystemExit(f"{prog}: empty if condition")
    clauses: list[list[tuple[str, str, set[str]]]] = []
    cur_clause: list[tuple[str, str, set[str]]] = []
    expect_pred = True
    last_op: str | None = None
    for tok in tokens:
        if tok in ("and", "or"):
            if expect_pred:
                raise SystemExit(
                    f"{prog}: unexpected boolean operator {tok!r} in 'if {cond_expr}'"
                )
            if tok == "or":
                clauses.append(cur_clause)
                cur_clause = []
            expect_pred = True
            last_op = tok
            continue
        if not expect_pred:
            raise SystemExit(
                f"{prog}: missing 'and' or 'or' before {tok!r} in 'if {cond_expr}'"
            )
        if "!=" in tok:
            k, expected = tok.split("!=", 1)
            k_clean = k.strip()
            if not expected.strip():
                raise SystemExit(
                    f"{prog}: empty comparison {tok!r} is not supported in 'if {cond_expr}'; "
                    f"use unary 'if {k_clean}'"
                )
            op = "!="
            allowed = _split_cond_values(expected, tok, cond_expr, prog)
        elif "=" in tok:
            k, expected = tok.split("=", 1)
            k_clean = k.strip()
            if not expected.strip():
                raise SystemExit(
                    f"{prog}: empty comparison {tok!r} is not supported in 'if {cond_expr}'; "
                    f"use unary 'if !{k_clean}'"
                )
            op = "="
            allowed = _split_cond_values(expected, tok, cond_expr, prog)
        elif tok.startswith("!"):
            k_clean = tok[1:].strip()
            op = "="
            allowed = {""}
        else:
            k_clean = tok.strip()
            op = "!="
            allowed = {""}
        if not VAR_NAME_RE.fullmatch(k_clean):
            raise SystemExit(f"{prog}: invalid variable name {k_clean!r} in condition {cond_expr!r}")
        cur_clause.append((op, k_clean, allowed))
        expect_pred = False
        last_op = None
    if expect_pred:
        raise SystemExit(
            f"{prog}: trailing boolean operator {last_op!r} in 'if {cond_expr}'"
        )
    clauses.append(cur_clause)
    return clauses


def _validate_if_condition_tokens(cond_expr: str, prog: str) -> list[tuple[str, str, set[str]]]:
    return [pred for clause in _parse_if_condition_clauses(cond_expr, prog) for pred in clause]


def eval_if_condition(cond_expr: str, vars_map: dict[str, str], prog: str | None = None) -> bool:
    p = prog or prog_name()
    for clause in _parse_if_condition_clauses(cond_expr, p):
        clause_ok = True
        for op, k, raw_allowed in clause:
            actual = vars_map.get(k, "")
            allowed = {_render_rule_vars(v, vars_map).strip() for v in raw_allowed}
            if op == "!=":
                if actual in allowed:
                    clause_ok = False
                    break
            else:
                if actual not in allowed:
                    clause_ok = False
                    break
        if clause_ok:
            return True
    return False


def _preprocess_bundle_lines(raw_text: str, prog: str) -> list[tuple[int, str]]:
    """Extract non-empty, non-comment lines with validated 4-space indentation."""
    lines_out: list[tuple[int, str]] = []
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        leading = raw_line[: len(raw_line) - len(raw_line.lstrip())]
        if "\t" in leading:
            raise SystemExit(f"{prog}: tabs are not allowed in indentation: {raw_line!r}")
        raw_indent = len(leading)
        if raw_indent % 4 != 0:
            raise SystemExit(f"{prog}: indentation must be a multiple of 4 spaces: {raw_line!r}")
        if stripped.lower() == "endif":
            raise SystemExit(f"{prog}: 'endif' is not supported; use 4-space indented blocks: {raw_line!r}")
        lines_out.append((raw_indent, stripped))
    return lines_out


def _match_cond_header(text: str, prog: str) -> tuple[str, str | None] | None:
    if text == "if" or text.startswith("if ") or text.startswith("if:"):
        cond = text[2:].strip()
        if not cond or cond == ":":
            raise SystemExit(f"{prog}: empty if condition")
        _validate_if_condition_tokens(cond, prog)
        return "if", cond
    if text in ("else if", "elif") or text.startswith("else if ") or text.startswith("elif "):
        kw = "else if" if text.startswith("else if") else "elif"
        cond = text[len(kw) :].strip()
        if not cond or cond == ":":
            raise SystemExit(f"{prog}: empty {kw} condition")
        _validate_if_condition_tokens(cond, prog)
        return "elif", cond
    if text == "else" or text.startswith("else ") or text == "else:":
        if text == "else:":
            raise SystemExit(f"{prog}: trailing ':' is not allowed in 'else'")
        rest = text[4:].strip()
        if rest:
            raise SystemExit(f"{prog}: unexpected text after 'else': {text!r}")
        return "else", None
    return None


def parse_bundle_ast(raw_text: str, prog: str | None = None) -> list[tuple[str, object]]:
    """Parse bundle text into an AST of ('line', text) and ('if_chain', branches).

    Each branch in 'if_chain' is (cond_expr_or_None, trace_cond_str, body_ast).
    """
    p = prog or prog_name()
    lines = _preprocess_bundle_lines(raw_text, p)
    n = len(lines)

    def parse_block(start_idx: int, expected_indent: int) -> tuple[list[tuple[str, object]], int]:
        stmts: list[tuple[str, object]] = []
        idx = start_idx
        while idx < n:
            indent, text = lines[idx]
            if indent < expected_indent:
                break
            if indent > expected_indent:
                raise SystemExit(f"{p}: unexpected indentation at {text!r}")
            hdr = _match_cond_header(text, p)
            if hdr is None:
                stmts.append(("line", text))
                idx += 1
                continue
            kw, cond = hdr
            if kw in ("elif", "else"):
                raise SystemExit(f"{p}: unexpected {kw!r} without matching 'if': {text!r}")
            assert cond is not None
            branches: list[tuple[str | None, str, list[tuple[str, object]]]] = []
            idx += 1
            if idx >= n or lines[idx][0] <= expected_indent:
                raise SystemExit(f"{p}: expected 4-space indented block after 'if {cond}'")
            if lines[idx][0] != expected_indent + 4:
                raise SystemExit(f"{p}: expected 4-space indented block after 'if {cond}' (got {lines[idx][0] - expected_indent} spaces)")
            body, idx = parse_block(idx, expected_indent + 4)
            if not body:
                raise SystemExit(f"{p}: empty 'if {cond}' block")
            branches.append((cond, cond, body))
            seen_else = False
            while idx < n and lines[idx][0] == expected_indent:
                next_hdr = _match_cond_header(lines[idx][1], p)
                if next_hdr is None or next_hdr[0] == "if":
                    break
                n_kw, n_cond = next_hdr
                if seen_else:
                    raise SystemExit(f"{p}: unexpected {n_kw!r} after 'else': {lines[idx][1]!r}")
                hdr_label = lines[idx][1]
                idx += 1
                if idx >= n or lines[idx][0] <= expected_indent:
                    raise SystemExit(f"{p}: expected 4-space indented block after {hdr_label!r}")
                if lines[idx][0] != expected_indent + 4:
                    raise SystemExit(f"{p}: expected 4-space indented block after {hdr_label!r}")
                b_body, idx = parse_block(idx, expected_indent + 4)
                if not b_body:
                    raise SystemExit(f"{p}: empty {hdr_label!r} block")
                if n_kw == "else":
                    seen_else = True
                    branches.append((None, "else", b_body))
                else:
                    assert n_cond is not None
                    branches.append((n_cond, n_cond, b_body))
            stmts.append(("if_chain", branches))
        return stmts, idx

    ast_root, end_idx = parse_block(0, 0)
    if end_idx < n:
        raise SystemExit(f"{p}: unexpected indentation at {lines[end_idx][1]!r}")
    return ast_root


def strip_if_blocks_and_lines(raw_text: str, prog: str | None = None) -> list[tuple[str | None, str]]:
    """Flatten bundle AST into (cond_expr_or_None, inner_line) pairs."""
    p = prog or prog_name()
    out: list[tuple[str | None, str]] = []

    def walk(nodes: list[tuple[str, object]], stack: list[str]) -> None:
        for kind, payload in nodes:
            if kind == "line":
                comb = " and ".join(c for c in stack if c) or None
                out.append((comb, str(payload)))
            elif kind == "if_chain":
                for idx, (_cond, trace_c, body) in enumerate(payload):  # type: ignore[misc]
                    label = trace_c if idx == 0 or trace_c == "else" else f"elif {trace_c}"
                    walk(body, [*stack, label])

    walk(parse_bundle_ast(raw_text, p), [])
    return out


def _strip_yaml_frontmatter(lines: list[str]) -> tuple[dict[str, str], list[str]]:
    if not lines or lines[0].strip() != "---":
        return {}, lines
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            end_idx = idx
            break
    if end_idx is None:
        return {}, lines
    meta: dict[str, str] = {}
    cur_key: str | None = None
    for raw_line in lines[1:end_idx]:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if raw_line[:1] in (" ", "\t") and cur_key is not None:
            part = stripped.strip("\"'")
            if part:
                meta[cur_key] = f"{meta[cur_key]} {part}".strip() if meta.get(cur_key) else part
            continue
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", stripped)
        if not m:
            cur_key = None
            continue
        cur_key = m.group(1).lower()
        val = m.group(2).strip()
        if val in ("|", ">", "|-", ">-"):
            meta[cur_key] = ""
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("\"", "'"):
            val = val[1:-1].strip()
        meta[cur_key] = val
    return meta, lines[end_idx + 1 :]


def _parse_md_text(raw_text: str, fallback_desc: str) -> tuple[str, str]:
    cleaned = re.sub(r"<!--.*?-->", "", raw_text, flags=re.DOTALL)
    fm_meta, lines = _strip_yaml_frontmatter(cleaned.splitlines())
    desc = fm_meta.get("description") or fm_meta.get("name") or fallback_desc
    body_lines: list[str] = []
    in_fence = False
    seen_nonempty = False
    for line in lines:
        s = line.strip()
        if not seen_nonempty and not s:
            continue
        if not seen_nonempty and s.startswith("# Description:"):
            desc = s.split(":", 1)[1].strip()
            seen_nonempty = True
            continue
        if s:
            seen_nonempty = True
        if s.startswith(chr(96) * 3):
            in_fence = not in_fence
        if not in_fence and re.match(r"^#(?!#)", s):
            continue
        body_lines.append(line)
    return desc, "\n".join(body_lines).strip("\r\n")


def _locate_existing_pkg_dir(
    pkg_id: str,
    work_dir: Path | None = None,
) -> Path | None:
    if "{" in pkg_id or "*" in pkg_id or _is_url_spec(pkg_id):
        return None
    is_explicit_path = pkg_id in (".", "..") or pkg_id.startswith(("./", "../", "~/", "/"))
    if "@" not in pkg_id or is_explicit_path:
        local_dir = Path(pkg_id).expanduser()
        if work_dir is not None and not local_dir.is_absolute():
            cand = (work_dir / local_dir).resolve()
            if cand.is_dir():
                return cand
        if local_dir.is_dir():
            return local_dir.resolve()
        if is_explicit_path:
            return None
    try:
        repo_part, ref = _split_pkg_ref(pkg_id, prog_name())
        _, slug = _package_url_and_slug(pkg_id)
    except SystemExit:
        return None
    if _PKG_OVERLAY:
        embedded = _PKG_OVERLAY[0] / slug
        if (embedded / "agents").is_dir():
            return embedded
        return None
    local_override = os.environ.get("CONTEXT_BUNDLE_LOCAL_PKG_DIR")
    if not ref and local_override and Path(local_override).is_dir():
        lo_path = Path(local_override)
        sub_pkg = lo_path / repo_part
        if sub_pkg.is_dir():
            return sub_pkg
        if (lo_path / "agents").is_dir():
            return lo_path
    cdir = cache_dir_path() / "packages" / slug
    if cdir.is_dir():
        return cdir
    return None


def _is_subsequent_repo_shorthand(
    token: str,
    active_pkg: str,
    work_dir: Path | None = None,
    refresh: bool = False,
    upstream_rules: dict[str, str] | None = None,
) -> bool:
    s_clean = token.strip()
    if not _is_repo_shorthand_spec(s_clean):
        return False
    if "@" in s_clean:
        return True
    active_dir = _locate_existing_pkg_dir(active_pkg, work_dir=work_dir)
    seg1 = s_clean.split("/", 1)[0].lower()
    if active_dir is not None:
        if (active_dir / "agents" / seg1).is_dir() or _target_exists_in_pkg(active_dir, s_clean, kind="rule"):
            return False
    if _locate_existing_pkg_dir(s_clean, work_dir=work_dir) is not None:
        return True
    if _is_nested_repo_shorthand(
        s_clean,
        active_pkg,
        pkg_dir=active_dir,
        work_dir=work_dir,
        refresh=refresh,
        kind="rule",
        upstream_rules=upstream_rules,
    ):
        return True
    return active_dir is not None


def _expand_rule_target_tokens(
    raw_targets: list[str],
    prog: str,
    default_pkg: str | None = None,
    work_dir: Path | None = None,
    refresh: bool = False,
    upstream_rules: dict[str, str] | None = None,
) -> list[str]:
    targets: list[str] = []
    active_pkg: str | None = default_pkg
    for raw in raw_targets:
        s = raw.strip()
        if not s:
            continue
        if _is_url_spec(s):
            idx = s.rfind(":")
            scheme_end = s.find("://") + 2
            if idx <= scheme_end or s.endswith((".md", ".bundle")):
                active_pkg = None
                targets.append(s)
            else:
                pkg_part = s[:idx].strip()
                item_part = s[idx + 1 :].strip()
                if not pkg_part or not item_part:
                    raise SystemExit(f"{prog}: invalid target {s!r}; expected <package>:<item>")
                active_pkg = pkg_part
                parts = [p.strip() for p in item_part.split(",")]
                if any(not p for p in parts):
                    raise SystemExit(f"{prog}: invalid target {s!r}; expected <package>:<item>")
                for p in parts:
                    targets.append(f"{pkg_part}:{p}")
            continue
        if ":" in s:
            pkg_part, item_part = s.split(":", 1)
            pkg_clean = pkg_part.strip()
            item_clean = item_part.strip()
            if not pkg_clean or not item_clean:
                raise SystemExit(f"{prog}: invalid target {s!r}; expected <package>:<item>")
            active_pkg = pkg_clean
            parts = [p.strip() for p in item_clean.split(",")]
            if any(not p for p in parts):
                raise SystemExit(f"{prog}: invalid target {s!r}; expected <package>:<item>")
            for p in parts:
                targets.append(f"{pkg_clean}:{p}")
            continue
        if _is_local_path_spec(s):
            targets.append(s)
            continue
        parts = [p.strip() for p in s.split(",")] if "," in s else [s]
        if any(not p for p in parts):
            raise SystemExit(f"{prog}: invalid target {s!r}; expected <package>:<item>")
        for part in parts:
            if _is_url_spec(part) or _is_local_path_spec(part):
                active_pkg = None
                targets.append(part)
            elif active_pkg is not None:
                if _is_subsequent_repo_shorthand(
                    part,
                    active_pkg,
                    work_dir=work_dir,
                    refresh=refresh,
                    upstream_rules=upstream_rules,
                ):
                    active_pkg = None
                    targets.append(part)
                elif active_pkg == default_pkg:
                    targets.append(part)
                else:
                    targets.append(f"{active_pkg}:{part}")
            else:
                targets.append(part)
    return targets


def _parse_rule_directive_tokens(
    tokens: list[str],
    prog: str,
    default_pkg: str | None = None,
    work_dir: Path | None = None,
    refresh: bool = False,
    upstream_rules: dict[str, str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    if not tokens:
        raise SystemExit(f"{prog}: missing target in rule directive")
    raw_targets: list[str] = []
    vars_map: dict[str, str] = {}
    seen_var = False
    for tok in tokens:
        s = tok.strip()
        if not s:
            continue
        if s.startswith("-"):
            raise SystemExit(f"{prog}: excludes are not supported: {s!r}")
        if "=" in s:
            seen_var = True
            k, v = s.split("=", 1)
            k_clean = k.strip()
            if not VAR_NAME_RE.fullmatch(k_clean):
                raise SystemExit(f"{prog}: invalid variable name {k_clean!r} in {s!r}")
            vars_map[k_clean] = v.strip()
        elif not seen_var:
            raw_targets.append(s)
        else:
            raise SystemExit(f"{prog}: unexpected argument {s!r} after key=val in rule directive")
    if not raw_targets:
        raise SystemExit(f"{prog}: missing target in rule directive")
    targets = _expand_rule_target_tokens(
        raw_targets,
        prog,
        default_pkg=default_pkg,
        work_dir=work_dir,
        refresh=refresh,
        upstream_rules=upstream_rules,
    )
    return targets, vars_map


def _parse_directive_tokens(tokens: list[str], prog: str) -> tuple[str, list[str], dict[str, str]]:
    if not tokens:
        raise SystemExit(f"{prog}: missing target in bundle/rule directive")
    targets, vars_map = _parse_rule_directive_tokens(tokens, prog)
    if len(targets) > 1:
        raise SystemExit(f"{prog}: unexpected argument {targets[1]!r} after target {targets[0]!r}")
    return targets[0], [], vars_map


def _load_package_from_dir(
    pkg_dir: Path,
) -> tuple[
    dict[str, tuple[str, str]],
    dict[str, tuple[str, str]],
]:
    rules: dict[str, tuple[str, str]] = {}
    bundles: dict[str, tuple[str, str]] = {}
    a_root = pkg_dir / "agents"
    if a_root.is_dir():
        for p in sorted(a_root.rglob("*.md")):
            if p.is_file() and p.name.upper() not in ("AGENTS.MD", "README.MD"):
                if p.name.upper() == "SKILL.MD" and p.parent != a_root:
                    rel = p.parent.relative_to(a_root).as_posix().lower()
                else:
                    rel = p.relative_to(a_root).with_suffix("").as_posix().lower()
                rules[rel] = _parse_md_text(p.read_text(encoding="utf-8", errors="replace"), rel)
        for p in sorted(a_root.rglob("*.bundle")):
            if p.is_file():
                rel = p.relative_to(a_root).with_suffix("").as_posix().lower()
                bundles[rel] = _parse_md_text(p.read_text(encoding="utf-8", errors="replace"), rel)
    s_root = pkg_dir / "skills"
    if s_root.is_dir():
        for p in sorted(s_root.glob("*/SKILL.md")):
            if p.is_file():
                rel = p.parent.relative_to(s_root).as_posix().lower()
                if rel not in rules:
                    rules[rel] = _parse_md_text(p.read_text(encoding="utf-8", errors="replace"), rel)
    if pkg_dir.is_dir():
        for p in sorted(pkg_dir.glob("*/SKILL.md")):
            if p.is_file() and p.parent.name not in ("agents", "skills", "CVS") and not p.parent.name.startswith("."):
                rel = p.parent.name.lower()
                if rel not in rules:
                    rules[rel] = _parse_md_text(p.read_text(encoding="utf-8", errors="replace"), rel)
        root_skill = pkg_dir / "SKILL.md"
        if root_skill.is_file():
            rel = pkg_dir.name.lower()
            if rel not in rules:
                rules[rel] = _parse_md_text(root_skill.read_text(encoding="utf-8", errors="replace"), rel)
    return dict(sorted(rules.items())), dict(sorted(bundles.items()))


def _embedded_producer_rules() -> dict[str, tuple[str, str]]:
    return {
        EMBEDDED_BUNDLE_RULE_NAME: _parse_md_text(
            embedded_bundle_rule_text(), EMBEDDED_BUNDLE_RULE_NAME
        ),
        EMBEDDED_RULE_NAME: _parse_md_text(
            embedded_rule_text(), EMBEDDED_RULE_NAME
        ),
    }


def _is_embedded_producer_pkg(pkg_id: str, work_dir: Path | None = None) -> bool:
    s = pkg_id.strip()
    if not s or _is_url_spec(s):
        return False
    if _is_local_path_spec(s) or Path(s).is_absolute():
        base = (work_dir if work_dir is not None else Path.cwd()).resolve()
        cand = Path(s).expanduser()
        cand = cand.resolve() if cand.is_absolute() else (base / cand).resolve()
        return (cand / "build.py").is_file() and (cand / "src" / "header.py").is_file()
    try:
        repo_part, _ = _split_pkg_ref(s, prog_name())
    except SystemExit:
        return False
    return repo_part.lower() == PRODUCER_NAME


URL_ORIGIN_SUFFIX = ".origin"
_REFRESHED: set[str] = set()


def _first_refresh(key: str, refresh: bool) -> bool:
    """Honor a refresh request only once per process for each remote key."""
    if not refresh or key in _REFRESHED:
        return False
    _REFRESHED.add(key)
    return True


def _split_pkg_ref(pkg_spec: str, prog: str) -> tuple[str, str]:
    if "@" in pkg_spec and not pkg_spec.startswith("git@"):
        repo_part, ref = pkg_spec.rsplit("@", 1)
        if not repo_part.strip() or not ref.strip():
            raise SystemExit(f"{prog}: invalid package reference {pkg_spec!r}")
        return repo_part, ref
    if pkg_spec.startswith("git@") and "@" in pkg_spec[4:]:
        repo_part, ref = pkg_spec.rsplit("@", 1)
        if not repo_part.strip() or not ref.strip():
            raise SystemExit(f"{prog}: invalid package reference {pkg_spec!r}")
        return repo_part, ref
    return pkg_spec, ""


def _package_url_and_slug(pkg_spec: str) -> tuple[str, str]:
    """Return (clone URL, cache/overlay directory slug including any @ref) for a package spec."""
    prog = prog_name()
    repo_part, ref = _split_pkg_ref(pkg_spec, prog)
    if repo_part.startswith(("http://", "https://", "git@")):
        url = repo_part
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", repo_part.strip("/"))
    elif re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_part):
        url = f"https://github.com/{repo_part}.git"
        slug = repo_part
    else:
        raise SystemExit(f"{prog}: invalid package reference {pkg_spec!r}")
    return url, (f"{slug}@{ref}" if ref else slug)


def package_slug(pkg_spec: str) -> str:
    return _package_url_and_slug(pkg_spec)[1]


_PKG_OVERLAY: list[Path] = []


def set_package_overlay(root: Path | None) -> None:
    """Resolve remote packages strictly from root/<slug> (compiled AGENTS.md mode), or clear it."""
    _PKG_OVERLAY[:] = [root] if root is not None else []


def _ensure_remote_package(pkg_spec: str, refresh: bool = False) -> Path:
    prog = prog_name()
    repo_part, ref = _split_pkg_ref(pkg_spec, prog)
    if _PKG_OVERLAY:
        embedded = _PKG_OVERLAY[0] / package_slug(pkg_spec)
        if (embedded / "agents").is_dir():
            return embedded
        raise SystemExit(
            f"{prog}: package {pkg_spec!r} is not embedded in the compiled {AGENTS_MD_NAME} block "
            f"(run '{prog} --compile')"
        )
    local_override = os.environ.get("CONTEXT_BUNDLE_LOCAL_PKG_DIR")
    if not ref and local_override and Path(local_override).is_dir():
        lo_path = Path(local_override)
        sub_pkg = lo_path / repo_part
        if sub_pkg.is_dir():
            return sub_pkg
        if (lo_path / "agents").is_dir():
            return lo_path
    refresh = _first_refresh(f"pkg:{pkg_spec}", refresh)
    url, slug = _package_url_and_slug(pkg_spec)
    cdir = cache_dir_path() / "packages" / slug
    if cdir.is_dir() and not refresh:
        return cdir
    cdir.parent.mkdir(parents=True, exist_ok=True)
    if cdir.is_dir() and refresh:
        shutil.rmtree(cdir, ignore_errors=True)
    cmd = ["git", "clone", "--depth", "1"]
    if ref:
        cmd.extend(["--branch", ref])
    cmd.extend([url, str(cdir)])
    git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    r = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=git_env,
        check=False,
    )
    if r.returncode != 0:
        raise SystemExit(f"{prog}: failed to fetch package {pkg_spec!r}: {r.stderr.strip()}")
    return cdir


def _resolve_package_dir(
    pkg_id: str,
    work_dir: Path | None = None,
    refresh: bool = False,
) -> Path:
    prog = prog_name()
    is_explicit_path = pkg_id in (".", "..") or pkg_id.startswith(("./", "../", "~/", "/"))
    if "@" not in pkg_id or is_explicit_path:
        local_dir = Path(pkg_id).expanduser()
        if work_dir is not None and not local_dir.is_absolute():
            cand = (work_dir / local_dir).resolve()
            if cand.is_dir():
                return cand
        if local_dir.is_dir():
            return local_dir.resolve()
        if is_explicit_path:
            raise SystemExit(f"{prog}: package directory not found: {pkg_id}")
    return _ensure_remote_package(pkg_id, refresh=refresh)


def _get_package_catalog(
    pkg_id: str,
    refresh: bool = False,
    work_dir: Path | None = None,
) -> tuple[
    dict[str, tuple[str, str]],
    dict[str, tuple[str, str]],
]:
    if _is_embedded_producer_pkg(pkg_id, work_dir=work_dir):
        pkg_dir = _locate_existing_pkg_dir(pkg_id, work_dir=work_dir)
        rules_d, bundles_d = _load_package_from_dir(pkg_dir) if pkg_dir is not None else ({}, {})
        for ek, ev in _embedded_producer_rules().items():
            rules_d.setdefault(ek, ev)
        return dict(sorted(rules_d.items())), bundles_d
    pkg_dir = _resolve_package_dir(pkg_id, work_dir=work_dir, refresh=refresh)
    return _load_package_from_dir(pkg_dir)


def _download_url_text(url: str) -> str:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": f"context-bundle/{VERSION}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8")


def _fetch_url_file(url: str, refresh: bool = False) -> Path:
    prog = prog_name()
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", url)
    cpath = cache_dir_path() / "urls" / slug
    refresh = _first_refresh(f"url:{url}", refresh)
    if cpath.is_file() and not refresh:
        return cpath
    cpath.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = _download_url_text(url)
        cpath.write_text(data, encoding="utf-8")
        cpath.with_name(cpath.name + URL_ORIGIN_SUFFIX).write_text(url + "\n", encoding="utf-8")
    except Exception as exc:
        raise SystemExit(f"{prog}: failed to fetch {url!r}: {exc}")
    return cpath


def _is_local_path_spec(spec: str) -> bool:
    s = spec.strip()
    return s in (".", "..") or s.startswith(("./", "../", "~/", "/"))


def _is_url_spec(spec: str) -> bool:
    return spec.strip().startswith(("http://", "https://", "file://"))


def _resolve_relative_url_target(target: str, base_url: str, kind: str = "bundle") -> str:
    s = target.strip()
    ext = ".md" if kind == "rule" else ".bundle"
    if not s.lower().endswith(ext):
        s = f"{s}{ext}"
    base = base_url if base_url.endswith("/") else urllib.parse.urljoin(base_url, ".")
    return urllib.parse.urljoin(base, s)


def _is_repo_shorthand_spec(spec: str) -> bool:
    s = spec.strip()
    if ":" in s or _is_local_path_spec(s) or s.startswith(("http://", "https://", "file://")):
        return False
    return re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:@[A-Za-z0-9_./-]+)?", s) is not None


def _target_exists_in_pkg(
    pkg_dir: Path,
    target: str,
    kind: str = "rule",
) -> bool:
    rules_dict, bundles_dict = _load_package_from_dir(pkg_dir)
    if kind == "bundle":
        if _match_bundle_in_dict(target, bundles_dict, repo_shorthand=False) is not None:
            return True
        return _resolve_package_rel_file(pkg_dir, target, (".bundle",)) is not None
    if _match_rule_in_dict(target, rules_dict, repo_shorthand=False) is not None:
        return True
    return _resolve_package_rel_file(pkg_dir, target, (".md",)) is not None


def _is_nested_repo_shorthand(
    target: str,
    default_pkg: str,
    pkg_dir: Path | None = None,
    work_dir: Path | None = None,
    refresh: bool = False,
    kind: str = "rule",
    upstream_rules: dict[str, str] | None = None,
) -> bool:
    s_clean = target.strip()
    if not _is_repo_shorthand_spec(s_clean):
        return False
    if "@" in s_clean:
        return True
    repo_base = s_clean.split("@", 1)[0].lower()
    seg1 = repo_base.split("/", 1)[0]
    in_upstream = bool(
        upstream_rules
        and any(
            uid.lower() == repo_base or uid.lower().startswith(f"{repo_base}:")
            for uid in upstream_rules
        )
    )
    def_base = _split_pkg_ref(default_pkg.strip(), prog_name())[0]
    def_owner = (
        def_base.split("/", 1)[0].lower()
        if ("/" in def_base and not _is_local_path_spec(def_base) and not Path(def_base).is_absolute())
        else ""
    )
    if not in_upstream and (not def_owner or seg1 != def_owner):
        return False
    def_dir = pkg_dir
    if def_dir is None:
        try:
            def_dir = _resolve_package_dir(default_pkg, work_dir=work_dir, refresh=refresh)
        except SystemExit:
            def_dir = None
    if def_dir is not None:
        if (def_dir / "agents" / seg1).is_dir() or _target_exists_in_pkg(def_dir, s_clean, kind=kind):
            return False
    return True


def _parse_target_spec(
    spec: str,
    default_pkg: str | None = None,
    allow_repo_shorthand: bool = False,
    work_dir: Path | None = None,
    refresh: bool = False,
    kind: str = "bundle",
    upstream_rules: dict[str, str] | None = None,
    extra_work_dir: Path | None = None,
) -> tuple[str, str]:
    prog = prog_name()
    if (
        default_pkg
        and _is_url_spec(default_pkg)
        and not _is_url_spec(spec)
        and ":" not in spec
        and not spec.strip().startswith(("/", "~/"))
    ):
        return "__url__", _resolve_relative_url_target(spec, default_pkg, kind=kind)
    if ":" not in spec and _is_local_path_spec(spec):
        return "__file__", spec.strip()
    if spec.startswith(("http://", "https://", "file://")):
        idx = spec.rfind(":")
        scheme_end = spec.find("://") + 2
        if idx <= scheme_end or spec.endswith((".md", ".bundle")):
            return "__url__", spec
        return spec[:idx], spec[idx + 1:].strip().lower()
    if ":" not in spec:
        s_clean = spec.strip()
        if default_pkg:
            if allow_repo_shorthand and _is_nested_repo_shorthand(
                s_clean,
                default_pkg,
                work_dir=work_dir,
                refresh=refresh,
                kind=kind,
                upstream_rules=upstream_rules,
            ):
                repo_leaf = s_clean.split("@", 1)[0].rsplit("/", 1)[-1].lower()
                return s_clean, repo_leaf
            return default_pkg, s_clean.lower()
        base_dir = (work_dir if work_dir is not None else Path.cwd()).resolve()
        if (base_dir / "agents").is_dir():
            local_rules, local_bundles = _load_package_from_dir(base_dir)
            matched = (
                _match_bundle_in_dict(s_clean, local_bundles, repo_shorthand=False)
                if kind == "bundle"
                else _match_rule_in_dict(s_clean, local_rules, repo_shorthand=False)
            )
            if matched is not None:
                return ".", s_clean.lower()
        if kind == "rule":
            bases = [base_dir]
            if extra_work_dir is not None and extra_work_dir.resolve() not in bases:
                bases.append(extra_work_dir.resolve())
            for cand_base in bases:
                cand_p = (cand_base / s_clean).resolve()
                if (
                    cand_p.is_file()
                    or (cand_p.is_dir() and (cand_p / "SKILL.md").is_file())
                    or (not cand_p.suffix and cand_p.with_suffix(".md").is_file())
                ):
                    return "__file__", s_clean
        if allow_repo_shorthand and _is_repo_shorthand_spec(s_clean):
            repo_leaf = s_clean.split("@", 1)[0].rsplit("/", 1)[-1].lower()
            return s_clean, repo_leaf
        raise SystemExit(
            f"{prog}: missing package prefix in {spec!r} (expected '<owner>/<repo>:{spec}' or './path')"
        )
    pkg, item = spec.split(":", 1)
    if not pkg.strip() or not item.strip():
        raise SystemExit(f"{prog}: invalid target {spec!r}; expected <package>:<item>")
    return pkg.strip(), item.strip().lower()


def _strip_item_affixes(
    name: str,
    prefixes: tuple[str, ...],
    suffixes: tuple[str, ...],
) -> list[str]:
    s = name.strip().lower()
    while s.startswith("./"):
        s = s[2:]
    for suf in suffixes:
        if s.endswith(suf) and len(s) > len(suf):
            s = s[: -len(suf)]
            break
    candidates = [s]
    for pref in prefixes:
        if s.startswith(pref) and len(s) > len(pref):
            stripped = s[len(pref) :]
            if stripped not in candidates:
                candidates.append(stripped)
    return candidates


def _match_exact_or_norm(key: str, mapping: dict[str, object]) -> str | None:
    if key in mapping:
        return key
    norm = key.replace("-", "_")
    for k in mapping:
        if k.replace("-", "_") == norm:
            return k
    return None


def _match_rule_in_dict(
    name: str,
    rules_dict: dict[str, tuple[str, str]],
    repo_shorthand: bool = False,
) -> str | None:
    for cand in _strip_item_affixes(name, ("agents/", "skills/"), ("/skill.md", ".md", "/skill")):
        leaf = cand.rsplit("/", 1)[-1]
        for probe in (cand, f"{cand}/{leaf}"):
            hit = _match_exact_or_norm(probe, rules_dict)
            if hit is not None:
                return hit
        norm = cand.replace("-", "_")
        matches = [k for k in rules_dict if k.rsplit("/", 1)[-1].replace("-", "_") == norm]
        if len(matches) == 1:
            return matches[0]
    if repo_shorthand:
        for probe in ("default", "default/default"):
            hit = _match_exact_or_norm(probe, rules_dict)
            if hit is not None:
                return hit
        if len(rules_dict) == 1:
            return next(iter(rules_dict))
    return None


def _is_invariant_condition_var(var_name: str, dynamic_vars: set[str] | None = None) -> bool:
    return var_name in (".os", ".vcs", ".workdir", ".dir") and (
        dynamic_vars is None or var_name not in dynamic_vars
    )


def _cond_is_invariant(
    cond_expr: str | None,
    dynamic_vars: set[str] | None = None,
    prog: str | None = None,
) -> bool:
    if not cond_expr:
        return True
    p = prog or prog_name()
    for _op, k, allowed in _validate_if_condition_tokens(cond_expr, p):
        if not _is_invariant_condition_var(k, dynamic_vars):
            return False
        for v in allowed:
            for m in RULE_VAR_RE.finditer(v):
                if not _is_invariant_condition_var(m.group(1), dynamic_vars):
                    return False
    return True


def _rule_template_is_invariant(
    raw_body: str,
    dynamic_vars: set[str] | None = None,
) -> bool:
    dyn = dynamic_vars or set()
    for m in RULE_VAR_RE.finditer(raw_body):
        k = m.group(1)
        if k in (".piped", "role", "task", "title") or k in dyn:
            return False
        if "." in k and not k.startswith("."):
            return False
    return True


def _match_bundle_in_dict(
    name: str,
    bundles_dict: dict[str, tuple[str, str]],
    repo_shorthand: bool = False,
) -> str | None:
    for cand in _strip_item_affixes(
        name,
        ("agents/",),
        (".bundle",),
    ):
        leaf = cand.rsplit("/", 1)[-1]
        for probe in (cand, f"{cand}/{leaf}", f"{cand}/default"):
            hit = _match_exact_or_norm(probe, bundles_dict)
            if hit is not None:
                return hit
        norm = cand.replace("-", "_")
        if norm != "default":
            matches = [k for k in bundles_dict if k.rsplit("/", 1)[-1].replace("-", "_") == norm]
            if len(matches) == 1:
                return matches[0]
    if repo_shorthand:
        for probe in ("default", "default/default"):
            hit = _match_exact_or_norm(probe, bundles_dict)
            if hit is not None:
                return hit
    return None


def _resolve_package_rel_file(
    pkg_dir: Path,
    raw_item: str,
    suffixes: tuple[str, ...],
) -> tuple[str, Path] | None:
    prog = prog_name()
    clean = raw_item.strip()
    if not clean or Path(clean).is_absolute():
        return None
    pkg_root = pkg_dir.resolve()
    candidates = [pkg_dir / clean]
    for suf in suffixes:
        if not clean.lower().endswith(suf):
            candidates.append(pkg_dir / f"{clean}{suf}")
    if ".md" in suffixes and not clean.lower().endswith("/skill.md"):
        candidates.append(pkg_dir / clean / "SKILL.md")
    for cand in candidates:
        resolved = cand.resolve()
        try:
            rel = resolved.relative_to(pkg_root)
        except ValueError:
            raise SystemExit(f"{prog}: package path escapes package root: {raw_item}")
        if resolved.is_file():
            if resolved.name.upper() == "SKILL.MD" and resolved.parent != pkg_root:
                rel_key = resolved.parent.relative_to(pkg_root).as_posix().lower()
            elif rel.suffix.lower() in suffixes:
                rel_key = rel.with_suffix("").as_posix().lower()
            else:
                rel_key = rel.as_posix().lower()
            return rel_key, resolved
    return None


def _find_bundle_file_in_pkg(pkg_dir: Path, ik: str) -> Path | None:
    cand = pkg_dir / "agents" / f"{ik}.bundle"
    if cand.is_file():
        return cand.resolve()
    return None


def _is_external_bundle_source(
    canonical_id: str,
    child_pkg: str | None,
    child_bdir: Path | None,
    root_dir: Path | None,
    parent_is_external: bool = False,
) -> bool:
    if parent_is_external or child_bdir is None or root_dir is None:
        return True
    if child_pkg is not None and not _is_local_path_spec(child_pkg) and not Path(child_pkg).is_absolute():
        return True
    if ":" in canonical_id:
        pkg_prefix = canonical_id.split(":", 1)[0]
        if not _is_local_path_spec(pkg_prefix) and not Path(pkg_prefix).is_absolute():
            return True
    fpath = child_bdir.resolve() if (child_pkg is not None or ":" in canonical_id) else Path(canonical_id).resolve()
    try:
        fpath.relative_to(root_dir.resolve())
    except ValueError:
        return True
    try:
        fpath.relative_to(cache_dir_path().resolve())
        return True
    except ValueError:
        pass
    local_override = os.environ.get("CONTEXT_BUNDLE_LOCAL_PKG_DIR")
    if local_override:
        try:
            fpath.relative_to(Path(local_override).resolve())
            return True
        except ValueError:
            pass
    return False


def _resolve_bundle_context(
    target_spec: str,
    work_dir: Path | None = None,
    refresh: bool = False,
    default_pkg: str | None = None,
    kind_label: str = "bundle",
) -> tuple[str, str, str | None, Path | None, Path | None]:
    prog = prog_name()
    pkg_id, item_name = _parse_target_spec(
        target_spec,
        default_pkg=default_pkg,
        allow_repo_shorthand=True,
        work_dir=work_dir,
        refresh=refresh,
        kind="bundle",
    )
    if pkg_id in ("__file__", "__url__"):
        if pkg_id == "__url__":
            fpath = _fetch_url_file(item_name, refresh=refresh)
            raw = fpath.read_text(encoding="utf-8", errors="replace")
            base_url = urllib.parse.urljoin(item_name, ".")
            return item_name, _parse_md_text(raw, fpath.stem)[1], base_url, None, None
        fpath = Path(item_name).expanduser()
        if work_dir is not None and not fpath.is_absolute():
            fpath = (work_dir / fpath).resolve()
        else:
            fpath = fpath.resolve()
        if fpath.is_dir():
            _, bundles_dict = _load_package_from_dir(fpath)
            ik = _match_bundle_in_dict(fpath.name.lower(), bundles_dict, repo_shorthand=True)
            if ik is None:
                avail_i = sorted(bundles_dict.keys())
                raise SystemExit(
                    f"{prog}: unknown {kind_label} {fpath.name!r} in package {str(fpath)!r} "
                    f"(available {kind_label}s: {', '.join(avail_i)})"
                )
            bfile = _find_bundle_file_in_pkg(fpath, ik)
            bdir = bfile.parent if bfile is not None else fpath
            return f"{fpath}:{ik}", bundles_dict[ik][1], str(fpath), fpath, bdir
        if not fpath.is_file() and not fpath.suffix and fpath.with_suffix(".bundle").is_file():
            fpath = fpath.with_suffix(".bundle").resolve()
        if not fpath.is_file():
            raise SystemExit(f"{prog}: {kind_label} file not found: {item_name}")
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        return str(fpath), _parse_md_text(raw, fpath.stem)[1], None, None, fpath.parent

    s_clean = target_spec.strip()
    is_shorthand = _is_repo_shorthand_spec(s_clean) and pkg_id == s_clean
    raw_item = s_clean.split(":", 1)[1].strip() if ":" in s_clean else item_name
    pkg_dir = _resolve_package_dir(pkg_id, work_dir=work_dir, refresh=refresh)
    _, bundles_dict = _load_package_from_dir(pkg_dir)
    ik = _match_bundle_in_dict(item_name, bundles_dict, repo_shorthand=is_shorthand)
    if ik is not None:
        bfile = _find_bundle_file_in_pkg(pkg_dir, ik)
        bdir = bfile.parent if bfile is not None else pkg_dir
        return f"{pkg_id}:{ik}", bundles_dict[ik][1], pkg_id, pkg_dir, bdir
    rel_match = _resolve_package_rel_file(pkg_dir, raw_item, (".bundle",))
    if rel_match is None:
        avail_i = sorted(bundles_dict.keys())
        raise SystemExit(
            f"{prog}: unknown {kind_label} {item_name!r} in package {pkg_id!r} "
            f"(available {kind_label}s: {', '.join(avail_i)})"
        )
    ik, bfile = rel_match
    raw = bfile.read_text(encoding="utf-8", errors="replace")
    return f"{pkg_id}:{ik}", _parse_md_text(raw, bfile.stem)[1], pkg_id, pkg_dir, bfile.parent


def resolve_bundle_source(
    target_spec: str,
    work_dir: Path | None = None,
    refresh: bool = False,
    default_pkg: str | None = None,
) -> tuple[str, str]:
    canonical_id, body, _, _, _ = _resolve_bundle_context(
        target_spec,
        work_dir=work_dir,
        refresh=refresh,
        default_pkg=default_pkg,
    )
    return canonical_id, body


def resolve_bundle_text(
    target_spec: str,
    work_dir: Path | None = None,
    refresh: bool = False,
    default_pkg: str | None = None,
) -> str:
    return resolve_bundle_source(
        target_spec,
        work_dir=work_dir,
        refresh=refresh,
        default_pkg=default_pkg,
    )[1]


def collect_directive_items(
    kind: str,
    target_spec: str,
    excludes: list[str] | None = None,
    cli_vars: dict[str, str] | None = None,
    work_dir: Path | None = None,
    refresh: bool = False,
    default_pkg: str | None = None,
    trace_prefix: list[str] | None = None,
    piped: bool = False,
    chain: list[str] | None = None,
    active_bundles: list[tuple[str, str]] | None = None,
    cond_expr: str | None = None,
    dynamic_vars: set[str] | None = None,
    rule_invariance: dict[str, bool] | None = None,
    upstream_rules: dict[str, str] | None = None,
    claimed_upstream_rules: set[str] | None = None,
) -> list[tuple[str, str, str, list[str]]]:
    """Returns list of (rule_uid, provenance_comment, rendered_body, chain)."""
    prog = prog_name()
    if kind not in ("bundle", "rule"):
        raise SystemExit(f"{prog}: directive kind must be 'bundle' or 'rule' (got {kind!r})")
    if excludes:
        raise SystemExit(f"{prog}: excludes are not supported: {excludes[0]!r}")

    effective_vars = {**builtin_vars(work_dir, piped=piped), **(cli_vars or {})}
    raw_target_spec = target_spec
    target_spec = _render_rule_vars(target_spec, effective_vars)
    base_chain = list(chain) if chain else []
    cur_trace = list(trace_prefix or [f"{kind} {target_spec}"])

    if kind == "bundle":
        canonical_id, body_text, child_pkg, child_pkg_dir, child_bdir = _resolve_bundle_context(
            target_spec,
            work_dir=work_dir,
            refresh=refresh,
            default_pkg=default_pkg,
            kind_label=kind,
        )
        pkg_id, item_name = _parse_target_spec(
            target_spec,
            default_pkg=default_pkg,
            allow_repo_shorthand=True,
            work_dir=work_dir,
            refresh=refresh,
            kind="bundle",
        )
        bundle_spec = (
            target_spec
            if (pkg_id in ("__file__", "__url__") or (_is_repo_shorthand_spec(target_spec.strip()) and pkg_id == target_spec.strip()))
            else f"{pkg_id}:{item_name}"
        )
        next_bundles: list[tuple[str, str]] = list(active_bundles) if active_bundles else []
        if any(cid == canonical_id for cid, _ in next_bundles):
            cycle_path = " -> ".join([*(lbl for _, lbl in next_bundles), bundle_spec])
            raise SystemExit(f"{prog}: circular bundle reference detected: {cycle_path}")
        next_bundles = [*next_bundles, (canonical_id, bundle_spec)]
        bundle_chain = [*base_chain, bundle_spec]
        base_url = child_pkg if (pkg_id == "__url__" and child_pkg is not None) else None
        sub_wdir = work_dir if child_pkg is not None else (child_bdir if child_bdir is not None else work_dir)
        inherited_vars: set[str] = {k for k, v in (cli_vars or {}).items() if v != ""}
        local_vars = dict(effective_vars)
        items_out: list[tuple[str, str, str, list[str]]] = []

        def exec_nodes(nodes: list[tuple[str, object]], cond_stack: list[str]) -> None:
            for n_kind, payload in nodes:
                if n_kind == "if_chain":
                    prior_conds: list[str] = []
                    for b_cond, b_trace, b_body in payload:  # type: ignore[misc]
                        if b_cond is None or eval_if_condition(b_cond, local_vars, prog):
                            branch_conds = [*prior_conds, *([b_cond] if b_cond is not None else [])]
                            branch_comb = " and ".join(branch_conds) or "else"
                            exec_nodes(b_body, [*cond_stack, branch_comb if b_cond is None else b_trace])
                            break
                        if b_cond is not None:
                            prior_conds.append(b_cond)
                    continue
                raw_line = str(payload)
                rendered_line = _render_rule_vars(raw_line, local_vars).strip()
                if not rendered_line:
                    continue
                if rendered_line == "let" or rendered_line.startswith("let "):
                    assign = rendered_line[len("let") :].strip()
                    if "=" not in assign:
                        raise SystemExit(f"{prog}: invalid let directive: {rendered_line!r}")
                    k, v_expr = assign.split("=", 1)
                    k_clean = k.strip()
                    if k_clean.startswith("."):
                        raise SystemExit(
                            f"{prog}: invalid let directive: {rendered_line!r} "
                            f"(leading-dot builtin variables are read-only)"
                        )
                    if not VAR_NAME_RE.fullmatch(k_clean):
                        raise SystemExit(f"{prog}: invalid variable name {k_clean!r} in {rendered_line!r}")
                    if k_clean not in inherited_vars and v_expr.strip():
                        local_vars[k_clean] = v_expr.strip()
                    continue
                if rendered_line == "export" or rendered_line.startswith("export "):
                    exp_raw = rendered_line[len("export") :].strip()
                    for tok in re.split(r"[\s,]+", exp_raw):
                        if not tok:
                            continue
                        if tok.startswith("."):
                            raise SystemExit(
                                f"{prog}: invalid export {tok!r} "
                                f"(leading-dot builtin variables are read-only)"
                            )
                        norm_tok = tok.lower().replace("-", "_")
                        if norm_tok.startswith("bundle_"):
                            raise SystemExit(
                                f"{prog}: cannot export reserved 'Bundle-*' system header {tok!r}; "
                                f"use 'header' in root {SPEC_FILE_NAME}"
                            )
                    continue
                if rendered_line == "header" or rendered_line.startswith("header "):
                    continue
                if rendered_line in ("workdir", "mount") or rendered_line.startswith(("workdir ", "mount ")):
                    kw = rendered_line.split()[0]
                    raise SystemExit(
                        f"{prog}: {kw!r} directive is only allowed in root {SPEC_FILE_NAME} "
                        f"(found in {target_spec}): {rendered_line!r}"
                    )
                if rendered_line.startswith(("file ", "cmd ", "prompt ")):
                    continue
                parts = shlex.split(rendered_line)
                if not parts or parts[0] not in ("bundle", "rule"):
                    raise SystemExit(
                        f"{prog}: invalid line in {kind} {target_spec!r}: {rendered_line!r}"
                    )
                sub_kind = parts[0]
                if sub_kind == "rule":
                    sub_targets, sub_vars = _parse_rule_directive_tokens(
                        parts[1:],
                        prog,
                        default_pkg=child_pkg,
                        work_dir=sub_wdir,
                        refresh=refresh,
                        upstream_rules=upstream_rules,
                    )
                else:
                    s_tgt, _ex, sub_vars = _parse_directive_tokens(parts[1:], prog)
                    sub_targets = [s_tgt]
                merged_vars = {
                    **local_vars,
                    **sub_vars,
                    **{k: v for k, v in (cli_vars or {}).items() if k in inherited_vars},
                }
                cond_s = " and ".join(c for c in cond_stack if c and c != "else")
                full_cond = " and ".join(c for c in (cond_expr, cond_s) if c) or None
                for sub_target in sub_targets:
                    step_label = f"if {cond_s} {sub_kind} {sub_target}" if cond_s else f"{sub_kind} {sub_target}"
                    if (
                        base_url
                        and not _is_url_spec(sub_target)
                        and ":" not in sub_target
                        and not sub_target.strip().startswith(("/", "~/"))
                    ):
                        qual_target = _resolve_relative_url_target(sub_target, base_url, kind=sub_kind)
                    elif (
                        child_pkg is not None
                        and child_pkg_dir is not None
                        and child_bdir is not None
                        and _is_local_path_spec(sub_target)
                        and not Path(sub_target).expanduser().is_absolute()
                    ):
                        resolved_sub = (child_bdir / sub_target).resolve()
                        try:
                            rel_sub = resolved_sub.relative_to(child_pkg_dir.resolve())
                        except ValueError:
                            raise SystemExit(f"{prog}: package path escapes package root: {sub_target}")
                        qual_target = f"{child_pkg}:{rel_sub.as_posix()}"
                    else:
                        qual_target = sub_target
                    items_out.extend(
                        collect_directive_items(
                            sub_kind,
                            qual_target,
                            cli_vars=merged_vars,
                            work_dir=sub_wdir,
                            refresh=refresh,
                            default_pkg=child_pkg,
                            trace_prefix=[*cur_trace, step_label],
                            piped=piped,
                            chain=bundle_chain,
                            active_bundles=next_bundles,
                            cond_expr=full_cond,
                            dynamic_vars=dynamic_vars,
                            rule_invariance=rule_invariance,
                            upstream_rules=upstream_rules,
                            claimed_upstream_rules=claimed_upstream_rules,
                        )
                    )

        exec_nodes(parse_bundle_ast(body_text, prog), [])
        return items_out

    eff_wdir = Path(effective_vars[".workdir"]) if effective_vars.get(".workdir") else None
    pkg_id, item_name = _parse_target_spec(
        target_spec,
        default_pkg=default_pkg,
        allow_repo_shorthand=True,
        work_dir=work_dir,
        refresh=refresh,
        kind="rule",
        upstream_rules=upstream_rules,
        extra_work_dir=eff_wdir,
    )
    if pkg_id in ("__file__", "__url__"):
        if pkg_id == "__url__":
            fpath = _fetch_url_file(item_name, refresh=refresh)
        else:
            raw_p = Path(item_name).expanduser()
            search_bases: list[Path] = []
            if not raw_p.is_absolute():
                if work_dir is not None:
                    search_bases.append(work_dir)
                wdir_str = effective_vars.get(".workdir", "")
                if wdir_str:
                    wdir_p = Path(wdir_str)
                    if wdir_p not in search_bases:
                        search_bases.append(wdir_p)
            fpath = (search_bases[0] / raw_p).resolve() if search_bases else raw_p.resolve()
            for base_cand in (search_bases or [Path.cwd()]):
                cand_p = (base_cand / raw_p).resolve() if not raw_p.is_absolute() else raw_p.resolve()
                if cand_p.is_dir() and (cand_p / "SKILL.md").is_file():
                    fpath = (cand_p / "SKILL.md").resolve()
                    break
                if cand_p.is_file():
                    fpath = cand_p
                    break
                if not cand_p.suffix and cand_p.with_suffix(".md").is_file():
                    fpath = cand_p.with_suffix(".md").resolve()
                    break
            if fpath.is_dir() and (fpath / "SKILL.md").is_file():
                fpath = (fpath / "SKILL.md").resolve()
            if not fpath.is_file() and not fpath.suffix and fpath.with_suffix(".md").is_file():
                fpath = fpath.with_suffix(".md").resolve()
            if not fpath.is_file():
                raise SystemExit(f"{prog}: rule file not found: {item_name}")
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        _, body = _parse_md_text(raw, fpath.stem)
        rendered = _render_rule_vars(body, effective_vars).strip()
        if not rendered:
            return []
        rule_uid = str(fpath)
        if rule_invariance is not None and rule_uid not in rule_invariance:
            rule_invariance[rule_uid] = (
                _cond_is_invariant(cond_expr, dynamic_vars, prog)
                and _rule_template_is_invariant(raw_target_spec, dynamic_vars)
                and _rule_template_is_invariant(body, dynamic_vars)
            )
        used_keys = {m.group(1) for m in RULE_VAR_RE.finditer(body)}
        active_vars = {k: v for k, v in effective_vars.items() if k in used_keys}
        vars_s = f" ({', '.join(f'{k}={v}' for k, v in active_vars.items())})" if active_vars else ""
        prov = f"# [{' -> '.join(cur_trace)}]{vars_s}"
        return [(rule_uid, prov, rendered, list(base_chain))]

    s_clean = target_spec.strip()
    is_shorthand = _is_repo_shorthand_spec(s_clean) and pkg_id == s_clean
    raw_item = s_clean.split(":", 1)[1].strip() if ":" in s_clean else item_name
    repo_base = _split_pkg_ref(pkg_id, prog)[0]

    rk: str | None = None
    raw_body = ""
    up_raw: str | None = None
    if upstream_rules:
        up_pkg_rules: dict[str, tuple[str, str]] = {}
        up_uid_by_rk: dict[str, str] = {}
        for match_pkg in (repo_base.lower(), pkg_id.lower()):
            for up_uid, up_body in upstream_rules.items():
                if ":" not in up_uid:
                    continue
                up_pkg, up_item = up_uid.split(":", 1)
                up_rk = up_item.strip().lower()
                if up_pkg.strip().lower() == match_pkg and up_rk:
                    up_pkg_rules[up_rk] = _parse_md_text(up_body, up_rk)
                    up_uid_by_rk[up_rk] = up_uid
        if up_pkg_rules:
            rk = _match_rule_in_dict(item_name, up_pkg_rules, repo_shorthand=is_shorthand)
            if rk is not None:
                claimed_uid = up_uid_by_rk[rk]
                up_raw = upstream_rules[claimed_uid]
                if claimed_upstream_rules is not None:
                    claimed_upstream_rules.add(claimed_uid)

    if rk is None and _is_embedded_producer_pkg(pkg_id, work_dir=work_dir):
        emb_rules = _embedded_producer_rules()
        emb_hit = _match_rule_in_dict(item_name, emb_rules, repo_shorthand=False)
        if emb_hit is not None:
            rk = emb_hit
            raw_body = emb_rules[rk][1].strip()
            if pkg_id == ".":
                pkg_id = PRODUCER_NAME
                repo_base = PRODUCER_NAME

    if rk is None:
        if _is_embedded_producer_pkg(pkg_id, work_dir=work_dir):
            pkg_dir = _locate_existing_pkg_dir(pkg_id, work_dir=work_dir)
            rules_dict = _load_package_from_dir(pkg_dir)[0] if pkg_dir is not None else {}
            for ek, ev in _embedded_producer_rules().items():
                rules_dict.setdefault(ek, ev)
        else:
            pkg_dir = _resolve_package_dir(pkg_id, work_dir=work_dir, refresh=refresh)
            rules_dict, _ = _load_package_from_dir(pkg_dir)

        rk = _match_rule_in_dict(item_name, rules_dict, repo_shorthand=is_shorthand)
        if rk is not None:
            raw_body = rules_dict[rk][1].strip()
        else:
            rel_match = (
                None
                if (is_shorthand or pkg_dir is None)
                else _resolve_package_rel_file(pkg_dir, raw_item, (".md",))
            )
            if rel_match is None:
                avail_r = sorted(rules_dict.keys())
                raise SystemExit(
                    f"{prog}: unknown rule {item_name!r} in package {pkg_id!r} (available rules: {', '.join(avail_r)})"
                )
            rk, fpath = rel_match
            raw_body = _parse_md_text(fpath.read_text(encoding="utf-8", errors="replace"), rk)[1].strip()

    canonical_uid = f"{pkg_id}:{rk}"
    unpinned_uid = f"{repo_base}:{rk}"
    if up_raw is None and upstream_rules is not None:
        if canonical_uid in upstream_rules:
            up_raw = upstream_rules[canonical_uid]
            if claimed_upstream_rules is not None:
                claimed_upstream_rules.add(canonical_uid)
        elif unpinned_uid in upstream_rules:
            up_raw = upstream_rules[unpinned_uid]
            if claimed_upstream_rules is not None:
                claimed_upstream_rules.add(unpinned_uid)
    body_for_render = _parse_md_text(up_raw, canonical_uid)[1].strip() if up_raw is not None else raw_body
    rendered = _render_rule_vars(body_for_render, effective_vars).strip()
    if not rendered:
        return []
    if rule_invariance is not None and canonical_uid not in rule_invariance:
        rule_invariance[canonical_uid] = (
            _cond_is_invariant(cond_expr, dynamic_vars, prog)
            and _rule_template_is_invariant(raw_target_spec, dynamic_vars)
            and _rule_template_is_invariant(body_for_render, dynamic_vars)
        )
    used_keys = {m.group(1) for m in RULE_VAR_RE.finditer(body_for_render)}
    active_vars = {k: v for k, v in effective_vars.items() if k in used_keys}
    trace_chain = (
        [*cur_trace, f"agents/{rk}.md"]
        if (len(cur_trace) > 1 and cur_trace[-1].startswith("if "))
        else [*(cur_trace[:-1] if len(cur_trace) > 1 else cur_trace), f"agents/{rk}.md"]
    )
    vars_s = f" ({', '.join(f'{k}={v}' for k, v in active_vars.items())})" if active_vars else ""
    prov = f"# [{' -> '.join(trace_chain)}]{vars_s}"
    return [(canonical_uid, prov, rendered, list(base_chain))]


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


def format_collected_rules(
    items: list[tuple[str, str, str, list[str]]],
    verbose: bool = False,
    boundary: str | None = None,
) -> str:
    seen: set[str] = set()
    chunks: list[str] = []
    for item in items:
        uid, prov, body = item[0], item[1], item[2]
        if uid in seen:
            continue
        seen.add(uid)
        chain = list(item[3]) if len(item) > 3 else []
        chunk = f"{prov}\n{body}" if verbose else body
        if boundary:
            chunk = wrap_bundle_fragment(
                boundary,
                {
                    "kind": "rule",
                    "id": uid,
                    "chain": chain,
                },
                chunk,
            )
        chunks.append(chunk)
    sep = "\n\n" if verbose else "\n"
    return sep.join(chunks)


def render_directive(
    kind: str,
    target_spec: str,
    excludes: list[str] | None = None,
    cli_vars: dict[str, str] | None = None,
    work_dir: Path | None = None,
    refresh: bool = False,
    default_pkg: str | None = None,
    verbose: bool = False,
) -> str:
    items = collect_directive_items(
        kind,
        target_spec,
        excludes=excludes,
        cli_vars=cli_vars,
        work_dir=work_dir,
        refresh=refresh,
        default_pkg=default_pkg,
    )
    return format_collected_rules(items, verbose=verbose)


def _write_catalog_section(
    pkg_label: str,
    target_prefix: str,
    rules_dict: dict[str, tuple[str, str]],
    bundles_dict: dict[str, tuple[str, str]],
    include_empty_rules_header: bool = True,
) -> None:
    if bundles_dict:
        sys.stdout.write(f"\nBundles in '{pkg_label}' (use as 'bundle {target_prefix}<bundle>'):\n")
        for k, (desc, body) in bundles_dict.items():
            target_tag = f"{target_prefix}{k}"
            sys.stdout.write(f"  {target_tag:<38}  {desc}\n")
            for cond_expr, line in strip_if_blocks_and_lines(body):
                if not cond_expr:
                    cond_s = ""
                elif cond_expr == "else" or cond_expr.startswith("elif "):
                    cond_s = f"{cond_expr} "
                else:
                    cond_s = f"if {cond_expr} "
                sys.stdout.write(f"  {'':<38}    {cond_s}{line}\n")
    if rules_dict or include_empty_rules_header:
        sys.stdout.write(f"\nAtomic rules in '{pkg_label}' (use as 'rule {target_prefix}<rule>'):\n")
        for k, (desc, _) in rules_dict.items():
            target_tag = f"{target_prefix}{k}"
            sys.stdout.write(f"  {target_tag:<38}  {desc}\n")


def _referenced_packages_in_spec(spec_file: Path) -> list[str]:
    if not spec_file.is_file():
        return []
    try:
        raw_text = spec_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    pkgs: list[str] = []
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not (stripped.startswith("bundle ") or stripped.startswith("rule ")):
            continue
        try:
            parts = shlex.split(stripped)
        except ValueError:
            continue
        if len(parts) < 2:
            continue
        kind = parts[0]
        if kind == "rule":
            try:
                tokens, _ = _parse_rule_directive_tokens(parts[1:], prog_name(), work_dir=spec_file.parent)
            except SystemExit:
                tokens = [t for t in parts[1:] if "=" not in t]
        else:
            tokens = [t for t in parts[1:] if "=" not in t][:1]
        for tok in tokens:
            if "{" in tok or tok.startswith(("http://", "https://", "file://")):
                continue
            if ":" in tok:
                pkg = tok.split(":", 1)[0].strip()
            elif _is_repo_shorthand_spec(tok) or _is_local_path_spec(tok):
                pkg = tok.strip()
            else:
                continue
            if pkg and pkg not in pkgs:
                if _is_local_path_spec(pkg) and not ((spec_file.parent / pkg).resolve() / "agents").is_dir():
                    continue
                pkgs.append(pkg)
    return pkgs


def cmd_list_rules(pkg_id: str | None = None, work_dir: Path | None = None) -> int:
    wdir = (work_dir if work_dir is not None else Path.cwd()).resolve()
    bvars = builtin_vars(wdir)
    sys.stdout.write("Built-in variables (usable in 'if' conditions and rule templates):\n")
    sys.stdout.write(f"  {'.os':<38}  Active operating system (linux, macos; current: {bvars['.os']!r})\n")
    sys.stdout.write(f"  {'.vcs':<38}  Detected repository VCS (git, cvs, or ''; current: {bvars['.vcs']!r})\n")
    sys.stdout.write(f"  {'.piped':<38}  Set to '1' when stdin prompt text is present, else '' (current: {bvars['.piped']!r})\n")
    sys.stdout.write(f"  {'.workdir':<38}  Canonical resolved target Workdir (current: {bvars['.workdir']!r})\n")
    sys.stdout.write(f"  {'.dir':<38}  Canonical resolved root {SPEC_FILE_NAME} directory (current: {bvars['.dir']!r})\n")
    if pkg_id is not None:
        rules_dict, bundles_dict = _get_package_catalog(pkg_id, work_dir=wdir)
        _write_catalog_section(pkg_id, f"{pkg_id}:", rules_dict, bundles_dict, include_empty_rules_header=True)
        return 0

    printed_any = False
    local_rules, local_bundles = _load_package_from_dir(wdir)
    if _is_embedded_producer_pkg(".", work_dir=wdir):
        for ek, ev in _embedded_producer_rules().items():
            local_rules.setdefault(ek, ev)
        local_rules = dict(sorted(local_rules.items()))
    if local_rules or local_bundles:
        _write_catalog_section("agents/", "", local_rules, local_bundles, include_empty_rules_header=False)
        printed_any = True

    for ref_pkg in _referenced_packages_in_spec(wdir / SPEC_FILE_NAME):
        try:
            r_dict, b_dict = _get_package_catalog(ref_pkg, work_dir=wdir)
        except SystemExit:
            continue
        if r_dict or b_dict:
            _write_catalog_section(ref_pkg, f"{ref_pkg}:", r_dict, b_dict, include_empty_rules_header=False)
            printed_any = True

    if not printed_any:
        prog = prog_name()
        sys.stdout.write(
            f"\nNo local agents/ catalog or {SPEC_FILE_NAME} packages found in {wdir} "
            f"(run '{prog} --list <owner>/<repo>' to inspect a package).\n"
        )
    return 0


def _git_run(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


def _git_head(repo_root: Path) -> str:
    return _git_run(repo_root, "rev-parse", "--short", "HEAD").stdout.strip()


def _refresh_cached_repo(repo_root: Path) -> tuple[str, str]:
    before = _git_head(repo_root)
    for args in (("fetch", "--depth", "1", "--force", "origin"), ("reset", "--hard", "FETCH_HEAD")):
        r = _git_run(repo_root, *args)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or f"git {args[0]} failed")
    return before, _git_head(repo_root)


def cmd_update_cache() -> int:
    prog = prog_name()
    root = cache_dir_path()
    pdir = root / "packages"
    udir = root / "urls"
    counts = {"updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}
    if pdir.is_dir():
        for git_dir in sorted(pdir.rglob(".git")):
            repo_root = git_dir.parent
            label = f"package {repo_root.relative_to(pdir).as_posix()}"
            try:
                before, after = _refresh_cached_repo(repo_root)
            except RuntimeError as exc:
                counts["failed"] += 1
                sys.stderr.write(f"{prog}: {label}: failed: {exc}\n")
                continue
            if before == after:
                counts["unchanged"] += 1
                sys.stdout.write(f"{label}: up to date ({after})\n")
            else:
                counts["updated"] += 1
                sys.stdout.write(f"{label}: updated {before} -> {after}\n")
    if udir.is_dir():
        cached = sorted(p for p in udir.iterdir() if p.is_file() and not p.name.endswith(URL_ORIGIN_SUFFIX))
        for cpath in cached:
            origin = cpath.with_name(cpath.name + URL_ORIGIN_SUFFIX)
            if not origin.is_file():
                counts["skipped"] += 1
                sys.stdout.write(f"url {cpath.name}: skipped (source URL not recorded; re-fetch with --refresh)\n")
                continue
            url = origin.read_text(encoding="utf-8").strip()
            label = f"url {url}"
            try:
                data = _download_url_text(url)
            except Exception as exc:
                counts["failed"] += 1
                sys.stderr.write(f"{prog}: {label}: failed: {exc}\n")
                continue
            if cpath.read_text(encoding="utf-8", errors="replace") == data:
                counts["unchanged"] += 1
                sys.stdout.write(f"{label}: unchanged\n")
            else:
                cpath.write_text(data, encoding="utf-8")
                counts["updated"] += 1
                sys.stdout.write(f"{label}: updated\n")
    if sum(counts.values()) == 0:
        sys.stdout.write(f"No cached packages or URL files in {root}\n")
        return 0
    sys.stdout.write(
        "Refreshed cache: "
        f"{counts['updated']} updated, {counts['unchanged']} unchanged, "
        f"{counts['skipped']} skipped, {counts['failed']} failed.\n"
    )
    return 1 if counts["failed"] else 0
