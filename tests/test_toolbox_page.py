"""toolbox-page: one page built from rules files, routing notes and installed tools.

Hermetic: every source is a file written into a temporary folder, and HOME
points there, so nothing on the machine running the tests is read.
Run: python3 -m unittest tests/test_toolbox_page.py
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(os.environ.get("TOOLBOX_PAGE_SCRIPT") or Path(__file__).parents[1] / "bin/toolbox-page")


def load_script():
    loader = importlib.machinery.SourceFileLoader("toolbox_page_under_test", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


tp = load_script()

ROUTING = """## Routing

Hand-kept notes.

**Waiting for something**

| The job | Reach for |
|---|---|
| Wait for a port to open | `waitfor port 3000` |

| Wait for a log line | `waitfor log app.log ready`; never a `sleep` loop \\| really |

Use one wait per condition.

**Reading a secret**

```
Is it one value?
└─ Yes ... with-secret
```

- Read with `with-secret`.
- Write with the vendor tool.
"""

RULES = """# Working style

Intro paragraph that belongs to no rule.

## Default to action

Take the obvious next step. Ask only for a real choice.

### Finish line

Reaching it is part of the task.

## Secrets

- Secrets live in a vault, never in a file. Use the CLI.

```
## Not a heading
```
"""


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.root / "home")
        (self.root / "home").mkdir()

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home
        self.tmp.cleanup()

    def write(self, rel, text, mode=0o644):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        path.chmod(mode)
        return path

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = tp.main([str(a) for a in argv])
        return code, out.getvalue(), err.getvalue()


class Routing(Fixture):
    def test_bold_line_starts_a_group_and_blocks_stay_inside_it(self):
        model = tp.parse_routing(self.write("routing.md", ROUTING))
        self.assertEqual([g["title"] for g in model["groups"]],
                         ["Waiting for something", "Reading a secret"])
        kinds = [b["kind"] for b in model["groups"][1]["blocks"]]
        self.assertEqual(kinds, ["code", "list"])
        self.assertEqual(len(model["groups"][1]["blocks"][1]["items"]), 2)

    def test_blank_line_inside_a_table_does_not_turn_a_row_into_a_header(self):
        model = tp.parse_routing(self.write("routing.md", ROUTING))
        tables = [b for b in model["groups"][0]["blocks"] if b["kind"] == "table"]
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0]["head"], ["The job", "Reach for"])
        self.assertEqual([r[0] for r in tables[0]["rows"]],
                         ["Wait for a port to open", "Wait for a log line"])

    def test_escaped_pipe_stays_in_its_cell(self):
        model = tp.parse_routing(self.write("routing.md", ROUTING))
        row = model["groups"][0]["blocks"][0]["rows"][1]
        self.assertEqual(len(row), 2)
        self.assertIn("| really", row[1])

    def test_bold_line_inside_a_fence_is_not_a_group(self):
        text = "**One**\n\n```\n**Not a group**\n```\n"
        model = tp.parse_routing(self.write("r.md", text))
        self.assertEqual([g["title"] for g in model["groups"]], ["One"])


class Rules(Fixture):
    def test_one_rule_per_second_level_heading_with_its_first_sentence(self):
        rules = tp.parse_rules(self.write("rules.md", RULES))
        self.assertEqual([r["title"] for r in rules], ["Default to action", "Secrets"])
        self.assertEqual(rules[0]["gist"], "Take the obvious next step.")
        self.assertEqual(rules[0]["subs"], ["Finish line"])
        self.assertEqual(rules[1]["gist"], "Secrets live in a vault, never in a file.")

    def test_text_under_a_subheading_never_replaces_the_rule_gist(self):
        text = "## Rule\n\n### Sub\n\nSub text first.\n"
        rules = tp.parse_rules(self.write("r.md", text))
        self.assertEqual(rules[0]["subs"], ["Sub"])
        self.assertEqual(rules[0]["gist"], "Sub text first.")
        text = "## Rule\n\nRule text.\n\n### Sub\n\nSub text.\n"
        self.assertEqual(tp.parse_rules(self.write("r2.md", text))[0]["gist"], "Rule text.")

    def test_doc_row_is_title_and_first_sentence(self):
        doc = tp.parse_doc(self.write("design.md", "---\nx: 1\n---\n# Design\n\nBar is set by audience. More.\n"))
        self.assertEqual((doc["name"], doc["title"], doc["desc"]),
                         ("design.md", "Design", "Bar is set by audience."))


class DocRows(Fixture):
    def test_a_quoted_note_is_not_the_description(self):
        text = "# Secrets\n\n> **Owner split.** The short rule lives elsewhere.\n> More note.\n\nHow secrets are stored and named. Detail.\n"
        self.assertEqual(tp.parse_doc(self.write("s.md", text))["desc"], "How secrets are stored and named.")

    def test_status_lines_are_not_the_description(self):
        text = "# Standard\n\n**Status:** Canonical  \n**Version:** 1.2  \n**Owner:** Someone\n\n## Decision\n\nGit is the source of truth. More.\n"
        self.assertEqual(tp.parse_doc(self.write("c.md", text))["desc"], "Git is the source of truth.")

    def test_a_sentence_that_opens_in_bold_is_still_prose(self):
        text = "# Layout\n\n**Work must benefit both machines.** Rules go in their owner.\n"
        self.assertEqual(tp.parse_doc(self.write("l.md", text))["desc"], "**Work must benefit both machines.** Rules go in their owner.")


class Inventory(Fixture):
    def test_helper_description_comes_from_comment_or_docstring_without_its_name(self):
        self.write("bin/waitfor", "#!/bin/bash\n# waitfor — condition poller\necho hi\n", 0o755)
        self.write("bin/scan", '#!/usr/bin/env python3\n"""scan: counts repeats.\n\nMore.\n"""\n', 0o755)
        self.write("bin/late", '#!/usr/bin/env python3\nimport os\nx = 1\n# a comment deep in the file\n', 0o755)
        rows = {r["name"]: r["desc"] for r in tp.scan_scripts(self.root / "bin", need_exec=True)}
        self.assertEqual(rows["waitfor"], "Condition poller")
        self.assertEqual(rows["scan"], "Counts repeats.")
        self.assertEqual(rows["late"], "")

    def test_helpers_skip_binaries_and_files_that_cannot_run(self):
        self.write("bin/tool", "#!/bin/sh\n# does a thing\n", 0o755)
        self.write("bin/blob", b"\x7fELF\x00\x00\x01binary", 0o755)
        self.write("bin/notes.txt", "# not runnable\n", 0o644)
        names = [r["name"] for r in tp.scan_scripts(self.root / "bin", need_exec=True)]
        self.assertEqual(names, ["tool"])

    def test_hooks_skip_their_tests(self):
        self.write("hooks/guard.py", '"""Guard: denies a thing."""\n')
        self.write("hooks/test_guard.py", '"""tests"""\n')
        self.write("hooks/guard.test.py", '"""tests"""\n')
        names = [r["name"] for r in tp.scan_scripts(self.root / "hooks", need_exec=False)]
        self.assertEqual(names, ["guard.py"])

    def test_skill_and_command_descriptions_come_from_frontmatter(self):
        self.write("skills/orient/SKILL.md", "---\nname: orient\ndescription: >\n  Orient a session\n  at task start.\n---\n# Orient\n")
        self.write("skills/bare/SKILL.md", "# Bare\n\nNo frontmatter here.\n")
        self.write("skills/empty/readme.txt", "not a skill")
        self.write("commands/toolbox.md", "---\ndescription: Show the toolbox\n---\nbody\n")
        skills = {r["name"]: r["desc"] for r in tp.scan_skills(self.root / "skills")}
        self.assertEqual(skills, {"orient": "Orient a session at task start.",
                                  "bare": "No frontmatter here."})
        self.assertEqual(tp.scan_commands(self.root / "commands"),
                         [{"name": "/toolbox", "desc": "Show the toolbox"}])

    def test_hook_events_name_the_event_and_never_carry_the_command(self):
        settings = self.write("settings.json", json.dumps({"hooks": {
            "PreToolUse": [{"matcher": "Bash", "hooks": [
                {"type": "command", "command": "API_TOKEN=hunter2 python3 ~/.claude/hooks/guard.py --flag"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/guard.py"}]}],
        }, "env": {"SECRET_VALUE": "hunter2"}}))
        self.write("hooks/guard.py", '"""Guard: denies a thing."""\n')
        self.write("hooks/idle.py", '"""Idle: never registered."""\n')
        code, out, _ = self.run_cli("--hooks", self.root / "hooks", "--settings", settings)
        self.assertEqual(code, 0)
        self.assertIn("PreToolUse(Bash)", out)
        self.assertIn(">Stop<", out)
        self.assertIn("not registered", out)
        self.assertNotIn("hunter2", out)
        self.assertNotIn("API_TOKEN", out)
        self.assertNotIn("SECRET_VALUE", out)


class Page(Fixture):
    def sources(self):
        self.write("bin/waitfor", "#!/bin/bash\n# waitfor — wait for <port> & more\n", 0o755)
        return ["--routing", self.write("routing.md", ROUTING),
                "--rules", self.write("rules.md", RULES),
                "--helpers", self.root / "bin"]

    def test_html_page_holds_every_part_and_loads_nothing_from_the_network(self):
        code, out, _ = self.run_cli(*self.sources(), "--title", "My setup", "--stamp", "fixed")
        self.assertEqual(code, 0)
        for text in ("<title>My setup</title>", "Waiting for something", "Reading a secret",
                     "Default to action", "<code>waitfor</code>", "fixed"):
            self.assertIn(text, out)
        self.assertNotIn("src=", out)
        self.assertNotIn("<link", out)
        self.assertNotIn("@import", out)

    def test_source_text_is_escaped_and_only_web_links_become_links(self):
        self.write("bin/x", "#!/bin/sh\n# x — <script>alert(1)</script> [go](javascript:alert(1)) [ok](https://example.com/a)\n", 0o755)
        code, out, _ = self.run_cli("--helpers", self.root / "bin")
        self.assertNotIn("<script>alert(1)", out)
        self.assertIn("&lt;script&gt;alert(1)", out)
        self.assertNotIn('href="javascript', out)
        self.assertIn('href="https://example.com/a"', out)

    def test_code_spans_are_escaped_too(self):
        self.write("bin/y", "#!/bin/sh\n# y — pass `<b>bold</b>` through\n", 0o755)
        out = self.run_cli("--helpers", self.root / "bin")[1]
        self.assertIn("<code>&lt;b&gt;bold&lt;/b&gt;</code>", out)

    def test_markdown_output_is_the_same_on_every_run_and_carries_no_date(self):
        args = self.sources() + ["--format", "md"]
        first = self.run_cli(*args)[1]
        second = self.run_cli(*args)[1]
        self.assertEqual(first, second)
        self.assertIn("## By job", first)
        self.assertIn("| Default to action | Take the obvious next step. | `rules.md` |", first)
        self.assertIn("| `waitfor` | Wait for <port> & more |", first)
        self.assertNotRegex(first, r"20\d\d-\d\d-\d\d")

    def test_output_file_picks_its_format_from_the_name_and_is_replaced_whole(self):
        target = self.root / "out/toolbox.md"
        target.parent.mkdir()
        target.write_text("old")
        code, out, err = self.run_cli(*self.sources(), "-o", target)
        self.assertEqual((code, out), (0, ""))
        self.assertTrue(target.read_text().startswith("# Toolbox\n"))
        self.assertIn("1 helpers", err)
        self.assertEqual([p.name for p in target.parent.iterdir()], ["toolbox.md"])

    def test_two_routing_files_stay_two_blocks_in_markdown(self):
        one = self.write("one.md", "**First**\n\n| Job | Use |\n|---|---|\n| a | `x` |")
        two = self.write("two.md", "**Second**\n\n| Job | Use |\n|---|---|\n| b | `y` |\n")
        code, out, _ = self.run_cli("--routing", one, "--routing", two, "--format", "md")
        self.assertIn("| a | `x` |\n\n**Second**\n", out)
        html_page = self.run_cli("--routing", one, "--routing", two)[1]
        self.assertIn("job-first", html_page)
        self.assertIn("job-second", html_page)

    def test_a_missing_source_is_skipped(self):
        code, out, _ = self.run_cli("--routing", self.root / "nope.md", "--rules", self.root / "nope2.md",
                                    "--helpers", self.root / "nowhere", "--format", "md")
        self.assertEqual(code, 0)
        self.assertNotIn("## Helpers", out)

    def test_named_folders_replace_the_usual_places(self):
        home = Path(os.environ["HOME"])
        (home / ".local/bin").mkdir(parents=True)
        mine = home / ".local/bin/private-helper"
        mine.write_text("#!/bin/sh\n# private helper\n")
        mine.chmod(0o755)
        self.write("bin/shared", "#!/bin/sh\n# shared helper\n", 0o755)
        named = self.run_cli("--helpers", self.root / "bin", "--format", "md")[1]
        self.assertIn("`shared`", named)
        self.assertNotIn("private-helper", named)
        skill = home / ".claude/skills/private-skill/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\ndescription: private skill\n---\n")
        named = self.run_cli("--helpers", self.root / "bin", "--format", "md")[1]
        self.assertNotIn("private-skill", named)
        usual = self.run_cli("--format", "md")[1]
        self.assertIn("`private-helper`", usual)


REPO = Path(__file__).parents[1]
# The page this repository publishes about itself. To refresh it, run from the
# repository root:  bin/toolbox-page <these arguments>
OWN_PAGE = ["--title", "What is in this repository", "--rules", "principles/working-style.md",
            "--skills", "skills", "--commands", "commands", "--hooks", "hooks",
            "--helpers", "bin", "-o", "docs/toolbox.md"]


class OwnPage(unittest.TestCase):
    def test_the_committed_page_matches_the_files_it_describes(self):
        if "TOOLBOX_PAGE_SCRIPT" in os.environ:
            self.skipTest("checks the repository's own script")
        here = os.getcwd()
        os.chdir(REPO)
        try:
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                tp.main(OWN_PAGE[:-2] + ["--format", "md"])
        finally:
            os.chdir(here)
        committed = (REPO / "docs/toolbox.md").read_text(encoding="utf-8")
        self.assertEqual(out.getvalue(), committed,
                         "docs/toolbox.md is out of date. From the repository root run: "
                         "bin/toolbox-page " + " ".join(OWN_PAGE))

    def test_without_a_settings_file_hooks_carry_no_event_column(self):
        committed = (REPO / "docs/toolbox.md").read_text(encoding="utf-8")
        self.assertNotIn("not registered", committed)


if __name__ == "__main__":
    unittest.main()
