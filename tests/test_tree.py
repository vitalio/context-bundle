#!/usr/bin/env python3
"""Repository file tree (--tree) tests for context-bundle."""
import os
import unittest

from tests.helpers import AgentsBundleTestCase, SCRIPT


class TestTree(AgentsBundleTestCase):
    def test_tree_exclude_and_truncation(self):
        (self.tmp / "bumps" / "nested").mkdir(parents=True)
        (self.tmp / "bumps" / "nested" / "dump.txt").write_text("a\nb\nc\n", encoding="utf-8")
        (self.tmp / "tools").mkdir()
        for idx in range(12):
            (self.tmp / "tools" / f"tool_{idx:02d}.py").write_text("print(1)\n", encoding="utf-8")

        rt = self._run(
            [str(SCRIPT), "--tree", str(self.tmp), "-x", "bumps", "--max-lines", "12"],
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rt)
        self.assertIn("bumps/ (excluded)", rt.stdout)
        self.assertNotIn("dump.txt", rt.stdout)
        self.assertIn("tools/", rt.stdout)
        self.assertIn("more files", rt.stdout)

    def test_tree_pins_agents_md_and_rules_ignore_agents_md(self):
        sub = self.tmp / "pkg_repo" / "agents" / "core"
        sub.mkdir(parents=True)
        (sub / "AGENTS.md").write_text("# Core philosophy\n", encoding="utf-8")
        (sub / "ssot.md").write_text("# Description: SSOT\n- SSOT rule\n", encoding="utf-8")
        for idx in range(12):
            (sub / f"z_file_{idx:02d}.txt").write_text("line\n", encoding="utf-8")
        r_tree = self._run(
            [str(SCRIPT), "--tree", str(self.tmp / "pkg_repo"), "--max-lines", "12"],
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(r_tree)
        self.assertIn("AGENTS.md", r_tree.stdout)

        # Verify comment stripping in rules and dynamic {{role:}} target resolution in bundles
        role_dir = self.tmp / "pkg_repo" / "agents" / "role"
        role_dir.mkdir(parents=True)
        (role_dir / "audit.md").write_text(
            "# Description: Auditor\n# Maintainer comment that must be stripped\n<!-- html comment -->\n- Role (Auditor): Check consistency.\n",
            encoding="utf-8",
        )
        p_dir = self.tmp / "pkg_repo" / "agents"
        p_dir.mkdir(parents=True, exist_ok=True)
        (p_dir / "default.bundle").write_text(
            "# Description: Default\nrule core/ssot\nif role\n    rule role/{{role:}}\n",
            encoding="utf-8",
        )
        env = {**os.environ, "CONTEXT_BUNDLE_LOCAL_PKG_DIR": str(self.tmp / "pkg_repo")}
        r_role = self._run(
            [str(SCRIPT), "--bundle", "vitalio/agents-rules:default", "role=audit", "--plain"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self._assert_ok(r_role)
        self.assertIn("- Role (Auditor): Check consistency.", r_role.stdout)
        self.assertNotIn("Maintainer comment", r_role.stdout)
        self.assertNotIn("html comment", r_role.stdout)

    def test_tree_total_size_and_large_or_dense_file_sizes(self):
        repo = self.tmp / "size_repo"
        repo.mkdir()
        # Small regular file (< 16 KB and <= 120 B/line): compact (<N>L) only
        (repo / "small.py").write_text("print('ok')\n" * 10, encoding="utf-8")
        # Large file (>= 16 KB, normal line length): shows (<N>L, <X>K)
        (repo / "large.py").write_text(("x = " + "1" * 75 + "\n") * 220, encoding="utf-8")
        # Dense single-line file (< 16 KB, > 120 B/line): shows (<N>L, <X>K)
        (repo / "dense.min.js").write_text("var a=" + "0" * 2042 + ";\n", encoding="utf-8")

        rt = self._run(
            [str(SCRIPT), "--tree", str(repo)],
            capture_output=True,
            text=True,
            check=False,
        )
        self._assert_ok(rt)
        self.assertIn("small.py (10L)\n", rt.stdout)
        self.assertIn("large.py (220L, 17K)\n", rt.stdout)
        self.assertIn("dense.min.js (1L, 2K)\n", rt.stdout)
        self.assertIn("# Total: 3 files, 231 lines (19.3 KB)\n", rt.stdout)

    def test_tree_walk_fallback_prunes_cvs_and_cvsignore_preserving_agents_md(self):
        from src.tree import build_repo_tree

        repo = self.tmp / "cvs_repo"
        (repo / "CVS").mkdir(parents=True)
        (repo / "CVS" / "Root").write_text(":pserver:anon@cvs.example.org:/cvsroot\n", encoding="utf-8")
        (repo / "CVS" / "Entries").write_text("/Makefile/1.1/dummy//\n", encoding="utf-8")
        (repo / "src" / "CVS").mkdir(parents=True)
        (repo / "src" / "CVS" / "Entries").write_text("/main.c/1.1/dummy//\n", encoding="utf-8")
        (repo / ".svn").mkdir(parents=True)
        (repo / ".svn" / "entries").write_text("12\n", encoding="utf-8")
        (repo / ".hg").mkdir(parents=True)
        (repo / ".hg" / "dirstate").write_text("hg\n", encoding="utf-8")
        (repo / "build.linux" / "obj").mkdir(parents=True)
        (repo / "build.linux" / "obj" / "app.o").write_text("bin\n", encoding="utf-8")
        (repo / "build.x86").mkdir(parents=True)
        (repo / "build.x86" / "out.bin").write_text("bin\n", encoding="utf-8")
        (repo / "out").mkdir(parents=True)
        (repo / "out" / "bundle.js").write_text("var x = 1;\n", encoding="utf-8")
        (repo / "src" / "gen").mkdir(parents=True)
        (repo / "src" / "gen" / "auto.c").write_text("int g;\n", encoding="utf-8")
        (repo / "src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
        (repo / "src" / "main.o").write_text("obj\n", encoding="utf-8")
        (repo / "src" / "AGENTS.md").write_text("# Subdir agent guide\n", encoding="utf-8")
        (repo / "AGENTS.md").write_text("# Root agent guide\n", encoding="utf-8")
        (repo / "NOTES.md").write_text("# Ignored doc\n", encoding="utf-8")
        (repo / ".cvsignore").write_text(
            "# CVS ignore patterns\nbuild.* *.o\nAGENTS.md NOTES.md\nsrc/gen\n",
            encoding="utf-8",
        )
        (repo / ".gitignore").write_text("out/\nAGENTS.md\n", encoding="utf-8")

        tree_text = build_repo_tree(root_dir=repo)
        self.assertNotIn("CVS", tree_text)
        self.assertNotIn(".svn", tree_text)
        self.assertNotIn(".hg", tree_text)
        self.assertNotIn("build.linux", tree_text)
        self.assertNotIn("build.x86", tree_text)
        self.assertNotIn("main.o", tree_text)
        self.assertNotIn("NOTES.md", tree_text)
        self.assertNotIn("auto.c", tree_text)
        self.assertNotIn("out/", tree_text)
        self.assertIn("main.c (1L)", tree_text)
        self.assertEqual(tree_text.count("AGENTS.md (1L)"), 2)

    def test_tree_large_deep_repository_collapses_subsecond(self):
        import time
        from unittest import mock
        from src import tree as tree_mod

        # Synthesize 10,500 nested directories and 50,000 files
        rel_files: list[str] = ["AGENTS.md"]
        for top_i in range(15):
            for mid_i in range(35):
                for leaf_i in range(20):
                    d_path = f"pkg_{top_i:02d}/mod_{mid_i:02d}/sub_{leaf_i:02d}"
                    for f_i in range(4):
                        rel_files.append(f"{d_path}/file_{f_i}.py")
        for extra_i in range(8000):
            rel_files.append(f"pkg_{extra_i % 15:02d}/extra_{extra_i:04d}.py")

        self.assertGreaterEqual(len(rel_files), 50000)

        with (
            mock.patch.object(tree_mod, "_collect_repo_files", new=lambda _r, _e: (rel_files, set())),
            mock.patch.object(tree_mod, "_inspect_file_meta", new=lambda _p: (25, False, 600, None)),
        ):
            t0 = time.monotonic()
            out_default = tree_mod.build_repo_tree(root_dir=self.tmp, max_lines=160, max_tokens=1600)
            elapsed_default = time.monotonic() - t0

            t1 = time.monotonic()
            out_token_bound = tree_mod.build_repo_tree(root_dir=self.tmp, max_lines=5000, max_tokens=400)
            elapsed_token_bound = time.monotonic() - t1

        self.assertLess(elapsed_default, 1.0)
        self.assertLess(elapsed_token_bound, 1.0)
        default_lines = out_default.strip().splitlines()
        self.assertLessEqual(len(default_lines), 160)
        self.assertLessEqual(tree_mod.approx_tokens(out_default), 1600)
        self.assertIn("AGENTS.md (25L)", out_default)
        self.assertIn("# Total: 50001 files, 1,250,025 lines", out_default)
        self.assertLessEqual(tree_mod.approx_tokens(out_token_bound), 400)

    def test_tree_renders_symlinks_without_traversing_or_reading_targets(self):
        from src.tree import build_repo_tree

        ext = self.tmp / "external_data"
        ext.mkdir()
        (ext / "secret.txt").write_text("outside\n" * 40, encoding="utf-8")
        (ext / "big.txt").write_text(("x" * 99 + "\n") * 200, encoding="utf-8")
        fifo_path = ext / "unopened.fifo"
        os.mkfifo(fifo_path)

        repo = self.tmp / "sym_repo"
        (repo / "sub").mkdir(parents=True)
        (repo / "app.py").write_text("print('hi')\n" * 3, encoding="utf-8")
        (repo / "sub" / "mod.py").write_text("v = 1\n" * 2, encoding="utf-8")

        os.symlink("app.py", repo / "tracked_file_link.py")
        os.symlink("../external_data/big.txt", repo / "untracked_file_link.txt")
        os.symlink(str(fifo_path), repo / "fifo_link")
        os.symlink("../external_data", repo / "tracked_dir_link")
        os.symlink("..", repo / "sub" / "cycle_dir_link")
        os.symlink("missing_tracked.txt", repo / "tracked_broken.txt")
        os.symlink("../no_such_dir/file.txt", repo / "untracked_broken.txt")
        os.symlink("self_loop", repo / "self_loop")

        out_walk = build_repo_tree(root_dir=repo)
        out_walk_ex = build_repo_tree(root_dir=repo, exclude_dirs=["tracked_dir_link"])

        self._git(repo, "init")
        self._git(
            repo,
            "add",
            "app.py",
            "sub/mod.py",
            "tracked_file_link.py",
            "tracked_dir_link",
            "tracked_broken.txt",
        )
        r_git = self._run([str(SCRIPT), "--tree", str(repo)])
        self._assert_ok(r_git)
        r_git_ex = self._run([str(SCRIPT), "--tree", str(repo), "-x", "tracked_dir_link"])
        self._assert_ok(r_git_ex)

        self.assertEqual(r_git.stdout, out_walk)
        self.assertEqual(r_git_ex.stdout, out_walk_ex)

        for label in (
            "tracked_file_link.py -> app.py\n",
            "untracked_file_link.txt -> ../external_data/big.txt\n",
            f"fifo_link -> {fifo_path}\n",
            "tracked_dir_link -> ../external_data\n",
            "cycle_dir_link -> ..\n",
            "tracked_broken.txt -> missing_tracked.txt (broken)\n",
            "untracked_broken.txt -> ../no_such_dir/file.txt (broken)\n",
            "self_loop -> self_loop (broken)\n",
            "# Total: 10 files, 5 lines (48 B)\n",
        ):
            with self.subTest(label=label.strip()):
                self.assertIn(label, r_git.stdout)

        self.assertNotIn("secret.txt", r_git.stdout)
        self.assertNotIn("(0L)", r_git.stdout)
        self.assertEqual(r_git_ex.stdout.count("tracked_dir_link/ (excluded)\n"), 1)
        self.assertNotIn("tracked_dir_link ->", r_git_ex.stdout)
        self.assertIn("# Total: 9 files, 5 lines (48 B)\n", r_git_ex.stdout)

        # Regression: stale cached index entries under a path replaced by a directory symlink
        swapped = repo / "swapped"
        swapped.mkdir()
        (swapped / "secret.txt").write_text("old\n", encoding="utf-8")
        self._git(repo, "add", "swapped/secret.txt")
        (swapped / "secret.txt").unlink()
        swapped.rmdir()
        os.symlink("../external_data", swapped)
        r_dirty = self._run([str(SCRIPT), "--tree", str(repo)])
        self._assert_ok(r_dirty)
        self.assertIn("swapped -> ../external_data\n", r_dirty.stdout)
        self.assertNotIn("swapped/", r_dirty.stdout)
        self.assertNotIn("secret.txt", r_dirty.stdout)

    def test_tree_symlinked_agents_md_pins_survives_ignores_and_marks_collapsed_ancestors(self):
        from src.tree import build_repo_tree

        shared = self.tmp / "shared_agents.md"
        shared.write_text("# Shared instructions\n" * 15, encoding="utf-8")
        ext_ignored = self.tmp / "ext_ignored"
        ext_ignored.mkdir()
        (ext_ignored / "ignored.txt").write_text("x\n", encoding="utf-8")

        repo = self.tmp / "agents_sym_repo"
        nested = repo / "pkg" / "nested"
        other = repo / "other" / "deep"
        nested.mkdir(parents=True)
        other.mkdir(parents=True)

        (repo / ".gitignore").write_text("AGENTS.md\n*.md\nignored_dir/\n", encoding="utf-8")
        (repo / ".cvsignore").write_text("AGENTS.md notes.md\n", encoding="utf-8")
        os.symlink(str(shared), repo / "AGENTS.md")
        os.symlink(str(shared), repo / "notes.md")
        os.symlink(str(ext_ignored), repo / "ignored_dir")
        (repo / "a_root.py").write_text("x = 1\n", encoding="utf-8")

        os.symlink("../../../shared_agents.md", nested / "AGENTS.md")
        (nested / "a_first.py").write_text("a = 1\n", encoding="utf-8")
        (nested / "b_second.py").write_text("b = 2\n", encoding="utf-8")
        for idx in range(6):
            (other / f"f_{idx}.py").write_text("z = 0\n", encoding="utf-8")

        full_tree = build_repo_tree(root_dir=repo)
        self.assertNotIn("notes.md", full_tree)
        self.assertNotIn("ignored_dir", full_tree)
        self.assertIn(f"AGENTS.md -> {shared}\n", full_tree)
        nested_lines = [ln.strip() for ln in full_tree.splitlines()]
        ag_idx = next(i for i, ln in enumerate(nested_lines) if "AGENTS.md -> ../../../shared_agents.md" in ln)
        af_idx = next(i for i, ln in enumerate(nested_lines) if "a_first.py (1L)" in ln)
        self.assertLess(ag_idx, af_idx)

        stage1_tree = build_repo_tree(root_dir=repo, max_lines=10)
        self.assertIn("nested/ (3 files, 2L, AGENTS.md)\n", stage1_tree)

        stage3_tree = build_repo_tree(root_dir=repo, max_lines=8)
        self.assertIn("pkg/ (3 files, 2L, AGENTS.md)\n", stage3_tree)
        self.assertIn("# Total: 13 files, 13 lines", stage3_tree)

    def test_tree_symlinks_participate_in_line_and_token_budgets(self):
        from src import tree as tree_mod

        repo = self.tmp / "budget_sym_repo"
        (repo / "links").mkdir(parents=True)
        (repo / "deep" / "sub").mkdir(parents=True)
        (repo / "main.py").write_text("x = 1\n" * 4, encoding="utf-8")
        for idx in range(12):
            os.symlink(f"../targets/long_target_name_{idx:02d}.py", repo / "links" / f"link_{idx:02d}.py")
        for idx in range(8):
            os.symlink(
                f"../../targets/very_long_nested_symlink_target_path_{idx:02d}.txt",
                repo / "deep" / "sub" / f"nested_link_{idx:02d}.txt",
            )

        out_line_budget = tree_mod.build_repo_tree(root_dir=repo, max_lines=12, max_tokens=1600)
        self.assertLessEqual(len(out_line_budget.strip().splitlines()), 12)
        self.assertIn("more files, 0L)", out_line_budget)
        self.assertIn("# Total: 21 files, 4 lines (24 B)\n", out_line_budget)

        out_tok_budget = tree_mod.build_repo_tree(root_dir=repo, max_lines=100, max_tokens=80)
        self.assertLessEqual(tree_mod.approx_tokens(out_tok_budget), 80)
        self.assertIn("# Total: 21 files, 4 lines (24 B)\n", out_tok_budget)


if __name__ == "__main__":
    unittest.main()
