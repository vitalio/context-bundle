# `context-bundle` (`context`) — Project-Specific Agent Rules

Universal workflow, language, Git, SemVer, Python CLI, and single-file build
rules are loaded via `.context.bundle`.

## Product & Architectural Philosophy

- Unix-style bundler: `context` writes the assembled `context-bundle-protocol`
  stream strictly to `stdout` and diagnostics to `stderr`, so it composes in
  pipelines with upstream producers and downstream consumers.
- Logic lives in `.bundle` specs, never in rule bodies: conditional branching,
  bindings, and headers belong to the spec language, while `.md` rule bodies
  stay static templates.
- Prompt-cache stability: rules invariant across sessions and roles precede
  conditional ones, and `system`-scoped fragments precede `user`-scoped ones,
  so child-bundle commands never split `===== Rules =====` from `AGENTS.md`.
- Embedded rule boundary: the always-injected rule covers only in-session agent
  commands, never host pre-launch pipelines or flags; the full directive
  authoring reference is injected only on demand via a `rule` directive.

## Cross-File Invariants

- Command execution requires trust: every shell command from any bundle, root
  or external, runs only under a trusted digest, except bundles the user
  names explicitly on the CLI. A compiled `AGENTS.md` digest covers only its
  compiled block, so user edits outside it keep trust.
- Output is source-independent: `.context.bundle`, compiled `AGENTS.md`, and
  `-f` sources yield identical rule chains and cache layers.
- Repository boundary: `file` directives in specs never reach outside
  `.workdir`; explicit CLI `FILE` arguments stay unrestricted.
- Protocol decoupling: `docs/protocol.md` specifies only the wire format, with
  no CLI flags, environment variables, or directive syntax (those belong to
  `README.md`, `context -h`, and `agents/bundle.md`), and never embeds
  internals of downstream consumers or producers.
- Single-header build: the built single file must stay consistent with the
  `src/` modules; `build.py` enforces import and module-order rules.

## Package Independence & Compiled `AGENTS.md`

- Never hardcode an external rules package, or preload paths such as
  `.context/`, `lock.json`, `vendor/`, or `tasks/<ID>.bundle`, in `src/`;
  projects wire them through explicit specifiers, conditional `bundle`
  directives, or upstream pipes. `agents/` is the only scanned export
  directory.
- Compiled mode resolves packages strictly from its embedded block, without
  network or cache access; keep its format in sync with
  `docs/adr/0001-compiled-agents-md.md`.

## Verification

- `python3 build.py && python3 build.py --check`
- `python3 -m unittest discover -s tests`
