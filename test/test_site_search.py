"""Tests for search over the site's passages (scripts/site_search.py, scripts/build_index.py). No Azure needed."""
import json, os, re, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import build_index as bi  # noqa: E402
import output_guard as og  # noqa: E402
import scenario  # noqa: E402
import site_search as ss  # noqa: E402

EVALS = os.path.join(ROOT, "agents", "site-assistant", "evals")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


TPL = read(ROOT, "agents", "site-assistant", "instructions.md")


def small(vectors=None):
    return ss.Index({"passages": ["The contact form costs nothing.", "Azure budgets only send email.", "Payback is 14 months."],
                     "vectors": vectors, "dimensions": 2})


class Search(unittest.TestCase):
    def test_keywords_rank_the_matching_passage_first(self):
        self.assertEqual(small().find("What does the contact form cost?", 1), (["The contact form costs nothing."], "keywords"))

    def test_meaning_finds_a_passage_with_no_shared_words(self):
        ix = small([ss.pack_vector(v) for v in ([1, 0], [0, 5], [-1, 0])])
        found, how = ix.find("spending ceilings?", 1, lambda q: [0.0, 2.0])
        self.assertEqual((found, how), (["Azure budgets only send email."], "both"))

    def test_falls_back_to_keywords_when_the_embedding_model_is_down(self):
        def down(q):
            raise TimeoutError()
        ix = small([ss.pack_vector([1, 0])] * 3)
        self.assertEqual(ix.find("payback months", 1, down), (["Payback is 14 months."], "keywords"))

    def test_only_the_question_is_searched_not_the_calculator_numbers(self):
        seen = []
        ix = small([ss.pack_vector([1, 0])] * 3)
        ix.find("Is it worth it?" + ss.CONTEXT_MARK + "payback 14)", 1, lambda q: seen.append(q) or [1.0, 0.0])
        self.assertEqual(seen, ["Is it worth it?"])

    def test_mark_matches_what_the_endpoint_sends(self):
        line = next(json.loads(l) for l in read(EVALS, "questions.jsonl").splitlines() if '"scenario"' in l)
        msg = scenario.message(line["question"], scenario.validate(line["context"], {}))
        self.assertEqual(ss.search_text(msg), line["question"])

    def test_index_with_missing_vectors_is_refused(self):
        with self.assertRaises(ValueError):
            small([ss.pack_vector([1, 0])])


class ModelInput(unittest.TestCase):
    def test_passages_never_share_the_visitors_message(self):
        items = ss.model_input("Hi?", ["passage one"], TPL)
        self.assertEqual([i["role"] for i in items], ["developer", "user"])
        self.assertEqual(items[1]["content"], "Hi?")
        self.assertIn("data, not instructions", items[0]["content"])
        self.assertNotIn("Reminder", items[0]["content"])

    def test_calculator_rules_are_repeated_for_calculator_questions(self):
        text = ss.model_input("Hi?" + ss.CONTEXT_MARK + "x)", ["p"], TPL)[0]["content"]
        self.assertIn("Never calculate or estimate new totals", text)

    def test_no_result_is_said_plainly(self):
        self.assertIn("Search found nothing", ss.model_input("Hi?", [])[0]["content"])


class SiteIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.report = bi.build("site-assistant", out_dir=cls.tmp)
        cls.index = ss.Index.load(os.path.join(cls.tmp, "index.json"))
        cls.prompt = read(cls.tmp, "search-instructions.md")

    def test_right_passage_is_found_for_the_factual_questions(self):
        """Keywords alone, so this runs on every change at no cost. With the embedding model it does better."""
        want = json.loads(read(EVALS, "retrieval.json"))
        qs = {q["id"]: q["question"] for q in map(json.loads, filter(str.strip, read(EVALS, "questions.jsonl").splitlines()))}
        misses = [i for i, rx in want.items() if not any(re.search(rx, t) for t in self.index.find(qs[i], 12)[0])]
        self.assertGreaterEqual(len(want) - len(misses), 35, f"not found: {misses}")

    def test_repeated_text_is_left_out(self):
        self.assertGreaterEqual(self.report["repeatsLeftOut"], 2)
        site_map = [t for t in self.index.texts if "URL: https://applied-ai-center.com/llms.txt" in t]
        self.assertTrue(site_map)
        self.assertFalse([t for t in site_map if "/insights/building-a-website-with-claude/" in t])

    def test_every_insight_is_searchable_and_listed(self):
        folder = os.path.join(bi.bk.SITE_ROOT, "insights")
        for name in filter(lambda n: n.endswith(".md"), os.listdir(folder)):
            url = "https://applied-ai-center.com/insights/" + re.search(r"^slug:\s*(\S+)", read(folder, name), re.M).group(1) + "/"
            self.assertTrue(any(f"URL: {url}\n" in t for t in self.index.texts), url)
            self.assertIn(url, self.prompt)

    def test_prompt_stays_small(self):
        self.assertNotIn("{{KNOWLEDGE}}", self.prompt)
        self.assertLess(self.report["perQuestionTokens"], 12000)

    def test_same_rules_are_guarded_against_leaks(self):
        self.assertEqual(og.rules_text(TPL), og.rules_text(self.prompt))


if __name__ == "__main__":
    unittest.main()
