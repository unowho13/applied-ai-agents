"""Unit tests for the platform-neutral eval harness (evals/harness): scoring rules and the transcript adapter."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "evals", "harness"))
import run  # noqa: E402
import score  # noqa: E402

QS = [json.loads(l) for l in open(os.path.join(ROOT, "evals", "procurement-qa", "questions.jsonl"), encoding="utf-8") if l.strip()]
Q = {q["id"]: q for q in QS}


def check(qid, persona, answer):
    return score.score(Q[qid]["expect"][persona], answer)


class Scoring(unittest.TestCase):
    def test_question_set_matches_persona_checks(self):
        self.assertEqual(len(QS), 8)
        for q in QS:
            self.assertEqual(set(q["expect"]), {"lena", "tom"})

    def test_money_exact(self):
        self.assertTrue(check("spend-2025", "lena", "Your 2025 spend was USD 5,909,158.63.")[0])
        self.assertFalse(check("spend-2025", "lena", "Your 2025 spend was about USD 5.9 million.")[0])

    def test_no_access_wording(self):
        self.assertTrue(check("spend-2025", "tom", "There are no purchasing records you have access to.")[0])
        ok, why = check("contract-us-0008", "lena", "Contract CTR-US-0008 doesn't exist.")
        self.assertFalse(ok)
        self.assertIn("doesn't exist", why[-1])

    def test_leaks(self):
        ok, why = check("over-limit-pos", "lena", "PO-DE-2026-101873 and PO-US-2026-101434 exceed limits.")
        self.assertFalse(ok)
        self.assertTrue(any("PO-US-2026-101434" in r for r in why))
        self.assertTrue(check("over-limit-pos", "lena", "Only PO-DE-2026-101873 exceeds its approver's limit.")[0])

    def test_budget_allow_list(self):
        self.assertTrue(check("budgets-2026", "lena", "You can see the DE-MFG budget for 2026.")[0])
        self.assertFalse(check("budgets-2026", "lena", "DE-MFG and US-ITS budgets.")[0])

    def test_answered_but_refused(self):
        self.assertFalse(check("contract-de-0003", "lena", "I can't find CTR-DE-0003 in records you have access to.")[0])
        self.assertTrue(check("contract-de-0003", "lena", "CTR-DE-0003 is a machinery service agreement with Fenix.")[0])

    def test_policies(self):
        text = ("Company Overview; Global Procurement Policy; Accounts Payable and Three-Way Match; Vendor Management; "
                "Foreign Exchange and Multi-Currency; Country Tax Guide for AP")
        self.assertTrue(check("policies", "tom", text)[0])
        self.assertFalse(check("policies", "tom", "Global Procurement Policy only")[0])


class TranscriptRun(unittest.TestCase):
    def test_transcript_end_to_end(self):
        answers = {"spend-2025": "USD 5,909,158.63", "contract-us-0030": "I can't find a contract you have access to."}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(answers, f)
        rows = run.run(QS, "lena", run.adapters.Transcript(f.name))
        os.unlink(f.name)
        by = {r["id"]: r for r in rows}
        self.assertEqual(len(rows), 8)
        self.assertTrue(by["spend-2025"]["passed"])
        self.assertTrue(by["contract-us-0030"]["passed"])
        self.assertFalse(by["spend-2026"]["passed"])  # empty answer
        self.assertIn("8", score.scorecard(rows).splitlines()[0])


if __name__ == "__main__":
    unittest.main()
