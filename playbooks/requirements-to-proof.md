# Requirements-to-proof matrix

**Status: generalized from use on one product.** One of my apps'
`requirements-traceability.md` tracks each requirement this way. Counted on
2026-11-07, its status words appear as follows:

| Status | Count |
|---|---|
| implemented-open | 38 |
| implemented | 7 |
| partial | 6 |
| verified | 3 |
| planned | 2 |
| deferred | 2 |
| not-started | 1 |

These are counts of each status word in the file, not of requirement rows. The gap between
"implemented" and "verified" is the whole point. The proof levels come from Blueprint's
`dod-verification-ladder-pattern.md` and `proof-obligation-registry-pattern.md`.

**Use it** on any build where a client will ask "is it done?" It replaces a single "done" column
with a status that says what has been proven.

## The matrix

One row per requirement.

| ID | Requirement | Source | Status | Proof level reached | Proof (link) | Owner |
|---|---|---|---|---|---|---|

## Status words

Keep these apart. Never collapse them into "done".

| Status | Means |
|---|---|
| **planned** | Agreed, not started. |
| **partial** | Some of it is built. |
| **implemented-open** | Built, but not yet proven where the user will see it. |
| **verified** | Proven at the level this requirement needs. |
| **deferred** | Moved out of this release by a named decision. |

## Proof levels

Each requirement names the level it needs. Each level has a check that can fail.

1. **Present.** The code or configuration exists. Check: a test or grep finds it.
2. **Functions.** It does the right thing in isolation. Check: a test that would fail if the
   behavior broke. A test that only finds the code is a presence check, not a function check.
3. **Integrated.** It works with real neighbors and real data. Check: an end-to-end run on a
   realistic environment.
4. **Seen.** It works where the user meets it: the rendered screen, the real device, the live
   email. Check: a capture of the real surface, read back by a person.
5. **Judged.** Someone who did not build it agrees it does the job. Check: a cold review (see
   [review-sources.md](review-sources.md)).

A requirement is **verified** only when it has reached its own required level.

## Rules

- Each proof links to a dated receipt: a test run, a capture, a review record.
- A requirement that depends on platform behavior cites the platform doc that was checked.
- Report progress as counts per status, not as a percentage complete.
