### 🔎 [REVIEW] B14: Exit quietly with status 141 when stdout is closed early

> - **Note:** Script entry exits 141 with empty stderr on BrokenPipeError for both write and flush paths; subprocess tests cover closed pipe and /dev/full

Problem: Python ignores SIGPIPE, so EPIPE on stdout surfaces as an exception with no handler in `src/cli.py`. Output larger than the pipe buffer fails inside `sys.stdout.write(body)` in `cmd_bundle` (`src/bundle.py`) with a `BrokenPipeError` traceback and status 1; small output fails during the final interpreter flush with `Exception ignored ... BrokenPipeError` and status 120 (reproduced with `context --tree | true`). The traceback hides the real error from the reader.

Outcome: when stdout is closed early, `context` stops writing, prints nothing to stderr, and exits with status 141 (128 + SIGPIPE, as standard tools do). The `__main__` entry in `src/cli.py` wraps `main()` and an explicit `sys.stdout.flush()` in one `except BrokenPipeError` handler, then redirects fd 1 to `/dev/null` so the exit-time flush stays silent; `main()` itself is unchanged for in-process tests. Only `BrokenPipeError` is handled; SIGPIPE stays ignored so network writes keep clear errors.

Affected: `src/cli.py`, rebuilt `context`, `tests/test_cli.py`.

Acceptance criteria:
- With stdout closed before or during writing, `context` exits with status 141 and empty stderr, both for small output (`-h`, flush path) and for output larger than 64 KiB (write path).
- A normal pipe into a full reader is unchanged.
- Other stdout write errors (for example `> /dev/full`) still exit non-zero.
- A test in `tests/test_cli.py` runs a real subprocess (`subprocess.Popen`, not the in-process `_run`) whose stdout pipe read end is closed before start, covering both cases deterministically.
- `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.

- Bump: PATCH

---

### ⚪ [NEW] F57: Remove internal paths and names from the full history

Problem: earlier commits (messages, diffs, tags, or author data) contain absolute home-directory paths and names of internal tools or hosts that must not be published.

Outcome: the full history of every ref and tag contains no absolute home-directory paths and no names of internal tools or hosts; remaining commit content is unchanged apart from neutral replacements, and release tags still point to equivalent commits. The rewritten history needs explicit owner approval before any force-push.

Acceptance criteria:
- `git log --all -p --format="%an %ae %cn %ce%n%B"` and `git for-each-ref --format="%(contents)"` show no absolute home-directory paths and no internal tool or host names.
- Tags match the rewritten commits and the build still verifies.
