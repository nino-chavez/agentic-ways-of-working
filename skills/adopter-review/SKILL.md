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
before they were fixed. Count what it finds unaided. Repeat when the prompt or the model changes.
A prompt tuned on one repository's faults is only proven on that repository.

The first test of this prompt, on 2026-12-03, was on this repository before a set of outside review
comments was fixed. It found seven of the ten points and three faults the outside review had not
raised. It missed a commit guard that passed when its word list was absent, guards that failed
without a log, and a token figure that read like money. That score flatters it: the prompt was
written by someone who had read the comments, and its server example is one of them.

## Across many repositories

Keep an explicit list of which repositories may be sent, with private ones off until listed. Record
the commit and the prompt version with each report, skip pairs already reviewed, and rank by what
other people run and what runs unattended. Reviews are cheap. Verifying the findings is the cost, so
check the high ones first and say plainly which are still unverified.
