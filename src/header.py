#!/usr/bin/env python3
# context-bundle-repo: vitalio/context-bundle
"""Context bundler and rules engine."""

import ast
import fnmatch
import hashlib
import json
import math
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = "__VERSION__"
REPO_MARKER = "context-bundle-repo: vitalio/context-bundle"
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/vitalio/context-bundle/main/context"
SPEC_FILE_NAME = ".context.bundle"
AGENTS_MD_NAME = "AGENTS.md"
COMPILED_FORMAT_VERSION = "1"
PRODUCER_NAME = "vitalio/context-bundle"
EMBEDDED_RULE_CONTEXT = ""
EMBEDDED_RULE_NAME = "context"
EMBEDDED_RULE_ID = "vitalio/context-bundle:context"
EMBEDDED_RULE_BUNDLE = ""
EMBEDDED_BUNDLE_RULE_NAME = "bundle"
PROTOCOL_VERSION = "1"
SCOPE_SYSTEM = "system"
SCOPE_USER = "user"
VALID_SCOPES = (SCOPE_SYSTEM, SCOPE_USER)
DEFAULT_MAX_CMD_TOKENS = 16000
RULES_HEADER = "===== Rules ====="
PROMPT_HEADER = "===== Prompt ====="
VAR_NAME_PATTERN = r"(?:\.[A-Za-z_][A-Za-z0-9_]*|[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)"
HELP_MAX_WIDTH = 100
HELP_PROSE_WIDTH = 80
HELP_MAX_LEFT = 32
HELP_INDENT = 2
HELP_GAP = 2
HELP_USAGE = (
    "{prog} [-f FILE] [-b TARGET ...] [k=v ...] [-p TEXT] [FILE ...]",
    "{prog} <command|flag> [args] [opts]",
)
HELP_SECTIONS = (
    (
        "Bundle Commands:",
        (
            (
                "{prog} [k=v ...] [FILE ...]",
                "Build context bundle from the compiled AGENTS.md block or .context.bundle to "
                "stdout (stdin: Key: Value preamble, task ID, or prompt; sets .piped=1 on prompt; "
                "empty piped stdin exits 2)",
            ),
            (
                "-b, --bundle <target> [k=v]",
                "Load one or more bundles (<owner>/<repo>[@ref][:<name>], ./path, or URL; "
                "repeatable; standalone or appended after -f FILE; reads piped stdin)",
            ),
            (
                "--rule <pkg>[:<name...>] [k=v]",
                "Render one or more rules from agents/ (<owner>/<repo>[@ref][:<name|path>], "
                "./path, or URL) to stdout",
            ),
            (
                "--list | -l [pkg]",
                "List bundles, rules, and built-in variables (default: local agents/ and .context.bundle)",
            ),
            (
                "--compile [-f SPEC] [-C DIR]",
                "Compile .context.bundle (or SPEC) and its package rules into a delimited block "
                "in AGENTS.md, keeping user sections; carries trust from a trusted SPEC",
            ),
            ("--tree [DIR] [opts]", "Print token-budgeted repository file tree to stdout"),
        ),
    ),
    (
        "Maintenance Commands:",
        (
            ("--update-cache", "Refresh cached git packages and URL files in {cache_dir}"),
            ("--init [--force]", "Create a starter .context.bundle in the current directory"),
            (
                "--trust [opts]",
                "Trust the current bundle source or check/revoke/list entries in {trust_file} "
                "(options: [DIR], --check, --revoke, --list, -C DIR, -f FILE)",
            ),
            (
                "--update [--check | --force]",
                "Self-update {prog} from GitHub (vitalio/context-bundle) or check for updates",
            ),
            ("--uninstall", "Remove installed {prog} binary and package cache ({cache_dir})"),
        ),
    ),
    (
        "Options:",
        (
            ("-p, --prompt TEXT", "Append prompt text to the Prompt section"),
            (
                "FILE ...",
                "Extra files to include; accepts globs (*, ?, [, **) and path:START-END or "
                "path:LINE slices (1-based, inclusive)",
            ),
            ("-C, --dir DIR", "Set working directory (default: piped Bundle-Workdir: or cwd)"),
            (
                "-b, --bundle TARGET",
                "Load bundle (<owner>/<repo>[@ref][:<name>], ./path, or URL; repeatable; "
                "standalone or overlaid after -f FILE)",
            ),
            (
                "-f, --file FILE",
                "Bundle source: .context.bundle, AGENTS.md, or a custom .bundle file "
                "(default: compiled AGENTS.md block, else .context.bundle; overlays -b/--bundle)",
            ),
            ("-v, --verbose", "Include rule provenance trace comments"),
            ("--plain", "Omit transport Bundle-* headers and JSON fragment markers"),
            ("--refresh", "Re-fetch each remote package or URL at most once per run"),
            ("-x, --exclude DIR", "Exclude directory name in --tree (repeatable)"),
            ("--max-lines N", "Maximum output lines for --tree (default: 160)"),
            ("--max-tokens N", "Approximate token budget for --tree (default: 1600)"),
            (
                "--check",
                "Check for a newer version without installing (with --update), or report "
                "trust without prompting or writing (with --trust; exit 0 trusted or no shell "
                "commands, 1 untrusted or modified, 2 usage error or missing spec)",
            ),
            (
                "--force",
                "Overwrite existing .context.bundle (--init) or force reinstall (--update)",
            ),
            ("--revoke", "Revoke trust for the current bundle source (with --trust)"),
            (
                "-l, --list",
                "List bundles/rules, or list trusted specs (with --trust; store path on stderr)",
            ),
            ("-V, --version", "Print version and exit 0"),
            ("-h, --help", "Print this usage and exit 0"),
        ),
    ),
    (
        "Bundle Directives:",
        (
            (
                "bundle <target> [k=v ...]",
                "Include a composite bundle (<owner>/<repo>[@ref][:<name>], ./path, or URL)",
            ),
            (
                "rule <target...> [k=v ...]",
                "Include one or more rules (<pkg>[:<r1>,<r2> ...], ./path, or URL)",
            ),
            (
                "file[(scope)] <path...> | $(cmd)",
                "Include repo files, globs (*, ?, [, **), path:START-END slices, or $(<cmd>) "
                "(options: system|user or scope=system|user; root whole AGENTS.md defaults "
                "to system, else user; $(...) rejects system and requires --trust)",
            ),
            (
                "cmd[(opts)] <shell command>",
                "Run a shell command in .workdir and capture stdout (options: "
                "system|user or scope=system|user [default: user], "
                "max_tokens=16000, max_lines=0, nonempty=0|1; requires --trust)",
            ),
            (
                "prompt[(scope)] <text>",
                "Append text to a Prompt fragment (options: system|user or "
                "scope=system|user; default: user)",
            ),
            (
                "let <name>=<val> | $(<cmd>)",
                "Set or rebind a bundle-local variable (caller/inherited_vars take precedence; "
                "requires --trust for $(...))",
            ),
            (
                "export <name...>",
                "Promote variables to session scope (Pass 1) and emit non-empty Key: Value headers",
            ),
            (
                "header <Key>[:] <Value>",
                "Root-only: set a Tier 2 Bundle-* system header or Tier 3 context header "
                "(requires --trust)",
            ),
            (
                "workdir <path>",
                "Root-only: set target working directory (.workdir) relative to .dir in Pass 1",
            ),
            (
                "mount <path...>",
                "Root-only: resolve paths relative to .dir and emit Bundle-Mount: <abs_1>, ...",
            ),
            (
                "if <cond> / elif <cond> / else",
                "4-space indented conditional blocks: unary <key> / !<key>, <key>=<v1>|<v2>, "
                "<key>!=<v1>|<v2>, and / or, and read-only .os, .vcs, .piped, .workdir, .dir",
            ),
        ),
    ),
    (
        "Bundle Output Protocol:",
        (
            (
                "Headers",
                "Emits Bundle-Command, Bundle-Name: vitalio/context-bundle, "
                "Bundle-Boundary: <nonce>, Bundle-Protocol: 1, Bundle-Workdir: <path>, "
                "optional Bundle-Mount: <path, ...> and root Bundle-* headers (via 'header'), "
                "and single-line exported/root Key: Value context headers (via 'export'/'header')",
            ),
            (
                "Fragment markers",
                "Emits system-scoped fragments ahead of user-scoped fragments, wrapped in "
                "<!-- bundle:<nonce>:part <json> --> and <!-- bundle:<nonce>:end --> "
                "(kinds: rule, file, cmd, prompt; fields: kind, scope=system|user, id/name, "
                "chain, rc, ms, optional truncated)",
            ),
            (
                "Plain mode",
                "--plain or CONTEXT_BUNDLE_PLAIN=1 omits transport and root system Bundle-* "
                "headers and fragment markers",
            ),
            (
                "Piped bundles",
                "Piped stdin with Bundle-Boundary is unpacked: Bundle-Workdir sets the initial "
                "working directory; Output-only Tier 2 Bundle-* headers on stdin are ignored "
                "with a warning; Bundle-Name: <producer> namespaces all non-Bundle-* headers "
                "as <owner>.<repo>.<key> and unambiguous <repo>.<key> "
                "(rejecting duplicate producers and malformed protocol preambles); upstream "
                "fragments are merged and Bundle-Command is chained with ' | '",
            ),
        ),
    ),
    (
        "Environment:",
        (
            ("CONTEXT_BUNDLE_VARS", "Default key=val pairs (overridden by CLI key=val)"),
            (
                "CONTEXT_BUNDLE_PLAIN",
                "Set to 1 to omit transport Bundle-* headers and fragment markers",
            ),
            (
                "CONTEXT_BUNDLE_LOCAL_PKG_DIR",
                "Use a local package checkout instead of the cache",
            ),
            ("CONTEXT_BUNDLE_CACHE_DIR", "Override the cache directory"),
            (
                "CONTEXT_BUNDLE_STATE_DIR",
                "Override the state directory holding trusted.json (absolute path; not passed "
                "on to bundle commands as XDG_STATE_HOME)",
            ),
            (
                "XDG_STATE_HOME",
                "Base directory for context-bundle/trusted.json without "
                "CONTEXT_BUNDLE_STATE_DIR (default: ~/.local/state)",
            ),
            ("CONTEXT_BUNDLE_SHELL", "Override the shell executable used for cmd directives"),
            ("CONTEXT_BUNDLE_UPDATE_URL", "Override the remote script URL for --update"),
        ),
    ),
)
