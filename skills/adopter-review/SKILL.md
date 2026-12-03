---
name: adopter-review
description: Review a whole repository from the seat of a skeptical engineer who has to run it on their own work machine. Finds single-machine assumptions, data leaving through the wrong account, unbacked-up deletes, safeguards that fail silently, and claims the code does not keep. Use before sharing or publishing a repo, installing someone else's agent tooling, or when asked "what would an outsider say about this?", "tear this apart", or for a fleet-wide pass. Not for reviewing a diff, a document, or a screen.
---

# Adopter review

A diff review asks whether a change is correct. This asks whether a stranger should trust the whole
thing. The author is the worst person to answer, because every assumption that is true on the
author's machine is invisible to them.

## Run it

1. **Use a reviewer that did not build it and has not read your rationale.** A fresh worker, on a
   different model family from the author where you have one, read-only. Follow the host's dispatch
   rule if it has one.
2. **Give it a clean clone of the default branch**, not your checkout. A checkout holds untracked
   secrets and half-finished work, and the stranger would get neither.
3. **Check whose code it is first.** The reviewer's model runs on some account. If the repository
   belongs to a client or an employer, use an account they approved or do not run it. The review
   must not commit the first fault it looks for.
4. **Send [`PROMPT.md`](PROMPT.md) as written**, plus the repository's name. Do not add your own
   suspicions, earlier findings or a summary of the design. A hinted reviewer returns the hint.

## Judge what comes back

A finding is a claim until you have checked it yourself.

- Open each cited line. For anything rated high, reproduce it in a throwaway home folder or a
  synthetic fixture, or name why you could not.
- Sort each one: **confirmed**, **confirmed with conditions** (say how likely they are), **documented
  choice** (decide whether it is still the right one), or **wrong** (say what the reviewer missed).
- Fix the coupling named in the report, not only the lines. Findings that share an assumption come
  back after a line-by-line fix.
- Answer the last question in writing, even if the answer is "nothing yet".

Report what was confirmed, what it means for a person who installs this, and what was not read.
A clean report from a reviewer that read four files is not a clean repository.

## Test the reviewer before trusting a clean result

Run it on a repository whose faults you already know and have not told it about, at the commit
before they were fixed. Count what it finds unaided. Run a plain three-sentence ask beside it, on the
same model with the same files, at least twice each: if the long prompt does not find more, it has not
earned its length. Repeat when the prompt or the model changes.

This prompt was tested that way on 2026-12-03, with one model reading files and another scoring.
Each cell shows run 1 and run 2. The first version ran only once on the seven projects.
None of the eight is this repository. The person who wrote the prompt had not seen their known faults.
One thing changed after the test: unsettled claims now have their own section in the output.

| | Plain ask | This prompt | Its first version |
|---|---|---|---|
| Seven projects, 62 known faults, fully found | 17, 15 | 15, 18 | 10 |
| Claims to check | about 145 | 94, 102 | 71 |
| New claims checked false, of 35 | 1 to 3 | 1, 0 | 0 |
| List price per review | about $0.50 | about $0.90 | about $0.75 |
| One installable tool, 20 known faults, fully found | 4, 2 | 4, 3 | 3, 3 |

What that supports:

- **It ties with a plain ask on what it finds.** The gap between prompts is no bigger than the gap
  between two runs of the same one. Its advantage is fewer claims to check, in a fixed format a script
  can read. For a one-off, send the plain ask and then your own question: "You are a red team
  reviewer. You review and report findings inline. You do not edit anything."
- **One review misses most known faults**, whichever prompt you use. Run it twice, or with two models,
  when the answer matters.
- **A cap on findings may cost findings.** The first version said "three real findings beat ten" and
  found the fewest. That line is gone, along with other changes, so this is a guess and not a result.

## Across many repositories

Keep an explicit list of which repositories may be sent, with private ones off until listed. Record
the commit and the prompt version with each report, skip pairs already reviewed, and rank by what
other people run and what runs unattended. Reviews are cheap. Verifying the findings is the cost, so
check the high ones first and say plainly which are still unverified.
