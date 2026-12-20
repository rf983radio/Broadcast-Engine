import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playout_control import consume_command, enqueue_skip, read_command_result
from playout_status import RuntimeStatus

class PlayoutControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.status, self.command, self.result = (self.root/"status.json", self.root/"command.json", self.root/"result.json")
        RuntimeStatus(self.status).update("playing", item_id="track-123", title="Song")
    def tearDown(self):
        self.tmp.cleanup()
    def test_skip_is_bound_to_current_item_and_acknowledged(self):
        queued=enqueue_skip(status_path=self.status,command_path=self.command,result_path=self.result)
        self.assertEqual(queued["target_item_id"],"track-123")
        self.assertTrue(consume_command(current_item_id="track-123",command_path=self.command,result_path=self.result))
        result=read_command_result(self.result)
        self.assertEqual(result["state"],"accepted")
        self.assertEqual(result["command_id"],queued["command_id"])
        self.assertFalse(self.command.exists())

    def test_audit_callback_runs_before_command_becomes_visible(self):
        events = []
        queued = enqueue_skip(
            status_path=self.status, command_path=self.command, result_path=self.result,
            on_requested=lambda command: events.append(command["id"]),
        )
        self.assertEqual(events, [queued["command_id"]])
        self.assertTrue(self.command.is_file())

    def test_audit_callback_failure_prevents_command_enqueue(self):
        def reject(_command):
            raise RuntimeError("audit unavailable")
        with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
            enqueue_skip(
                status_path=self.status, command_path=self.command, result_path=self.result,
                on_requested=reject,
            )
        self.assertFalse(self.command.exists())

    def test_skip_requires_fresh_playing_runtime(self):
        RuntimeStatus(self.status).update("idle")
        with self.assertRaisesRegex(ValueError,"fresh track"):
            enqueue_skip(status_path=self.status,command_path=self.command,result_path=self.result)
    def test_pending_command_cannot_be_overwritten(self):
        enqueue_skip(status_path=self.status,command_path=self.command,result_path=self.result)
        with self.assertRaisesRegex(ValueError,"still pending"):
            enqueue_skip(status_path=self.status,command_path=self.command,result_path=self.result)
    def test_command_for_previous_track_is_rejected(self):
        enqueue_skip(status_path=self.status,command_path=self.command,result_path=self.result)
        self.assertFalse(consume_command(current_item_id="track-456",command_path=self.command,result_path=self.result))
        self.assertEqual(read_command_result(self.result)["state"],"rejected")
    def test_expired_command_is_rejected(self):
        enqueue_skip(status_path=self.status,command_path=self.command,result_path=self.result)
        self.assertFalse(consume_command(current_item_id="track-123",command_path=self.command,result_path=self.result,now=9999999999))
        self.assertEqual(read_command_result(self.result)["state"],"expired")

if __name__ == "__main__":
    unittest.main()
