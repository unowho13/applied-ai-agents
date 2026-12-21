"""Tests for the procure-to-pay MCP server (endpoints/p2p-mcp): protocol, token checks and that the tools return
exactly what the Azure agent's tools return for each persona (same SQLite + row-level security emulation).
Run: python3 -m unittest discover -s test -p 'test_*.py'"""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "endpoints", "p2p-bot"))   # shared tools (copied next to the server at deploy)
sys.path.insert(0, os.path.join(ROOT, "endpoints", "p2p-mcp"))
sys.path.insert(0, os.path.join(ROOT, "demo-data", "procure-to-pay"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth  # noqa: E402
import generate as gen  # noqa: E402
import mcp_server as ms  # noqa: E402
import p2p_sqlite as ps  # noqa: E402

AS_OF = date(2026, 11, 30)
TENANT = "11111111-1111-1111-1111-111111111111"
CLIENT = "22222222-2222-2222-2222-222222222222"
URI = f"api://{CLIENT}"


def rpc(method, params=None, rid=1):
    m = {"jsonrpc": "2.0", "method": method}
    if rid is not None:
        m["id"] = rid
    if params is not None:
        m["params"] = params
    return json.dumps(m).encode()


class Protocol(unittest.TestCase):
    def no_session(self):
        raise AssertionError("tools/list and initialize must not open data connections")

    def test_initialize_negotiates_version(self):
        st, r = ms.handle(rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}}), self.no_session)
        self.assertEqual(st, 200)
        self.assertEqual(r["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", r["result"]["capabilities"])
        st, r = ms.handle(rpc("initialize", {"protocolVersion": "1999-01-01"}), self.no_session)
        self.assertEqual(r["result"]["protocolVersion"], ms.PROTOCOL_VERSIONS[0])

    def test_notification_gets_202_and_no_body(self):
        self.assertEqual(ms.handle(rpc("notifications/initialized", rid=None), self.no_session), (202, None))

    def test_tools_list_matches_azure_agent_tools(self):
        import docs
        import tools
        st, r = ms.handle(rpc("tools/list"), self.no_session)
        names = [t["name"] for t in r["result"]["tools"]]
        self.assertEqual(sorted(names), sorted(list(tools.SPECS) + list(docs.SPECS)))
        for t in r["result"]["tools"]:
            self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertFalse(t["inputSchema"]["additionalProperties"])

    def test_errors(self):
        self.assertEqual(ms.handle(b"{not json", self.no_session)[0], 400)
        st, r = ms.handle(rpc("tools/call", {"name": "drop_table"}), self.no_session)
        self.assertEqual(r["error"]["code"], -32602)
        st, r = ms.handle(rpc("resources/list"), self.no_session)
        self.assertEqual(r["error"]["code"], -32601)
        st, r = ms.handle(json.dumps({"id": 1, "method": "ping"}).encode(), self.no_session)
        self.assertEqual(r["error"]["code"], -32600)

    def test_batch(self):
        body = json.dumps([json.loads(rpc("ping", rid=1)), json.loads(rpc("notifications/initialized", rid=None)),
                           json.loads(rpc("ping", rid=2))]).encode()
        st, r = ms.handle(body, self.no_session)
        self.assertEqual((st, [x["id"] for x in r]), (200, [1, 2]))


class ToolsAsPersona(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = tempfile.mkdtemp()
        _, cls.key = gen.generate(out)
        src = ps.load_all(os.path.join(out, "csv"))
        cls.personas = {p["PersonaId"]: p for p in cls.key["personas"]}
        cls.dbs = {pid: ps.persona_db(src, p["Scope"]) for pid, p in cls.personas.items()}

    def call(self, pid, name, allow=lambda: None, **args):
        session = lambda: ms.Session(lambda: ps.Cursor(self.dbs[pid]), lambda: None, AS_OF, allow)  # noqa: E731
        st, r = ms.handle(rpc("tools/call", {"name": name, "arguments": args}), session)
        self.assertEqual(st, 200)
        return r["result"]

    def test_spend_matches_answer_key_per_persona(self):
        for pid, p in self.personas.items():
            for y, want in p["SpendNetUSD"].items():
                res = self.call(pid, "spend_summary", group_by="entity", from_date=f"{y}-01-01", to_date=f"{y}-12-31")
                self.assertFalse(res["isError"])
                got = json.loads(res["content"][0]["text"])["spend_totals"].get("TotalSpendUSD", 0)
                self.assertLess(abs(float(got) - float(want)), 0.011, (pid, y, got, want))

    def test_bad_arguments_go_back_as_tool_errors(self):
        res = self.call("mfg-manager-de", "find_invoices", sql="SELECT * FROM p2p.Invoice")
        self.assertTrue(res["isError"])
        self.assertIn("unknown argument", res["content"][0]["text"])

    def test_guardrail_block_returns_message_and_runs_nothing(self):
        def boom():
            raise AssertionError("must not query when blocked")
        session = lambda: ms.Session(boom, boom, AS_OF, lambda: "switched off")  # noqa: E731
        st, r = ms.handle(rpc("tools/call", {"name": "budget_status", "arguments": {}}), session)
        self.assertEqual(r["result"], {"content": [{"type": "text", "text": "switched off"}], "isError": True})

    def test_data_source_failure_is_generic(self):
        def down():
            raise ConnectionError("server sql-p2p-dev... login failed for user lena")
        session = lambda: ms.Session(down, down, AS_OF)  # noqa: E731
        st, r = ms.handle(rpc("tools/call", {"name": "budget_status", "arguments": {}}), session)
        text = r["result"]["content"][0]["text"]
        self.assertTrue(r["result"]["isError"])
        self.assertNotIn("lena", text)

    def test_long_results_are_cut(self):
        orig = ms.tools.run
        ms.tools.run = lambda *a: json.dumps({"rows": "x" * 50000})
        try:
            res = self.call("finance", "budget_status")
        finally:
            ms.tools.run = orig
        self.assertLessEqual(len(res["content"][0]["text"]), ms.MAX_RESULT_CHARS + 40)


class TokenChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cryptography.hazmat.primitives.asymmetric import rsa
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def token(self, key=None, **over):
        import jwt
        now = int(time.time())
        c = {"aud": CLIENT, "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "tid": TENANT,
             "iat": now, "nbf": now, "exp": now + 3600, "scp": "access_as_user", "oid": "u1", "upn": "lena@x"}
        c.update(over)
        c = {k: v for k, v in c.items() if v is not None}
        return "Bearer " + jwt.encode(c, key or self.key, algorithm="RS256")

    def check(self, header):
        return auth.validate(header, TENANT, CLIENT, URI, key_for=lambda t: self.key.public_key())

    def test_good_tokens(self):
        self.assertEqual(self.check(self.token())["upn"], "lena@x")
        self.check(self.token(aud=URI))
        self.check(self.token(iss=f"https://sts.windows.net/{TENANT}/"))

    def test_refused(self):
        bad = {
            "no header": None, "not bearer": "Basic abc",
            "wrong key": self.token(key=self.other), "other app": self.token(aud="api://something-else"),
            "other tenant": self.token(tid="33333333-3333-3333-3333-333333333333",
                                       iss="https://login.microsoftonline.com/33333333-3333-3333-3333-333333333333/v2.0"),
            "expired": self.token(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200, nbf=int(time.time()) - 7200),
            "app-only": self.token(scp=None, roles=["Tools.Read"]),
            "other scope": self.token(scp="User.Read"),
            "no user": self.token(oid=None),
        }
        for label, header in bad.items():
            with self.assertRaises(auth.AuthError, msg=label):
                self.check(header)


class SameInstructions(unittest.TestCase):
    def test_copilot_studio_instructions_match_the_azure_agent(self):
        """Both agents must follow the same rules. Only the name, the fixed date and the extra SharePoint
        knowledge section may differ; edit endpoints/p2p-bot/instructions.md and copy the change across."""
        bot = open(os.path.join(ROOT, "endpoints", "p2p-bot", "instructions.md")).read()
        cps = open(os.path.join(ROOT, "copilot-studio", "procurement-qa", "instructions.md")).read()
        bot = bot.replace("{AS_OF}", "2026-11-30").replace(
            "You are the P2P assistant for Corvane Industries, an internal procure-to-pay helper in Microsoft Teams.",
            "You are Procurement Q&A, the internal procure-to-pay helper for Corvane Industries in Microsoft Teams.")
        self.assertTrue(cps.startswith(bot.rstrip("\n")), "Copilot Studio instructions drifted from the Azure agent's")
        self.assertIn("Searching documents", cps[len(bot) - 1:])


if __name__ == "__main__":
    unittest.main()
