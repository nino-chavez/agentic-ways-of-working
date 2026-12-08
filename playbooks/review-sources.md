# What settles a claim, and the cold review

**Status: generalized from my own operating rules** (`working-style.md`,
§ Audit discipline) and Blueprint's `judged-screen-pattern.md`. One app's
`docs/evidence/screen-reviews/` holds 188 review files, 78 of which carry a `verdict:` line
(counted 2026-11-07). Across products, at least 508 agent-launched Codex threads from 2026-07-24
to 2026-11-07 were briefed as a cold review (a keyword floor over the Codex thread table's first
messages, counted 2026-11-07). The judged-screen pattern stays advisory, not a blocking gate,
until a second product's runs are confirmed end to end; the count shows repeat use, not that.

**Use it** whenever an agent or a person says something "works", "looks right" or "is done".

## Which source settles which claim

| Claim type | Settled by | Not settled by |
|---|---|---|
| **Appearance** | The rendered screen on the target device, opened by the person forming the verdict | Source code, passing tests, a summary of someone else's look |
| **Interaction** | Observed behavior: click it, submit it, watch the result | A test that only checks the code exists |
| **Accessibility** | The accessibility tree plus real behavior with keyboard and screen reader | A contrast score alone |
| **Implementation** | Source and tests | A status note saying it was done |
| **External platform behavior** | The vendor's primary docs, fetched in session, or a sandbox probe | Search snippets, memory, marketing pages |
| **A number** | The file or query that produced it, re-run | The document that quotes it |

Source and passing tests are evidence of intent, not of the result. When the question is what
a person sees, a reviewer's summary is still relay. The person forming the verdict opens the
rendered thing themselves.

## The cold review

A reviewer who did not build the thing judges it from the rendered result alone.

The brief gives the reviewer:

- **who the user is** and what they are trying to do;
- **five job questions**, each one a task the user must manage on sight (for example: "Can you
  tell what this page sells?" "Can you find the price?");
- **the captures**, at the real device sizes, and nothing else: no source, no design notes;
- **a class for every visible element**: needed, helpful, noise, or wrong;
- **a verdict rule**: accept, or revise with the specific failing job question.

The record states how the review was run (which captures, which reviewer, what was withheld),
so anyone can repeat it.

## Two reviews, two questions

- **Cold review:** does this work on sight? Sees only the captures and the job questions.
- **Conformance review:** did we build the idea that was chosen? Reads the direction record,
  then the captures.

Neither proves the other. A screen can match the chosen design and still fail a user.

## Keeping reviewers from burning out

Give each check an executor: a person, an agent, or an agent with human triage. The agent runs
the mechanical checks, and the person sees only what it flags. This comes from Atelier's
executor model. Measure reviewer minutes per artifact in the first pilot; I have not measured
them yet.
