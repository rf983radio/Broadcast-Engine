import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from recovery import RestartPolicy, classify_failure


class RestartPolicyTests(unittest.TestCase):
    def test_delay_grows_exponentially_and_is_capped(self):
        policy = RestartPolicy(initial_seconds=2, maximum_seconds=10)
        self.assertEqual([policy.next_delay() for _ in range(5)], [2, 4, 8, 10, 10])

    def test_success_resets_backoff(self):
        policy = RestartPolicy(initial_seconds=3, maximum_seconds=30)
        self.assertEqual(policy.next_delay(), 3)
        self.assertEqual(policy.next_delay(), 6)
        policy.reset()
        self.assertEqual(policy.next_delay(), 3)

    def test_invalid_policy_is_rejected(self):
        with self.assertRaises(ValueError):
            RestartPolicy(initial_seconds=0)
        with self.assertRaises(ValueError):
            RestartPolicy(initial_seconds=5, maximum_seconds=4)
        with self.assertRaises(ValueError):
            RestartPolicy(multiplier=0.5)

    def test_failure_codes_do_not_include_exception_messages(self):
        secret = RuntimeError("icecast://source:secret@example.test")
        self.assertEqual(classify_failure("publisher_runtime", secret),
                         "publisher_runtime_runtimeerror")
        self.assertEqual(classify_failure("media_decode"), "media_decode_failed")
        self.assertEqual(classify_failure("other"), "unknown_failure")


if __name__ == "__main__":
    unittest.main()
