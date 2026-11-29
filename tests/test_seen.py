"""seen: one identity per source, lookups that read the spool, rows published by pull request.

Hermetic: the correction-log fixture supplies a bare origin and a gh stub.
Run: python3 -m unittest tests/test_seen.py
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import test_correction_log as fixture  # noqa: E402

SCRIPT = Path(os.environ.get("SEEN_SCRIPT") or Path(__file__).parents[1] / "bin/seen")
RECORD = "notes/sources-seen.tsv"  # not the default path, so the `record` setting is exercised
HEADER = "date\turl\ttitle\tverdict\tchanged\tdetail\tby\n"
NO_GH = {"CORRECTION_LOG_GH": "/nonexistent/gh"}  # publishing fails; the row must stay spooled
TALK = "2026-11-29\thttps://www.youtube.com/watch?v=AbCdEfGhIjK\tA Talk About Agent Guardrails\tskip\tnothing; already covered\tnote guardrails-talk\tclaude/t@host\n"


def load_script():
    loader = importlib.machinery.SourceFileLoader("seen_under_test", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class SourceKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key = load_script().source_key

    def test_spellings_of_one_source_share_a_key(self) -> None:
        same = [
            ["https://www.youtube.com/watch?v=AbCdEfGhIjK", "https://youtu.be/AbCdEfGhIjK?si=abc123",
             "https://m.youtube.com/watch?v=AbCdEfGhIjK&t=90s", "youtube.com/embed/AbCdEfGhIjK",
             "https://www.youtube.com/live/AbCdEfGhIjK?feature=share", "https://www.youtube.com/watch?v=AbCdEfGhIjK."],
            ["https://github.com/Acme/Widget", "https://github.com/acme/widget.git",
             "https://github.com/acme/widget/tree/main/docs", "http://www.github.com/acme/widget/issues/12"],
            ["https://x.com/someone/status/2094894089481117731", "https://twitter.com/someone/status/2094894089481117731?s=20&t=x"],
            ["https://blog.example.com/post/agents/", "https://www.blog.example.com/post/agents?utm_source=x&utm_medium=y"],
            ["https://news.ycombinator.com/item?id=41234567", "https://news.ycombinator.com/item?id=41234567&utm_source=z"],
        ]
        for group in same:
            keys = {self.key(u) for u in group}
            self.assertEqual(len(keys), 1, (group, keys))
            self.assertNotIn(None, keys)

    def test_different_sources_keep_different_keys(self) -> None:
        different = [
            "https://www.youtube.com/watch?v=AbCdEfGhIjK", "https://www.youtube.com/watch?v=AbCdEfGhIjL",
            "https://www.youtube.com/playlist?list=PLabc", "https://github.com/acme/widget",
            "https://github.com/acme/widget-two", "https://github.com/orgs/acme", "https://x.com/someone/status/1",
            "https://x.com/someone/status/2", "https://forum.example.com/topic?t=1", "https://forum.example.com/topic?t=2",
            "https://blog.example.com/Post", "https://blog.example.com/post",
        ]
        keys = [self.key(u) for u in different]
        self.assertEqual(len(set(keys)), len(different), keys)

    def test_text_that_is_not_a_link_has_no_key(self) -> None:
        for text in ("guardrails", "https://", "notahost/path", ""):
            self.assertIsNone(self.key(text), text)


class SeenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = fixture.CorrectionLogTests()
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        writer = self.fx.writer
        (writer / RECORD).write_text(HEADER + TALK)
        fixture.git("add", ".", cwd=writer)
        fixture.git("commit", "-m", "add the sources record", cwd=writer)
        fixture.git("push", "origin", "main", cwd=writer)
        fixture.git("pull", "--ff-only", cwd=self.fx.checkout)
        self.spool = self.fx.home / ".local/state/seen/pending.tsv"
        self.config = self.fx.root / "seen.config"
        self.write_config()
        self.env = {k: v for k, v in self.fx.env.items() if not k.startswith(("CODEX_", "CLAUDE"))}
        self.env["SEEN_CONFIG"] = str(self.config)

    def write_config(self, own: tuple[str, ...] = ("github.com/Example-Owner/", "example-owner.dev"),
                     **over: str | None) -> None:
        values = {"repo": str(self.fx.checkout), "record": RECORD, **over}
        lines = [f"{k} = {v}" for k, v in values.items() if v is not None] + [f"own = {o}" for o in own]
        self.config.write_text("\n".join(lines) + "\n")

    def run_seen(self, *args: str, stdin: str = "", **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args], env={**self.env, **env}, input=stdin,
                              capture_output=True, text=True, timeout=120)

    def add(self, env: dict | None = None, **over: str) -> subprocess.CompletedProcess:
        fields = {"url": "https://github.com/acme/widget", "title": "Widget code-search server", "verdict": "open",
                  "changed": "trial named, not run", "detail": "session abc", "date": "2026-11-30", "by": "claude/t@host"}
        fields.update(over)
        return self.run_seen("add", *[x for k, v in fields.items() for x in (f"--{k}", v)], **(env or {}))

    def hook(self, prompt: str, **env: str) -> str:
        done = self.run_seen("hook", stdin=json.dumps({"prompt": prompt, "session_id": "s1"}), **env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"] if done.stdout.strip() else ""

    def spooled(self) -> list[str]:
        return self.spool.read_text().splitlines() if self.spool.exists() else []

    def branches(self) -> list[str]:
        heads = fixture.git("ls-remote", "--heads", str(self.fx.remote), cwd=self.fx.root).splitlines()
        return [h.split("\t")[1].removeprefix("refs/heads/") for h in heads]

    # lookup
    def test_a_link_is_found_in_another_spelling_and_a_miss_exits_1(self) -> None:
        hit = self.run_seen("https://youtu.be/AbCdEfGhIjK?si=share")
        self.assertEqual(hit.returncode, 0, hit.stderr)
        self.assertIn("2026-11-29  skip", hit.stdout)
        self.assertIn("note guardrails-talk", hit.stdout)
        miss = self.run_seen("https://youtu.be/AAAAAAAAAAA")
        self.assertEqual(miss.returncode, 1)
        self.assertIn("not in the log", miss.stdout)

    def test_words_must_all_match_and_tsv_prints_the_row_unchanged(self) -> None:
        self.assertEqual(self.run_seen("guardrails", "agent").returncode, 0)
        self.assertEqual(self.run_seen("guardrails", "kubernetes").returncode, 1)
        self.assertEqual(self.run_seen("--tsv", "guardrails").stdout, TALK)

    def test_a_row_added_here_is_found_here_before_it_is_published(self) -> None:
        self.assertEqual(self.add(env=NO_GH).returncode, 0)
        self.assertEqual(len(self.spooled()), 1)
        hit = self.run_seen("https://github.com/Acme/widget/tree/main")
        self.assertEqual(hit.returncode, 0)
        self.assertIn("trial named, not run", hit.stdout)

    # add
    def test_add_refuses_a_bad_row_and_spools_nothing(self) -> None:
        bad = [{"verdict": "unknown"}, {"verdict": "maybe"}, {"date": "30/11/2026"}, {"url": "widget on github"},
               {"url": "github.com/acme/widget"}, {"title": " \t "}, {"changed": ""}]
        for over in bad:
            done = self.add(**over)
            self.assertEqual(done.returncode, 2, (over, done.stdout, done.stderr))
        self.assertEqual(self.spooled(), [])
        self.assertEqual(self.fx.gh_calls(), [])

    def test_add_publishes_one_row_on_its_own_branch_touching_only_the_record(self) -> None:
        done = self.add(title="Widget\tcode-search\nserver")
        self.assertEqual(done.returncode, 0, done.stderr)
        line = "2026-11-30\thttps://github.com/acme/widget\tWidget code-search server\topen\ttrial named, not run\tsession abc\tclaude/t@host"
        self.assertIn(line, done.stdout)
        mine = [b for b in self.branches() if b.startswith("sources-seen/")]
        self.assertEqual(len(mine), 1, self.branches())
        self.assertFalse([b for b in self.branches() if b.startswith("corrections/")], self.branches())
        fixture.git("fetch", "origin", cwd=self.fx.checkout)
        changed = fixture.git("diff", "--name-only", "origin/main", f"origin/{mine[0]}", cwd=self.fx.checkout)
        self.assertEqual(changed.split(), [RECORD])
        published = fixture.git("show", f"origin/{mine[0]}:{RECORD}", cwd=self.fx.checkout)
        self.assertEqual(published + "\n", HEADER + TALK + line + "\n")
        self.assertTrue(any(c[:2] == ["pr", "create"] for c in self.fx.gh_calls()))
        self.assertFalse((self.fx.home / ".local/state/correction-log/pending.tsv").exists())
        self.assertEqual(fixture.git("status", "--porcelain", cwd=self.fx.checkout), "")

    def test_the_same_row_twice_is_recorded_once_and_a_second_look_is_a_new_row(self) -> None:
        self.assertEqual(self.add().returncode, 0)
        again = self.add()
        self.assertIn("already recorded", again.stdout)
        self.assertEqual(len(self.spooled()), 1)
        self.assertEqual(self.add(date="2026-12-20", verdict="adopt", changed="notes#99").returncode, 0)
        self.assertEqual(len(self.spooled()), 2)
        both = self.run_seen("https://github.com/acme/widget").stdout
        self.assertIn("2026-11-30  open", both)
        self.assertIn("2026-12-20  adopt", both)

    # hook
    def test_hook_shows_the_earlier_row_for_a_link_seen_before(self) -> None:
        context = self.hook("orient to https://youtu.be/AbCdEfGhIjK")
        self.assertIn("Looked at before", context)
        self.assertIn("2026-11-29 skip: A Talk About Agent Guardrails", context)
        self.assertIn("seen add --url", context)
        plain = self.hook("the transcript for https://www.youtube.com/watch?v=AbCdEfGhIjK is in the scratch folder already")
        self.assertIn("Looked at before", plain)  # a known link is reported whatever the prompt says

    def test_hook_reminds_only_when_a_new_outside_link_is_handed_over_to_judge(self) -> None:
        for prompt in ("orient to https://www.youtube.com/watch?v=BBBBBBBBBBB",
                       "https://github.com/someone/new-tool",
                       "anything useful we can adopt from https://example.org/essay ?"):
            context = self.hook(prompt)
            self.assertIn("Not in the sources-seen log", context, prompt)
            self.assertNotIn("Looked at before", context)
        for prompt in ("the build is failing with the error shown at https://example.org/build/123 please fix the import",
                       "evaluate the page at http://localhost:5173/pricing",
                       "review the preview at https://feature-x.my-site.pages.dev/pricing",
                       "orient to the redesign project and its handoff notes",
                       ""):
            self.assertEqual(self.hook(prompt), "", prompt)

    def test_the_own_setting_keeps_the_hook_quiet_about_your_own_links(self) -> None:
        mine = ("orient to https://github.com/example-owner/notes/pull/12",
                "review https://www.Example-Owner.dev/pricing")
        for prompt in mine:
            self.assertEqual(self.hook(prompt), "", prompt)
        self.write_config(own=())
        for prompt in mine:
            self.assertIn("Not in the sources-seen log", self.hook(prompt), prompt)

    def test_an_own_link_that_has_an_earlier_row_still_shows_the_row(self) -> None:
        self.assertEqual(self.add(env=NO_GH, url="https://github.com/example-owner/notes").returncode, 0)
        context = self.hook("orient to https://github.com/Example-Owner/notes/pull/12")
        self.assertIn("Looked at before", context)
        self.assertNotIn("Not in the sources-seen log", context)

    def test_hook_reads_six_links_and_shows_the_last_three_rows_for_one(self) -> None:
        for day in ("01", "02", "03", "04"):
            self.assertEqual(self.add(env=NO_GH, date=f"2026-12-{day}", changed=f"look {day}").returncode, 0)
        context = self.hook("review https://github.com/acme/widget again")
        self.assertNotIn("look 01", context)
        for day in ("02", "03", "04"):
            self.assertIn(f"look {day}", context)
        many = " ".join(f"https://example.org/essay-{n}" for n in range(1, 9))
        context = self.hook("worth reading? " + many)
        self.assertEqual(context.count("Not in the sources-seen log"), 6)
        self.assertIn("essay-6", context)
        self.assertNotIn("essay-7", context)

    def test_hook_reads_the_spool_and_respects_the_off_switch(self) -> None:
        self.assertEqual(self.add(env=NO_GH).returncode, 0)
        self.assertIn("2026-11-30 open", self.hook("review https://github.com/acme/widget again"))
        off = self.fx.home / ".local/state/seen/hook.off"
        off.write_text("")
        self.assertEqual(self.hook("review https://github.com/acme/widget again"), "")

    def test_hook_never_fails_on_input_it_cannot_read(self) -> None:
        for stdin in ("", "not json", "[]", json.dumps({"prompt": 7}), json.dumps({"prompt": "http " + "x" * 30000})):
            done = self.run_seen("hook", stdin=stdin)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), stdin[:20])

    # settings
    def test_with_no_settings_the_spool_is_the_record_and_nothing_is_pushed(self) -> None:
        self.config.unlink()
        done = self.add()
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(len(self.spooled()), 1)
        self.assertEqual(self.run_seen("https://github.com/acme/widget").returncode, 0)
        self.assertEqual(self.run_seen("https://youtu.be/AbCdEfGhIjK").returncode, 1)  # the tracked record is not read
        self.assertIn("2026-11-30 open", self.hook("review https://github.com/acme/widget again"))
        self.assertIn("no record repository is set", self.run_seen("publish").stdout)
        self.assertEqual(self.branches(), ["main"])
        self.assertEqual(self.fx.gh_calls(), [])

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_settings_that_cannot_be_read_are_reported_by_a_lookup_and_never_by_the_hook(self) -> None:
        self.config.chmod(0)  # the temp folder's cleanup can still remove it
        miss = self.run_seen("https://youtu.be/AbCdEfGhIjK")
        self.assertEqual(miss.returncode, 1)
        self.assertIn("cannot read the settings file", miss.stderr)
        self.assertIn("Not in the sources-seen log", self.hook("orient to https://youtu.be/AbCdEfGhIjK"))
        done = self.add()
        self.assertIn("cannot read the settings file", done.stderr)
        self.assertEqual(len(self.spooled()), 1)
        self.assertEqual(self.fx.gh_calls(), [])

    def test_the_repo_variable_overrides_the_settings_file(self) -> None:
        self.write_config(repo=None)
        done = self.add(env={"SEEN_REPO": str(self.fx.checkout)})
        self.assertEqual(done.stderr, "")
        self.assertEqual(len([b for b in self.branches() if b.startswith("sources-seen/")]), 1)

    def test_the_record_defaults_to_sources_seen_tsv_at_the_top_of_the_checkout(self) -> None:
        writer = self.fx.writer
        (writer / "sources-seen.tsv").write_text(HEADER)
        fixture.git("add", ".", cwd=writer)
        fixture.git("commit", "-m", "a record at the default path", cwd=writer)
        fixture.git("push", "origin", "main", cwd=writer)
        fixture.git("pull", "--ff-only", cwd=self.fx.checkout)
        self.write_config(record=None)
        self.assertEqual(self.add().stderr, "")
        mine = [b for b in self.branches() if b.startswith("sources-seen/")]
        fixture.git("fetch", "origin", cwd=self.fx.checkout)
        changed = fixture.git("diff", "--name-only", "origin/main", f"origin/{mine[0]}", cwd=self.fx.checkout)
        self.assertEqual(changed.split(), ["sources-seen.tsv"])
        self.assertEqual(self.run_seen("https://youtu.be/AbCdEfGhIjK").returncode, 1)  # the other file is not read

    def test_the_merge_setting_reaches_the_pull_request(self) -> None:
        self.write_config(merge="rebase")
        self.add()
        self.assertEqual(self.fx.gh_calls()[-1][-2:], ["--auto", "--rebase"])


if __name__ == "__main__":
    unittest.main()
