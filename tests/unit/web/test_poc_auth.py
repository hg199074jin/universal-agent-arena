"""P04 PoC: one-time exchange code handshake, cookie scope, CSRF binding."""
import tempfile
import unittest
from pathlib import Path

from arena.web.auth import (
    ExchangeError,
    SessionRegistry,
    cookie_header,
    cookie_name,
)


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.registry = SessionRegistry("instance-A")

    def tearDown(self):
        self.tmp.cleanup()

    def test_issue_exchange_sets_strict_cookie(self):
        code = self.registry.issue_code()
        self.assertEqual(len(code), 32)  # 16 bytes -> 128 bits
        session, landing = self.registry.exchange(
            code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
            landing_path="/",
        )
        header = cookie_header("instance-A", session.session_token)
        self.assertIn("HttpOnly", header)
        self.assertIn("SameSite=Strict", header)
        self.assertIn("Path=/", header)
        self.assertEqual(cookie_name("instance-A") in header, True)
        self.assertEqual(landing, "/")
        self.assertNotIn("Secure", header)
        self.assertIn("Secure", cookie_header("instance-A", session.session_token, secure=True))

    def test_replay_is_rejected(self):
        code = self.registry.issue_code()
        self.registry.exchange(
            code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
            landing_path="/",
        )
        with self.assertRaises(ExchangeError) as ctx:
            self.registry.exchange(
                code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
                landing_path="/",
            )
        self.assertEqual(ctx.exception.error_code, "CODE_REPLAYED")
        self.assertEqual(ctx.exception.http_status, 409)

    def test_unknown_and_expired(self):
        with self.assertRaises(ExchangeError) as ctx:
            self.registry.exchange(
                "00" * 16, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
                landing_path="/",
            )
        self.assertEqual(ctx.exception.error_code, "CODE_INVALID")
        import time

        code = self.registry.issue_code()
        self.registry._codes[code] = time.time() - 120  # simulate expiry
        with self.assertRaises(ExchangeError) as ctx:
            self.registry.exchange(
                code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
                landing_path="/",
            )
        self.assertEqual(ctx.exception.error_code, "CODE_EXPIRED")

    def test_wrong_origin_rejected(self):
        code = self.registry.issue_code()
        with self.assertRaises(ExchangeError) as ctx:
            self.registry.exchange(
                code, origin="http://evil.example", expected_origin="http://127.0.0.1:8787",
                landing_path="/",
            )
        self.assertEqual(ctx.exception.error_code, "ORIGIN_DENIED")

    def test_fragment_or_whitespace_code_rejected(self):
        for bad in ["ab#cd", "ab cd", "ab\ncd"]:
            with self.assertRaises(ExchangeError):
                self.registry.exchange(
                    bad, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
                    landing_path="/",
                )

    def test_landing_path_same_origin_only(self):
        for bad in ["http://evil.example/", "//evil.example", "/a\\b", "/a#frag", "/a\x00b", "rel/path"]:
            code = self.registry.issue_code()
            with self.assertRaises(ExchangeError):
                self.registry.exchange(
                    code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
                    landing_path=bad,
                )
        code = self.registry.issue_code()
        session, landing = self.registry.exchange(
            code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
            landing_path="/runs/abc",
        )
        self.assertEqual(landing, "/runs/abc")

    def test_concurrent_exchange_exactly_one_success(self):
        import threading

        code = self.registry.issue_code()
        results = []
        barrier = threading.Barrier(4)

        def attempt():
            barrier.wait()
            try:
                self.registry.exchange(
                    code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
                    landing_path="/",
                )
                results.append("ok")
            except ExchangeError as exc:
                results.append(exc.error_code)

        threads = [threading.Thread(target=attempt) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(results.count("CODE_REPLAYED"), 3)

    def test_instance_binding(self):
        code = self.registry.issue_code()
        session, _ = self.registry.exchange(
            code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
            landing_path="/",
        )
        other = SessionRegistry("instance-B")
        with self.assertRaises(ExchangeError):
            other.session_by_token(session.session_token)

    def test_session_authorizes_runs_and_csrf(self):
        code = self.registry.issue_code()
        session, _ = self.registry.exchange(
            code, origin="http://127.0.0.1:8787", expected_origin="http://127.0.0.1:8787",
            landing_path="/",
        )
        self.registry.grant_run(session.session_token, "run-9")
        self.registry.check_csrf(session.session_token, session.csrf_token)
        with self.assertRaises(ExchangeError):
            self.registry.authorize_run(session.session_token, "run-other")
        with self.assertRaises(ExchangeError):
            self.registry.check_csrf(session.session_token, "wrong-csrf")


if __name__ == "__main__":
    unittest.main()
