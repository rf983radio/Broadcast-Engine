import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from request_guard import RequestRateLimiter

class RequestRateLimiterTests(unittest.TestCase):
    def test_enforces_window_and_recovers_after_expiry(self):
        now = [100.0]
        limiter = RequestRateLimiter(limit=2, window_seconds=10, clock=lambda: now[0])
        self.assertEqual(limiter.allow("127.0.0.1"), (True, 0))
        self.assertEqual(limiter.allow("127.0.0.1"), (True, 0))
        allowed, retry = limiter.allow("127.0.0.1")
        self.assertFalse(allowed)
        self.assertEqual(retry, 10)
        now[0] = 110.0
        self.assertEqual(limiter.allow("127.0.0.1"), (True, 0))

    def test_limits_are_isolated_per_peer(self):
        limiter = RequestRateLimiter(limit=1, window_seconds=60, clock=lambda: 1.0)
        self.assertEqual(limiter.allow("peer-a"), (True, 0))
        self.assertFalse(limiter.allow("peer-a")[0])
        self.assertEqual(limiter.allow("peer-b"), (True, 0))

    def test_client_table_is_bounded(self):
        limiter = RequestRateLimiter(limit=2, max_clients=2, clock=lambda: 1.0)
        limiter.allow("peer-a")
        limiter.allow("peer-b")
        limiter.allow("peer-c")
        self.assertLessEqual(len(limiter._clients), 2)

    def test_rejects_invalid_configuration(self):
        for args in ({"limit": 0}, {"window_seconds": 0}, {"max_clients": 0}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                RequestRateLimiter(**args)

if __name__ == "__main__":
    unittest.main()
