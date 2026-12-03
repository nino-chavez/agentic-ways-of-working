#!/usr/bin/env python3
"""public-content-guard — keep private names out of a public repository.

A secret scan catches keys. It does not catch a client's name in a comment, a
private repository's name in a test fixture or a home path in an example, and
public history cannot be cleaned once it is pushed. This guard fails when a
line on its way to a public repo contains a marker you listed.

Your markers stay out of the repo. They live one per line in
~/.config/public-content-guard/markers.txt, or the file $PUBLIC_CONTENT_MARKERS
names. The alternative was a hashed list inside the repo. A short name hashed
without a secret can be confirmed by guessing it, so the list stays outside.

A repo opts in by tracking a .public-content-guard file at its root. That file
is data, never code. It may hold:

    allow: some phrase         this phrase is fine here, such as a public handle
    allow-path: docs/old/*     skip paths matching this glob, name and contents
    require-markers: yes       block staged commits without a marker list

An allowed phrase lets through only a marker that sits wholly inside it. With
`allow: acme widgets labs`, the marker `acme widgets` passes in "acme-widgets-labs"
and still fails everywhere else.

Matching: a line is lowercased and split on everything that is not a letter or
a digit. A marker matches when its words appear as a run. The marker
`acme widgets` matches "Acme-Widgets", "acme_widgets" and "ACME widgets", and
does not match "acme" on its own. File paths are matched the same way. So are
commit messages under --range.

    public-content-guard.py --staged        lines the staged change adds (the pre-commit hook runs this)
    public-content-guard.py --tree          every tracked file
    public-content-guard.py --range A..B    every commit in the range: added lines, paths and messages
    public-content-guard.py --self-test     prove the scan can fail

Exit 0 means clean, 1 means a marker was found, 2 means the scan could not
run. With no marker file there is nothing to check: --staged says so and exits
0, so a contributor who has no list is not blocked. A tracked
`require-markers: yes` line makes --staged exit 2 instead. Unknown values also
require markers. --tree and --range exit 2 in that case, and --require-markers
makes --staged do the same.

Limits, stated plainly: it finds only the markers you listed, spelled as you
listed them, so `acmewidgets` needs its own line. Words are ASCII letters and
digits; any other character splits a word. A binary file has its path checked
and its contents left unread, and git treats UTF-16 text as binary. Run --range before the first
push of a branch, because a pushed commit stays public even after a later
commit removes the line. Bypass for one commit: git commit --no-verify.
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path

OPT_IN = ".public-content-guard"
SPLIT = re.compile(r"[^a-z0-9]+")
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def marker_file():
    return Path(os.environ.get("PUBLIC_CONTENT_MARKERS") or Path.home() / ".config/public-content-guard/markers.txt")


def words(text):
    return [w for w in SPLIT.split(text.lower()) if w]


def phrases(lines, prefix=""):
    """Word tuples from lines; `#` starts a comment. With a prefix, only lines that carry it."""
    out = set()
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if prefix:
            if not line.startswith(prefix):
                continue
            line = line[len(prefix):]
        w = tuple(words(line))
        if w:
            out.add(w)
    return sorted(out)


def config_lines(top, staged=False):
    """The opt-in data, from the staged version while scanning staged content."""
    f = Path(top) / OPT_IN
    if staged:
        try:
            return git("show", f":{OPT_IN}").splitlines()
        except RuntimeError:
            return []
    if not f.is_file():
        return []
    return f.read_text(errors="replace").splitlines()


def rules(top, staged=False):
    """(allowed phrases, allowed path globs) from the repo's opt-in file."""
    lines = config_lines(top, staged)
    globs = [l.split("#", 1)[0].strip()[len("allow-path:"):].strip() for l in lines if l.strip().startswith("allow-path:")]
    return phrases(lines, "allow:"), [g for g in globs if g]


def requires_markers(top, staged=False):
    """Whether the repo requires a local marker list for staged commits."""
    for line in config_lines(top, staged):
        text = line.split("#", 1)[0].strip()
        if text.startswith("require-markers:"):
            return text[len("require-markers:"):].strip().lower() != "no"
    return False


def spans(ws, phrase):
    n = len(phrase)
    return [(i, i + n) for i in range(len(ws) - n + 1) if tuple(ws[i:i + n]) == phrase]


def find(text, markers, allow=()):
    """The markers present in text as a run of words. An occurrence that sits wholly inside an allowed phrase is let through."""
    ws = words(text)
    ok = [s for a in allow for s in spans(ws, a)]
    return [" ".join(m) for m in markers
            if any(not any(a <= i and j <= b for a, b in ok) for i, j in spans(ws, m))]


def skipped(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)


def git(*args):
    p = subprocess.run(["git", "-c", "core.quotePath=false", *args], capture_output=True)
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return p.stdout.decode(errors="replace")


def added_lines(diff):
    """(path, line number, text) for every line a unified diff adds.

    A hunk header says how many lines the hunk removes and adds, and the parser
    counts them off. So a removed line that reads "-- x" and an added line that
    reads "++ x" are content, never a file header. Only a line feed ends a
    line: a stray carriage return or form feed inside one does not split it.
    """
    path, n, minus, plus = None, 0, 0, 0
    for line in diff.split("\n"):
        if minus or plus:
            c = line[:1]
            if c == "+" and plus:
                if path:
                    yield path, n, line[1:]
                n, plus = n + 1, plus - 1
                continue
            if c == "-" and minus:
                minus -= 1
                continue
            if c == "\\":  # "\ No newline at end of file"
                continue
            minus = plus = 0  # out of step with the header: read this line as a header instead
        m = HUNK.match(line)
        if m:
            minus = 1 if m.group(1) is None else int(m.group(1))
            n = int(m.group(2))
            plus = 1 if m.group(3) is None else int(m.group(3))
        elif line.startswith("+++ "):
            path = None if line[4:] == "/dev/null" else line[4:].split("/", 1)[-1]


def scan_paths(paths, markers, allow, globs, where=""):
    return [f"{where}{p} (the path)  {m}" for p in paths if p and not skipped(p, globs) for m in find(p, markers, allow)]


def scan_added(diff, markers, allow, globs, where=""):
    return [f"{where}{path}:{n}  {m}" for path, n, text in added_lines(diff)
            if not skipped(path, globs) for m in find(text, markers, allow)]


FILTER = ("--no-renames", "--diff-filter=ACMRT")  # a renamed file shows as a new file: its path and every line are read


def scan_staged(markers, allow, globs):
    names = git("diff", "--cached", "--name-only", "-z", *FILTER).split("\0")
    return (scan_paths(names, markers, allow, globs)
            + scan_added(git("diff", "--cached", "-U0", "--no-color", *FILTER), markers, allow, globs))


def scan_tree(top, markers, allow, globs):
    hits = []
    for path in filter(None, git("ls-files", "-z").split("\0")):
        if skipped(path, globs):
            continue
        hits += scan_paths([path], markers, allow, [])
        f = Path(top) / path
        if not f.is_file() or f.is_symlink():
            continue
        data = f.read_bytes()
        if b"\0" in data[:8000]:
            continue  # binary
        for n, line in enumerate(data.decode(errors="replace").split("\n"), 1):
            hits += [f"{path}:{n}  {m}" for m in find(line, markers, allow)]
    return hits


def scan_range(rng, markers, allow, globs):
    hits = []
    for sha in git("rev-list", "--reverse", rng).split():
        where = f"commit {sha[:9]} "
        for n, line in enumerate(git("log", "-1", "--format=%B", sha).split("\n"), 1):
            hits += [f"{where}message:{n}  {m}" for m in find(line, markers, allow)]
        show = ("show", "--format=", "-m", "--first-parent", *FILTER, sha)
        hits += scan_paths(git(*show, "--name-only", "-z").replace("\n", "\0").split("\0"), markers, allow, globs, where)
        hits += scan_added(git(*show, "-U0", "--no-color"), markers, allow, globs, where)
    return hits


def self_test():
    markers = phrases(["acme widgets", "zorgcorp  # an org", "# only a comment", "home dir"])
    allow = phrases(["allow: zorgcorp labs", "note: ignored"], "allow:")
    cases = [
        ("worked example from Acme-Widgets", ["acme widgets"]),
        ("ACME_WIDGETS and acme widgets again", ["acme widgets"]),
        ("acme alone and widgets alone are fine", []),
        ("per the ZorgCorp docs", ["zorgcorp"]),
        ("the public ZorgCorp-Labs handle", []),
        ("zorgcorp labs is fine, bare zorgcorp is not", ["zorgcorp"]),
        ("a zorgcorp-labs widgets note", []),
        ("acme widgets labs", ["acme widgets"]),
        ("/home/dir/project", ["home dir"]),
        ("zorgcorporate is another word", []),
    ]
    bad = [(text, find(text, markers, allow), want) for text, want in cases if find(text, markers, allow) != want]
    diff = ("--- /dev/null\n+++ b/docs/a.md\n@@ -0,0 +3,2 @@\n+clean\n+see zorgcorp\n"
            "--- a/q.sql\n+++ b/q.sql\n@@ -7 +7 @@\n--- old note\n+++ acme widgets\n\\ No newline at end of file\n"
            "--- a/x\n+++ /dev/null\n")
    got = scan_added(diff, markers, allow, ["skip/*"])
    want = ["docs/a.md:4  zorgcorp", "q.sql:7  acme widgets"]
    paths = scan_paths(["docs/acme-widgets.png", "skip/zorgcorp.md", ""], markers, allow, ["skip/*"])
    if bad or got != want or paths != ["docs/acme-widgets.png (the path)  acme widgets"] or scan_added(diff, markers, allow, ["*"]):
        print("public-content-guard self-test: FAIL", bad, got, paths, file=sys.stderr)
        return 1
    print("public-content-guard self-test: PASS")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="scan the lines the staged change adds")
    mode.add_argument("--tree", action="store_true", help="scan every tracked file")
    mode.add_argument("--range", metavar="A..B", help="scan every commit in a range: added lines, paths and messages")
    mode.add_argument("--self-test", action="store_true", help="prove the scan can fail")
    ap.add_argument("--require-markers", action="store_true", help="exit 2 when there is no marker file, in every mode")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()

    try:
        top = git("rev-parse", "--show-toplevel").strip()
        require = args.require_markers or (args.staged and requires_markers(top, staged=True))
        mf = marker_file()
        lenient = args.staged and not require
        if not mf.is_file():
            print(f"public-content-guard: no marker list at {mf}; "
                  "create it with one marker per line, or set PUBLIC_CONTENT_MARKERS.", file=sys.stderr)
            return 0 if lenient else 2
        markers = phrases(mf.read_text(errors="replace").split("\n"))
        if not markers:
            print(f"public-content-guard: {mf} lists no markers; "
                  "add one marker per line, or set PUBLIC_CONTENT_MARKERS.", file=sys.stderr)
            return 0 if lenient else 2
        allow, globs = rules(top, staged=args.staged)
        if args.staged:
            hits = scan_staged(markers, allow, globs)
        elif args.tree:
            hits = scan_tree(top, markers, allow, globs)
        else:
            hits = scan_range(args.range, markers, allow, globs)
    except (RuntimeError, OSError) as e:
        print(f"public-content-guard: could not scan: {e}", file=sys.stderr)
        return 2
    if not hits:
        if not args.staged:
            print(f"public-content-guard: clean ({len(markers)} markers checked)")
        return 0
    print(f"\n  BLOCKED: {len(hits)} place(s) carry a name from your private marker list.\n", file=sys.stderr)
    for h in hits[:40]:
        print(f"    {h}", file=sys.stderr)
    if len(hits) > 40:
        print(f"    … and {len(hits) - 40} more", file=sys.stderr)
    print(f"""
  This repository is public, and a pushed commit stays public. Reword the
  line, or use a neutral stand-in in a fixture.

  A phrase that is fine here, such as a public handle? Add it to
  {OPT_IN} at the repo root:
    allow: some phrase

  Last resort, exempts the whole commit:
    git commit --no-verify
""", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
