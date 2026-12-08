# Technology bakeoff

**Status: generalized from two bakeoffs in my own repos.** One compared a shipping transcription
engine with two candidates (`transcription-engine-comparison.md`). The other
compared video-generation routes for a subscription renewal (`PLAN.md` and
`FINDINGS.md`). The switch bar, the content-free receipt and the dated decision have all been
used. Blind paired scoring was designed (`PLAN.md:47-53`) but never run: the route under test
refused the inputs at no cost (`FINDINGS.md:3-19`), and the decision followed from that refusal
(`FINDINGS.md:32-34`).

**Use it** before choosing between a current tool and a challenger: an engine, a model, a
vendor, a hosting route.

## 1. Set the switch bar before any run

Write down what a challenger must clear to replace the incumbent, and what decision each result
leads to. Do this before you see any output.

- **What must not get worse.** Name the qualities the incumbent already delivers. A challenger
  must match them on the same material. A speed gain does not excuse a worse result:
  "A latency improvement does not excuse a worse record"
  (`transcription-engine-comparison.md:64`).
- **What counts as better.** Name the gain that would justify the switching cost, in the units
  the user feels (waiting, setup, cost per finished unit).
- **A decision rule with every branch.** For example: switch, keep, or use both for the jobs
  each wins (`PLAN.md:56-60`). Name what would change the rule (`PLAN.md:62`).
- **Controls.** Add an input where the right answer is known, such as silence that must produce no
  text (`transcription-engine-comparison.md:63`).

Freeze the inputs and any reference answers first. If you correct something after seeing output,
disclose it and show it was mechanical, not a new choice of favourable material
(`transcription-engine-comparison.md:294-302`).

## 2. Run it fairly

- Same inputs, one candidate at a time, measured the same way.
- Measure setup, the main step, and the whole job separately.
- Say what one machine or one sample cannot establish. "One sample per test. This is a decision
  check, not a benchmark" (`PLAN.md:7`).
- Set a spending cap and record actual cost from the provider's own billing figure. Record a
  missing figure as unknown, never as zero (`PLAN.md:37-43`).

## 3. Score blind where a person judges

When the verdict is a person's judgment (likeness, tone, note quality):

1. An agent first opens every output and rejects broken ones.
2. The judge sees pairs with shuffled labels. The key lives in a separate file.
3. Each pair answers one plain question, such as "which is more recognizable?" or "is this the
   same person, yes or no?" (`PLAN.md:49-53`).

Measured figures (time, cost) need no blinding. Judgments do.

## 4. Record a content-free receipt

Keep raw inputs, outputs and logs in private storage outside the repo. Commit a receipt that
holds only metadata and hashes: input identities, versions, machine, timings, scores
(`transcription-engine-comparison.md:104-108`, `:271-273`). Anyone can check the numbers
without seeing the content.

## 5. End with a dated decision and a revisit trigger

- **Lead with the decision**, then the reason. In the transcription case, the fastest candidate
  (11.74 s against the incumbent's 46.37 s on one 38:54 meeting,
  `transcription-engine-comparison.md:116`) was not adopted, because it did not yet produce a
  validated result sooner and did not prove a better record (`:14-18`).
- **Date it.** "Decision, stay on [the current plan] through the renewal" (`FINDINGS.md:32`).
- **Name the revisit trigger**: a date or an event, and the cheapest test that would settle the
  open question ("Revisit before" the renewal date, with one small test named,
  `FINDINGS.md:40`).
- **Name what would change the recommendation** (`transcription-engine-comparison.md:250-266`).

## Output

A plan with the switch bar and decision rule written before any run; a content-free receipt; a
results section that states its limits; and a dated decision with its revisit trigger.
