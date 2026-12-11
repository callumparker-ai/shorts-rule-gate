"""Run: python -m unittest -v   (no API key needed: the Claude check is replaced by a fake)."""
import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import rule_gate as G

HERE = Path(__file__).resolve().parent
TODAY = dt.date(2026, 12, 11)
GOOD = json.loads((HERE / "examples" / "good_clip.json").read_text(encoding="utf-8"))
CUT_OFF = json.loads((HERE / "examples" / "cut_off_clip.json").read_text(encoding="utf-8"))
POSTED = json.loads((HERE / "examples" / "posted.json").read_text(encoding="utf-8"))


def yes(_):
    return {"complete": True, "why": "situation then lesson"}


def no(_):
    return {"complete": False, "why": "the lesson is never stated"}


class RuleGateTest(unittest.TestCase):
    def check(self, clip, ai=yes, posted=POSTED):
        return G.check(clip, posted=posted, ai=ai, today=TODAY)

    def test_good_clip_passes(self):
        self.assertEqual(self.check(GOOD), [])

    def test_cut_off_ending_is_held(self):
        self.assertEqual(self.check(CUT_OFF)[0][0], "ENDING")

    def test_too_long(self):
        clip = dict(GOOD, duration=45)
        self.assertEqual(self.check(clip)[0][0], "LENGTH")

    def test_stale_clip(self):
        clip = dict(GOOD, recorded="2026-11-20")
        self.assertEqual(self.check(clip)[0][0], "ORDER")

    def test_hook_must_be_spoken_first(self):
        clip = dict(GOOD, hook="Three charting mistakes beginners make")
        self.assertEqual(self.check(clip)[0][0], "FIRST_SECOND")

    def test_long_silence(self):
        clip = copy.deepcopy(GOOD)
        for w in clip["words"][10:]:
            w["start"] += 3
            w["end"] += 3
        clip["duration"] += 3
        rule, why = self.check(clip)[0]
        self.assertEqual(rule, "SPEECH")
        self.assertIn("silence", why)

    def test_repeat_of_a_posted_clip(self):
        posted = [{"title": "Earlier post", "posted": "2026-12-05", "transcript": G.said(GOOD)}]
        self.assertEqual(self.check(GOOD, posted=posted)[0][0], "FRESH")

    def test_old_posts_do_not_count_as_repeats(self):
        posted = [{"title": "Months ago", "posted": "2026-06-01", "transcript": G.said(GOOD)}]
        self.assertEqual(self.check(GOOD, posted=posted), [])

    def test_ai_check_runs_last_and_only_if_the_free_checks_pass(self):
        calls = []

        def counting_ai(text):
            calls.append(text)
            return no(text)

        self.assertEqual(self.check(CUT_OFF, ai=counting_ai)[0][0], "ENDING")
        self.assertEqual(calls, [])                     # never paid for a clip that was already failing
        self.assertEqual(self.check(GOOD, ai=counting_ai)[0][0], "CONTENT")
        self.assertEqual(len(calls), 1)

    def test_approval_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            G.QUEUE = Path(tmp) / "approvals.jsonl"
            G.add_to_queue(GOOD)
            G.add_to_queue(GOOD)                          # adding twice keeps one entry
            self.assertEqual(len(G.queue_rows()), 1)
            self.assertTrue(G.approve(GOOD["key"]))
            self.assertFalse(G.approve(GOOD["key"]))     # already approved
            self.assertEqual(G.queue_rows()[0]["status"], "approved")


if __name__ == "__main__":
    unittest.main()
