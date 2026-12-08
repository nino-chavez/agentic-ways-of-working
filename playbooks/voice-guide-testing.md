# Voice guide testing

**Status: one recorded test, run on my own email guide, and it failed.** The test method came
from a chat-voice study. The long-form cold-read panel was run once, on one published post.
Treat both as methods I used a few times on my own writing, not as a validated procedure.

**Use it** before an agency adopts a client brand-voice guide or an AI writing prompt, and
again whenever someone adds rules to one.

## 1. Treat the guide as a hypothesis

A guide is an untested hypothesis until it beats a no-guide control on real samples it has not
seen (`writing.md:127-128`). Rule counts, tidy examples and
author confidence prove nothing.

## 2. Build the test

1. **Collect real samples.** Pull actual messages or copy the client's writer produced. Hold
   some out; do not show them to whoever writes the guide.
2. **Set the arms.** At least these: the guide, the same task with no guide, and one generic
   assistant baseline. The email test had four: two guide versions, ambient context, and a
   generic assistant (`email-voice.md:35-38`).
3. **Score on what the guide claims.** Measure deviation from the real samples on the
   dimensions the guide says it controls. Include length and question rate, not only wording.

## 3. Read the result honestly

My email guide lost. Total style deviation from real replies: guided v1 scored 263, guided v2
scored 251, the no-guide arm scored 171, and a generic assistant scored 236
(`email-voice.md:36-38`). Lower is closer to the real writer, so the guides made drafts worse.

Two causes showed up:

- The first version overdid markers. It added greetings, sign-offs and exclamations
  unconditionally where the real behavior was conditional (`email-voice.md:39-40`).
- The patched version overcorrected: drafts ran far shorter than real ones, with no questions
  (`email-voice.md:40-41`).

The sample was small (n=7, `writing.md:130`). It is a warning, not a measurement of any other
guide.

## 4. Act on the result

- Keep corpus findings as diagnostics until they improve held-out writing. Do not add a
  question, a self-correction or an open ending only to raise a metric (`writing.md:101-104`).
- Retest after every rule change. Rule accretion is the failure this test exists to catch.
- If the guide loses, ship the no-guide arm or a smaller guide, and say why.

## 5. For long-form prose, add a cold-read panel

Voice tests measure style. They do not measure whether a reader can follow the piece. A post
that passed the voice guide and the build gates still left its own author unable to say what
it taught (memory note `feedback_cold_read_panel_prose.md`).

1. Spawn three readers that have seen neither the draft's history nor the repo: a target
   practitioner, a non-practitioner manager, a skeptical peer.
2. Add a fourth, non-Claude reader to catch what Claude-on-Claude reading shares.
3. Give each only the published page, and hide the stated takeaway until step 6.
4. Run ten steps in order, writing answers before reading on: prediction after 150 words,
   full read, the point in one sentence, what to do next, stall points with exact quote and
   smallest fix, comparison with the stated takeaway, every inferred term, cuttable
   paragraphs, who acts in each section, and confidence from 1 to 5.
5. Detect only; no rewrites. Trust problems that several readers hit, not one report.
6. Weight readers who quote exactly over readers who paraphrase; paraphrase can mean they read
   a summary.

In the one recorded run, the panel found an undefined main actor, 21 terms the reader had to
infer, and a takeaway that appeared only in the last section.

## What this does not claim

- One failed email guide does not show that guides fail. It shows they can, and that I could
  not tell without a control.
- The panel ran once. I have no figures on how often it catches what an editor misses.
- Seven samples is a small test. Use more for a client guide.
- Passing the test shows closeness to past writing, not that the writing is good.

## Output

A table of arms and deviation scores on held-out samples; a ship-or-shrink decision for the
guide; for long-form, a panel synthesis with problems ranked by how many readers hit them.
