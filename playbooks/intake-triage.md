# Intake triage: adopt, adapt, already covered, or skip

**Status: generalized from my own intake practice.** The method is not written down in one
place. It lives in my `idea-fit` tool (`idea-fit/README.md`) and in a
machine-local index of settled verdicts
(`reference_settled_verdicts_hub.md`), which
lists 20 of them (`reference_settled_verdicts_hub.md:10-29`). My session sweep counted about 52
typed sessions that opened with this job. That count is approximate: it is keyword-matched on
session openings, and local history covers about four months. No team has used this playbook yet.

**Use it** when someone brings an outside idea, video, repo, product or vendor pitch and asks
"should we use this?" Without a written, dated verdict, the same pitch gets argued again every
time it reappears.

## 1. Check whether it was already decided

Search the verdict log before reading anything new. One verdict says outright that it exists to
stop a later session evaluating the same repos again when they turn up in another roundup.
Another tells a later reader to point at the verdict when someone cites the tool. If a verdict
exists and its reopen trigger has not fired, reuse it and stop.

## 2. Read the primary source, not the pitch

Read the actual repo, docs, prompts or source code. A video, a launch post or a vendor page is
marketing, and so is a competitor's write-up. In one verdict, the vendor's speed and token-saving
figures stayed labelled as unverified vendor claims. In another, a headline adoption number
turned out to count users of a different tool. Write a tool's limits from a source you fetched,
not from its headline (`idea-fit/README.md:161-162`).

Reading the source can settle a question without running anything. One collision with my
existing git hooks was found by reading the installer's code, not by installing it.

## 3. Map every piece to what already does that job

Break the idea into its parts and name the current owner of each part: a skill, a tool, a rule
or a process. The unit is the job, not the repo, because a repo is not what a tool replaces
(`idea-fit/README.md:17`, `:28`). "No current owner" is a valid and useful answer
(`idea-fit/README.md:77-78`).

For a tool with many possible uses, my `idea-fit` filter cuts the work down. Facts such as shape,
input type, where data may go and runtime are checked in code. Only the surviving pairs get one
model question: does it do this job, and would it beat what does it today
(`idea-fit/README.md:82-97`)? It filters well, but it does not rank. Its order carries no
information, and priority comes from evidence (`idea-fit/README.md:115-119`). It does not handle
methods or patterns, only tools (`idea-fit/README.md:163-165`). For those, do the mapping by hand.

## 4. Name the gap and the conflicts

Write two short lists:

- **Gaps.** The parts with no current owner. These are the only candidates for adoption.
- **Conflicts.** Parts that contradict a rule the team already holds. In one verdict, three of a
  methodology's rules contradicted my working rules: a confirmation gate at every step,
  "loop until zero findings", and a same-model reviewer.

If the gap list is empty, the verdict is "already covered".

## 5. Adopt nothing by default

Pick one of four outcomes:

| Outcome | Means |
|---|---|
| **Adopt** | Install or use it as it ships. Rare: it needs a real gap, no conflicts, and evidence |
| **Adapt** | Take one piece and build it into what you already own |
| **Already covered** | Every part has an owner; nothing to do |
| **Skip** | The gaps are not worth the conflicts, or there is no evidence it works |

In my log, the default holds. Recent verdicts read "adopt nothing" or "not adopted"
(`reference_settled_verdicts_hub.md:25`, `:27`, and the roundup verdict linked at `:29`). One of them had no measurements at all,
only anecdotes.

## 6. Graft the one piece worth keeping

When there is a real gap, build the smallest version of that one idea inside your own tooling.
Two examples:

- **A session link on commits.** A comparison found one real gap: no commit linked back to the
  agent session that made it. The tool fixed that by also pushing whole transcripts to the
  remote. I built only the link, as a commit trailer, and kept transcripts local
  (`agentic-ways-of-working/git-hooks/README.md:155`, `:199-201`).
- **A before-and-after check.** From a roundup of several repos, only a before-and-kept
  comparison step was grafted, into an existing design skill (the verdict linked at `reference_settled_verdicts_hub.md:29`).

When the gap is not real yet, record the idea and wait. One verdict kept two sentences worth
borrowing, but only once a real readiness failure appears.

## 7. Record a dated verdict

Write one entry per evaluation, in a place the team searches first:

- the date, and what was read or run (and what was not);
- the outcome from step 5;
- the overlap map from step 3, part by part;
- the gaps and conflicts from step 4;
- what was grafted, and where;
- the claims left unverified;
- **the reopen trigger**: the specific change or failure that would justify a second look.

A reopen trigger is concrete. Two real ones, paraphrased: the tool gains support for a shared hooks directory or
local-only transcript storage; or a spec-readiness failure shows up in one of our own repos.

## Limits

- **The 52 is a sweep count**, keyword-matched on session openings. It is approximate.
- **The "adopt nothing" default reflects one person's mature tooling.** A team with fewer tools
  in place will find more real gaps. The default is a bias to check, not a rule.
- **A verdict is only as good as what was read.** Several verdicts say "read, not run". Label
  that, so a later reader knows a run might change the answer.
- **The filter's numbers move.** Scores drifted between two runs with unchanged inputs
  (`idea-fit/README.md:137-139`). Check for an existing measured result before dropping an
  option on its score (`idea-fit/README.md:140-142`).
- **The verdict log is machine-local** today, so a team needs a shared home for it.

## Output

One dated verdict entry per evaluation, using the fields in step 7. Where something was grafted,
a link to the change that built it.
