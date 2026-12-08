---
name: decision-practice
description: Build a short, paper-first practice set that shows how a person makes judgment calls in their craft, scored against what senior practitioners would do, ending in a development conversation rather than a ranking. Use when a lead wants to develop judgment, not test knowledge.
tier: champion-specific
owner: your-team@your-org.example
status: draft
---

# Decision Practice

## Intent

Most skills tests measure what people know. Judgment shows in what they decide under real
conditions, and in the gap between what they believe they should do and what they would do.
This skill adapts a method from an earlier coach-assessment project. That project built a full
app in two days, but no senior coach ever calibrated its questions, and no real coach is
recorded as taking it. So this version stays on paper until the seniors agree on enough
scenarios. Treat it as a method to try, not a proven one.

## When to use

- A lead wants to see how teammates make the calls their role depends on
- A team wants a shared picture of what "senior judgment" means in its craft
- Before anyone proposes building an assessment app (run this on paper first)

## Files in this folder

- `scenario.template.md`: one scenario, with both question shapes below
- `calibration.template.csv`: one row per person per question
- `spread_check.py`: reads the CSV and says which scenarios are ready and whether scores spread
- `conversation.template.md`: the development conversation that replaces a ranking
- `intake.template.md`: six questions to ask each teammate before their first set
- `levels.md`: the L1 to L4 ladder used to place a teammate and set the practice goal

## Instructions

### 1. Start with a short intake

Ask each teammate the six questions in `intake.template.md`. Use the answers to pick a
starting level from `levels.md` and to choose scenarios from their kind of work. Keep the
answers on systems the organization approves for staff information. The intake is not scored.

### 2. Draft ten scenarios from real decisions

Each scenario is a situation the team actually faced. Remove names and identifying detail.
Write and store scenarios on systems the organization approves for that material. Use
`scenario.template.md`. Each scenario carries two questions:

- **Should and would.** Ask what the right move is, then what the person would actually do
  this week. Score them separately. A gap between them is a development topic, never a
  penalty.
- **Forced ranking.** Give three or four options that are all defensible and ask the person to
  rank them. The ranking shows style and priorities. Do not mark a "right" order unless the
  seniors agree on one in step 3.

If the drafter has fewer than ten real decisions, stop and say so. Do not invent scenarios.

### 3. Calibrate with two or three seniors first

Each senior answers every question alone, before seeing anyone else's answer. Enter the
answers in a copy of `calibration.template.csv` named `calibration.csv`, with `role` set to
`senior`. Then run:

```bash
python3 ~/.claude/skills/decision-practice/spread_check.py calibration.csv
```

That path is where `./install.sh --champions` puts the script. In a checkout of
this kit, the script is at `champions/skills/decision-practice/spread_check.py`.

The script treats a question as **ready** when at least two seniors answered and the share
choosing the most common answer reaches the threshold (default two thirds). Seniors'
agreement becomes the scoring key, with partial credit for answers some seniors chose. A
question the seniors split on is **not ready**. Rewrite it or drop it. Do not settle it by
majority vote.

If fewer than six questions are ready, stop. The scenarios need work before anyone else sees
them.

### 4. Run it with the team

Teammates answer the ready questions. Add their rows with `role` set to `learner` and run the
script again. It reports each learner's score and checks that the scores spread out. If the
scores bunch into one or two values, the questions do not tell people apart. Fix the
questions before reading anything into the scores.

### 5. Hold a development conversation, not a ranking

Use `conversation.template.md`. Cover three things: the person's should/would gaps, the style
their rankings show, and one or two questions where they differed from the seniors. End with
one practice goal, tied to the next exit check in `levels.md`, and a date to repeat the set.

## Expected output

The script prints one line per question (`ready` or `not ready`, with the agreement share),
then learner scores and the spread verdict. Its exit code is 0 when everything is ready and
scores spread, 1 when anything is flagged, and 2 when the input cannot be read.

## Anti-patterns

- Never score against a key the seniors did not agree on
- Never publish a leaderboard or use the scores for placement or pay decisions
- Never build an app before the paper version has run once with real seniors
- Never invent a scenario, or keep identifying client detail in one

## Related

- `champions/skills/team-skill-library/SKILL.md`: the first enablement step
- `champions/skills/ask-the-team-pilot/SKILL.md`: the third
