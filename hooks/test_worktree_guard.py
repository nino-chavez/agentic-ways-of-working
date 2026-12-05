#!/usr/bin/env python3
"""Fixture coverage for the PreToolUse worktree-isolation guard.

The regression this file exists for (operator, 2026-08-27): two sessions in one
repo, session B correctly pushed into a worktree, session A then merging B's
branch in the shared main checkout and leaving MERGE_HEAD plus staged files
behind. Nothing blocked it — `merge` was not a contended op, and by then B was
no longer in main.

Both arrival orders are covered deliberately. The incident was first diagnosed
as an incumbency bug ("whichever session registered first keeps main"), and the
symmetry tests below are what falsify that: the incumbent is denied too, as soon
as a second lock appears. The real defect was op coverage plus a contention
basis that counted worktree-isolated sessions.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("worktree-guard.py")


class _TwoSessionRepo(unittest.TestCase):
    """A repo with a shared main checkout and one linked worktree on 'feat/x'."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "repo"
        self.home = Path(self.temporary.name) / "home"
        self.home.mkdir()
        self.git("init", "--initial-branch=main", str(self.root))
        self.git("config", "user.name", "Guard Test", cwd=self.root)
        self.git("config", "user.email", "guard@example.invalid", cwd=self.root)
        (self.root / "tracked.txt").write_text("base\n", encoding="utf-8")
        self.git("add", "tracked.txt", cwd=self.root)
        self.git("commit", "-m", "base", cwd=self.root)
        self.worktree = self.root / ".worktrees" / "feat-x"
        self.git("worktree", "add", "-b", "feat/x", str(self.worktree), "main", cwd=self.root)
        self.locks = self.root / ".git" / ".claude-sessions"

    def git(self, *args: str, cwd: Path | None = None) -> str:
        # input= and timeout= on every subprocess: a child that inherits the
        # runner's stdin can hang the suite forever (56087f7).
        return subprocess.run(
            ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
            input="", timeout=30,
        ).stdout.strip()

    # -- driving the hook ---------------------------------------------------

    def _run(self, payload: dict) -> tuple[str, str]:
        """(decision, reason) for one PreToolUse call. Silent exit => allow."""
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "check"],
            input=json.dumps(payload), check=True, capture_output=True, text=True,
            timeout=30, env={**os.environ, "HOME": str(self.home)},
        )
        out = result.stdout.strip()
        if not out:
            return "allow", ""
        block = json.loads(out)["hookSpecificOutput"]
        return block["permissionDecision"], block.get("permissionDecisionReason", "")

    def bash(self, session: str, cwd: Path, command: str) -> tuple[str, str]:
        return self._run({
            "tool_name": "Bash", "session_id": session, "cwd": str(cwd),
            "tool_input": {"command": command},
        })

    def edit(self, session: str, cwd: Path, path: Path) -> tuple[str, str]:
        return self._run({
            "tool_name": "Edit", "session_id": session, "cwd": str(cwd),
            "tool_input": {"file_path": str(path), "old_string": "a", "new_string": "b"},
        })

    def arrive(self, session: str, cwd: Path) -> None:
        """Register/refresh a session's lock via a harmless heartbeat call."""
        decision, _ = self.bash(session, cwd, "git status")
        self.assertEqual(decision, "allow", "a heartbeat call must never block")


class ArrivalOrderTests(_TwoSessionRepo):
    """Both sessions in the shared main checkout: the guard must be symmetric."""

    def test_solo_session_in_main_is_never_blocked(self) -> None:
        # The baseline the whole guard is calibrated against: one that blocks
        # legitimate solo work gets ripped out.
        self.arrive("A", self.root)
        self.assertEqual(self.bash("A", self.root, "git commit -m x")[0], "allow")
        self.assertEqual(self.bash("A", self.root, "git merge feat/x")[0], "allow")

    def test_newcomer_is_denied_when_incumbent_holds_main(self) -> None:
        self.arrive("A", self.root)                      # A first
        decision, reason = self.bash("B", self.root, "git commit -m x")
        self.assertEqual(decision, "deny")
        self.assertIn("session A", reason)

    def test_incumbent_is_denied_once_newcomer_appears(self) -> None:
        # The falsifier for the incumbency hypothesis. A arrived first and was
        # alone; the moment B's lock exists, A's commit is denied too.
        self.arrive("A", self.root)                      # A first
        self.arrive("B", self.root)
        decision, reason = self.bash("A", self.root, "git commit -m x")
        self.assertEqual(decision, "deny")
        self.assertIn("session B", reason)

    def test_denial_is_identical_in_the_reverse_arrival_order(self) -> None:
        # Same two sessions, B registering first. Both are denied either way.
        self.arrive("B", self.root)                      # B first
        self.arrive("A", self.root)
        self.assertEqual(self.bash("B", self.root, "git commit -m x")[0], "deny")
        self.assertEqual(self.bash("A", self.root, "git commit -m x")[0], "deny")


class ContentionBasisTests(_TwoSessionRepo):
    """Only sessions sharing the main checkout contend for it."""

    def test_worktree_session_does_not_block_main(self) -> None:
        # Was DENY before 2026-08-27: the Bash path counted worktree sessions,
        # so A could not commit in main while B sat safely isolated.
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        self.assertEqual(self.bash("A", self.root, "git commit -m x")[0], "allow")
        self.assertEqual(self.bash("A", self.root, "git pull")[0], "allow")

    def test_edit_and_bash_paths_agree(self) -> None:
        # These two paths disagreed on what counts as contention; they must not.
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        self.assertEqual(self.edit("A", self.root, self.root / "tracked.txt")[0], "allow")

        self.arrive("B", self.root)  # B back in main => both paths deny
        self.assertEqual(self.edit("A", self.root, self.root / "tracked.txt")[0], "deny")
        self.assertEqual(self.bash("A", self.root, "git commit -m x")[0], "deny")

    def test_work_inside_a_worktree_is_always_allowed(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        self.assertEqual(self.bash("B", self.worktree, "git commit -m x")[0], "allow")

    def test_guard_off_disables_the_repo(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        (self.locks / ".guard-off").write_text("", encoding="utf-8")
        self.assertEqual(self.bash("A", self.root, "git commit -m x")[0], "allow")


class SubmoduleDeinitTests(_TwoSessionRepo):
    """Deinit in a linked worktree wipes the shared submodule config. One
    session is enough to do the damage, so no second session arrives here."""

    def test_deinit_in_a_worktree_is_denied_for_a_solo_session(self) -> None:
        for command in [
            "git submodule deinit --all",
            "git submodule --quiet deinit -f vendor/x",
            f"git -C {self.worktree} submodule deinit --all",
            f"cd {self.worktree} && git submodule deinit --all",
        ]:
            cwd = self.root if str(self.worktree) in command else self.worktree
            decision, reason = self.bash("A", cwd, command)
            self.assertEqual(decision, "deny", command)
            # git reports resolved paths (/private/var on macOS), so compare those.
            self.assertIn(f"worktree remove --force {self.worktree.resolve()}", reason)
            self.assertIn(f"git -C {self.root.resolve()} submodule init", reason)

    def route(self) -> list[str]:
        """The commands the deny message prints, in order, without their comments."""
        _, reason = self.bash("A", self.worktree, "git submodule deinit --all")
        return [line.split("  #", 1)[0].strip() for line in reason.splitlines()
                if line.startswith("  git -C ")]

    def test_the_printed_route_checks_submodules_before_it_forces(self) -> None:
        # --force deletes each submodule's repository, and a clean status does
        # not show a submodule commit that no remote has.
        wt = self.worktree.resolve()
        route = self.route()
        force = route.index(f"git -C {self.root.resolve()} worktree remove --force {wt}")
        for check in (
            f"git -C {wt} status --porcelain --ignore-submodules=none",
            f"git -C {wt} submodule foreach --quiet --recursive "
            "'git rev-list -n 1 --all --reflog --not --remotes'",
        ):
            self.assertIn(check, route)
            self.assertLess(route.index(check), force, check)

    def test_the_guard_allows_every_command_of_its_own_route(self) -> None:
        route = self.route()
        self.assertGreaterEqual(len(route), 5, route)
        for command in route:
            self.assertEqual(self.bash("A", self.worktree, command)[0], "allow", command)

    def test_deinit_in_the_main_checkout_is_allowed(self) -> None:
        self.assertEqual(self.bash("A", self.root, "git submodule deinit --all")[0], "allow")

    def test_other_submodule_ops_in_a_worktree_are_allowed(self) -> None:
        for command in ["git submodule update --init", "git submodule status",
                        "git submodule foreach git status"]:
            self.assertEqual(self.bash("A", self.worktree, command)[0], "allow", command)

    def test_guard_off_also_releases_the_deinit_check(self) -> None:
        self.locks.mkdir(parents=True, exist_ok=True)
        (self.locks / ".guard-off").write_text("", encoding="utf-8")
        self.assertEqual(self.bash("A", self.worktree, "git submodule deinit --all")[0], "allow")


class UnresolvedDeinitTargetTests(_TwoSessionRepo):
    """A deinit whose directory hides behind a shell expansion fails closed.

    The incident (dotfiles, 2026-11-13): from a session cwd outside any repo,
    `W=<worktree>; git -C $W submodule deinit --all -q` was allowed while the
    same command with the literal path was denied. It de-registered all three
    dotfiles submodules.
    """

    def outside(self) -> Path:
        plain = Path(self.temporary.name) / "workspace"
        plain.mkdir(exist_ok=True)
        return plain

    def test_incident_form_is_denied_from_outside_any_repo(self) -> None:
        command = f"W={self.worktree}; git -C $W submodule deinit --all -q"
        decision, reason = self.bash("A", self.outside(), command)
        self.assertEqual(decision, "deny")
        self.assertIn("`$W`", reason)
        self.assertIn("literal absolute path", reason)
        self.assertIn("worktree remove --force <worktree>", reason)
        self.assertIn("git -C <worktree> status --porcelain --ignore-submodules=none", reason)
        self.assertIn("git -C <worktree> submodule foreach --quiet --recursive "
                      "'git rev-list -n 1 --all --reflog --not --remotes'", reason)

    def test_every_expansion_form_is_denied(self) -> None:
        for command in (
            f'W={self.worktree} && git -C "$W" submodule deinit --all',
            "git -C ${W} submodule deinit --all",
            'git -C "$(git worktree list | tail -1)" submodule deinit --all',
            "git -C $(git worktree list | tail -1) submodule deinit --all",
            "git -C `git worktree list | tail -1` submodule deinit --all",
            "git -C ~no-such-user-zz/wt submodule deinit --all",
            f"W={self.worktree}; cd $W && git submodule deinit --all",
            'cd "$W"; git submodule --quiet deinit -f vendor/x',
            "cd $W && cd vendor && git submodule deinit --all",  # relative under unknown
            "for w in $(git worktree list); do git -C $w submodule deinit --all; done",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.outside(), command)[0], "deny")

    def test_message_names_the_expansion_as_written(self) -> None:
        command = "git -C $(git worktree list | tail -1) submodule deinit --all"
        _, reason = self.bash("A", self.outside(), command)
        self.assertIn("`$(git worktree list | tail -1)`", reason)

    def test_a_literal_absolute_path_recovers(self) -> None:
        # Deinit in the main checkout stays allowed once the path is literal.
        for command in (
            f"cd $X; cd {self.root} && git submodule deinit --all",
            f"cd $X && git -C {self.root} submodule deinit --all",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.outside(), command)[0], "allow")

    def test_other_checks_stay_fail_open_on_an_unknown_target(self) -> None:
        # Occupancy and branch ownership need the target repo's locks, so an
        # unknown target allows them, even with both sessions in main.
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        for command in ("git -C $R commit -m x", 'git -C "$R" merge main'):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "allow")


class StatementSplittingTests(_TwoSessionRepo):
    """Every git call in a command is judged, not only the first line's.

    shlex.split read newlines as plain whitespace and kept `;` glued to its
    word, so `cd <worktree>; git submodule deinit --all` and anything after a
    newline never reached a check.
    """

    def test_deinit_is_seen_wherever_it_sits(self) -> None:
        wt = self.worktree
        for command in (
            f'W={wt}\ngit -C "$W" status --porcelain\ngit -C "$W" submodule deinit --all',
            f"cd {wt}\ngit submodule deinit --all",
            f"echo removing\ngit -C {wt} submodule deinit --all",
            f"cd {wt}; git submodule deinit --all",
            f"cd {wt}&&git submodule deinit --all",
            f"(cd {wt} && git submodule deinit --all)",
            f"for w in {wt}; do git -C $w submodule deinit --all; done",
            f"git -C {wt} \\\n  submodule deinit --all",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_contended_op_after_a_newline_is_denied(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        self.assertEqual(self.bash("A", self.root, "echo hi\ngit commit -m x")[0], "deny")

    def test_heredoc_bodies_are_data(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        note = "cat > notes.md <<'EOF'\ngit commit -m x\nEOF"
        self.assertEqual(self.bash("A", self.root, note)[0], "allow")
        note = "cat > notes.md <<-EOF\n\tgit submodule deinit --all\n\tEOF"
        self.assertEqual(self.bash("C", self.worktree, note)[0], "allow")
        # A body with an apostrophe used to make shlex raise and fail the whole
        # command open; the statement after the heredoc must still be judged.
        command = f"cat > notes.md <<EOF\nit's data\nEOF\ngit -C {self.worktree} submodule deinit --all"
        self.assertEqual(self.bash("C", self.root, command)[0], "deny")

    def test_cd_inside_a_substitution_does_not_move_the_shell(self) -> None:
        command = f"x=$(cd {self.worktree}; pwd); git submodule deinit --all"
        self.assertEqual(self.bash("A", self.root, command)[0], "allow")

    def test_git_inside_a_substitution_is_checked(self) -> None:
        # The spaced form was caught before substitutions became opaque words;
        # each body is now checked as its own command, from the outer dir.
        wt = self.worktree
        for cwd, command in (
            (wt, "echo $(true ; git submodule deinit --all)"),
            (wt, "echo $(true; git submodule deinit --all)"),
            (wt, "echo `git submodule deinit --all`"),
            (self.root, f"x=$(cd {wt} && git submodule deinit --all)"),
            (self.root, f"cd {wt} && x=$(git submodule deinit --all)"),
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", cwd, command)[0], "deny")

    def test_deep_substitution_nesting_does_not_crash_the_hook(self) -> None:
        # _run uses check=True, so a traceback exit fails this test.
        nested = "echo " + "$(" * 1100 + "x" + ")" * 1100
        command = f"{nested}\ngit -C {self.worktree} submodule deinit --all"
        self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_an_unclosed_heredoc_marker_hides_nothing(self) -> None:
        # `<<` inside quotes or an arithmetic shift is not a heredoc; with no
        # closing delimiter line, the lines after it must still be judged.
        for first in ('echo "a <<EOF"', "echo $((1<<b))"):
            command = f"{first}\ngit -C {self.worktree} submodule deinit --all"
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_an_unclosed_marker_keeps_closed_heredocs_stripped(self) -> None:
        # Review of 273adc6: restoring the whole command un-stripped a closed
        # body, its apostrophe made shlex raise, and the command failed open.
        note = "cat > notes.md <<'EOF'\nit's done\nEOF"
        deinit = f"git -C {self.worktree} submodule deinit --all"
        for command in (
            f"{note}\n{deinit}\necho $((1<<b))",       # closed heredoc, then a false marker
            f"echo $((1<<b))\n{note}\n{deinit}",       # false marker, then a closed heredoc
            f'{note}\n{deinit}\necho "a <<EOF"',
            # Both on one line, either order (review of ba92cc0).
            f"cat > n <<'EOF' && echo $((1<<b))\nit's\nEOF\n{deinit}",
            f"echo $((1<<b)) && cat > n <<'EOF'\nit's\nEOF\n{deinit}",
            # Many false markers: a recursive strip hit the recursion limit and crashed.
            "echo $((1<<b))\n" * 1500 + deinit,
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")
        # A closed body stays data on both sides of a false marker.
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        body = "cat > notes.md <<'EOF'\ngit commit -m x\nEOF"
        self.assertEqual(self.bash("A", self.root, f"echo $((1<<b))\n{body}")[0], "allow")
        self.assertEqual(self.bash("A", self.root, f"{body}\necho $((1<<b))")[0], "allow")


class ContendedOpCoverageTests(_TwoSessionRepo):
    """The op set that stranded the operator merge. Both sessions in main."""

    def setUp(self) -> None:
        super().setUp()
        self.arrive("A", self.root)
        self.arrive("B", self.root)

    def test_working_tree_mutators_are_denied(self) -> None:
        for command in (
            "git commit -m x", "git merge feat/x", "git rebase feat/x",
            "git cherry-pick abc123", "git revert HEAD", "git am patch.eml",
            "git pull", "git reset --hard HEAD~1", "git stash pop",
            "git checkout -b new", "git switch feat/x", "git branch new",
            "git checkout feat/x",
            # -C after the subcommand reuses a commit message; it is not a
            # directory, and reading it as one sent the commit to a non-repo.
            "git commit -C HEAD",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_non_mutating_ops_stay_allowed(self) -> None:
        # Guard against over-blocking: each of these leaves the working tree
        # and HEAD of the shared checkout alone.
        for command in (
            "git status", "git log --oneline", "git diff", "git fetch",
            "git reset --soft HEAD~1", "git stash push", "git push",
            "git checkout -- tracked.txt", "git checkout tracked.txt",
            "git branch --list", "git branch -d old",
            "git log -C -M", "git status 2>&1 | head",
            "git log --format='%h;%s' && git status",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "allow")

    def test_op_in_an_uncontended_repo_is_not_blocked(self) -> None:
        # `git -C <other-repo>` must be judged against that repo, not this one.
        other = Path(self.temporary.name) / "other"
        self.git("init", "--initial-branch=main", str(other))
        decision, _ = self.bash("A", self.root, f"git -C {other} commit -m x")
        self.assertEqual(decision, "allow")


class CleanFastForwardTests(_TwoSessionRepo):
    """Catching a clean default branch up to its upstream is not a stomp.

    Both sessions sit in main, the case where every other merge or pull is
    denied. Measured 2026-11-18: 11 of the 17 denials that ended with the
    operator running the command by hand were this one op.
    """

    def setUp(self) -> None:
        super().setUp()
        self.remote = Path(self.temporary.name) / "origin.git"
        self.git("init", "--bare", "--initial-branch=main", str(self.remote))
        self.git("remote", "add", "origin", str(self.remote), cwd=self.root)
        self.git("push", "-u", "origin", "main", cwd=self.root)
        self.arrive("A", self.root)
        self.arrive("B", self.root)

    def test_catching_up_a_clean_default_branch_is_allowed(self) -> None:
        for command in (
            "git merge --ff-only origin/main", "git merge --ff-only @{u}",
            "git pull --ff-only", "git pull --ff-only origin",
            "git pull --ff-only origin main", "git pull -q --ff-only",
            "git fetch -q origin && git merge --ff-only origin/main",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "allow")

    def test_output_redirects_do_not_change_the_answer(self) -> None:
        # Observed 2026-11-18: `... merge --ff-only origin/main 2>&1 | tail -1`
        # was denied on a clean checkout because `2>` was read as a second ref.
        for command in (
            "git merge --ff-only origin/main 2>&1 | tail -1",
            "git pull --ff-only >/dev/null 2>&1",
            "git merge --ff-only origin/main > /dev/null",
            "git pull --ff-only 2>> sync.log",
            "git merge --ff-only origin/main 2>/dev/null | tail -2; git log --oneline -1",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "allow")
        for command in (
            "git merge --ff-only origin/main feat/x 2>&1 | tail -1",
            "git merge --ff-only feat/x > /dev/null",
            "git pull --ff-only --rebase 2>&1",
            "git merge origin/main 2>&1 | tail -1",
            # An attached redirect consumes nothing: the next token still counts.
            "git pull --ff-only 2>/dev/null elsewhere",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_it_is_judged_in_the_repo_the_command_names(self) -> None:
        elsewhere = Path(self.temporary.name)
        command = f"git -C {self.root} merge --ff-only origin/main"
        self.assertEqual(self.bash("A", elsewhere, command)[0], "allow")

    def test_anything_beyond_a_plain_fast_forward_stays_denied(self) -> None:
        for command in (
            "git merge origin/main", "git pull", "git pull origin main",
            "git pull --rebase --ff-only", "git pull --ff-only --autostash",
            "git pull --ff-only --recurse-submodules",
            "git merge --ff-only --autostash origin/main",
            "git merge --ff-only -X theirs origin/main",
            "git merge --ff-only --squash origin/main",
            "git merge --ff-only -- origin/main",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_a_git_option_ahead_of_the_subcommand_keeps_the_denial(self) -> None:
        # A config override can change what the same words do.
        for command in (
            "git -c pull.rebase=true pull --ff-only",
            "git -c submodule.recurse=true merge --ff-only origin/main",
            f"git --work-tree {self.worktree} merge --ff-only origin/main",
            "git --no-pager merge --ff-only origin/main",
            f"git -C {self.root} -c merge.autoStash=true merge --ff-only origin/main",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_fast_forwarding_to_another_ref_stays_denied(self) -> None:
        # Moving the default branch onto unmerged work is not catching up.
        for command in (
            "git merge --ff-only feat/x", "git merge --ff-only origin/main feat/x",
            "git pull --ff-only origin feat/x", "git pull --ff-only elsewhere",
            "git merge --ff-only",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash("A", self.root, command)[0], "deny")

    def test_a_tracked_change_in_the_checkout_keeps_the_denial(self) -> None:
        (self.root / "tracked.txt").write_text("another session's edit\n", encoding="utf-8")
        self.assertEqual(self.bash("A", self.root, "git merge --ff-only origin/main")[0], "deny")
        self.git("add", "tracked.txt", cwd=self.root)   # staged counts too
        self.assertEqual(self.bash("A", self.root, "git pull --ff-only")[0], "deny")

    def test_an_untracked_file_does_not_block_it(self) -> None:
        # git refuses by itself if the file is in the way of the fast-forward.
        (self.root / "scratch.txt").write_text("note\n", encoding="utf-8")
        self.assertEqual(self.bash("A", self.root, "git merge --ff-only origin/main")[0], "allow")

    def test_an_operation_in_progress_keeps_the_denial(self) -> None:
        (self.root / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n", encoding="utf-8")
        self.assertEqual(self.bash("A", self.root, "git merge --ff-only origin/main")[0], "deny")

    def test_a_checkout_off_its_default_branch_keeps_the_denial(self) -> None:
        self.git("checkout", "-b", "side", "--track", "origin/main", cwd=self.root)
        self.assertEqual(self.bash("A", self.root, "git merge --ff-only origin/main")[0], "deny")
        self.assertEqual(self.bash("A", self.root, "git pull --ff-only")[0], "deny")

    def test_a_default_branch_with_no_upstream_keeps_the_denial(self) -> None:
        self.git("branch", "--unset-upstream", cwd=self.root)
        self.assertEqual(self.bash("A", self.root, "git merge --ff-only origin/main")[0], "deny")
        self.assertEqual(self.bash("A", self.root, "git pull --ff-only")[0], "deny")


class BranchOwnershipTests(_TwoSessionRepo):
    """Folding in a branch another live session holds escalates to the user."""

    def test_merging_a_held_branch_asks(self) -> None:
        # The incident, exactly: B isolated on feat/x, A merges it from main.
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        decision, reason = self.bash("A", self.root, "git merge feat/x")
        self.assertEqual(decision, "ask")
        self.assertIn("feat/x", reason)
        self.assertIn("session B", reason)

    def test_rebase_onto_a_held_branch_asks(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        self.assertEqual(self.bash("A", self.root, "git rebase feat/x")[0], "ask")

    def test_option_values_are_not_mistaken_for_refs(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        # -m consumes its value; feat/x is still found as the operand.
        self.assertEqual(self.bash("A", self.root, "git merge -m wip feat/x")[0], "ask")
        # A message that happens to equal a held branch name is not a ref.
        self.assertEqual(self.bash("A", self.root, "git merge -m feat/x main")[0], "allow")

    def test_unheld_branch_merges_without_asking(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        self.assertEqual(self.bash("A", self.root, "git merge origin/unrelated")[0], "allow")

    def test_check_applies_from_within_a_worktree(self) -> None:
        # The race is on the branch, so occupancy of main is irrelevant here.
        self.arrive("A", self.worktree)
        self.arrive("B", self.root)  # B holds 'main'
        self.assertEqual(self.bash("A", self.worktree, "git merge main")[0], "ask")

    def test_occupancy_denial_outranks_the_branch_ask(self) -> None:
        # Both sessions in main AND the merge target held: a stomped checkout is
        # the worse outcome, so the hard deny must win.
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        self.assertEqual(self.bash("A", self.root, "git merge main")[0], "deny")


class UnwindGuidanceTests(_TwoSessionRepo):
    """A half-finished merge is the damage mode; the message must name the fix."""

    def test_clean_tree_gets_no_unwind_advice(self) -> None:
        # The guard fires pre-tool, so the call that first blocks a merge has no
        # MERGE_HEAD yet. Advice here would be noise.
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        _, reason = self.bash("A", self.root, "git merge feat/x")
        self.assertNotIn("--abort", reason)

    def test_stranded_merge_is_detected_and_unwound(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.worktree)
        (self.root / ".git" / "MERGE_HEAD").write_text("deadbeef\n", encoding="utf-8")
        _, reason = self.bash("A", self.root, "git merge feat/x")
        self.assertIn("ALREADY mid-merge", reason)
        self.assertIn("merge --abort", reason)

    def test_stranded_rebase_directory_is_detected(self) -> None:
        # `rebase -i` leaves a state directory, not REBASE_HEAD.
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        (self.root / ".git" / "rebase-merge").mkdir()
        _, reason = self.bash("A", self.root, "git commit -m x")
        self.assertIn("ALREADY mid-rebase", reason)
        self.assertIn("rebase --abort", reason)

    def test_worktree_state_is_read_per_checkout(self) -> None:
        # MERGE_HEAD lives in the per-checkout git dir, not the common dir, so a
        # stranded merge in main must not be reported inside the worktree.
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        (self.root / ".git" / "MERGE_HEAD").write_text("deadbeef\n", encoding="utf-8")
        _, reason = self.bash("A", self.root, "git commit -m x")
        self.assertIn("ALREADY mid-merge", reason)
        self.assertEqual(self.bash("B", self.worktree, "git commit -m x")[0], "allow")


class FailOpenTests(_TwoSessionRepo):
    """Anything uncertain must allow."""

    def test_unparseable_command_allows(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        self.assertEqual(self.bash("A", self.root, "git commit -m 'unbalanced")[0], "allow")

    def test_outside_a_repo_allows(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        outside = Path(self.temporary.name) / "plain"
        outside.mkdir()
        self.assertEqual(self.bash("A", outside, "git commit -m x")[0], "allow")

    # -- wrong-shaped payloads --------------------------------------------
    # Valid JSON of the wrong shape used to exit 1 with a traceback instead of
    # allowing. The tool_input cases run with A and B both in main, so "allow"
    # proves the hook failed open rather than finding no contention.

    def raw(self, mode: str, stdin: str) -> subprocess.CompletedProcess:
        """Run one hook mode on raw stdin, from a dir that is not a repo.

        An empty payload falls back to os.getcwd() and session "unknown", so
        running from the test's own checkout would write (register) or delete
        (unregister) a lock in the real repo.
        """
        outside = Path(self.temporary.name) / "not-a-repo"
        outside.mkdir(exist_ok=True)
        return subprocess.run(
            [sys.executable, str(SCRIPT), mode], cwd=outside,
            input=stdin, capture_output=True, text=True, timeout=30,
            env={**os.environ, "HOME": str(self.home)},
        )

    def test_non_object_payloads_fail_open_in_every_mode(self) -> None:
        for stdin in ("null", "[]", '"s"', "123", "true"):
            for mode in ("check", "register", "unregister"):
                with self.subTest(stdin=stdin, mode=mode):
                    result = self.raw(mode, stdin)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if mode == "register" and result.stdout:  # the one-time failure notice
                        self.assertIn("Guard checks failed open", result.stdout)
                    else:
                        self.assertEqual(result.stdout.strip(), "")

    def test_payload_failure_is_logged_without_input(self) -> None:
        marker = "test-marker-must-not-log"
        result = self.raw("check", "[\"%s\"]" % marker)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        log = self.home / ".claude" / "cache" / "guard-failures.log"
        lines = log.read_text(encoding="ascii").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("guard=worktree-guard stage=payload exception=TypeError line=", lines[0])
        self.assertNotIn(marker, lines[0])

    def test_register_reports_new_failures_once(self) -> None:
        self.raw("check", "[]")
        payload = json.dumps({"session_id": "A", "cwd": str(self.root)})
        def register():
            return subprocess.run(
                [sys.executable, str(SCRIPT), "register"], input=payload,
                capture_output=True, text=True, timeout=30,
                env={**os.environ, "HOME": str(self.home)},
            )
        first = register()
        self.assertIn("Guard checks failed open 1 time(s) in worktree-guard", first.stdout)
        second = register()
        self.assertEqual(second.stdout, "")

    def test_register_outside_a_repo_still_reports_failures(self) -> None:
        self.raw("check", "[]")
        r = subprocess.run([sys.executable, str(SCRIPT), "register"], text=True, capture_output=True, timeout=30,
                           input=json.dumps({"session_id": "A", "cwd": str(self.home)}),
                           env={**os.environ, "HOME": str(self.home)})
        self.assertIn("Guard checks failed open 1 time(s)", r.stdout)

    def test_denial_does_not_name_the_escape_hatch(self) -> None:
        self.arrive("A", self.root)
        _, reason = self.bash("B", self.root, "git commit -m x")
        self.assertNotIn(".guard-off", reason)
        self.assertIn("If this block is wrong, say so to the person and let them decide.", reason)

    def test_wrong_typed_cwd_fails_open_in_every_mode(self) -> None:
        # An int cwd already failed open (os.stat reads it as an fd); a list or
        # dict made os.path.isdir raise TypeError.
        for cwd in (["x"], {"a": 1}):
            for mode in ("check", "register", "unregister"):
                with self.subTest(cwd=cwd, mode=mode):
                    result = self.raw(mode, json.dumps({
                        "tool_name": "Bash", "session_id": "Z", "cwd": cwd,
                        "tool_input": {"command": "git commit -m x"},
                    }))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), "")

    def test_wrong_typed_tool_input_fails_open(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        for tool in ("Bash", "Edit"):
            for tool_input in ("git commit -m x", ["git", "commit"], 1, True):
                with self.subTest(tool=tool, tool_input=tool_input):
                    decision, _ = self._run({
                        "tool_name": tool, "session_id": "A", "cwd": str(self.root),
                        "tool_input": tool_input,
                    })
                    self.assertEqual(decision, "allow")

    def test_wrong_typed_command_fails_open(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        # A list must not be joined into "git commit" — that would be denied.
        for command in (["git", "commit", "-m", "x"], 5, {"git": "commit"}):
            with self.subTest(command=command):
                decision, _ = self._run({
                    "tool_name": "Bash", "session_id": "A", "cwd": str(self.root),
                    "tool_input": {"command": command},
                })
                self.assertEqual(decision, "allow")

    def test_wrong_typed_tool_name_fails_open(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        decision, _ = self._run({
            "tool_name": ["Bash"], "session_id": "A", "cwd": str(self.root),
            "tool_input": {"command": "git commit -m x"},
        })
        self.assertEqual(decision, "allow")

    def test_readonly_sessions_never_contend(self) -> None:
        self.arrive("A", self.root)
        self.arrive("B", self.root)
        lock = json.loads((self.locks / "B.json").read_text(encoding="utf-8"))
        lock["role"] = "readonly"
        (self.locks / "B.json").write_text(json.dumps(lock), encoding="utf-8")
        self.assertEqual(self.bash("A", self.root, "git commit -m x")[0], "allow")



class FailureLogCap(unittest.TestCase):
    def test_a_full_log_is_trimmed_and_still_written(self):
        """The log was once opened write-only, so trimming failed and logging stopped for good."""
        import importlib.util
        import tempfile
        from unittest import mock
        spec = importlib.util.spec_from_file_location("guard_under_test", Path(__file__).with_name("worktree-guard.py"))
        guard = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(guard)
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp, "guard-failures.log")
            log.write_text("old line\n" * (guard.FAILURE_LOG_MAX // 9))
            with mock.patch.object(guard, "FAILURE_LOG", log):
                guard.log_failure("check", ValueError("secret"))
            text = log.read_text()
            self.assertLess(len(text), guard.FAILURE_LOG_MAX * 0.6)
            self.assertIn("exception=ValueError", text.splitlines()[-1])
            self.assertTrue(text.startswith("old line\n"))
            self.assertNotIn("secret", text)


if __name__ == "__main__":
    unittest.main()
