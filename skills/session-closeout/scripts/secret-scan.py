#!/usr/bin/env python3
"""Scan an agent session's transcript for credentials before it is archived.

Why this exists: a closeout replay test (2026-10-07) found that whether a
credential printed into a transcript gets caught depends on the model paying
attention. Opus flagged a token that `pgrep -fl` had printed; two Haiku runs
on the same evidence never mentioned it. A check that rides on attention is a
habit. This makes it a command.

What it reports, never the value or any part of it:
  prefix  a known provider key shape (the pre-commit hook's PATTERNS list)
  assign  NAME=value where NAME looks secret and value looks like a token
  bearer  an Authorization: Bearer header with a token-shaped value
  passwd  a password typed after a label (PW:, password:, Pwd=), even a short one
  url     a credential in a URL's user part (https://user:token@host, https://token@host,
          postgres://app:pw@host), a password even without a digit; the name shown is the host
  live    the value of a secret-named variable in this process's environment
          appears verbatim; this one is certain, rotate it

Exit codes: 0 clean, 1 findings, 2 could not scan. Exit 2 is never "clean".

Usage:
  secret-scan.py --session-id <id>     Claude or Codex session id
  secret-scan.py --transcript <path>   a specific file
  secret-scan.py                       guess the newest session for this cwd

Codex packs a transcript into .jsonl.zst a week after its last write. Those are
read too, by Python 3.14's own module or the zstd command, and a line number is
a line of the unpacked text (`zstd -dc FILE | sed -n 'Np'`). With neither
reader, or a packed file that does not read to its end, the scan exits 2.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# One owner for provider prefixes: the global pre-commit hook. Resolve through
# the symlinks (~/.claude/skills -> dotfiles -> vendor submodule) to the repo.
REPO = Path(__file__).resolve().parents[3]
PATTERN_SOURCE = REPO / "git-hooks" / "pre-commit-secret-scan"

# KEY only as a whole word at the end (API_KEY, SERVICE_ROLE_KEY), so KEYRING_SERVICE is not a secret.
SECRET_NAME = r"[A-Z][A-Z0-9_]*?(?:(?:TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*|_KEY|APIKEY)"
# Matched against decoded text, so [ \t]* and not \s*: a real newline must not
# carry an empty NAME= onto the next line's value. The optional quote after the name covers JSON
# config ("API_KEY": "value"); the one before the value covers export X="value".
ASSIGN = re.compile(rf"(?<![A-Za-z0-9_])({SECRET_NAME})[\"']?[ \t]*[=:][ \t]*[\"']?([^\s\"'\\,;)}}\]`]+)")
BEARER = re.compile(r"Bearer[ \t]+([A-Za-z0-9._~+/=-]+)")
# This script's own report line, "bearer Authorization: Bearer  <file> line N": the file
# name is token-shaped, so without this a rerun reads the last report back from the
# transcript as a new finding (2026-11-28). Only that exact shape is skipped: two spaces
# after Bearer (the report's column gap), then a file name, then " line N".
OWN_REPORT = re.compile(r"Bearer  [A-Za-z0-9._~+/=-]+ line \d")
# A password a person typed or pasted (PW: x, password = x, Pwd=x;), which is too short
# for token_shaped. Only a standalone label: DB_PASSWORD belongs to ASSIGN, and ?pwd= in
# a meeting link is a URL parameter.
PASSWORD = re.compile(r"(?<![A-Za-z0-9_?&])(pw|pwd|passwd|password)[\"']?[ \t]*[=:][ \t]*[\"']?([^\s\"'\\,;)}\]`]+)", re.I)
# A credential in a URL's user part, as `git remote get-url` prints it (2026-11-30: a JWT in
# https://x-access-token:<jwt>@host read clean). Groups: user, password (absent when the
# token is the whole user part), host. The user part stops at / ? # so a path holding @
# (npm scopes, /@handle) is not read as one.
URL_USERINFO = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://([^\s/?#@:\"'`<>\\]*)(?::([^\s/?#@\"'`<>\\]*))?"
    r"@(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)")
# Client-side keys that are public by design (Supabase publishable and anon keys,
# Turnstile site keys, NEXT_PUBLIC_/PUBLIC_ variables), and names that announce a test fixture.
PUBLIC_NAME = re.compile(r"^(?:NEXT_|VITE_)?PUBLIC_|PUBLISHABLE|ANON_KEY$|SITE_KEY$|FAKE|DUMMY|EXAMPLE")
PLACEHOLDER = re.compile(r"redacted|example|placeholder|changeme|your[-_]|xxxx|\*\*\*", re.I)


def load_patterns() -> list[tuple[str, re.Pattern]]:
    text = PATTERN_SOURCE.read_text()
    block = re.search(r"^PATTERNS=\($(.*?)^\)$", text, re.S | re.M)
    if not block:
        raise ValueError(f"no PATTERNS=( ... ) block in {PATTERN_SOURCE}")
    out = []
    for line in block.group(1).splitlines():
        m = re.match(r"\s*'([^']+)'\s*(?:#\s*(.*))?$", line)
        if m:
            out.append(((m.group(2) or m.group(1)).strip(), re.compile(m.group(1))))
    if not out:
        raise ValueError(f"PATTERNS block in {PATTERN_SOURCE} yielded no patterns")
    return out


def token_shaped(value: str) -> bool:
    """A value that looks like a real credential, not a name, path or placeholder."""
    if len(value) < 16 or value[0] in "$<{%/~." or value.startswith(("op://", "http")):
        return False
    if re.fullmatch(r"[A-Z0-9_]+", value) or PLACEHOLDER.search(value):
        return False
    return bool(re.search(r"[0-9]", value) and re.search(r"[A-Za-z]", value)) and len(set(value)) >= 10


def password_shaped(value: str) -> bool:
    """A value a person might use as a password, not a variable, path, call or type name."""
    if len(value) < 8 or value[0] in "$<{%/~." or value.startswith(("op://", "http")) or "(" in value:
        return False
    return not PLACEHOLDER.search(value) and bool(re.search(r"[0-9]", value) and re.search(r"[A-Za-z]", value))


# Words that fill a URL's password slot in docs and templates: [PASSWORD], postgres:postgres,
# x-oauth-basic, projectref. A value made only of these, run together or not, is a placeholder.
SLOT_WORDS = frozenset("""
    your my the db database pg postgres postgresql mysql redis mongo user username name owner
    pass passwd password passphrase pwd pw secret token key api access auth oauth basic x
    project ref id admin root default guest app service role test dev local example here
    insert enter some real actual new value""".split())
SLOT_MAX = max(map(len, SLOT_WORDS))


def slot_word(word: str) -> bool:
    """True when `word` is one or more SLOT_WORDS run together (projectref, mypassword).
    Each step looks back at most SLOT_MAX letters, so a long run of letters stays linear."""
    ok = [True] + [False] * len(word)
    for end in range(1, len(word) + 1):
        ok[end] = any(ok[start] and word[start:end] in SLOT_WORDS for start in range(max(0, end - SLOT_MAX), end))
    return ok[-1]


def url_password_shaped(value: str) -> bool:
    """The password in a URL's user part. That slot holds nothing but a credential, so a value
    with no digit counts too: a passphrase of words and punctuation read clean under
    password_shaped. Placeholders stay out. (2026-12-01: a suspected digit-free password in three
    Supabase URLs turned out to be Supabase's own [YOUR-PASSWORD] slot, which must stay clean.)"""
    if password_shaped(value):
        return True
    if len(value) < 8 or value[0] in "$<{%/~." or "(" in value or PLACEHOLDER.search(value):
        return False
    if re.fullmatch(r"[A-Z0-9_]+", value):  # DB_PASSWORD, an unexpanded variable name
        return False
    return not all(slot_word(w) for w in re.findall(r"[a-z]+", value.lower()))


def live_values() -> list[tuple[str, str]]:
    name = re.compile(rf"^{SECRET_NAME}$")
    return [(k, v) for k, v in os.environ.items() if name.match(k) and len(v) >= 16]


class Unreadable(OSError):
    """A packed transcript that could not be read, or not to its end. An OSError, so it ends as exit 2, never as clean."""


def zstd_reader():
    """What can read a .zst file here: Python's own module (3.14 and newer), the zstd command's path, or None."""
    try:
        from compression import zstd
        return zstd
    except ImportError:
        # launchd starts a job with a PATH that has no Homebrew in it.
        return shutil.which("zstd") or shutil.which("zstd", path="/opt/homebrew/bin:/usr/local/bin")


def is_packed(path: Path) -> bool:
    return path.name.endswith(".jsonl.zst")


def plain_name(path: Path) -> Path:
    """The name a transcript has before Codex packs it."""
    return path.with_suffix("") if is_packed(path) else path


def on_disk(path: Path) -> Path | None:
    """The form of a transcript that is there now, plain first as in Codex, else None. A path noted
    last month, or listed a minute ago, can have the other name today."""
    plain = plain_name(path)
    return next((p for p in (plain, plain.with_name(plain.name + ".zst")) if p.is_file()), None)


def codex_files(root: Path, pattern: str) -> list[Path]:
    """Codex transcripts whose plain name matches, each session once. The plain file wins when both forms exist."""
    found = {plain_name(p): p for p in root.rglob(pattern + ".zst")}
    found.update({p: p for p in root.rglob(pattern)})
    return list(found.values())


def packed_lines(path: Path):
    """The lines of a packed transcript. Raises Unreadable when it does not read to its end."""
    reader = zstd_reader()
    if reader is None:
        raise Unreadable(f"cannot read {path}: no zstd; use Python 3.14 or newer, or install the zstd command")
    if not isinstance(reader, str):
        try:
            with reader.open(path, "rt", encoding="utf-8", errors="replace") as fp:
                yield from fp
        except (reader.ZstdError, EOFError) as exc:
            raise Unreadable(f"cannot read {path}: {exc}") from exc
        return
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen([reader, "-q", "-dc", "--", str(path)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=errors, encoding="utf-8", errors="replace")
        finished = False
        try:
            yield from proc.stdout
            finished = True
        finally:  # a caller that stops early must not leave the command running
            proc.stdout.close()
            if not finished:
                proc.kill()
            status = proc.wait()
        if status:
            raise Unreadable(f"cannot read {path}: zstd stopped with status {status}")


def open_lines(path: Path):
    return packed_lines(path) if is_packed(path) else path.open(errors="replace")


def session_files(main: Path) -> tuple[list[Path], list[Path]]:
    """The transcript plus what Claude stores beside it: subagent transcripts and
    large tool outputs that were saved to disk with only a preview kept inline.
    Also returns folders that could not be listed; rglob would skip them silently."""
    files, unlisted = [main], []
    side = plain_name(main).with_suffix("")
    if side.is_dir():
        for root, _dirs, names in os.walk(side, onerror=lambda e: unlisted.append(Path(e.filename))):
            files += sorted(Path(root) / n for n in names)
    return files, unlisted


def resolve(session_id: str | None, transcript: str | None, cwd: Path) -> tuple[Path, str]:
    home = Path.home()
    if transcript:
        given = Path(transcript).expanduser()
        return on_disk(given) or given, "given"
    if session_id and not session_id.startswith("${"):
        hits = list((home / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))
        hits += codex_files(home / ".codex" / "sessions", f"rollout-*-{session_id}.jsonl")
        if hits:
            return max(hits, key=lambda p: p.stat().st_mtime), "session id"
        raise FileNotFoundError(f"no transcript for session id {session_id}")
    # Guess: the newest Claude or Codex transcript whose cwd is this one.
    candidates = []
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(cwd))
    candidates += list((home / ".claude" / "projects" / slug).glob("*.jsonl"))
    unread = 0
    for p in sorted(codex_files(home / ".codex" / "sessions", "rollout-*.jsonl"), key=lambda p: p.stat().st_mtime)[-50:]:
        try:
            with contextlib.closing(open_lines(p)) as fp:
                meta = json.loads(next(iter(fp), ""))
        except Unreadable:
            unread += 1
            continue
        except (OSError, ValueError):
            continue
        payload = meta.get("payload") if isinstance(meta, dict) else None
        if isinstance(payload, dict) and payload.get("cwd") == str(cwd):
            candidates.append(p)
    note = f"; {unread} packed Codex transcript(s) could not be read" if unread else ""
    if not candidates:
        raise FileNotFoundError(f"no transcript found for cwd {cwd}{note}; pass --session-id or --transcript")
    return (max(candidates, key=lambda p: p.stat().st_mtime),
            f"guessed from cwd (newest){note}; confirm it is this session")


def strings(node) -> list[str]:
    if isinstance(node, str):
        # An MCP tool returns JSON as text, so a transcript holds JSON inside a
        # JSON string. One decode leaves that text's newlines as backslash-n,
        # which glues a "PW:" label to the end of the line before it.
        if node.lstrip()[:1] in ("{", "["):
            try:
                return strings(json.loads(node))
            except ValueError:
                pass
        return [node]
    if isinstance(node, dict):
        # Keep the key beside a string value: a tool call's input object
        # {"API_KEY": "..."} has to read as API_KEY: ... for the assign rule.
        out = []
        for k, v in node.items():
            parts = strings(v)
            out += [f"{k}: {v}"] if parts == [v] else parts
        return out
    if isinstance(node, list):
        return [s for item in node for s in strings(item)]
    return []


def decoded(line: str) -> str:
    """A transcript line as the text it holds. JSONL stores a newline as the two
    characters backslash-n and a quote as backslash-quote, which hides
    `cat .env` output and quoted assignments from a raw-line match."""
    try:
        return "\n".join(strings(json.loads(line)))
    except (ValueError, RecursionError):  # nested too deep to decode: scan it as text
        return line


def binary(path: Path) -> bool:
    """A NUL byte in the first 8 KB, as git decides; an image saved beside the transcript is binary."""
    with path.open("rb") as fp:
        return b"\0" in fp.read(8192)


def scan(files: list[Path], main_file: Path) -> tuple[list[tuple[str, str, Path, list[int]]], list[Path]]:
    patterns = load_patterns()
    live = live_values()
    found: dict[tuple[str, str, Path], list[int]] = {}

    def add(kind: str, name: str, path: Path, n: int) -> None:
        lines = found.setdefault((kind, name, path), [])
        if not lines or lines[-1] != n:
            lines.append(n)

    skipped = []
    for path in files:
        try:
            # Random bytes can spell a two-letter label, so passwd reads text files only.
            # A packed transcript is text once unpacked; its own bytes would look binary.
            text = is_packed(path) or not binary(path)
            fp = open_lines(path)
        except OSError:
            if path == main_file:
                raise  # an unread transcript is an error, never clean
            skipped.append(path)
            continue
        with contextlib.closing(fp):
            for n, raw in enumerate(fp, 1):
                line = decoded(raw)
                for label, rx in patterns:
                    # Skip low-variety filler (a prefix padded with one repeated letter) and placeholders.
                    if any(len(set(m.group(0))) >= 10 and not PLACEHOLDER.search(m.group(0))
                           for m in rx.finditer(line)):
                        add("prefix", label, path, n)
                for m in ASSIGN.finditer(line):
                    if not PUBLIC_NAME.search(m.group(1)) and token_shaped(m.group(2)):
                        add("assign", m.group(1), path, n)
                for m in BEARER.finditer(line):
                    if token_shaped(m.group(1)) and not OWN_REPORT.match(line, m.start()):
                        add("bearer", "Authorization: Bearer", path, n)
                for m in PASSWORD.finditer(line) if text else ():
                    if password_shaped(m.group(2)):
                        add("passwd", m.group(1), path, n)
                for m in URL_USERINFO.finditer(line):
                    user, pw, host = m.groups()
                    # Either part can be the credential: a token as the user with filler after it
                    # (https://<token>:x-oauth-basic@github.com) is GitHub's documented form. A
                    # password is held to the passwd rule, so text files only.
                    if token_shaped(user) or (pw and text and url_password_shaped(pw)):
                        add("url", host, path, n)
                for name, value in live:
                    if value in line:
                        add("live", name, path, n)
    return [(k, nm, p, ln) for (k, nm, p), ln in found.items()], skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--session-id")
    ap.add_argument("--transcript")
    args = ap.parse_args()
    try:
        main_file, how = resolve(args.session_id, args.transcript, Path.cwd())
        if not main_file.is_file():
            raise FileNotFoundError(f"transcript not found: {main_file}")
        files, unlisted = session_files(main_file)
        findings, skipped = scan(files, main_file)
        skipped += unlisted
    except (OSError, ValueError, re.error) as exc:
        print(f"SECRET_SCAN_ERROR: {exc}. This is not a clean result.")
        return 2
    print(f"Scanned: {main_file} ({how}; {len(files) - len(skipped)} file(s))")
    for p in skipped:
        print(f"  could not read {p}; it was not scanned")
    if not findings and skipped:
        print("SECRET_SCAN_ERROR: some files could not be read. This is not a clean result.")
        return 2
    if not findings:
        print("SECRET_SCAN_CLEAN: no credential-shaped values found.")
        return 0
    order = {"live": 0, "prefix": 1, "assign": 2, "url": 3, "passwd": 4, "bearer": 5}
    print(f"SECRET_SCAN_FINDINGS: {len(findings)}. Values are never printed.")
    for kind, name, path, lines in sorted(findings, key=lambda f: (order[f[0]], f[1])):
        where = path.name if path == main_file else str(path.relative_to(plain_name(main_file).with_suffix("")))
        shown = ",".join(map(str, lines[:5])) + (f" (+{len(lines) - 5} more)" if len(lines) > 5 else "")
        print(f"  {kind:<6} {name}  {where} line {shown}")
    if any(f[0] == "live" for f in findings):
        print("A 'live' finding is a current credential printed into this transcript: rotate it.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
