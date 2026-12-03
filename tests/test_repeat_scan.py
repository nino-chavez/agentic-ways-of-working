"""repeat-scan: count repeated requests and commands from made-up transcripts.

Run: python3 -m unittest tests/test_repeat_scan.py
"""
from __future__ import annotations

import contextlib
import csv
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "bin/repeat-scan"
DATA = ROOT / "tools/repeat-scan"
loader = importlib.machinery.SourceFileLoader("repeat_scan", str(SCRIPT))
spec = importlib.util.spec_from_loader("repeat_scan", loader)
rs = importlib.util.module_from_spec(spec)
loader.exec_module(rs)

# Built at run time, so no key-shaped string sits in the repository.
FAKE_KEY = "sk-" + "a1B2" * 8
FAKE_PAT = "ghp_" + "Z9y8" * 6
FAKE_PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\nabc\n-----END " + "RSA PRIVATE KEY-----"


def typed(text, ts, uuid, kind="human", **extra):
    return {"type": "user", "timestamp": ts, "uuid": uuid, "origin": {"kind": kind}, "message": {"content": text}, **extra}


def agent(text, ts):
    return {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": text}]}}


def bash(command, ts, tool_id):
    block = {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": command}}
    return {"type": "assistant", "timestamp": ts, "message": {"content": [block]}}


def tool_result(text):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": text}]}}


def codex_user(text, ts, msg_id=None):
    payload = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
    if msg_id:
        payload["id"] = msg_id
    return {"type": "response_item", "timestamp": ts, "payload": payload}


def compress(path):
    packed = path.with_name(path.name + ".zst")
    try:
        from compression import zstd
        packed.write_bytes(zstd.compress(path.read_bytes()))
    except ImportError:
        subprocess.run(["zstd", "-q", "-f", "-o", str(packed), str(path)], check=True, stdin=subprocess.DEVNULL, timeout=30)
    stamp = path.stat().st_mtime
    os.utime(packed, (stamp, stamp))
    return packed


CAN_COMPRESS = bool(rs.zstd_reader()) if hasattr(rs, "zstd_reader") else bool(shutil.which("zstd"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.claude = self.root / "claude"
        self.codex = self.root / "codex"
        (self.claude / "proj").mkdir(parents=True)
        self.codex.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, records, root=None):
        path = (root or self.claude / "proj") / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def pack(self, path):
        """Compress a transcript the way Codex does: same name plus .zst, same modified time, the plain file gone."""
        packed = compress(path)
        path.unlink()
        return packed

    def scan(self, since="2026-10-01", until="2026-12-01", any_origin=False, patterns=None):
        tally = rs.Tally(rs.load_patterns(patterns or DATA / "patterns.txt"))
        rs.scan_claude(str(self.claude), tally, since, until, any_origin)
        rs.scan_codex([str(self.codex)], tally, since, until, any_origin)
        return tally

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rs.main(["--claude-root", str(self.claude), "--codex-root", str(self.codex),
                     "--since", "2026-10-01", "--until", "2026-12-01", "--min", "1", *args])
        return out.getvalue()


class TypedTests(Base):
    def test_planted_request_is_counted_in_its_family(self):
        self.write("a.jsonl", [agent("Done. The PR is open.", "2026-10-02T10:00:00Z"), typed("merge it", "2026-10-02T10:04:00Z", "u1")])
        t = self.scan()
        self.assertEqual(t.typed["ship"]["runs"], 1)
        self.assertEqual(t.typed["ship"]["waits"], [4.0])

    def test_machine_messages_are_not_typed(self):
        self.write("a.jsonl", [
            typed("merge it", "2026-10-02T10:00:00Z", "u1", kind="system"),
            typed("<task-notification>merge it</task-notification>", "2026-10-02T10:01:00Z", "u2"),
            typed("[Request interrupted by user]", "2026-10-02T10:02:00Z", "u3"),
            typed("merge it", "2026-10-02T10:03:00Z", "u4", isMeta=True),
            typed("merge it", "2026-10-02T10:04:00Z", "u5", isSidechain=True),
            tool_result("merge it"),
        ])
        self.assertEqual(self.scan().typed_total, 0)

    def test_any_origin_counts_unmarked_messages(self):
        rec = typed("merge it", "2026-10-02T10:00:00Z", "u1")
        del rec["origin"]
        self.write("a.jsonl", [rec])
        self.assertEqual(self.scan().typed_total, 0)
        self.assertEqual(self.scan(any_origin=True).typed["ship"]["runs"], 1)

    def test_forked_session_copy_counts_once(self):
        rec = typed("close out the session", "2026-10-02T10:00:00Z", "same-id")
        self.write("a.jsonl", [rec])
        self.write("b.jsonl", [rec])
        self.assertEqual(self.scan().typed["closeout"]["runs"], 1)

    def test_window_bounds(self):
        self.write("a.jsonl", [
            typed("merge it", "2026-09-30T23:59:00Z", "u1"),
            typed("merge it", "2026-10-01T00:00:00Z", "u2"),
            typed("merge it", "2026-12-01T00:00:00Z", "u3"),
        ])
        self.assertEqual(self.scan().typed["ship"]["runs"], 1)

    def test_first_match_wins_and_word_limit_applies(self):
        self.write("a.jsonl", [
            typed("clean up and then merge", "2026-10-02T10:00:00Z", "u1"),
            typed("merge " + "word " * 30, "2026-10-02T10:01:00Z", "u2"),
        ])
        t = self.scan()
        self.assertEqual(t.typed["cleanup"]["runs"], 1)
        self.assertNotIn("ship", t.typed)
        self.assertEqual(t.typed_unmatched, 1)

    def test_long_paste_is_left_out(self):
        self.write("a.jsonl", [typed("merge " * 400, "2026-10-02T10:00:00Z", "u1")])
        t = self.scan()
        self.assertEqual((t.typed_total, t.long), (0, 1))

    def test_unmatched_opener_is_listed(self):
        self.write("a.jsonl", [typed(f"bump the homebrew formula to {i}", f"2026-10-02T10:0{i}:00Z", f"u{i}") for i in range(3)])
        t = self.scan()
        self.assertEqual(t.openers["bump the homebrew"]["runs"], 3)

    def test_codex_message_counts_once_per_id(self):
        self.write("r1.jsonl", [{"type": "session_meta", "payload": {"session_id": "s1"}}, codex_user("what's next", "2026-10-03T09:00:00Z", "m1")], self.codex)
        self.write("r2.jsonl", [{"type": "session_meta", "payload": {"session_id": "s1"}}, codex_user("what's next", "2026-10-03T09:00:00Z", "m1"),
                                codex_user("<environment_context>x</environment_context>", "2026-10-03T09:01:00Z", "m2")], self.codex)
        t = self.scan()
        self.assertEqual(t.typed["whats_next"]["runs"], 1)
        self.assertEqual(t.harness["codex"], 1)


class CommandTests(Base):
    def test_planted_command_is_counted(self):
        self.write("a.jsonl", [bash("gh pr merge 12 --merge && git worktree remove .worktrees/x", "2026-10-02T10:00:00Z", "t1")])
        t = self.scan()
        self.assertEqual(t.cmd["pr_merge"]["runs"], 1)
        self.assertEqual(t.cmd["worktree_remove"]["runs"], 1)
        self.assertEqual(t.cmd_total, 1)

    def test_copied_tool_call_counts_once(self):
        rec = bash("sleep 30", "2026-10-02T10:00:00Z", "t1")
        self.write("a.jsonl", [rec])
        self.write("sub/agents/b.jsonl", [rec])
        self.assertEqual(self.scan().cmd["sleep_wait"]["runs"], 1)

    def test_unmatched_shape_skips_plumbing_and_heredoc_bodies(self):
        self.write("a.jsonl", [bash("cd /x && FOO=1 magick in.png out.png | head -3\ncat <<'E'\nterraform apply\nE", "2026-10-02T10:00:00Z", "t1"),
                               bash("git -C /repo show HEAD", "2026-10-02T10:01:00Z", "t2")])
        t = self.scan()
        self.assertEqual(sorted(t.shapes), ["git show", "magick"])

    def test_codex_command_is_matched_but_not_shaped(self):
        call = {"type": "response_item", "timestamp": "2026-10-02T10:00:00Z",
                "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "c1", "input": "await sh('gh pr create --fill'); frobnicate()"}}
        self.write("r.jsonl", [call], self.codex)
        t = self.scan()
        self.assertEqual(t.cmd["pr_create"]["runs"], 1)
        self.assertEqual(dict(t.shapes), {})

    def test_codex_file_edit_is_not_a_command(self):
        patch = {"type": "response_item", "timestamp": "2026-10-02T10:00:00Z",
                 "payload": {"type": "custom_tool_call", "name": "apply_patch", "call_id": "p1",
                             "input": "*** Begin Patch\n+Run `npm install` then pytest\n*** End Patch"}}
        self.write("r.jsonl", [patch], self.codex)
        t = self.scan()
        self.assertEqual((t.cmd_total, dict(t.cmd)), (0, {}))
        self.assertEqual(t.codex_other_tools["apply_patch"], 1)
        self.assertIn("not counted as commands: apply_patch 1", self.run_main())

    def test_codex_shell_command_tool_is_counted(self):
        call = {"type": "response_item", "timestamp": "2026-10-02T10:00:00Z",
                "payload": {"type": "function_call", "name": "shell_command", "call_id": "s1",
                            "arguments": json.dumps({"command": "gh pr merge 7 --merge"})}}
        self.write("r.jsonl", [call], self.codex)
        self.assertEqual(self.scan().cmd["pr_merge"]["runs"], 1)

    def test_codex_logged_commands_replace_their_wrapper(self):
        wrapper = {"type": "response_item", "timestamp": "2026-10-02T10:00:00Z",
                   "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "c1", "input": "await sh('gh pr create --fill')"}}
        ran = {"type": "event_msg", "timestamp": "2026-10-02T10:00:05Z",
               "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "id": "x1", "command": ["/bin/zsh", "-lc", "gh pr create --fill && terraform plan"]}}}
        self.write("r.jsonl", [wrapper, ran], self.codex)
        t = self.scan()
        self.assertEqual((t.cmd["pr_create"]["runs"], t.cmd_total), (1, 1))
        unmatched = {"type": "event_msg", "timestamp": "2026-10-02T10:01:00Z",
                     "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "id": "x2", "command": ["/bin/zsh", "-lc", "terraform plan"]}}}
        self.write("r2.jsonl", [unmatched], self.codex)
        self.assertEqual(list(self.scan().shapes), ["terraform plan"])

    def test_codex_context_parts_are_taken_off(self):
        rec = codex_user("ignored", "2026-10-03T09:00:00Z", "m9")
        rec["payload"]["content"] = [{"type": "input_text", "text": "<environment_context>cwd</environment_context>"},
                                     {"type": "input_text", "text": "merge it"}]
        self.write("r.jsonl", [rec], self.codex)
        self.assertEqual(self.scan().typed["ship"]["runs"], 1)


@unittest.skipUnless(CAN_COMPRESS, "needs Python 3.14 or newer, or the zstd command")
class CompressedCodexTests(Base):
    """Codex turns a rollout into .jsonl.zst about a week after its last write. Skipping those loses most of the history."""

    NAME = "2026/10/02/rollout-2026-10-02T10-00-00-01a00000-0000-7000-8000-000000000001.jsonl"

    def records(self):
        ran = {"type": "event_msg", "timestamp": "2026-10-02T10:00:05Z",
               "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "id": "x1", "command": ["/bin/zsh", "-lc", "gh pr merge 7 --merge"]}}}
        # No message ids: the reader must not lean on them to count a session once.
        return [{"type": "session_meta", "payload": {"id": "s1", "source": "vscode"}}, codex_user("merge it", "2026-10-02T10:00:00Z"), ran]

    def counts(self, **kw):
        t = self.scan(**kw)
        return t.typed["ship"]["runs"], t.harness["codex"], t.cmd["pr_merge"]["runs"]

    def test_a_compressed_transcript_is_counted(self):
        self.pack(self.write(self.NAME, self.records(), self.codex))
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_both_forms_of_one_session_count_once(self):
        compress(self.write(self.NAME, self.records(), self.codex))
        self.assertEqual(self.counts(), (1, 1, 1))
        self.assertEqual(len(rs.codex_files([str(self.codex)])), 1)

    def test_the_plain_file_wins_when_both_forms_exist(self):
        path = self.write(self.NAME, self.records(), self.codex)
        compress(path)  # the older copy; the session was then resumed in the plain file
        self.write(self.NAME, self.records() + [codex_user("merge it", "2026-10-03T10:00:00Z")], self.codex)
        self.assertEqual(self.counts(), (2, 2, 1))

    def test_one_session_in_two_folders_counts_once(self):
        archived = self.root / "archived"
        self.pack(self.write(self.NAME, self.records(), self.codex))
        plain = self.write(Path(self.NAME).name, self.records(), archived)
        self.assertEqual(rs.codex_files([str(self.codex), str(archived)]), [(str(archived), str(plain))])

    def test_a_file_holding_only_the_first_line_never_hides_the_archived_one(self):
        archived = self.root / "archived"
        stub = self.write(self.NAME, self.records()[:1], self.codex)
        full = self.write(Path(self.NAME).name, self.records(), archived)
        for form in (Path, self.pack):
            path = form(full)
            for roots in ([str(self.codex), str(archived)], [str(archived), str(self.codex)]):
                with self.subTest(path=path.name, first=Path(roots[0]).name):
                    self.assertEqual(rs.codex_files(roots), [(str(archived), str(path))])
        with mock.patch.object(rs, "zstd_reader", return_value=None):  # the gap must be reported, not read as an empty session
            self.assertEqual(rs.codex_files([str(self.codex), str(archived)]), [(str(archived), str(path))])
        path.unlink()
        self.assertEqual(rs.codex_files([str(self.codex), str(archived)]), [(str(self.codex), str(stub))])

    def test_a_transcript_compressed_after_the_listing_is_still_read(self):
        path = self.write(self.NAME, self.records(), self.codex)
        listed = rs.codex_files([str(self.codex)])
        self.pack(path)
        with mock.patch.object(rs, "codex_files", return_value=listed):
            self.assertEqual(self.counts(), (1, 1, 1))

    def test_the_zstd_command_reads_the_same_lines(self):
        command = shutil.which("zstd")
        if not command:
            self.skipTest("no zstd command")
        path = self.write(self.NAME, self.records(), self.codex)
        plain = list(rs.transcript_lines(str(path)))
        packed = str(self.pack(path))
        with mock.patch.object(rs, "zstd_reader", return_value=command):
            self.assertEqual(list(rs.transcript_lines(packed)), plain)
            lines = rs.transcript_lines(packed)
            self.assertEqual(next(lines), plain[0])
            lines.close()  # stopping early must not raise or leave the command running

    def test_no_decompressor_says_how_many_were_skipped(self):
        self.pack(self.write(self.NAME, self.records(), self.codex))
        self.write("plain.jsonl", [codex_user("merge it", "2026-10-04T10:00:00Z")], self.codex)
        with mock.patch.object(rs, "zstd_reader", return_value=None):
            report = self.run_main()
        self.assertIn("codex 1)", report)
        self.assertIn("1 of 1 compressed Codex transcripts", report)
        self.assertIn("no zstd", report)

    def test_a_damaged_file_is_reported_and_the_rest_is_counted(self):
        bad = self.pack(self.write(self.NAME, self.records() * 400, self.codex))
        bad.write_bytes(bad.read_bytes()[:40])
        self.write("plain.jsonl", [codex_user("merge it", "2026-10-04T10:00:00Z", "m2")], self.codex)
        readers = [rs.zstd_reader()] + [c for c in [shutil.which("zstd")] if c]
        for reader in readers:
            with self.subTest(reader=str(reader)), mock.patch.object(rs, "zstd_reader", return_value=reader):
                self.assertIn("1 of 1 compressed Codex transcripts", self.run_main())

    def test_a_readable_run_prints_no_warning(self):
        self.pack(self.write(self.NAME, self.records(), self.codex))
        self.assertNotIn("NOT COUNTED", self.run_main())

    def test_a_key_in_a_compressed_transcript_never_reaches_the_report(self):
        self.pack(self.write(self.NAME, [codex_user("merge it " + FAKE_PAT, "2026-10-02T10:00:00Z")], self.codex))
        out = self.run_main("--samples", "5")
        self.assertIn("merge it [redacted]", out)
        self.assertNotIn(FAKE_PAT, out)

    def test_a_file_last_written_before_the_window_is_not_opened(self):
        path = self.write(self.NAME, self.records(), self.codex)
        os.utime(path, (0, 0))
        with mock.patch.object(rs, "transcript_lines", side_effect=AssertionError("opened")):
            self.scan()


class CodexOriginTests(Base):
    def write_from(self, source):
        meta = {"type": "session_meta", "payload": {"id": "s1", "source": source}}
        parent = {"type": "session_meta", "payload": {"id": "s0", "source": "vscode"}}  # a fork carries its parent's record too
        self.write("r.jsonl", [meta, parent, codex_user("merge it", "2026-10-02T10:00:00Z", "m1")], self.codex)

    def test_a_scripted_run_or_subagent_is_not_typed_by_a_person(self):
        for source in ("exec", {"subagent": "review"}):
            with self.subTest(source=source):
                self.write_from(source)
                self.assertEqual(self.scan().typed_total, 0)
                self.assertEqual(self.scan(any_origin=True).typed["ship"]["runs"], 1)

    def test_the_app_and_the_terminal_are(self):
        for source in ("vscode", "cli"):
            with self.subTest(source=source):
                self.write_from(source)
                self.assertEqual(self.scan().typed["ship"]["runs"], 1)


class SafetyTests(Base):
    def test_key_shapes_never_reach_the_report_samples_or_csv(self):
        self.write("a.jsonl", [
            typed(f"deploy with token {FAKE_PAT} please", "2026-10-02T10:00:00Z", "u1"),
            typed(f"{FAKE_KEY} is the key use it", "2026-10-02T10:01:00Z", "u2"),
            typed(f"{FAKE_KEY} is the key use it", "2026-10-02T10:02:00Z", "u3"),
            bash(f"curl -H 'Authorization: Bearer {FAKE_KEY}' https://example.test && OPENAI_API_KEY={FAKE_KEY} gh pr merge 3", "2026-10-02T10:03:00Z", "t1"),
        ])
        out_csv = self.root / "w.csv"
        text = self.run_main("--samples", "5", "--csv", str(out_csv)) + out_csv.read_text()
        self.assertIn("ship", text)
        self.assertIn(rs.REDACTED, text)
        for secret in (FAKE_KEY, FAKE_PAT, FAKE_KEY[:12], FAKE_PAT[:12]):
            self.assertNotIn(secret, text)
        self.assertEqual(dict(self.scan().openers), {})

    def test_redact_covers_common_shapes(self):
        shapes = [FAKE_KEY, FAKE_PAT, "AKIA" + "Q7" * 8, "password: " + "hunter" + "2222",
                  FAKE_PEM, "x" + "9f" * 20]
        for s in shapes:
            self.assertNotIn(s, rs.redact(f"before {s} after"), s[:6])

    def test_plain_words_survive_redaction(self):
        msg = "merge the pull request and close out the session"
        self.assertEqual(rs.redact(msg), msg)


class ReportTests(Base):
    def test_rate_and_worksheet_row(self):
        self.write("a.jsonl", [typed("merge it", f"2026-10-0{d}T10:00:00Z", f"u{d}") for d in range(1, 7)])
        out_csv = self.root / "w.csv"
        text = self.run_main("--csv", str(out_csv))
        with out_csv.open() as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(list(rows[0]), rs.COLUMNS)
        self.assertEqual((rows[0]["family"], rows[0]["runs_in_window"], rows[0]["runs_per_year"]), ("ship", "6", "36"))
        self.assertEqual(rows[0]["minutes_saved_per_run"], "")
        self.assertIn("61 days", text)

    def test_empty_folders_report_zero(self):
        self.assertIn("typed messages 0", self.run_main())

    def test_bad_pattern_line_stops_the_run(self):
        bad = self.root / "p.txt"
        bad.write_text("typed ship notanumber merge\n")
        with self.assertRaises(SystemExit):
            rs.load_patterns(bad)

    def test_a_missing_patterns_file_says_how_to_pass_one(self):
        with self.assertRaises(SystemExit) as stop:
            rs.load_patterns(self.root / "absent.txt")
        self.assertIn("--patterns", str(stop.exception))

    def test_the_default_patterns_are_found_through_a_link(self):
        # The installer links bin/repeat-scan into another folder; the default must follow the link.
        link = self.root / "linked-repeat-scan"
        link.symlink_to(SCRIPT)
        empty = self.root / "none"
        empty.mkdir()
        p = subprocess.run([sys.executable, str(link), "--claude-root", str(empty), "--no-codex"],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("typed messages 0", p.stdout)

    def test_worksheet_template_matches_the_columns(self):
        header = (DATA / "worksheet.csv").read_text().splitlines()[0].split(",")
        self.assertEqual(header, rs.COLUMNS)


if __name__ == "__main__":
    unittest.main()
