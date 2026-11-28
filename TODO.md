# 🎯 [NEXT] F35: Compile self-contained AGENTS.md (--compile) and load compiled context with -f/--file override

- Depends on: F36 -> F34
- Depends on: F39, D1 -> F44 -> F45
- Bump: `MINOR`
- Add `context --compile [-f SPEC] [-C DIR]` and `-f, --file FILE` source selection across `src/cli.py`, `src/bundle.py`, `src/includes.py`, and `src/header.py`:
  - `context --compile [-f SPEC] [-C DIR]`: compile `.context.bundle` (or `SPEC`) into an in-place delimited `<!-- context:compiled ... -->...<!-- /context:compiled -->` block in `AGENTS.md`, preserving all user-authored project instructions outside the block across repeated compilations and recording trust for the compiled spec in `trusted.json`.
  - Self-contained compiled block: embed both Layer 1 invariant rules and conditional Layer 2 rules (`if role=...`) together with variable/command/file directives inside the compiled block so `AGENTS.md` works both as clean readable Markdown for standalone tools and as a zero-dependency offline bundle source for `context`.
  - Source resolution & `-f, --file FILE` override: in `build_bundle()` / `cmd_bundle()`, auto-select the compiled block in `AGENTS.md` when present in `Workdir` (without reading `.context.bundle` or querying external packages), falling back to `.context.bundle` otherwise; allow `-f, --file FILE` to explicitly force `.context.bundle`, `AGENTS.md`, or any custom bundle file path.
  - Deduplicated `file AGENTS.md` expansion: in `read_span()` (`src/includes.py`), strip any `<!-- context:compiled ... -->...<!-- /context:compiled -->` block when reading `AGENTS.md` so `===== $ cat AGENTS.md =====` emits only the user-authored project section (and omits the span if the remaining user section is empty) in both compiled and `.context.bundle` modes.
  - Document `--compile` and `-f, --file FILE` in `src/header.py` (`--help`), `README.md`, and `AGENTS.md`, add unit tests in `tests/test_bundle.py`, `tests/test_includes.py`, and `tests/test_cli.py`, and rebuild `./context` via `python3 build.py`.

- Compact `AGENTS.md` while documenting the implemented `--compile` and `-f/--file` behavior: keep module entries under `Architecture & Module Boundaries` to concise 1-3 line boundary summaries (trimming the 24-line pass-by-pass / private-helper narrative in `src/bundle.py` and algorithmic notes in `src/tree.py`) and deduplicate `Bundle Output Protocol` against `context -h` and `README.md`.
