### 🔎 [REVIEW] F59: Isolated state directory and non-interactive trust check for embedding launchers

> - **Note:** CONTEXT_BUNDLE_STATE_DIR override and --trust --check mode with docs and tests

Problem: a launcher that ships a pinned copy of `context` next to its own code needs to keep that copy's trust store apart from the user's global `context` install. Today the state directory (`trusted.json`) can only be moved through `XDG_STATE_HOME`, which the launcher cannot change because bundle shell commands inherit it and derive their own state paths from it. The launcher also needs to detect an untrusted bundle before it starts a pipeline rather than relying on the mid-pipe failure.

Affected: `src/core.py` (`state_dir_path`, `trust_file_path`), `src/trust.py` (`cmd_trust`), `src/header.py` (environment help rows), `README.md` (command table, environment table, trust section), `tests/test_core.py`, `tests/test_trust.py`, rebuilt `context`.

Acceptance criteria:
1. `CONTEXT_BUNDLE_STATE_DIR` overrides the state directory with precedence `CONTEXT_BUNDLE_STATE_DIR` > `$XDG_STATE_HOME/context-bundle` > `~/.local/state/context-bundle`. Every consumer of the state directory (including `trusted.json`) uses it; empty or whitespace-only values count as unset; a relative path fails with an explicit error and non-zero exit only when the trust store is accessed. `XDG_STATE_HOME` passed to bundle commands stays unchanged, and `CONTEXT_BUNDLE_CACHE_DIR` behavior is unchanged.
2. `context --trust --check [DIR] [-C DIR] [-f FILE]` computes the same command-tree digest as `--trust` (including the compiled `AGENTS.md` overlay) and exits `0` when that digest is trusted or the spec has no shell commands, `1` when the spec is untrusted or modified, and `2` on usage errors or a missing spec. It prints nothing to stdout and a one-line reason to stderr, never prompts, never writes the trust store, and is mutually exclusive with `--revoke` and `--list`.
3. `context --trust --list` always prints the resolved `trusted.json` path to stderr; stdout keeps only `digest  path` lines.
4. `--help` and the README environment and command tables document `CONTEXT_BUNDLE_STATE_DIR` and the `--check` mode.
5. Tests cover the precedence, empty and relative values, `XDG_STATE_HOME` being ignored when the override is set, `--check` exit codes 0/1/2 with no store writes, exclusivity with `--revoke`/`--list`, and the `--list` path on stderr; `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.

- Bump: MINOR

---

### ⚪ [NEW] F57: Remove internal paths and names from the full history

Problem: earlier commits (messages, diffs, tags, or author data) contain absolute home-directory paths and names of internal tools or hosts that must not be published.

Outcome: the full history of every ref and tag contains no absolute home-directory paths and no names of internal tools or hosts; remaining commit content is unchanged apart from neutral replacements, and release tags still point to equivalent commits. The rewritten history needs explicit owner approval before any force-push.

Acceptance criteria:
- `git log --all -p --format="%an %ae %cn %ce%n%B"` and `git for-each-ref --format="%(contents)"` show no absolute home-directory paths and no internal tool or host names.
- Tags match the rewritten commits and the build still verifies.
