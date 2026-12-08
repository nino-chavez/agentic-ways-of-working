"""install.sh and uninstall.sh, run for real against a throwaway home folder."""
import contextlib
import errno
import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve() / "a home"  # the space is deliberate
        self.claude = self.home / ".claude"
        self.bin = self.home / "bin"
        self.claude.mkdir(parents=True)
        self.settings = self.claude / "settings.json"

    def run_script(self, script, *args, code=0, root=ROOT):
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.claude), "AWW_BIN_DIR": str(self.bin)}
        r = subprocess.run(["bash", str(root / script), *args], env=env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def install(self, *args, **kw):
        return self.run_script("install.sh", *args, **kw)

    def uninstall(self, *args, **kw):
        return self.run_script("uninstall.sh", *args, **kw)

    def snapshot(self):
        return {str(p.relative_to(self.home)): os.readlink(p) if p.is_symlink() else p.read_bytes()
                for p in self.home.rglob("*") if p.is_symlink() or p.is_file()}

    def outside_state(self):
        return {k: v for k, v in self.snapshot().items() if ".agentic-ways-of-working" not in k}

    def commands(self):
        data = json.loads(self.settings.read_text()) if self.settings.exists() else {}
        return [h["command"] for blocks in data.get("hooks", {}).values() for b in blocks for h in b["hooks"]]

    def plant_theirs(self):
        for rel, text in {"skills/ship/SKILL.md": "company deploy steps", "skills/ship/extra/notes": "n",
                          "commands/campsite.md": "mine", "hooks/read-guard.py": "mine", "statusline.py": "mine"}.items():
            path = self.claude / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        (self.home / "elsewhere").write_text("target")
        (self.claude / "skills/diagnose").symlink_to(self.home / "elsewhere")

    def test_existing_files_survive_install_and_uninstall(self):
        self.plant_theirs()
        self.settings.write_text(json.dumps({"model": "x", "hooks": {"Stop": [
            {"matcher": "", "hooks": [{"type": "command", "command": "mine.sh"}]}]}}, indent=2) + "\n")
        before = self.snapshot()
        self.install("--hooks", "all")
        self.assertNotEqual((self.claude / "commands/campsite.md").read_text(), "mine")
        self.assertIn("mine.sh", self.commands())
        self.uninstall()
        self.assertEqual(self.outside_state(), before)

    def test_plain_install_turns_nothing_on(self):
        self.install()
        self.assertFalse(self.settings.exists())
        self.assertFalse((self.claude / "hooks").exists())
        self.assertFalse((self.claude / "statusline.py").exists())
        self.assertTrue((self.claude / "skills/ship/SKILL.md").is_file())
        self.assertFalse((self.claude / "skills/ship").is_symlink())

    def test_all_hooks_with_reapers_reporting_until_told_to_reap(self):
        self.install("--hooks", "all")
        on = self.commands()
        self.assertEqual(len(on), 11)
        self.assertEqual(len([c for c in on if c.endswith(" reap --report-only")]), 2)
        self.assertFalse([c for c in on if c.endswith(" reap")])
        for c in on:  # the path with a space has to reach the shell in one piece
            script = subprocess.run(["bash", "-c", f"set -- {c}; printf %s \"$2\""], capture_output=True, text=True).stdout
            self.assertTrue(Path(script).is_file(), c)
        self.install("--hooks", "all", "--reap")
        self.assertEqual(len(self.commands()), 11)
        self.assertEqual(len([c for c in self.commands() if c.endswith(" reap")]), 2)
        self.install()
        self.assertEqual(len([c for c in self.commands() if c.endswith(" reap")]), 2, "a plain re-run keeps choices")
        self.install("--hooks", "session-reaper")
        self.assertEqual([c.split("session-reaper.py' ")[1] for c in self.commands()], ["reap --report-only"])
        self.assertFalse((self.claude / "hooks/worktree-guard.py").exists())
        self.install("--hooks", "none")
        self.assertEqual(self.commands(), [])

    def test_running_twice_changes_nothing(self):
        self.plant_theirs()
        self.install("--hooks", "read-guard")
        before = self.snapshot()
        (self.claude / "skills/ship/__pycache__").mkdir()
        self.install()
        self.assertEqual(self.snapshot(), before)

    def test_an_edited_copy_is_saved_on_update_and_kept_on_uninstall(self):
        self.plant_theirs()
        self.install()
        skill = self.claude / "skills/ship/SKILL.md"
        skill.write_text("edited")
        self.install()
        saved = [p.read_text() for p in (self.claude / ".agentic-ways-of-working/backups").rglob("SKILL.md")]
        self.assertCountEqual(saved, ["company deploy steps", "edited"])
        (self.claude / "commands/campsite.md").write_text("edited too")
        self.assertIn("stays", self.uninstall())
        self.assertEqual(skill.read_text(), "company deploy steps")
        self.assertEqual((self.claude / "commands/campsite.md").read_text(), "edited too")

    def test_someone_elses_command_is_never_replaced(self):
        self.bin.mkdir()
        (self.bin / "seen").write_text("theirs")
        self.assertIn("SKIP", self.install())
        self.uninstall()
        self.assertEqual((self.bin / "seen").read_text(), "theirs")
        self.assertEqual([p.name for p in self.bin.iterdir()], ["seen"])

    def test_an_old_linked_install_is_taken_over_and_can_be_undone(self):
        hooks = self.claude / "hooks"
        hooks.mkdir()
        (self.claude / "skills").mkdir()
        (self.claude / "skills/ship").symlink_to(f"{ROOT}/skills/ship/")
        (hooks / "session-reaper.py").symlink_to(ROOT / "hooks/session-reaper.py")
        old = f"python3 {shlex.quote(str(hooks / 'session-reaper.py'))} reap"
        self.settings.write_text(json.dumps({"hooks": {"SessionEnd": [{"matcher": "", "hooks": [
            {"type": "command", "command": old, "timeout": 30}]}]}}))
        self.install()
        self.assertEqual(self.commands(), [old], "a hook that was on stays on, in the same mode")
        self.assertFalse((hooks / "session-reaper.py").is_symlink())
        self.uninstall()
        self.assertEqual(self.commands(), [])
        self.assertEqual(self.outside_state(), {".claude/settings.json": b"{}\n"})

    def old_install(self, *names):
        """Hooks an install from before the manifest left registered."""
        hooks = self.claude / "hooks"
        hooks.mkdir(exist_ok=True)
        entries = []
        for name in names:
            (hooks / f"{name}.py").symlink_to(ROOT / f"hooks/{name}.py")
            args = " reap" if "reaper" in name else ""
            entries.append({"type": "command", "command": f"python3 {shlex.quote(str(hooks / name))}.py{args}".replace("'.py", ".py'")})
        self.settings.write_text(json.dumps({"hooks": {"SessionEnd": [{"matcher": "", "hooks": entries}]}}))

    def test_naming_hooks_turns_off_the_ones_an_old_install_left_on(self):
        self.old_install("session-reaper", "campsite")
        self.install("--hooks", "none")
        self.assertEqual(self.commands(), [])

    def test_an_interrupted_takeover_still_knows_the_old_hooks(self):
        self.old_install("session-reaper", "campsite")
        repo = Path(self.tmp.name) / "repo"
        shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", ".worktrees", "__pycache__", "assets"))
        broken = repo / "hooks/session-reaper.py"
        broken.chmod(0)
        self.install(code=1, root=repo)
        broken.chmod(0o755)
        self.install(root=repo)
        self.assertEqual(len(self.commands()), 2)
        for command in self.commands():
            self.assertTrue(Path(shlex.split(command)[1]).exists(), command)

    def load_installer(self):
        spec = importlib.util.spec_from_file_location("installer", ROOT / "tools/installer.py")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.claude), "AWW_BIN_DIR": str(self.bin)}):
            installer = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(installer)
        return installer

    def test_a_backup_that_never_happened_is_made_by_the_next_run(self):
        self.plant_theirs()
        before = self.snapshot()
        installer = self.load_installer()
        with mock.patch.object(installer.Run, "set_aside", side_effect=OSError("killed")), self.assertRaises(OSError):
            with contextlib.redirect_stdout(io.StringIO()):
                installer.Run({}).place(ROOT / "skills/ship", self.claude / "skills/ship")
        self.install()
        self.uninstall()
        self.assertEqual(self.outside_state(), before)

    def test_backups_cross_disks_whole(self):
        self.plant_theirs()
        installer = self.load_installer()
        real, calls = os.rename, []

        def other_disk(src, dst):
            calls.append(src)
            if len(calls) == 1:
                raise OSError(errno.EXDEV, "cross-device")
            real(src, dst)

        ship, target = self.claude / "skills/ship", self.home / "elsewhere-disk/ship"
        with mock.patch.object(installer.os, "rename", other_disk):
            installer.Run({}).set_aside(ship, target)
        self.assertFalse(ship.exists())
        self.assertEqual((target / "SKILL.md").read_text(), "company deploy steps")
        self.assertEqual([p.name for p in target.parent.iterdir()], ["ship"])

    def test_a_copy_that_dies_partway_leaves_the_original_in_place(self):
        self.plant_theirs()
        installer = self.load_installer()
        before = self.snapshot()

        def dies(src, dest, **_):
            dest.mkdir()
            (dest / "SKILL.md").write_text("half")
            raise OSError("disk full")

        with mock.patch.object(installer.shutil, "copytree", dies), self.assertRaises(OSError):
            with contextlib.redirect_stdout(io.StringIO()):
                installer.Run({}).place(ROOT / "skills/ship", self.claude / "skills/ship")
        self.assertEqual(self.snapshot(), before)

    def test_bad_input_changes_nothing(self):
        for text in ("not json", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}'):
            self.settings.write_text(text)
            self.install("--hooks", "all", code=1)
            self.assertEqual(self.snapshot(), {".claude/settings.json": text.encode()})
        self.settings.unlink()
        for args in (["--hooks", "read-guard,nope"], ["--hooks", ""]):
            self.install(*args, code=1)
        self.install("--bogus", code=2)
        self.assertEqual(self.snapshot(), {})

    def test_dry_run_changes_nothing(self):
        self.plant_theirs()
        before = self.snapshot()
        self.assertIn("would be copied", self.install("--hooks", "all", "--dry-run"))
        self.assertEqual(self.snapshot(), before)
        self.install("--hooks", "all")
        installed = self.snapshot()
        self.uninstall("--dry-run")
        self.assertEqual(self.snapshot(), installed)

    def test_a_symlinked_settings_file_stays_a_link_and_keeps_its_mode(self):
        real = self.home / "dotfiles-settings.json"
        real.write_text("{}")
        real.chmod(0o600)
        self.settings.symlink_to(real)
        self.install("--hooks", "campsite")
        self.assertTrue(self.settings.is_symlink())
        self.assertIn("campsite", real.read_text())
        self.assertEqual(real.stat().st_mode & 0o777, 0o600)

    def test_a_run_that_dies_halfway_can_be_undone(self):
        self.plant_theirs()
        before = self.snapshot()
        repo = Path(self.tmp.name) / "repo"
        shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", ".worktrees", "__pycache__", "assets"))
        (repo / "skills/zz-last").mkdir()
        (repo / "skills/zz-last/SKILL.md").write_text("x")
        (repo / "skills/zz-last/SKILL.md").chmod(0)
        self.install(code=1, root=repo)
        self.assertNotEqual(self.outside_state(), before)
        self.uninstall(root=repo)
        self.assertEqual(self.outside_state(), before)

    def test_champions_kit_is_opt_in_kept_and_removable(self):
        self.install()
        self.assertFalse((self.claude / "skills/pii-guard").exists())
        self.assertFalse((self.claude / "agents").exists())
        self.install("--champions")
        self.assertTrue((self.claude / "skills/pii-guard/SKILL.md").is_file())
        self.assertTrue((self.claude / "agents/technical-writer.md").is_file())
        self.assertTrue((self.claude / "skills/ship/SKILL.md").is_file(), "the repo's own skills stay")
        self.install()
        self.assertTrue((self.claude / "skills/pii-guard/SKILL.md").is_file(), "a plain re-run keeps the choice")
        self.install("--no-champions")
        self.assertFalse((self.claude / "skills/pii-guard").exists())
        self.assertFalse((self.claude / "agents/technical-writer.md").exists())
        self.install("--champions")
        self.uninstall()
        self.assertFalse((self.claude / "skills/pii-guard").exists())

    def test_champions_names_never_collide_with_the_repos_own(self):
        own = {d.name for d in (ROOT / "skills").iterdir() if d.is_dir()}
        theirs = {d.name for d in (ROOT / "champions/skills").iterdir() if d.is_dir()}
        self.assertEqual(own & theirs, set())
        for d in (ROOT / "champions/skills").iterdir():
            if d.is_dir():
                self.assertTrue((d / "SKILL.md").is_file(), d.name)

    def test_link_mode_says_what_git_pull_does(self):
        self.assertIn("git pull", self.install("--link"))
        self.assertTrue((self.claude / "skills/ship").is_symlink())
        self.install()
        self.assertFalse((self.claude / "skills/ship").is_symlink())


if __name__ == "__main__":
    unittest.main()
