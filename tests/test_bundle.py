#!/usr/bin/env python3
"""Bundle stream assembly, subprocess execution, compiled source selection, and fragment tests for context-bundle."""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import AgentsBundleTestCase, SCRIPT, _TtyStringIO


class TestBundle(AgentsBundleTestCase):
    def test_bundle_rule_if_conditions_and_cmd_directives(self):
        cur_os = "macos" if sys.platform == "darwin" else "linux"
        other_os = "macos" if cur_os == "linux" else "linux"
        (self.tmp / "AGENTS.md").write_text("# Project Rules\n", encoding="utf-8")
        (self.tmp / "extra.txt").write_text("extra content\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core lang=Spanish\n"
            f"if .os={cur_os}\n"
            "    rule vitalio/agents-rules:os/linux\n"
            f"if .os={other_os}\n"
            "    rule vitalio/agents-rules:os/macos\n"
            f"if .os={cur_os}\n"
            "    rule vitalio/agents-rules:stack/python-cli py_min=3.12\n"
            "cmd cat AGENTS.md\n"
            "cmd context --tree --max-lines 10\n"
            "cmd echo cmd_ok\n",
            encoding="utf-8",
        )
        self._trust()
        rb = self._run(
            [str(SCRIPT), "extra.txt", "-p", "Solve task 1"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rb)
        self.assertIn("Bundle-Command: context extra.txt -p 'Solve task 1'", rb.stdout)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", rb.stdout)
        self.assertIn("===== Rules =====", rb.stdout)
        self.assertNotIn("# [bundle", rb.stdout)
        self.assertIn("in Spanish", rb.stdout)
        self.assertNotIn("Clean external text & two-step external changes:", rb.stdout)
        self.assertIn("Linux & POSIX shell rules:", rb.stdout)
        self.assertNotIn("macOS & BSD userland rules:", rb.stdout)
        self.assertIn("Python 3.12+ compatibility", rb.stdout)

        # Verify -v / --verbose includes provenance trace comments with 'if <cond>'
        rb_v = self._run(
            [str(SCRIPT), "-v"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rb_v)
        self.assertIn("# [bundle vitalio/agents-rules:core -> agents/core/start.md]", rb_v.stdout)
        self.assertIn(f"# [if .os={cur_os} rule vitalio/agents-rules:os/linux -> agents/os/linux.md]", rb_v.stdout)
        self.assertIn(f"# [if .os={cur_os} rule vitalio/agents-rules:stack/python-cli -> agents/stack/python-cli.md] (py_min=3.12)", rb_v.stdout)

        # Verify direct URL rule and bundle loading
        url_rule = self.tmp / "custom_url_rule.md"
        url_rule.write_text("# Description: Direct URL rule\n- **Direct URL invariant:** Loaded from URL {{val:42}}.\n", encoding="utf-8")
        url_bundle = self.tmp / "custom_url.bundle"
        url_bundle.write_text(f"# Description: Direct URL bundle\nrule {url_rule.as_uri()} val=99\n", encoding="utf-8")
        r_url = self._run(
            [str(SCRIPT), "--bundle", url_bundle.as_uri(), "--plain"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_url)
        self.assertIn("Loaded from URL 99.", r_url.stdout)

        # Verify bundle directive, CLI key=val variables, and prompt directives in .context.bundle
        inc_file = self.tmp / "task_flow.bundle"
        inc_file.write_text(
            "# Description: Custom task flow bundle\n"
            "if role=plan\n"
            "    if !task\n"
            "        cmd echo all_tasks\n"
            "    if task\n"
            "        cmd echo focused_task_{{task:}}\n"
            "    prompt Mode: PLANNING\n"
            "if role=execute\n"
            "    if !task\n"
            "        cmd echo all_tasks\n"
            "        prompt Mode: EXECUTION\n"
            "    if task\n"
            "        cmd echo focused_task_{{task:}}\n"
            "        prompt Mode: EXECUTION ({{task:}})\n",
            encoding="utf-8",
        )
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/context-bundle:context\n"
            "bundle vitalio/agents-rules:core\n"
            "bundle vitalio/todo-md\n"
            f"bundle {inc_file.as_posix()}\n"
            "export role task\n",
            encoding="utf-8",
        )
        self._trust()
        r_none = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r_none)
        self.assertIn("Context bundler & rules engine", r_none.stdout)
        self.assertIn("context --tree [DIR]", r_none.stdout)
        self.assertIn("context --list [pkg]", r_none.stdout)
        self.assertNotIn("Bundle assembly:", r_none.stdout)
        self.assertNotIn("Session assembly", r_none.stdout)
        self.assertIn("Task management (`todo`)", r_none.stdout)
        self.assertNotIn("all_tasks", r_none.stdout)
        self.assertNotIn("focused_task_", r_none.stdout)
        self.assertNotIn("===== Prompt =====", r_none.stdout)

        r_plan = self._run([str(SCRIPT), "role=plan"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r_plan)
        self.assertIn("Bundle-Command: context role=plan\n", r_plan.stdout)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", r_plan.stdout)
        self.assertNotIn("Bundle-Expose:", r_plan.stdout)
        self.assertIn("Role: plan\n", r_plan.stdout)
        self.assertIn("all_tasks", r_plan.stdout)
        self.assertNotIn("focused_task_", r_plan.stdout)
        self.assertIn("===== Prompt =====\nMode: PLANNING", r_plan.stdout)

        r_exec = self._run([str(SCRIPT), "role=execute"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r_exec)
        self.assertIn("Bundle-Command: context role=execute\n", r_exec.stdout)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", r_exec.stdout)
        self.assertIn("Role: execute\n", r_exec.stdout)
        self.assertIn("all_tasks", r_exec.stdout)
        self.assertNotIn("focused_task_", r_exec.stdout)
        self.assertIn("===== Prompt =====\nMode: EXECUTION", r_exec.stdout)

        r_foc = self._run(
            [str(SCRIPT), "role=execute", "task=A2", "lang=German", "-p", "Focus on edge cases"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_foc)
        self.assertIn("Bundle-Command: context role=execute task=A2 lang=German -p 'Focus on edge cases'", r_foc.stdout)
        self.assertIn("Role: execute\nTask: A2\n", r_foc.stdout)
        self.assertNotIn("Lang: German\n", r_foc.stdout)
        self.assertIn("focused_task_A2", r_foc.stdout)
        self.assertNotIn("all_tasks", r_foc.stdout)
        self.assertIn("in German", r_foc.stdout)
        self.assertIn("===== Prompt =====\nMode: EXECUTION (A2)\n\nFocus on edge cases", r_foc.stdout)

        # Verify local relative paths (./..., ../...) across nested bundles and local package dirs
        rel_ws = self.tmp / "rel_workspace" / "proj"
        shared_dir = self.tmp / "rel_workspace" / "shared"
        nested_dir = rel_ws / "bundles" / "nested"
        local_pkg = self.tmp / "rel_workspace" / "local_pkg" / "agents"
        nested_dir.mkdir(parents=True)
        shared_dir.mkdir(parents=True)
        local_pkg.mkdir(parents=True)

        (shared_dir / "shared_rule.md").write_text(
            "# Description: Shared rule\n- Shared parent relative rule body.\n",
            encoding="utf-8",
        )
        (shared_dir / "shared.bundle").write_text(
            "rule ./shared_rule.md\n",
            encoding="utf-8",
        )
        (nested_dir / "local_rule.md").write_text(
            "# Description: Nested local rule\n- Nested sibling relative rule body.\n",
            encoding="utf-8",
        )
        (nested_dir / "child.bundle").write_text(
            "rule ./local_rule.md\n"
            "bundle ../../../shared/shared.bundle\n",
            encoding="utf-8",
        )
        (local_pkg / "default.bundle").write_text(
            "rule pkg_rule\n",
            encoding="utf-8",
        )
        (local_pkg / "pkg_rule.md").write_text(
            "# Description: Local pkg rule\n- Local package directory bundle rule body.\n",
            encoding="utf-8",
        )
        (rel_ws / ".context.bundle").write_text(
            "bundle ./bundles/nested/child.bundle\n"
            "bundle ../local_pkg\n",
            encoding="utf-8",
        )
        r_rel = self._run([str(SCRIPT)], cwd=str(rel_ws), capture_output=True, text=True, check=False)
        self._assert_ok(r_rel)
        self.assertIn("Nested sibling relative rule body.", r_rel.stdout)
        self.assertIn("Shared parent relative rule body.", r_rel.stdout)
        self.assertIn("Local package directory bundle rule body.", r_rel.stdout)

    def test_custom_posix_shell_and_posix_file_paths(self):
        fake_bin = self.tmp / "fake_bin"
        fake_bin.mkdir()
        sh_shim = fake_bin / "custom_sh"
        sh_shim.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "print('SH_ARGS:' + '|'.join(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        sh_shim.chmod(0o755)
        sub = self.tmp / "pkg"
        sub.mkdir()
        (sub / "mod.py").write_text("X = 1\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            "file pkg/mod.py\n"
            "cmd git status -sb\n",
            encoding="utf-8",
        )
        self._trust()
        env = {**os.environ, "CONTEXT_BUNDLE_SHELL": str(sh_shim)}
        r = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self._assert_ok(r)
        self.assertIn("SH_ARGS:-c|git status -sb", r.stdout)
        self.assertIn("===== $ cat pkg/mod.py =====\nX = 1\n", r.stdout)

    def test_piped_workdir_preamble_and_dir_priority(self):
        proj = self.tmp / "target_proj"
        proj.mkdir()
        (proj / "AGENTS.md").write_text("# Target Project Rules\n", encoding="utf-8")
        (proj / "note.txt").write_text("hello from target\n", encoding="utf-8")
        (proj / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            "export project task title role chat_lang\n"
            "cmd cat AGENTS.md\n"
            "cmd context --tree\n"
            "cmd pwd\n",
            encoding="utf-8",
        )
        self._trust(proj)

        # Piped Key: Value preamble maps Bundle-Workdir and non-transport headers to lowercase vars
        piped = (
            f"Bundle-Command: todo F18\n"
            f"Bundle-Boundary: nonce123\n"
            f"Project: demo\n"
            f"Task: F18\n"
            f"Title: Demo task title\n"
            f"Role: execute\n"
            f"Chat-Lang: Spanish\n"
            f"Bundle-Workdir: {proj}\n"
            f"\n"
            '<!-- bundle:nonce123:part {"kind": "prompt", "chain": []} -->\n'
            f"===== Prompt =====\n# TODO.md:1\n- Details here\n"
            "<!-- bundle:nonce123:end -->\n"
        )
        r = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            input=piped,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r)
        self.assertIn(f"Bundle-Workdir: {proj.resolve()}\n", r.stdout)
        self.assertNotIn(f"\nWorkdir: {proj.resolve()}\n", r.stdout)
        self.assertIn("Project: demo\n", r.stdout)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", r.stdout)
        self.assertIn("Task: F18\n", r.stdout)
        self.assertIn("Title: Demo task title\n", r.stdout)
        self.assertIn("Role: execute\n", r.stdout)
        self.assertIn("Chat-Lang: Spanish\n", r.stdout)
        self.assertNotIn("Bundle-Boundary: nonce123", r.stdout)
        self.assertIn("Bundle-Command: todo F18 | context\n", r.stdout)
        self.assertIn("===== $ cat AGENTS.md =====\n# Target Project Rules\n", r.stdout)
        self.assertIn("note.txt", r.stdout)
        self.assertIn(f"===== $ pwd =====\n{proj.resolve()}\n", r.stdout)
        self.assertIn("===== Prompt =====\n# TODO.md:1\n- Details here", r.stdout)

        # CLI k=v and CONTEXT_BUNDLE_VARS override piped preamble headers
        env_ovr = {**os.environ, "CONTEXT_BUNDLE_VARS": "role=plan task=F10"}
        r_vars = self._run(
            [str(SCRIPT), "task=F99"],
            cwd=str(self.tmp),
            env=env_ovr,
            input=piped,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_vars)
        self.assertIn("Task: F99\n", r_vars.stdout)
        self.assertIn("Role: plan\n", r_vars.stdout)

        # Piped Bundle-Workdir with empty body or bare task ID
        r_empty = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            input=f"Bundle-Workdir: {proj}\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_empty)
        self.assertIn(f"Bundle-Workdir: {proj.resolve()}\n", r_empty.stdout)
        self.assertNotIn("===== Prompt =====", r_empty.stdout)

        r_bare_id = self._run(
            [str(SCRIPT)],
            cwd=str(self.tmp),
            input=f"Bundle-Workdir: {proj}\n\nF21\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_bare_id)
        self.assertIn("Task: F21\n", r_bare_id.stdout)
        self.assertIn(f"Bundle-Workdir: {proj.resolve()}\n", r_bare_id.stdout)
        self.assertNotIn("===== Prompt =====", r_bare_id.stdout)

        # Explicit -C/--dir takes priority over piped Bundle-Workdir while preserving other headers
        override_proj = self.tmp / "override_proj"
        override_proj.mkdir()
        (override_proj / "AGENTS.md").write_text("# Override Rules\n", encoding="utf-8")
        (override_proj / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            "export task\n"
            "cmd cat AGENTS.md\n",
            encoding="utf-8",
        )
        self._trust(override_proj)
        r_override = self._run(
            [str(SCRIPT), "-C", str(override_proj)],
            cwd=str(self.tmp),
            input="Bundle-Workdir: /nonexistent/ignored/path\nTask: F19\n\n# Body\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_override)
        self.assertIn(f"Bundle-Workdir: {override_proj.resolve()}\n", r_override.stdout)
        self.assertIn("# Override Rules", r_override.stdout)
        self.assertIn("Task: F19\n", r_override.stdout)

        # Key: Value line without Bundle-* and without blank separator before non-header body stays in Prompt
        r_note = self._run(
            [str(SCRIPT), "-C", str(proj)],
            cwd=str(self.tmp),
            input="Note: keep this line\nMore prompt details\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_note)
        self.assertIn("===== Prompt =====\nNote: keep this line\nMore prompt details\n", r_note.stdout)

        # Builtin .piped=1 is set only when stdin prompt text is present (and not emitted as header)
        piped_guard_proj = self.tmp / "piped_guard_proj"
        piped_guard_proj.mkdir()
        (piped_guard_proj / ".context.bundle").write_text(
            "if !.piped\n"
            "    cmd echo fetch_from_tracker\n"
            "if .piped=1\n"
            "    cmd echo already_piped\n",
            encoding="utf-8",
        )
        self._trust(piped_guard_proj)
        for label, stdin_val, expect_piped in [
            ("no_stdin", None, False),
            ("bare_id", "F20\n", False),
            ("headers_only", "Task: F20\nRole: execute\n", False),
            ("headers_and_body", "Task: F20\n\n# TODO.md:1\nTask details\n", True),
        ]:
            with self.subTest(piped_case=label):
                rp = self._run(
                    [str(SCRIPT), "-C", str(piped_guard_proj)],
                    cwd=str(self.tmp),
                    input=stdin_val,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self._assert_ok(rp)
                self.assertNotIn("Piped:", rp.stdout)
                if expect_piped:
                    self.assertIn("already_piped", rp.stdout)
                    self.assertNotIn("fetch_from_tracker", rp.stdout)
                else:
                    self.assertIn("fetch_from_tracker", rp.stdout)
                    self.assertNotIn("already_piped", rp.stdout)

        # Missing, empty, or non-directory Bundle-Workdir fails cleanly
        missing = self.tmp / "does_not_exist"
        for label, args, stdin_val in [
            ("missing_cli", ["-C", str(missing)], None),
            ("missing_piped", [], f"Bundle-Workdir: {missing}\n"),
            ("empty_piped", [], "Bundle-Workdir:   \n"),
            ("file_not_dir", ["-C", str(proj / "note.txt")], None),
        ]:
            with self.subTest(case=label):
                r_err = self._run(
                    [str(SCRIPT), *args],
                    cwd=str(self.tmp),
                    input=stdin_val,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(r_err.returncode, 0, msg=f"stdout:\n{r_err.stdout}\nstderr:\n{r_err.stderr}")
                self.assertTrue(r_err.stderr.strip(), msg="expected error message on stderr")
                if label == "empty_piped":
                    self.assertEqual(r_err.stderr, "context: empty Bundle-Workdir in piped input\n")

    def test_empty_piped_fifo_fails_fast_but_devnull_is_allowed(self):
        proj = self.tmp / "empty_pipe_proj"
        proj.mkdir()
        (proj / ".context.bundle").write_text("cmd echo marker_should_not_run\n", encoding="utf-8")
        self._trust(proj)
        for label, data in [("empty", ""), ("whitespace", "  \n")]:
            with self.subTest(fifo_case=label):
                r_fifo = self._run_subprocess([str(SCRIPT), "-C", str(proj)], cwd=self.tmp, input=data)
                self.assertEqual(r_fifo.returncode, 2, msg=f"stdout:\n{r_fifo.stdout}\nstderr:\n{r_fifo.stderr}")
                self.assertEqual(r_fifo.stdout, "")
                self.assertIn("empty piped input on stdin", r_fifo.stderr)
        r_null = subprocess.run(
            [str(SCRIPT), "-C", str(proj)],
            cwd=str(self.tmp),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_null)
        self.assertIn("marker_should_not_run", r_null.stdout)

    def test_source_provenance_and_command_telemetry(self):
        mod = self._load_bundle_module()

        leaf_bundle = self.tmp / "leaf.bundle"
        leaf_bundle.write_text(
            "bundle vitalio/agents-rules:default\n"
            "file leaf_note.txt\n"
            "cmd printf leaf_ok\n"
            "prompt Leaf prompt\n",
            encoding="utf-8",
        )
        top_bundle = self.tmp / "top.bundle"
        top_bundle.write_text(
            "rule vitalio/agents-rules:stack/python-cli\n"
            f"bundle {leaf_bundle.as_posix()}\n",
            encoding="utf-8",
        )
        (self.tmp / "leaf_note.txt").write_text("leaf note\n", encoding="utf-8")
        (self.tmp / "root_note.txt").write_text("root note\n", encoding="utf-8")
        (self.tmp / "cli_note.txt").write_text("cli note\n", encoding="utf-8")

        spec_text = (
            "rule vitalio/agents-rules:release/single-file-build\n"
            f"bundle {top_bundle.as_posix()}\n"
            "file root_note.txt\n"
            "cmd printf root_ok\n"
            "cmd exit 7\n"
            "prompt Root prompt\n"
        )
        (self.tmp / ".context.bundle").write_text(spec_text, encoding="utf-8")
        self._trust()

        # 1. Verify parse_spec preserves full multi-hop chain (root=[] vs nested bundles)
        parsed = mod.parse_spec(spec_text, work_dir=self.tmp)
        by_val = {(kind, val): chain for kind, val, _cond, chain in parsed}
        self.assertEqual(
            by_val[("directive", "rule vitalio/agents-rules:release/single-file-build")],
            [],
        )
        self.assertEqual(by_val[("file", "root_note.txt")], [])
        self.assertEqual(by_val[("cmd", "printf root_ok")], [])
        self.assertEqual(by_val[("prompt", "Root prompt")], [])

        top_ref = top_bundle.as_posix()
        leaf_ref = leaf_bundle.as_posix()
        self.assertEqual(by_val[("directive", "rule vitalio/agents-rules:stack/python-cli")], [top_ref])
        self.assertEqual(
            by_val[("directive", "rule vitalio/agents-rules:core/start")],
            [top_ref, leaf_ref, "vitalio/agents-rules:default", "vitalio/agents-rules:core"],
        )
        self.assertEqual(by_val[("file", "leaf_note.txt")], [top_ref, leaf_ref])
        self.assertEqual(by_val[("cmd", "printf leaf_ok")], [top_ref, leaf_ref])
        self.assertEqual(by_val[("prompt", "Leaf prompt")], [top_ref, leaf_ref])

        # 2. Verify parse_spec + collect_directive_items preserves full multi-hop chain across nested bundles
        sub_parsed = mod.parse_spec(
            "bundle vitalio/agents-rules:default\n",
            work_dir=self.tmp,
            chain=[top_ref, leaf_ref],
        )
        items = []
        for d_kind, d_val, _d_cond, d_chain in sub_parsed:
            if d_kind == "directive":
                d_parts = mod.shlex.split(d_val)
                d_tgt, d_vmap = mod._parse_directive_tokens(d_parts[1:], "context")
                items.extend(
                    mod.collect_directive_items(
                        d_parts[0],
                        d_tgt,
                        cli_vars=d_vmap,
                        work_dir=self.tmp,
                        chain=d_chain,
                    )
                )
        self.assertTrue(len(items) >= 2)
        by_uid = {uid: chain for uid, _prov, _body, chain in items}
        self.assertEqual(
            by_uid["vitalio/agents-rules:core/start"],
            [top_ref, leaf_ref, "vitalio/agents-rules:default", "vitalio/agents-rules:core"],
        )

        # 3. Verify _run_spec_command captures exit code (rc) and integer duration (ms)
        rc_ok, out_ok, ms_ok = mod._run_spec_command(f'"{sys.executable}" -c "import time; time.sleep(0.02); print(123)"', self.tmp)
        self.assertEqual(rc_ok, 0)
        self.assertEqual(out_ok, "123")
        self.assertIsInstance(ms_ok, int)
        self.assertGreaterEqual(ms_ok, 10)

        rc_fail, _out_fail, ms_fail = mod._run_spec_command("exit 5", self.tmp)
        self.assertEqual(rc_fail, 5)
        self.assertIsInstance(ms_fail, int)
        self.assertGreaterEqual(ms_fail, 0)

        # 4. Verify build_bundle records neutral provenance chain and command telemetry (rc/ms)
        records: list[dict[str, object]] = []
        with contextlib.redirect_stderr(io.StringIO()):
            body, warnings = mod.build_bundle(
                work_dir=self.tmp,
                extra_files=["cli_note.txt"],
                prompt_text="CLI prompt",
                records=records,
            )
        self.assertIn("command exited 7: exit 7", warnings)
        self.assertIn("leaf_ok", body)
        self.assertIn("root_ok", body)
        for rec in records:
            self.assertNotIn("group", rec)
            self.assertNotIn("via", rec)

        rule_recs = {r["id"]: r for r in records if r["kind"] == "rule"}
        self.assertEqual(
            rule_recs["vitalio/agents-rules:release/single-file-build"],
            {
                "kind": "rule",
                "id": "vitalio/agents-rules:release/single-file-build",
                "chain": [".context.bundle"],
            },
        )
        self.assertEqual(
            rule_recs["vitalio/agents-rules:stack/python-cli"],
            {
                "kind": "rule",
                "id": "vitalio/agents-rules:stack/python-cli",
                "chain": [".context.bundle", top_ref],
            },
        )
        self.assertEqual(
            rule_recs["vitalio/agents-rules:core/start"],
            {
                "kind": "rule",
                "id": "vitalio/agents-rules:core/start",
                "chain": [
                    ".context.bundle",
                    top_ref,
                    leaf_ref,
                    "vitalio/agents-rules:default",
                    "vitalio/agents-rules:core",
                ],
            },
        )

        cmd_recs = {r["name"]: r for r in records if r["kind"] == "cmd"}
        self.assertEqual(cmd_recs["printf leaf_ok"]["chain"], [".context.bundle", top_ref, leaf_ref])
        self.assertEqual(cmd_recs["printf leaf_ok"]["rc"], 0)
        self.assertIsInstance(cmd_recs["printf leaf_ok"]["ms"], int)
        self.assertGreaterEqual(cmd_recs["printf leaf_ok"]["ms"], 0)

        self.assertEqual(cmd_recs["printf root_ok"]["chain"], [".context.bundle"])
        self.assertEqual(cmd_recs["printf root_ok"]["rc"], 0)
        self.assertEqual(cmd_recs["exit 7"]["chain"], [".context.bundle"])
        self.assertEqual(cmd_recs["exit 7"]["rc"], 7)
        self.assertIsInstance(cmd_recs["exit 7"]["ms"], int)

        inc_recs = {r["name"]: r for r in records if r["kind"] == "file"}
        self.assertEqual(inc_recs["leaf_note.txt"]["chain"], [".context.bundle", top_ref, leaf_ref])
        self.assertEqual(inc_recs["root_note.txt"]["chain"], [".context.bundle"])
        self.assertEqual(inc_recs["cli_note.txt"]["chain"], [])

        prompt_recs = [r for r in records if r["kind"] == "prompt"]
        self.assertEqual([r["chain"] for r in prompt_recs], [[".context.bundle", top_ref, leaf_ref], [".context.bundle"], []])

        # Merged prompt with mixed chains emits chain=[], while shared non-empty chain emits shared chain
        _, mixed_frags = self._extract_fragments(body)
        mixed_prompt_meta = [m for m, _b in mixed_frags if m["kind"] == "prompt"][0]
        self.assertEqual(mixed_prompt_meta, {"kind": "prompt", "chain": []})

        shared_bundle = self.tmp / "shared_prompt.bundle"
        shared_bundle.write_text("prompt First\nprompt Second\n", encoding="utf-8")
        shared_ref = shared_bundle.as_posix()
        (self.tmp / ".context.bundle").write_text(f"bundle {shared_ref}\n", encoding="utf-8")
        shared_body, _ = mod.build_bundle(work_dir=self.tmp)
        _, shared_frags = self._extract_fragments(shared_body)
        shared_prompt_meta = [m for m, _b in shared_frags if m["kind"] == "prompt"][0]
        self.assertEqual(shared_prompt_meta, {"kind": "prompt", "chain": [".context.bundle", shared_ref]})

    def test_json_fragment_markers_for_all_kinds(self):
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        (pkg_dir / "agents" / "core" / "multiline.md").write_text(
            "# Description: Multiline rule\n"
            "- Multiline rule header:\n"
            "  - Bullet one\n"
            "  - Bullet two\n",
            encoding="utf-8",
        )
        (self.tmp / "sub.bundle").write_text(
            "rule vitalio/agents-rules:core/multiline\n"
            "rule vitalio/agents-rules:core/start\n"
            "file sub_doc.txt\n"
            "cmd printf 'sub_line_1\\nsub_line_2\\n'\n",
            encoding="utf-8",
        )
        (self.tmp / "sub_doc.txt").write_text("sub doc line 1\nsub doc line 2\n", encoding="utf-8")
        (self.tmp / "root_doc.txt").write_text("root doc body\n", encoding="utf-8")
        (self.tmp / "cli_doc.txt").write_text("cli doc body\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            f"bundle {(self.tmp / 'sub.bundle').as_posix()}\n"
            "file root_doc.txt\n"
            "cmd printf 'line1\\nline2\\n'\n"
            "cmd echo 'arrow --> test'\n"
            "cmd true\n"
            "cmd exit 3\n"
            "prompt Line one\n"
            "prompt Line two\n",
            encoding="utf-8",
        )
        self._trust()

        r = self._run(
            [str(SCRIPT), "cli_doc.txt", "-p", "CLI prompt line"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r)
        nonce, fragments = self._extract_fragments(r.stdout)
        self.assertTrue(len(nonce) >= 16)

        # Verify no fragment leaks .context.bundle, group, or via
        for meta, _ in fragments:
            self.assertNotIn("group", meta)
            self.assertNotIn("via", meta)

        # Verify rule deduplication: core/start appears in core bundle and sub.bundle, emitted once
        rule_frags = [(meta, body) for meta, body in fragments if meta["kind"] == "rule"]
        rule_ids = [meta["id"] for meta, _ in rule_frags]
        self.assertEqual(
            rule_ids,
            [
                "vitalio/agents-rules:core/start",
                "vitalio/agents-rules:core/ssot",
                "vitalio/agents-rules:core/lang",
                "vitalio/agents-rules:core/multiline",
                "vitalio/context-bundle:context",
            ],
        )
        by_rule_id = {meta["id"]: (meta, body) for meta, body in rule_frags}
        self.assertEqual(
            by_rule_id["vitalio/agents-rules:core/start"][0],
            {
                "kind": "rule",
                "id": "vitalio/agents-rules:core/start",
                "chain": [".context.bundle", "vitalio/agents-rules:core"],
            },
        )
        sub_ref = (self.tmp / "sub.bundle").as_posix()
        multi_meta, multi_body = by_rule_id["vitalio/agents-rules:core/multiline"]
        self.assertEqual(
            multi_meta,
            {
                "kind": "rule",
                "id": "vitalio/agents-rules:core/multiline",
                "chain": [".context.bundle", sub_ref],
            },
        )
        self.assertIn("- Multiline rule header:\n  - Bullet one\n  - Bullet two", multi_body)

        # Verify cmd fragments (multi-line output, comment-escaping, empty output, non-zero rc)
        cmd_frags = {meta["name"]: (meta, body) for meta, body in fragments if meta["kind"] == "cmd"}
        self.assertEqual(
            set(cmd_frags.keys()),
            {
                "printf 'sub_line_1\\nsub_line_2\\n'",
                "printf 'line1\\nline2\\n'",
                "echo 'arrow --> test'",
                "true",
                "exit 3",
            },
        )
        sub_cmd_meta, sub_cmd_body = cmd_frags["printf 'sub_line_1\\nsub_line_2\\n'"]
        self.assertEqual(sub_cmd_meta["chain"], [".context.bundle", sub_ref])
        self.assertEqual(sub_cmd_meta["rc"], 0)
        self.assertIsInstance(sub_cmd_meta["ms"], int)
        self.assertGreaterEqual(sub_cmd_meta["ms"], 0)
        self.assertIn("sub_line_1\nsub_line_2", sub_cmd_body)

        arrow_meta, arrow_body = cmd_frags["echo 'arrow --> test'"]
        self.assertEqual(arrow_meta["rc"], 0)
        self.assertIn("===== $ echo 'arrow --> test' =====", arrow_body)

        true_meta, true_body = cmd_frags["true"]
        self.assertEqual(true_meta["rc"], 0)
        self.assertIn("===== $ true =====", true_body)

        exit_meta, _exit_body = cmd_frags["exit 3"]
        self.assertEqual(exit_meta["rc"], 3)
        self.assertEqual(exit_meta["chain"], [".context.bundle"])

        # Verify file fragments across bundle, .context.bundle, and CLI
        inc_frags = {meta["name"]: (meta, body) for meta, body in fragments if meta["kind"] == "file"}
        self.assertEqual(
            inc_frags["sub_doc.txt"][0],
            {"kind": "file", "name": "sub_doc.txt", "chain": [".context.bundle", sub_ref]},
        )
        self.assertIn("sub doc line 1\nsub doc line 2", inc_frags["sub_doc.txt"][1])
        self.assertEqual(
            inc_frags["root_doc.txt"][0],
            {"kind": "file", "name": "root_doc.txt", "chain": [".context.bundle"]},
        )
        self.assertEqual(
            inc_frags["cli_doc.txt"][0],
            {"kind": "file", "name": "cli_doc.txt", "chain": []},
        )

        # Verify prompt fragment
        prompt_frags = [(meta, body) for meta, body in fragments if meta["kind"] == "prompt"]
        self.assertEqual(len(prompt_frags), 1)
        p_meta, p_body = prompt_frags[0]
        self.assertEqual(
            p_meta,
            {
                "kind": "prompt",
                "chain": [],
            },
        )
        self.assertIn("===== Prompt =====\nLine one\n\nLine two\n\nCLI prompt line", p_body)

        # Verify verbose mode keeps provenance comments inside rule fragment markers
        rv = self._run([str(SCRIPT), "-v"], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(rv)
        _, v_frags = self._extract_fragments(rv.stdout)
        v_rules = [body for meta, body in v_frags if meta["kind"] == "rule"]
        self.assertTrue(any("# [bundle vitalio/agents-rules:core -> agents/core/start.md]" in b for b in v_rules))

        # Verify standalone rule subcommand does not emit bundle fragment markers
        rs = self._run(
            [str(SCRIPT), "--rule", "vitalio/agents-rules:core/start"],
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rs)
        self.assertNotIn("<!-- bundle:", rs.stdout)

    def test_plain_flag_and_env_omit_transport_headers_and_markers(self):
        (self.tmp / "sub.bundle").write_text(
            "rule vitalio/agents-rules:core/start\n"
            "export role task project_id\n"
            "cmd printf 'sub_cmd_out\\n'\n",
            encoding="utf-8",
        )
        (self.tmp / "doc.txt").write_text("included doc line\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            f"bundle {(self.tmp / 'sub.bundle').as_posix()}\n"
            "file doc.txt\n"
            "cmd printf 'root_cmd_out\\n'\n"
            "prompt Plain mode prompt\n",
            encoding="utf-8",
        )
        self._trust()

        for label, extra_args, extra_env in [
            ("cli_flag", ["--plain"], {}),
            ("env_var_1", [], {"CONTEXT_BUNDLE_PLAIN": "1"}),
            ("env_var_true", [], {"CONTEXT_BUNDLE_PLAIN": "true"}),
        ]:
            with self.subTest(plain_mode=label):
                env = {**os.environ, **extra_env}
                r = self._run(
                    [str(SCRIPT), *extra_args, "role=execute", "task=F23", "project_id=demo"],
                    cwd=str(self.tmp),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self._assert_ok(r)
                self.assertNotIn("Bundle-Command:", r.stdout)
                self.assertNotIn("Bundle-Boundary:", r.stdout)
                self.assertNotIn("Bundle-Expose:", r.stdout)
                self.assertNotIn("<!-- bundle:", r.stdout)
                self.assertIn("Role: execute\n", r.stdout)
                self.assertIn("Task: F23\n", r.stdout)
                self.assertIn("Project-Id: demo\n", r.stdout)
                self.assertNotIn("Bundle-Workdir:", r.stdout)
                self.assertNotIn("Workdir:", r.stdout)
                self.assertIn("===== Rules =====\n", r.stdout)
                self.assertEqual(r.stdout.count("Start priority, instruction self-audit & dates:"), 1)
                self.assertIn("===== $ printf 'sub_cmd_out\\n' =====\nsub_cmd_out\n", r.stdout)
                self.assertIn("===== $ printf 'root_cmd_out\\n' =====\nroot_cmd_out\n", r.stdout)
                self.assertIn("===== $ cat doc.txt =====\nincluded doc line\n", r.stdout)
                self.assertIn("===== Prompt =====\nPlain mode prompt\n", r.stdout)

        # Verify CONTEXT_BUNDLE_PLAIN=0 preserves transport headers and fragment markers
        env_off = {**os.environ, "CONTEXT_BUNDLE_PLAIN": "0"}
        r_default = self._run(
            [str(SCRIPT), "role=execute", "task=F23"],
            cwd=str(self.tmp),
            env=env_off,
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_default)
        self.assertIn("Bundle-Command:", r_default.stdout)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", r_default.stdout)
        self.assertIn("Bundle-Boundary:", r_default.stdout)
        self.assertNotIn("Bundle-Expose:", r_default.stdout)
        _, frags = self._extract_fragments(r_default.stdout)
        self.assertTrue(len(frags) >= 5)


    def test_cmd_output_truncation_default_budget_and_nonempty_filtering(self):
        mod = self._load_bundle_module()

        # 1. Default max_tokens=16000 truncates oversized plain cmd, while max_tokens=0 keeps full output
        big_lines = [f"row-{i:04d}-" + ("x" * 71) for i in range(1000)]  # ~80 chars/line -> ~20,250 tokens
        big_out = "\n".join(big_lines)

        def fake_big_cmd(cmd_str, cwd, **kwargs):
            if cmd_str == "emit_single_huge":
                return 0, "S" * 200, 1
            if cmd_str == "emit_leading_blank_huge":
                return 0, "\n" + ("B" * 200), 1
            return 0, big_out, 3

        records_default: list[dict[str, object]] = []
        with mock.patch.object(mod, "_run_cmd", side_effect=fake_big_cmd):
            body_def, warns_def = mod.build_bundle(
                work_dir=self.tmp,
                spec_text=(
                    "cmd emit_big_default\n"
                    "cmd(max_tokens=0) emit_big_unlimited\n"
                    "cmd(max_tokens=10) emit_single_huge\n"
                    "cmd(max_tokens=10) emit_leading_blank_huge\n"
                ),
                records=records_default,
            )
        _, frags_def = self._extract_fragments(body_def)
        cmd_map = {m["name"]: (m, b) for m, b in frags_def if m["kind"] == "cmd"}

        def_meta, def_body = cmd_map["emit_big_default"]
        self.assertIs(def_meta.get("truncated"), True)
        self.assertTrue(def_body.startswith("===== $ emit_big_default =====\nrow-0000-"))
        def_tail = def_body[-220:]
        self.assertIn("exceeding max_tokens=16000; run command in Workdir to inspect full output]", def_tail)
        self.assertNotIn("row-0999-", def_tail)
        self.assertTrue(any("exceeding max_tokens=16000): emit_big_default" in w for w in warns_def))

        unlim_meta, unlim_body = cmd_map["emit_big_unlimited"]
        self.assertNotIn("truncated", unlim_meta)
        self.assertEqual(unlim_body.count("row-0999-"), 1)
        self.assertEqual(unlim_body.count("[truncated "), 0)

        single_meta, single_body = cmd_map["emit_single_huge"]
        self.assertIs(single_meta.get("truncated"), True)
        self.assertEqual(
            single_body,
            "===== $ emit_single_huge =====\n" + ("S" * 40)
            + "\n... [truncated 1 lines (~40 tokens) exceeding max_tokens=10; "
            "run command in Workdir to inspect full output]",
        )

        blank_meta, blank_body = cmd_map["emit_leading_blank_huge"]
        self.assertIs(blank_meta.get("truncated"), True)
        self.assertEqual(
            blank_body,
            "===== $ emit_leading_blank_huge =====\n\n" + ("B" * 39)
            + "\n... [truncated 1 lines (~41 tokens) exceeding max_tokens=10; "
            "run command in Workdir to inspect full output]",
        )

        rec_by_name = {r["name"]: r for r in records_default if r.get("kind") == "cmd"}
        self.assertIs(rec_by_name["emit_big_default"].get("truncated"), True)
        self.assertNotIn("truncated", rec_by_name["emit_big_unlimited"])

        # 2. End-to-end max_lines, max_tokens line-boundary, exact-limit pass-through, and nonempty=0|1
        (self.tmp / ".context.bundle").write_text(
            "cmd(max_lines=3) printf 'a1\\na2\\na3\\na4\\na5\\n'\n"
            "cmd(max_lines=3) printf 'exact1\\nexact2\\nexact3\\n'\n"
            "cmd(max_lines=10, max_tokens=5) printf 'abcdefgh\\nabcdefgh\\nabcdefgh\\nabcdefgh\\n'\n"
            "cmd(nonempty=1) printf '   \\n\\t  '\n"
            "cmd(nonempty=0) true\n"
            "cmd(nonempty=1) printf 'kept_nonempty\\n'\n"
            "cmd(nonempty=1) exit 5\n",
            encoding="utf-8",
        )
        self._trust()
        r_e2e = self._run([str(SCRIPT)], cwd=str(self.tmp))
        self._assert_ok(r_e2e)
        _, e2e_frags = self._extract_fragments(r_e2e.stdout)
        e2e_cmds = {m["name"]: (m, b) for m, b in e2e_frags if m["kind"] == "cmd"}

        self.assertNotIn("printf '   \\n\\t  '", e2e_cmds)
        self.assertIn("true", e2e_cmds)
        self.assertNotIn("truncated", e2e_cmds["true"][0])
        self.assertEqual(e2e_cmds["printf 'kept_nonempty\\n'"][1], "===== $ printf 'kept_nonempty\\n' =====\nkept_nonempty")

        ml_meta, ml_body = e2e_cmds["printf 'a1\\na2\\na3\\na4\\na5\\n'"]
        self.assertIs(ml_meta.get("truncated"), True)
        self.assertEqual(
            ml_body,
            "===== $ printf 'a1\\na2\\na3\\na4\\na5\\n' =====\na1\na2\na3\n"
            "... [truncated 2 lines (~2 tokens) exceeding max_lines=3; "
            "run command in Workdir to inspect full output]",
        )

        ex_meta, ex_body = e2e_cmds["printf 'exact1\\nexact2\\nexact3\\n'"]
        self.assertNotIn("truncated", ex_meta)
        self.assertEqual(ex_body, "===== $ printf 'exact1\\nexact2\\nexact3\\n' =====\nexact1\nexact2\nexact3")

        comb_meta, comb_body = e2e_cmds["printf 'abcdefgh\\nabcdefgh\\nabcdefgh\\nabcdefgh\\n'"]
        self.assertIs(comb_meta.get("truncated"), True)
        self.assertEqual(
            comb_body,
            "===== $ printf 'abcdefgh\\nabcdefgh\\nabcdefgh\\nabcdefgh\\n' =====\nabcdefgh\nabcdefgh\n"
            "... [truncated 2 lines (~5 tokens) exceeding max_tokens=5; "
            "run command in Workdir to inspect full output]",
        )

        fail_meta, fail_body = e2e_cmds["exit 5"]
        self.assertEqual(fail_meta["rc"], 5)
        self.assertIn("===== $ exit 5 =====", fail_body)
        self.assertIn("warning: command exited 5: exit 5", r_e2e.stderr)
        self.assertIn("warning: command output truncated (2 lines, ~2 tokens omitted, exceeding max_lines=3)", r_e2e.stderr)
        self.assertIn("warning: command output truncated (2 lines, ~5 tokens omitted, exceeding max_tokens=5)", r_e2e.stderr)


class TestCompiledSource(AgentsBundleTestCase):
    SPEC = "bundle vitalio/agents-rules\nfile AGENTS.md\n"

    def test_compiled_agents_md_matches_spec_bundle_offline(self):
        mod = self._load_bundle_module()
        spec = self.tmp / ".context.bundle"
        spec.write_text(self.SPEC, encoding="utf-8")
        self._write_compiled(mod, self.SPEC, source_sha=mod.file_sha256(spec))
        online = self._run([str(SCRIPT), "--plain", "-f", ".context.bundle", "role=execute"], cwd=str(self.tmp))
        self._assert_ok(online)
        for role, needle in (("execute", "Role (Executor)"), ("audit", "Role (Auditor)")):
            with self.subTest(role=role):
                r = self._run([str(SCRIPT), "--plain", f"role={role}"], cwd=str(self.tmp), env=self._offline_env())
                self._assert_ok(r)
                self.assertEqual(r.stdout.count(needle), 1)
                self.assertEqual(r.stdout.count("<!-- context:"), 0)
                self.assertEqual(r.stdout.count("===== $ cat AGENTS.md =====\n# Project\n\nUser rules.\n"), 1)
                self.assertEqual(r.stderr.count("stale"), 0)
                if role == "execute":
                    self.assertEqual(r.stdout, online.stdout)

    def test_file_option_selects_bundle_source(self):
        mod = self._load_bundle_module()
        (self.tmp / ".context.bundle").write_text("prompt from-spec\n", encoding="utf-8")
        (self.tmp / "custom.bundle").write_text("prompt from-custom\n", encoding="utf-8")
        self._write_compiled(mod, "prompt from-compiled\n", source_sha="0" * 64)
        cases = {
            (): ("from-compiled", 1),
            ("-f", "AGENTS.md"): ("from-compiled", 1),
            ("--file", ".context.bundle"): ("from-spec", 0),
            ("-f", "custom.bundle"): ("from-custom", 0),
        }
        for args, (needle, n_stale) in cases.items():
            with self.subTest(args=args):
                r = self._run([str(SCRIPT), "--plain", *args], cwd=str(self.tmp))
                self._assert_ok(r)
                self.assertEqual(r.stdout.count(needle), 1)
                self.assertEqual(r.stderr.count("block is stale relative to .context.bundle"), n_stale)
        with self.subTest(case="missing file"):
            r = self._run([str(SCRIPT), "-f", "missing.bundle"], cwd=str(self.tmp))
            self.assertEqual(r.returncode, 2)
            self.assertIn("bundle source not found: missing.bundle", r.stderr)
        with self.subTest(case="-f combined with repeatable -b/--bundle overlays onto selected source"):
            extra_b = self.tmp / "overlay_extra.bundle"
            extra_b.write_text("prompt from-overlay-extra\n", encoding="utf-8")
            r_comp = self._run(
                [str(SCRIPT), "-f", "AGENTS.md", "-b", str(extra_b)],
                cwd=str(self.tmp),
            )
            self._assert_ok(r_comp)
            _n1, frags_comp = self._extract_fragments(r_comp.stdout)
            prompt_frags = [f for f in frags_comp if f[0].get("kind") == "prompt"]
            self.assertEqual(len(prompt_frags), 1)
            self.assertIn("from-compiled\n\nfrom-overlay-extra", prompt_frags[0][1])

            r_spec = self._run(
                [str(SCRIPT), "-f", ".context.bundle", "--bundle", str(extra_b)],
                cwd=str(self.tmp),
            )
            self._assert_ok(r_spec)
            self.assertIn("from-spec\n\nfrom-overlay-extra", r_spec.stdout)
        with self.subTest(case="no source"):
            (self.tmp / ".context.bundle").unlink()
            (self.tmp / "AGENTS.md").write_text("# Only user\n", encoding="utf-8")
            r = self._run([str(SCRIPT)], cwd=str(self.tmp))
            self.assertEqual(r.returncode, 2)
            self.assertIn(".context.bundle not found", r.stderr)

    def test_cmd_tty_progress_indicator_and_missing_dev_tty_fallback(self):
        mod = self._load_bundle_module()

        # 1. Custom/fake tty_path receives persistent dimmed newline-terminated log and streamed command stderr
        fake_tty = self.tmp / "progress_tty.log"
        with mock.patch.object(sys, "argv", ["context"]):
            rc, out, ms = mod._run_cmd(
                "printf clean_cmd_stdout && printf 'streamed_cmd_stderr\\n' >&2",
                self.tmp,
                tty_path=fake_tty,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(out, "clean_cmd_stdout")
        self.assertGreaterEqual(ms, 0)
        tty_raw = fake_tty.read_text(encoding="utf-8")
        self.assertIn(
            "\033[2mcontext: $ printf clean_cmd_stdout && printf 'streamed_cmd_stderr\\n' >&2\033[0m\n",
            tty_raw,
        )
        self.assertIn("streamed_cmd_stderr\n", tty_raw)
        self.assertNotIn("\033[2K", tty_raw)
        self.assertNotIn("\r", tty_raw)

        # 2. NO_COLOR omits ANSI escape sequences while emitting persistent newline-terminated log lines
        fake_tty_nocolor = self.tmp / "progress_nocolor.log"
        with mock.patch.object(sys, "argv", ["context"]), mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            rc_nc, out_nc, _ = mod._run_cmd(
                "printf nocolor_stdout && echo 'extra   spaces   and_long_command_token_1234567890_abcdef'",
                self.tmp,
                tty_path=fake_tty_nocolor,
            )
        self.assertEqual(rc_nc, 0)
        self.assertIn("nocolor_stdout", out_nc)
        nc_raw = fake_tty_nocolor.read_text(encoding="utf-8")
        self.assertIn("context: $ printf nocolor_stdout", nc_raw)
        self.assertTrue(nc_raw.endswith("\n"))
        self.assertNotIn("\033[", nc_raw)
        self.assertNotIn("\033[2K", nc_raw)
        self.assertNotIn("\r", nc_raw)

        # 3. Missing /dev/tty falls back gracefully: silent None when non-TTY, or interactive stderr when isatty()
        missing_tty = self.tmp / "nonexistent_dir" / "missing_tty"
        non_tty_err = io.StringIO()
        with contextlib.redirect_stderr(non_tty_err):
            stream_none, should_close_none = mod._open_progress_tty(missing_tty)
            self.assertIsNone(stream_none)
            self.assertFalse(should_close_none)
            rc_m, out_m, _ = mod._run_cmd(
                "printf quiet_non_tty && printf 'suppressed_diag\\n' >&2",
                self.tmp,
                tty_path=missing_tty,
            )
            rc_fail, out_fail, _ = mod._run_cmd(
                "printf 'fatal_stderr_only\\n' >&2; exit 4",
                self.tmp,
                tty_path=missing_tty,
            )
        self.assertEqual(rc_m, 0)
        self.assertEqual(out_m, "quiet_non_tty")
        self.assertEqual(rc_fail, 4)
        self.assertEqual(out_fail, "fatal_stderr_only")
        self.assertEqual(non_tty_err.getvalue(), "")

        tty_err = _TtyStringIO()
        with mock.patch.object(sys, "argv", ["context"]), contextlib.redirect_stderr(tty_err):
            stream_fb, should_close_fb = mod._open_progress_tty(missing_tty)
            self.assertIs(stream_fb, tty_err)
            self.assertFalse(should_close_fb)
            rc_fb, out_fb, _ = mod._run_cmd(
                "printf fallback_stderr_tty && printf 'inmem_tty_stderr\\n' >&2",
                self.tmp,
                tty_path=missing_tty,
            )
        self.assertEqual(rc_fb, 0)
        self.assertEqual(out_fb, "fallback_stderr_tty")
        tty_err_val = tty_err.getvalue()
        self.assertIn(
            "\033[2mcontext: $ printf fallback_stderr_tty && printf 'inmem_tty_stderr\\n' >&2\033[0m\n",
            tty_err_val,
        )
        self.assertIn("inmem_tty_stderr\n", tty_err_val)
        self.assertNotIn("\033[2K", tty_err_val)

        # 4. Bundle assembly logs let/file $(...) and cmd to TTY, streams stderr to TTY, and keeps stdout clean
        (self.tmp / "dyn_file.txt").write_text("dynamic_file_body\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "let dyn_v=$(printf resolved_let && printf '%s_%s\\n' let_diag log >&2)\n"
            "file $(printf dyn_file.txt && printf '%s_%s\\n' file_diag log >&2)\n"
            "cmd printf 'cmd_out:{{dyn_v}}' && printf '%s_%s\\n' cmd_diag log >&2\n"
            "prompt Progress test prompt\n",
            encoding="utf-8",
        )
        self._trust()
        r_bundle = self._run([str(SCRIPT)], cwd=str(self.tmp))
        self._assert_ok(r_bundle)
        self.assertEqual(r_bundle.stderr, "")
        self.assertIn("dynamic_file_body", r_bundle.stdout)
        self.assertIn(
            "===== $ printf 'cmd_out:resolved_let' && printf '%s_%s\\n' cmd_diag log >&2 =====\n"
            "cmd_out:resolved_let",
            r_bundle.stdout,
        )
        for forbidden in ("context: $", "let_diag_log", "file_diag_log", "cmd_diag_log", "\033[2m", "\033[2K"):
            self.assertNotIn(forbidden, r_bundle.stdout)

        tty_bundle_out = io.StringIO()
        tty_bundle_err = _TtyStringIO()
        old_cwd = os.getcwd()
        try:
            os.chdir(self.tmp)
            with (
                mock.patch.object(sys, "argv", ["context"]),
                contextlib.redirect_stdout(tty_bundle_out),
                contextlib.redirect_stderr(tty_bundle_err),
            ):
                rc_tty = mod.main([])
        finally:
            os.chdir(old_cwd)
        self.assertEqual(rc_tty, 0)
        tty_bundle_stdout = tty_bundle_out.getvalue()
        tty_bundle_stderr = tty_bundle_err.getvalue()
        self.assertIn("cmd_out:resolved_let", tty_bundle_stdout)
        for forbidden in ("context: $", "let_diag_log", "file_diag_log", "cmd_diag_log", "\033[2m", "\033[2K"):
            self.assertNotIn(forbidden, tty_bundle_stdout)
        for expected_log in (
            "context: $ printf resolved_let && printf '%s_%s\\n' let_diag log >&2",
            "let_diag_log\n",
            "context: $ printf dyn_file.txt && printf '%s_%s\\n' file_diag log >&2",
            "file_diag_log\n",
            "context: $ printf 'cmd_out:resolved_let' && printf '%s_%s\\n' cmd_diag log >&2",
            "cmd_diag_log\n",
        ):
            self.assertIn(expected_log, tty_bundle_stderr)
        self.assertNotIn("\033[2K", tty_bundle_stderr)


if __name__ == "__main__":
    unittest.main()
