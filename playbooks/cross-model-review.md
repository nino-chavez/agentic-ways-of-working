# Cross-model review: a different reviewer, a fixed allowance, every finding checked

**Status: generalized from my `adversarial-review` skill**
(`adversarial-review/SKILL.md`) and the post-commit review
hook in agentic-ways-of-working (`git-hooks/README.md`). I run both on my own work. A query of my
local Codex threads table on 2026-11-07 found 2,163 agent-launched threads; 225 of them name
"adversarial" in their first message. Treat 225 as a floor: it is a plain keyword match, and
local Codex history starts on 2026-07-24. No team has used this playbook yet.

**Use it** before an agent's audit, spec, plan or status report gates a decision that someone
will be held to. A model reviewing its own family's work shares its blind spots. A review with no
stopping rule never ends.

## 1. Decide whether this artifact needs it

Run the cross-model review when an agent-made artifact is about to be relied on:

- an audit that says "clean", "no findings" or "verified" (`SKILL.md:12`);
- a spec marked build-ready after one pass (`SKILL.md:13`);
- a status report that says a milestone is done, based on agent-derived state (`SKILL.md:15`);
- anything going to stakeholders that the team will be held to (`SKILL.md:16`).

The special case: you wrote it, another instance of the same model reviewed it, and you are
about to pass that review on as the verdict. The chain still has no independent check
(`SKILL.md:18`). Small audits are not exempt; they are where the failure compounds (`SKILL.md:79`).

## 2. Pick a reviewer outside the author's model family

Another agent from the same family is not independent. Telling it to "be adversarial" does not
change that (`SKILL.md:75`). Use the first route that exists and is authorized:

1. **A required dispatcher.** Launch a read-only reviewer through it, so the launch leaves a
   routing receipt (`SKILL.md:30-31`). If the dispatcher fails, stop and report that no
   independent review ran. Do not fall back to a raw launch (`SKILL.md:32`).
2. **A direct call to a different model**, only when no dispatcher exists and the task allows it.
   Keep it read-only and label the route as chosen by you, not enforced (`SKILL.md:39`).
3. **A person.** Hand over the artifact and the list of agents that produced it, and say which
   parts no one outside the model family has checked (`SKILL.md:45-46`). Do not claim readiness
   on that person's behalf (`SKILL.md:47`).

Claim the reviewer's actual model only when the receipt shows it (`SKILL.md:33`).

## 3. Send the artifact and its sources, not a summary

Send the artifact, or its high-stakes section, with the exact locations of its sources. Add one
paragraph on what it claims and what decision it gates, plus the review allowance
(`SKILL.md:54-57`). Do not send another agent's summary of it. That summary is the layer the
review exists to bypass (`SKILL.md:58`).

## 4. Set the allowance before the first round

Read the task's and the repo's limits first. Stop at the first one that applies: a round limit,
a spent budget, a closed decision, or a point where another round cannot change the decision.
A reviewer asking for another round does not extend the allowance (`SKILL.md:90-93`).

When nothing sets a limit, the default is (`SKILL.md:95-98`):

1. one broad independent review;
2. apply only the fixes the task already authorized;
3. one focused pass that checks those fixes;
4. stop, and report what is still unresolved.

A re-review of a changed artifact spends the same allowance. Compare it against a saved hash of
the earlier version and attack only what changed (`SKILL.md:102-107`).

## 5. Check every finding against the source before acting

A review flag is a lead, not a fact. A clean review proves only what that reviewer found in the
scope it was given (`SKILL.md:62`). For each finding you keep, record the source or check that
confirmed, narrowed or rejected it. Mark each one as a sourced defect, an open question, or a
product call (`SKILL.md:64`). Reviewer agreement is not proof either (`SKILL.md:76`).

Two rules for fixes:

- **Fix the class, not the instance.** If a finding touches something with a lifecycle, check
  its start, change, stop, rollback and read paths in one fix (`SKILL.md:111-114`). In one past
  design review, three rounds each found a new blocker in the same lifecycle, because each fix
  answered only its own finding (`SKILL.md:124-128`).
- **Stop for the owner** when a fix would change an accepted decision. Record the question; do
  not hide a product choice inside a review disposition (`SKILL.md:118-120`).

Write the result into the artifact's own verification note, with the date and how each finding
was resolved, so nobody runs the same loop again (`SKILL.md:83`).

## 6. Keep a cheap per-commit layer underneath

The cross-model review is for artifacts that gate decisions. Under it, a post-commit hook
reviews every commit big enough to matter: 80 changed lines by default, or any change to a
listed sensitive path (`git-hooks/README.md:46-48`). It writes one machine-readable line:

| First body line | Means |
|---|---|
| `VERDICT: PASS <sha>` | no significant issues (`git-hooks/README.md:89`) |
| `VERDICT: CHANGES <sha>` | findings follow, cited as `file:line` (`git-hooks/README.md:90`) |
| `VERDICT: INVALID <sha>` | the reviewer answered without a verdict (`git-hooks/README.md:91`) |
| `VERDICT: FAILED <sha>` | the reviewer did not finish (`git-hooks/README.md:92`) |

The commit hash is on the line because the hook can skip commits, so the file may describe an
older commit (`git-hooks/README.md:97-99`). The gate is an exact match on PASS for the current
head (`git-hooks/README.md:103`). Anything else, including a different hash, means the review is
not finished (`git-hooks/README.md:106-107`). After a small fix commit, review the head by hand
(`git-hooks/README.md:114`). Before this line existed, scripts grepped for a friendly phrase, so a
review with findings and a review that ignored the format looked the same
(`git-hooks/README.md:121-123`).

This hook uses the author's model family, so it is a fast first filter, not the independent
challenge.

## Limits

- **It does not prove the artifact right.** It finds what one reviewer found in one scope. The
  last fix in a round is still unverified until something checks it (`SKILL.md:132-133`).
- **The allowance is a cost control, not a quality guarantee.** Report what was left open.
- **The 225 count is a floor from a keyword match**, not a count of completed reviews. It does
  not show how many findings were real.
- **The per-commit layer is only as strict as its trigger.** Small commits under the threshold
  are skipped unless forced (`git-hooks/README.md:67`).

## Output

A short review record kept with the artifact: the reviewer route and its receipt, the allowance,
each finding with its source check and disposition, the open questions, and the date. For code,
a `VERDICT: PASS` line that names the current head.
