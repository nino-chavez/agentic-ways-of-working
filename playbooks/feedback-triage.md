# Stakeholder feedback triage, weighted by commitment

**Status: generalized from my `blueprint-triage` skill**
(`blueprint-triage/SKILL.md`) and Blueprint's
`mom-test-validation-pattern.md`. I have used it on my own initiatives. It has no usage count. Triage only classifies; it does not return a disposition to the reviewer.

**Use it** after a demo, a workshop readout or a review cycle, and as change-request triage
during delivery. Without it, every opinion gets treated as a requirement and scope drifts.

## Step 1: classify each item

| Category | Means | Default action |
|---|---|---|
| **bug** | The deliverable is wrong: inaccurate, broken, contradicts another document. | Fix first. |
| **scope-add** | Something that was not in scope that the stakeholder wants. | Needs a scope decision. |
| **scope-clarify** | The boundaries are unclear; restate them. | Fix the document. |
| **opinion** | A preference about phrasing or emphasis that changes no facts. | Discretionary. |
| **question** | The stakeholder needs an answer, not a change. | Answer it. |
| **kudos** | Praise, no action. | Log it; never count it as demand. |
| **market-signal** | Evidence about the stakeholder's own problem or process, not about the deliverable. | Feed it to discovery. |

## Step 2: record what the stakeholder gave

| Gave | Weight | Looks like |
|---|---|---|
| **money** | highest | A budget line, a signed pilot or change order |
| **reputation** | high | An introduction to the budget owner, bringing their team, a public sponsor |
| **time** | medium | A booked working session, a long annotated review |
| **none** | lowest | Hallway compliments, unprompted opinions, "looks great" |

## Step 3: decide

- A **scope-add** that came with nothing is a wishlist item. Defer it by default.
- The same scope-add backed by money or reputation is a candidate change order. Size it before
  agreeing to it.
- **Kudos never counts** toward validating demand, however much of it there is.
- Ask about past behavior ("when did this last cost you time?"), not hypotheticals ("would you
  use this?"). Answers to hypotheticals are not evidence.

## Output

One row per item: the quote, its category, what was given, the decision, and the owner.
