"""correction-log: spool locally, publish by pull request, never dirty the checkout.

Hermetic: a bare repository stands in for origin and a stub stands in for gh.
Run: python3 -m unittest tests/test_correction_log.py
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

SCRIPT = Path(os.environ.get("CORRECTION_LOG_SCRIPT") or Path(__file__).parents[1] / "bin/correction-log")
RECORD = "notes/corrections.tsv"  # not the default path, so the `record` setting is exercised
HEADER = "# Correction record.\n2026-01-01\t*\tseed job\twrong\tright\tbecause\tseed\n"

GH_STUB = r'''#!/usr/bin/env python3
import fcntl, json, os, sys
path = os.environ["GH_STUB_STATE"]
with open(path + ".lock", "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        state = json.load(open(path))
    except FileNotFoundError:
        state = {"calls": [], "open": {}}
    args = sys.argv[1:]
    state["calls"].append(args)
    code = 0
    if args[:2] == ["pr", "list"]:
        number = state["open"].get(args[args.index("--head") + 1])
        if number:
            print(number)
    elif args[:2] == ["pr", "create"]:
        number = str(7 + len(state["open"]))
        state["open"][args[args.index("--head") + 1]] = number
        print(f"https://github.com/o/r/pull/{number}")
    elif args[:2] == ["pr", "view"]:
        print(os.environ.get("GH_STUB_CHECKS", "SUCCESS"))
    elif args[:2] == ["pr", "merge"] and "--auto" in args and os.environ.get("GH_STUB_CLEAN"):
        print("GraphQL: Pull request Pull request is in clean status (enablePullRequestAutoMerge)", file=sys.stderr)
        code = 1
    json.dump(state, open(path, "w"))
sys.exit(code)
'''


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, input="", text=True,
                          capture_output=True, timeout=30).stdout.strip()


# Keep scratch repositories from invoking global hooks.
def disable_hooks(repo: Path) -> None:
    git("config", "core.hooksPath", str(repo.parent / "no-hooks"), cwd=repo)


def row(n: int) -> str:
    return f"2026-10-14\t*\tjob {n}\tnot {n}\tuse {n}\twhy {n}\tsource {n}"


class CorrectionLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.remote = self.root / "origin.git"
        git("init", "--bare", "--initial-branch=main", str(self.remote), cwd=self.root)
        disable_hooks(self.remote)
        self.writer = self.root / "writer"  # stands in for GitHub and a second machine
        git("clone", str(self.remote), str(self.writer), cwd=self.root)
        disable_hooks(self.writer)
        self.identify(self.writer)
        (self.writer / RECORD).parent.mkdir(parents=True)
        (self.writer / RECORD).write_text(HEADER)
        (self.writer / "README.md").write_text("notes\n")
        git("add", ".", cwd=self.writer)
        git("commit", "-m", "initial", cwd=self.writer)
        git("push", "origin", "main", cwd=self.writer)
        self.checkout = self.root / "record-repo"
        git("clone", str(self.remote), str(self.checkout), cwd=self.root)
        disable_hooks(self.checkout)
        self.identify(self.checkout)
        stub = self.root / "gh"
        stub.write_text(GH_STUB)
        stub.chmod(0o755)
        self.gh_state = self.root / "gh.json"
        self.config = self.root / "correction-log.config"
        self.write_config()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CORRECTION_LOG_", "SEEN_"))}
        self.env.update(HOME=str(self.home), CORRECTION_LOG_CONFIG=str(self.config),
                        CORRECTION_LOG_GH=str(stub), GH_STUB_STATE=str(self.gh_state),
                        GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="t@example.invalid",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="t@example.invalid")
        self.spool = self.home / ".local/state/correction-log/pending.tsv"
        self.hooks = self.root / "hooks"  # a secret hook that passes
        self.hooks.mkdir()
        (self.hooks / "pre-commit").write_text("#!/bin/sh\nexit 0\n")
        (self.hooks / "pre-commit").chmod(0o755)
        git("config", "core.hooksPath", str(self.hooks), cwd=self.checkout)

    def tearDown(self) -> None:
        self.temp.cleanup()

    @staticmethod
    def identify(repo: Path) -> None:
        git("config", "user.name", "Test", cwd=repo)
        git("config", "user.email", "t@example.invalid", cwd=repo)

    def write_config(self, **over: str | None) -> None:
        """The settings file: a repo, a record path and a workspace, unless overridden. None drops a key."""
        values = {"repo": str(self.checkout), "record": RECORD, "workspace": str(self.home / "code"), **over}
        self.config.write_text("# test settings\n" + "".join(f"{k} = {v}\n" for k, v in values.items() if v is not None))

    def log(self, n: int, **env: str) -> subprocess.CompletedProcess:
        fields = row(n).split("\t")
        args = ["--date", fields[0], "--scope", fields[1], "--job", fields[2], "--not", fields[3],
                "--use", fields[4], "--why", fields[5], "--source", fields[6]]
        return self.run_script(*args, **env)

    def log_scope(self, scope: str) -> subprocess.CompletedProcess:
        return self.run_script("--scope", scope, "--job", "j " + scope, "--not", "n", "--use", "u",
                               "--why", "w", "--source", "s")

    def run_script(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args], env={**self.env, **env}, input="",
                              capture_output=True, text=True, timeout=120, cwd=cwd)

    def spooled(self) -> list[str]:
        return self.spool.read_text().splitlines() if self.spool.exists() else []

    def gh_calls(self) -> list[list[str]]:
        return json.loads(self.gh_state.read_text())["calls"] if self.gh_state.exists() else []

    def heads(self, pattern: str = "refs/heads/corrections/*") -> list[str]:
        return git("ls-remote", "--heads", str(self.remote), pattern, cwd=self.root).splitlines()

    def branch(self) -> str:
        heads = self.heads()
        self.assertEqual(len(heads), 1, heads)
        return heads[0].split("\t")[1].removeprefix("refs/heads/")

    def remote_file(self, ref: str, path: str = RECORD) -> str:
        return git("--git-dir", str(self.remote), "show", f"{ref}:{path}", cwd=self.root) + "\n"

    def remote_sha(self, ref: str) -> str:
        return git("--git-dir", str(self.remote), "rev-parse", ref, cwd=self.root)

    def merge_on_origin(self, branch: str) -> None:
        """What GitHub does when auto-merge fires: merge commit, then delete the branch."""
        git("fetch", "origin", cwd=self.writer)
        git("pull", "--ff-only", "origin", "main", cwd=self.writer)
        git("merge", "--no-ff", "-m", "Merge pull request", f"origin/{branch}", cwd=self.writer)
        git("push", "origin", "main", f":{branch}", cwd=self.writer)

    # spool and publish
    def test_a_logged_row_is_spooled_published_and_never_dirties_the_checkout(self) -> None:
        result = self.log(1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(row(1), result.stdout)
        self.assertIn("merges itself once its checks pass", result.stdout)
        self.assertEqual(self.spooled(), [row(1)])
        self.assertEqual(git("status", "--porcelain", cwd=self.checkout), "")
        branch = self.branch()
        self.assertEqual(self.remote_file(branch), HEADER + row(1) + "\n")
        self.assertEqual(self.remote_sha(f"{branch}^"), self.remote_sha("main"))
        calls = self.gh_calls()
        self.assertEqual(calls[-1], ["pr", "merge", "7", "--auto", "--merge"])
        self.assertIn(["pr", "create"], [c[:2] for c in calls])

    def test_the_same_row_twice_is_recorded_once(self) -> None:
        self.log(1)
        self.assertIn("already recorded", self.log(1).stdout)
        self.assertEqual(self.spooled(), [row(1)])

    def test_concurrent_sessions_lose_no_row_and_share_one_pr(self) -> None:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(self.log, range(8)))
        self.assertTrue(all(r.returncode == 0 for r in results), [r.stderr for r in results])
        self.assertEqual(sorted(self.spooled()), sorted(row(n) for n in range(8)))
        published = self.remote_file(self.branch())
        for n in range(8):
            self.assertIn(row(n), published)
        self.assertEqual([c[:2] for c in self.gh_calls()].count(["pr", "create"]), 1)

    def test_a_writer_waits_while_another_holds_the_spool_lock(self) -> None:
        self.write_config(repo=None)
        self.spool.parent.mkdir(parents=True)
        fields = row(1).split("\t")
        args = ["--date", fields[0], "--scope", fields[1], "--job", fields[2], "--not", fields[3],
                "--use", fields[4], "--why", fields[5], "--source", fields[6]]
        with open(self.spool.parent / "spool.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            writer = subprocess.Popen([sys.executable, str(SCRIPT), *args], env=self.env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                time.sleep(1.5)
                self.assertIsNone(writer.poll(), "the writer did not wait for the lock")
                self.assertEqual(self.spooled(), [])
                fcntl.flock(lock, fcntl.LOCK_UN)
                _out, err = writer.communicate(timeout=60)
            finally:
                if writer.poll() is None:
                    writer.kill()
                    writer.communicate()
        self.assertEqual(writer.returncode, 0, err)
        self.assertEqual(self.spooled(), [row(1)])

    def test_a_moved_origin_main_rebuilds_the_branch_on_it(self) -> None:
        self.log(1)
        other = HEADER + "2026-10-14\t*\tsecond machine\tx\ty\tz\ts\n"
        (self.writer / RECORD).write_text(other)
        git("commit", "-am", "another machine's row", cwd=self.writer)
        git("push", "origin", "main", cwd=self.writer)
        self.assertEqual(self.run_script("--publish").returncode, 0)
        branch = self.branch()
        self.assertEqual(self.remote_sha(f"{branch}^"), self.remote_sha("main"))
        self.assertEqual(self.remote_file(branch), other + row(1) + "\n")

    def test_a_merged_row_is_not_republished_after_a_restate_and_leaves_the_spool_after_a_pull(self) -> None:
        self.log(1)
        self.merge_on_origin(self.branch())
        restated = (self.writer / RECORD).read_text().replace("why 1", "why 1, restated")
        (self.writer / RECORD).write_text(restated)
        git("commit", "-am", "restate the row", cwd=self.writer)
        git("push", "origin", "main", cwd=self.writer)
        creates = len(self.gh_calls())
        result = self.run_script("--publish")
        self.assertIn("on origin", result.stdout)
        self.assertEqual(len(self.gh_calls()), creates)  # no new PR, no push
        self.assertEqual(self.heads(), [])
        self.assertEqual(self.spooled(), [row(1)])  # still shown here until this checkout has it
        git("pull", "--ff-only", cwd=self.checkout)
        self.run_script("--publish")
        self.assertEqual(self.spooled(), [])

    def test_offline_the_row_stays_spooled_and_the_command_succeeds(self) -> None:
        git("remote", "set-url", "origin", str(self.root / "missing.git"), cwd=self.checkout)
        result = self.log(1)
        self.assertEqual(result.returncode, 0)
        self.assertIn("not published yet", result.stderr)
        self.assertEqual(self.spooled(), [row(1)])
        git("remote", "set-url", "origin", str(self.remote), cwd=self.checkout)
        self.run_script("--publish")
        self.assertIn(row(1), self.remote_file(self.branch()))

    # rows appended by hand to the tracked file
    def test_rows_appended_to_the_tracked_file_are_adopted_and_the_file_restored(self) -> None:
        with open(self.checkout / RECORD, "a") as fh:
            fh.write(row(1) + "\n" + row(2) + "\n")
        result = self.run_script("--publish")
        self.assertIn("moved 2 row(s)", result.stdout)
        self.assertEqual(git("status", "--porcelain", cwd=self.checkout), "")
        self.assertEqual(self.spooled(), [row(1), row(2)])
        self.assertEqual(self.remote_file(self.branch()), HEADER + row(1) + "\n" + row(2) + "\n")

    def test_staged_appended_rows_are_adopted_not_dropped(self) -> None:
        with open(self.checkout / RECORD, "a") as fh:
            fh.write(row(1) + "\n")
        git("add", RECORD, cwd=self.checkout)
        self.run_script("--publish")
        self.assertEqual(git("status", "--porcelain", cwd=self.checkout), "")
        self.assertEqual(self.spooled(), [row(1)])
        self.assertIn(row(1), self.remote_file(self.branch()))

    def test_a_spooled_row_also_sitting_uncommitted_in_the_file_stays_spooled(self) -> None:
        self.log(1)
        path = self.checkout / RECORD
        path.write_text(path.read_text().replace("seed job", "seed job, edited") + row(1) + "\n")
        self.run_script("--publish")
        self.assertEqual(self.spooled(), [row(1)])

    def test_a_hand_edit_that_is_not_an_append_is_left_alone(self) -> None:
        path = self.checkout / RECORD
        path.write_text(path.read_text().replace("seed job", "seed job, edited"))
        result = self.run_script("--publish")
        self.assertIn("left in place", result.stdout)
        self.assertNotEqual(git("status", "--porcelain", cwd=self.checkout), "")
        self.assertEqual(self.spooled(), [])

    def test_a_staged_row_with_the_working_file_put_back_is_adopted_not_lost(self) -> None:
        path = self.checkout / RECORD
        with open(path, "a") as fh:
            fh.write(row(1) + "\n")
        git("add", RECORD, cwd=self.checkout)
        path.write_text(HEADER)  # the working file is back at the committed text; the index still has the row
        self.run_script("--publish")
        self.assertEqual(self.spooled(), [row(1)])
        self.assertEqual(git("status", "--porcelain", cwd=self.checkout), "")
        self.assertIn(row(1), self.remote_file(self.branch()))

    def test_an_appended_comment_or_blank_line_leaves_the_file_alone(self) -> None:
        path = self.checkout / RECORD
        for extra in ("# a note to self\n" + row(1) + "\n", row(1) + "\n\n" + row(2) + "\n", "# only a note\n"):
            path.write_text(HEADER + extra)
            result = self.run_script("--publish")
            self.assertIn("left in place", result.stdout, extra)
            self.assertEqual(path.read_text(), HEADER + extra)
            self.assertEqual(self.spooled(), [])
        self.assertEqual(self.heads(), [])

    def test_a_staged_edit_that_is_not_an_append_leaves_the_file_alone(self) -> None:
        path = self.checkout / RECORD
        path.write_text(HEADER.replace("seed job", "seed job, edited"))
        git("add", RECORD, cwd=self.checkout)
        path.write_text(HEADER + row(1) + "\n")  # the working file alone would pass as an append
        result = self.run_script("--publish")
        self.assertIn("left in place", result.stdout)
        self.assertIn("seed job, edited", git("show", f":{RECORD}", cwd=self.checkout))
        self.assertEqual(path.read_text(), HEADER + row(1) + "\n")
        self.assertEqual(self.spooled(), [])

    def test_a_row_only_local_commits_ever_held_stays_spooled_and_is_published(self) -> None:
        path = self.checkout / RECORD
        path.write_text(HEADER + row(1) + "\n")
        git("commit", "-am", "a local commit adds the row", cwd=self.checkout)
        path.write_text(HEADER)
        git("commit", "-am", "a local commit removes it", cwd=self.checkout)
        self.spool.parent.mkdir(parents=True)
        self.spool.write_text(row(1) + "\n")
        self.run_script("--publish")
        self.assertEqual(self.spooled(), [row(1)])
        self.assertIn(row(1), self.remote_file(self.branch()))

    def test_a_local_tag_does_not_ride_along_when_follow_tags_is_set(self) -> None:
        git("config", "push.followTags", "true", cwd=self.checkout)
        git("tag", "-a", "local-only", "-m", "a tag that was never pushed", cwd=self.checkout)
        self.log(1)
        self.assertIn(row(1), self.remote_file(self.branch()))
        self.assertEqual(git("ls-remote", "--tags", str(self.remote), cwd=self.root), "")

    # the merge step
    def test_clean_status_falls_back_to_merging_the_exact_head(self) -> None:
        self.log(1, GH_STUB_CLEAN="1")
        head = self.remote_sha(self.branch())
        self.assertEqual(self.gh_calls()[-1], ["pr", "merge", "7", "--merge", "--match-head-commit", head])
        self.assertEqual(len(head), 40)

    def test_clean_status_without_passed_checks_does_not_merge(self) -> None:
        result = self.log(1, GH_STUB_CLEAN="1", GH_STUB_CHECKS="")
        self.assertIn("checks have not passed", result.stderr)
        self.assertNotIn("--match-head-commit", self.gh_calls()[-1])
        self.assertEqual(self.spooled(), [row(1)])

    def test_clean_status_merges_only_when_a_check_passed_and_none_failed(self) -> None:
        for n, (checks, merges) in enumerate((("SUCCESS NEUTRAL SKIPPED", True), ("NEUTRAL SKIPPED", False),
                                              ("SUCCESS FAILURE", False), ("SUCCESS PENDING", False))):
            result = self.log(n, GH_STUB_CLEAN="1", GH_STUB_CHECKS=checks)
            self.assertEqual("--match-head-commit" in self.gh_calls()[-1], merges, checks)
            self.assertEqual("checks have not passed" in result.stderr, not merges, checks)

    def test_the_merge_setting_picks_how_the_pull_request_merges(self) -> None:
        self.write_config(merge="squash")
        self.log(1)
        self.assertEqual(self.gh_calls()[-1], ["pr", "merge", "7", "--auto", "--squash"])
        self.log(2, GH_STUB_CLEAN="1")
        self.assertEqual(self.gh_calls()[-1][:4], ["pr", "merge", "7", "--squash"])

    def test_an_unknown_merge_setting_pushes_nothing_and_keeps_the_row(self) -> None:
        self.write_config(merge="fast")
        result = self.log(1)
        self.assertEqual(result.returncode, 0)
        self.assertIn("merge = fast", result.stderr)
        self.assertEqual(self.heads(), [])
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.spooled(), [row(1)])

    # the secret hook
    def test_no_secret_hook_means_no_push(self) -> None:
        (self.hooks / "pre-commit").unlink()
        result = self.log(1)
        self.assertIn("no pre-commit secret hook", result.stderr)
        self.assertEqual(self.heads(), [])
        self.assertEqual(self.spooled(), [row(1)])

    def test_the_secret_hook_stops_a_push(self) -> None:
        (self.hooks / "pre-commit").write_text(
            "#!/bin/sh\ngit diff --cached -U0 | grep -q 'BLOCKED-BY-SCAN' && exit 1\nexit 0\n")
        result = self.run_script("--scope", "*", "--job", "row carrying BLOCKED-BY-SCAN", "--not", "x", "--use", "y",
                                 "--why", "z", "--source", "s")
        self.assertIn("secret scan flagged", result.stderr)
        self.assertEqual(self.heads(), [])
        self.assertEqual(len(self.spooled()), 1)

    def test_the_secret_hook_sees_a_row_a_local_commit_already_put_in_the_record(self) -> None:
        (self.hooks / "pre-commit").write_text(
            "#!/bin/sh\ngit diff --cached -U0 | grep -q 'BLOCKED-BY-SCAN' && exit 1\nexit 0\n")
        risky = "2026-10-14\t*\trow carrying BLOCKED-BY-SCAN\tx\ty\tz\ts"
        path = self.checkout / RECORD
        path.write_text(HEADER + risky + "\n")
        git("commit", "--no-verify", "-am", "a local commit, never pushed or scanned, holds the row", cwd=self.checkout)
        self.spool.parent.mkdir(parents=True)
        self.spool.write_text(risky + "\n")
        result = self.run_script("--publish")
        self.assertIn("secret scan flagged", result.stderr)
        self.assertEqual(self.heads(), [])
        self.assertEqual(self.spooled(), [risky])

    def test_the_secret_hook_is_shown_only_the_new_rows(self) -> None:
        seen = self.root / "hook-saw"
        (self.hooks / "pre-commit").write_text(
            '#!/bin/sh\ngit diff --cached -U0 | grep "^+[^+]" > "$HOOK_SAW"\nexit 0\n')
        (self.writer / RECORD).write_text(HEADER + "2026-10-14\t*\tsecond machine\tx\ty\tz\ts\n")
        git("commit", "-am", "another machine's row, not pulled here", cwd=self.writer)
        git("push", "origin", "main", cwd=self.writer)
        self.log(1, HOOK_SAW=str(seen))
        self.assertEqual(seen.read_text(), "+" + row(1) + "\n")

    def test_a_relative_hooks_path_is_read_from_the_checkout(self) -> None:
        local = self.checkout / ".githooks"
        local.mkdir()
        (local / "pre-commit").write_text('#!/bin/sh\ntouch "$HOOK_RAN"\nexit 0\n')
        (local / "pre-commit").chmod(0o755)
        git("config", "core.hooksPath", ".githooks", cwd=self.checkout)
        marker = self.root / "hook-ran"
        result = self.log(1, HOOK_RAN=str(marker))
        self.assertEqual(result.stderr, "")
        self.assertTrue(marker.exists())
        self.assertIn(row(1), self.remote_file(self.branch()))

    # settings
    def test_with_no_settings_the_row_stays_on_this_machine_and_nothing_is_pushed(self) -> None:
        self.config.unlink()
        result = self.log(1)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, row(1) + "\n")
        self.assertEqual(self.spooled(), [row(1)])
        self.assertIn("already recorded", self.log(1).stdout)
        told = self.run_script("--publish")
        self.assertEqual(told.returncode, 0)
        self.assertIn("no record repository is set", told.stdout)
        self.assertEqual(len(self.heads("refs/heads/*")), 1)  # main only
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.spooled(), [row(1)])

    def test_the_repo_variable_overrides_the_settings_file(self) -> None:
        self.write_config(repo=str(self.root / "somewhere-else"))
        result = self.log(1, CORRECTION_LOG_REPO=str(self.checkout))
        self.assertEqual(result.stderr, "")
        self.assertIn(row(1), self.remote_file(self.branch()))

    def test_a_repo_that_is_not_a_git_checkout_keeps_the_row_and_says_so(self) -> None:
        plain = self.root / "plain-folder"
        plain.mkdir()
        self.write_config(repo=str(plain))
        result = self.log(1)
        self.assertEqual(result.returncode, 0)
        self.assertIn("is not a git checkout", result.stderr)
        self.assertEqual(self.spooled(), [row(1)])
        self.assertEqual(self.gh_calls(), [])

    def test_the_record_defaults_to_corrections_tsv_at_the_top_of_the_checkout(self) -> None:
        (self.writer / "corrections.tsv").write_text(HEADER)
        git("add", ".", cwd=self.writer)
        git("commit", "-m", "a record at the default path", cwd=self.writer)
        git("push", "origin", "main", cwd=self.writer)
        git("pull", "--ff-only", cwd=self.checkout)
        self.write_config(record=None)
        self.assertEqual(self.log(1).stderr, "")
        branch = self.branch()
        self.assertEqual(self.remote_file(branch, "corrections.tsv"), HEADER + row(1) + "\n")
        self.assertEqual(self.remote_file(branch), HEADER)  # the other file is untouched

    def test_a_record_the_default_branch_does_not_hold_yet_is_created_by_the_first_publish(self) -> None:
        self.write_config(record="new/log.tsv")
        result = self.log(1)
        self.assertEqual(result.stderr, "")
        branch = self.branch()
        self.assertEqual(self.remote_file(branch, "new/log.tsv"), row(1) + "\n")
        self.assertEqual(self.remote_file(branch), HEADER)  # the other record is untouched
        git("fetch", "origin", cwd=self.checkout)
        changed = git("diff", "--name-only", "origin/main", f"origin/{branch}", cwd=self.checkout)
        self.assertEqual(changed.split(), ["new/log.tsv"])
        self.merge_on_origin(branch)
        git("pull", "--ff-only", cwd=self.checkout)
        self.log(2)
        self.assertEqual(self.remote_file(self.branch(), "new/log.tsv"), row(1) + "\n" + row(2) + "\n")
        self.assertEqual(self.spooled(), [row(2)])

    def test_a_record_file_never_committed_is_left_alone_and_does_not_stop_publishing(self) -> None:
        self.write_config(record="new/log.tsv")
        mine = self.checkout / "new/log.tsv"
        mine.parent.mkdir()
        mine.write_text(row(5) + "\n")
        result = self.log(1)
        self.assertIn("not committed; left in place", result.stdout)
        self.assertEqual(result.stderr, "")
        self.assertEqual(mine.read_text(), row(5) + "\n")
        self.assertEqual(self.remote_file(self.branch(), "new/log.tsv"), row(1) + "\n")

    def test_a_record_path_outside_the_checkout_is_refused(self) -> None:
        for n, bad in enumerate((str(self.root / "elsewhere.tsv"), "../elsewhere.tsv", "~/elsewhere.tsv")):
            self.write_config(record=bad)
            result = self.log(n)
            self.assertEqual(result.returncode, 0)
            self.assertIn("use a path inside the checkout", result.stderr, bad)
            self.assertIn(row(n), self.spooled())
        self.assertEqual(self.heads(), [])
        self.assertEqual(self.gh_calls(), [])

    def test_a_relative_repo_setting_still_finds_a_relative_hooks_folder(self) -> None:
        local = self.checkout / ".githooks"
        local.mkdir()
        (local / "pre-commit").write_text("#!/bin/sh\nexit 0\n")
        (local / "pre-commit").chmod(0o755)
        git("config", "core.hooksPath", ".githooks", cwd=self.checkout)
        self.write_config(repo="record-repo")
        fields = row(1).split("\t")
        result = self.run_script("--date", fields[0], "--scope", fields[1], "--job", fields[2], "--not", fields[3],
                                 "--use", fields[4], "--why", fields[5], "--source", fields[6], cwd=self.root)
        self.assertEqual(result.stderr, "")
        self.assertIn(row(1), self.remote_file(self.branch()))

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_a_settings_file_that_cannot_be_read_stops_publishing_and_says_so(self) -> None:
        self.config.chmod(0)  # the temp folder's cleanup can still remove it
        result = self.log(1)
        self.assertEqual(result.returncode, 0)
        self.assertIn("cannot read the settings file", result.stderr)
        self.assertEqual(self.spooled(), [row(1)])
        self.assertEqual(self.gh_calls(), [])
        self.assertIn("cannot read the settings file", self.run_script("--publish").stderr)

    # --scope
    def test_scope_is_tidied_and_an_absolute_path_is_made_relative_to_the_workspace(self) -> None:
        self.write_config(repo=None)  # rows stay local: this test is about the scope cell
        (self.home / "code/apps/demo").mkdir(parents=True)
        for given in ("apps/demo/", "./apps/demo", str(self.home / "code/apps/demo"), "  apps/demo "):
            self.assertIn("\tapps/demo\t", self.log_scope(given).stdout, given)
        self.assertIn("\t*\t", self.log_scope("*").stdout)
        for given in ("/etc", "../x", ".", str(self.home / "code")):
            refused = self.log_scope(given)
            self.assertEqual(refused.returncode, 2, given)
            self.assertIn(str(self.home / "code"), refused.stderr)

    def test_without_a_workspace_an_absolute_scope_is_refused_and_a_relative_one_is_kept(self) -> None:
        self.write_config(repo=None, workspace=None)
        refused = self.log_scope(str(self.home / "code/apps/demo"))
        self.assertEqual(refused.returncode, 2)
        self.assertIn("workspace", refused.stderr)
        self.assertIn("\tapps/demo\t", self.log_scope("apps/demo/").stdout)


class ScratchHookTests(unittest.TestCase):
    def test_a_global_post_commit_hook_never_runs_in_the_fixture_repositories(self) -> None:
        """This repository ships a post-commit review hook. A machine that installs it globally
        must not have it fire on the commits these tests make. test_seen.py borrows the fixture."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hooks = root / "global-hooks"
            hooks.mkdir()
            hook = hooks / "post-commit"
            hook.write_text('#!/bin/sh\nprintf reached > "$TEST_HOOK_MARKER"\n')
            hook.chmod(0o755)
            config = root / "global-config"
            config.write_text(f"[core]\n\thooksPath = {hooks}\n")
            marker = root / "marker"
            env = dict(os.environ, GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM="1",
                       TEST_HOOK_MARKER=str(marker))
            with patch.dict(os.environ, env, clear=True):
                fx = CorrectionLogTests()
                fx.setUp()
                try:
                    for repo in (fx.writer, fx.checkout):
                        (repo / "large.txt").write_text("line\n" * 100)
                        git("add", "large.txt", cwd=repo)
                        git("commit", "-m", "large fixture", cwd=repo)
                finally:
                    fx.tearDown()
            self.assertFalse(marker.exists(), "a global post-commit hook ran in a scratch repository")


if __name__ == "__main__":
    unittest.main()
