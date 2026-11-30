import asyncio
import datetime as dt
import unittest
from unittest import mock

from linuxbot import canary
from tests.helpers import make_bot

D = dt.date


class JudgeTest(unittest.TestCase):
    def test_last_deadline(self):
        self.assertEqual(canary.last_deadline(D(2026, 11, 30)), D(2026, 11, 1))
        self.assertEqual(canary.last_deadline(D(2026, 11, 1)), D(2026, 11, 1))
        self.assertEqual(canary.last_deadline(D(2027, 1, 15)), D(2026, 11, 1))
        self.assertEqual(canary.last_deadline(D(2026, 4, 30)), D(2026, 2, 1))

    def test_renewed(self):
        ok, line = canary.judge(D(2026, 10, 28), D(2026, 11, 30))   # firmato qualche giorno prima
        self.assertTrue(ok)
        self.assertIn("rinnovo del 01/11/2026 presente", line)

    def test_late_within_tolerance(self):
        ok, line = canary.judge(D(2026, 8, 3), D(2026, 11, 10))
        self.assertTrue(ok)
        self.assertIn("manca da 9 giorni", line)

    def test_late_alarm(self):
        ok, line = canary.judge(D(2026, 8, 3), D(2026, 11, 20))
        self.assertFalse(ok)
        self.assertTrue(line.startswith("⚠"))
        self.assertIn("19 giorni fa", line)

    def test_bad_signature(self):
        ok, line = canary.judge(None, D(2026, 11, 20))
        self.assertFalse(ok)
        self.assertIn("non valida", line)

    def test_signed_block(self):
        page = (f"<pre>{canary.BEGIN}\nHash: SHA512\n\n1. https://example.org/&amp;x\n"
                f"-----BEGIN PGP SIGNATURE-----\nabc\n{canary.END}</pre>")
        block = canary.signed_block(page)
        self.assertTrue(block.startswith(canary.BEGIN) and block.endswith(canary.END + "\n"))
        self.assertIn("&x", block)
        self.assertIsNone(canary.signed_block("<p>niente</p>"))


class ActionTest(unittest.TestCase):
    def setUp(self):
        self.bot = make_bot("")
        self.bot.take()
        self.calls = 0

        def check():
            self.calls += 1
            return True, "🐤 tutto a posto"
        p = mock.patch.object(canary, "check", check)
        p.start()
        self.addCleanup(p.stop)

    def post(self):
        asyncio.run(self.bot._canary_post("#linux"))
        return self.bot.take()

    def test_reply_and_cache(self):
        self.assertEqual(self.post(), ["PRIVMSG #linux :🐤 tutto a posto"])
        self.assertEqual(self.post(), ["PRIVMSG #linux :🐤 tutto a posto"])
        self.assertEqual(self.calls, 1)

    def test_error_is_said(self):
        def broken():
            raise OSError("rete giù")
        with mock.patch.object(canary, "check", broken):
            (line,) = self.post()
        self.assertIn("non riesco a controllarlo", line)


if __name__ == "__main__":
    unittest.main()
