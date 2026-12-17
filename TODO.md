# 🔎 [REVIEW] B9: Eliminate dynamic late-import bridges across MODULE_ORDER layers in src/ — *eliminated dynamic late-import bridges across MODULE_ORDER layers in src/ and aligned mirrored unit tests*

- Bump: `PATCH`
- Replace all runtime `globals().get(...)` / `__import__(...)` late-import bridges across `src/` with static earlier-sibling `from src.<module> import ...` imports enforced by `build.py` (`strip_module_imports()` and `MODULE_ORDER`), keeping every `src/*.py` module cohesive and within the ~1000-line budget:
  - **`src/packages.py` (`_packages_rules_engine_fn`)**: eliminate dynamic resolution of `strip_if_blocks_and_lines`, `_parse_rule_directive_tokens`, and `builtin_vars` from `src/rules_engine.py` by placing shared low-level variable/token primitives in an earlier `MODULE_ORDER` layer or moving higher-level `--list` catalog inspection helpers after `rules_engine.py`.
  - **`src/trust.py` (`_trust_sibling_fn`)**: eliminate dynamic resolution of `_qualify_nested_target` from `src/bundle_spec.py` and spec-discovery / compiled-overlay helpers (`_resolve_spec_path`, `_default_spec_file`, `_compiled_block_of`, `_open_compiled_overlay`, `_close_compiled_overlay`) from `src/bundle.py` so `trust.py` and `cmd_trust()` import all dependencies statically from earlier `MODULE_ORDER` modules.
  - **`src/bundle_spec.py` (`_bundle_spec_run_cmd`)**: move `_run_spec_command` (and any minimal shared command-execution helpers) to an earlier `MODULE_ORDER` layer ahead of `bundle_spec.py` so subshell expansion and `bundle.py` share a single static import without runtime lookup wrappers.
- Update mirrored unit tests in `tests/` if any helper module locations or patch targets move.
- Acceptance criteria:
  - Zero `globals().get(...)` or `__import__(...)` sibling-bridge helpers remain anywhere in `src/`.
  - Every intra-package import in `src/` uses static top-level `from src.<earlier_module> import ...` validated by `build.py`, and no `src/*.py` or `tests/test_*.py` file exceeds its line-count budget.
  - `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass cleanly.
