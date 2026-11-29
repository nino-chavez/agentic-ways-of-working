---
description: Find skills, commands, hooks and agent definitions that no git repository tracks and that could be lost with no error. Read-only first; nothing changes without confirmation
---

# /unbacked: find extensions with no version-control backing

Check whether each extension this session can load is backed by version control.

An extension here is a skill (a task-specific instruction file), a custom command, a hook (a script
that runs automatically on an event), or an agent definition. An unbacked one is present and loadable
right now. It would be gone, with no error, no log entry and nothing to `git diff`, if the file were
lost, the machine changed, or a careless `git clean` ran.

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

- **User scope:** each `~/.claude/skills/<name>/SKILL.md`, each file in `~/.claude/commands/`, each
  file in `~/.claude/agents/`, and each script file named in a hook command in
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
   `git -C <repo-root> ls-files --error-unmatch <path>`.
3. Check the link's own directory entry as well as its target. When a link resolves into a different
   repository, test both: the pointer in the repository that holds it, and the target in the
   repository it points into.
4. A path outside any git working tree is untracked by definition. Record that; do not report it as
   an error.

Then give each extension one state:

- **Tracked.** A real file that git tracks, or a tracked link whose target is tracked.
- **Untracked file.** A real file inside a git working tree that git does not track: never added, or
  ignored.
- **Pointer untracked.** The link points into a real git checkout, but the link itself was never
  `git add`ed. The target is safe; the wiring is not. Judge the wiring, not only the target.
- **Target untracked.** The link is tracked, but it resolves to a file its repository does not track.
- **Outside git.** Neither the path nor its target sits inside a git working tree.

Every state except Tracked counts as unbacked, and each unbacked extension is one row in the report.
Use these four state names as written; a link whose target exists is not a broken link.

## Step 3: add usage

Usage decides what to do with an unbacked extension, so look it up for each one.

- **Skills and commands:** `jq '.skillUsage'` on `~/.claude.json` gives each name a `usageCount` and
  a `lastUsedAt`. The count is a lifetime total since install, not recent activity.
- **Hooks:** a hook named in a settings file runs on every matching event. Treat it as used.
- **Agent definitions:** there is no counter. Say "usage unknown".

If `/doctor` already ran in this session, use its usage findings in place of the raw counters.

## Step 4: report

Lead with the totals: how many extensions were checked, how many are unbacked, and how many of those
are in use. The unbacked total equals the number of rows in the table. Then list only the unbacked ones in a table: name, kind, scope, state, usage, and the
recommended action. Give the tracked ones as a count.

Order the table by what is at stake:

1. **Unbacked and used.** The top commit candidates: something relied on, with no way to recover it.
2. **Unbacked and unused.** The top removal candidates.
3. **Unbacked, usage unknown.**

If nothing is unbacked, say so in one line and stop.

## What to propose

Ask one question that covers every proposal. Offer "Back up the used ones (recommended)", "Let me
pick" and "Change nothing". Apply only what the answer covers.

- **A user-scope item inside a git working tree:** propose `git add` for it, then the commit after
  confirmation.
- **A user-scope item outside any git working tree:** there is nothing to add it to. Say so, and
  name the two usual fixes: move the file into a repository the person already keeps and link it
  back, or put `~/.claude` under git. Do not create a repository or move a file unless asked.
- **A project-scope item in a checked-in location:** leave it as an ordinary working-tree change.
  The person reviews and commits it. Never commit it yourself.
- **Removing an unused item:** nothing else holds a copy, so removal cannot be undone from git. Move
  the file to the system trash where one exists, not a permanent delete, and say where it went.

After applying, run steps 1 and 2 again for the items you changed and report their new state.
