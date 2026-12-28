### 🎯 [NEXT] F58: Make empty let values rebind and clear variables

`let x=` with an empty literal or an empty `let x=$(...)` result currently leaves the previous binding in place without a warning, so `{{x}}` and `if x` keep the stale value (for example a resolver returning nothing leaves an outer path bound and a later `mount {{x}}` fails). The `if val:` guard in `_parse_spec_pass` and the `... and s` guard in the pre-pass simulation in `src/bundle_spec.py` drop empty values entirely; neither is documented.

Agreed semantics: an empty value is a full value.

- Bump: PATCH

#### Affected files

- `src/bundle_spec.py` (`_parse_spec_pass` let handling, pre-pass `sim_vars` simulation)
- `README.md` (`let` and `inherited_vars` reference)
- `agents/bundle.md` (`let` directive reference)
- `tests/test_bundle_spec.py` and/or `tests/test_bundle.py`
- `context` (rebuilt single file)

#### Acceptance criteria

- `let x=` and an empty `let x=$(...)` rebind `x` to `""` in the current bundle in both passes: `{{x}}` renders empty, `if x` is false, `if !x` is true (e.g. `let x=/tmp/a`, `let x=`, `if x` / `else` selects the `else` branch).
- Empty values never claim `export` or session scope: the top-down first-non-empty-writer rule for `export` is preserved and the existing `empty_export` -> `claimed_by_writer2` test stays green; empty values emit no preamble headers.
- An empty local binding is passed to child `bundle` and `rule` invocations as a regular inherited value, freezing the child's `let x=<default>` and rendering `{{x:def}}` as empty, identical to an explicit `bundle child x=` parameter.
- `README.md` and `agents/bundle.md` state that an empty `let` value (literal or command substitution) clears the variable, is inherited by child bundles, and overrides their `let x=<default>` and `{{x:def}}`.
- Regression tests cover: empty rebind inside `if`, empty rebind at top level, condition after empty rebind, empty `$(...)` rebind (trusted), empty value inherited by a child bundle, and first-non-empty-writer `export` with an empty writer.
- `python3 build.py && python3 build.py --check` and `python3 -m unittest discover -s tests` pass.

---

### ⚪ [NEW] F57: Remove internal paths and names from the full history

Problem: earlier commits (messages, diffs, tags, or author data) contain absolute home-directory paths and names of internal tools or hosts that must not be published.

Outcome: the full history of every ref and tag contains no absolute home-directory paths and no names of internal tools or hosts; remaining commit content is unchanged apart from neutral replacements, and release tags still point to equivalent commits. The rewritten history needs explicit owner approval before any force-push.

Acceptance criteria:
- `git log --all -p --format="%an %ae %cn %ce%n%B"` and `git for-each-ref --format="%(contents)"` show no absolute home-directory paths and no internal tool or host names.
- Tags match the rewritten commits and the build still verifies.
