"""Tests for the chat endpoint's decisions (endpoints/chat/chat_core.py). No Azure needed."""
import datetime as dt, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "endpoints", "chat"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import chat_core as cc  # noqa: E402
import output_guard as og  # noqa: E402

NOW = dt.datetime(2026, 12, 10, 15, 0, tzinfo=dt.timezone.utc)
ENV = {"AGENT_NAME": "site-assistant", "AGENTS_ENV": "dev", "ALLOWED_ORIGINS": "https://applied-ai-center.com,https://proud-sand-0d8d5250f-*.eastus2.5.azurestaticapps.net",
       "DAILY_CAP_USD": "0.50", "MONTHLY_CAP_USD": "5", "LAST_CHECKIN": "2026-12-01", "DEAD_MAN_DAYS": "90",
       "PRICE_IN": "0.4", "PRICE_OUT": "1.6", "PRICE_CACHE_FACTOR": "0.25", "TURNSTILE_SECRET": "s"}
GOOD = json.dumps({"answer": "The default horizon is 24 months.", "category": "calculator", "confidence": "high",
                   "needs_human": False, "links": ["https://applied-ai-center.com/"]})
USAGE = {"input_tokens": 30000, "cached_input_tokens": 29000, "output_tokens": 100}
TPL = open(os.path.join(ROOT, "agents", "site-assistant", "instructions.md"), encoding="utf-8").read()


def req(body=None, ctype="application/json", origin="https://applied-ai-center.com", ip="1.2.3.4", **over):
    b = {"question": "What is the default horizon?", "chatId": "chat-12345678", "turnstileToken": "t"}
    b.update(over)
    return {"content_type": ctype, "body": body if body is not None else json.dumps(b).encode(), "origin": origin, "ip": ip}


class Chat(unittest.TestCase):
    def setUp(self):
        self.store = cc.MemoryStore()
        self.calls = 0

    def agent(self, q):
        self.calls += 1
        return GOOD, USAGE

    def run_(self, r, env=None, turnstile=True, agent=None, raw=None):
        cfg = cc.Config(dict(ENV, **(env or {})))
        guard = og.OutputGuard(TPL).apply
        a = agent or ((lambda q: (raw, USAGE)) if raw else self.agent)
        return cc.handle(cfg, r, self.store, lambda t, ip: turnstile, a, guard, now=NOW)

    def test_answer_and_cost_recorded(self):
        status, reply = self.run_(req())
        self.assertEqual(status, 200)
        self.assertEqual(reply["answer"], "The default horizon is 24 months.")
        expected = (1000 * 0.4 + 29000 * 0.4 * 0.25 + 100 * 1.6) / 1e6
        self.assertAlmostEqual(self.store.get("spend", "agent-site-assistant", "day-2026-12-10"), expected)
        self.assertAlmostEqual(self.store.get("spend", "all-dev", "month-2026-12"), expected)

    # --- input boundary: text only, no files ---
    def test_files_and_forms_refused_before_any_cost(self):
        for ctype in ("multipart/form-data; boundary=x", "application/x-www-form-urlencoded", "text/plain", None):
            self.assertEqual(self.run_(req(ctype=ctype))[0], 415, ctype)
        self.assertEqual(self.run_(req(file="UEsDBBQ"))[1]["_code"], "unknown_fields")
        self.assertEqual(self.run_(req(body=b"{" + b" " * 5000 + b"}"))[0], 413)
        self.assertEqual(self.run_(req(question="x" * 501))[1]["_code"], "question_too_long")
        self.assertEqual(self.run_(req(context={"model": "x"}))[1]["_code"], "context_not_enabled")
        self.assertEqual(self.calls, 0)

    def test_origin_allowlist(self):
        self.assertEqual(self.run_(req(origin="https://evil.example"))[0], 403)
        self.assertEqual(self.run_(req(origin=None))[0], 403)
        self.assertEqual(self.run_(req(origin="https://proud-sand-0d8d5250f-73.eastus2.5.azurestaticapps.net"))[0], 200)
        self.assertEqual(self.run_(req(origin="https://proud-sand-0d8d5250f-73.x.eastus2.5.azurestaticapps.net"))[0], 403)

    # --- hard stops ---
    def test_kill_switch(self):
        status, reply = self.run_(req(), env={"AGENTS_ENABLED": "false"})
        self.assertEqual((status, reply["_code"]), (503, "kill_switch"))
        self.assertIn("paused", reply["answer"])

    def test_dead_man_switch_after_90_days(self):
        self.assertEqual(self.run_(req(), env={"LAST_CHECKIN": "2026-09-11"})[0], 200)   # 90 days ago
        self.assertEqual(self.run_(req(), env={"LAST_CHECKIN": "2026-09-10"})[1]["_code"], "dead_man")  # 91
        self.assertEqual(self.run_(req(), env={"LAST_CHECKIN": ""})[1]["_code"], "dead_man")  # fail closed

    def test_daily_and_shared_monthly_caps(self):
        self.store.add("spend", "agent-site-assistant", "day-2026-12-10", 0.50)
        self.assertEqual(self.run_(req())[1]["_code"], "daily_cap")
        self.store = cc.MemoryStore()
        self.store.add("spend", "all-dev", "month-2026-12", 5.0)  # another agent spent the month's budget
        self.assertEqual(self.run_(req())[1]["_code"], "monthly_cap")
        self.assertEqual(self.calls, 0)

    def test_turnstile_and_limits(self):
        self.assertEqual(self.run_(req(), turnstile=False)[1]["_code"], "turnstile")
        for i in range(10):
            self.assertEqual(self.run_(req())[0], 200, i)
        self.assertEqual(self.run_(req())[1]["_code"], "chat_limit")
        self.store = cc.MemoryStore()
        for i in range(30):
            self.run_(req(chatId=f"chat-{i:08d}"))
        self.assertEqual(self.run_(req(chatId="chat-99999999"))[1]["_code"], "ip_limit")
        self.assertEqual(self.run_(req(chatId="chat-99999998", ip="5.6.7.8"))[0], 200)  # other visitors unaffected

    # --- output boundary ---
    def test_output_guard_and_guardrail(self):
        leak = json.dumps({"answer": TPL.splitlines()[0][:150], "category": "site", "confidence": "high",
                           "needs_human": False, "links": []})
        status, reply = self.run_(req(), raw=leak)
        self.assertNotIn("You are the site assistant", reply["answer"])
        bad = json.dumps({"answer": "See https://evil.example/x", "category": "site", "confidence": "high",
                          "needs_human": False, "links": ["https://evil.example/x"]})
        reply = self.run_(req(chatId="chat-22222222"), raw=bad)[1]
        self.assertNotIn("evil.example", json.dumps(reply))

        def blocked(q):
            raise cc.GuardrailBlock()
        self.assertEqual(self.run_(req(chatId="chat-33333333"), agent=blocked)[1]["_code"], "guardrail")

    def test_reply_has_only_public_fields(self):
        reply = self.run_(req())[1]
        self.assertEqual(set(reply) - {"_code", "_blocked", "_metrics"}, {"answer", "category", "confidence", "needs_human", "links"})

    def test_metrics_have_tokens_cost_topic_and_no_text(self):
        m = self.run_(req())[1]["_metrics"]
        self.assertEqual((m["in"], m["cached"], m["out"]), (30000, 29000, 100))
        self.assertAlmostEqual(m["usd"], (1000 * 0.4 + 29000 * 0.4 * 0.25 + 100 * 1.6) / 1e6, places=6)
        self.assertIn("category", m)
        self.assertNotIn("horizon", json.dumps(m))  # neither question nor answer text

    def test_ip_is_never_stored_in_clear(self):
        self.run_(req(ip="203.0.113.9"))
        self.assertNotIn("203.0.113.9", json.dumps([list(k) for k in self.store.d]))


if __name__ == "__main__":
    unittest.main()
