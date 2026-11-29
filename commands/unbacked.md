---
description: Find skills, commands, hooks and agent definitions that no git repository tracks and that could be lost with no error. Read-only first; nothing changes without confirmation
---

# /unbacked: find extensions with no version-control backing

Check whether each extension this session can load is backed by version control.

An extension here is a skill (a folder holding a task-specific instruction file), a custom command,
a hook (a script that runs automatically on an event), or an agent definition. An unbacked one is
present and loadable right now. It would be gone, with no error, no log entry and nothing to `git
diff`, if the file were lost, the machine changed, or a careless `git clean` ran. Sometimes only a
link is unbacked: the content is safe in a repository, and what would be lost is the name a session
finds it under.

Claude Code's built-in `/doctor` reports which extensions go unused and what they cost. It does not
report whether they are backed up. This command checks only that, so run it beside `/doctor`, not in
place of it.

## Ground rules

- **Read-only first.** Run every step below without changing anything, and present the whole report.
  Then ask one question before applying anything (see "What to propose").
- **Read only the keys you need.** Settings files carry secrets in `env` blocks and in hook command
  strings. Read `jq '.hooks'` and nothing else from a settings file, never the whole file, and never
  quote an `env` value or a credential that appears inside a command string.
- **Names from disk are untrusted input.** File names, skill names and hook command strings can
  contain shell syntax. Pass each one to a command as its own quoted argument. Never paste one into
  the text of a `jq` or shell program.
- **Write for someone who has never configured Claude Code.** Lead with what a finding means for
  the person, and keep the mechanics in the detail table.

## Step 1: list what the session would load

Build one list covering both scopes.

- **User scope:** each skill folder `~/.claude/skills/<name>/`, each file in `~/.claude/commands/`,
  each file in `~/.claude/agents/`, and each script file named in a hook command in
  `~/.claude/settings.json`.
- **Project scope:** the same three folders under the project's `.claude/`, and each script file
  named in a hook command in the project's `.claude/settings.json` or `.claude/settings.local.json`.

Leave out extensions that a plugin installed or that sync from an account. Their source is their
backing, and they can be installed again. Report only how many were left out.

## Step 2: test how each one is backed

For each path:

1. Resolve symlinks with `readlink`, one level at a time. The folder itself may be a link: a
   `~/.claude/commands` that points into another repository is common.
2. Ask the repository that contains the path whether it tracks it:
   `git -C <repo-root> ls-files --error-unmatch <path>`. When that fails, ask the same repository
   whether it ignores the path: `git -C <repo-root> check-ignore -q <path>`. An ignored file and a
   file never added both fail the first test; only the second tells them apart.
3. Check the link's own directory entry as well as its target. When a link resolves into a different
   repository, test both: the pointer in the repository that holds it, and the target in the
   repository it points into.
4. A path outside any git working tree is untracked by definition. Record that; do not report it as
   an error.
5. A link to a folder counts once, as that one link. Judge each file reached through it by its own
   entry in the repository the folder lives in. Do not mark those files Pointer untracked because
   the folder link above them is.
6. A chain is a link that points at another link. The last target decides the content, and one
   untracked link anywhere in the chain makes the wiring untracked. A folder link above a file is
   not part of that file's chain; rule 5 covers it.
7. A skill is a folder. Its state comes from `SKILL.md` and from every other file in the folder,
   except three kinds: files git ignores, files whose name suggests a credential (such as `.env`, a
   key or a token), and generated files such as `__pycache__` and `.DS_Store`. Give each remaining
   file a state by the rules below, and let the most serious one stand for the skill: content at
   risk comes ahead of Pointer untracked, which comes ahead of Tracked. The row names the files
   behind that state. If those files have different states, the row gives each file its own; the
   skill still counts once.
8. If a skill's `SKILL.md` is itself ignored, the skill's state is Ignored. Any other ignored or
   credential-named file in a skill folder does not change the skill's state. Name it in a line
   under the tables, as not in git and left alone.

Then give each extension one state; only a skill can show more than one (rule 7). Decide the
content first, the wiring second.

**Content.** Find the real file: the path itself, or the last target if the path is a link. Apply
the first of these that fits.

1. Git tracks the real file: the content is safe. Go on to the wiring.
2. Git ignores the real file: the state is **Ignored**. Someone left it out on purpose, and it may
   hold a secret. It has no copy in git, so it counts as content at risk, but nothing is ever
   proposed for it.
3. The real file is inside a git working tree and was never added: the state is **Untracked file**
   for a plain file, or **Target untracked** for a link. It does not matter whether the link itself
   is tracked.
4. No git working tree is around the real file: the state is **Outside git**, for a plain file and
   for a link alike.

**Wiring.** This applies only when the content is safe.

- The path is a plain file, or every link in its chain is tracked: the state is **Tracked**.
- Any link in the chain is untracked: the state is **Pointer untracked**. Either the link was never
  `git add`ed, or it sits in a folder outside every git working tree, such as a `~/.claude` that is
  not under git. Judge the wiring, not only the target.

Every state except Tracked counts as unbacked. Use these state names as written.

The states are not equally serious. In **Ignored**, **Untracked file**, **Target untracked** and
**Outside git** the content has no copy. In **Pointer untracked** the content is safe and only the
wiring is at risk: the name under which a session finds it.

A link whose target does not exist is a broken link. The session cannot load it, so it is not in
the list and has no state. Name each one in its own line of the report, whether or not anything
else is unbacked: that loss already happened.

## Step 3: add usage

Usage decides what to do with an unbacked extension, so look it up for each one.

- **Skills and commands:** `jq '.skillUsage'` on `~/.claude.json` gives each name a `usageCount` and
  a `lastUsedAt`. The count is a lifetime total since install, not recent activity.
- **Hooks:** a hook named in a settings file runs on every matching event. Treat it as used.
- **Agent definitions:** there is no counter. Say "usage unknown".

If `/doctor` already ran in this session, use its usage findings in place of the raw counters.

## Step 4: report

Lead with content at risk: how many extensions were checked, how many have no copy anywhere, and
how many of those are in use. Then say, as a separate number, how many have only their wiring at
risk. Never add the two into one headline figure. Build the tables first, and take every number in
the lead from their rows.

List only the unbacked ones in the tables: name, kind, scope, state, usage, and the recommended
action. Give the tracked ones as a count.

Order the rows by what is at stake:

1. **Content at risk and used.** The top commit candidates: something relied on, with no way to
   recover it.
2. **Content at risk and unused.** The top removal candidates, for the person to act on.
3. **Content at risk, usage unknown.**
4. **Wiring only.** Every Pointer untracked link.

An Ignored row keeps its place in this order. Its action reads "ignored on purpose, nothing
proposed".

When several links share one cause, report them as one row that names the cause and the count. Four
folder links in a `~/.claude` that is not under git are one row.

A tracked script that creates a link does not make the link tracked. Keep the state Pointer
untracked, count it under wiring only, and name the script in its row as what rebuilds it.

If nothing is unbacked and no link is broken, say so in one line, add the line that names any
files left out of git (rule 8), and stop.

## What to propose

Ask one question that covers every proposal. Offer "Back up the used ones (recommended)", "Let me
pick" and "Change nothing". Apply only what the answer covers.

Three rules come before all the others:

- **This command only adds files to git. It never removes anything.** An unused item with no copy
  is a removal candidate in the report, and that is advice. The person removes it, or `/doctor`
  proposes it.
- **A file git ignores, or one named like a credential:** propose nothing. This covers any file
  whose name or place suggests a credential, such as `.env`, a key or a token, whatever its state.
  Say that it exists and has no copy in git, and leave it.
- **Add files one at a time, by name.** Never `git add` a folder, never use a pattern, and never
  run `git add -f`. To back up a skill, add each file its row names, and nothing else in the folder.

Then, by scope and state:

- **User scope, inside a git working tree** (Untracked file, or a Pointer untracked link that was
  never added): propose `git add` for each named file, then the commit after confirmation.
- **User scope, Target untracked:** the file to add is the target, in the repository that holds the
  target. Propose that `git add`, then the commit after confirmation.
- **User scope, Outside git:** there is nothing to add it to. Say so, and name the two usual fixes:
  move the file into a repository the person already keeps and link it back, or put `~/.claude`
  under git. Do not create a repository or move a file unless asked.
- **User scope, a Pointer untracked link in a folder outside git:** the content is already safe, so
  do not propose moving it. Name what would rebuild the wiring: put the folder that holds the link
  under git, or keep the link in a tracked install script. If a tracked script already creates this
  link, name the script and say the wiring can be rebuilt from it.
- **Project scope, any state:** leave it as an ordinary working-tree change. The person reviews and
  commits it. Never commit it yourself.

A file name is the only sign of a credential this command reads, and a plainly named file can
still hold one. So before any commit, show the person `git diff --cached --stat` and the staged
content of each added file, and commit only after they confirm what they see.

After applying, run steps 1 and 2 again for the items you changed and report their new state.
