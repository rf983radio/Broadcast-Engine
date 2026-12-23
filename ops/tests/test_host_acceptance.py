import json, os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from host_acceptance import _configured_stream_url, _read_runtime_status, evaluate_runtime_status
class HostAcceptanceTests(unittest.TestCase):
    def test_public_stream_url_is_primary_and_legacy_name_is_fallback(self):
        self.assertEqual(
            _configured_stream_url({"RF983_PUBLIC_STREAM_URL": "https://radio.example/stream"}),
            "https://radio.example/stream",
        )
        self.assertEqual(
            _configured_stream_url({"STREAM_URL": "https://legacy.example/stream"}),
            "https://legacy.example/stream",
        )

    def test_explicit_stream_url_overrides_environment_and_blank_values_are_ignored(self):
        self.assertEqual(
            _configured_stream_url(
                {"RF983_PUBLIC_STREAM_URL": "https://configured.example/stream"},
                " https://explicit.example/stream ",
            ),
            "https://explicit.example/stream",
        )
        self.assertEqual(_configured_stream_url({"RF983_PUBLIC_STREAM_URL": "  ", "STREAM_URL": ""}), "")
        self.assertEqual(
            _configured_stream_url(
                {"RF983_PUBLIC_STREAM_URL": "https://configured.example/stream"}, "   "
            ),
            "https://configured.example/stream",
        )
    def test_fresh_playing_and_on_air_pass(self):
        now=datetime.now(timezone.utc)
        for state in ("playing","on_air"):
            self.assertTrue(evaluate_runtime_status({"state":state,"updated_at":now.isoformat(),"stale":False},now=now)[0])
    def test_idle_stale_and_invalid_fail(self):
        now=datetime.now(timezone.utc)
        for snapshot in ({"state":"idle","updated_at":now.isoformat(),"stale":False},{"state":"playing","updated_at":now.isoformat(),"stale":True},{"state":"playing","updated_at":"bad","stale":False}):
            self.assertFalse(evaluate_runtime_status(snapshot,now=now)[0])
    def test_old_heartbeat_fails(self):
        now=datetime.now(timezone.utc)
        old={"state":"playing","updated_at":(now-timedelta(minutes=2)).isoformat(),"stale":False}
        self.assertFalse(evaluate_runtime_status(old,now=now)[0])

    def test_runtime_status_reader_accepts_fresh_regular_document(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "status.json"
            path.write_text(json.dumps({"state":"playing","updated_at":datetime.now(timezone.utc).isoformat()}))
            result = _read_runtime_status({"RF983_PLAYOUT_STATUS_FILE":str(path)}, 30)
            self.assertEqual(result["state"], "playing")
            self.assertFalse(result["stale"])

    def test_runtime_status_reader_rejects_relative_path(self):
        result = _read_runtime_status({"RF983_PLAYOUT_STATUS_FILE":"relative/status.json"}, 30)
        self.assertTrue(result["stale"])
        self.assertEqual(result["state"], "offline")

    def test_runtime_status_reader_rejects_final_symlink(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "real.json"
            target.write_text(json.dumps({"state":"playing","updated_at":datetime.now(timezone.utc).isoformat()}))
            link = Path(root) / "status.json"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            result = _read_runtime_status({"RF983_PLAYOUT_STATUS_FILE":str(link)}, 30)
            self.assertTrue(result["stale"])
            self.assertEqual(result["state"], "offline")

    def test_runtime_status_reader_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as root:
            target_dir = Path(root) / "real"; target_dir.mkdir()
            (target_dir / "status.json").write_text(json.dumps({
                "state":"playing","updated_at":datetime.now(timezone.utc).isoformat()}))
            link_dir = Path(root) / "linked"
            try:
                link_dir.symlink_to(target_dir, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            result = _read_runtime_status({"RF983_PLAYOUT_STATUS_FILE":str(link_dir / "status.json")}, 30)
            self.assertTrue(result["stale"])
            self.assertEqual(result["state"], "offline")

    def test_runtime_status_reader_rejects_oversized_document(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "status.json"
            path.write_text(" " * 64001)
            result = _read_runtime_status({"RF983_PLAYOUT_STATUS_FILE":str(path)}, 30)
            self.assertTrue(result["stale"])
            self.assertEqual(result["state"], "offline")

    def test_live_runtime_status_requires_schema_version(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "live.json"
            path.write_text(json.dumps({"state":"playing","updated_at":datetime.now(timezone.utc).isoformat()}))
            result = _read_runtime_status({"RF983_LIVE_STATUS_FILE":str(path)}, 30)
            self.assertTrue(result["stale"])
            self.assertEqual(result["state"], "offline")

if __name__=="__main__": unittest.main()
