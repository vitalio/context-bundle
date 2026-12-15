from __future__ import annotations

import fnmatch
import os
import shlex
import sys
import tempfile
from pathlib import Path

from src.header import AGENTS_MD_NAME, SPEC_FILE_NAME
from src.core import prog_name
from src.rules_engine import (
    RULE_VAR_RE,
    _embedded_producer_rules,
    _find_bundle_file_in_pkg,
    _is_embedded_producer_pkg,
    _is_local_path_spec,
    _is_repo_shorthand_spec,
    _load_package_from_dir,
    _match_rule_in_dict,
    _parse_rule_directive_tokens,
    _parse_target_spec,
    _resolve_bundle_context,
    _resolve_package_dir,
    _resolve_package_rel_file,
    package_slug,
    parse_bundle_ast,
)
from src.agents_md import CompiledBlock, file_sha256, find_compiled_span, render_compiled_block, replace_compiled_block
from src.bundle import (
    _close_compiled_overlay,
    _open_compiled_overlay,
    _qualify_nested_target,
    _resolve_spec_path,
    find_spec_file,
    is_spec_trusted,
    trust_spec_file,
)

_URL_PREFIXES = ("http://", "https://", "file://")


class _PackageCollector:
    """Collect every package .md/.bundle file reachable from a spec across all if/else branches.

    Template placeholders in targets become wildcards, so dynamic targets such as
    role/{{role}} embed every matching package item.
    """

    def __init__(self, spec_dir: Path, prog: str) -> None:
        self.spec_dir = spec_dir
        self.prog = prog
        self.files: dict[tuple[str, str], str] = {}
        self.visited: set[str] = set()

    def fail(self, msg: str) -> SystemExit:
        return SystemExit(f"{self.prog}: cannot compile: {msg}")

    def embed(self, pkg_id: str, pkg_dir: Path, path: Path) -> None:
        if _is_local_path_spec(pkg_id) or Path(pkg_id).is_absolute():
            return
        rel = path.resolve().relative_to(pkg_dir.resolve()).as_posix()
        if not rel.startswith("agents/"):
            raise self.fail(f"package file {pkg_id}:{rel} is outside agents/")
        self.files[(package_slug(pkg_id), rel)] = path.read_text(encoding="utf-8", errors="replace")

    def agents_file(self, pkg_dir: Path, key: str, suffix: str) -> Path:
        root = pkg_dir / "agents"
        cand = root / f"{key}{suffix}"
        if cand.is_file():
            return cand
        if suffix == ".md" and (root / key / "SKILL.md").is_file():
            return root / key / "SKILL.md"
        for p in sorted(root.rglob(f"*{suffix}")):
            if suffix == ".md" and p.name.upper() == "SKILL.MD" and p.parent != root:
                rel_k = p.parent.relative_to(root).as_posix().lower()
            else:
                rel_k = p.relative_to(root).with_suffix("").as_posix().lower()
            if rel_k == key:
                return p
        raise self.fail(f"package file for {key!r} not found in {pkg_dir}")

    def walk(self, text: str, bundle_dir: Path, default_pkg: str | None, pkg_dir: Path | None) -> None:
        def visit(nodes: list[tuple[str, object]]) -> None:
            for n_kind, payload in nodes:
                if n_kind == "if_chain":
                    for _cond, _trace, body in payload:  # type: ignore[misc]
                        visit(body)
                    continue
                line = RULE_VAR_RE.sub("*", str(payload)).strip()
                if not line.startswith(("bundle ", "rule ")):
                    continue
                try:
                    parts = shlex.split(line)
                except ValueError as exc:
                    raise self.fail(f"invalid line {line!r}: {exc}") from None
                if parts[0] == "bundle":
                    targets, _vars = _parse_rule_directive_tokens(parts[1:], self.prog)
                    if len(targets) > 1:
                        raise SystemExit(
                            f"{self.prog}: unexpected argument {targets[1]!r} after target {targets[0]!r}"
                        )
                    self.bundle(targets[0], bundle_dir, default_pkg, pkg_dir)
                else:
                    targets, _vars = _parse_rule_directive_tokens(
                        parts[1:],
                        self.prog,
                        default_pkg=default_pkg,
                        work_dir=self.spec_dir,
                    )
                    for target in targets:
                        self.rule(target, bundle_dir, default_pkg, pkg_dir)

        visit(parse_bundle_ast(text, self.prog))

    def bundle(self, target: str, bundle_dir: Path, default_pkg: str | None, pkg_dir: Path | None) -> None:
        if target.startswith(_URL_PREFIXES):
            raise self.fail(f"URL bundle {target!r} cannot be embedded")
        lookup = _qualify_nested_target(target, self.spec_dir, bundle_dir, default_pkg, pkg_dir, self.prog, kind="bundle")
        if "*" in lookup:
            pkg_id, item = _parse_target_spec(
                lookup, default_pkg=default_pkg, allow_repo_shorthand=True, work_dir=self.spec_dir, kind="bundle"
            )
            if pkg_id in ("__file__", "__url__") or "*" in pkg_id:
                raise self.fail(f"templated bundle target {target!r} must name a package item")
            _, bundles = _load_package_from_dir(_resolve_package_dir(pkg_id, work_dir=self.spec_dir))
            keys = fnmatch.filter(bundles, item)
            if not keys:
                raise self.fail(f"no bundles match {target!r} in package {pkg_id!r}")
            for key in keys:
                self.bundle(f"{pkg_id}:{key}", self.spec_dir, None, None)
            return
        canonical, body, child_pkg, child_pkg_dir, child_bdir = _resolve_bundle_context(
            lookup, work_dir=self.spec_dir, default_pkg=default_pkg
        )
        if canonical in self.visited:
            return
        self.visited.add(canonical)
        if child_pkg is not None and child_pkg_dir is not None:
            ik = canonical.rsplit(":", 1)[1]
            bfile = _find_bundle_file_in_pkg(child_pkg_dir, ik)
            if bfile is None:
                rel_match = _resolve_package_rel_file(child_pkg_dir, ik, (".bundle",))
                bfile = rel_match[1] if rel_match is not None else None
            if bfile is None:
                raise self.fail(f"bundle file for {canonical!r} not found")
            self.embed(child_pkg, child_pkg_dir, bfile)
        self.walk(body, child_bdir if child_bdir is not None else self.spec_dir, child_pkg, child_pkg_dir)

    def rule(self, target: str, bundle_dir: Path, default_pkg: str | None, pkg_dir: Path | None) -> None:
        if target.startswith(_URL_PREFIXES):
            raise self.fail(f"URL rule {target!r} cannot be embedded")
        qual = _qualify_nested_target(target, self.spec_dir, bundle_dir, default_pkg, pkg_dir, self.prog, kind="rule")
        pkg_id, item = _parse_target_spec(
            qual, default_pkg=default_pkg, allow_repo_shorthand=True, work_dir=self.spec_dir, kind="rule"
        )
        if pkg_id == "__url__":
            raise self.fail(f"URL rule {target!r} cannot be embedded")
        if pkg_id == "__file__" or _is_local_path_spec(pkg_id) or Path(pkg_id).is_absolute():
            return
        if "*" in pkg_id:
            raise self.fail(f"templated rule target {target!r} must name a package")
        if _is_embedded_producer_pkg(pkg_id, work_dir=self.spec_dir):
            emb_rules = _embedded_producer_rules()
            if "*" in item:
                if fnmatch.filter(emb_rules, item):
                    return
            elif _match_rule_in_dict(item, emb_rules, repo_shorthand=False) is not None:
                return
        rule_dir = _resolve_package_dir(pkg_id, work_dir=self.spec_dir)
        rules, _ = _load_package_from_dir(rule_dir)
        if "*" in item:
            keys = fnmatch.filter(rules, item)
            if not keys:
                raise self.fail(f"no rules match {target!r} in package {pkg_id!r}")
        else:
            is_shorthand = _is_repo_shorthand_spec(qual.strip()) and pkg_id == qual.strip()
            key = _match_rule_in_dict(item, rules, repo_shorthand=is_shorthand)
            if key is None:
                raw_item = qual.split(":", 1)[1].strip() if ":" in qual else item
                rel_match = None if is_shorthand else _resolve_package_rel_file(rule_dir, raw_item, (".md",))
                if rel_match is None:
                    raise self.fail(f"unknown rule {item!r} in package {pkg_id!r}")
                self.embed(pkg_id, rule_dir, rel_match[1])
                return
            keys = [key]
        for key in keys:
            self.embed(pkg_id, rule_dir, self.agents_file(rule_dir, key, ".md"))


def _write_atomic(path: Path, text: str) -> None:
    mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def cmd_compile(argv: list[str]) -> int:
    """Compile .context.bundle (or -f SPEC) into the delimited block of DIR/AGENTS.md."""
    prog = prog_name()
    usage = f"{prog}: usage: {prog} --compile [-f SPEC] [-C DIR]"
    work_dir: Path | None = None
    spec_path: Path | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-f", "--file", "-C", "--dir"):
            if i + 1 >= len(argv):
                raise SystemExit(f"{prog}: {a} requires a path")
            if a in ("-f", "--file"):
                spec_path = Path(argv[i + 1])
            else:
                work_dir = Path(argv[i + 1]).expanduser()
            i += 2
        else:
            raise SystemExit(usage)
    wdir = (work_dir if work_dir is not None else Path.cwd()).resolve()
    if not wdir.is_dir():
        sys.stderr.write(f"{prog}: directory not found: {wdir}\n")
        return 2
    if spec_path is not None:
        source = _resolve_spec_path(wdir, spec_path, prog)
    else:
        found = find_spec_file(wdir)
        if found is None:
            sys.stderr.write(f"{prog}: {SPEC_FILE_NAME} not found in {wdir}\n")
            return 2
        source = found
    if source.parent != wdir:
        sys.stderr.write(f"{prog}: compile source must be in {wdir}: {source}\n")
        return 2
    spec_text = source.read_text(encoding="utf-8")
    if source.name == AGENTS_MD_NAME or find_compiled_span(spec_text, label=source.name) is not None:
        sys.stderr.write(f"{prog}: cannot compile {source.name}: pass a .bundle spec, not a compiled block\n")
        return 2
    source_trusted = is_spec_trusted(source)
    collector = _PackageCollector(wdir, prog)
    collector.walk(spec_text, wdir, None, None)
    block = CompiledBlock({"source": source.name, "sha256": file_sha256(source)}, spec_text, collector.files)
    block_text = render_compiled_block(block)
    agents_md = wdir / AGENTS_MD_NAME
    current = agents_md.read_text(encoding="utf-8") if agents_md.is_file() else ""
    _write_atomic(agents_md, replace_compiled_block(current, block_text, label=agents_md.name))
    sys.stdout.write(
        f"{prog}: compiled {source.name} into {agents_md} ({len(collector.files)} embedded package files)\n"
    )
    if source_trusted:
        overlay = _open_compiled_overlay(block)
        try:
            resolved, digest = trust_spec_file(agents_md)
        finally:
            _close_compiled_overlay(overlay)
        sys.stdout.write(f"{prog}: trusted {resolved} (sha256:{digest})\n")
    else:
        sys.stderr.write(
            f"{prog}: warning: {source.name} is not trusted; run '{prog} --trust' "
            f"to allow shell commands from {AGENTS_MD_NAME}\n"
        )
    return 0
