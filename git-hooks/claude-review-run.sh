#!/usr/bin/env bash
# Background worker: reviews a single commit with Claude Code, billed to the
# logged-in Claude subscription, and writes the result to <git-dir>/last-review.md.
# Every finished review also appends a machine-readable row to history.tsv in
# CLAUDE_REVIEW_HISTORY_DIR, keeping non-PASS reviews there as separate files.
#
# Args: <repo-toplevel> <commit-sha> [lock-dir]
#   The sha may be short or any commit-ish; it is resolved to the full sha
#   first. One that names no commit exits 1 and leaves last-review.md alone.
#   lock-dir is for the post-commit hook: the lock it took with --lock for the
#   run it starts in the background.
#
# One review per checkout at a time. <git-dir>/claude-review.lock is a
# directory; whoever creates it holds the lock, and its `owner` file names the
# holder as "<pid> <sha>". A run started by hand takes the lock itself. When a
# review is already running there it waits for that one to finish, and if that
# review was of the same commit and ended PASS or CHANGES it reports that
# verdict and does not review again. A lock is taken over once the process it
# names has exited, or once it is over 30 minutes old (a hung run, or one that
# stopped before it named itself).
#   --lock <repo>   one try, no waiting: print the lock dir and exit 0, or
#                   exit 1 while a review is running there
#
# Each run writes its own work files (last-review.md.<pid>.tmp*) and renames
# the finished review into place. So last-review.md is always one whole review:
# the previous one until this one is finished, never two runs' text mixed.
#
# Env:
#   CLAUDE_REVIEW_DRY=1        skip the claude call (wiring test, no quota spend)
#   CLAUDE_REVIEW_POLL         seconds a waiting run sleeps between looks at the
#                              lock (default 2)
#   CLAUDE_REVIEW_HINTS_DIR    folder of hint commands (default
#                              ${XDG_CONFIG_HOME:-~/.config}/claude-review/hints.d)
#   CLAUDE_REVIEW_HINT_TIMEOUT seconds each hint command may run (default 60)
#
# Hints: each executable file in the hints folder is run as `<cmd> <repo> <sha>`
# before the review. Whatever it prints to stdout is passed to the reviewer as
# unverified hints to confirm or dismiss, and kept at the end of last-review.md
# under "Hints given to the reviewer". Exit status is ignored, so a command that
# should stay quiet must print nothing; one that runs past the time limit is
# killed. A hint never sets the verdict. The folder is per machine; this
# repository ships none.
#
# Contract for consumers: the first body line of last-review.md is exactly
#   VERDICT: <WORD> <full commit sha>
# where WORD is one of
#   PASS      no significant issues                          exit 0
#   CHANGES   findings follow                                exit 0
#   INVALID   the reviewer answered but gave no verdict line exit 2
#   FAILED    the reviewer did not finish (auth, crash, ...) exit 1
# This script writes exactly one line starting with "VERDICT:"; any such line
# inside the reviewer's own text is quoted ("> VERDICT: ..."). A dry run writes
# no VERDICT line. The sha is on the line because post-commit skips a commit
# that lands while an earlier review is still running, so the file may describe
# an older commit than HEAD. Gate on HEAD with:
#   grep -qx "VERDICT: PASS $(git rev-parse HEAD)" "$(git rev-parse --git-dir)/last-review.md"

set -uo pipefail

# A calling hook exports these, and they would point every git command below,
# the reviewer's included, at a repo other than the one named in $1.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_PREFIX \
      GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES

# One permission check serves the hook and direct runs. Do not print remotes:
# they may contain credentials. -I keeps Python from importing a module out of
# the repo being judged, which could then approve itself.
allowed() {
  python3 -I - "$1" "${CLAUDE_REVIEW_ALLOW:-${XDG_CONFIG_HOME:-$HOME/.config}/claude-review/allow.txt}" <<'PYCODE'
import fnmatch
import os
import re
import subprocess
import sys
from urllib.parse import urlsplit

repo, list_file = sys.argv[1:]
def git(*args):
    return subprocess.check_output(['git', '-C', repo, *args], stderr=subprocess.DEVNULL, text=True).strip()

def normalize(url):
    if '://' in url:
        u = urlsplit(url)
        if u.scheme.lower() not in ('http', 'https', 'ssh', 'git') or not u.hostname or u.query or u.fragment:
            raise ValueError()
        _ = u.port
        host, path = u.hostname, u.path
    else:
        m = re.fullmatch(r'(?:[^@/:]+@)?([^/:]+):(.+)', url)
        if not m:
            raise ValueError()
        host, path = m.groups()
    path = path.strip('/')
    if path.lower().endswith('.git'):
        path = path[:-4]
    parts = path.split('/')
    if len(parts) != 2 or any(not p or p in ('.', '..') for p in parts):
        raise ValueError()
    if not re.fullmatch(r'[a-zA-Z0-9.-]+', host) or any(not re.fullmatch(r'[a-zA-Z0-9_.-]+', p) for p in parts):
        raise ValueError()
    return (host + '/' + path).lower()

try:
    common = os.path.realpath(git('rev-parse', '--path-format=absolute', '--git-common-dir'))
    # A submodule or bare repo has no main checkout, so only its remotes can allow it.
    main = os.path.dirname(common) if common.endswith('/.git') else None
    # A denied folder covers everything under it: worktrees, submodules, bare repos.
    places = set()
    for place in (common, os.path.realpath(git('rev-parse', '--show-toplevel'))):
        while place != '/':
            places.add(place)
            place = os.path.dirname(place)
    with open(list_file, encoding='utf-8') as f:
        lines = [line.strip() for line in f if line.strip() and not line.lstrip().startswith('#')]
    if not lines:
        raise ValueError()
    patterns = [(line.startswith('!'), line[1:].strip() if line.startswith('!') else line) for line in lines]
    # A pattern that can never match is a deny the person thinks is working, so
    # one bad line turns everything off.
    for _, p in patterns:
        if not (p.startswith('/') or re.fullmatch(r'[\w.*?-]+/[\w.*?-]+/[\w.*?-]+', p)) or p.lower().endswith('.git') or re.search(r'\s#', p):
            print(f'claude-review: not a path or host/owner/repo pattern: {p!r}', file=sys.stderr)
            raise ValueError()
    remotes, ssh_remotes = [], set()
    for name in git('remote').splitlines():
        for kind in ([], ['--push']):
            urls = git('remote', 'get-url', '--all', *kind, name).splitlines()
            if not urls:
                raise ValueError()
            remotes.extend(normalize(url) for url in urls)
            ssh_remotes.update(normalize(url) for url in urls
                               if '://' not in url or url.lower().startswith('ssh:'))
    def matches(pattern, value):
        return value is not None and fnmatch.fnmatchcase(value, pattern)
    def remote_allowed(r):
        return any(not deny and not p.startswith('/') and matches(p.lower(), r) for deny, p in patterns)
    path_allow = any(not deny and p.startswith('/') and matches(p, main) for deny, p in patterns)
    def spellings(pattern):
        # A deny typed through a symlink must still deny, so resolve the part before any glob.
        pattern = pattern.rstrip('/')
        fixed = re.split(r'[*?[]', pattern, maxsplit=1)[0]
        fixed = fixed if fixed == pattern else fixed.rpartition('/')[0]
        return {pattern, os.path.realpath(fixed or '/').rstrip('/') + pattern[len(fixed):]}
    # Case is ignored here because macOS disks ignore it; denying too much is the safe side.
    path_deny = any(deny and p.startswith('/') and matches(q.lower(), place.lower())
                    for deny, p in patterns for q in spellings(p) for place in places)
    remote_deny = any(deny and not p.startswith('/') and matches(p.lower(), r) for deny, p in patterns for r in remotes)
    # An ssh host can be an alias from ~/.ssh/config (`git@github.com-work:owner/repo`), and
    # nothing in its spelling says so. So a deny covers its owner/repo on every ssh host. A
    # deny of a whole host names no owner to compare, so there the remote needs its own allow
    # line, with the host spelled out.
    def vouched(r):
        return any(not deny and not p.startswith('/') and not re.search(r'[*?]', p.split('/')[0])
                   and matches(p.lower(), r) for deny, p in patterns)
    for owner_repo in [p.lower().split('/', 1)[1] for deny, p in patterns if deny and not p.startswith('/')]:
        whole_host = not re.search(r'[^*?/]', owner_repo)
        if any(matches(owner_repo, r.split('/', 1)[1]) and not (whole_host and vouched(r)) for r in ssh_remotes):
            remote_deny = True
    all_allowed = bool(remotes) and all(remote_allowed(r) for r in remotes)
    if path_deny or remote_deny or not (path_allow or all_allowed):
        raise ValueError()
except (OSError, UnicodeError, ValueError, subprocess.SubprocessError):
    sys.exit(1)
PYCODE
}

# Say where the list is and which line would allow this repo. Never print a remote.
not_allowed() {
  local list common line
  list="${CLAUDE_REVIEW_ALLOW:-${XDG_CONFIG_HOME:-$HOME/.config}/claude-review/allow.txt}"
  common="$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"
  case "$common" in
    */.git) line="$(cd "${common%/.git}" 2>/dev/null && pwd -P)" ;;
    *)      line="its host/owner/repo" ;;
  esac
  printf 'claude-review: not allowed; check %s and add: %s (remove matching denies; all remotes must be parseable)\n' "$list" "$line" >&2
}

if [ "${1:-}" = --allowed ]; then
  allowed "${2:?repo required}" && exit 0
  not_allowed "$2"
  exit 1
fi

# ---- One review per checkout at a time --------------------------------------
# The rule is described at the top of this file. It lives here, not in the
# hook, so a run started by hand and a run the hook started obey the same one.

pid_gone() {                    # pid; 0 only when no such process exists
  case "${1:-}" in ''|*[!0-9]*) return 1 ;; esac
  # Only "No such process" counts. A process this user may not signal, or a
  # shell that may signal nothing, must read as still running: taking a live
  # review's lock is the failure this section prevents.
  case "$( (LC_ALL=C; export LC_ALL; kill -0 "$1") 2>&1 )" in
    *"No such process"*) return 0 ;;
  esac
  return 1
}

lock_holder() {                 # lock-dir; sets HOLDER_PID and HOLDER_SHA, "" when nobody is named
  HOLDER_PID="" HOLDER_SHA=""
  { read -r HOLDER_PID HOLDER_SHA < "$1/owner"; } 2>/dev/null
  return 0
}

lock_stale() {                  # lock-dir; 0 when the run that held it is over
  lock_holder "$1"
  pid_gone "$HOLDER_PID" && return 0
  [ -n "$(find "$1" -maxdepth 0 -mmin +30 2>/dev/null)" ]
}

lock_take() {                   # lock-dir; one try, 0 when the caller now holds it
  mkdir "$1" 2>/dev/null && return 0
  lock_stale "$1" || return 1
  # Take over a lock whose run is over. The rename is the claim: of two runs
  # that both saw it stale, only one can move it aside. The other could still
  # move a lock that was taken a moment ago. Both reviews would then run, which
  # wastes one; each writes its own files and frees only a lock it still owns.
  mv "$1" "$1.$$" 2>/dev/null || return 1
  rm -f "$1.$$/owner"
  rmdir "$1.$$" 2>/dev/null
  mkdir "$1" 2>/dev/null
}

lock_name() {                   # lock-dir, sha; say who holds it
  printf '%s %s\n' "$$" "$2" 2>/dev/null > "$1/owner"
  return 0
}

lock_free() {                   # lock-dir; only a lock this process still owns
  lock_holder "$1"
  [ "$HOLDER_PID" = "$$" ] || return 0
  rm -f "$1/owner"
  rmdir "$1" 2>/dev/null
  return 0
}

if [ "${1:-}" = --lock ]; then
  cd "${2:?repo required}" 2>/dev/null || exit 1
  LOCK="$(git rev-parse --absolute-git-dir 2>/dev/null)/claude-review.lock" || exit 1
  lock_take "$LOCK" || exit 1
  # Nobody is named yet: this process ends here. The run the hook starts next
  # names itself, and until then the lock counts as held because it is new.
  printf '%s\n' "$LOCK"
  exit 0
fi

REPO="${1:?repo required}"
SHA="${2:?sha required}"
LOCK="${3:-}"                   # a lock the hook already took for this run
WORK=""                         # this run's work files, once it holds the lock

cleanup() {
  [ -n "$WORK" ] && rm -f "$WORK" "$WORK.body" "$WORK.err"
  [ -n "$LOCK" ] && lock_free "$LOCK"
  return 0
}
trap cleanup EXIT
[ -n "$LOCK" ] && lock_name "$LOCK" "$SHA"

cd "$REPO" || exit 1
# Judge and review the same folder: a relative path would resolve again from here.
REPO="$(pwd -P)"
if ! allowed "$REPO"; then
  not_allowed "$REPO"
  exit 1
fi

# The VERDICT line must carry the full sha, because the HEAD gate greps for
# `$(git rev-parse HEAD)`. A short sha passed by hand on 2026-11-03 was written
# verbatim, and the PASS it produced did not match the gate.
SHA="$(git rev-parse --quiet --verify "${2}^{commit}")" || {
  echo "claude-review-run: '$2' is not a commit in $REPO" >&2
  exit 1
}

# Force subscription billing: never let an API key leak into this run.
# (If you WANT to use a metered API key instead, comment the next line out.)
unset ANTHROPIC_API_KEY

# Tell worktree-guard this session cannot contend for the checkout. The
# allowlist below is git show/diff/log/blame + Read/Glob/Grep — no commit, no
# branch switch, no edit. Without this the reviewer's session lock made every
# commit block the next one in the same repo, because reviewing commit N is
# still in flight when commit N+1 runs.
export CLAUDE_GUARD_ROLE=readonly

GIT_DIR="$(git rev-parse --git-dir)"
FINAL="$GIT_DIR/last-review.md"
SHORT="${SHA:0:7}"
SUBJECT="$(git log -1 --format='%s' "$SHA")"

if [ -n "$LOCK" ]; then
  lock_name "$LOCK" "$SHA"      # again, now with the full sha
else
  # Started by hand: take the lock, waiting out a review that is running here.
  WANT="$GIT_DIR/claude-review.lock"
  verdict_on_file() { grep -m1 -E "^VERDICT: (PASS|CHANGES) ${SHA}\$" "$FINAL" 2>/dev/null; }
  HAD="$(verdict_on_file)"      # this commit's verdict, if it had one before any wait
  SAME=""                       # the review we waited for was of this commit
  SAID=""
  MISSES=0
  until lock_take "$WANT"; do
    if [ ! -d "$WANT" ]; then
      # No lock, yet none could be made. Once is a lock freed between the two
      # looks; three times running is a git dir this user cannot write to.
      MISSES=$((MISSES + 1))
      [ "$MISSES" -lt 3 ] && continue
      echo "claude-review-run: cannot create $WANT" >&2
      exit 1
    fi
    MISSES=0
    lock_holder "$WANT"
    [ "$HOLDER_SHA" = "$SHA" ] && SAME=1
    if [ -z "$SAID" ]; then
      echo "claude-review-run: a review ${HOLDER_SHA:+of ${HOLDER_SHA:0:7} }is already running in ${REPO}${HOLDER_PID:+ (pid $HOLDER_PID)}; waiting for it to finish" >&2
      SAID=1
    fi
    sleep "${CLAUDE_REVIEW_POLL:-2}" 2>/dev/null || sleep 2
  done
  LOCK="$WANT"
  lock_name "$LOCK" "$SHA"
  # The run we waited for reviewed this commit: either its lock said so, or a
  # verdict for this commit appeared during the wait (the hook's run names its
  # lock a moment after the hook makes it). Report that verdict; a second
  # review of the same commit is the waste this lock is here to stop. A commit
  # that already had a verdict is reviewed again when the wait was for another
  # commit, because running this by hand for it was a request to do so.
  if [ -n "$SAME" ] || [ -z "$HAD" ]; then
    FOUND="$(verdict_on_file)"
    if [ -n "$FOUND" ]; then
      echo "claude-review-run: ${SHORT} was reviewed by the run this one waited for, so it is not reviewed again: ${FOUND} (${FINAL})" >&2
      exit 0
    fi
  fi
fi

# This run's own files. The finished review is renamed over $FINAL in one step,
# so two runs can never write into one file, whatever became of the lock.
WORK="$FINAL.$$.tmp"
OUT="$WORK"
BODY="$WORK.body"         # the reviewer's raw reply; merged into $OUT below
publish() { mv -f "$OUT" "$FINAL"; }
# A run that was killed outright leaves its work files behind. Clear the ones
# whose process is gone.
for old in "$FINAL".*.tmp*; do
  [ -e "$old" ] || continue
  old_pid=${old#"$FINAL".}
  old_pid=${old_pid%%.tmp*}
  pid_gone "$old_pid" && rm -f "$old"
done

notify() {  # title, body — best-effort, cross-platform
  if command -v osascript >/dev/null 2>&1; then
    osascript -e "display notification \"$2\" with title \"$1\" sound name \"Pop\"" >/dev/null 2>&1 || true
  elif command -v notify-send >/dev/null 2>&1; then
    notify-send "$1" "$2" >/dev/null 2>&1 || true
  fi
}

# The reviewer's text, with any line of its own that looks like a verdict quoted,
# so the one VERDICT line this script writes is the only one a grep can find.
quoted_body() { sed 's/^VERDICT:/> VERDICT:/' "$BODY"; }

record_history() {              # verdict — never changes review behavior
  local history_dir common_dir repo_name repo_top review_file
  history_dir="${CLAUDE_REVIEW_HISTORY_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/claude-review}"
  mkdir -p "$history_dir" 2>/dev/null || return 0
  history_dir="$(cd "$history_dir" 2>/dev/null && pwd -P)" || return 0
  common_dir="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 0
  case "$common_dir" in
    */.git) repo_name="$(basename "$(dirname "$common_dir")")" ;;
    *)
      repo_top="$(git rev-parse --show-toplevel 2>/dev/null)" || return 0
      repo_name="$(basename "$repo_top")" ;;
  esac
  review_file=
  if [ "$1" != PASS ]; then
    mkdir -p "$history_dir/reviews/$repo_name" 2>/dev/null || return 0
    review_file="$history_dir/reviews/$repo_name/$SHA.md"
    cp "$OUT" "$review_file" 2>/dev/null || return 0
  fi
  { printf '%s\t%s\t%s\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$repo_name" "$SHA" "$1" "$review_file" >> "$history_dir/history.tsv"; } 2>/dev/null || true
}

{
  echo "# Claude review — ${SHORT}"
  echo
  echo "> ${SUBJECT}"
  echo ">"
  echo "> commit \`${SHA}\` · $(git log -1 --format='%ci' "$SHA")"
  echo
} > "$OUT"

if [ -n "${CLAUDE_REVIEW_DRY:-}" ]; then
  echo "_(dry run: would review ${SHORT} — no claude call made)_" >> "$OUT"
  publish
  exit 0
fi

# Size of the change, split into production and test lines, so the reviewer
# can say when a commit is much larger than its subject needs or changes code
# with no test beside it. Binary files ("-" in numstat) are not counted.
SIZE_LINE="$(git -C "$REPO" show --numstat --format= "$SHA" 2>/dev/null | awk -F'\t' '
  $1 == "-" { next }
  { n = $1 + $2
    if ($3 ~ /(^|\/)(tests?|__tests__|spec)\// || $3 ~ /[._-](test|spec)\.[^\/]*$/ || $3 ~ /(^|\/)test_[^\/]*$/) t += n
    else p += n }
  END { printf "%d production lines and %d test lines changed (added plus removed)", p, t }')"

read -r -d '' PROMPT <<EOF || true
Review a single git commit in the repository "$(basename "$REPO")".

Commit: $SHA
Subject: $SUBJECT
Size: $SIZE_LINE

Run \`git show $SHA\` to see the full diff. Read surrounding files for context as needed.

Focus only on issues that meaningfully affect correctness or safety:
- Bugs, logic errors, unhandled edge cases
- Security: injection, auth bypass, secret/PII exposure, unsafe input handling
- Data/query correctness: parameterized queries, migration safety, race conditions
- Violations of this repo's conventions (read CLAUDE.md / AGENTS.md if present)

Ignore style nits, formatting, and anything with no real impact.
Cite findings as file:line. Be specific and concise.
For each finding, add one sentence saying how a user or caller would actually
hit it. If you cannot name one, leave the finding out.
If the size above is far larger than the subject needs, or production code
changed with no test change where a test belongs, say so only when it hides a
real defect.

The very first line of your reply must be exactly one of these two lines, with
nothing before it:
VERDICT: PASS
VERDICT: CHANGES
Use PASS when there are no significant issues; nothing more is required after it.
Use CHANGES when there is at least one finding, and list the findings after a
blank line. Output GitHub-flavored markdown only — no preamble.
EOF

# Deterministic hints (see "Hints" above). Output is capped per command so a
# noisy one cannot crowd out the diff, and verdict-shaped lines are quoted so
# the hint section can never be read as this review's verdict.
HINTS=""
HINTS_DIR="${CLAUDE_REVIEW_HINTS_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/claude-review/hints.d}"
if [ -d "$HINTS_DIR" ]; then
  for hint_cmd in "$HINTS_DIR"/*; do
    [ -f "$hint_cmd" ] && [ -x "$hint_cmd" ] || continue
    # perl is the portable timeout: macOS ships no timeout(1). The command runs
    # in its own process group and the whole group is killed, because a child
    # left alive keeps the pipe open. A hung hint would otherwise hold the
    # review lock until it is old enough to be taken over.
    hint_out="$(perl -e '$t = shift; $p = fork; if (!$p) { setpgrp(0, 0); exec @ARGV or exit 127 }
                         $SIG{ALRM} = sub { kill "KILL", -$p; exit 124 }; alarm $t; waitpid($p, 0)' \
                  "${CLAUDE_REVIEW_HINT_TIMEOUT:-60}" "$hint_cmd" "$REPO" "$SHA" 2>/dev/null </dev/null \
                | head -c 6000 | sed 's/^VERDICT:/> VERDICT:/')"
    [ -n "$hint_out" ] || continue
    HINTS="${HINTS}From \`$(basename "$hint_cmd")\`:"$'\n'"${hint_out}"$'\n\n'
  done
fi
if [ -n "$HINTS" ]; then
  PROMPT="${PROMPT}

Deterministic checks flagged the items below. They are unverified hints, not
findings: they can be wrong (a path in another repository, a file a plan says
will be created, build output). Check each one against the repository. Report
only the ones that are really wrong, as ordinary findings; ignore the rest.

${HINTS}"
fi

append_hints() {               # keep what the reviewer was told, after its reply
  [ -n "$HINTS" ] || return 0
  {
    echo
    echo "## Hints given to the reviewer (unverified)"
    echo
    printf '%s' "$HINTS"
  } >> "$OUT"
}

: > "$BODY"
# --setting-sources user: load only the user's own settings, never the
# reviewed repo's .claude/settings*.json. Without it a repo's allow rules
# (`npm run *`, `git commit *`) reached the reviewer: the review of commit ef14301 in
# the photography repo ran `npm run reader:check:gallery`. A planted
# `Bash(touch:*)` allow in .claude/settings.local.json created the file
# without this flag and was refused with it (claude -p, 2026-12-14).
if claude -p "$PROMPT" \
     --setting-sources user \
     --permission-mode default \
     --allowedTools "Bash(git show:*),Bash(git diff:*),Bash(git log:*),Bash(git blame:*),Read,Glob,Grep" \
     >> "$BODY" 2>>"$OUT.err"; then
  rm -f "$OUT.err" "$FINAL.err"
else
  # A failed review must not be able to look like a finished one. It could, and
  # did: an expired OAuth session on 2026-08-30 produced a "review ready"
  # notification for 24 consecutive commits across four repos, because the only
  # notification that said anything specific was the "Looks good to me" one and
  # everything else — including total failure — fell through to "review ready".
  # Nothing surfaced until someone opened last-review.md by hand ~16 hours later.
  # The exit status was already captured here; it was thrown away at the one
  # point a human would have seen it.
  # The CLI reports an auth failure on STDOUT, not stderr, so $OUT.err is
  # created empty while the reason sits in the body. Verified 2026-08-31 against
  # the real binary: exit 1, stderr empty, "Failed to authenticate ..." on stdout.
  # Read .err first, fall back to the body, and never point a human at a
  # zero-byte file.
  ERRLINE="$(grep -m1 -v '^[[:space:]]*$' "$OUT.err" 2>/dev/null | cut -c1-160)"
  if [ -z "$ERRLINE" ]; then
    ERRLINE="$(grep -v '^[[:space:]]*$' "$BODY" 2>/dev/null | head -1 | cut -c1-160)"
  fi
  if [ -s "$OUT.err" ]; then
    mv -f "$OUT.err" "$FINAL.err"
    WHERE="see ${FINAL}.err"
  else
    rm -f "$OUT.err" "$FINAL.err"
    WHERE="reason above"
  fi
  # The reply is kept for the human, but a reply that got as far as "VERDICT:
  # PASS" before the CLI died must not read as PASS to a script: FAILED goes
  # first and the reply's own verdict line is quoted.
  {
    echo "VERDICT: FAILED ${SHA}"
    echo
    quoted_body
    echo
    echo "_(review failed — ${WHERE})_"
  } >> "$OUT"
  rm -f "$BODY"
  append_hints
  record_history FAILED
  publish
  case "$ERRLINE" in
    *uthenticat*|*OAuth*|*oauth*|*"ogged out"*|*"og in"*)
      # Machine state, not a bad commit. Every later commit fails the same way
      # until a human re-authenticates, so name the remedy in the notification.
      notify "Claude review FAILED — not signed in" \
             "$(basename "$REPO") ${SHORT} was NOT reviewed. Run: claude auth login" ;;
    *)
      notify "Claude review FAILED" \
             "$(basename "$REPO") ${SHORT} was NOT reviewed. ${ERRLINE:-see ${FINAL}.err}" ;;
  esac
  # nohup'd and disowned by post-commit, so this is invisible to git. It matters
  # when the script is run directly, including by its own test.
  exit 1
fi

# The verdict is the first non-blank line of the reply, and nothing else. A
# reply that opens with anything else is INVALID: the review text is kept for
# the human, but no consumer may read it as PASS. Before this contract the only
# machine-readable signal was a grep for the phrase "Looks good to me", so a
# review with findings and a review that ignored the format were the same
# "review ready" to every script downstream.
FIRST="$(grep -m1 -v '^[[:space:]]*$' "$BODY" 2>/dev/null)"
case "$FIRST" in
  "VERDICT: PASS")    VERDICT=PASS ;;
  "VERDICT: CHANGES") VERDICT=CHANGES ;;
  *)                  VERDICT=INVALID ;;
esac

if [ "$VERDICT" = INVALID ]; then
  {
    echo "VERDICT: INVALID ${SHA}"
    echo
    echo "_(the reviewer gave no \`VERDICT: PASS\` or \`VERDICT: CHANGES\` first line; treat this review as not finished)_"
    echo
    quoted_body
  } >> "$OUT"
  rm -f "$BODY"
  append_hints
  record_history INVALID
  publish
  notify "Claude review INVALID — no verdict line" \
         "$(basename "$REPO") ${SHORT}: review text saved, but it cannot be read as PASS"
  exit 2
fi

# PASS or CHANGES. This script's line, with the sha, replaces the reviewer's bare
# verdict line; the rest of the reply follows with any stray verdict lines quoted.
{
  echo "VERDICT: ${VERDICT} ${SHA}"
  sed '/./,$!d' "$BODY" | tail -n +2 | sed 's/^VERDICT:/> VERDICT:/'
} >> "$OUT"
rm -f "$BODY"
append_hints
record_history "$VERDICT"
publish

if [ "$VERDICT" = PASS ]; then
  notify "Claude review" "$(basename "$REPO") ${SHORT}: looks good (VERDICT: PASS)"
else
  notify "Claude review" "$(basename "$REPO") ${SHORT}: review ready (VERDICT: CHANGES)"
fi
