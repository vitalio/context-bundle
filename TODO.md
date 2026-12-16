# 🔎 [REVIEW] F53: Add cmd(k=v) directive options with default max_tokens truncation and mark built executable -diff — *Added cmd(k=v) directive options (max_tokens=16000 default, max_lines, nonempty), line-boundary truncation with fragment metadata, and .gitattributes context -diff*

- Depends on: B8
- Bump: `MINOR`
- Add parameterized `cmd(k=v, ...) <shell command>` directive options with default output token truncation (`DEFAULT_MAX_CMD_TOKENS = 16000`) and mark the generated single-file `context` executable as `-diff` in `.gitattributes`:
  - `cmd` directive parameter grammar (`src/header.py`, `src/trust.py`, `src/bundle_spec.py`, `src/bundle.py`):
    - Support optional parenthesized `k=v` parameters attached directly to the `cmd` keyword before whitespace (`cmd(k=v, ...) <shell command>`, accepting comma- and/or whitespace-separated `k=v` pairs after `{{var}}` / `{{var:default}}` interpolation, while plain `cmd <shell command>` uses defaults `max_tokens=16000`, `max_lines=0`, `nonempty=0`).
    - Supported keys (fail fast with exit status `2` and a clear diagnostic on unknown keys, malformed `cmd(...)` syntax, or invalid values):
      - `max_tokens=<N>`: non-negative integer (default `16000`; `0` disables token truncation; measured via `approx_tokens()` in `src/tree.py`).
      - `max_lines=<N>`: non-negative integer (default `0` = unlimited).
      - `nonempty=0|1`: boolean flag (default `0`; when `1`, omit the `cmd` fragment if `rc == 0` and stripped `stdout` is empty, while still emitting the fragment and `stderr` warning whenever `rc != 0`).
    - Strip `cmd(...)` options before storing and executing `<shell command>` so `_extract_directive_shell_template()` in `src/trust.py` hashes and reports the pure `<shell command>` (`cmd <shell command>`), the section header `===== $ <shell command> =====` and `cmd_meta["name"]` stay clean, and changing `cmd(...)` limits does not alter the executed shell command string.
  - Line-boundary output truncation & fragment metadata (`src/bundle.py`):
    - When `cmd` `stdout` exceeds an active `max_lines > 0` or `max_tokens > 0` limit, truncate `stdout` cleanly on a line boundary preserving leading lines (clamping a single oversized line if line 1 alone exceeds `max_tokens`), append `\n... [truncated <omitted_lines> lines (~<omitted_tokens> tokens) exceeding <limit>; run command in Workdir to inspect full output]`, set `"truncated": True` on `cmd_meta` in the JSON fragment marker, and append a truncation warning to `warnings` (`stderr`).
  - Generated artifact diff suppression & documentation sync (`.gitattributes`, `src/header.py`, `agents/bundle.md`, `README.md`, `build.py`):
    - Add `.gitattributes` marking `context -diff` so `git diff` and `git log -p` omit duplicated multi-thousand-line text patches for the generated single-file executable (still accessible via `git diff --text`).
    - Update `HELP_SECTIONS` (`Bundle Directives:` left column `<= HELP_MAX_LEFT` = 32 chars, e.g. `cmd[(k=v,...)] <shell command>`, and `Fragment markers` optional `truncated` field) in `src/header.py`, `agents/bundle.md`, and `README.md`, and rebuild `./context` via `python3 build.py`.
- Acceptance criteria:
  - Plain `cmd <shell command>` defaults to `max_tokens=16000` (`max_lines=0`, `nonempty=0`), and `cmd(max_tokens=..., max_lines=..., nonempty=...)` overrides per command (including `max_tokens=0` for unlimited output and `{{var}}` interpolation) while failing fast with exit `2` on invalid keys or values.
  - Oversized `cmd` output truncates on line boundaries with the `[truncated ...]` trailer, `"truncated": true` in fragment JSON metadata, and a `stderr` warning; `nonempty=1` omits `rc == 0` empty output without suppressing `rc != 0` failures; `trusted.json` and section headers use the pure `<shell command>`.
  - `.gitattributes` marks `context -diff`, documentation and `-h` (`<= 32`-char left column) are in sync, and unit tests in `tests/test_bundle_spec.py`, `tests/test_bundle.py`, `tests/test_trust.py`, and `tests/test_cli.py` cover option parsing, truncation, `nonempty=1`, trust extraction, and error cases.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.

# ⚪ [NEW] D2: Eliminate dynamic late-import bridges across MODULE_ORDER layers in src/

- Problem: Several newly split lower-order modules invoke functions defined in later `MODULE_ORDER` siblings through runtime `globals().get(...)` / `__import__` wrappers rather than static earlier-sibling `from src.<module> import ...` imports documented in `AGENTS.md`.
- Evidence:
  - `src/packages.py` (`_packages_rules_engine_fn`) dynamically resolves `strip_if_blocks_and_lines`, `_parse_rule_directive_tokens`, and `builtin_vars` from `src/rules_engine.py`.
  - `src/trust.py` (`_trust_sibling_fn`) dynamically resolves `_qualify_nested_target` from `src/bundle_spec.py` and `_resolve_spec_path`, `_default_spec_file`, `_compiled_block_of`, `_open_compiled_overlay`, and `_close_compiled_overlay` from `src/bundle.py`.
  - `src/bundle_spec.py` (`_bundle_spec_run_cmd`) dynamically resolves `_run_spec_command` from `src/bundle.py`.
- Impact: Bypasses `build.py`'s static `strip_module_imports()` topological `MODULE_ORDER` enforcement, hides cross-layer symbol renames or signature drift until runtime call paths execute, and splits mock patch targets between modular `src.*` imports and the assembled single-file `context` script.
