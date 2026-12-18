# `context-bundle` (`context`) — Project-Specific Agent Rules

Universal workflow, language, Git, SemVer, Python CLI, and single-file build
rules are loaded via `.context.bundle`.

## Product & Architectural Philosophy

- Unix-style context bundler & declarative rules engine: `context` evaluates
  `.context.bundle` (or a compiled `AGENTS.md` block), resolves local and remote
  rule/bundle packages from `agents/`, merges rules, file spans, command
  outputs, and prompts, and writes the assembled `context-bundle-protocol` v1
  stream strictly to `stdout` (with diagnostics on `stderr`) for clean Unix
  pipeline composition (`todo ... -B | context | run`).
- Declarative spec & two-layer prompt-cache stratification: `.bundle` specs
  handle all conditional branching (`if`/`elif`/`else` with `|`, `and`/`or`,
  and unary `<key>`/`!<key>`), lexical `let` bindings, session `export`
  headers, and root directives (`header`, `workdir`, `mount`), while `.md` rule
  bodies remain static Markdown templates (`# Description:` /
  YAML frontmatter stripping and `{{name}}` / `{{name:default}}` substitution
  only). Collected rules are
  partitioned into Layer 1 (session- and role-invariant rules plus the embedded
  `vitalio/context-bundle:context` rule) ahead of Layer 2 (role- and
  session-conditional rules), and the assembled body emits all `system`-scoped
  fragments (`===== Rules =====` followed by `system` `file`, `cmd`, and
  `prompt` fragments in declaration order — with root whole-file
  `file AGENTS.md` defaulting to `system` unless `file(user)` /
  `file(scope=user)` is set, and dynamic `file` command substitutions rejecting
  `system`) ahead of `user`-scoped `cmd`, `file`, and `===== Prompt =====`
  fragments so child-bundle commands never split `===== Rules =====` from
  `AGENTS.md`.
- Embedded rule boundary (`agents/context.md` vs `agents/bundle.md`): Keep the
  always-injected Layer-1 rule (`agents/context.md`, `EMBEDDED_RULE_CONTEXT`,
  emitted as `vitalio/context-bundle:context`) strictly scoped to in-session
  agent commands (`{{cmd:context}} --tree`, `--list`, `-h`) without host
  pre-launch assembly pipelines, `--trust`, or `--compile` flags, while
  exporting the full `.context.bundle` / `.bundle` directive authoring
  reference (`agents/bundle.md`, `EMBEDDED_RULE_BUNDLE`,
  `vitalio/context-bundle:bundle`) strictly on demand when requested via a
  `rule` directive.

## Cross-File Invariants

- Single-header stdlib imports & module order: each `src/` module imports its
  own standard library names and earlier siblings via
  `from src.<module> import ...`; `build.py` strips intra-package imports and
  fails unless every stdlib import is also declared in `src/header.py` and
  every sibling dependency appears earlier in `MODULE_ORDER`.
- Unified command-tree trust gate: every `cmd`, `let x=$(...)`, `file $(...)`,
  and root `header` across the root spec and any child or external bundle
  (including `context --tree`) requires a trusted `(realpath, sha256)`
  command-tree digest
  in `${XDG_STATE_HOME:-~/.local/state}/context-bundle/trusted.json` (while
  bundles explicitly requested on the CLI via `-b` / `--bundle <target>` are
  trusted by user invocation, both standalone and when overlaid on `-f <FILE>`);
  for a compiled `AGENTS.md`, the trust digest covers only the delimited
  compiled block so editing user sections preserves trust.
- Stable root chain & repository file boundary: the root chain label is always
  `.context.bundle` (across `.context.bundle`, compiled `AGENTS.md`, and `-f`
  sources, including `-f <FILE> -b <target>` overlays; standalone `-b` /
  `--bundle` uses root `chain = []` so top-level fragments carry
  `chain: ["<target>"]`) so rule chains and cache layers remain identical across
  sources.
  Every `file` directive in `.bundle` specs is confined to `.workdir` (rejecting
  paths, globs, or symlinks outside the repository), while explicit CLI `FILE`
  arguments remain unrestricted and overlapping file spans merge at first
  occurrence.
- Protocol & downstream decoupling: `docs/protocol.md` specifies strictly the
  `context-bundle-protocol` v1 wire format (3-tier header taxonomy: Transport
  `Bundle-Protocol`/`Bundle-Name`/`Bundle-Command`/`Bundle-Boundary`, Root
  System `Bundle-Workdir` (`Output / Input`) and `Output only`
  `Bundle-Mount`/`Bundle-Pre-Run`/`Bundle-Post-Run`, and Context `Key: Value`
  headers; single-line `<Key>: <Value>` preamble grammar without `\r`/`\n`/`\0`
  and fail-fast preamble validation; unconditional `<owner>.<repo>.<key>` /
  `<repo>.<key>` producer header namespacing on piped `stdin`; 4-kind JSON
  fragment markers carrying `"scope": "system" | "user"`; and system-first
  stream ordering) without CLI flags, environment variables, or `.bundle`
  directive syntax, which are documented in `README.md`, `context -h`, and
  `agents/bundle.md`; never hardcode `run-block` or `todo-md` internals.

## Package Independence & Compiled `AGENTS.md`

- Never hardcode an external rules package (such as `vitalio/agents-rules`) in
  `src/`; root `bundle`/`rule` directives require an explicit package specifier,
  URL, or local path, and `agents/` is the only scanned export directory.
- Compiled mode (`<!-- context:compiled v1 -->`) resolves remote packages
  strictly from the embedded block without network or cache access (missing
  packages fail fast), and `read_span()` strips the compiled block when
  including `file AGENTS.md`; keep the format in sync with
  `docs/adr/0001-compiled-agents-md.md`.
- Do not hardcode preload paths (`.context/`, `lock.json`, `vendor/`,
  `tasks/<ID>.bundle`); projects wire them through conditional `bundle`
  directives or upstream pipes.

## Verification

- `python3 build.py && python3 build.py --check`
- `python3 -m unittest discover -s tests`
