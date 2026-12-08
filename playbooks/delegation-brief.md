# Delegation brief: one standard for agents and colleagues

**Status: generalized from my `dispatch-wave` skill**
([`skills/dispatch-wave/SKILL.md`](../skills/dispatch-wave/SKILL.md), its nine-field brief). I use it
when I hand work to several agents at once. Of the 2,163 agent-launched Codex threads on this
Mac (2026-07-24 to 2026-11-07, counted from the thread table), roughly half were exploration or
implementation briefs, by a keyword sweep of their first messages. The clauses that recur across
them are under "Clauses that recur in practice" below. No team has used it yet.

**Use it** whenever work goes to someone who was not in the conversation: an agent, a
contractor or a colleague. The person receiving the brief starts cold, so anything left out of
the brief comes back as drift (`SKILL.md:36`).

## Before writing the brief

Do not delegate yet if any answer is no (`SKILL.md:12-18`):

1. Is the spec complete: the goal, the output structure, the tone?
2. Can the work be done without judgment calls only you can make? If not, do it yourself.
3. If several people or agents run at once, do their edits stay out of each other's files?
4. Have you listed what they will share while running (a test environment, accounts, ports, a
   browser, a database) and how each one is kept separate? A shared resource with no answer
   means no (`SKILL.md:20-32`).

## The fields

| # | Field | What it holds |
|---|---|---|
| 1 | **Goal and reader** | What the output is, and who reads it cold (`SKILL.md:38`) |
| 2 | **Read first** | Exact paths or links to the sources to follow, plus one worked example of the finished thing (`SKILL.md:39`) |
| 3 | **Output shape and scope** | Every section and item expected. The files to read, listed apart from the files to edit, including new ones (`SKILL.md:40`) |
| 4 | **Cross-references** | Links to other work in progress, marked so the receiver does not try to verify them yet (`SKILL.md:41`) |
| 5 | **Exclusions** | What not to do: no padding, no inflation to hit a length, plus the repo's own rules (`SKILL.md:42`) |
| 6 | **Voice and length** | Match the example; a natural range, not a target (`SKILL.md:43`) |
| 7 | **Report back** | What comes back: paths, line counts, links that did not resolve, judgment calls made (`SKILL.md:44`) |
| 8 | **Isolation** | The receiver's own values for every shared resource from the check above, written out, not as a rule to interpret (`SKILL.md:45`) |
| 9 | **Cleanup** | Everything the receiver starts, it stops before reporting, and the report lists what was left and why (`SKILL.md:46`) |

### The evidence rule

If the brief carries classifications or other calls you made from labels, summaries or memory
rather than the source itself, mark them as a starting guess, not a spec. Tell the receiver to
check each one against the source and to quote the source whenever it disagrees
(`SKILL.md:48`). In one sweep, 16 of about 70 such guesses were wrong, and the quote rule caught
all sixteen (`SKILL.md:48`).

### Clauses that recur in practice

These four lines recur across the agent-launched briefs counted in the Status line. They are a
pattern from a keyword sweep, not a measured effect:

- **A time cap.** The receiver stops and reports at a stated limit, even if unfinished.
- **"You are not alone in the codebase."** Other workers edit nearby; do not revert what you did
  not write.
- **Owned paths.** The exact files or folders this receiver may change. Everything else is
  read-only.
- **No spawning.** The receiver does not start its own sub-workers unless the brief says so.

## When the work comes back

1. Check the actual change against the scope, not the receiver's report of it. A report that
   says it stayed in scope is a claim; the diff is the evidence (`SKILL.md:98`).
2. Check that the cross-references in field 4 now resolve.
3. Compare anything that two briefs shared. Parallel receivers sometimes invent details that do
   not match.
4. Check the cleanup the same way: nothing the receiver started is still running.

## Filled example (neutral task)

> **1. Goal and reader.** Write `docs/runbooks/rotate-api-keys.md`: a runbook for rotating the
> payment sandbox's API keys. Reader: an on-call engineer who has never done it, at night.
>
> **2. Read first.** `docs/runbooks/restore-database.md` (the worked example to copy for
> structure) and `docs/secrets.md` § Rotation.
>
> **3. Output shape and scope.** Sections: When to rotate, Before you start, Steps, Verify,
> Roll back. Read: `docs/`, `config/`. Edit: only the new file.
>
> **4. Cross-references.** Link `docs/runbooks/index.md`, which another person is updating
> now. Do not check that link yet.
>
> **5. Exclusions.** No key values, real or example. Do not run any rotation. Do not edit
> any other file.
>
> **6. Voice and length.** Match the example runbook: imperative steps, one action each.
> About 60 to 120 lines.
>
> **7. Report back.** The path, its line count, any step you could not confirm from the docs,
> and any judgment call.
>
> **8. Isolation.** Docs only. No test environment, no browser, no shared accounts.
>
> **9. Cleanup.** None expected. If you start anything, stop it and say so.
>
> **Evidence rule.** I think the rotation needs a deploy afterwards. Treat that as a guess:
> confirm it in `docs/secrets.md`, and quote the line if it says otherwise.

This example is invented. It is not a record of a real task.

## Output

A brief with all nine fields filled in plus the evidence rule, kept with the work it
produced. After return: a short check note covering the diff against the scope, the links, and
the cleanup.
