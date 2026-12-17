from __future__ import annotations

import hashlib
import re
import sys
import tempfile
from pathlib import Path

from src.header import AGENTS_MD_NAME, COMPILED_FORMAT_VERSION, SPEC_FILE_NAME
from src.core import prog_name
from src.packages import set_package_overlay

COMPILED_CLOSE = "<!-- /context:compiled -->"
_OPEN_RE = re.compile(r"<!-- context:compiled v(\d+)((?: [A-Za-z0-9_.-]+=\S*)*) -->")
_COMMENT_OPEN_RE = re.compile(r"<!-- context:(spec|bundle)(?: (\S+) (\S+))?")
_RULE_OPEN_RE = re.compile(r"<!-- context:(rule) (\S+) (\S+) -->")
_RULE_CLOSE = "<!-- /context:rule -->"
_COMMENT_CLOSE = "-->"


class CompiledBlock:
    """Compiled AGENTS.md block: header attributes, root spec text, and embedded package files.

    files maps (package slug, "agents/<path>") to the verbatim file text.
    """

    def __init__(self, attrs: dict[str, str], spec_text: str, files: dict[tuple[str, str], str]) -> None:
        self.attrs = attrs
        self.spec_text = spec_text
        self.files = files


def _fail(msg: str) -> SystemExit:
    return SystemExit(f"{prog_name()}: {msg}")


def _check_member(slug: str, rel: str) -> None:
    parts = [*slug.split("/"), *rel.split("/")]
    if (
        not slug
        or not rel.startswith("agents/")
        or not rel.endswith((".md", ".bundle"))
        or any(p in ("", ".", "..") for p in parts)
        or any(c.isspace() for c in slug + rel)
    ):
        raise _fail(f"invalid embedded file path {slug} {rel}")


def _check_content(kind: str, name: str, content: str) -> None:
    """Reject content lines the block parser would read as markers; inline mentions are fine."""
    for line in content.splitlines():
        if _OPEN_RE.fullmatch(line) or line == COMPILED_CLOSE or (kind == "rule" and line == _RULE_CLOSE):
            raise _fail(f"cannot embed {kind} {name}: content contains reserved marker line {line!r}")
    if kind != "rule" and _COMMENT_CLOSE in content:
        raise _fail(f"cannot embed {kind} {name}: content contains {_COMMENT_CLOSE!r}")


def find_compiled_span(text: str, label: str = AGENTS_MD_NAME) -> tuple[int, int] | None:
    """Return (start, end) offsets of the single compiled block (end excludes its newline)."""
    opens: list[int] = []
    closes: list[int] = []
    pos = 0
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if _OPEN_RE.fullmatch(bare):
            opens.append(pos)
        elif bare == COMPILED_CLOSE:
            closes.append(pos + len(bare))
        pos += len(line)
    if not opens and not closes:
        return None
    if len(opens) != 1 or len(closes) != 1 or closes[0] < opens[0]:
        raise _fail(f"malformed compiled block in {label}: expected exactly one opening and one closing marker")
    return opens[0], closes[0]


def compiled_line_range(text: str, label: str = AGENTS_MD_NAME) -> tuple[int, int] | None:
    """Return the 1-based inclusive line range of the compiled block, or None."""
    span = find_compiled_span(text, label)
    if span is None:
        return None
    return text.count("\n", 0, span[0]) + 1, text.count("\n", 0, span[1]) + 1


def strip_compiled_block(text: str, label: str = AGENTS_MD_NAME) -> str:
    """Return the user-authored text around the compiled block ("" when nothing remains)."""
    span = find_compiled_span(text, label)
    if span is None:
        return text
    head = text[: span[0]].rstrip()
    tail = text[span[1] :].lstrip("\r\n").rstrip()
    joined = "\n\n".join(p for p in (head, tail) if p)
    return f"{joined}\n" if joined else ""


def replace_compiled_block(text: str, block_text: str, label: str = AGENTS_MD_NAME) -> str:
    """Swap the compiled block in place, or append it after the user-authored text."""
    span = find_compiled_span(text, label)
    if span is not None:
        return text[: span[0]] + block_text + text[span[1] :]
    head = text.rstrip()
    return (f"{head}\n\n" if head else "") + block_text + "\n"


def compiled_block_digest(text: str, label: str = AGENTS_MD_NAME) -> str | None:
    """sha256 of the compiled block only, so user-authored edits keep trust intact."""
    span = find_compiled_span(text, label)
    if span is None:
        return None
    return hashlib.sha256(text[span[0] : span[1]].encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render_compiled_block(block: CompiledBlock) -> str:
    for k, v in block.attrs.items():
        if not v or any(c.isspace() for c in v):
            raise _fail(f"invalid compiled block attribute {k}={v!r}")
    attrs = "".join(f" {k}={v}" for k, v in block.attrs.items())
    spec_body = block.spec_text.strip("\n")
    _check_content("spec", "root spec", spec_body)
    out = [f"<!-- context:compiled v{COMPILED_FORMAT_VERSION}{attrs} -->", "<!-- context:spec", spec_body, _COMMENT_CLOSE]
    for (slug, rel), content in sorted(block.files.items()):
        _check_member(slug, rel)
        body = content.strip("\n")
        if rel.endswith(".bundle"):
            _check_content("bundle", f"{slug}:{rel}", body)
            out += [f"<!-- context:bundle {slug} {rel}", body, _COMMENT_CLOSE]
        else:
            _check_content("rule", f"{slug}:{rel}", body)
            out += [f"<!-- context:rule {slug} {rel} -->", body, _RULE_CLOSE]
    out.append(COMPILED_CLOSE)
    return "\n".join(out)


def parse_compiled_block(text: str, label: str = AGENTS_MD_NAME) -> CompiledBlock | None:
    """Parse the compiled block of an AGENTS.md text; None when the text has no block."""
    span = find_compiled_span(text, label)
    if span is None:
        return None
    lines = text[span[0] : span[1]].splitlines()
    m_open = _OPEN_RE.fullmatch(lines[0])
    assert m_open is not None
    if m_open.group(1) != COMPILED_FORMAT_VERSION:
        raise _fail(
            f"unsupported compiled block format v{m_open.group(1)} in {label} (run '{prog_name()} --compile')"
        )
    attrs = dict(tok.split("=", 1) for tok in m_open.group(2).split())
    body = lines[1:-1]
    spec_text: str | None = None
    files: dict[tuple[str, str], str] = {}
    i = 0
    while i < len(body):
        ln = body[i]
        if not ln.strip():
            i += 1
            continue
        m_comment = _COMMENT_OPEN_RE.fullmatch(ln)
        m_rule = _RULE_OPEN_RE.fullmatch(ln)
        if m_comment is None and m_rule is None:
            raise _fail(f"unexpected line in compiled block of {label}: {ln!r}")
        end_marker = _COMMENT_CLOSE if m_comment is not None else _RULE_CLOSE
        try:
            j = body.index(end_marker, i + 1)
        except ValueError:
            raise _fail(f"unterminated section {ln!r} in compiled block of {label}") from None
        content = "\n".join(body[i + 1 : j])
        if m_comment is not None and m_comment.group(1) == "spec":
            if m_comment.group(2) is not None or spec_text is not None:
                raise _fail(f"duplicate or invalid spec section in compiled block of {label}")
            spec_text = content
        else:
            m_file = m_comment if m_comment is not None else m_rule
            assert m_file is not None
            slug, rel = m_file.group(2), m_file.group(3)
            if slug is None or rel is None:
                raise _fail(f"invalid section header in compiled block of {label}: {ln!r}")
            _check_member(slug, rel)
            if (m_comment is not None) != rel.endswith(".bundle"):
                raise _fail(f"section kind does not match file {slug} {rel} in compiled block of {label}")
            if (slug, rel) in files:
                raise _fail(f"duplicate embedded file {slug} {rel} in compiled block of {label}")
            files[(slug, rel)] = content
        i = j + 1
    if spec_text is None:
        raise _fail(f"compiled block in {label} has no spec section")
    return CompiledBlock(attrs, spec_text, files)


def materialize_packages(block: CompiledBlock, root: Path) -> None:
    """Write embedded package files to root/<slug>/agents/... for offline package resolution."""
    base = root.resolve()
    for (slug, rel), content in block.files.items():
        _check_member(slug, rel)
        target = (base / slug / rel).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            raise _fail(f"invalid embedded file path {slug} {rel}") from None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content + "\n", encoding="utf-8")


def find_spec_file(start_dir: Path | None = None) -> Path | None:
    cur = (start_dir if start_dir is not None else Path.cwd()).resolve()
    candidate = cur / SPEC_FILE_NAME
    return candidate if candidate.is_file() else None


def _compiled_block_of(path: Path) -> CompiledBlock | None:
    return parse_compiled_block(path.read_text(encoding="utf-8", errors="replace"), label=path.name)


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
