# Session continuity: hand off, resume, and re-steer agent work

**Status: generalized from my own coordination tooling.** Four sources: the git handoff receipts
and work-ownership records in my Operator project (`git-handoff.md`,
`work-coordination.md`), my `session-closeout` skill
([`skills/session-closeout/SKILL.md`](../skills/session-closeout/SKILL.md)), and the finish-line rule in my working style
(`working-style.md`). My session sweep counted `session-closeout` in
about 317 Claude sessions, about 24 Codex sessions that opened by resuming earlier work ("did we
finish?"), and about 29 Claude sessions that opened by reviewing another agent's session. Those counts are
approximate: they are keyword-matched on session openings, and local history covers about four
months. I am the only user. No team has used this playbook yet.

**Use it** when agent work spans more than one session, person or tool: a task stops at night, a
second agent picks it up, or someone asks "where did we leave off?" The answer must come from git
and receipts. A summary in a chat is a claim, not the answer.

## 1. Define what "finished" means before you start

A coding task is finished only when all five steps are done (`working-style.md:95-111`):

1. commit, push the branch, open the pull request;
2. let CI and the review finish, and fix what they find. The review counts as finished only when
   it passes for the current head (`working-style.md:100-103`);
3. merge once the required checks pass;
4. remove the worktree and local branch, and update the main checkout;
5. run the closeout.

Work that is not code ends when the deliverable is in the owner's hands. Stop short only at a real
gate, such as a production data write, publishing, a sign-in, or a choice only a person can make
(`working-style.md:113-117`). Without this definition, "did we finish?" has no answer.

## 2. Close each session with a receipt

At the end of a session, rebuild the outcome from the workspace and from outside receipts: status,
diff, tests, deploy evidence. Treat earlier summaries as leads (`SKILL.md:12`). Then:

- **Give everything the session created exactly one disposition.** Each worktree, branch,
  uncommitted change, running process and file outside git is removed, pushed, committed,
  stopped or moved to a durable home (`SKILL.md:18-26`).
- **Scan the transcript for credentials** after cleanup, so the scan also covers the cleanup
  commands. The scan prints names and line numbers, never values. A scan that did not run is
  not a clean scan (`SKILL.md:27-34`). A live credential that was printed becomes the next step:
  rotate it (`SKILL.md:35`).
- **Write the receipt.** It opens with one line, "Archive-safe: yes" or "no" plus the blocker.
  Then come the next step, what landed, what is still open, what was saved, and the checks
  (`SKILL.md:46-62`). Keep every label, and write "none" rather than dropping one
  (`SKILL.md:44`).

"Archive-safe: yes" requires all of these: the lesson is stored, the scan is clean or every
finding is explained, evidence is named, everything created has a disposition, no commit exists
only on this machine, and nothing needs the raw transcript to resume (`SKILL.md:75`). The agent
does not archive the task itself. A person takes that irreversible step (`SKILL.md:40`).

## 3. Hand off explicitly, and wait for acceptance

A handoff is an offer, not a transfer. The sender stays responsible until the receiver accepts in
its own session (`work-coordination.md:66-68`). Until acceptance is published, the work still
belongs to the sender. "Queued" is not "published" (`work-coordination.md:188-192`).

The handoff carries:

- the task identity and the handoff identity, in the receiver's brief (`work-coordination.md:191-192`);
- the next assignment, in one sentence;
- the task's allowance, usage, attempts and stop state. A decision recorded along the way does
  not extend a budget or reopen stopped work (`work-coordination.md:83-86`).

A helper the receiver launches does not inherit ownership (`work-coordination.md:192-193`). Write
the brief itself to the [delegation brief](delegation-brief.md) standard.

## 4. Resume by checking git, not the chat

When a session picks up work, answer "did we finish?" from the repo:

- **Is the work on the remote default branch?** A handoff receipt records that a source range is
  present there. It checks commit ancestry and the resulting tree. A pull request link is context
  only; it does not prove a merge (`git-handoff.md:7-10`). Recording a receipt does not mean a
  person reviewed the work (`git-handoff.md:48-49`).
- **Is the receipt still true?** Re-inspect it. A rewritten baseline, a moved branch or a wrong
  repo means "not integrated" (`git-handoff.md:60-64`). Note how fresh the evidence is: a cached
  remote check is not a fresh one, and local-only evidence is not a backup
  (`git-handoff.md:66-67`, `:72`).
- **Was completion declared with evidence?** Completion needs an evidence reference. Turn ends,
  process exits and silence never count as completion (`work-coordination.md:170-173`).
- **Is a branch kept on purpose?** A recorded hold explains why it remains. It is not proof that
  its contents have a second copy (`git-handoff.md:86-87`).

## 5. Review another agent's session, then re-steer it

When another agent's run went wrong, read its record directly:

1. Find the transcript and read the agent's final report and the commands it ran. Filter the file;
   do not dump it. Codex transcripts are large JSON-lines files (my memory note
   `reference_codex_thread_link_read.md:8-17`).
2. Check its claims against the repo and receipts, as in step 4. In one acceptance test, the parent
   read the shared record to confirm the owner and final state. It did not accept the session's
   summary alone (`work-coordination.md:258-260`).
3. Name the point where the run went wrong: a bad brief, a wrong source, a skipped check, or a
   decision the agent should not have made.
4. Re-steer with a new, bounded assignment that cites what was resolved. Do not reopen the stopped
   one by changing its status (`work-coordination.md:173-175`).

## Limits

- **The records are declarations.** The system records what an agent says; it cannot prove a goal
  complete (`work-coordination.md:171-172`). Step 4 is the check.
- **Agents may skip the bookkeeping.** Recording relies on instructions, not a blocking gate.
- **Receipts are local to one machine** (`git-handoff.md:28-29`). A team needs a shared home.
- **The counts are sweep counts**, approximate and drawn from session openings.

## Output

For each session: a closeout receipt. For each handoff: an accepted offer with its task and
handoff identities and the next assignment. For each resume: a short "finished or not" answer with
the git evidence behind it.
