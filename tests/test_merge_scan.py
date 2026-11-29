"""merge-scan: sort agent PRs by whether a person touched them, without calling GitHub.

Run: python3 -m unittest tests/test_merge_scan.py
"""
from __future__ import annotations

import datetime as dt
import importlib.machinery
import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).parents[1] / "bin/merge-scan"
loader = importlib.machinery.SourceFileLoader("merge_scan", str(SCRIPT))
spec = importlib.util.spec_from_loader("merge_scan", loader)
ms = importlib.util.module_from_spec(spec)
loader.exec_module(ms)

CLAUDE = "docs: tidy\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def actor(login, kind="User"):
    return {"__typename": kind, "login": login}


def pr(state="MERGED", author="dev", merged_by="dev", branch="fix/x", body="", commits=(CLAUDE,),
       reviews=(), comments=(), threads=(), number=1):
    """reviews: (login, kind, state, body); comments: (login, kind, body); threads: lists of comments."""
    return {
        "url": f"https://github.com/o/r/pull/{number}", "title": "t", "state": state, "createdAt": "2026-10-01T00:00:00Z",
        "headRefName": branch, "body": body, "repository": {"nameWithOwner": "o/r"},
        "author": actor(author), "mergedBy": actor(merged_by) if merged_by else None,
        "commits": {"totalCount": len(commits), "nodes": [{"commit": {"messageBody": c}} for c in commits]},
        "reviews": {"totalCount": len(reviews), "nodes": [{"author": actor(a, k), "state": s, "body": b} for a, k, s, b in reviews]},
        "comments": {"totalCount": len(comments), "nodes": [{"author": actor(a, k), "body": b} for a, k, b in comments]},
        "reviewThreads": {"totalCount": len(threads), "nodes": [
            {"comments": {"totalCount": len(t), "nodes": [{"author": actor(a, k), "body": b} for a, k, b in t]}} for t in threads]},
    }


class ClassifyTests(unittest.TestCase):
    def test_agent_chatter_with_the_review_bot_is_not_a_human_touch(self):
        p = pr(reviews=[("codex", "Bot", "COMMENTED", "nit"), ("dev", "User", "COMMENTED", "")],
               comments=[("dev", "User", "@codex review"), ("codex", "Bot", "LGTM")],
               threads=[[("codex", "Bot", "rename this"), ("dev", "User", "Fixed in 0a1b2c3.")]])
        self.assertEqual(ms.classify(p), ("merged without a human", []))
        self.assertEqual(ms.classify(p, strict=True)[0], "needed a human")
        summon_with_note = pr(comments=[("dev", "User", "@codex review — 4d5e6f7 adds the step, addressing the P2 on line 188.")])
        self.assertEqual(ms.classify(summon_with_note)[0], "merged without a human")
        self.assertEqual(ms.classify(pr(comments=[("dev", "User", "@alice can you check")]))[1], ["comment"])

    def test_a_persons_review_comment_or_thread_counts(self):
        self.assertEqual(ms.classify(pr(reviews=[("dev", "User", "APPROVED", "ok")])), ("needed a human", ["review approved"]))
        self.assertEqual(ms.classify(pr(comments=[("dev", "User", "this reads wrong, redo the table")]))[1], ["comment"])
        self.assertEqual(ms.classify(pr(threads=[[("dev", "User", "why this?"), ("dev", "User", "Fixed in abc1234")]]))[1], ["thread"])

    def test_merge_by_another_account_closed_and_open(self):
        self.assertEqual(ms.classify(pr(merged_by="alice")), ("needed a human", ["merged by alice"]))
        by_bot = pr(merged_by="cursor")
        by_bot["mergedBy"]["__typename"] = "Bot"
        self.assertEqual(ms.classify(by_bot), ("merged without a human", []))
        self.assertEqual(ms.classify(pr(state="CLOSED", merged_by=None)), ("needed a human", ["closed without merge"]))
        self.assertEqual(ms.classify(pr(state="OPEN", merged_by=None)), ("still open", []))

    def test_markers_bots_and_tool_prs(self):
        self.assertEqual(ms.marker(pr()), "claude")
        self.assertEqual(ms.marker(pr(commits=["plain"], body="…\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)")), "claude")
        self.assertEqual(ms.marker(pr(commits=["plain"], branch="codex/ship-a")), "codex")
        self.assertEqual(ms.marker(pr(commits=["x\n\nCo-authored-by: Cursor <cursor@cursor.com>"])), "cursor")
        self.assertIsNone(ms.marker(pr(commits=["plain"])))
        self.assertFalse(ms.human(actor("dependabot", "Bot")))
        self.assertFalse(ms.human(actor("github-actions[bot]")))
        self.assertTrue(ms.TOOL_PR.search(ms.text_of(pr(commits=["plain"], body="Rows `correction-log` spooled on this Mac"))))

    def test_partial_read_is_flagged(self):
        p = pr(comments=[("codex", "Bot", "x")])
        p["comments"]["totalCount"] = 50
        self.assertTrue(ms.partial(p))
        self.assertFalse(ms.partial(pr()))
        deep = pr(threads=[[("codex", "Bot", "nit"), ("dev", "User", "Fixed in abc1234")]])
        deep["reviewThreads"]["nodes"][0]["comments"]["totalCount"] = 9
        self.assertTrue(ms.partial(deep))

    def test_days_means_calendar_days_ending_on_until(self):
        self.assertEqual(ms.window(None, "2026-10-21", 30), (dt.date(2026, 9, 22), dt.date(2026, 10, 21), 30))
        self.assertEqual(ms.window("2026-09-21", "2026-10-21", 30)[2], 31)
        with self.assertRaises(SystemExit):
            ms.window("2026-10-22", "2026-10-21", 30)


class GqlTests(unittest.TestCase):
    def test_transient_server_errors_are_retried(self):
        calls = []

        class Proc:
            def __init__(self, code, out, err):
                self.returncode, self.stdout, self.stderr = code, out, err

        def fake_run(cmd, **kw):
            calls.append(cmd)
            if len(calls) < 3:
                return Proc(1, "", "gh: HTTP 502")
            return Proc(0, '{"data": {"viewer": {"login": "dev"}}}', "")

        real_run, real_sleep = ms.subprocess.run, ms.time.sleep
        ms.subprocess.run, ms.time.sleep = fake_run, lambda s: None
        try:
            self.assertEqual(ms.gql("{ viewer { login } }", {}), {"viewer": {"login": "dev"}})
            self.assertEqual(len(calls), 3)
            with self.assertRaises(SystemExit):
                calls.clear()
                ms.gql("{ viewer { login } }", {}, tries=2)
        finally:
            ms.subprocess.run, ms.time.sleep = real_run, real_sleep


class SearchTests(unittest.TestCase):
    def test_window_splits_when_github_caps_the_result(self):
        asked = []

        def run(query, variables):
            q = variables["q"]
            asked.append(q)
            if "2026-10-01..2026-10-30" in q:
                return {"search": {"issueCount": 1500, "pageInfo": {"hasNextPage": True, "endCursor": "c"}, "nodes": [{"url": "full"}]}}
            return {"search": {"issueCount": 2, "pageInfo": {"hasNextPage": False, "endCursor": None},
                               "nodes": [{"url": q.split("created:")[1]}, {}]}}

        got = list(ms.search("dev", dt.date(2026, 10, 1), dt.date(2026, 10, 30), run))
        self.assertEqual(got, [{"url": "2026-10-01..2026-10-15"}, {"url": "2026-10-16..2026-10-30"}])
        self.assertEqual(len(asked), 3)


def merged(number, title="t", body="", commits=(CLAUDE,), merged_at="2026-10-01T00:00:00Z", merge_sha=None, state="MERGED"):
    p = pr(number=number, body=body, commits=commits, state=state)
    p.update(number=number, title=title, mergedAt=merged_at, mergeCommit={"oid": merge_sha} if merge_sha else None)
    return p

class LaterTests(unittest.TestCase):
    def test_revert_button_pr_marks_the_earlier_pr(self):
        a = merged(10, merged_at="2026-10-01T00:00:00Z")
        b = merged(11, title='Revert "t"', body="Reverts o/r#10\n\nbroke the build", merged_at="2026-10-02T00:00:00Z")
        self.assertEqual(dict(ms.later([a, b])), {a["url"]: [("revert", b["url"])]})

    def test_revert_commit_line_matches_a_merge_sha_prefix(self):
        a = merged(10, merge_sha="abcdef1234567890", merged_at="2026-10-01T00:00:00Z")
        b = merged(12, commits=("This reverts commit abcdef1.",), merged_at="2026-10-03T00:00:00Z")
        self.assertEqual(dict(ms.later([a, b])), {a["url"]: [("revert", b["url"])]})

    def test_fix_forward_needs_a_fix_word_on_the_same_line(self):
        a = merged(10, merged_at="2026-10-01T00:00:00Z")
        fix = merged(13, title="fix: restore header dropped in #10", merged_at="2026-10-04T00:00:00Z")
        mention = merged(14, body="Follow-up to #10.\n\nAdds docs.", merged_at="2026-10-05T00:00:00Z")
        self.assertEqual(dict(ms.later([a, fix, mention])), {a["url"]: [("fix-forward", fix["url"])]})

    def test_agent_revert_titles_and_short_shas_count(self):
        a = merged(566, merge_sha="a1b2c3d400000000", merged_at="2026-11-16T01:00:00Z")
        restored = merged(564, merged_at="2026-11-15T00:00:00Z")
        b = merged(567, title="revert(pages): return the old page",
                   body="Reverts #566.\n\nWith this revert, the page is the #564 file again.",
                   commits=("This reverts a1b2c3d4 (PR #566).",), merged_at="2026-11-16T02:00:00Z")
        self.assertEqual(dict(ms.later([restored, a, b])), {a["url"]: [("revert", b["url"])]})

    def test_repo_short_names_resolve_to_that_repo(self):
        here, there = merged(6), merged(6)
        there["repository"] = {"nameWithOwner": "o/other"}
        there["url"] = "https://github.com/o/other/pull/6"
        here["mergedAt"] = there["mergedAt"] = "2026-10-01T00:00:00Z"
        b = merged(9, title="revert: withdraw the change", body="- Reverts other#6 and other #6.", merged_at="2026-10-02T00:00:00Z")
        c = merged(10, body="The badge was fixed in other #6 and deployed.", merged_at="2026-10-03T00:00:00Z")
        got = dict(ms.later([here, there, b, c]))
        self.assertEqual(got, {there["url"]: [("revert", b["url"]), ("fix-forward", c["url"])]})  # never o/r#6

    def test_unmerged_or_earlier_prs_do_not_count(self):
        a = merged(10, merged_at="2026-10-05T00:00:00Z")
        closed = merged(11, title='Revert "t"', body="Reverts o/r#10", state="CLOSED", merged_at=None)
        earlier = merged(12, title="fix #10", merged_at="2026-10-01T00:00:00Z")
        self_ref = merged(15, title="fix #15 itself", merged_at="2026-10-06T00:00:00Z")
        self.assertEqual(dict(ms.later([a, closed, earlier, self_ref])), {})

if __name__ == "__main__":
    unittest.main()
