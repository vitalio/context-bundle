# Description: Context bundler repository file tree and rule catalog inspection
- Context bundler & rules engine (`{{cmd:context}}`):
  - Repository file tree:
    `{{cmd:context}} --tree [DIR] [-x DIR] [--max-lines N] [--max-tokens N]`
    (use instead of `find`/`ls` for directory structure; pins `AGENTS.md`).
  - Bundle authoring & catalog inspection: run `{{cmd:context}} --list [pkg]` to
    inspect available bundles, rules, `.var` builtins, and `let` parameters
    under `agents/`, and `{{cmd:context}} -h` for the `.bundle` directive
    reference.
