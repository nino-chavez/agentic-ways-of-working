#!/usr/bin/env python3
"""Read-cost guard — cut token waste from oversized images and redundant re-reads.

Session-log audit (2026-07, 60 days) showed two Read patterns dominating input
tokens: (1) full-resolution screenshots/images fed to high-res vision models at
up to ~4.8k tokens each when a ~1000px copy carries the same information for
~900, and (2) files read again in the same session (worst case: one file read
184x). Every wasted token is then replayed on each later turn, at the cached
price, so trimming at the Read boundary compounds. docs/token-audit.md has the
measured rates, including a correction to the first published ones.

One subcommand (check), wired to PreToolUse (matcher "Read"). Two branches:

  image  — target is a large raster image: downscale a copy (sips -Z, macOS
           native) into a cache dir and DENY once, pointing at the copy. If
           full resolution is genuinely needed, the immediate retry of the
           same path is ALLOWED (pending-retry escape).
  text   — target was already read this session and its mtime is unchanged
           within a freshness window: DENY once with a cite-from-context
           reminder. The immediate retry is ALLOWED — post-compaction re-reads
           are legitimate (the content really is gone from context), so this
           is friction for the reflexive re-read, not a wall.

Fail-open by design: missing file, sips failure, unparseable payload, state
I/O error => allow. Bounded reads (offset/limit) and PDFs are exempt — an
agent already reading surgically is not the problem. Escape hatch:
  touch ~/.claude/cache/read-guard/.guard-off

Pure stdlib + sips. Portability: the image branch shells out to `sips`
(macOS-native); on platforms without it the subprocess call fails and the
branch fails open -- the text branch (redundant re-reads) is fully portable.
Wire via settings.json (the repo's install.sh does this):
  PreToolUse (matcher "Read") -> python3 ~/.claude/hooks/read-guard.py
"""
from __future__ import annotations

import hashlib
import datetime
import fcntl
import json
import os
import subprocess
import sys
import time
import stat
from pathlib import Path

CACHE_DIR = Path.home() / ".claude" / "cache" / "read-guard"
STATE_DIR = CACHE_DIR / "sessions"
OVERRIDE_FILE = CACHE_DIR / ".guard-off"
FAILURE_LOG = Path.home() / ".claude" / "cache" / "guard-failures.log"
FAILURE_LOG_MAX = 256 * 1024
GUARD_NAME = "read-guard"

MAX_EDGE = 1000              # px; downscale target (~1.0MP => ~1.3k tokens max)
TRIGGER_EDGE = 1400          # only deny above this — below it the saving vs the
                             # downscaled copy is too small to justify a bounce
SIZE_PROBE_BYTES = 200_000   # skip dimension probe for images smaller than this
REREAD_WINDOW = 10 * 60      # only guard re-reads this recent; older => likely
                             # compacted away, allow silently
STATE_MAX_AGE = 48 * 3600    # prune session state files older than this
IMAGE_CACHE_MAX_AGE = 7 * 24 * 3600

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff", ".heic"}
EXEMPT_EXTS = {".pdf"}       # Read uses a pages param; range varies per call


# --- plumbing ------------------------------------------------------------------

def log_failure(stage: str, exc: BaseException) -> None:
    """Record a failed check without exposing hook input or changing its result."""
    try:
        tb = exc.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        line = tb.tb_lineno if tb else 0
        record = "%s guard=%s stage=%s exception=%s line=%d\n" % (
            datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            GUARD_NAME, stage, type(exc).__name__, line)
        FAILURE_LOG.parent.mkdir(parents=True, exist_ok=True)
        before = os.lstat(str(FAILURE_LOG)) if FAILURE_LOG.exists() else None
        if before is not None and not stat.S_ISREG(before.st_mode):
            return
        flags = os.O_RDWR | os.O_APPEND | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(FAILURE_LOG), flags, 0o600)
        try:
            after = os.fstat(fd)
            if not stat.S_ISREG(after.st_mode) or (before is not None and before.st_ino != after.st_ino):
                return
            fcntl.flock(fd, fcntl.LOCK_EX)
            size = os.fstat(fd).st_size
            if size + len(record) > FAILURE_LOG_MAX:
                os.lseek(fd, max(0, size - FAILURE_LOG_MAX // 2), os.SEEK_SET)
                kept = os.read(fd, FAILURE_LOG_MAX // 2)
                cut = kept.find(b"\n")
                kept = kept[cut + 1:] if cut >= 0 else kept
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, kept)
            os.write(fd, record.encode("ascii", "replace"))
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
    except Exception:
        pass

def read_payload() -> dict:
    try:
        payload = json.load(sys.stdin)
    except Exception as exc:
        log_failure("payload", exc)
        return {}
    # Valid JSON that isn't an object (null, [], "str", 123) parses fine and
    # then blows up on .get() — fail open on shape too, not just on syntax.
    if not isinstance(payload, dict):
        log_failure("payload", TypeError("payload is not an object"))
        return {}
    return payload


def allow() -> None:
    sys.exit(0)


def deny(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))
    sys.exit(0)


# --- per-session state (path -> last-read record) --------------------------------

def state_path(session_id: str) -> Path:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_") or "unknown"
    return STATE_DIR / f"{safe}.json"


def load_state(session_id: str) -> dict:
    try:
        state = json.loads(state_path(session_id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}  # the session's first read
    except Exception as exc:
        log_failure("state-load", exc)
        return {}
    return state if isinstance(state, dict) else {}


def save_state(session_id: str, state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        p = state_path(session_id)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(p)
    except Exception as exc:
        log_failure("state-save", exc)


def prune_old_files(directory: Path, max_age: float) -> None:
    now = time.time()
    try:
        for f in directory.iterdir():
            try:
                if f.is_file() and now - f.stat().st_mtime > max_age:
                    f.unlink()
            except FileNotFoundError:
                pass  # another session pruned it first
            except Exception as exc:
                log_failure("state-prune", exc)
    except Exception as exc:
        log_failure("state-prune", exc)


# --- image branch ----------------------------------------------------------------

def image_dims(path: str) -> tuple[int, int] | None:
    try:
        r = subprocess.run(
            ["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as exc:
        log_failure("image-probe", exc)
        return None
    if r.returncode != 0:
        return None
    w = h = None
    for line in r.stdout.splitlines():
        line = line.strip()
        if line.startswith("pixelWidth:"):
            w = int(line.split(":")[1])
        elif line.startswith("pixelHeight:"):
            h = int(line.split(":")[1])
    return (w, h) if w and h else None


def downscaled_copy(src: str, mtime: float) -> Path | None:
    """Downscale src to MAX_EDGE long edge in the cache dir; reuse if present."""
    ext = os.path.splitext(src)[1].lower()
    if ext == ".heic":
        ext = ".jpg"  # normalize; sips converts on the fly via -s format
    key = hashlib.sha1(f"{src}:{int(mtime)}:{MAX_EDGE}".encode()).hexdigest()[:16]
    dst = CACHE_DIR / f"{key}{ext}"
    if dst.exists():
        return dst
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        prune_old_files(CACHE_DIR, IMAGE_CACHE_MAX_AGE)
        args = ["sips", "-Z", str(MAX_EDGE)]
        if os.path.splitext(src)[1].lower() == ".heic":
            args += ["-s", "format", "jpeg"]
        r = subprocess.run(
            [*args, src, "--out", str(dst)],
            capture_output=True, text=True, timeout=30,
        )
    except Exception as exc:
        log_failure("image-copy", exc)
        return None
    return dst if r.returncode == 0 and dst.exists() else None


def image_deny_reason(src: str, dims: tuple[int, int], dst: Path) -> str:
    w, h = dims
    approx_full = min((w * h), 2576 * 1456) // 750
    return "\n".join([
        "Read-cost guard: oversized image.",
        "",
        f"  {src} is {w}x{h} (~{approx_full:,} image tokens at this size).",
        f"  A {MAX_EDGE}px downscaled copy has been written to:",
        "",
        f"    {dst}",
        "",
        "Read that copy instead — for screenshots and layout/design review it carries",
        "the same information at a fraction of the token cost, and it stays in context",
        "for the rest of the session.",
        "",
        "If full-resolution detail is genuinely required (fine texture, small text,",
        "pixel-level QC), re-run this exact Read — the retry will be allowed.",
    ])


# --- text branch -------------------------------------------------------------------

def text_deny_reason(path: str, last_ts: float) -> str:
    ago = max(1, int((time.time() - last_ts) // 60))
    return "\n".join([
        "Read-cost guard: redundant re-read.",
        "",
        f"  {path} was already read {ago} minute(s) ago in this session and has not",
        "  changed on disk since (mtime identical). Its contents should still be in",
        "  your context — cite from what you already have.",
        "",
        "If you need a specific section of a large file, use offset/limit instead of",
        "re-reading the whole file. If the content is genuinely no longer in context",
        "(e.g. dropped by compaction), re-run this exact Read — the retry will be",
        "allowed.",
    ])


# --- check -------------------------------------------------------------------------

def cmd_check(payload: dict) -> None:
    if payload.get("tool_name") != "Read":
        allow()
    if OVERRIDE_FILE.exists():
        allow()

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}  # `or {}` alone lets a truthy non-dict through to .get()
    path = tool_input.get("file_path")
    if not isinstance(path, str) or not path:
        allow()
    path = os.path.abspath(os.path.expanduser(path))

    # Reads of our own downscaled copies are always allowed.
    try:
        if Path(path).parent == CACHE_DIR:
            allow()
    except Exception as exc:
        log_failure("cache-path", exc)

    try:
        st = os.stat(path)
    except OSError:
        allow()  # missing file => let Read produce its own error

    ext = os.path.splitext(path)[1].lower()
    if ext in EXEMPT_EXTS:
        allow()

    session_id = payload.get("session_id") or "unknown"
    state = load_state(session_id)
    entry = state.get(path)
    if not isinstance(entry, dict):
        entry = {}
    now = time.time()

    # Pending-retry escape (both branches): the immediately-prior attempt on this
    # path was denied and the file is unchanged => this is the deliberate retry.
    if entry.get("pending_retry") and entry.get("mtime") == st.st_mtime:
        entry.update({"ts": now, "pending_retry": False})
        state[path] = entry
        save_state(session_id, state)
        allow()

    if ext in IMAGE_EXTS:
        # Small files can't be over the edge threshold at screenshot-like aspect
        # ratios; skip the dimension probe entirely.
        if st.st_size < SIZE_PROBE_BYTES:
            allow()
        dims = image_dims(path)
        if dims is None or max(dims) <= TRIGGER_EDGE:
            allow()
        dst = downscaled_copy(path, st.st_mtime)
        if dst is None:
            allow()  # sips failed => fail open
        state[path] = {"mtime": st.st_mtime, "ts": now, "pending_retry": True}
        save_state(session_id, state)
        deny(image_deny_reason(path, dims, dst))

    # Text branch. Surgical reads are exempt — offset/limit callers are already
    # doing the right thing.
    if "offset" in tool_input or "limit" in tool_input:
        entry.update({"mtime": st.st_mtime, "ts": now, "pending_retry": False})
        state[path] = entry
        save_state(session_id, state)
        allow()

    prev_mtime = entry.get("mtime")
    prev_ts = entry.get("ts") or 0
    if prev_mtime == st.st_mtime and (now - prev_ts) < REREAD_WINDOW:
        state[path] = {"mtime": st.st_mtime, "ts": prev_ts, "pending_retry": True}
        save_state(session_id, state)
        deny(text_deny_reason(path, prev_ts))

    # First read, changed file, or stale-enough re-read (likely compacted away).
    state[path] = {"mtime": st.st_mtime, "ts": now, "pending_retry": False}
    save_state(session_id, state)
    prune_old_files(STATE_DIR, STATE_MAX_AGE)
    allow()


def main() -> None:
    try:
        cmd_check(read_payload())
    except SystemExit:
        raise
    except Exception as exc:
        log_failure("check", exc)
    sys.exit(0)


if __name__ == "__main__":
    main()
