#!/usr/bin/env python3
"""Two-pass .bundle spec evaluation, lexical/session variables, workdir, and mount tests for context-bundle."""
import contextlib
import importlib
import io
import os
import re
import sys
import unittest
from pathlib import Path

from tests.helpers import AgentsBundleTestCase, SCRIPT


class TestBundleSpec(AgentsBundleTestCase):
    def test_dynamic_let_file_and_stdin_pipe(self):
        (self.tmp / "src").mkdir()
        (self.tmp / "src/target.py").write_text("VALUE = 42\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            "if role=execute\n"
            "    let task=$(printf 'F7')\n"
            "    export role task\n"
            "    file $(printf 'src/target.py\\nmissing/file.py\\n')\n"
            "    prompt Executing {{task:}}\n",
            encoding="utf-8",
        )
        self._trust()
        # Dynamic var resolution and include directive without explicit task=<ID>
        r_dyn = self._run(
            [str(SCRIPT), "role=execute"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_dyn)
        self.assertIn("Role: execute\nTask: F7\n", r_dyn.stdout)
        self.assertIn("===== $ cat src/target.py =====\nVALUE = 42\n", r_dyn.stdout)
        self.assertIn("===== Prompt =====\nExecuting F7\n", r_dyn.stdout)
        self.assertEqual(r_dyn.stderr, "")

        # Explicit task=<ID> overrides var directive fallback
        r_explicit = self._run(
            [str(SCRIPT), "role=execute", "task=F9"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_explicit)
        self.assertIn("Role: execute\nTask: F9\n", r_explicit.stdout)
        self.assertIn("===== Prompt =====\nExecuting F9\n", r_explicit.stdout)

        # Piped Task preamble on stdin maps task variable and includes body in Prompt
        piped_task = "Task: F12\n\n# 🎯 [NEXT] F12: Piped task title\n\n- Target file: `src/target.py`\n"
        r_pipe = self._run(
            [str(SCRIPT), "role=execute"],
            cwd=str(self.tmp),
            input=piped_task,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_pipe)
        self.assertIn("Role: execute\nTask: F12\n", r_pipe.stdout)
        self.assertIn("===== Prompt =====\nExecuting F12\n\n# 🎯 [NEXT] F12: Piped task title", r_pipe.stdout)

        # Markdown heading without Task preamble does not infer task via hardcoded regex
        r_no_regex = self._run(
            [str(SCRIPT), "role=execute"],
            cwd=str(self.tmp),
            input="# 🎯 [NEXT] F99: Plain markdown body\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_no_regex)
        self.assertIn("Role: execute\nTask: F7\n", r_no_regex.stdout)
        self.assertIn("# 🎯 [NEXT] F99: Plain markdown body", r_no_regex.stdout)

        # Piped bare task ID on stdin infers task ID without polluting Prompt
        r_pipe_id = self._run(
            [str(SCRIPT), "role=execute"],
            cwd=str(self.tmp),
            input="F15\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_pipe_id)
        self.assertIn("Role: execute\nTask: F15\n", r_pipe_id.stdout)
        self.assertIn("===== Prompt =====\nExecuting F15\n", r_pipe_id.stdout)

    def test_single_rules_section_when_bundles_contain_commands(self):
        b1 = self.tmp / "first.bundle"
        b1.write_text(
            "rule vitalio/agents-rules:core/start\n"
            "cmd echo cmd_from_b1\n",
            encoding="utf-8",
        )
        b2 = self.tmp / "second.bundle"
        b2.write_text(
            "rule vitalio/agents-rules:core/ssot\n"
            "cmd echo cmd_from_b2\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            f"bundle {b1.as_posix()}\n"
            "cmd echo middle_cmd\n"
            f"bundle {b2.as_posix()}\n"
            "rule vitalio/agents-rules:core/lang\n",
            encoding="utf-8",
        )
        self._trust()
        r = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r)
        self.assertEqual(r.stdout.count("===== Rules ====="), 1)
        rules_pos = r.stdout.index("===== Rules =====")
        cmd1_pos = r.stdout.index("===== $ echo cmd_from_b1 =====")
        mid_pos = r.stdout.index("===== $ echo middle_cmd =====")
        cmd2_pos = r.stdout.index("===== $ echo cmd_from_b2 =====")
        self.assertLess(rules_pos, cmd1_pos)
        self.assertLess(cmd1_pos, mid_pos)
        self.assertLess(mid_pos, cmd2_pos)
        self.assertIn("Start priority", r.stdout)
        self.assertIn("Single source of truth", r.stdout)
        self.assertIn("Language policy", r.stdout)

        init_dir = self.tmp / "init_proj"
        init_dir.mkdir()
        ri = self._run([str(SCRIPT), "--init"], cwd=str(init_dir), capture_output=True, text=True, check=False)
        self._assert_ok(ri)
        init_lines = [
            ln.strip()
            for ln in (init_dir / ".context.bundle").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        self.assertEqual(
            init_lines,
            ["file AGENTS.md", f"cmd {SCRIPT.name} --tree", "cmd git status -sb"],
        )
        self.assertIn("cmd git status -sb", init_lines)
        self.assertNotIn("cmd git branch -vv", init_lines)
        self.assertNotIn("cmd git log --oneline -10", init_lines)
        self.assertNotIn("bundle vitalio/agents-rules:default", init_lines)
        mod = self._load_bundle_module()
        tmpl_lines = [
            ln.strip()
            for ln in mod.default_spec_template("custom-ctx").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        self.assertEqual(
            tmpl_lines,
            ["file AGENTS.md", "cmd custom-ctx --tree", "cmd git status -sb"],
        )
        self.assertTrue(mod.is_spec_trusted(init_dir / ".context.bundle"))

    def test_bundle_boundary_nonce_and_export_lexical_scoping(self):
        sub_bundle = self.tmp / "extra.bundle"
        sub_bundle.write_text(
            "let local_only=secret_val\n"
            "let project_id=from_child\n"
            "export project_id\n"
            "if role=execute\n"
            "    export work_item, role\n",
            encoding="utf-8",
        )
        sibling_bundle = self.tmp / "sibling.bundle"
        sibling_bundle.write_text(
            "prompt Sibling sees project={{project_id:none}} local={{local_only:none}}\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            "export chat_lang title\n"
            "export {{opt_hdr:}}\n"
            f"bundle {sub_bundle.as_posix()}\n"
            f"bundle {sibling_bundle.as_posix()}\n",
            encoding="utf-8",
        )

        # Exported vars appear in preamble and sibling bundle; unexported CLI/let vars do not leak
        r1 = self._run(
            [str(SCRIPT), "role=execute", "task=F19", "title=Export check", "lang=German", "chat_lang=French"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r1)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", r1.stdout)
        self.assertNotIn("Bundle-Expose:", r1.stdout)
        self.assertNotIn("Bundle-Hide:", r1.stdout)
        self.assertIn("Chat-Lang: French\n", r1.stdout)
        self.assertIn("Title: Export check\n", r1.stdout)
        self.assertIn("Project-Id: from_child\n", r1.stdout)
        self.assertIn("Role: execute\n", r1.stdout)
        self.assertNotIn("Task:", r1.stdout)
        self.assertNotIn("\nLang:", r1.stdout)
        self.assertNotIn("Local-Only:", r1.stdout)
        self.assertIn("Sibling sees project=from_child local=none", r1.stdout)
        m1 = re.search(r"^Bundle-Boundary: ([0-9a-f]+)$", r1.stdout, flags=re.MULTILINE)
        self.assertIsNotNone(m1, msg=r1.stdout)

        # Second run generates a distinct nonce and excludes conditional export when condition is false
        r2 = self._run(
            [str(SCRIPT), "role=plan", "opt_hdr=extra_scope", "extra_scope=yes"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r2)
        self.assertIn("Extra-Scope: yes\n", r2.stdout)
        self.assertNotIn("Role: plan\n", r2.stdout)
        m2 = re.search(r"^Bundle-Boundary: ([0-9a-f]+)$", r2.stdout, flags=re.MULTILINE)
        self.assertIsNotNone(m2, msg=r2.stdout)
        self.assertNotEqual(m1.group(1), m2.group(1))

        # Invalid export variable name fails explicitly
        (self.tmp / ".context.bundle").write_text("export bad=key\n", encoding="utf-8")
        r_bad_spec = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(r_bad_spec.returncode, 0, msg=f"stdout:\n{r_bad_spec.stdout}\nstderr:\n{r_bad_spec.stderr}")
        self.assertIn(".context.bundle", r_bad_spec.stderr)

    def test_python_indented_if_elif_else_and_declaration_order_assembly(self):
        (self.tmp / "first.txt").write_text("FIRST_FILE\n", encoding="utf-8")
        (self.tmp / "second.txt").write_text("SECOND_FILE\n", encoding="utf-8")
        adapter = self.tmp / "adapter.bundle"
        adapter.write_text(
            "if todo_md.role\n"
            "    let role={{todo_md.role:}}\n"
            "else if todo_md.prefix=D\n"
            "    let role=design\n"
            "elif todo_md.status=WIP|NEXT\n"
            "    let role=work\n"
            "else\n"
            "    let role=plan\n"
            "export role\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            f"bundle {adapter.as_posix()}\n"
            "rule vitalio/agents-rules:core/start vitalio/agents-rules:core/ssot\n"
            "file first.txt {{empty_files:}}\n"
            "cmd printf 'BETWEEN_FILES'\n"
            "file second.txt first.txt\n",
            encoding="utf-8",
        )
        self._trust()

        for label, cli_args, expected_role in [
            ("explicit_role", ["todo_md.role=audit", "todo_md.prefix=D"], "audit"),
            ("else_if_branch", ["todo_md.prefix=D", "todo_md.status=WIP"], "design"),
            ("elif_branch", ["todo_md.prefix=F", "todo_md.status=NEXT"], "work"),
            ("else_branch", ["todo_md.prefix=F", "todo_md.status=NEW"], "plan"),
        ]:
            with self.subTest(branch=label):
                r = self._run([str(SCRIPT), *cli_args], cwd=str(self.tmp))
                self._assert_ok(r)
                self.assertIn(f"Role: {expected_role}\n", r.stdout)
                _n, frags = self._extract_fragments(r.stdout)
                middle = [(m["kind"], m["name"]) for m, _ in frags if m["kind"] in ("file", "cmd")]
                self.assertEqual(
                    middle,
                    [
                        ("file", "first.txt"),
                        ("cmd", "printf 'BETWEEN_FILES'"),
                        ("file", "second.txt"),
                    ],
                )

        # Syntax errors in Python-indented blocks fail fast
        for label, bad_spec, err_sub in [
            ("trailing_colon", "if role=work:\n    prompt x\n", "trailing ':'"),
            ("endif_forbidden", "if role=work\n    prompt x\nendif\n", "'endif' is not supported"),
            ("empty_block", "if role=work\nprompt x\n", "expected 4-space indented block"),
            ("bad_indent_width", "if role=work\n  prompt x\n", "multiple of 4 spaces"),
            ("tab_indent", "if role=work\n\tprompt x\n", "tabs are not allowed"),
            ("orphan_else", "else\n    prompt x\n", "without matching 'if'"),
            ("elif_after_else", "if a=1\n    prompt x\nelse\n    prompt y\nelif a=2\n    prompt z\n", "after 'else'"),
            ("legacy_bracket_if_block", "[if role=work]\n    prompt x\n[/if]\n", "unexpected indentation"),
            ("legacy_bracket_if_inline", "[if role=work] prompt x\n", "invalid line"),
            ("legacy_ruleset_kw", "ruleset vitalio/agents-rules:core\n", "invalid line"),
            ("legacy_include_kw", "include first.txt\n", "invalid line"),
            ("legacy_dollar_kw", "$ echo hi\n", "invalid line"),
            ("legacy_var_kw", "var a=1\n", "invalid line"),
            ("legacy_expose_kw", "expose a\n", "invalid line"),
        ]:
            with self.subTest(syntax_error=label):
                (self.tmp / ".context.bundle").write_text(bad_spec, encoding="utf-8")
                r_bad = self._run([str(SCRIPT)], cwd=str(self.tmp))
                self.assertNotEqual(r_bad.returncode, 0, msg=r_bad.stdout)
                self.assertIn(err_sub, r_bad.stderr)

    def test_prepass_session_variables_precedence_and_subshell_caching(self):
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        todo_pkg = pkg_dir / "vitalio" / "todo-md" / "agents"
        todo_pkg.mkdir(parents=True, exist_ok=True)
        (todo_pkg / "todo.md").write_text(
            "# Description: Todo rule\n- Task management (`todo`): Manage `TODO.md`.\n",
            encoding="utf-8",
        )
        adapters_dir = pkg_dir / "agents" / "adapters"
        adapters_dir.mkdir(parents=True, exist_ok=True)
        (adapters_dir / "todo-md.bundle").write_text(
            "# Description: Todo-md adapter\n"
            "rule vitalio/todo-md\n"
            "if todo_md.role\n"
            "    let role={{todo_md.role:}}\n"
            "elif todo_md.status=WIP|NEXT\n"
            "    let role=work\n"
            "if todo_md.task\n"
            "    let task={{todo_md.task:}}\n"
            "if todo_md.title\n"
            "    let title={{todo_md.title:}}\n"
            "export role task title\n",
            encoding="utf-8",
        )
        (pkg_dir / "agents" / "role" / "work.md").write_text(
            "# Description: Universal Worker role\n- Role (Worker): Focus strictly on delivering the target task.\n",
            encoding="utf-8",
        )
        (pkg_dir / "agents" / "core" / "core.bundle").write_text(
            "# Description: Core axioms\n"
            "rule core/start\n"
            "rule core/ssot\n"
            "rule core/lang lang=English\n"
            "if role\n"
            "    rule role/{{role:}}\n",
            encoding="utf-8",
        )

        # 1. Trailing adapters/todo-md placed AFTER core still populates role/task/title for core in Pass 2
        counter_file = self.tmp / "subshell_count.txt"
        child_writer_1 = self.tmp / "writer1.bundle"
        child_writer_1.write_text(
            "let empty_export=\n"
            "export empty_export\n"
            "let shared_var=from_writer1\n"
            "let local_var=writer1_local\n"
            "export shared_var\n",
            encoding="utf-8",
        )
        child_writer_2 = self.tmp / "writer2.bundle"
        child_writer_2.write_text(
            "let empty_export=claimed_by_writer2\n"
            "let shared_var=from_writer2_ignored\n"
            "let root_let_var=from_writer2_ignored\n"
            "let cli_var=from_writer2_ignored\n"
            "let local_var=writer2_local\n"
            f"let dyn_var=$(\"{sys.executable}\" -c \"from pathlib import Path; p = Path({str(counter_file)!r}); n = int(p.read_text()) + 1 if p.exists() else 1; p.write_text(str(n)); print('dyn_val_' + str(n))\")\n"
            "export empty_export shared_var root_let_var cli_var dyn_var\n"
            "prompt Writer2 sees local={{local_var:}} shared={{shared_var:}} dyn={{dyn_var:}}\n",
            encoding="utf-8",
        )

        (self.tmp / ".context.bundle").write_text(
            "let root_let_var=from_root_let\n"
            "bundle vitalio/agents-rules:core\n"
            f"bundle {child_writer_1.as_posix()}\n"
            f"bundle {child_writer_2.as_posix()}\n"
            "bundle vitalio/agents-rules:adapters/todo-md\n"
            "prompt Root sees role={{role:}} task={{task:}} title={{title:}} shared={{shared_var:}} empty={{empty_export:}} root_let={{root_let_var:}} cli={{cli_var:}}\n",
            encoding="utf-8",
        )
        self._trust()

        upstream_todo = (
            "Bundle-Command: todo F39\n"
            "Bundle-Name: vitalio/todo-md\n"
            "Bundle-Boundary: todo123\n"
            "Task: F39\n"
            "Status: WIP\n"
            "Title: Pre-pass and stratification\n\n"
            "<!-- bundle:todo123:part {\"kind\": \"prompt\", \"id\": \"F39\", \"chain\": [\"vitalio/todo-md\"]} -->\n"
            "===== Prompt =====\n# WIP F39\n"
            "<!-- bundle:todo123:end -->\n"
        )
        r = self._run(
            [str(SCRIPT), "cli_var=from_cli"],
            cwd=str(self.tmp),
            input=upstream_todo,
        )
        self._assert_ok(r)
        # Dynamic let x=$(...) executed only once across Pass 1 and Pass 2
        self.assertEqual(counter_file.read_text(encoding="utf-8").strip(), "1")
        self.assertIn("Role: work\n", r.stdout)
        self.assertIn("Task: F39\n", r.stdout)
        self.assertIn("Title: Pre-pass and stratification\n", r.stdout)
        self.assertIn("Shared-Var: from_writer1\n", r.stdout)
        self.assertIn("Empty-Export: claimed_by_writer2\n", r.stdout)
        self.assertIn("Root-Let-Var: from_root_let\n", r.stdout)
        self.assertIn("Cli-Var: from_cli\n", r.stdout)
        self.assertIn("Dyn-Var: dyn_val_1\n", r.stdout)
        self.assertIn("Role (Worker): Focus strictly on delivering the target task.", r.stdout)
        self.assertIn("Writer2 sees local=writer2_local shared=from_writer1 dyn=dyn_val_1", r.stdout)
        self.assertIn(
            "Root sees role=work task=F39 title=Pre-pass and stratification "
            "shared=from_writer1 empty=claimed_by_writer2 root_let=from_root_let cli=from_cli",
            r.stdout,
        )

    def test_root_workdir_and_mount_directives_and_builtins(self):
        ws_dir = self.tmp / "workspace_hub"
        ws_dir.mkdir()
        target_repo = self.tmp / "actual_code_repo"
        target_repo.mkdir()
        (target_repo / "CVS").mkdir()
        (target_repo / "AGENTS.md").write_text("# Target Repo Agents\n", encoding="utf-8")
        (target_repo / "app.py").write_text("APP = 1\n", encoding="utf-8")
        (target_repo / "extra.py").write_text("EXTRA = 2\n", encoding="utf-8")

        mount_dir_1 = ws_dir / "shared_docs"
        mount_dir_1.mkdir()
        mount_file_2 = self.tmp / "external_notes.md"
        mount_file_2.write_text("notes\n", encoding="utf-8")

        (ws_dir / "local_helper.bundle").write_text(
            "if .vcs=cvs\n"
            "    rule vitalio/agents-rules:vcs/cvs\n"
            "prompt helper_wdir={{.workdir:}} helper_dir={{.dir:}} helper_os={{.os:}} helper_vcs={{.vcs:}}\n",
            encoding="utf-8",
        )
        # Note: local_helper.bundle is placed BEFORE workdir in .context.bundle to verify Pass 1 pre-pass evaluation
        (ws_dir / ".context.bundle").write_text(
            "bundle ./local_helper.bundle\n"
            "workdir ../actual_code_repo\n"
            "mount ./shared_docs ../external_notes.md\n"
            "mount ./shared_docs\n"
            "let dyn_pwd=$(pwd)\n"
            "export dyn_pwd\n"
            "file AGENTS.md app.py\n"
            "cmd context --tree\n"
            "cmd pwd\n",
            encoding="utf-8",
        )
        self._trust(ws_dir)

        r = self._run([str(SCRIPT), "extra.py"], cwd=str(ws_dir))
        self._assert_ok(r)
        self.assertIn(f"Bundle-Workdir: {target_repo.resolve()}\n", r.stdout)
        self.assertNotIn(f"\nWorkdir: {target_repo.resolve()}\n", r.stdout)
        self.assertIn(
            f"Bundle-Mount: {mount_dir_1.resolve()}, {mount_file_2.resolve()}\n",
            r.stdout,
        )
        self.assertIn(f"Dyn-Pwd: {target_repo.resolve()}\n", r.stdout)
        self.assertIn("CVS workflow & safety:", r.stdout)
        self.assertIn("===== $ cat AGENTS.md =====\n# Target Repo Agents", r.stdout)
        self.assertIn("===== $ cat app.py =====\nAPP = 1", r.stdout)
        self.assertIn("===== $ cat extra.py =====\nEXTRA = 2", r.stdout)
        self.assertIn("actual_code_repo/\n", r.stdout)
        self.assertIn(f"===== $ pwd =====\n{target_repo.resolve()}\n", r.stdout)
        self.assertIn(
            f"helper_wdir={target_repo.resolve()} helper_dir={ws_dir.resolve()} "
            f"helper_os={'macos' if sys.platform == 'darwin' else 'linux'} helper_vcs=cvs",
            r.stdout,
        )

        # --plain omits Bundle-Workdir and Bundle-Mount and does not emit an unprefixed Workdir header
        r_plain = self._run([str(SCRIPT), "--plain"], cwd=str(ws_dir))
        self._assert_ok(r_plain)
        self.assertNotIn("Bundle-Workdir:", r_plain.stdout)
        self.assertNotIn("Bundle-Mount:", r_plain.stdout)
        self.assertNotIn(f"Workdir: {target_repo.resolve()}\n", r_plain.stdout)
        self.assertIn(f"Dyn-Pwd: {target_repo.resolve()}\n", r_plain.stdout)

        # Root header directive: normalization, Bundle-Pre-Run/Bundle-Post-Run, Bundle-Workdir/Bundle-Mount handlers,
        # variable interpolation, context header override, duplicate warnings, child/transport ignore warnings,
        # export Bundle-* rejection, stdin Bundle-* filtering, --trust gating, and --compile round-trip.
        hdr_ws = self.tmp / "header_workspace"
        hdr_ws.mkdir()
        alt_repo = self.tmp / "header_alt_repo"
        alt_repo.mkdir()
        (alt_repo / ".git").mkdir()
        (alt_repo / "item.txt").write_text("ALT_ITEM\n", encoding="utf-8")
        m_one = hdr_ws / "m_one"
        m_one.mkdir()
        m_two = hdr_ws / "m_two"
        m_two.mkdir()

        child_with_hdr = hdr_ws / "child_hdr.bundle"
        child_with_hdr.write_text(
            "header Bundle-Pre-Run: echo child_hack\n"
            "prompt child_ran_ok\n",
            encoding="utf-8",
        )
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        (pkg_dir / "agents" / "ext_hdr.bundle").write_text(
            "header Bundle-Post-Run: echo ext_hack\n"
            "rule core/ssot\n",
            encoding="utf-8",
        )

        (hdr_ws / ".context.bundle").write_text(
            "let sb_num=1\n"
            "let role=plan\n"
            "export role\n"
            "if !custom_flag and .os=linux|macos or mode=force\n"
            "    header Bundle-Pre-Run: source /usr/local/bin/jtools_functions.sh && sb {{sb_num:0}}\n"
            "    header bundle-post-run sed '/SECRET/d'\n"
            "    header bundle-workdir ../header_alt_repo\n"
            "    header bundle-mount ./m_one ./m_two ./m_one\n"
            "    header role work\n"
            "    header X-Custom_Tag: tag_{{sb_num}}\n"
            "bundle ./child_hdr.bundle\n"
            "bundle vitalio/agents-rules:ext_hdr\n"
            "file item.txt\n"
            "prompt wdir={{.workdir}} vcs={{.vcs}}\n",
            encoding="utf-8",
        )

        # Untrusted spec with header directive fails closed and lists pending header in stderr
        r_untrusted_hdr = self._run([str(SCRIPT)], cwd=str(hdr_ws))
        self.assertNotEqual(r_untrusted_hdr.returncode, 0)
        self.assertIn("untrusted .context.bundle", r_untrusted_hdr.stderr)
        self.assertIn("header Bundle-Pre-Run:", r_untrusted_hdr.stderr)

        # Trusting allows header directives to execute, and modifying a header invalidates trust
        self._trust(hdr_ws)
        piped_with_rogue_bundle_hdrs = (
            "Bundle-Protocol: 1\n"
            "Bundle-Name: vitalio/todo-md\n"
            "Bundle-Boundary: uphdr1\n"
            "Bundle-Pre-Run: echo injected_pre_run\n"
            "Bundle-Post-Run: echo injected_post_run\n"
            "Bundle-Mount: /injected/mount\n"
            "Task: F49\n\n"
            "<!-- bundle:uphdr1:part {\"kind\": \"prompt\", \"id\": \"F49\", \"chain\": [\"vitalio/todo-md\"]} -->\n"
            "===== Prompt =====\nPiped F49\n"
            "<!-- bundle:uphdr1:end -->\n"
        )
        r_hdr_ok = self._run([str(SCRIPT)], cwd=str(hdr_ws), input=piped_with_rogue_bundle_hdrs)
        self._assert_ok(r_hdr_ok)
        self.assertIn(f"Bundle-Workdir: {alt_repo.resolve()}\n", r_hdr_ok.stdout)
        self.assertIn(f"Bundle-Mount: {m_one.resolve()}, {m_two.resolve()}\n", r_hdr_ok.stdout)
        self.assertIn("Bundle-Pre-Run: source /usr/local/bin/jtools_functions.sh && sb 1\n", r_hdr_ok.stdout)
        self.assertIn("Bundle-Post-Run: sed '/SECRET/d'\n", r_hdr_ok.stdout)
        self.assertIn("Role: work\n", r_hdr_ok.stdout)
        self.assertNotIn("Role: plan\n", r_hdr_ok.stdout)
        self.assertIn("X-Custom-Tag: tag_1\n", r_hdr_ok.stdout)
        self.assertNotIn("injected_pre_run", r_hdr_ok.stdout)
        self.assertNotIn("injected_post_run", r_hdr_ok.stdout)
        self.assertNotIn("/injected/mount", r_hdr_ok.stdout)
        self.assertIn(f"wdir={alt_repo.resolve()} vcs=git", r_hdr_ok.stdout)
        self.assertIn(
            "warning: ignored 'header Bundle-Pre-Run: echo child_hack' in local bundle ./child_hdr.bundle "
            "(only allowed in root .context.bundle)",
            r_hdr_ok.stderr,
        )
        self.assertIn(
            "warning: ignored 'header Bundle-Post-Run: echo ext_hack' in external bundle vitalio/agents-rules:ext_hdr "
            "(only allowed in root .context.bundle)",
            r_hdr_ok.stderr,
        )

        # --plain omits Bundle-Pre-Run / Bundle-Post-Run while keeping context headers (Role, X-Custom-Tag)
        r_hdr_plain = self._run([str(SCRIPT), "--plain"], cwd=str(hdr_ws))
        self._assert_ok(r_hdr_plain)
        self.assertNotIn("Bundle-Pre-Run:", r_hdr_plain.stdout)
        self.assertNotIn("Bundle-Post-Run:", r_hdr_plain.stdout)
        self.assertIn("Role: work\n", r_hdr_plain.stdout)
        self.assertIn("X-Custom-Tag: tag_1\n", r_hdr_plain.stdout)

        # Outgoing header and export values collapse \r, \n, and \0 into single spaces
        mod = self._load_bundle_module()
        sanitized_body, _ = mod.build_bundle(
            work_dir=hdr_ws,
            spec_text="export dirty_var\nheader X-Dirty-Hdr: {{dirty_hdr}}\nprompt clean\n",
            cli_vars={
                "dirty_var": "val1\nval2\r\nval3\0val4",
                "dirty_hdr": "line1\r\nline2\0line3",
            },
        )
        self.assertIn("Dirty-Var: val1 val2 val3 val4\n", sanitized_body)
        self.assertIn("X-Dirty-Hdr: line1 line2 line3\n", sanitized_body)

        # --compile round-trip with header and upgraded if condition syntax carries trust and runs offline
        r_comp_hdr = self._run([str(SCRIPT), "--compile", "-C", str(hdr_ws)], cwd=str(hdr_ws))
        self._assert_ok(r_comp_hdr)
        self.assertIn("trusted", r_comp_hdr.stdout)
        r_from_comp = self._run([str(SCRIPT), "-f", "AGENTS.md"], cwd=str(hdr_ws))
        self._assert_ok(r_from_comp)
        self.assertIn("Bundle-Pre-Run: source /usr/local/bin/jtools_functions.sh && sb 1\n", r_from_comp.stdout)
        self.assertIn("Bundle-Post-Run: sed '/SECRET/d'\n", r_from_comp.stdout)
        (hdr_ws / "AGENTS.md").unlink()

        # Duplicate header override warnings and reserved transport header ignore warnings
        (hdr_ws / ".context.bundle").write_text(
            "workdir .\n"
            "header bundle-workdir ../header_alt_repo\n"
            "mount ./m_one\n"
            "header Bundle-Mount: ./m_two\n"
            "header Bundle-Pre-Run: echo first\n"
            "header bundle-pre-run echo second\n"
            "header Bundle-Protocol: 99\n"
            "header Bundle-Boundary: custom_nonce\n"
            "header Bundle-Name: spoofing/pkg\n"
            "header Bundle-Command: spoofed_cmd\n"
            "prompt dup_test\n",
            encoding="utf-8",
        )
        self._trust(hdr_ws)
        r_dup = self._run([str(SCRIPT)], cwd=str(hdr_ws))
        self._assert_ok(r_dup)
        self.assertIn(f"Bundle-Workdir: {alt_repo.resolve()}\n", r_dup.stdout)
        self.assertIn(f"Bundle-Mount: {m_two.resolve()}\n", r_dup.stdout)
        self.assertNotIn(str(m_one.resolve()), r_dup.stdout)
        self.assertIn("Bundle-Pre-Run: echo second\n", r_dup.stdout)
        self.assertNotIn("Bundle-Pre-Run: echo first", r_dup.stdout)
        self.assertIn("Bundle-Protocol: 1\n", r_dup.stdout)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", r_dup.stdout)
        self.assertEqual(
            r_dup.stderr.count("warning: duplicate header 'Bundle-Workdir' in .context.bundle; overriding previous value"),
            1,
        )
        self.assertEqual(
            r_dup.stderr.count("warning: duplicate header 'Bundle-Mount' in .context.bundle; overriding previous value"),
            1,
        )
        self.assertEqual(
            r_dup.stderr.count("warning: duplicate header 'Bundle-Pre-Run' in .context.bundle; overriding previous value"),
            1,
        )
        for reserved_h in ("Bundle-Protocol", "Bundle-Boundary", "Bundle-Name", "Bundle-Command"):
            self.assertIn(
                f"warning: ignored reserved transport header {reserved_h!r} in .context.bundle",
                r_dup.stderr,
            )

        # Negative tests for workdir, mount, header, export Bundle-*, and read-only leading-dot builtins
        (ws_dir / "bad_child_wdir.bundle").write_text("workdir .\n", encoding="utf-8")
        (ws_dir / "bad_child_mount.bundle").write_text("mount .\n", encoding="utf-8")
        for label, bad_spec, expected_err in (
            (
                "duplicate_workdir",
                "workdir ../actual_code_repo\nworkdir .\n",
                "duplicate 'workdir' directive",
            ),
            (
                "missing_workdir_path",
                "workdir ./nonexistent_dir\n",
                "workdir directory not found",
            ),
            (
                "workdir_not_a_dir",
                "workdir ../external_notes.md\n",
                "workdir path is not a directory",
            ),
            (
                "workdir_missing_arg",
                "workdir\n",
                "expected 'workdir <path>'",
            ),
            (
                "missing_mount_path",
                "mount ./nonexistent_mount\n",
                "mount path not found",
            ),
            (
                "mount_missing_arg",
                "mount\n",
                "expected 'mount <path...>'",
            ),
            (
                "workdir_in_child_bundle",
                "bundle ./bad_child_wdir.bundle\n",
                "'workdir' directive is only allowed in root .context.bundle",
            ),
            (
                "mount_in_child_bundle",
                "bundle ./bad_child_mount.bundle\n",
                "'mount' directive is only allowed in root .context.bundle",
            ),
            (
                "let_dot_builtin",
                "let .workdir=/tmp\n",
                "leading-dot builtin variables are read-only",
            ),
            (
                "export_dot_builtin",
                "export .workdir\n",
                "leading-dot builtin variables are read-only",
            ),
            (
                "export_bundle_underscore",
                "let bundle_pre_run=echo hi\nexport bundle_pre_run\n",
                "cannot export reserved 'Bundle-*' system header 'bundle_pre_run'",
            ),
            (
                "export_bundle_hyphen",
                "export Bundle-Post-Run\n",
                "cannot export reserved 'Bundle-*' system header 'Bundle-Post-Run'",
            ),
            (
                "header_missing_args",
                "header\n",
                "expected 'header <Key>[:] <Value>'",
            ),
            (
                "header_missing_value",
                "header Bundle-Pre-Run:\n",
                "expected 'header <Key>[:] <Value>'",
            ),
        ):
            with self.subTest(bad_case=label):
                (ws_dir / ".context.bundle").write_text(bad_spec, encoding="utf-8")
                self._trust(ws_dir)
                r_bad = self._run([str(SCRIPT)], cwd=str(ws_dir))
                self.assertNotEqual(r_bad.returncode, 0, msg=r_bad.stdout)
                self.assertIn(expected_err, r_bad.stderr)

    def test_nested_if_and_else_fallthrough_conditions_join_with_and(self):
        (self.tmp / ".git").mkdir(exist_ok=True)
        agents_dir = self.tmp / "agents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        (agents_dir / "child_lifecycle.bundle").write_text(
            "# Description: Child lifecycle bundle\n"
            "if role=work|design|review\n"
            "    if lifecycle=1\n"
            "        rule vitalio/agents-rules:vcs/git\n"
            "if role=plan\n"
            "    rule vitalio/agents-rules:role/plan\n"
            "elif task=OTHER\n"
            "    rule vitalio/agents-rules:role/audit\n"
            "else\n"
            "    if .vcs=git\n"
            "        rule vitalio/agents-rules:core/lang\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            "let role=work\n"
            "let lifecycle=1\n"
            "if .os!=windows\n"
            "    if .vcs=git\n"
            "        rule vitalio/agents-rules:core/ssot\n"
            "if role=work|design|review\n"
            "    if lifecycle=1\n"
            "        bundle agents/child_lifecycle.bundle\n"
            "prompt Nested if and else condition test\n",
            encoding="utf-8",
        )
        r_build = self._run([str(SCRIPT)], cwd=str(self.tmp))
        self._assert_ok(r_build)
        _, frags = self._extract_fragments(r_build.stdout)
        rule_ids = [m["id"] for m, _ in frags if m["kind"] == "rule"]
        self.assertEqual(
            rule_ids,
            [
                "vitalio/agents-rules:core/ssot",
                "vitalio/context-bundle:context",
                "vitalio/agents-rules:vcs/git",
                "vitalio/agents-rules:core/lang",
            ],
        )

        r_verbose = self._run([str(SCRIPT), "-v", "--plain"], cwd=str(self.tmp))
        self._assert_ok(r_verbose)
        self.assertIn(
            "# [bundle agents/child_lifecycle.bundle -> "
            "if role=work|design|review and lifecycle=1 and role!=plan and task!=OTHER and .vcs=git "
            "rule vitalio/agents-rules:core/lang -> agents/core/lang.md]",
            r_verbose.stdout,
        )

        # Verify elif after non-invariant if is classified as Layer 2 and carries negated prior condition,
        # while purely invariant if/elif/else stays in Layer 1
        cur_os = "macos" if sys.platform == "darwin" else "linux"
        other_os = "linux" if cur_os == "macos" else "macos"
        (self.tmp / ".context.bundle").write_text(
            f"if .os={other_os}\n"
            "    rule vitalio/agents-rules:role/plan\n"
            "elif .vcs=git\n"
            "    rule vitalio/agents-rules:core/ssot\n"
            "if role=plan\n"
            "    rule vitalio/agents-rules:role/audit\n"
            f"elif .os={cur_os}\n"
            "    rule vitalio/agents-rules:core/lang\n"
            "prompt Elif invariance check\n",
            encoding="utf-8",
        )
        r_elif = self._run([str(SCRIPT), "-v", "role=work"], cwd=str(self.tmp))
        self._assert_ok(r_elif)
        _, elif_frags = self._extract_fragments(r_elif.stdout)
        elif_rule_ids = [m["id"] for m, _ in elif_frags if m["kind"] == "rule"]
        self.assertEqual(
            elif_rule_ids,
            [
                "vitalio/agents-rules:core/ssot",
                "vitalio/context-bundle:context",
                "vitalio/agents-rules:core/lang",
            ],
        )
        self.assertIn(
            f"# [if .os!={other_os} and .vcs=git rule vitalio/agents-rules:core/ssot -> agents/core/ssot.md]",
            r_elif.stdout,
        )
        self.assertIn(
            f"# [if role!=plan and .os={cur_os} rule vitalio/agents-rules:core/lang -> agents/core/lang.md]",
            r_elif.stdout,
        )

        # Nested if/elif/else inside outer branch in --list uses grammatical negated conditions
        (agents_dir / "nested_branches.bundle").write_text(
            "# Description: Nested elif/else catalog check\n"
            "if role=work\n"
            "    if lifecycle=1\n"
            "        rule vitalio/agents-rules:vcs/git\n"
            "    elif lifecycle=2\n"
            "        rule vitalio/agents-rules:role/audit\n"
            "    else\n"
            "        rule vitalio/agents-rules:core/ssot\n",
            encoding="utf-8",
        )
        r_list = self._run([str(SCRIPT), "--list", str(self.tmp)], cwd=str(self.tmp))
        self._assert_ok(r_list)
        self.assertIn("if role=plan rule vitalio/agents-rules:role/plan", r_list.stdout)
        self.assertIn("elif task=OTHER rule vitalio/agents-rules:role/audit", r_list.stdout)
        self.assertIn(
            "if role=work|design|review and lifecycle=1 rule vitalio/agents-rules:vcs/git",
            r_list.stdout,
        )
        self.assertIn(
            "if role!=plan and task!=OTHER and .vcs=git rule vitalio/agents-rules:core/lang",
            r_list.stdout,
        )
        self.assertIn(
            "if role=work and lifecycle!=1 and lifecycle=2 rule vitalio/agents-rules:role/audit",
            r_list.stdout,
        )
        self.assertIn(
            "if role=work and lifecycle!=1 and lifecycle!=2 rule vitalio/agents-rules:core/ssot",
            r_list.stdout,
        )
        self.assertNotIn("if else", r_list.stdout)
        self.assertNotIn("and elif", r_list.stdout)
        self.assertNotIn("and else", r_list.stdout)

    def test_standalone_bundle_spec_module_two_pass_eval(self):
        spec_mod = importlib.import_module("src.bundle_spec")
        self.assertFalse(hasattr(spec_mod, "_bundle_spec_run_cmd"))
        trust_mod = importlib.import_module("src.trust")
        spec = self.tmp / ".context.bundle"
        spec.write_text("let tag=$(printf standalone_ok)\nexport tag\nprompt val={{tag}}\n", encoding="utf-8")
        trust_mod.trust_spec_file(spec)
        rt_state = {}
        entries = spec_mod.parse_spec(
            spec.read_text(encoding="utf-8"),
            work_dir=self.tmp,
            root_spec_file=spec,
            runtime_state=rt_state,
        )
        self.assertEqual([e[1] for e in entries if e[0] == "prompt"], ["val=standalone_ok"])

    def test_cmd_directive_option_parsing_interpolation_and_validation(self):
        spec_mod = importlib.import_module("src.bundle_spec")
        hdr_mod = importlib.import_module("src.header")
        self.assertEqual(hdr_mod.DEFAULT_MAX_CMD_TOKENS, 16000)

        child = self.tmp / "export_cmd_limits.bundle"
        child.write_text(
            "let exported_tok=320\n"
            "export exported_tok\n",
            encoding="utf-8",
        )
        spec_text = (
            "let local_lines=12\n"
            "cmd git status -sb\n"
            "cmd (printf subshell_ok)\n"
            "cmd(max_tokens={{exported_tok}}, max_lines={{local_lines}}, nonempty=1) git diff --stat\n"
            "cmd(max_tokens=0 max_lines={{cli_lines:25}} nonempty=0) printf space_sep\n"
            "cmd(max_tokens=90,nonempty=1) printf tight_comma\n"
            f"bundle {child.as_posix()}\n"
        )
        rt: dict[str, object] = {}
        entries = spec_mod.parse_spec(
            spec_text,
            work_dir=self.tmp,
            cli_vars={"cli_lines": "40"},
            runtime_state=rt,
        )
        cmd_entries = [val for kind, val, _cond, _chain in entries if kind == "cmd"]
        self.assertEqual(
            cmd_entries,
            [
                "git status -sb",
                "(printf subshell_ok)",
                "git diff --stat",
                "printf space_sep",
                "printf tight_comma",
            ],
        )
        self.assertEqual(
            rt["cmd_options"],
            [
                spec_mod.CmdOptions(max_tokens=16000, max_lines=0, nonempty=False),
                spec_mod.CmdOptions(max_tokens=16000, max_lines=0, nonempty=False),
                spec_mod.CmdOptions(max_tokens=320, max_lines=12, nonempty=True),
                spec_mod.CmdOptions(max_tokens=0, max_lines=40, nonempty=False),
                spec_mod.CmdOptions(max_tokens=90, max_lines=0, nonempty=True),
            ],
        )

        invalid_cases = (
            ("cmd() echo hi", "empty options"),
            ("cmd(   ) echo hi", "empty options"),
            ("cmd(max_tokens=10 echo hi", "missing closing ')'"),
            ("cmd(max_tokens=10)", "missing shell command after ')'"),
            ("cmd(max_tokens=10)echo hi", "expected whitespace after ')'"),
            ("cmd(max_tokens) echo hi", "expected key=value"),
            ("cmd(=10) echo hi", "expected key=value"),
            ("cmd(max_tokens = 10) echo hi", "expected key=value"),
            ("cmd(max_tokens=10,) echo hi", "empty option around ','"),
            ("cmd(,max_tokens=10) echo hi", "empty option around ','"),
            ("cmd(max_tokens=10,,max_lines=5) echo hi", "empty option around ','"),
            ("cmd(timeout=5) echo hi", "unknown cmd(...) option 'timeout'"),
            ("cmd(max_tokens=-1) echo hi", "invalid max_tokens value '-1'"),
            ("cmd(max_tokens=abc) echo hi", "invalid max_tokens value 'abc'"),
            ("cmd(max_tokens=1.5) echo hi", "invalid max_tokens value '1.5'"),
            ("cmd(max_tokens=) echo hi", "invalid max_tokens value ''"),
            ("cmd(max_lines=-3) echo hi", "invalid max_lines value '-3'"),
            ("cmd(max_lines=xyz) echo hi", "invalid max_lines value 'xyz'"),
            ("cmd(nonempty=2) echo hi", "invalid nonempty value '2'"),
            ("cmd(nonempty=true) echo hi", "invalid nonempty value 'true'"),
            ("cmd(nonempty=-1) echo hi", "invalid nonempty value '-1'"),
            ("cmd(max_tokens={{unset_tok}}) echo hi", "invalid max_tokens value ''"),
        )
        for bad_spec, expected_diag in invalid_cases:
            with self.subTest(bad_spec=bad_spec):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as cm:
                    spec_mod.parse_spec(bad_spec + "\n", work_dir=self.tmp)
                self.assertEqual(cm.exception.code, 2)
                self.assertIn(expected_diag, err_buf.getvalue())

        with self.subTest(case="closing paren in interpolated variable cannot break out of cmd(...)"):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as cm:
                spec_mod.parse_spec(
                    "cmd(max_tokens={{injected}}) git status -sb\n",
                    work_dir=self.tmp,
                    cli_vars={"injected": "10) && echo pwned"},
                )
            self.assertEqual(cm.exception.code, 2)
            self.assertIn("invalid max_tokens value '10)'", err_buf.getvalue())


    def test_directive_scope_options_defaults_and_validation(self):
        spec_mod = importlib.import_module("src.bundle_spec")
        trust_mod = importlib.import_module("src.trust")
        (self.tmp / "AGENTS.md").write_text("# Root Agents\nLine 2\n", encoding="utf-8")
        (self.tmp / "README.md").write_text("# Readme\n", encoding="utf-8")
        sub_dir = self.tmp / "sub"
        sub_dir.mkdir()
        (sub_dir / "AGENTS.md").write_text("# Sub Agents\n", encoding="utf-8")
        child = self.tmp / "child_scope.bundle"
        child.write_text(
            "file AGENTS.md\n"
            "file(system) README.md\n"
            "cmd(system) printf child_sys\n"
            "prompt(scope=system) Child sys prompt\n",
            encoding="utf-8",
        )
        spec_file = self.tmp / ".context.bundle"
        spec_file.write_text(
            "let sc_sys=system\n"
            "let sc_usr=user\n"
            "file AGENTS.md\n"
            "file ./AGENTS.md\n"
            "file(user) AGENTS.md\n"
            "file(scope=user) AGENTS.md\n"
            "file AGENTS.md:1-1\n"
            "file sub/AGENTS.md\n"
            "file *.md\n"
            "file(system) sub/AGENTS.md\n"
            "file(scope={{sc_sys}}) README.md\n"
            "file $(printf AGENTS.md)\n"
            "file({{sc_usr}}) $(printf README.md)\n"
            "cmd(system, max_tokens=120) printf root_sys\n"
            "cmd(max_lines=5 scope={{sc_sys}} nonempty=1) printf root_sys_kv\n"
            "cmd(user) printf root_usr\n"
            "prompt Default user prompt\n"
            "prompt(system) Explicit sys prompt\n"
            "prompt(scope={{sc_usr}}) Explicit user prompt\n"
            f"bundle {child.as_posix()}\n",
            encoding="utf-8",
        )
        trust_mod.trust_spec_file(spec_file)
        rt: dict[str, object] = {}
        entries = spec_mod.parse_spec(
            spec_file.read_text(encoding="utf-8"),
            work_dir=self.tmp,
            root_spec_file=spec_file,
            runtime_state=rt,
        )
        file_pairs = list(zip([v for k, v, _c, _ch in entries if k == "file"], rt["file_scopes"]))
        self.assertEqual(
            file_pairs,
            [
                ("AGENTS.md", "system"),
                ("./AGENTS.md", "system"),
                ("AGENTS.md", "user"),
                ("AGENTS.md", "user"),
                ("AGENTS.md:1-1", "user"),
                ("sub/AGENTS.md", "user"),
                ("*.md", "user"),
                ("sub/AGENTS.md", "system"),
                ("README.md", "system"),
                ("AGENTS.md", "user"),
                ("README.md", "user"),
                ("AGENTS.md", "user"),
                ("README.md", "system"),
            ],
        )
        self.assertEqual(
            rt["cmd_options"],
            [
                spec_mod.CmdOptions(max_tokens=120, max_lines=0, nonempty=False, scope="system"),
                spec_mod.CmdOptions(max_tokens=16000, max_lines=5, nonempty=True, scope="system"),
                spec_mod.CmdOptions(max_tokens=16000, max_lines=0, nonempty=False, scope="user"),
                spec_mod.CmdOptions(max_tokens=16000, max_lines=0, nonempty=False, scope="system"),
            ],
        )
        prompt_pairs = list(zip([v for k, v, _c, _ch in entries if k == "prompt"], rt["prompt_scopes"]))
        self.assertEqual(
            prompt_pairs,
            [
                ("Default user prompt", "user"),
                ("Explicit sys prompt", "system"),
                ("Explicit user prompt", "user"),
                ("Child sys prompt", "system"),
            ],
        )

        bad_scope_specs = (
            ("file() AGENTS.md", "empty options"),
            ("file(   ) AGENTS.md", "empty options"),
            ("file(system,) AGENTS.md", "empty option around ','"),
            ("file(admin) AGENTS.md", "invalid file(...) scope option 'admin'"),
            ("file(scope=admin) AGENTS.md", "invalid scope value 'admin'"),
            ("file(scope=) AGENTS.md", "invalid scope value ''"),
            ("file(max_tokens=10) AGENTS.md", "unknown file(...) option 'max_tokens'"),
            ("file(system, user) AGENTS.md", "duplicate scope option"),
            ("file(system, scope=system) AGENTS.md", "duplicate scope option"),
            ("file(system AGENTS.md", "missing closing ')'"),
            ("file(system)AGENTS.md", "expected whitespace after ')'"),
            ("file(system)", "missing file target after ')'"),
            ("file(system) $(git diff --name-only)", "cannot use 'system' scope on dynamic 'file $(...)'"),
            ("file(scope=system) $(printf README.md)", "cannot use 'system' scope on dynamic 'file $(...)'"),
            ("let s=system\nfile({{s}}) $(printf README.md)", "cannot use 'system' scope on dynamic 'file $(...)'"),
            ("cmd(scope=admin) echo hi", "invalid scope value 'admin'"),
            ("cmd(scope=) echo hi", "invalid scope value ''"),
            ("cmd(system, user) echo hi", "duplicate scope option"),
            ("cmd(scope=user, system) echo hi", "duplicate scope option"),
            ("prompt() hi", "empty options"),
            ("prompt(admin) hi", "invalid prompt(...) scope option 'admin'"),
            ("prompt(scope=admin) hi", "invalid scope value 'admin'"),
            ("prompt(nonempty=1) hi", "unknown prompt(...) option 'nonempty'"),
            ("prompt(user, system) hi", "duplicate scope option"),
            ("prompt(system hi", "missing closing ')'"),
            ("prompt(system)hi", "expected whitespace after ')'"),
            ("prompt(system)", "missing prompt text after ')'"),
            ("file({{sc}} AGENTS.md", "missing closing ')'"),
            ("file({{sc}})", "missing file target after ')'"),
            ("file({{sc}})AGENTS.md", "expected whitespace after ')'"),
            ("file({{unset_sc}}) AGENTS.md", "empty options"),
            ("file(scope={{unset_sc}}) AGENTS.md", "invalid scope value ''"),
            ("prompt({{sc}} hi", "missing closing ')'"),
            ("prompt({{sc}})", "missing prompt text after ')'"),
            ("prompt({{sc}})hi", "expected whitespace after ')'"),
            ("prompt({{unset_sc}}) hi", "empty options"),
            ("prompt(scope={{unset_sc}}) hi", "invalid scope value ''"),
        )
        for bad_spec, expected_diag in bad_scope_specs:
            with self.subTest(bad_spec=bad_spec):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as cm:
                    spec_mod.parse_spec(bad_spec + "\n", work_dir=self.tmp)
                self.assertEqual(cm.exception.code, 2)
                self.assertIn(expected_diag, err_buf.getvalue())

        # Forward-exported scope variables on file(...), prompt(...), and dynamic file(...) ahead of exporter
        exporter = self.tmp / "export_scopes.bundle"
        exporter.write_text(
            "let sc_sys=system\n"
            "let sc_usr=user\n"
            "export sc_sys sc_usr\n",
            encoding="utf-8",
        )
        fwd_spec = self.tmp / "fwd.bundle"
        fwd_spec.write_text(
            "file({{sc_sys}}) README.md\n"
            "file(scope={{sc_usr}}) AGENTS.md\n"
            "file({{sc_usr}}) $(printf README.md)\n"
            "file(scope={{sc_usr}}) $(printf sub/AGENTS.md)\n"
            "cmd({{sc_sys}}) printf fwd_sys_cmd\n"
            "prompt({{sc_sys}}) Forward sys prompt\n"
            "prompt(scope={{sc_usr}}) Forward user prompt\n"
            f"bundle {exporter.as_posix()}\n",
            encoding="utf-8",
        )
        trust_mod.trust_spec_file(fwd_spec)
        rt_fwd: dict[str, object] = {}
        fwd_entries = spec_mod.parse_spec(
            fwd_spec.read_text(encoding="utf-8"),
            work_dir=self.tmp,
            root_spec_file=fwd_spec,
            runtime_state=rt_fwd,
        )
        self.assertEqual(
            list(zip([v for k, v, _c, _ch in fwd_entries if k == "file"], rt_fwd["file_scopes"])),
            [
                ("README.md", "system"),
                ("AGENTS.md", "user"),
                ("README.md", "user"),
                ("sub/AGENTS.md", "user"),
            ],
        )
        self.assertEqual(rt_fwd["cmd_options"], [spec_mod.CmdOptions(scope="system")])
        self.assertEqual(
            list(zip([v for k, v, _c, _ch in fwd_entries if k == "prompt"], rt_fwd["prompt_scopes"])),
            [
                ("Forward sys prompt", "system"),
                ("Forward user prompt", "user"),
            ],
        )

        marker = self.tmp / "should_not_run.txt"
        for opt_form in ('{{sc_sys}}', 'scope={{sc_sys}}'):
            with self.subTest(forward_dynamic_system_opt=opt_form):
                fwd_bad = (
                    f"file({opt_form}) $(printf README.md && : > {marker.as_posix()})\n"
                    f"bundle {exporter.as_posix()}\n"
                )
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as cm:
                    spec_mod.parse_spec(fwd_bad, work_dir=self.tmp)
                self.assertEqual(cm.exception.code, 2)
                diag = err_buf.getvalue()
                self.assertIn("cannot use 'system' scope on dynamic 'file " + chr(36) + "(...)'", diag)
                self.assertNotIn("empty options", diag)
                self.assertFalse(marker.exists())

    def test_empty_let_rebinds_and_is_not_inherited(self):
        (self.tmp / "child.bundle").write_text(
            "let a=child_default\n"
            "prompt child a=[{{a}}] b=[{{b:bdef}}]\n",
            encoding="utf-8",
        )
        (self.tmp / "r.md").write_text(
            "# Description: Empty-value probe rule\n"
            "- Probe a=[{{a:rdef}}] c=[{{c:cdef}}]\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            "let a=stale_a\n"
            "let a=\n"
            "prompt top a=[{{a:da}}]\n"
            "if a\n"
            "    prompt top if-a true\n"
            "else\n"
            "    prompt top if-a false\n"
            "if !a\n"
            "    prompt top not-a true\n"
            "let b=stale_b\n"
            "if .os\n"
            "    let b=\n"
            "prompt inif b=[{{b}}]\n"
            "if b\n"
            "    prompt inif if-b true\n"
            "let c=seed\n"
            "let c=$(true)\n"
            "prompt dyn c=[{{c}}]\n"
            "if !c\n"
            "    prompt dyn not-c true\n"
            "bundle ./child.bundle\n"
            "rule ./r.md\n",
            encoding="utf-8",
        )
        self._trust()
        r = self._run([str(SCRIPT)], cwd=str(self.tmp))
        self._assert_ok(r)
        for expected in (
            "top a=[]\n",
            "top if-a false\n",
            "top not-a true\n",
            "inif b=[]\n",
            "dyn c=[]\n",
            "dyn not-c true\n",
            "child a=[child_default] b=[bdef]\n",
            "- Probe a=[rdef] c=[cdef]\n",
        ):
            with self.subTest(expected=expected):
                self.assertEqual(r.stdout.count(expected), 1)
        for stale in ("top if-a true", "inif if-b true", "stale_a", "stale_b", "seed"):
            with self.subTest(stale=stale):
                self.assertEqual(r.stdout.count(stale), 0)

    def test_empty_let_never_claims_export(self):
        (self.tmp / "writer.bundle").write_text(
            "let x=from_writer\n"
            "export x\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            "let y=root_value\n"
            "export y\n"
            "let y=\n"
            "let x=\n"
            "bundle ./writer.bundle\n"
            "prompt root x=[{{x}}] y=[{{y}}]\n",
            encoding="utf-8",
        )
        r = self._run([str(SCRIPT)], cwd=str(self.tmp))
        self._assert_ok(r)
        self.assertEqual(r.stdout.count("X: from_writer\n"), 1)
        self.assertEqual(r.stdout.count("root x=[from_writer] y=[]\n"), 1)
        self.assertEqual(r.stdout.count("root_value"), 0)
        self.assertEqual(r.stdout.count("\nY:"), 0)


if __name__ == "__main__":
    unittest.main()
