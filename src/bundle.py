from __future__ import annotations

import os
import re
import secrets
import shlex
import stat
import sys
from pathlib import Path

from src.header import (
    EMBEDDED_RULE_ID,
    EMBEDDED_RULE_NAME,
    PRODUCER_NAME,
    PROMPT_HEADER,
    PROTOCOL_VERSION,
    RULES_HEADER,
    SCOPE_SYSTEM,
    SCOPE_USER,
    SPEC_FILE_NAME,
    VAR_NAME_PATTERN,
)
from src.core import (
    _render_rule_vars,
    builtin_vars,
    embedded_rule_text,
    env_vars,
    prog_name,
    wrap_bundle_fragment,
)
from src.tree import approx_tokens
from src.packages import _parse_md_text
from src.rules_engine import (
    _parse_directive_tokens,
    collect_directive_items,
    format_collected_rules,
)
from src.agents_md import (
    CompiledBlock,
    _close_compiled_overlay,
    _compiled_block_of,
    _default_spec_file,
    _open_compiled_overlay,
    _resolve_spec_path,
    file_sha256,
)
from src.includes import (
    IncludeSpan,
    _expand_include,
    _is_within_root,
    display_path,
    merge_spans,
    read_span,
    render_span,
    span_from_fragment,
)
from src.upstream import (
    PipedInput,
    meta_chain,
    parse_stdin_pipe,
    resolve_fragment_scope,
    strip_section_header,
)
from src.trust import _run_spec_command, trust_spec_file
from src.bundle_spec import CmdOptions, _normalize_header_name, _sanitize_header_value, parse_spec


def default_spec_template(prog: str | None = None) -> str:
    cmd = prog or prog_name()
    lines = [
        f"# {SPEC_FILE_NAME} — root context bundle for '{cmd}'",
        "# Directives:",
        "#   bundle <owner>/<repo>[:<name>] [key=val ...]",
        "#   rule <owner>/<repo>[:<name...>] [key=val ...]",
        "#   file[(system|user)] <path|glob|slice...>  (or file[(user)] $(<shell command>))",
        "#   cmd[(system|user, k=v,...)] <shell command>",
        "#   prompt[(system|user)] <text>",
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


def env_plain() -> bool:
    raw = os.environ.get("CONTEXT_BUNDLE_PLAIN", "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _run_cmd(
    cmd_str: str,
    cwd: Path,
    *,
    show_progress: bool = True,
    tty_path: str | Path = "/dev/tty",
) -> tuple[int, str, int]:
    return _run_spec_command(cmd_str, cwd, show_progress=show_progress, tty_path=tty_path)


def _truncate_cmd_output(
    out: str,
    opts: CmdOptions,
) -> tuple[str, bool, str | None]:
    if not out:
        return out, False, None
    max_lines = opts.max_lines
    max_tokens = opts.max_tokens
    if max_lines <= 0 and max_tokens <= 0:
        return out, False, None
    lines = out.split("\n")
    total_lines = len(lines)
    total_tokens = approx_tokens(out)
    exceeds_lines = max_lines > 0 and total_lines > max_lines
    exceeds_tokens = max_tokens > 0 and total_tokens > max_tokens
    if not exceeds_lines and not exceeds_tokens:
        return out, False, None

    candidate_count = min(total_lines, max_lines) if max_lines > 0 else total_lines
    max_chars = max_tokens * 4
    kept_count = candidate_count
    hit_tokens = False
    acc_chars = 0
    if max_tokens > 0:
        kept_count = 0
        for idx in range(candidate_count):
            add_chars = len(lines[idx]) + (1 if idx > 0 else 0)
            if acc_chars + add_chars > max_chars:
                hit_tokens = True
                break
            acc_chars += add_chars
            kept_count += 1

    if hit_tokens and (kept_count == 0 or not "\n".join(lines[:kept_count]).strip()):
        prefix = "\n".join(lines[:kept_count]) + ("\n" if kept_count > 0 else "")
        rem_chars = max(0, max_chars - len(prefix))
        kept_text = prefix + lines[kept_count][:rem_chars]
        omitted_text = out[len(kept_text) :]
        omitted_lines = total_lines - kept_count
        limit_desc = f"max_tokens={max_tokens}"
    else:
        kept_text = "\n".join(lines[:kept_count])
        omitted_text = "\n".join(lines[kept_count:])
        omitted_lines = total_lines - kept_count
        limit_desc = f"max_tokens={max_tokens}" if hit_tokens else f"max_lines={max_lines}"

    omitted_tokens = approx_tokens(omitted_text)
    trailer = (
        f"\n... [truncated {omitted_lines} lines (~{omitted_tokens} tokens) "
        f"exceeding {limit_desc}; run command in Workdir to inspect full output]"
    )
    warn_msg = (
        f"command output truncated ({omitted_lines} lines, ~{omitted_tokens} tokens omitted, "
        f"exceeding {limit_desc})"
    )
    return kept_text + trailer, True, warn_msg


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
    raw_items: list[tuple[str, object]] = []
    up_user_prompts: list[tuple[dict[str, object], str]] = []
    spec_user_prompts: list[tuple[str, list[str]]] = []
    spec_exports: list[str] = []
    spec_mounts: list[str] = []
    spec_headers: dict[str, str] = {}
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
        for raw_up_meta, up_content in upstream.fragments:
            u_kind = str(raw_up_meta.get("kind"))
            if u_kind not in ("rule", "cmd", "file", "prompt"):
                warnings.append(f"ignored upstream fragment of unknown kind: {u_kind}")
                continue
            up_meta = dict(raw_up_meta)
            up_scope = resolve_fragment_scope(up_meta)
            up_meta["scope"] = up_scope
            if u_kind == "rule":
                up_uid = str(up_meta.get("id") or "")
                if not up_uid:
                    warnings.append("ignored upstream rule fragment without id")
                    continue
                if up_uid not in upstream_rule_bodies:
                    upstream_rule_bodies[up_uid] = up_content
                up_rendered = normalize_rule_body(up_content, up_uid)
                if up_rendered:
                    upstream_rule_entries.append(
                        (up_uid, f"# [upstream rule {up_uid}]", up_rendered, meta_chain(up_meta))
                    )
            elif u_kind == "cmd":
                raw_items.append(("up_cmd", (up_meta, up_content)))
            elif u_kind == "file":
                raw_items.append(("span", span_from_fragment(up_meta, up_content, wdir)))
            elif u_kind == "prompt":
                stripped_p = strip_section_header(up_content, PROMPT_HEADER)
                if up_scope == SCOPE_SYSTEM:
                    raw_items.append(("sys_prompt", (up_meta, stripped_p)))
                else:
                    up_user_prompts.append((up_meta, stripped_p))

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
    cmd_options_iter = iter(runtime_state.get("cmd_options", []))  # type: ignore[arg-type]
    file_scopes_iter = iter(runtime_state.get("file_scopes", []))  # type: ignore[arg-type]
    prompt_scopes_iter = iter(runtime_state.get("prompt_scopes", []))  # type: ignore[arg-type]

    for kind, val, cond_expr, entry_chain in entries:
        if kind == "directive":
            parts = shlex.split(val)
            d_kind = parts[0]
            target, vmap = _parse_directive_tokens(parts[1:], prog)
            base_trace = f"if {cond_expr} {d_kind} {target}" if cond_expr else f"{d_kind} {target}"
            trace_chain = [b for b in entry_chain if b != SPEC_FILE_NAME]
            trace_prefix = [*(f"bundle {b}" for b in trace_chain), base_trace]
            merged_vmap = {**rule_vars, **session_vars, **vmap}
            spec_rules.extend(
                collect_directive_items(
                    d_kind,
                    target,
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
            cmd_opts = next(cmd_options_iter, CmdOptions())
            raw_items.append(("cmd", (val, list(entry_chain), cmd_opts)))
        elif kind in ("export", "workdir", "mount", "header"):
            pass
        elif kind == "file":
            f_scope = next(file_scopes_iter, SCOPE_USER)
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
                span_item = read_span(p, display_path(p, wdir), start, end, entry_chain, scope=f_scope)
                if span_item is not None:
                    raw_items.append(("span", span_item))
        elif kind == "prompt":
            p_scope = next(prompt_scopes_iter, SCOPE_USER)
            if p_scope == SCOPE_SYSTEM:
                sys_p_meta: dict[str, object] = {
                    "kind": "prompt",
                    "scope": SCOPE_SYSTEM,
                    "chain": list(entry_chain),
                }
                raw_items.append(("sys_prompt", (sys_p_meta, val)))
            else:
                spec_user_prompts.append((val, list(entry_chain)))

    for extra in extra_files or []:
        clean = extra.strip()
        if not clean:
            continue
        slices = _expand_include(wdir, clean)
        if not slices:
            warnings.append(f"missing file: {clean}")
            continue
        for p, start, end in slices:
            span_item = read_span(p, display_path(p, wdir), start, end, [], scope=SCOPE_USER)
            if span_item is not None:
                raw_items.append(("span", span_item))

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
                            "scope": SCOPE_SYSTEM,
                            "id": r_uid,
                            "chain": list(r_chain),
                        }
                    )

    raw_spans: list[IncludeSpan] = [item[1] for item in raw_items if item[0] == "span"]  # type: ignore[misc]
    merged_span_list = merge_spans(raw_spans)
    merged_by_id = {id(s): s for s in merged_span_list}
    surviving_spans = list(merged_span_list)
    used_merged: set[int] = set()

    system_items: list[tuple[str, object]] = []
    user_items: list[tuple[str, object]] = []
    for m_kind, m_payload in raw_items:
        if m_kind == "up_cmd":
            up_meta, _up_content = m_payload  # type: ignore[misc]
            target_items = system_items if up_meta.get("scope") == SCOPE_SYSTEM else user_items
            target_items.append((m_kind, m_payload))
        elif m_kind == "cmd":
            _cmd_val, _cmd_chain, cmd_opts = m_payload  # type: ignore[misc]
            target_items = system_items if cmd_opts.scope == SCOPE_SYSTEM else user_items
            target_items.append((m_kind, m_payload))
        elif m_kind == "sys_prompt":
            system_items.append((m_kind, m_payload))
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
            target_items = system_items if chosen.scope == SCOPE_SYSTEM else user_items
            target_items.append(("merged_span", chosen))

    def flush_prompt_run(run: list[tuple[dict[str, object], str]]) -> None:
        if not run:
            return
        wrapped_run = [
            wrap_bundle_fragment(fragment_boundary, meta, f"{PROMPT_HEADER}\n{body}" if idx == 0 else body)
            for idx, (meta, body) in enumerate(run)
        ]
        section_blocks.append(("\n" if fragment_boundary else "\n\n").join(wrapped_run) + "\n")
        if records is not None:
            for meta, _body in run:
                records.append(dict(meta))
        run.clear()

    def emit_partition(part_items: list[tuple[str, object]]) -> None:
        pending_sys_prompts: list[tuple[dict[str, object], str]] = []
        for p_kind, p_payload in part_items:
            if p_kind == "sys_prompt":
                sp_meta, sp_body = p_payload  # type: ignore[misc]
                pending_sys_prompts.append((dict(sp_meta), sp_body))
                continue
            if p_kind == "up_cmd":
                flush_prompt_run(pending_sys_prompts)
                up_meta, up_content = p_payload  # type: ignore[misc]
                wrapped_up = wrap_bundle_fragment(fragment_boundary, dict(up_meta), up_content)
                section_blocks.append(f"{wrapped_up}\n")
                if records is not None:
                    records.append(dict(up_meta))
            elif p_kind == "cmd":
                cmd_val, cmd_chain, cmd_opts = p_payload  # type: ignore[misc]
                rc, out, elapsed_ms = _run_cmd(cmd_val, wdir)
                if rc != 0:
                    warnings.append(f"command exited {rc}: {cmd_val}")
                if cmd_opts.nonempty and rc == 0 and not out.strip():
                    continue
                flush_prompt_run(pending_sys_prompts)
                out, was_truncated, trunc_warn = _truncate_cmd_output(out, cmd_opts)
                if trunc_warn is not None:
                    warnings.append(f"{trunc_warn}: {cmd_val}")
                cmd_meta: dict[str, object] = {
                    "kind": "cmd",
                    "scope": cmd_opts.scope,
                    "name": cmd_val,
                    "chain": list(cmd_chain),
                    "rc": rc,
                    "ms": elapsed_ms,
                }
                if was_truncated:
                    cmd_meta["truncated"] = True
                wrapped_cmd = wrap_bundle_fragment(fragment_boundary, cmd_meta, f"===== $ {cmd_val} =====\n{out}")
                section_blocks.append(f"{wrapped_cmd}\n")
                if records is not None:
                    records.append(cmd_meta)
            elif p_kind == "merged_span":
                flush_prompt_run(pending_sys_prompts)
                chosen_span: IncludeSpan = p_payload  # type: ignore[assignment]
                inc_meta, inc_text = render_span(chosen_span)
                wrapped_inc = wrap_bundle_fragment(fragment_boundary, inc_meta, inc_text)
                section_blocks.append(f"{wrapped_inc}\n")
                if records is not None:
                    records.append(inc_meta)
        flush_prompt_run(pending_sys_prompts)

    emit_partition(system_items)
    emit_partition(user_items)

    all_prompt_items = [*spec_user_prompts]
    if prompt_text and prompt_text.strip():
        all_prompt_items.append((prompt_text.strip(), []))
    prompt_frags: list[tuple[dict[str, object], str]] = [
        (dict(m), body) for m, body in up_user_prompts
    ]
    n_upstream_prompts = len(prompt_frags)
    if all_prompt_items:
        first_chain = all_prompt_items[0][1]
        shared_chain = list(first_chain) if all(p_chain == first_chain for _p_text, p_chain in all_prompt_items) else []
        prompt_meta: dict[str, object] = {
            "kind": "prompt",
            "scope": SCOPE_USER,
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
                        "scope": SCOPE_USER,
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
    bundle_targets: list[str] = []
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
            sys.stderr.write(f"{prog}: empty Bundle-Workdir in piped input\n")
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
