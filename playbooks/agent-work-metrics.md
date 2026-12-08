# Agent work metrics: human touch and needless stops

**Status: generalized from two read-only scripts of mine**
([`bin/merge-scan`](../bin/merge-scan) and [`bin/stop-scan`](../bin/stop-scan)).
Each has one recorded run on my own repos and sessions, cited below. No team has used either
metric yet.

**Use it** when a team starts working with agents and needs two honest numbers: how much agent
output a person checks before it ships, and how often people have to push an agent past a
stop it did not need to make. Without them, adoption gets judged by impressions.

## Metric 1: human touch before ship

The question: of the pull requests agents opened in a window, how many merged with no person
reviewing, commenting or replying first?

### How to compute it

1. List every pull request opened in the window (30 days by default) across the team's repos.
   Read-only: ask the code host's API, change nothing.
2. Decide which ones are agent work. The opening account often cannot tell agent from person,
   because agents open PRs under a person's own account (`merge-scan:13-23`). Use markers: a
   commit trailer naming the agent, a body line the agent writes, a branch prefix. Count
   unmarked PRs too, and report how many there were, since some tools leave no marker.
3. Sort each PR into one bucket:

| Bucket | Means |
|---|---|
| **merged without a human** | Merged by the account that opened it, with no review, comment or thread reply from a person |
| **needed a human** | Merged after a person's review, comment or thread reply, merged by another person, or closed without merging |
| **still open** | Neither merged nor closed |

4. Do not count as a human touch the things an agent posts under a person's account: a comment
   that calls a review bot, a reply inside a thread a bot opened, a "Fixed in `<sha>`" note
   (`merge-scan:25-29`). Report a strict variant that keeps them, so the gap shows how much of
   the "touch" is the agent talking to a review bot.
5. Pull a few samples from each bucket and read them before trusting a shift.

The one recorded run: 1,115 of 1,173 agent PRs merged without a human (95%; 90% under the
strict variant), 30 needed one (18 a comment, 12 closed unmerged), 28 still open
(`merge-scan:39-41`). That is one person's repos over 30 days, not a team benchmark.

### What it does not tell you

- **It is a floor.** Review that happens in the chat before the PR exists is invisible to it.
  On the first run, the sampled "human comments" were all agent notes posted under the person's
  account (`merge-scan:31-36`).
- **It says nothing about quality.** A PR that merged untouched may be fine or may be wrong.
  Pair it with defect or rework data before drawing a conclusion.
- **It is not a per-person score.** Use it for the team's process, never to rank people.
- **It depends on the marker convention.** If the team changes how agents mark their work,
  the number moves without anything real changing.

## Metric 2: needless stops

The question: how often does a person type a short message whose only job is to move an agent
on ("merge it", "next", "keep going"), and what change would remove that stop?

### How to compute it

1. Read the agent session transcripts for the window. Count only messages a person typed;
   leave out injected prompts and messages from other sessions (`stop-scan:21-22`).
2. A nudge is a typed message of 25 words or fewer that matches the team's list of
   continuation phrases (`stop-scan:131`).
3. Sort each nudge by the change that would remove it:

| Bucket | The agent stopped because ... | Lever |
|---|---|---|
| **ship** | it stopped before push, PR or merge | Make finishing part of the task |
| **closeout** | it stopped before the end-of-task routine | Same |
| **classifier** | a safety check refused the merge, delete or deploy first | Tune the permission rule, or keep the gate on purpose |
| **gate** | it needed something only a person can do | None; this stop is correct |
| **wait** | it ended the turn while background work ran | Have it say so, or wait |
| **other** | none of the above | Read samples |

4. Report nudges as a share of all typed messages, plus the count in each bucket.

The one recorded baseline: 410 of 1,422 typed messages (29%) were nudges; ship 201, closeout
85, classifier 8, gate 34, wait 18, other 64 (`stop-scan:16-18`).

### What it does not tell you

- **The gate, wait and other buckets are pattern matches** over the agent's last words
  (`stop-scan:22-23`). Read samples before trusting a shift between them.
- **A gate stop is not waste.** Sign-ins, approvals and choices only a person can make should
  stay. Do not push the total toward zero.
- **Transcripts are personal.** Publish counts only. Each person reads their own samples; no one
  reads another person's sessions.
- **It does not measure whether the agent should have kept going.** A lower nudge rate with
  more bad merges is not progress. Read it next to Metric 1.

## The baseline-first rule (both metrics)

1. Take the baseline before changing the rule the metric measures. Record the date cut-off.
2. Name the owner of that rule, the document the team will edit (`stop-scan:18-19` names it in
   the script header).
3. Change the rule, then re-run the same script over a later window, with the same definitions.
4. Make the scan fail once on purpose (plant a known case and confirm it is counted) before
   trusting any number from it.
5. Do not change a definition and the rule in the same window. A moved number then means
   nothing.

## Output

A short monthly table per metric: window, total, the share, the bucket counts, the strict
variant for Metric 1, and three sampled cases per bucket that someone actually read. Each row
names the rule being changed and its owner.
