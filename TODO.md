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
