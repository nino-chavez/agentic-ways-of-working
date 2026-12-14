# AI Champions Kit

A shared library of **Claude Code skills and subagents** for AI Champions — anyone
driving AI adoption inside a team, function, or company. Copy what you need into any
project, repo, or Claude Project and go.

**Inventory**: 12 skills, 5 subagents, 6 starter templates, 1 migration example and 1 blind review workshop.

This kit used to be its own repository, `ai-champions-kit`. It moved here on 2026-12-08 with
its history; its first commit is dated 2026-11-07.

## What is a "skill" and what is a "subagent"?

- A **skill** is an instructional markdown file Claude Code loads on demand. It teaches
  Claude how to do one specific thing well (e.g., run a PII scan, enable prompt caching,
  audit brand voice). Each skill is a folder, `.claude/skills/<name>/SKILL.md`. Claude Code
  only discovers skills in that shape.
- A **subagent** is a delegated worker Claude Code can hand a scoped job to. Subagents
  run in their own context and report back — great for bounded tasks, independent reviews,
  or anything that would otherwise flood the main conversation with noise. They live in
  `.claude/agents/`.

After running the installer, open Claude Code in the target project and the skills/
subagents are immediately discoverable — no restart, no config.

## Who this is for

Anyone using Claude Code, Custom GPTs, Claude Projects, or building internal AI workflows —
whether you're an engineer, a professional-services lead, a brand/marketing lead, or a
non-coder in legal, people-ops, or revenue-ops. Each skill names the group it serves, so you can pick what's
relevant to your role.

## What's in the box

```
champions/
├── skills/        One folder per skill: <name>/SKILL.md. The `tier:` line in each says who it is for
├── agents/        Delegated workers, one file each
├── templates/     Starter files: CLAUDE.md, brand voice, PII policy, skill and agent templates
└── examples/      Real migration patterns (e.g., Custom GPT → Claude Projects)
```

## Install

From a clone of `agentic-ways-of-working`:

```bash
./install.sh --champions --dry-run   # print the plan and change nothing
./install.sh --champions             # add these skills and agents to your Claude Code setup
./install.sh --no-champions          # take them out again
```

This installs into your user-level Claude Code folder (`~/.claude/skills/` and
`~/.claude/agents/`), alongside the repository's own skills. A plain `./install.sh` run later
keeps your choice. A skill or agent of yours with the same name is backed up first, and
`./uninstall.sh` puts it back.

To use them in one project only, copy the folders you want instead:

```bash
mkdir -p .claude/skills .claude/agents
cp -R /path/to/agentic-ways-of-working/champions/skills/pii-guard .claude/skills/
cp /path/to/agentic-ways-of-working/champions/agents/technical-writer.md .claude/agents/
```

Templates are never installed. Copy the ones you need from `champions/templates/`.

## Start here by role

Each skill's `tier:` line says which group it serves: `universal`, `content`, `code-adjacent`
or `champion-specific`.

| Role | Groups that matter | First skills to read |
|---|---|---|
| **Any Champion** | `universal`, `champion-specific` | `prompt-caching-starter`, `pii-guard`, `hallucination-scanner` |
| **Team lead driving adoption** | `champion-specific` | `team-skill-library`, `decision-practice`, `ask-the-team-pilot` |
| **Brand / Creative / Content** | `universal`, `champion-specific`, `content` | `voice-tone-auditor`, `doc-gap-reviewer` |
| **Ops / Engineering / AI Ops** | `universal`, `champion-specific`, `code-adjacent` | `bootstrap-context`, `simplify-code`, `technical-writer` agent |
| **Professional services / Customer success / Legal / People-ops** | `universal`, `champion-specific`, `content` | `doc-gap-reviewer`, `gpt-context-refresher` |
| **Revenue-ops / Sales / Agency** | `universal`, `champion-specific`, `content` | `gpt-context-refresher`, `hallucination-scanner` |

## What this kit solves

These themes recur across every AI Champions cohort I've seen, and each one maps directly to the choices below:

- **"Need to verify every output for accuracy"** → `hallucination-scanner` skill
- **"Overcoming PII and generative AI use case barriers"** → `pii-guard` skill + PII policy template
- **"Custom GPT context caps out at ~50 docs"** → `gpt-context-refresher` skill
- **"How do we maintain evergreen docs?"** → `evergreen-doc-monitor` agent (detects drift) + `technical-writer` agent (executes fixes)
- **"Can I run scheduled tasks on CLI?"** → `schedule-recurring` skill (Claude Code `/loop`, `/schedule`, and Make.com decision guide)
- **"Saves hours per blog/email/case study"** → `voice-tone-auditor` + `doc-gap-reviewer` as a review pair
- **"How are we scanning for hallucinations?"** → `hallucination-scanner` skill with citation verification
- **"Integrating Make.com with Claude"** → `make-bridge` skill (patterns, prompt caching, structured output, error handling)

## Enabling a team

Three draft skills, added on 2026-12-08, take a team from its first shared skills to measured
use. None of them has been run with a team yet. Treat them as methods to try.

- **`team-skill-library`**: start a shared skill library from the team's three most-asked
  questions, teach each skill in a walkthrough on a teammate's own work, and count reach and
  contribution.
- **`decision-practice`**: paper-first judgment scenarios that seniors calibrate before anyone
  else sees them, a short intake, the L1 to L4 levels, and a development conversation instead
  of a ranking. `spread_check.py` says which scenarios are ready.
- **`ask-the-team-pilot`**: count how often the people everyone asks get interrupted, then pilot
  an approved assistant against that baseline, with a midpoint review and a debrief.

Try the [blind decision review](examples/decision-review/README.md) with two reviewers. The fictional case, common prompt and facilitator notes work without software.

## Contributing back

If you build a skill or agent worth sharing, open a PR that adds it under `champions/skills/` or
`champions/agents/`. Each file must include the frontmatter block shown in
`champions/templates/SKILL.template.md` so tooling can index it. See `CONTRIBUTING.md`.

## Not in scope

- Your organization's specific brand voice. Use `champions/templates/voice-profile.template.md` to make your own.
- Replacements for your org's AI governance policies. This kit assumes you follow them.
- Make.com, Zapier, or NotebookLM wiring — those live in their respective tools. The kit's `make-bridge` skill documents the handoff pattern only.

## License

MIT, under the repository's [`LICENSE`](../LICENSE).
