### 🔎 [REVIEW] F55: Add system/user fragment scope markers, directive scope options, and system-first stream ordering

> - **Note:** Added system/user fragment scope markers, directive scope options, and system-first stream ordering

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
