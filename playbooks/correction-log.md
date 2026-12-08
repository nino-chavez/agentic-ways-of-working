# Correction log: one row per wrong-tool correction

**Status: generalized from my `correction-log` command**
([`bin/correction-log`](../bin/correction-log), its docstring) and the record it writes,
`corrections.tsv` (header and columns only). I use it on my own
setup. No team has used it yet.

**Use it** the moment someone corrects which tool, workflow or repo an agent should have used
for a job, before the agent carries on. A correction that stays in the chat is gone by the next
session. In my own sessions, 2 of 24 wrong-tool corrections over 60 days repeated one already
given (`correction-log:6-7`).

## What counts as a correction

| Log it | Do not log it |
|---|---|
| "Use the team's release script, not a hand-run deploy." | A fix to the agent's code or wording |
| "This job belongs in the shared docs repo, not the project repo." | A preference about style |
| "Check the vendor's docs, not a search result." | A one-off choice that will not recur |

The test: would the next session, on another day, make the same wrong choice of tool or place?

## The row

One row per correction, tab-separated, in one shared file the whole team can read
(`corrections.tsv:5`):

| Column | Holds |
|---|---|
| `date` | When the correction was given |
| `scope` | Where it applies: a repo path, or `*` for every repo |
| `job` | What was being done |
| `not_this` | The tool or place that was wrong |
| `use_this` | The owner of the rule: a skill, a doc section or a path |
| `why` | One sentence |
| `source` | The session or place where the correction was given |

Invented example, not a real row:

```
2026-01-15  apps/storefront  publish release notes  hand-edited changelog  docs/release.md § Notes  the release script builds the notes from merged PRs  session 4f2a
```

## Steps

1. **Find the owner first.** `use_this` names where the rule lives; the row does not restate the
   rule (`corrections.tsv:4`). If the rule lives nowhere yet, write it into its owner (a skill, a
   repo doc, a routing table) first, then point the row at it (`correction-log:14-15`).
2. **Write the row with a command, not by hand.** A command keeps the columns aligned and can
   check the scope is a real path.
3. **Get the row to the shared copy quickly.** A row that sits on one laptop helps no one else.
   In my setup, 12 rows sat uncommitted for eight days before the publish path was fixed
   (`correction-log:21-23`). Publish each row through the team's normal review path, and scan it
   for secrets before it leaves the machine.
4. **Show matching rows at session start.** The start-of-session step reads the log, keeps rows
   whose `scope` matches the current repo (or `*`), and puts them in front of the agent
   (`corrections.tsv:2`).
5. **When an owner moves, fix the row's pointer**, not the rule text in the row
   (`corrections.tsv:4`).
6. **Review the log monthly.** A scope or job that keeps collecting rows is a signal: the owner
   is unclear, hard to find, or wrong.

## What it does not do

- It does not enforce anything. It tells the next session what was corrected; the owner holds
  the rule.
- It does not capture code-quality feedback. That belongs in review.
- A row count is not an adoption measure. Fewer rows can mean fewer mistakes or fewer people
  bothering to log.

## Output

One shared, tab-separated log with the seven columns above, a command that appends to it, and a
session-start step that shows matching rows. Each month: the rows added, and any scope with
repeat corrections.
