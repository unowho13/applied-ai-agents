"""Tests for the pure helpers of the P2P bot (endpoints/p2p-bot/helpers.py).
Run: python3 -m unittest discover -s test -p 'test_*.py'"""
import base64, json, os, struct, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "endpoints", "p2p-bot"))
import helpers  # noqa: E402


def fake_jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"


class Helpers(unittest.TestCase):
    def test_upn_prefers_upn_then_preferred_username(self):
        self.assertEqual(helpers.upn_of(fake_jwt({"upn": "a@x.com", "preferred_username": "b@x.com"})), "a@x.com")
        self.assertEqual(helpers.upn_of(fake_jwt({"preferred_username": "b@x.com"})), "b@x.com")

    def test_garbage_token_gives_empty(self):
        for bad in ("", "abc", "a.b.c", None):
            self.assertEqual(helpers.upn_of(bad), "")

    def test_sql_token_struct_layout(self):
        s = helpers.sql_token_struct("tok")
        self.assertEqual(struct.unpack("<I", s[:4])[0], 6)  # UTF-16-LE length in bytes
        self.assertEqual(s[4:].decode("utf-16-le"), "tok")

    def test_command_strips_teams_mention_and_case(self):
        self.assertEqual(helpers.command_of("<at>P2P Agent</at> WhoAmI now"), "whoami")
        self.assertEqual(helpers.command_of("  SQLWHO "), "sqlwho")
        self.assertEqual(helpers.command_of(None), "")


if __name__ == "__main__":
    unittest.main()
