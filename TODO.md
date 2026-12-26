### ⚪ [NEW] L3: Review AGENTS.md: remove implementation details

AGENTS.md has grown implementation details (source file and module names, function and class names, per-module responsibilities, step-by-step behavior). They go stale on refactors and duplicate code, README and help text.

Required:
- Keep only product and architectural philosophy, cross-file invariants, negative constraints, component boundaries, and verification commands.
- Remove names of source files, modules, functions, classes and private helpers, per-module responsibilities and algorithm walk-throughs. Where the rationale is still needed, move it into a docs/adr record (context, decision, rejected alternatives, consequences) or into code docstrings; do not lose invariants.
- A statement stays only if it remains true after any internal refactor that keeps behavior.

Acceptance criteria:
- AGENTS.md has no source file, module, function or class names outside the verification commands.
- Every moved detail exists in an ADR or docstring; README and help text unchanged unless they referenced the removed text.
- The repository verification commands and todo --check pass.
