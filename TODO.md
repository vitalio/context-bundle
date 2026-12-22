### 🔎 [REVIEW] B13: Format untrusted bundle errors as multiline summaries without duplicate fallback entries

> - **Note:** Formatted untrusted bundle errors as multiline summaries with origin-preserving truncation, stale-digest annotations, and no duplicate fallback bullets

Non-interactive untrusted bundle errors in `src/trust.py` currently join every static shell directive across all `if`/`else` branches and child/external bundles into a single unwrapped `"; "` line, append `fallback_reason` unconditionally at the end of `pending` (because prose descriptions such as `command '...'` or `command substitution '...'` never match raw directive templates in `snap[2]`), do not distinguish newly encountered specs from previously trusted specs whose digest changed, and bury the `'context --trust'` recovery hint behind long inline shell scripts.

#### Scope

- Fix `_format_pending_commands()` in `src/trust.py` so `fallback_reason` is appended only when `pending` (`snap[2]`) is empty (`if not pending and fallback_reason:`), eliminating the duplicate trailing entry in both `_ensure_root_spec_trusted()` and `_prompt_tty_trust()`.
- Detect whether `str(resolved_spec)` already has a stale digest recorded in `_load_trusted_store()` and annotate previously trusted specs with `modified since last --trust` in both `_ensure_root_spec_trusted()` (`untrusted <name> (<resolved_spec>, modified since last --trust)`) and `_prompt_tty_trust()`, while keeping the `untrusted <name>` prefix intact and omitting the annotation for never-trusted specs.
- Add a single-line truncation helper in `src/trust.py` for non-interactive error diagnostics (for example, collapsing whitespace runs and capping long directive/reason bodies around ~100-120 characters with `...`) that splits off and preserves any trailing ` (local bundle ...)` or ` (external bundle ...)` origin suffix so the owning bundle label is never truncated away.
- Reformat `_ensure_root_spec_trusted()` in `src/trust.py` from a single `; `-joined line into a structured multiline diagnostic:
  1. Header line: `<prog>: untrusted <spec_file.name> (<resolved_spec>[, modified since last --trust]): refusing to execute <compact_reason>`
  2. Multiline block: `pending shell commands:` followed by `  - <compact_item>` lines (one per directive).
  3. Standalone final line: `inspect <inspect_target> and run '<trust_cmd>' to trust this file`.
- Keep directive templates untruncated in interactive `/dev/tty` `[y/N]` confirmation prompts (`_prompt_tty_trust()`) so interactive approval always displays the full command text without hiding trailing shell payloads.
- Update `tests/test_trust.py` (and `README.md` if trust diagnostic behavior is referenced) to cover multiline formatting, absence of duplicate `fallback_reason` items, empty-snapshot fallback behavior, long-command truncation with preserved `(local/external bundle ...)` origin suffixes, full untruncated `/dev/tty` prompts, and `modified since last --trust` vs never-trusted diagnostics.

#### Acceptance criteria

- `_format_pending_commands()` no longer appends `fallback_reason` when `snap[2]` already contains directive templates, and still returns `[fallback_reason]` when `snap[2]` is empty.
- Non-interactive untrusted exits print a multiline error with a compact first-line reason, `pending shell commands:` bullet lines (`  - ...`), preserved `(local bundle ...)` / `(external bundle ...)` suffixes on truncated long directives, `modified since last --trust` only when `trusted.json` already contains an older digest for the spec, and a standalone final `inspect ... and run 'context --trust...' to trust this file` line.
- Interactive `/dev/tty` `[y/N]` prompts display untruncated pending commands without the duplicate trailing `fallback_reason` bullet.
- `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.
