# 🔎 [REVIEW] B7: Fix nested if/elif/else condition traces, remove dead bundle evaluator and legacy shims — *Fixed nested if/elif/else condition traces and Layer-1 invariance, pruned dead bundle evaluator and legacy trust shim, and unified shell-template extraction*

- Bump: `PATCH`
- Fix nested `if`/`elif`/`else` condition tracing and Layer-1 invariance checks, and remove dead/duplicated code in `src/rules_engine.py` and `src/bundle.py`:
  - **Accurate `if`/`elif`/`else` branch condition tracing & Layer-1 invariance (`src/rules_engine.py`, `src/bundle.py`)**:
    - Add a condition negation helper in `src/rules_engine.py` that negates condition clauses (`k=v1|v2` <-> `k!=v1|v2`, `k` <-> `!k`, and De Morgan conjunction across `or` clauses) into valid condition syntax.
    - In `_parse_spec_pass()` (`src/bundle.py:989-1000`), push the effective branch condition (negated prior branch conditions joined with `" and "`, plus `b_cond` for `elif`) onto `cond_stack` for both `elif` and `else` branches so `_cond_is_invariant()` checks all upstream branch variables and `-v`/`--verbose` provenance headers (`# [if <cond> rule ...]`) reflect the true active branch condition instead of positive failed `if` conditions.
    - In `strip_if_blocks_and_lines()` (`src/rules_engine.py:312-328`) and `_write_catalog_section()` (`src/rules_engine.py:1657-1664`), keep top-level single-depth `if <cond>`, `elif <cond>`, and `else` labels in `context --list`, while joining nested conditions (depth > 1) using negated prior branch conditions so `--list` never emits ungrammatical `"if ... and elif ..."` or `"if else and ..."` strings.
  - **Dead code & duplicate helper removal (`src/rules_engine.py`, `src/bundle.py`, `tests/`)**:
    - Remove the unused 165-line `if kind == "bundle":` branch from `collect_directive_items()` (`src/rules_engine.py:1273-1436`), and update direct unit test calls in `tests/test_bundle.py` and `tests/test_rules_engine.py` to test bundle evaluation via `parse_spec()` / `build_bundle()`.
    - Remove the legacy nested `{"trusted": {"/path": {"sha256": "..."}}}` compatibility shim from `_load_trusted_store()` (`src/bundle.py:421-430`).
    - Deduplicate directive shell-template extraction across `_extract_directive_shell_template()` (`src/bundle.py:211-237`), `_static_inspect_root_trust_ast()` (`src/bundle.py:768-799`), and `exec_nodes()` (`src/bundle.py:1021-1164`) so all three share `_extract_directive_shell_template()`.
- Acceptance criteria:
  - `context --list` and `context -v` emit grammatical, accurate branch conditions for nested `if`/`elif`/`else` blocks, and `_cond_is_invariant()` classifies `elif` branches after non-invariant `if` conditions as Layer 2.
  - `collect_directive_items()` handles only `"rule"` directives, `_load_trusted_store()` reads only the flat `{path: sha256}` schema, and shell-template extraction is defined in one canonical helper.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.

# 🎯 [NEXT] B8: Split monolithic src/bundle.py and src/rules_engine.py along architectural layers and align test suite

- Depends on: B7
- Bump: `PATCH`
- Split oversized `src/rules_engine.py`, `src/bundle.py`, `tests/test_rules_engine.py`, and `tests/test_bundle.py` into cohesive layered modules and align the test suite with `vitalio/agents-rules:lang/python` and `core/testing`:
  - **Modularize `src/rules_engine.py` and `src/bundle.py` (`src/`, `build.py`)**:
    - Extract package discovery, local/remote git package caching, URL fetching, `--update-cache` (`cmd_update_cache`), and `--list` catalog rendering (`_write_catalog_section`, `cmd_list_rules`) from `src/rules_engine.py` into `src/packages.py`, keeping builtin/env vars, `.bundle` condition & AST parsing, target specifier resolution, invariance checks, and `collect_directive_items()` in `src/rules_engine.py`.
    - Extract command-tree trust snapshot hashing, `trusted.json` persistence, `/dev/tty` trust prompting, and `cmd_trust()` from `src/bundle.py` into `src/trust.py`.
    - Extract two-pass `.bundle` spec evaluation (`_eval_dynamic_expr`, `_split_file_items`, `_qualify_nested_target`, `_static_inspect_root_trust_ast`, `_parse_spec_pass`, `parse_spec`) from `src/bundle.py` into `src/bundle_spec.py`, keeping spec templates (`cmd_init`), subprocess execution (`_run_spec_command`), compiled overlay selection, stream assembly (`build_bundle`, `_assemble_bundle`), and `cmd_bundle()` in `src/bundle.py`.
    - Update `MODULE_ORDER` in `build.py` to `["header.py", "core.py", "tree.py", "packages.py", "rules_engine.py", "agents_md.py", "includes.py", "upstream.py", "trust.py", "bundle_spec.py", "bundle.py", "compile.py", "cli.py"]`.
  - **Mirrored test modules & Python test hygiene (`tests/`, `src/header.py`)**:
    - Split `tests/test_rules_engine.py` and `tests/test_bundle.py` into mirrored test files matching `src/` (`tests/test_packages.py`, `tests/test_rules_engine.py`, `tests/test_trust.py`, `tests/test_bundle_spec.py`, `tests/test_bundle.py`) so every `src/<module>.py` (except `header.py`) has a corresponding `tests/test_<module>.py` and no `src/` or `tests/` module exceeds ~1,100 lines.
    - Update `TestStandaloneModules.test_every_src_module_imports_standalone` in `tests/test_core.py` to dynamically import every module in `build.MODULE_ORDER` (excluding `header.py`).
    - In `tests/helpers.py`, override `unittest.case.safe_repr = lambda obj, short=True: unittest.util.safe_repr(obj, short=short)` and seed `_seed_offline_rules_pkg` once per test class in `setUpClass()` with `shutil.copytree(..., symlinks=True)` in `setUp()`.
    - Add `from __future__ import annotations` to `tests/test_upstream.py` (which uses `str | None` on line 212) and remove unnecessary `from __future__ import annotations` from `src/header.py` and test files that do not use `X | Y` or forward references.
    - In `tests/test_cli.py`, replace redundant subprocess spawns for `-h`/`--help`/`--version` and `build.py` checks with in-process `cli.main(...)` / `build.main(...)` calls, keeping a single process-boundary smoke test.
- Acceptance criteria:
  - Every `src/<module>.py` (except `header.py`) has a mirrored `tests/test_<module>.py`, dynamically verified by `TestStandaloneModules`, and no `src/` or `tests/` file exceeds ~1,100 lines.
  - `tests/helpers.py` sets `safe_repr` `short=True` and reuses a class-level offline rules template, annotation imports match Python 3.9/3.10+ rules, and `tests/test_cli.py` runs help/version checks in-process.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.
