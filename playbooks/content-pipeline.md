# Content pipeline

**Status: generalized from my own blog, social and branded-content work, with one unmerged
piece.** The brand kit, the caption fidelity gate and the release package are built and in use
in my repos. The dual-audience contract is on an unmerged branch of a private tool
(`feat/dual-audience-reader-contract`), so treat it as designed and tested by its author, not
as shipped. The walkthrough step comes from a render tool with one reference producer. No team
other than mine has run any of this, and I have not run it for an agency client.

**Use it** when an agency produces content for a client's brand across several channels and
needs the brand, the facts and the approval to stay tied to what goes out.

## 1. Keep the brand in one file

Put the whole brand in one kit file. Every output reads it; none keeps a private copy.

- One kit JSON drives the outputs: CSS and Tailwind tokens, Figma, docs, the voice rules and the
  media templates (`README.md:58-65`, `:88`). Required fields are
  identity, colors, typography, spacing, radius, layout, voice and media (`:223`).
- A review step checks contrast, font compatibility and consistency, and blocks export on
  failure (`:110`, `:237`). Run it before any export.
- Compare two kit versions with the diff command (`:113`).
- Store the finished art as versioned collections, one folder per version, with a
  `current.json` pointer. Keep old versions in version control, not in `final-final` folders
  (`AGENTS.md:17-18`).
- Keep a where-used list. Check `sources/consumers.json` before retiring any artwork
  (`AGENTS.md:19`). A site's copy of an export is a consumer of a named version, not a second
  master (`AGENTS.md:11`).

The agency version: one kit and one collection folder per client. A stored export is not
permission to publish (`AGENTS.md:31`).

## 1a. Direct each asset from the kit

Before making an illustration, diagram, card or other asset, write its job, placement, audience,
format and size. Pull color, type and identity constraints from the owned kit. Add the subject,
composition, image treatment and any exclusions the asset needs. Separate fixed constraints
from choices the maker can explore; a tool's default style does not decide the brand.

Compare candidates in the place and size where the asset will appear. Inspect the rendered
file, select the version to use, and record its consumer in the where-used list. Keep the kit
as the identity source for later versions.

**Evidence: Built** as a client-neutral procedure from my design rules and rendering tool;
this particular brief has not been measured or run by a client team. **Sources:** dotfiles
`ways-of-working/design.md` and `render-kit` tool.

## 2. Generate for two readers from one brief

When one engagement needs a document for the client and another for your own operator, write
one brief and two reader contracts.

- A contract has `defaults` and a list of `surfaces`. Name the surface when you generate
  (`templates/reader-contracts/README.md:5-20`, read on the branch with `git show
  feat/dual-audience-reader-contract:templates/reader-contracts/README.md`).
- The client surface is plain language with locks on facts that must stay exact: times,
  places, what to bring, rules the reader is bound by (`README.md:46-50`).
- The operator surface bans "verified", "confirmed", "should be fine" and "standard practice"
  unless the text names the source and the check date, or says "unverified" (`README.md:52-57`).
- Run `npm run reader:templates` before you generate. It loads each template through the real
  loader and fails on mistakes the loader swallows (`README.md:22-29`). One such mistake: a
  ban term with no replacement quietly becomes a vague default (`README.md:77-79`).
- Lists on a surface replace the defaults; they do not merge (`README.md:66-70`). State the
  full list or leave the key out.

## 3. Check each derived piece against its source

Every excerpt, caption or summary is a copy of something. Check the copy against the original,
never against an earlier draft.

- **Figures.** Every number in the derived text must appear in the source. This fails the
  build (`check-captions.mjs:17-19`, `:44`).
- **Repeated phrasing.** No two pieces may share a five-word run (`:24-27`, `:147-149`).
- **Claims about the author or the reader.** A script cannot judge these. It prints each
  sentence with the source path so a person must read them (`:20-23`, `:28-33`).
- **Why a script.** A false caption passed a voice audit, six edit passes and several
  checks because each compared drafts to other drafts. The caption had become the working
  source (`:4-15`). A rule that says "check the source" fails on this; a command does.

For an agency, map "source" to the client-approved master copy.

## 4. Release from a frozen package

Nothing goes out until a person has seen exactly what will go out.

1. **Write a manifest before any side effect.** An upload, queue write, saved draft or publish
   is a side effect. Show the manifest first: authority, account, content type, the selection
   beside its total ("5 of 32"), final caption, receipt path
   (`meta-publish/SKILL.md:34-54`).
2. **Act in a later turn.** The manifest and the first action do not share a message (`:56`).
3. **Freeze the content in one file.** One release file per post holds account, media, caption,
   tags, collaborators, cover and delivery time. Every list is required, so an empty list is a
   decision (`:62-66`; `release-contract.mjs:51-52`).
4. **Review writes the record.** The review step hashes the media bytes and records the
   fields (`release-contract.mjs:13-16`). A person sees its printout (`SKILL.md:76`).
5. **Publish accepts only that file.** Content flags are refused beside it (`:78`).
6. **Exit code 4 names the changed field.** Nothing is queued or sent. Fix the media or the
   package, review again, show the new printout. Never edit around the refusal (`:81`;
   `release-contract.mjs:58-60`).
7. **Delivery time is part of the package.** A scheduled time never quietly becomes "now"
   (`release-contract.mjs:24-27`).

The reason: one post went out from the wrong export, with an older caption, without its people
tags, and at once instead of on schedule, and every check passed because each compared a file
to itself (`SKILL.md:64`; `release-contract.mjs:4-11`).

## 5. For walkthroughs: one capture, two outputs

When the deliverable is a client training walkthrough, capture once and write one manifest.
An interactive player and a video both render from that manifest, so they cannot drift
(`CONTRACT.md:3-6`). The target position is the
element's center, not its corner (`:37`).

## What this does not claim

- It does not test the content. It checks that derived text matches its source and that what
  was approved is what ships.
- The dual-audience contract is unmerged; its lock lists and ban terms are examples to adapt.
- The release package is built for one publisher and single-media posts (`SKILL.md:62`).
  Other channels need their own package shape.
- Nothing here has run with a client's brand, approvers or channels.

## Output

One brand kit and collection per client; a reader contract per deliverable pair; checker
output against the source; a frozen, reviewed release package; a receipt.
