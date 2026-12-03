# Automation break-even: count the repeats before you build

**Use it** when a team that works with agents asks "what should we automate?", or when someone
proposes building a script, a skill or a command. Without a count, people build for the repeat
that annoyed them last, and nobody checks whether a tool for it already exists.

## The rule

It is the table from [xkcd 1205](https://xkcd.com/1205/), with a one-year horizon instead of
five because agent tooling changes faster than that:

```text
hours worth spending = runs a year x minutes saved per run / 60
```

A job done 500 times a year that costs 2 minutes each time is worth about 17 hours of building.
A job done 12 times a year is worth 24 minutes, which is usually nothing.

Count two kinds of repeat, and keep them apart:

| Kind | What repeats | What a run costs |
|---|---|---|
| **Typed** | A person types the same short request: "merge it", "what's next", "clean up the branches" | The person's attention, and the minutes the agent sat waiting for it |
| **Command** | An agent rebuilds the same shell work by hand in every session: a wait loop, a branch teardown, a port hunt | Agent time and tokens, and the chance it gets the steps wrong this time |

## What is in this repository

| File | Job |
|---|---|
| [`bin/repeat-scan`](../bin/repeat-scan) | Reads a person's own agent transcripts and prints counts per family, the yearly rate, and the hours a year each saved minute is worth. Python 3.9 or later, no installs, with one exception: Codex compresses a transcript (`.jsonl.zst`) about a week after its last use, and reading those needs Python 3.14 or the `zstd` command. Without either, the report says how many it left out. `./install.sh` links it into `~/.local/bin`. |
| [`tools/repeat-scan/patterns.txt`](../tools/repeat-scan/patterns.txt) | The families: one line each, a name and a regular expression. A starter set. Copy it, edit the copy, and pass it with `--patterns`. |
| [`tools/repeat-scan/worksheet.csv`](../tools/repeat-scan/worksheet.csv) | One row per family, with the columns a decision needs. `repeat-scan --csv` fills the count columns. |
| [`tests/test_repeat_scan.py`](../tests/test_repeat_scan.py) | The scanner's tests, on made-up transcripts. |

```bash
repeat-scan --patterns my-patterns.txt --csv counts.csv
```

## What you do with the counts

The scan gives you a count per family and nothing else. It does not say what to build. Every
family that repeats often enough to notice ends in one of four decisions, and three of them
build nothing:

| Decision | When | What you actually do |
|---|---|---|
| **Leave it** | The repeat is a person keeping a decision (an approval, a review request), or it is too rare to pay back | Nothing. Write "leave" in the row so nobody reopens it next month. |
| **Fix the routing** | A helper for the job already exists and people or agents go around it | Find out why: they do not know it, it is awkward to call, or it is broken. Fix that one thing. |
| **Write the rule** | One written instruction would remove the repeat | Put the sentence in the instruction file agents read. It costs minutes. |
| **Build** | No helper, no rule would do it, and the yearly hours are about ten times the build estimate | Build the one command, then count again to see whether the row moved. |

Then count again a month later with the same patterns. A rule or tool that did not move its
row gets removed. The steps below are the same thing in order.

## Steps

1. **Each person scans their own machine.** `repeat-scan` covers the last 61 days by default.
   Two months is long enough to see a habit and short enough that last quarter's fixed problems
   do not show up as open ones. Transcripts are personal: nobody runs it on another person's
   sessions.
2. **Fit the patterns before trusting a number.** The report ends with two lists: the most
   common openers of typed messages that fit no family, and the most common command shapes with
   no family (`--top 40` lists more of them). Each one that is a real job gets a line in
   your copy of `patterns.txt`. Run it again. Stop when
   the lists show only one-offs. Read `--samples 5` for any family whose count surprises you; a
   pattern that matches the wrong thing is the usual cause.
3. **Pool the counts, never the samples.** Each person runs `--csv` with the team's shared
   `patterns.txt`. Add the `runs_in_window` and `runs_per_year` columns by family in one shared
   worksheet. A family that five people each do twice a week is the team's biggest repeat even
   though no one person would have named it.
4. **Fill the worksheet from left to right, and stop at the first column that settles it.**

   | Column | Question | If the answer is yes |
   |---|---|---|
   | `existing_helper` | Does a script, command or skill for this already exist? | The work is routing, not building: find out why people and agents go around it (they do not know it, it is hard to call, it is broken) and fix that. |
   | `rule_tried_first` | Would one written instruction remove the repeat? | Write the rule in the instruction file agents read, and re-count. A rule costs minutes; a script costs hours and then maintenance. |
   | `minutes_saved_per_run` | How many minutes would a tool save each time? | Put a number down. For typed rows the scan's median wait is a ceiling. For command rows, time three real runs. |
   | `hours_per_year_worth_spending` | `runs_per_year x minutes_saved_per_run / 60` | This is the budget. |
   | `build_estimate_hours` | How long to build and test it? | Build when the budget is about ten times the estimate. Estimates run short and the tool needs upkeep; the factor is a working margin, not a measured one. |

5. **Write the decision in the row:** leave it, fix the routing, write the rule, or build. Name
   one owner and a `recheck_date` about a month out.
6. **Re-count on the recheck date** with the same patterns and the same window length. Compare
   the yearly rate, not the raw count, because how much people work with agents changes too. A
   rule or tool that did not move its row gets removed, not kept.

## What the first run showed

From a twelve-month audit of one person's agent sessions, done by hand before this command
existed. Counts are the audit's own; its patterns differ from the
starter set here, so do not compare them with a fresh `repeat-scan` run.

- **A written rule solved the biggest typed repeat.** After a rule made commit, push and merge
  part of finishing a task, typed ship requests went from 172 in September to 129 in October
  and 12 in November. Nothing was built.
- **Existing tools were being bypassed.** A wait helper existed and agents still hand-rolled
  the wait: in November, 128 sessions used a bare `sleep` and 109 wrote a polling loop, against
  25 that called the helper. No tool for hunting disk usage was called at all in 63 sessions
  that hunted it by hand. The fix there was routing and one bug in the helper.
- **One build was justified.** Agents removed a branch's worktree by hand in 152 November
  sessions, and the teardown after a merge took a median of 2.7 minutes and 7 shell calls.
  That became one command.
- **Some repeats are not waste.** Approvals rose over the same months (31, 52, 149). An
  approval is a person keeping a decision, so the question for that row is whether the agent
  asked for approvals it did not need, not how to script the yes.

`repeat-scan` itself, on the same machine for 2026-10-01 to 2026-11-30: 2,643 typed messages
and about 91,400 agent shell commands (counted that day; the window was still open). The
starter patterns placed 36% of the typed messages. One round of fitting added three typed
families, widened two, and raised that to 40%; what remained were one-offs, none seen in more than six
sessions. So about four typed requests in ten were repeats, in 18 families. The filled
worksheet had 44 rows: 25 left alone, 7 routing fixes, 5 covered by something
built, 4 helper rows kept only to track use, and 3 not decided because nobody has timed a run
yet. Top command families a helper could replace: bare `sleep` waits 2,861 runs in 361
sessions, CI polling about 2,000 in 256, worktree removal 1,286 in 298.

## What it does not tell you

- **It counts wording, not intent.** A family is a regular expression. "Merge it" and "do not
  merge yet" both match a pattern for merge. Read samples.
- **The median wait is not the cost.** It is the time between the agent's last words and the
  next typed message. The person may have been in a meeting. Use it as a ceiling.
- **A count does not say the repeat is bad.** Review requests, approvals and gates repeat on
  purpose. Decide per row.
- **It sees only transcripts still on disk.** Agent tools delete old sessions on a timer.
  Check the retention setting before the first run, or the window is shorter than it looks.
- **Command shapes are coarse.** The scan reports the program and its subcommand, not the
  arguments, so it cannot tell two different jobs that start with the same two words apart.
- **The starter patterns are one person's.** They will fit another team badly on the first
  run. That is expected; step 2 is the fix.
- **It is not a per-person score.** Pool counts by family. Do not rank people by them.

## Privacy

Old prompts hold whatever people pasted into them, including credentials, and anything that
reads raw prompts can copy them somewhere new. So the scanner replaces key-shaped strings
before it matches or prints anything, the CSV holds counts only, and samples go to the
person's own terminal. Keep it that way: share the worksheet, not the terminal output.

## Output

One shared worksheet with a row per family: the pooled count, the yearly rate, the minutes
saved, the budget, the decision, its owner and the recheck date. Plus the team's own
`patterns.txt`, which is the definition every later count depends on.

## Related

[`stop-scan`](../bin/stop-scan) counts one typed family in depth: the messages typed only to
move an agent on, and the questions agents ended a turn on.
[`merge-scan`](../bin/merge-scan) counts agent pull requests merged with no person touching
them. [A working day](a-working-day.md) shows where both sit.
