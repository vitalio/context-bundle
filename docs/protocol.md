# `context-bundle-protocol` v1 Specification

`context-bundle-protocol` v1 (`Bundle-Protocol: 1`) defines the text-stream
wire format, header namespacing rules, `.var` engine builtins, root workspace
directives (`workdir` and `mount`), and typed fragment markers used by
`context` (`vitalio/context-bundle`), upstream producers (such as `todo`), and
downstream consumers (such as `run`).

## 1. Stream Layout

A protocol stream on `stdout` / `stdin` consists of:

1. **Preamble header block:** One or more `Key: Value` lines at the start of
   the stream, terminated by a blank line (or EOF when the body is empty).
2. **Body sections:** Assembled content divided into `===== Rules =====`,
   `===== $ <command> =====` (`cat <file>`, `sed -n 'START,ENDp' <file>`, or
   shell `cmd` output) in declaration order, and `===== Prompt =====`.

When `--plain` (or `CONTEXT_BUNDLE_PLAIN=1`) is active, transport `Bundle-*`
headers and HTML comment fragment markers are omitted while exported headers,
`Workdir: <path>`, and section headings are preserved.

## 2. `Bundle-*` System Headers

Headers starting with `Bundle-` (case-insensitive) are reserved transport and
workspace control headers:

| Header | Direction | Description |
| :--- | :--- | :--- |
| `Bundle-Protocol: 1` | Output / Input | Protocol version identifier (`1`). |
| `Bundle-Name: <owner>/<repo>` | Output / Input | Canonical producer identifier for the stage (for example `vitalio/todo-md`, `vitalio/context-bundle`). |
| `Bundle-Command: <cmd> [\| <cmd> ...]` | Output / Input | Command line that produced the stream; chained with ` \| ` across pipeline stages. |
| `Bundle-Boundary: <nonce>` | Output / Input | Per-run 32-hex-character token keying `<!-- bundle:<nonce>:part ... -->` and `<!-- bundle:<nonce>:end -->` markers. |
| `Bundle-Workdir: <abs_path>` | Output / Input | Canonical resolved target working directory (`.workdir`). On `stdin`, `Bundle-Workdir` sets the initial working directory (with fallback to legacy `Workdir:` on `stdin`) unless overridden by `-C` / `--dir` or root `workdir <path>`. In output preambles, both `Bundle-Workdir: <wdir>` and legacy `Workdir: <wdir>` are emitted. |
| `Bundle-Mount: <abs_path_1>, <abs_path_2>, ...` | Output only | Comma-space-separated list of deduplicated canonical resolved absolute paths declared via root `mount <path...>` directives. Omitted when no `mount` directives are present. Any incoming `Bundle-Mount` on piped `stdin` is ignored so mounts are controlled strictly by the root `.context.bundle`. |

## 3. Producer Header Namespacing

When piped `stdin` begins with a `Key: Value` preamble:

- `Bundle-Name: <owner>/<repo>` (or `<producer>`) sets the active producer for
  subsequent non-`Bundle-*` headers in the preamble. Producer identifiers are
  normalized to lowercase with `/` replaced by `.` and `-` replaced by `_`
  (for example `vitalio/todo-md` -> full prefix `vitalio.todo_md`, short repo
  prefix `todo_md`).
- Every non-`Bundle-*` header `Key: Value` (including `Dir` or legacy
  `Workdir`) is unconditionally namespaced under the active producer as both:
  - `<owner>.<repo>.<key_norm>` (for example `vitalio.todo_md.task`,
    `vitalio.todo_md.dir`, `vitalio.todo_md.workdir`), and
  - `<repo>.<key_norm>` (for example `todo_md.task`, `todo_md.dir`,
    `todo_md.workdir`) whenever `<repo>` is unambiguous across all producers in
    the pipeline.
- If two distinct owners in the same pipeline share the same `<repo>` short
  name (for example `vitalio/todo-md` and `acme/todo-md`), the ambiguous short
  alias `<repo>.<key_norm>` is omitted and only the fully qualified
  `<owner>.<repo>.<key_norm>` variables are populated.
- Duplicate appearances of the same normalized producer in a pipeline are
  rejected with a non-zero exit status.
- Unexported variables remain internal to bundle evaluation; only variables
  explicitly promoted via `export <name...>` are emitted as capitalized
  `Key: Value` headers in the output preamble.

## 4. Leading-Dot Engine Builtin Variables (`.var`)

The rules engine exposes read-only leading-dot builtin variables in `if` /
`elif` conditions and `{{.var:default}}` template placeholders:

| Builtin | Legacy Alias | Value |
| :--- | :--- | :--- |
| `.os` | `os` | Active operating system (`linux` or `macos`). |
| `.vcs` | `vcs` | Detected repository VCS for `.workdir` (`git`, `cvs`, or `""`); recomputed when root `workdir <path>` changes `.workdir`. |
| `.piped` | `piped` | `"1"` when piped `stdin` carries prompt text or prompt fragments, else `""`. |
| `.workdir` | — | Canonical resolved target `Workdir` (`wdir`). |
| `.dir` | — | Canonical resolved directory containing the root `.context.bundle` (`spec_dir`). |

- **Read-only in `.bundle` specs:** `let .<name>=...` and `export .<name>`
  inside `.bundle` files fail fast with
  `leading-dot builtin variables are read-only`.
- **CLI override for testing:** Explicit CLI overrides such as
  `context .vcs=cvs` or `context .os=macos` are permitted.
- **Condition value interpolation:** `{{var:default}}` placeholders inside `if`
  and `elif` condition tokens are interpolated before comparing `key=val` or
  `key!=val` (for example `if todo_md.dir!= todo_md.dir!={{.workdir}}`).
- **Mutable local `let` rebinding:** `inherited_vars` are frozen on entry to
  each bundle (variables supplied by CLI, `CONTEXT_BUNDLE_VARS`, upstream
  pipe, a parent bundle, or an earlier sibling `export`). Any local
  `let <k>=<v>` where `<k> not in inherited_vars` can be rebound top-to-bottom
  within the same bundle while preserving caller override precedence.

## 5. Root `workdir` and `mount` Directives

`workdir` and `mount` are permitted strictly inside the root `.context.bundle`
(rejected with a non-zero exit status in child or external `.bundle` files):

- `workdir <path>` (at most once): evaluated during Pass 1 (pre-pass);
  resolves `<path>` relative to `.dir` (`spec_dir`) with `~` expansion,
  verifies that the target exists and is a directory, updates `.workdir`
  (`wdir`) to that canonical path, and recomputes `.vcs` against the new
  `.workdir`.
  - All `cmd` directives (including `cmd context --tree`), `file` directives
    (and their repository-root security boundary), `let x=$(<cmd>)`, and extra
    CLI `FILE` arguments execute and resolve against `.workdir` (`wdir`).
  - Local `./` bundle/rule references and `mount` paths continue to resolve
    relative to `.dir` (`spec_dir`).
- `mount <path...>` (repeatable, space-separated paths per line): resolves each
  path relative to `.dir` (`spec_dir`) with `~` expansion, verifies that each
  target file or directory exists on disk, deduplicates resolved absolute
  paths in declaration order, and emits
  `Bundle-Mount: <abs_path_1>, <abs_path_2>, ...` in the output preamble.

## 6. Typed Fragment Markers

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
     line coverage at first occurrence across piped upstream fragments, `.bundle`
     `file` directives, and CLI `FILE` arguments.
3. `cmd` — `{"kind": "cmd", "name": "<shell_cmd>", "chain": [...], "rc": 0, "ms": 12}`
   - Captures command output (`===== $ <shell_cmd> =====`), exit code `rc`,
     and elapsed wall time `ms`.
4. `prompt` — `{"kind": "prompt", "chain": [...], ...}`
   - Preserves upstream prompt fragment metadata (`id`, `name`, `chain`) and
     places the `===== Prompt =====` heading at the start of the first prompt
     fragment.
