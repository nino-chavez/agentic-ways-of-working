<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="Agentic Ways of Working — one canonical principles doc at principles/working-style.md, read by CLAUDE.md, AGENTS.md, and GEMINI.md through thin per-tool adapters">
</p>

There are two honest ways to share how you work with AI, and both are incomplete.

You can publish your dotfiles — but those carry your secrets, your machine paths, and a corpus of your own prompts. What ships isn't a method; it's a fingerprint. Or you can write the essay — the principles, the philosophy, the "here's how I think about agents" post. That travels anywhere, and installs into nothing.

This repo is the layer between: the rules an agent actually reads, the skills it actually runs, the hooks that actually fire. Extracted from a private cross-machine setup and stripped of everything that was *me* rather than *method*. Clone it, run one script, and the same working stance is enforced in your own sessions tonight.

## Principles are prose. These have teeth.

Most "how I work with AI" material is advice you have to remember. The difference here is that the highest-value rules are wired to hooks that fire whether or not the model cooperates.

<p align="center">
  <img src="./assets/readme/enforcement.svg" width="100%" alt="Three hooks and what each denies: anti-hesitation bounces a turn ending on a permission question and forces a status sentence; worktree-guard denies a git commit in a shared checkout while another session is live and hands back the git worktree add remedy; read-guard denies a 2400px screenshot or an unchanged-file re-read and returns a 1000px copy plus a cite-from-context reminder">
</p>

All three fail open: an uncertain hook allows the action rather than blocking your work. The two guards that run before a tool call write one line to `~/.claude/cache/guard-failures.log` each time they could not finish a check, and your next session says so. They are a seatbelt for a cooperative agent, not a security boundary: you can switch either one off with a `.guard-off` file, and a determined agent could too.

## Install

```bash
git clone https://github.com/nino-chavez/agentic-ways-of-working.git
cd agentic-ways-of-working
./install.sh --dry-run      # print the plan and change nothing
./install.sh                # copy the skills, commands and helpers; no hooks yet
./install.sh --list-hooks   # what each hook does
./install.sh --hooks read-guard,worktree-guard
```

- **Hooks are opt-in.** They run on every tool call, so none is on until you name it. `--hooks all` turns on every one.
- **The two cleanup hooks only report.** `worktree-reaper` and `session-reaper` write what they would delete or stop to their logs. Add `--reap` to let them act.
- **Your files are kept.** A skill, command or hook of yours with the same name moves to `~/.claude/.agentic-ways-of-working/backups/`, and `./uninstall.sh` puts it back. Your rules file is never touched; the installer prints the line to add.
- **`git pull` changes nothing** until you run `./install.sh` again. Use `--link` if you want this checkout to be the live copy.

Restart your session after changing hooks so they load.

The installer currently targets Claude Code. For Codex, point `AGENTS.md` at [`adapters/AGENTS.md`](adapters/AGENTS.md) and link the skills you want into `~/.codex/skills/`; the [session-retention guide](docs/session-retention.md#install-the-closeout-skill) includes the exact command for `session-closeout`.

## One doc, every harness

Every harness wants its own rules file. Claude Code reads `CLAUDE.md`. Codex reads `AGENTS.md`. Gemini reads `GEMINI.md`. The naive move is to maintain three copies and watch them drift until they quietly disagree about how you work.

So there's exactly one canonical doc — [`principles/working-style.md`](principles/working-style.md) — and each harness gets a thin [adapter](adapters/) that points at it. Edit the principles once; every tool picks up the change on its next read. The principles themselves assume nothing about which model is driving.

| Principle | What it changes | Enforced by |
|---|---|---|
| **Default to action** | One "go" covers the thread. Turns end on a status sentence, not a permission check or a command the agent could have run itself | [`anti-hesitation.py`](hooks/anti-hesitation.py) |
| **Worktree isolation** | Parallel sessions never share a checkout, so commits can't land on each other's branch | [`worktree-guard.py`](hooks/worktree-guard.py) |
| **Resource cleanup** | What a session starts, something ends: build output on disk, orphaned connector processes, and dev servers, browser tabs and local database stacks left running. Each reaper fails closed when ownership is unclear | [`worktree-reaper.py`](hooks/worktree-reaper.py) (disk) + [`connector-reaper.py`](hooks/connector-reaper.py) (MCP processes) + [`session-reaper.py`](hooks/session-reaper.py) (servers, tabs, stacks) |
| **Token economics** | Session hygiene beats payload trimming; subagents are context firewalls | [`read-guard.py`](hooks/read-guard.py) (reads) + [`output-trim.py`](hooks/output-trim.py) (Bash output) + [statusline](statusline.py) |
| **Dispatch routing** | Keep judgment in the parent; require classification before worker launch where a gated adapter is installed | [dispatch contract](docs/dispatch-routing.md); native hooks remain host-dependent |
| **Session retention** | Promote durable truth before raw transcripts expire; lifecycle hooks enqueue and background workers mine | [`session-closeout`](skills/session-closeout/SKILL.md) + [retention pattern](docs/session-retention.md) |
| **Harness hygiene** | Know what loads, what's used, and what's backed up before it disappears | Claude Code's built-in `/doctor` + [`/unbacked`](commands/unbacked.md) |
| **Canonical-pattern-first** | Read the vendor's approach before hand-rolling auth, payments, or webhooks. Custom shapes name their disqualifier | judgment |
| **Calibrate rigor to stakes** | The bar comes from who depends on the work, not from where the file sits | judgment |
| **Prose voice, no fabrication** | Human-facing prose loads the voice guide first, and never invents an interior state the author didn't have | judgment |
| **Secret handling** | Secrets live in a manager; check for an existing entry before inventing a name. Never print a secret, another process's argv, launchd's environment, or a config file that holds live tokens into a transcript | judgment + [`process-argv-guard.py`](hooks/process-argv-guard.py) (argv, `launchctl`, the Codex config, 1Password and Keychain reads) |

The judgment rows are deliberate. A hook can see a tool call; it can't see intent, so those rules live in prose where the model applies them.

### Model routing is a portable policy

The parent decides whether a worker is useful. A [required dispatcher](docs/dispatch-routing.md) owns classification and model selection before launching a worker session. Native subagents have a separate integration: a platform hook may fill missing model and effort fields, following the policy below. Hook enforcement depends on the host.

```text
parent owns synthesis
└── child request
    ├── classify the bounded job
    ├── resolve the effective model and effort
    ├── check policy or scoped user-authorized exception
    └── record request, then verify observed runtime
```

Cost, Balance, and Intelligence modes can move routine and ordinary work along the cost-quality curve. Deep work remains on the strongest tier in every mode. Overrides use bounded or context-free forks, never full-history inheritance.

The policy limits telemetry to structured route metadata. Prompt text and task descriptions stay out of the log. A required native adapter blocks classifier or receipt failures when invoked; advisory shadow mode only observes. Host delivery and trust must be tested separately. See [native hook acceptance](docs/dispatch-routing.md#native-hook-acceptance).

The portable preferences snapshot is [`principles/working-style.md`](principles/working-style.md); its opening note names the live owner. This repository owns the reusable [dispatch contract](docs/dispatch-routing.md). A Codex or Claude adapter supplies current model names and hook formats; those mappings do not belong in the portable principle.

### Three of these came from measurement, not opinion

**Token economics.** The agent API is stateless — every tool call replays the whole conversation, so a payload's cost is its size times the turns that follow it. Re-measured in December 2026 on a 60-day corpus, each token written to a session was sent about **72 times**, so the tokens sent grow roughly with the square of the turn count. Most of those are cheap cache reads: in money, input cost **4.7×** what it would have cost to send once. Three of four starting hypotheses were wrong. The prime suspect, web fetches dumping raw HTML, was innocent in all 873 of them; the actual drivers were session length and full-page screenshots re-read dozens of times. Run [`tools/token-audit.py`](tools/token-audit.py) against your own logs before optimizing anything ([method](docs/token-audit.md)).

**Session retention.** One Codex home directory reached roughly **24 GB**, split between 18.5 GiB of reproducible worktree output and 5.04 GiB of archived transcripts. Mining 605 transcripts produced a 34 MB recall database, but ingestion could not prove that every project-specific lesson had moved into its owning repository. The [`session-closeout`](skills/session-closeout/SKILL.md) skill makes that semantic gate explicit; the [retention pattern](docs/session-retention.md) keeps hooks fast, provenance attached, and deletion behind a current watermark plus human judgment.

**Harness hygiene.** The harness rots two ways: bloat that accumulates, and tooling that could quietly disappear because it was never version-controlled. An audit of one setup found a dozen extensions in that unbacked state, one of them used seven times. Claude Code's built-in `/doctor` covers the first: it maps what loads and what goes unused, read-only, and applies nothing without confirmation. [`/unbacked`](commands/unbacked.md) covers the second: whether each extension is backed by version control at all.

*Corrected 2026-11-24: this paragraph first said the command was built here and vanished within four days. It was Claude Code's built-in command, and it was never lost.*

*Changed 2026-11-29: this repository used to ship `commands/doctor.md`, a copy of the built-in `/doctor` text with the version-control check inside it. Installed, the copy replaced the built-in command and hid what later versions added, so the check now ships alone as `/unbacked`. If you installed the copy, delete `~/.claude/commands/doctor.md`.*

## What's in the box

```
principles/working-style.md   The canonical doc. Harness-agnostic. Start here.
adapters/                     Thin pointers: CLAUDE.md, AGENTS.md, GEMINI.md
skills/                       The methodology suite (see below)
champions/                    Skills and agents for people leading AI adoption who don't code (opt-in)
commands/campsite.md          /campsite — toggle the north-star working stance
commands/unbacked.md          /unbacked — which extensions no git repository tracks
hooks/                        anti-hesitation, campsite, blueprint-session-start, worktree-guard, read-guard,
                              output-trim, worktree-reaper, connector-reaper, session-reaper,
                              process-argv-guard
                              (each docstring carries its measurements)
git-hooks/                    Local post-commit Claude review on commits worth reviewing; a secret scan
                              and an opt-in names guard that run before a commit lands
bin/merge-scan                How many agent pull requests merged with no person touching them
bin/stop-scan                 How many of your short messages began with a go-ahead, and how many turns ended on a question
bin/repeat-scan               What you and your agents keep doing by hand, and how many hours a year each repeat is worth
bin/correction-log            One row per correction of which tool, workflow or repository to use
bin/seen                      One row per outside talk, repository or post judged: adopt, skip or open
bin/toolbox-page              One searchable page of your rules, helpers, commands, skills and hooks, built from the files
tools/token-audit.py          Measure where your sessions actually spend tokens
statusline.py                 Context-usage statusline — the /clear signal
docs/                         Analysis & essays — a working day, automation break-even, token audit,
                              session retention, substrate convergence
playbooks/                    Processes for delivery work with agents: discovery, review, delegation, adoption
install.sh, uninstall.sh      Copy it into ~/.claude and ~/.local/bin, turn on the hooks you name, and undo all of it
```

### Skills

The craft skills are self-contained — drop them in and they work:

| Skill | What it does |
|---|---|
| `campsite` (command + hook) | Toggle "leave it better than you found it": no shims, fix-as-discovered, touched files end clean |
| `deepen` | Find architectural deepening opportunities (Ousterhout's depth/seam vocabulary, the deletion test) |
| `symbol-surgery` | Symbol-first refactoring on the native LSP tool: locate by symbol, check blast radius, edit at boundaries, verify references (executes what `deepen` decides) |
| `adopter-review` | What a skeptical engineer at another company would say before running your repository on their own machine: whose account the data leaves through, what gets destroyed, which safeguards fail silently, which claims the code does not keep |
| `blast-radius` | What a change breaks outside its own diff: find the one fact its safety rests on, prove it by running real code, label the rest unproven (starts where `symbol-surgery`'s reference list ends) |
| `diagnose` | Disciplined hard-bug loop: reproduce → minimise → hypothesise → instrument → fix → regression-test |
| `grill-with-docs` | Stress-test a plan against your domain model and documented decisions |
| `evidence-audit` | Adversarial provenance audit of a draft before it ships: re-derive load-bearing claims at their sources, downgrade what fails |
| `dispatch-wave` | Decide whether ≥2 artifacts should go to parallel agents, then brief them: six pre-flight checks (runtime resources included), ten mandatory brief fields including per-agent runtime isolation, cleanup and check tier, and a post-flight review that checks scope against the remote, not the report |
| `tdd` | Red-green-refactor with deep-module and mocking guidance |
| `triage` | Move issues through a state machine driven by triage roles |
| `ship` | Deterministic deploy: reads a per-project `DEPLOY.md` as source of truth |
| `session-closeout` | Promote durable lessons, name unresolved evidence, and issue an archive-safety receipt |
| `zoom-out` | Pull up from the diff to the system before committing to a direction |
| `write-a-skill` | Author new skills with progressive disclosure and bundled resources |

The `blueprint-*` suite (`research`, `prototype`, `docs`, `validate`, `deploy`, `dispatch`, `triage`, `handoff`, `amendment`) encodes a brownfield-redesign methodology — diagnose current state, prescribe, prototype the proposed state. These are the most opinionated artifacts here and they pair with a separate Blueprint methodology repo; point `BLUEPRINT_HOME` at your clone of it. Take them as a worked example of how far a methodology can push into skills, not as a turnkey drop-in.

### Git hooks

The Claude Code hooks above fire inside a session. [`git-hooks/`](git-hooks/) is the other direction: a git `post-commit` hook that runs a focused Claude review *after* a commit — but only on the commits worth it (a configurable line threshold, or a touched sensitive path like `auth/` or `*.sql`). It's the local-first answer to a PR-gated review action: no PR required, async so the commit returns instantly, and billed to your Claude subscription rather than a metered API key (it unsets `ANTHROPIC_API_KEY` before calling `claude`). Merge commits and rebase replays are skipped so a ten-commit rebase doesn't fan out ten reviews. A second hook, `prepare-commit-msg`, adds an `Agent-Session: claude:<id>` or `codex:<id>` trailer to each commit an agent makes. The commit then leads back to its transcript, which never leaves the machine. Self-contained with its own `install.sh` — see [`git-hooks/README.md`](git-hooks/README.md).

`git-hooks/` is the only copy of these files: a consumer (a dotfiles repo, say) vendors this repository as a submodule and symlinks into this folder instead of carrying its own, so a fix lands here once and reaches every consumer on its next submodule bump (git runs a hook through a symlink chain, so `core.hooksPath` can point at the links; decided 2026-10-21 after a private copy had drifted from this one for three months).

Two checks run before a commit lands. [`pre-commit-secret-scan`](git-hooks/pre-commit-secret-scan) blocks a staged provider key. [`public-content-guard.py`](git-hooks/public-content-guard.py) blocks a name you listed: a client, a private repository, a home path. A secret scan does not catch those, and a pushed commit stays public. Your list lives outside the repo, in `~/.config/public-content-guard/markers.txt`, and a repo opts in by tracking a `.public-content-guard` file. This repository opts in. Run `public-content-guard.py --range origin/main..HEAD` before the first push of a branch, because the hook reads only the staged change.

### Command-line tools

[`bin/merge-scan`](bin/merge-scan) asks GitHub, read-only, how many of the pull requests your agents opened were merged with no person reviewing, commenting or merging them, and how many were later reverted. It needs the GitHub CLI, signed in. Read its header before trusting a number: the count is a floor, and review that happens in the chat before a pull request exists is invisible to it.

```bash
merge-scan --days 30 --samples 5
```

[`bin/stop-scan`](bin/stop-scan) reads your Claude Code transcripts and counts the short messages you typed that begin with a go-ahead phrase: "merge it", "next", "keep going". That is a stand-in for messages typed only to move an agent on, and it is a prefix match, so read the samples. It sorts each one by the change that would remove that stop, so a rule about finishing work can be measured before and after. It also counts the questions agents put to you in the Claude desktop app's next-step box when a turn ended, sorted into gates, choices and offers of more work, and by whether you clicked the first button, clicked another, typed, or did not answer. A go-ahead count misses that channel, because the answer is a click. It reads your own transcripts on your own machine and sends nothing anywhere. Its phrase lists are one person's; edit them to match yours.

```bash
stop-scan --since 2026-11-01 --samples 3
```

[`bin/repeat-scan`](bin/repeat-scan) reads your Claude Code and Codex transcripts and counts two kinds of repeat: short requests you typed ("merge it", "what's next") and shell work your agents rebuilt by hand (a wait loop, a branch teardown). For each family it prints the runs a year and the hours a year each saved minute is worth, which is the break-even table from [xkcd 1205](https://xkcd.com/1205/) with a one-year horizon. A family is a regular expression in [`tools/repeat-scan/patterns.txt`](tools/repeat-scan/patterns.txt), and the starter set is one person's, so the report ends with what matched nothing; add lines until that list is one-offs. It reads your own transcripts on your own machine, replaces key-shaped strings before it prints, and sends nothing anywhere. The counts do not say what to build: [`docs/automation-break-even.md`](docs/automation-break-even.md) is the method for deciding, and most rows end in leaving it alone, fixing the routing to a helper that exists, or writing one rule.

```bash
repeat-scan --since 2026-10-01 --samples 3
```

[`bin/correction-log`](bin/correction-log) writes one row each time you tell an agent it used the wrong tool, workflow or repository: not this, use that, and where the rule lives. With no settings the rows stay in a file on your machine. Point it at a git repository of yours and it publishes each batch of new rows as one pull request that merges itself once its checks pass, with nothing checked out and your working files left as they are. Its header lists the four settings, what publishing needs, and what leaves the machine.

```bash
correction-log --scope '*' --job "writing release notes" --not "a hand-written script" --use "the release skill" --why "it already reads the changelog" --source "chat"
```

[`bin/seen`](bin/seen) keeps one row per outside talk, repository or post you handed an agent to judge: adopt, skip or open, and what changed. `seen <link>` finds an earlier row across a link's common spellings: `youtu.be` and `youtube.com`, `www.`, share parameters, any page inside one GitHub repository. `seen hook`, wired as a `UserPromptSubmit` command, shows the agent the earlier rows when a link comes back and reminds it to record a new one. It needs `correction-log` beside it, and it stores and publishes rows the same way. Its `own` setting lists text that marks a link as your own work, so the hook gives no reminder for it.

```bash
seen https://youtu.be/AbCdEfGhIjK
```

[`bin/toolbox-page`](bin/toolbox-page) builds one page a person can read from an agent setup: the rules, and every helper, slash command, skill and hook, each with its one-line description. An agent can read a long inventory; a person needs a page to search. It reads names, descriptions and headings from the files themselves, so the page is rebuilt, never kept by hand. It never reads a setting's value or a hook's command line, and the page loads nothing from the network. Give it your own "which tool for which job" notes with `--routing` and they become the first section. [`docs/toolbox.md`](docs/toolbox.md) is the page for this repository, and a test fails when it falls behind the files.

```bash
toolbox-page -o toolbox.html
```

## For AI Champions who don't code

[`champions/`](champions/) holds 12 skills, 5 subagents and starter templates for the person
driving AI adoption on a team: checking outputs against sources, keeping personal data out of
prompts, moving a Custom GPT to Claude Projects, keeping docs current, and enabling a team. It
was the separate `ai-champions-kit` repository until 2026-12-08 and came here with its history.
It is not installed unless you ask:

```bash
./install.sh --champions
```

[`champions/README.md`](champions/README.md) says which skills to read first for each role.

## In practice

**Campsite Mode raises the bar, per project.** Turn it on when you want north-star-only work — no shims, fix-as-discovered, touched files end clean:

```bash
/campsite on      # → "Campsite Mode ON — north-star only, fix-as-discovered, touched files end clean."
# ... pre-existing defects in files you touch get fixed in the same change ...
/campsite off     # → back to scoped, surgical edits
```

The flag lives at `<project>/.claude/campsite-mode`, so each repo opts in independently.

**Skills fire on intent, not ceremony.** You don't memorize commands — describe the work and the matching skill engages:

```
"this test is flaky and I can't reproduce it"     → diagnose   (reproduce → minimise → instrument → fix)
"does this module actually pull its weight?"      → deepen     (depth/seam/locality, the deletion test)
"ship it"                                         → ship      (reads the project's DEPLOY.md, executes)
"stress-test this plan against our domain model"  → grill-with-docs
"is this actually verified?"                       → evidence-audit  (claims re-derived at source, labels downgraded)
"what would an outsider say about this?"           → adopter-review  (fresh reviewer, clean clone, every finding checked)
"what could this break?"                           → blast-radius    (one safety fact, proven by a script or marked unproven)
```

Point Codex at `adapters/AGENTS.md` or Gemini at `adapters/GEMINI.md` and the decision-bias, canonical-first, and worktree rules travel unchanged.

## A working day

[`docs/a-working-day.md`](docs/a-working-day.md) walks one day through this setup in order. Each step says what happens, which file here does it, the number behind it, and who else describes the same idea. It ends with what is not in this repository yet.

## What's deliberately not here

The personal layer. No voice corpus, no recall database, no secrets, no machine paths, no project-specific context. Those are what made the private version *mine*; none of them would make the public version *yours*. If a skill or hook references a path that doesn't exist in your setup, it degrades quietly rather than failing — that's intentional.

This is a snapshot of a working method, not a finished standard. The principles have been revised more times than the commit history will show, and they'll keep moving. Fork it, cut the parts that don't fit how you think, and let the rest earn its place.

## License

MIT — see [LICENSE](LICENSE).
