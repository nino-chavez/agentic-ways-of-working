# AI-opportunity register: jobs, shapes and cheap gates

**Status: seeded from my `idea-fit` registry** (`idea-fit/README.md`,
with `runs/` read for shape only). I have run it on my own repos for a handful of tool ideas.
Its first run was a single run, not blind, and its score cut-off is provisional
(`idea-fit/README.md:99`, `:120-123`). No team has used it yet.

**Use it** when a new model, tool or vendor pitch lands and someone asks "where would this help
us?" Without a register, every pitch gets answered by someone reading code or asking around.
The registry was built after one such question cost five agent sessions and about 890k tokens
to answer by reading code (`idea-fit/README.md:4-5`).

## The unit is a job, not an account or a repo

One row per job a model could do, in one place. Not one row per client account, per repo or per
team.

Three structures were compared on real cases before this one was picked
(`idea-fit/README.md:19-32`): a card per repo, a job registry with thin repo-level gates, and
free-form capability tags. The job registry won: a tool replaces a job, not a repo. A card per
repo matched tools to repos that had no use for them. Tags only got added after someone already
saw the fit. From the losers it kept repo-level facts as gates, and one small vocabulary for
one field.

### Job row

| Field | Holds |
|---|---|
| `job_id` | A stable id |
| `owner` | The repo, system or team that runs the job |
| `shape` | What kind of answer the job produces (vocabulary below) |
| `modality` | What goes in: text, structured data, audio, image, video |
| `runs` | Where it runs: device, server, build, or a whole agent session |
| `incumbent` | What does the job today, with its measured number when one exists. "None (gap)" is a valid answer. |
| `job` | One sentence that includes the requirement the job cannot break |

### Owner facts (one row per owner, not per job)

Facts that gate an idea before any judgment: whether data may leave the owner's environment,
which runtimes it can call, license and distribution limits, and lifecycle state
(`idea-fit/README.md:28-30`). Keep them on the owner so they are not repeated, and drift, per job.

## The `shape` vocabulary: one axis

`shape` answers one question only: what kind of answer does this job produce? Pick by the test
sentence, not the name (`idea-fit/README.md:48-64`).

| Value | This job exists to ... |
|---|---|
| `label` | pick one of a known set, or answer yes or no |
| `score` | place one item on an ordered scale |
| `rank` | order several items against each other |
| `extract` | pull or remove specific fields or spans from an input |
| `transcribe` | turn a signal (audio, image) into the text it contains |
| `enhance` | return the same signal, cleaner |
| `embed` | turn an item into a vector for search |
| `rewrite` | return the same text, corrected, meaning unchanged |
| `generate-short` | compose a new title or line |
| `generate-prose` | compose paragraphs |
| `generate-media` | compose an image, audio or video |

Do not add "who it is for" or "how mature it is" to this field. Those are other fields.

## Steps: cheap rejection gates before any model call

1. **Write the idea down.** One entry per capability the tool offers, with its limits taken from a
   source you fetched, not the vendor's headline.
2. **Form pairs.** Each job crossed with each capability.
3. **Run the code gates.** These are facts, so code checks them, in order:
   - Shapes differ? Drop.
   - Modality incompatible? Drop.
   - Hosted tool, and the owner says no data may leave? Drop.
   - No runtime the owner can actually call? Drop.
4. **Check what leaves the building.** Asking a hosted model about a pair sends the job sentence
   off the machine (`idea-fit/README.md:13-15`). For client work, decide first whether a job's
   text may go to a hosted model at all. If not, keep that job out of the model step.
5. **Ask one narrow question only of the survivors.** "Does the tool do this job, and would it
   beat the incumbent?" Drop pairs under the cut-off; a person reads the rest.
6. **Save the run** so a later run can be compared with it.

In the first run, code gates dropped 284 of 315 pairs for one tool idea, and the 31 survivors
cost 13,254 input tokens, $0.00056 and 2.3 seconds (`idea-fit/README.md:103-106`). That was one
run, not blind: the same session that had read the reference reports wrote the job sentences
(`idea-fit/README.md:120-123`).

## What the score does not tell you

- **It is a filter, not a ranker.** Jobs with measured wins scored lower than one with a
  measured failure; order among survivors carried no information (`idea-fit/README.md:115-119`).
  Priority comes from evidence: volume, the incumbent's cost, an experiment.
- **Scores drift between runs** even when the jobs did not change (`idea-fit/README.md:137-139`).
- **Before dropping a pair under the cut, check whether its job already has a measured result**
  (`idea-fit/README.md:140-142`).

## Keeping it true

- Add a job row when a system gains or loses a job a model could do.
- A finished experiment writes its number into the row's `incumbent`, so the register stops
  suggesting what was already tried (`idea-fit/README.md:159-160`).
- Ideas that are not tools (a pattern, a method) do not fit this unit. Do not stretch it
  until a real second case exists (`idea-fit/README.md:163-165`).

## Output

A job table, an owner-facts table, and one saved run per idea: the pairs that survived the
gates, their scores, and the person's verdict on each shortlisted pair.
