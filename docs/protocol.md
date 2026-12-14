# `context-bundle-protocol` v1 Specification

`context-bundle-protocol` v1 (`Bundle-Protocol: 1`) defines the text-stream
wire format, three-tier header taxonomy, producer header namespacing on piped
`stdin`, and typed fragment markers exchanged between upstream producers (such
as `todo`), `context` (`vitalio/context-bundle`), and downstream consumers
(such as `run`).

## 1. Stream Layout

A protocol stream on `stdout` / `stdin` consists of:

1. **Preamble header block:** One or more `Key: Value` lines at the start of
   the stream, terminated by a blank line (or EOF when the body is empty).
2. **Body sections:** Assembled content divided into:
   - `===== Rules =====` — deduplicated and stratified rule fragments.
   - `===== $ <command> =====` — file spans (`cat <file>` or
     `sed -n 'START,ENDp' <file>`) and shell command outputs in declaration
     order.
   - `===== Prompt =====` — prompt fragments and task descriptions.

When `--plain` (or `CONTEXT_BUNDLE_PLAIN=1`) is active, transport and root
system `Bundle-*` headers as well as HTML comment fragment markers are omitted
from the output stream while context `Key: Value` headers and section headings
are preserved.

## 2. Three-Tier Header Taxonomy & `Bundle-*` System Headers

Preamble headers are partitioned into three tiers. All `Bundle-*` headers
(case-insensitive) are reserved system headers:

| Tier | Header | Direction | Description |
| :--- | :--- | :--- | :--- |
| **1. Transport** | `Bundle-Protocol: 1` | Output / Input | Protocol version identifier (`1`). |
| **1. Transport** | `Bundle-Name: <owner>/<repo>` | Output / Input | Canonical producer identifier for the stage (for example `vitalio/todo-md`, `vitalio/context-bundle`). |
| **1. Transport** | `Bundle-Command: <cmd> [\| <cmd> ...]` | Output / Input | Command line that produced the stream; chained with ` \| ` across pipeline stages. |
| **1. Transport** | `Bundle-Boundary: <nonce>` | Output / Input | Per-run 32-hex-character token keying `<!-- bundle:<nonce>:part ... -->` and `<!-- bundle:<nonce>:end -->` markers. |
| **2. Root System** | `Bundle-Workdir: <abs_path>` | Output / Input | Canonical resolved target working directory. On `stdin`, `Bundle-Workdir` sets the initial working directory unless overridden on the CLI or by the root bundle. |
| **2. Root System** | `Bundle-Mount: <abs_1>, <abs_2>, ...` | Output only | Comma-space-separated list of deduplicated canonical resolved absolute paths mounted for the session. Omitted when no mounts are configured. |
| **2. Root System** | `Bundle-Pre-Run: <shell_cmd>` | Output only | Optional root-configured shell command executed by the downstream runner before each command block. |
| **2. Root System** | `Bundle-Post-Run: <shell_cmd>` | Output only | Optional root-configured shell filter command piped on the combined output of each downstream command block. |
| **3. Context** | `<Key>: <Value>` | Output / Input | Non-`Bundle-*` metadata headers (`Role`, `Task`, `Title`, `Dir`, custom keys) normalized to `Title-Kebab-Case`. |

## 3. Producer Header Namespacing on Piped `stdin`

When piped `stdin` begins with a `Key: Value` preamble:

- **Recognized incoming `Bundle-*` headers:** Only `Bundle-Protocol`,
  `Bundle-Name`, `Bundle-Command`, `Bundle-Boundary`, and `Bundle-Workdir` are
  consumed from piped `stdin`. Any incoming `Bundle-Mount`, `Bundle-Pre-Run`,
  `Bundle-Post-Run`, or other `Bundle-*` headers on `stdin` are ignored so root
  system headers remain strictly controlled by the root bundle.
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
    `vitalio.todo_md.dir`), and
  - `<repo>.<key_norm>` (for example `todo_md.task`, `todo_md.dir`) whenever
    `<repo>` is unambiguous across all producers in the pipeline.
- **Ambiguous short alias suppression:** If two distinct owners in the same
  pipeline share the same `<repo>` short name (for example `vitalio/todo-md`
  and `acme/todo-md`), the ambiguous short alias `<repo>.<key_norm>` is omitted
  and only the fully qualified `<owner>.<repo>.<key_norm>` keys are populated.
- **Duplicate producer rejection:** Duplicate appearances of the same
  normalized producer in a pipeline are rejected with a non-zero exit status.

## 4. Typed Fragment Markers & Stream Merging

When `Bundle-Boundary: <nonce>` is active, every emitted fragment in the body
is wrapped in single-line HTML comment markers:

```text
<!-- bundle:<nonce>:part {"kind": "cmd", "name": "git status -sb", "chain": [".context.bundle"], "rc": 0, "ms": 8} -->
===== $ git status -sb =====
## main...origin/main
<!-- bundle:<nonce>:end -->
```

The JSON metadata object uses four canonical `kind` values:

1. `rule` — `{"kind": "rule", "id": "<pkg>:<rule>", "chain": [...]}`
   - Deduplicated by canonical `id` and stratified into Layer 1 (session- and
     role-invariant rules followed by `vitalio/context-bundle:context`) and
     Layer 2 (session- or role-conditional rules and unreferenced upstream
     rules).
2. `file` — `{"kind": "file", "name": "<path>[:<start>-<end>]", "chain": [...]}`
   - Whole-file spans (`===== $ cat <path> =====`) and 1-based inclusive line
     slices (`===== $ sed -n '<start>,<end>p' <path> =====`) are merged by
     line coverage at first occurrence across piped upstream fragments, bundle
     file spans, and CLI file arguments (a whole-file span absorbs slices of
     the same file, and overlapping or adjacent slices coalesce into a single
     slice).
3. `cmd` — `{"kind": "cmd", "name": "<shell_cmd>", "chain": [...], "rc": 0, "ms": 12}`
   - Captures command output (`===== $ <shell_cmd> =====`), exit code `rc`,
     and elapsed wall time `ms`.
4. `prompt` — `{"kind": "prompt", "chain": [...], ...}`
   - Preserves upstream prompt fragment metadata (`id`, `name`, `chain`) and
     places the `===== Prompt =====` heading at the start of the first prompt
     fragment.
