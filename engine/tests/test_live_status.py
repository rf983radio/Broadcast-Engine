import sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from live_status import read_live_status, write_live_status

class LiveStatusTests(unittest.TestCase):
    def test_write_and_read_status(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"live.json"
            write_live_status(p,"on_air",title="Test Track",kind="music",scheduled_item_id="t1")
            got=read_live_status(p)
            self.assertEqual(got["status"],"on_air")
            self.assertEqual(got["title"],"Test Track")
            self.assertEqual(got["kind"],"music")
            self.assertNotIn("source_url",got)
    def test_stale_and_corrupt_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"live.json"
            write_live_status(p,"on_air")
            value=__import__("json").loads(p.read_text())
            value["updated_at"]=(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat()
            p.write_text(__import__("json").dumps(value))
            self.assertEqual(read_live_status(p)["status"],"offline")
            p.write_text("{broken")
            self.assertEqual(read_live_status(p)["status"],"offline")
    def test_invalid_state_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"live.json"
            with self.assertRaises(ValueError): write_live_status(p,"playing")
            write_live_status(p,"buffering")
            self.assertEqual(p.stat().st_mode & 0o777,0o600)

if __name__ == "__main__": unittest.main()
