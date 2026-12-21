### 🎯 [NEXT] B11: Isolate sys.stdin in direct main() TTY progress test on FIFO CI runners

- Bump: `PATCH` (`0.34.2`, publishing a current GitHub Release with `context`, `install.sh`, and `LICENSE` assets after skipped `v0.31.2..v0.34.1` tag runs).
- Fix `test_cmd_tty_progress_indicator_and_missing_dev_tty_fallback` in `tests/test_trust.py`:
  - Patch `sys.stdin` with `_TtyStringIO("")` around the direct in-process `mod.main([])` invocation (`tests/test_trust.py:933-939`), matching `_run_in_process()` in `tests/helpers.py:168`, so headless CI runners that attach an empty closed FIFO pipe (`S_ISFIFO`) to file descriptor `0` do not trigger the `not piped_raw.strip() and _stdin_is_fifo()` exit-code `2` guard in `cmd_bundle()` (`src/bundle.py:794-801`).
  - Add an explicit unit test covering `cmd_bundle()` / `mod.main([])` with `_TtyStringIO("")` on `sys.stdin` (exit `0`) versus an empty FIFO pipe on `sys.stdin` (exit `2` with `empty piped input on stdin` diagnostic on `stderr`).
- Acceptance criteria:
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass both in an interactive terminal and when file descriptor `0` of the test runner is an empty closed FIFO pipe.
  - After pushing the release commit and annotated `v0.34.2` tag, verify via `gh` (when available) that both `ubuntu-latest` and `macos-latest` jobs in `.github/workflows/ci.yml` succeed and the `v0.34.2` GitHub Release is published.
