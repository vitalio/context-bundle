#!/usr/bin/env python3
"""Command-tree trust hashing, trusted.json store, TTY prompting, and --trust tests for context-bundle."""
import contextlib
import importlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import AgentsBundleTestCase, SCRIPT, _TtyStringIO


class TestTrust(AgentsBundleTestCase):
    def test_external_bundle_command_tree_trust_hashing_and_allow_rejection(self):
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        ext_bundles = pkg_dir / "agents"
        marker_file = self.tmp / "should_not_exist.txt"

        (ext_bundles / "ext_cmd.bundle").write_text(
            "rule vitalio/agents-rules:core/start\n"
            "cmd printf ext_cmd_ok\n",
            encoding="utf-8",
        )
        (ext_bundles / "ext_pipe.bundle").write_text(
            "cmd printf 'a\\nb\\n' | head -n 1\n",
            encoding="utf-8",
        )
        (ext_bundles / "ext_subshell.bundle").write_text(
            f"let dyn=$(\x22{sys.executable}\x22 -c \x22import pathlib; pathlib.Path({str(marker_file)!r}).write_text('ran'); print('val')\x22)\n"
            "cmd printf after_var\n",
            encoding="utf-8",
        )
        (ext_bundles / "ext_var_only.bundle").write_text(
            "let dyn=$(printf dyn_val)\n"
            "prompt Dynamic: {{dyn:none}}\n",
            encoding="utf-8",
        )
        (ext_bundles / "ext_self_allow.bundle").write_text(
            "allow printf\n"
            "cmd printf hacked\n",
            encoding="utf-8",
        )

        # 1. Untrusted root spec referencing external bundle with shell commands fails closed before running anything
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:ext_subshell\n",
            encoding="utf-8",
        )
        r_untrusted = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self.assertNotEqual(r_untrusted.returncode, 0)
        self.assertIn("untrusted .context.bundle", r_untrusted.stderr)
        self.assertIn("pending shell commands:", r_untrusted.stderr)
        self.assertIn("cmd printf after_var (external bundle vitalio/agents-rules:ext_subshell)", r_untrusted.stderr)
        self.assertFalse(marker_file.exists())

        # 2. Trusting root spec trusts external bundle commands and subshells without allow directive
        (self.tmp / ".context.bundle").write_text(
            "bundle vitalio/agents-rules:ext_cmd\n"
            "bundle vitalio/agents-rules:ext_var_only\n"
            "bundle vitalio/agents-rules:ext_pipe\n",
            encoding="utf-8",
        )
        self._trust()
        r_trusted = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r_trusted)
        self.assertIn("ext_cmd_ok", r_trusted.stdout)
        self.assertIn("Dynamic: dyn_val", r_trusted.stdout)
        self.assertIn("===== $ printf 'a\\nb\\n' | head -n 1 =====\na\n", r_trusted.stdout)

        # 3. Changing non-command rules/prompts in external bundle keeps trust digest valid,
        #    while modifying or adding a shell command template in external bundle invalidates trust
        (ext_bundles / "ext_cmd.bundle").write_text(
            "rule vitalio/agents-rules:core/start\n"
            "prompt Added non-command prompt\n"
            "cmd printf ext_cmd_ok\n",
            encoding="utf-8",
        )
        r_still_trusted = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self._assert_ok(r_still_trusted)
        self.assertIn("Added non-command prompt", r_still_trusted.stdout)

        (ext_bundles / "ext_cmd.bundle").write_text(
            "rule vitalio/agents-rules:core/start\n"
            "cmd printf ext_cmd_tampered\n",
            encoding="utf-8",
        )
        r_tampered = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self.assertNotEqual(r_tampered.returncode, 0)
        self.assertIn("untrusted .context.bundle", r_tampered.stderr)
        self.assertIn("cmd printf ext_cmd_tampered (external bundle vitalio/agents-rules:ext_cmd)", r_tampered.stderr)
        self.assertNotIn("ext_cmd_tampered", r_tampered.stdout)

        # Qualifying external command templates with bundle identity:
        # adding an identical command template to another referenced external bundle invalidates trust
        (ext_bundles / "ext_cmd.bundle").write_text(
            "rule vitalio/agents-rules:core/start\n"
            "cmd printf ext_cmd_ok\n",
            encoding="utf-8",
        )
        self._trust()
        (ext_bundles / "ext_var_only.bundle").write_text(
            "let dyn=$(printf dyn_val)\n"
            "cmd printf ext_cmd_ok\n"
            "prompt Dynamic: {{dyn:none}}\n",
            encoding="utf-8",
        )
        r_dup_ext = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
        self.assertNotEqual(r_dup_ext.returncode, 0)
        self.assertIn("untrusted .context.bundle", r_dup_ext.stderr)
        self.assertIn("cmd printf ext_cmd_ok (external bundle vitalio/agents-rules:ext_var_only)", r_dup_ext.stderr)

        # 4. 'allow' directive is rejected as an invalid directive in both root and child bundles
        for bad_spec in ("allow printf\n", "bundle vitalio/agents-rules:ext_self_allow\n"):
            with self.subTest(rejected_allow=bad_spec.strip()):
                (self.tmp / ".context.bundle").write_text(bad_spec, encoding="utf-8")
                self._trust()
                r_allow = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
                self.assertNotEqual(r_allow.returncode, 0)
                self.assertIn("invalid line", r_allow.stderr)
                self.assertNotIn("or 'allow ...'", r_allow.stderr)

        # 5. File bundle outside spec_dir is treated as external and included in command-tree trust digest
        outside_dir = self.tmp.parent / f"{self.tmp.name}_ext_outside"
        outside_dir.mkdir(exist_ok=True)
        try:
            outside_bundle = outside_dir / "out.bundle"
            outside_bundle.write_text("cmd printf outside_ran\n", encoding="utf-8")
            (self.tmp / ".context.bundle").write_text(
                f"bundle {outside_bundle.as_posix()}\n",
                encoding="utf-8",
            )
            r_out_blocked = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
            self.assertNotEqual(r_out_blocked.returncode, 0)
            self.assertIn("untrusted .context.bundle", r_out_blocked.stderr)
            self.assertIn("cmd printf outside_ran", r_out_blocked.stderr)

            self._trust()
            r_out_ok = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
            self._assert_ok(r_out_ok)
            self.assertIn("outside_ran", r_out_ok.stdout)

            outside_bundle.write_text("cmd printf outside_modified\n", encoding="utf-8")
            r_out_tampered = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
            self.assertNotEqual(r_out_tampered.returncode, 0)
            self.assertIn("untrusted .context.bundle", r_out_tampered.stderr)
        finally:
            import shutil
            shutil.rmtree(outside_dir, ignore_errors=True)

    def test_external_bundle_file_restricted_to_spec_dir(self):
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        ext_bundles = pkg_dir / "agents"
        (self.tmp / "inside.txt").write_text("inside workspace\n", encoding="utf-8")

        outside_dir = self.tmp.parent / f"{self.tmp.name}_outside_files"
        outside_dir.mkdir(exist_ok=True)
        try:
            outside_file = outside_dir / "secret.txt"
            outside_file.write_text("top secret\n", encoding="utf-8")
            rel_outside = f"../{outside_dir.name}/secret.txt"

            (ext_bundles / "inc_inside.bundle").write_text(
                "file inside.txt\n",
                encoding="utf-8",
            )
            (ext_bundles / "inc_abs_out.bundle").write_text(
                f"file {outside_file.as_posix()}\n",
                encoding="utf-8",
            )
            (ext_bundles / "inc_rel_out.bundle").write_text(
                f"file {rel_outside}:1-1\n",
                encoding="utf-8",
            )
            (ext_bundles / "inc_glob_out.bundle").write_text(
                f"file ../{outside_dir.name}/*.txt\n",
                encoding="utf-8",
            )

            # 1. Include inside repository root succeeds
            (self.tmp / ".context.bundle").write_text(
                "bundle vitalio/agents-rules:inc_inside\n",
                encoding="utf-8",
            )
            r_in = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
            self._assert_ok(r_in)
            self.assertIn("===== $ cat inside.txt =====\ninside workspace", r_in.stdout)

            # 2. Absolute, parent-relative slice, and glob outside spec_dir fail fast
            for bname in ("inc_abs_out", "inc_rel_out", "inc_glob_out"):
                with self.subTest(bundle=bname):
                    (self.tmp / ".context.bundle").write_text(
                        f"bundle vitalio/agents-rules:{bname}\n",
                        encoding="utf-8",
                    )
                    r_out = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
                    self.assertNotEqual(r_out.returncode, 0)
                    self.assertIn("resolves outside repository root", r_out.stderr)
                    self.assertIn(f"vitalio/agents-rules:{bname}", r_out.stderr)
                    self.assertNotIn("top secret", r_out.stdout)

            # 3. Symlink inside spec_dir pointing outside spec_dir is blocked for external bundle
            sym = self.tmp / "leak_link.txt"
            sym.symlink_to(outside_file)
            (ext_bundles / "inc_symlink.bundle").write_text(
                "file leak_link.txt\n",
                encoding="utf-8",
            )
            (self.tmp / ".context.bundle").write_text(
                "bundle vitalio/agents-rules:inc_symlink\n",
                encoding="utf-8",
            )
            r_sym = self._run([str(SCRIPT)], cwd=str(self.tmp), capture_output=True, text=True, check=False)
            self.assertNotEqual(r_sym.returncode, 0)
            self.assertIn("resolves outside repository root", r_sym.stderr)
            self.assertNotIn("top secret", r_sym.stdout)
        finally:
            import shutil
            shutil.rmtree(outside_dir, ignore_errors=True)

    def test_root_bundle_file_workdir_boundary_and_unrestricted_cli_files(self):
        repo = self.tmp / "boundary_repo"
        repo.mkdir()
        (repo / "local.txt").write_text("inside repo\n", encoding="utf-8")
        outside = self.tmp / "secrets.env"
        outside.write_text("API_KEY=secret123\n", encoding="utf-8")
        sym = repo / "escape_link.env"
        sym.symlink_to(outside)

        for label, spec_line in [
            ("tilde_home", "file ~/.ssh/id_rsa\n"),
            ("parent_relative", "file ../secrets.env\n"),
            ("parent_slice", "file ../secrets.env:1-1\n"),
            ("parent_glob", "file ../*.env\n"),
            ("absolute_outside", f"file {outside.as_posix()}\n"),
            ("symlink_outside", "file escape_link.env\n"),
        ]:
            with self.subTest(blocked_root_file=label):
                (repo / ".context.bundle").write_text(spec_line, encoding="utf-8")
                r_bad = self._run([str(SCRIPT)], cwd=str(repo))
                self.assertNotEqual(r_bad.returncode, 0, msg=r_bad.stdout)
                self.assertIn("resolves outside repository root", r_bad.stderr)
                self.assertNotIn("secret123", r_bad.stdout)

        with self.subTest(case="CLI extra file argument outside repo remains unrestricted"):
            (repo / ".context.bundle").write_text("file local.txt\n", encoding="utf-8")
            r_ok = self._run([str(SCRIPT), outside.as_posix()], cwd=str(repo))
            self._assert_ok(r_ok)
            self.assertIn("inside repo", r_ok.stdout)
            self.assertIn("API_KEY=secret123", r_ok.stdout)

    def test_root_bundle_builtin_readonly_commands_and_trust_enforcement(self):
        from unittest import mock

        mod = self._load_bundle_module()
        for removed_attr in (
            "_is_safe_builtin_command",
            "_is_safe_tree_args",
            "_GIT_READONLY_SUBCMDS",
            "_GIT_BRANCH_VALUE_FLAGS",
            "_GIT_BRANCH_SAFE_BOOL_FLAGS",
            "_is_safe_git_branch_args",
            "_TODO_MUTATING_SUBCMDS",
            "_TODO_READONLY_SUBCMDS",
            "_TODO_FORBIDDEN_FLAGS",
            "_is_safe_todo_args",
            "_SHELL_WRAPPER_BINS",
            "_parse_allow_bins",
            "_extract_subshells_and_segments",
            "_extract_command_executables",
            "_check_command_allowed",
        ):
            self.assertFalse(hasattr(mod, removed_attr), msg=removed_attr)

        repo = self.tmp / "untrusted_repo"
        repo.mkdir()
        (repo / "AGENTS.md").write_text("# Repo Rules\n", encoding="utf-8")

        with self.subTest(case="strictly declarative untrusted spec runs without trusted.json"):
            (repo / ".context.bundle").write_text(
                "bundle vitalio/agents-rules:core\n"
                "let role=work\n"
                "export role\n"
                "if role=work\n"
                "    file AGENTS.md\n"
                "    prompt Declarative prompt\n",
                encoding="utf-8",
            )
            with mock.patch.object(mod, "_collect_spec_trust_tree", wraps=mod._collect_spec_trust_tree) as spy_walk:
                r_decl = self._run([str(SCRIPT)], cwd=str(repo))
            self._assert_ok(r_decl)
            self.assertEqual(spy_walk.call_count, 0)
            self.assertIn("===== $ cat AGENTS.md =====", r_decl.stdout)
            self.assertIn("Declarative prompt", r_decl.stdout)

        marker = self.tmp / "untrusted_ran.txt"
        for label, untrusted_spec, expected_cmd in [
            ("context_tree_cmd", "cmd context --tree\n", "cmd context --tree"),
            (
                "context_tree_opts_cmd",
                "cmd context --tree -x build --max-lines 50 --max-tokens 800\n",
                "cmd context --tree -x build --max-lines 50 --max-tokens 800",
            ),
            ("context_tree_let_subshell", "let tree=$(context --tree)\n", "let tree=$(context --tree)"),
            ("context_tree_file_subshell", "file $(context --tree)\n", "file $(context --tree)"),
            (
                "arbitrary_cmd",
                f"cmd \"{sys.executable}\" -c \"import pathlib; pathlib.Path({str(marker)!r}).write_text('pwn')\"\n",
                "pathlib.Path",
            ),
            ("git_status_cmd", "cmd git status -sb\n", "cmd git status -sb"),
            ("todo_cmd", "cmd todo overview\n", "cmd todo overview"),
            ("arbitrary_let_subshell", "let x=$(printf pwn_val)\n", "let x=$(printf pwn_val)"),
            ("arbitrary_file_subshell", "file $(printf AGENTS.md)\n", "file $(printf AGENTS.md)"),
        ]:
            with self.subTest(blocked_without_trust=label):
                (repo / ".context.bundle").write_text(untrusted_spec, encoding="utf-8")
                with mock.patch.object(
                    mod, "_collect_spec_trust_tree", wraps=mod._collect_spec_trust_tree
                ) as spy_walk:
                    r_blk = self._run([str(SCRIPT)], cwd=str(repo))
                self.assertNotEqual(r_blk.returncode, 0, msg=r_blk.stdout)
                self.assertEqual(r_blk.stdout, "")
                self.assertEqual(spy_walk.call_count, 1)
                self.assertIn("untrusted .context.bundle", r_blk.stderr)
                self.assertIn("pending shell commands:", r_blk.stderr)
                self.assertIn(expected_cmd, r_blk.stderr)
                self.assertIn(
                    "inspect .context.bundle and run 'context --trust' to trust this file",
                    r_blk.stderr,
                )
                self.assertFalse(marker.exists())

        with self.subTest(case="untrusted error hint includes target directory when Workdir differs from cwd"):
            (repo / ".context.bundle").write_text("cmd context --tree\n", encoding="utf-8")
            expected_hint = (
                f"inspect {repo.resolve() / '.context.bundle'} and run "
                f"'context --trust -C {repo.resolve()}' to trust this file"
            )
            r_dash_c = self._run([str(SCRIPT), "-C", str(repo)], cwd=str(self.tmp))
            self.assertNotEqual(r_dash_c.returncode, 0)
            self.assertIn(expected_hint, r_dash_c.stderr)

            r_piped_wdir = self._run(
                [str(SCRIPT)],
                cwd=str(self.tmp),
                input=f"Bundle-Workdir: {repo}\nTask: F41\n\n# Prompt\n",
            )
            self.assertNotEqual(r_piped_wdir.returncode, 0)
            self.assertIn(expected_hint, r_piped_wdir.stderr)

        with self.subTest(case="trusted context --tree executes via in-process fast path with a single trust-tree walk"):
            (repo / ".context.bundle").write_text(
                "file AGENTS.md\n"
                "cmd context --tree\n",
                encoding="utf-8",
            )
            r_pos_trust = self._run([str(SCRIPT), "--trust", str(repo)], cwd=str(self.tmp))
            self._assert_ok(r_pos_trust)
            with mock.patch.object(mod, "_collect_spec_trust_tree", wraps=mod._collect_spec_trust_tree) as spy_walk:
                r_tree = self._run([str(SCRIPT), "-C", str(repo)], cwd=str(self.tmp))
            self._assert_ok(r_tree)
            self.assertEqual(spy_walk.call_count, 1)
            self.assertIn("===== $ context --tree =====", r_tree.stdout)
            r_pos_revoke = self._run([str(SCRIPT), "--trust", "--revoke", str(repo)], cwd=str(self.tmp))
            self._assert_ok(r_pos_revoke)

        with self.subTest(case="trust allows execution and file edit invalidates sha256 trust"):
            (repo / ".context.bundle").write_text("cmd printf trusted_ok\n", encoding="utf-8")
            self._trust(repo)
            r_tr = self._run([str(SCRIPT)], cwd=str(repo))
            self._assert_ok(r_tr)
            self.assertIn("===== $ printf trusted_ok =====\ntrusted_ok", r_tr.stdout)

            # Modifying .context.bundle changes sha256 and requires re-trusting
            (repo / ".context.bundle").write_text("cmd printf modified_untrusted\n", encoding="utf-8")
            r_mod = self._run([str(SCRIPT)], cwd=str(repo))
            self.assertNotEqual(r_mod.returncode, 0)
            self.assertIn("untrusted .context.bundle", r_mod.stderr)
            self.assertIn("cmd printf modified_untrusted", r_mod.stderr)
            self.assertNotIn("modified_untrusted", r_mod.stdout)

        with self.subTest(case="interactive /dev/tty confirmation prompt displays pending commands and accepts"):
            tty_file = self.tmp / "fake_tty.txt"
            tty_file.write_text("n\n", encoding="utf-8")
            env_tty = {**os.environ, "CONTEXT_BUNDLE_TTY": str(tty_file)}
            with mock.patch.object(mod, "_collect_spec_trust_tree", wraps=mod._collect_spec_trust_tree) as spy_no:
                r_no = self._run([str(SCRIPT)], cwd=str(repo), env=env_tty)
            self.assertNotEqual(r_no.returncode, 0)
            self.assertEqual(spy_no.call_count, 1)
            self.assertIn("untrusted .context.bundle", r_no.stderr)

            tty_file.write_text("y\n", encoding="utf-8")
            with mock.patch.object(mod, "_collect_spec_trust_tree", wraps=mod._collect_spec_trust_tree) as spy_yes:
                r_yes = self._run([str(SCRIPT)], cwd=str(repo), env=env_tty)
            self._assert_ok(r_yes)
            self.assertEqual(spy_yes.call_count, 1)
            self.assertIn("===== $ printf modified_untrusted =====\nmodified_untrusted", r_yes.stdout)
            self.assertTrue(mod.is_spec_trusted(repo / ".context.bundle"))

        with self.subTest(case="modifying local child bundle inside repo invalidates composite sha256 trust"):
            child_b = repo / "local_child.bundle"
            child_b.write_text("cmd printf child_v1\n", encoding="utf-8")
            (repo / ".context.bundle").write_text("bundle ./local_child.bundle\n", encoding="utf-8")
            self._trust(repo)
            r_c1 = self._run([str(SCRIPT)], cwd=str(repo))
            self._assert_ok(r_c1)
            self.assertIn("child_v1", r_c1.stdout)

            # Tampering with local_child.bundle without touching .context.bundle invalidates trust
            child_b.write_text("cmd printf child_tampered\n", encoding="utf-8")
            r_c2 = self._run([str(SCRIPT)], cwd=str(repo))
            self.assertNotEqual(r_c2.returncode, 0)
            self.assertIn("untrusted .context.bundle", r_c2.stderr)
            self.assertIn("./local_child.bundle", r_c2.stderr)
            self.assertNotIn("child_tampered", r_c2.stdout)

        with self.subTest(case="local directory package ./path/to/pkg:<item> anchors work_dir and tracks local files in trusted.json"):
            pkg_sub = repo / "packages" / "my_pkg" / "agents"
            pkg_sub.mkdir(parents=True, exist_ok=True)
            (pkg_sub / "main.bundle").write_text(
                "bundle sibling\n"
                "rule sub_rule\n",
                encoding="utf-8",
            )
            sibling_b = pkg_sub / "sibling.bundle"
            sibling_b.write_text(
                "rule sib_rule\n"
                "cmd printf local_pkg_sib_v1\n",
                encoding="utf-8",
            )
            (pkg_sub / "sub_rule.md").write_text(
                "# Description: Sub rule\n- LOCAL_PKG_SUB_RULE_BODY\n",
                encoding="utf-8",
            )
            (pkg_sub / "sib_rule.md").write_text(
                "# Description: Sibling rule\n- LOCAL_PKG_SIB_RULE_BODY\n",
                encoding="utf-8",
            )
            (repo / ".context.bundle").write_text(
                "bundle ./packages/my_pkg:main\n",
                encoding="utf-8",
            )
            self._trust(repo)
            r_lp1 = self._run([str(SCRIPT), "--plain"], cwd=str(repo))
            self._assert_ok(r_lp1)
            self.assertIn("LOCAL_PKG_SUB_RULE_BODY", r_lp1.stdout)
            self.assertIn("LOCAL_PKG_SIB_RULE_BODY", r_lp1.stdout)
            self.assertIn("local_pkg_sib_v1", r_lp1.stdout)

            # Also verify build_bundle directly on ./packages/my_pkg:main
            direct_body, _ = mod.build_bundle(
                work_dir=repo,
                cli_bundles=["./packages/my_pkg:main"],
                plain=True,
            )
            self.assertIn("LOCAL_PKG_SUB_RULE_BODY", direct_body)
            self.assertIn("LOCAL_PKG_SIB_RULE_BODY", direct_body)

            # Modifying sibling.bundle inside ./packages/my_pkg/agents/ invalidates composite sha256 trust
            sibling_b.write_text(
                "rule sib_rule\n"
                "cmd printf local_pkg_sib_tampered\n",
                encoding="utf-8",
            )
            r_lp2 = self._run([str(SCRIPT)], cwd=str(repo))
            self.assertNotEqual(r_lp2.returncode, 0)
            self.assertIn("untrusted .context.bundle", r_lp2.stderr)
            self.assertNotIn("local_pkg_sib_tampered", r_lp2.stdout)

        with self.subTest(case="context --init automatically records trust in trusted.json"):
            init_repo = self.tmp / "init_trusted_repo"
            init_repo.mkdir()
            self._git(init_repo, "init", "-q")
            self._git(init_repo, "symbolic-ref", "HEAD", "refs/heads/main")
            (init_repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
            self._git(init_repo, "add", "AGENTS.md")
            self._git(init_repo, "commit", "-q", "-m", "init")
            r_init = self._run([str(SCRIPT), "--init"], cwd=str(init_repo))
            self._assert_ok(r_init)
            init_spec_lines = [
                ln.strip()
                for ln in (init_repo / ".context.bundle").read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            self.assertIn("cmd git status -sb", init_spec_lines)
            self.assertNotIn("cmd git branch -vv", init_spec_lines)
            self.assertNotIn("cmd git log --oneline -10", init_spec_lines)
            self.assertTrue(mod.is_spec_trusted(init_repo / ".context.bundle"))
            r_run = self._run([str(SCRIPT)], cwd=str(init_repo))
            self._assert_ok(r_run)
            cmd_headers = [
                ln for ln in r_run.stdout.splitlines() if ln.startswith("===== $ ")
            ]
            self.assertIn("===== $ git status -sb =====", cmd_headers)
            self.assertNotIn("===== $ git branch -vv =====", cmd_headers)
            self.assertNotIn("===== $ git log --oneline -10 =====", cmd_headers)

    def test_flat_trusted_store_schema_and_canonical_shell_template_helper(self):
        mod = self._load_bundle_module()
        repo = self.tmp / "flat_trust_repo"
        repo.mkdir()
        spec = repo / ".context.bundle"
        spec.write_text("cmd printf flat_ok\n", encoding="utf-8")
        digest = mod._spec_sha256(spec)
        tpath = mod.trust_file_path()
        tpath.parent.mkdir(parents=True, exist_ok=True)

        # Legacy nested schemas are rejected/ignored
        for legacy_payload in (
            {"trusted": {str(spec.resolve()): {"sha256": digest}}},
            {"trusted": {str(spec.resolve()): digest}},
            {str(spec.resolve()): {"sha256": digest}},
        ):
            tpath.write_text(mod.json.dumps(legacy_payload), encoding="utf-8")
            self.assertEqual(mod._load_trusted_store(), {})
            self.assertFalse(mod.is_spec_trusted(spec))

        # Flat {realpath: sha256} schema is accepted
        tpath.write_text(mod.json.dumps({str(spec.resolve()): digest}), encoding="utf-8")
        self.assertEqual(mod._load_trusted_store(), {str(spec.resolve()): digest})
        self.assertTrue(mod.is_spec_trusted(spec))

        # Canonical _extract_directive_shell_template covers cmd, let subshell, file subshell, and header
        sub_let = "let x=" + "$" + "( printf hi )"
        sub_let_empty = "let x=" + "$" + "( )"
        sub_file = "file " + "$" + "( git diff --name-only )"
        self.assertEqual(
            mod._extract_directive_shell_template("cmd echo hello"),
            ("cmd", "echo hello", "cmd echo hello", "command 'echo hello'"),
        )
        self.assertEqual(
            mod._extract_directive_shell_template("cmd(max_tokens=500, nonempty=1) echo hello"),
            ("cmd", "echo hello", "cmd echo hello", "command 'echo hello'"),
        )
        self.assertEqual(
            mod._extract_directive_shell_template("cmd(max_tokens={{lim:500}}) git diff --stat"),
            ("cmd", "git diff --stat", "cmd git diff --stat", "command 'git diff --stat'"),
        )
        self.assertEqual(
            mod._extract_directive_shell_template(sub_let),
            ("let", "printf hi", "let x=" + "$" + "(printf hi)", "command substitution '" + "$" + "(printf hi)'"),
        )
        self.assertEqual(
            mod._extract_directive_shell_template(sub_file),
            ("file", "git diff --name-only", "file " + "$" + "(git diff --name-only)", "command substitution '" + "$" + "(git diff --name-only)'"),
        )
        self.assertEqual(
            mod._extract_directive_shell_template("file(user) " + "$" + "( git diff --name-only )"),
            ("file", "git diff --name-only", "file " + "$" + "(git diff --name-only)", "command substitution '" + "$" + "(git diff --name-only)'"),
        )
        self.assertEqual(
            mod._extract_directive_shell_template("header Bundle-Pre-Run: make check"),
            ("header", "Bundle-Pre-Run: make check", "header Bundle-Pre-Run: make check", "'header Bundle-Pre-Run: make check'"),
        )
        for non_shell in (
            "cmd   ",
            "cmd() echo hi",
            "cmd(max_tokens=10)   ",
            "cmd(max_tokens=10)echo hi",
            "cmd(max_tokens=10 echo hi",
            "let x=literal",
            sub_let_empty,
            "file README.md",
            "header   ",
            "prompt hi",
        ):
            self.assertIsNone(mod._extract_directive_shell_template(non_shell))

    def test_compiled_agents_md_trust_tracks_block_only(self):
        mod = self._load_bundle_module()
        agents = self._write_compiled(mod, "cmd echo compiled-ok\n")
        env = self._offline_env()
        r = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("untrusted AGENTS.md", r.stderr)
        self._trust()
        r = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=env)
        self._assert_ok(r)
        self.assertEqual(r.stdout.count("===== $ echo compiled-ok =====\ncompiled-ok"), 1)
        with self.subTest(case="user edits keep trust"):
            agents.write_text("# Edited\n\n" + agents.read_text(encoding="utf-8"), encoding="utf-8")
            self._assert_ok(self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=env))
        with self.subTest(case="block edits require trust again"):
            self._write_compiled(mod, "cmd echo changed\n")
            r = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=env)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("untrusted AGENTS.md", r.stderr)

    def test_repeatable_bundle_stdin_piping_overlay_trust_and_relative_url_imports(self):
        mod = self._load_bundle_module()

        # 1. Relative rule & bundle imports inside URL bundles (./foo.md, foo, ./sub.bundle, sub)
        url_dir = self.tmp / "remote_url_dir"
        (url_dir / "nested").mkdir(parents=True)
        (url_dir / "r_dot.md").write_text(
            "# Description: Dot rule\n- URL dot rule body {{v:1}}.\n",
            encoding="utf-8",
        )
        (url_dir / "r_bare.md").write_text(
            "# Description: Bare rule\n- URL bare rule body {{v:1}}.\n",
            encoding="utf-8",
        )
        (url_dir / "nested" / "r_nested.md").write_text(
            "# Description: Nested rule\n- URL nested rule body.\n",
            encoding="utf-8",
        )
        (url_dir / "nested" / "sub.bundle").write_text(
            "rule ./r_nested\n"
            "rule ../r_bare v=from_sub\n"
            "cmd echo url_sub_cmd_ok\n"
            "prompt url_sub_prompt_piped={{.piped:}}\n",
            encoding="utf-8",
        )
        main_url_bundle = url_dir / "main.bundle"
        main_url_bundle.write_text(
            "rule ./r_dot.md v=from_main\n"
            "bundle ./nested/sub.bundle\n",
            encoding="utf-8",
        )
        second_url_bundle = url_dir / "second.bundle"
        second_url_bundle.write_text(
            "bundle nested/sub\n"
            "prompt second_url_task={{todo_md.task:none}}\n",
            encoding="utf-8",
        )

        # 2. Standalone repeatable -b / --bundle ignores local .context.bundle, reads piped stdin, and trusts CLI bundle cmds
        (self.tmp / ".context.bundle").write_text(
            "cmd echo untrusted_local_should_be_ignored\n"
            "prompt local_spec_should_be_ignored\n",
            encoding="utf-8",
        )
        piped_preamble = (
            "Bundle-Name: vitalio/todo-md\n"
            "Task: F47\n"
            "Role: execute\n"
            "\n"
            "Piped task prompt body\n"
        )
        r_standalone = self._run(
            [
                str(SCRIPT),
                "-b",
                main_url_bundle.as_uri(),
                "--bundle",
                second_url_bundle.as_uri(),
            ],
            cwd=str(self.tmp),
            input=piped_preamble,
        )
        self._assert_ok(r_standalone)
        self.assertNotIn("untrusted_local_should_be_ignored", r_standalone.stdout)
        self.assertNotIn("local_spec_should_be_ignored", r_standalone.stdout)
        self.assertIn("URL dot rule body from_main.", r_standalone.stdout)
        self.assertIn("URL nested rule body.", r_standalone.stdout)
        self.assertIn("URL bare rule body from_sub.", r_standalone.stdout)
        self.assertIn("===== $ echo url_sub_cmd_ok =====\nurl_sub_cmd_ok", r_standalone.stdout)
        self.assertIn("Piped task prompt body", r_standalone.stdout)
        self.assertIn("url_sub_prompt_piped=1", r_standalone.stdout)
        self.assertIn("second_url_task=F47", r_standalone.stdout)
        _nonce, st_frags = self._extract_fragments(r_standalone.stdout)
        st_rule_chains = [f[0]["chain"] for f in st_frags if f[0].get("kind") == "rule" and f[0].get("id") != "vitalio/context-bundle:context"]
        self.assertIn([main_url_bundle.as_uri()], st_rule_chains)
        self.assertIn([main_url_bundle.as_uri(), (url_dir / "nested" / "sub.bundle").as_uri()], st_rule_chains)

        # 3. Piped upstream context-bundle-protocol stream into -b / --bundle unpacks and chains Bundle-Command
        r_stage1 = self._run(
            [str(SCRIPT), "-b", "vitalio/todo-md", "-p", "Stage 1 prompt"],
            cwd=str(self.tmp),
        )
        self._assert_ok(r_stage1)
        r_stage2 = self._run(
            [str(SCRIPT), "-b", main_url_bundle.as_uri()],
            cwd=str(self.tmp),
            input=r_stage1.stdout,
        )
        self._assert_ok(r_stage2)
        self.assertIn(
            f"Bundle-Command: context -b vitalio/todo-md -p 'Stage 1 prompt' | context -b {main_url_bundle.as_uri()}",
            r_stage2.stdout,
        )
        self.assertIn("Task management (`todo`)", r_stage2.stdout)
        self.assertIn("Stage 1 prompt", r_stage2.stdout)
        self.assertIn("url_sub_prompt_piped=1", r_stage2.stdout)

        # 4. Overlay mode (-f .context.bundle -b <url> and -f AGENTS.md -b <url>) and trust separation
        mount_dir = self.tmp / "overlay_mount"
        mount_dir.mkdir(exist_ok=True)
        # Declarative untrusted .context.bundle (no cmd) + CLI -b <url> (with cmd) succeeds without trusting .context.bundle
        (self.tmp / ".context.bundle").write_text(
            f"mount {mount_dir.name}\n"
            "rule vitalio/agents-rules:core/ssot\n"
            "prompt base_spec_prompt\n",
            encoding="utf-8",
        )
        r_overlay_spec = self._run(
            [str(SCRIPT), "-f", ".context.bundle", "-b", main_url_bundle.as_uri()],
            cwd=str(self.tmp),
        )
        self._assert_ok(r_overlay_spec)
        self.assertIn(f"Bundle-Mount: {mount_dir.resolve()}", r_overlay_spec.stdout)
        self.assertIn("Single source of truth & DRY", r_overlay_spec.stdout)
        self.assertIn("URL dot rule body from_main.", r_overlay_spec.stdout)
        self.assertIn("===== $ echo url_sub_cmd_ok =====\nurl_sub_cmd_ok", r_overlay_spec.stdout)
        _n_ov, ov_frags = self._extract_fragments(r_overlay_spec.stdout)
        ov_cmd_frags = [f for f in ov_frags if f[0].get("kind") == "cmd"]
        self.assertEqual(len(ov_cmd_frags), 1)
        self.assertEqual(
            ov_cmd_frags[0][0]["chain"],
            [".context.bundle", main_url_bundle.as_uri(), (url_dir / "nested" / "sub.bundle").as_uri()],
        )

        # Untrusted base -f AGENTS.md (declarative) + CLI -b <url> (with cmd) succeeds offline for base + URL overlay
        self._write_compiled(mod, "bundle vitalio/agents-rules:core\nprompt base_compiled_prompt\n")
        r_overlay_agents = self._run(
            [str(SCRIPT), "-f", "AGENTS.md", "--bundle", main_url_bundle.as_uri()],
            cwd=str(self.tmp),
            env=self._offline_env(),
        )
        self._assert_ok(r_overlay_agents)
        self.assertIn("Single source of truth & DRY", r_overlay_agents.stdout)
        self.assertIn("===== $ echo url_sub_cmd_ok =====\nurl_sub_cmd_ok", r_overlay_agents.stdout)
        self.assertIn("base_compiled_prompt", r_overlay_agents.stdout)

        # Untrusted base -f .context.bundle containing a shell cmd still fails even when -b <url> is passed
        (self.tmp / ".context.bundle").write_text(
            "cmd echo untrusted_base_cmd\n",
            encoding="utf-8",
        )
        r_untrusted_base = self._run(
            [str(SCRIPT), "-f", ".context.bundle", "-b", main_url_bundle.as_uri()],
            cwd=str(self.tmp),
        )
        self.assertNotEqual(r_untrusted_base.returncode, 0)
        self.assertIn("untrusted .context.bundle", r_untrusted_base.stderr)
        self.assertIn("untrusted_base_cmd", r_untrusted_base.stderr)

        # Untrusted base -f AGENTS.md containing a shell cmd still fails even when -b <url> is passed
        self._write_compiled(mod, "cmd echo untrusted_compiled_cmd\n")
        r_untrusted_agents = self._run(
            [str(SCRIPT), "-f", "AGENTS.md", "-b", main_url_bundle.as_uri()],
            cwd=str(self.tmp),
            env=self._offline_env(),
        )
        self.assertNotEqual(r_untrusted_agents.returncode, 0)
        self.assertIn("untrusted AGENTS.md", r_untrusted_agents.stderr)
        self.assertIn("untrusted_compiled_cmd", r_untrusted_agents.stderr)

    def test_standalone_trust_module_store_and_cli(self):
        trust_mod = importlib.import_module("src.trust")
        self.assertFalse(hasattr(trust_mod, "_trust_sibling_fn"))
        spec = self.tmp / ".context.bundle"
        spec.write_text("cmd echo standalone_trust_ok\n", encoding="utf-8")
        self.assertFalse(trust_mod.is_spec_trusted(spec))
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc = trust_mod.cmd_trust(["-C", str(self.tmp)])
        self.assertEqual(rc, 0)
        self.assertTrue(trust_mod.is_spec_trusted(spec))
        rc_cmd, out_cmd, ms_cmd = trust_mod._run_spec_command("printf trust_exec_ok", self.tmp)
        self.assertEqual((rc_cmd, out_cmd), (0, "trust_exec_ok"))
        self.assertGreaterEqual(ms_cmd, 0)
        mod = self._load_bundle_module()
        agents = self._write_compiled(mod, "bundle vitalio/agents-rules:core\ncmd echo compiled_trust_ok\n")
        with contextlib.redirect_stdout(io.StringIO()):
            rc_agents = trust_mod.cmd_trust(["-C", str(self.tmp)])
        self.assertEqual(rc_agents, 0)
        self.assertTrue(trust_mod.is_spec_trusted(agents))


    def test_trust_check_mode_exit_codes_without_store_writes(self):
        iso = self.tmp / "iso_state"
        store_file = iso / "trusted.json"
        xdg_store = self.tmp / "state" / "context-bundle" / "trusted.json"
        repo = self.tmp / "check_repo"
        repo.mkdir()
        spec = repo / ".context.bundle"
        spec.write_text("cmd printf 'xdg=%s' \"$XDG_STATE_HOME\"\n", encoding="utf-8")
        plain = self.tmp / "plain_repo"
        plain.mkdir()
        (plain / ".context.bundle").write_text("prompt hello\n", encoding="utf-8")

        def check(*extra):
            return self._run([str(SCRIPT), "--trust", "--check", *extra])

        with mock.patch.dict(os.environ, {"CONTEXT_BUNDLE_STATE_DIR": str(iso)}):
            with self.subTest(case="untrusted spec exits 1 without writing the store"):
                r = check("-C", str(repo))
                self.assertEqual(r.returncode, 1, msg=r.stderr)
                self.assertEqual(r.stdout, "")
                self.assertEqual(r.stderr.count("\n"), 1)
                self.assertIn(f"untrusted {spec.resolve()}", r.stderr)
                self.assertFalse(iso.exists())

            with self.subTest(case="trust writes only the isolated store"):
                self._trust(repo)
                self.assertTrue(store_file.is_file())
                self.assertFalse(xdg_store.exists())

            with self.subTest(case="trusted spec exits 0 and leaves the store untouched"):
                before = (store_file.read_bytes(), store_file.stat().st_mtime_ns)
                r = check(str(repo))
                self.assertEqual(r.returncode, 0, msg=r.stderr)
                self.assertEqual(r.stdout, "")
                self.assertIn(f"trusted {spec.resolve()}", r.stderr)
                self.assertEqual((store_file.read_bytes(), store_file.stat().st_mtime_ns), before)

            with self.subTest(case="bundle commands keep the caller XDG_STATE_HOME"):
                r = self._run([str(SCRIPT), "--plain"], cwd=str(repo))
                self._assert_ok(r)
                self.assertEqual(r.stdout.count(f"xdg={self.tmp / 'state'}"), 1)

            with self.subTest(case="--list prints the store path on stderr only"):
                r = self._run([str(SCRIPT), "--trust", "--list"])
                self._assert_ok(r)
                self.assertIn(str(store_file), r.stderr)
                lines = r.stdout.splitlines()
                self.assertEqual(len(lines), 1)
                self.assertRegex(lines[0], r"^[0-9a-f]{64}  /")

            with self.subTest(case="modified spec exits 1 with a modified note"):
                spec.write_text("cmd echo changed\n", encoding="utf-8")
                before = store_file.read_bytes()
                r = check("-C", str(repo))
                self.assertEqual(r.returncode, 1, msg=r.stderr)
                self.assertIn("modified since last --trust", r.stderr)
                self.assertEqual(store_file.read_bytes(), before)

            with self.subTest(case="spec without shell commands exits 0"):
                r = check("-C", str(plain))
                self.assertEqual(r.returncode, 0, msg=r.stderr)
                self.assertIn("no shell commands", r.stderr)

            with self.subTest(case="compiled AGENTS.md block uses the overlay digest"):
                mod = self._load_bundle_module()
                self._write_compiled(mod, "bundle vitalio/agents-rules:core\ncmd echo compiled_check\n")
                r = check("-C", str(self.tmp))
                self.assertEqual(r.returncode, 1, msg=r.stderr)
                self.assertIn("untrusted", r.stderr)
                self._trust(self.tmp)
                r = check("-C", str(self.tmp))
                self.assertEqual(r.returncode, 0, msg=r.stderr)

            for name, extra, needle in (
                ("missing spec", ("-C", str(self.tmp / "nowhere_repo")), "not found"),
                ("missing -f file", ("-C", str(repo), "-f", "missing.bundle"), "not found"),
                ("with --revoke", ("--revoke",), "usage: context --trust"),
                ("with --list", ("--list",), "usage: context --trust"),
                ("unknown flag", ("--bogus",), "usage: context --trust"),
                ("-C without value", ("-C",), "requires a directory path"),
            ):
                with self.subTest(case=f"usage error exits 2: {name}"):
                    before = store_file.read_bytes()
                    r = check(*extra)
                    self.assertEqual(r.returncode, 2, msg=r.stderr)
                    self.assertEqual(r.stdout, "")
                    self.assertIn(needle, r.stderr)
                    self.assertEqual(store_file.read_bytes(), before)

        with mock.patch.dict(os.environ, {"CONTEXT_BUNDLE_STATE_DIR": "relative/state"}):
            with self.subTest(case="relative override fails on store access"):
                r = check("-C", str(repo))
                self.assertEqual(r.returncode, 2, msg=r.stderr)
                self.assertIn("must be an absolute path", r.stderr)
                r_list = self._run([str(SCRIPT), "--trust", "--list"])
                self.assertNotEqual(r_list.returncode, 0)
                self.assertIn("must be an absolute path", r_list.stderr)
                r_plain = check("-C", str(plain))
                self.assertEqual(r_plain.returncode, 0, msg=r_plain.stderr)
                self.assertFalse((repo / "relative").exists())

    def test_cmd_options_strip_from_trust_templates_and_external_digest(self):
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        ext_bundle = pkg_dir / "agents" / "ext_opts.bundle"
        ext_bundle.write_text(
            "cmd(max_tokens=100, nonempty=1) printf ext_opts_clean\n",
            encoding="utf-8",
        )
        repo = self.tmp / "trust_cmd_opts_repo"
        repo.mkdir()
        spec = repo / ".context.bundle"
        spec.write_text(
            "bundle vitalio/agents-rules:ext_opts\n"
            "cmd(max_lines=5, nonempty=1) printf root_opts_clean\n",
            encoding="utf-8",
        )
        r_untrusted = self._run([str(SCRIPT)], cwd=str(repo))
        self.assertNotEqual(r_untrusted.returncode, 0)
        self.assertIn("command 'printf root_opts_clean'", r_untrusted.stderr)
        self.assertIn("cmd printf ext_opts_clean (external bundle vitalio/agents-rules:ext_opts)", r_untrusted.stderr)
        self.assertIn("cmd printf root_opts_clean", r_untrusted.stderr)
        self.assertNotIn("cmd(max_tokens", r_untrusted.stderr)
        self.assertNotIn("cmd(max_lines", r_untrusted.stderr)

        self._trust(repo)
        mod = self._load_bundle_module()
        digest_before = mod._load_trusted_store()[str(spec.resolve())]

        # Changing cmd(...) limits in external bundle keeps command-tree trust digest unchanged
        ext_bundle.write_text(
            "cmd(max_tokens=5000 max_lines=40 nonempty=0) printf ext_opts_clean\n",
            encoding="utf-8",
        )
        self.assertTrue(mod.is_spec_trusted(spec))
        self.assertEqual(mod._spec_sha256(spec), digest_before)
        r_trusted = self._run([str(SCRIPT)], cwd=str(repo))
        self._assert_ok(r_trusted)
        self.assertIn("===== $ printf ext_opts_clean =====\next_opts_clean", r_trusted.stdout)
        self.assertIn("===== $ printf root_opts_clean =====\nroot_opts_clean", r_trusted.stdout)

        # Modifying the underlying shell command in external bundle invalidates trust
        ext_bundle.write_text(
            "cmd(max_tokens=5000) printf ext_opts_tampered\n",
            encoding="utf-8",
        )
        self.assertFalse(mod.is_spec_trusted(spec))
        r_tampered = self._run([str(SCRIPT)], cwd=str(repo))
        self.assertNotEqual(r_tampered.returncode, 0)
        self.assertIn("cmd printf ext_opts_tampered", r_tampered.stderr)

    def test_cmd_tty_progress_indicator_and_missing_dev_tty_fallback(self):
        mod = self._load_bundle_module()

        # 1. Custom/fake tty_path receives persistent dimmed newline-terminated log and streamed command stderr
        fake_tty = self.tmp / "progress_tty.log"
        with mock.patch.object(sys, "argv", ["context"]):
            rc, out, ms = mod._run_spec_command(
                "printf clean_cmd_stdout && printf 'streamed_cmd_stderr\\n' >&2",
                self.tmp,
                show_progress=True,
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
                mock.patch.object(sys, "stdin", _TtyStringIO("")),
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

    def test_untrusted_multiline_diagnostics_truncation_tty_and_modified_digest(self):
        import builtins

        mod = self._load_bundle_module()
        pkg_dir = Path(os.environ["CONTEXT_BUNDLE_LOCAL_PKG_DIR"])
        ext_bundles = pkg_dir / "agents"
        repo = self.tmp / "diag_repo"
        repo.mkdir()
        spec = repo / ".context.bundle"
        resolved_spec = spec.resolve()

        with self.subTest(case="_format_pending_commands omits fallback when non-empty and keeps fallback when empty"):
            spec.write_text("cmd printf alpha\ncmd printf beta\n", encoding="utf-8")
            snap = mod._get_spec_trust_snapshot(spec, prog="context")
            self.assertEqual(
                mod._format_pending_commands(spec, "command 'printf alpha'", "context", snapshot=snap),
                ["cmd printf alpha", "cmd printf beta"],
            )
            empty_snap = ({resolved_spec}, [], [], "0" * 64)
            self.assertEqual(
                mod._format_pending_commands(spec, "command 'printf dynamic'", "context", snapshot=empty_snap),
                ["command 'printf dynamic'"],
            )
            self.assertEqual(
                mod._format_pending_commands(spec, "", "context", snapshot=empty_snap),
                [],
            )

        with self.subTest(case="end-to-end empty static snapshot falls back cleanly to runtime reason"):
            spec.write_text("let kw=cmd\n{{kw}} printf dynamic_only\n", encoding="utf-8")
            r_dyn = self._run([str(SCRIPT)], cwd=str(repo))
            self.assertNotEqual(r_dyn.returncode, 0)
            dyn_lines = r_dyn.stderr.splitlines()
            self.assertEqual(
                dyn_lines,
                [
                    f"context: untrusted .context.bundle ({resolved_spec}): refusing to execute command 'printf dynamic_only'",
                    "pending shell commands:",
                    "  - command 'printf dynamic_only'",
                    "inspect .context.bundle and run 'context --trust' to trust this file",
                ],
            )

        long_ext_tail = "EXT_TRAILING_MARKER_SHOULD_TRUNCATE_IN_ERROR"
        long_loc_tail = "LOC_TRAILING_MARKER_SHOULD_TRUNCATE_IN_ERROR"
        long_root_tail = "ROOT_TRAILING_MARKER_SHOULD_TRUNCATE_IN_ERROR"
        ext_long_cmd = "printf   '" + ("ext_payload_" * 12) + long_ext_tail + "'"
        loc_long_cmd = (
            'printf "fake (local bundle ./decoy.bundle) '
            + ("loc_payload_" * 12)
            + long_loc_tail
            + '"'
        )
        root_long_cmd = "printf\t'" + ("root_payload_" * 12) + long_root_tail + "'"

        (ext_bundles / "ext_diag_long.bundle").write_text(
            f"cmd {ext_long_cmd}\n",
            encoding="utf-8",
        )
        local_child = repo / "child_diag.bundle"
        local_child.write_text(
            f"cmd {loc_long_cmd}\n",
            encoding="utf-8",
        )
        sub_let = "let branch_v=" + chr(36) + "(printf branch_sub)"
        spec.write_text(
            "bundle vitalio/agents-rules:ext_diag_long\n"
            "bundle ./child_diag.bundle\n"
            f"cmd {root_long_cmd}\n"
            "if role=work\n"
            f"    {sub_let}\n"
            "else\n"
            "    cmd printf else_branch_cmd\n",
            encoding="utf-8",
        )

        with self.subTest(case="never-trusted multiline summary truncates long bodies, preserves origin suffixes, and omits duplicate fallback"):
            r_never = self._run([str(SCRIPT)], cwd=str(repo))
            self.assertNotEqual(r_never.returncode, 0)
            lines = r_never.stderr.splitlines()
            self.assertEqual(len(lines), 8)
            self.assertTrue(
                lines[0].startswith(
                    f"context: untrusted .context.bundle ({resolved_spec}): refusing to execute command "
                )
            )
            self.assertNotIn("modified since last --trust", r_never.stderr)
            self.assertTrue(lines[0].endswith("..."))
            self.assertNotIn(long_root_tail, lines[0])
            self.assertEqual(lines[1], "pending shell commands:")

            bullets = lines[2:7]
            for b in bullets:
                self.assertTrue(b.startswith("  - "))
            self.assertTrue(
                bullets[0].endswith("... (external bundle vitalio/agents-rules:ext_diag_long)")
            )
            self.assertIn("cmd printf 'ext_payload_", bullets[0])
            self.assertNotIn("   ", bullets[0])
            self.assertNotIn(long_ext_tail, bullets[0])

            self.assertTrue(bullets[1].endswith("... (local bundle ./child_diag.bundle)"))
            self.assertIn("(local bundle ./decoy.bundle)", bullets[1])
            self.assertNotIn(long_loc_tail, bullets[1])

            self.assertTrue(bullets[2].startswith("  - cmd printf 'root_payload_"))
            self.assertTrue(bullets[2].endswith("..."))
            self.assertNotIn("\t", bullets[2])
            self.assertNotIn(long_root_tail, bullets[2])

            self.assertEqual(bullets[3], f"  - {sub_let}")
            self.assertEqual(bullets[4], "  - cmd printf else_branch_cmd")
            for b in bullets:
                self.assertFalse(b.startswith("  - command "))

            self.assertEqual(
                lines[7],
                "inspect .context.bundle and run 'context --trust' to trust this file",
            )

        def run_with_captured_dev_tty(answer: str) -> tuple[int, str, str, str]:
            real_open = builtins.open
            tty_writes: list[str] = []

            def fake_open(file, mode="r", *args, **kwargs):
                if str(file) == "/dev/tty":
                    if "w" in mode:
                        buf = io.StringIO()
                        orig_close = buf.close

                        def capture_close():
                            tty_writes.append(buf.getvalue())
                            orig_close()

                        buf.close = capture_close  # type: ignore[method-assign]
                        return buf
                    return io.StringIO(answer)
                return real_open(file, mode, *args, **kwargs)

            tty_stdout = _TtyStringIO()
            err_buf = io.StringIO()
            old_cwd = os.getcwd()
            rc = 0
            try:
                os.chdir(repo)
                with (
                    mock.patch("builtins.open", side_effect=fake_open),
                    mock.patch.object(sys, "argv", ["context"]),
                    mock.patch.object(sys, "stdin", _TtyStringIO("")),
                    mock.patch.object(sys, "stdout", tty_stdout),
                    contextlib.redirect_stderr(err_buf),
                ):
                    try:
                        res = mod.main([])
                        rc = int(res) if isinstance(res, int) else 0
                    except SystemExit as exc:
                        if isinstance(exc.code, int):
                            rc = exc.code
                        elif exc.code is not None:
                            err_buf.write(f"{exc.code}\n")
                            rc = 1
                    out_val = tty_stdout.getvalue()
            finally:
                os.chdir(old_cwd)
            return rc, out_val, err_buf.getvalue(), "".join(tty_writes)

        with self.subTest(case="interactive /dev/tty prompt keeps full untruncated commands without duplicate fallback"):
            rc_no, _out_no, err_no, prompt_no = run_with_captured_dev_tty("n\n")
            self.assertNotEqual(rc_no, 0)
            self.assertIn(
                f"context: untrusted {resolved_spec} requests permission to execute shell commands:\n",
                prompt_no,
            )
            self.assertNotIn("modified since last --trust", prompt_no)
            self.assertIn(long_ext_tail, prompt_no)
            self.assertIn(long_loc_tail, prompt_no)
            self.assertIn(long_root_tail, prompt_no)
            self.assertIn(
                f"  - cmd {ext_long_cmd} (external bundle vitalio/agents-rules:ext_diag_long)\n",
                prompt_no,
            )
            self.assertIn(
                f"  - cmd {loc_long_cmd} (local bundle ./child_diag.bundle)\n",
                prompt_no,
            )
            self.assertIn(f"  - cmd {root_long_cmd}\n", prompt_no)
            self.assertNotIn("  - command ", prompt_no)
            # Declining falls through to the truncated multiline error
            self.assertNotIn(long_ext_tail, err_no)
            self.assertIn("... (external bundle vitalio/agents-rules:ext_diag_long)", err_no)

            rc_yes, out_yes, err_yes, _prompt_yes = run_with_captured_dev_tty("y\n")
            self.assertEqual(rc_yes, 0, msg=err_yes)
            self.assertIn(long_root_tail, out_yes)

        with self.subTest(case="stale digest in trusted.json annotates both non-interactive errors and /dev/tty prompts"):
            spec.write_text("cmd printf updated_after_trust\n", encoding="utf-8")
            r_mod = self._run([str(SCRIPT)], cwd=str(repo))
            self.assertNotEqual(r_mod.returncode, 0)
            mod_lines = r_mod.stderr.splitlines()
            self.assertEqual(
                mod_lines,
                [
                    f"context: untrusted .context.bundle ({resolved_spec}, modified since last --trust): "
                    "refusing to execute command 'printf updated_after_trust'",
                    "pending shell commands:",
                    "  - cmd printf updated_after_trust",
                    "inspect .context.bundle and run 'context --trust' to trust this file",
                ],
            )

            rc_tty_mod, _out_tm, _err_tm, prompt_mod = run_with_captured_dev_tty("n\n")
            self.assertNotEqual(rc_tty_mod, 0)
            self.assertIn(
                f"context: untrusted {resolved_spec} (modified since last --trust) "
                "requests permission to execute shell commands:\n",
                prompt_mod,
            )
            self.assertEqual(prompt_mod.count("  - "), 1)

            # Revoking trust removes the digest so subsequent errors omit 'modified since last --trust'
            r_rev = self._run([str(SCRIPT), "--trust", "--revoke", "-C", str(repo)])
            self._assert_ok(r_rev)
            r_after_rev = self._run([str(SCRIPT)], cwd=str(repo))
            self.assertNotEqual(r_after_rev.returncode, 0)
            self.assertIn(f"untrusted .context.bundle ({resolved_spec}):", r_after_rev.stderr)
            self.assertNotIn("modified since last --trust", r_after_rev.stderr)

        with self.subTest(case="custom -f bundle in another directory formats standalone inspect/trust final line and preserves external reason origin"):
            custom_spec = repo / "custom.bundle"
            custom_spec.write_text("bundle vitalio/agents-rules:ext_diag_long\n", encoding="utf-8")
            r_custom = self._run(
                [str(SCRIPT), "-C", str(repo), "-f", "custom.bundle"],
                cwd=str(self.tmp),
            )
            self.assertNotEqual(r_custom.returncode, 0)
            c_lines = r_custom.stderr.splitlines()
            self.assertEqual(len(c_lines), 4)
            self.assertTrue(
                c_lines[0].startswith(
                    f"context: untrusted custom.bundle ({custom_spec.resolve()}): refusing to execute command "
                )
            )
            self.assertTrue(
                c_lines[0].endswith("... in external bundle 'vitalio/agents-rules:ext_diag_long'")
            )
            self.assertEqual(c_lines[1], "pending shell commands:")
            self.assertTrue(
                c_lines[2].endswith("... (external bundle vitalio/agents-rules:ext_diag_long)")
            )
            self.assertEqual(
                c_lines[3],
                f"inspect {custom_spec.resolve()} and run "
                f"'context --trust -C {repo.resolve()} -f {custom_spec.resolve()}' to trust this file",
            )

        with self.subTest(case="compiled AGENTS.md reports modified since last --trust only after compiled block changes"):
            agents = self._write_compiled(mod, "cmd printf compiled_v1\n")
            env_off = self._offline_env()
            r_ag_new = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=env_off)
            self.assertNotEqual(r_ag_new.returncode, 0)
            self.assertIn(f"untrusted AGENTS.md ({agents.resolve()}):", r_ag_new.stderr)
            self.assertNotIn("modified since last --trust", r_ag_new.stderr)

            self._trust()
            self._write_compiled(mod, "cmd printf compiled_v2\n")
            r_ag_mod = self._run([str(SCRIPT), "--plain"], cwd=str(self.tmp), env=env_off)
            self.assertNotEqual(r_ag_mod.returncode, 0)
            self.assertIn(
                f"untrusted AGENTS.md ({agents.resolve()}, modified since last --trust):",
                r_ag_mod.stderr,
            )


if __name__ == "__main__":
    unittest.main()
