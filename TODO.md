### 🔎 [REVIEW] F58: Make empty let values rebind and clear variables

> - **Note:** Empty let values rebind within the bundle and count as not passed at child bundle/rule boundaries; root empty let drops its own session value; docs and regression tests added

`let x=` with an empty literal or an empty `let x=$(...)` result currently leaves the previous binding in place without a warning, so `{{x}}` and `if x` keep the stale value (for example a resolver returning nothing leaves an outer path bound and a later `mount {{x}}` fails). The `if val:` guard in `_parse_spec_pass` and the `... and s` guard in the pre-pass simulation in `src/bundle_spec.py` drop empty values entirely; neither is documented.

Agreed semantics: inside a bundle an empty value is a full value; at the child boundary an empty value means "not passed".

- Bump: PATCH
- Decision: freezing children with empty values was rejected because existing bundles rely on an empty parent value meaning "not provided" (`let vcs_mode=` followed by `if !vcs_mode` computed defaults in todo-md adapters, and `let zon=$(z="{{zon}}"; [ -z "$z" ] && <fallback>)` resolvers in child bundles).

#### Affected files

- `src/bundle_spec.py` (`_parse_spec_pass` let handling, pre-pass `sim_vars` simulation)
- `README.md` (`let` and `inherited_vars` reference)
- `agents/bundle.md` (`let` directive reference)
- `tests/test_bundle_spec.py` and/or `tests/test_bundle.py`
- `context` (rebuilt single file)

#### Acceptance criteria

- `let x=` and an empty `let x=$(...)` rebind `x` to `""` in the current bundle in both passes: `{{x}}` renders empty, `if x` is false, `if !x` is true (e.g. `let x=/tmp/a`, `let x=`, `if x` / `else` selects the `else` branch).
- Empty values never claim `export` or session scope: the top-down first-non-empty-writer rule for `export` is preserved and the existing `empty_export` -> `claimed_by_writer2` test stays green; empty values emit no preamble headers.
- At the child boundary an empty local binding is treated as not passed, identical to an explicit `bundle child x=` or `rule ... x=` parameter: the child's `let x=<default>` and `{{x:def}}` apply, and an earlier non-empty value never leaks to the child through session variables (a root `let x=` clears its own earlier session write).
- `README.md` and `agents/bundle.md` state that an empty `let` value (literal or command substitution) clears the variable within the bundle and is treated as not passed by child bundles and rules, so their `let x=<default>` and `{{x:def}}` apply.
- Regression tests cover: empty rebind inside `if`, empty rebind at top level, condition after empty rebind, empty `$(...)` rebind (trusted), empty value not inherited by a child bundle and rule (child default applies, no stale value), and first-non-empty-writer `export` with an empty writer.
- `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.

---

### ⚪ [NEW] F57: Remove internal paths and names from the full history

Problem: earlier commits (messages, diffs, tags, or author data) contain absolute home-directory paths and names of internal tools or hosts that must not be published.

Outcome: the full history of every ref and tag contains no absolute home-directory paths and no names of internal tools or hosts; remaining commit content is unchanged apart from neutral replacements, and release tags still point to equivalent commits. The rewritten history needs explicit owner approval before any force-push.

Acceptance criteria:
- `git log --all -p --format="%an %ae %cn %ce%n%B"` and `git for-each-ref --format="%(contents)"` show no absolute home-directory paths and no internal tool or host names.
- Tags match the rewritten commits and the build still verifies.
