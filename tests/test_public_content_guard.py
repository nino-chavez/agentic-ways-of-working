"""public-content-guard: find listed names in what is about to be public, in throwaway repos.

Run: python3 -m unittest discover -s tests
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GUARD = Path(__file__).parents[1] / "git-hooks/public-content-guard.py"


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.markers = self.root / "markers.txt"
        self.markers.write_text("# private names\nacme widgets\nzorgcorp\n")
        # No global or system config: the machine's own hooks stay out of the throwaway repo.
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                    "PUBLIC_CONTENT_MARKERS": str(self.markers)}
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.root)
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.commit("root", {"README.md": "clean\n"})

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, check=True, capture_output=True, text=True).stdout

    def commit(self, message, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def guard(self, *args, env=None):
        p = subprocess.run([sys.executable, str(GUARD), *args], cwd=self.repo, env=env or self.env, capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def test_self_test_passes(self):
        self.assertEqual(self.guard("--self-test")[0], 0)

    def test_staged_marker_blocks_and_names_the_line(self):
        (self.repo / "notes.md").write_text("fine\nworked example from Acme-Widgets\n")
        self.git("add", "notes.md")
        code, out = self.guard("--staged")
        self.assertEqual(code, 1)
        self.assertIn("BLOCKED", out)
        self.assertIn("notes.md:2  acme widgets", out)

    def test_staged_clean_change_passes(self):
        (self.repo / "notes.md").write_text("acme alone and widgets alone are fine\n")
        self.git("add", "notes.md")
        self.assertEqual(self.guard("--staged")[0], 0)

    def test_a_marker_in_a_new_or_renamed_path_blocks(self):
        (self.repo / "zorgcorp-plan.md").write_text("clean\n")
        self.git("add", "-A")
        self.assertIn("zorgcorp-plan.md (the path)  zorgcorp", self.guard("--staged")[1])
        self.git("reset", "-q", "--hard")
        self.git("mv", "README.md", "zorgcorp.md")
        code, out = self.guard("--staged")
        self.assertEqual(code, 1)
        self.assertIn("zorgcorp.md (the path)  zorgcorp", out)

    def test_allow_phrase_and_allow_path_from_the_opt_in_file(self):
        self.commit("opt in", {".public-content-guard": "allow: zorgcorp labs  # the public handle\nallow-path: vendor/*\n"})
        (self.repo / "a.md").write_text("see github.com/zorgcorp-labs/tool\n")
        (self.repo / "vendor").mkdir()
        (self.repo / "vendor/x.md").write_text("zorgcorp\n")
        self.git("add", "-A")
        self.assertEqual(self.guard("--staged")[0], 0)
        (self.repo / "a.md").write_text("see github.com/zorgcorp-labs/tool\nand bare zorgcorp\n")
        self.git("add", "-A")
        self.assertIn("a.md:2  zorgcorp", self.guard("--staged")[1])

    def test_tree_reads_every_tracked_file(self):
        self.assertEqual(self.guard("--tree")[0], 0)
        self.commit("slip", {"docs/deep/x.txt": "one\ntwo zorgcorp\n"})
        code, out = self.guard("--tree")
        self.assertEqual(code, 1)
        self.assertIn("docs/deep/x.txt:2  zorgcorp", out)

    def test_range_finds_a_name_a_later_commit_removed_and_one_in_a_message(self):
        base = self.git("rev-parse", "HEAD").strip()
        leaked = self.commit("add notes", {"notes.md": "about acme widgets\n"})
        self.commit("reword the notes", {"notes.md": "about a client\n"})
        self.commit("thanks to zorgcorp for the report", {"other.md": "clean\n"})
        self.assertEqual(self.guard("--tree")[0], 0)  # the tip is clean; the history is not
        code, out = self.guard("--range", f"{base}..HEAD")
        self.assertEqual(code, 1)
        self.assertIn(f"commit {leaked[:9]} notes.md:1  acme widgets", out)
        self.assertIn("message:1  zorgcorp", out)

    def test_no_marker_list_is_lenient_only_for_the_hook(self):
        env = {**self.env, "PUBLIC_CONTENT_MARKERS": str(self.root / "absent.txt")}
        self.assertEqual(self.guard("--staged", env=env)[0], 0)
        self.assertEqual(self.guard("--staged", "--require-markers", env=env)[0], 2)
        self.assertEqual(self.guard("--tree", env=env)[0], 2)
        self.assertEqual(self.guard("--range", "HEAD~0..HEAD", env=env)[0], 2)

    def test_opt_in_can_require_a_marker_list_for_staged_changes(self):
        self.commit("require markers", {".public-content-guard": "require-markers: yes\n"})
        env = {**self.env, "PUBLIC_CONTENT_MARKERS": str(self.root / "absent.txt")}
        code, out = self.guard("--staged", env=env)
        self.assertEqual(code, 2)
        self.assertIn("create it with one marker per line", out)

    def test_unknown_marker_requirement_also_blocks_without_a_list(self):
        self.commit("require markers", {".public-content-guard": "require-markers: later\n"})
        env = {**self.env, "PUBLIC_CONTENT_MARKERS": str(self.root / "absent.txt")}
        self.assertEqual(self.guard("--staged", env=env)[0], 2)

    def test_marker_requirement_rejects_an_empty_list(self):
        self.commit("require markers", {".public-content-guard": "require-markers: yes\n"})
        empty = self.root / "empty.txt"
        empty.write_text("# no markers yet\n")
        self.assertEqual(self.guard("--staged", env={**self.env, "PUBLIC_CONTENT_MARKERS": str(empty)})[0], 2)

    def test_a_removed_dash_line_and_an_added_plus_line_are_content(self):
        self.commit("sql", {"q.sql": "select 1;\n-- old note\n"})
        (self.repo / "q.sql").write_text("select 1;\n++ acme widgets\n")
        self.git("add", "-A")
        code, out = self.guard("--staged")
        self.assertEqual(code, 1)
        self.assertIn("q.sql:2  acme widgets", out)

    def test_a_binary_file_has_its_path_checked(self):
        (self.repo / "acme-widgets.png").write_bytes(b"\x89PNG\x00\x00binary\x00")
        self.git("add", "-A")
        code, out = self.guard("--staged")
        self.assertEqual(code, 1)
        self.assertIn("acme-widgets.png (the path)  acme widgets", out)
        sha = self.commit("add an image", {})
        self.assertIn(f"commit {sha[:9]} acme-widgets.png (the path)", self.guard("--range", "HEAD~1..HEAD")[1])
        self.assertIn("acme-widgets.png (the path)", self.guard("--tree")[1])

    def test_an_allowed_phrase_does_not_hide_a_marker_that_only_overlaps_it(self):
        self.markers.write_text("zorgcorp\nlabs report\n")
        self.commit("opt in", {".public-content-guard": "allow: zorgcorp labs\n"})
        (self.repo / "a.md").write_text("the zorgcorp-labs handle\nthe zorgcorp labs report\n")
        self.git("add", "-A")
        code, out = self.guard("--staged")
        self.assertEqual(code, 1)
        self.assertNotIn("a.md:1", out)
        self.assertIn("a.md:2  labs report", out)

    def test_an_unreadable_marker_list_is_a_scan_that_could_not_run(self):
        self.markers.chmod(0)
        try:
            for mode in (("--staged",), ("--tree",), ("--range", "HEAD~0..HEAD")):
                self.assertEqual(self.guard(*mode)[0], 2, mode)
        finally:
            self.markers.chmod(0o600)

    def test_a_bad_range_cannot_pass(self):
        self.assertEqual(self.guard("--range", "no-such-ref..HEAD")[0], 2)


if __name__ == "__main__":
    unittest.main()
