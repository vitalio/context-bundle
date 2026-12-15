from __future__ import annotations

import json
import os
import re
import shlex
import sys
import urllib.parse
from pathlib import Path

from src.header import PRODUCER_NAME, VAR_NAME_PATTERN
from src.core import prog_name
from src.packages import (
    _embedded_producer_rules,
    _fetch_url_file,
    _find_bundle_file_in_pkg,
    _is_embedded_producer_pkg,
    _is_local_path_spec,
    _is_repo_shorthand_spec,
    _is_url_spec,
    _load_package_from_dir,
    _locate_existing_pkg_dir,
    _match_bundle_in_dict,
    _match_rule_in_dict,
    _parse_md_text,
    _resolve_package_dir,
    _resolve_package_rel_file,
    _resolve_relative_url_target,
    _split_pkg_ref,
    _target_exists_in_pkg,
)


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


def _split_cond_values(expected: str, tok: str, cond_expr: str, prog: str) -> tuple[str, ...]:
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
    return tuple(dict.fromkeys(parts))


def _parse_if_condition_clauses(cond_expr: str, prog: str) -> list[list[tuple[str, str, tuple[str, ...]]]]:
    s = cond_expr.strip()
    if s.endswith(":"):
        raise SystemExit(f"{prog}: trailing ':' is not allowed in condition {cond_expr!r}")
    try:
        tokens = shlex.split(s)
    except ValueError as exc:
        raise SystemExit(f"{prog}: invalid condition {cond_expr!r}: {exc}")
    if not tokens:
        raise SystemExit(f"{prog}: empty if condition")
    clauses: list[list[tuple[str, str, tuple[str, ...]]]] = []
    cur_clause: list[tuple[str, str, tuple[str, ...]]] = []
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
            allowed = ("",)
        else:
            k_clean = tok.strip()
            op = "!="
            allowed = ("",)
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


def _validate_if_condition_tokens(cond_expr: str, prog: str) -> list[tuple[str, str, tuple[str, ...]]]:
    return [pred for clause in _parse_if_condition_clauses(cond_expr, prog) for pred in clause]


def _negate_if_predicate(
    pred: tuple[str, str, tuple[str, ...]],
) -> tuple[str, str, tuple[str, ...]]:
    op, k, allowed = pred
    return ("!=" if op == "=" else "=", k, allowed)


def _format_if_predicate(op: str, k: str, allowed: tuple[str, ...]) -> str:
    if allowed == ("",):
        return f"!{k}" if op == "=" else k
    joined = "|".join(allowed)
    if any(ch.isspace() or ch in "\"'\\" for ch in joined):
        return f"{k}{op}{shlex.quote(joined)}"
    return f"{k}{op}{joined}"


def negate_if_condition(cond_expr: str, prog: str | None = None) -> str:
    p = prog or prog_name()
    neg_clauses: list[list[str]] = [[]]
    for clause in _parse_if_condition_clauses(cond_expr, p):
        neg_preds = [_format_if_predicate(*_negate_if_predicate(pred)) for pred in clause]
        neg_clauses = [
            [*prefix, *([np] if np not in prefix else [])]
            for prefix in neg_clauses
            for np in neg_preds
        ]
    return " or ".join(" and ".join(c) for c in neg_clauses if c)


def conjoin_if_conditions(conds: list[str], prog: str | None = None) -> str:
    active = [c.strip() for c in conds if c and c.strip()]
    if not active:
        return ""
    if len(active) == 1:
        return active[0]
    p = prog or prog_name()
    parsed = [_parse_if_condition_clauses(c, p) for c in active]
    if all(len(clauses) == 1 for clauses in parsed):
        return " and ".join(active)
    total_clauses = 1
    for clauses in parsed:
        total_clauses *= len(clauses)
        if total_clauses > 64:
            return " and ".join(active)
    acc: list[list[str]] = [[]]
    for clauses in parsed:
        formatted_clauses = [
            [_format_if_predicate(*pred) for pred in clause]
            for clause in clauses
        ]
        next_acc: list[list[str]] = []
        for prefix in acc:
            for fc in formatted_clauses:
                merged = list(prefix)
                for tok in fc:
                    if tok not in merged:
                        merged.append(tok)
                next_acc.append(merged)
        acc = next_acc
    return " or ".join(" and ".join(c) for c in acc if c)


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

    def walk(nodes: list[tuple[str, object]], stack: list[tuple[str, str]]) -> None:
        for kind, payload in nodes:
            if kind == "line":
                if not stack:
                    comb: str | None = None
                elif len(stack) == 1:
                    comb = stack[0][0]
                else:
                    comb = conjoin_if_conditions([eff for _lbl, eff in stack], p) or None
                out.append((comb, str(payload)))
            elif kind == "if_chain":
                negated_priors: list[str] = []
                for idx, (b_cond, trace_c, body) in enumerate(payload):  # type: ignore[misc]
                    if b_cond is None:
                        label = "else"
                        eff_cond = conjoin_if_conditions(negated_priors, p)
                    else:
                        label = trace_c if idx == 0 else f"elif {trace_c}"
                        eff_cond = conjoin_if_conditions([*negated_priors, b_cond], p)
                        negated_priors.append(negate_if_condition(b_cond, p))
                    walk(body, [*stack, (label, eff_cond)])

    walk(parse_bundle_ast(raw_text, p), [])
    return out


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


def _parse_directive_tokens(tokens: list[str], prog: str) -> tuple[str, dict[str, str]]:
    if not tokens:
        raise SystemExit(f"{prog}: missing target in bundle/rule directive")
    targets, vars_map = _parse_rule_directive_tokens(tokens, prog)
    if len(targets) > 1:
        raise SystemExit(f"{prog}: unexpected argument {targets[1]!r} after target {targets[0]!r}")
    return targets[0], vars_map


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


def collect_directive_items(
    kind: str,
    target_spec: str,
    cli_vars: dict[str, str] | None = None,
    work_dir: Path | None = None,
    refresh: bool = False,
    default_pkg: str | None = None,
    trace_prefix: list[str] | None = None,
    piped: bool = False,
    chain: list[str] | None = None,
    cond_expr: str | None = None,
    dynamic_vars: set[str] | None = None,
    rule_invariance: dict[str, bool] | None = None,
    upstream_rules: dict[str, str] | None = None,
    claimed_upstream_rules: set[str] | None = None,
) -> list[tuple[str, str, str, list[str]]]:
    """Returns list of (rule_uid, provenance_comment, rendered_body, chain)."""
    prog = prog_name()
    if kind != "rule":
        raise SystemExit(f"{prog}: directive kind must be 'rule' (got {kind!r})")

    effective_vars = {**builtin_vars(work_dir, piped=piped), **(cli_vars or {})}
    raw_target_spec = target_spec
    target_spec = _render_rule_vars(target_spec, effective_vars)
    base_chain = list(chain) if chain else []
    cur_trace = list(trace_prefix or [f"{kind} {target_spec}"])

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
