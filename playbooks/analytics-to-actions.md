# Analytics to actions: a weekly readout that ends in owned decisions

**Status: generalized from a client's operations scorecard**
(a club-operations repo's `docs/operating/scorecard-and-rhythm.md`) and from my machine-local notes
on where each analytics source lives and what it gets wrong. The notes cover several of my own
sites and one client. Their file names are withheld here because they name the properties. The
scorecard is a leadership-review draft, and most of its baselines are not yet measured
(`scorecard-and-rhythm.md:7-9`). My session sweeps counted about 14 typed Codex sessions plus 23
scheduled runs on this job, and about 9 typed Claude sessions across 6 properties. Those counts are
approximate: they are keyword-matched on session openings, and local history covers about four
months. No team has run this playbook yet.

**Use it** when someone asks "what happened this week?" across several analytics tools, or a
client wants a post-launch reporting rhythm. A readout that ends in charts gets read once. A
readout that ends in owned actions changes something.

## 1. Put outcomes above activity

Order the measures in four levels: business outcomes, then the user outcomes that support them,
then the capacity limits that constrain them, then the diagnostics that explain them
(`scorecard-and-rhythm.md:17-22`). Diagnostics such as sessions, reach, clicks and engagement
explain the journey. They never become the headline (`scorecard-and-rhythm.md:64`).

When the real outcome is not available yet, write **not yet measured**. Never move a count into
its place (`scorecard-and-rhythm.md:24-25`).

## 2. Map each source to the question it can answer

Before pulling a number, write one row per source:

| Field | Holds |
|---|---|
| **Answers** | The one question this source is trusted for |
| **Cannot answer** | What it does not record, so nobody asks it |
| **Window** | How fresh it is, and any lag at the end of the period |
| **Trap** | The known way it misleads |

From my notes, the "cannot answer" column is where the mistakes live:

- An email tool reports campaign totals but not which link was clicked. Landings have to come from
  the product-analytics tool's campaign tag instead.
- A social insights pull ends a few days before today, so the newest days need a direct query.
- One page's insights cannot be read at all with the current token's permissions. Record it as
  unreadable, not as zero.

## 3. Choose the visit number and keep bots out of it

Several tools will each report "visits", and they disagree. Pick one number of record per
property, write down why, and treat the others as diagnostics:

- **Edge or CDN pageviews are mostly bots and scanners** on a small site. Do not read them as
  visits.
- **Sampled real-user beacons** can double-count when two install methods overlap. Treat them as
  an upper bound.
- **Product analytics filtered to external traffic** is usually the number of record.
- **Bot labels decay.** In one gallery's event table, the automation label appeared only on rows
  from one month. Later views were inflated by bots, so the readout switched to actions a bot
  rarely takes: album opens, downloads and distinct browsers (my notes,
  `reference_photography_analytics_routes.md:14`).
- **Before calling a source dark, test it the way a browser would.** A tracking beacon may be
  injected only for browser-like requests, so a bare command-line fetch shows none. That produced
  one wrong "analytics is off" claim. Also check every site entry registered for the domain
  (`reference_cf_web_analytics_beacon_check.md:8-12`).

## 4. Record where each row came from

Every row records its definition and denominator, the comparable date, the source and retrieval
date, the owner, and its state: verified, derived, reported, assumed or not yet measured
(`scorecard-and-rhythm.md:85-96`). Do not compare different points in a season, or a sign-up with
a paying customer (`scorecard-and-rhythm.md:98-100`).

## 5. Run the weekly pass on exceptions

The weekly readout is short. It covers source facts that changed, upcoming decisions, failures,
operational exceptions, work waiting on a gate, and decisions due before next week
(`scorecard-and-rhythm.md:107-114`). Longer views (monthly, season close, annual) carry the trend
work (`scorecard-and-rhythm.md:116-138`).

## 6. End every review in a decision record

Each action from the readout gets one record: the decision in plain words, what it applies to,
the evidence and its limits, one owner, the period, the operating change, the measure that will
show whether it worked, a revisit trigger, and what it supersedes
(`scorecard-and-rhythm.md:147-159`). This stops a meeting note or a campaign from becoming policy
by accident (`scorecard-and-rhythm.md:161-162`).

## 7. Close missing inputs in decision order

List the inputs that block the most important decisions and close them first
(`scorecard-and-rhythm.md:164-175`). A first scorecard with several "not yet measured" cells is the
correct start. The job is to close them, not to fill them with estimates
(`scorecard-and-rhythm.md:177-179`).

## Limits

- **The scorecard is a draft.** Its definitions are ready, but most baselines and targets are not
  measured (`scorecard-and-rhythm.md:7-9`). This playbook describes the method, not a result.
- **The source traps are specific to the tools I used.** Re-check each source's map on a new
  stack. The bot pattern generalizes; the details do not.
- **The source notes are machine-local**, and parts of them name accounts, so they are not
  shareable as written. A team needs its own map.
- **The sweep counts are approximate**, drawn from session openings.

## Output

A one-page weekly readout: the outcome rows (with "not yet measured" where true), the source map
with its "cannot answer" column, the visit number of record and why, and a short list of decision
records, each with one owner and a revisit trigger.
