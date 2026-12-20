### 🔎 [REVIEW] B10: Read file:// URLs directly from disk without URL caching and prune stale cache directories

> - **Note:** Read file:// URLs directly from disk without URL cache writes; prune legacy file:// entries, orphaned .origin files, and empty cache subdirectories.

- Bump: `PATCH`
- Fix local `file://` URL handling and cache directory hygiene in `src/packages.py`:
  - **Direct `file://` resolution without `<cache_dir>/urls/` writes (`_fetch_url_file()`)**:
    - Resolve `file://` URLs directly to their local `Path` via `urllib.parse.urlsplit()` and `urllib.request.url2pathname()` (accepting empty or `localhost` netloc, failing explicitly via `SystemExit` with `failed to fetch '<url>': ...` when the netloc is unsupported or the target file does not exist) and return that local `Path` without writing `<slug>` or `<slug>.origin` files under `<cache_dir>/urls/`.
    - Keep `file://` classified as `"__url__"` in `_parse_target_spec()` (`src/rules_engine.py`) and `_URL_PREFIXES` (`src/compile.py`) so relative nested URL resolution (`base_url`), external bundle trust boundaries, and `--compile` rejection continue to work unchanged while on-disk edits take effect immediately without `--refresh`.
  - **Legacy `file://` URL cache pruning and empty-directory cleanup (`cmd_update_cache()`, `_ensure_remote_package()`)**:
    - In `cmd_update_cache()`, when a cached entry in `<cache_dir>/urls/` has a `.origin` URL starting with `file://` (or an orphaned `.origin` file without its payload file), unlink the cached file and `.origin` file instead of calling `_download_url_text()`, print `url <url>: pruned local file:// cache entry`, and count the cleanup under `updated` so deleted local `file://` targets never fail `--update-cache`.
    - In `_ensure_remote_package()`, clean up any newly created empty `<cache_dir>/packages/...` target and empty ancestor directories under `<cache_dir>/packages` when `git clone` fails (preserving non-empty owner directories), and prune empty leftover subdirectories under `<cache_dir>/packages` and `<cache_dir>/urls` during `cmd_update_cache()`.
- Sync `README.md` (`Caching` section) to note that `<cache_dir>/urls` stores remote `http(s)://` URL files while `file://` URLs read directly from the local filesystem.
- Update `test_update_cache_refreshes_url_files` in `tests/test_packages.py` to use a local loopback `http.server.HTTPServer` instead of `Path.as_uri()`, and add regression tests covering direct `file://` reads without `<cache_dir>/urls/` writes, immediate on-disk update visibility, missing-file error reporting, legacy `file://` cache pruning on `--update-cache` after target deletion, and empty directory cleanup after failed `git clone` and `--update-cache`.
