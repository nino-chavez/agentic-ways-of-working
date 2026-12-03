# A working day

The [README](../README.md) lists the rules and what enforces each one. This page
walks the same setup in the order a day uses it. Each step says what happens,
which file here does it, the number behind it, and who else describes the same
idea. The end lists what is not in this repository yet.

Everything here is one person's setup, measured on one person's repositories
and sessions. Nothing on this page has been measured on anyone else's work.
Each number carries its date. The page was written on 2026-11-29.

```text
start      a session opens already briefed
hand over  one sentence: the result, and who receives it
work       its own copy of the repository, behind guards that can refuse
split      a helper gets a written brief and a model sized to the job
commit     a second reader, and a one-line verdict
finish     merged and cleaned up; the agent stops only for what is mine
correct    logged once, shown to the next session
compare    an outside idea is checked against the setup, and the verdict is kept
```

## Start

**What happens.** Before my first message, a script hands the agent the rules
for the repository it is in and the corrections I have given before on similar
work.

**In this repository.** The rules are
[`principles/working-style.md`](../principles/working-style.md), read through a
thin [adapter](../adapters/) per tool. The briefing script is not here. It is
tied to my own folder layout.

**The number.** Between October 6 and November 19, 2026, corrections fell from
10.6 to 4.2 per 100 messages I typed, by one counting method. I cannot credit
the briefing for that. 115 of the 195 corrections (59%) were for rules that
were written down and loaded, then ignored. That is the case for the guards two
steps down: a rule that matters gets a script.

**Who else describes it.** Lydia Hallie of Anthropic says the standing
instruction file should hold only what the model cannot see from the code
([talk](https://www.youtube.com/watch?v=vlfCjWuv4es), around 3:30).

## Hand over

**What happens.** I name the result and who receives it. What a failure would
cost sets how much checking the task gets. Work only I use gets proof that it
runs. Work a few people rely on adds a second reader and a full pass over what
changed. Anything public or hard to undo also gets a person's review of the
finished result.

**In this repository.** The rule is "Calibrate rigor to stakes" in the
[principles](../principles/working-style.md). The three levels as a table are
not here yet.

**The number.** This one is a negative result. On November 24 I had
[`cloudflare/oxlint-config`](https://github.com/cloudflare/oxlint-config), a
strict lint rule set, run on four of my repositories, most of them Svelte. It
raised 9,079, 5,176, 2,773 and 799 findings, mostly style. About 60 of the
findings the rules class as possible bugs were read by hand, and none was a
defect. The rules also misread Svelte 5 syntax, so this says little about a
React or plain TypeScript codebase. I did not adopt it.

**Who else describes it.** Hallie: say what done looks like, and have the agent
split it into tasks with their own tests (around 12:00). Dex Horthy recommends
lint rule sets against careless agent output and points to the
[anti-slop](https://github.com/dmmulroy/anti-slop) project, about 100 rules by
his count ([talk](https://www.youtube.com/watch?v=-NFMsM2y0Vk), around 11:30).
That project's README now prefers the Cloudflare configuration, which is the
one I tried.

## Work

**What happens.** When more than one task is in flight, each works in its own
copy of the repository, a git worktree, so two agents never share a checkout.
Small scripts run before the agent acts and can refuse the action.

**In this repository.**

- [`worktree-guard.py`](../hooks/worktree-guard.py) refuses to rewrite a
  checkout another session is using.
- [`read-guard.py`](../hooks/read-guard.py) refuses the first read of an
  oversized image and hands back a smaller copy. A retry is allowed.
- [`process-argv-guard.py`](../hooks/process-argv-guard.py) refuses to print
  another process's command line, launchd's environment, or the live Codex
  config, each of which can hold a secret, and a value read from 1Password or
  the Keychain. Capturing that value or handing it to a command passes.
- Three reapers clean up what sessions leave behind: build output, connector
  processes, and dev servers.

Each has its tests beside it.

**The number.** My own setup runs 36 such scripts at nine points in a session,
seven of them before the agent acts (counted 2026-11-29). This repository ships
11.

**Who else describes it.** Frank Coyle of UC Berkeley presents the hook as the
place to put a guardrail
([talk](https://www.youtube.com/watch?v=438fSpJ-FjE), around 11:30).

## Split

**What happens.** When work splits, each helper agent gets a brief: the goal,
the files, what done looks like, and how much checking. A dispatcher picks the
model by the kind of task and writes a receipt before the helper starts.

**In this repository.** The brief is the
[`dispatch-wave`](../skills/dispatch-wave/SKILL.md) skill. The routing contract
is [`dispatch-routing.md`](dispatch-routing.md). The dispatcher itself is not
here.

**The number.** On November 13, past tasks were replayed across models to check
the routing: 135 runs for $43.15, under a $60 cap. On November 29, asking "does
this layer add anything" retired a chain of 14 agent roles that had not run
since July 20.

**Who else describes it.** Zach Lloyd of Warp: build your own benchmark from
your real agent tasks and try them against different models
([talk](https://www.youtube.com/watch?v=nKjPBAw_N_0), around 6:30). Solo Swift
Crafter describes the replay idea: rerun past work with a simpler setup, and
remove the layers that change nothing
([video](https://www.youtube.com/watch?v=oc5CkQAgUbk), around 3:00).

## Commit

**What happens.** After each commit worth reviewing, an agent that did not
write the change reviews it. The review ends in one line a script can read:
PASS, CHANGES, INVALID or FAILED. A review that crashes reads as FAILED, never
PASS.

**In this repository.** [`git-hooks/`](../git-hooks/), with tests and its own
installer. Two more checks can run before a commit lands: a secret scan, and a
guard against private names. Each is linked by hand, and the names guard needs
your own list and a repository that opts in.

**The number.** From November 13 to 29 there were 875 reviews across 44
repositories: 654 PASS, 178 CHANGES, 38 INVALID and 5 FAILED.

**Who else describes it.** Hallie: on her team, every pull request is reviewed
by a session that did not write it, with a fresh context (around 14:30). Lloyd:
agents read every finished run and score it (around 12:00).

**What I took from others.** The ZazenCodes
[software factory](https://www.youtube.com/watch?v=ctoaIC4LHmI) gives each
reviewer agent a first line that must read `VERDICT: PASS` or
`VERDICT: CHANGES`. Checking my setup against it on October 21 turned up that
my own review ended in prose no script could act on. It now ends in one line.
Checking against Lloyd's talk on November 13 turned up that each verdict
overwrote the one before. Every verdict is kept since then, which is where the
875 comes from.

## Finish

**What happens.** A task ends when the change is committed, tested, reviewed,
merged and cleaned up, with a short receipt of what landed and what is still
open. The agent stops only for a step that is mine: production data, publishing
or sending, a sign-in, or a product choice.

**In this repository.** "Default to action" in the
[principles](../principles/working-style.md) is the rule to keep going. The
receipt is the [`session-closeout`](../skills/session-closeout/SKILL.md) skill.
The pull request counts come from [`merge-scan`](../bin/merge-scan), and the
message count from [`stop-scan`](../bin/stop-scan). The rule that says when a
task counts as finished is not here yet.

**The number.**

- From September 25 to October 9, 410 of the 1,422 messages I typed (29%) only
  moved an agent past a stop. In the ten days after the rule changed, it was
  41 of 241 (17%).
- In the 30 days to October 21, 1,115 of 1,173 agent pull requests merged with
  no person touching them on GitHub.
- Between October 19 and November 17, 5 of 963 merged agent pull requests were
  later reverted (0.5%). Read by hand, 3 were changes of mind about the product
  and 2 were agent mistakes.

**Who else describes it.** Simon Willison: define the goal, give the agent the
tools, and it keeps working until it gets there
([podcast](https://www.youtube.com/watch?v=izuAcwXLDso), around 2:00). Joe
Maddalone argues the other side: the developer's edge is taste and
verification, not speed
([video](https://www.youtube.com/watch?v=4Oq_gdhjYUw), around 11:30). Nicholas
Arcolano of Jellyfish reports that half of one percent of agent pull requests
nobody touched get reverted, and that the rate rises as people get more
involved, because people go where the risk is
([talk](https://www.youtube.com/watch?v=OwTz4eu1JRk), around 15:30).

**Run it yourself.**

```bash
merge-scan --days 30 --samples 5
stop-scan --since 2026-11-01 --samples 3
```

Read each header first. `merge-scan`'s share merged with no person is a floor,
because some comments it counts as a person's are an agent's, and it cannot see
review that happens in the chat before a pull request exists. `stop-scan` reads
your own Claude Code transcripts on your own machine. It counts short messages
that begin with a go-ahead phrase, which is a stand-in for "only moved the
agent on", and its phrase lists are one person's. Read your samples and edit
them.

## Correct

**What happens.** When I tell an agent it used the wrong tool, workflow or
repository, it logs one row: not this, use that, and where the rule lives.
Later sessions on that kind of work start with the row.

**In this repository.** [`bin/correction-log`](../bin/correction-log) writes
the row. The [`correction-band`](../mods/correction-band/) mod notices a prompt
shaped like a correction and offers to log it. Showing the rows to a later
session is the briefing script's job, and that script is not here.

**The number.** 169 corrections were logged as of 2026-11-29.

**Who else describes it.** Dru Knox of Tessl describes a loop that looks at
agent output on a regular basis and feeds what it learns back, for example by
updating the playbook an agent follows so it does not repeat a mistake
([talk](https://www.youtube.com/watch?v=X6l4lpA0_NY), around 15:00).

**Where others are ahead.** Ankit Jain of Aviator mined a year of review
comments: 11,000 comments became 212 candidates and 64 rules
([talk](https://www.youtube.com/watch?v=yKoP9E1NL-w), around 16:00). My log
holds only what I type. Nothing here turns repeated review findings into
checks, and nothing records the repeated mistakes of an agent that another
agent briefed.

## Compare

**What happens.** I hand over a link to a talk, a repository or a post. The
agent watches or reads it, checks its claims at their sources, compares it with
what runs here, and logs one row: adopt, skip or open, and what changed.

**In this repository.** [`bin/seen`](../bin/seen) keeps the list. `seen <link>`
finds an earlier row across a link's common spellings, `seen add` logs the
verdict, and `seen hook` shows an agent the earlier rows when a link comes back.
The watching, reading and checking before the row are not in the script.

**The number.** The list has 142 rows. 71 record an outcome: 30 changed
something here, 28 changed nothing and 13 are open. The other 71 record only
that a source was looked at.

This page comes from that list. Every outside voice above is a row in it.

## What you can take today

- **The guards, the brief and the receipt.** `./install.sh --hooks all` installs them and
  tells you how to point your tool at the rules. See
  [Install](../README.md#install).
- **The review with its one-line verdict.** [`git-hooks/`](../git-hooks/) has
  its own installer.
- **The secret scan and the names guard.** Link them beside the review hooks,
  as [`git-hooks/README.md`](../git-hooks/README.md) describes.
- **The two counts under Finish.** The installer links `merge-scan` and
  `stop-scan` into `~/.local/bin`, unless a file of that name is already there.
- **The two logs under Correct and Compare.** The installer links
  `correction-log` and `seen` the same way. With no settings they keep their
  rows in a file on your machine. Each header says how to publish the rows to a
  repository of yours.

## What is not here yet

- The script that briefs a session at its start.
- The three levels of checking as a table, and the rule for when a task counts
  as finished.

The rate under Start comes from a count that is not here either. On your own
work you can run the two counts under Finish and keep the two logs under
Correct and Compare.

## How the numbers and attributions were made

Each number is a measurement from my own repositories and session logs. The
review counts, the script counts, the correction count and the list counts were
pulled again on 2026-11-29. The others are quoted from the dated run named beside
them.

Each attribution was checked against the talk's automatic captions on
2026-11-29, and the ZazenCodes detail against its public repository. Captions
are imperfect, so the times are approximate and the wording is paraphrased.
