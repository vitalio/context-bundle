# 🎯 [NEXT] F50: Display live TTY progress indicator while executing cmd directives during bundle assembly

- Bump: `PATCH`
- When assembling a bundle that executes `cmd` directives (`_run_cmd()` in `src/bundle.py`), display a concise dimmed progress line on the controlling terminal (`/dev/tty` when available and interactive, or `stderr` when `sys.stderr.isatty()`) before running each command and clear or complete it when finished:
  - Avoid silent multi-second hangs in pipelines such as `todo -B | context ticket=725801 | run` where `stdout` is piped into `run` and a `cmd` directive performs network/API requests.
  - Ensure progress messages never pollute `stdout` bundle output or break non-TTY test captures (`NO_COLOR` / non-interactive pipes without `/dev/tty`).
- Add unit tests in `tests/test_bundle.py` verifying that `cmd` execution output remains clean and TTY progress helper handles missing `/dev/tty` gracefully.

# 🎯 [NEXT] B4: Align --rule CLI flag/target parsing and --plain behavior with context -h

- Problem:
  1. `--plain` is rejected when combined with `--rule`:
     - `context --plain --rule <pkg>:<name>` fails with `context: unknown option: --rule`.
     - `context --rule <pkg>:<name> --plain` fails with `context: excludes are not supported: '--plain'`.
     - Currently only `CONTEXT_BUNDLE_PLAIN=1 context --rule <pkg>:<name>` omits transport headers in `--rule` mode, even though `context -h` documents `--plain` as a general option alongside `CONTEXT_BUNDLE_PLAIN=1`.
  2. `context -h` documents `--rule <pkg>[:<name...>] [k=v]`, suggesting multiple rule names in one invocation, whereas `--rule` resolves each positional argument as an independent target:
     - Passing a second space-separated rule name (`context --rule vitalio/agents-rules:core/architecture core/testing`) treats `core/testing` as a standalone `<owner>/<repo>` package and attempts to clone `https://github.com/core/testing`.
     - Passing comma-separated names (`vitalio/agents-rules:core/architecture,core/testing`) looks up a single rule literally named `core/architecture,core/testing`.
- Affected files & symbols:
  - `src/cli.py` (`main`)
  - `src/rules_engine.py` (`_parse_rule_directive_tokens`, `_parse_target_spec`, `collect_directive_items`)
  - `src/bundle.py`, `src/compile.py` (callers of `_parse_rule_directive_tokens`)
  - `README.md`, `tests/test_cli.py`, `tests/test_rules_engine.py`
- Acceptance criteria:
  - `main()` in `src/cli.py` recognizes `--rule` regardless of flag order and accepts `--plain`, `-v`/`--verbose`, `--refresh`, and `-C`/`--dir DIR` before or after `--rule` (passing `work_dir` to `collect_directive_items()`), while rejecting bundle-only flags (`-b`/`--bundle`, `-f`/`--file`, `-p`/`--prompt`), unknown `--*` options, and `-<name>` excludes cleanly.
  - `_parse_rule_directive_tokens()` expands comma-separated items after `<pkg>:` (`<pkg>:<name1>,<name2>,...` for non-URL targets, failing fast on empty items) and inherits the active `<pkg>` prefix across subsequent bare rule tokens that omit `:`, are not URLs or local paths (`./`, `../`, `/`, `~/`), and are not `<owner>/<repo>` package shorthands, while preserving explicit multi-package targets (`pkg1:a pkg2:b`, `pkg1:a owner/repo2`) across both CLI `--rule` and `.bundle` `rule` directives.
  - Unit tests in `tests/test_cli.py` and `tests/test_rules_engine.py` verify `--plain` / `-v` / `--refresh` / `-C` flag ordering with `--rule`, comma-separated and space-separated multi-rule resolution, multi-package targets, and `.bundle` `rule` parity; `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.
- Dependencies: None

# 🎯 [NEXT] F49: Add root-only header directive (Bundle-Pre-Run, Bundle-Post-Run, workdir/mount sugar), Bundle-* export prohibition, and trust gating

- Bump: `MINOR`
- Add the root-only `header <Key>[:] <Value>` directive, 3-tier protocol header taxonomy (`Transport`, `Root System Bundle-*`, `Context`), `Bundle-*` export prohibition, and remove legacy `Workdir:` / dotless `os`/`vcs`/`piped` shims across `src/bundle.py`, `src/rules_engine.py`, `src/upstream.py`, `src/header.py`, `docs/protocol.md`, `README.md`, and `AGENTS.md`:
  - **Syntax & case-insensitive `Title-Kebab-Case` normalization**:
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
  - **Remove legacy `Workdir:` and dotless `os`/`vcs`/`piped` aliases**:
    - In `src/rules_engine.py` (`default_vars()`, `_is_invariant_condition_var()`) and `src/bundle.py`, expose only leading-dot engine builtins (`.os`, `.vcs`, `.piped`, `.workdir`, `.dir`) and remove dotless `os`, `vcs`, and `piped` fallback keys (updating tests in `tests/` to `.os`, `.vcs`, `.piped`).
    - In `src/upstream.py` (`parse_stdin_pipe()`), set `result.workdir` strictly from `Bundle-Workdir:` (removing the legacy `kl == "workdir"` fallback so any non-`Bundle-*` `Workdir:` header from a producer is simply namespaced under `<producer>.workdir`).
    - In `src/bundle.py`, emit `Bundle-Workdir: <wdir>` in standard protocol output (`not plain`) and emit `Workdir: <wdir>` only when `--plain` / `CONTEXT_BUNDLE_PLAIN=1` is active.
  - **Scope `docs/protocol.md` strictly to the wire protocol & add clickable Markdown links**:
    - Keep `docs/protocol.md` 100% focused on the `context-bundle-protocol` v1 wire format without `.bundle` directive syntax or legacy references:
      1. Stream Layout (preamble header block, body sections `===== Rules =====`, `===== $ <command> =====`, `===== Prompt =====`, and `--plain` mode).
      2. Three-Tier Header Taxonomy & `Bundle-*` System Headers (Transport headers: `Bundle-Protocol`, `Bundle-Name`, `Bundle-Command`, `Bundle-Boundary`; Root System headers: `Bundle-Workdir`, `Bundle-Mount`, `Bundle-Pre-Run`, `Bundle-Post-Run`; Context headers: non-`Bundle-*` `Key: Value`).
      3. Producer Header Namespacing on Piped `stdin` (`Bundle-Name: <owner>/<repo>` -> `<owner>.<repo>.<key>` and unambiguous `<repo>.<key>`, duplicate producer rejection, and ignoring incoming `Bundle-Mount` / `Bundle-Pre-Run` / `Bundle-Post-Run` on `stdin`).
      4. Typed Fragment Markers & Stream Merging (`<!-- bundle:<nonce>:part <json> -->` .. `<!-- bundle:<nonce>:end -->`, 4 canonical kinds `rule`, `file`, `cmd`, `prompt`, rule deduplication/stratification, and file span merging).
    - Move/keep `.var` engine builtins (`.os`, `.vcs`, `.piped`, `.workdir`, `.dir`), `let` rebinding, and root `.context.bundle` directives (`header`, `workdir`, `mount`) exclusively in `README.md` (`.context.bundle Format & Directive Reference`) and `AGENTS.md`.
    - Turn the plain backtick references to `[docs/protocol.md](docs/protocol.md)` and `[docs/adr/0001-compiled-agents-md.md](docs/adr/0001-compiled-agents-md.md)` in `README.md` into clickable Markdown links.
- Add unit tests in `tests/test_bundle.py` and `tests/test_cli.py` covering `header Key: Value` and `header key value` normalization (`Bundle-Pre-Run`, `Bundle-Post-Run`), `Bundle-Workdir`/`Bundle-Mount` handler dispatch, duplicate `header` warnings, child/external bundle and transport-header ignore warnings, `export bundle_*` rejection, `--trust` enforcement, `--compile` round-trips, `Bundle-Workdir` vs `--plain` `Workdir` emission, and dot-only `.os`/`.vcs`/`.piped` builtins.

# ⚪ [NEW] B5: Support -C/--dir flag together with --list/-l

- Problem: running 'context -C <dir> --list' fails with 'context: unknown option: --list', and 'context --list -C <dir>' fails with 'context: usage: context --list [package]'.
- Context: '--list' subcommand parser currently rejects '-C'/'--dir' before or after '--list'.
- Impact: callers inspecting local agents/ and .context.bundle from another working directory cannot pass '-C <dir>' to '--list'.
