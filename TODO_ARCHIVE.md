### ✅ [DONE] F54: Remove redundant git branch -vv and git log --oneline -10 commands from --init template and .context.bundle

> - **Note:** 2026-12-18, verified: default_spec_template() and root .context.bundle keep cmd git status -sb without git branch -vv or git log --oneline -10; unit tests, single-file build, and trust checks pass

- Update `default_spec_template()` in `src/bundle.py` (`context --init`) to keep `cmd git status -sb` as the sole starter Git command and remove `cmd git branch -vv` and `cmd git log --oneline -10` (active branch, upstream tracking, and ahead/behind counts are already reported by `git status -sb`).
- Remove `cmd git branch -vv` and `cmd git log --oneline -10` from the root `.context.bundle` (keeping `cmd git status -sb`) and refresh its trust entry via `./context --trust`.
- Update `context --init` unit test assertions in `tests/test_trust.py` and `tests/test_bundle_spec.py` to verify that starter `.context.bundle` specs include `cmd git status -sb` and omit `cmd git branch -vv` and `cmd git log --oneline -10`.
- Rebuild the standalone `context` executable via `python3 build.py`.
- Acceptance criteria:
  - `default_spec_template()` in `src/bundle.py` and root `.context.bundle` include `cmd git status -sb` without `cmd git branch -vv` or `cmd git log --oneline -10`.
  - `python3 build.py && python3 build.py --check`, `python3 -m unittest discover -s tests`, and `./context --trust` pass cleanly.

---

### ✅ [DONE] B9: Eliminate dynamic late-import bridges across MODULE_ORDER layers in src/

> - **Note:** 2026-12-17, verified: static earlier-sibling imports across MODULE_ORDER layers, zero dynamic late-import bridges, and <1000L modules and mirrored tests

- Bump: `PATCH`
- Replace all runtime `globals().get(...)` / `__import__(...)` late-import bridges across `src/` with static earlier-sibling `from src.<module> import ...` imports enforced by `build.py` (`strip_module_imports()` and `MODULE_ORDER`), keeping every `src/*.py` module cohesive and within the ~1000-line budget:
  - **`src/packages.py` (`_packages_rules_engine_fn`)**: eliminate dynamic resolution of `strip_if_blocks_and_lines`, `_parse_rule_directive_tokens`, and `builtin_vars` from `src/rules_engine.py` by placing shared low-level variable/token primitives in an earlier `MODULE_ORDER` layer or moving higher-level `--list` catalog inspection helpers after `rules_engine.py`.
  - **`src/trust.py` (`_trust_sibling_fn`)**: eliminate dynamic resolution of `_qualify_nested_target` from `src/bundle_spec.py` and spec-discovery / compiled-overlay helpers (`_resolve_spec_path`, `_default_spec_file`, `_compiled_block_of`, `_open_compiled_overlay`, `_close_compiled_overlay`) from `src/bundle.py` so `trust.py` and `cmd_trust()` import all dependencies statically from earlier `MODULE_ORDER` modules.
  - **`src/bundle_spec.py` (`_bundle_spec_run_cmd`)**: move `_run_spec_command` (and any minimal shared command-execution helpers) to an earlier `MODULE_ORDER` layer ahead of `bundle_spec.py` so subshell expansion and `bundle.py` share a single static import without runtime lookup wrappers.
- Update mirrored unit tests in `tests/` if any helper module locations or patch targets move.
- Acceptance criteria:
  - Zero `globals().get(...)` or `__import__(...)` sibling-bridge helpers remain anywhere in `src/`.
  - Every intra-package import in `src/` uses static top-level `from src.<earlier_module> import ...` validated by `build.py`, and no `src/*.py` or `tests/test_*.py` file exceeds its line-count budget.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.

---

### ✅ [DONE] F53: Add cmd(k=v) directive options with default max_tokens truncation and mark built executable -diff

> - **Depends on:** `B8`
> - **Note:** 2026-12-16, Verified cmd(k=v) directive options, default max_tokens=16000 line-boundary truncation with fragment metadata, pure-command trust hashing, and .gitattributes context -diff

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

---

### ✅ [DONE] B8: Split monolithic src/bundle.py and src/rules_engine.py along architectural layers and align test suite

> - **Depends on:** `B7`
> - **Note:** 2026-12-16, verified: layered split into src/packages.py, src/trust.py, and src/bundle_spec.py, mirrored <1100L test suites, class-level offline fixture & short safe_repr, Python 3.9+ annotations alignment, and in-process CLI/build tests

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

---

### ✅ [DONE] B7: Fix nested if/elif/else condition traces, remove dead bundle evaluator and legacy shims

> - **Note:** 2026-12-15, verified: accurate nested if/elif/else condition traces & Layer-1 invariance, dead bundle evaluator and legacy trust shim removed, shell-template extraction unified

- Bump: `PATCH`
- Fix nested `if`/`elif`/`else` condition tracing and Layer-1 invariance checks, and remove dead/duplicated code in `src/rules_engine.py` and `src/bundle.py`:
  - **Accurate `if`/`elif`/`else` branch condition tracing & Layer-1 invariance (`src/rules_engine.py`, `src/bundle.py`)**:
    - Add a condition negation helper in `src/rules_engine.py` that negates condition clauses (`k=v1|v2` <-> `k!=v1|v2`, `k` <-> `!k`, and De Morgan conjunction across `or` clauses) into valid condition syntax.
    - In `_parse_spec_pass()` (`src/bundle.py:989-1000`), push the effective branch condition (negated prior branch conditions joined with `" and "`, plus `b_cond` for `elif`) onto `cond_stack` for both `elif` and `else` branches so `_cond_is_invariant()` checks all upstream branch variables and `-v`/`--verbose` provenance headers (`# [if <cond> rule ...]`) reflect the true active branch condition instead of positive failed `if` conditions.
    - In `strip_if_blocks_and_lines()` (`src/rules_engine.py:312-328`) and `_write_catalog_section()` (`src/rules_engine.py:1657-1664`), keep top-level single-depth `if <cond>`, `elif <cond>`, and `else` labels in `context --list`, while joining nested conditions (depth > 1) using negated prior branch conditions so `--list` never emits ungrammatical `"if ... and elif ..."` or `"if else and ..."` strings.
  - **Dead code & duplicate helper removal (`src/rules_engine.py`, `src/bundle.py`, `tests/`)**:
    - Remove the unused 165-line `if kind == "bundle":` branch from `collect_directive_items()` (`src/rules_engine.py:1273-1436`), and update direct unit test calls in `tests/test_bundle.py` and `tests/test_rules_engine.py` to test bundle evaluation via `parse_spec()` / `build_bundle()`.
    - Remove the legacy nested `{"trusted": {"/path": {"sha256": "..."}}}` compatibility shim from `_load_trusted_store()` (`src/bundle.py:421-430`).
    - Deduplicate directive shell-template extraction across `_extract_directive_shell_template()` (`src/bundle.py:211-237`), `_static_inspect_root_trust_ast()` (`src/bundle.py:768-799`), and `exec_nodes()` (`src/bundle.py:1021-1164`) so all three share `_extract_directive_shell_template()`.
- Acceptance criteria:
  - `context --list` and `context -v` emit grammatical, accurate branch conditions for nested `if`/`elif`/`else` blocks, and `_cond_is_invariant()` classifies `elif` branches after non-invariant `if` conditions as Layer 2.
  - `collect_directive_items()` handles only `"rule"` directives, `_load_trusted_store()` reads only the flat `{path: sha256}` schema, and shell-template extraction is defined in one canonical helper.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.

---

### ✅ [DONE] B6: Clean up Tier 3 protocol header examples, piped Bundle-Workdir error text, and dead helper code

> - **Note:** 2026-12-15, Verified Tier 3 protocol header cleanup, empty piped Bundle-Workdir diagnostic, and dead code/import removal

- Bump: `PATCH`
- Clean up Tier 3 context header examples in protocol documentation, align the empty piped `Bundle-Workdir` error diagnostic, and remove unused helper functions, constants, and dead parameters across `docs/protocol.md`, `README.md`, `src/header.py`, `src/bundle.py`, `src/rules_engine.py`, and `tests/`:
  - **Tier 3 context header examples & namespacing prose (`docs/protocol.md`, `README.md`, `src/header.py`)**:
    - In `docs/protocol.md` (Section 2 table, Tier 3 `Context` row), replace `(`Role`, `Task`, `Title`, `Dir`, `Workdir`, custom keys)` with `(`Role`, `Task`, `Title`, `Dir`, `Cmd`, custom keys)` so the table does not suggest emitting unprefixed `Workdir` alongside `Dir`.
    - In `docs/protocol.md` (Section 3, `Producer Header Namespacing on Piped stdin`), keep the dedicated boundary bullet `Unprefixed Workdir: as a Tier 3 context header` and update the subsequent `Unconditional <owner>.<repo>.<key> and <repo>.<key> namespacing` bullet to remove `(including Dir or Workdir)` and use `vitalio.todo_md.task`, `vitalio.todo_md.dir`, `vitalio.todo_md.cmd` and `todo_md.task`, `todo_md.dir`, `todo_md.cmd` as the examples.
    - In `README.md` (`Bundle Output Protocol & Piped Input`), replace `vitalio.todo_md.workdir` and `todo_md.workdir` in the producer namespacing example list with `vitalio.todo_md.cmd` and `todo_md.cmd` while keeping the note that unprefixed `Workdir:` on `stdin` is treated as a regular Tier 3 context header.
    - In `src/header.py` (`HELP_SECTIONS` -> `Bundle Output Protocol` -> `Piped bundles`), remove the redundant parenthetical `(including Workdir:)` from `Bundle-Name: <producer> namespaces all non-Bundle-* headers as <owner>.<repo>.<key> and unambiguous <repo>.<key>`.
  - **Empty piped `Bundle-Workdir` diagnostic (`src/bundle.py`, `tests/test_bundle.py`)**:
    - In `cmd_bundle()` (`src/bundle.py`), update the error message when `piped_workdir` is empty from `f"{prog}: empty Workdir in piped input\n"` to `f"{prog}: empty Bundle-Workdir in piped input\n"`, and assert the exact message in `tests/test_bundle.py` (`empty_piped` subtest).
  - **Remove unused constants, functions, and dead parameters (`src/header.py`, `src/rules_engine.py`, `src/bundle.py`, `tests/test_rules_engine.py`)**:
    - Remove unused `EMBEDDED_BUNDLE_RULE_ID` from `src/header.py`.
    - Remove unused `resolve_bundle_text()` and redundant `default_vars()` alias from `src/rules_engine.py` (updating `tests/test_rules_engine.py` to test `builtin_vars()` directly).
    - Simplify `_parse_directive_tokens()` in `src/rules_engine.py` to return `tuple[str, dict[str, str]]` (`(targets[0], vars_map)` without the always-empty `[]` excludes element), remove the dead `excludes: list[str] | None = None` parameter from `collect_directive_items()` and `render_directive()`, and update callers in `src/rules_engine.py` and `src/bundle.py`.
    - Remove the unused `bundle_target: str | None = None` parameter from `cmd_bundle()` in `src/bundle.py`.
- Affected files & symbols:
  - `docs/protocol.md`, `README.md`
  - `src/header.py` (`EMBEDDED_BUNDLE_RULE_ID`, `HELP_SECTIONS`)
  - `src/rules_engine.py` (`default_vars`, `_parse_directive_tokens`, `resolve_bundle_text`, `collect_directive_items`, `render_directive`)
  - `src/bundle.py` (`_parse_spec_pass`, `_assemble_bundle`, `cmd_bundle`)
  - `tests/test_bundle.py`, `tests/test_rules_engine.py`, `tests/test_cli.py`
- Acceptance criteria:
  - `docs/protocol.md`, `README.md`, and `context -h` (`src/header.py`) no longer list `Workdir` as a recommended Tier 3 context header alongside `Dir` while preserving the boundary rule that unprefixed `Workdir:` on `stdin` is treated as a Tier 3 producer header.
  - Empty `Bundle-Workdir:` on `stdin` fails with `context: empty Bundle-Workdir in piped input`.
  - Unused `EMBEDDED_BUNDLE_RULE_ID`, `resolve_bundle_text()`, `default_vars()`, `bundle_target`, and dead `excludes` parameters/tuple items are removed cleanly.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass with zero regressions.

---

### ✅ [DONE] F52: Keep persistent newline-terminated TTY command log and stream command stderr to terminal

> - **Note:** 2026-12-15, verified: persistent newline-terminated TTY command log for cmd and let/file command substitutions, and real-time/forwarded command stderr streaming separated from bundle stdout

- Bump: `PATCH`
- In `src/bundle.py` (`_format_cmd_progress()`, `_write_tty_progress()`, `_run_spec_command()`, `_eval_dynamic_expr()`):
  - Replace transient carriage-return (`\r`) and line-erase (`\r\033[2K`) progress lines with a persistent, newline-terminated TTY log line (`context: $ <cmd>\n`, dimmed with `\033[2m...\033[0m` when `NO_COLOR` is not set and `TERM != "dumb"`, or plain text under `NO_COLOR`) emitted before executing each command and never erased on completion.
  - Enable `show_progress=True` in `_eval_dynamic_expr()` when evaluating `$(...)` command substitutions for `let` and `file` directives so all executed shell commands during bundle assembly are logged consistently.
  - Separate command `stderr` from captured bundle `stdout` in `_run_spec_command()` instead of merging `stderr=subprocess.STDOUT`: when an interactive `progress_stream` is active, stream/forward command `stderr` to `progress_stream` (using the stream file descriptor directly when `fileno()` is available for real-time output, or writing captured `stderr` to `progress_stream` when `progress_stream` is an in-memory TTY stream without `fileno()`); keep captured `stdout` clean of diagnostic `stderr` on success (`rc == 0`), and when a command fails (`rc != 0`) with empty `stdout` and non-empty captured `stderr`, include the captured `stderr` in the returned command output.
- Update unit tests in `tests/test_bundle.py` (`test_cmd_tty_progress_indicator_and_missing_dev_tty_fallback`) to verify persistent newline-terminated log lines (no `\033[2K` erase sequence), `let`/`file` `$(...)` logging, and clean separation of command `stderr` logs from bundle `stdout`.

---

### ✅ [DONE] F51: Remove transitional if-condition syntax shims, reject stdin unprefixed Workdir and Tier 2 Bundle-* overrides, enforce fail-fast single-line preamble headers, keep docs/protocol.md purely wire-scoped, and export agents/bundle.md with Bundle Directives in -h

> - **Depends on:** `F49 -> F50 -> B4`
> - **Note:** 2026-12-15, verified strict if condition grammar, canonical 'and'-joined nested/else condition expressions, strict .var builtins, protocol preamble fail-fast and Tier 2 header protection, Bundle Directives in context -h, pure wire-format docs/protocol.md, and embedded vitalio/context-bundle:bundle rule with clean literal escape sequences

- Bump: `MINOR`
- After external repositories and ticket workspaces have been migrated to the canonical condition and protocol syntax, remove transitional backward-compatibility shims, harden the `context-bundle-protocol` v1 header boundary, add the `Bundle Directives:` reference section to `context -h`, and export the embedded `agents/bundle.md` (`vitalio/context-bundle:bundle`) authoring rule across `src/rules_engine.py`, `src/bundle.py`, `src/upstream.py`, `src/header.py`, `src/core.py`, `build.py`, `agents/bundle.md`, `docs/protocol.md`, `AGENTS.md`, `README.md`, and `tests/`:
  - **Strict `if` / `elif` condition grammar (`src/rules_engine.py`)**:
    - Require `|` as the sole value-list separator in `<key>=<v1>|<v2>` and `<key>!=<v1>|<v2>` (reject comma `,` in condition values with a clear syntax error pointing to `|`).
    - Reject trailing empty comparisons `<key>=` and `<key>!=` with an empty right-hand side (require unary `if !<key>` and `if <key>`).
    - Require explicit `and` or `or` between multiple condition predicates on the same `if` / `elif` line (reject adjacent space-separated predicates without `and` / `or`).
  - **Canonical `and`-joining for nested `if` stacks and `else` branch conditions (`src/rules_engine.py`, `src/bundle.py`, `tests/test_bundle.py`, `tests/test_rules_engine.py`)**:
    - In `strip_if_blocks_and_lines()` and `collect_directive_items()` (`src/rules_engine.py`) and `_collect_bundle_entries()` (`src/bundle.py`), join `branch_conds` (`branch_comb`), nested `cond_stack` items (`cond_s` / `cond_expr`), and parent-child `(cond_expr, cond_s)` / `(cond_expr, sub_cond)` pairs with `" and "` instead of `" "` so `_cond_is_invariant()` (`_validate_if_condition_tokens()`) and `context --list` always receive valid canonical condition syntax for nested `if` blocks (such as `if role=work|design|review` -> `if lifecycle=1`) and `if`/`elif`/`else` fallthrough branches.
    - Add unit tests in `tests/test_bundle.py` and `tests/test_rules_engine.py` covering nested `if` blocks and `if`/`elif`/`else` branches with `rule` directives evaluated through `_cond_is_invariant()` and `context --list`.
  - **Strict leading-dot `.var` engine builtins (`src/rules_engine.py`, `src/bundle.py`)**:
    - Expose only `.os`, `.vcs`, `.piped`, `.workdir`, and `.dir` in `default_vars()` and `_is_invariant_condition_var()`, removing dotless `os`, `vcs`, and `piped` fallback keys.
  - **Accept `Bundle-Workdir` on `stdin`, stop intercepting unprefixed `Workdir:`, and protect `Output only` Tier 2 `Bundle-*` headers (`src/upstream.py`, `src/bundle.py`)**:
    - Keep `Bundle-Workdir` supported on `stdin` (`PipedInput.workdir`) so upstream producers can set `context`'s initial working directory when `-C` is not specified on the CLI (overridable by root `.context.bundle` `workdir <path>` / `header Bundle-Workdir`), and always emit `Bundle-Workdir: <wdir>` in standard protocol output (`not plain`, omitting it in `--plain` mode).
    - Stop intercepting unprefixed `Workdir:` on `stdin` as `result.workdir`; treat any non-`Bundle-*` `Workdir:` header on `stdin` strictly as a normal Tier 3 producer context header namespaced under `<owner>.<repo>.workdir` and `<repo>.workdir` (and never emit an unprefixed `Workdir:` system header).
    - In `parse_stdin_pipe()` (`src/upstream.py`), consume only `Bundle-Protocol`, `Bundle-Name`, `Bundle-Command`, `Bundle-Boundary`, and `Bundle-Workdir` from `stdin`; ignore any incoming `Output only` Tier 2 `Bundle-*` header (`Bundle-Mount`, `Bundle-Pre-Run`, `Bundle-Post-Run`, or any other `Bundle-*` header) with a warning on `stderr` (returned via `PipedInput.warnings` and printed by `context`).
  - **Single-line header sanitization & fail-fast protocol preamble validation (`src/upstream.py`, `src/bundle.py`)**:
    - In `parse_stdin_pipe()` (`src/upstream.py`), if the leading header lines before the first non-matching line contain any `Bundle-*` header (identifying the stream as a `context-bundle-protocol` stream) and the preamble is interrupted by a non-empty line that does not match `_HEADER_RE` (`<Key>: <Value>`) before the terminating blank line (`\n\n`), fail fast via `raise SystemExit(f"{prog}: malformed header line in protocol preamble on stdin: {ln!r}")` instead of silently discarding the preamble and dumping the protocol stream into `result.prompt`.
    - Reject `\r` and `\0` characters in preamble lines on `stdin`, and sanitize outgoing header values in `src/bundle.py` (`header` and `export` values) by collapsing `\r` / `\n` / `\0` into single spaces so `context` never emits multiline header lines.
  - **`Bundle Directives:` reference section in `context -h` (`src/header.py`, `tests/test_cli.py`)**:
    - Add a `Bundle Directives:` section to `HELP_SECTIONS` in `src/header.py` (aligned at the shared help column within `<= 100` columns) documenting all `.bundle` directives (`bundle <target> [k=v ...]`, `rule <target...> [k=v ...]`, `file <path|glob|slice...> | $(<cmd>)`, `cmd <shell command>`, `prompt <text>`, `let <name>=<val> | $(<cmd>)`, `export <name...>`, root-only `header <Key>[:] <Value>`, `workdir <path>`, and `mount <path...>`, `if <cond>` / `elif <cond>` / `else` with `|`, `and`/`or`, unary `<key>`/`!<key>`, and read-only `.os`, `.vcs`, `.piped`, `.workdir`, `.dir` engine builtins) so `context -h` provides the complete `.bundle` directive reference promised by `agents/context.md` and `AGENTS.md`.
  - **Export on-demand `agents/bundle.md` (`vitalio/context-bundle:bundle`) authoring rule and embed it for offline resolution (`agents/bundle.md`, `build.py`, `src/header.py`, `src/core.py`, `src/rules_engine.py`, `src/bundle.py`)**:
    - Create `agents/bundle.md` (`# Description: Declarative .context.bundle and .bundle directive language reference`) covering the complete `.context.bundle` and `.bundle` authoring specification (all directives including `let <name>=<value>` / `let <name>=$(<cmd>)` with lexical top-to-bottom rebinding and `inherited_vars` caller precedence, `file <path|glob|slice...>` / `file $(<cmd>)`, `export <name...>`, root-only `workdir <path>`, `mount <path...>`, and `header <Key>[:] <Value>`, `if`/`elif`/`else` condition grammar with `|`, `and`/`or`, unary `<key>`/`!<key>`, and `{{var:default}}` interpolation, read-only `.os`/`.vcs`/`.piped`/`.workdir`/`.dir` builtins, `<owner>.<repo>.<key>` / `<repo>.<key>` producer header namespacing, and `{{cmd:context}} --trust`).
    - Embed `agents/bundle.md` into the compiled `context` script via `build.py` (`EMBEDDED_RULE_BUNDLE` and `EMBEDDED_BUNDLE_RULE_ID = "vitalio/context-bundle:bundle"` in `src/header.py` and `embedded_bundle_rule_text()` in `src/core.py`).
    - Resolve `rule vitalio/context-bundle:bundle` (and local/cached package listings for `vitalio/context-bundle`) directly from the embedded rule text in `src/rules_engine.py` (including in offline and `--compile` modes, substituting `{{cmd:context}}` with `{{cmd:<prog_name>}}`) without emitting `vitalio/context-bundle:bundle` unless explicitly requested via a `rule` directive (while keeping `vitalio/context-bundle:context` unconditionally injected at the end of Layer 1).
  - **Pure wire-format `docs/protocol.md` & `AGENTS.md` rule**:
    - Update `docs/protocol.md`: remove all CLI flag and environment variable references (`--plain`, `CONTEXT_BUNDLE_PLAIN=1`); keep `Bundle-Workdir` direction in Tier 2 (`Root System`) as `Output / Input` and `Bundle-Mount`, `Bundle-Pre-Run`, `Bundle-Post-Run` as `Output only`; document that only the four Tier 1 transport headers (`Bundle-Protocol`, `Bundle-Name`, `Bundle-Command`, `Bundle-Boundary`) plus `Bundle-Workdir` are accepted on `stdin` while all `Output only` Tier 2 `Bundle-*` headers from upstream producers are ignored with a warning and unprefixed `Workdir:` is treated as a normal Tier 3 context header; and specify the strict single-line header grammar (`<Key>: <Value>`, UTF-8 single-line `<Value>` without `\r`, `\n`, or `\0`, terminated by `\n\n`) and fail-fast error on malformed protocol preambles.
    - Update `AGENTS.md` (`Protocol & downstream decoupling` and `Embedded rule boundary`): state that `docs/protocol.md` documents strictly the `context-bundle-protocol` v1 wire specification without CLI flags, environment variables, or `.bundle` directive syntax, and document the split between the always-injected Layer-1 `agents/context.md` (`vitalio/context-bundle:context`) rule and the on-demand embedded `agents/bundle.md` (`vitalio/context-bundle:bundle`) authoring rule.
  - Update all unit tests in `tests/` and documentation in `README.md` / `src/header.py` to match.

- Review (`c3fbf95` — changes requested):
  - Delivered & verified:
    - Strict `if` / `elif` condition grammar in `src/rules_engine.py` (pipe `|` only, rejection of trailing empty `=` / `!=` and missing `and` / `or`), canonical `" and "` joining for nested `if` condition stacks and `else` fallthrough branches across `src/rules_engine.py` and `src/bundle.py`, and strict leading-dot `.var` builtins (`.os`, `.vcs`, `.piped`, `.workdir`, `.dir`).
    - Protocol preamble hardening in `src/upstream.py` and `src/bundle.py` (`Bundle-Workdir` accepted on `stdin`, unprefixed `Workdir:` treated strictly as a Tier 3 producer context header, incoming `Output only` Tier 2 `Bundle-*` headers ignored with `stderr` warnings, fail-fast error on malformed protocol preamble lines or `\r` / `\0`, and outgoing header value sanitization).
    - `Bundle Directives:` section in `src/header.py` (`context -h`), pure wire-format `docs/protocol.md`, updated `AGENTS.md` and `README.md`, and offline/compiled resolution of `vitalio/context-bundle:bundle`.
  - To fix:
    1. `agents/bundle.md` (lines 55-56) and regenerated `context` (`EMBEDDED_RULE_BUNDLE`): `agents/bundle.md` currently contains raw `0x0d` (`\r`), newline (`\n`), and `0x00` (NUL) bytes inside backticks instead of the literal two-character sequences `\r`, `\n`, and `\0` (`git diff` marks `agents/bundle.md` as a binary file, and rendering `rule vitalio/context-bundle:bundle` emits raw `\r` and `\x00` bytes to `stdout`). Replace those raw control bytes in `agents/bundle.md` with literal `\r`/`\n`/`\0` characters, re-run `python3 build.py && python3 build.py --check`, and assert in `tests/test_core.py` / `tests/test_rules_engine.py` that `embedded_bundle_rule_text()` and rendered `vitalio/context-bundle:bundle` output contain no `\r` or `\x00` characters and include literal `` `\r`/`\n`/`\0` ``.

---

### ✅ [DONE] B4: Align --rule and --list CLI flag/target parsing (-C/--dir, --plain) with context -h

> - **Depends on:** `F50`
> - **Note:** 2026-12-15, Verified --rule and --list CLI flag/target parsing (-C/--dir, --plain, multi-rule tokens) and test coverage

- Bump: `PATCH`
- Problem:
  1. `--plain` is rejected when combined with `--rule`:
     - `context --plain --rule <pkg>:<name>` fails with `context: unknown option: --rule`.
     - `context --rule <pkg>:<name> --plain` fails with `context: excludes are not supported: '--plain'`.
     - Currently only `CONTEXT_BUNDLE_PLAIN=1 context --rule <pkg>:<name>` omits transport headers in `--rule` mode, even though `context -h` documents `--plain` as a general option alongside `CONTEXT_BUNDLE_PLAIN=1`.
  2. `context -h` documents `--rule <pkg>[:<name...>] [k=v]`, suggesting multiple rule names in one invocation, whereas `--rule` resolves each positional argument as an independent target:
     - Passing a second space-separated rule name (`context --rule vitalio/agents-rules:core/architecture core/testing`) treats `core/testing` as a standalone `<owner>/<repo>` package and attempts to clone `https://github.com/core/testing`.
     - Passing comma-separated names (`vitalio/agents-rules:core/architecture,core/testing`) looks up a single rule literally named `core/architecture,core/testing`.
  3. `-C` / `--dir DIR` is rejected when combined with `--list` / `-l` (folded from `B5`):
     - `context -C <dir> --list` fails with `context: unknown option: --list`.
     - `context --list -C <dir>` fails with `context: usage: context --list [package]`.
- Affected files & symbols:
  - `src/cli.py` (`main`, `_run_list_command`)
  - `src/rules_engine.py` (`_parse_rule_directive_tokens`, `_parse_target_spec`, `collect_directive_items`, `cmd_list_rules`)
  - `src/bundle.py`, `src/compile.py` (callers of `_parse_rule_directive_tokens`)
  - `README.md`, `tests/test_cli.py`, `tests/test_rules_engine.py`
- Acceptance criteria:
  - `main()` in `src/cli.py` recognizes `--rule` and `--list` / `-l` regardless of flag order and accepts `-C`/`--dir DIR` before or after `--list` / `-l` (resolving local `agents/` and `.context.bundle` against `work_dir`), and accepts `--plain`, `-v`/`--verbose`, `--refresh`, and `-C`/`--dir DIR` before or after `--rule` (passing `work_dir` to `collect_directive_items()`), while rejecting bundle-only flags (`-b`/`--bundle`, `-f`/`--file`, `-p`/`--prompt`), unknown `--*` options, and `-<name>` excludes cleanly.
  - `_parse_rule_directive_tokens()` expands comma-separated items after `<pkg>:` (`<pkg>:<name1>,<name2>,...` for non-URL targets, failing fast on empty items) and inherits the active `<pkg>` prefix across subsequent bare rule tokens that omit `:`, are not URLs or local paths (`./`, `../`, `/`, `~/`), and are not `<owner>/<repo>` package shorthands, while preserving explicit multi-package targets (`pkg1:a pkg2:b`, `pkg1:a owner/repo2`) across both CLI `--rule` and `.bundle` `rule` directives.
  - Unit tests in `tests/test_cli.py` and `tests/test_rules_engine.py` verify `-C`/`--dir` with `--list` / `-l`, `--plain` / `-v` / `--refresh` / `-C` flag ordering with `--rule`, comma-separated and space-separated multi-rule resolution, multi-package targets, and `.bundle` `rule` parity; `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.

---

### ✅ [DONE] F50: Display live TTY progress indicator while executing cmd directives during bundle assembly

> - **Depends on:** `F49`
> - **Note:** 2026-12-15, verified: live TTY progress indicator in _run_cmd() with /dev/tty and interactive stderr support, NO_COLOR handling, and unit tests in test_bundle.py

- Bump: `PATCH`
- When assembling a bundle that executes `cmd` directives (`_run_cmd()` in `src/bundle.py`), display a concise dimmed progress line on the controlling terminal (`/dev/tty` when available and interactive, or `stderr` when `sys.stderr.isatty()`) before running each command and clear or complete it when finished:
  - Avoid silent multi-second hangs in pipelines such as `todo -B | context ticket=725801 | run` where `stdout` is piped into `run` and a `cmd` directive performs network/API requests.
  - Ensure progress messages never pollute `stdout` bundle output or break non-TTY test captures (`NO_COLOR` / non-interactive pipes without `/dev/tty`).
- Add unit tests in `tests/test_bundle.py` verifying that `cmd` execution output remains clean and TTY progress helper handles missing `/dev/tty` gracefully.

---

### ❌ [CANCELED] B5: Support -C/--dir flag together with --list/-l

> - **Note:** 2026-12-14, Merged into B4

- Problem: running 'context -C <dir> --list' fails with 'context: unknown option: --list', and 'context --list -C <dir>' fails with 'context: usage: context --list [package]'.
- Context: '--list' subcommand parser currently rejects '-C'/'--dir' before or after '--list'.
- Impact: callers inspecting local agents/ and .context.bundle from another working directory cannot pass '-C <dir>' to '--list'.

---

### ✅ [DONE] F49: Add root-only header directive, if/elif condition syntax (|, and/or, key/!key), wire-only protocol.md, and trust gating

> - **Note:** 2026-12-14, verified: root-only header directive, 3-tier header taxonomy, upgraded if/elif condition syntax (|, and/or, unary key/!key), wire-only docs/protocol.md, trust gating, and unit tests

- Bump: `MINOR`
- Add the root-only `header <Key>[:] <Value>` directive, 3-tier protocol header taxonomy (`Transport`, `Root System Bundle-*`, `Context`), `Bundle-*` export prohibition, and upgraded `if`/`elif` condition syntax (`|`, `and`/`or`, unary `<key>`/`!<key>` with transitional backward compatibility) across `src/bundle.py`, `src/rules_engine.py`, `src/header.py`, `docs/protocol.md`, `README.md`, and `AGENTS.md`:
  - **Upgraded `if` / `elif` condition syntax (`|`, `and`/`or`, unary `<key>` / `!<key>`) with transitional compatibility**:
    - **Unary non-empty / empty predicates**: support `if <key>` (true when `vars_map.get(key, "") != ""`) and `if !<key>` (true when `vars_map.get(key, "") == ""`).
    - **Pipe `|` value alternatives**: support `|` as the canonical value separator in `<key>=<v1>|<v2>` (`in`) and `<key>!=<v1>|<v2>` (`not in`), interpolating `{{var:default}}` placeholders per option.
    - **Explicit `and` / `or` boolean operators**: support `and` and `or` between condition predicates with standard precedence (`and` binds tighter than `or`: split condition tokens on `or` into disjunctive clauses, and evaluate each clause as a conjunction of predicates separated by `and`).
    - **Transitional backward compatibility (until `F51`)**: keep accepting comma-separated values (`<key>=v1,v2`), trailing empty comparisons (`<key>=` and `<key>!=`), adjacent space-separated predicates as implicit `and`, dotless `os`/`vcs`/`piped` builtin aliases, and `Workdir:` fallback so existing unmigrated projects continue working during the migration window.
  - **Syntax & case-insensitive `Title-Kebab-Case` normalization for `header`**:
    - Accept both `header Bundle-Pre-Run: source /usr/local/bin/jtools_functions.sh && sb 1` / `header Bundle-Post-Run: sed '/SECRET/d'` and `header bundle-pre-run ...` / `header bundle-post-run ...` (optional trailing `:` after `<Key>`), normalizing `<Key>` via `_normalize_header_name()` so `bundle-pre-run` and `bundle-post-run` resolve to `Bundle-Pre-Run` and `Bundle-Post-Run`.
    - Interpolate `{{var:default}}` template placeholders in `<Value>` using current bundle variables (`bvars`).
  - **Three-tier header enforcement & duplicate-override warnings**:
    - **Root-only boundary**: allow `header` strictly in the root `.context.bundle` (and the root spec section of a compiled `AGENTS.md` block where `not in_child_bundle and not is_external`). When `header` is encountered in a child or external `.bundle`, ignore it and emit a warning on `stderr` (`warning: ignored 'header ...' in local/external bundle ... (only allowed in root .context.bundle)`).
    - **Reserved transport headers**: ignore attempts to set `Bundle-Protocol`, `Bundle-Boundary`, `Bundle-Name`, or `Bundle-Command` via `header` and emit a warning on `stderr`.
    - **Duplicate `header` override warning**: if `header` is specified multiple times for the same normalized header key (or conflicts with an earlier `workdir` / `mount`), keep the last value and emit a warning on `stderr` (`warning: duplicate header '<Key>' in .context.bundle; overriding previous value`).
    - **Prohibit `Bundle-*` in `export` and upstream `stdin`**: reject `export` of any variable name that normalizes to `Bundle-*` (`bundle_*` / `bundle-*`) with a non-zero exit error (`cannot export reserved 'Bundle-*' system header ...; use 'header' in root .context.bundle`), and ignore any incoming `Bundle-*` system headers other than `Bundle-Protocol`, `Bundle-Name`, `Bundle-Command`, `Bundle-Boundary`, and `Bundle-Workdir` on piped `stdin`.
  - **Built-in header handlers (`workdir` & `mount` syntactic sugar) and `--trust` gate**:
    - Route `header bundle-workdir <path>` through the `Bundle-Workdir` handler in Pass 1 and Pass 2 (resolving `<path>` relative to `.dir` with `~` expansion, verifying the directory exists, updating `.workdir`, and recomputing `.vcs`), keeping `workdir <path>` as syntactic sugar.
    - Route `header bundle-mount <path...>` through the `Bundle-Mount` handler (parsing space-separated paths via `shlex.split`, resolving relative to `.dir` with `~` expansion, verifying each path exists on disk, deduplicating, and emitting `Bundle-Mount: <abs_1>, <abs_2>, ...`), keeping repeatable `mount <path...>` as syntactic sugar.
    - Require `context --trust` for `header` directives in `.context.bundle` / compiled `AGENTS.md`: include `header` directives in `_static_inspect_root_trust_ast()`, `_collect_spec_trust_tree()`, and the command-tree trust digest in `src/bundle.py` alongside `cmd`.
    - Emit custom root headers (such as `Bundle-Pre-Run: ...` and `Bundle-Post-Run: ...`) in the protocol preamble and allow root non-`Bundle-*` `header` definitions to override `export` headers of the same normalized name.
  - **Scope `docs/protocol.md` strictly to the wire protocol & add clickable Markdown links**:
    - Keep `docs/protocol.md` 100% focused on the `context-bundle-protocol` v1 wire format without `.bundle` directive syntax or legacy references:
      1. Stream Layout (preamble header block, body sections `===== Rules =====`, `===== $ <command> =====`, `===== Prompt =====`, and `--plain` mode).
      2. Three-Tier Header Taxonomy & `Bundle-*` System Headers (Transport headers: `Bundle-Protocol`, `Bundle-Name`, `Bundle-Command`, `Bundle-Boundary`; Root System headers: `Bundle-Workdir`, `Bundle-Mount`, `Bundle-Pre-Run`, `Bundle-Post-Run`; Context headers: non-`Bundle-*` `Key: Value`).
      3. Producer Header Namespacing on Piped `stdin` (`Bundle-Name: <owner>/<repo>` -> `<owner>.<repo>.<key>` and unambiguous `<repo>.<key>`, duplicate producer rejection, and ignoring incoming `Bundle-Mount` / `Bundle-Pre-Run` / `Bundle-Post-Run` on `stdin`).
      4. Typed Fragment Markers & Stream Merging (`<!-- bundle:<nonce>:part <json> -->` .. `<!-- bundle:<nonce>:end -->`, 4 canonical kinds `rule`, `file`, `cmd`, `prompt`, rule deduplication/stratification, and file span merging).
    - Document `.var` engine builtins (`.os`, `.vcs`, `.piped`, `.workdir`, `.dir`), `if` / `elif` syntax (`<key>`, `!<key>`, `|`, `and`, `or`), `let` rebinding, and root `.context.bundle` directives (`header`, `workdir`, `mount`) in `README.md` (`.context.bundle Format & Directive Reference`) and `AGENTS.md`.
    - Turn the plain backtick references to `[docs/protocol.md](docs/protocol.md)` and `[docs/adr/0001-compiled-agents-md.md](docs/adr/0001-compiled-agents-md.md)` in `README.md` into clickable Markdown links.
- Add unit tests in `tests/test_bundle.py`, `tests/test_rules_engine.py`, and `tests/test_cli.py` covering `if <key>`, `if !<key>`, `<key>=a|b`, `and` / `or` precedence, `_cond_is_invariant()` with `and`/`or`/unary tokens, `header Key: Value` and `header key value` normalization (`Bundle-Pre-Run`, `Bundle-Post-Run`), `Bundle-Workdir`/`Bundle-Mount` handler dispatch, duplicate `header` warnings, child/external bundle and transport-header ignore warnings, `export bundle_*` rejection, `--trust` enforcement, and `--compile` round-trips.

---

### ✅ [DONE] F48: Resolve claimed upstream rules in collect_directive_items before _resolve_package_dir fallback

> - **Note:** 2026-11-30, Verified direct resolution of claimed upstream rules from upstream_rules in collect_directive_items() before _resolve_package_dir() fallback, with unit test coverage in tests/test_upstream.py and tests/test_bundle.py

- When `rule <target>` matches an upstream rule fragment already present in `upstream_rules` (such as `rule vitalio/todo-md` or `rule vitalio/todo-md:todo` when piped from `todo -B`), resolve and render the rule directly from `upstream_rules` in `src/rules_engine.py` (`collect_directive_items()`) without calling `_resolve_package_dir()` or reading the package cache on disk; preserve the existing `_resolve_package_dir()` package cache fallback when `context` runs without `todo -B` on `stdin`.
- Add unit test coverage in `tests/test_upstream.py` / `tests/test_bundle.py` verifying that piped upstream rules matched by `rule <pkg>` or `rule <pkg>:<rule>` render local bundle variables and populate Layer 1 without requiring or cloning the package directory on disk.

---

### ✅ [DONE] F47: Support repeatable -b/--bundle CLI loading with stdin piping, -f overlay mode, and relative URL imports

> - **Note:** 2026-11-30, Verified repeatable -b/--bundle CLI loading in any position, piped stdin support, -f overlay mode with trust separation, and relative URL imports via urljoin.

- Bump: `MINOR`
- Extend `-b` / `--bundle <target>` to support loading one or more bundles (package `<owner>/<repo>[@ref][:<name>]`, local path, or `http(s)://` / `file://` URL) from the CLI in any argument position, both standalone (without `.context.bundle`) and overlaid on top of an explicit `-f` / `--file <FILE>` bundle source, while reading piped `stdin`:
  - **Repeatable `-b` / `--bundle <target>` CLI option (`src/cli.py`, `src/bundle.py`, `src/header.py`)**:
    - Route `-b` and `--bundle <target>` through `cmd_bundle()` as a repeatable option accepted anywhere in the `context` argument list (removing the `args[0] == "--bundle"` special case in `src/cli.py` while keeping usage errors when `-b` / `--bundle` is missing its `<target>` argument or receives an option flag `--*` as target).
    - **Standalone / override mode (one or more `-b` / `--bundle <target>`, no `-f` / `--file`)**: ignore any local `.context.bundle` or compiled `AGENTS.md` in `Workdir` and assemble the bundle solely from the synthetic root spec consisting of `bundle <target>` lines in CLI declaration order, with `spec_file = None` and root `chain = []` so top-level fragments preserve `chain: ["<target>"]`.
    - **Overlay / append mode (`-f` / `--file <FILE>` combined with one or more `-b` / `--bundle <target>`)**: load the base spec from `<FILE>` (`.context.bundle`, compiled `AGENTS.md` block with its package overlay, or custom `.bundle` file, preserving root `workdir` / `mount` directives, `spec_file`, and root `.context.bundle` chain label) and append the CLI `bundle <target>` directives after the base spec content.
  - **Piped `stdin` support with `-b` / `--bundle` (`src/bundle.py`)**:
    - Remove the `bundle_target is None` gate around `sys.stdin` reading in `cmd_bundle()` so `-b` / `--bundle` reads piped `stdin` (`context-bundle-protocol` upstream bundles, `Key: Value` preamble headers, task IDs, and prompt text, setting `.piped=1` and failing with exit code `2` on empty FIFO stdin) identically to default `context` invocation.
  - **Trust semantics for CLI `-b` / `--bundle` targets (`src/bundle.py`)**:
    - Treat `cmd`, `let x=$(...)`, and `file $(...)` inside bundles explicitly requested via CLI `-b` / `--bundle <target>` as trusted by explicit user CLI invocation (both in standalone `--bundle` mode and for the appended CLI `--bundle` directives in `-f <FILE> --bundle <target>` overlay mode, while still requiring `<FILE>` itself to be trusted if `<FILE>` or its own nested bundles contain shell commands).
  - **Relative target resolution inside URL bundles (`src/rules_engine.py`, `src/bundle.py`)**:
    - When a bundle is loaded from a URL (`http://`, `https://`, `file://`), propagate its base URL directory as `default_pkg` (or URL base context) so relative `rule` and `bundle` directives inside that URL bundle (such as `rule ./foo.md`, `rule foo`, or `bundle ./sub.bundle` without an explicit `<owner>/<repo>:` prefix) resolve relative to the parent bundle URL (appending `.md` / `.bundle` when omitted) via `urllib.parse.urljoin`.
  - **Help, documentation & tests (`src/header.py`, `README.md`, `AGENTS.md`, `tests/test_cli.py`, `tests/test_bundle.py`)**:
    - Update `HELP_USAGE`, `HELP_SECTIONS`, `README.md`, and `AGENTS.md` to document repeatable `-b, --bundle <target>`, `stdin` piping with `--bundle`, and `-f <FILE> --bundle <target>` overlay mode.
    - Add unit tests in `tests/test_cli.py` and `tests/test_bundle.py` covering repeatable `-b` / `--bundle` (package, local path, URL), piped `stdin` (upstream bundle, prompt, and `Key: Value` headers) with `--bundle`, `-f .context.bundle --bundle <url>` and `-f AGENTS.md --bundle <url>` overlay mode (including trust separation between untrusted base `-f` and trusted CLI `--bundle`), and relative `rule` / `bundle` imports inside URL bundles.

---

### ✅ [DONE] F46: Implement root workdir/mount directives, .var builtins, Bundle-Workdir/Bundle-Mount protocol headers, and protocol spec

> - **Note:** 2026-11-29, Verified root workdir/mount directives, .var builtins, Bundle-Workdir/Bundle-Mount protocol headers, mutable local let rebinding, and docs/protocol.md (v0.28.0)

- Bump: `MINOR`
- Implement root-only `workdir` and `mount` directives, leading-dot engine builtin variables (`.os`, `.vcs`, `.piped`, `.workdir`, `.dir`), `Bundle-Workdir` / `Bundle-Mount` protocol headers, mutable intra-bundle `let` rebinding, and `docs/protocol.md` per `todo-flow` ADR 0006:
  - **Leading-dot engine builtin variables (`src/header.py`, `src/rules_engine.py`, `src/bundle.py`)**:
    - Extend `VAR_NAME_PATTERN` to accept leading-dot engine builtin identifiers (`.[A-Za-z_][A-Za-z0-9_]*` alongside standard identifiers) in `{...}` placeholders and `if` conditions.
    - Expose `.os`, `.vcs`, `.piped`, `.workdir` (canonical resolved target `Workdir`), and `.dir` (canonical resolved root `.context.bundle` directory `spec_dir`) in `builtin_vars()` (while retaining legacy unprefixed `os`, `vcs`, `piped` fallback during transition so existing cached bundles continue to evaluate cleanly).
    - Reject `let .<name>=...` and `export .<name>` inside `.bundle` files with a clear error message (`leading-dot builtin variables are read-only`), while allowing explicit CLI overrides (`context .vcs=cvs`, `context .os=macos`) for testing.
  - **Root-only `workdir <path>` and `mount <path...>` directives (`src/bundle.py`, `src/rules_engine.py`)**:
    - Allow `workdir <path>` (at most once) and `mount <path...>` (one or more times, accepting space-separated paths per line as well as multiple `mount` lines) strictly inside the root `.context.bundle` (`not in_child_bundle` and `not is_external`); raise `SystemExit` with a clear error if either directive appears in a child or external `.bundle`.
    - Evaluate `workdir <path>` during Pass 1 (pre-pass): resolve `<path>` relative to `.dir` (`spec_dir`) with `expanduser()`, verify that it exists and is a directory, switch the target `wdir` and `.workdir` to that resolved path, and recompute `.vcs` against the new `.workdir`.
    - Evaluate all `cmd` directives (including `cmd context --tree`), `file` directives, and extra CLI `FILE` arguments against the resolved target `.workdir` (`wdir`), while resolving local `./` bundle references and `mount` paths relative to `.dir` (`spec_dir`).
    - Evaluate `mount <path...>`: resolve each path relative to `.dir` (`spec_dir`) with `expanduser()`, verify that each target file or directory exists on disk (raising `SystemExit` if missing), and deduplicate resolved absolute paths in declaration order.
  - **Mutable local `let` rebinding & `if` condition interpolation (`src/bundle.py`, `src/rules_engine.py`)**:
    - Freeze `inherited_vars` on entry to each bundle (variables supplied by CLI, `CONTEXT_BUNDLE_VARS`, upstream pipe, or a parent bundle) so any local `let <k>=<v>` where `<k> not in inherited_vars` can be rebound top-to-bottom within the same bundle (e.g. `let cmd=todo` followed by `if ... let cmd=todo -C ...`) while preserving caller override precedence.
    - Interpolate `{var:default}` placeholders in `eval_if_condition()` tokens via `_render_rule_vars()` before comparing `key=val` / `key!=val` (so `if todo_md.dir!= todo_md.dir!={.workdir:}` compares resolved paths).
  - **Strict `Bundle-*` system headers & producer header namespacing (`src/upstream.py`, `src/bundle.py`)**:
    - In `parse_stdin_pipe()`, read `Bundle-Workdir` (with fallback to legacy `Workdir` on stdin) as `result.workdir`, ignore any incoming `Bundle-Mount` on stdin, and unconditionally namespace every non-`Bundle-*` producer header (including `Dir` or `Workdir`) into `<owner>.<repo>.<key>` and `<repo>.<key>`.
    - In output preamble assembly (`_assemble_bundle()`), emit `Bundle-Workdir: <wdir>` (and `Workdir: <wdir>` for backward compatibility with raw consumers) plus `Bundle-Mount: <abs_path_1>, <abs_path_2>, ...` when `mount` directives are present.
  - **Protocol specification (`docs/protocol.md`, `src/header.py`, `README.md`, `AGENTS.md`)**:
    - Publish the standalone `context-bundle-protocol` v1 specification in `docs/protocol.md` covering `Bundle-*` system headers (`Bundle-Protocol`, `Bundle-Name`, `Bundle-Command`, `Bundle-Boundary`, `Bundle-Workdir`, `Bundle-Mount`), producer header namespacing, `.var` engine builtins, root `workdir`/`mount` directives, and typed fragment markers (`rule`, `file`, `cmd`, `prompt`).
    - Update `src/header.py` (`--help`), `README.md`, `AGENTS.md`, and unit tests in `tests/test_bundle.py`, `tests/test_rules_engine.py`, `tests/test_upstream.py`, and `tests/test_cli.py`.

---

### ✅ [DONE] F35: Compile self-contained AGENTS.md (--compile) and load compiled context with -f/--file override

> - **Depends on:** `F36 -> F34`, `F39`, `D1 -> F44 -> F45`
> - **Note:** 2026-11-28

- Bump: `MINOR`
- Add `context --compile [-f SPEC] [-C DIR]` and `-f, --file FILE` source selection across `src/cli.py`, `src/bundle.py`, `src/includes.py`, and `src/header.py`:
  - `context --compile [-f SPEC] [-C DIR]`: compile `.context.bundle` (or `SPEC`) into an in-place delimited `<!-- context:compiled ... -->...<!-- /context:compiled -->` block in `AGENTS.md`, preserving all user-authored project instructions outside the block across repeated compilations and recording trust for the compiled spec in `trusted.json`.
  - Self-contained compiled block: embed both Layer 1 invariant rules and conditional Layer 2 rules (`if role=...`) together with variable/command/file directives inside the compiled block so `AGENTS.md` works both as clean readable Markdown for standalone tools and as a zero-dependency offline bundle source for `context`.
  - Source resolution & `-f, --file FILE` override: in `build_bundle()` / `cmd_bundle()`, auto-select the compiled block in `AGENTS.md` when present in `Workdir` (without reading `.context.bundle` or querying external packages), falling back to `.context.bundle` otherwise; allow `-f, --file FILE` to explicitly force `.context.bundle`, `AGENTS.md`, or any custom bundle file path.
  - Deduplicated `file AGENTS.md` expansion: in `read_span()` (`src/includes.py`), strip any `<!-- context:compiled ... -->...<!-- /context:compiled -->` block when reading `AGENTS.md` so `===== $ cat AGENTS.md =====` emits only the user-authored project section (and omits the span if the remaining user section is empty) in both compiled and `.context.bundle` modes.
  - Document `--compile` and `-f, --file FILE` in `src/header.py` (`--help`), `README.md`, and `AGENTS.md` (replacing stale `{todo_md.files:}` examples in `README.md` and `tests/test_upstream.py`), add unit tests in `tests/test_bundle.py`, `tests/test_includes.py`, and `tests/test_cli.py`, and rebuild `./context` via `python3 build.py`.
- Compact `AGENTS.md` while documenting the implemented `--compile` and `-f/--file` behavior: keep module entries under `Architecture & Module Boundaries` to concise 1-3 line boundary summaries (trimming the 24-line pass-by-pass / private-helper narrative in `src/bundle.py` and algorithmic notes in `src/tree.py`) and deduplicate `Bundle Output Protocol` against `context -h` and `README.md`.

---

### ✅ [DONE] F45: Replace bare bundle/rule subcommands with --bundle/--rule and show '{prog} [k=v ...] [FILE ...]' in Commands:

> - **Depends on:** `F42`, `F44`
> - **Note:** 2026-11-28, Verified --bundle/--rule CLI cutover and {prog} default command prefix in v0.26.0

- Bump: `MINOR`
- Replace bare positional `bundle` and `rule` subcommands with `--bundle` and `--rule` in `src/cli.py` and `src/header.py`:
  - Route `args[0] == "--bundle"` (usage: `{prog} --bundle <pkg>[:<name>] [k=v] [-C DIR] [-p TEXT] [--plain] [-v] [--refresh]`) and `args[0] == "--rule"` in `main()` (`src/cli.py`).
  - When `args[0]` is bare `"bundle"` or `"rule"`, fail with exit code `2` and `f"{prog}: unknown bare command '{args[0]}'; did you mean '--{args[0]}'?"` so every non-default command uses the `--<command>` flag contract.
- Update `HELP_USAGE` and `HELP_SECTIONS` in `src/header.py`:
  - In `Commands:`, prefix the bare default invocation row with `{prog}` (`"{prog} [k=v ...] [FILE ...]"`) per `agents/cli/help.md`, and update the subcommand rows to `"--bundle <pkg>[:<name>] [k=v]"` and `"--rule <pkg>[:<name...>] [k=v]"`.
- Update `README.md`, `AGENTS.md`, and unit tests in `tests/test_cli.py`, `tests/test_core.py`, `tests/test_rules_engine.py`, and `tests/test_bundle.py`, rebuild `./context` via `python3 build.py`, and verify `python3 build.py --check`.

---

### ✅ [DONE] F44: Remove hardcoded DEFAULT_RULES_PKG (vitalio/agents-rules) and resolve root targets without hidden package fallback

> - **Depends on:** `D1`, `F43`
> - **Note:** 2026-11-28, Removed hardcoded DEFAULT_RULES_PKG, resolved root targets via explicit packages/paths or local agents/, disabled intra-package repo-shorthand fallback, passed GIT_TERMINAL_PROMPT=0 and DEVNULL stdin to git clone, updated --list/--init, and tracked local package bundles in trusted.json.

- Bump: `MINOR`
- Remove `DEFAULT_RULES_PKG = "vitalio/agents-rules"` from `src/header.py`, `src/core.py`, `src/rules_engine.py`, `src/bundle.py`, and `src/cli.py` so `context` has no hardcoded knowledge of `vitalio/agents-rules`:
  - Root-level `bundle` and `rule` directives in `.context.bundle` and CLI (`context bundle ...`, `context rule ...`) must specify an explicit `<owner>/<repo>[@<ref>][:<item>]` package, URL, or local path (`./...`, `../...`), or match a rule/bundle in the current repository's local `agents/` directory; nested directives inside an external package bundle continue to inherit `default_pkg = child_pkg`.
  - Do not fall back to `<owner>/<repo>` repo-shorthand in `_parse_target_spec()` when `default_pkg` is set (nested directives inside a package bundle) and the unprefixed two-segment target (e.g. `rule role/reivew`) does not exist in `default_pkg`, so typos in intra-package rule or bundle paths fail immediately with `unknown rule/bundle ... in package ...` instead of attempting to clone `https://github.com/<seg1>/<seg2>.git`.
  - Pass `GIT_TERMINAL_PROMPT=0` in `env` and `stdin=subprocess.DEVNULL` to `git clone` in `_ensure_remote_package()` so nonexistent or unauthenticated remote packages fail fast without blocking on an interactive `Username for 'https://github.com':` prompt.
  - Update `context --list [pkg]` (`cmd_list_rules()`) so running without a `pkg` argument lists built-in variables together with any local `agents/` bundles/rules and packages referenced in the current `.context.bundle` (or prints a usage hint when none are present), and update `default_spec_template()` (`context --init`) and `HELP_SECTIONS` (`{default_pkg}` removal in `src/header.py` and `src/core.py`).
  - Fix nested target resolution when a local directory package (`./path/to/pkg:<item>`) includes sibling bundles or rules so `work_dir` remains anchored at the repository root and local package files inside `root_dir` are tracked as local files in `trusted.json`.
  - Update `README.md`, `AGENTS.md`, and unit tests in `tests/test_core.py`, `tests/test_cli.py`, `tests/test_rules_engine.py`, and `tests/test_bundle.py`, rebuild `./context` via `python3 build.py`, and verify `python3 build.py --check`.

---

### ✅ [DONE] F43: Remove legacy agents_bundle, .agents_bundle, todo_md, and run_block migration shims

> - **Depends on:** `F42`
> - **Note:** 2026-11-28, Removed legacy agents_bundle, .agents_bundle, todo_md, and run_block migration shims across src/, install.sh, README.md, AGENTS.md, and tests/.

- Bump: `PATCH`
- Remove post-ADR-0004 legacy migration shims and fallbacks across `src/`, `install.sh`, `README.md`, `AGENTS.md`, and `tests/` (keeping canonical `context-bundle-protocol` v1 variable normalization `<owner>.<repo>.*` / `todo_md.*` in `src/upstream.py` intact):
  - `src/header.py` & `src/bundle.py`: remove `LEGACY_REPO_MARKER`, `LEGACY_SPEC_FILE_NAME` (`.agents_bundle`), and `LEGACY_RULE_ID`; resolve only `SPEC_FILE_NAME` (`.context.bundle`) in `find_spec_file()`, `cmd_trust()`, `parse_spec()`, and `build_bundle()`; remove `LEGACY_RULE_ID` and `"agents_bundle"` from `spec_rules` / `upstream_rule_entries` filters; drop `(or .agents_bundle)` from `HELP_SECTIONS` and error messages.
  - `src/core.py`: remove `_OBSOLETE_VITALIO_PKGS = ("agents_bundle", "run_block", "todo_md")` and `_migrate_and_prune_cache()` (`~/.cache/agents_bundle` migration and obsolete package pruning).
  - `src/cli.py` & `install.sh`: remove `_remove_legacy_binary()`, `LEGACY_REPO_MARKER` checks, `self_file.name == "agents_bundle"` rename logic in `cmd_update()`, and `agents_bundle` binary/cache cleanup in `cmd_uninstall()` and `install.sh`.
  - `README.md`, `AGENTS.md`, & `tests/`: remove `.agents_bundle` and `~/.cache/agents_bundle` migration references from documentation; update `tests/helpers.py`, `tests/test_bundle.py`, `tests/test_rules_engine.py`, `tests/test_cli.py`, `tests/test_core.py`, and `tests/test_includes.py` to use `.context.bundle`, `vitalio/todo-md`, and `context_bundle_mod`, and remove obsolete legacy migration tests.
- Rebuild `./context` via `python3 build.py` and verify the full unit test suite passes.

---

### ✅ [DONE] F42: Fold --check-update into --update [--check | --force], separate Usage: from Commands: in context -h, and compact left-column signatures

> - **Note:** 2026-11-28, Folded --check-update and --self-update into --update [--check | --force], separated Usage: from Commands: in context -h, compacted left-column signatures, and added HELP_MAX_LEFT guard.

- Bump: `MINOR`
- Fold `--check-update` and `--self-update` into `context --update [--check | --force]` in `src/cli.py` and `src/header.py` per `agents/cli/lifecycle.md`:
  - Replace the top-level `--check-update` flag and `--self-update` alias with `context --update [--check | --force]` (`cmd_update(check=..., force=...)` or routing `--update --check` to `cmd_check_update()`), rejecting unknown flags or mutually exclusive `--check` + `--force` with exit status `2`.
- Update `src/header.py` and `src/core.py` (`HELP_USAGE`, `HELP_SECTIONS`, `usage_text()`) to match the refined `agents/cli/help.md` layout contract:
  - Render top-level `Usage:` syntax lines (`{prog} [k=v ...] [-p TEXT] [FILE ...]`, `{prog} <command|flag> [args] [opts]`) as a compact usage block rather than a two-column table.
  - Add a dedicated `Commands:` section for subcommands and mode flags (`bundle <pkg>[:<name>] [k=v]`, `rule <pkg>[:<name...>] [k=v]`, `--list | -l [pkg]`, `--update-cache`, `--init [--force]`, `--trust [opts]`, `--tree [DIR] [opts]`, `--update [--check | --force]`, `--uninstall`) without repeating `{prog} ` on every row, listing `--trust` sub-options (`--revoke`, `--list`, `-C DIR`) in the description column so the shared description column shifts left to ~34 columns.
  - Move `-V, --version` and `-h, --help` to the end of `Options:`, and guard `render_help_section()` / `usage_text()` with a maximum left-column cap (`HELP_MAX_LEFT`) so long custom binary names wrap/break cleanly without squeezing the right-hand column.
- Update `tests/test_cli.py`, `README.md`, and `AGENTS.md` to reflect `context --update [--check | --force]` and the grouped `-h`/`--help` sections, rebuild `./context` via `python3 build.py`, and run the test suite.

---

### ✅ [DONE] D1: Design local .context/ overlays, package lock/vendoring, and ephemeral task-scout bundles

> - **Depends on:** `F39 -> F40 -> F41`, `B3`
> - **Note:** 2026-11-28, Rejected dedicated .context/, lock.json, vendor/, and tasks/ engine abstractions in favor of removing hardcoded DEFAULT_RULES_PKG (F44), compiling self-contained AGENTS.md with in-place <!-- context:compiled --> blocks and -f/--file selection (F35), and using standard conditional bundle directives for preload slices.

- Evaluate separating repository-exported rules/bundles under root `agents/` from project-local context assembly assets under `.context/`:
  - `agents/` remains the public package export directory consumed by downstream projects (`<owner>/<repo>`).
  - `.context/rules/` (optional) stores project-local roles and rules that are not exported outside the repository.
  - `.context/tasks/<ID>.bundle` (gitignored ephemeral file) stores pre-flight task reconnaissance slices (`file <path>:<start>-<end>`) and entry-point notes generated by a fast read-only scout step (`role=scout` / `lets scout <ID>`).
- Preserve 100% prompt-cache prefix stability when loading `.context/tasks/<ID>.bundle`: inject task-scout `file` and `prompt` fragments strictly into the dynamic session tail (`user[0]`) without mutating Layer 1 or Layer 2 `[system]` rules (`F39`).
- Evaluate offline-first package pinning (`.context/lock.json` recording commit SHA and tree hash, plus optional `.context/vendor/<owner>/<repo>/` for standalone external repositories without forcing duplicate vendor commits across local multi-repo workspaces) and unified project trust (`context --trust` hashing `.context.bundle` and `.context/` instead of per-binary `allow` Maintenance).

---

### ✅ [DONE] F41: Require trusted.json for all commands including context --tree and deduplicate trust-tree walks

> - **Depends on:** `F40`
> - **Note:** 2026-11-27, Required trusted.json for all commands including context --tree, deduplicated trust-tree walks via cached snapshot, qualified external templates with bundle identity, and added target dir hint and positional [DIR] to --trust.

- Bump: `PATCH`
- Require `trusted.json` verification for every `cmd ...`, `let <k>=$(<cmd>)`, and `file $(<cmd>)` directive without exception (including `context --tree`), so untrusted `.context.bundle` specs remain strictly declarative (`rule`, `prompt`, static `let`/`export`/`if`, and `file` bounded to `spec_dir`).
- Remove `_is_safe_builtin_command()` and `_is_safe_tree_args()` from `src/bundle.py`, keeping in-process `_tree_from_args()` in `_run_spec_command()` purely as a runtime performance fast path after trust verification.
- Reuse the computed `(local_files, external_templates, pending_commands, digest)` trust snapshot across `is_spec_trusted()`, `_prompt_tty_trust()`, and `_ensure_root_spec_trusted()` within a single run instead of re-walking the bundle tree on disk multiple times, and qualify external command templates in the trust digest with their originating bundle identity.
- Include the target directory in the untrusted error hint in `_ensure_root_spec_trusted()` when `spec_file.resolve().parent != Path.cwd().resolve()` (for example, when `Workdir` is piped from an orchestrator via `todo <project>:<ID> -B | context` or passed via `-C DIR`), suggesting `inspect <spec_path> and run 'context --trust -C <dir>' to trust this file` (and accept an optional positional `[DIR]` in `cmd_trust()` alongside `-C DIR`).
- Update `README.md`, `AGENTS.md`, and `tests/test_bundle.py`, and rebuild `./context` via `python3 build.py`.

---

### ✅ [DONE] B3: Fix context --tree hang on large/CVS repositories (.cvsignore pruning and O(D log D) tree collapse)

> - **Note:** 2026-11-27

- Bump: `PATCH`
- In `src/tree.py` (`_TREE_SKIP_DIRS`, `_collect_repo_files()`):
  - Add `"CVS"`, `".svn"`, and `".hg"` to `_TREE_SKIP_DIRS` so VCS metadata directories are never walked during non-Git `os.walk()` fallback.
  - When falling back to `os.walk(root)` (e.g., in CVS repositories or plain directories where `git ls-files` exits non-zero), load ignore patterns from root `.cvsignore` and `.gitignore` (supporting basename/path globs via `fnmatch`, while preserving `AGENTS.md` files even if listed in `.cvsignore` / `.gitignore`) and prune matching directories in `dirnames[:]` and files in `filenames` before inspecting file metadata.
- In `src/tree.py` (`build_repo_tree()`):
  - Eliminate the `O(D^2)` bottleneck where Stage 1 (`deep_candidates`), Stage 2 (`trunc_candidates`), and Stage 3 (`top_candidates`) re-render the entire tree (`render_dir("")`) and rescan `all_dirs` on every single-directory collapse iteration (which hangs on repositories with thousands of nested directories such as `~/zon1`).
  - Maintain visible line counts incrementally as directories are collapsed / file lists truncated (or batch/binary-search ordered collapse candidates) so `render_dir()` only runs when checking the final token budget (`approx_tokens <= max_tokens`), keeping tree rendering sub-second on repositories with 10,000+ directories and 50,000+ files.
- Add unit tests in `tests/test_tree.py` covering `CVS/` and `.cvsignore` (`build.*`, glob patterns, and `AGENTS.md` preservation) during `os.walk` fallback as well as fast tree generation on deep multi-thousand-directory trees; update `AGENTS.md` and rebuild `./context` via `python3 build.py`.

---

### ✅ [DONE] L2: Remove session handoff and legacy run_block pipe from agents/context.md

> - **Note:** 2026-11-26, Renamed Session assembly and handoff to Bundle assembly and removed legacy | run_block pipe in agents/context.md

- Bump: `PATCH`
- Clean up `agents/context.md` and sync `EMBEDDED_RULE_CONTEXT` in `context`:
  - Rename `Session assembly and handoff:` to `Bundle assembly:` and remove `| run_block` from `[<upstream_cmd> | ]{cmd:context} [key=val ...] [-p "<prompt>"] [file ...]` so the embedded `context` rule describes only bundle assembly without instructing worker sessions to pipe into a runner for session handoff.
- Update any affected tests in `tests/` and verify the test suite passes.

---

### ✅ [DONE] F40: Replace allow directive and hardcoded git/todo command whitelists with unified trusted.json command-tree hashing

> - **Depends on:** `F39`
> - **Note:** 2026-11-26

- Bump: `MINOR`
- Remove the `allow` directive (and inline `bundle ... allow=...`) from the `.bundle` language in `src/bundle.py` and `src/header.py`, leaving the 8 core directives (`bundle`, `rule`, `file`, `cmd`, `prompt`, `let`, `export`, `if` / `else if` / `else`).
- Remove all hardcoded external CLI command whitelists and shell-command executable parsers from `src/bundle.py`: `_GIT_READONLY_SUBCMDS`, `_GIT_BRANCH_VALUE_FLAGS`, `_GIT_BRANCH_SAFE_BOOL_FLAGS`, `_is_safe_git_branch_args()`, `_TODO_MUTATING_SUBCMDS`, `_TODO_READONLY_SUBCMDS`, `_TODO_FORBIDDEN_FLAGS`, `_is_safe_todo_args()`, `_SHELL_WRAPPER_BINS`, `_parse_allow_bins()`, `_extract_subshells_and_segments()`, `_extract_command_executables()`, `_check_command_allowed()`, and the legacy `agents_bundle` executable alias. Keep only the in-process `context --tree` fast path exempt from external shell execution trust.
- Unify trust verification around `context --trust` (`trusted.json`): compute the trust digest over the root `.context.bundle` (and local child bundles) together with the ordered set of shell command templates (`cmd ...`, `let x=$(...)`, `file $(...)`) collected across referenced external bundles; when untrusted, display the pending shell commands in the `/dev/tty` `[y/N]` trust prompt (or non-interactive error message), and automatically record trust in `trusted.json` when creating a starter file via `context --init`.
- Update `README.md`, `AGENTS.md`, and `tests/test_bundle.py`, and rebuild `./context` via `python3 build.py`.

---

### ✅ [DONE] F39: Resolve exported session variables in a pre-pass and stratify rules into invariant and conditional cache layers

> - **Depends on:** `F38`
> - **Note:** 2026-11-26, Resolved exported session variables in a pre-pass, added rule <owner>/<repo> package shorthand with upstream rule reuse, and stratified rules into invariant Layer 1 and conditional Layer 2 cache layers.

- Bump: `MINOR`
- In `parse_spec()` and `build_bundle()` (`src/bundle.py`, `src/rules_engine.py`), combine a two-pass session variable pre-pass, package-shorthand `rule <owner>/<repo>` resolution, and two-layer rule cache stratification while preserving `.context.bundle` declaration order within each layer:
  - Pass 1 (session variable & `export` pre-pass): traverse `.context.bundle` and child `.bundle` ASTs evaluating only `allow`, `let`, `export`, `if` / `else if` / `else`, and nested `bundle` directives without running `cmd` or expanding `file` items (caching dynamic `let x=$(...)` results by scope and command so subshells never execute twice). Enforce strict precedence: CLI `key=val` (`CONTEXT_BUNDLE_VARS`) > root `.context.bundle` `let key=val` (and inline `bundle ... key=val`) > child bundle `export <var>` in top-down order (first non-empty writer wins; empty values do not claim the variable and later child bundles cannot overwrite an already-resolved non-empty variable) > child bundle-local `let key=default`.
  - Pass 2 (declaration-order content collection): evaluate `.context.bundle` top-down with `session_vars` populated from Pass 1 so `core` placed first in `.context.bundle` sees `role`, `task`, and `title` exported by a trailing `adapters/todo-md` bundle.
  - Default package rule shorthand (`rule <owner>/<repo>[@<ref>]`): mirror `bundle <owner>/<repo>` by enabling `allow_repo_shorthand=True` for `rule` targets without `:`, resolving in order: (1) `agents/<repo>.md` (or `agents/<repo>/<repo>.md`), (2) `agents/default.md` (or `agents/default/default.md`), (3) the sole rule in `agents/*.md` when the package contains exactly one rule (`len(rules_dict) == 1`), returning its canonical rule ID `<owner>/<repo>:<rule_key>` (e.g. `rule vitalio/todo-md` -> `vitalio/todo-md:todo`) and reusing the already-piped upstream rule body from `up_groups["rules"]` when that canonical ID is present in piped stdin.
  - Two-layer `===== Rules =====` cache stratification in `build_bundle()`: partition collected rules into Layer 1 (role- and session-invariant rules from `.context.bundle` whose condition chain and template placeholders do not reference dynamic session/pipeline variables such as `role`, `piped`, `upstream.vars` / `todo_md.*`, `export` variables, or CLI overrides — e.g. unconditional `core/*`, `os/*`, `vcs/*`, `vitalio/todo-md:todo` via `adapters/todo-md`, `collab/commits`, and `release/*` rules — followed by the embedded `vitalio/context-bundle:context` rule) and Layer 2 (session- and role-conditional rules from `.context.bundle` in declaration order, followed by any remaining unreferenced upstream piped `up_groups["rules"]`).
- Update `README.md` and `AGENTS.md`, and add unit tests in `tests/test_bundle.py` and `tests/test_rules_engine.py` covering `rule <owner>/<repo>` shorthand resolution, `adapters/todo-md` placed after `core`, variable precedence across CLI / root `let` / multiple child `export` bundles, and Layer 1 before Layer 2 rule stratification across role switches and piped vs. non-piped runs.

---

### ✅ [DONE] F38: Enforce workdir boundary on root .context.bundle file directives and require trust for non-builtin shell commands

> - **Note:** 2026-11-25, Enforced Workdir boundary on root .context.bundle file directives and added (realpath, sha256) trust enforcement for non-builtin shell commands (v0.21.0).

- Bump: `MINOR`
- Close two untrusted-repository security gaps when running `context` in a directory with a repository-local `.context.bundle` (`src/bundle.py`, `src/includes.py`, `src/cli.py`, `src/header.py`):
  - Workdir boundary on root `file` directives: always pass `root_dir=spec_dir` to `_expand_include()` for all `file` directives inside `.context.bundle` (not only external child bundles), preventing a malicious root `.context.bundle` from reading sensitive files outside the repository (such as `file ~/.ssh/id_rsa` or `file ../../secrets.env`) while keeping explicit user CLI file arguments (`context /path/to/file`) unrestricted.
  - Safe default command policy and explicit trust for root `.context.bundle` shell execution: allow built-in read-only inspection commands (`context --tree`, read-only `git status`/`branch`/`log`/`diff`/`rev-parse`, and read-only `todo` queries) in root `.context.bundle` out of the box with zero friction, but require explicit repository trust before executing arbitrary shell commands (`cmd ...`, `let x=$(...)`, `file $(...)`) or custom `allow <bin...>` grants from a root `.context.bundle`.
  - Persist trusted `(realpath, sha256)` entries in `${XDG_STATE_HOME:-~/.local/state}/context-bundle/trusted.json` (`0600` permissions) managed via `context --trust [--revoke | --list]` (or an interactive `/dev/tty` confirmation prompt when a TTY is attached, failing closed in non-interactive pipes with an actionable error message instructing the user to inspect `.context.bundle` and run `context --trust`).
  - Document the root `.context.bundle` trust and `Workdir` boundary model in `README.md`, `AGENTS.md`, and `src/header.py` (`--help`), and add unit tests in `tests/test_bundle.py`, `tests/test_includes.py`, and `tests/test_cli.py`.

---

### ✅ [DONE] F37: Sync README.md starter .context.bundle example with current agents-rules taxonomy and tighten Quick Start

> - **Note:** 2026-11-24, Synced starter .context.bundle example with current agents-rules taxonomy and moved slice/bundle behavior details out of Quick Start into reference sections

- Update the starter `.context.bundle` example in `README.md` to use current `vitalio/agents-rules` bundle/rule identifiers (`bundle vitalio/agents-rules:adapters/todo-md`, `bundle vitalio/agents-rules:stack/python py_min=3.9`, `bundle vitalio/agents-rules:stack/cli`, `rule vitalio/agents-rules:release/semver`) instead of removed `adapters/todo_md` and `stack/python-cli`.
- Move detailed slice merge and `context bundle` behavioral edge cases out of `Quick Start` into the reference sections below so `Quick Start` stays concise and scenario-focused per `agents/stack/cli/docs.md`.

---

### ✅ [DONE] F34: Restructure README.md with progressive disclosure, scenario-based Quick Start, and CLI Reference tables

> - **Depends on:** `F36`
> - **Note:** 2026-11-23, Restructured README.md with progressive disclosure, scenario-based Quick Start, and CLI Reference tables; aligned context -h description column across all sections.

- Rewrite README.md following progressive-disclosure and CLI documentation conventions:
  - Header & intro: '# context-bundle (`context`)' with a bold one-line tagline, a concise 3-4 line overview, and a short '## Key Features' bullet list (moving low-level stdin preamble, FIFO exit-2, and namespace normalization details out of the top intro into the protocol section).
  - '## Quick Installation': curl | sh install, custom --name / --dir options, and --check-update / --update / --uninstall.
  - '## Quick Start': replace the monolithic 22-command 'CLI Usage' dump with short, scenario-grouped examples (initializing and building a bundle / piping with todo and run, passing prompts and file globs or line-range slices, rendering standalone bundles/rules and listing catalogs, and printing token-budgeted repository file trees).
  - '## CLI Reference': structured tables/lists for Commands, Options, and Environment variables in full sync with 'context -h'.
  - '## .context.bundle Format & 9-Keyword Directive Reference': starter example and the 9-keyword directive specification (bundle, rule, file, cmd, prompt, let, export, if/else if/else, allow).
  - '## Bundle Output Protocol & Piped Input': Key: Value preamble and Bundle-* headers, canonical 4-kind JSON fragment markers (rule, file, cmd, prompt), --plain mode, piped stdin / Bundle-Name producer namespace normalization (<owner>.<repo>.<key> and <repo>.<key>), chain provenance, and embedded rule.
  - '## Package Cache' and '## License'.

- Align the description column in `context -h` (`src/core.py:usage_text()`) at a single shared column across all tabular sections (`Usage:`, `Options:`, `Bundle Output Protocol:`, `Environment:`) per `vitalio/agents-rules:stack/cli/help`.

---

### ✅ [DONE] F36: Show total byte size and large/dense file sizes in context --tree

> - **Note:** 2026-11-23, Added total size summary and large/dense file byte sizes to context --tree

- Always include total size in the `# Total: <N> files, <M> lines (<size>)` summary line of `context --tree` (formatted compactly in `B` / `KB` / `MB`).
- For individual files in the tree, keep the compact `(<N>L)` label by default and append byte size `(<N>L, <X>K)` only when a file is at least `16 KB` (`16384` bytes) or has an average line length above `120` bytes/line (catching minified/dense single-line files without cluttering small source files).
- Add unit tests in `tests/test_tree.py` and update `README.md` / `AGENTS.md` if needed.

---

### ✅ [DONE] F27: Rename project to context-bundle and CLI utility to context

> - **Depends on:** `F15`, `F33`
> - **Note:** 2026-11-23, Renamed repository to vitalio/context-bundle and CLI utility to context with qualified Bundle-Name producer namespaces, CONTEXT_BUNDLE_* environment variables, automatic cache/binary migration, and --uninstall

- Rename project/repository references from `agents_bundle` to `context-bundle` (`vitalio/context-bundle`) and CLI entrypoint to `context` per `todo_flow:D8` (`docs/adr/0004-ecosystem-rename-and-cutover.md`):
  - Emit `Bundle-Name: vitalio/context-bundle`, embedded rule `agents/context.md` (`{cmd:context}`, `id: "vitalio/context-bundle:context"`, `chain: ["vitalio/context-bundle"]`), and repo marker `# context-bundle-repo: vitalio/context-bundle`.
  - Support qualified `Bundle-Name: <owner>/<repo>` on `stdin` in `src/upstream.py`: normalize `/` -> `.` and `-` -> `_` so producer headers populate both `<owner>.<repo>.<key>` (`vitalio.todo_md.task`) and the unambiguous short alias `<repo>.<key>` (`todo_md.task`), omitting the short alias only if two producers in the same pipeline share `<repo>` under different owners.
  - Switch environment variables to `CONTEXT_BUNDLE_*` (`CONTEXT_BUNDLE_VARS`, `CONTEXT_BUNDLE_PLAIN`, `CONTEXT_BUNDLE_CACHE_DIR`, `CONTEXT_BUNDLE_LOCAL_PKG_DIR`, `CONTEXT_BUNDLE_SHELL`, `CONTEXT_BUNDLE_UPDATE_URL`, and installer `CONTEXT_BUNDLE_NAME`, `CONTEXT_BUNDLE_INSTALL_DIR`).
  - Migrate package cache in `cache_dir_path()` and `install.sh`: atomically rename `~/.cache/agents_bundle` -> `~/.cache/context-bundle` and prune obsolete `packages/vitalio/{agents_bundle,run_block,todo_md}` clones.
  - Replace any existing `agents_bundle` binary in `$INSTALL_DIR` during `install.sh` / `--update`, add `--uninstall` to `context` and `install.sh`, rename the GitHub repository `vitalio/agents_bundle` -> `vitalio/context-bundle` and update local `git remote` URL, update `cmd agents_bundle --tree` -> `cmd context --tree` across workspace `.context.bundle` files so subsequent sessions do not invoke removed `agents_bundle`, and run `python3 build.py && ./install.sh --yes`.
- Acceptance criteria: GitHub repo is `vitalio/context-bundle`, `build.py` outputs `context`, `install.sh` installs `context` and removes legacy `agents_bundle`, `--uninstall` removes `context` and `~/.cache/context-bundle`, and `python3 -m unittest discover -s tests` passes.

---

### ✅ [DONE] F33: Remove transitional .bundle directives, legacy package layouts, and legacy fragment kind aliases

> - **Depends on:** `F15`
> - **Note:** 2026-11-23, Removed transitional .bundle directive aliases, legacy package directories, and legacy upstream fragment kind aliases

- Remove transitional `.bundle` directive aliases (`ruleset`, `include`, `$`, `!`, `var`, `expose`) and legacy `[if ...]` / `[/if]` / `[endif]` conditional syntax (`_preprocess_legacy_if_lines`, `IF_PREFIX_RE`, `[if ...]` in trace labels) from `src/bundle.py`, `src/rules_engine.py`, and `src/cli.py`.
- Remove legacy package directory resolution (`rules/`, `src/rules/`, `rulesets/`, `src/rulesets/`, `bundles/`, `src/bundles/`) and `*.ruleset` file discovery from `src/rules_engine.py`, keeping only the canonical `agents/` directory with `.bundle` and `.md` files.
- Remove legacy upstream fragment kind aliases (`include`, `task`, `context`) from `src/upstream.py` (`PROMPT_KINDS`, `_KIND_NORMALIZATION`, `_FRAGMENT_GROUPS`), keeping only the 4 canonical ADR-0003 fragment kinds (`rule`, `file`, `cmd`, `prompt`).
- Strip historical `- Role:` and `- Target files:` lines from `TODO_ARCHIVE.md`.
- Acceptance criteria: only the 9 canonical `.bundle` keywords (`bundle`, `rule`, `file`, `cmd`, `prompt`, `let`, `export`, `if`/`else if`/`elif`/`else`, `allow`), canonical `agents/` layout, and 4 fragment kinds (`rule`, `file`, `cmd`, `prompt`) remain; `AGENTS.md`, `README.md`, `--help`, and `tests/test_*.py` are updated; `./build.py` and `python3 -m unittest discover -s tests` pass.

---

### ❌ [CANCELED] L1: Clarify ~1000-line module size guideline as pragmatic recommendation rather than hard split trigger

> - **Note:** moved to todo_flow

- Observed problem: the modular cohesion rule wording ('split any module that exceeds about 1000 lines') gets interpreted by planning and worker sessions as a hard line-count cap, prompting artificial relocation of cohesive helpers across modules just to keep `wc -l` below 1000.
- Context & impact: splitting or moving functions across modules solely to satisfy a line threshold when a module remains cohesive and focused on a single architectural layer hurts locality and maintainability.

---

### ✅ [DONE] F15: Unify ruleset into .bundle, implement Bundle-Name producer namespaces, Python-indented if/let/export/file/cmd language, and drop Windows support

> - **Depends on:** `F6`, `F7`, `F10`
> - **Note:** 2026-11-23, Unified ruleset into .bundle, implemented Bundle-Name producer namespaces, 9-keyword Python-indented .bundle language, canonical 4-kind fragments, .ctx.bundle support, and dropped Windows support

- Implement the unified `.bundle` language, producer namespacing, canonical 4-kind fragment model, and POSIX-only cleanup per `todo_flow` `docs/adr/0003-task-targeted-bundle-architecture-and-atomic-rule-taxonomy.md`:
  - Unify `ruleset` into `bundle` across `src/rules_engine.py`, `src/bundle.py`, `src/cli.py`, and `src/header.py` as the single additive composition primitive (removing `-exclude` support while keeping `ruleset` and `*.ruleset` as legacy aliases during migration).
  - Support `.ctx.bundle` as the canonical root spec filename in `find_spec_file()` and `--init` with seamless fallback to `.agents_bundle`.
  - Emit `Bundle-Name: agents_bundle` in non-plain output headers. When unpacking an upstream `context-bundle-protocol` stream in `src/upstream.py`, read `Bundle-Name: <producer>` (rejecting duplicate producer names in the same pipeline) and automatically namespace all non-transport preamble headers (except `Workdir`) as `<producer>.<key_lower>` (e.g. `todo_md.task`, `todo_md.prefix`, `todo_md.status`, `todo_md.title`, `todo_md.files`, `todo_md.role`). Support dot-separated variable names (`[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*`) in `if`, `let`, `export`, and `{name:default}`.
  - Standardize `context-bundle-protocol` fragment kinds to the 4 canonical `.bundle` content directives (`rule`, `file`, `cmd`, `prompt`): emit `"kind": "file"` (instead of `"kind": "include"`) in `src/includes.py` `render_span()`, and normalize legacy upstream `"include"` -> `"file"` and `"task"` / `"context"` -> `"prompt"` in `src/upstream.py`.
  - Implement the 9-keyword `.bundle` vocabulary with top-down declaration-order assembly (`file` and `cmd` emitted in exact declaration order rather than grouping all `cmd` before all `file`):
    - `bundle <target> [k=v ...]`
    - `rule <target...> [k=v ...]`
    - `file <path|glob|slice...>` (legacy alias `include`; space-separated items; empty `file` after variable expansion is a no-op)
    - `cmd <shell_cmd>` (legacy alias `$`)
    - `prompt <text>`
    - `let <k>=<v>` / `let <k>=$(<cmd>)` (legacy alias `var`; lexically scoped to the current bundle and its children, never leaking upward to parent/sibling bundles or output preamble headers)
    - `export <k...>` (legacy alias `expose`; promotes variables to session scope and emits them as `Key: Value` output preamble headers when non-empty, removing unexported variables and `Bundle-Expose`/`Bundle-Hide` from the output preamble)
    - `if <cond>`, `else if <cond>` (synonym `elif <cond>`), `else` with mandatory 4-space Python-style indentation blocks without colons or `endif` (retaining legacy `[if ...]` / `[/if]` compatibility)
    - `allow <bin...>` (`F10`)
  - Drop Windows support: remove `install.ps1`, `os.name == 'nt'` / PowerShell branches in `src/rules_engine.py` and `src/bundle.py`, and `windows-latest` from `.github/workflows/ci.yml`.

---

### ✅ [DONE] F10: Enforce command allowlist policy in .agents_bundle for external bundles

> - **Depends on:** `F13`, `F7`
> - **Note:** 2026-11-23, Enforce command allowlist and workspace-root include boundary for external bundles

- Support an explicit allowlist directive in root `.agents_bundle` (e.g. `allow <cmd1> <cmd2> ...` or per-bundle `bundle <pkg> allow=...`) defining which executables external bundles are permitted to run via `$` commands and `var x=$(...)` subshells in `parse_spec()` and `build_bundle()` (`src/bundle.py:167-566`).
- Statically inspect all parsed commands from included bundles before executing any shell command; fail fast with a clear error naming the blocked command and originating bundle if any command executable is not in the user's allowlist.
- Restrict `include` paths from external bundles in `_expand_include()` (`src/bundle.py:313-360`) to files inside the repository root (`spec_dir`) so external bundles cannot read arbitrary host paths outside the workspace.

---

### ✅ [DONE] F7: Support agents/ package directory, custom relative paths, and @ref local-resolve fix

> - **Depends on:** `F13`, `F30`
> - **Note:** 2026-11-22

- Standardize `agents/` as the canonical package directory for rules (`.md`) and bundles (`.bundle`) across repositories (supporting logical domain subdirectories, `owner/repo` -> `agents/<repo>.bundle` or `agents/default.bundle`, and `owner/repo:domain` -> `agents/domain/domain.bundle`) while keeping fallback compatibility with legacy root `rules/`, `rulesets/`, `bundles/` and `src/` paths in `_load_package_from_dir()` and `resolve_bundle_source()` in `src/rules_engine.py:175-415`.
- Support explicit relative file paths inside a package (`owner/repo[@ref]:path/to/file`) and local relative paths (`./...`, `../...`).
- Fix `_ensure_remote_package()` in `src/rules_engine.py:242-295` so explicit `@<ref>` on `vitalio/*` packages fetches the requested ref instead of returning the unpinned local working tree.
- Keep `agents/agents_bundle.md`, `AGENTS.md`, `README.md`, `src/header.py`, and unit tests in `tests/test_rules_engine.py:1-323` and `tests/test_bundle.py:1-260` in sync.

---

### ✅ [DONE] F32: Render table-driven -h/--help output wrapped to <= 100 columns per stack/cli

> - **Note:** 2026-11-22

- Replace static `USAGE_TEMPLATE.format(...)` in `src/header.py` and `usage_text()` (`src/core.py`) with structured table-driven help rendering (`HELP_MAX_WIDTH = 100`, `HELP_PROSE_WIDTH = 80`, `HELP_INDENT = 2`, `HELP_GAP = 2`, matching `todo_md` and `vitalio/agents-rules:stack/cli`).
- Measure the left column width after expanding `{prog}`, `{default_pkg}`, and `{cache_dir}` within each section (`Usage:`, `Options:`, `Bundle Output Protocol:`, `Environment:`) so all descriptions and wrapped continuation lines align to the same column and no line exceeds 100 columns.
- Rebuild `./agents_bundle` via `python3 build.py` and add unit test assertions in `tests/test_cli.py` verifying that every line of `agents_bundle -h` / `--help` is `<= 100` columns and section description columns are aligned.

---

### ✅ [DONE] B2: Normalize upstream rule fragments through _parse_md_text() and _render_rule_vars()

> - **Note:** 2026-11-22

- In `build_bundle_from_spec()` (`src/bundle.py:345-415`), when ingesting upstream `kind: "rule"` fragments from `up_groups["rules"]`, pass each upstream rule body through `_parse_md_text(up_body, up_uid)[1]` and `_render_rule_vars(..., {**builtin_vars(spec_dir, piped=piped), **effective_cli_vars}).strip()` before appending to `pending_rules` (matching the processing applied to `EMBEDDED_RULE_NAME` and `.agents_bundle` rules):
  - Strips any leading `# Description:` metadata line from upstream tool rules (such as `todo_md:todo_md`).
  - Evaluates `[if ...]` conditional blocks/lines and `{cmd:...}` / template variable substitutions against the active session variables (`role`, `task`, etc.).
  - Skips appending the upstream rule if the rendered body is empty after conditional filtering.
- Add unit tests in `tests/test_upstream.py` verifying that upstream `rule` fragments have `# Description:` stripped, `[if role=...]` blocks filtered against `Role:` preamble headers or CLI `role=...` overrides, and `{cmd:...}` placeholders expanded.

---

### ✅ [DONE] F31: Active backlog task references removed src/rules/agents_bundle.md and src/bundles/

> - **Note:** 2026-11-22, Replaced stale src/rules/agents_bundle.md and src/bundles/ references with agents/agents_bundle.md in F27

Observed: the Target files bullet of the open task that depends on F6, F7, and F10 still lists `src/rules/agents_bundle.md` and `src/bundles/`, which no longer exist after the embedded rule moved to `agents/agents_bundle.md`. Impact: `todo_md files` preloads missing paths for that task and the reference misleads the next worker.

---

### ✅ [DONE] F30: Implement context-bundle-protocol v1 pass-through, range-aware include deduplication, root .agents_bundle chain provenance, and embedded rule

> - **Note:** 2026-11-22

- Implement the Assembler side of `context-bundle-protocol` v1 per `todo_flow` `docs/adr/0002-context-bundle-protocol-and-self-contained-producers.md`:
  - In `src/bundle.py` and `src/rules_engine.py`, emit `Bundle-Protocol: 1` in non-plain bundle headers; when piped `stdin` declares `Bundle-Boundary: <up_nonce>`, parse upstream preamble headers into `inferred_vars` (`CLI key=val > AGENTS_BUNDLE_VARS > piped preamble`), chain upstream `Bundle-Command` as `<upstream_cmd> | <agents_bundle_cmd>`, merge upstream `Bundle-Expose` / `Bundle-Hide`, and unpack upstream `<!-- bundle:<up_nonce>:part {...} -->` fragments by `kind`:
    - `kind == "rule"`: merge into `===== Rules =====` and deduplicate by rule `id` (`uid`).
    - `kind in ("include", "file")`: merge into file includes before `===== Prompt =====` and deduplicate across upstream includes, `.agents_bundle` `include` directives, and CLI file arguments with line-range coverage (a whole-file include absorbs any `start-end` slice of the same `resolved_path`, and overlapping or contained slices of the same file are merged into a single slice).
    - `kind in ("task", "context", "prompt")`: emit inside `===== Prompt =====` re-wrapped with the output `boundary` and preserving each fragment's individual metadata (`kind`, `id`, `name`, `chain`).
  - When assembling from `.agents_bundle` (`spec_file is not None`), pass `chain=[SPEC_FILE_NAME]` (`[".agents_bundle"]`) into `parse_spec()` so all fragments originating from `.agents_bundle` (and nested `.bundle` files) carry `chain: [".agents_bundle", ...]`, while keeping upstream piped fragments (`chain: ["todo_md"]`), embedded `agents_bundle` rule (`chain: ["agents_bundle"]`), and CLI file/`-p` arguments (`chain: []`) outside `.agents_bundle`'s `chain`.
  - Move and trim `src/rules/agents_bundle.md` to `agents/agents_bundle.md` (~10 lines covering `agents_bundle --tree` and session assembly/handoff, pointing to `agents_bundle -h` / `--list` when editing `.agents_bundle`), embed it into `src/header.py` (`EMBEDDED_RULE_AGENTS_BUNDLE`) via `build.py` (with source-tree fallback to `agents/agents_bundle.md`), auto-inject it into `===== Rules =====` with `chain: ["agents_bundle"]` (deduplicating legacy `vitalio/agents_bundle:agents_bundle`), and delete `src/bundles/agents_bundle.bundle`.
  - Move `Bundle Output Protocol` and `.bundle` directive reference documentation to `README.md` and `AGENTS.md`, and update `default_spec_template()` (`--init`) to remove `bundle vitalio/agents_bundle` and `bundle vitalio/todo_md` and use `include AGENTS.md`.

---

### ✅ [DONE] F29: Support glob path patterns and path:start-end line-range slices in include directive and CLI file arguments

> - **Note:** 2026-11-21

- In `assemble_bundle()` (`src/bundle.py:395-445`), expand relative glob patterns (`*`, `?`, `[`, including recursive `**` via `sorted(wdir.glob(clean))`, skipping `.git` and `__pycache__`) and parse optional `:start-end` (or `:line`) 1-based inclusive line-range suffixes on `included_files` items (from `include` directives and CLI `extra_files`) when the full string is not an existing file path on disk.
- Resolve each underlying file path against `wdir`, slice lines `start..end` (`lines[max(0, start - 1) : end]`) when a range is present, deduplicate by `(p, start, end)` so multiple slices of the same large file can be included, and emit line-range fragments with header `===== $ sed -n '<start>,<end>p' <disp> =====` and fragment metadata `{"kind": "include", "name": "<disp>:<start>-<end>", "chain": ...}`.
- Update `src/header.py`, `src/rules/agents_bundle.md`, `README.md`, and unit tests in `tests/test_bundle.py`, rebuild `./agents_bundle` via `build.py`, and bump `VERSION` for a MINOR release.

---

### ✅ [DONE] F6: Add bundle CLI subcommand to render and inspect .bundle files

> - **Depends on:** `F13`
> - **Note:** 2026-11-21

- Add 'agents_bundle bundle <pkg>[:<name>] [k=v]' CLI subcommand (symmetric with 'ruleset' and 'rule') to render a bundle from the command line.
- Keep src/header.py (--help), src/rules/agents_bundle.md, README.md, and tests in sync.

---

### ✅ [DONE] F13: Make src/ modules standalone importable and extract core helpers from src/tree.py

> - **Depends on:** `B1`
> - **Note:** 2026-11-21

- Move `prog_name()`, `cache_dir_path()`, and `usage_text()` out of `src/tree.py` into `src/header.py` (or a dedicated `src/core.py` in `MODULE_ORDER`) so `src/tree.py` handles only repository tree generation.
- Make each module under `src/` valid, standalone-importable Python for IDE/linter analysis while updating `build.py` to strip internal cross-module imports when assembling the single-file `agents_bundle` executable.
- Keep `AGENTS.md`, `build.py`, and unit tests in `tests/test_*.py` in sync.

---

### ✅ [DONE] B1: Fail fast when piped stdin is an empty FIFO instead of falling back to unpiped bundle assembly

> - **Note:** 2026-11-21

- In `cmd_bundle()` (`src/bundle.py`), detect when `sys.stdin` is an actual pipe/FIFO (`stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode)`) and `piped_raw.strip()` is empty (for example when an upstream command in `todo_md <ID> | agents_bundle role=work | run_block` fails and exits without writing to `stdout`).
- When an actual pipe/FIFO delivers empty input, write a clear error message to `sys.stderr` (e.g. `agents_bundle: empty piped input on stdin (upstream command failed?)`) and return non-zero (`2`) immediately before evaluating `.agents_bundle` or `.bundle` `$ <cmd>` directives (while still allowing non-FIFO non-TTY stdin such as `/dev/null` in background/test runners).
- Cover empty-pipe failure vs `/dev/null` non-TTY behavior with unit tests in `tests/test_bundle.py`, rebuild `./agents_bundle` via `build.py`, and bump `VERSION` for a PATCH release.

---

### ✅ [DONE] F28: Speed up test suite (in-process runner, lazy urllib) and split monolithic test_agents_bundle.py into modular tests/test_*.py

> - **Note:** 2026-11-20, In-process test runner, lazy urllib.request import, and modular tests/test_*.py split

- Move `import urllib.request` out of top-level `src/header.py` into `fetch_remote_script()` in `src/cli.py` (and `src/rules_engine.py` URL fetching where needed) so local CLI startups do not pay the `urllib.request` import cost (~40 ms).
- Create `tests/helpers.py` containing `_seed_offline_rules_pkg()` and a shared base class `AgentsBundleTestCase(unittest.TestCase)` that loads `./agents_bundle` once in `setUpClass()` and provides `_assert_ok()`, `_run_in_process()`, `_run_subprocess()`, `_run()`, `_git()`, `_load_bundle_module()`, and `_extract_fragments()` helpers (isolating `cwd`, `env`, `sys.argv`, and `sys.stdin` with `contextlib.redirect_stdout` / `redirect_stderr` and full `stdout`/`stderr` diagnostic `msg=` on `returncode` assertions).
- Convert routine `subprocess.run([str(SCRIPT), ...])` calls to `self._run([str(SCRIPT), ...])` (keeping real subprocess smoke checks for `-h`/`--version`, `install.sh`, and `build.py --check`, and using `sys.executable` instead of `"python3"` literals).
- Split the 22 test methods in `tests/test_agents_bundle.py` programmatically via `ast.parse()` (`node.lineno`..`node.end_lineno`) without re-emitting test bodies in chat into modular test files mirroring `src/`:
  - `tests/test_cli.py` (`build.py --check`, `--help`, `--version`, missing spec hint, `install.sh`)
  - `tests/test_tree.py` (`--tree` exclusions, truncation, and `AGENTS.md` pinning)
  - `tests/test_rules_engine.py` (`ruleset`, `rule`, `--list`, circular reference detection, `--update-cache`, `--refresh`, and no implicit home package fallback)
  - `tests/test_bundle.py` (`.agents_bundle` directives, `var`, `include`, `[if]`, `$ <cmd>`, piped `stdin` / `Workdir:`, `Bundle-Boundary` nonce, `Bundle-Expose`, JSON fragment markers, provenance/telemetry, and `--plain`)
- Remove monolithic `tests/test_agents_bundle.py`, document the modular `tests/` layout in `AGENTS.md`, rebuild `./agents_bundle` via `build.py`, verify `python3 build.py --check`, ensure `python3 -m unittest discover -s tests` runs all 22 tests in `<1.5s`, and bump `VERSION` for a PATCH release.

---

### ✅ [DONE] F26: Remove bundle vitalio/run_block from --init template, .agents_bundle, and docs

> - **Note:** 2026-11-19

- Remove `bundle vitalio/run_block` from `default_spec_template()` in `src/bundle.py` (`agents_bundle --init`), from `.agents_bundle`, and from usage examples in `README.md`.
- Update `tests/test_agents_bundle.py`, rebuild `./agents_bundle` via `build.py`, and bump `VERSION` for a PATCH release.

---

### ✅ [DONE] F16: Update role=execute and role=audit examples to role=work and role=review

> - **Note:** Ready after agents-rules:F9 and agents-rules:F16

- Replace `role=execute` and `role=audit` usage examples in `README.md` (and any bundled rule/help text if present) with `role=work` and `role=review` once the roles are renamed in `agents-rules` (coordinated in `todo_flow`).

---

### ✅ [DONE] F12: Detect and fail fast on circular ruleset and bundle references

> - **Note:** 2026-11-18, Track active ruleset and bundle resolution chains and fail fast with cycle path diagnostics

- Track active resolution chains across recursive `ruleset` expansion in `src/rules_engine.py` and recursive `bundle` expansion in `src/bundle.py`.
- Fail fast with a clear `SystemExit` diagnostic showing the cycle path instead of hitting `RecursionError`.
- Add unit tests covering self-referential and multi-step cycles in `tests/test_agents_bundle.py`.

---

### ✅ [DONE] F25: Emit neutral inclusion chain and root-level provenance in bundle fragment markers

> - **Note:** 2026-11-18, Replaced group/via with neutral chain list across rules_engine, bundle, docs, help, and tests

- Conform to the producer-agnostic Bundle Input Protocol (`<!-- bundle:<nonce>:part <json> -->`): replace `group` and `via` completely with a neutral `chain` list (`[]` for direct root directives and CLI inputs, or ordered inclusion path of bundle/ruleset specifiers from root, e.g. `["vitalio/outer", "vitalio/inner"]`) alongside `kind`, `id`/`name`, `rc`, and `ms` in `src/bundle.py` and `src/rules_engine.py` (including `records`).
- Stop setting `group=".agents_bundle"` or `via=".agents_bundle"` anywhere, so root directives (`rule`, `$`, `include`, `prompt`), CLI `extra_files`, and CLI `-p` prompts emit `chain: []` without leaking `.agents_bundle`; for a merged `===== Prompt =====` section, emit the shared `chain` when all prompt items share one, else `[]`.
- Preserve full multi-hop `chain` when expanding nested `bundle` and `ruleset` directives in `parse_spec()` (`src/bundle.py`) and `collect_directive_items()` (`src/rules_engine.py`) (root `rule` -> `[]`; root `ruleset R` -> `["R"]`; nested `bundle A` -> `ruleset R` -> `["A", "R"]`).
- Update `AGENTS.md`, `src/header.py` (`--help`), `README.md` (if needed), and unit tests in `tests/test_agents_bundle.py`, and rebuild `agents_bundle` via `build.py`.

---

### ✅ [DONE] F24: Include Title in default Bundle-Expose headers

> - **Depends on:** `F23`
> - **Note:** 2026-11-18, Include Title in default Bundle-Expose headers

- Add `Title` to the default `Bundle-Expose` header list (`Role, Task, Title`) in `build_bundle` (`src/bundle.py`) so `Title:` preamble headers piped from `todo_md` (or supplied via `title=...`) are exposed to downstream consumers such as `run_block`.
- Sync `src/header.py` (`--help`), `src/rules/agents_bundle.md`, `README.md`, and `tests/test_agents_bundle.py`, and rebuild `agents_bundle` via `python3 build.py`.

---

### ✅ [DONE] F23: Add --plain flag (AGENTS_BUNDLE_PLAIN) and document Bundle Output Protocol

> - **Depends on:** `F22`
> - **Note:** 2026-11-18, Add --plain flag (AGENTS_BUNDLE_PLAIN) and document Bundle Output Protocol

- Support `--plain` in `src/cli.py` / `src/bundle.py` and `AGENTS_BUNDLE_PLAIN=1` in the environment to omit transport `Bundle-*` headers (`Bundle-Boundary`, `Bundle-Expose`) and JSON fragment markers when plain Markdown/text output is requested.
- Update `--help` in `src/header.py`, `src/rules/agents_bundle.md`, `README.md`, and `AGENTS.md` to document the Bundle Output Protocol (`Bundle-Boundary`, `Bundle-Expose`, `expose`, fragment markers, and `--plain`).
- Add unit tests in `tests/test_agents_bundle.py` covering `--plain` and `AGENTS_BUNDLE_PLAIN=1`.

---

### ✅ [DONE] F22: Wrap emitted rules, commands, includes, and prompts in JSON fragment markers

> - **Depends on:** `F21`
> - **Note:** 2026-11-18, Wrap emitted rules, commands, includes, and prompts in single-line JSON fragment markers

- Wrap each emitted rule, command section, included file section, and prompt block in `<!-- bundle:<nonce>:part {...} -->` and `<!-- bundle:<nonce>:end -->` single-line JSON markers in `src/bundle.py` and `src/rules_engine.py` using neutral fields (`kind`, `id`/`name`, `group`, `via`, `rc`, `ms`).
- Ensure markers serialize cleanly without breaking rule deduplication or multi-line outputs.
- Add unit tests in `tests/test_agents_bundle.py` covering all four fragment kinds (`rule`, `cmd`, `include`, `prompt`) and marker field schemas.

---

### ✅ [DONE] F21: Track bundle source (via/group) and command telemetry (rc, ms)

> - **Depends on:** `F19`
> - **Note:** 2026-11-18, Propagated bundle source metadata (group/via) and command telemetry (rc/ms) across parse_spec, collect_directive_items, _run_spec_command, and build_bundle

- Propagate top-level source metadata (`group` / `via`, identifying the originating `bundle` or root `.agents_bundle`) through `parse_spec` in `src/bundle.py` and `collect_directive_items` in `src/rules_engine.py`.
- Record command exit code (`rc`) and elapsed execution duration in integer milliseconds (`ms`) when running `$ <cmd>` entries in `_run_spec_command` and `build_bundle` (`src/bundle.py`).
- Add unit tests in `tests/test_agents_bundle.py` verifying source provenance across nested bundles/rulesets and accurate `rc`/`ms` capture.

---

### ✅ [DONE] F19: Emit Bundle-Boundary nonce and Bundle-Expose header control

> - **Note:** 2026-11-17

- Add `json` and `secrets` standard library imports to `src/header.py`.
- Generate a per-run hex nonce in `build_bundle` (`src/bundle.py`) and emit `Bundle-Boundary: <nonce>` and `Bundle-Expose: Role, Task` by default.
- Support an `expose <key...>` directive in `.agents_bundle` / `.bundle` and `AGENTS_BUNDLE_EXPOSE` in the environment (normalizing keys to Title-Case header names) so projects can expose additional session headers while keeping unexposed template variables out of exposed session headers.
- Add unit tests in `tests/test_agents_bundle.py` covering default header exposure, `expose` directives, `AGENTS_BUNDLE_EXPOSE`, and per-run nonce uniqueness.

---

### ❌ [CANCELED] F14: Document bundle header and body output contract in README.md and AGENTS.md

> - **Note:** Superseded by F23 (Bundle Output Protocol documentation)

- Document the standard output contract of `agents_bundle` (`Key: Value` metadata headers followed by a blank line and `===== ... =====` body sections) in `README.md` so downstream consumers like `run_block` can separate session metadata from the LLM prompt body.
- Record the header-block output invariant in `AGENTS.md` under `src/bundle.py` module boundaries.

---

### ✅ [DONE] F20: Map preamble headers (Task, Role, Workdir) from stdin without todo_md Markdown regex

> - **Note:** 2026-11-17, Map stdin preamble headers to lowercase vars, remove Markdown regex, expose piped=1 builtin

- Update `_parse_stdin_pipe` in `src/bundle.py` to parse `Key: Value` preamble headers: use `Workdir:` as the working directory (unless overridden by `-C`) and map other non-transport preamble headers (`Task:`, `Role:`, etc.) to lowercase template variables (`task`, `role`, ...) when not overridden by CLI `k=v` or env vars, keeping single-token `<ID>` fallback and removing the hardcoded `todo_md` Markdown status/emoji regex.
- Expose a builtin variable (such as `piped=1`) when stdin prompt text is present so bundles like `todo_md.bundle` can avoid duplicating task bodies already piped via stdin.
- Sync `README.md`, `src/header.py`, `src/rules/agents_bundle.md`, and `tests/test_agents_bundle.py`, and rebuild `agents_bundle` via `build.py`.

---

### ✅ [DONE] F18: Use piped Workdir header as the bundle working directory

> - **Note:** 2026-11-17

- In `src/bundle.py` (`_parse_stdin_pipe`, `cmd_bundle`), when piped stdin
  starts with a `Key: Value` preamble containing `Workdir:`, use that directory
  as `work_dir` for `.agents_bundle` lookup, `AGENTS.md`, `--tree`, and `$`
  commands, and strip the preamble from the prompt body.
- An explicit `-C`/`--dir` option takes priority; a missing or non-existent
  directory fails with a clear error and a non-zero status.
- Emit `Workdir: <path>` in the bundle header so downstream consumers such as
  `run_block` can read it.
- Keep `src/header.py` (`--help`), `README.md`, `AGENTS.md`, and
  `tests/test_*.py` in sync.

---

### ✅ [DONE] F17: Connect python-stdlib and python-annotations rules in .agents_bundle

> - **Note:** 2026-11-16

- In `.agents_bundle`, remove `py_min=3.9` from `stack/python-cli` and add
  `rule vitalio/agents-rules:stack/python-stdlib` and
  `rule vitalio/agents-rules:stack/python-annotations py_min=3.9`, after the
  python-cli split is released in agents-rules and the package cache is
  refreshed.
- Keep `from __future__ import annotations` only in `build.py` and
  `src/header.py`; do not add it to modules under `src/`.
- Run `python3 -m unittest discover -s tests`; if the progress line shows
  stderr noise, capture it with `contextlib.redirect_stderr` in `tests/`.

---

### ✅ [DONE] F11: Unify --update-cache, deduplicate --refresh per run, and remove implicit ~/vitalio_* fallback

> - **Note:** 2026-11-16

- Update `cmd_update_cache()` in `src/rules_engine.py` to refresh both Git repositories in `<cache_dir>/packages` (via `git fetch --depth 1` and `git reset --hard FETCH_HEAD` so branches, retagged refs, and force-pushes update cleanly) and cached files in `<cache_dir>/urls`, reporting clear per-item status.
- Memoize package and URL refreshes within a single invocation in `src/rules_engine.py` and `src/bundle.py` so `--refresh` fetches each remote dependency at most once per run.
- Remove the implicit `~/vitalio_*` home-directory lookup in `_ensure_remote_package` (`src/rules_engine.py`), relying strictly on explicit `AGENTS_BUNDLE_LOCAL_PKG_DIR` or the cache directory.
- Keep `src/header.py` (`--help`), `src/rules/agents_bundle.md`, `README.md`, and unit tests in `tests/test_agents_bundle.py` in sync.

---

### ✅ [DONE] F5: Emit a single Rules section before commands and group bundles at top

> - **Note:** 2026-11-15, Emit a single Rules section before commands and group bundles at top

- Collect all rule lines from `bundle`, `ruleset`, and `rule` directives into a single `===== Rules =====` section in `src/bundle.py` before executing and rendering any `$ <cmd>` sections so bundles containing commands never split `===== Rules =====` into multiple sections.
- Update `default_spec_template()` in `src/bundle.py` (`agents_bundle --init`) and repository `.agents_bundle` to group all `bundle` directives together at the top before `ruleset`, `rule`, and `$ <cmd>` directives.
- Add unit tests in `tests/test_agents_bundle.py` verifying a single `Rules` section when bundles contain commands.

---

### ✅ [DONE] F8: Support dynamic task resolution, task file auto-inclusion, and todo_md stdin pipeline in bundles

> - **Depends on:** `todo_md:F8`
> - **Note:** 2026-11-15, Support dynamic var/include directives and piped task stdin inference in bundles

- Support dynamic variable resolution in `.bundle` / `.agents_bundle` (e.g. resolving `task` from the top `WIP`/`NEXT` task in `TODO.md` when `role=execute` or `role=work` is invoked without `task=<ID>`, or when task output is piped via `todo_md [<ID>] | agents_bundle | run_block`) so `Task: <ID>` is always emitted in the bundle header (`0.txt`).
- Support automatic inclusion of existing repository files referenced by the active `task=<ID>` (via `todo_md --files <ID>` or a bundle directive) alongside explicit `[file ...]` CLI arguments so execution sessions start with target files preloaded in `0.txt`.
- Update `src/rules/agents_bundle.md` (and `agents/rules/agents_bundle.md` per F7), `src/header.py`, `README.md`, and unit tests to document and test `todo_md | agents_bundle | run_block` and target-file preloading.

---

### ✅ [DONE] F9: Add Quick Installation instructions and update commands to README.md

> - **Note:** 2026-11-15, Added Quick Installation instructions and update commands to README.md, cleaned up install.ps1 header, and bumped version

- Add a Quick Installation section to README.md with one-liner install commands for Linux/macOS (install.sh) and Windows PowerShell 7+ (install.ps1), plus custom --name/--dir options and --update/--check-update CLI usage.
- Remove the obsolete --agents-md reference from the comment header in install.ps1.
- Verify python3 build.py --check and unit tests, and bump PATCH version in VERSION.

---

### ✅ [DONE] F1: Rename preset to ruleset and include to bundle (rule -> ruleset -> bundle hierarchy)

> - **Note:** 2026-11-14, Renamed preset to ruleset and include to bundle across agents-rules and agents_bundle

Establish a clean three-level entity hierarchy (`rule` -> `ruleset` -> `bundle`) with no backward-compatibility aliases:

- `rule` — atomic rule (`rules/<name>.md` in a rules package, local file, or URL).
- `ruleset` (replaces `preset`) — flat collection of rules and `[if ...]` conditions (`rulesets/<name>.ruleset`).
- `bundle` (replaces `include`) — reusable `.agents_bundle` fragment (`bundles/<name>.bundle`).

Target outcome across repositories:
1. **`~/agents-rules` (`vitalio/agents-rules`):**
   - Rename `presets/*.preset` to `rulesets/*.ruleset` and `includes/*.bundle` to `bundles/*.bundle`, updating internal directives and `README.md`. Commit and push.
2. **`~/agents_bundle`:**
   - Replace `preset` with `ruleset` and `include` with `bundle` across `.agents_bundle` directives, CLI subcommands, `--list`, `--init`, `--help`, documentation, `.agents_bundle`, and tests.
   - Rebuild, test, reinstall locally, refresh cached packages, and release a new version (commit, tag, and push).
3. **Dependent `.agents_bundle` files:**
   - Update `preset` -> `ruleset` and `include` -> `bundle` in `~/chrome/canary/.agents_bundle` (gitignored, do not commit) and in `~/todo_md/.agents_bundle`, `~/run_block/.agents_bundle`, and `~/co_turn/.agents_bundle` (commit and push each repository).

---

### ✅ [DONE] F2: Support AGENTS_BUNDLE_VARS environment variable for personal default key=val overrides

> - **Note:** 2026-11-14

- Parse key=val pairs from AGENTS_BUNDLE_VARS in the environment as user-level defaults (overridable by CLI key=val arguments) so personal settings such as chat_lang=<lang> do not need to be committed into repository .agents_bundle files.

---

### ✅ [DONE] F3: Add --agents, active bundle header variables, and 4-role workflow (design, plan, execute, audit)

> - **Note:** 2026-11-14, c05091c

- Add --agents flag and bundle vitalio/agents-rules:agents_bundle (--agents + conditional --list in role=design).
- Emit actual invocation in Bundle-Command: and Title-Case variable headers (Role:, Task:, etc.) in bundle header.
- Define 4 orthogonal roles in vitalio/agents-rules (design, plan, execute, audit) and bind their artifacts in todo_md.bundle.

---

### ✅ [DONE] F4: Support bundle <owner>/<repo> shorthand, add src/rules & src/bundles, and remove --agents CLI flag

> - **Note:** 2026-11-14
