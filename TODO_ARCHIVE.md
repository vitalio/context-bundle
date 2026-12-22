### ✅ [DONE] B13: Format untrusted bundle errors as multiline summaries without duplicate fallback entries

> - **Note:** 2026-12-22, Verified db9638e: multiline untrusted diagnostics, origin-preserving truncation, stale-digest annotations, untruncated /dev/tty prompts, and no duplicate fallback entries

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

---

### ✅ [DONE] B12: Render symlinks in context --tree without traversing targets

> - **Note:** 2026-12-22, verified: git ls-files and os.walk symlink discovery without target traversal, broken-link detection, AGENTS.md pinning, -x exclusion, budgets, docs, and unit tests

`_collect_repo_files()` in `src/tree.py` filters `os.lstat()` entries with `stat.S_ISREG(st.st_mode)` in both the `git ls-files` path and the `os.walk()` fallback path, dropping file and broken symlinks (`stat.S_ISLNK`), while directory symlinks in `os.walk()` land in `dirnames`, are not traversed under `followlinks=False`, and produce no tree nodes.

#### Scope
- **Symlink discovery (`src/tree.py`, `_collect_repo_files()`):**
  - In the `git ls-files --cached --others --exclude-standard` branch, collect entries where `os.lstat()` reports `stat.S_ISREG(st.st_mode)` or `stat.S_ISLNK(st.st_mode)` (keeping `_is_under_excluded()` ahead of collection so `-x <dir_link>` renders `<dir_link>/ (excluded)` without a duplicate leaf line).
  - In the `os.walk()` fallback branch, check `dirnames` against `_TREE_SKIP_DIRS`, `excluded_set` (recording `found_excluded` and skipping on match), and `os.lstat()` before recursing: when a `dirnames` entry is a symlink (`stat.S_ISLNK`), do not append it to `kept_dirs` (never recurse into symlinked directories) and instead collect it as a leaf entry unless matched by `_matches_ignore(..., is_dir=True)`. In `filenames`, collect `stat.S_ISREG` and `stat.S_ISLNK` entries not matched by `_matches_ignore(..., is_dir=False)`.
- **Safe metadata & tree rendering (`src/tree.py`, `build_repo_tree()`):**
  - Inspect symlinks via `os.lstat()` and `os.readlink()` without opening target file contents (avoiding reads outside the repository or blocking on FIFOs/devices), and check `os.stat()` only to detect dangling targets (`OSError`).
  - Render symlinks as `<name> -> <target>` (without `(0L)` or byte tags), or `<name> -> <target> (broken)` when `os.stat()` fails.
  - Count symlinks as leaf entries for directory counts, `AGENTS.md` pinning (`dirs_with_agents`), Stage 1/3 collapsing, and Stage 2 truncation while contributing `0` lines and `0` bytes to directory and `# Total:` summaries.
- **Docs, tests & build (`tests/test_tree.py`, `README.md`, `build.py`, `context`):**
  - Add unit tests in `tests/test_tree.py` (`TestTree`) covering tracked/untracked file symlinks, directory symlinks (verifying non-traversal of external/cyclic targets), broken symlinks, `AGENTS.md` symlinks (pinning and ignore preservation), `-x` exclusion of a symlinked directory, and `git ls-files` vs `os.walk()` parity.
  - Document `<name> -> <target>` symlink rendering under `--tree` in `README.md` and rebuild `context` via `python3 build.py && python3 build.py --check`.

#### Acceptance Criteria
- File, directory, and broken symlinks render as `<name> -> <target>` (with ` (broken)` when dangling) in both Git and non-Git (`os.walk()`) modes without traversing into symlinked directories or reading symlink target contents.
- Symlinked `AGENTS.md` pins first in its directory, survives `.gitignore`/`.cvsignore` rules, and marks collapsed ancestor summaries with `, AGENTS.md`.
- `-x <dir_link>` renders `<dir_link>/ (excluded)` once without a duplicate `<dir_link> -> <target>` entry.
- Symlinks participate in `--max-lines` and `--max-tokens` budgets without adding target line/byte counts to `# Total:`.
- `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.

---

### ✅ [DONE] B11: Isolate sys.stdin in direct main() TTY progress test on FIFO CI runners

> - **Note:** 2026-12-22, verified in 11eda9d: sys.stdin isolation with _TtyStringIO in direct main() TTY progress test and in-process TTY vs empty FIFO stdin unit tests

- Bump: `PATCH`
- Fix `test_cmd_tty_progress_indicator_and_missing_dev_tty_fallback` in `tests/test_trust.py`:
  - Patch `sys.stdin` with `_TtyStringIO("")` around the direct in-process `mod.main([])` invocation (`tests/test_trust.py:933-939`), matching `_run_in_process()` in `tests/helpers.py:168`, so headless CI runners that attach an empty closed FIFO pipe (`S_ISFIFO`) to file descriptor `0` do not trigger the `not piped_raw.strip() and _stdin_is_fifo()` exit-code `2` guard in `cmd_bundle()` (`src/bundle.py:794-801`).
  - Add an explicit unit test covering `cmd_bundle()` / `mod.main([])` with `_TtyStringIO("")` on `sys.stdin` (exit `0`) versus an empty FIFO pipe on `sys.stdin` (exit `2` with `empty piped input on stdin` diagnostic on `stderr`).
- Acceptance criteria:
  - `bash -n install.sh`, `python3 build.py && python3 build.py --check`, and `python3 -m unittest discover -s tests` pass both in an interactive terminal and when file descriptor `0` of the test runner is an empty closed FIFO pipe.

---

### ✅ [DONE] B10: Read file:// URLs directly from disk without URL caching and prune stale cache directories

> - **Note:** 2026-12-21, verified in 3a7707b: direct file:// URL resolution without cache writes, legacy file:// and orphaned .origin pruning, empty cache subdirectory cleanup, README sync, and regression tests

- Bump: `PATCH`
- Fix local `file://` URL handling and cache directory hygiene in `src/packages.py`:
  - **Direct `file://` resolution without `<cache_dir>/urls/` writes (`_fetch_url_file()`)**:
    - Resolve `file://` URLs directly to their local `Path` via `urllib.parse.urlsplit()` and `urllib.request.url2pathname()` (accepting empty or `localhost` netloc, failing explicitly via `SystemExit` with `failed to fetch '<url>': ...` when the netloc is unsupported or the target file does not exist) and return that local `Path` without writing `<slug>` or `<slug>.origin` files under `<cache_dir>/urls/`.
    - Keep `file://` classified as `"__url__"` in `_parse_target_spec()` (`src/rules_engine.py`) and `_URL_PREFIXES` (`src/compile.py`) so relative nested URL resolution (`base_url`), external bundle trust boundaries, and `--compile` rejection continue to work unchanged while on-disk edits take effect immediately without `--refresh`.
  - **Legacy `file://` URL cache pruning and empty-directory cleanup (`cmd_update_cache()`, `_ensure_remote_package()`)**:
    - In `cmd_update_cache()`, when a cached entry in `<cache_dir>/urls/` has a `.origin` URL starting with `file://` (or an orphaned `.origin` file without its payload file), unlink the cached file and `.origin` file instead of calling `_download_url_text()`, print `url <url>: pruned local file:// cache entry`, and count the cleanup under `updated` so deleted local `file://` targets never fail `--update-cache`.
    - In `_ensure_remote_package()`, clean up any newly created empty `<cache_dir>/packages/...` target and empty ancestor directories under `<cache_dir>/packages` when `git clone` fails (preserving non-empty owner directories), and prune empty leftover subdirectories under `<cache_dir>/packages` and `<cache_dir>/urls` during `cmd_update_cache()`.
- Sync `README.md` (`Caching` section) to note that `<cache_dir>/urls` stores remote `http(s)://` URL files while `file://` URLs read directly from the local filesystem.
- Update `test_update_cache_refreshes_url_files` in `tests/test_packages.py` to use a local loopback `http.server.HTTPServer` instead of `Path.as_uri()`, and add regression tests covering direct `file://` reads without `<cache_dir>/urls/` writes, immediate on-disk update visibility, missing-file error reporting, legacy `file://` cache pruning on `--update-cache` after target deletion, and empty directory cleanup after failed `git clone` and `--update-cache`.

---

### ✅ [DONE] F55: Add system/user fragment scope markers, directive scope options, and system-first stream ordering

> - **Note:** 2026-12-19, Verified system/user fragment scope markers, directive scope options, Pass-1 templated option deferral, dead helper removal, and system-first stream ordering

- Bump: `MINOR`
- Add `"scope": "system" | "user"` to `context-bundle-protocol` v1 fragment markers (`<!-- bundle:<nonce>:part <json> -->`) and emit all `system`-scoped fragments ahead of `user`-scoped fragments across `src/header.py`, `src/bundle_spec.py`, `src/includes.py`, `src/upstream.py`, `src/bundle.py`, `docs/protocol.md`, `agents/bundle.md`, `README.md`, and `AGENTS.md`:
  - **Directive scope options (`src/bundle_spec.py`, `src/header.py`, `agents/bundle.md`)**:
    - Extend parenthesized directive options to `file[(system|user | scope=system|user)]`, `cmd[(system|user | scope=system|user, max_tokens=..., max_lines=..., nonempty=0|1)]`, and `prompt[(system|user | scope=system|user)]`, failing fast with exit status `2` on invalid `scope` values or malformed option lists and rejecting `system` scope on dynamic `file $(...)` command substitutions.
    - Default `scope` resolution:
      - `kind == "rule"`: always `"scope": "system"` (preserving Layer 1 invariant -> Layer 2 conditional rule stratification).
      - `kind == "file"`: root-spec whole-file `file AGENTS.md` (`AGENTS_MD_NAME` in `.workdir`, without line slices and not passed as a CLI `FILE` argument) defaults to `"scope": "system"` unless overridden via `file(user) AGENTS.md` / `file(scope=user) AGENTS.md`; all other `file` directives and all CLI `FILE` arguments default to `"scope": "user"`.
      - `kind == "cmd"` and `kind == "prompt"`: default to `"scope": "user"` unless `(system)` / `(scope=system)` is explicitly set in the `.bundle` directive; CLI `-p` / `--prompt` arguments always use `"scope": "user"`.
      - Piped upstream `Bundle-Protocol: 1` streams (`src/upstream.py`): preserve explicit `"scope"` (`"system"` or `"user"`) from incoming fragment JSON metadata when present, falling back to `"system"` for `kind == "rule"` and `"user"` for `file`, `cmd`, and `prompt`.
  - **Span merging & system-first stream assembly (`src/includes.py`, `src/bundle.py`)**:
    - Carry `scope` on `IncludeSpan`, `span_from_fragment()`, `merge_spans()` (preserving `"system"` when a `"system"` whole-file span absorbs overlapping slices), and `render_span()`.
    - Partition assembled body sections in `_assemble_bundle()` strictly into `system` fragments first (`===== Rules =====` followed by `scope == "system"` `file`, `cmd`, and `prompt` fragments in declaration order) and `user` fragments second (`scope == "user"` `cmd` and `file` fragments in declaration order followed by `scope == "user"` `===== Prompt =====` fragments), ensuring dynamic commands from included child bundles never split `===== Rules =====` from `AGENTS.md`.
  - **Protocol & documentation sync (`docs/protocol.md`, `agents/bundle.md`, `src/header.py`, `README.md`, `AGENTS.md`)**:
    - Document `"scope": "system" | "user"` and system-first stream ordering in `docs/protocol.md` (keeping `docs/protocol.md` strictly wire-scoped without `.bundle` directive syntax), and document `(system|user)` / `scope=system|user` options in `context -h` (`src/header.py`), `agents/bundle.md`, `README.md`, and `AGENTS.md`.
- Add unit tests in `tests/test_bundle_spec.py`, `tests/test_includes.py`, `tests/test_upstream.py`, `tests/test_bundle.py`, and `tests/test_cli.py` covering `(system)` / `(user)` / `scope=...` parsing and error diagnostics, default root `AGENTS.md` `"system"` scope vs `file(user) AGENTS.md`, child-bundle `cmd` ordering ahead of root `file AGENTS.md`, upstream `scope` preservation, and `python3 build.py && python3 build.py --check`.

- Review (`78b8c5a` — changes requested):
  - Delivered & verified:
    - `"scope": "system" | "user"` metadata across all four protocol v1 fragment kinds (`rule`, `file`, `cmd`, `prompt`) in `src/header.py`, `src/rules_engine.py`, `src/includes.py`, `src/upstream.py`, and `src/bundle.py`, with system-first stream partitioning (`===== Rules =====` followed by `system` `file`, `cmd`, and `prompt` fragments in declaration order ahead of `user` `cmd`, `file`, and `===== Prompt =====` fragments, including `--plain` mode and compiled `AGENTS.md`).
    - Parenthesized `(system|user)` and `(scope=system|user)` option parsing and fail-fast exit-`2` validation on `file`, `cmd`, and `prompt` directives in `src/bundle_spec.py` and `src/trust.py` (defaulting root static whole-file `file AGENTS.md` in `.workdir` to `"system"`, allowing `file(user) AGENTS.md` / `file(scope=user) AGENTS.md` overrides, keeping child/CLI `AGENTS.md` and slices as `"user"`, and rejecting `"system"` scope on dynamic `file` command substitutions).
    - Upstream `Bundle-Protocol: 1` scope preservation and kind fallbacks via `resolve_fragment_scope()` in `src/upstream.py`, `"system"` scope preservation across `IncludeSpan` merging in `src/includes.py`, synchronized `docs/protocol.md` (strictly wire-scoped), `agents/bundle.md`, `src/header.py` (`context -h`), `README.md`, `AGENTS.md`, and unit tests across `tests/test_bundle_spec.py`, `tests/test_includes.py`, `tests/test_upstream.py`, `tests/test_bundle.py`, `tests/test_trust.py`, and `tests/test_cli.py`.
  - To fix:
    1. `src/bundle_spec.py` (`_parse_spec_pass`, lines 858-863 and 1008-1014) and `tests/test_bundle_spec.py` / `tests/test_bundle.py`: during Pass 1 (`prepass_only=True`), `_parse_file_directive(raw_line, bvars, bundle_label, prog)` and `_parse_prompt_directive(raw_line, bvars, bundle_label, prog)` run unconditionally before trailing bundles have exported session variables, even though `file` and `prompt` emit nothing in Pass 1 (unlike `cmd(...)` at lines 892-896, which skips option parsing in Pass 1 when `raw_err is None` and `{{` placeholders are present). Placing `file({{sc}}) README.md`, `file(scope={{sc}}) README.md`, `prompt({{sc}}) hello`, or `prompt(scope={{sc}}) hello` ahead of an exporting bundle (`let sc=system` and `export sc`) crashes in Pass 1 with exit status `2` (`empty options` or `invalid scope value ''`), and dynamic `file({{sc}})` command substitution with a forward-exported `sc=system` fails in Pass 1 with `empty options` instead of Pass 2's dynamic `system`-scope rejection diagnostic. Defer templated `file(...)` and `prompt(...)` option evaluation in Pass 1 (while keeping fail-fast validation on malformed raw syntax and static non-templated options) so forward-exported variables resolve cleanly in Pass 2 on par with `cmd(...)`, and add regression tests covering forward-exported `{{sc}}` on `file(...)`, `prompt(...)`, and dynamic `file({{sc}})` command substitutions (`sc=user` succeeding and `sc=system` failing with exit status `2` and the dynamic `system`-scope rejection diagnostic).
    2. `src/upstream.py` (`_FRAGMENT_GROUPS` at lines 10-15 and `group_fragments` at lines 94-114), `tests/test_upstream.py` (lines 498-508), and rebuilt `context`: commit `78b8c5a` removed the sole production caller of `group_fragments()` from `_assemble_bundle()` in `src/bundle.py`, leaving `_FRAGMENT_GROUPS` and `group_fragments()` as unreferenced dead code in `src/upstream.py`. Remove `_FRAGMENT_GROUPS` and `group_fragments()` from `src/upstream.py`, update `tests/test_upstream.py` to test `resolve_fragment_scope()` and piped upstream stream assembly directly without calling `group_fragments()`, and rebuild `context` via `python3 build.py && python3 build.py --check`.

---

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

- ✅ [DONE] F35: Compile self-contained AGENTS.md (--compile) and load compiled context with -f/--file override — *2026-11-28* · depends: `F36 -> F34`, `F39`, `D1 -> F44 -> F45`
- ✅ [DONE] F45: Replace bare bundle/rule subcommands with --bundle/--rule and show '{prog} [k=v ...] [FILE ...]' in Commands: — *2026-11-28, Verified --bundle/--rule CLI cutover and {prog} default command prefix in v0.26.0* · depends: `F42`, `F44`
- ✅ [DONE] F44: Remove hardcoded DEFAULT_RULES_PKG (vitalio/agents-rules) and resolve root targets without hidden package fallback — *2026-11-28, Removed hardcoded DEFAULT_RULES_PKG, resolved root targets via explicit packages/paths or local agents/, disabled intra-package repo-shorthand fallback, passed GIT_TERMINAL_PROMPT=0 and DEVNULL stdin to git clone, updated --list/--init, and tracked local package bundles in trusted.json.* · depends: `D1`, `F43`
- ✅ [DONE] F43: Remove legacy agents_bundle, .agents_bundle, todo_md, and run_block migration shims — *2026-11-28, Removed legacy agents_bundle, .agents_bundle, todo_md, and run_block migration shims across src/, install.sh, README.md, AGENTS.md, and tests/.* · depends: `F42`
- ✅ [DONE] F42: Fold --check-update into --update [--check | --force], separate Usage: from Commands: in context -h, and compact left-column signatures — *2026-11-28, Folded --check-update and --self-update into --update [--check | --force], separated Usage: from Commands: in context -h, compacted left-column signatures, and added HELP_MAX_LEFT guard.*
- ✅ [DONE] D1: Design local .context/ overlays, package lock/vendoring, and ephemeral task-scout bundles — *2026-11-28, Rejected dedicated .context/, lock.json, vendor/, and tasks/ engine abstractions in favor of removing hardcoded DEFAULT_RULES_PKG (F44), compiling self-contained AGENTS.md with in-place <!-- context:compiled --> blocks and -f/--file selection (F35), and using standard conditional bundle directives for preload slices.* · depends: `F39 -> F40 -> F41`, `B3`
- ✅ [DONE] F41: Require trusted.json for all commands including context --tree and deduplicate trust-tree walks — *2026-11-27, Required trusted.json for all commands including context --tree, deduplicated trust-tree walks via cached snapshot, qualified external templates with bundle identity, and added target dir hint and positional [DIR] to --trust.* · depends: `F40`
- ✅ [DONE] B3: Fix context --tree hang on large/CVS repositories (.cvsignore pruning and O(D log D) tree collapse) — *2026-11-27*
- ✅ [DONE] L2: Remove session handoff and legacy run_block pipe from agents/context.md — *2026-11-26, Renamed Session assembly and handoff to Bundle assembly and removed legacy | run_block pipe in agents/context.md*
- ✅ [DONE] F40: Replace allow directive and hardcoded git/todo command whitelists with unified trusted.json command-tree hashing — *2026-11-26* · depends: `F39`
- ✅ [DONE] F39: Resolve exported session variables in a pre-pass and stratify rules into invariant and conditional cache layers — *2026-11-26, Resolved exported session variables in a pre-pass, added rule <owner>/<repo> package shorthand with upstream rule reuse, and stratified rules into invariant Layer 1 and conditional Layer 2 cache layers.* · depends: `F38`
- ✅ [DONE] F38: Enforce workdir boundary on root .context.bundle file directives and require trust for non-builtin shell commands — *2026-11-25, Enforced Workdir boundary on root .context.bundle file directives and added (realpath, sha256) trust enforcement for non-builtin shell commands (v0.21.0).*
- ✅ [DONE] F37: Sync README.md starter .context.bundle example with current agents-rules taxonomy and tighten Quick Start — *2026-11-24, Synced starter .context.bundle example with current agents-rules taxonomy and moved slice/bundle behavior details out of Quick Start into reference sections*
- ✅ [DONE] F34: Restructure README.md with progressive disclosure, scenario-based Quick Start, and CLI Reference tables — *2026-11-23, Restructured README.md with progressive disclosure, scenario-based Quick Start, and CLI Reference tables; aligned context -h description column across all sections.* · depends: `F36`
- ✅ [DONE] F36: Show total byte size and large/dense file sizes in context --tree — *2026-11-23, Added total size summary and large/dense file byte sizes to context --tree*
- ✅ [DONE] F27: Rename project to context-bundle and CLI utility to context — *2026-11-23, Renamed repository to vitalio/context-bundle and CLI utility to context with qualified Bundle-Name producer namespaces, CONTEXT_BUNDLE_\* environment variables, automatic cache/binary migration, and --uninstall* · depends: `F15`, `F33`
- ✅ [DONE] F33: Remove transitional .bundle directives, legacy package layouts, and legacy fragment kind aliases — *2026-11-23, Removed transitional .bundle directive aliases, legacy package directories, and legacy upstream fragment kind aliases* · depends: `F15`
- ❌ [CANCELED] L1: Clarify ~1000-line module size guideline as pragmatic recommendation rather than hard split trigger — *moved to todo_flow*
- ✅ [DONE] F15: Unify ruleset into .bundle, implement Bundle-Name producer namespaces, Python-indented if/let/export/file/cmd language, and drop Windows support — *2026-11-23, Unified ruleset into .bundle, implemented Bundle-Name producer namespaces, 9-keyword Python-indented .bundle language, canonical 4-kind fragments, .ctx.bundle support, and dropped Windows support* · depends: `F6`, `F7`, `F10`
- ✅ [DONE] F10: Enforce command allowlist policy in .agents_bundle for external bundles — *2026-11-23, Enforce command allowlist and workspace-root include boundary for external bundles* · depends: `F13`, `F7`
- ✅ [DONE] F7: Support agents/ package directory, custom relative paths, and @ref local-resolve fix — *2026-11-22* · depends: `F13`, `F30`
- ✅ [DONE] F32: Render table-driven -h/--help output wrapped to <= 100 columns per stack/cli — *2026-11-22*
- ✅ [DONE] B2: Normalize upstream rule fragments through _parse_md_text() and _render_rule_vars() — *2026-11-22*
- ✅ [DONE] F31: Active backlog task references removed src/rules/agents_bundle.md and src/bundles/ — *2026-11-22, Replaced stale src/rules/agents_bundle.md and src/bundles/ references with agents/agents_bundle.md in F27*
- ✅ [DONE] F30: Implement context-bundle-protocol v1 pass-through, range-aware include deduplication, root .agents_bundle chain provenance, and embedded rule — *2026-11-22*
- ✅ [DONE] F29: Support glob path patterns and path:start-end line-range slices in include directive and CLI file arguments — *2026-11-21*
- ✅ [DONE] F6: Add bundle CLI subcommand to render and inspect .bundle files — *2026-11-21* · depends: `F13`
- ✅ [DONE] F13: Make src/ modules standalone importable and extract core helpers from src/tree.py — *2026-11-21* · depends: `B1`
- ✅ [DONE] B1: Fail fast when piped stdin is an empty FIFO instead of falling back to unpiped bundle assembly — *2026-11-21*
- ✅ [DONE] F28: Speed up test suite (in-process runner, lazy urllib) and split monolithic test_agents_bundle.py into modular tests/test_*.py — *2026-11-20, In-process test runner, lazy urllib.request import, and modular tests/test_\*.py split*
- ✅ [DONE] F26: Remove bundle vitalio/run_block from --init template, .agents_bundle, and docs — *2026-11-19*
- ✅ [DONE] F16: Update role=execute and role=audit examples to role=work and role=review — *Ready after agents-rules:F9 and agents-rules:F16*
- ✅ [DONE] F12: Detect and fail fast on circular ruleset and bundle references — *2026-11-18, Track active ruleset and bundle resolution chains and fail fast with cycle path diagnostics*
- ✅ [DONE] F25: Emit neutral inclusion chain and root-level provenance in bundle fragment markers — *2026-11-18, Replaced group/via with neutral chain list across rules_engine, bundle, docs, help, and tests*
- ✅ [DONE] F24: Include Title in default Bundle-Expose headers — *2026-11-18, Include Title in default Bundle-Expose headers* · depends: `F23`
- ✅ [DONE] F23: Add --plain flag (AGENTS_BUNDLE_PLAIN) and document Bundle Output Protocol — *2026-11-18, Add --plain flag (AGENTS_BUNDLE_PLAIN) and document Bundle Output Protocol* · depends: `F22`
- ✅ [DONE] F22: Wrap emitted rules, commands, includes, and prompts in JSON fragment markers — *2026-11-18, Wrap emitted rules, commands, includes, and prompts in single-line JSON fragment markers* · depends: `F21`
- ✅ [DONE] F21: Track bundle source (via/group) and command telemetry (rc, ms) — *2026-11-18, Propagated bundle source metadata (group/via) and command telemetry (rc/ms) across parse_spec, collect_directive_items, _run_spec_command, and build_bundle* · depends: `F19`
- ✅ [DONE] F19: Emit Bundle-Boundary nonce and Bundle-Expose header control — *2026-11-17*
- ❌ [CANCELED] F14: Document bundle header and body output contract in README.md and AGENTS.md — *Superseded by F23 (Bundle Output Protocol documentation)*
- ✅ [DONE] F20: Map preamble headers (Task, Role, Workdir) from stdin without todo_md Markdown regex — *2026-11-17, Map stdin preamble headers to lowercase vars, remove Markdown regex, expose piped=1 builtin*
- ✅ [DONE] F18: Use piped Workdir header as the bundle working directory — *2026-11-17*
- ✅ [DONE] F17: Connect python-stdlib and python-annotations rules in .agents_bundle — *2026-11-16*
- ✅ [DONE] F11: Unify --update-cache, deduplicate --refresh per run, and remove implicit ~/vitalio_* fallback — *2026-11-16*
- ✅ [DONE] F5: Emit a single Rules section before commands and group bundles at top — *2026-11-15, Emit a single Rules section before commands and group bundles at top*
- ✅ [DONE] F8: Support dynamic task resolution, task file auto-inclusion, and todo_md stdin pipeline in bundles — *2026-11-15, Support dynamic var/include directives and piped task stdin inference in bundles*
- ✅ [DONE] F9: Add Quick Installation instructions and update commands to README.md — *2026-11-15, Added Quick Installation instructions and update commands to README.md, cleaned up install.ps1 header, and bumped version*
- ✅ [DONE] F1: Rename preset to ruleset and include to bundle (rule -> ruleset -> bundle hierarchy) — *2026-11-14, Renamed preset to ruleset and include to bundle across agents-rules and agents_bundle*
- ✅ [DONE] F2: Support AGENTS_BUNDLE_VARS environment variable for personal default key=val overrides — *2026-11-14*
- ✅ [DONE] F3: Add --agents, active bundle header variables, and 4-role workflow (design, plan, execute, audit) — *2026-11-14, c05091c*
- ✅ [DONE] F4: Support bundle <owner>/<repo> shorthand, add src/rules & src/bundles, and remove --agents CLI flag — *2026-11-14*
