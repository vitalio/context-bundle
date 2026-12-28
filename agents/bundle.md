# Description: Declarative .context.bundle and .bundle directive language reference
- Declarative `.context.bundle` & `.bundle` directive reference (`{{cmd:context}}`):
  - Evaluation & comment stripping: blank lines and `#` comments are ignored;
    root `workdir` / `header bundle-workdir` and exported session variables
    resolve in Pass 1 (pre-pass) before content collection in Pass 2; output
    streams assemble `system`-scoped fragments first (`===== Rules =====`,
    followed by `system` `file`, `cmd`, and `prompt` fragments in declaration
    order) ahead of `user`-scoped fragments (`user` `cmd` and `file` fragments
    in declaration order, followed by `user` `===== Prompt =====` fragments).
  - `bundle <owner>/<repo>[@<ref>][:<name|path>] [k=v ...]` (or `./path`,
    `../path`, or `http(s)://` / `file://` URL): include a composite bundle
    from `agents/` (`<repo>.bundle` or `default.bundle` for `<owner>/<repo>`,
    `<domain>.bundle`, `<domain>/<domain>.bundle`, or `<domain>/default.bundle`
    for `:<domain>`, or an explicit package-relative path). Relative targets
    inside a URL bundle resolve against the parent bundle's base URL directory;
    circular references fail fast.
  - `rule <owner>/<repo>[@<ref>][:<name|path>...] [k=v ...]` (or `./path`,
    `../path`, `<skill_dir>`, or URL): include one or more atomic `.md` rules
    or `SKILL.md` files from `agents/` or `skills/` (`<repo>.md`, `default.md`,
    or the sole rule in `agents/*.md` for package shorthand; comma-separated
    `<pkg>:<r1>,<r2>` or space-separated `<pkg>:<r1> <r2>` sharing `<pkg>`;
    strips leading `# Description:` or YAML `--- ... ---` frontmatter and
    renders `{{var}}` / `{{var:default}}` placeholders).
  - `file[(system|user | scope=system|user)] <path|glob|slice...>` or
    `file[(user | scope=user)] $(<cmd>)`: include space-separated repository
    files, globs (`*`, `?`, `[`, `**`), 1-based inclusive line slices
    (`path:START-END` or `path:LINE`), or command output. Root-spec whole-file
    `file AGENTS.md` (`AGENTS.md` in `.workdir`, without line slices) defaults
    to `scope=system` unless overridden with `file(user) AGENTS.md` /
    `file(scope=user) AGENTS.md`; all other `file` directives default to
    `scope=user` (invalid `file(...)` options or `system` scope on dynamic
    `file $(...)` exit `2`). All `file` directives in `.bundle` specs are
    confined to `.workdir` (rejecting paths, globs, or symlinks outside the
    repository), and overlapping or whole-file spans merge at first occurrence
    (preserving `system` scope when a `system` span absorbs slices).
  - `cmd[(system|user | scope=system|user, k=v, ...)] <shell command>`: execute
    a command in `.workdir` and include its `stdout` (`===== $ <cmd> =====`).
    Optional parenthesized options attach directly to `cmd` before whitespace
    (comma- and/or whitespace-separated after `{{var}}` / `{{var:default}}`
    interpolation; unknown keys, malformed `cmd(...)` syntax, or invalid values
    exit `2`): `system|user` or `scope=system|user` (default `user`);
    `max_tokens=<N>` (default `16000`; `0` = unlimited) and `max_lines=<N>`
    (default `0` = unlimited) truncate oversized output on a line boundary
    (clamping line 1 if it alone exceeds `max_tokens`) with a
    `... [truncated ...]` trailer, `"truncated": true` in fragment metadata,
    and a `stderr` warning; `nonempty=0|1` (default `0`) omits `rc == 0` empty
    output while still emitting `rc != 0` failures. `cmd(...)` options are
    stripped before hashing and execution so `trusted.json`, section headers,
    and `name` use the pure `<shell command>`. Every `cmd`,
    `let <k>=` command substitution, `file` command substitution, and root
    `header` across the root spec and any child or external bundle requires
    `{{cmd:context}} --trust`.
  - `prompt[(system|user | scope=system|user)] <text>`: append text to a
    `===== Prompt =====` fragment (default `scope=user`; invalid `prompt(...)`
    options exit `2`).
  - `let <name>=<value>` or `let <name>=$(<cmd>)`: set or rebind a lexically
    scoped bundle-local variable. `inherited_vars` (from CLI `k=v`,
    `CONTEXT_BUNDLE_VARS`, upstream pipe, parent bundle, or earlier sibling
    `export`) are frozen on bundle entry and take precedence; any local
    `<name> not in inherited_vars` can be rebound top-to-bottom within the
    same bundle without leaking to parent/sibling bundles or output headers.
    An empty value (`let <name>=` or an empty `$(<cmd>)` result) clears the
    variable within the bundle and counts as not passed for child `bundle`
    and `rule` invocations (like an explicit empty `<name>=` parameter), so
    their `let <name>=<default>` and `{{<name>:def}}` apply; empty values
    never claim `export` scope or emit headers.
  - `export <name...>`: promote variables to session scope in Pass 1 and emit
    non-empty values as single-line `Title-Kebab-Case` context headers in the
    output preamble. Exporting reserved `Bundle-*` headers or leading-dot
    `.var` builtins is rejected.
  - Root-only directives (valid only in root `.context.bundle`):
    - `workdir <path>` (at most once; syntactic sugar for
      `header bundle-workdir <path>`): resolve `<path>` relative to `.dir`,
      switch `.workdir` (`wdir`) in Pass 1, and recompute `.vcs`.
    - `mount <path...>` (repeatable; syntactic sugar for
      `header bundle-mount <path...>`): resolve existing files or directories
      relative to `.dir`, deduplicate in declaration order, and emit
      `Bundle-Mount: <abs_1>, <abs_2>, ...`.
    - `header <Key>[:] <Value>` (requires `{{cmd:context}} --trust`): set a
      Tier 2 root system header (`Bundle-Workdir`, `Bundle-Mount`,
      `Bundle-Pre-Run`, `Bundle-Post-Run`) or a Tier 3 context header
      (overriding any `export` of the same normalized key), collapsing
      `\r`/`\n`/`\0` into single spaces. Reserved Tier 1 transport headers
      (`Bundle-Protocol`, `Bundle-Boundary`, `Bundle-Name`, `Bundle-Command`)
      and `header` directives in child/external bundles are ignored with a
      warning on `stderr`.
  - `if <cond>` / `elif <cond>` (or `else if <cond>`) / `else`: guard 4-space
    indented blocks (no trailing `:`, no `endif`). Condition grammar:
    - Unary predicates: `<key>` (non-empty) and `!<key>` (empty/unset); empty
      `<key>=` and `<key>!=` comparisons are rejected.
    - Value alternatives: `<key>=<v1>|<v2>` (`in`) and `<key>!=<v1>|<v2>`
      (`not in`) using `|` as the sole separator (comma `,` in condition values
      is rejected), with `{{var:default}}` interpolation per option.
    - Boolean operators: explicit `and` and `or` (`and` binds tighter than
      `or`; adjacent predicates without `and`/`or` are rejected).
  - Read-only `.var` builtins & producer namespaces: `.os` (`linux`, `macos`),
    `.vcs` (`git`, `cvs`, `""`), `.piped` (`"1"` when `stdin` has prompt text,
    else `""`), `.workdir` (resolved target working directory), and `.dir`
    (resolved root `.context.bundle` directory). Piped `stdin` preambles with
    `Bundle-Name: <owner>/<repo>` namespace every non-`Bundle-*` header under
    `<owner>.<repo>.<key>` and unambiguous `<repo>.<key>`.
