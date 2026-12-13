"""Tests for the procure-to-pay demo data generator (demo-data/procure-to-pay).
Run: python3 -m unittest discover -s test -p 'test_*.py'"""
import json, os, sys, tempfile, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "demo-data", "procure-to-pay"))
import generate as gen  # noqa: E402
import validate  # noqa: E402


class ProcureToPayData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.out = os.path.join(cls.tmp, "a")
        cls.g, cls.key = gen.generate(cls.out)

    def test_same_seed_gives_identical_output(self):
        # Evals rely on exact answers, so a re-run must reproduce every byte.
        other = os.path.join(self.tmp, "b")
        gen.generate(other)
        self.assertEqual(gen.tree_hash(self.out), gen.tree_hash(other))

    def test_sql_checks_match_answer_key(self):
        failed = [(n, d) for n, ok, d in validate.checks(self.out) if not ok]
        self.assertEqual(failed, [])

    def test_every_planted_kind_present(self):
        kinds = {f["kind"] for f in self.key["facts"]}
        self.assertTrue(set(gen.QUESTIONS) <= kinds, set(gen.QUESTIONS) - kinds)

    def test_scale_fits_a_large_multinational_sample(self):
        c = self.key["rowCounts"]
        self.assertGreaterEqual(c["Vendor"], 250)
        self.assertGreaterEqual(c["PurchaseOrder"], 2000)
        self.assertGreaterEqual(c["Invoice"], 2000)
        self.assertEqual({e["Currency"] for e in gen.ENTITIES}, {"USD", "GBP", "EUR", "JPY"})

    def test_policies_are_valid_docx_with_current_limits(self):
        pol = os.path.join(self.out, "sharepoint", "Policies")
        names = sorted(os.listdir(pol))
        self.assertEqual(len(names), 6)
        with zipfile.ZipFile(os.path.join(pol, "POL-001 Global Procurement Policy.docx")) as z:
            xml = z.read("word/document.xml").decode()
        self.assertIn(f"{gen.LIMITS['Manager']:,}", xml)  # policy text comes from the same config as the data
        self.assertNotIn("{{", xml)

    def test_pdfs_are_pdfs(self):
        n = 0
        for d, _, files in os.walk(os.path.join(self.out, "sharepoint")):
            for f in files:
                if f.endswith(".pdf"):
                    with open(os.path.join(d, f), "rb") as fh:
                        self.assertTrue(fh.read(5) == b"%PDF-" and fh.read()[-6:].strip().endswith(b"%%EOF"), f)
                    n += 1
        self.assertEqual(n, self.key["documents"]["invoicePdfs"] + self.key["documents"]["contractPdfs"])

    def test_people_and_mailboxes_are_fictional(self):
        for e in self.g.employees:
            self.assertTrue(e["Email"].endswith("@corvane.example"), e["Email"])

    def test_security_sql_scopes_match_personas(self):
        sec = open(os.path.join(self.out, "sql", "security.sql"), encoding="utf-8").read()
        self.assertEqual(sec.count("'finance'"), 28)          # every cost center
        self.assertEqual(sec.count("'mfg-manager-de'"), 1)    # German Manufacturing only
        self.assertNotIn("'employee'", sec)                   # policies only


if __name__ == "__main__":
    unittest.main()
