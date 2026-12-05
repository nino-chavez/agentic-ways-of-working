#!/usr/bin/env python3
"""Fixture coverage for worktree-reaper.py: closeout, reap accounting, nested
artifact paths, reap-now, and the stdin bound."""

from __future__ import annotations

import faulthandler
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path


SCRIPT = Path(__file__).with_name("worktree-reaper.py")

# Every child spawned here gets its own timeout, so a hang fails as a test
# failure rather than a stalled run. This is the backstop for the ones nobody
# has written yet: a hang anywhere in this module dumps every thread's stack and
# exits, instead of parking a `unittest discover` run indefinitely with no
# output. Scoped to this module via setUpModule/tearDownModule so it cannot cut
# short a sibling module's tests in the same discover run. Generous — this
# module runs in seconds; the number only has to beat a human's patience.
MODULE_TIMEOUT_SECONDS = 180
# Long enough that a healthy child is never cut off, short enough that a
# regression is a fast red instead of a coffee break.
CHILD_TIMEOUT_SECONDS = 60


def setUpModule() -> None:
    faulthandler.dump_traceback_later(MODULE_TIMEOUT_SECONDS, exit=True)


def tearDownModule() -> None:
    faulthandler.cancel_dump_traceback_later()


class _RepoFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "repo"
        self.log = Path(self.temporary.name) / "closeout.log"
        self.git("init", "--initial-branch=main", str(self.root))
        self.git("config", "user.name", "Worktree Test", cwd=self.root)
        self.git("config", "user.email", "worktree@example.invalid", cwd=self.root)
        (self.root / "tracked.txt").write_text("base\n", encoding="utf-8")
        self.git("add", "tracked.txt", cwd=self.root)
        self.git("commit", "-m", "base", cwd=self.root)

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
            input="",
            timeout=CHILD_TIMEOUT_SECONDS,
        ).stdout.strip()

    def add_worktree(self, name: str) -> Path:
        worktree = self.root / ".worktrees" / name
        worktree.parent.mkdir()
        self.git("worktree", "add", "-b", name, str(worktree), "main", cwd=self.root)
        return worktree

    def closeout(self, worktree: Path) -> None:
        environment = os.environ.copy()
        environment["WORKTREE_CLOSEOUT_LOG"] = str(self.log)
        subprocess.run(
            [sys.executable, str(SCRIPT), "closeout"],
            cwd=self.root,
            input=json.dumps({"cwd": str(worktree)}),
            check=True,
            capture_output=True,
            text=True,
            env=environment,
            timeout=CHILD_TIMEOUT_SECONDS,
        )

    def ignore(self, pattern: str) -> None:
        """Commit a .gitignore line on main; call BEFORE add_worktree so the
        branch inherits it."""
        gitignore = self.root / ".gitignore"
        existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
        gitignore.write_text(existing + pattern + "\n", encoding="utf-8")
        self.git("add", ".gitignore", cwd=self.root)
        self.git("commit", "-m", f"ignore {pattern}", cwd=self.root)

    def reap(self, mode: str = "reap", idle_hours: str = "0", extra_env: dict | None = None) -> str:
        """Run `reap` (or `reap-now`) against the fixture repo; return the log."""
        environment = os.environ.copy()
        environment["WORKTREE_REAPER_LOG"] = str(self.log)
        environment["WORKTREE_REAPER_ARTIFACT_IDLE_HOURS"] = idle_hours
        environment.update(extra_env or {})
        subprocess.run(
            [sys.executable, str(SCRIPT), mode, *([str(self.root)] if mode == "reap-now" else [])],
            cwd=self.root,
            check=True,
            capture_output=True,
            text=True,
            env=environment,
            # Not decoration. Without stdin= this child inherits the RUNNER's
            # stdin, and the reaper reads its payload to EOF — so the test hung
            # or passed purely on whether that stdin happened to be closed. The
            # closeout helper above never hung only because `input=` closes the
            # pipe for it. See StdinPayloadTests.
            stdin=subprocess.DEVNULL,
            timeout=CHILD_TIMEOUT_SECONDS,
        )
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""


class WorktreeCloseoutTests(_RepoFixture):
    def test_short_host_budget_preserves_merged_worktree_for_later_cleanup(self) -> None:
        worktree = self.add_worktree("short-budget")
        environment = os.environ.copy()
        environment["WORKTREE_CLOSEOUT_LOG"] = str(self.log)
        environment["WORKTREE_REAPER_DEADLINE_SECONDS"] = "2"
        started = time.monotonic()
        subprocess.run(
            [sys.executable, str(SCRIPT), "closeout"],
            cwd=self.root,
            input=json.dumps({"cwd": str(worktree)}),
            check=True,
            capture_output=True,
            text=True,
            env=environment,
            timeout=3,
        )
        self.assertLess(time.monotonic() - started, 3)
        self.assertTrue(worktree.exists())
        self.assertIn("reason=insufficient_removal_budget", self.log.read_text())

    def test_main_checkout_is_never_removed(self) -> None:
        self.closeout(self.root)

        self.assertTrue(self.root.exists())
        self.assertIn("state=main action=keep", self.log.read_text(encoding="utf-8"))

    def test_merged_clean_linked_worktree_is_removed_without_deleting_branch(self) -> None:
        worktree = self.add_worktree("task")
        (worktree / "task.txt").write_text("done\n", encoding="utf-8")
        self.git("add", "task.txt", cwd=worktree)
        self.git("commit", "-m", "task", cwd=worktree)
        self.git("merge", "--no-ff", "task", "-m", "merge task", cwd=self.root)
        task_head = self.git("rev-parse", "task", cwd=self.root)

        self.closeout(worktree)

        self.assertFalse(worktree.exists())
        self.assertEqual(self.git("rev-parse", "--verify", "task", cwd=self.root), task_head)
        self.assertIn("state=merged-clean action=removed", self.log.read_text(encoding="utf-8"))

    def test_dirty_linked_worktree_is_preserved_for_handoff(self) -> None:
        worktree = self.add_worktree("dirty-task")
        (worktree / "tracked.txt").write_text("dirty\n", encoding="utf-8")

        self.closeout(worktree)

        self.assertTrue(worktree.exists())
        self.assertIn("branch=dirty-task state=dirty action=handoff", self.log.read_text(encoding="utf-8"))

    def test_clean_unmerged_linked_worktree_is_preserved_for_pr_or_hold(self) -> None:
        worktree = self.add_worktree("unmerged-task")
        (worktree / "task.txt").write_text("needs review\n", encoding="utf-8")
        self.git("add", "task.txt", cwd=worktree)
        self.git("commit", "-m", "unmerged task", cwd=worktree)

        self.closeout(worktree)

        self.assertTrue(worktree.exists())
        self.assertIn(
            "branch=unmerged-task default=main state=unmerged-clean action=open-pr-or-hold",
            self.log.read_text(encoding="utf-8"),
        )



class LandedBranchTests(_RepoFixture):
    """A branch counts as landed when the base branch already holds its work,
    not only when its commits are ancestors of local main. Measured 2026-10-06
    over the closeout log: 872 holds as `unmerged-clean`; of the 139 held
    branches that still existed, 58 were merged on the remote but missing from
    a stale local main and 7 had landed in origin/main or by squash or
    cherry-pick. The branch itself is never deleted either way."""

    def task_with_two_commits(self, name: str) -> Path:
        worktree = self.add_worktree(name)
        (worktree / "task.txt").write_text("one\n", encoding="utf-8")
        self.git("add", "task.txt", cwd=worktree)
        self.git("commit", "-m", "task one", cwd=worktree)
        (worktree / "task.txt").write_text("one\ntwo\n", encoding="utf-8")
        self.git("commit", "-am", "task two", cwd=worktree)
        return worktree

    def squash_into_main(self, branch: str) -> None:
        self.git("merge", "--squash", branch, cwd=self.root)
        self.git("commit", "-m", f"squash {branch}", cwd=self.root)

    def test_squash_merged_worktree_is_removed_at_closeout(self) -> None:
        worktree = self.task_with_two_commits("squashed")
        self.squash_into_main("squashed")
        head = self.git("rev-parse", "squashed", cwd=self.root)

        self.closeout(worktree)

        self.assertFalse(worktree.exists())
        self.assertEqual(self.git("rev-parse", "--verify", "squashed", cwd=self.root), head)
        self.assertIn("state=merged-clean action=removed landed=content", self.log.read_text(encoding="utf-8"))

    def test_branch_merged_only_in_origin_main_is_removed_at_closeout(self) -> None:
        worktree = self.task_with_two_commits("remote-merged")
        # The remote merged the branch; local main was never pulled.
        self.git("checkout", "-q", "-b", "remote-view", "main", cwd=self.root)
        self.git("merge", "--no-ff", "remote-merged", "-m", "merge on remote", cwd=self.root)
        self.git("update-ref", "refs/remotes/origin/main", "remote-view", cwd=self.root)
        self.git("checkout", "-q", "main", cwd=self.root)
        self.git("branch", "-D", "remote-view", cwd=self.root)

        self.closeout(worktree)

        self.assertFalse(worktree.exists())
        self.assertIn("state=merged-clean action=removed landed=origin", self.log.read_text(encoding="utf-8"))

    def test_squash_merge_later_reverted_is_kept(self) -> None:
        worktree = self.task_with_two_commits("reverted")
        self.squash_into_main("reverted")
        self.git("revert", "--no-edit", "HEAD", cwd=self.root)

        self.closeout(worktree)

        self.assertTrue(worktree.exists())
        self.assertIn("branch=reverted default=main state=unmerged-clean", self.log.read_text(encoding="utf-8"))

    def test_reap_now_removes_an_idle_squash_merged_worktree(self) -> None:
        worktree = self.task_with_two_commits("idle-squashed")
        self.squash_into_main("idle-squashed")
        backdate(worktree)
        head = self.git("rev-parse", "idle-squashed", cwd=self.root)

        line = self.reap(mode="reap-now", extra_env={"WORKTREE_REAPER_REMOVE_IDLE_DAYS": "1"})

        self.assertFalse(worktree.exists())
        self.assertEqual(self.git("rev-parse", "--verify", "idle-squashed", cwd=self.root), head)
        self.assertIn("worktrees_removed=1", line)

    def test_reap_now_keeps_an_idle_unmerged_worktree(self) -> None:
        worktree = self.task_with_two_commits("idle-unmerged")
        backdate(worktree)

        self.reap(mode="reap-now", extra_env={"WORKTREE_REAPER_REMOVE_IDLE_DAYS": "1"})

        self.assertTrue(worktree.exists())



class ReapAccountingTests(_RepoFixture):
    """The log is the only record of what this hook did, so its numbers must hold."""

    def test_freed_reports_the_deleted_tree_not_a_volume_delta(self) -> None:
        worktree = self.add_worktree("stale-build")
        (self.root / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
        self.git("add", ".gitignore", cwd=self.root)
        self.git("commit", "-m", "ignore build output", cwd=self.root)
        self.git("merge", "main", cwd=worktree)

        build = worktree / "node_modules"
        build.mkdir()
        # ~4 MB, large enough that a wrong number is unambiguous.
        (build / "blob.bin").write_bytes(b"x" * 4_000_000)
        old = 1_600_000_000  # well past any idle gate
        os.utime(build / "blob.bin", (old, old))
        os.utime(build, (old, old))

        line = self.reap()

        self.assertFalse(build.exists(), "the stale build dir should be gone")
        self.assertIn("artifacts=1", line)
        # Volume free space is contaminated by any concurrent writer; the size of
        # the tree that was deleted is not.
        freed = int(line.split("freed")[1].lstrip("=>").split("MB")[0])
        self.assertGreaterEqual(freed, 3)
        self.assertLessEqual(freed, 8)


OLD = 1_600_000_000  # 2020 — well past any idle gate


def backdate(path: Path) -> None:
    """Set every file and directory under `path` (inclusive) to OLD."""
    for entry in sorted(path.rglob("*"), key=lambda e: len(e.parts), reverse=True):
        os.utime(entry, (OLD, OLD), follow_symlinks=False)
    os.utime(path, (OLD, OLD))


class NestedArtifactTests(_RepoFixture):
    """ARTIFACT_DIRS entries are worktree-relative paths, matched at exactly that
    location. Measured 2026-09-07: ios-app redirects Xcode DerivedData into
    `.artifacts/derived-data` under each worktree — 127 GB across 67 worktrees,
    98 GB of it idle past the gate — and `report` said "artifact dirs to delete
    (0)" because the tuple only knew root-level names."""

    def derived_data_worktree(self, ignored: bool = True) -> tuple[Path, Path, Path]:
        if ignored:
            self.ignore(".artifacts/")
        worktree = self.add_worktree("xcode-task")
        derived = worktree / ".artifacts" / "derived-data" / "Build" / "Intermediates.noindex"
        derived.mkdir(parents=True)
        (derived / "Module.pcm").write_bytes(b"x" * 100_000)
        sibling = worktree / ".artifacts" / "captures"
        sibling.mkdir()
        (sibling / "screen.png").write_bytes(b"png")
        backdate(worktree / ".artifacts")
        return worktree, worktree / ".artifacts" / "derived-data", sibling

    def test_idle_ignored_nested_derived_data_is_reaped_and_sibling_survives(self) -> None:
        worktree, derived, sibling = self.derived_data_worktree()

        line = self.reap(idle_hours="48")

        self.assertFalse(derived.exists(), "idle .artifacts/derived-data should be gone")
        self.assertTrue((sibling / "screen.png").exists(), "the parent's other children are not ours")
        self.assertTrue((worktree / "tracked.txt").exists())
        self.assertIn("artifacts=1", line)

    def test_nested_tree_with_a_fresh_deep_file_is_kept(self) -> None:
        """The idle gate is deep. A build writing into Intermediates.noindex leaves
        derived-data's own mtime untouched, so a root-mtime check would delete a
        tree mid-build; the deep find must see the fresh file and skip."""
        worktree, derived, _ = self.derived_data_worktree()
        (derived / "Build" / "Intermediates.noindex" / "fresh.o").write_bytes(b"o")
        # The write refreshed the leaf dir; put the dir mtimes back so only the
        # file itself is what the scan can find.
        os.utime(derived / "Build" / "Intermediates.noindex", (OLD, OLD))

        line = self.reap(idle_hours="48")

        self.assertTrue((derived / "Build" / "Intermediates.noindex" / "fresh.o").exists())
        # A run that finds no work stamps and logs nothing.
        self.assertNotIn("artifacts=", line)

    def test_nested_tree_that_git_does_not_ignore_is_kept(self) -> None:
        worktree, derived, _ = self.derived_data_worktree(ignored=False)

        line = self.reap(idle_hours="48")

        self.assertTrue(derived.exists(), "an un-ignored dir is never build output to us")
        self.assertNotIn("artifacts=", line)

    def test_nested_tree_in_a_worktree_with_a_live_session_is_kept(self) -> None:
        worktree, derived, _ = self.derived_data_worktree()
        common = Path(self.git("rev-parse", "--git-common-dir", cwd=self.root))
        if not common.is_absolute():
            common = self.root / common
        locks = common / ".claude-sessions"
        locks.mkdir(parents=True, exist_ok=True)
        (locks / "live.json").write_text(json.dumps({"cwd": str(worktree)}), encoding="utf-8")

        line = self.reap(mode="reap-now", idle_hours="48")

        self.assertTrue(derived.exists(), "a worktree with a fresh session lock is occupied")
        self.assertNotIn("artifacts=", line)


def run_report(root: Path) -> str:
    """`report` against a fixture repo; return what it printed."""
    return subprocess.run(
        [sys.executable, str(SCRIPT), "report", str(root)],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=CHILD_TIMEOUT_SECONDS,
    ).stdout


class NestedBuildDirTests(_RepoFixture):
    """Build output below the worktree root. Measured 2026-11-30: a sweep by hand
    found 5.4 GB the reaper never looked at, all of it below the root: a Tauri
    app's `apps/shell/src-tauri/target` (3.6 GB over two worktrees), a site's
    `<site>/node_modules`, an app's `<app>/node_modules`, and a SwiftPM
    `packages/<pkg>/.build`. A nested dir is a candidate only beside the
    manifest that produces it, and then goes through the same gates."""

    def nested_worktree(self, builds: dict[str, str | None], ignore: str) -> tuple[Path, list[Path]]:
        """`builds` maps a worktree-relative build dir to the manifest that sits
        beside it (None for no manifest)."""
        self.ignore(ignore)
        worktree = self.add_worktree("nested")
        # Unmerged work, so the removal path never takes the whole worktree and
        # every assertion below is about the build-dir gate alone.
        (worktree / "task.txt").write_text("wip\n", encoding="utf-8")
        self.git("add", "task.txt", cwd=worktree)
        self.git("commit", "-m", "wip", cwd=worktree)
        made = []
        for rel, manifest in builds.items():
            build = worktree / rel
            build.mkdir(parents=True)
            (build / "blob.bin").write_bytes(b"x" * 10_000)
            if manifest:
                (build.parent / manifest).write_text("", encoding="utf-8")
            made.append(build)
        backdate(worktree)
        return worktree, made

    def test_idle_tauri_target_beside_its_cargo_toml_is_reaped(self) -> None:
        worktree, (target,) = self.nested_worktree(
            {"apps/shell/src-tauri/target": "Cargo.toml"}, "target/"
        )

        line = self.reap(idle_hours="48")

        self.assertFalse(target.exists(), "idle nested target/ beside Cargo.toml should be gone")
        self.assertTrue((target.parent / "Cargo.toml").exists(), "the manifest is source, never ours")
        self.assertIn("artifacts=1", line)

    def test_nested_node_modules_and_swiftpm_build_are_reaped(self) -> None:
        worktree, builds = self.nested_worktree(
            {
                "site/node_modules": "package.json",
                "packages/ink-core/.build": "Package.swift",
            },
            "node_modules/\n.build/",
        )

        line = self.reap(idle_hours="48")

        for build in builds:
            self.assertFalse(build.exists(), f"{build} should be gone")
        self.assertIn("artifacts=2", line)

    def test_nested_dir_without_its_manifest_is_kept(self) -> None:
        _, (build,) = self.nested_worktree({"tools/node_modules": None}, "node_modules/")

        line = self.reap(idle_hours="48")

        self.assertTrue(build.exists(), "no package.json beside it, so not provably build output")
        self.assertNotIn("artifacts=", line)

    def test_nested_dir_inside_another_repository_is_kept(self) -> None:
        """A dir holding `.git` is another repository (submodule, nested worktree,
        vendored clone) with its own owner and its own gates."""
        worktree, (build,) = self.nested_worktree(
            {"vendor/lib/node_modules": "package.json"}, "node_modules/"
        )
        (worktree / "vendor" / "lib" / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        backdate(worktree / "vendor")

        line = self.reap(idle_hours="48")

        self.assertTrue(build.exists(), "the walk must not enter another repository")
        self.assertNotIn("artifacts=", line)

    def test_nested_dir_past_the_depth_limit_is_kept(self) -> None:
        _, (build,) = self.nested_worktree({"a/b/c/d/node_modules": "package.json"}, "node_modules/")

        line = self.reap(idle_hours="48")

        self.assertTrue(build.exists(), "depth 5 is past the bounded search")
        self.assertNotIn("artifacts=", line)

    def test_nested_dir_git_does_not_ignore_is_kept(self) -> None:
        _, (build,) = self.nested_worktree({"apps/web/node_modules": "package.json"}, "dist/")

        line = self.reap(idle_hours="48")

        self.assertTrue(build.exists(), "an un-ignored dir is never build output to us")
        self.assertNotIn("artifacts=", line)

    def test_report_lists_the_nested_path(self) -> None:
        self.nested_worktree({"apps/shell/src-tauri/target": "Cargo.toml"}, "target/")

        out = run_report(self.root)

        self.assertIn("artifact dirs to delete (1):", out)
        self.assertIn("nested/apps/shell/src-tauri/target", out)


class SubmoduleWorktreeTests(_RepoFixture):
    """git refuses `worktree remove` on a worktree with a populated submodule:
    "working trees containing submodules cannot be moved or removed". Measured
    2026-11-30 in a dotfiles repo: `report` listed a landed, clean, idle worktree as
    removable, and `reap-now` removed nothing and logged nothing. Such a worktree
    is held and named, never listed as removable."""

    def setUp(self) -> None:
        super().setUp()
        sub = Path(self.temporary.name) / "sub"
        self.git("init", "--initial-branch=main", str(sub))
        self.git(
            "-c", "user.name=Worktree Test", "-c", "user.email=worktree@example.invalid",
            "commit", "--allow-empty", "-m", "sub base", cwd=sub,
        )
        self.git("-c", "protocol.file.allow=always", "submodule", "add", str(sub), "vendor/sub", cwd=self.root)
        self.git("commit", "-m", "add submodule", cwd=self.root)

    def landed_worktree(self, populate: bool) -> Path:
        worktree = self.add_worktree("with-sub")
        if populate:
            self.git("-c", "protocol.file.allow=always", "submodule", "update", "--init", cwd=worktree)
        backdate(worktree)
        return worktree

    def test_report_holds_a_worktree_with_a_populated_submodule(self) -> None:
        self.landed_worktree(populate=True)

        out = run_report(self.root)

        self.assertIn("worktrees to remove (landed+clean+idle) (0):", out)
        self.assertIn("worktrees held", out)
        held = out.split("worktrees held", 1)[1]
        self.assertIn("with-sub", held)
        # The route it prints names both checks, and names them before --force.
        status = held.index("git status --porcelain --ignore-submodules=none")
        local = held.index("git submodule foreach --quiet --recursive "
                           "'git rev-list -n 1 --all --reflog --not --remotes'")
        self.assertLess(max(status, local), held.index("git worktree remove --force <path>"))

    def test_reap_now_keeps_it_and_logs_the_hold(self) -> None:
        worktree = self.landed_worktree(populate=True)

        line = self.reap(mode="reap-now", extra_env={"WORKTREE_REAPER_REMOVE_IDLE_DAYS": "1"})

        self.assertTrue(worktree.exists())
        self.assertIn("held=1", line)
        self.assertIn("with-sub", line)

    def test_unpopulated_submodule_does_not_hold_removal(self) -> None:
        """Control: git removes a worktree whose submodule was never checked out,
        so the hold must not fire on the gitlink alone."""
        worktree = self.landed_worktree(populate=False)

        line = self.reap(mode="reap-now", extra_env={"WORKTREE_REAPER_REMOVE_IDLE_DAYS": "1"})

        self.assertFalse(worktree.exists())
        self.assertIn("worktrees_removed=1", line)


class ReapNowTests(_RepoFixture):
    """`reap-now` is the hand-run reap: no throttle, no deadline, same gates."""

    def stale_build(self) -> Path:
        self.ignore("node_modules/")
        worktree = self.add_worktree("stale")
        build = worktree / "node_modules"
        build.mkdir()
        (build / "blob.bin").write_bytes(b"x" * 10_000)
        backdate(build)
        return build

    def stamp_recent_reap(self) -> None:
        common = Path(self.git("rev-parse", "--git-common-dir", cwd=self.root))
        if not common.is_absolute():
            common = self.root / common
        (common / ".claude-sessions").mkdir(parents=True, exist_ok=True)
        (common / ".claude-sessions" / ".last-reap").write_text("now", encoding="utf-8")

    def test_hook_reap_honours_the_throttle_and_reap_now_does_not(self) -> None:
        build = self.stale_build()
        self.stamp_recent_reap()

        throttled_log = self.reap(mode="reap")
        self.assertTrue(build.exists(), "a throttled hook run must not delete")
        self.assertEqual(throttled_log, "", "a throttled hook run is silent")

        line = self.reap(mode="reap-now")
        self.assertFalse(build.exists())
        self.assertIn("reap-now artifacts=1", line)
        self.assertNotIn("TRUNCATED", line)

    def test_reap_now_still_never_touches_the_main_checkout(self) -> None:
        self.ignore("node_modules/")
        build = self.root / "node_modules"
        build.mkdir()
        (build / "blob.bin").write_bytes(b"x")
        backdate(build)

        line = self.reap(mode="reap-now")

        self.assertTrue(build.exists())
        self.assertNotIn("artifacts=", line)


class ReportOnlyTests(_RepoFixture):
    def setUp(self) -> None:
        super().setUp()
        import importlib.util

        spec = importlib.util.spec_from_file_location("worktree_reaper_report", SCRIPT)
        self.reaper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.reaper)
        self.reaper.LOG_PATH = self.log

    def test_report_only_logs_the_plan_without_rmtree_or_stamp(self) -> None:
        self.ignore("node_modules/")
        worktree = self.add_worktree("report-only")
        target = worktree / "node_modules"
        target.mkdir()
        (target / "blob.bin").write_bytes(b"x")
        backdate(target)
        self.reaper.ARTIFACT_IDLE_HOURS = 0

        with mock.patch.object(self.reaper.shutil, "rmtree") as rmtree, \
             mock.patch.object(self.reaper, "git_ok") as git_ok:
            with self.assertRaises(SystemExit) as exited:
                self.reaper.cmd_reap({"cwd": str(self.root)}, report_only=True)
        self.assertEqual(exited.exception.code, 0)

        self.assertTrue(target.exists())
        rmtree.assert_not_called()
        self.assertFalse(
            any(call.args[0][:2] == ["worktree", "remove"] for call in git_ok.call_args_list)
        )
        self.assertIn("would remove artifact=", self.log.read_text(encoding="utf-8"))
        common = Path(self.git("rev-parse", "--absolute-git-dir", cwd=self.root))
        self.assertFalse((common / ".claude-sessions" / ".last-reap").exists())

    def test_env_report_mode_is_report_only(self) -> None:
        self.ignore("node_modules/")
        worktree = self.add_worktree("mistyped-flag")
        target = worktree / "node_modules"
        target.mkdir()
        (target / "blob.bin").write_bytes(b"x")
        backdate(target)
        log = self.reap(
            mode="reap",
            idle_hours="0",
            extra_env={"WORKTREE_REAPER_MODE": "report"},
        )
        self.assertTrue(target.exists())
        self.assertIn("would remove artifact=", log)

    def test_closeout_in_report_mode_keeps_a_finished_worktree(self) -> None:
        worktree = self.add_worktree("finished")
        with mock.patch.dict(os.environ, {"WORKTREE_REAPER_MODE": "report"}):
            self.closeout(worktree)
        self.assertTrue(worktree.exists())
        self.assertIn("action=would-remove", self.log.read_text(encoding="utf-8"))
        subprocess.run([sys.executable, str(SCRIPT), "closeout", "report"], cwd=worktree, check=True, text=True,
                       capture_output=True, input=json.dumps({"cwd": str(worktree)}), timeout=CHILD_TIMEOUT_SECONDS,
                       env={**os.environ, "WORKTREE_REAPER_LOG": str(self.log)})
        self.assertTrue(worktree.exists(), "an extra word is not permission")
        self.closeout(worktree)
        self.assertFalse(worktree.exists(), "the same worktree goes when it may act")

    def test_mistyped_reap_flag_is_report_only(self) -> None:
        self.ignore("node_modules/")
        worktree = self.add_worktree("mistyped-flag")
        target = worktree / "node_modules"
        target.mkdir()
        (target / "blob.bin").write_bytes(b"x")
        backdate(target)
        environment = os.environ.copy()
        environment["WORKTREE_REAPER_LOG"] = str(self.log)
        environment["WORKTREE_REAPER_ARTIFACT_IDLE_HOURS"] = "0"
        for word in ("--repot-only", "report"):
            subprocess.run(
                [sys.executable, str(SCRIPT), "reap", word],
                cwd=self.root,
                check=True,
                capture_output=True,
                text=True,
                env=environment,
                stdin=subprocess.DEVNULL,
                timeout=CHILD_TIMEOUT_SECONDS,
            )
            self.assertTrue(target.exists(), word)
        self.assertIn("would remove artifact=", self.log.read_text(encoding="utf-8"))


class RecentlyTouchedPruneTests(unittest.TestCase):
    """The removal-path scan prunes ARTIFACT_DIRS with -path, so a nested entry
    is actually excluded. The old -name form could never match a slash."""

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("worktree_reaper", SCRIPT)
        cls.reaper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.reaper)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "wt"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "main.swift").write_text("", encoding="utf-8")
        (self.root / ".artifacts" / "derived-data" / "Build").mkdir(parents=True)
        (self.root / "target" / "debug").mkdir(parents=True)
        backdate(self.root)
        self.reaper.LOG_PATH = Path(self.temporary.name) / "reap.log"

    def test_fresh_file_inside_a_pruned_nested_path_reads_idle(self) -> None:
        (self.root / ".artifacts" / "derived-data" / "Build" / "x.o").write_bytes(b"o")
        os.utime(self.root / ".artifacts" / "derived-data" / "Build", (OLD, OLD))
        os.utime(self.root / ".artifacts" / "derived-data", (OLD, OLD))

        self.assertTrue(self.reaper.recently_touched(str(self.root), 48))
        self.assertFalse(
            self.reaper.recently_touched(str(self.root), 48, prune=(".artifacts/derived-data",))
        )

    def test_top_level_prune_still_works_with_path_matching(self) -> None:
        (self.root / "target" / "debug" / "build.o").write_bytes(b"o")
        os.utime(self.root / "target" / "debug", (OLD, OLD))
        os.utime(self.root / "target", (OLD, OLD))

        self.assertTrue(self.reaper.recently_touched(str(self.root), 48))
        self.assertFalse(self.reaper.recently_touched(str(self.root), 48, prune=("target",)))

    def test_pruning_a_nested_path_does_not_hide_a_fresh_sibling(self) -> None:
        (self.root / ".artifacts" / "captures.png").write_bytes(b"png")

        self.assertTrue(
            self.reaper.recently_touched(str(self.root), 48, prune=(".artifacts/derived-data",))
        )


class DeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("reaper_deadline", SCRIPT)
        cls.reaper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.reaper)

    def test_subsecond_budget_is_not_rounded_up(self) -> None:
        with mock.patch.object(self.reaper, "budget_left", return_value=0.25):
            self.assertLessEqual(self.reaper.clipped(10), 0.25)

    def test_expired_budget_starts_no_git_process(self) -> None:
        with mock.patch.object(self.reaper, "budget_left", return_value=0), \
             mock.patch.object(self.reaper.subprocess, "run") as run:
            self.assertIsNone(self.reaper.git(["status"], "/unused"))
            self.assertFalse(self.reaper.git_ok(["status"], "/unused"))
            run.assert_not_called()


class StdinPayloadTests(unittest.TestCase):
    """A child must never outlive the stdin it was handed.

    `json.load(sys.stdin)` reads to EOF, so a reaper that inherits a stdin which
    never closes parks forever at 0% CPU with nothing in any log. Measured
    2026-08-27: that hung a `python3 -m unittest discover` over this directory
    for 7+ minutes, and the intermittency was nothing but the runner's stdin —
    /dev/null exits in 0.13s, a held-open pipe never exits at all.

    The opposite direction — that bounding the read did not cost the payload the
    hook depends on — is already covered by WorktreeCloseoutTests: each of those
    runs the child with cwd=repo root and a payload naming a LINKED worktree, so
    a payload that failed to arrive would log `state=main action=keep` and fail
    the assertion.
    """

    def elapsed_with_stdin_held_open(self, mode: str) -> float:
        read_fd, write_fd = os.pipe()
        # The write end stays open for the whole test, so the child's stdin is
        # readable-but-never-EOF: the exact shape that used to block forever.
        self.addCleanup(os.close, write_fd)
        with tempfile.TemporaryDirectory() as workdir:
            environment = os.environ.copy()
            environment["WORKTREE_REAPER_STDIN_TIMEOUT"] = "1"
            environment["WORKTREE_REAPER_LOG"] = str(Path(workdir) / "reap.log")
            environment["WORKTREE_CLOSEOUT_LOG"] = str(Path(workdir) / "closeout.log")
            started = time.time()
            process = subprocess.Popen(
                [sys.executable, str(SCRIPT), mode],
                cwd=workdir,
                stdin=read_fd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=environment,
            )
            os.close(read_fd)
            try:
                process.communicate(timeout=CHILD_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                self.fail(f"`{mode}` blocked on an stdin that never reaches EOF")
            return time.time() - started

    def test_reap_gives_up_on_an_stdin_that_never_closes(self) -> None:
        self.assertLess(self.elapsed_with_stdin_held_open("reap"), 30)

    def test_closeout_gives_up_on_an_stdin_that_never_closes(self) -> None:
        self.assertLess(self.elapsed_with_stdin_held_open("closeout"), 30)

class DerivedDataByContents(unittest.TestCase):
    """The name of an Xcode build cache is whatever the session chose; the
    contents are not. Regression for ios-app 2026-09-18, where the literal
    `.artifacts/derived-data` entry matched none of the 16 real caches on disk
    and the reaper reported "artifact dirs to delete (0)" against 17.23 GB."""

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("worktree_reaper", SCRIPT)
        cls.reaper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.reaper)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "wt"
        self.artifacts = self.root / ".artifacts"
        self.artifacts.mkdir(parents=True)

    def _make(self, name: str, children: tuple[str, ...]) -> None:
        for child in children:
            (self.artifacts / name / child).mkdir(parents=True, exist_ok=True)

    def test_catches_caches_under_any_name(self) -> None:
        # Every name here was on disk in ios-app, and the literal entry missed
        # all of them.
        for name in (
            "DerivedData",
            "deriveddata-central-mount",
            "DerivedData-preferences-final-r2",
            "nitpick-remediation-derived",
            "remediation-physical-build",
            "nitpick-device",
            "app-store-build35-derived",
        ):
            with self.subTest(name=name):
                for stale in self.artifacts.iterdir():
                    shutil.rmtree(stale)
                self._make(name, ("Build", "ModuleCache.noindex"))
                self.assertEqual(
                    self.reaper.derived_data_children(str(self.root)),
                    (f".artifacts/{name}",),
                )

    def test_spares_evidence_including_build_named_captures(self) -> None:
        # All observed in ios-app, all kept. The captures dirs carry "build" in
        # the name, so a substring rule would have destroyed device evidence,
        # and the .xcarchive holds the only dSYMs for a shipped build.
        self._make("nitpick-copy-build25-verified-captures", ("frames",))
        self._make("remediation-unit.xcresult", ("Data",))
        self._make("App-1.0-build37.xcarchive", ("dSYMs", "Products"))
        self._make("build-results", ("reports",))
        self._make("remediation-phone-backup", ("AppGroup", "Documents", "Library"))
        self.assertEqual(self.reaper.derived_data_children(str(self.root)), ())

    def test_build_alone_is_not_a_cache(self) -> None:
        self._make("some-output", ("Build",))
        self.assertEqual(self.reaper.derived_data_children(str(self.root)), ())

    def test_parent_artifacts_is_never_returned(self) -> None:
        self._make("DerivedData", ("Build", "SDKStatCaches.noindex"))
        for got in self.reaper.derived_data_children(str(self.root)):
            self.assertNotEqual(got, ".artifacts")
            self.assertTrue(got.startswith(".artifacts/"))

    def test_literal_entry_and_contents_test_yield_one_target(self) -> None:
        """A cache named exactly `.artifacts/derived-data` matches the literal
        ARTIFACT_DIRS entry AND the contents test. Counting it twice inflated
        the report's reclaimable total (caught in review of 9f92e0d)."""
        self._make("derived-data", ("Build", "ModuleCache.noindex"))
        combined = dict.fromkeys(
            self.reaper.ARTIFACT_DIRS
            + self.reaper.derived_data_children(str(self.root))
        )
        self.assertEqual(
            sum(1 for name in combined if name == ".artifacts/derived-data"), 1
        )

    def test_missing_artifacts_dir_is_empty_not_an_error(self) -> None:
        shutil.rmtree(self.artifacts)
        self.assertEqual(self.reaper.derived_data_children(str(self.root)), ())


if __name__ == "__main__":
    unittest.main()
