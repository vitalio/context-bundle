### 🔎 [REVIEW] B11: Isolate sys.stdin in direct main() TTY progress test on FIFO CI runners

> - **Note:** Isolated sys.stdin with _TtyStringIO in direct main() TTY progress test and added in-process TTY vs empty FIFO stdin unit tests

- Bump: `PATCH`
- Fix `test_cmd_tty_progress_indicator_and_missing_dev_tty_fallback` in `tests/test_trust.py`:
  - Patch `sys.stdin` with `_TtyStringIO("")` around the direct in-process `mod.main([])` invocation (`tests/test_trust.py:933-939`), matching `_run_in_process()` in `tests/helpers.py:168`, so headless CI runners that attach an empty closed FIFO pipe (`S_ISFIFO`) to file descriptor `0` do not trigger the `not piped_raw.strip() and _stdin_is_fifo()` exit-code `2` guard in `cmd_bundle()` (`src/bundle.py:794-801`).
  - Add an explicit unit test covering `cmd_bundle()` / `mod.main([])` with `_TtyStringIO("")` on `sys.stdin` (exit `0`) versus an empty FIFO pipe on `sys.stdin` (exit `2` with `empty piped input on stdin` diagnostic on `stderr`).
- Acceptance criteria:
  - `bash -n install.sh`, `python3 build.py && python3 build.py --check`, and `python3 -m unittest discover -s tests` pass both in an interactive terminal and when file descriptor `0` of the test runner is an empty closed FIFO pipe.
