# Model tier routing

**Status: a working routing rule in one repo, with its savings unmeasured.** The rule and its
agents exist and are used. What I measured is how much of the work was cheap enough to route
down, not what routing saved. One small effort test is cited below. No team other than mine has
used this.

**Use it** when an agency runs repeated agent work (renders, edits, audits) and wants to
match model strength to the way a mistake would be caught.

## 1. Route on who catches a wrong answer

Do not route on the task's name. Route on what catches the error
(`asset-render-standard.template.md:25-31`):

| What catches a wrong answer | Tier | Model class |
|---|---|---|
| A mechanical gate: self-test, contract test, pixel diff | Mechanical | cheapest |
| A gate exists, but the work is real editing | Standard | middle |
| A person judges it, or failure is silent | Judged | strongest |

A task takes the highest tier any row matches, and nothing de-escalates mid-task (`:33`).

## 2. Name the failing command

Before dispatch, name the command that would fail if the output were wrong. If you cannot name
one, the task is judged (`asset-render-standard.template.md:35-36`).

Anything with copy, a price, a date or a photograph is judged (`:54-56`).

## 3. Escalate on three triggers

Stop and redo at the judged tier if the self-test fails in a way you cannot localize in one
edit, the task turns out to touch copy, a price, a date or a photograph, or the output leaves
the repo (`asset-render-standard.template.md:54-56`).

## 4. Keep the gates the same at every tier

Cheaper does not mean looser. Tier changes the model; every gate runs at every tier
(`asset-render-standard.template.md:40`). Routing does not review output, and a person still
approves anything an audience sees (`AGENTS.md:58-59`).

## 5. Know what the evidence says

- **Headroom, measured.** Across 367 render-tool calls in one month of sessions, 301 ran on
  the strongest model. Orientation, self-test, data-prep and render-run turns averaged
  725 to 766 output tokens against 1,707 for authoring, and were 161 of the 367 turns
  (`AGENTS.md:53-55`).
- **Savings, not measured.** Whether routing cuts spend is unmeasured, and the file says to
  re-run before claiming it (`AGENTS.md:55-56`).
- **Manual switching is common.** A count taken from session openings, approximate, shows the
  `/model` command about 112 times and `/effort` about 30 (local session sweep,
  2026-11-07; a count of typed commands, not of outcomes).
- **Effort test.** In one test of 3 bug fixes, 2 runs per setting, 12 of 12 runs passed all
  hidden tests at medium and at the highest effort; medium cost about half as much. The
  highest effort closed one untested gap that medium missed
  (memory note `project_opus_effort_ab_verdict.md`). The policy that followed: medium for
  routine well-tested work a person reviews; the highest for guards, security and unattended
  work.

## What this does not claim

- It does not claim routing saves money. The savings are unmeasured.
- The effort test is 12 runs on 3 tasks in one language. Do not generalize it.
- The command counts show habit, not value. They do not say the switches were right.
- "I cannot name the failing command" is a judgment, and a person makes it. A cheap model
  cannot decide its own tier.

## Output

A tier table with a named gate per row; a rule that unnamed gates mean the judged tier; a
before-and-after cost comparison before anyone claims a saving.
