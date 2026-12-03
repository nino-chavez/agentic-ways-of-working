#!/usr/bin/env python3
"""Fixture coverage for session-reaper.py.

Three shapes, matching the two sibling suites:

  - pure functions fed synthetic process snapshots (test_connector_reaper.py's
    model), so no real process is ever signalled;
  - a real throwaway git repo with real linked worktrees and real session-lock
    files (test_worktree_reaper.py's model), with the process and docker layers
    stubbed;
  - a handful of real CLI runs against fake `ps` / `lsof` / `docker` binaries on
    PATH and a real loopback HTTP server standing in for CDP, so the throttle,
    off switch, and stdin bound are covered end to end.

Nothing here touches the real agent browser's port, the shared browse-tool profile, docker, or any
process this suite did not itself spawn.

EVERY subprocess.run gets BOTH `stdin=` and `timeout=`. Not decoration: the
reaper reads its hook payload from stdin, so a child without `stdin=` inherits
the RUNNER's, and whether the suite hangs then depends on nothing but whether
that stdin happens to be at EOF. See commit 56087f7 and worktree-reaper.py's
read_payload() docstring.
"""

from __future__ import annotations

import faulthandler
import importlib.util
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).with_name("session-reaper.py")

_spec = importlib.util.spec_from_file_location("session_reaper", SCRIPT)
sr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sr)  # type: ignore[union-attr]

# The connector reaper's redact() is the other copy of the same rule; see
# RedactionParityTests for why there are two and how they are held together.
_cr_spec = importlib.util.spec_from_file_location(
    "connector_reaper_for_parity", SCRIPT.with_name("connector-reaper.py")
)
cr = importlib.util.module_from_spec(_cr_spec)
_cr_spec.loader.exec_module(cr)  # type: ignore[union-attr]

# The 2026-10-07 shape: dev-server argv carrying live secrets as NAME=value
# bindings, a bare --key, a --client-secret=, and URL userinfo. No $, backticks
# or double quotes, because the fake `ps` echoes these through sh.
SECRET_ARGV = (
    "--binding A_KEY=fakeval-one DATABASE_URL=postgres://u:fakepw-two@h "
    "--key fakeval-three --client-secret=fakeval-four"
)
SECRET_FAKES = ("fakeval-one", "fakepw-two", "fakeval-three", "fakeval-four")

# Tab URLs carry credentials too: an OAuth callback's code= and state=, an
# implicit-grant #access_token=, a magic link's bare ?token. All fabricated, and
# every one stays under plan_tabs()'s 100-character cap so truncation cannot
# hide a value and pass a test against code that does not redact.
TAB_CALLBACK = "/cb?code=fakecode-1&state=fakestate-2#access_token=faketok-3"
TAB_MAGIC_BARE = "/verify?fakebare-5"
TAB_EXTERNAL = "https://accounts.example.com/magic?token=fakemagic-4&next=%2Fhome"
TAB_FAKES = ("fakecode-1", "fakestate-2", "faketok-3", "fakemagic-4", "fakebare-5")

MODULE_TIMEOUT_SECONDS = 180
CHILD_TIMEOUT_SECONDS = 60


def setUpModule() -> None:
    faulthandler.dump_traceback_later(MODULE_TIMEOUT_SECONDS, exit=True)


def tearDownModule() -> None:
    faulthandler.cancel_dump_traceback_later()


def proc(
    ppid: int, command: str, etime: float = 7200.0, rss_kb: int = 1000,
    tty: str = "?",
) -> dict:
    return {
        "ppid": ppid, "etime": etime, "rss_kb": rss_kb,
        "tty": tty, "command": command,
    }


def phased(before, after):
    """A still_running stub: the first call is the pre-signal liveness read,
    every later call is the post-signal exit check."""
    calls = {"n": 0}

    def still_running(pids):
        calls["n"] += 1
        return (before if calls["n"] == 1 else after)(pids)

    return still_running


def ALL_ALIVE(pids):
    return set(pids)


# --- pure functions ---------------------------------------------------------


class DevServerMatchTests(unittest.TestCase):
    def test_node_launched_vite_dev_matches(self) -> None:
        self.assertTrue(
            sr.looks_like_dev_server("node /repo/node_modules/.bin/vite dev --port 5198")
        )

    def test_npm_exec_wrapper_matches(self) -> None:
        self.assertTrue(sr.looks_like_dev_server("npm exec vite dev --port 5213"))

    def test_each_named_framework_matches(self) -> None:
        for cmd in (
            "node /r/node_modules/.bin/next dev",
            "npx astro dev --port 4321",
            "node /r/node_modules/.bin/wrangler dev",
        ):
            self.assertTrue(sr.looks_like_dev_server(cmd), cmd)

    def test_a_shell_wrapper_mentioning_a_dev_server_is_not_one(self) -> None:
        """The measured shape: a `zsh -c` carrying the command as a string.

        Matching the substring alone would SIGTERM the shell — and, in the
        observed tree, a shell holding session environment exports."""
        self.assertFalse(
            sr.looks_like_dev_server(
                "/bin/zsh -c source /x/snapshot.sh && npx vite dev --port 5213"
            )
        )

    def test_a_grep_looking_for_one_is_not_one(self) -> None:
        self.assertFalse(sr.looks_like_dev_server("grep -E vite dev"))

    def test_a_build_is_not_a_dev_server(self) -> None:
        self.assertFalse(sr.looks_like_dev_server("node /r/node_modules/.bin/vite build"))

    # Measured 2026-09-24 in apps/tv-app: the argv wrangler ACTUALLY runs
    # as, none of which contained the old "wrangler dev" substring.
    WT = "/Users/me/Workspace/dev/apps/tv-app/.worktrees/codex/release-ready-20260921"
    WRANGLER_ROOT = (
        f"node {WT}/node_modules/wrangler/bin/wrangler.js pages dev "
        "/private/tmp/rotation-delivery-reviewed-20260922 --port 8773 --ip 127.0.0.1 "
        "--inspector-port 0 --binding ROTATION_DATA_EXPOSURE=controlled "
        "--persist-to /private/tmp/rotation-delivery-state-20260922 --log-level warn"
    )
    WRANGLER_CLI = (
        f"/opt/homebrew/Cellar/node/26.0.0/bin/node --no-warnings "
        f"{WT}/node_modules/wrangler/wrangler-dist/cli.js pages dev "
        "/private/tmp/rotation-delivery-reviewed-20260922 --port 8773 --ip 127.0.0.1"
    )
    WORKERD = (
        f"{WT}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd serve "
        "--binary --experimental --socket-addr=entry=127.0.0.1:8773 "
        "--external-addr=loopback=127.0.0.1:55337 --control-fd=3 -"
    )

    def test_wranglers_real_argv_matches_at_every_level_of_its_tree(self) -> None:
        """pid 22907 -> 22910 -> 22916. The `.js` suffix broke the substring,
        the `pages` subcommand broke it again, and workerd's argv0 was outside
        the runtime set, so `report` listed none of the three."""
        self.assertEqual(sr.dev_server_kind(self.WRANGLER_ROOT), "wrangler pages dev")
        self.assertEqual(sr.dev_server_kind(self.WRANGLER_CLI), "wrangler pages dev")
        self.assertEqual(sr.dev_server_kind(self.WORKERD), "workerd serve")

    def test_a_bare_vite_is_the_dev_server_flags_or_not(self) -> None:
        for cmd in (
            "node /r/node_modules/.bin/vite",
            "node /r/node_modules/.bin/vite --port 5000 --host",
            "node /r/node_modules/vite/bin/vite.js",
        ):
            self.assertEqual(sr.dev_server_kind(cmd), "vite", cmd)

    def test_the_tools_real_entry_script_matches_not_only_its_bin_shim(self) -> None:
        self.assertEqual(
            sr.dev_server_kind("node /r/node_modules/vite/bin/vite.js dev"), "vite dev"
        )
        self.assertEqual(
            sr.dev_server_kind("node /r/node_modules/vinext/dist/cli.js dev"), "vinext dev"
        )

    def test_a_script_merely_inside_a_tool_package_is_not_a_bare_server(self) -> None:
        """Package-directory identification may not stand for a bare
        invocation, or every vite chunk and next worker would be a server."""
        for cmd in (
            "node /r/node_modules/vite/dist/node/chunks/worker.js",
            "node /r/node_modules/next/dist/compiled/jest-worker/processChild.js",
        ):
            self.assertIsNone(sr.dev_server_kind(cmd), cmd)

    def test_preview_and_production_servers_match(self) -> None:
        for cmd, kind in (
            ("node /r/node_modules/.bin/vite preview", "vite preview"),
            ("node /r/node_modules/.bin/next start", "next start"),
            ("node /r/node_modules/.bin/vinext start", "vinext start"),
            ("npx astro preview", "astro preview"),
            ("node /r/node_modules/.bin/wrangler dev --test-scheduled", "wrangler dev"),
        ):
            self.assertEqual(sr.dev_server_kind(cmd), kind, cmd)

    def test_pythons_http_server_matches_and_other_modules_do_not(self) -> None:
        """What ~/.local/bin/preview starts, with the argv0 macOS gives it."""
        self.assertEqual(
            sr.dev_server_kind(
                "/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/"
                "Versions/3.14/Resources/Python.app/Contents/MacOS/Python "
                "-m http.server 8765 -d /r/.worktrees/chooser-answers"
            ),
            "http.server",
        )
        self.assertEqual(sr.dev_server_kind("python3 -m http.server"), "http.server")
        self.assertEqual(sr.dev_server_kind("python3.14 -m http.server 9000"), "http.server")
        self.assertIsNone(sr.dev_server_kind("python3 -m pytest tests"))
        self.assertIsNone(sr.dev_server_kind("python3 serve.py http.server"))

    def test_deploys_builds_and_other_subcommands_are_not_dev_servers(self) -> None:
        for cmd in (
            "node /r/node_modules/wrangler/bin/wrangler.js pages deploy ./dist",
            "node /r/node_modules/wrangler/bin/wrangler.js deploy",
            "node /r/node_modules/wrangler/bin/wrangler.js",
            "node /r/node_modules/.bin/next build",
            "node /r/node_modules/.bin/next",
            "node /r/node_modules/.bin/svelte-kit sync",
            "/r/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd compile x.capnp",
        ):
            self.assertIsNone(sr.dev_server_kind(cmd), cmd)


class ClientScanTests(unittest.TestCase):
    """The measured false positive: a BRANCH NAME containing "codex"."""

    CMD = (
        "node /Users/n/dev/shop-hq/.worktrees/codex/checkout-journey"
        "/node_modules/.bin/vite dev --host 127.0.0.1 --port 5198"
    )
    REPO = ("/Users/n/dev/shop-hq/",)

    def test_repo_path_containing_codex_is_not_read_as_a_client(self) -> None:
        self.assertTrue(sr._is_client(self.CMD))          # the bug
        self.assertFalse(sr._is_client(self.CMD, self.REPO))  # the fix

    def test_a_real_client_outside_the_repo_still_matches(self) -> None:
        self.assertTrue(
            sr._is_client("/Applications/Claude.app/Contents/MacOS/Claude", self.REPO)
        )

    def test_stripping_is_confined_to_path_tokens(self) -> None:
        self.assertIn("--port", sr._client_text(self.CMD, self.REPO))

    def test_an_agent_state_path_after_the_executable_is_not_an_owner(self) -> None:
        """The Bash-tool shell wrapper outlives its session and carries a
        transcript path under ~/.claude. Left matching, it would exempt every
        dev server beneath it forever."""
        wrapper = (
            "/bin/zsh -c source /Users/n/.claude/shell-snapshots/snap.sh "
            "&& export CODEX_COMPANION_TRANSCRIPT_PATH=/Users/n/.claude/projects/x.jsonl "
            "&& npx vite dev --port 5213"
        )
        prefixes = ("/Users/n/.claude", "/Users/n/.codex")
        self.assertTrue(sr._is_client(wrapper))              # the bug
        self.assertFalse(sr._is_client(wrapper, prefixes))   # the fix

    def test_an_agent_binary_living_in_a_state_dir_is_still_a_client(self) -> None:
        """`~/.codex/computer-use/Codex Computer Use.app/…` is running on this
        machine. Stripping the EXECUTABLE would hide a live client — the one
        direction that destroys work — so token 0 is never stripped."""
        exe = "/Users/n/.codex/computer-use/Codex.app/Contents/MacOS/Codex --flag"
        self.assertTrue(sr._is_client(exe, ("/Users/n/.claude", "/Users/n/.codex")))

    def test_a_native_binary_run_from_a_codex_branch_worktree_is_not_a_client(self) -> None:
        """Measured 2026-09-24: workerd and esbuild under
        `.worktrees/codex/release-ready-20260921/node_modules/`. The
        executable IS the worktree path, so the branch name sat in token 0,
        which is never dropped — and the tree the fix was for came back as
        `descendant_live_client`. Judged by the remainder after the worktree
        instead: the executable's own name, not the branch it sits under."""
        wt = "/Users/n/dev/tv-app/.worktrees/codex/release-ready-20260921"
        prefixes = (
            "/Users/n/dev/tv-app", "/Users/n/dev/tv-app/", wt, wt + "/",
            "/Users/n/.claude", "/Users/n/.codex",
        )
        workerd = f"{wt}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd serve --binary"
        esbuild = f"{wt}/node_modules/@esbuild/darwin-arm64/bin/esbuild --service=0.25.0 --ping"
        self.assertTrue(sr._is_client(workerd))              # the bug
        self.assertFalse(sr._is_client(workerd, prefixes))   # the fix
        self.assertFalse(sr._is_client(esbuild, prefixes))
        # Longest prefix first — with only the repo stripped, the remainder
        # would still begin `.worktrees/codex/`.
        self.assertTrue(sr._client_text(workerd, prefixes).startswith("node_modules/"))

    def test_a_client_binary_inside_a_repo_worktree_is_still_a_client(self) -> None:
        """The remainder keeps the executable's own name: a repo-local
        `node_modules/.bin/claude` is not hidden by the rule above."""
        wt = "/Users/n/dev/app/.worktrees/codex/x"
        prefixes = ("/Users/n/dev/app", "/Users/n/dev/app/", wt, wt + "/")
        self.assertTrue(sr._is_client(f"{wt}/node_modules/.bin/claude --model x", prefixes))

    def test_a_node_launched_claude_cli_is_still_a_client(self) -> None:
        """The shape that rules out "test the executable only" (`ps -o comm=`):
        the CLI's comm is the node binary, and only argv[1] says claude."""
        cmd = (
            "node /Users/n/.nvm/versions/node/v22/lib/node_modules"
            "/@anthropic-ai/claude-code/cli.js"
        )
        self.assertTrue(sr._is_client(cmd, ("/Users/n/.claude", "/Users/n/.codex")))

    def test_a_flag_with_an_equals_sign_is_not_mistaken_for_an_env_assignment(self) -> None:
        self.assertIn("--port=5198", sr._client_text("node x --port=5198", ("/nope",)))

    def test_a_macos_agent_path_with_spaces_survives(self) -> None:
        """Why this is not "test argv[0] only": the whitespace split puts the
        identifying part of `~/Library/Application Support/Claude/…` in a later
        token, so an argv[0]-only rule would miss the real Claude Code."""
        cmd = (
            "/Users/n/Library/Application Support/Claude/claude-code/2.1.266"
            "/claude.app/Contents/MacOS/claude"
        )
        self.assertTrue(sr._is_client(cmd, ("/Users/n/.claude", "/Users/n/.codex")))


class StillRunningTests(unittest.TestCase):
    """Against real children this test spawns and owns, never anyone else's."""

    def test_a_live_child_is_running_and_a_reaped_one_is_not(self) -> None:
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
        )
        try:
            self.assertEqual(sr.still_running([child.pid]), {child.pid})
        finally:
            child.terminate()
            child.wait(timeout=CHILD_TIMEOUT_SECONDS)
        self.assertEqual(sr.still_running([child.pid]), set())

    def test_a_zombie_counts_as_exited(self) -> None:
        """Exited but not yet collected by its parent: what esbuild and the
        small workerd became under a wrangler that ignored SIGTERM."""
        child = subprocess.Popen(
            [sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL,
        )
        deadline = time.time() + 10
        while time.time() < deadline:  # exited, deliberately not wait()ed
            r = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(child.pid)],
                capture_output=True, text=True,
                stdin=subprocess.DEVNULL, timeout=CHILD_TIMEOUT_SECONDS,
            )
            if r.stdout.strip().upper().startswith("Z"):
                break
            time.sleep(0.05)
        try:
            self.assertEqual(sr.still_running([child.pid]), set())
        finally:
            child.wait(timeout=CHILD_TIMEOUT_SECONDS)

    def test_no_pids_needs_no_ps(self) -> None:
        self.assertEqual(sr.still_running([]), set())

    def _with_fake_ps(self, body: str) -> set[int] | None:
        with tempfile.TemporaryDirectory() as d:
            _write_fake(Path(d), "ps", body)
            saved = os.environ["PATH"]
            os.environ["PATH"] = f"{d}:{saved}"
            try:
                return sr.still_running([4242, 4243])
            finally:
                os.environ["PATH"] = saved

    def test_a_ps_that_fails_is_unverified_not_all_exited(self) -> None:
        """The commit reviewer's catch on da0297b: a ps that errors prints
        nothing to stdout, which parsed as "nobody running" and counted every
        signalled process as freed."""
        self.assertIsNone(
            self._with_fake_ps('echo "ps: Invalid process id: 4242" >&2; exit 1')
        )

    def test_every_pid_gone_is_exit_1_with_a_silent_stderr(self) -> None:
        """What macOS ps actually does when none of the pids exist."""
        self.assertEqual(self._with_fake_ps("exit 1"), set())

    def test_one_pid_gone_one_running(self) -> None:
        self.assertEqual(self._with_fake_ps('echo "4243 S"'), {4243})


class AncestorOwnerTests(unittest.TestCase):
    def test_chain_through_a_live_client_is_owned(self) -> None:
        procs = {
            1: proc(0, "/sbin/launchd"),
            50: proc(1, "/Applications/Claude.app/Contents/MacOS/Claude"),
            60: proc(50, "/bin/zsh -c npx vite dev --port 5213"),
            70: proc(60, "node /r/node_modules/.bin/vite dev --port 5213"),
        }
        self.assertEqual(sr.ancestor_owner(70, procs), "live_client")

    def test_chain_reaching_init_is_an_orphan(self) -> None:
        procs = {
            1: proc(0, "/sbin/launchd"),
            30: proc(1, "npm exec vite dev --port 5198"),
            31: proc(30, "node /r/node_modules/.bin/vite dev --port 5198"),
        }
        self.assertEqual(sr.ancestor_owner(31, procs), "orphan")

    def test_missing_ancestor_is_unknown_not_orphan(self) -> None:
        self.assertEqual(sr.ancestor_owner(31, {31: proc(999, "node vite dev")}), "unknown")

    def test_cycle_is_unknown_not_orphan(self) -> None:
        procs = {10: proc(20, "node vite dev"), 20: proc(10, "other")}
        self.assertEqual(sr.ancestor_owner(10, procs), "unknown")

    def test_interactive_shell_is_not_a_server_launcher(self) -> None:
        procs = {
            1: proc(0, "/sbin/launchd"),
            2: proc(1, "Terminal"),
            3: proc(2, "login -fp user"),
            4: proc(3, "-zsh"),
            5: proc(4, "node /r/node_modules/.bin/vite dev"),
        }
        self.assertEqual(sr.ancestor_owner(5, procs), "non_launcher_ancestor")


class ParsingTests(unittest.TestCase):
    def test_etime_forms(self) -> None:
        self.assertEqual(sr.parse_etime("30"), 30.0)
        self.assertEqual(sr.parse_etime("05:55"), 355.0)
        self.assertEqual(sr.parse_etime("20:03:55"), 72235.0)
        self.assertEqual(sr.parse_etime("4-01:00:00"), 4 * 86400 + 3600.0)

    def test_local_port_extraction(self) -> None:
        self.assertEqual(sr.local_port("http://localhost:5226/login?x=1"), 5226)
        self.assertEqual(sr.local_port("http://127.0.0.1:5230/"), 5230)
        self.assertEqual(sr.local_port("https://localhost/"), 443)
        self.assertIsNone(sr.local_port("https://shop-hq.example/"))
        self.assertIsNone(sr.local_port("about:blank"))
        self.assertIsNone(sr.local_port("chrome-extension://abc/background.js"))

    def test_docker_timestamps(self) -> None:
        self.assertIsNotNone(sr.parse_docker_time("2026-09-11T13:56:48.292255717Z"))
        self.assertIsNone(sr.parse_docker_time("0001-01-01T00:00:00Z"))
        self.assertIsNone(sr.parse_docker_time(""))

    def test_credentials_never_reach_a_log_line(self) -> None:
        secret = "sk-ant-0000deadbeef0000"  # pragma: allowlist secret (fabricated)
        out = sr.safe_cmd(f"node server.js --token {secret}")
        self.assertNotIn(secret, out)

    def test_name_value_bindings_flags_and_url_userinfo_are_blanked(self) -> None:
        out = sr.redact(f"npx wrangler pages dev {SECRET_ARGV} --db postgres://admin:fakepw-five@db/x")
        for fake in (*SECRET_FAKES, "fakepw-five"):
            self.assertNotIn(fake, out)
        self.assertIn("A_KEY=REDACTED", out)
        self.assertIn("--key REDACTED", out)
        self.assertIn("postgres://REDACTED@db/x", out)


class RedactionParityTests(unittest.TestCase):
    """Two copies, one rule. The hooks are installed as individual file
    symlinks into ~/.claude/hooks and ~/.codex/hooks and none imports a
    sibling, so a shared module would need its own install step on every
    machine, and a missing one would crash a SessionEnd hook. This test is what
    keeps the copies from drifting instead."""

    CORPUS = (
        f"npx wrangler pages dev {SECRET_ARGV}",
        "node context7-mcp --api-key ctx7sk-0000dead-beef",  # pragma: allowlist secret (fabricated)
        "server --token fakeval-seven --password=fakeval-eight",
        "psql postgres://admin:fakepw-five@db.local:5432/app",
        "zsh -c export CODEX_TRANSCRIPT=/x/y.jsonl FOO=bar; vite dev",
        "workerd serve --socket-addr=entry=127.0.0.1:8773 --control-fd=3 -",
        "mcp-remote https://example.com/sse?token=fakeval-six",
        "node --author someone --keyframes 3 server.js",
        "redis-server --redis-url redis://:fakepw-a@h:6379",
        "git clone https://fakepat-b@gitlab.com/x.git",
        "psql postgres://u:fake@pw-c@db.local/x",
        "tool --pass fakepw-d --pw fakepw-e",
        "mcp-remote https://h/sse -H Authorization: Bearer fakeval-f",
        "open https://example.com/a@b",
        "plain command with no secrets at all",
    )

    def test_both_reapers_redact_identically(self) -> None:
        for cmd in self.CORPUS:
            with self.subTest(cmd=cmd):
                self.assertEqual(sr.redact(cmd), cr.redact(cmd))


class PortProbeTests(unittest.TestCase):
    def test_a_listening_port_reads_listening(self) -> None:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        try:
            self.assertTrue(sr.port_listening("127.0.0.1", s.getsockname()[1]))
        finally:
            s.close()

    def test_a_closed_port_reads_not_listening(self) -> None:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertIs(sr.port_listening("127.0.0.1", port), False)


# --- repo fixture: dev servers and stacks -----------------------------------


class _RepoFixture(unittest.TestCase):
    """A real git repo with real linked worktrees and real session locks."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.log = Path(self.tmp.name) / "session-reaper.log"
        self.git("init", "--initial-branch=main", str(self.root))
        self.git("config", "user.name", "Session Test", cwd=self.root)
        self.git("config", "user.email", "session@example.invalid", cwd=self.root)
        (self.root / "tracked.txt").write_text("base\n", encoding="utf-8")
        self.git("add", "tracked.txt", cwd=self.root)
        self.git("commit", "-m", "base", cwd=self.root)
        self.common = Path(
            self.git("rev-parse", "--absolute-git-dir", cwd=self.root)
        )
        self.locks = self.common / sr.LOCK_DIRNAME
        self.addCleanup(self._restore)
        self._saved = (sr.snapshot_processes, sr.process_cwds, sr.docker, sr.LOG_PATH)
        sr.LOG_PATH = self.log

    def _restore(self) -> None:
        sr.snapshot_processes, sr.process_cwds, sr.docker, sr.LOG_PATH = self._saved

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=CHILD_TIMEOUT_SECONDS,
        ).stdout.strip()

    def add_worktree(self, name: str) -> Path:
        wt = self.root / ".worktrees" / name
        wt.parent.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-b", name, str(wt), "main", cwd=self.root)
        return Path(os.path.realpath(wt))

    def add_lock(self, cwd: Path) -> None:
        self.locks.mkdir(parents=True, exist_ok=True)
        (self.locks / f"{cwd.name}.json").write_text(
            json.dumps({"cwd": str(cwd)}), encoding="utf-8"
        )

    def set_project_id(self, where: Path, project: str) -> None:
        (where / "supabase").mkdir(parents=True, exist_ok=True)
        (where / "supabase" / "config.toml").write_text(
            f'project_id = "{project}"\n', encoding="utf-8"
        )

    def stub_processes(self, procs: dict[int, dict], cwds: dict[int, str]) -> None:
        sr.snapshot_processes = lambda: procs
        sr.process_cwds = lambda pids: {p: cwds[p] for p in pids if p in cwds}

    def plan_dev(self) -> tuple[list[dict], list[dict]]:
        return sr.plan_dev_servers(str(self.root), str(self.common))

    def plan_stacks(self, sweep: bool = True) -> tuple[list[dict], list[dict]]:
        """Defaults to sweep: most of these tests exercise a gate OTHER than
        scope, and hook mode's declaration requirement would mask it. The two
        scope tests pass sweep=False explicitly."""
        return sr.plan_stacks(str(self.root), str(self.common), sweep=sweep)


class DevServerPlanTests(_RepoFixture):
    ORPHAN_TREE = {1: proc(0, "/sbin/launchd")}

    def _orphan_server(self, wt: Path, age: float = 7200.0) -> dict:
        procs = dict(self.ORPHAN_TREE)
        procs[300] = proc(1, f"node {wt}/node_modules/.bin/vite dev --port 5198", age)
        return procs

    def test_plan_rows_carry_redacted_commands_for_root_and_descendants(self) -> None:
        """Every reap log line and report line reads row["command"] or a tree
        entry's "command", so redaction here covers both outputs."""
        wt = self.add_worktree("stale")
        procs = dict(self.ORPHAN_TREE)
        procs[300] = proc(1, f"node {SECRET_ARGV} {wt}/node_modules/.bin/vite dev --port 5198")
        procs[301] = proc(300, f"node {SECRET_ARGV} {wt}/node_modules/esbuild/bin/esbuild --service")
        self.stub_processes(procs, {300: str(wt), 301: str(wt)})
        kill, _keep = self.plan_dev()
        self.assertEqual([r["pid"] for r in kill], [300])
        self.assertEqual([t["pid"] for t in kill[0]["tree"]], [301])
        for text in (kill[0]["command"], kill[0]["tree"][0]["command"]):
            for fake in SECRET_FAKES:
                self.assertNotIn(fake, text)

    def test_orphaned_lockless_worktree_server_is_planned_for_kill(self) -> None:
        wt = self.add_worktree("stale")
        self.stub_processes(self._orphan_server(wt), {300: str(wt)})
        kill, _keep = self.plan_dev()
        self.assertEqual([r["pid"] for r in kill], [300])

    def test_a_live_session_lock_on_that_worktree_keeps_it(self) -> None:
        wt = self.add_worktree("busy")
        self.add_lock(wt)
        self.stub_processes(self._orphan_server(wt), {300: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "live_session_lock")

    def test_a_live_ancestor_keeps_a_server_whose_worktree_has_no_lock(self) -> None:
        """The correction to the brief, measured on this machine.

        A session in worktree A starts a dev server in worktree B. B has no
        lock, so the specified gate (linked worktree + no live lock + >1h)
        SIGTERMs a server whose owner is alive. Only the ancestor walk sees it.
        """
        owner = self.add_worktree("owner")
        served = self.add_worktree("served")
        self.add_lock(owner)
        procs = {
            1: proc(0, "/sbin/launchd"),
            88: proc(1, "/Applications/Claude.app/Contents/MacOS/Claude"),
            300: proc(88, f"node {served}/node_modules/.bin/vite dev --port 5213"),
        }
        self.stub_processes(procs, {300: str(served)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "ancestor_live_client")

    def test_terminal_login_shell_server_is_kept(self) -> None:
        """Before this safeguard, this table reached pid 1 as `orphan`."""
        wt = self.add_worktree("human-terminal")
        procs = {
            1: proc(0, "/sbin/launchd"),
            20: proc(1, "Terminal"),
            21: proc(20, "login -fp user"),
            22: proc(21, "-zsh"),
            300: proc(22, f"node {wt}/node_modules/.bin/vite dev --port 5213"),
        }
        self.stub_processes(procs, {300: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "ancestor_non_launcher_ancestor")

    def test_tmux_editor_and_sshd_ancestors_keep_servers(self) -> None:
        for name, ancestor in (
            ("tmux", "tmux: server"),
            ("node-supervisor", "node /srv/my-supervisor.js"),
            ("bun-supervisor", "bun run /srv/supervisor.ts"),
            ("vscode", "/Applications/Visual Studio Code.app/Contents/MacOS/Electron"),
            ("sshd", "sshd: user@ttys001"),
        ):
            with self.subTest(name=name):
                wt = self.add_worktree(name)
                procs = {
                    1: proc(0, "/sbin/launchd"),
                    20: proc(1, ancestor),
                    300: proc(20, f"node {wt}/node_modules/.bin/vite dev --port 5213"),
                }
                self.stub_processes(procs, {300: str(wt)})
                kill, keep = self.plan_dev()
                self.assertEqual(kill, [])
                self.assertEqual(keep[0]["reason"], "ancestor_non_launcher_ancestor")

    def test_launcher_chain_reparented_to_pid_one_is_planned_for_kill(self) -> None:
        wt = self.add_worktree("launcher-leak")
        procs = {
            1: proc(0, "/sbin/launchd"),
            20: proc(1, "node /opt/homebrew/lib/node_modules/npm/bin/npx-cli.js vite dev"),
            21: proc(20, "/bin/zsh -lc vite dev --port 5213"),
            300: proc(21, f"node {wt}/node_modules/.bin/vite dev --port 5213"),
        }
        self.stub_processes(procs, {20: str(wt)})
        kill, _keep = self.plan_dev()
        self.assertEqual([row["pid"] for row in kill], [20])

    def test_controlling_terminal_keeps_a_server(self) -> None:
        wt = self.add_worktree("tty")
        procs = self._orphan_server(wt)
        procs[300]["tty"] = "ttys001"
        self.stub_processes(procs, {300: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "controlling_terminal")

    def test_keep_running_file_keeps_a_server(self) -> None:
        wt = self.add_worktree("keep-running")
        (wt / ".keep-running").touch()
        self.stub_processes(self._orphan_server(wt), {300: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "keep_running_file")

    def test_the_main_checkout_is_never_killed(self) -> None:
        procs = dict(self.ORPHAN_TREE)
        procs[300] = proc(1, f"node {self.root}/node_modules/.bin/vite dev --port 5173")
        self.stub_processes(procs, {300: str(os.path.realpath(self.root))})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "not_in_a_linked_worktree")

    def test_a_server_younger_than_the_idle_gate_is_kept(self) -> None:
        wt = self.add_worktree("fresh")
        self.stub_processes(self._orphan_server(wt, age=60.0), {300: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertIn("younger_than", keep[0]["reason"])

    def test_an_unresolvable_cwd_is_kept(self) -> None:
        wt = self.add_worktree("opaque")
        self.stub_processes(self._orphan_server(wt), {})  # lsof said nothing
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "cwd_unresolved")

    def test_an_unreadable_session_lock_skips_the_whole_action(self) -> None:
        wt = self.add_worktree("stale")
        self.locks.mkdir(parents=True, exist_ok=True)
        (self.locks / "corrupt.json").write_text("{not json", encoding="utf-8")
        self.stub_processes(self._orphan_server(wt), {300: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "session_locks_unreadable")

    def test_a_stale_lock_does_not_protect_a_worktree(self) -> None:
        wt = self.add_worktree("abandoned")
        self.add_lock(wt)
        old = time.time() - sr.STALE_SECONDS - 60
        os.utime(self.locks / f"{wt.name}.json", (old, old))
        self.stub_processes(self._orphan_server(wt), {300: str(wt)})
        kill, _keep = self.plan_dev()
        self.assertEqual([r["pid"] for r in kill], [300])

    def test_ps_failure_skips_the_whole_action(self) -> None:
        self.add_worktree("stale")
        sr.snapshot_processes = lambda: None
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "ps_enumeration_failed")

    WRANGLER_WT = "codex/release-ready-20260921"

    def _wrangler_tree(self, wt: Path, age: float = 2 * 86400 + 14 * 3600) -> dict:
        """The 2026-09-24 tv-app tree: wrangler (PPID 1) -> node cli.js ->
        two workerd runtimes (the older one at ~95% CPU and 888 MB) and an
        esbuild service. The worktree is a `codex/…` branch, which is what
        made the native binaries read as a client on the first dry run."""
        procs = dict(self.ORPHAN_TREE)
        procs[22907] = proc(
            1,
            f"node {wt}/node_modules/wrangler/bin/wrangler.js pages dev "
            "/private/tmp/out --port 8773 --ip 127.0.0.1",
            age, rss_kb=3408,
        )
        procs[22910] = proc(
            22907,
            f"/opt/homebrew/Cellar/node/26.0.0/bin/node --no-warnings "
            f"{wt}/node_modules/wrangler/wrangler-dist/cli.js pages dev "
            "/private/tmp/out --port 8773 --ip 127.0.0.1",
            age, rss_kb=1472,
        )
        procs[22916] = proc(
            22910,
            f"{wt}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd serve "
            "--binary --experimental --socket-addr=entry=127.0.0.1:8773 --control-fd=3 -",
            age, rss_kb=909088,
        )
        procs[21860] = proc(
            22910,
            f"{wt}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd serve "
            "--binary --socket-addr=entry=127.0.0.1:0",
            86400 + 13 * 3600, rss_kb=8320,
        )
        procs[22911] = proc(
            22910,
            f"{wt}/node_modules/@esbuild/darwin-arm64/bin/esbuild --service=0.25.0 --ping",
            age, rss_kb=3072,
        )
        return procs

    def test_an_orphaned_wrangler_tree_is_planned_as_one_root_with_its_descendants(self) -> None:
        """The incident: PPID 1, no lock, 2.5 days old — and `report` said
        `dev servers to SIGTERM (0)` and `keeping (0)`."""
        wt = self.add_worktree(self.WRANGLER_WT)
        procs = self._wrangler_tree(wt)
        self.stub_processes(procs, {p: str(wt) for p in procs if p != 1})
        kill, keep = self.plan_dev()
        self.assertEqual([r["pid"] for r in kill], [22907])
        self.assertEqual(keep, [], "descendants are part of the root's row, not rows")
        row = kill[0]
        self.assertEqual(row["kind"], "wrangler pages dev")
        self.assertEqual(row["worktree"], str(wt))
        self.assertEqual({s["pid"] for s in row["tree"]}, {22910, 22916, 21860, 22911})
        self.assertEqual(row["tree"][0]["pid"], 22910, "parents before children")
        self.assertEqual(row["tree_rss_kb"], 1472 + 909088 + 8320 + 3072)

    def test_a_kept_root_keeps_its_descendants_with_it_and_reports_them_once(self) -> None:
        wt = self.add_worktree(self.WRANGLER_WT)
        procs = self._wrangler_tree(wt, age=60.0)
        self.stub_processes(procs, {p: str(wt) for p in procs if p != 1})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual([r["pid"] for r in keep], [22907])
        self.assertIn("younger_than", keep[0]["reason"])
        self.assertEqual(len(keep[0]["tree"]), 4)

    def test_a_workerd_that_outlived_its_wrangler_is_its_own_root(self) -> None:
        wt = self.add_worktree(self.WRANGLER_WT)  # a `codex/` branch, on purpose
        procs = dict(self.ORPHAN_TREE)
        procs[22916] = proc(
            1,
            f"{wt}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd serve "
            "--binary --socket-addr=entry=127.0.0.1:8773",
            rss_kb=909088,
        )
        self.stub_processes(procs, {22916: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual([r["pid"] for r in kill], [22916])
        self.assertEqual(kill[0]["kind"], "workerd serve")
        self.assertEqual(kill[0]["tree"], [])

    def test_a_descendant_that_is_a_live_client_keeps_the_whole_tree(self) -> None:
        """No dev server spawns an agent — which is why this must fail closed:
        a subtree is killed on its root's evidence alone."""
        wt = self.add_worktree("odd")
        procs = self._orphan_server(wt)
        procs[301] = proc(300, "/Applications/Claude.app/Contents/MacOS/Claude")
        self.stub_processes(procs, {300: str(wt)})
        kill, keep = self.plan_dev()
        self.assertEqual(kill, [])
        self.assertEqual(keep[0]["reason"], "descendant_live_client")

    def test_the_preview_helpers_http_server_is_planned_for_kill(self) -> None:
        wt = self.add_worktree("chooser-answers")
        procs = dict(self.ORPHAN_TREE)
        procs[73882] = proc(
            1,
            "/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/"
            "Versions/3.14/Resources/Python.app/Contents/MacOS/Python "
            f"-m http.server 8765 -d {wt}",
            5 * 3600,
        )
        self.stub_processes(procs, {73882: str(wt)})
        kill, _keep = self.plan_dev()
        self.assertEqual([r["pid"] for r in kill], [73882])
        self.assertEqual(kill[0]["kind"], "http.server")


class StackPlanTests(_RepoFixture):
    DAY = 86400

    def stub_docker(self, names: list[str], started: dict[str, float],
                    record: list | None = None) -> None:
        def fake(args: list[str], timeout: float, clip: bool = True):
            if args[0] == "ps":
                return "\n".join(names) + "\n"
            if args[0] == "inspect":
                out = []
                for n in args[2:]:
                    if n in started:
                        stamp = time.strftime(
                            "%Y-%m-%dT%H:%M:%S", time.gmtime(started[n])
                        ) + ".0Z"
                        out.append(f"/{n}|{stamp}|{stamp}")
                return "\n".join(out) + "\n"
            if args[0] == "stop":
                if record is not None:
                    record.append(list(args))
                return "stopped\n"
            return ""
        sr.docker = fake

    def _stack(self, project: str) -> list[str]:
        return [f"supabase_{svc}_{project}" for svc in ("db", "kong", "analytics")]

    def test_unclaimed_stack_running_over_the_gate_is_planned_for_stop(self) -> None:
        self.set_project_id(self.root, "main-proj")
        names = self._stack("orphan-proj")
        self.stub_docker(names, {"supabase_db_orphan-proj": time.time() - 4 * self.DAY})
        stop, _keep = self.plan_stacks()
        self.assertEqual([r["project"] for r in stop], ["orphan-proj"])
        self.assertCountEqual(stop[0]["containers"], names)

    def test_the_main_checkouts_project_is_exempt(self) -> None:
        self.set_project_id(self.root, "main-proj")
        self.stub_docker(
            self._stack("main-proj"),
            {"supabase_db_main-proj": time.time() - 4 * self.DAY},
        )
        stop, keep = self.plan_stacks()
        self.assertEqual(stop, [])
        self.assertEqual(keep[0]["reason"], "claimed_by_live_session_or_main")

    def test_a_project_claimed_by_a_live_session_worktree_is_kept(self) -> None:
        self.set_project_id(self.root, "main-proj")
        wt = self.add_worktree("busy")
        self.set_project_id(wt, "wave-proj")
        self.add_lock(wt)
        self.stub_docker(
            self._stack("wave-proj"),
            {"supabase_db_wave-proj": time.time() - 4 * self.DAY},
        )
        stop, keep = self.plan_stacks()
        self.assertEqual(stop, [])
        self.assertEqual(keep[0]["reason"], "claimed_by_live_session_or_main")

    def test_the_same_project_is_reaped_once_its_worktree_has_no_live_session(self) -> None:
        self.set_project_id(self.root, "main-proj")
        wt = self.add_worktree("idle")
        self.set_project_id(wt, "wave-proj")  # no lock written
        self.stub_docker(
            self._stack("wave-proj"),
            {"supabase_db_wave-proj": time.time() - 4 * self.DAY},
        )
        # sweep=False: hook mode, and the worktree DECLARES wave-proj, so this
        # is the one stack shape the unattended hook is entitled to stop.
        stop, _keep = self.plan_stacks(sweep=False)
        self.assertEqual([r["project"] for r in stop], ["wave-proj"])
        self.assertTrue(wt.exists())

    def test_a_stack_started_under_the_gate_is_kept(self) -> None:
        self.set_project_id(self.root, "main-proj")
        self.stub_docker(
            self._stack("fresh-proj"),
            {"supabase_db_fresh-proj": time.time() - 3600},
        )
        stop, keep = self.plan_stacks()
        self.assertEqual(stop, [])
        self.assertIn("running_less_than", keep[0]["reason"])

    def test_an_unknown_uptime_is_kept(self) -> None:
        self.set_project_id(self.root, "main-proj")
        self.stub_docker(self._stack("mystery-proj"), {})
        stop, keep = self.plan_stacks()
        self.assertEqual(stop, [])
        self.assertEqual(keep[0]["reason"], "uptime_unknown")

    def test_docker_unavailable_skips_the_whole_action(self) -> None:
        sr.docker = lambda args, timeout, clip=True: None
        stop, keep = self.plan_stacks()
        self.assertEqual(stop, [])
        self.assertEqual(keep[0]["reason"], "docker_unavailable")

    def test_a_repo_with_no_supabase_never_stops_another_repos_stack(self) -> None:
        """The blocking scope bug. `docker ps` is machine-wide while the locks
        and worktrees are this repo's, so an unqualified rule let a SessionEnd
        in blog or dotfiles stop shop-hq's database."""
        # This fixture repo declares no project_id anywhere.
        self.stub_docker(
            self._stack("someone-elses-project"),
            {"supabase_db_someone-elses-project": time.time() - 4 * self.DAY},
        )
        stop, keep = self.plan_stacks(sweep=False)
        self.assertEqual(stop, [])
        self.assertEqual(keep[0]["reason"], "not_declared_by_this_repo")

    def test_reap_now_sweeps_what_the_hook_leaves_alone(self) -> None:
        """The operator-present path reaches a stack whose creating worktree has
        since been reset — measured, `shop-checkout-journey-20260910` is in no
        config.toml on disk."""
        self.stub_docker(
            self._stack("orphaned-by-a-reset"),
            {"supabase_db_orphaned-by-a-reset": time.time() - 4 * self.DAY},
        )
        stop, _keep = sr.plan_stacks(str(self.root), str(self.common), sweep=True)
        self.assertEqual([r["project"] for r in stop], ["orphaned-by-a-reset"])

    def test_sweep_still_never_touches_a_claimed_stack(self) -> None:
        self.set_project_id(self.root, "main-proj")
        self.stub_docker(
            self._stack("main-proj"),
            {"supabase_db_main-proj": time.time() - 4 * self.DAY},
        )
        stop, keep = sr.plan_stacks(str(self.root), str(self.common), sweep=True)
        self.assertEqual(stop, [])
        self.assertEqual(keep[0]["reason"], "claimed_by_live_session_or_main")

    def test_a_short_project_id_does_not_steal_a_longer_ones_containers(self) -> None:
        """"hq" is a suffix of "supabase_db_shop-hq". Longest project wins."""
        self.set_project_id(self.root, "main-proj")
        names = self._stack("shop-hq") + self._stack("hq")
        old = time.time() - 4 * self.DAY
        self.stub_docker(
            names, {"supabase_db_shop-hq": old, "supabase_db_hq": old}
        )
        stop, _keep = self.plan_stacks()
        by_project = {r["project"]: r["containers"] for r in stop}
        self.assertCountEqual(by_project["shop-hq"], self._stack("shop-hq"))
        self.assertCountEqual(by_project["hq"], self._stack("hq"))



class FakeDocker:
    """A docker_status stand-in holding real container state.

    db_polls_to_exit: how many state reads after its stop signal before the
    database reads as exited (None = it never exits). stop_times_out: the
    `docker stop` call times out (the daemon stalled) but, as on 2026-09-25,
    the services it named did stop. inspect_fails: every state read times out.
    """

    def __init__(self, names, db_polls_to_exit=0, stop_times_out=False,
                 inspect_fails=False, stop_signal="SIGINT"):
        self.running = {n: True for n in names}
        self.calls: list[list[str]] = []
        self.db_polls_to_exit = db_polls_to_exit
        self.db_signalled = False
        self.stop_times_out = stop_times_out
        self.inspect_fails = inspect_fails
        self.stop_signal = stop_signal

    def __call__(self, args, timeout, clip=True):
        self.calls.append(list(args))
        if args[0] == "stop":
            for n in args[3:]:
                self.running[n] = False
            return ("timeout", "") if self.stop_times_out else ("ok", "\n".join(args[3:]))
        if args[0] == "kill":
            self.db_signalled = True
            return "ok", args[-1]
        if args[0] == "inspect":
            if self.inspect_fails:
                return "timeout", ""
            if self.db_signalled and self.db_polls_to_exit is not None:
                if self.db_polls_to_exit <= 0:
                    for n in self.running:
                        if n.startswith(sr.DB_CONTAINER_PREFIX):
                            self.running[n] = False
                self.db_polls_to_exit -= 1
            out = []
            for n in args[3:]:
                if n in self.running:
                    sig = self.stop_signal if n.startswith(sr.DB_CONTAINER_PREFIX) else ""
                    out.append(f"/{n}|{str(self.running[n]).lower()}|{sig}")
            return "ok", "\n".join(out)
        return "error", ""


class StackStopTests(unittest.TestCase):
    STACK = ["supabase_db_x", "supabase_kong_x", "supabase_analytics_x"]

    def setUp(self) -> None:
        saved = (sr.docker_status, sr.DB_STOP_WAIT_SECONDS, sr._DEADLINE_ON)
        self.addCleanup(lambda: setattr(sr, "docker_status", saved[0]))
        self.addCleanup(lambda: setattr(sr, "DB_STOP_WAIT_SECONDS", saved[1]))
        self.addCleanup(lambda: setattr(sr, "_DEADLINE_ON", saved[2]))
        sr.DB_STOP_WAIT_SECONDS = 2.0
        sr._DEADLINE_ON = False

    def stop(self, fake: FakeDocker) -> dict:
        sr.docker_status = fake
        return sr.stop_stack(list(self.STACK))

    def test_the_database_is_never_in_docker_stop_and_never_force_killed(self) -> None:
        """2026-09-25: `docker stop -t 3` force-killed Postgres and stalled
        Docker Desktop for two minutes."""
        fake = FakeDocker(self.STACK)
        res = self.stop(fake)
        stops = [c for c in fake.calls if c[0] == "stop"]
        kills = [c for c in fake.calls if c[0] == "kill"]
        self.assertEqual(len(stops), 1)
        self.assertNotIn("supabase_db_x", stops[0])
        self.assertEqual(kills, [["kill", "--signal", "SIGINT", "supabase_db_x"]])
        self.assertFalse(any("SIGKILL" in c or "KILL" in c for c in fake.calls))
        self.assertFalse(any(c[0] in ("rm", "volume") or "-v" in c for c in fake.calls))
        self.assertEqual(res["running"], [])
        self.assertCountEqual(res["stopped"], self.STACK)

    def test_the_database_goes_last_after_its_clients(self) -> None:
        fake = FakeDocker(self.STACK)
        self.stop(fake)
        verbs = [c[0] for c in fake.calls]
        self.assertLess(verbs.index("stop"), verbs.index("kill"))

    def test_the_databases_own_stop_signal_is_used(self) -> None:
        fake = FakeDocker(self.STACK, stop_signal="SIGQUIT")
        self.stop(fake)
        self.assertIn(["kill", "--signal", "SIGQUIT", "supabase_db_x"], fake.calls)

    def test_a_slow_database_shutdown_is_waited_for(self) -> None:
        res = self.stop(FakeDocker(self.STACK, db_polls_to_exit=2))
        self.assertEqual(res["running"], [])

    def test_a_database_that_does_not_exit_is_reported_not_escalated(self) -> None:
        sr.DB_STOP_WAIT_SECONDS = 0.6
        fake = FakeDocker(self.STACK, db_polls_to_exit=None)
        res = self.stop(fake)
        self.assertEqual(res["running"], ["supabase_db_x"])
        self.assertCountEqual(res["stopped"], ["supabase_kong_x", "supabase_analytics_x"])
        self.assertEqual(sum(1 for c in fake.calls if c[0] == "kill"), 1)
        self.assertFalse(any(c[0] == "stop" and "supabase_db_x" in c for c in fake.calls))

    def test_a_timed_out_stop_marks_docker_stalled_and_leaves_the_database_alone(self) -> None:
        fake = FakeDocker(self.STACK, stop_times_out=True)
        res = self.stop(fake)
        self.assertTrue(res["stalled"])
        self.assertTrue(res["unverified"])
        self.assertFalse(any(c[0] == "kill" for c in fake.calls))

    def test_unreadable_state_claims_only_what_the_stop_call_confirmed(self) -> None:
        """The services' `docker stop` exited 0, which confirms them; the
        database's state could not be read, so it is not claimed."""
        res = self.stop(FakeDocker(self.STACK, inspect_fails=True))
        self.assertTrue(res["unverified"])
        self.assertCountEqual(res["stopped"], ["supabase_kong_x", "supabase_analytics_x"])
        self.assertEqual(res["running"], ["supabase_db_x"])

    def test_a_state_read_that_times_out_after_the_signal_is_a_stall(self) -> None:
        """Review of b9e9aaf: services stop, the database is signalled, then
        the daemon stalls in cleanup and the next inspect times out."""
        fake = FakeDocker(self.STACK)

        def stall_after_kill(args, timeout, clip=True):
            if args[0] == "inspect" and fake.db_signalled:
                return "timeout", ""
            return fake(args, timeout, clip)

        sr.docker_status = stall_after_kill
        res = sr.stop_stack(list(self.STACK))
        self.assertTrue(res["stalled"])
        self.assertTrue(res["unverified"])

    def test_a_timeout_on_a_budget_shrunk_window_is_budget_not_a_stall(self) -> None:
        """Review of b9e9aaf: a 1s inspect was being logged as docker
        unresponsive. Only a call that had its full window can say that."""
        sr._DEADLINE_ON = True
        saved = sr.budget_left
        self.addCleanup(lambda: setattr(sr, "budget_left", saved))
        sr.budget_left = lambda: 4.0          # inspect window 4s, cap 10s
        fake = FakeDocker(self.STACK)

        def slow_inspect(args, timeout, clip=True):
            if args[0] == "inspect":
                return "timeout", ""
            return fake(args, timeout, clip)

        sr.docker_status = slow_inspect
        res = sr.stop_stack(list(self.STACK))
        self.assertFalse(res["stalled"])
        self.assertTrue(res["budget"])
        self.assertFalse(any(c[0] == "kill" for c in fake.calls))

    def test_services_stopped_before_the_budget_ran_out_still_count(self) -> None:
        """Review of d362a9e: the services' stop succeeded, then the budget
        ran out before the database; that progress must survive the return."""
        fake = FakeDocker(self.STACK)
        sr.docker_status = fake
        saved = sr.docker_bounded
        self.addCleanup(lambda: setattr(sr, "docker_bounded", saved))
        sr.docker_bounded = lambda args, cap: ("budget", "")
        res = sr.stop_stack(list(self.STACK))
        self.assertTrue(res["budget"])
        self.assertCountEqual(res["stopped"], ["supabase_kong_x", "supabase_analytics_x"])
        self.assertEqual(res["running"], ["supabase_db_x"])

    def test_a_database_still_shutting_down_at_the_budget_is_incomplete(self) -> None:
        """Review of d48558c: with a budget that really shrinks, the last
        state read must still fit, so a slow database reads as still
        running rather than as the budget running out."""
        sr._DEADLINE_ON = True
        saved = sr.budget_left
        self.addCleanup(lambda: setattr(sr, "budget_left", saved))
        deadline = time.time() + 3.6            # wait clipped to about 1.6s
        sr.budget_left = lambda: deadline - time.time()
        res = self.stop(FakeDocker(self.STACK, db_polls_to_exit=None))
        self.assertFalse(res["budget"])
        self.assertFalse(res["unverified"])
        self.assertEqual(res["running"], ["supabase_db_x"])

    def test_too_little_budget_is_not_even_attempted(self) -> None:
        sr._DEADLINE_ON = True
        saved = sr.budget_left
        self.addCleanup(lambda: setattr(sr, "budget_left", saved))
        sr.budget_left = lambda: 1.0
        fake = FakeDocker(self.STACK)
        res = self.stop(fake)
        self.assertTrue(res["budget"])
        self.assertFalse(any(c[0] in ("inspect", "kill") for c in fake.calls))

    def test_the_hook_budget_clips_the_database_wait(self) -> None:
        sr._DEADLINE_ON = True
        sr.DB_STOP_WAIT_SECONDS = 30.0
        saved = sr.budget_left
        self.addCleanup(lambda: setattr(sr, "budget_left", saved))
        sr.budget_left = lambda: 3.0          # wait clipped to 1s
        started = time.time()
        res = self.stop(FakeDocker(self.STACK, db_polls_to_exit=None))
        self.assertLess(time.time() - started, 5.0)
        self.assertEqual(res["running"], ["supabase_db_x"])


# --- CDP tabs ----------------------------------------------------------------


class _FakeCDP:
    """A loopback stand-in for the browser's DevTools endpoint."""

    def __init__(self, targets: list[dict]) -> None:
        self.targets = targets
        self.closed: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/json":
                    body = json.dumps(outer.targets).encode()
                elif self.path.startswith("/json/close/"):
                    outer.closed.append(self.path.rsplit("/", 1)[-1])
                    body = b"Target is closing"
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class TabPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_url = sr.CDP_URL
        self.addCleanup(lambda: setattr(sr, "CDP_URL", self._saved_url))

    def _serve(self, targets: list[dict]) -> _FakeCDP:
        cdp = _FakeCDP(targets)
        self.addCleanup(cdp.stop)
        sr.CDP_URL = cdp.url
        return cdp

    @staticmethod
    def _dead_port() -> int:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def _live_port(self) -> int:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        self.addCleanup(s.close)
        return s.getsockname()[1]

    def test_tabs_on_a_dead_local_port_are_planned_for_close(self) -> None:
        dead = self._dead_port()
        self._serve([
            {"id": "A", "type": "page", "url": f"http://localhost:{dead}/one"},
            {"id": "B", "type": "page", "url": f"http://127.0.0.1:{dead}/two"},
            {"id": "C", "type": "page", "url": "https://shop-hq.example/"},
        ])
        close, _keep = sr.plan_tabs()
        self.assertCountEqual([r["id"] for r in close], ["A", "B"])

    def test_a_tab_on_a_listening_port_is_kept(self) -> None:
        self._serve([
            {"id": "A", "type": "page", "url": f"http://127.0.0.1:{self._live_port()}/"},
            {"id": "B", "type": "page", "url": "about:blank"},
        ])
        close, keep = sr.plan_tabs()
        self.assertEqual(close, [])
        self.assertIn("port_listening", [r["reason"] for r in keep])

    def test_non_page_targets_are_never_touched(self) -> None:
        dead = self._dead_port()
        self._serve([
            {"id": "SW", "type": "service_worker", "url": f"http://localhost:{dead}/sw"},
            {"id": "UI", "type": "browser_ui", "url": "chrome://omnibox-popup.top-chrome/"},
            {"id": "P", "type": "page", "url": "about:blank"},
        ])
        close, _keep = sr.plan_tabs()
        self.assertEqual(close, [])

    def test_the_last_remaining_page_is_never_closed(self) -> None:
        """Chrome exits with its last tab, and ending the browser is the one
        thing this action must never do — the profile holds real logins."""
        dead = self._dead_port()
        self._serve([
            {"id": "A", "type": "page", "url": f"http://localhost:{dead}/one"},
        ])
        close, keep = sr.plan_tabs()
        self.assertEqual(close, [])
        self.assertEqual(keep[0]["reason"], "last_remaining_page")

    def test_one_of_two_dead_tabs_still_closes(self) -> None:
        dead = self._dead_port()
        self._serve([
            {"id": "A", "type": "page", "url": f"http://localhost:{dead}/one"},
            {"id": "B", "type": "page", "url": f"http://localhost:{dead}/two"},
        ])
        close, _keep = sr.plan_tabs()
        self.assertEqual(len(close), 1)

    def test_closing_actually_hits_the_cdp_close_endpoint(self) -> None:
        dead = self._dead_port()
        cdp = self._serve([
            {"id": "A", "type": "page", "url": f"http://localhost:{dead}/one"},
            {"id": "B", "type": "page", "url": "about:blank"},
        ])
        close, _keep = sr.plan_tabs()
        self.assertTrue(sr.close_tab(str(close[0]["id"])))
        self.assertEqual(cdp.closed, ["A"])

    def test_a_silent_cdp_endpoint_skips_the_action(self) -> None:
        sr.CDP_URL = f"http://127.0.0.1:{self._dead_port()}"
        close, keep = sr.plan_tabs()
        self.assertEqual(close, [])
        self.assertEqual(keep[0]["reason"], "cdp_not_answering")


class TabUrlRedactionTests(unittest.TestCase):
    """redact_url() keeps a tab URL readable enough to act on — scheme, host,
    port, path — and blanks everything that can carry a credential."""

    def test_query_values_and_the_fragment_are_blanked(self) -> None:
        self.assertEqual(
            sr.redact_url(f"http://127.0.0.1:5230{TAB_CALLBACK}"),
            "http://127.0.0.1:5230/cb?code=REDACTED&state=REDACTED#REDACTED",
        )

    def test_a_bare_query_segment_is_a_value_not_a_key(self) -> None:
        self.assertEqual(
            sr.redact_url(f"http://localhost:5173{TAB_MAGIC_BARE}"),
            "http://localhost:5173/verify?REDACTED",
        )

    def test_a_credential_shaped_key_is_blanked_too(self) -> None:
        out = sr.redact_url("http://localhost:5173/x?sk-ant-fakekey-6=1&a=2")  # pragma: allowlist secret (fabricated)
        self.assertNotIn("fakekey-6", out)
        self.assertIn("a=REDACTED", out)

    def test_userinfo_is_dropped_and_ipv6_brackets_survive(self) -> None:
        self.assertEqual(
            sr.redact_url("http://u:fakepw-7@[::1]:8080/app"),
            "http://[::1]:8080/app",
        )

    def test_a_credential_in_the_path_is_redacted(self) -> None:
        out = sr.redact_url("http://localhost:3000/hook/ghp_fakepat8/x")  # pragma: allowlist secret (fabricated)
        self.assertNotIn("fakepat8", out)
        self.assertTrue(out.startswith("http://localhost:3000/hook/"))

    def test_a_token_shaped_path_segment_is_blanked(self) -> None:
        """Reset, invite and magic-link flows put the secret in the path."""
        cases = {
            "https://app.example.com/reset/MQ/c3k2ab-fakereset1-9f8e7d6c/":
                "https://app.example.com/reset/MQ/REDACTED/",
            "http://localhost:5173/invite/0f8b1c2a-3d4e-4f50-9a6b-7c8d9e0f1a2b":
                "http://localhost:5173/invite/REDACTED",
            "http://localhost:5173/magic/eyJhbGciOiJIUzI1NiJ9.fakejwt2.sig":
                "http://localhost:5173/magic/REDACTED",
        }
        for url, want in cases.items():
            self.assertEqual(sr.redact_url(url), want)

    def test_userinfo_nested_in_the_path_is_blanked(self) -> None:
        """Splitting the path into segments must not break the userinfo rule:
        `://` and `user:pass@` land in different segments."""
        for url in ("http://localhost:3000/proxy/http://bob:fakepw-3@db/x",
                    "http://localhost:3000/connect/bob:fakepw-4@db/x",
                    "http://localhost:3000/p/postgres://admin:fakepw-5@h"):
            self.assertNotIn("fakepw-", sr.redact_url(url), url)

    def test_ordinary_route_segments_stay_readable(self) -> None:
        for url in ("http://localhost:5173/auth/callback",
                    "http://localhost:5173/admin/tournaments/2026-10-07/brackets",
                    "devtools://devtools/bundled/inspector.html"):
            self.assertEqual(sr.redact_url(url), url)

    def test_browser_internal_pages_stay_readable(self) -> None:
        self.assertEqual(sr.redact_url("about:blank"), "about:blank")
        self.assertEqual(sr.redact_url("chrome://newtab/"), "chrome://newtab/")

    def test_data_and_javascript_payloads_are_blanked(self) -> None:
        self.assertEqual(sr.redact_url("data:text/html,<b>fakedata-9</b>"), "data:REDACTED")
        self.assertEqual(sr.redact_url("javascript:alert('fakejs-0')"), "javascript:REDACTED")

    def test_a_url_that_will_not_parse_fails_closed(self) -> None:
        out = sr.redact_url("http://127.0.0.1:99999999/x?y=fakeport-1")
        self.assertNotIn("fakeport-1", out)
        self.assertEqual(out, "REDACTED-URL")

    def test_plan_rows_carry_only_redacted_urls(self) -> None:
        dead = TabPlanTests._dead_port()
        cdp = _FakeCDP([
            {"id": "A", "type": "page", "url": f"http://127.0.0.1:{dead}{TAB_CALLBACK}"},
            {"id": "B", "type": "page", "url": f"http://localhost:{dead}{TAB_MAGIC_BARE}"},
            {"id": "C", "type": "page", "url": TAB_EXTERNAL},
        ])
        self.addCleanup(cdp.stop)
        saved = sr.CDP_URL
        self.addCleanup(lambda: setattr(sr, "CDP_URL", saved))
        sr.CDP_URL = cdp.url
        close, keep = sr.plan_tabs()
        # Decisions still read the raw URL: both dead tabs close, the external
        # one is kept as not local.
        self.assertCountEqual([r["id"] for r in close], ["A", "B"])
        self.assertEqual([r["reason"] for r in keep], ["not_a_local_url"])
        rendered = json.dumps(close + keep)
        for fake in TAB_FAKES:
            self.assertNotIn(fake, rendered)


class SharedBrowserPortTests(unittest.TestCase):
    """The browser's port is read from browse-tool's state files, never recalled.

    2026-09-21: the constant said 9339, the browser was on 9222, and the tab
    action skipped as cdp_not_answering with nothing to flag it.
    """

    def _state(self, d: str, port: int, profile: str, started: int) -> None:
        with open(os.path.join(d, f"browse-tool-state-{port}.json"), "w", encoding="utf-8") as fh:
            json.dump({"pid": 1, "port": port, "profileName": profile, "started": started}, fh)

    def test_reads_the_shared_profiles_port(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self._state(d, 9223, "other", 300)
            self._state(d, 9444, "shared", 100)
            self.assertEqual(sr.shared_browser_port(d), 9444)

    def test_newest_shared_record_wins(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self._state(d, 9339, "shared", 100)
            self._state(d, 9222, "shared", 200)
            self.assertEqual(sr.shared_browser_port(d), 9222)

    def test_no_record_or_a_corrupt_one_falls_back_to_browse_tools_default(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sr.shared_browser_port(d), sr.BROWSE_DEFAULT_PORT)
            with open(os.path.join(d, "browse-tool-state-9555.json"), "w", encoding="utf-8") as fh:
                fh.write("{not json")
            self.assertEqual(sr.shared_browser_port(d), sr.BROWSE_DEFAULT_PORT)


class ActionSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = os.environ.get("SESSION_REAPER_ACTIONS")
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        if self._saved is None:
            os.environ.pop("SESSION_REAPER_ACTIONS", None)
        else:
            os.environ["SESSION_REAPER_ACTIONS"] = self._saved

    def test_unset_means_every_action(self) -> None:
        os.environ.pop("SESSION_REAPER_ACTIONS", None)
        self.assertEqual(sr.selected_actions(), sr.ALL_ACTIONS)

    def test_empty_means_no_action_not_every_action(self) -> None:
        """`if not raw` collapsed these two, so the obvious way to write "do
        nothing" turned everything on."""
        os.environ["SESSION_REAPER_ACTIONS"] = ""
        self.assertEqual(sr.selected_actions(), ())

    def test_a_subset_selects_only_those(self) -> None:
        os.environ["SESSION_REAPER_ACTIONS"] = "tabs, stacks"
        self.assertEqual(sr.selected_actions(), ("tabs", "stacks"))


# --- real CLI: throttle, off switch, reap-now, stdin -------------------------


def _write_fake(tmp: Path, name: str, body: str) -> None:
    script = tmp / name
    script.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


class CliTests(_RepoFixture):
    """Real subprocess runs of the real CLI, with ps/lsof/docker faked on PATH."""

    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        self.wt = self.add_worktree("stale")
        _write_fake(self.bin, "ps", (
            'echo "1 0 10:00:00 5000 /sbin/launchd"\n'
            f'echo "300 1 20:00:00 70000 node {self.wt}/node_modules/.bin/vite dev --port 5198"'
        ))
        _write_fake(self.bin, "lsof", f'echo "p300"; echo "fcwd"; echo "n{self.wt}"')
        _write_fake(self.bin, "docker", "exit 1")
        self.cdp = _FakeCDP([])
        self.addCleanup(self.cdp.stop)

    def run_cli(self, *args: str, extra: dict | None = None,
                stdin=subprocess.DEVNULL) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["PATH"] = f"{self.bin}:{env['PATH']}"
        env["SESSION_REAPER_LOG"] = str(self.log)
        env["SESSION_REAPER_CDP_URL"] = self.cdp.url
        # `dev` only: the fake docker exits non-zero, which the stack action
        # correctly reads as "docker unavailable" — tested above, noise here.
        env["SESSION_REAPER_ACTIONS"] = "dev"
        if extra:
            env.update(extra)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.root, capture_output=True, text=True, env=env,
            stdin=stdin, timeout=CHILD_TIMEOUT_SECONDS,
        )

    def test_report_names_the_orphan_and_never_signals_it(self) -> None:
        r = self.run_cli("report", str(self.root))
        self.assertEqual(r.returncode, 0)
        self.assertIn("pid=300", r.stdout)
        self.assertIn("dev servers to SIGTERM (1)", r.stdout)
        self.assertFalse(self.log.exists(), "report must not write the reap log")

    def test_report_only_uses_hook_gates_without_signalling_or_stamping(self) -> None:
        self.isolate_in_process()
        row = {
            "pid": 300, "age_s": 7200.0, "rss_kb": 1000,
            "command": "node vite dev", "worktree": str(self.wt), "tree": [],
        }
        saved = (sr.plan_dev_servers, sr.plan_tabs, sr.plan_stacks, sr.kill_pid,
                 sr.close_tab, sr.stop_stack, sr.docker)
        called: list[str] = []
        sr.plan_dev_servers = lambda cwd, cd: ([row], [])
        sr.plan_tabs = lambda: ([{"id": "tab", "port": 5198, "url": "http://localhost:5198"}], [])
        sr.plan_stacks = lambda *args, **kwargs: ([{"project": "demo", "containers": ["supabase_db_demo"]}], [])
        sr.kill_pid = lambda pid: called.append("kill") or True
        sr.close_tab = lambda target: called.append("close") or True
        sr.stop_stack = lambda containers: called.append("stop") or {}
        sr.docker = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("docker"))
        try:
            sr.cmd_reap({"cwd": str(self.root)}, report_only=True)
        finally:
            (sr.plan_dev_servers, sr.plan_tabs, sr.plan_stacks, sr.kill_pid,
             sr.close_tab, sr.stop_stack, sr.docker) = saved
        text = self.log.read_text(encoding="utf-8")
        self.assertEqual(called, [])
        self.assertIn("would stop dev_server pid=300", text)
        self.assertIn("would close_tab", text)
        self.assertIn("would stop_stack project=demo", text)
        self.assertFalse((self.locks / sr.STAMP_FILENAME).exists())

    def test_mistyped_reap_flag_is_report_only(self) -> None:
        r = self.run_cli("reap", "--repot-only")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would stop dev_server pid=300", self.log.read_text(encoding="utf-8"))
        self.assertFalse((self.locks / sr.STAMP_FILENAME).exists())

    def test_report_never_prints_argv_secrets_for_a_root_or_its_tree(self) -> None:
        """The secrets sit BEFORE the worktree path on purpose: safe_cmd caps a
        line at 120 characters and the temp-dir worktree path is long, so a
        secret placed after it would be cut off and this test would pass
        against code that does not redact at all."""
        _write_fake(self.bin, "ps", (
            'echo "1 0 10:00:00 5000 /sbin/launchd"\n'
            f'echo "300 1 20:00:00 70000 node {SECRET_ARGV} {self.wt}/node_modules/.bin/vite dev"\n'
            f'echo "301 300 20:00:00 9000 node {SECRET_ARGV} {self.wt}/node_modules/esbuild/bin/esbuild"'
        ))
        _write_fake(self.bin, "lsof", (
            f'echo "p300"; echo "fcwd"; echo "n{self.wt}"; '
            f'echo "p301"; echo "fcwd"; echo "n{self.wt}"'
        ))
        r = self.run_cli("report", str(self.root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pid=300", r.stdout, "the row must print for this to test anything")
        self.assertIn("pid=301", r.stdout, "the tree line must print for this to test anything")
        for fake in SECRET_FAKES:
            self.assertNotIn(fake, r.stdout)
            self.assertNotIn(fake, r.stderr)

    def test_report_lists_a_wrangler_tree_under_its_root(self) -> None:
        """The 2026-09-24 chain through the real CLI: wrangler.js (PPID 1) ->
        node cli.js -> workerd, no lock on the worktree. Before the fix this
        printed `dev servers to SIGTERM (0)` and `keeping (0)`."""
        wt = self.add_worktree("codex/release-ready-20260921")
        _write_fake(self.bin, "ps", (
            'echo "1 0 10:00:00 5000 /sbin/launchd"\n'
            f'echo "22907 1 62:28:25 3408 node {wt}/node_modules/wrangler/bin/wrangler.js'
            ' pages dev /private/tmp/out --port 8773 --ip 127.0.0.1"\n'
            f'echo "22910 22907 62:28:25 1472 /opt/homebrew/bin/node --no-warnings'
            f' {wt}/node_modules/wrangler/wrangler-dist/cli.js pages dev /private/tmp/out --port 8773"\n'
            f'echo "22916 22910 62:28:25 909088 {wt}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd'
            ' serve --binary --experimental --socket-addr=entry=127.0.0.1:8773 --control-fd=3 -"'
        ))
        _write_fake(self.bin, "lsof", f'echo "p22907"; echo "fcwd"; echo "n{wt}"')
        r = self.run_cli("report", str(self.root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dev servers to SIGTERM (1)", r.stdout)
        self.assertIn("pid=22907", r.stdout)
        self.assertIn("tree: 2 descendant(s), 889MB, signalled with the root", r.stdout)
        self.assertIn("pid=22910", r.stdout)
        self.assertIn("pid=22916", r.stdout)
        self.assertIn("keeping (0)", r.stdout)
        self.assertFalse(self.log.exists(), "report must not write the reap log")

    def test_the_off_switch_prevents_any_pass(self) -> None:
        r = self.run_cli("reap", extra={"SESSION_REAPER_OFF": "1"})
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_the_per_repo_guard_off_file_prevents_any_pass(self) -> None:
        self.locks.mkdir(parents=True, exist_ok=True)
        (self.locks / sr.OVERRIDE_FILENAME).touch()
        r = self.run_cli("reap")
        self.assertEqual(r.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_a_reap_stamps_the_repo_and_the_next_one_is_throttled(self) -> None:
        # SIGTERM to a pid this test does not own would be real. Point the fake
        # ps at a pid that cannot exist so the kill fails harmlessly, and assert
        # on the throttle, which is what this test is about.
        _write_fake(self.bin, "ps", 'echo "1 0 10:00:00 5000 /sbin/launchd"')
        self.run_cli("reap")
        stamp = self.locks / sr.STAMP_FILENAME
        self.assertTrue(stamp.exists())
        first = self.log.read_text(encoding="utf-8")
        self.run_cli("reap")
        self.assertEqual(self.log.read_text(encoding="utf-8"), first)

    def test_reap_now_ignores_the_throttle(self) -> None:
        _write_fake(self.bin, "ps", 'echo "1 0 10:00:00 5000 /sbin/launchd"')
        self.run_cli("reap")
        before = self.log.read_text(encoding="utf-8")
        self.run_cli("reap-now", str(self.root))
        after = self.log.read_text(encoding="utf-8")
        self.assertGreater(len(after), len(before))
        self.assertIn("reap-now", after)

    def isolate_in_process(self) -> None:
        """Point the two machine-global actions at nothing before calling
        cmd_reap() in-process.

        Without this the module defaults apply — sr.CDP_URL is the REAL browser
        and sr.docker shells out to the REAL daemon — so an in-process
        reap would act on the operator's live session. The gates happened to
        hold when this was first written (every stack was under the 24h gate and
        the only page target was about:blank), but a test that depends on the
        machine's state for its safety is not safe.
        """
        saved_url, saved_docker = sr.CDP_URL, sr.docker
        saved_running = sr.still_running
        self.addCleanup(lambda: setattr(sr, "CDP_URL", saved_url))
        self.addCleanup(lambda: setattr(sr, "docker", saved_docker))
        self.addCleanup(lambda: setattr(sr, "still_running", saved_running))
        sr.CDP_URL = self.cdp.url          # the fixture server, serving no targets
        sr.docker = lambda *a, **k: None   # reads as "docker unavailable"
        # Fixture pids (22907 …) are real pids on the machine this was written
        # on. The exit check must never read the real process table here.
        sr.still_running = phased(ALL_ALIVE, lambda pids: set())
        # The hook's 15s budget is measured from module import, and under
        # `discover` the other suites can spend longer than that before this
        # runs — cmd_reap then skips the dev action as past its deadline and
        # the test asserts on a pass that never happened. Measured: 2 to 6
        # of these failed per full run, never in isolation. Restart the clock.
        saved_started = sr._STARTED_AT
        self.addCleanup(lambda: setattr(sr, "_STARTED_AT", saved_started))
        sr._STARTED_AT = time.time()
        # cmd_reap(now=True) switches the budget off module-wide and nothing
        # switches it back; left alone it leaks into every later test.
        saved_deadline_on = sr._DEADLINE_ON
        self.addCleanup(lambda: setattr(sr, "_DEADLINE_ON", saved_deadline_on))
        sr._DEADLINE_ON = True

    def test_a_session_that_starts_while_planning_saves_its_dev_server(self) -> None:
        """The plan->kill gap is the wide window, so the lock set is re-read.

        Simulated by writing the lock only after plan_dev_servers has returned,
        which is exactly what a session starting mid-pass looks like."""
        self.isolate_in_process()
        wt = self.wt
        procs = {
            1: proc(0, "/sbin/launchd"),
            300: proc(1, f"node {wt}/node_modules/.bin/vite dev --port 5198"),
        }
        planned = []

        def plan_then_lock(cwd: str, cd: str):
            result = ([{"pid": 300, "age_s": 72000.0, "rss_kb": 70000,
                        "command": "node vite dev", "worktree": str(wt)}], [])
            self.add_lock(wt)  # a session arrives after the plan
            planned.append(True)
            return result

        saved_plan, saved_kill = sr.plan_dev_servers, sr.kill_pid
        killed: list[int] = []
        sr.plan_dev_servers = plan_then_lock
        sr.kill_pid = lambda pid: killed.append(pid) or True
        sr.snapshot_processes = lambda: procs
        try:
            sr.cmd_reap({"cwd": str(self.root)})
        finally:
            sr.plan_dev_servers, sr.kill_pid = saved_plan, saved_kill
        self.assertTrue(planned)
        self.assertEqual(killed, [])
        self.assertIn(
            "reason=session_started_while_planning",
            self.log.read_text(encoding="utf-8"),
        )

    def test_a_reap_signals_the_root_first_then_every_descendant(self) -> None:
        """Root first so wrangler's own teardown runs; then each descendant,
        because workerd does not die with its parent on its own."""
        self.isolate_in_process()
        wt = self.add_worktree("codex/release-ready-20260921")
        procs = {
            1: proc(0, "/sbin/launchd"),
            22907: proc(1, f"node {wt}/node_modules/wrangler/bin/wrangler.js pages dev ./out --port 8773", rss_kb=3408),
            22910: proc(22907, f"node --no-warnings {wt}/node_modules/wrangler/wrangler-dist/cli.js pages dev ./out --port 8773", rss_kb=1472),
            22916: proc(22910, f"{wt}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd serve --binary", rss_kb=909088),
        }
        self.stub_processes(procs, {22907: str(wt)})
        killed: list[int] = []
        saved_kill = sr.kill_pid
        sr.kill_pid = lambda pid: killed.append(pid) or True
        try:
            sr.cmd_reap({"cwd": str(self.root)})
        finally:
            sr.kill_pid = saved_kill
        self.assertEqual(killed, [22907, 22910, 22916])
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("sigterm_dev_server pid=22907", text)
        self.assertIn("sigterm_dev_server_child pid=22910 root=22907", text)
        self.assertIn("sigterm_dev_server_child pid=22916 root=22907", text)
        self.assertIn("dev_server_exited pid=22916 root=22907", text)
        self.assertIn(
            "dev_servers_signalled=1 dev_children_signalled=2 "
            "dev_exited=3 dev_survived=0 dev_rss_freed=892MB",
            text,
        )

    def _signal_wrangler_tree(self, running, before=ALL_ALIVE) -> str:
        """Run an in-process reap over the wrangler tree with signals stubbed
        and `still_running` answered by `running`; return the log."""
        self.isolate_in_process()
        wt = self.add_worktree("codex/release-ready-20260921")
        procs = {
            1: proc(0, "/sbin/launchd"),
            22907: proc(1, f"node {wt}/node_modules/wrangler/bin/wrangler.js pages dev ./out --port 8773", rss_kb=3408),
            22910: proc(22907, f"node --no-warnings {wt}/node_modules/wrangler/wrangler-dist/cli.js pages dev ./out --port 8773", rss_kb=1472),
            22911: proc(22910, f"{wt}/node_modules/@esbuild/darwin-arm64/bin/esbuild --service=0.25.0", rss_kb=15360),
            22916: proc(22910, f"{wt}/node_modules/@cloudflare/workerd-darwin-arm64/bin/workerd serve --binary", rss_kb=1203200),
        }
        self.stub_processes(procs, {22907: str(wt)})
        saved = (sr.kill_pid, sr.DEV_EXIT_GRACE_SECONDS)
        sr.kill_pid = lambda pid: True
        sr.DEV_EXIT_GRACE_SECONDS = 0.3
        sr.still_running = phased(before, running)
        try:
            sr.cmd_reap({"cwd": str(self.root)})
        finally:
            sr.kill_pid, sr.DEV_EXIT_GRACE_SECONDS = saved
        return self.log.read_text(encoding="utf-8")

    def test_a_process_that_ignores_sigterm_is_not_reported_as_freed(self) -> None:
        """The 2026-09-25 reap-now: the log said `killed_dev_server` and
        `dev_rss_freed=1204MB`; wrangler, its node child and the 1 GB workerd
        were all still running. Only esbuild actually exited."""
        text = self._signal_wrangler_tree(lambda pids: {22907, 22910, 22916} & set(pids))
        self.assertNotIn("killed_dev_server", text)
        self.assertIn("dev_server_survived_sigterm pid=22916 root=22907", text)
        self.assertIn("dev_server_survived_sigterm pid=22907 rss=", text)
        self.assertIn("dev_server_exited pid=22911 root=22907 rss=15MB", text)
        self.assertIn("dev_exited=1 dev_survived=3 dev_rss_freed=15MB", text)

    def test_the_exit_check_waits_out_a_slow_teardown(self) -> None:
        """A server that needs a moment to close its sockets counts as exited
        once it goes within the grace, not as a survivor on the first look."""
        calls = []

        def slow(pids):
            calls.append(1)
            return set(pids) if len(calls) < 2 else set()

        text = self._signal_wrangler_tree(slow)
        self.assertGreaterEqual(len(calls), 2)
        self.assertIn("dev_exited=4 dev_survived=0", text)

    def test_the_exit_wait_runs_after_tabs_and_stacks(self) -> None:
        """The commit review of cd77c14: waiting right after the signals let a
        server that ignores SIGTERM spend the budget the stack action needed,
        which then skipped without marking the run truncated."""
        order: list[str] = []
        saved = (sr.plan_tabs, sr.plan_stacks, sr.confirm_exits)
        self.addCleanup(lambda: setattr(sr, "plan_tabs", saved[0]))
        self.addCleanup(lambda: setattr(sr, "plan_stacks", saved[1]))
        self.addCleanup(lambda: setattr(sr, "confirm_exits", saved[2]))
        saved_env = os.environ.pop("SESSION_REAPER_ACTIONS", None)
        if saved_env is not None:
            self.addCleanup(lambda: os.environ.__setitem__("SESSION_REAPER_ACTIONS", saved_env))
        sr.plan_tabs = lambda: (order.append("tabs"), ([], []))[1]
        sr.plan_stacks = lambda *a, **k: (order.append("stacks"), ([], []))[1]
        sr.confirm_exits = lambda pids: (order.append("confirm"), (set(), False))[1]
        self._signal_wrangler_tree(lambda pids: set())
        self.assertEqual(order, ["tabs", "stacks", "confirm"])

    def _truncated_reap_over_two_trees(self, running, before=None) -> Path:
        """Signal the first of two orphaned servers, run out of budget before
        the second, answer the exit check with `running`; return the stamp."""
        self.isolate_in_process()
        a, b = self.add_worktree("first"), self.add_worktree("second")
        procs = {
            1: proc(0, "/sbin/launchd"),
            300: proc(1, f"node {a}/node_modules/.bin/vite dev --port 5198"),
            302: proc(300, "<defunct>", rss_kb=0),
            301: proc(1, f"node {b}/node_modules/.bin/vite dev --port 5199"),
        }
        self.stub_processes(procs, {300: str(a), 301: str(b)})
        killed: list[int] = []
        saved = (sr.kill_pid, sr.past_deadline, sr.budget_left, sr.still_running)
        sr.kill_pid = lambda pid: killed.append(pid) or True
        # Out of time after one kill, and out of budget with it: that is what
        # truncation means, and it is what clips the exit grace to zero. The
        # review of e21607d found the first version of this helper ran out of
        # time with the budget still full, so the grace was never cut short.
        sr.past_deadline = lambda: bool(killed)
        sr.budget_left = lambda: 0.0 if killed else 3600.0
        # 302 is a zombie child of 300 in every variant: already exited.
        before = before or (lambda pids: set(pids) - {302})
        sr.still_running = phased(before, running)
        try:
            sr.cmd_reap({"cwd": str(self.root)})
        finally:
            (sr.kill_pid, sr.past_deadline, sr.budget_left,
             sr.still_running) = saved
        text = self.log.read_text(encoding="utf-8")
        if running([300]):
            self.assertIn("dev_server_not_yet_exited pid=300", text)
        self.assertEqual(killed, [300])
        self.assertIn("TRUNCATED", self.log.read_text(encoding="utf-8"))
        return self.locks / sr.STAMP_FILENAME

    def test_a_truncated_run_whose_servers_ignored_sigterm_still_stamps(self) -> None:
        """Otherwise every later turn re-signals the same survivors."""
        stamp = self._truncated_reap_over_two_trees(lambda pids: set(pids))
        self.assertTrue(stamp.exists())

    def test_a_truncated_run_that_freed_a_server_leaves_the_repo_unstamped(self) -> None:
        stamp = self._truncated_reap_over_two_trees(lambda pids: set())
        self.assertFalse(stamp.exists())

    def test_a_zombie_from_an_earlier_pass_is_not_signalled_or_counted(self) -> None:
        """The second pass over the 2026-09-25 tree: esbuild (22911) is
        already <defunct> under the wrangler that ignored SIGTERM. Signalling
        it succeeds and the exit check reads it as gone, so without the
        pre-signal read it was a fresh "exit" on every pass."""
        survivors = lambda pids: {22907, 22910, 22916} & set(pids)
        text = self._signal_wrangler_tree(survivors, before=survivors)
        self.assertNotIn("sigterm_dev_server_child pid=22911", text)
        self.assertIn("dev_server_already_exited pid=22911 root=22907", text)
        self.assertIn("dev_exited=0 dev_survived=3 dev_rss_freed=0MB", text)

    def test_a_truncated_run_over_survivors_and_zombies_still_stamps(self) -> None:
        """Zombies must not count as progress, or the loop comes back."""
        stamp = self._truncated_reap_over_two_trees(
            lambda pids: {300} & set(pids), before=lambda pids: {300, 301} & set(pids),
        )
        self.assertTrue(stamp.exists())
        self.assertIn("dev_server_already_exited pid=302 root=300",
                      self.log.read_text(encoding="utf-8"))

    def _reap_stacks(self, fakes_by_project: dict, hook_mode: bool = False) -> str:
        """In-process reap over planned stacks, docker faked per project."""
        self.isolate_in_process()
        rows = [
            {"project": p, "containers": list(f.running), "uptime_s": 40 * 3600.0}
            for p, f in fakes_by_project.items()
        ]
        saved = (sr.plan_stacks, sr.docker_status, sr.DB_STOP_WAIT_SECONDS)
        self.addCleanup(lambda: setattr(sr, "plan_stacks", saved[0]))
        self.addCleanup(lambda: setattr(sr, "docker_status", saved[1]))
        self.addCleanup(lambda: setattr(sr, "DB_STOP_WAIT_SECONDS", saved[2]))
        sr.plan_stacks = lambda *a, **k: (rows, [])
        sr.DB_STOP_WAIT_SECONDS = 0.6

        def route(args, timeout, clip=True):
            for f in fakes_by_project.values():
                if any(a in f.running for a in args):
                    return f(args, timeout, clip)
            return "error", ""

        sr.docker_status = route
        # Stacks only. Leaving every action on ran the real dev-server scan
        # (ps + lsof over this machine), which under load spent the whole hook
        # budget and skipped the stack action this helper exists to test.
        saved_env = os.environ.get("SESSION_REAPER_ACTIONS")
        self.addCleanup(
            lambda: os.environ.pop("SESSION_REAPER_ACTIONS", None) if saved_env is None
            else os.environ.__setitem__("SESSION_REAPER_ACTIONS", saved_env)
        )
        os.environ["SESSION_REAPER_ACTIONS"] = "stacks"
        sr.cmd_reap({"cwd": str(self.root)}, now=not hook_mode)
        return self.log.read_text(encoding="utf-8")

    def _reap_stacks_hook_mode(self, fakes_by_project: dict) -> str:
        return self._reap_stacks(fakes_by_project, hook_mode=True)

    def test_a_stack_that_stops_is_logged_stopped(self) -> None:
        text = self._reap_stacks({"a": FakeDocker(["supabase_db_a", "supabase_kong_a"])})
        self.assertIn("stopped_stack project=a containers=2", text)
        self.assertIn("stacks_stopped=1 containers_stopped=2", text)

    def test_a_database_still_shutting_down_is_incomplete_not_failed(self) -> None:
        text = self._reap_stacks(
            {"a": FakeDocker(["supabase_db_a", "supabase_kong_a"], db_polls_to_exit=None)}
        )
        self.assertIn("stop_stack_incomplete project=a stopped=1 still_running=supabase_db_a", text)
        self.assertIn("stacks_stopped=0 containers_stopped=1", text)
        self.assertNotIn("stop_stack_failed", text)

    def test_running_out_of_budget_is_logged_as_that_not_as_docker(self) -> None:
        first = FakeDocker(["supabase_db_a", "supabase_kong_a"])
        second = FakeDocker(["supabase_db_b", "supabase_kong_b"])
        saved = sr.docker_bounded
        self.addCleanup(lambda: setattr(sr, "docker_bounded", saved))
        sr.docker_bounded = lambda args, cap: ("budget", "")
        text = self._reap_stacks({"a": first, "b": second})
        self.assertIn("stop_stack_unfinished project=a (hook budget ran out", text)
        self.assertNotIn("docker_unresponsive", text)
        self.assertEqual(second.calls, [])

    def test_a_budget_cut_pass_that_stopped_services_is_not_stamped(self) -> None:
        """So the next hook turn finishes the database, not one 6h later."""
        saved = sr.docker_bounded
        self.addCleanup(lambda: setattr(sr, "docker_bounded", saved))
        sr.docker_bounded = lambda args, cap: ("budget", "")
        text = self._reap_stacks_hook_mode(
            {"a": FakeDocker(["supabase_db_a", "supabase_kong_a", "supabase_rest_a"])}
        )
        self.assertIn("stop_stack_unfinished project=a", text)
        self.assertIn("containers_stopped=2", text)
        self.assertIn("TRUNCATED", text)
        self.assertFalse((self.locks / sr.STAMP_FILENAME).exists())

    def test_a_stalled_daemon_skips_the_remaining_stacks(self) -> None:
        """The second project's stop never reached the daemon on 2026-09-25;
        queueing behind a stall only adds a timeout per stack."""
        first = FakeDocker(["supabase_db_a", "supabase_kong_a"], stop_times_out=True)
        second = FakeDocker(["supabase_db_b", "supabase_kong_b"])
        text = self._reap_stacks({"a": first, "b": second})
        self.assertIn("stop_stack_unverified project=a", text)
        self.assertIn("docker_unresponsive project=a; skipping the remaining stacks", text)
        self.assertEqual(second.calls, [])

    def test_a_grace_clipped_by_the_hook_budget_is_reported_as_cut_short(self) -> None:
        """Near the hook deadline the grace clips toward zero."""
        saved = (sr._DEADLINE_ON, sr.budget_left, sr.still_running,
                 sr.DEV_EXIT_GRACE_SECONDS)
        try:
            sr._DEADLINE_ON = True
            sr.budget_left = lambda: 1.1        # grace 0.1s, below the default
            sr.DEV_EXIT_GRACE_SECONDS = 3.0
            sr.still_running = lambda pids: {22916}
            self.assertEqual(sr.confirm_exits([22916]), ({22916}, True))
            sr.budget_left = lambda: 3600.0     # full grace available
            sr.DEV_EXIT_GRACE_SECONDS = 0.3
            self.assertEqual(sr.confirm_exits([22916]), ({22916}, False))
        finally:
            (sr._DEADLINE_ON, sr.budget_left, sr.still_running,
             sr.DEV_EXIT_GRACE_SECONDS) = saved

    def test_a_process_left_by_a_cut_short_grace_is_not_yet_exited(self) -> None:
        """Still in teardown is not the same as survived SIGTERM."""
        saved = sr.confirm_exits
        self.addCleanup(lambda: setattr(sr, "confirm_exits", saved))
        sr.confirm_exits = lambda pids: ({22916}, True)
        text = self._signal_wrangler_tree(lambda pids: set())
        self.assertIn("dev_server_not_yet_exited pid=22916 root=22907", text)
        self.assertNotIn("dev_server_survived_sigterm", text)
        self.assertIn("dev_exited=3 dev_survived=0 dev_not_yet_exited=1", text)

    def test_an_exit_check_that_cannot_read_ps_frees_nothing(self) -> None:
        text = self._signal_wrangler_tree(lambda pids: None)
        self.assertIn("dev_server_exit_unverified pid=22916 root=22907", text)
        self.assertIn("dev_exited=0 dev_survived=0 dev_unverified=4 dev_rss_freed=0MB", text)

    def test_a_failing_action_is_logged_and_never_fails_the_hook(self) -> None:
        self.isolate_in_process()
        saved = sr.plan_dev_servers

        def boom(cwd: str, cd: str):
            raise RuntimeError("synthetic")

        sr.plan_dev_servers = boom
        try:
            sr.cmd_reap({"cwd": str(self.root)})
        finally:
            sr.plan_dev_servers = saved
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("dev action failed: RuntimeError: synthetic", text)
        self.assertIn("dev_servers_signalled=0", text)  # the summary line still lands

    def test_an_open_stdin_that_never_closes_does_not_hang_the_hook(self) -> None:
        """The 56087f7 hang, from the other side: the reaper reads its payload
        from stdin, and an inherited pipe nobody closes must time out rather
        than park the process forever."""
        read_fd, write_fd = os.pipe()
        try:
            started = time.time()
            proc_handle = subprocess.Popen(
                [sys.executable, str(SCRIPT), "reap"],
                cwd=self.root, stdin=read_fd,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                # No actions at all: this test is about the stdin bound, and a
                # run that signals nothing cannot reach a pid it does not own.
                env={**os.environ, "SESSION_REAPER_LOG": str(self.log),
                     "SESSION_REAPER_ACTIONS": "", "PATH": f"{self.bin}:{os.environ['PATH']}"},
            )
            proc_handle.communicate(timeout=CHILD_TIMEOUT_SECONDS)
            self.assertEqual(proc_handle.returncode, 0)
            self.assertLess(time.time() - started, 30)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def _serve_secret_tabs(self) -> int:
        """Two tabs on one dead port plus one external tab. Two dead tabs, not
        one: with the external page present neither is the last page, so both
        close and both reach the reap log."""
        dead = TabPlanTests._dead_port()
        self.cdp.targets = [
            {"id": "A", "type": "page", "url": f"http://127.0.0.1:{dead}{TAB_CALLBACK}"},
            {"id": "B", "type": "page", "url": f"http://localhost:{dead}{TAB_MAGIC_BARE}"},
            {"id": "C", "type": "page", "url": TAB_EXTERNAL},
        ]
        return dead

    def test_report_never_prints_tab_url_secrets(self) -> None:
        dead = self._serve_secret_tabs()
        r = self.run_cli("report", str(self.root), extra={"SESSION_REAPER_ACTIONS": "tabs"})
        self.assertEqual(r.returncode, 0, r.stderr)
        # The rows must print for the absence checks to mean anything.
        self.assertIn("browser tabs to close (2)", r.stdout)
        self.assertIn(f"http://127.0.0.1:{dead}/cb?", r.stdout)
        self.assertIn("https://accounts.example.com/magic?", r.stdout)
        for fake in TAB_FAKES:
            self.assertNotIn(fake, r.stdout)
            self.assertNotIn(fake, r.stderr)
        self.assertEqual(self.cdp.closed, [], "report must never close a tab")

    def test_the_reap_log_never_records_tab_url_secrets(self) -> None:
        self._serve_secret_tabs()
        r = self.run_cli("reap", extra={"SESSION_REAPER_ACTIONS": "tabs"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertCountEqual(self.cdp.closed, ["A", "B"])
        text = self.log.read_text(encoding="utf-8")
        self.assertEqual(text.count("closed_tab "), 2, text)
        for fake in TAB_FAKES:
            self.assertNotIn(fake, text)
            self.assertNotIn(fake, r.stdout)
            self.assertNotIn(fake, r.stderr)


if __name__ == "__main__":
    unittest.main()
