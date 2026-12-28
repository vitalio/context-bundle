# context-bundle (`context`)

**Unix-style context bundler, rule/bundle engine, and token-budgeted repository file tree for AI coding agents on POSIX (`linux` and `macos`).**

`context` executes `.context.bundle` in the
target working directory, evaluates the `.bundle` directive language,
merges rules, files, command outputs, and prompts, and writes the assembled
context bundle strictly to `stdout` (with diagnostics on `stderr`) so it
composes cleanly in Unix pipelines.

## Key Features

- **Declarative `.bundle` directive language:** compose remote or local
  `bundle` and `rule` specs, include `file[(system|user)]` globs and
  `path:START-END` slices, capture token-budgeted `cmd[(system|user, k=v, ...)]`
  outputs, append `prompt[(system|user)]` text,
  manage `let` and `export`
  variables, configure root `header`, `workdir`, and `mount` directives, branch
  with `if`/`elif`/`else` (`|`, `and`/`or`, unary `<key>`/`!<key>`) and `.var`
  engine builtins, and verify shell and root header execution via unified
  `trusted.json` command-tree hashing.
- **Composable Unix pipeline protocol:** emit structured `Bundle-*` and
  exported `Key: Value` headers with `"scope": "system" | "user"` 4-kind
  JSON fragment markers (`rule`, `file`, `cmd`, `prompt`) in system-first
  stream order, chain upstream tools such as `todo` and downstream
  runners such as `run`, or switch to pure Markdown/text via `--plain`.
- **Flexible CLI bundle loading & `-f` overlays (`-b` / `--bundle`):** load one
  or more remote, local, or URL bundles standalone (without `.context.bundle`)
  or overlaid after `-f <FILE>`, with full piped `stdin` support, and browse
  package catalogs and parameters via `context --list`.
- **Self-contained compiled `AGENTS.md` (`--compile`):** embed the resolved
  spec and every reachable package rule into a delimited `AGENTS.md` block
  that keeps user sections intact and builds role-filtered bundles offline.
- **Token-budgeted repository file tree (`--tree`):** print a compact tree with
  `AGENTS.md` pinning, `<name> -> <target>` symlink rendering (without
  traversing targets), `-x/--exclude` filtering, large/dense file byte sizes,
  automatic deep-directory collapsing, and total line/byte summaries.

## Quick Installation

Install on Linux or macOS:

```bash
curl -fsSL https://raw.githubusercontent.com/vitalio/context-bundle/main/install.sh | sh
```

Install with a custom command name or target directory:

```bash
curl -fsSL https://raw.githubusercontent.com/vitalio/context-bundle/main/install.sh | sh -s -- --name ctx --dir ~/.local/bin
```

Check for updates, self-update in place, or uninstall:

```bash
context --update --check
context --update
context --uninstall
```

## Quick Start

Initialize a starter `.context.bundle`, build a bundle, or trust a repository spec with custom commands:

```bash
context --init
context > bundle.txt
context --trust
context role=work task=F1 > bundle.txt
```

Pipe task context from `todo` and hand off to `run` (or emit plain text):

```bash
todo F1 -B | context > bundle.txt
todo F1 -B | context | run
context --plain role=work > plain_bundle.txt
```

Include ad-hoc prompts, file globs, and 1-based inclusive line-range slices:

```bash
context -p "Fix issue #12" src/main.py > bundle.txt
context -p "Review parser" 'src/*.py' src/bundle.py:395-445 > bundle.txt
context -C /path/to/project role=review > bundle.txt
```

Load standalone or repeatable `-b` / `--bundle` targets (with piped `stdin`) and inspect catalogs:

```bash
context --list
context -b vitalio/agents-rules:default -b ./extra.bundle .os=macos --plain
todo F1 -B | context -b vitalio/agents-rules:default > bundle.txt
context --rule vitalio/agents-rules:release/single-file-build
```

Compile a self-contained `AGENTS.md` once, build offline, or overlay `-b` / `--bundle` onto `-f`:

```bash
context --compile
context role=work > bundle.txt
context -f .context.bundle -b https://example.com/team.bundle role=work > bundle.txt
context -f AGENTS.md -b ./local-overlay.bundle role=work > bundle.txt
```

Print a token-budgeted repository file tree:

```bash
context --tree
context --tree -x bumps -x resolutions --max-lines 160 --max-tokens 1600
```

## CLI Reference

### Commands

| Command | Description |
| :--- | :--- |
| `context [-f FILE] [-b TARGET ...] [k=v ...] [-p TEXT] [FILE ...]` | Build context bundle from the compiled `AGENTS.md` block, `.context.bundle`, or `-b`/`--bundle` targets to `stdout` (`stdin`: `Key: Value` preamble, task ID, or prompt; sets `.piped=1` on prompt; empty piped `stdin` exits `2`; a `stdout` closed early by the reader exits `141` without diagnostics) |
| `context -b, --bundle <target> [k=v]` | Load one or more bundles (`<owner>/<repo>[@ref][:<name>]`, `./path`, or URL; repeatable; standalone without `.context.bundle` or appended after `-f FILE`; reads piped `stdin`) |
| `context --rule <pkg>[:<name...>] [k=v]` | Render one or more rules from `agents/` (`<owner>/<repo>[@ref][:<name\|path>]`, `./path`, or URL) to `stdout` |
| `context --list \| -l [pkg]` | List bundles, rules, and built-in variables (default: local `agents/` and `.context.bundle`) |
| `context --update-cache` | Refresh cached git packages and URL files in `~/.cache/context-bundle` |
| `context --init [--force]` | Create a starter `.context.bundle` in the current directory |
| `context --trust [opts]` | Trust the current bundle source or check/revoke/list entries in `trusted.json` under the state directory (see `CONTEXT_BUNDLE_STATE_DIR`; options: `[DIR]`, `--check`, `--revoke`, `--list`, `-C DIR`, `-f FILE`) |
| `context --compile [-f SPEC] [-C DIR]` | Compile `.context.bundle` (or `SPEC`) and its package rules into a delimited block in `AGENTS.md`, keeping user sections; carries trust from a trusted `SPEC` |
| `context --tree [DIR] [opts]` | Print token-budgeted repository file tree to `stdout` (renders symlinks as `<name> -> <target>`, or `<name> -> <target> (broken)` when dangling, without traversing targets) |
| `context --update [--check \| --force]` | Self-update `context` from GitHub (`vitalio/context-bundle`) or check for updates |
| `context --uninstall` | Remove installed `context` binary and package cache (`~/.cache/context-bundle`) |

### Options

| Option | Description |
| :--- | :--- |
| `-p, --prompt TEXT` | Append prompt text to the Prompt section |
| `FILE ...` | Extra files to include; accepts globs (`*`, `?`, `[`, `**`) and `path:START-END` or `path:LINE` slices (1-based, inclusive) |
| `-C, --dir DIR` | Set working directory (default: piped `Bundle-Workdir:` or cwd) |
| `-b, --bundle TARGET` | Load bundle (`<owner>/<repo>[@ref][:<name>]`, `./path`, or URL; repeatable; standalone or overlaid after `-f FILE`) |
| `-f, --file FILE` | Bundle source: `.context.bundle`, `AGENTS.md`, or a custom `.bundle` file (default: compiled `AGENTS.md` block, else `.context.bundle`; overlays `-b`/`--bundle`) |
| `-v, --verbose` | Include rule provenance trace comments |
| `--plain` | Omit transport `Bundle-*` headers and JSON fragment markers |
| `--refresh` | Re-fetch each remote package or URL at most once per run |
| `-x, --exclude DIR` | Exclude directory name in `--tree` (repeatable) |
| `--max-lines N` | Maximum output lines for `--tree` (default: `160`) |
| `--max-tokens N` | Approximate token budget for `--tree` (default: `1600`) |
| `--check` | Check for a newer version without installing (with `--update`), or report trust without prompting or writing the trust store (with `--trust`; exit `0` trusted or no shell commands, `1` untrusted or modified, `2` usage error or missing spec; one-line reason on `stderr`) |
| `--force` | Overwrite existing `.context.bundle` (`--init`) or force reinstall (`--update`) |
| `--revoke` | Revoke trust for the current bundle source (with `--trust`) |
| `-l, --list` | List bundles/rules, or list trusted specs (with `--trust`; `stdout` holds only `digest  path` lines, the resolved `trusted.json` path goes to `stderr`) |
| `-V, --version` | Print version and exit `0` |
| `-h, --help` | Print usage and exit `0` |

### Environment

| Variable | Description |
| :--- | :--- |
| `CONTEXT_BUNDLE_VARS` | Default `key=val` pairs (overridden by CLI `key=val`) |
| `CONTEXT_BUNDLE_PLAIN` | Set to `1` to omit transport `Bundle-*` headers and fragment markers |
| `CONTEXT_BUNDLE_LOCAL_PKG_DIR` | Use a local package checkout instead of the cache |
| `CONTEXT_BUNDLE_CACHE_DIR` | Override the cache directory (default: `$XDG_CACHE_HOME/context-bundle` or `~/.cache/context-bundle`) |
| `CONTEXT_BUNDLE_STATE_DIR` | Override the state directory holding `trusted.json` (precedence: `CONTEXT_BUNDLE_STATE_DIR` > `$XDG_STATE_HOME/context-bundle` > `~/.local/state/context-bundle`; empty counts as unset; must be absolute, checked on trust store access; `XDG_STATE_HOME` passed to bundle commands stays unchanged) |
| `XDG_STATE_HOME` | Base directory for `context-bundle/trusted.json` when `CONTEXT_BUNDLE_STATE_DIR` is unset (default: `~/.local/state`) |
| `CONTEXT_BUNDLE_SHELL` | Override the shell executable used for `cmd` directives |
| `CONTEXT_BUNDLE_UPDATE_URL` | Override the remote script URL for `--update` |

## `.context.bundle` Format & Directive Reference

Starter `.context.bundle` example:

```text
bundle vitalio/agents-rules:core
bundle vitalio/agents-rules:lang/python py_min=3.9
bundle vitalio/agents-rules:cli
rule vitalio/agents-rules:release/semver
bundle vitalio/agents-rules:adapters/todo-md

file AGENTS.md
if role=work
    file docs/adr/*.md

cmd context --tree -x archive_dir
cmd git status -sb
if mode=summary
    cmd git shortlog -sn
    prompt Summarize recent repository activity.
```

`.context.bundle` and package `.bundle` files share
the same declarative directive language (plus root-only `header`, `workdir`,
and `mount` directives); blank lines and `#` comments are ignored, root
`workdir` / `header bundle-workdir` and exported session variables resolve in a
pre-pass (so `core` placed before a trailing `adapters/todo-md` bundle still
sees `role`, `task`, and `title`), and output fragments assemble in
system-first stream order (`system` fragments ahead of `user` fragments,
preserving declaration order within each scope):

- `bundle <owner>/<repo>[@<ref>][:<name|path>] [k=v ...]`
  (or a local path `./...`, `../...`, or `http(s)://` / `file://` URL) includes
  a composite bundle from `agents/` (`<repo>.bundle` or `default.bundle` for
  `<owner>/<repo>`, `<domain>.bundle`, `<domain>/<domain>.bundle`, or
  `<domain>/default.bundle` for `:<domain>`, or an explicit package-relative
  path); relative `rule` and `bundle` targets inside a URL bundle resolve
  against the parent bundle's base URL directory via `urljoin` (appending `.md`
  or `.bundle` when omitted), and circular references fail fast.
- `rule <owner>/<repo>[@<ref>][:<name|path>...] [k=v ...]` (or a local path
  `./...`, `../...`, `<skill_dir>`, or URL) includes one or more atomic `.md`
  rule or `SKILL.md` files from `agents/` or `skills/` (`<repo>.md`,
  `default.md`, or the sole rule in `agents/*.md` for package shorthand
  `<owner>/<repo>[@<ref>]`, comma-separated `<pkg>:<name1>,<name2>` or
  space-separated `<pkg>:<name1> <name2>` sharing `<pkg>`, `<name>.md`,
  `<dir>/SKILL.md`, or an explicit package-relative path, stripping leading
  `# Description:` or YAML `--- ... ---` frontmatter).
- `file[(system|user | scope=system|user)] <path|glob|slice...>` includes
  space-separated repository files, globs (`*`, `?`, `[`, and recursive `**`;
  matches are sorted and `.git` and `__pycache__` are skipped), 1-based
  inclusive line-range slices `path:START-END` or `path:LINE`, or
  `$(<cmd>)` output. Optional parenthesized `(system)` / `(user)` or
  `(scope=system)` / `(scope=user)` attaches directly to `file` before
  whitespace (failing fast with exit status `2` on invalid `scope` values,
  malformed option lists, or `system` scope on dynamic
  `file $(...)` command substitutions). Root-spec whole-file `file AGENTS.md`
  (`AGENTS.md` in `.workdir`, without line slices) defaults to
  `"scope": "system"` unless overridden via `file(user) AGENTS.md` /
  `file(scope=user) AGENTS.md`; all other `file` directives and all CLI `FILE`
  arguments default to `"scope": "user"`. All `file` directives in root
  `.context.bundle` and nested bundles are restricted to the target `Workdir`
  boundary (`.workdir`), rejecting paths, globs, or symlinks that resolve
  outside the repository while keeping explicit CLI file arguments
  (`context /path/to/file`) unrestricted. An argument naming an existing file
  is always included whole; a slice is emitted as a
  `===== $ sed -n 'START,ENDp' <path> =====` section with fragment name
  `<path>:START-END`, and overlapping or whole-file spans are merged at first
  occurrence (preserving `"system"` scope when a `"system"` span absorbs
  overlapping slices). Empty `file` after variable expansion (such as
  `file {{extra_files}}` when unset) is a no-op.
- `cmd[(system|user | scope=system|user, k=v, ...)] <shell command>` runs a
  command in `Workdir` and includes its `stdout`. Optional parenthesized
  options attach directly to the `cmd` keyword before whitespace (accepting
  comma- and/or whitespace-separated options after `{{var}}` /
  `{{var:default}}` interpolation; unknown keys, malformed `cmd(...)` syntax,
  or invalid values fail fast with exit status `2`):
  - `system|user` or `scope=system|user`: fragment scope (default `user`).
  - `max_tokens=<N>`: non-negative integer token budget (default `16000`; `0`
    disables token truncation).
  - `max_lines=<N>`: non-negative integer line budget (default `0` =
    unlimited).
  - `nonempty=0|1`: boolean flag (default `0`; when `1`, omits the `cmd`
    fragment if `rc == 0` and stripped `stdout` is empty, while still emitting
    the fragment and `stderr` warning whenever `rc != 0`).
  When `stdout` exceeds an active `max_lines > 0` or `max_tokens > 0` limit,
  output is truncated on a line boundary preserving leading lines (clamping
  line 1 if line 1 alone exceeds `max_tokens`) with a
  `... [truncated <omitted_lines> lines (~<omitted_tokens> tokens) exceeding <limit>; run command in Workdir to inspect full output]`
  trailer, `"truncated": true` on the `cmd` fragment JSON metadata, and a
  `stderr` warning. `cmd(...)` options are stripped before storing, hashing,
  and executing `<shell command>` so `trusted.json`,
  `===== $ <shell command> =====`, and `name` use the pure `<shell command>`.
  Every command in `cmd`, `let <k>=$(<cmd>)`, or `file $(<cmd>)` (including
  `context --tree`, across the root spec, local child bundles, and referenced
  external bundles) requires the root `.context.bundle` `(realpath, sha256)`
  command-tree digest to be trusted in
  `trusted.json` (`0600`) in the state directory (`CONTEXT_BUNDLE_STATE_DIR`,
  else `${XDG_STATE_HOME:-~/.local/state}/context-bundle`) via
  `context --trust`, `context --init`, or interactive `/dev/tty` `[y/N]`
  confirmation displaying the full pending shell commands (failing closed in
  non-interactive runs with a multiline pending-command summary, flagging specs
  modified since the last `--trust`, while keeping untrusted specs strictly
  declarative). `context --trust --check` computes the same digest and reports
  it through the exit status (`0` trusted or no shell commands, `1` untrusted
  or modified, `2` usage error or missing spec) without prompting or writing
  the trust store, so launchers can verify trust before starting a pipeline.
- `prompt[(system|user | scope=system|user)] <text>` appends text to a Prompt
  fragment (default `"scope": "user"`, failing fast with exit status `2` on
  invalid `scope` values or malformed option lists; CLI `-p` / `--prompt`
  arguments always use `"scope": "user"`).
- `let <name>=<value>` or `let <name>=$(<cmd>)` sets or rebinds a lexically
  scoped bundle-local variable. `inherited_vars` are frozen on entry to each
  bundle (variables supplied by CLI, `CONTEXT_BUNDLE_VARS`, upstream pipe, a
  parent bundle, or an earlier sibling `export`), so any local `let <k>=<v>`
  where `<k> not in inherited_vars` can be rebound top-to-bottom within the
  same bundle (for example `let cmd=todo` followed by
  `if todo_md.dir and todo_md.dir!={{.workdir}}` ->
  `let cmd=todo -C {{todo_md.dir}}`) while preserving caller override
  precedence. Local variables are passed down to child `rule` and `bundle`
  invocations and never leak upward to parent/sibling bundles or output
  preamble headers.
  An empty value (`let <k>=` or a `let <k>=$(<cmd>)` that prints nothing)
  clears `<k>` within the bundle (`{{<k>}}` renders empty, `if <k>` is false,
  `if !<k>` is true). Like an explicit empty `bundle`/`rule` parameter `<k>=`,
  it is treated as not passed by child bundles and rules, so their
  `let <k>=<default>` and `{{<k>:def}}` apply; a root `let <k>=` also drops
  its own earlier session value, and empty values never claim `export` scope
  or emit preamble headers.
- `export <name...>` promotes variables to session scope in a pre-pass before
  content collection (precedence: CLI `key=val` / `CONTEXT_BUNDLE_VARS` > root
  `.context.bundle` `let` and inline `bundle ... key=val` > child bundle
  `export` in top-down first-non-empty-writer order > child bundle-local `let`
  defaults) and emits them as capitalized `Key: Value` output preamble headers
  when non-empty. Exporting any reserved `Bundle-*` key (`bundle_*` /
  `bundle-*`) is rejected with a non-zero exit status; use root `header`
  instead.
- `header <Key>[:] <Value>` (root `.context.bundle` only; requires
  `context --trust`) sets a root system header (such as
  `header Bundle-Pre-Run: source /usr/local/bin/jtools_functions.sh && sb 1`,
  `header Bundle-Post-Run: sed '/SECRET/d'`, `header bundle-workdir <path>`, or
  `header bundle-mount <path...>`) or a context header (`header Role: work`,
  overriding any `export` of the same normalized key). `<Key>` is normalized
  case-insensitively to `Title-Kebab-Case` with an optional trailing `:`, and
  `{{var:default}}` placeholders in `<Value>` are interpolated from current
  bundle variables. In child or external bundles, `header` is ignored with a
  `stderr` warning; attempts to set reserved transport headers
  (`Bundle-Protocol`, `Bundle-Boundary`, `Bundle-Name`, `Bundle-Command`) are
  ignored with a `stderr` warning; and duplicate definitions for the same
  normalized header key keep the last value and emit a `stderr` warning.
- `workdir <path>` (root `.context.bundle` only, at most once; syntactic sugar
  for `header bundle-workdir <path>`) is evaluated during Pass 1 (pre-pass): it
  resolves `<path>` relative to `.dir` (`spec_dir`) with `~` expansion,
  verifies that it exists and is a directory, switches `.workdir` (`wdir`) to
  that resolved path, and recomputes `.vcs`. All `cmd` directives (including
  `cmd context --tree`), `file` directives, and extra CLI `FILE` arguments
  resolve against `.workdir`, while local `./` bundle references and `mount`
  paths resolve relative to `.dir` (`spec_dir`).
- `mount <path...>` (root `.context.bundle` only, repeatable, accepting
  space-separated paths per line; syntactic sugar for
  `header bundle-mount <path...>`) resolves each path relative to `.dir`
  (`spec_dir`) with `~` expansion, verifies that each target file or directory
  exists on disk, deduplicates resolved absolute paths in declaration order,
  and emits `Bundle-Mount: <abs_path_1>, <abs_path_2>, ...` in the output
  preamble.
- `if <cond>`, `else if <cond>` (synonym `elif <cond>`), `else` guard 4-space
  Python-style indented blocks without trailing colons or `endif`. Condition
  expressions support:
  - **Unary non-empty / empty predicates:** `if <key>` (true when `<key>` is
    non-empty) and `if !<key>` (true when `<key>` is empty or unset; trailing
    empty comparisons `<key>=` and `<key>!=` are rejected).
  - **Pipe `|` value alternatives:** `<key>=<v1>|<v2>` (`in`) and
    `<key>!=<v1>|<v2>` (`not in`) using `|` as the sole separator (comma `,` in
    condition values is rejected), interpolating `{{var}}` and `{{var:default}}`
    placeholders per option (`{{var}}` defaults to `""`).
  - **Boolean `and` / `or` operators:** explicit `and` or `or` between multiple
    predicates with standard precedence where `and` binds tighter than `or`
    (for example `if todo_md.status=WIP|NEXT and !role or mode=force`; adjacent
    predicates without `and`/`or` are rejected).
  - **Leading-dot engine builtins (`.var`):** read-only `.os` (`linux` or
    `macos`), `.vcs` (`git`, `cvs`, or `""`), `.piped` (`"1"` when `stdin`
    carries prompt text, else `""`), `.workdir` (canonical target `Workdir`),
    and `.dir` (canonical root `.context.bundle` directory), alongside
    dot-separated producer namespaces (`<owner>.<repo>.<key>` and
    `<repo>.<key>`). `let .<name>=...` and `export .<name>` in `.bundle` files
    are rejected, while CLI overrides such as `context .vcs=cvs` are allowed
    for testing.

## Compiled `AGENTS.md` (`--compile`)

`context --compile [-f SPEC] [-C DIR]` resolves `.context.bundle` (or `SPEC`)
once and writes a self-contained block into `DIR/AGENTS.md`:

- The block sits between `<!-- context:compiled v1 ... -->` and
  `<!-- /context:compiled -->` and records the source name and `sha256`.
  Everything outside it stays user-authored and survives recompilation; a
  missing block is appended at the end of the file.
- It embeds the root spec verbatim plus every package `agents/*.md` and
  `agents/*.bundle` file reachable through any `if`/`else` branch. Template
  targets such as `rule role/{{role}}` embed every matching item, so `role=...`
  still filters rules at bundle time. Rule bodies stay readable Markdown;
  the spec and bundles live in HTML comments.
- `context` prefers the compiled block in `AGENTS.md` over `.context.bundle`
  and then resolves packages only from the block, without network or cache
  access. Local `./...` bundles, rules, and `file` directives still read the
  repository; URL targets cannot be embedded and fail the compile.
- `-f, --file FILE` selects the source explicitly: `.context.bundle`,
  `AGENTS.md`, or any custom `.bundle` file.
- `file AGENTS.md` emits only the user-authored sections and is omitted when
  nothing else remains.
- A `stderr` warning flags a block whose recorded `sha256` no longer matches
  its source; rerun `context --compile`.
- Trust covers only the compiled block, so editing user sections keeps it.
  `--compile` carries trust over only from a trusted source; otherwise run
  `context --trust` after reviewing the block.

Design rationale: [docs/adr/0001-compiled-agents-md.md](docs/adr/0001-compiled-agents-md.md).

## Bundle Output Protocol & Piped Input

`context` outputs a `Key: Value` header block separated by a blank line from
the assembled body sections in system-first stream order (`===== Rules =====`
followed by `system`-scoped `file`, `cmd`, and `prompt` fragments in
declaration order, then `user`-scoped `cmd` and `file` fragments in
declaration order followed by `user`-scoped `===== Prompt =====` fragments):

- **Three-tier preamble headers:** By default, the header block emits:
  1. **Transport headers:** `Bundle-Command`, `Bundle-Name: vitalio/context-bundle`,
     `Bundle-Boundary: <nonce>` (a per-run hex token), and `Bundle-Protocol: 1`.
  2. **Root System `Bundle-*` headers:** `Bundle-Workdir: <path>`, optional
     `Bundle-Mount: <abs_path_1>, <abs_path_2>, ...` (from root `mount` or
     `header bundle-mount`), and optional root `Bundle-Pre-Run` /
     `Bundle-Post-Run` (from root `header`).
  3. **Context headers:** single-line non-empty variables explicitly promoted
     via `export <key...>` or set via root `header <Key>: <Value>` (with any
     `\r`, `\n`, or `\0` characters collapsed into single spaces). Unexported
     variables stay internal to bundle execution and never appear in the output
     preamble.
  Full wire protocol specification: [docs/protocol.md](docs/protocol.md).
- **Canonical 4-kind JSON fragment markers:** Each emitted rule, file section,
  command section, and prompt block is wrapped in single-line HTML comment
  markers keyed by the run nonce:

  ```text
  <!-- bundle:<nonce>:part {"kind": "cmd", "scope": "user", "name": "git status -sb", "chain": [], "rc": 0, "ms": 8} -->
  ===== $ git status -sb =====
  ## main...origin/main
  <!-- bundle:<nonce>:end -->
  ```

  Marker payloads use the 4 canonical `kind` values (`rule`, `file`, `cmd`,
  `prompt`), `"scope": "system" | "user"` (`rule` is always `"system"`; root
  whole-file `file AGENTS.md` defaults to `"system"`, and all other `file`,
  `cmd`, and `prompt` fragments default to `"user"` unless overridden),
  `id` (for `rule`) or `name` (for `file` and `cmd`), `chain` (`[]` for root
  directives and CLI inputs, or ordered inclusion path of bundle specifiers),
  and `rc` / `ms` (plus optional `"truncated": true` when output was
  truncated, for `cmd`).
- **Plain output (`--plain`):** Pass `--plain` or set `CONTEXT_BUNDLE_PLAIN=1`
  to omit transport and root system `Bundle-*` headers and JSON fragment
  markers when plain Markdown/text output is requested.
- **Piped `stdin` preambles, producer namespaces, and empty FIFO guard:** When
  `stdin` is piped, leading single-line `Key: Value` preamble headers
  (terminated by a blank line or EOF; rejecting `\r`, `\0`, or malformed lines
  inside a `Bundle-*` protocol preamble) are parsed automatically:
  `Bundle-Workdir:` selects the initial working directory unless overridden by
  `-C`/`--dir` or a root `workdir` / `header bundle-workdir` directive, any
  incoming `Output only` Tier 2 `Bundle-*` header (`Bundle-Mount`,
  `Bundle-Pre-Run`, `Bundle-Post-Run`, or other `Bundle-*` headers) on `stdin`
  is ignored with a warning on `stderr`, and when `Bundle-Name: <owner>/<repo>`
  (or `<producer>`) is present, `/` is normalized to `.` and `-` to `_` so
  every non-`Bundle-*` header (including `Dir` or unprefixed `Workdir`)
  populates both `<owner>.<repo>.<key_lower>` (for example
  `vitalio.todo_md.task`, `vitalio.todo_md.dir`, `vitalio.todo_md.status`) and
  the unambiguous short alias `<repo>.<key_lower>` (`todo_md.task`,
  `todo_md.dir`, `todo_md.prefix`, `todo_md.status`,
  `todo_md.title`, `todo_md.role`) while rejecting duplicate producer names in
  the same pipeline. A single-token body sets `task=<ID>` (or
  `<producer>.task=<ID>`), any remaining body text is prepended to the prompt,
  and built-in `.piped=1` is exposed when `stdin` prompt text is present so
  bundles can guard duplicate output with `if !.piped`. When `stdin` is an
  actual pipe (FIFO) that delivers empty input, `context` writes an error to
  `stderr` and exits `2` before running any directives; non-FIFO non-TTY
  `stdin` such as `/dev/null` is still accepted.
- **Piped bundles (`context-bundle-protocol` v1):** When `stdin` declares
  `Bundle-Boundary: <nonce>`, the upstream bundle is unpacked instead of being
  treated as plain prompt text, and `Bundle-Command` is chained as
  `<upstream> | <this command>`. `rule` fragments are merged and deduplicated
  by `id`; `file` fragments are merged with bundle and CLI files at first
  occurrence (where a whole-file span absorbs any slice of the same file and
  overlapping slices become one slice, preserving `"system"` scope whenever a
  `"system"` span participates); `prompt` fragments are re-wrapped with the
  new boundary with their metadata preserved; and explicit incoming
  `"scope": "system" | "user"` metadata is preserved (falling back to
  `"system"` for `rule` and `"user"` for `file`, `cmd`, and `prompt`).
- **Chain provenance:** Fragments from `.context.bundle`
  (and nested bundles) carry `chain` starting with the root spec filename;
  piped upstream fragments keep their own chain, and CLI file and `-p`
  arguments use `[]`.
- **Two-layer rule cache stratification & embedded rule:** `===== Rules =====`
  partitions collected rules into Layer 1 (role- and session-invariant rules
  from `.context.bundle` in declaration order — including any package rule whose
  canonical ID matches a piped upstream rule body — followed by the embedded
  `vitalio/context-bundle:context` rule with chain
  `["vitalio/context-bundle"]`, while the embedded
  `vitalio/context-bundle:bundle` directive authoring reference is resolved on
  demand when explicitly requested via `rule vitalio/context-bundle:bundle`)
  and Layer 2 (session- and role-conditional rules
  from `.context.bundle` in declaration order, followed by any remaining
  unreferenced upstream piped rules). `--init` creates a starter
  `.context.bundle` that uses `file AGENTS.md`.

## Package Cache

Remote packages are cloned into `<cache_dir>/packages` and remote `http(s)://`
URL files are saved in `<cache_dir>/urls` (`CONTEXT_BUNDLE_CACHE_DIR` overrides
the default `~/.cache/context-bundle` location), while local `file://` URLs
read directly from the local filesystem without writing to `<cache_dir>/urls`.
`--refresh` re-fetches each remote package or `http(s)://` URL at most once per
run. `--update-cache` fetches and hard-resets every cached git package to its
remote ref, re-downloads every cached `http(s)://` URL file, and prunes legacy
`file://` URL entries and empty leftover subdirectories, printing one status
line per item (exit code `1` when any item fails). Set
`CONTEXT_BUNDLE_LOCAL_PKG_DIR` to use a local package checkout for unpinned
package references instead of the cache (explicit `@<ref>` package specs always
fetch the requested ref into `<cache_dir>/packages/<owner>/<repo>@<ref>`);
there is no implicit lookup in the home directory.

## License

[MIT](LICENSE) © 2026 [vitalio](https://github.com/vitalio)
