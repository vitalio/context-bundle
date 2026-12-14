# 🔎 [REVIEW] F50: Display live TTY progress indicator while executing cmd directives during bundle assembly — *Added live TTY progress indicator for cmd directive execution in _run_cmd() with /dev/tty and interactive stderr support, NO_COLOR handling, and unit tests.*

- Depends on: F49
- Bump: `PATCH`
- When assembling a bundle that executes `cmd` directives (`_run_cmd()` in `src/bundle.py`), display a concise dimmed progress line on the controlling terminal (`/dev/tty` when available and interactive, or `stderr` when `sys.stderr.isatty()`) before running each command and clear or complete it when finished:
  - Avoid silent multi-second hangs in pipelines such as `todo -B | context ticket=725801 | run` where `stdout` is piped into `run` and a `cmd` directive performs network/API requests.
  - Ensure progress messages never pollute `stdout` bundle output or break non-TTY test captures (`NO_COLOR` / non-interactive pipes without `/dev/tty`).
- Add unit tests in `tests/test_bundle.py` verifying that `cmd` execution output remains clean and TTY progress helper handles missing `/dev/tty` gracefully.

# 🎯 [NEXT] B4: Align --rule and --list CLI flag/target parsing (-C/--dir, --plain) with context -h

- Depends on: F50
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

# 🎯 [NEXT] F51: Remove transitional if-condition syntax shims (comma values, trailing =/!=, space-AND, dotless os/vcs/piped) and legacy stdin Workdir fallback

- Depends on: F49 -> F50 -> B4
- Bump: `MINOR`
- After all external repositories and ticket workspaces have been migrated to the canonical condition and protocol syntax, remove transitional backward-compatibility shims across `src/rules_engine.py`, `src/bundle.py`, `src/upstream.py`, `src/header.py`, `README.md`, and `tests/`:
  - **Strict `if` / `elif` condition grammar (`src/rules_engine.py`)**:
    - Require `|` as the sole value-list separator in `<key>=<v1>|<v2>` and `<key>!=<v1>|<v2>` (reject comma `,` in condition values with a clear syntax error pointing to `|`).
    - Reject trailing empty comparisons `<key>=` and `<key>!=` with an empty right-hand side (require unary `if !<key>` and `if <key>`).
    - Require explicit `and` or `or` between multiple condition predicates on the same `if` / `elif` line (reject adjacent space-separated predicates without `and` / `or`).
  - **Strict leading-dot `.var` engine builtins (`src/rules_engine.py`, `src/bundle.py`)**:
    - Expose only `.os`, `.vcs`, `.piped`, `.workdir`, and `.dir` in `default_vars()` and `_is_invariant_condition_var()`, removing dotless `os`, `vcs`, and `piped` fallback keys.
  - **Strict `Bundle-Workdir` protocol header (`src/upstream.py`, `src/bundle.py`, `src/header.py`)**:
    - In `parse_stdin_pipe()` (`src/upstream.py`), set `result.workdir` strictly from `Bundle-Workdir:` (removing the legacy `kl == "workdir"` fallback so any non-`Bundle-*` `Workdir:` header from a producer is namespaced under `<producer>.workdir`).
    - In `src/bundle.py`, emit `Bundle-Workdir: <wdir>` in standard protocol output (`not plain`) and emit `Workdir: <wdir>` only when `--plain` / `CONTEXT_BUNDLE_PLAIN=1` is active.
  - Update all unit tests in `tests/` and documentation in `README.md` / `src/header.py` to use canonical `.os`/`.vcs`/`.piped`, `|`, `and`/`or`, and unary `<key>`/`!<key>`.
