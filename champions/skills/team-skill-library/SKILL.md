---
name: team-skill-library
description: Stand up and grow a shared skill library for one team. Use when a Champion wants teammates to install the same AI skills, add their own, and show whether anyone uses them; also before writing any new skill, to check one does not already exist.
tier: champion-specific
owner: your-team@your-org.example
status: draft
---

# Team Skill Library

## Intent

A shared skill library usually fails in one of two ways. Nobody installs it, or only its
author ever adds to it. Building the skills is the easy part. Getting them into the tools the
team already uses, and getting a second person to contribute, is the hard part.

This skill came out of a review of past enablement projects. The tools one person built alone
were finished, but there was no evidence they reached anyone. The one library that got a
teammate contributing had no approval gate and installed in one command. This skill turns that
lesson into steps. Treat it as a method to try, not a proven one.

## When to use

- A Champion wants their team to share skills instead of each person keeping their own
- Someone is about to write a new skill (run the existence check in step 3 first)
- A library exists but nobody adds to it, and the Champion wants to know why

## Files in this folder

- `walkthrough-session.template.md`: a 60 to 90 minute session where a teammate uses a skill
  on their own work while you sit beside them

The reach-and-contribution log is `champions/templates/skill-library-log.template.md`.

## Instructions

### 1. Start from three real questions

Ask the Champion for the three questions their team asks most often, in the team's own words.
Each one should come from a real message, ticket or meeting. Do not invent questions. If the
Champion cannot name three, stop and say that collecting them is the first step.

### 2. Pick the home the team already uses

Ask where the team's AI work happens today: which agent or chat tool, which repository.
Put the library there. Rule out any home that needs a new account, a new app or a new channel.
Ask which tools the organization approves for internal material. Record the answer in the
library's README, because it decides what each skill may touch.

### 3. Check that the skill does not already exist

Before writing any skill, search for an existing one, in this order:

1. The team library itself (folder names, then each `description:` line)
2. This kit (`champions/skills/*/SKILL.md`)
3. The skills already installed in the person's agent

Report one of three results: **exists** (give its path), **close** (give the path and say what
differs), or **no match in what was searched**. Never report plain "no match". New skills
appear faster than any one search finds them.

If the result is **exists** or **close**, recommend extending that skill instead.

### 4. Write one skill per question

Use `champions/templates/SKILL.template.md`. Each skill gets its own folder, `<name>/SKILL.md`, with
any supporting files beside it. Claude Code only discovers skills in that shape. In the
Intent section, cite the real question that prompted the skill.

### 5. Make contributing cheaper than not contributing

- Install in one command, from whatever repository the team uses. For this kit that is
  `./install.sh --champions`.
- Allow a skill in as soon as it follows the template. Use review to improve it later, not to
  gate it.
- Keep a short table in the README of what belongs in the library and what does not.
- If a skill makes claims about a product or platform, pair it with `hallucination-scanner`
  run against the vendor's current docs.

### 6. Teach it on their own work

A skill nobody has seen used on real work rarely gets installed. For each of the first three
skills, run one walkthrough with a teammate, using `walkthrough-session.template.md`:

- The teammate brings a real task of their own and drives the keyboard throughout.
- They say what the skill will do before it runs, and check the result afterwards.
- If the same step fails three times, stop and fix the skill before the next session.

Ask each teammate who finishes a walkthrough to run the next one with someone else. That is
the cheapest route to a second contributor.

### 7. Count two things

Count both at two weeks and at six weeks, using `champions/templates/skill-library-log.template.md`:

- **Reach:** how many teammates have the library installed (ask, or check a shared config).
- **Contribution:** how many skills someone other than the Champion added or changed.

If reach is low, the home is wrong; go back to step 2. If reach is fine but contribution is
zero, contributing costs too much; go back to step 5, and run more walkthroughs (step 6).

## Expected output

```
TEAM SKILL LIBRARY PLAN
Home: <tool and repository the team already uses>
Approved for internal material: <tools, as the Champion stated them>
Questions -> skills:
  1. "<question in the team's words>" -> <skill-name> (exists | close | new)
  2. ...
  3. ...
Install command: <one line>
Measurement dates: <2-week date>, <6-week date>
```

## Anti-patterns

- Never invent the team's questions or quote a request nobody made
- Never put a skill that handles internal material in a home the organization has not approved
- Never add an approval gate before anyone outside the Champion has contributed
- Never claim the library "works" before the six-week count

## Related

- `champions/skills/hallucination-scanner/SKILL.md`: verifies a skill's platform claims
- `champions/skills/bootstrap-context/SKILL.md`: the project context file new skills should read
- `champions/skills/decision-practice/SKILL.md` and
  `champions/skills/ask-the-team-pilot/SKILL.md`: the next two enablement steps
