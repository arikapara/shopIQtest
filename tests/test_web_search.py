"""Public search endpoint: password gate, validation, mock-only orchestration."""
import os
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from shopiq import web


class PasswordGate(unittest.TestCase):
    def test_disabled_without_env(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(web.search_enabled())
            self.assertFalse(web.check_password("anything"))

    def test_correct_and_wrong_password(self):
        with mock.patch.dict(os.environ, {"SEARCH_PASSWORD": "s3cret-pass"}):
            self.assertTrue(web.search_enabled())
            self.assertTrue(web.check_password("s3cret-pass"))
            self.assertFalse(web.check_password("wrong"))
            self.assertFalse(web.check_password(""))


class SearchRun(unittest.TestCase):
    def test_runs_full_pipeline_on_synthetic_data(self):
        out = web.run_search("wireless headphones", 200.0)
        self.assertIn("ShopIQ report for: wireless headphones", out)
        self.assertIn("Agent status:", out)


class Endpoint(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"SEARCH_PASSWORD": "s3cret-pass"})
        self.env.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.env.stop()

    def post(self, **fields):
        data = urllib.parse.urlencode(fields).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/search", data=data)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_wrong_password_is_refused(self):
        status, body = self.post(q="wireless headphones", cap="200", password="nope")
        self.assertEqual(status, 403)
        self.assertNotIn("ShopIQ report", body)

    def test_bad_cap_is_rejected(self):
        status, _ = self.post(q="wireless headphones", cap="500", password="s3cret-pass")
        self.assertEqual(status, 400)

    def test_good_search_returns_report(self):
        status, body = self.post(q="wireless headphones", cap="200", password="s3cret-pass")
        self.assertEqual(status, 200)
        self.assertIn("ShopIQ report for: wireless headphones", body)


if __name__ == "__main__":
    unittest.main()
