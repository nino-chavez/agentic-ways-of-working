"""stop-scan: count the messages typed only to move an agent on, from made-up transcripts.

Run: python3 -m unittest tests/test_stop_scan.py
"""
from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "bin/stop-scan"
loader = importlib.machinery.SourceFileLoader("stop_scan", str(SCRIPT))
spec = importlib.util.spec_from_loader("stop_scan", loader)
ss = importlib.util.module_from_spec(spec)
loader.exec_module(ss)

REFUSED = "The call was denied by the Claude Code auto mode classifier. Reason: [Merge Without Review] no approval on record."


def typed(text, ts="2026-10-01T10:00:00Z", kind="human", **extra):
    return {"type": "user", "timestamp": ts, "origin": {"kind": kind}, "message": {"content": text}, **extra}


def agent(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def tool_result(text):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": text}]}}


def tool_call(name, inp, tool_id, ts="2026-10-01T09:59:00Z"):
    block = {"type": "tool_use", "id": tool_id, "name": name, "input": inp}
    return {"type": "assistant", "timestamp": ts, "message": {"content": [block]}}


def wrap_up(tool_id, ask=None, buttons=(), ts="2026-10-01T09:59:00Z"):
    """The desktop app's end-of-turn call: a recap, and a question with buttons when `ask` is given."""
    inp = {"recap": "The change is merged."}
    if ask:
        inp.update(ask=ask, actions=[b if isinstance(b, dict) else {"label": b} for b in buttons])
    return tool_call("mcp__ccd_turn__wrap_up", inp, tool_id, ts)


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.real_root, ss.ROOT = ss.ROOT, str(self.root)

    def tearDown(self):
        ss.ROOT = self.real_root
        self.tmp.cleanup()

    def session(self, records, project="-work-project", name="s1"):
        folder = self.root / project
        folder.mkdir(parents=True, exist_ok=True)
        lines = [r if isinstance(r, str) else json.dumps(r) for r in records]
        (folder / f"{name}.jsonl").write_text("\n".join(lines) + "\n")

    def scan(self, since="2026-10-01", until="2026-10-02"):
        rows, typed_count, _turns = ss.scan(since, until)
        for r in rows:
            r["lever"] = ss.lever(r)
        return rows, typed_count

    def questions(self, since="2026-10-01", until="2026-10-02"):
        turns = ss.scan(since, until)[2]
        return [e for e in turns["endings"] if e["ask"]], turns

    def report(self, *flags):
        out = io.StringIO()
        argv, sys.argv = sys.argv, ["stop-scan", "--since", "2026-10-01", "--until", "2026-10-02", *flags]
        try:
            with contextlib.redirect_stdout(out):
                ss.main()
        finally:
            sys.argv = argv
        return out.getvalue()

    def test_only_messages_a_person_typed_are_counted(self):
        self.session([
            agent("Pushed the branch."),
            typed("merge it"),
            typed("merge it", kind="task-notification"),
            typed("merge it", isMeta=True),
            typed("merge it", isSidechain=True),
            typed("<system-reminder>merge it</system-reminder>"),
            typed("[Request interrupted by user]"),
            "not json at all",
            typed("please rename the helper and update its two callers before the release goes out"),
        ])
        rows, typed_count = self.scan()
        self.assertEqual(typed_count, 2)
        self.assertEqual([r["msg"] for r in rows], ["merge it"])

    def test_a_long_message_is_typed_but_is_not_a_nudge(self):
        long = "continue " + " ".join(["word"] * 30)
        self.session([typed(long), typed("continue")])
        rows, typed_count = self.scan()
        self.assertEqual((len(rows), typed_count), (1, 2))

    def test_twenty_five_words_is_a_nudge_and_twenty_six_is_not(self):
        self.session([typed("continue " + " ".join(["w"] * 24)), typed("continue " + " ".join(["w"] * 25))])
        rows, typed_count = self.scan()
        self.assertEqual(typed_count, 2)
        self.assertEqual([len(r["msg"].split()) for r in rows], [25])

    def test_a_short_message_that_only_starts_with_a_go_ahead_still_counts(self):
        # The header says so: this is a prefix match, not a reading of intent.
        self.session([typed("yes, and change the design"), typed("the design should change, yes")])
        rows, _ = self.scan()
        self.assertEqual([r["msg"] for r in rows], ["yes, and change the design"])

    def test_the_window_is_since_inclusive_and_until_exclusive(self):
        self.session([
            typed("next", ts="2026-09-30T23:59:59Z"),
            typed("next", ts="2026-10-01T00:00:00Z"),
            typed("next", ts="2026-10-01T23:59:59Z"),
            typed("next", ts="2026-10-02T00:00:00Z"),
        ])
        rows, typed_count = self.scan()
        self.assertEqual(typed_count, 2)
        self.assertEqual(sorted(r["ts"] for r in rows), ["2026-10-01T00:00:00Z", "2026-10-01T23:59:59Z"])

    def test_sessions_under_a_temp_folder_are_left_out(self):
        self.session([typed("next", ts="2026-10-01T01:00:00Z")], project="-private-tmp-scratch")
        self.session([typed("next", ts="2026-10-01T02:00:00Z")], project="-private-var-folders-x")
        self.session([typed("next", ts="2026-10-01T03:00:00Z")])
        rows, typed_count = self.scan()
        self.assertEqual(typed_count, 1)
        self.assertEqual([r["ts"] for r in rows], ["2026-10-01T03:00:00Z"])

    def test_intent_reads_the_message(self):
        self.assertEqual(ss.intent("merge it"), "ship")
        self.assertEqual(ss.intent("push it and open a PR"), "ship")
        self.assertEqual(ss.intent("close out the session"), "closeout")
        self.assertEqual(ss.intent("wrap up"), "closeout")
        self.assertEqual(ss.intent("status?"), "status")
        self.assertEqual(ss.intent("keep going"), "continue")

    def test_each_stop_is_sorted_by_the_change_that_would_remove_it(self):
        self.session([
            agent("The change is committed on the branch."), typed("merge it"),
            agent("Merged and deployed."), typed("close out the session"),
            agent("I need the one-time code from your phone to sign in."), typed("next"),
            agent("The build is still running in the background."), typed("continue"),
            agent("Here is the summary of what changed."), typed("keep going"),
        ])
        rows, _ = self.scan()
        self.assertEqual([r["lever"] for r in rows], ["A1 ship", "A2 closeout", "C  gate", "D  wait", "E  other"])

    def test_a_gate_outranks_a_wait_when_the_agent_said_both(self):
        self.session([agent("The build is still running in the background, and I need you to sign in."), typed("next")])
        self.assertEqual(self.scan()[0][0]["lever"], "C  gate")

    def test_only_the_last_400_characters_of_the_agents_text_set_the_bucket(self):
        # 450 filler characters: the whole text is kept, and only its last 400 are read.
        self.session([agent("I need you to sign in. " + "x" * 450), typed("next")])
        self.assertEqual(self.scan()[0][0]["lever"], "E  other")
        self.session([agent("I need you to sign in. " + "x" * 350), typed("next")], name="s2")
        self.assertEqual(sorted(r["lever"] for r in self.scan()[0]), ["C  gate", "E  other"])

    def test_a_refusal_is_read_only_near_the_start_of_a_tool_result(self):
        self.session([agent("Trying."), tool_result("x" * 400 + REFUSED), typed("merge it")])
        row = self.scan()[0][0]
        self.assertEqual((row["before"], row["lever"]), ([], "A1 ship"))

    def test_a_refusal_before_a_ship_request_is_the_classifier_bucket(self):
        self.session([
            agent("Trying the merge."), tool_result(REFUSED), agent("The merge was refused."),
            typed("merge it"),
            agent("Reading the file."), tool_result("file contents"), agent("Read it."),
            typed("merge it", ts="2026-10-01T11:00:00Z"),
        ])
        rows, _ = self.scan()
        self.assertEqual([r["lever"] for r in rows], ["B  classifier", "A1 ship"])
        self.assertEqual(rows[0]["before"], ["Merge Without Review"])

    def test_a_refusal_after_a_ship_request_is_recorded_on_that_request(self):
        self.session([
            agent("Ready to merge."), typed("merge it"),
            agent("Merging."), tool_result(REFUSED),
            typed("next", ts="2026-10-01T11:00:00Z"),
            tool_result(REFUSED),
        ])
        rows, _ = self.scan()
        self.assertEqual(rows[0]["after"], ["Merge Without Review"])
        self.assertEqual(rows[1]["intent"], "continue")
        self.assertEqual(rows[1]["after"], ["Merge Without Review"])
        refused = sum(1 for r in rows if r["intent"] == "ship" and ss.FINISH_REFUSALS & set(r["after"]))
        self.assertEqual(refused, 1)

    def test_a_refusal_after_an_injected_prompt_is_not_credited_to_the_earlier_request(self):
        self.session([
            agent("Ready to merge."), typed("merge it"),
            agent("Merged."),
            typed("a background task finished", kind="task-notification"),
            agent("Acting on the notification."), tool_result(REFUSED),
        ])
        self.session([
            agent("Ready to merge."), typed("merge it"),
            agent("Merged."),
            typed("a later message outside the window", ts="2026-10-05T00:00:00Z"),
            agent("Working."), tool_result(REFUSED),
        ], name="s2")
        rows, _ = self.scan()
        self.assertEqual([r["after"] for r in rows], [[], []])

    def test_a_refusal_with_another_reason_does_not_move_the_bucket(self):
        other = REFUSED.replace("Merge Without Review", "Some Other Reason")
        self.session([agent("Trying."), tool_result(other), typed("merge it")])
        self.assertEqual(self.scan()[0][0]["lever"], "A1 ship")

    def test_the_report_gives_the_share_and_each_bucket(self):
        self.session([
            agent("Committed."), typed("merge it"),
            agent("Done."), typed("please add a test for the empty case and run the suite"),
        ])
        out = io.StringIO()
        argv, sys.argv = sys.argv, ["stop-scan", "--since", "2026-10-01", "--until", "2026-10-02"]
        try:
            with contextlib.redirect_stdout(out):
                ss.main()
        finally:
            sys.argv = argv
        text = out.getvalue()
        self.assertIn("nudges 1 of 2 typed messages (50%), 2026-10-01 to 2026-10-02", text)
        self.assertIn("   1  A1 ship", text)
        self.assertIn("classifier refusals right after an explicit ship request: 0", text)

    def test_the_report_lists_every_bucket_the_common_phrases_and_samples(self):
        self.session([
            agent("Committed."), typed("merge it"),
            agent("Committed again."), typed("Merge it!"),
            agent("Merged."), typed("close out the session"),
            agent("Trying."), tool_result(REFUSED), typed("merge it", ts="2026-10-01T12:00:00Z"),
            agent("I need the one-time code."), typed("next"),
            agent("Still running in the background."), typed("continue"),
            agent("A summary."), typed("keep going"),
        ])
        out = io.StringIO()
        argv, sys.argv = sys.argv, ["stop-scan", "--since", "2026-10-01", "--until", "2026-10-02", "--samples", "1"]
        try:
            with contextlib.redirect_stdout(out):
                ss.main()
        finally:
            sys.argv = argv
        text = out.getvalue()
        self.assertIn("nudges 7 of 7 typed messages (100%)", text)
        for line in ("   2  A1 ship", "   1  A2 closeout", "   1  B  classifier", "   1  C  gate", "   1  D  wait", "   1  E  other"):
            self.assertIn(line, text)
        self.assertIn("most common: 'merge it' 3", text)
        for name in ("A1 ship", "A2 closeout", "B  classifier", "C  gate", "D  wait", "E  other"):
            self.assertIn(f"== {name}", text)
        self.assertIn("agent ended: 'I need the one-time code.'", text)

    def test_no_typed_messages_reports_no_share(self):
        out = io.StringIO()
        argv, sys.argv = sys.argv, ["stop-scan", "--since", "2026-10-01", "--until", "2026-10-02"]
        try:
            with contextlib.redirect_stdout(out):
                ss.main()
        finally:
            sys.argv = argv
        self.assertIn("nudges 0 of 0 typed messages (n/a)", out.getvalue())
        self.assertIn("questions at the end of a turn: none found", out.getvalue())

    def test_a_question_is_sorted_by_its_wording_and_its_buttons(self):
        kind = ss.ask_kind
        self.assertEqual(kind("Build the next part?", ["yes, build it", "not now"]), "offer")
        self.assertEqual(kind("Look into the slow query?", ["yes, look", "leave it"]), "offer")
        self.assertEqual(kind("Which layout should I build?", ["the grid", "the list"]), "choice")
        self.assertEqual(kind("Trim the draft?", ["yes, trim it", "i'll edit first"]), "choice")
        self.assertEqual(kind("Send the note to the team?", ["send it", "not now"]), "gate")
        self.assertEqual(kind("Run the test again for about $10?", ["yes, run it", "not now"]), "gate")
        self.assertEqual(kind("Redeploy the worker?", ["yes, redeploy", "not now"]), "gate")
        self.assertEqual(kind("Run the post-commit review?", ["yes, run it", "not now"]), "offer")
        self.assertEqual(kind("Tell me when the tablet is unlocked?", ["it's unlocked now"]), "gate")

    def test_a_turn_that_ended_on_a_recap_alone_is_not_a_question(self):
        self.session([
            wrap_up("t1"),
            wrap_up("t2", "Build the next part?", ["Yes, build it", "Not now"]),
        ])
        asks, turns = self.questions()
        self.assertEqual(len(turns["endings"]), 2)
        self.assertEqual([(e["ask"], e["kind"], e["buttons"]) for e in asks],
                         [("Build the next part?", "offer", ["yes, build it", "not now"])])

    def test_the_answer_is_the_next_message_a_person_typed(self):
        ask = ("Build the next part?", ["Yes, build it", "Not now"])
        self.session([
            wrap_up("t1", *ask), typed("Yes, build it."),
            wrap_up("t2", *ask), typed("not now"),
            wrap_up("t3", *ask), typed("build it but skip the cache"),
            wrap_up("t4", *ask), typed("yes, build it", kind="task-notification"),
            wrap_up("t5", *ask),
            wrap_up("t6"), typed("yes, build it"),
        ])
        asks, _ = self.questions()
        self.assertEqual([e["answer"] for e in asks], ["first button", "another button", "typed reply", "no reply", "no reply"])

    def test_buttons_can_arrive_as_text_and_an_app_action_has_no_label(self):
        self.session([
            tool_call("mcp__ccd_turn__wrap_up", {"recap": "Done.", "ask": "Which one?", "actions": '[{"label": "The grid"}, {"label": "The list"}]'}, "t1"),
            typed("the list"),
            wrap_up("t2", "Merge it?", [{"action": "merge"}, "Not yet"]),
        ])
        asks, _ = self.questions()
        self.assertEqual([(e["kind"], e["answer"]) for e in asks], [("choice", "another button"), ("offer", "no reply")])
        self.assertEqual(asks[1]["buttons"], ["merge", "not yet"])

    def test_a_forked_session_does_not_count_its_copied_history_again(self):
        first = [
            wrap_up("t1", "Build the next part?", ["Yes, build it", "Not now"]),
            typed("merge it", uuid="u1"),
        ]
        self.session(first[:1], name="original")
        self.session(first + [typed("keep going", uuid="u2")], name="fork")
        rows, typed_count = self.scan()
        asks, turns = self.questions()
        self.assertEqual(typed_count, 2)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(turns["endings"]), 1)
        # The answer was typed only in the fork, and it still reaches the one question.
        self.assertEqual(asks[0]["answer"], "typed reply")
        self.session(first, name="fork-2")
        self.assertEqual(self.scan()[1], 2)

    def test_a_question_outside_the_window_is_left_out(self):
        self.session([
            wrap_up("t1", "Build the next part?", ["Yes", "Not now"], ts="2026-09-30T23:59:59Z"),
            wrap_up("t2", "Build the next part?", ["Yes", "Not now"], ts="2026-10-01T00:00:00Z"),
            wrap_up("t3", "Build the next part?", ["Yes", "Not now"], ts="2026-10-02T00:00:00Z"),
        ])
        self.assertEqual(len(self.questions()[0]), 1)

    def test_only_cards_the_agent_proposed_unasked_are_counted(self):
        self.session([
            tool_call("mcp__ccd_session__start_session", {"initiation": "own_initiative", "title": "Tidy the cache"}, "c1"),
            tool_call("mcp__ccd_session__start_session", {"initiation": "user_asked", "title": "Run the audit"}, "c2"),
            tool_call("mcp__ccd_session__start_session", {"initiation": "own_initiative", "title": "Later"}, "c3", ts="2026-10-03T10:00:00Z"),
        ])
        self.session([tool_call("mcp__ccd_session__start_session", {"initiation": "own_initiative", "title": "Tidy the cache"}, "c1")], name="fork")
        self.assertEqual(self.questions()[1]["cards"], 1)

    def test_a_tool_call_whose_input_is_not_a_dictionary_is_skipped(self):
        self.session([
            tool_call("mcp__ccd_session__start_session", "own_initiative", "c1"),
            tool_call("mcp__ccd_turn__wrap_up", "Build the next part?", "t1"),
            wrap_up("t2", "Build the next part?", ["Yes", "Not now"]),
        ])
        asks, turns = self.questions()
        self.assertEqual((len(asks), len(turns["endings"]), turns["cards"]), (1, 2, 0))

    def test_when_two_copies_answer_differently_the_first_file_by_name_wins(self):
        ask = wrap_up("t1", "Build the next part?", ["Yes", "Not now"])
        self.session([ask, typed("not now", uuid="u2")], name="b-fork")
        self.session([ask, typed("yes", uuid="u1")], name="a-original")
        self.assertEqual(self.questions()[0][0]["answer"], "first button")

    def test_the_report_counts_questions_by_kind_and_answer(self):
        self.session([
            wrap_up("t1"),
            wrap_up("t2", "Build the next part?", ["Yes, build it", "Not now"]), typed("yes, build it"),
            wrap_up("t3", "Look into the slow query?", ["Yes, look", "Leave it"]),
            wrap_up("t4", "Send the note to the team?", ["Send it", "Not now"]), typed("not now"),
            tool_call("mcp__ccd_session__start_session", {"initiation": "own_initiative"}, "c1"),
        ])
        text = self.report("--samples", "1")
        self.assertIn("questions at the end of a turn: 3 of 4 turns that ended with a recap (75%)", text)
        cells = {line.split()[0]: line.split()[1:] for line in text.splitlines() if line.split()[:1] and line.split()[0] in ss.KINDS}
        self.assertEqual(cells, {"gate": ["1", "0", "1", "0", "0"], "choice": ["0", "0", "0", "0", "0"], "offer": ["2", "1", "0", "0", "1"]})
        self.assertIn("New task cards proposed without being asked: 1", text)
        self.assertIn("== question: offer", text)
        self.assertIn("'Send the note to the team?'  buttons ['send it', 'not now']  -> another button", text)


if __name__ == "__main__":
    unittest.main()
