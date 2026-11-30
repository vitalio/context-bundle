# `context-bundle` (`context`) — Project-Specific Agent Rules

Universal workflow, language, Git, SemVer, Python CLI, and single-file build
rules are loaded via `.context.bundle`.

## Architecture & Module Boundaries

- `src/header.py` — shared standard library imports, version and protocol
  constants (`SPEC_FILE_NAME`, `AGENTS_MD_NAME`, `PRODUCER_NAME`,
  `EMBEDDED_RULE_ID`, `COMPILED_FORMAT_VERSION`), and table-driven help data
  (`HELP_USAGE`, `HELP_SECTIONS`, `HELP_*` widths).
- `src/core.py` — `prog_name()`, XDG cache/state/trust paths, `usage_text()`
  help rendering with one shared description column, and
  `embedded_rule_text()`.
- `src/tree.py` — `context --tree` token-budgeted repository tree (VCS-ignore
  pruning, `AGENTS.md` pinning, deep-directory collapsing).
- `src/rules_engine.py` — `.bundle` AST and `if` evaluation, package and target
  resolution (`<owner>/<repo>[@ref][:item]`, `./path`, URL), rule rendering,
  and the strict package overlay (`set_package_overlay()`) for compiled mode.
- `src/agents_md.py` — pure compiled-block format: find, parse, render,
  replace, strip, and digest the `<!-- context:compiled v1 -->` block and
  materialize its package files; no CLI or trust logic.
- `src/includes.py` — `file` expansion (globs, slices, repository-root
  boundary), `read_span()` (drops the compiled block from `AGENTS.md`), and
  range-aware span merging.
- `src/upstream.py` — parses piped `context-bundle-protocol` v1 stdin into
  `PipedInput` (`Bundle-Workdir` with legacy `Workdir` fallback, `Bundle-Mount`
  filtering, unconditional non-`Bundle-*` producer namespacing, 4 fragment kinds).
- `src/bundle.py` — bundle source selection (`-f`, compiled `AGENTS.md`,
  `.context.bundle`), two-pass spec evaluation (root-only `workdir`/`mount`,
  mutable intra-bundle `let` rebinding), Layer 1/Layer 2 rule stratification,
  `trusted.json` trust, and bundle assembly to `stdout`.
- `src/compile.py` — `context --compile`: reachability walk over every `if`
  branch and atomic `AGENTS.md` block replacement.
- `src/cli.py` — argument routing, `--update`, and `--uninstall`.
- `agents/context.md` — embedded rule (`vitalio/context-bundle:context`)
  inlined by `build.py` as `EMBEDDED_RULE_CONTEXT` (~8 lines); strictly scoped
  to in-session agent commands (`{cmd:context} --tree`, `--list`, `-h`) without
  host pre-launch bundle assembly pipelines, `--trust`, or `--compile` flags.
- `tests/` — offline suite mirroring `src/` (`tests/test_<module>.py`) with
  shared fixtures in `tests/helpers.py`.

## Cross-File Invariants

- Standalone modules: each `src/` module imports its own standard library names
  and siblings via `from src.<module> import ...`; `build.py` strips them and
  fails unless every stdlib import is also in `src/header.py` and every sibling
  comes earlier in `MODULE_ORDER`.
- Every `cmd`, `let x=$(...)`, and `file $(...)` (including `context --tree`)
  requires a trusted `(realpath, sha256)` command-tree digest; for a compiled
  `AGENTS.md` the digest covers only the compiled block.
- The root chain label is always `.context.bundle` (also for compiled and `-f`
  sources), so rule chains and prompt-cache layers match across sources.
- Rule `.md` bodies are static Markdown: only `# Description:` stripping and
  `{name:default}` substitution apply; `if` belongs to `.bundle` specs.
- The output protocol (`Bundle-*` headers including `Bundle-Workdir` and
  `Bundle-Mount`, `.var` engine builtins, root `workdir`/`mount` directives,
  fragment markers, `--plain`, piped merging) is specified in
  `docs/protocol.md`, `context -h`, and `README.md`; never hardcode `run-block`
  internals.

## Package Independence & Compiled `AGENTS.md`

- Never hardcode an external rules package (such as `vitalio/agents-rules`) in
  `src/`; root `bundle`/`rule` directives need an explicit package specifier,
  URL, or local path, and `agents/` is the only scanned export directory.
- Compiled mode resolves remote packages strictly from the embedded block
  (missing packages fail, nothing is fetched); keep the format in sync with
  `docs/adr/0001-compiled-agents-md.md`.
- Do not hardcode preload paths (`.context/`, `lock.json`, `vendor/`,
  `tasks/<ID>.bundle`); projects wire them through conditional `bundle`
  directives or upstream pipes.

## Verification

- `python3 build.py && python3 build.py --check`
- `python3 -m unittest discover -s tests`
