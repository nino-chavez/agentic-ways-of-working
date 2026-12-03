"""token-audit: count only unchanged, same-range Read results as redundant."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


AUDIT = Path(__file__).parents[1] / "tools/token-audit.py"


def read_use(tool_id, path="notes.txt", offset=None, limit=None, agent_id=None, sidechain=False):
    inp = {"file_path": path}
    if offset is not None:
        inp["offset"] = offset
    if limit is not None:
        inp["limit"] = limit
    rec = {"type": "assistant", "sessionId": "session", "message": {"content": [
        {"type": "tool_use", "id": tool_id, "name": "Read", "input": inp}]}}
    if agent_id:
        rec["agentId"] = agent_id
    if sidechain:
        rec["isSidechain"] = True
    return rec


def read_result(tool_id, content, agent_id=None, sidechain=False, failed=False):
    rec = {"type": "user", "sessionId": "session", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": content}]}}
    if agent_id:
        rec["agentId"] = agent_id
    if sidechain:
        rec["isSidechain"] = True
    if failed:
        rec["message"]["content"][0]["is_error"] = True
    return rec


class TokenAuditTests(unittest.TestCase):
    def run_audit(self, records):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            (project / "session.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")
            result = subprocess.run(
                [sys.executable, str(AUDIT), "--projects-dir", tmp, "--days", "9999"],
                capture_output=True, text=True, check=True)
        return result.stdout

    def test_only_identical_same_range_result_is_redundant(self):
        out = self.run_audit([
            read_use("one"), read_result("one", "first version"),
            read_use("two"), read_result("two", "changed version"),
            read_use("three"), read_result("three", "changed version"),
        ])
        self.assertIn("repeat reads of a path: 2", out)
        self.assertIn("redundant re-reads: 1", out)

    def test_changed_content_and_different_ranges_are_not_redundant(self):
        out = self.run_audit([
            read_use("one", offset=1, limit=5), read_result("one", "one"),
            read_use("two", offset=10, limit=5), read_result("two", "one"),
            read_use("three", offset=1, limit=5), read_result("three", "two"),
        ])
        self.assertIn("redundant re-reads: 0", out)

    def test_sidechain_read_is_a_fresh_context(self):
        out = self.run_audit([
            read_use("one", agent_id="parent"), read_result("one", "same", agent_id="parent"),
            read_use("two", agent_id="child"), read_result("two", "same", agent_id="child"),
        ])
        self.assertIn("redundant re-reads: 0", out)

    def test_sidechain_flag_also_starts_a_fresh_context(self):
        out = self.run_audit([
            read_use("one"), read_result("one", "same"),
            read_use("two", sidechain=True), read_result("two", "same", sidechain=True),
        ])
        self.assertIn("redundant re-reads: 0", out)

    def test_unchanged_stub_is_reported_separately(self):
        out = self.run_audit([
            read_use("one"), read_result("one", "same"),
            read_use("two"), read_result("two", "Wasted call — file unchanged since your last Read. Refer to that earlier tool_result instead."),
        ])
        self.assertIn("redundant re-reads: 0", out)
        self.assertIn("unchanged-result stubs: 1", out)

    def test_image_source_data_is_used_for_the_result_hash(self):
        image = [{"type": "image", "source": {"data": "image-bytes"}, "alt": "first"}]
        changed_metadata = [{"type": "image", "source": {"data": "image-bytes"}, "alt": "second"}]
        out = self.run_audit([
            read_use("one"), read_result("one", image),
            read_use("two"), read_result("two", changed_metadata),
        ])
        self.assertIn("redundant re-reads: 1", out)

    def test_input_cost_uses_the_split_cache_write_prices(self):
        usage = {"type": "assistant", "sessionId": "session", "message": {
            "model": "test", "usage": {"input_tokens": 100, "cache_read_input_tokens": 20,
            "cache_creation": {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 10}},
            "content": []}}
        out = self.run_audit([usage])
        self.assertIn("134.5  (output excluded", out)

    def test_one_api_call_logged_on_several_lines_counts_once(self):
        def line(call):
            return {"type": "assistant", "sessionId": "session", "message": {
                "id": call, "model": "m", "content": [],
                "usage": {"input_tokens": 100, "cache_read_input_tokens": 1000, "output_tokens": 7}}}
        out = self.run_audit([line("a"), line("a"), line("a"), line("b")])
        self.assertRegex(out, r"input_tokens +200\n")
        self.assertRegex(out, r"output_tokens +14\n")
        self.assertRegex(out, r"REPLAY MULTIPLIER +10\.0x")
        self.assertRegex(out, r"INPUT COST MULTIPLIER +2\.0x")


if __name__ == "__main__":
    unittest.main()
