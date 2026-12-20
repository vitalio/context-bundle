from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from src.header import (
    AGENTS_MD_NAME,
    EMBEDDED_BUNDLE_RULE_NAME,
    EMBEDDED_RULE_NAME,
    PRODUCER_NAME,
    VERSION,
)
from src.core import cache_dir_path, embedded_bundle_rule_text, embedded_rule_text, prog_name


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


def _prune_empty_ancestors(target: Path, root: Path) -> None:
    root_abs = Path(os.path.abspath(root))
    cur = Path(os.path.abspath(target))
    while cur != root_abs and root_abs in cur.parents:
        if cur.is_dir() and not cur.is_symlink():
            try:
                cur.rmdir()
            except OSError:
                break
        elif cur.exists() or cur.is_symlink():
            break
        cur = cur.parent


def _prune_empty_subdirs(root: Path, skip_git_repos: bool = False) -> None:
    if not root.is_dir() or root.is_symlink():
        return

    def _walk(cur: Path) -> None:
        try:
            children = list(cur.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.is_symlink():
                continue
            if skip_git_repos and (child.name == ".git" or (child / ".git").exists()):
                continue
            _walk(child)
            try:
                child.rmdir()
            except OSError:
                pass

    _walk(root)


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
    pdir = cache_dir_path() / "packages"
    cdir = pdir / slug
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
        _prune_empty_ancestors(cdir, pdir)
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
    req = urllib.request.Request(url, headers={"User-Agent": f"context-bundle/{VERSION}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8")


def _resolve_local_file_url(url: str, prog: str) -> Path:
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.netloc.lower() not in ("", "localhost"):
        raise SystemExit(
            f"{prog}: failed to fetch {url!r}: unsupported file:// host {parsed.netloc!r}"
        )
    if not parsed.path:
        raise SystemExit(f"{prog}: failed to fetch {url!r}: empty file path")
    try:
        pathname = urllib.request.url2pathname(parsed.path)
    except Exception as exc:
        raise SystemExit(f"{prog}: failed to fetch {url!r}: {exc}") from None
    local_path = Path(pathname)
    if not local_path.is_file():
        reason = (
            f"not a regular file: {local_path}"
            if local_path.exists()
            else f"file not found: {local_path}"
        )
        raise SystemExit(f"{prog}: failed to fetch {url!r}: {reason}")
    return local_path


def _fetch_url_file(url: str, refresh: bool = False) -> Path:
    prog = prog_name()
    if urllib.parse.urlsplit(url.strip()).scheme.lower() == "file":
        return _resolve_local_file_url(url, prog)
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
        _prune_empty_subdirs(pdir, skip_git_repos=True)
    if udir.is_dir():
        url_entries: set[Path] = set()
        bare_origins: list[Path] = []
        for p in udir.iterdir():
            if not p.is_file():
                continue
            if (
                p.name.endswith(URL_ORIGIN_SUFFIX)
                and not p.with_name(p.name + URL_ORIGIN_SUFFIX).is_file()
            ):
                stem_name = p.name[: -len(URL_ORIGIN_SUFFIX)]
                if stem_name:
                    url_entries.add(udir / stem_name)
                else:
                    bare_origins.append(p)
            else:
                url_entries.add(p)
        for origin in sorted(bare_origins):
            url = origin.read_text(encoding="utf-8", errors="replace").strip()
            origin.unlink(missing_ok=True)
            counts["updated"] += 1
            sys.stdout.write(f"url {url or origin.name}: pruned local file:// cache entry\n")
        for cpath in sorted(url_entries):
            origin = cpath.with_name(cpath.name + URL_ORIGIN_SUFFIX)
            if not origin.is_file():
                counts["skipped"] += 1
                sys.stdout.write(
                    f"url {cpath.name}: skipped (source URL not recorded; re-fetch with --refresh)\n"
                )
                continue
            url = origin.read_text(encoding="utf-8", errors="replace").strip()
            label = f"url {url or origin.name}"
            if not cpath.is_file() or url.lower().startswith("file://"):
                cpath.unlink(missing_ok=True)
                origin.unlink(missing_ok=True)
                counts["updated"] += 1
                sys.stdout.write(f"{label}: pruned local file:// cache entry\n")
                continue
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
        _prune_empty_subdirs(udir)
    if sum(counts.values()) == 0:
        sys.stdout.write(f"No cached packages or URL files in {root}\n")
        return 0
    sys.stdout.write(
        "Refreshed cache: "
        f"{counts['updated']} updated, {counts['unchanged']} unchanged, "
        f"{counts['skipped']} skipped, {counts['failed']} failed.\n"
    )
    return 1 if counts["failed"] else 0
