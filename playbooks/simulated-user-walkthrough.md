# Simulated-user walkthrough

**Status: generalized from one run on one of my own apps** (`focus-group-2026-10-14.md` in one of my labs).
Three agents from different vendors reviewed the live site. Two navigated it independently; the
third could not open a browser and reviewed 13 recorded phone frames instead, so it was not an
independent navigation (`focus-group-2026-10-14.md:49`). Three vendor paths are not proof of three
different model families (`:51`). Later runs exist: at least 6 agent-launched Codex threads on
6 checkouts were briefed as simulated-user or focus-group reviews (a keyword floor, counted
2026-11-07), and session sweeps put the total nearer 27 across 12 repos. Only the first run has
been read end to end.

**This is not user research.** No people take part. It finds problems and hypotheses; it does not
establish how often real people meet them (`focus-group-2026-10-14.md:5`, `:67`).

**Use it** before a release, or before a session with real users, to find breakage cheaply and
sharpen what to ask people.

## Steps

1. **Write the jobs.** A short list of real tasks, one per kind of user, in plain words. The
   source used five (`focus-group-2026-10-14.md:43`).
2. **Freeze the product.** Hold the live site on one version until every interactive review
   finishes, and record the version (`:43`).
3. **Brief each agent the same way, and keep them apart.** Each gets the same job list and nothing
   else: no source code, no design rationale, no earlier findings, no other agent's conclusions
   (`:43`).
4. **Run them independently.** Use agents from more than one vendor. Each works in its own clean
   browser context at real device sizes. Record for each one the method, the model it reported,
   and what it could not do (`:45-49`). Block side effects: capture a share or send action with a
   logger instead of letting it fire (`:47`).
5. **Keep findings more than one agent reproduces.** A finding seen by one agent only is kept when
   the operator opens the capture and confirms it (`:11`, `:14`). Everything else is a lead, not a
   finding.
6. **Confirm on a real device** where the agents used emulation, and say which findings that
   covered (`:51`, `:65`).
7. **Fix what is broken, and prove the fix.** A test for each fix should fail against the old
   version first (`:63`).
8. **End in questions for real users.** Turn every proposed addition into a test with people:
   who, what task, what to watch for. Say what real observation could overturn
   (`:22-27`, `:69-71`).

## Rules

- Call it a simulated-user review in its title or first paragraph, never a focus group or a
  usability test.
- Claim no completion rate, usability score or demand estimate (`:67`).
- A suggestion two agents make is a hypothesis. Do not build it merely because two models
  proposed it (`:69`).
- List what the run could not test, such as live conditions, weak connectivity or assistive
  technology (`:67`).

## Output

- The fixes made, each with its evidence and a failing-then-passing test.
- A ranked list of proposed additions, each with "what to test with people".
- A provenance table: agent, method, reported model, limits.
- A plan for the next session with real users: who, which tasks, what to record.
