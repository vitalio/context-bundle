# 0001. Self-contained compiled `AGENTS.md`

## Context

Agents and standalone tools read `AGENTS.md`, while `context` needs network or
cache access to every package referenced by `.context.bundle`. Role-specific
rules (`if role=...`) are only known at bundle time, so a pre-rendered rule
list cannot serve every role.

## Decision

- Embed sources, not rendered output: `context --compile` stores the root spec
  verbatim and every reachable package `agents/*.md` and `agents/*.bundle`
  file, keyed by package slug, in one delimited block of `AGENTS.md`.
- At bundle time the embedded files are materialized into a temporary
  directory, and remote packages resolve strictly from it (missing packages
  fail). The engine itself (two-pass spec evaluation, Layer 1/Layer 2
  stratification, `let`/`export` precedence) runs unchanged, so compiled and
  `.context.bundle` outputs are identical.
- The reachability walk visits every `if`/`else` branch, and `{{name:default}}`
  placeholders in targets become wildcards over package item keys.
- Format: line-anchored HTML comment markers; rule bodies stay visible
  Markdown, while the spec and bundles live in HTML comments. Embedded lines
  that the parser would read as markers are rejected at compile time.
- Trust covers only the block bytes, so user-authored edits keep it.
  `--compile` carries trust over only from an already trusted source.
- The block header records the source name and `sha256`; a mismatch prints a
  stale-block warning.

## Rejected alternatives

- Flattening nested bundles into one spec: breaks lexical `let`/`export`
  scoping and precedence.
- Rendering rules at compile time: drops role branches inactive at compile
  time.
- Embedding whole packages: bloats `AGENTS.md` with unreachable rules.
- Trusting compiled output unconditionally: lets an untrusted cloned spec
  authorize its own shell commands.

## Consequences

- Block size grows with the number of reachable rules.
- URL targets and package files outside `agents/` cannot be embedded.
- Local repository files (`./...` bundles and rules, `file` directives) are
  still read at bundle time.
- Every `.context.bundle` change requires another `context --compile`.
