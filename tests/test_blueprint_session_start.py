"""blueprint-session-start: what the hook sends must reach the session whole.

Claude Code keeps at most 10,000 characters of a hook's additionalContext and
replaces anything longer with a 2,000-character preview. Until December 2026
this hook sent a Blueprint project's three methodology documents whole, about
115,000 characters, so no session received them.

Hermetic: the methodology source and the project are written into a temporary
folder, and HOME points there, so nothing on the machine running the tests is
read.
Run: python3 -m unittest tests/test_blueprint_session_start.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HOOK = Path(os.environ.get("BLUEPRINT_SESSION_START_HOOK") or Path(__file__).parents[1] / "hooks/blueprint-session-start.py")
CAP = 10_000  # code.claude.com/docs/en/hooks, "Hook output"

STAGE_SHAPE = "### Research — strategy pipeline\n\nThe research stages, in order.\n"
TIER = "### Tier 1 — Portal\n\nWhat a tier 1 project carries.\n"


def units(text: str) -> int:
    """Length as Claude Code, a JavaScript program, counts it."""
    return len(text.encode("utf-16-le")) // 2


class StartBrief(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "home").mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def source(self, stage_shape: str = STAGE_SHAPE, filler: int = 0) -> Path:
        """A methodology source. `filler` pads each document, in characters."""
        src = self.root / "methodology"
        (src / "docs").mkdir(parents=True, exist_ok=True)
        pad = "A paragraph of methodology text.\n" * (filler // 33)
        (src / "METHODOLOGY.md").write_text(f"# Methodology\n\n## Overview\n\n{pad}", encoding="utf-8")
        (src / "docs/variant-selection.md").write_text(
            f"# Variants\n\n## Decision tree\n\n{pad}\n## Stage shapes per variant\n\n"
            f"### Greenfield — build pipeline\n\nThe build stages.\n\n{stage_shape}\n## Cross-references\n\nText.\n",
            encoding="utf-8",
        )
        (src / "docs/portal-and-tier-ladder.md").write_text(
            f"# Portal and tiers\n\n## Why this exists\n\n{pad}\n## The tier ladder (orthogonal to pattern choice)\n\n"
            f"### Tier 0 — Idea\n\nNo portal yet.\n\n{TIER}",
            encoding="utf-8",
        )
        return src

    def project(self, name: str = "project", yml: str = "variant: research\ntier: 1\n") -> Path:
        root = self.root / name
        root.mkdir()
        (root / "blueprint.yml").write_text(yml, encoding="utf-8")
        return root

    def send(self, cwd: Path, source: Path) -> str | None:
        """What the hook sends for a session started in `cwd`; None for nothing."""
        run = subprocess.run(
            [sys.executable, str(HOOK)],
            input=json.dumps({"cwd": str(cwd)}),
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "HOME": str(self.root / "home"), "BLUEPRINT_HOME": str(source)},
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        if not run.stdout.strip():
            return None
        return json.loads(run.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_long_documents_still_arrive_whole(self) -> None:
        sent = self.send(self.project(), self.source(filler=40_000))
        self.assertIsNotNone(sent)
        self.assertLessEqual(units(sent), CAP, "Claude Code would cut this to a 2,000-character preview")
        self.assertNotIn("inlined below", sent)
        self.assertIn("not loaded in this session", sent)

    def test_quotes_the_sections_the_project_declares(self) -> None:
        sent = self.send(self.project(), self.source(filler=40_000))
        self.assertIn(STAGE_SHAPE.strip(), sent)
        self.assertIn(TIER.strip(), sent)
        self.assertNotIn("### Greenfield", sent)
        self.assertNotIn("### Tier 0", sent)

    def test_leaves_out_a_section_too_long_to_send_and_says_so(self) -> None:
        long_shape = "### Research — strategy pipeline\n\n" + "A stage line that repeats.\n" * 1_500
        sent = self.send(self.project(), self.source(stage_shape=long_shape))
        self.assertLessEqual(units(sent), CAP)
        self.assertIn("Left out of this brief", sent)
        self.assertIn(TIER.strip(), sent)

    def test_silent_outside_a_blueprint_project(self) -> None:
        plain = self.root / "plain"
        plain.mkdir()
        self.assertIsNone(self.send(plain, self.source()))

    def test_one_brief_when_the_project_runs_its_own_current_copy(self) -> None:
        project = self.project()
        (project / ".claude/hooks").mkdir(parents=True)
        (project / ".claude/hooks/blueprint-session-start.py").write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
        (project / ".claude/settings.json").write_text(
            '{"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "python3 .claude/hooks/blueprint-session-start.py"}]}]}}',
            encoding="utf-8",
        )
        sent = self.send(project, self.source(filler=40_000))
        self.assertIsNotNone(sent, "silence leaves the session with nothing if the project copy does not run")
        self.assertLess(units(sent), 1_000)
        self.assertNotIn(STAGE_SHAPE.strip(), sent)


if __name__ == "__main__":
    unittest.main()
