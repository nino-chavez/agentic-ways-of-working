# Deliverable standards: reader contracts, canonical references, divergence

**Status: generalized from three of my own sources**: the method in a reader contract I keep for
a document library; `working-style.md` § Canonical-pattern-first; and
the divergence-and-graft rule in `design.md`. I use all three on my
own work. No team has used them yet.

**Use it** when a team ships the same kinds of deliverables again and again (decision memos,
solution designs, handoff notes, integrations) and agents draft many of them. Without it, each
draft sets its own reader, its own pattern and its own bar.

## Part 1: a reader contract per deliverable type

Write one small contract per deliverable type, kept in the repo next to the templates. A team
default applies, and each type overrides only what differs.

| Field | Holds | Example value (invented) |
|---|---|---|
| `reader` | Who arrives, and what history they lack | A client stakeholder new to the project |
| `job` | What they must understand, decide or do | Approve or reject one integration option |
| `assumedKnowledge` | What they can be expected to know already | The platform's admin screens |
| `plainness` | The language level: `lay` or `practitioner` | `lay` |
| `precisionLocks` | Facts a plain-language rewrite must never blur | Approval state, source version, numbers and citations |
| `allowTerms` / `denyTerms` | Jargon that is fine for this reader, and words that must not appear | Allow the platform's own feature names; deny internal codenames |
| `manualReview` | What a person must check by eye | Whether the ask is stated in units the reader controls |

The precision locks matter most. Plain language must not erase the authorization state, the
source version, a stop condition or a number. The source contract locks a short list of items
of this kind by default.

Add mechanical checks only after measuring them on real documents. The source contract's audit
thresholds were calibrated against its own library. Do not copy those thresholds; measure your own corpus.

## Part 2: canonical first, with a registry

For any primitive with a published right way (sign-in, payments, sessions, queues, webhooks,
uploads, a platform integration), default to the canonical pattern
(`working-style.md:215-223`).

1. **Vendor canonical.** Read the vendor's recommended-approach page for that primitive before a
   spec or code.
2. **Team reference.** Look the primitive up in the team's registry of reference
   implementations.
3. **"Why not canonical."** A custom shape needs one sentence in the spec that names the
   canonical, the disqualifier, and the alternative chosen (`working-style.md:220-221`).
   Silence is not an answer (`working-style-evidence.md:215`).

The registry is one table:

| Primitive | Reference repo | File | Notes |
|---|---|---|---|
| e.g. webhook signature check | the repo with the fullest working version | the path | what to scale down, known variants |

Copy from the reference and adapt; do not start with a shared package. In my own registry, a
line-by-line comparison found only two of the primitives near-identical across apps, so a shared
kit was rejected until a fourth app adopts the stack (`REPOS.md:325-328`). **Unverified:** I
did not re-run that comparison; the receipt is the dated note itself.

## Part 3: compare two or three real candidates, then graft

For an architecture, contract, taxonomy or judged-screen decision, developing two or three
competing candidates and comparing them on real cases is the work, not hesitation
(`design.md:11`).

1. **Develop each candidate far enough to compare.** One draft offered for critique does not
   count.
2. **Compare on the same real cases**, not on descriptions. A table of cases against candidates
   works well.
3. **Pick one.**
4. **Graft.** Walk the rejected candidates once more for anything worth keeping. Fold it in by
   hand so the winner still holds together.
5. **Record it:** what was taken, from which candidate, and what was left out and why.

**Unverified:** the source says this rule was "validated by A/B probe" on 2026-07-20
(`design.md:11`). I have not found or re-read the probe's receipt, so treat it as a claim.

Skip Part 3 for small, easily reversed choices. It applies when picking wrong costs real rework.

## Output

- One reader contract per deliverable type, with a team default.
- A registry of reference implementations, with one row per primitive.
- In each spec that diverges, a "why not canonical" sentence.
- In each design decision record, the candidates compared, the cases used, the pick, and the
  graft list.
