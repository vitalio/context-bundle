# 🔎 [REVIEW] B8: Split monolithic src/bundle.py and src/rules_engine.py along architectural layers and align test suite — *Split src/rules_engine.py and src/bundle.py into layered modules with mirrored <1100L tests and in-process CLI checks*

- Depends on: B7
- Bump: `PATCH`
- Split oversized `src/rules_engine.py`, `src/bundle.py`, `tests/test_rules_engine.py`, and `tests/test_bundle.py` into cohesive layered modules and align the test suite with `vitalio/agents-rules:lang/python` and `core/testing`:
  - **Modularize `src/rules_engine.py` and `src/bundle.py` (`src/`, `build.py`)**:
    - Extract package discovery, local/remote git package caching, URL fetching, `--update-cache` (`cmd_update_cache`), and `--list` catalog rendering (`_write_catalog_section`, `cmd_list_rules`) from `src/rules_engine.py` into `src/packages.py`, keeping builtin/env vars, `.bundle` condition & AST parsing, target specifier resolution, invariance checks, and `collect_directive_items()` in `src/rules_engine.py`.
    - Extract command-tree trust snapshot hashing, `trusted.json` persistence, `/dev/tty` trust prompting, and `cmd_trust()` from `src/bundle.py` into `src/trust.py`.
    - Extract two-pass `.bundle` spec evaluation (`_eval_dynamic_expr`, `_split_file_items`, `_qualify_nested_target`, `_static_inspect_root_trust_ast`, `_parse_spec_pass`, `parse_spec`) from `src/bundle.py` into `src/bundle_spec.py`, keeping spec templates (`cmd_init`), subprocess execution (`_run_spec_command`), compiled overlay selection, stream assembly (`build_bundle`, `_assemble_bundle`), and `cmd_bundle()` in `src/bundle.py`.
    - Update `MODULE_ORDER` in `build.py` to `["header.py", "core.py", "tree.py", "packages.py", "rules_engine.py", "agents_md.py", "includes.py", "upstream.py", "trust.py", "bundle_spec.py", "bundle.py", "compile.py", "cli.py"]`.
  - **Mirrored test modules & Python test hygiene (`tests/`, `src/header.py`)**:
    - Split `tests/test_rules_engine.py` and `tests/test_bundle.py` into mirrored test files matching `src/` (`tests/test_packages.py`, `tests/test_rules_engine.py`, `tests/test_trust.py`, `tests/test_bundle_spec.py`, `tests/test_bundle.py`) so every `src/<module>.py` (except `header.py`) has a corresponding `tests/test_<module>.py` and no `src/` or `tests/` module exceeds ~1,100 lines.
    - Update `TestStandaloneModules.test_every_src_module_imports_standalone` in `tests/test_core.py` to dynamically import every module in `build.MODULE_ORDER` (excluding `header.py`).
    - In `tests/helpers.py`, override `unittest.case.safe_repr = lambda obj, short=True: unittest.util.safe_repr(obj, short=short)` and seed `_seed_offline_rules_pkg` once per test class in `setUpClass()` with `shutil.copytree(..., symlinks=True)` in `setUp()`.
    - Add `from __future__ import annotations` to `tests/test_upstream.py` (which uses `str | None` on line 212) and remove unnecessary `from __future__ import annotations` from `src/header.py` and test files that do not use `X | Y` or forward references.
    - In `tests/test_cli.py`, replace redundant subprocess spawns for `-h`/`--help`/`--version` and `build.py` checks with in-process `cli.main(...)` / `build.main(...)` calls, keeping a single process-boundary smoke test.
- Acceptance criteria:
  - Every `src/<module>.py` (except `header.py`) has a mirrored `tests/test_<module>.py`, dynamically verified by `TestStandaloneModules`, and no `src/` or `tests/` file exceeds ~1,100 lines.
  - `tests/helpers.py` sets `safe_repr` `short=True` and reuses a class-level offline rules template, annotation imports match Python 3.9/3.10+ rules, and `tests/test_cli.py` runs help/version checks in-process.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.

# 🎯 [NEXT] F53: Add cmd(k=v) directive options with default max_tokens truncation and mark built executable -diff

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
