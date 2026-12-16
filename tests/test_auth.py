"""Checks for the passcode gate."""

import os
import unittest
from unittest import mock

import auth

DAY = 86400


class GateTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ("MICKEY_PASSCODE", "MICKEY_SESSION_SECRET", "MICKEY_SESSION_DAYS"):
            os.environ.pop(key, None)

    def unlock(self, code="hunnypot"):
        os.environ["MICKEY_PASSCODE"] = code

    def test_open_when_no_passcode_is_set(self):
        self.assertFalse(auth.enabled())
        self.assertFalse(auth.needs_gate("/"))
        self.assertFalse(auth.needs_gate("/api/bootstrap"))

    def test_gate_covers_pages_and_data(self):
        self.unlock()
        self.assertTrue(auth.needs_gate("/"))
        self.assertTrue(auth.needs_gate("/api/bootstrap"))
        self.assertTrue(auth.needs_gate("/api/chat"))
        self.assertTrue(auth.needs_gate("/static/index.html"))

    def test_gate_blocks_normalized_static_shell_paths(self):
        self.unlock()
        for path in (
            "/static/./index.html",
            "/static//index.html",
            "/static/%2e/index.html",
            "/static/index.html/",
            "//static/index.html",
            "/static/lock/../index.html",
        ):
            self.assertTrue(auth.needs_gate(path), path)

    def test_gate_keeps_open_prefixes_bounded(self):
        self.unlock()
        self.assertFalse(auth.needs_gate("/lock"))
        self.assertFalse(auth.needs_gate("/lock/"))
        self.assertFalse(auth.needs_gate("/api/unlock"))
        self.assertTrue(auth.needs_gate("/lock-other"))
        self.assertTrue(auth.needs_gate("/api/unlocked"))

    def test_gate_leaves_health_and_lock_page_open(self):
        self.unlock()
        self.assertFalse(auth.needs_gate("/api/health"))
        self.assertFalse(auth.needs_gate("/api/unlock"))
        self.assertFalse(auth.needs_gate("/lock"))
        self.assertFalse(auth.needs_gate("/static/app.css"))
        self.assertFalse(auth.needs_gate("/sw.js"))
        self.assertFalse(auth.needs_gate("/manifest.webmanifest"))

    def test_code_compare(self):
        self.unlock("hunny  pot")
        self.assertTrue(auth.code_ok("hunny  pot"))
        self.assertTrue(auth.code_ok("  hunny  pot  "))
        self.assertFalse(auth.code_ok("hunny pot"))
        self.assertFalse(auth.code_ok(""))

    def test_token_round_trip(self):
        self.unlock()
        token = auth.make_token()
        self.assertTrue(auth.token_ok(token))
        self.assertFalse(auth.token_ok(None))
        self.assertFalse(auth.token_ok(""))
        self.assertFalse(auth.token_ok("nonsense"))
        self.assertFalse(auth.token_ok("123.abc"))

    def test_token_tamper(self):
        self.unlock()
        token = auth.make_token()
        expiry, _, signature = token.partition(".")
        self.assertFalse(auth.token_ok(f"{int(expiry) + 10 * DAY}.{signature}"))
        self.assertFalse(auth.token_ok(f"{expiry}.{signature[:-1]}A"))

    def test_token_expires(self):
        self.unlock()
        token = auth.make_token()
        self.assertTrue(auth.token_ok(token, now=auth.time.time() + 300 * DAY))
        self.assertFalse(auth.token_ok(token, now=auth.time.time() + 400 * DAY))

    def test_one_year_default_and_override(self):
        self.unlock()
        self.assertEqual(auth.days(), 365)
        os.environ["MICKEY_SESSION_DAYS"] = "30"
        self.assertEqual(auth.days(), 30)
        os.environ["MICKEY_SESSION_DAYS"] = "junk"
        self.assertEqual(auth.days(), 365)

    def test_new_code_drops_old_passes_without_a_secret(self):
        self.unlock("old-code")
        token = auth.make_token()
        self.assertTrue(auth.token_ok(token))
        self.unlock("new-code")
        self.assertFalse(auth.token_ok(token))

    def test_secret_keeps_passes_when_code_changes(self):
        os.environ["MICKEY_SESSION_SECRET"] = "a-long-random-secret"
        self.unlock("old-code")
        token = auth.make_token()
        self.unlock("new-code")
        self.assertTrue(auth.token_ok(token))


if __name__ == "__main__":
    unittest.main()
