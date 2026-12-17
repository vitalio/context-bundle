### 🎯 [NEXT] F54: Remove redundant git branch -vv and git log --oneline -10 commands from --init template and .context.bundle

- Update `default_spec_template()` in `src/bundle.py` (`context --init`) to keep `cmd git status -sb` as the sole starter Git command and remove `cmd git branch -vv` and `cmd git log --oneline -10` (active branch, upstream tracking, and ahead/behind counts are already reported by `git status -sb`).
- Remove `cmd git branch -vv` and `cmd git log --oneline -10` from the root `.context.bundle` (keeping `cmd git status -sb`) and refresh its trust entry via `./context --trust`.
- Update `context --init` unit test assertions in `tests/test_trust.py` and `tests/test_bundle_spec.py` to verify that starter `.context.bundle` specs include `cmd git status -sb` and omit `cmd git branch -vv` and `cmd git log --oneline -10`.
- Rebuild the standalone `context` executable via `python3 build.py`.
- Acceptance criteria:
  - `default_spec_template()` in `src/bundle.py` and root `.context.bundle` include `cmd git status -sb` without `cmd git branch -vv` or `cmd git log --oneline -10`.
  - `python3 build.py && python3 build.py --check`, `python3 -m unittest discover -s tests`, and `./context --trust` pass cleanly.
