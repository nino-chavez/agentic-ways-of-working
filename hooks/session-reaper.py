#!/usr/bin/env python3
"""Session reaper — mechanical backstop for agent resource accumulation.

Third sibling to worktree-reaper.py (stale worktrees and their build output)
and connector-reaper.py (orphaned MCP connector processes). Those two cover
what an ended agent session leaves on DISK and in its CONNECTOR tree. This one
covers what it leaves RUNNING: dev servers, browser tabs, and database stacks.

Measured 2026-09-11 in ~/Workspace/dev/apps/shop-hq — the case this exists to
catch, all of it left by sessions that had already ended:

  dev servers   Seven `vite dev` processes started from .worktrees/wave/*,
                running 13-22 hours at 0% CPU. None of their worktrees had a
                live session lock.
  browser tabs  The shared browse-tool Chrome (profile `shared`; CDP port read from
                browse-tool's state file)
                held 211 page targets across 232 processes and 18.6 GB RSS.
                52 pointed at a preview server on localhost:8846 that no
                longer listened, 17 at 127.0.0.1:5230, 6 at localhost:5199.
                Closing all but the live ones took it to 4.4 GB / 33 procs.
  supabase      Five local stacks (docker `supabase_<svc>_<project-id>`);
                three up four days with no worktree session using them. Their
                analytics containers alone held 1.4 GB and burned 8-16% CPU
                each. `docker stop` per container freed ~2 GB.

Three independent actions, each separately gated and separately dry-runnable:

  1. dev servers — SIGTERM a dev-server process TREE — `vite [dev|preview]`,
     `next dev|start`, `astro dev|preview`, `wrangler [pages] dev` and its
     `workerd serve` runtime child, `vinext dev|start`, `python -m
     http.server` — whose root is BOTH orphaned by process tree AND sitting
     in a linked worktree with no live session lock, older than
     DEV_SERVER_IDLE_HOURS. The root is signalled first, then every
     descendant in the snapshot (see dev_server_trees()). An orphan reaches
     pid 1 through server launchers only. A terminal, interactive shell,
     editor, tmux, sshd, process manager, or unknown ancestor keeps it. A
     controlling terminal also keeps it. `.keep-running` at a worktree root
     opts out without process inspection. `nohup vite &` after its terminal
     closes looks like a leak, so use that file for the intentional case.
  2. browser tabs — close page targets whose URL points at a local port that
     is not listening. Over CDP, one target at a time. The browser process is
     never signalled and the profile directory is never touched (that profile
     holds the operator's logins, and browse-profile-guard.py protects it).
     Tab URLs print through redact_url(): query values, token-shaped path
     segments, fragment and userinfo are blanked before `report` output or
     the reap log (a path token under 16 characters is not caught).
  3. supabase stacks — stop every container of a local stack whose project
     id no live session claims, running longer than STACK_IDLE_HOURS. The
     database last, by its own stop signal and never force-killed; success
     read from container state, not from docker's exit (see stop_stack()).
     Never `docker rm`, never a volume, never `supabase stop --no-backup`.

WHY BOTH LIVENESS GATES ON ACTION 1, which is a correction to the brief this
was built from. The specified gate was "cwd is a linked worktree with no live
session lock". That gate alone kills live work. Measured while building this,
in the same repo: pid 71900 `vite dev --port 5213` had cwd
.worktrees/fix/captain-lookup-paginate — a worktree with NO lock — while the
session that started it was alive in .claude/worktrees/keen-dijkstra-63c4f3
and owned the process four ancestors up. A session in worktree A routinely
starts a server in worktree B, and a lock on the worktree cannot see that.
The ancestor walk (borrowed from connector-reaper.py) is what keeps it. Both
signals must independently say "free"; the orphan walk is load-bearing, not
belt and braces.

Safety posture, matching worktree-reaper.py: every gate FAILS CLOSED. ps
fails, lsof cannot resolve a cwd, a session lock will not parse, a port check
errors instead of refusing, docker will not answer — each means "in use", and
nothing is touched. "Could not tell" is never "free".

Off switches: SESSION_REAPER_OFF=1; the per-repo .guard-off file worktree-guard
and worktree-reaper already honour (<git-common-dir>/.claude-sessions/.guard-off);
or SESSION_REAPER_ACTIONS to run a subset (e.g. "dev,tabs").

Modes (argv[1]):
  reap     — hook mode: throttled per repo, budgeted, silent, exits 0 always.
             `reap --report-only`, or SESSION_REAPER_MODE=report, uses the
             same gates and writes what it would stop to the log without
             signalling, closing tabs, stopping containers, or stamping.
  reap-now — hand-run: the same gates and the same actions, no throttle and no
             wall-clock budget. Mirrors worktree-reaper's reap-now, for the
             pass a 15s hook window cannot fit. Optional argv[2] names the repo.
  report   — dry run: prints what it WOULD do and, as importantly, what it is
             KEEPING and why. Never kills, never closes, never stops.

Wiring (this repo installs only the Claude half, like worktree-reaper):
  Claude Code : SessionEnd -> python3 ~/.claude/hooks/session-reaper.py reap
                installed by install.sh, timeout 30s.
  Codex       : Stop       -> python3 ~/.codex/hooks/session-reaper.py reap
                declared in the CONSUMING dotfiles repo at
                files/home/.codex/hooks.json. Codex hook config is a single
                user-level file rather than something install.sh's ensure()
                can compose, so this repo does not write it. Its timeout is
                20s — the tightest budget this hook runs under, and therefore
                the one DEADLINE_SECONDS is derived from.

Pure stdlib. Log: ~/.claude/logs/session-reaper.log
"""
from __future__ import annotations

import errno
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

# --- tunables (env-overridable) ----------------------------------------------

DEV_SERVER_IDLE_HOURS = float(
    os.environ.get("SESSION_REAPER_DEV_IDLE_HOURS", "1")
)
STACK_IDLE_HOURS = float(os.environ.get("SESSION_REAPER_STACK_IDLE_HOURS", "24"))
# How long to wait after SIGTERM before reading who actually exited. Clipped to
# the remaining budget in hook mode; see confirm_exits().
DEV_EXIT_GRACE_SECONDS = float(
    os.environ.get("SESSION_REAPER_DEV_EXIT_GRACE", "3")
)
THROTTLE_HOURS = float(os.environ.get("SESSION_REAPER_THROTTLE_HOURS", "6"))

# Wall-clock budget. The binding constraint is the TIGHTEST harness timeout
# this hook runs under — Codex's `Stop` at 20s — not Claude's SessionEnd, the
# same derivation worktree-reaper.py documents. Every subprocess timeout is
# clipped to what is left (see clipped()), so total wall clock stays under
# DEADLINE_SECONDS + startup, i.e. 15 + ~1 < 20.
#
# Unlike worktree-reaper, the headroom here is genuinely comfortable rather
# than nominal, because nothing in this file walks a filesystem tree. Measured
# on this machine: `lsof -w -a -d cwd -p <pids>` 0.03s, `docker inspect` on two
# containers 0.02s, one `ps -Aww` ~0.05s, one CDP `GET /json` a few ms.
#
# The ONE genuine cost is `docker stop`, whose default SIGTERM grace is 10s PER
# CONTAINER and a supabase project has ~9 of them. So every container of a
# project goes in ONE call with an explicit short grace (DOCKER_STOP_GRACE),
# and the call is gated on having its whole cap in hand rather than clipped —
# worktree-reaper's REMOVE_TIMEOUT reasoning. Being cut short there is benign
# (some containers stay up; the next pass finishes) but overrunning the harness
# timeout is not.
DEADLINE_SECONDS = float(os.environ.get("SESSION_REAPER_DEADLINE_SECONDS", "15"))
PS_TIMEOUT = 10
LSOF_TIMEOUT = 10
DOCKER_TIMEOUT = 10
DOCKER_STOP_TIMEOUT = 10
DOCKER_STOP_GRACE = int(os.environ.get("SESSION_REAPER_DOCKER_STOP_GRACE", "3"))
# How long to wait for a stack's database to exit on its own stop signal.
# Never followed by a forced kill; clipped to the budget in hook mode, where
# a database still shutting down is reported and verified on a later pass.
DB_STOP_WAIT_SECONDS = float(os.environ.get("SESSION_REAPER_DB_STOP_WAIT", "30"))
CDP_TIMEOUT = float(os.environ.get("SESSION_REAPER_CDP_TIMEOUT", "3"))
PORT_PROBE_TIMEOUT = float(os.environ.get("SESSION_REAPER_PORT_TIMEOUT", "0.4"))
# The stdin payload is the one blocking read clipped() does not cover, because
# it is not a subprocess. See read_payload(), and worktree-reaper.py's much
# longer note on the hang this bound exists to break.
STDIN_PAYLOAD_TIMEOUT = float(os.environ.get("SESSION_REAPER_STDIN_TIMEOUT", "2"))

_STARTED_AT = time.time()
# report and reap-now run from a shell, not under a harness, so they have no
# budget to respect — and a truncated dry run silently under-reports what a
# live reap would do, which is the operator's only verification surface.
_DEADLINE_ON = True

# The agent browser. Overridable so the tests can point action 2 at a local
# http.server fixture and never touch the real browser.
#
# The port is read, not remembered. browse-tool records each browser it starts in
# $TMPDIR/browse-tool-state-<port>.json, and the shared profile runs on whatever
# port browse-start was last given. This constant used to be 9339; on 2026-09-21
# the browser was on 9222 and nothing listened on 9339, so action 2 reported
# cdp_not_answering, the same answer as "no browser running", and reaped nothing.
BROWSE_DEFAULT_PORT = 9222  # browse-tool lib/state.js DEFAULT_PORT
BROWSE_PROFILE = "shared"


def shared_browser_port(state_dir: str | None = None) -> int:
    """Port of the browse-tool Chrome on the shared profile, newest record first."""
    import glob
    import tempfile
    state_dir = state_dir or tempfile.gettempdir()
    found: list[tuple[float, int]] = []
    for f in glob.glob(os.path.join(state_dir, "browse-tool-state-*.json")):
        try:
            with open(f, encoding="utf-8") as fh:
                rec = json.load(fh)
            if rec.get("profileName") == BROWSE_PROFILE and isinstance(rec.get("port"), int):
                found.append((float(rec.get("started") or 0), rec["port"]))
        except Exception:
            continue
    return max(found)[1] if found else BROWSE_DEFAULT_PORT


CDP_URL = (os.environ.get("SESSION_REAPER_CDP_URL")
           or f"http://127.0.0.1:{shared_browser_port()}").rstrip("/")

# Mirrors worktree-guard.py / worktree-reaper.py so all three agree on what
# "live" means. Copied rather than imported: these files are hyphenated and so
# are not importable by name, and a hook that dies when a sibling is missing is
# worse than a hook that carries twenty duplicated lines.
STALE_SECONDS = 15 * 60
LOCK_DIRNAME = ".claude-sessions"
OVERRIDE_FILENAME = ".guard-off"
STAMP_FILENAME = ".last-session-reap"

ALL_ACTIONS = ("dev", "tabs", "stacks")

# What a dev server looks like in argv. Two parts, both required (dev_server_kind):
#
#   1. argv[0]'s basename is a JS runtime or package runner (DEV_SERVER_LAUNCHERS),
#      a tool below run as a native binary, or a python (PYTHON_ARGV0_RE). A
#      `/bin/zsh -c '... npx vite dev --port 5213 ...'` wrapper carries the same
#      words, and so does the `ps | grep` that goes looking for one. A reaper
#      that SIGTERMs a shell for mentioning a dev server is a bug that shows up
#      once, expensively.
#   2. Some token names a tool in DEV_SERVER_TOOLS — by basename (`vite`,
#      `wrangler.js`, `workerd`) or by its package directory
#      (`node_modules/wrangler/wrangler-dist/cli.js`) — and the positional
#      tokens right after it spell one of that tool's SERVER subcommands.
#
# This used to be a substring list, ("vite dev", "next dev", "astro dev",
# "wrangler dev"), AND-ed with an argv[0] set — and "wrangler dev" in that list
# never matched anything wrangler actually runs as. Measured 2026-09-24 in
# apps/tv-app: pid 22907 `node .../node_modules/wrangler/bin/wrangler.js
# pages dev ... --port 8773`, PPID 1, up 2 days 14 hours, with its workerd
# child (pid 22916, argv0 `workerd`, outside the argv[0] set) at ~95% CPU and
# 888 MB the whole time. `report` listed it neither to kill nor to keep: the
# `.js` suffix broke the substring, the `pages` subcommand broke it again, and
# the runtime child was never a candidate at all. Same defect, unmeasured until
# then: `node .../vite/bin/vite.js dev`, and a bare `vite`, which IS the dev
# server (fleet package.json: `"dev": "vite"`).
DEV_SERVER_LAUNCHERS = {"node", "npm", "npx", "pnpm", "yarn", "bun"}
ORPHAN_LAUNCHERS = DEV_SERVER_LAUNCHERS | {"corepack", "env"}
JS_RUNTIMES = {"node", "bun"}
PACKAGE_MANAGER_SCRIPT_RE = re.compile(r"(^|/)(npm|npx|pnpm|pnpx|yarn|yarnpkg|corepack)(-cli)?(\.c?js)?$")
SHELL_LAUNCHERS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
PYTHON_ARGV0_RE = re.compile(r"^python(\d+(\.\d+)?)?$", re.IGNORECASE)

# tool -> the positional subcommands that mean "a long-running local server".
# "" is the bare invocation: only vite is a server with no subcommand; a bare
# `wrangler` or `next` prints help and exits. Build and deploy subcommands are
# deliberately absent — a stuck `vite build` is not this reaper's contract.
#
# Fleet survey 2026-09-24, package.json dev/preview/start scripts under
# ~/Workspace/dev: `vite dev` 17, `vite preview` 18, `vite` 1, `next dev` 6,
# `next start` 6, `vinext dev` 5, `vinext start` 5, `wrangler dev` 4.
# `svelte-kit` is NOT here on purpose: SvelteKit 2's CLI is `svelte-kit sync`
# only and its dev server is `vite dev`, so the entry could never match — the
# exact kind of entry this table just had.
DEV_SERVER_TOOLS: dict[str, tuple[str, ...]] = {
    "vite": ("", "dev", "serve", "preview"),
    "vinext": ("dev", "start"),
    "next": ("dev", "start"),
    "astro": ("dev", "preview"),
    "wrangler": ("dev", "pages dev"),
    # wrangler's runtime child. Normally it goes as part of wrangler's tree
    # (dev_server_trees); listed so one that outlived its parent is still found.
    "workerd": ("serve",),
}
# `python -m http.server <port> -d <dir>` — what ~/.local/bin/preview starts.
# preview launches it `nohup … &` and exits, so this kind has PPID 1 from
# birth and the orphan walk carries no information about it: the worktree
# lock and the age gate do all the work. A session that `cd`s into ANOTHER
# worktree to run preview there, and keeps using it past the idle gate, is
# the one shape this cannot tell from a leftover.
HTTP_SERVER_KIND = "http.server"
_NODE_MODULES_PKG_RE = re.compile(r"/node_modules/([^/@.][^/]*)/")
_SCRIPT_EXTS = (".js", ".mjs", ".cjs")

# Identifies a live process as an agent client that may legitimately own a dev
# server. Copied from connector-reaper.py's CLIENT_PATTERNS, and deliberately
# broad for the same reason: a false positive means "treated as live, never
# killed", which is the safe direction.
CLIENT_PATTERNS = ("claude", "codex", "chatgpt", "node_repl")

# Agent state/transcript directories. A path under one of these, appearing
# AFTER the executable, is data the agent passed to something else — a shell
# snapshot, a transcript path, an env export — not an identification of the
# process. See _client_text(); the leading token is never stripped, so an agent
# binary that genuinely lives in one of these is still recognised.
AGENT_STATE_DIRS = (".claude", ".codex")

# `NAME=value` — an environment assignment, which names no process. Flags are
# excluded by the leading-character class, so `--port=5198` is untouched.
_ENV_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "[::1]"}

# Connect errors that say "this address family goes nowhere on this machine",
# as opposed to "nothing is listening" (ECONNREFUSED) or "cannot tell".
_UNROUTABLE = {
    errno.EAFNOSUPPORT, errno.ENETUNREACH, errno.EHOSTUNREACH,
    errno.EADDRNOTAVAIL, errno.EPFNOSUPPORT,
}

DB_CONTAINER_PREFIX = "supabase_db_"
CONTAINER_PREFIX = "supabase_"

# Credential redaction: a copy of connector-reaper.py's rules and redact(),
# which own the reasoning for each pattern. Two copies rather than a shared
# module because every hook here is installed as its own file symlink into
# ~/.claude/hooks and ~/.codex/hooks and none imports a sibling; a shared
# module would need its own install step on every machine, and a missing one
# would crash this SessionEnd hook. test_session_reaper.RedactionParityTests
# fails if the two copies ever disagree.
#
# Dev-server argv IS a credential-carrying surface. Measured 2026-10-07:
# `wrangler pages dev --binding ANTHROPIC_API_KEY=...` put live keys in argv,
# and the old flag-only rule printed them in `report` output.
_CREDENTIAL_FLAG_RE = re.compile(
    r"(?<!\S)(--[\w-]*(?:token|key|secret|pass|pw|bearer|auth|credential)[\w-]*)"
    r"(=|\s+)(\S+)",
    re.IGNORECASE,
)
_NAME_VALUE_RE = re.compile(r"([A-Za-z0-9_.-]+=)\S+")
_URL_USERINFO_RE = re.compile(r"://[^\s/]+@")
_AUTH_SCHEME_RE = re.compile(r"\b(bearer|basic)\s+\S+", re.IGNORECASE)
_CREDENTIAL_PREFIX_RE = re.compile(
    r"(sk-ant-|sk-proj-|ctx7sk-|ghp_|xox[a-z]-)[A-Za-z0-9_-]*"
)

LOG_PATH = Path(
    os.environ.get(
        "SESSION_REAPER_LOG",
        str(Path.home() / ".claude" / "logs" / "session-reaper.log"),
    )
)


# --- logging / budget --------------------------------------------------------

def log(msg: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {msg}\n")
    except Exception:
        pass


def budget_left() -> float:
    if not _DEADLINE_ON:
        return float("inf")
    return DEADLINE_SECONDS - (time.time() - _STARTED_AT)


def past_deadline() -> bool:
    return budget_left() <= 0


def clipped(cap: float) -> float:
    """A subprocess timeout that cannot outlive the run's remaining budget.

    Safe for every caller here because each fails toward doing nothing: a
    truncated ps aborts the pass, a truncated lsof leaves a cwd unresolved
    (skip), a truncated docker inspect leaves an uptime unknown (skip).
    `docker stop` is deliberately NOT clipped — see DEADLINE_SECONDS.
    """
    if not _DEADLINE_ON:
        return cap
    return max(1.0, min(cap, budget_left()))


def redact(command: str) -> str:
    """Never let a credential reach stdout or the log. Copy of connector-reaper's."""
    out = _CREDENTIAL_FLAG_RE.sub(r"\g<1>\g<2>REDACTED", command)
    out = _NAME_VALUE_RE.sub(r"\g<1>REDACTED", out)
    out = _URL_USERINFO_RE.sub("://REDACTED@", out)
    out = _AUTH_SCHEME_RE.sub(r"\g<1> REDACTED", out)
    return _CREDENTIAL_PREFIX_RE.sub(lambda m: f"{m.group(0)[:6]}***", out)


def truncate(s: str, n: int = 120) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def safe_cmd(command: str) -> str:
    """What goes in a log line: redacted, then capped."""
    return truncate(redact(command))


# A query key worth keeping on screen: short and identifier-shaped. Anything
# else in key position — a long token, a bare `?<magic-token>` — is a value.
_QUERY_KEY_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.\-\[\]]{0,31}")
# Schemes whose "path" is content rather than a location.
_PAYLOAD_SCHEMES = {"data", "javascript"}


def _path_segment(seg: str) -> str:
    """Reset, invite and magic-link flows carry the secret as a path segment
    (`/reset/<uid>/<token>/`, `/invite/<uuid>`, `/magic/<jwt>`), which no
    argv rule sees. Treat a segment as a token when it is 16+ characters with
    a digit, or 32+ characters at all. Route names, dates and file names stay
    readable; a short invite code (under 16) is the named residual.

    A `user:pass@host` segment is blanked here too, because the split puts
    it in a different segment from any `://` before it, so redact()'s
    userinfo rule — run again over the rebuilt path — cannot see it."""
    if len(seg) >= 32 or (len(seg) >= 16 and any(c.isdigit() for c in seg)):
        return "REDACTED"
    if "@" in seg and ":" in seg.split("@", 1)[0]:
        return "REDACTED"
    return seg


def redact_url(url: str) -> str:
    """A tab URL as it may appear in `report` output and the reap log.

    Separate from redact(), which is argv-shaped and must stay identical to
    connector-reaper.py's copy. Page URLs carry credentials argv rules do not
    see: an OAuth callback's code= and state=, an implicit grant's
    #access_token=, a magic link's bare ?<token> or /magic/<token>. So scheme,
    host, port and route-shaped path segments stay readable — enough to see
    which dead server a tab pointed at — and every query value, any
    non-identifier query key, any token-shaped path segment (_path_segment),
    the fragment and the userinfo are blanked. Fails closed: a URL that will not parse prints as
    REDACTED-URL rather than raw.
    """
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme in _PAYLOAD_SCHEMES:
            return f"{scheme}:REDACTED"
        netloc = ""
        if parts.netloc:
            host = parts.hostname or ""
            if ":" in host:
                host = f"[{host}]"
            port = parts.port  # raises ValueError on a malformed port
            netloc = host if port is None else f"{host}:{port}"
        # `file:///x` has an empty netloc but keeps its `//`; `about:blank` has neither.
        slashes = "//" if parts.netloc or url[len(parts.scheme) + 1:].startswith("//") else ""
        out = f"{parts.scheme}:{slashes}{netloc}" if parts.scheme else netloc
        out += redact("/".join(_path_segment(seg) for seg in parts.path.split("/")))
        if parts.query:
            segs = []
            for seg in parts.query.split("&"):
                key, eq, _value = seg.partition("=")
                if (eq and _QUERY_KEY_RE.fullmatch(key)
                        and not _CREDENTIAL_PREFIX_RE.search(key)):
                    segs.append(f"{key}=REDACTED")
                else:
                    segs.append("REDACTED")
            out += "?" + "&".join(segs)
        if parts.fragment:
            out += "#REDACTED"
        return out
    except Exception:
        return "REDACTED-URL"


def fmt_hours(seconds: float) -> str:
    h = seconds / 3600.0
    if h < 1:
        return f"{seconds / 60:.0f}m"
    if h < 48:
        return f"{h:.1f}h"
    return f"{h / 24:.1f}d"


def read_payload(timeout: float = STDIN_PAYLOAD_TIMEOUT) -> dict:
    """The hook payload from stdin, or {} if it does not arrive in `timeout`.

    NOT `json.load(sys.stdin)`, which reads to EOF — an inherited stdin may
    never deliver one, parking the hook at 0% CPU with nothing in any log.
    worktree-reaper.py's read_payload() carries the full measurement (commit
    56087f7); this is the same bound for the same reason.
    """
    try:
        fd = sys.stdin.fileno()
    except Exception:
        return {}
    deadline = time.time() + timeout
    chunks: list[bytes] = []
    while True:
        left = deadline - time.time()
        if left <= 0:
            return {}
        try:
            if not select.select([fd], [], [], left)[0]:
                continue
            chunk = os.read(fd, 65536)
        except Exception:
            return {}
        if not chunk:
            break
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks))
    except Exception:
        return {}


# --- git / session locks -----------------------------------------------------

def git(args: list[str], cwd: str, timeout: float = 10) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", cwd, *args],
            capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=clipped(timeout),
        )
    except Exception:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def common_dir(cwd: str) -> str | None:
    if not os.path.isdir(cwd):
        return None
    c = git(["rev-parse", "--git-common-dir"], cwd)
    if c is None:
        return None
    return os.path.abspath(os.path.join(cwd, c))


def all_worktrees(cwd: str) -> list[dict] | None:
    """Every worktree via `git worktree list --porcelain`, main checkout first.

    None (not []) on failure. Collapsing "could not enumerate" into "no
    worktrees" is the bug class worktree-reaper.py's all_worktrees() names; here
    it would be worse, because an empty list would read as "no worktree claims
    this supabase project" and make every stack eligible.
    """
    out = git(["worktree", "list", "--porcelain"], cwd)
    if out is None:
        return None
    entries: list[dict] = []
    cur: dict = {}
    for line in out.splitlines():
        if line.startswith("worktree "):
            if cur.get("path"):
                entries.append(cur)
            cur = {"path": line[len("worktree "):].strip(), "main": not entries}
        elif line.startswith("bare"):
            cur["bare"] = True
    if cur.get("path"):
        entries.append(cur)
    return entries


def live_session_dirs(cd: str) -> tuple[list[str], bool]:
    """(cwds of sessions whose heartbeat is fresh, could_read_them_all).

    worktree-reaper's version returns just the list, because there a false
    "nothing live" defers a deletion of gitignored build output. Here it gates a
    SIGTERM and a `docker stop`, so an unreadable or unparseable lock file has to
    mean "cannot tell" and stop the action, not "nobody is home".

    An ABSENT lock dir is not a failure — it legitimately means no session has
    registered in this repo — so ok stays True for that.
    """
    ld = Path(cd) / LOCK_DIRNAME
    now = time.time()
    out: list[str] = []
    ok = True
    try:
        entries = list(ld.glob("*.json"))
    except Exception:
        return [], False
    for f in entries:
        try:
            if now - f.stat().st_mtime > STALE_SECONDS:
                continue
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            ok = False
            continue
        c = data.get("cwd")
        if isinstance(c, str) and c:
            # realpath, not abspath: `git worktree list` reports symlink-resolved
            # paths, and a lock written from a symlinked cwd (macOS /var ->
            # /private/var) compared by abspath never matches — so the occupancy
            # gate reads an occupied worktree as free. worktree-reaper.py hit
            # exactly this.
            out.append(os.path.realpath(c))
        else:
            ok = False
    return out, ok


def under(child: str, parent: str) -> bool:
    return child == parent or child.startswith(parent + os.sep)


def throttled(cd: str) -> bool:
    """True if this repo was reaped recently. Codex fires Stop per TURN.

    One stamp for all three actions, keyed per repo, mirroring worktree-reaper.
    Actions 2 and 3 are machine-global while action 1 is repo-scoped, so a
    global stamp would let a pass in repo A suppress the first pass repo B ever
    got. Per-repo cannot do that. The cost is that the browser and docker checks
    may re-run once per repo per window — one CDP GET and one `docker ps`, which
    the budget note above prices at a few hundredths of a second.
    """
    try:
        stamp = Path(cd) / LOCK_DIRNAME / STAMP_FILENAME
        return time.time() - stamp.stat().st_mtime < THROTTLE_HOURS * 3600
    except Exception:
        return False


def touch_stamp(cd: str) -> None:
    try:
        p = Path(cd) / LOCK_DIRNAME
        p.mkdir(parents=True, exist_ok=True)
        (p / STAMP_FILENAME).write_text(str(int(time.time())), encoding="utf-8")
    except Exception:
        pass


# --- process snapshot (from connector-reaper.py) ------------------------------

def parse_etime(raw: str) -> float:
    """ps's `etime` field: [[dd-]hh:]mm:ss -> seconds. From connector-reaper.py."""
    days = 0
    s = raw.strip()
    if "-" in s:
        d, s = s.split("-", 1)
        try:
            days = int(d)
        except ValueError:
            days = 0
    try:
        nums = [int(p) for p in s.split(":")]
    except ValueError:
        return 0.0
    if len(nums) == 3:
        h, m, sec = nums
    elif len(nums) == 2:
        h, (m, sec) = 0, nums
    elif len(nums) == 1:
        h, m, sec = 0, 0, nums[0]
    else:
        return 0.0
    return float(days * 86400 + h * 3600 + m * 60 + sec)


def snapshot_processes() -> dict[int, dict] | None:
    """pid -> {ppid, etime, rss_kb, tty, command}, or None on failure.

    None (not {}) on any ps failure, so a transient ps problem can never be read
    as "nothing is running". From connector-reaper.py.
    """
    try:
        r = subprocess.run(
            ["ps", "-Aww", "-o", "pid=,ppid=,etime=,rss=,tty=,command="],
            capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=clipped(PS_TIMEOUT),
        )
    except Exception:
        return None
    if r.returncode != 0:
        return None
    procs: dict[int, dict] = {}
    for line in r.stdout.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 5:
            continue
        try:
            pid, ppid, rss_kb = int(parts[0]), int(parts[1]), int(parts[3])
        except ValueError:
            continue
        # Older fixture ps output had no tty field. Detect the small tty
        # vocabulary before splitting so its executable stays in the command.
        tty_field = parts[4] if len(parts) >= 6 else "?"
        is_tty = len(parts) >= 6 and (
            tty_field in {"?", "??", "-", "console"}
            or tty_field.startswith(("tty", "pts/"))
        )
        tty, command = (tty_field, parts[5]) if is_tty else ("?", " ".join(parts[4:]))
        procs[pid] = {
            "ppid": ppid,
            "etime": parse_etime(parts[2]),
            "rss_kb": rss_kb,
            "tty": tty,
            "command": command,
        }
    return procs


def _client_text(command: str, strip_prefixes: tuple[str, ...]) -> str:
    """A command line with non-leading tokens naming "noise" paths removed.

    Two measured false positives, both of which make an orphan read as owned and
    so quietly switch the dev-server action off:

      1. A repo path. pid 30300's argv was `node
         /Users/me/.../shop-hq/.worktrees/codex/checkout-journey/
         node_modules/.bin/vite dev --port 5198` — which contains "codex", a
         BRANCH NAME. Its npm parent carried no path and was correctly read as
         an orphan, so the pass would have SIGTERMed half the process group.
      2. An agent's own plumbing, quoted inside a shell wrapper. The shell
         Claude's Bash tool wraps a command in survives as long as its child
         does: `/bin/zsh -c source /Users/me/.claude/shell-snapshots/….sh …
         export CODEX_COMPANION_TRANSCRIPT_PATH=/Users/me/.claude/projects/
         ….jsonl`. Both "claude" and "codex" are in there as DATA — and note
         the second one twice over, in the path AND in the VARIABLE NAME, which
         is why stripping paths alone did not fix it. Reparented to pid 1 after
         its session ends, that wrapper would exempt every dev server beneath
         it, forever.

    So two kinds of token go: a path under one of `strip_prefixes`, and an
    environment assignment (`NAME=…`), which is never how a process is named.

    THE FIRST TOKEN IS NEVER DROPPED, and that is the part that keeps this
    safe rather than clever. A real agent process can live inside one of these
    directories — `/Users/me/.codex/computer-use/Codex Computer Use.app/…` is
    running on this machine right now — and hiding its executable would hide
    a live client, which is the one direction that destroys work. Only what
    comes AFTER the executable is treated as noise.

    One refinement to that, measured 2026-09-24: a leading token that lives
    under a REPO path is judged by the part after the worktree, not the
    whole. The tv-app wrangler tree sat in `.worktrees/codex/
    release-ready-20260921/`, and its workerd and esbuild children are native
    binaries whose executable IS that path — so the branch name made both
    read as a Codex client, and the very tree this file was fixed to find was
    kept as `descendant_live_client`. A leaked workerd on its own would have
    been kept the same way, through ancestor_owner() reading its own argv.
    The executable's own name still identifies it (`node_modules/.bin/claude`
    under a worktree is still a client); the branch it was checked out under
    does not. Agent state directories keep the whole token, as above.

    Nor can this be replaced by "test argv[0] only": macOS agent paths contain
    spaces (`~/Library/Application Support/Claude/claude-code/…`), so a
    whitespace split puts the identifying part in a later token.

    connector-reaper.py does not need any of this — MCP argv is package names,
    not paths — which is why the rule lives here and not there.
    """
    if not strip_prefixes:
        return command
    agent_dirs = tuple(
        p for p in strip_prefixes
        if os.path.basename(p.rstrip(os.sep)) in AGENT_STATE_DIRS
    )
    repo_prefixes = sorted(
        (p.rstrip(os.sep) for p in strip_prefixes if p not in agent_dirs),
        key=len, reverse=True,
    )

    def drop(tok: str) -> bool:
        return bool(_ENV_ASSIGNMENT_RE.match(tok)) or any(
            tok.startswith(p) for p in strip_prefixes
        )

    def leading(tok: str) -> str:
        if tok.startswith(agent_dirs):
            return tok
        for p in repo_prefixes:  # longest first: the worktree, not the repo
            if tok.startswith(p + os.sep):
                return tok[len(p) + 1:]
        return tok

    return " ".join(
        leading(tok) if i == 0 else ("" if drop(tok) else tok)
        for i, tok in enumerate(command.split())
    )


def _is_client(command: str, strip_prefixes: tuple[str, ...] = ()) -> bool:
    lowered = _client_text(command, strip_prefixes).lower()
    return any(p in lowered for p in CLIENT_PATTERNS)


def _is_orphan_launcher(command: str) -> bool:
    """Whether this is only a launcher a server can leave behind.

    Shells are launchers only with `-c`. An interactive or login shell is an
    owner, even when its argv starts with a dash.
    """
    tokens = command.split()
    if not tokens:
        return False
    if looks_like_dev_server(command):
        return True
    name = os.path.basename(tokens[0]).lstrip("-").lower()
    if name in JS_RUNTIMES:
        # `node supervisor.js` is somebody's process manager; `node .../npm-cli.js` is npm.
        words = [t for t in tokens[1:] if not t.startswith("-")] + ["", ""]
        if name == "bun" and words[0] in {"run", "x"}:  # a package script, unless it names a file
            return not re.search(r"/|\.[cm]?[jt]sx?$", words[1])
        return bool(PACKAGE_MANAGER_SCRIPT_RE.search(words[0]))
    if name in ORPHAN_LAUNCHERS:
        return True
    if name not in SHELL_LAUNCHERS:
        return False
    for token in tokens[1:]:  # `-c`, or combined as in `zsh -lc`
        if not token.startswith("-"):
            return False
        if not token.startswith("--") and "c" in token:
            return True
    return False


def has_controlling_terminal(info: dict) -> bool:
    """A tty means a person can still own this server."""
    return str(info.get("tty", "?")).strip() not in {"", "?", "??", "-"}


def ancestor_owner(
    pid: int, procs: dict[int, dict], strip_prefixes: tuple[str, ...] = (),
    max_depth: int = 64,
) -> str:
    """"live_client" | "orphan" | "non_launcher_ancestor" | "unknown".

    "unknown" — a pid in the chain is missing from the snapshot, or the walk
    cycled, or it ran past max_depth. Never a basis for killing.
    """
    seen: set[int] = set()
    cur = pid
    non_launcher = False
    for _ in range(max_depth):
        if cur in seen:
            return "unknown"
        seen.add(cur)
        info = procs.get(cur)
        if info is None:
            return "unknown"
        if _is_client(info["command"], strip_prefixes):
            return "live_client"
        if cur == 1:
            return "non_launcher_ancestor" if non_launcher else "orphan"
        if not _is_orphan_launcher(info["command"]):
            non_launcher = True
        cur = info["ppid"]
    return "unknown"


# --- action 1: orphan dev servers --------------------------------------------

def _tool_of(token: str) -> tuple[str | None, bool]:
    """(tool, by_name) for one argv token.

    by_name is True when the token's basename IS the tool (`vite`,
    `wrangler.js`, `workerd`), False when only its package directory says so
    (`node_modules/wrangler/wrangler-dist/cli.js` — wrangler's real entry,
    which is what the process runs as on this machine). Only a by-name match
    may stand for a bare invocation: every script under node_modules/vite/ is
    not a vite dev server.
    """
    base = os.path.basename(token)
    for ext in _SCRIPT_EXTS:
        if base.endswith(ext):
            base = base[: -len(ext)]
            break
    if base in DEV_SERVER_TOOLS:
        return base, True
    m = _NODE_MODULES_PKG_RE.search(token)
    if m and m.group(1) in DEV_SERVER_TOOLS:
        return m.group(1), False
    return None, False


def dev_server_kind(command: str) -> str | None:
    """"vite dev", "wrangler pages dev", "workerd serve", "http.server", ... or None.

    argv[0] must be a launcher, a tool, or a python (part 1 of the comment on
    DEV_SERVER_TOOLS). Then the FIRST tool-shaped token decides, together with
    the positional tokens between it and the next flag: none means bare; one
    or two spell the subcommand (`dev`, `pages dev`). Flags and their values
    are never subcommands, so `vite --port 5000` is bare vite and `wrangler
    pages dev ./out --port 8773` is `pages dev`. Anything not on the tool's
    server list is None: `vite build`, `wrangler deploy`, `next build`.
    """
    toks = command.split()
    if not toks:
        return None
    argv0 = os.path.basename(toks[0])
    if PYTHON_ARGV0_RE.match(argv0):
        if any(a == "-m" and b == "http.server" for a, b in zip(toks, toks[1:])):
            return HTTP_SERVER_KIND
        return None
    if argv0 not in DEV_SERVER_LAUNCHERS and _tool_of(toks[0])[0] is None:
        return None
    for i, tok in enumerate(toks):
        tool, by_name = _tool_of(tok)
        if tool is None:
            continue
        positionals: list[str] = []
        for nxt in toks[i + 1:i + 3]:
            if nxt.startswith("-"):
                break
            positionals.append(nxt)
        servers = DEV_SERVER_TOOLS[tool]
        if not positionals:
            return tool if (by_name and "" in servers) else None
        for n in (1, 2):
            sub = " ".join(positionals[:n])
            if sub in servers:
                return f"{tool} {sub}"
        return None
    return None


def looks_like_dev_server(command: str) -> bool:
    return dev_server_kind(command) is not None


def dev_server_trees(
    candidates: dict[int, dict], procs: dict[int, dict],
) -> dict[int, list[int]]:
    """root pid -> its descendants (parents before children), for every
    candidate that is not itself under another candidate.

    Why the root, and not the leaf or each match on its own. The measured
    wrangler tree (2026-09-24, apps/tv-app) was three deep and four wide:
    `wrangler.js pages dev` (pid 22907, PPID 1) -> `node --no-warnings
    .../wrangler-dist/cli.js pages dev` (22910) -> `workerd serve` (22916, the
    888 MB / 95% CPU leaf) plus a second `workerd serve` (21860). Every one of
    the four is a candidate under dev_server_kind(). SIGTERM-ing them as four
    independent rows races wrangler's own teardown against the reaper, and
    SIGTERM-ing only the leaf leaves wrangler to respawn it or to sit there as
    a two-process shell. So the ROOT carries the gates (cwd, worktree, lock,
    ancestor walk, age) and its whole subtree goes with it: root first so its
    handlers run, then each descendant — one that already exited counts as
    done, and one that survives its parent (workerd holds no pipe that would
    tell it) is signalled anyway, which is the leak this exists to close.

    A candidate whose upward walk cannot be completed (a pid missing from the
    snapshot, a cycle) is treated as its own root; plan_dev_servers then fails
    closed on it through ancestor_owner() == "unknown".
    """
    kids: dict[int, list[int]] = {}
    for pid, info in procs.items():
        kids.setdefault(info["ppid"], []).append(pid)

    def under_a_candidate(pid: int) -> bool:
        seen = {pid}
        cur = procs[pid]["ppid"]
        for _ in range(64):
            if cur in candidates:
                return True
            if cur in seen or cur <= 1 or cur not in procs:
                return False
            seen.add(cur)
            cur = procs[cur]["ppid"]
        return False

    trees: dict[int, list[int]] = {}
    for root in sorted(candidates):
        if under_a_candidate(root):
            continue
        order: list[int] = []
        seen = {root}
        queue = list(kids.get(root, []))
        while queue:
            pid = queue.pop(0)
            if pid in seen:
                continue
            seen.add(pid)
            order.append(pid)
            queue.extend(kids.get(pid, []))
        trees[root] = order
    return trees


def process_cwds(pids: list[int]) -> dict[int, str]:
    """pid -> realpath'd cwd, for the pids lsof could resolve.

    One lsof call for every pid, not one per pid. `-w` suppresses warnings: a
    pid that exited between `ps` and here makes lsof exit non-zero while still
    printing every other pid's cwd correctly, and without -w that partial
    success reads as total failure.

    A pid ABSENT from the result has no entry, and every caller treats a missing
    cwd as "cannot tell" -> skip. That is the fail-closed direction.
    """
    if not pids:
        return {}
    try:
        r = subprocess.run(
            ["lsof", "-w", "-a", "-d", "cwd", "-Fpn",
             "-p", ",".join(str(p) for p in pids)],
            capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=clipped(LSOF_TIMEOUT),
        )
    except Exception:
        return {}
    out: dict[int, str] = {}
    cur: int | None = None
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            try:
                cur = int(line[1:])
            except ValueError:
                cur = None
        elif line.startswith("n") and cur is not None:
            path = line[1:]
            if path.startswith("/"):
                try:
                    out[cur] = os.path.realpath(path)
                except Exception:
                    pass
            cur = None
    return out


def plan_dev_servers(cwd: str, cd: str) -> tuple[list[dict], list[dict]]:
    """(kill, keep) rows for every dev-server process in this repo's worktrees.

    One row per dev-server TREE, keyed by its root (dev_server_trees); the
    row's "tree" lists the descendants that go with it. A row is eligible only
    when ALL of these hold of the root, and every one of them fails closed:
      - argv says dev server (dev_server_kind)
      - lsof resolved its cwd
      - that cwd sits inside a LINKED worktree of this repo (never the main
        checkout, never some other repo)
      - that worktree has no live session lock, and every lock file parsed
      - its ancestor chain reaches pid 1 without passing a live agent client
      - no descendant is a live agent client either
      - elapsed time > DEV_SERVER_IDLE_HOURS
    """
    keep: list[dict] = []
    kill: list[dict] = []

    procs = snapshot_processes()
    if procs is None:
        keep.append({"reason": "ps_enumeration_failed", "scope": "action"})
        return kill, keep

    candidates = {
        pid: info for pid, info in procs.items()
        if looks_like_dev_server(info["command"])
    }
    if not candidates:
        return kill, keep
    trees = dev_server_trees(candidates, procs)

    entries = all_worktrees(cwd)
    if entries is None:
        keep.append({"reason": "worktree_enumeration_failed", "scope": "action"})
        return kill, keep
    linked = [
        os.path.realpath(e["path"])
        for e in entries
        if not e.get("main") and not e.get("bare") and os.path.isdir(e["path"])
    ]
    # Paths that never IDENTIFY an agent client when they appear after the
    # executable: every worktree of this repo (a branch named `codex/…`), and
    # the agents' own state directories (a wrapped shell carrying a transcript
    # path under ~/.claude). See _client_text() for both measured cases.
    repo_paths = tuple(
        sorted(
            {os.path.realpath(e["path"]) for e in entries}
            | {os.path.realpath(e["path"]) + os.sep for e in entries}
            | {str(Path.home() / d) for d in AGENT_STATE_DIRS}
        )
    )

    live, live_ok = live_session_dirs(cd)
    if not live_ok:
        keep.append({"reason": "session_locks_unreadable", "scope": "action"})
        return kill, keep
    me = os.path.realpath(cwd)

    cwds = process_cwds(sorted(trees))
    for pid in sorted(trees):
        info = candidates[pid]
        subtree = trees[pid]
        row = {
            "pid": pid,
            "kind": dev_server_kind(info["command"]),
            "age_s": info["etime"],
            "rss_kb": info["rss_kb"],
            "command": safe_cmd(info["command"]),
            "worktree": None,
            "tree": [
                {
                    "pid": p,
                    "rss_kb": procs[p]["rss_kb"],
                    "command": safe_cmd(procs[p]["command"]),
                }
                for p in subtree
            ],
            "tree_rss_kb": sum(procs[p]["rss_kb"] for p in subtree),
        }
        proc_cwd = cwds.get(pid)
        if proc_cwd is None:
            row["reason"] = "cwd_unresolved"
            keep.append(row)
            continue
        wt = next((w for w in linked if under(proc_cwd, w)), None)
        if wt is None:
            row["reason"] = "not_in_a_linked_worktree"
            row["worktree"] = proc_cwd
            keep.append(row)
            continue
        row["worktree"] = wt
        if under(me, wt):
            row["reason"] = "this_session's_worktree"
            keep.append(row)
            continue
        if any(under(d, wt) for d in live):
            row["reason"] = "live_session_lock"
            keep.append(row)
            continue
        if (Path(wt) / ".keep-running").is_file():
            row["reason"] = "keep_running_file"
            keep.append(row)
            continue
        if has_controlling_terminal(info):
            row["reason"] = "controlling_terminal"
            keep.append(row)
            continue
        owner = ancestor_owner(pid, procs, repo_paths)
        if owner != "orphan":
            # The load-bearing gate. A session in worktree A starting a server in
            # worktree B leaves B lockless while the process is still owned.
            row["reason"] = f"ancestor_{owner}"
            keep.append(row)
            continue
        if any(_is_client(procs[p]["command"], repo_paths) for p in subtree):
            # Not a shape any dev server produces, and that is the point: a
            # subtree is killed on its root's evidence alone, so a client
            # anywhere inside it must keep the whole tree.
            row["reason"] = "descendant_live_client"
            keep.append(row)
            continue
        if info["etime"] <= DEV_SERVER_IDLE_HOURS * 3600:
            row["reason"] = f"younger_than_{DEV_SERVER_IDLE_HOURS}h"
            keep.append(row)
            continue
        kill.append(row)
    return kill, keep


def kill_pid(pid: int) -> bool:
    """SIGTERM, never SIGKILL: a dev server gets to close its sockets and its
    file watchers. Already-gone counts as success."""
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except ProcessLookupError:
        return True
    except Exception:
        return False


def still_running(pids: list[int]) -> set[int] | None:
    """The subset of pids that are still running, or None if ps failed.

    A zombie (`stat` starting with Z) counts as exited: the process is gone
    and holds no memory; only its parent has not collected the exit status.
    Measured 2026-09-25: after SIGTERM, esbuild and the small workerd went
    <defunct> under a wrangler that ignored the signal itself.

    Exit code alone cannot separate "all gone" from "ps failed", so stderr
    decides. Observed on this machine 2026-09-25 with `ps -o pid=,stat= -p`:
    every pid dead -> exit 1, empty stdout, EMPTY stderr; one dead and one
    live -> exit 0, the live one printed; a bad pid or keyword -> exit 1 with
    a message on stderr. Reading that last case as "nothing running" would
    count every signalled process as freed, the overclaim this exists to stop.
    """
    if not pids:
        return set()
    try:
        r = subprocess.run(
            ["ps", "-o", "pid=,stat=", "-p", ",".join(str(p) for p in pids)],
            capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=clipped(PS_TIMEOUT),
        )
    except Exception:
        return None
    if r.returncode != 0 and r.stderr.strip():
        return None
    wanted = set(pids)
    alive: set[int] = set()
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        if pid in wanted and not parts[1].upper().startswith("Z"):
            alive.add(pid)
    return alive


def confirm_exits(pids: list[int]) -> tuple[set[int] | None, bool]:
    """Poll until every pid has exited or the grace runs out.

    Returns (survivors, cut_short). cut_short is True when the hook budget
    clipped the grace below DEV_EXIT_GRACE_SECONDS: a process still running
    then may simply be mid-teardown, so the caller labels it "not yet
    exited" rather than "survived SIGTERM".

    None means "could not tell" (ps failed), which is reported as unverified,
    never as freed. SIGTERM delivered is not a process gone: on 2026-09-25 a
    reap-now logged `killed_dev_server` and `dev_rss_freed=1204MB` for a
    wrangler tree whose root, node child and 1 GB workerd all ignored the
    signal and were still running hours later.
    """
    grace = DEV_EXIT_GRACE_SECONDS
    if _DEADLINE_ON:
        grace = max(0.0, min(grace, budget_left() - 1.0))
    cut_short = grace < DEV_EXIT_GRACE_SECONDS
    end = time.time() + grace
    while True:
        alive = still_running(pids)
        if alive is None or not alive or time.time() >= end:
            return alive, cut_short
        time.sleep(0.2)


# --- action 2: dead-host tabs in the agent browser ----------------------------

def cdp_get(path: str) -> object | None:
    try:
        with urllib.request.urlopen(f"{CDP_URL}{path}", timeout=CDP_TIMEOUT) as r:
            body = r.read().decode("utf-8", "replace")
    except Exception:
        return None
    try:
        return json.loads(body)
    except Exception:
        return body


def local_port(url: str) -> int | None:
    """The port of a URL pointing at this machine, or None if it is not local."""
    try:
        parts = urlsplit(url)
    except Exception:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if host not in LOCAL_HOSTS:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return port


def port_listening(host: str, port: int) -> bool | None:
    """True listening, False refused on every address, None uncertain.

    getaddrinfo rather than a hardcoded 127.0.0.1, because `localhost` resolves
    to BOTH families and this repo's dev servers bind variously: some with
    `--host 127.0.0.1`, some on the default. Probing only IPv4 against a server
    listening on ::1 reads "not listening" and closes a working tab.

    None on any error that is not a refusal — an unreachable family, a timeout,
    a resolver failure — because this gates closing someone's tab.
    """
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception:
        return None
    if not infos:
        return None
    refused = False
    for family, socktype, proto, _canon, addr in infos:
        s = socket.socket(family, socktype, proto)
        s.settimeout(PORT_PROBE_TIMEOUT)
        try:
            s.connect(addr)
            return True
        except ConnectionRefusedError:
            refused = True
        except OSError as exc:
            # A family the machine does not route is not evidence either way, so
            # the other family still decides. Anything else — notably a timeout,
            # which is what a firewalled-but-live port looks like — makes the
            # whole answer uncertain, and uncertain keeps the tab.
            if exc.errno not in _UNROUTABLE:
                return None
        except Exception:
            return None
        finally:
            s.close()
    return False if refused else None


def plan_tabs() -> tuple[list[dict], list[dict]]:
    """(close, keep) rows for the agent browser's page targets.

    Skips entirely — no rows, no error — when CDP does not answer: the browser
    simply is not running, which is the common case and not a failure.
    """
    close: list[dict] = []
    keep: list[dict] = []

    targets = cdp_get("/json")
    if not isinstance(targets, list):
        keep.append({"reason": "cdp_not_answering", "scope": "action"})
        return close, keep

    pages = [t for t in targets if isinstance(t, dict) and t.get("type") == "page"]
    port_state: dict[int, bool | None] = {}
    for t in pages:
        url = str(t.get("url", ""))
        tid = t.get("id")
        # Display only: redact before the cap so a cut can never land inside
        # a value. Every decision below still reads the raw `url`.
        row = {"id": tid, "url": truncate(redact_url(url), 100), "port": None}
        if not tid:
            row["reason"] = "no_target_id"
            keep.append(row)
            continue
        port = local_port(url)
        if port is None:
            row["reason"] = "not_a_local_url"
            keep.append(row)
            continue
        row["port"] = port
        host = (urlsplit(url).hostname or "127.0.0.1").lower()
        if port not in port_state:
            # Cached per pass: the measured case had 52 tabs on one dead port.
            port_state[port] = port_listening(host, port)
        state = port_state[port]
        if state is None:
            row["reason"] = "port_probe_uncertain"
            keep.append(row)
        elif state:
            row["reason"] = "port_listening"
            keep.append(row)
        else:
            close.append(row)

    # Chrome exits when its last page target closes, and ending the browser is
    # the one thing this action must never do — the profile holds the operator's logins
    # and browse-profile-guard.py exists to protect it. Keep one page back.
    if close and len(close) == len(pages):
        spared = close.pop()
        spared["reason"] = "last_remaining_page"
        keep.append(spared)
    return close, keep


def close_tab(target_id: str) -> bool:
    return cdp_get(f"/json/close/{target_id}") is not None


# --- action 3: idle local supabase stacks -------------------------------------

def docker_status(args: list[str], timeout: float, clip: bool = True) -> tuple[str, str]:
    """("ok" | "error" | "timeout", stdout). A timeout is kept apart from an
    error because it means the daemon did not answer, which is a reason to
    stop asking it things this pass (see stop_stack())."""
    try:
        r = subprocess.run(
            ["docker", *args],
            capture_output=True, text=True,
            stdin=subprocess.DEVNULL,
            timeout=clipped(timeout) if clip else timeout,
        )
    except subprocess.TimeoutExpired:
        return "timeout", ""
    except Exception:
        return "error", ""
    return ("ok" if r.returncode == 0 else "error"), r.stdout


def docker(args: list[str], timeout: float, clip: bool = True) -> str | None:
    status, out = docker_status(args, timeout, clip)
    return out if status == "ok" else None


def project_id_of(worktree: str) -> str | None:
    """`project_id` from a worktree's supabase/config.toml, or None."""
    try:
        text = (Path(worktree) / "supabase" / "config.toml").read_text(
            encoding="utf-8", errors="replace"
        )
    except FileNotFoundError:
        return None
    except Exception:
        raise
    m = re.search(r'^\s*project_id\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return m.group(1) if m else None


def parse_docker_time(raw: str) -> float | None:
    """Docker's RFC3339 timestamp -> epoch seconds. None if unparseable."""
    s = raw.strip()
    if not s or s.startswith("0001-01-01"):
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?", s)
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except Exception:
        return None
    return dt.timestamp()


def plan_stacks(cwd: str, cd: str, sweep: bool = False) -> tuple[list[dict], list[dict]]:
    """(stop, keep) rows, one per local supabase project.

    Claimed (never stopped, in either mode):
      - the MAIN checkout's own project id, unconditionally exempt
      - the project id of any worktree holding a live session lock

    SCOPE, and the reason `sweep` exists. `docker ps` is machine-wide while the
    session locks and worktrees are this repo's, so an unqualified rule lets one
    repo judge another repo's stacks. Traced before shipping: a SessionEnd in a
    repo with no supabase at all (blog, website-nc, dotfiles) reads every
    project_id as None, computes an EMPTY claimed set, and makes every stack on
    the machine eligible — including `supabase_db_shop-hq` at any moment no
    shop-hq session happens to be live. Volumes survive, so it is recoverable,
    but it interrupts live work, and this hook fires on every session end in
    every repo.

    So hook mode (sweep=False) only considers a project that some worktree of
    THIS repo declares in its supabase/config.toml. A repo that knows nothing
    about a stack does not get to stop it.

    `reap-now` and `report` pass sweep=True, which drops the declaration
    requirement and keeps every other gate. That is the operator-present path,
    and it is the one that reaches a stack whose creating worktree has since
    been reset — measured 2026-09-11, `shop-checkout-journey-20260910` appears in
    no config.toml on disk, so the hook alone would never reclaim it.

    Uptime is `State.StartedAt`, not `Created`: a stack created four days ago
    but started an hour ago (a Docker Desktop restart) reads as one hour, which
    defers the reap. Wrong in the safe direction — it waits longer, never
    shorter — and `Created` is reported alongside so the difference is visible.
    """
    stop: list[dict] = []
    keep: list[dict] = []

    names_out = docker(["ps", "--filter", f"name={CONTAINER_PREFIX}",
                        "--format", "{{.Names}}"], DOCKER_TIMEOUT)
    if names_out is None:
        keep.append({"reason": "docker_unavailable", "scope": "action"})
        return stop, keep
    names = [n.strip() for n in names_out.splitlines() if n.strip()]
    dbs = [n for n in names if n.startswith(DB_CONTAINER_PREFIX)]
    if not dbs:
        return stop, keep

    entries = all_worktrees(cwd)
    if entries is None:
        keep.append({"reason": "worktree_enumeration_failed", "scope": "action"})
        return stop, keep
    live, live_ok = live_session_dirs(cd)
    if not live_ok:
        keep.append({"reason": "session_locks_unreadable", "scope": "action"})
        return stop, keep

    claimed: set[str] = set()   # in use right now — never stopped
    declared: set[str] = set()  # this repo knows about it — hook mode's scope
    me = os.path.realpath(cwd)
    for e in entries:
        path = os.path.realpath(e["path"])
        occupied = e.get("main") or under(me, path) or any(under(d, path) for d in live)
        try:
            pid_ = project_id_of(path)
        except Exception:
            if occupied:
                # An occupied worktree whose config we cannot read could be
                # claiming any project. Fail closed on the whole action.
                keep.append({"reason": "config_toml_unreadable", "scope": "action"})
                return [], keep
            continue
        if not pid_:
            continue
        declared.add(pid_)
        if occupied:
            claimed.add(pid_)

    projects = sorted(
        (n[len(DB_CONTAINER_PREFIX):] for n in dbs), key=len, reverse=True
    )

    def containers_of(project: str) -> list[str]:
        # Longest project wins, so a short id that is a suffix of a longer one
        # ("hq" under "shop-hq") cannot steal the other's containers.
        out = []
        for n in names:
            owner = next(
                (p for p in projects
                 if n.startswith(CONTAINER_PREFIX) and n.endswith("_" + p)),
                None,
            )
            if owner == project:
                out.append(n)
        return out

    inspect = docker(
        ["inspect", "--format", "{{.Name}}|{{.State.StartedAt}}|{{.Created}}", *dbs],
        DOCKER_TIMEOUT,
    )
    started: dict[str, tuple[float | None, float | None]] = {}
    for line in (inspect or "").splitlines():
        parts = line.strip().lstrip("/").split("|")
        if len(parts) != 3:
            continue
        started[parts[0]] = (parse_docker_time(parts[1]), parse_docker_time(parts[2]))

    now = time.time()
    for project in sorted(projects):
        db = DB_CONTAINER_PREFIX + project
        # Uptime is filled in BEFORE the gates rather than inside them, so a row
        # kept for some other reason still carries the number. A report line
        # reading `up ?` next to "claimed" tells the operator nothing about
        # whether the stack is one they have forgotten.
        start_at, created_at = started.get(db, (None, None))
        row = {
            "project": project,
            "containers": containers_of(project),
            "uptime_s": (now - start_at) if start_at else None,
            "created_age_s": (now - created_at) if created_at else None,
        }
        if project in claimed:
            row["reason"] = "claimed_by_live_session_or_main"
            keep.append(row)
            continue
        if not sweep and project not in declared:
            # Not this repo's stack to judge. See the SCOPE note above.
            row["reason"] = "not_declared_by_this_repo"
            keep.append(row)
            continue
        if start_at is None:
            row["reason"] = "uptime_unknown"
            keep.append(row)
            continue
        if row["uptime_s"] <= STACK_IDLE_HOURS * 3600:
            row["reason"] = f"running_less_than_{STACK_IDLE_HOURS:.0f}h"
            keep.append(row)
            continue
        if not row["containers"]:
            row["reason"] = "no_containers_resolved"
            keep.append(row)
            continue
        stop.append(row)
    return stop, keep


# Below this much time left, a docker call is not attempted: its answer could
# not be told apart from the daemon being slow.
MIN_DOCKER_WINDOW = 2.0


def docker_bounded(args: list[str], cap: float) -> tuple[str, str]:
    """docker_status() that keeps the reaper's own budget out of its verdicts.

    "ok" | "error" | "timeout" | "budget". "timeout" means the call had its
    FULL cap and docker still did not answer: the daemon is stalled. A call
    whose window the hook budget had already shrunk, and that then timed out,
    is "budget" — the reaper ran short, not docker (commit review of b9e9aaf:
    a 1s inspect on a loaded Docker Desktop was being logged as a stall).
    """
    window = cap if not _DEADLINE_ON else min(cap, budget_left())
    if window < MIN_DOCKER_WINDOW:
        return "budget", ""
    status, out = docker_status(args, window, clip=False)
    if status == "timeout" and window < cap:
        return "budget", ""
    return status, out


def container_states(names: list[str]) -> tuple[str, dict[str, tuple[bool, str]] | None]:
    """(status, name -> (running, configured stop signal)).

    status is docker_bounded()'s; the mapping is None unless it is "ok" or an
    "error" that still printed something. A name docker reports as missing no
    longer exists, so it reads as not running.
    """
    status, out = docker_bounded(
        ["inspect", "-f", "{{.Name}}|{{.State.Running}}|{{.Config.StopSignal}}", *names],
        DOCKER_TIMEOUT,
    )
    if status in ("timeout", "budget") or (status == "error" and not out.strip()):
        return status, None
    states: dict[str, tuple[bool, str]] = {}
    for line in out.splitlines():
        parts = line.strip().lstrip("/").split("|")
        if len(parts) >= 2:
            states[parts[0]] = (parts[1] == "true", parts[2] if len(parts) > 2 else "")
    return "ok", {n: states.get(n, (False, "")) for n in names}


def stop_stack(containers: list[str]) -> dict:
    """Stop one project's containers; report what is ACTUALLY stopped.

    Returns {"stopped": [...], "running": [...], "unverified": bool,
    "stalled": bool, "budget": bool}. Never `docker rm`, never a volume, never
    `supabase stop`; volumes and data survive and `supabase start` brings it
    back.

    Why the database is handled apart, measured 2026-09-25 (reap-now from
    tv-app, Docker Desktop's own logs): all of shop-checkout-journey went
    in one `docker stop -t 3`. Five services exited in about a second; Postgres
    did not finish its SIGINT shutdown in 3s and was force-killed. containerd
    then failed to clean up after it ("failed to clean up after shim
    disconnected: signal: killed"), and the daemon stalled for about two
    minutes — health checks timing out, internal calls missing deadlines,
    none of it in the 15 minutes before or after. The call outlived its 10s
    cap, so a stack that HAD stopped was logged `stop_stack_failed`, and the
    next project's stop (shop-hq) never reached the daemon at all.

    So:
      1. Every non-database service in one `docker stop -t DOCKER_STOP_GRACE`,
         first, so the database's clients are gone before it shuts down.
      2. The database gets its OWN configured stop signal via `docker kill -s`
         — what `docker stop` sends first — and is left to exit. It is never
         force-killed. Checked on this machine: a container signalled with its
         stop signal under `--restart unless-stopped` stays exited.
      3. Success is read back from container state. The exit code of a call
         that timed out says nothing about what the daemon did.
      4. Any call that times out with its full window marks the daemon
         "stalled" — the stop, the kill, or a later state read — and the
         caller stops asking it for this pass. A call cut short by the hook
         budget marks "budget" instead (docker_bounded()).
    """
    db = [c for c in containers if c.startswith(DB_CONTAINER_PREFIX)]
    rest = [c for c in containers if c not in db]

    # What is already known stopped survives an early return. A `docker stop`
    # that exits 0 stopped every container it named; dropping that on a later
    # budget or stall return made a pass that stopped every service count as
    # no progress, stamp the repo, and leave the database running alone for
    # THROTTLE_HOURS (commit review of d362a9e).
    known_stopped: list[str] = []

    def unfinished(status: str) -> dict:
        return {"stopped": list(known_stopped),
                "running": [c for c in containers if c not in known_stopped],
                "unverified": True,
                "stalled": status == "timeout", "budget": status == "budget"}

    if rest:
        # Full cap, not clipped: the caller gates on having it in hand.
        status, _ = docker_status(
            ["stop", "-t", str(DOCKER_STOP_GRACE), *rest],
            DOCKER_STOP_TIMEOUT, clip=False,
        )
        if status == "timeout":
            return unfinished("timeout")
        if status == "ok":
            known_stopped = list(rest)
    signalled_db = False
    if db:
        status, states = container_states(db)
        if states is None:
            if status in ("timeout", "budget"):
                return unfinished(status)
        else:
            for name in db:
                running, stop_signal = states[name]
                if not running:
                    continue
                status, _ = docker_bounded(
                    ["kill", "--signal", stop_signal or "SIGTERM", name], DOCKER_TIMEOUT,
                )
                if status in ("timeout", "budget"):
                    return unfinished(status)
                signalled_db = True
    wait = DB_STOP_WAIT_SECONDS if signalled_db else 0.0
    if _DEADLINE_ON:
        wait = max(0.0, min(wait, budget_left() - MIN_DOCKER_WINDOW))
    end = time.time() + wait
    poll = 0.5
    while True:
        status, states = container_states(containers)
        if states is None:
            return unfinished(status)
        running = [n for n in containers if states[n][0]]
        # Decide BEFORE sleeping. Checking after the sleep put the last read
        # past `end`, inside the window reserved for it, where docker_bounded()
        # refuses it as "budget" — so a database still shutting down was
        # logged as the budget running out (commit review of d48558c).
        if not running or time.time() + poll >= end:
            return {"stopped": [n for n in containers if n not in running],
                    "running": running, "unverified": False,
                    "stalled": False, "budget": False}
        time.sleep(poll)


# --- modes -------------------------------------------------------------------

def selected_actions() -> tuple[str, ...]:
    """Which actions this run may take. Unset means all; empty means none.

    `if not raw` would have collapsed those two, so SESSION_REAPER_ACTIONS=""
    — the obvious way to write "do nothing" — enabled everything instead. An
    off switch that turns the tool fully on is the worst available default.
    """
    raw = os.environ.get("SESSION_REAPER_ACTIONS")
    if raw is None:
        return ALL_ACTIONS
    wanted = {p.strip() for p in raw.split(",") if p.strip()}
    return tuple(a for a in ALL_ACTIONS if a in wanted)


def _repo_context(cwd: str) -> tuple[str, str] | None:
    cd = common_dir(cwd)
    if cd is None:
        return None
    if (Path(cd) / LOCK_DIRNAME / OVERRIDE_FILENAME).exists():
        return None
    return cwd, cd


def cmd_reap(payload: dict, now: bool = False, report_only: bool = False) -> None:
    """Hook reap, or — with `now` — the hand-run, unthrottled, unbudgeted one.

    `now` drops the throttle and the deadline and NOTHING else: every gate in
    every plan_* function still applies.

    The session-lock set is re-read once between planning and killing, because
    that gap is the wide one — a session can start in a worktree while the
    plan phase is walking the rest of the repo, and it would lose its dev
    server. worktree-reaper.py does the same for the same reason. Tabs and
    stacks get no second read: a dead port and a 24-hour-idle container do not
    become live inside a few hundred milliseconds, and a second `docker ps`
    would cost more budget than it protects.

    Every action is wrapped, so a failure in one cannot take the hook down
    with a traceback or stop the other two. A hook that exits non-zero is a
    visible error in the harness for something the operator did not ask for.
    """
    global _DEADLINE_ON
    if os.environ.get("SESSION_REAPER_OFF") == "1":
        return
    ctx = _repo_context(payload.get("cwd") or os.getcwd())
    if ctx is None:
        return
    cwd, cd = ctx
    if now:
        _DEADLINE_ON = False
    elif throttled(cd):
        return

    actions = selected_actions()
    n_dev = n_dev_children = dev_kb = n_tabs = n_stacks = n_containers = 0
    n_exited = n_survived = n_unverified = n_pending = 0
    signalled: list[dict] = []  # {pid, rss_kb, root, command}
    truncated = False

    if "dev" in actions and not past_deadline():
        try:
            kill, _keep = plan_dev_servers(cwd, cd)
        except Exception as exc:
            kill = []
            log(f"repo={cwd} dev action failed: {exc.__class__.__name__}: {exc}")
        # Re-read the lock set: the plan phase is the wide window, and a session
        # that started in one of these worktrees while it ran would otherwise
        # lose its dev server. Unreadable now means nothing is eligible.
        live_now, live_ok_now = live_session_dirs(cd)
        if kill and not live_ok_now:
            log(f"repo={cwd} session locks became unreadable before killing; skipping")
            kill = []
        # Read who is actually alive before signalling. A zombie (or a pid
        # already gone) is still in the ps snapshot, so it is still in the
        # planned tree, and os.kill on a zombie succeeds. Measured 2026-09-25:
        # esbuild and a workerd sat <defunct> under a wrangler that ignored
        # SIGTERM, and each later pass would have "exited" them again, counted
        # that as progress, and skipped the throttle stamp (commit review of
        # 66cf530). None (ps unreadable) signals everything, as before.
        alive_before = set() if report_only else still_running(
            [r["pid"] for r in kill]
            + [sub["pid"] for r in kill for sub in r.get("tree", ())]
        ) if kill else set()

        def already_gone(pid: int) -> bool:
            return alive_before is not None and pid not in alive_before

        for row in kill:
            if past_deadline():
                truncated = True
                break
            if any(under(d, row["worktree"]) for d in live_now):
                log(
                    f"skip pid={row['pid']} reason=session_started_while_planning "
                    f"worktree={row['worktree']}"
                )
                continue
            if report_only:
                log(
                    f"would stop dev_server pid={row['pid']} "
                    f"worktree={row['worktree']} cmd={row['command']}"
                )
                for sub in row.get("tree", ()):
                    log(
                        f"would stop dev_server_child pid={sub['pid']} "
                        f"root={row['pid']} cmd={sub['command']}"
                    )
                continue
            if already_gone(row["pid"]):
                log(f"dev_server_already_exited pid={row['pid']} cmd={row['command']}")
            elif kill_pid(row["pid"]):
                n_dev += 1
                signalled.append({"pid": row["pid"], "rss_kb": row["rss_kb"],
                                  "root": None, "command": row["command"]})
                log(
                    f"sigterm_dev_server pid={row['pid']} "
                    f"age={fmt_hours(row['age_s'])} rss={row['rss_kb'] // 1024}MB "
                    f"worktree={row['worktree']} cmd={row['command']}"
                )
            else:
                log(f"kill_failed pid={row['pid']} cmd={row['command']}")
            # The subtree goes with the root whether or not the root's own
            # SIGTERM landed: a root that is already gone left these orphaned,
            # and a root whose teardown is racing this loop makes the second
            # signal a no-op. Root first, then parents before children.
            for sub in row.get("tree", ()):
                if already_gone(sub["pid"]):
                    log(
                        f"dev_server_already_exited pid={sub['pid']} "
                        f"root={row['pid']} cmd={sub['command']}"
                    )
                elif kill_pid(sub["pid"]):
                    n_dev_children += 1
                    signalled.append({"pid": sub["pid"], "rss_kb": sub["rss_kb"],
                                      "root": row["pid"], "command": sub["command"]})
                    log(
                        f"sigterm_dev_server_child pid={sub['pid']} "
                        f"root={row['pid']} rss={sub['rss_kb'] // 1024}MB "
                        f"cmd={sub['command']}"
                    )
                else:
                    log(
                        f"kill_failed pid={sub['pid']} root={row['pid']} "
                        f"cmd={sub['command']}"
                    )

    if "tabs" in actions and not past_deadline():
        try:
            close, _keep = plan_tabs()
        except Exception as exc:
            close = []
            log(f"repo={cwd} tabs action failed: {exc.__class__.__name__}: {exc}")
        if report_only:
            for row in close:
                log(f"would close_tab port={row['port']} url={row['url']}")
            close = []
        for row in close:
            if past_deadline():
                truncated = True
                break
            if close_tab(str(row["id"])):
                n_tabs += 1
                log(
                    f"closed_tab port={row['port']} reason=port_not_listening "
                    f"url={row['url']}"
                )
            else:
                log(f"close_tab_failed port={row['port']} url={row['url']}")

    if "stacks" in actions and not past_deadline():
        try:
            # sweep only with the operator present. The hook confines itself to
            # stacks this repo declares; see plan_stacks()'s SCOPE note.
            stop, _keep = plan_stacks(cwd, cd, sweep=now)
        except Exception as exc:
            stop = []
            log(f"repo={cwd} stacks action failed: {exc.__class__.__name__}: {exc}")
        if report_only:
            for row in stop:
                log(
                    f"would stop_stack project={row['project']} "
                    f"containers={len(row['containers'])} "
                    f"names={','.join(row['containers'])}"
                )
            stop = []
        for row in stop:
            # Not clipped, so it runs only with its whole cap in hand. Being cut
            # short here is benign — some containers stay up and the next pass
            # finishes them — but overrunning the harness timeout is not.
            if budget_left() < DOCKER_STOP_TIMEOUT:
                truncated = True
                break
            res = stop_stack(row["containers"])
            n_containers += len(res["stopped"])
            if res["budget"]:
                log(
                    f"stop_stack_unfinished project={row['project']} "
                    f"(hook budget ran out; the next pass continues)"
                )
                truncated = True
                break
            if res["unverified"]:
                log(
                    f"stop_stack_unverified project={row['project']} "
                    f"(docker did not answer; state unknown)"
                )
            elif not res["running"]:
                n_stacks += 1
                log(
                    f"stopped_stack project={row['project']} "
                    f"containers={len(row['containers'])} "
                    f"uptime={fmt_hours(row['uptime_s'])} "
                    f"names={','.join(row['containers'])}"
                )
            else:
                log(
                    f"stop_stack_incomplete project={row['project']} "
                    f"stopped={len(res['stopped'])} "
                    f"still_running={','.join(res['running'])}"
                )
            if res["stalled"]:
                log(
                    f"docker_unresponsive project={row['project']}; "
                    f"skipping the remaining stacks this pass"
                )
                truncated = True
                break

    # Only a process that is gone counts as freed. The reaper never
    # escalates past SIGTERM, so a survivor is named for the operator.
    # This runs LAST, after tabs and stacks, so its wait spends only budget
    # they left: placed right after the signals, a server ignoring SIGTERM
    # held the full grace and could push the stack action past its
    # deadline, where it is skipped without marking the run truncated and
    # the repo is stamped for THROTTLE_HOURS (commit review of cd77c14).
    # Signalled servers also get the tabs and stacks time to exit.
    if signalled:
        survivors, cut_short = confirm_exits([s["pid"] for s in signalled])
        for s in signalled:
            root = f" root={s['root']}" if s["root"] is not None else ""
            rss = f"rss={s['rss_kb'] // 1024}MB"
            if survivors is None:
                n_unverified += 1
                log(f"dev_server_exit_unverified pid={s['pid']}{root} {rss}")
            elif s["pid"] in survivors and cut_short:
                n_pending += 1
                log(
                    f"dev_server_not_yet_exited pid={s['pid']}{root} {rss} "
                    f"(grace cut short by the hook budget)"
                )
            elif s["pid"] in survivors:
                n_survived += 1
                log(
                    f"dev_server_survived_sigterm pid={s['pid']}{root} {rss} "
                    f"cmd={s['command']}"
                )
            else:
                n_exited += 1
                dev_kb += s["rss_kb"]
                log(f"dev_server_exited pid={s['pid']}{root} {rss}")

    # Stamp unless a retry could genuinely do better. worktree-reaper.py's rule:
    # the test is PROGRESS, not truncation — a truncated run that freed nothing
    # would recompute the same thing next turn and, under Codex's per-turn Stop,
    # forever.
    # Confirmed exits, not signals: a server that ignores SIGTERM is not
    # progress, and counting it skipped the stamp on a truncated run, so
    # every later Codex turn re-signalled the same survivors on its whole
    # budget (commit review of f2db075). n_pending is excluded too: a
    # truncated run has no budget left, so its grace is always cut short
    # and every survivor lands there (review of e21607d). A slow teardown
    # that does finish is picked up by the next pass after the throttle.
    # Containers count once each: a stopped one leaves `docker ps`, so the
    # next plan never lists it again.
    progressed = n_exited or n_tabs or n_stacks or n_containers
    if not report_only and not (truncated and progressed):
        touch_stamp(cd)
    log(
        f"repo={cwd} {'reap-now ' if now else ''}{'report-only ' if report_only else ''}"
        f"dev_servers_signalled={n_dev} dev_children_signalled={n_dev_children} "
        f"dev_exited={n_exited} dev_survived={n_survived} "
        + (f"dev_unverified={n_unverified} " if n_unverified else "")
        + (f"dev_not_yet_exited={n_pending} " if n_pending else "")
        + f"dev_rss_freed={dev_kb // 1024}MB "
        f"tabs_closed={n_tabs} stacks_stopped={n_stacks} "
        f"containers_stopped={n_containers} "
        f"elapsed={time.time() - _STARTED_AT:.1f}s"
        + (f" TRUNCATED at {DEADLINE_SECONDS}s budget" if truncated else "")
    )


def _print_tree(row: dict, indent: str = "      ") -> None:
    """The descendants that go with a root, so the operator sees the whole
    tree — the 888 MB workerd sat three levels under a 3 MB wrangler."""
    tree = row.get("tree") or []
    if not tree:
        return
    print(
        f"{indent}tree: {len(tree)} descendant(s), "
        f"{row.get('tree_rss_kb', 0) // 1024}MB, signalled with the root"
    )
    for sub in tree:
        print(f"{indent}  pid={sub['pid']:<7} rss={sub['rss_kb'] // 1024:>5}MB  {sub['command']}")


def cmd_report(cwd: str) -> None:
    global _DEADLINE_ON
    _DEADLINE_ON = False

    cd = common_dir(cwd)
    print(f"repo: {cwd}")
    print(
        f"gates: dev servers orphaned+lockless idle>{DEV_SERVER_IDLE_HOURS}h, "
        f"tabs on a dead local port, stacks unclaimed+up>{STACK_IDLE_HOURS:.0f}h, "
        f"throttle {THROTTLE_HOURS:.0f}h"
    )
    print(f"browser: {CDP_URL}   actions: {','.join(selected_actions())}")
    if cd is None:
        print("NOTE: not a git repo — the dev-server and stack actions need one.")
        sys.exit(0)
    if (Path(cd) / LOCK_DIRNAME / OVERRIDE_FILENAME).exists():
        print(f"NOTE: disabled for this repo ({LOCK_DIRNAME}/{OVERRIDE_FILENAME}).")
    if throttled(cd):
        print("NOTE: currently throttled — a live `reap` would no-op right now.")
    live, live_ok = live_session_dirs(cd)
    print(f"live sessions: {len(live)}{'' if live_ok else '  (SOME LOCKS UNREADABLE)'}")
    for d in live:
        print(f"  {d}")
    print()

    actions = selected_actions()

    if "dev" in actions:
        kill, keep = plan_dev_servers(cwd, cd)
        print(f"[1] dev servers to SIGTERM ({len(kill)}):")
        for row in kill:
            print(
                f"  pid={row['pid']:<7} age={fmt_hours(row['age_s']):>7} "
                f"rss={row['rss_kb'] // 1024:>5}MB  {row['worktree']}"
            )
            print(f"      {row['command']}")
            _print_tree(row)
        if not kill:
            print("  (none)")
        print(f"    keeping ({len(keep)}):")
        for row in keep:
            if row.get("scope") == "action":
                print(f"      ACTION SKIPPED — {row['reason']}")
                continue
            print(
                f"      pid={row['pid']:<7} age={fmt_hours(row['age_s']):>7} "
                f"reason={row['reason']}"
            )
            print(f"        {row['command']}")
            _print_tree(row, indent="        ")
        print()

    if "tabs" in actions:
        close, keep = plan_tabs()
        by_port: dict[object, int] = {}
        for row in close:
            by_port[row["port"]] = by_port.get(row["port"], 0) + 1
        print(f"[2] browser tabs to close ({len(close)}):")
        for port, n in sorted(by_port.items(), key=lambda kv: -kv[1]):
            print(f"  {n:>4} tab(s) on dead local port {port}")
        for row in close:
            print(f"      {row['url']}")
        if not close:
            print("  (none)")
        skipped = [r for r in keep if r.get("scope") == "action"]
        print(f"    keeping ({len(keep) - len(skipped)} page target(s)):")
        for row in skipped:
            print(f"      ACTION SKIPPED — {row['reason']}")
        for row in keep:
            if row.get("scope") == "action":
                continue
            print(f"      reason={row['reason']:<22} {row['url']}")
        print()

    if "stacks" in actions:
        stop, keep = plan_stacks(cwd, cd)
        sweep_stop, _sweep_keep = plan_stacks(cwd, cd, sweep=True)
        extra = [r for r in sweep_stop if r["project"] not in {s["project"] for s in stop}]
        print(f"[3] supabase stacks to stop, database last by its own signal ({len(stop)}):")
        for row in stop:
            print(
                f"  {row['project']}  up {fmt_hours(row['uptime_s'])}, "
                f"created {fmt_hours(row['created_age_s']) if row['created_age_s'] else '?'} ago, "
                f"{len(row['containers'])} container(s)"
            )
        if not stop:
            print("  (none)")
        if extra:
            print(f"    `reap-now` would ALSO stop ({len(extra)}) — "
                  "unclaimed, but declared in no worktree of this repo, so the "
                  "hook leaves them to the operator:")
            for row in extra:
                print(
                    f"      {row['project']}  up {fmt_hours(row['uptime_s'])}, "
                    f"{len(row['containers'])} container(s)"
                )
        print(f"    keeping ({len([r for r in keep if r.get('scope') != 'action'])}):")
        for row in keep:
            if row.get("scope") == "action":
                print(f"      ACTION SKIPPED — {row['reason']}")
                continue
            up = fmt_hours(row["uptime_s"]) if row["uptime_s"] else "?"
            print(
                f"      {row['project']:<36} up {up:>7}  reason={row['reason']}"
            )
    sys.exit(0)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "reap"
    path = next((a for a in sys.argv[2:] if not a.startswith("-")), os.getcwd())
    # Acting needs every word to be understood: --report-only, a mistyped flag or
    # any other SESSION_REAPER_MODE all mean report.
    acting = (os.environ.get("SESSION_REAPER_MODE") in (None, "reap")
              and len(sys.argv) <= (3 if mode == "reap-now" else 2)  # only reap-now takes a path
              and not any(a.startswith("-") for a in sys.argv[2:]))
    if mode == "reap":
        cmd_reap(read_payload(), report_only=not acting)
    elif mode == "reap-now" and acting:
        cmd_reap({"cwd": path}, now=True)
    else:
        # `report`, a reap-now that may not act, or a mode nobody defined. Run by
        # hand from a shell, so it never touches stdin.
        cmd_report(path)
    sys.exit(0)


if __name__ == "__main__":
    main()
