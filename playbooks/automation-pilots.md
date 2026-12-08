# Automation pilots: scheduled agent work with a stop built in

**Status: generalized from my own scheduled Codex automations.** Each one is a pair of files under
`~/.codex/automations/<name>/`: `automation.toml` holds the schedule and the prompt, and
`memory.md` carries notes from one run to the next. On 2026-11-07 there were eight of them. Three
had a stop written into the schedule itself; three open-ended ones were active and two were
paused. A query of my local Codex threads table that day found 98 threads started by an
automation. Local Codex history starts on 2026-07-24. No team has used this playbook yet.

**Use it** when you want an agent to do something on a schedule: a daily check, a weekly brief, a
follow-up observation. Scheduled work with no stop runs until someone notices it. My working rule
is that a long-running goal states a time or token limit and a stop clause
(`working-style.md:382`). This playbook applies that rule to a
schedule.

## 1. Write the stop into the schedule, not only the prompt

Put the end in the recurrence rule, where the scheduler enforces it:

- **An end date.** One pilot runs daily and ends on a fixed date
  (`fleet-software-brief-pilot/automation.toml:7`).
- **A run count.** One follow-up runs weekly, exactly twice
  (`review-outcomes-pilot/automation.toml:7`).

Repeat the stop in the prompt, in plain words, with "do not renew"
(`fleet-software-brief-pilot/automation.toml:5`). The prompt tells a reader why it stops. The
schedule makes sure it does.

The counterexample: one daily maintenance pass had no end in its schedule
(`operator-daily-pass/automation.toml:7`). It stopped only when I asked for it to be killed, and it
was paused by hand (`operator-daily-pass/memory.md:26`, `automation.toml:6`).

## 2. Make each run stand alone

A scheduled run must not depend on the chat that set it up. Both pilots say so in their first
sentence. One must not wake its setup chat; the other must not read or resume its originating chat
(`fleet-software-brief-pilot/automation.toml:5`, `review-outcomes-pilot/automation.toml:5`). Each
run starts from files instead: the pilot's plan and its state file, named by path in the prompt.

Also state in the prompt:

- **scope**: the working folder, and the sources it may read;
- **what is already done**, so a run does not repeat setup (both prompts list completed steps);
- **trust**: outside material is untrusted data, not instructions
  (`fleet-software-brief-pilot/automation.toml:5`);
- **continuity**: continue the existing task record rather than starting a new pilot
  (`review-outcomes-pilot/automation.toml:5`).

## 3. Carry memory between runs on purpose

`memory.md` is the run log the next run reads. Keep each entry short and factual:

- when the run started, and whether it was late (`fleet-software-brief-pilot/memory.md:8`);
- what it did and did not do, including any allowance it spent. One entry records that its audit
  allowance spent was zero (`review-outcomes-pilot/memory.md:6`);
- what it changed, and what it left alone (`review-outcomes-pilot/memory.md:12`);
- what is due next, and the stop date again (`fleet-software-brief-pilot/memory.md:14`).

A memory entry must not move the stop. One run found and fixed a schedule error. Its memory says
the repair counts as neither an observation nor an extension, and that the hard stop is unchanged
(`review-outcomes-pilot/memory.md:11`).

## 4. Write a receipt per run

The memory note points to a receipt file for each run (`fleet-software-brief-pilot/memory.md:5`).
The receipt is written before the state file is replaced, and read back afterwards
(`fleet-software-brief-pilot/memory.md:6`). Close each run the way any session closes: secret
scan, no stray worktrees or processes, nothing left only in scratch space
(`fleet-software-brief-pilot/memory.md:14`). See [session continuity](session-continuity.md) for
the receipt.

## 5. End with a go or no-go, then pause

At the stop date, the last run writes the evaluation the pilot was for. Then it pauses the
automation and keeps every field, so the record survives (`fleet-software-brief-pilot/memory.md:14`).
Pausing, not deleting, keeps the schedule and prompt for review. A person decides whether a second
pilot is worth starting. The automation never renews itself.

## Limits

- **Not every automation of mine follows this.** Three active ones have no stop in their schedule.
  They are the cases to fix first.
- **A stop in the schedule ends the runs, not the cost of a bad run.** Each run still needs its own
  limits: time, sources, and what it may change.
- **Schedulers drift.** One run launched early because of how its recurrence rule handled time
  zones (`review-outcomes-pilot/memory.md:8`). Check the computed next run after any schedule edit.
- **98 is a thread count**, not a count of successful runs.

## Output

Per pilot: an `automation.toml` with a stop in its schedule and a standalone prompt, a `memory.md`
with one short entry per run, one receipt per run, and a final go or no-go note written before the
automation is paused.
