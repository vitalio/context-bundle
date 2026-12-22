### 🔎 [REVIEW] B12: Render symlinks in context --tree without traversing targets

> - **Note:** Render file, directory, and broken symlinks in context --tree without traversing or reading targets

`_collect_repo_files()` in `src/tree.py` filters `os.lstat()` entries with `stat.S_ISREG(st.st_mode)` in both the `git ls-files` path and the `os.walk()` fallback path, dropping file and broken symlinks (`stat.S_ISLNK`), while directory symlinks in `os.walk()` land in `dirnames`, are not traversed under `followlinks=False`, and produce no tree nodes.

#### Scope
- **Symlink discovery (`src/tree.py`, `_collect_repo_files()`):**
  - In the `git ls-files --cached --others --exclude-standard` branch, collect entries where `os.lstat()` reports `stat.S_ISREG(st.st_mode)` or `stat.S_ISLNK(st.st_mode)` (keeping `_is_under_excluded()` ahead of collection so `-x <dir_link>` renders `<dir_link>/ (excluded)` without a duplicate leaf line).
  - In the `os.walk()` fallback branch, check `dirnames` against `_TREE_SKIP_DIRS`, `excluded_set` (recording `found_excluded` and skipping on match), and `os.lstat()` before recursing: when a `dirnames` entry is a symlink (`stat.S_ISLNK`), do not append it to `kept_dirs` (never recurse into symlinked directories) and instead collect it as a leaf entry unless matched by `_matches_ignore(..., is_dir=True)`. In `filenames`, collect `stat.S_ISREG` and `stat.S_ISLNK` entries not matched by `_matches_ignore(..., is_dir=False)`.
- **Safe metadata & tree rendering (`src/tree.py`, `build_repo_tree()`):**
  - Inspect symlinks via `os.lstat()` and `os.readlink()` without opening target file contents (avoiding reads outside the repository or blocking on FIFOs/devices), and check `os.stat()` only to detect dangling targets (`OSError`).
  - Render symlinks as `<name> -> <target>` (without `(0L)` or byte tags), or `<name> -> <target> (broken)` when `os.stat()` fails.
  - Count symlinks as leaf entries for directory counts, `AGENTS.md` pinning (`dirs_with_agents`), Stage 1/3 collapsing, and Stage 2 truncation while contributing `0` lines and `0` bytes to directory and `# Total:` summaries.
- **Docs, tests & build (`tests/test_tree.py`, `README.md`, `build.py`, `context`):**
  - Add unit tests in `tests/test_tree.py` (`TestTree`) covering tracked/untracked file symlinks, directory symlinks (verifying non-traversal of external/cyclic targets), broken symlinks, `AGENTS.md` symlinks (pinning and ignore preservation), `-x` exclusion of a symlinked directory, and `git ls-files` vs `os.walk()` parity.
  - Document `<name> -> <target>` symlink rendering under `--tree` in `README.md` and rebuild `context` via `python3 build.py && python3 build.py --check`.

#### Acceptance Criteria
- File, directory, and broken symlinks render as `<name> -> <target>` (with ` (broken)` when dangling) in both Git and non-Git (`os.walk()`) modes without traversing into symlinked directories or reading symlink target contents.
- Symlinked `AGENTS.md` pins first in its directory, survives `.gitignore`/`.cvsignore` rules, and marks collapsed ancestor summaries with `, AGENTS.md`.
- `-x <dir_link>` renders `<dir_link>/ (excluded)` once without a duplicate `<dir_link> -> <target>` entry.
- Symlinks participate in `--max-lines` and `--max-tokens` budgets without adding target line/byte counts to `# Total:`.
- `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.
