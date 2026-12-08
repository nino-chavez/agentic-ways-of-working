# Redesign scope

**Status: generalized from my own design rules, with a few uses on my own sites and apps.**
The scoping words (preserve, refit, rethink) and the compare-candidates step come from my
working-style and design notes. The divergence step was checked once with an A/B probe on my
own work (2026-07-20). It has not been used on a client engagement.

**Use it** before you design or build any redesign or replatform of a client site, so the work
matches the audience and the scope.

## 1. Set the bar by audience

Decide how much design effort a surface gets by who sees it and what they decide there. The
surface's place in the architecture does not set the bar (`design.md:42`).

- **Raise it** for anything a non-engineer judges the product by: landing pages, demo
  galleries, shareable links (`design.md:44`).
- **Lower it** for surfaces only engineers see. Heavy design process there wastes effort
  (`design.md:45`).
- Ask before building: who lands here, and what are they deciding? (`design.md:49`)

For an agency: a checkout page a buyer judges you by gets the full bar. An internal admin view
does not.

## 2. Label each screen preserve, refit or rethink

Give every screen one of three scopes before design starts (`design.md:11`, which uses the
`design_intent: preserve | refit | rethink` field).

| Scope | Meaning | What it needs |
|---|---|---|
| Preserve | Leave it alone | Neither concepts nor a brief |
| Refit | Same behavior, new visual system | An experience brief, no new concepts |
| Rethink | The experience itself changes | Three divergent whole-screen concepts |

For a refit, capture the working baseline, write the preserve list before editing, change the
visual system in small slices, and prove both the look and the function (`design.md:52`).

## 3. Set visual and art direction

Start with the project's owned brand kit, current tokens, approved direction and rendered
baseline. Write a short direction brief for the reader's job and the intended experience.
Name the composition, type hierarchy, color roles, imagery or illustration treatment, and
motion only where it changes the experience. Mark consequential choices as fixed, guided or
open. A fixed or guided choice needs its source and scope; an open choice needs a way to judge
the result.

Use outside references to answer a specific open question, such as how to organize dense
content. Record what the reference teaches and what does not transfer. Keep the project's brand
kit authoritative. Keep the brief beside the existing design system so the visual
implementation and later review use the same direction.

**Evidence: Used by me** on my own surfaces; no client or team use is established. **Sources:**
`signal-frontend-designer` skill and dotfiles `ways-of-working/design.md`.

## 4. Develop three real candidates for a rethink

A single draft offered for tear-apart does not count. Build each candidate far enough to
compare, and make them different structures, not three variations of one layout (`design.md:11`).

- Compare them on the same representative states, using real content (`design.md:11`, `:56`).
- Pick one. This step is the work, not hesitation.

## 5. Graft from the rejected candidates

After picking, walk the rejected candidates once more for anything worth keeping. Fold it in by
hand so the result holds together as one design. Record what you took, from which candidate,
and what you left out and why (`design.md:11`).

## 6. Get a cold review for judged surfaces

A judged surface is not done until someone who is not the implementer and has not read the spec
reviews captures of the whole screen. Standards checks such as accessibility and Lighthouse are
the mechanical tier and do not replace this (`design.md:54`).

## What this does not claim

- The three scopes are labels for a conversation. They do not guarantee scope will hold.
- Three concepts cost time. The rules say not to do it for preserve or refit screens, and
  not to run heavy process on engineer-only surfaces.
- The divergence probe is a single check on my own work, not a result for client sites.
- Replatform work also has data, SEO and integration risks. This playbook covers the UX scope
  only.

## Output

A per-screen scope table and visual-direction brief; for each rethink, the candidates compared
on the same states, the pick, and the graft record; for each judged screen, a cold-review record.
