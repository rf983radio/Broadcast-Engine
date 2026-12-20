import json, sys, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor_status import read_report

class MonitorReportTests(unittest.TestCase):
    def setUp(self): self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/"report.json"
    def tearDown(self): self.tmp.cleanup()
    def sample(self):
        return {"ok":True,"status":"healthy","checked_at":"2026-12-20T10:00:00+00:00",
          "checks":[{"name":n,"ok":True,"detail":"ok"} for n in ("runtime_heartbeat","control_api","public_stream")],
          "history":[{"event":"incident_opened","status":"degraded","at":"2026-12-20T09:00:00Z","occurrences":3,"url":"private"}],
          "configuration":{"public_stream_configured":True,"private_url":"secret"},"stream_url":"secret"}
    def test_healthy_report_is_allowlisted(self):
        self.path.write_text(json.dumps(self.sample()))
        r=read_report(self.path,now=datetime(2026,12,20,10,0,30,tzinfo=timezone.utc))
        self.assertEqual(r["state"],"healthy"); self.assertEqual(len(r["checks"]),3)
        self.assertNotIn("stream_url",r); self.assertNotIn("detail",r["checks"][0])
        self.assertNotIn("url",r["history"][0]); self.assertNotIn("private_url",r["configuration"])
    def test_stale_report_fails_closed(self):
        self.path.write_text(json.dumps(self.sample()))
        r=read_report(self.path,now=datetime(2026,12,20,10,5,tzinfo=timezone.utc),max_age=60)
        self.assertEqual(r["state"],"stale"); self.assertFalse(r["ok"])
    def test_missing_and_invalid_report_are_unavailable(self):
        self.assertFalse(read_report(self.path)["available"])
        self.path.write_text('{"checks":[]}')
        self.assertFalse(read_report(self.path)["available"])
    def test_future_and_timezone_naive_timestamps_are_unavailable(self):
        data=self.sample()
        data["checked_at"]="2026-12-20T10:10:00+00:00"
        self.path.write_text(json.dumps(data))
        future=read_report(self.path,now=datetime(2026,12,20,10,0,tzinfo=timezone.utc))
        self.assertFalse(future["available"])
        data["checked_at"]="2026-12-20T10:00:00"
        self.path.write_text(json.dumps(data))
        naive=read_report(self.path,now=datetime(2026,12,20,10,0,tzinfo=timezone.utc))
        self.assertFalse(naive["available"])

    def test_history_is_bounded_and_bad_rows_skipped(self):
        data=self.sample(); data["history"]=[{"event":"unknown","status":"healthy","at":"x"}]+data["history"]*150
        self.path.write_text(json.dumps(data))
        r=read_report(self.path,now=datetime(2026,12,20,10,0,tzinfo=timezone.utc))
        self.assertLessEqual(len(r["history"]),100)
if __name__ == "__main__": unittest.main()
