#!/usr/bin/env python3
"""Piped upstream bundle pass-through, producer namespacing, and canonical fragment normalization tests."""
from __future__ import annotations

import json
import shutil
import unittest

from tests.helpers import AgentsBundleTestCase, SCRIPT


class TestUpstream(AgentsBundleTestCase):
    def _run_upstream(self) -> str:
        (self.tmp / "big.txt").write_text("".join(f"line{i}\n" for i in range(1, 11)), encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            "export task\n"
            "cmd echo up_cmd\n",
            encoding="utf-8",
        )
        self._trust()
        up = self._run(
            [str(SCRIPT), "role=work", "task=F1", "-p", "up prompt", "big.txt:2-4"], cwd=str(self.tmp)
        )
        self._assert_ok(up)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", up.stdout)
        self.assertIn("Bundle-Protocol: 1\n", up.stdout)
        self.assertIn("Task: F1\n", up.stdout)
        self.assertNotIn("Role:", up.stdout)
        self.assertNotIn("Bundle-Expose:", up.stdout)
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:core\n"
            "if context_bundle.task\n"
            "    let task={{vitalio.context_bundle.task:}}\n"
            "    export task\n"
            "cmd echo down_cmd\n",
            encoding="utf-8",
        )
        self._trust()
        return up.stdout

    def test_pipe_merges_dedups_and_chains_fragments(self):
        up_out = self._run_upstream()
        down = self._run([str(SCRIPT), "big.txt:3-6"], cwd=str(self.tmp), input=up_out)
        self._assert_ok(down)
        self.assertIn(
            "Bundle-Command: context role=work task=F1 -p 'up prompt' big.txt:2-4 | context big.txt:3-6\n",
            down.stdout,
        )
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", down.stdout)
        self.assertIn("Task: F1\n", down.stdout)
        _nonce, frags = self._extract_fragments(down.stdout)
        rules = {m["id"]: m for m, _ in frags if m["kind"] == "rule"}
        self.assertEqual(
            list(rules),
            [
                "vitalio/agents-rules:core/start",
                "vitalio/agents-rules:core/ssot",
                "vitalio/agents-rules:core/lang",
                "vitalio/context-bundle:context",
            ],
        )
        self.assertEqual(
            rules["vitalio/agents-rules:core/start"]["chain"],
            [".context.bundle", "vitalio/agents-rules:core"],
        )
        self.assertEqual(rules["vitalio/context-bundle:context"]["chain"], ["vitalio/context-bundle"])
        files = [(m, b) for m, b in frags if m["kind"] == "file"]
        self.assertEqual([m["name"] for m, _ in files], ["big.txt:2-6"])
        self.assertEqual(files[0][1], "===== $ sed -n '2,6p' big.txt =====\nline2\nline3\nline4\nline5\nline6")
        cmds = [m for m, _ in frags if m["kind"] == "cmd"]
        self.assertEqual([m["name"] for m in cmds], ["echo up_cmd", "echo down_cmd"])
        self.assertEqual(cmds[0]["chain"], [".context.bundle"])
        prompts = [(m, b) for m, b in frags if m["kind"] == "prompt"]
        self.assertEqual(len(prompts), 1)
        self.assertEqual(prompts[0][0]["chain"], [])
        self.assertTrue(prompts[0][1].startswith("===== Prompt =====\nup prompt"))

        whole = self._run([str(SCRIPT), "big.txt"], cwd=str(self.tmp), input=up_out)
        self._assert_ok(whole)
        _n, whole_frags = self._extract_fragments(whole.stdout)
        whole_files = [(m, b) for m, b in whole_frags if m["kind"] == "file"]
        self.assertEqual([m["name"] for m, _ in whole_files], ["big.txt"])
        self.assertTrue(whole_files[0][1].endswith("line10"))

    def test_producer_namespacing_and_canonical_4_kind_fragments(self):
        (self.tmp / "a.py").write_text("A = 1\n", encoding="utf-8")
        (self.tmp / "b.py").write_text("B = 2\n", encoding="utf-8")
        p1_meta = {"kind": "prompt", "id": "F9", "name": "TODO.md:F9", "chain": ["vitalio/todo-md"]}
        p2_meta = {"kind": "prompt", "name": "notes", "chain": ["vitalio/todo-md"]}
        file_meta = {"kind": "file", "name": "a.py", "chain": ["vitalio/todo-md"]}
        weird = {"kind": "weird", "id": "w"}
        legacy_inc = {"kind": "include", "name": "a.py"}
        upstream = (
            "Bundle-Command: todo F9\n"
            "Bundle-Name: vitalio/todo-md\n"
            "Bundle-Boundary: abc123\n"
            "Task: F9\n"
            "Prefix: F\n"
            "Status: WIP\n"
            "Title: Namespaced task\n"
            "Files: b.py\n\n"
            f"<!-- bundle:abc123:part {json.dumps(file_meta)} -->\n"
            "===== $ cat a.py =====\nA = 1\n"
            "<!-- bundle:abc123:end -->\n"
            f"<!-- bundle:abc123:part {json.dumps(p1_meta)} -->\n"
            "===== Prompt =====\n# F9 title\n"
            "<!-- bundle:abc123:end -->\n"
            f"<!-- bundle:abc123:part {json.dumps(p2_meta)} -->\n"
            "Extra context\n"
            "<!-- bundle:abc123:end -->\n"
            f"<!-- bundle:abc123:part {json.dumps(weird)} -->\nignored\n<!-- bundle:abc123:end -->\n"
            f"<!-- bundle:abc123:part {json.dumps(legacy_inc)} -->\nignored\n<!-- bundle:abc123:end -->\n"
        )
        (self.tmp / ".context.bundle").write_text(
            "if todo_md.status=WIP|NEXT\n"
            "    let role=work\n"
            "export role\n"
            "if vitalio.todo_md.task\n"
            "    let task={{todo_md.task:}}\n"
            "    export task\n"
            "if todo_md.title\n"
            "    let title={{vitalio.todo_md.title:}}\n"
            "    export title\n"
            "if role=work\n"
            "    let extra_files=b.py\n"
            "    file {{extra_files:}}\n"
            "prompt Local note for {{vitalio.todo_md.prefix:}}:{{task:}}\n",
            encoding="utf-8",
        )
        r = self._run([str(SCRIPT)], cwd=str(self.tmp), input=upstream)
        self._assert_ok(r)
        self.assertIn("Bundle-Command: todo F9 | context\n", r.stdout)
        self.assertIn("Bundle-Name: vitalio/context-bundle\n", r.stdout)
        self.assertNotIn("Bundle-Expose:", r.stdout)
        self.assertNotIn("Bundle-Hide:", r.stdout)
        self.assertIn("Role: work\n", r.stdout)
        self.assertIn("Task: F9\n", r.stdout)
        self.assertIn("Title: Namespaced task\n", r.stdout)
        self.assertNotIn("Files:", r.stdout)
        self.assertNotIn("Prefix:", r.stdout)
        self.assertNotIn("Status:", r.stdout)
        self.assertIn("unknown kind: weird", r.stderr)
        self.assertIn("unknown kind: include", r.stderr)
        _n, frags = self._extract_fragments(r.stdout)
        for m, _ in frags:
            self.assertIn(m["kind"], ("rule", "file", "cmd", "prompt"))
        file_frags = [(m, b) for m, b in frags if m["kind"] == "file"]
        self.assertEqual([m["name"] for m, _ in file_frags], ["a.py", "b.py"])
        prompts = [(m, b) for m, b in frags if m["kind"] == "prompt"]
        self.assertEqual(
            [m for m, _ in prompts],
            [
                {"kind": "prompt", "id": "F9", "name": "TODO.md:F9", "chain": ["vitalio/todo-md"], "scope": "user"},
                {"kind": "prompt", "name": "notes", "chain": ["vitalio/todo-md"], "scope": "user"},
                {"kind": "prompt", "scope": "user", "chain": [".context.bundle"]},
            ],
        )
        self.assertEqual(prompts[0][1], "===== Prompt =====\n# F9 title")
        self.assertEqual(prompts[1][1], "Extra context")
        self.assertEqual(prompts[2][1], "Local note for F:F9")

    def test_ambiguous_short_repo_alias_omitted_across_different_owners(self):
        (self.tmp / ".context.bundle").write_text(
            "prompt v={{vitalio.todo_md.task:none}} a={{acme.todo_md.task:none}} short={{todo_md.task:omitted}}\n",
            encoding="utf-8",
        )
        upstream = (
            "Bundle-Command: vitalio-todo F1 | acme-todo F2\n"
            "Bundle-Name: vitalio/todo-md\n"
            "Task: F1\n"
            "Bundle-Name: acme/todo-md\n"
            "Task: F2\n"
            "Bundle-Boundary: abc123\n\n"
        )
        r = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), input=upstream)
        self._assert_ok(r)
        self.assertIn("v=F1 a=F2 short=omitted", r.stdout)

    def test_duplicate_bundle_name_producer_rejected(self):
        (self.tmp / ".context.bundle").write_text("prompt hi\n", encoding="utf-8")
        for label, bad_stdin, expected_err in [
            (
                "duplicate_bundle_name_header",
                "Bundle-Name: todo_md\nBundle-Name: todo_md\nBundle-Boundary: abc\n\n",
                "duplicate Bundle-Name producer 'todo_md'",
            ),
            (
                "duplicate_qualified_bundle_name_header",
                "Bundle-Name: vitalio/todo-md\nBundle-Name: vitalio/todo-md\nBundle-Boundary: abc\n\n",
                "duplicate Bundle-Name producer 'vitalio.todo_md'",
            ),
            (
                "already_namespaced_collision",
                "Bundle-Name: todo_md\ntodo_md.task: F1\nTask: F2\nBundle-Boundary: abc\n\n",
                "duplicate Bundle-Name producer 'todo_md'",
            ),
            (
                "already_namespaced_qualified_collision",
                "Bundle-Name: vitalio/todo-md\nvitalio.todo_md.task: F1\nTask: F2\nBundle-Boundary: abc\n\n",
                "duplicate Bundle-Name producer 'vitalio.todo_md'",
            ),
            (
                "pipeline_command_collision",
                "Bundle-Command: todo_md F1 | todo_md F2\nBundle-Name: todo_md\nBundle-Boundary: abc\n\n",
                "duplicate Bundle-Name producer 'todo_md'",
            ),
        ]:
            with self.subTest(case=label):
                r = self._run([str(SCRIPT)], cwd=str(self.tmp), input=bad_stdin)
                self.assertNotEqual(r.returncode, 0, msg=r.stdout)
                self.assertIn(expected_err, r.stderr)

    def _upstream_rules(self, role_header: str | None, body: str, argv: list[str]) -> dict[str, str]:
        meta = {"kind": "rule", "id": "vitalio/todo-md:todo", "chain": ["vitalio/todo-md"]}
        head = "Bundle-Boundary: abc123\n"
        if role_header:
            head += f"Role: {role_header}\n"
        upstream = (
            head + "\n"
            f"<!-- bundle:abc123:part {json.dumps(meta)} -->\n{body}\n<!-- bundle:abc123:end -->\n"
        )
        (self.tmp / ".context.bundle").write_text("prompt Local note\n", encoding="utf-8")
        r = self._run([str(SCRIPT), *argv], cwd=str(self.tmp), input=upstream)
        self._assert_ok(r)
        _n, frags = self._extract_fragments(r.stdout)
        return {m["id"]: b for m, b in frags if m["kind"] == "rule"}

    def test_upstream_rule_fragment_strips_description_and_renders_vars(self):
        body = "# Description: Tool rule\n- Tool: run {{cmd:todo}} as {{role:none}} role"
        rules = self._upstream_rules("work", body, [])
        text = rules["vitalio/todo-md:todo"]
        self.assertIn("- Tool: run todo as work role", text)
        self.assertNotIn("Description", text)
        cli = self._upstream_rules("work", body, ["role=plan", "cmd=tm"])
        self.assertIn("- Tool: run tm as plan role", cli["vitalio/todo-md:todo"])

    def test_upstream_rule_fragment_with_empty_body_is_skipped(self):
        rules = self._upstream_rules(None, "# Description: Only metadata", [])
        self.assertNotIn("vitalio/todo-md:todo", rules)


    def test_bundle_workdir_bundle_mount_ignored_and_dir_workdir_producer_namespacing(self):
        target_repo = self.tmp / "piped_target_repo"
        target_repo.mkdir()
        legacy_dir = self.tmp / "legacy_todo_dir"
        legacy_dir.mkdir()
        mounted_local = self.tmp / "local_mount_dir"
        mounted_local.mkdir()

        pkg_dir = self.tmp / "offline_rules_pkg"
        adapters_dir = pkg_dir / "agents" / "adapters"
        adapters_dir.mkdir(parents=True, exist_ok=True)
        (adapters_dir / "todo-md.bundle").write_text(
            "let cmd=todo\n"
            "if todo_md.dir and todo_md.dir!={{.workdir:}}\n"
            "    let cmd=todo -C {{todo_md.dir:}}\n"
            "rule vitalio/todo-md\n",
            encoding="utf-8",
        )
        todo_rule_meta = {"kind": "rule", "id": "vitalio/todo-md:todo", "chain": ["vitalio/todo-md"]}
        todo_rule_body = "# Description: Todo rule\n- Run `{{cmd:todo}}` in `{{.workdir:}}` (spec `{{.dir:}}`)."

        (target_repo / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:adapters/todo-md\n"
            "prompt dir={{todo_md.dir:}} full_dir={{vitalio.todo_md.dir:}} wdir={{todo_md.workdir:}} full_wdir={{vitalio.todo_md.workdir:}}\n",
            encoding="utf-8",
        )

        # 1. Bundle-Workdir takes precedence over legacy Workdir on stdin; incoming Bundle-Mount is ignored;
        #    both Dir and Workdir are namespaced under vitalio.todo_md.* and todo_md.*
        stdin_diff_dir = (
            "Bundle-Protocol: 1\n"
            "Bundle-Command: todo F46 -B\n"
            "Bundle-Name: vitalio/todo-md\n"
            "Bundle-Boundary: up123\n"
            f"Bundle-Workdir: {target_repo}\n"
            "Bundle-Mount: /icious/injected/mount\n"
            f"Dir: {legacy_dir}\n"
            f"Workdir: {legacy_dir}\n"
            "Task: F46\n\n"
            f"<!-- bundle:up123:part {json.dumps(todo_rule_meta)} -->\n"
            f"{todo_rule_body}\n"
            "<!-- bundle:up123:end -->\n"
        )
        r_diff = self._run([str(SCRIPT)], cwd=str(self.tmp), input=stdin_diff_dir)
        self._assert_ok(r_diff)
        self.assertIn(f"Bundle-Workdir: {target_repo.resolve()}\n", r_diff.stdout)
        self.assertNotIn(f"\nWorkdir: {target_repo.resolve()}\n", r_diff.stdout)
        self.assertNotIn("Bundle-Mount:", r_diff.stdout)
        self.assertNotIn("/icious/injected/mount", r_diff.stdout)
        self.assertIn("warning: ignored incoming root system header 'Bundle-Mount' on stdin", r_diff.stderr)
        self.assertIn(
            f"Run `todo -C {legacy_dir}` in `{target_repo.resolve()}` (spec `{target_repo.resolve()}`).",
            r_diff.stdout,
        )
        self.assertIn(
            f"dir={legacy_dir} full_dir={legacy_dir} wdir={legacy_dir} full_wdir={legacy_dir}",
            r_diff.stdout,
        )

        # 2. When todo_md.dir matches .workdir, cmd stays 'todo'
        stdin_same_dir = (
            "Bundle-Name: vitalio/todo-md\n"
            "Bundle-Boundary: up456\n"
            f"Bundle-Workdir: {target_repo.resolve()}\n"
            f"Dir: {target_repo.resolve()}\n\n"
            f"<!-- bundle:up456:part {json.dumps(todo_rule_meta)} -->\n"
            f"{todo_rule_body}\n"
            "<!-- bundle:up456:end -->\n"
        )
        r_same = self._run([str(SCRIPT)], cwd=str(self.tmp), input=stdin_same_dir)
        self._assert_ok(r_same)
        self.assertIn(
            f"Run `todo` in `{target_repo.resolve()}` (spec `{target_repo.resolve()}`).",
            r_same.stdout,
        )

        # 3. Explicit CLI cmd=... override wins over both let statements, and local mount overrides ignored stdin Bundle-Mount
        (target_repo / ".context.bundle").write_text(
            f"mount {mounted_local.as_posix()}\n"
            "bundle vitalio/agents-rules:adapters/todo-md\n",
            encoding="utf-8",
        )
        r_cli = self._run([str(SCRIPT), "cmd=custom-todo"], cwd=str(self.tmp), input=stdin_diff_dir)
        self._assert_ok(r_cli)
        self.assertIn(f"Bundle-Mount: {mounted_local.resolve()}\n", r_cli.stdout)
        self.assertNotIn("/icious/injected/mount", r_cli.stdout)
        self.assertIn(
            f"Run `custom-todo` in `{target_repo.resolve()}` (spec `{target_repo.resolve()}`).",
            r_cli.stdout,
        )

    def test_claimed_upstream_rule_resolves_without_package_dir_on_disk(self):
        from unittest import mock

        pkg_dir = self.tmp / "offline_rules_pkg"
        shutil.rmtree(pkg_dir / "vitalio" / "todo-md", ignore_errors=True)
        (pkg_dir / "agents" / "todo-md.md").unlink(missing_ok=True)
        (pkg_dir / "agents" / "todo-md.bundle").unlink(missing_ok=True)
        adapters_dir = pkg_dir / "agents" / "adapters"
        adapters_dir.mkdir(parents=True, exist_ok=True)
        (adapters_dir / "todo-md.bundle").write_text(
            "let cmd=todo -C /custom/todo\n"
            "rule vitalio/todo-md\n",
            encoding="utf-8",
        )

        todo_rule_meta = {"kind": "rule", "id": "vitalio/todo-md:todo", "chain": ["vitalio/todo-md"]}
        piped_stdin = (
            "Bundle-Protocol: 1\n"
            "Bundle-Command: todo F48 -B\n"
            "Bundle-Name: vitalio/todo-md\n"
            "Bundle-Boundary: upf48\n"
            "Task: F48\n"
            "Status: WIP\n\n"
            f"<!-- bundle:upf48:part {json.dumps(todo_rule_meta)} -->\n"
            "# Description: Piped todo rule\n"
            "- Task management (`{{cmd:todo}}`): Piped body without disk package.\n"
            "<!-- bundle:upf48:end -->\n"
        )

        mod = self._load_bundle_module()
        orig_resolve_pkg = mod._resolve_package_dir

        def guard_resolve_pkg(pkg_id, *args, **kwargs):
            if "todo-md" in pkg_id:
                raise AssertionError(f"_resolve_package_dir should not be called for claimed upstream rule {pkg_id!r}")
            return orig_resolve_pkg(pkg_id, *args, **kwargs)

        for label, spec_body, expected_chain, expected_cmd in (
            (
                "adapter_bundle_repo_shorthand",
                "bundle vitalio/agents-rules:adapters/todo-md\n"
                "bundle vitalio/agents-rules:core\n",
                [".context.bundle", "vitalio/agents-rules:adapters/todo-md"],
                "todo -C /custom/todo",
            ),
            (
                "direct_repo_shorthand",
                "let cmd=todo -p main\n"
                "rule vitalio/todo-md\n"
                "bundle vitalio/agents-rules:core\n",
                [".context.bundle"],
                "todo -p main",
            ),
            (
                "direct_qualified_rule",
                "let cmd=todo -f TODO.md\n"
                "rule vitalio/todo-md:todo\n"
                "bundle vitalio/agents-rules:core\n",
                [".context.bundle"],
                "todo -f TODO.md",
            ),
        ):
            with self.subTest(case=label):
                (self.tmp / ".context.bundle").write_text(spec_body, encoding="utf-8")
                with mock.patch.object(mod, "_resolve_package_dir", side_effect=guard_resolve_pkg):
                    r = self._run([str(SCRIPT)], cwd=str(self.tmp), input=piped_stdin)
                self._assert_ok(r)
                _, frags = self._extract_fragments(r.stdout)
                rule_frags = [(m, b) for m, b in frags if m["kind"] == "rule"]
                rule_ids = [m["id"] for m, _ in rule_frags]
                self.assertEqual(
                    rule_ids,
                    [
                        "vitalio/todo-md:todo",
                        "vitalio/agents-rules:core/start",
                        "vitalio/agents-rules:core/ssot",
                        "vitalio/agents-rules:core/lang",
                        "vitalio/context-bundle:context",
                    ],
                )
                todo_meta, todo_rendered = rule_frags[0]
                self.assertEqual(todo_meta["chain"], expected_chain)
                self.assertIn(f"Task management (`{expected_cmd}`): Piped body without disk package.", todo_rendered)

    def test_unprefixed_workdir_not_intercepted_and_malformed_protocol_preamble_fails_fast(self):
        other_repo = self.tmp / "unprefixed_other_repo"
        other_repo.mkdir()
        (other_repo / ".context.bundle").write_text("prompt wrong_repo_selected\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "prompt cwd_selected wdir_var={{todo_md.workdir:none}} full_wdir={{vitalio.todo_md.workdir:none}}\n",
            encoding="utf-8",
        )

        # Unprefixed Workdir: on stdin does NOT change working directory; it is only a Tier 3 producer header
        stdin_unprefixed = (
            "Bundle-Name: vitalio/todo-md\n"
            f"Workdir: {other_repo}\n"
            "Task: F51\n\n"
            "Piped task body\n"
        )
        r_unpref = self._run([str(SCRIPT)], cwd=str(self.tmp), input=stdin_unprefixed)
        self._assert_ok(r_unpref)
        self.assertIn(f"Bundle-Workdir: {self.tmp.resolve()}\n", r_unpref.stdout)
        self.assertNotIn("wrong_repo_selected", r_unpref.stdout)
        self.assertIn(f"cwd_selected wdir_var={other_repo} full_wdir={other_repo}", r_unpref.stdout)

        # Incoming Output-only Tier 2 Bundle-* headers emit warnings on stderr and are ignored
        stdin_tier2 = (
            "Bundle-Protocol: 1\n"
            "Bundle-Name: vitalio/todo-md\n"
            "Bundle-Mount: /tmp/bad_mount\n"
            "Bundle-Pre-Run: echo bad_pre\n"
            "Bundle-Post-Run: echo bad_post\n"
            "Bundle-Custom: custom_ignored\n\n"
            "Body\n"
        )
        r_t2 = self._run([str(SCRIPT)], cwd=str(self.tmp), input=stdin_tier2)
        self._assert_ok(r_t2)
        for h_name in ("Bundle-Mount", "Bundle-Pre-Run", "Bundle-Post-Run", "Bundle-Custom"):
            self.assertIn(f"warning: ignored incoming root system header {h_name!r} on stdin", r_t2.stderr)
            self.assertNotIn(f"{h_name}:", r_t2.stdout)

        # Malformed protocol preamble lines (non-header before blank line, or \r / \0) fail fast
        for case_name, bad_stdin, bad_line in (
            (
                "missing_blank_line_before_body",
                "Bundle-Protocol: 1\nBundle-Name: vitalio/todo-md\nnot a header line\n\nPrompt\n",
                "'not a header line'",
            ),
            (
                "multiline_continuation_in_preamble",
                "Bundle-Name: vitalio/todo-md\nTitle: line1\n  line2_continuation\n\nPrompt\n",
                "'  line2_continuation'",
            ),
            (
                "carriage_return_in_preamble",
                "Bundle-Protocol: 1\r\nBundle-Name: vitalio/todo-md\n\nPrompt\n",
                "'Bundle-Protocol: 1\\r'",
            ),
            (
                "nul_byte_in_preamble",
                "Bundle-Protocol: 1\nTask: F51\x00bad\n\nPrompt\n",
                "'Task: F51\\x00bad'",
            ),
        ):
            with self.subTest(malformed_preamble=case_name):
                r_bad = self._run([str(SCRIPT)], cwd=str(self.tmp), input=bad_stdin)
                self.assertNotEqual(r_bad.returncode, 0, msg=r_bad.stdout)
                self.assertIn(
                    f"malformed header line in protocol preamble on stdin: {bad_line}",
                    r_bad.stderr,
                )


    def test_upstream_fragment_scope_preservation_and_kind_fallbacks(self):
        mod = self._load_bundle_module()
        self.assertEqual(mod.resolve_fragment_scope({"kind": "rule"}), "system")
        self.assertEqual(mod.resolve_fragment_scope({"kind": "rule", "scope": "user"}), "system")
        self.assertEqual(mod.resolve_fragment_scope({"kind": "file"}), "user")
        self.assertEqual(mod.resolve_fragment_scope({"kind": "file", "scope": "system"}), "system")
        self.assertEqual(mod.resolve_fragment_scope({"kind": "cmd", "scope": "system"}), "system")
        self.assertEqual(mod.resolve_fragment_scope({"kind": "cmd", "scope": "bogus"}), "user")
        self.assertEqual(mod.resolve_fragment_scope({"kind": "prompt", "scope": "system"}), "system")
        self.assertEqual(mod.resolve_fragment_scope({"kind": "prompt"}), "user")
        grouped, unknown = mod.group_fragments(
            [
                ({"kind": "rule", "id": "pkg:r"}, "body"),
                ({"kind": "cmd", "scope": "system", "name": "uname"}, "out"),
                ({"kind": "file", "name": "a.py"}, "A"),
            ]
        )
        self.assertEqual(unknown, [])
        self.assertEqual(grouped["rules"][0][0]["scope"], "system")
        self.assertEqual(grouped["cmds"][0][0]["scope"], "system")
        self.assertEqual(grouped["files"][0][0]["scope"], "user")

        (self.tmp / "AGENTS.md").write_text("# Root Agents\n", encoding="utf-8")
        (self.tmp / "local_user.txt").write_text("local user file\n", encoding="utf-8")
        (self.tmp / ".context.bundle").write_text(
            "file AGENTS.md\n"
            "file local_user.txt\n"
            "cmd printf local_user_cmd\n"
            "prompt Local user prompt\n",
            encoding="utf-8",
        )
        self._trust()

        up_frags = [
            ({"kind": "rule", "id": "acme/pkg:r1", "chain": ["acme/pkg"]}, "- Upstream rule body."),
            ({"kind": "cmd", "name": "echo up_default_cmd", "chain": ["up"], "rc": 0, "ms": 1}, "===== $ echo up_default_cmd =====\nup_def"),
            ({"kind": "file", "scope": "system", "name": "up_sys.md", "chain": ["up"]}, "===== $ cat up_sys.md =====\nUP_SYS"),
            ({"kind": "cmd", "scope": "system", "name": "echo up_sys_cmd", "chain": ["up"], "rc": 0, "ms": 2}, "===== $ echo up_sys_cmd =====\nup_sys"),
            ({"kind": "prompt", "scope": "system", "id": "SP1", "chain": ["up"]}, "===== Prompt =====\nUpstream system prompt"),
            ({"kind": "file", "name": "up_user.md", "chain": ["up"]}, "===== $ cat up_user.md =====\nUP_USER"),
            ({"kind": "prompt", "id": "UP1", "chain": ["up"]}, "===== Prompt =====\nUpstream default user prompt"),
        ]
        piped = (
            "Bundle-Protocol: 1\n"
            "Bundle-Command: producer\n"
            "Bundle-Name: acme/producer\n"
            "Bundle-Boundary: scopenonce\n\n"
            + "\n".join(
                f"<!-- bundle:scopenonce:part {json.dumps(m)} -->\n{b}\n<!-- bundle:scopenonce:end -->"
                for m, b in up_frags
            )
            + "\n"
        )
        r = self._run([str(SCRIPT)], cwd=str(self.tmp), input=piped)
        self._assert_ok(r)
        _nonce, out_frags = self._extract_fragments(r.stdout)
        scopes = [m["scope"] for m, _ in out_frags]
        first_user = scopes.index("user")
        self.assertTrue(all(s == "system" for s in scopes[:first_user]))
        self.assertTrue(all(s == "user" for s in scopes[first_user:]))
        non_rule_order = [
            (m["kind"], m["scope"], m.get("name") or m.get("id") or "local_prompt")
            for m, _ in out_frags
            if m["kind"] != "rule"
        ]
        self.assertEqual(
            non_rule_order,
            [
                ("file", "system", "up_sys.md"),
                ("cmd", "system", "echo up_sys_cmd"),
                ("prompt", "system", "SP1"),
                ("file", "system", "AGENTS.md"),
                ("cmd", "user", "echo up_default_cmd"),
                ("file", "user", "up_user.md"),
                ("file", "user", "local_user.txt"),
                ("cmd", "user", "printf local_user_cmd"),
                ("prompt", "user", "UP1"),
                ("prompt", "user", "local_prompt"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
