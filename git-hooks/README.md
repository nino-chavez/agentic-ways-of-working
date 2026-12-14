# Claude review on meaningful commits

A local git `post-commit` hook that runs a focused Claude Code review **after**
a commit — but only when the commit is big enough or touches sensitive paths.
Async, no PR required, and billed to your **Claude subscription** (no API tokens).

It's the local-first counterpart to a PR-gated GitHub Action: instead of
reviewing in CI on every pull request, it reviews on the commits that actually
warrant it, right on your machine.

This folder is the only copy of these hooks. Consumers symlink into it (a
dotfiles repo through a submodule, for instance) rather than carrying their
own; the ownership decision is in the repository README under "Git hooks". If
you are reading this through a symlink, edit the file in the repository that
owns it.

## Requirements

- [Claude Code](https://claude.com/claude-code) CLI on your `PATH`, logged in to
  a Claude subscription (Pro/Max). The hook `unset`s `ANTHROPIC_API_KEY` before
  calling `claude`, so it always bills the subscription, never a metered API key.
  (If you'd rather use an API key, comment out that one line in
  `claude-review-run.sh`.)
- git, bash, Python 3. macOS (`osascript`) or Linux (`notify-send`) for desktop
  notifications — optional; the review is always written to a file regardless.

## Install

```sh
# Global — runs in every repo that doesn't define its own core.hooksPath:
./install.sh

# Or just one repo:
./install.sh --repo /path/to/repo     # default: current dir

# Remove the global setting:
./install.sh --uninstall
```

## Allow reviews

Reviews are off until you write an allow list. It is yours, not the repository's, and lives at
`${CLAUDE_REVIEW_ALLOW:-${XDG_CONFIG_HOME:-$HOME/.config}/claude-review/allow.txt}`.
The reviewer receives the commit diff and can read surrounding repository files,
plus any configured hints. The runner unsets `ANTHROPIC_API_KEY`, so this goes
through the Claude account signed in on this machine. Check that the account is
approved for the code before listing a repository.

Write one pattern per line. Blank lines and lines starting with `#` are ignored. Any
other line that is not a path or `host/owner/repo` turns all reviews off and says so.
Remote patterns such as `github.com/owner/repo` and `github.com/owner/*` match
normalized host/owner/repo names, ignoring case. An owner wildcard also covers
that owner's client repositories unless you deny them. Prefix a pattern with `!`
to deny it; a matching deny always wins, and a denied folder covers everything
under it, worktrees and submodules included. An ssh remote can use a host
alias such as `github.com-work`, which hides the real host. So for
an ssh remote, a deny covers that owner and repo on every host, and a deny of a whole
host leaves on only ssh remotes that match an allow line with the host spelled out. A pattern starting with `/` matches the real main-checkout path as a shell glob (`*` also crosses `/`), including from a
linked worktree. A submodule has no main checkout, so only its remotes can allow it. The list may
be a symlink into your own dotfiles repository.

Every fetch and push URL must match an allow pattern. A path allow can cover
unlisted remotes, but no remote or path may match a deny. A repository with no
remotes requires a path allow. Missing, empty or unreadable lists and unparseable
remotes deny review. `REVIEW=1` and repository configuration cannot grant access.
The hook reports the list and a path line to add when a triggered review is
blocked; remove matching denies and fix unparseable remotes as needed.

## How it works

On each commit, `post-commit`:

1. Chains to any repo-local `.git/hooks/post-commit` (nothing is silently disabled).
2. Skips merge commits and commits replayed during rebase/cherry-pick.
3. Triggers a review if **either** holds:
   - a changed file matches a `paths` glob, **or**
   - net changed lines (minus `skip_paths`) ≥ `min_changed_lines` (default 80).

   A commit that adds or edits the committed `.claude-review.conf` is always
   reviewed, unless the config it replaces had already disabled reviews. So
   the commit that sets `enabled = false` or narrows `paths` is reviewed too.
4. Checks the external allow list, then launches the review detached. The commit returns instantly; the review lands
   in `<git-dir>/last-review.md` (~15–90s later) with a desktop notification.

Read the latest review:

```sh
cat "$(git rev-parse --git-dir)/last-review.md"
```

## Configure per repo

Copy `claude-review.conf.example` into a repo as `.claude-review.conf` and edit
`min_changed_lines`, `paths`, `skip_paths`, or `enabled`. With no config file,
the defaults apply (≥80 changed lines, no path triggers).

## Per-commit overrides

```sh
REVIEW=1 git commit -m "..."   # force a review on a small commit
REVIEW=0 git commit -m "..."   # skip a big one
git commit --no-verify ...     # bypass hooks entirely
```

Set `enabled = false` in a repo's `.claude-review.conf` to turn it off there.

## Test the wiring without spending quota

```sh
CLAUDE_REVIEW_DRY=1 REVIEW=1 git commit -m "wiring test"
cat "$(git rev-parse --git-dir)/last-review.md"   # shows a dry-run stub
```

## The verdict line

The first body line of `last-review.md` (the line after the header) is exactly
`VERDICT: <WORD> <full commit sha>`, so a script can gate on it and on the
commit it belongs to:

| First body line | Meaning | Notification | Exit |
|---|---|---|---|
| `VERDICT: PASS <sha>` | no significant issues | looks good | 0 |
| `VERDICT: CHANGES <sha>` | findings follow, cited as `file:line` | review ready | 0 |
| `VERDICT: INVALID <sha>` | the reviewer answered but did not start with a verdict; its text is kept below the line | INVALID | 2 |
| `VERDICT: FAILED <sha>` | the reviewer did not finish (auth, network, crash); whatever it wrote is kept below | FAILED | 1 |

The runner writes exactly one line starting with `VERDICT:`; a verdict-shaped
line inside the reviewer's own text is quoted as `> VERDICT: ...`, so a reply
that got as far as `VERDICT: PASS` before the CLI died still reads as FAILED. A
dry run writes no `VERDICT` line. The sha is on the line because the hook skips
a commit that lands while an earlier review is still running (single-flight), so
the file can describe an older commit than `HEAD`. Gate on the current commit
with:

```sh
grep -qx "VERDICT: PASS $(git rev-parse HEAD)" "$(git rev-parse --git-dir)/last-review.md"
```

Exit 0 means `HEAD` itself was reviewed and passed. Treat `CHANGES`, `INVALID`,
`FAILED`, a different sha and no line as not finished.

A different sha is the common case after a fix: the hook reviews only commits
that cross the size threshold or touch a sensitive path, skips a commit that
lands while another review is running, and skips merge and replayed commits.
It leaves `last-review.md` alone for every one of those on purpose, so the last
real review's findings stay readable until the next review replaces them. To
finish on `HEAD`, review it by hand:

```sh
~/.config/git-hooks/claude-review-run.sh "$(git rev-parse --show-toplevel)" "$(git rev-parse HEAD)"
```

or commit the fix with `REVIEW=1` so the hook reviews it regardless of size.
Added 2026-10-21; before it the only machine-readable signal was a grep for the
phrase "Looks good to me", so a review with findings and a review that ignored
the format looked the same to every script downstream.

## One review at a time

Only one review runs in a checkout at a time; the main checkout and each linked
worktree count separately. `<git-dir>/claude-review.lock` is the lock, and its
`owner` file names the review that holds it as `<pid> <sha>`.

- The hook never waits. A commit that lands while a review is running is
  skipped, and the hook says so.
- A run started by hand waits for the review that is running, then takes its
  turn. If that review was of the same commit and ended `PASS` or `CHANGES`, the
  hand run reports that verdict and exits 0 without reviewing again. So the
  command above is safe to run straight after a commit, whether or not the hook
  started a review of it.
- A lock is taken over once the process it names has exited, or once it is over
  30 minutes old.

Each run writes its own work files and renames the finished review into place,
so `last-review.md` is always one whole review with one `VERDICT:` line. While a
review runs, the file still shows the previous one.

Added 2026-12-05. Before it a run started by hand took no lock. One started
while the hook was reviewing the same commit wrote into the same file, which
ended with `VERDICT: PASS` followed by `VERDICT: INVALID`.

## Review history

After every completed, non-dry review, the runner appends one row to
`${CLAUDE_REVIEW_HISTORY_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/claude-review}/history.tsv`.
Set `CLAUDE_REVIEW_HISTORY_DIR` to keep this state elsewhere. There is no header:

| Column | Value |
|---|---|
| `reviewed_at` | UTC timestamp |
| `repo` | repository name, shared by its main checkout and linked worktrees |
| `sha` | full reviewed commit sha |
| `verdict` | `PASS`, `CHANGES`, `INVALID`, or `FAILED` |
| `review_file` | absolute saved-review path; empty for `PASS` |

`CHANGES`, `INVALID`, and `FAILED` also keep the finished review at
`reviews/<repo>/<sha>.md`; a re-review replaces that copy but appends another
row. Nothing prunes this directory. History is best effort: an unavailable or
unwritable history path never changes the review, its exit code, its
notification, or its stderr.

To count verdicts by repository, run:

```sh
cut -f2,4 "${CLAUDE_REVIEW_HISTORY_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/claude-review}/history.tsv" | sort | uniq -c
```

## Hints from deterministic checks

A machine can give the reviewer hints from its own checks. Put executable
commands in
`${CLAUDE_REVIEW_HINTS_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/claude-review/hints.d}`.
Before each review, the runner calls each one as `<cmd> <repo> <sha>`.

- Whatever a command prints, up to 6,000 bytes, is added to the prompt as
  unverified hints. The reviewer confirms or dismisses each hint and reports
  only the real ones as findings.
- The hints are kept at the end of `last-review.md`, under "Hints given to the
  reviewer (unverified)". Comparing them with the findings shows how often a
  hint was right.
- A hint never sets the verdict. Exit status is ignored, so a command that
  has nothing to say must print nothing to stdout. A command that runs longer
  than `CLAUDE_REVIEW_HINT_TIMEOUT` seconds (default 60) is killed.
- This repository ships no hint commands. Each machine adds its own.

## Regression test for failure signalling and the verdict line

```sh
bash git-hooks/claude-review-run.test.sh
```

Stubs `claude` and `osascript`, spends no quota, and asserts that a failed
review says so and that every reply lands on one of the three verdict lines. It
exists because the script used to notify "review ready" on *any* outcome other
than "Looks good to me" — including an auth failure — so on 2026-08-30
twenty-four unreviewed commits looked exactly like reviewed ones for sixteen
hours. If you touch `notify()`, the `claude` invocation or the prompt, run this.
It also covers PASS, CHANGES, INVALID, FAILED, hints, repeated, dry-run, linked-worktree
and unwritable-path history cases, that the reviewer loads only user settings,
that the prompt asks each finding for how a user hits it and carries the change
size split into production and test lines, and the one-review-at-a-time lock: two runs
started together, waiting, reusing a verdict, and taking over a lock whose run
is gone.
`RUNNER=<path> bash git-hooks/claude-review-run.test.sh` runs the same
assertions against another copy of the runner.

## Regression test for the review trigger

```sh
bash git-hooks/post-commit.test.sh
```

Stubs the reviewer and checks which commits start a review, that a commit
landing mid-review is skipped, and that the hook's review and a hand run of the
same commit leave one verdict. It exists because
`post-commit` let bash expand the `paths` globs against the files on disk, so
deleting a watched file never matched once another file still matched the same
glob (found 2026-11-30). `HOOK=<path>` runs the same assertions against another
copy of the hook.

## When a review fails

`last-review.md.err` holds the error, the notification says **FAILED** rather
than "review ready", and the file opens `VERDICT: FAILED <sha>`. A reply that
ignored the verdict format is a different case: the notification says
**INVALID**, the file opens `VERDICT: INVALID <sha>`, and the review text is
still there to read. The common cause is an expired login: the runner
unsets `ANTHROPIC_API_KEY` on purpose to force subscription billing, so an
expired OAuth session leaves no fallback. Check and fix with:

```sh
claude auth status      # {"loggedIn": false, ...} means every review is failing
claude auth login       # or: claude setup-token, for a long-lived token
```

## Agent-Session trailer on agent commits

`prepare-commit-msg` adds one trailer per agent session in the environment
when the commit is made, so any commit leads back to the session behind it.
The same script is installed as `commit-msg` (a symlink). `prepare-commit-msg`
runs before the editor opens, so it stamps `-m` and `-F` commits, even under
`--no-verify`. `commit-msg` runs after the editor and stamps commits written
there. The trailer looks like this:

```
Agent-Session: claude:<CLAUDE_CODE_SESSION_ID>
Agent-Session: codex:<CODEX_THREAD_ID>
```

Both lines appear when one harness runs inside the other (a Codex worker
launched from a Claude session inherits the Claude id). A commit you make by
hand, outside any agent, gets nothing. Only the id goes into the commit; the
transcript never leaves the machine. Find it with:

```sh
git log -1 --format='%(trailers:key=Agent-Session,valueonly)'
ls ~/.claude/projects/*/<id>.jsonl                         # claude
find ~/.codex/sessions -name "rollout-*-<id>.jsonl"        # codex
```

Rebase and cherry-pick replays get no trailer, so a replayed commit keeps the
original's attribution. An amend in the same session adds nothing; an amend
in another session adds that session too. An id that is not a plain
`[A-Za-z0-9._-]` token is ignored rather than written into the message. An
empty message still aborts the commit: the trailer is added only to a message
that has text. A repo-local hook of the same name in the common git dir runs
first, and if it fails the commit fails, as it would without this hook. Opt
out per commit with `AGENT_SESSION_TRAILER=0 git commit ...`.

`install.sh --repo` never replaces a repo's own `post-commit`,
`prepare-commit-msg` or `commit-msg`. It upgrades only files that carry this
project's `# Global <name> hook` header, and skips the rest with a message.

Regression test (throwaway repos, no network):

```sh
bash git-hooks/prepare-commit-msg.test.sh
```

Added 2026-10-26, after comparing Entire's CLI, which writes an
`Entire-Checkpoint:` trailer but pushes the whole transcript to the remote.
This keeps the link and leaves the transcript local.

## Secret scan before a commit

`pre-commit-secret-scan` refuses a commit whose staged lines contain a provider
key. It matches the key shapes in the script's `PATTERNS` list and reads added
lines only. The message names the file and shows the first twelve characters of
each match.

- **Install by symlink.** `install.sh` does not place this hook. Link it into a
  hooks folder as `pre-commit`.
- **Exempt one line** by writing `pragma: allowlist secret` on it. The rest of
  the commit is still scanned.
- **Every staged path is read except a deletion.** A renamed file, a copy and a
  symlink replaced by a regular file are scanned in full, because git shows all
  their lines as added.
- **Add a provider** by adding its key shape to `PATTERNS`. The session
  closeout's `secret-scan.py` reads the same list, so write each entry in the
  subset that `grep -E` and Python's `re` both read.

Regression test (throwaway repo, random fake keys, no network):

```sh
bash git-hooks/pre-commit-secret-scan.test.sh
```

`HOOK=<path>` runs the same cases against another copy of the hook. The test
builds every fake key at run time, so no key-shaped text is stored here.

Added 2026-11-19. A review had found that the hook skipped a key added to a
renamed file and knew no key shape for seven providers. Writing the test
found three more skipped cases: a file whose name is not plain ASCII, a name
git reads as a pattern, and a symlink replaced by a regular file.

## Names guard before a commit

`public-content-guard.py` refuses a commit that adds a name you listed: a
client, a private repository, a home path. A secret scan does not catch those,
and a pushed commit stays public.

- **Your list stays out of the repo.** One marker per line in
  `~/.config/public-content-guard/markers.txt`, or the file
  `PUBLIC_CONTENT_MARKERS` names. With no list, the hook says so and lets the
  commit through.
- **A repo opts in** by tracking a `.public-content-guard` file at its root.
  That file is data, never code. `allow: some phrase` permits a phrase in that
  repo, and `allow-path: some/glob` skips paths.
- **Install by symlink.** Link the script beside the `pre-commit` hook. The
  hook runs it only in a repo that opted in.
- **A marker matches as a run of words.** `acme widgets` matches
  `Acme-Widgets` and `acme_widgets`, not `acme` alone. A joined spelling such
  as `acmewidgets` needs its own line.
- **The hook reads the staged change only.** Before the first push of a
  branch, run `public-content-guard.py --range origin/main..HEAD`. It reads
  every commit's added lines, paths and message. `--tree` reads every tracked
  file.

Tests (throwaway repos, made-up markers):

```sh
python3 -m unittest discover -s tests -p 'test_public_content_guard.py'
python3 git-hooks/public-content-guard.py --self-test
```

Added 2026-11-29. Its first run here found private names in comments and test
fixtures. They were replaced with stand-ins in the same change.

## Note on global `core.hooksPath`

Git honors exactly one `hooksPath`. Repos that set their own (Husky, lefthook)
override the global one — they keep working but won't get these hooks. Repos
with a hand-written `.git/hooks/post-commit`, `prepare-commit-msg` or `commit-msg` and no
`core.hooksPath` are covered: each hook chains to that local script. The other client hooks
(`pre-commit`, `pre-push` and so on) are covered by `run-local-hook`, which
`install.sh` copies under each name. It runs the repo's own hook and returns its
exit status, so a refused commit or push stays refused.

Two cases still need you:

- **`reference-transaction` is not passed through.** Git starts it several times
  per command. Use a per-repo install where a repo depends on it.
- **A hook you already keep in the global folder is left alone.** The installer
  names it. Check that it calls the repo's hook of the same name, as the secret
  scan above does.

Before December 2026 a global install skipped those hooks. Run `install.sh`
again to add them.

## Files

| File | Purpose |
|------|---------|
| `post-commit` | The hook: heuristic trigger + detached launch |
| `prepare-commit-msg` | Adds the `Agent-Session:` trailer to agent commits |
| `commit-msg` | Symlink to `prepare-commit-msg`; stamps editor-composed commits |
| `prepare-commit-msg.test.sh` | Regression test for the trailer |
| `pre-commit-secret-scan` | Refuses a commit that stages a provider key |
| `pre-commit-secret-scan.test.sh` | Regression test for the secret scan and the names guard's hook wiring |
| `public-content-guard.py` | Refuses a commit that adds a name from your private marker list |
| `claude-review-run.sh` | Background worker that calls `claude` and writes the review |
| `claude-review.conf.example` | Per-repo config template |
| `run-local-hook` | Runs a repo's own hook of the same name, so a global install does not silence it |
| `install.sh` | Global or per-repo installer |
| `install.test.sh` | Regression test: a repo's own hooks still run after a global install |
