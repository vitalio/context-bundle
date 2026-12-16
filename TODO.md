# ⚪ [NEW] D2: Eliminate dynamic late-import bridges across MODULE_ORDER layers in src/

- Problem: Several newly split lower-order modules invoke functions defined in later `MODULE_ORDER` siblings through runtime `globals().get(...)` / `__import__` wrappers rather than static earlier-sibling `from src.<module> import ...` imports documented in `AGENTS.md`.
- Evidence:
  - `src/packages.py` (`_packages_rules_engine_fn`) dynamically resolves `strip_if_blocks_and_lines`, `_parse_rule_directive_tokens`, and `builtin_vars` from `src/rules_engine.py`.
  - `src/trust.py` (`_trust_sibling_fn`) dynamically resolves `_qualify_nested_target` from `src/bundle_spec.py` and `_resolve_spec_path`, `_default_spec_file`, `_compiled_block_of`, `_open_compiled_overlay`, and `_close_compiled_overlay` from `src/bundle.py`.
  - `src/bundle_spec.py` (`_bundle_spec_run_cmd`) dynamically resolves `_run_spec_command` from `src/bundle.py`.
- Impact: Bypasses `build.py`'s static `strip_module_imports()` topological `MODULE_ORDER` enforcement, hides cross-layer symbol renames or signature drift until runtime call paths execute, and splits mock patch targets between modular `src.*` imports and the assembled single-file `context` script.
