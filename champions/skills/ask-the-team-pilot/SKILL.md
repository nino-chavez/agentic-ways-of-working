---
name: ask-the-team-pilot
description: Plan and measure a small pilot of an AI assistant that answers a team's recurring questions from its own documents, so people stop interrupting the few colleagues who know the history. Use before configuring any such assistant, starting with a baseline count.
tier: champion-specific
owner: your-team@your-org.example
status: draft
---

# Ask-the-Team Pilot

## Intent

Every team has one or two people everyone asks. An assistant that answers from the team's
documents sounds like the fix, but two things usually sink it. First, nobody counts how often
those people get interrupted before the assistant launches, so nobody can show afterwards
whether it helped. Second, much of what people ask was never written down, and no assistant
can answer from a document that does not exist.

This skill plans a pilot around both problems. It came out of a review of past enablement
projects, and nothing in it has been measured yet. Treat it as a method to try, not a proven
one.

## When to use

- A Champion wants an assistant that answers the team's questions from its documents
- Someone proposes building a custom bot before anyone has tried configuring an existing tool
- A pilot is running and nobody can say whether it is working

## Files in this folder

- `interruption-log.template.csv`: the baseline count, one row per question asked
- `pilot-plan.template.md`: scope, rules, measures and the stop-or-continue dates
- `pilot-review.template.md`: what works, what is broken, what is at risk and what to do
  first, each with its source; written at the midpoint and at the end
- `debrief.template.md`: what the team learned, written within a week of the pilot ending

## Instructions

### 1. Confirm the tool is approved before anything else

Ask which AI tools the organization approves for the team's internal documents. If the answer
is none, or nobody knows, stop. Record who can approve one. A general consumer AI tool is not
a substitute.

### 2. Count a baseline for two weeks

The people who get asked log each question in `interruption-log.template.csv`, with:

- what was asked (short, no client names)
- whether a document already held the answer (`yes`, `partly`, `no`)
- how long answering took, in minutes

Do not configure the assistant until the two weeks are done. Without the baseline, the pilot's
result can never be measured.

### 3. Read the baseline before choosing scope

Sort the questions into two piles:

- **Findable:** the answer exists in a document. The assistant can help with these.
- **Unwritten:** the answer lives only in someone's head. The assistant cannot help with
  these until someone writes the answer down.

If most questions are unwritten, start with documentation, not an assistant. Write up the
five most common answers first.

### 4. Configure before building

Fill in `pilot-plan.template.md`. Configure an approved tool that the team already uses. Plan
a custom build only if the pilot shows a specific gap that configuration cannot close, and
write that gap down before the pilot starts. The pilot follows these rules:

- It only reads documents. It never writes, files or sends anything.
- Every answer names the document it came from.
- When two documents disagree, it shows both and says they disagree.
- It says plainly when it found nothing, instead of guessing.

### 5. Measure against the baseline

After four weeks, repeat the two-week count with the same template and compare:

- interruptions per week, before and after
- minutes spent answering, before and after
- unwritten answers that got written down during the pilot

Write `pilot-review.template.md` twice: at the two-week midpoint, to catch problems early, and
after the final count. Every finding cites its source: a log row, a specific answer from the
assistant, or a document. Then decide to continue, change scope, or stop, against the targets
set in the pilot plan.

### 6. Debrief within a week

Fill in `debrief.template.md` with the team. Feed its last section back into the skill
library: a question the assistant kept failing on is often a skill or a document someone needs
to write.

## Expected output

A completed pilot plan, plus this summary:

```
ASK-THE-TEAM PILOT
Approved tool: <name> (approved by <person or policy>)
Baseline: <n> questions over 2 weeks; <x>% findable, <y>% unwritten; <m> minutes answering
Scope: <which kinds of question the pilot covers>
Build trigger: <the gap that would justify a custom build>
Review date: <date>; continue if <target>
```

## Anti-patterns

- Never launch before the baseline exists
- Never connect internal documents to a tool the organization has not approved
- Never let the assistant write to, file into or change any source
- Never count the assistant's own usage as success; count interruptions saved

## Related

- `champions/skills/hallucination-scanner/SKILL.md`: spot-check the assistant's answers
- `champions/agents/evergreen-doc-monitor.md`: catches documents drifting out of date
- `champions/skills/team-skill-library/SKILL.md` and
  `champions/skills/decision-practice/SKILL.md`: the first two enablement steps
