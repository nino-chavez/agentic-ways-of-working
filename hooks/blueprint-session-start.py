#!/usr/bin/env python3
"""SessionStart hook — send a Blueprint initiative's start brief to a fresh session.

Encoded response to the 2026-05-25 three-session failure mode: three live consumer
sessions reasoned from first principles instead of reading the canonical docs,
then disagreed about what Blueprint *is*. Failing to load the canonical sources
at session start is a direct violation of Blueprint's own first principle
applied to Blueprint itself.

This hook fires only when the cwd is a Blueprint initiative (detected by a
`blueprint.yml` in cwd or any ancestor). For non-Blueprint sessions, exit 0
silently — no injection.

What it sends: a start brief, never the documents whole. Claude Code keeps at
most 10,000 characters of a hook's additionalContext and replaces anything
longer with a 2,000-character preview that the session is not asked to open
(code.claude.com/docs/en/hooks). From May to December 2026 this hook inlined
the three documents below, about 115,000 characters, so every session got the
preview, and the header's claim that they were "inlined below" was false. The
brief quotes the stage shape and the tier section that the initiative's
blueprint.yml declares, and lists where the rest is (codified order):
  1. METHODOLOGY.md            — what Blueprint is, the first principle, the pipeline
  2. docs/variant-selection.md — which pipeline shape applies to this initiative
  3. docs/portal-and-tier-ladder.md — which portal pattern (A/B) and which tier (0/1/2)

This order matches the question hierarchy any consumer session needs to answer
before proposing methodology changes from scratch.

One brief per session: installed outside an initiative (a host-wide hook), this
file sends a pointer of a few lines when the initiative runs its own current
copy, and says so when the initiative's copy is an older one that still inlines
the documents.

Resolution (portable, no single hardcoded path): BLUEPRINT_HOME env var, else a
`methodology_home:` field in the initiative's blueprint.yml, else the local dev
path `~/Workspace/dev/tools/blueprint`, else an npm-installed
`@nino-chavez-labs/blueprint-cli`. A candidate counts only if it contains METHODOLOGY.md.

Output protocol: Claude Code SessionStart hooks emit a JSON object on stdout
with a `hookSpecificOutput.additionalContext` field. The content of that field
is injected into the session as a user-visible system reminder.

`--self-test` checks the npm fallback against the root package.json `name`,
runs the hook through the global-rules cases against this source's own rules
docs, then runs it for every variant and tier against the real documents and
fails when a brief is over the cap or lacks the section it should quote;
`npm run test:core` runs it.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


# (path in the methodology source, what a session reads it for)
CANONICAL_DOCS = [
    ("METHODOLOGY.md", "what Blueprint is, the first principle, the pipeline"),
    ("docs/variant-selection.md", "which pipeline shape applies to this initiative"),
    ("docs/portal-and-tier-ladder.md", "which portal pattern (A/B) and which tier (0/1/2)"),
]

# Claude Code's limit on one hook's additionalContext, and what this hook allows
# itself. The gap covers a count that differs from ours by a few characters.
HOOK_CAP = 10_000
BUDGET = 9_500

BRIEF_TITLE = "# Blueprint start brief (loaded at session start)"
# What a host-wide copy sends beside an initiative that runs its own current copy.
POINTER_TITLE = "# Blueprint: this project's own start hook sends the brief"
# The title of the output from copies that still inline the documents.
OLD_TITLE = "Blueprint canonical context (auto-loaded at SessionStart)"

# Where the per-initiative sections live. `--self-test` fails if a variant or
# tier below has no section under these headings in the real documents.
VARIANT_DOC, VARIANT_PARENT = "docs/variant-selection.md", "Stage shapes per variant"
TIER_DOC, TIER_PARENT = "docs/portal-and-tier-ladder.md", "The tier ladder"
VARIANTS = ("greenfield", "midstream", "brownfield", "research")
TIERS = ("0", "1", "2")

# The published npm package: the root package.json `name`. `--self-test` fails
# when the two disagree.
NPM_PACKAGE = "@nino-chavez-labs/blueprint-cli"


def find_blueprint_yml(start: Path) -> Path | None:
    """Walk up from `start` looking for `blueprint.yml`. Return its directory."""
    for d in [start, *start.parents]:
        if (d / "blueprint.yml").is_file():
            return d
    return None


def _read_yaml_scalar(blueprint_yml: Path, key: str) -> str | None:
    """Cheap top-level scan for a `<key>:` scalar value (no yaml dependency)."""
    try:
        for line in blueprint_yml.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or ":" not in stripped:
                continue
            k, _, val = stripped.partition(":")
            if k.strip() == key:
                val = val.split("#", 1)[0].strip().strip('"').strip("'")
                return val or None
    except Exception:
        pass
    return None


def _read_methodology_home(blueprint_yml: Path) -> str | None:
    return _read_yaml_scalar(blueprint_yml, "methodology_home")


def _read_methodology_version(blueprint_home: Path) -> str | None:
    """The methodology's current version — single source: package.json `version`."""
    try:
        pkg = json.loads((blueprint_home / "package.json").read_text(encoding="utf-8"))
        return pkg.get("version")
    except Exception:
        return None


def _npm_package_home() -> Path | None:
    """The methodology ships inside the npm package; locate it via `npm root -g`.

    This is the zero-config path for a team member who `npm install`s the CLI
    instead of cloning. Probed last (after env + blueprint.yml + local dev paths)
    so local sessions never pay the subprocess cost.
    """
    import shutil
    import subprocess

    if not shutil.which("npm"):
        return None
    try:
        root = subprocess.run(
            ["npm", "root", "-g"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except Exception:
        return None
    if not root:
        return None
    return Path(root) / NPM_PACKAGE


def _candidate_homes(initiative_root: Path | None):
    """Yield candidate methodology homes in resolution priority order."""
    env = os.environ.get("BLUEPRINT_HOME")
    if env:
        yield Path(env).expanduser()
    if initiative_root is not None:
        field = _read_methodology_home(initiative_root / "blueprint.yml")
        if field:
            p = Path(field).expanduser()
            yield p if p.is_absolute() else (initiative_root / p)
    home = Path.home()
    yield home / "Workspace" / "dev" / "tools" / "blueprint"   # canonical local dev
    yield home / "Workspace" / "dev" / "wip" / "blueprint"     # legacy pre-rename
    npm = _npm_package_home()
    if npm is not None:
        yield npm


def resolve_blueprint_home(initiative_root: Path | None = None) -> Path | None:
    """Resolve the methodology source. A candidate must contain METHODOLOGY.md to
    count. Returns None if nothing resolves (caller emits remediation)."""
    for cand in _candidate_homes(initiative_root):
        try:
            if cand and (cand / "METHODOLOGY.md").is_file():
                return cand.resolve()
        except Exception:
            continue
    return None


def load_canonical(blueprint_home: Path) -> list[tuple[str, str, str | None, str]]:
    """Read each canonical doc; return [(path, purpose, text or None, problem)]."""
    out: list[tuple[str, str, str | None, str]] = []
    for rel, purpose in CANONICAL_DOCS:
        path = blueprint_home / rel
        if not path.is_file():
            out.append((rel, purpose, None, f"MISSING, expected at `{path}`"))
            continue
        try:
            out.append((rel, purpose, path.read_text(encoding="utf-8"), ""))
        except Exception as exc:
            out.append((rel, purpose, None, f"READ FAILED at `{path}`: {exc}"))
    return out


def _units(text: str) -> int:
    """Length as a JavaScript string counts it (UTF-16 code units). Claude Code
    is a JavaScript program; this count is never smaller than Python's len()."""
    return len(text.encode("utf-16-le")) // 2


def _headings(text: str) -> list[tuple[int, int, str]]:
    """(line index, level, title) for each markdown heading outside fenced code."""
    out: list[tuple[int, int, str]] = []
    fence: str | None = None
    for i, line in enumerate(text.splitlines()):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            mark = stripped[:3]
            fence = None if fence == mark else (fence or mark)
            continue
        if fence is None and line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            if level <= 6 and line[level:level + 1] == " ":
                out.append((i, level, line[level:].strip()))
    return out


def _section(text: str, level: int, prefix: str) -> str | None:
    """The first section at `level` whose title starts with `prefix`, heading
    line included, up to the next heading at that level or above."""
    if not prefix:
        return None
    lines = text.splitlines()
    heads = _headings(text)
    for n, (start, lvl, title) in enumerate(heads):
        if lvl == level and title.lower().startswith(prefix.lower()):
            end = next((i for i, other, _ in heads[n + 1:] if other <= level), len(lines))
            return "\n".join(lines[start:end]).strip()
    return None


def _project_copy_state(initiative_root: Path) -> str:
    """Does the initiative carry and run its own copy of this hook, other than
    this file? "none", "current" (it sends the brief) or "old" (it still inlines
    the documents, so Claude Code cuts its output to a preview)."""
    local = initiative_root / ".claude" / "hooks" / "blueprint-session-start.py"
    try:
        if not local.is_file() or local.resolve() == Path(__file__).resolve():
            return "none"
        settings = (initiative_root / ".claude" / "settings.json").read_text(encoding="utf-8")
        if "blueprint-session-start" not in settings:
            return "none"
        return "current" if BRIEF_TITLE in local.read_text(encoding="utf-8") else "old"
    except Exception:
        return "none"


def build_brief(initiative_root: Path, blueprint_home: Path, notes: list[str]) -> str:
    """The start brief: the sections this initiative's blueprint.yml selects,
    quoted from the documents, then where the rest is.

    Never longer than BUDGET. When everything does not fit, it tries leaving
    out the tier section, then the stage shape instead, then both, then the
    section lists, and the brief says what it left out.
    """
    yml = initiative_root / "blueprint.yml"
    variant = _read_yaml_scalar(yml, "variant") or ""
    tier = _read_yaml_scalar(yml, "tier") or ""
    docs = load_canonical(blueprint_home)
    texts = {rel: text for rel, _, text, _ in docs if text is not None}
    total = sum(len(text) for text in texts.values())

    declared = " and ".join(f"{name} `{value}`" for name, value in (("variant", variant), ("tier", tier)) if value)
    head = (
        f"{BRIEF_TITLE}\n\n"
        f"This project is a Blueprint initiative: `blueprint.yml` at `{initiative_root}` declares "
        f"{declared or 'no variant or tier'}.\n\n"
        "**The methodology is not loaded in this session.** Its three canonical documents are about "
        f"{round(total, -3):,} characters, and Claude Code keeps at most {HOOK_CAP:,} from a start hook. "
        "This brief quotes the sections that apply to this initiative and lists where the rest is. "
        "Before reasoning about methodology shape, variant choice, or portal pattern, read the section "
        "you need from the files listed below. They exist so consumer sessions stop re-deriving the "
        "methodology from first principles each time.\n\n"
        f"**Source of truth**: the methodology source at `{blueprint_home}`. If you propose a change to "
        "Blueprint methodology, the change lands in those files, not in this consumer session's notes.\n\n"
        + "".join(f"{note}\n\n" for note in notes if note)
    )

    def quoted(rel: str, parent: str, child: str, label: str, value: str) -> tuple[str | None, str]:
        """(the section, a line to show when there is none)."""
        if not value or rel not in texts:
            return None, ""
        section = _section(_section(texts[rel], 2, parent) or "", 3, child)
        if section:
            return f"From `{rel}`, \"{parent}\" ({label} `{value}`):\n\n{section}\n\n", ""
        return None, f"No section for {label} `{value}` was found under \"{parent}\" in `{rel}`; read that part of the file.\n\n"

    variant_ok = re.fullmatch(r"[a-z][a-z-]*", variant) is not None
    tier_ok = re.fullmatch(r"[0-9]", tier) is not None
    blocks: dict[str, str | None] = {}
    blocks["variant"], no_variant = quoted(VARIANT_DOC, VARIANT_PARENT, variant if variant_ok else "", "variant", variant)
    blocks["tier"], no_tier = quoted(TIER_DOC, TIER_PARENT, f"Tier {tier} " if tier_ok else "", "tier", tier)
    left_out: list[str] = []

    def assemble(with_sections: bool) -> str:
        body = head + "---\n\n"
        applies = "".join(b for b in (blocks["variant"], blocks["tier"]) if b) + no_variant + no_tier
        if applies:
            body += "## What applies to this initiative\n\n" + applies
        body += "## Where the rest is\n\nRead these files directly."
        body += " Their sections are listed so you can open only the part you need.\n\n" if with_sections else "\n\n"
        for rel, purpose, text, problem in docs:
            path = blueprint_home / rel
            if text is None:
                body += f"- `{rel}`: {problem}\n"
                continue
            body += f"- `{path}` ({len(text):,} characters): {purpose}.\n"
            titles = [title for _, level, title in _headings(text) if level == 2]
            if with_sections and titles:
                body += "  Sections: " + " | ".join(titles) + "\n"
        if left_out:
            body += "\nLeft out of this brief to fit the limit: " + "; ".join(left_out) + ". Read them in the files.\n"
        return body

    found = dict(blocks)
    names = {"variant": f"the `{variant}` stage shape", "tier": f"the tier `{tier}` section"}
    brief = ""
    for keep in (("variant", "tier"), ("variant",), ("tier",), ()):
        for key in names:
            blocks[key] = found[key] if key in keep else None
        left_out[:] = [names[key] for key in names if found[key] and key not in keep]
        brief = assemble(True)
        if _units(brief) <= BUDGET:
            break
    if _units(brief) > BUDGET:
        left_out.append("the section lists")
        brief = assemble(False)
    tail = "\n\n(Cut to fit the start-hook limit. Read the methodology source directly.)\n"
    while _units(brief) > BUDGET:
        brief = brief[: max(0, len(brief) - len(tail) - 200)] + tail
    return brief


def _verify_global_rules(blueprint_home: Path) -> str:
    """Check the legacy global-rules marker without prescribing installation.

    Returns the line main() adds to the session context: a warning when
    ~/.claude/CLAUDE.md lacks the marker (not proof the policy is absent), a note when the two rules docs
    are missing from the methodology home, or "". The note names where the
    hook looked: returning nothing there hid a wrong path from wave 74 to wave
    116. An unreadable ~/.claude/CLAUDE.md still returns "" (wave 119 follow-up).
    """
    rules_dir = blueprint_home / "template" / "docs" / "methodology" / "global-rules"
    missing = [n for n in ("audit-discipline.md", "decision-bias.md") if not (rules_dir / n).is_file()]
    if missing:
        return (
            f"**Global-rules check did not run** — missing from `{rules_dir}`: "
            + ", ".join(f"`{n}`" for n in missing)
            + ". Nothing checked `~/.claude/CLAUDE.md` for the Blueprint rules block; "
            "update the methodology source or point `BLUEPRINT_HOME` at a complete copy."
        )

    # A missing legacy marker does not prove that equivalent rules are absent:
    # a host can import them from its tracked policy owner.
    claude_md = Path.home() / ".claude" / "CLAUDE.md"
    try:
        if claude_md.is_file() and "<!-- BEGIN blueprint-methodology-rules -->" in claude_md.read_text(encoding="utf-8"):
            return ""
        return (
            "**Global rules marker absent** — the legacy Blueprint block was not found. "
            "Equivalent rules may already load through the host's tracked policy owner. "
            "Continue with the start brief below and the existing session-prompt fallback. "
            "Route any authorized global setup or update to that owner; do not append rules "
            "or install host-wide hooks during ordinary initiative work. See "
            "`$BLUEPRINT_HOME/template/AGENTS.md § Methodology-shaped global rules`."
        )
    except Exception:
        return ""


def main() -> int:
    try:
        payload = json.load(sys.stdin) if not sys.stdin.isatty() else {}
    except Exception:
        payload = {}

    cwd = Path(payload.get("cwd") or os.getcwd()).resolve()
    initiative_root = find_blueprint_yml(cwd)
    if initiative_root is None:
        return 0

    blueprint_home = resolve_blueprint_home(initiative_root)
    if blueprint_home is None:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": (
                            "# Blueprint canonical context unavailable\n\n"
                            "Could not locate the methodology source. Resolution order: "
                            "`$BLUEPRINT_HOME`, a `methodology_home:` field in this "
                            "initiative's blueprint.yml, the local dev path "
                            "`~/Workspace/dev/tools/blueprint`, then an npm-installed "
                            f"`{NPM_PACKAGE}`. None contained METHODOLOGY.md.\n\n"
                            "Fix: `export BLUEPRINT_HOME=/path/to/blueprint`, or "
                            f"`npm install -g {NPM_PACKAGE}`, or add "
                            "`methodology_home: <path>` to blueprint.yml.\n"
                        ),
                    }
                }
            )
        )
        return 0

    project_copy = _project_copy_state(initiative_root)
    if project_copy == "current":
        # The initiative's own copy sends the brief. Staying silent here would
        # leave the session with nothing when that copy does not run (project
        # hooks disabled, or a folder Claude Code has not been told to trust),
        # so send a pointer a few lines long instead of a second brief.
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": (
                            f"{POINTER_TITLE}\n\n"
                            "This project runs its own copy of the Blueprint start hook "
                            "(`.claude/hooks/blueprint-session-start.py`), and that copy sends the brief. "
                            f"If no block titled \"{BRIEF_TITLE.lstrip('# ')}\" appears in this session, "
                            "that hook did not run: before reasoning about methodology shape, variant choice, "
                            "or portal pattern, read `METHODOLOGY.md`, `docs/variant-selection.md` and "
                            f"`docs/portal-and-tier-ladder.md` in `{blueprint_home}`.\n"
                        ),
                    }
                }
            )
        )
        return 0

    notes = [_verify_global_rules(blueprint_home)]
    if project_copy == "old":
        notes.append(
            "**An older copy of this hook also runs in this project** "
            "(`.claude/hooks/blueprint-session-start.py`). If this session shows a block titled "
            f"\"{OLD_TITLE}\", it is that copy's output cut to a preview: the documents it says are "
            "inlined are not in this session. This brief replaces it. Copying the current hook from "
            "the methodology source's `template/.claude/hooks/` over the project's copy removes the duplicate."
        )

    methodology_version = _read_methodology_version(blueprint_home)
    pinned = _read_yaml_scalar(initiative_root / "blueprint.yml", "methodology_version")
    version_line = ""
    if methodology_version:
        version_line = f"**Methodology version**: `{methodology_version}`"
        if pinned and pinned != methodology_version:
            version_line += (
                f" — this initiative pins `methodology_version: {pinned}`, which differs. "
                "Run `blueprint upgrade` to review the changelog delta before proposing changes."
            )
        elif pinned:
            version_line += f" (initiative pinned to `{pinned}`, in sync)."
    notes.append(version_line)

    additional_context = build_brief(initiative_root, blueprint_home, notes)
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": additional_context,
                }
            }
        )
    )
    return 0


def _self_test_global_rules(source: Path) -> str | None:
    """Run the hook end to end through the global-rules cases.

    Cases (a) to (c) point BLUEPRINT_HOME at this methodology source, so the
    rules docs sit where the source really keeps them. A fixture laid out from
    the hook's own path would move with a wrong path and still pass. Case (d)
    uses a home holding only METHODOLOGY.md. Each case gets a fresh HOME and
    must exit 0 and print the canonical header, so a run that printed nothing
    cannot pass an absence check. Returns None on pass, else what failed.
    """
    import subprocess
    import tempfile

    warning = "**Global rules marker absent**"
    note = "**Global-rules check did not run**"
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp).resolve()  # the hook names the resolved home; macOS /var is /private/var
        initiative = t / "initiative"
        initiative.mkdir()
        (initiative / "blueprint.yml").write_text("variant: greenfield\n", encoding="utf-8")
        bare = t / "bare-home"
        bare.mkdir()
        (bare / "METHODOLOGY.md").write_text("# fixture\n", encoding="utf-8")
        # (case, methodology home, ~/.claude/CLAUDE.md text or None, expected global-rules line)
        cases = [
            ("(a) no ~/.claude/CLAUDE.md", source, None, warning),
            ("(b) CLAUDE.md without the marker", source, "# my rules\n", warning),
            ("(c) CLAUDE.md with the marker", source, "<!-- BEGIN blueprint-methodology-rules -->\n", None),
            ("(d) home without the rules docs", bare, None, note),
        ]

        def run_case(n: int, case: str, home: Path, claude_md: str | None, want: str | None) -> str | None:
            scratch_home = t / f"home-{n}"
            scratch_home.mkdir()
            if claude_md is not None:
                (scratch_home / ".claude").mkdir()
                (scratch_home / ".claude" / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
            try:
                # input= closes stdin: main() reads it to EOF, and an inherited stdin can hang.
                run = subprocess.run(
                    [sys.executable, str(Path(__file__).resolve())],
                    input=json.dumps({"cwd": str(initiative)}),
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env={**os.environ, "HOME": str(scratch_home), "BLUEPRINT_HOME": str(home)},
                )
            except subprocess.TimeoutExpired:
                return f"{case}: the hook did not exit within 30s"
            if run.returncode != 0:
                return f"{case}: exit {run.returncode}: {run.stderr.strip()[:200]}"
            try:
                context = json.loads(run.stdout)["hookSpecificOutput"]["additionalContext"]
            except Exception:
                return f"{case}: stdout is not the hook's JSON: {run.stdout[:200]!r}"
            if not context.startswith(BRIEF_TITLE):
                return f"{case}: no start-brief header: {context[:200]!r}"
            if "cat >> ~/.claude/CLAUDE.md" in context.split("\n---\n", 1)[0]:
                return f"{case}: startup context prescribes a global append"
            # Only the header, above the first rule, carries the global-rules line.
            lines = [l for l in context.split("\n---\n", 1)[0].splitlines() if l.startswith((warning, note))]
            if not ((len(lines) == 1 and lines[0].startswith(want)) if want else not lines):
                got = " | ".join(l[:160] for l in lines) or "no global-rules line"
                return f"{case}: expected {want or 'no global-rules line'}, got {got}"
            if want == note:
                expected = bare / "template" / "docs" / "methodology" / "global-rules"
                if f"`{expected}`" not in lines[0]:
                    return f"{case}: the note does not name {expected}: {lines[0][:200]}"
            return None

        # Every case runs, so one run names all of its failures.
        failures = [f for f in (run_case(n, *c) for n, c in enumerate(cases)) if f]
    return "; ".join(failures) or None


def _run_hook(hook: Path, cwd: Path, home: Path, source: Path) -> tuple[str | None, str]:
    """Run `hook` as Claude Code would for a session in `cwd`. Returns (the
    context it sends, or None when it sends nothing; what went wrong, or "")."""
    import subprocess

    try:
        run = subprocess.run(
            [sys.executable, str(hook)],
            input=json.dumps({"cwd": str(cwd)}),  # input= closes stdin, see run_case above
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "HOME": str(home), "BLUEPRINT_HOME": str(source)},
        )
    except subprocess.TimeoutExpired:
        return None, "the hook did not exit within 30s"
    if run.returncode != 0:
        return None, f"exit {run.returncode}: {run.stderr.strip()[:200]}"
    if not run.stdout.strip():
        return None, ""
    try:
        return json.loads(run.stdout)["hookSpecificOutput"]["additionalContext"], ""
    except Exception:
        return None, f"stdout is not the hook's JSON: {run.stdout[:200]!r}"


def _doc_section(doc: str, heading: str) -> tuple[str, str] | None:
    """(heading line, last line of its section) for the `###` heading in `doc`
    that starts with `heading`. Found by a plain line scan, so the check does
    not lean on the helpers the hook itself uses to cut the section out."""
    lines = doc.splitlines()
    for i, line in enumerate(lines):
        if line.lower().startswith(f"### {heading}".lower()):
            body = []
            for following in lines[i + 1:]:
                if following.startswith(("## ", "### ")):
                    break
                body.append(following)
            return line, next((b for b in reversed(body) if b.strip()), line)
    return None


def _self_test_fits_cap(source: Path, hook: Path | None = None) -> str | None:
    """What the hook sends must arrive whole, and must be what the initiative declares.

    Runs `hook` (this file unless told otherwise) for every variant and tier
    against the real documents in `source`, with no ~/.claude/CLAUDE.md so the
    header is at its longest. Each brief must fit Claude Code's cap, must not
    claim the documents are inlined, and must quote the stage shape and the
    tier section named in blueprint.yml through to their last line. Before
    December 2026 nothing checked the size: the hook sent about 115,000
    characters and every session got a 2,000-character preview. Then checks
    the two host-wide cases: a short pointer beside a current project copy, and
    a note beside an older one. Returns None on pass, else every failure.
    """
    import tempfile

    hook = (hook or Path(__file__)).resolve()
    failures: list[str] = []
    try:
        variant_doc = (source / VARIANT_DOC).read_text(encoding="utf-8")
        tier_doc = (source / TIER_DOC).read_text(encoding="utf-8")
    except Exception as exc:
        return f"cannot read the documents the brief quotes from {source}: {exc}"

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp).resolve()
        home = t / "home"
        home.mkdir()

        def initiative(name: str, yml: str) -> Path:
            root = t / name
            root.mkdir()
            (root / "blueprint.yml").write_text(yml, encoding="utf-8")
            return root

        cases: list[tuple[str, str]] = [(v, tier) for v in VARIANTS for tier in TIERS] + [("", "")]
        for n, (variant, tier) in enumerate(cases):
            case = f"variant {variant}, tier {tier}" if variant else "no variant or tier declared"
            yml = f"variant: {variant}\ntier: {tier}\n" if variant else "name: fixture\n"
            context, problem = _run_hook(hook, initiative(f"initiative-{n}", yml), home, source)
            if context is None:
                failures.append(f"{case}: {problem or 'the hook sent nothing'}")
                continue
            size = _units(context)
            if size > HOOK_CAP:
                failures.append(
                    f"{case}: sends {size:,} characters; Claude Code keeps {HOOK_CAP:,} "
                    "and gives the session a 2,000-character preview of the rest"
                )
                continue
            if "inlined below" in context:
                failures.append(f"{case}: says the documents are inlined below; they are not")
            if "not loaded in this session" not in context:
                failures.append(f"{case}: does not say the methodology is not loaded")
            if not variant:
                continue
            for label, doc, rel, heading in (
                ("stage shape", variant_doc, VARIANT_DOC, variant),
                ("tier section", tier_doc, TIER_DOC, f"Tier {tier} "),
            ):
                want = _doc_section(doc, heading)
                if want is None:
                    failures.append(f"{case}: `{rel}` has no `### {heading.strip()}` section to quote")
                elif want[0] not in context or want[1] not in context:
                    failures.append(f"{case}: the brief does not carry the whole {label} (`{want[0]}`)")

        # Installed host-wide, beside an initiative that runs its own copy.
        wiring = '{"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "python3 .claude/hooks/blueprint-session-start.py"}]}]}}'
        for name, copy_text, want_note in (
            ("a current project copy", hook.read_text(encoding="utf-8"), None),
            ("an older project copy", "# inlines the three documents\n", "**An older copy of this hook also runs"),
        ):
            root = initiative(name.replace(" ", "-"), "variant: greenfield\ntier: 1\n")
            (root / ".claude" / "hooks").mkdir(parents=True)
            (root / ".claude" / "hooks" / "blueprint-session-start.py").write_text(copy_text, encoding="utf-8")
            (root / ".claude" / "settings.json").write_text(wiring, encoding="utf-8")
            context, problem = _run_hook(hook, root, home, source)
            if problem or context is None:
                failures.append(f"host-wide beside {name}: {problem or 'sent nothing, so a session has no brief if the project copy does not run'}")
            elif want_note is None and (not context.startswith(POINTER_TITLE) or _units(context) > 1_000):
                failures.append(f"host-wide beside {name}: sent {_units(context):,} characters, not the short pointer")
            elif want_note is not None and (not context.startswith(BRIEF_TITLE) or want_note not in context):
                failures.append(f"host-wide beside {name}: no brief with a note that the older copy's output is a preview")
            elif _units(context) > HOOK_CAP:
                failures.append(f"host-wide beside {name}: sends {_units(context):,} characters, over the cap")

        # A stage shape too long to send: the brief must leave it out, say so,
        # keep the tier section, and still fit. Nothing in the real documents is
        # this long today, so this is the case that fails if the budget is lost.
        big = t / "oversized-source"
        (big / "docs").mkdir(parents=True)
        (big / "METHODOLOGY.md").write_text("# Methodology\n\n## Overview\n\nText.\n", encoding="utf-8")
        (big / VARIANT_DOC).write_text(
            f"# Variants\n\n## {VARIANT_PARENT}\n\n### Greenfield — build pipeline\n\n"
            + "A stage line that repeats.\n" * 1_500 + "\n## After\n\nText.\n",
            encoding="utf-8",
        )
        (big / TIER_DOC).write_text(
            f"# Tiers\n\n## {TIER_PARENT} (orthogonal to pattern choice)\n\n### Tier 1 — Portal\n\nThe short tier text.\n",
            encoding="utf-8",
        )
        context, problem = _run_hook(hook, initiative("oversized", "variant: greenfield\ntier: 1\n"), home, big)
        if context is None:
            failures.append(f"oversized stage shape: {problem or 'the hook sent nothing'}")
        elif _units(context) > HOOK_CAP:
            failures.append(f"oversized stage shape: sends {_units(context):,} characters, over the cap")
        elif "Left out of this brief" not in context or "stage shape" not in context.split("Left out of this brief", 1)[1]:
            failures.append("oversized stage shape: the brief does not say it left the stage shape out")
        elif "The short tier text." not in context:
            failures.append("oversized stage shape: the tier section was dropped although it fits")
    return "; ".join(failures) or None


def _self_test() -> int:
    """The npm fallback must find the package npm actually installs.

    Lays out a fake global npm root holding a package named by the root
    package.json, stubs `npm root -g` to print it, and resolves with no
    BLUEPRINT_HOME, no methodology_home, and an empty HOME, so the npm candidate
    is the only one that can match. package.json sits three directories above
    this file in the methodology source and in the npm package; an installed
    copy under ~/.claude/hooks/ has none, and the test fails rather than skips.
    Then runs the global-rules cases against that same source.
    """
    import shlex
    import tempfile

    def fail(why: str) -> int:
        print(f"blueprint-session-start self-test: FAIL — {why}")
        return 1

    pkg_json = Path(__file__).resolve().parents[3] / "package.json"
    try:
        name = json.loads(pkg_json.read_text(encoding="utf-8"))["name"]
    except Exception as exc:
        return fail(f"cannot read the package name from {pkg_json}: {exc}")
    if name != NPM_PACKAGE:
        return fail(f"NPM_PACKAGE is {NPM_PACKAGE!r} but package.json names {name!r}")

    saved = {k: os.environ.get(k) for k in ("PATH", "HOME", "BLUEPRINT_HOME")}
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        installed = t / "global" / name
        installed.mkdir(parents=True)
        (installed / "METHODOLOGY.md").write_text("# fixture\n", encoding="utf-8")
        npm = t / "bin" / "npm"
        npm.parent.mkdir()
        npm.write_text(f"#!/bin/sh\necho {shlex.quote(str(t / 'global'))}\n", encoding="utf-8")
        npm.chmod(0o755)
        initiative = t / "initiative"
        initiative.mkdir()
        (initiative / "blueprint.yml").write_text("variant: greenfield\n", encoding="utf-8")
        (t / "home").mkdir()
        try:
            os.environ["PATH"] = f"{npm.parent}{os.pathsep}{saved['PATH'] or ''}"
            os.environ["HOME"] = str(t / "home")
            os.environ.pop("BLUEPRINT_HOME", None)
            got = resolve_blueprint_home(initiative)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        if got != installed.resolve():
            return fail(f"npm fallback resolved {got}, expected {installed.resolve()}")
    failure = _self_test_global_rules(pkg_json.parent)
    if failure:
        return fail(failure)
    failure = _self_test_fits_cap(pkg_json.parent)
    if failure:
        return fail(failure)
    print("blueprint-session-start self-test: PASS")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args in (["--self-test"], ["--selftest"]):
        sys.exit(_self_test())
    if args:
        # Claude Code passes no arguments. A mistyped flag must not fall through
        # to main(), which exits 0 and would pass a test run that tested nothing.
        print(f"blueprint-session-start: unknown arguments {args}; expected none or --self-test", file=sys.stderr)
        sys.exit(2)
    sys.exit(main())
