# `context-bundle-protocol` v1 Specification

`context-bundle-protocol` v1 (`Bundle-Protocol: 1`) defines the text-stream
wire format, three-tier header taxonomy, single-line preamble grammar, producer
header namespacing on piped `stdin`, and typed fragment markers exchanged
between upstream producers (such as `todo`), `context`
(`vitalio/context-bundle`), and downstream consumers (such as `run`).

## 1. Stream Layout & Single-Line Preamble Grammar

A protocol stream on `stdout` / `stdin` consists of:

1. **Preamble header block:** One or more single-line `<Key>: <Value>` lines at
   the start of the stream, terminated by a blank line (`\n\n`, or EOF when the
   body is empty):
   - `<Key>` matches `[A-Za-z][A-Za-z0-9_.-]*`.
   - `<Value>` is a single-line UTF-8 string without `\r`, `\n`, or `\0`
     characters (outgoing header values collapse any `\r`, `\n`, or `\0` into
     single spaces).
   - **Fail-fast preamble validation on `stdin`:** If the leading header lines
     contain any `Bundle-*` header (identifying the stream as a
     `context-bundle-protocol` stream) and the preamble is interrupted by a
     non-empty line that does not match `<Key>: <Value>` before the terminating
     blank line (`\n\n`), or if any preamble line contains `\r` or `\0`, the
     consumer fails fast with a non-zero exit status and a clear diagnostic on
     `stderr` (`malformed header line in protocol preamble on stdin: ...`).
2. **Body sections (system-first stream ordering):** Every body fragment
   carries `"scope": "system" | "user"`, and the assembled stream strictly
   emits all `"system"`-scoped fragments ahead of all `"user"`-scoped
   fragments:
   - **`"system"` partition:** `===== Rules =====` (deduplicated and
     stratified rule fragments, always `"scope": "system"`), followed by any
     `"scope": "system"` `file` spans (`cat <file>` or
     `sed -n 'START,ENDp' <file>`), `cmd` outputs (`===== $ <command> =====`),
     and `prompt` sections (`===== Prompt =====`) in declaration order.
   - **`"user"` partition:** `"scope": "user"` `cmd` outputs and `file` spans
     in declaration order, followed by `"scope": "user"` `===== Prompt =====`
     fragments and task descriptions.

## 2. Three-Tier Header Taxonomy & `Bundle-*` System Headers

Preamble headers are partitioned into three tiers. All `Bundle-*` headers
(case-insensitive) are reserved system headers:

| Tier | Header | Direction | Description |
| :--- | :--- | :--- | :--- |
| **1. Transport** | `Bundle-Protocol: 1` | Output / Input | Protocol version identifier (`1`). |
| **1. Transport** | `Bundle-Name: <owner>/<repo>` | Output / Input | Canonical producer identifier for the stage (for example `vitalio/todo-md`, `vitalio/context-bundle`). |
| **1. Transport** | `Bundle-Command: <cmd> [\| <cmd> ...]` | Output / Input | Command line that produced the stream; chained with ` \| ` across pipeline stages. |
| **1. Transport** | `Bundle-Boundary: <nonce>` | Output / Input | Per-run 32-hex-character token keying `<!-- bundle:<nonce>:part ... -->` and `<!-- bundle:<nonce>:end -->` markers. |
| **2. Root System** | `Bundle-Workdir: <abs_path>` | Output / Input | Canonical resolved target working directory. On `stdin`, `Bundle-Workdir` sets the initial working directory when not overridden by the consumer or root bundle. |
| **2. Root System** | `Bundle-Mount: <abs_1>, <abs_2>, ...` | Output only | Comma-space-separated list of deduplicated canonical resolved absolute paths mounted for the session. Omitted when no mounts are configured. |
| **2. Root System** | `Bundle-Pre-Run: <shell_cmd>` | Output only | Optional root-configured shell command executed by the downstream runner before each command block. |
| **2. Root System** | `Bundle-Post-Run: <shell_cmd>` | Output only | Optional root-configured shell filter command piped on the combined output of each downstream command block. |
| **3. Context** | `<Key>: <Value>` | Output / Input | Non-`Bundle-*` metadata headers (`Role`, `Task`, `Title`, `Status`, custom keys) normalized to `Title-Kebab-Case`. |

## 3. Producer Header Namespacing on Piped `stdin`

When piped `stdin` begins with a valid `<Key>: <Value>` preamble:

- **Recognized incoming `Bundle-*` headers:** Only the four Tier 1 transport
  headers (`Bundle-Protocol`, `Bundle-Name`, `Bundle-Command`,
  `Bundle-Boundary`) plus `Bundle-Workdir` are accepted from piped `stdin`. All
  `Output only` Tier 2 `Bundle-*` headers (`Bundle-Mount`, `Bundle-Pre-Run`,
  `Bundle-Post-Run`, or any other `Bundle-*` header) from upstream producers
  are ignored with a warning on `stderr` so root system headers remain strictly
  controlled by the root bundle.
- **Unprefixed `Workdir:` as a Tier 3 context header:** Unprefixed `Workdir:`
  on `stdin` is never intercepted as the target working directory and is never
  emitted as an unprefixed system header; it is treated strictly as a normal
  Tier 3 context header namespaced under the active producer.
- **Producer identification (`Bundle-Name`):** `Bundle-Name: <owner>/<repo>`
  (or `<producer>`) sets the active producer for subsequent non-`Bundle-*`
  context headers in the preamble. Producer identifiers are normalized to
  lowercase with `/` replaced by `.` and `-` replaced by `_` (for example
  `vitalio/todo-md` -> full prefix `vitalio.todo_md`, short repo prefix
  `todo_md`).
- **Unconditional `<owner>.<repo>.<key>` and `<repo>.<key>` namespacing:**
  Every non-`Bundle-*` header `Key: Value` on `stdin` is namespaced under the
  active producer as both:
  - `<owner>.<repo>.<key_norm>` (for example `vitalio.todo_md.task`,
    `vitalio.todo_md.dir`, `vitalio.todo_md.status`), and
  - `<repo>.<key_norm>` (for example `todo_md.task`, `todo_md.dir`,
    `todo_md.status`) whenever `<repo>` is unambiguous across all producers in
    the pipeline.
- **Ambiguous short alias suppression:** If two distinct owners in the same
  pipeline share the same `<repo>` short name (for example `vitalio/todo-md`
  and `acme/todo-md`), the ambiguous short alias `<repo>.<key_norm>` is omitted
  and only the fully qualified `<owner>.<repo>.<key_norm>` keys are populated.
- **Duplicate producer rejection:** Duplicate appearances of the same
  normalized producer in a pipeline are rejected with a non-zero exit status.

## 4. Typed Fragment Markers & Stream Merging

Every emitted fragment in a protocol stream body is wrapped in single-line HTML
comment markers keyed by `Bundle-Boundary: <nonce>`:

```text
<!-- bundle:<nonce>:part {"kind": "cmd", "scope": "user", "name": "git status -sb", "chain": [".context.bundle"], "rc": 0, "ms": 8} -->
===== $ git status -sb =====
## main...origin/main
<!-- bundle:<nonce>:end -->
```

Every fragment JSON metadata object carries `"scope": "system" | "user"` and
one of four canonical `kind` values:

1. `rule` — `{"kind": "rule", "scope": "system", "id": "<pkg>:<rule>", "chain": [...]}`
   - Always `"scope": "system"`. Deduplicated by canonical `id` and stratified
     into Layer 1 (session- and role-invariant rules followed by
     `vitalio/context-bundle:context`) and Layer 2 (session- or
     role-conditional rules and unreferenced upstream rules).
2. `file` — `{"kind": "file", "scope": "system" | "user", "name": "<path>[:<start>-<end>]", "chain": [...]}`
   - Whole-file spans (`===== $ cat <path> =====`) and 1-based inclusive line
     slices (`===== $ sed -n '<start>,<end>p' <path> =====`) are merged by
     line coverage at first occurrence across piped upstream fragments and
     local file spans (a whole-file span absorbs slices of the same file,
     overlapping slices coalesce into a single slice, and `"system"` scope is
     preserved whenever any participating span in a merge is
     `"system"`-scoped).
3. `cmd` — `{"kind": "cmd", "scope": "system" | "user", "name": "<shell_cmd>", "chain": [...], "rc": 0, "ms": 12}`
   - Captures command output (`===== $ <shell_cmd> =====`), exit code `rc`,
     elapsed wall time `ms`, and optional `"truncated": true` when `stdout` was
     truncated.
4. `prompt` — `{"kind": "prompt", "scope": "system" | "user", "chain": [...], ...}`
   - Preserves upstream prompt fragment metadata (`id`, `name`, `chain`,
     `scope`) and places the `===== Prompt =====` heading at the start of each
     contiguous prompt run.

When unpacking an incoming `Bundle-Protocol: 1` stream on piped `stdin`,
explicit `"scope": "system"` or `"scope": "user"` metadata on incoming
fragments is preserved (`rule` fragments always resolve to `"system"`);
incoming fragments that omit `"scope"` fall back to `"system"` for
`kind == "rule"` and `"user"` for `file`, `cmd`, and `prompt`.
