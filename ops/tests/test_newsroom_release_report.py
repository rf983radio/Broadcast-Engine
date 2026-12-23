import sys, unittest
from datetime import datetime
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"ops"))
from newsroom_release_report import classify_release
class ReleaseTests(unittest.TestCase):
 def setUp(self):
  self.now=datetime.fromisoformat("2026-12-23T05:00:00+00:00")
  self.row={"id":"n1","start_at":"2026-12-23T10:00:00+05:30","duration_seconds":600,"playback_status":None,"completed_at":None}
 def test_future(self):
  self.assertEqual(classify_release(self.row,datetime.fromisoformat("2026-12-23T04:00:00+00:00"))["state"],"scheduled")
 def test_due_is_not_broadcast(self):
  x=classify_release(self.row,datetime.fromisoformat("2026-12-23T04:35:00+00:00")); self.assertEqual(x["state"],"due_or_pending"); self.assertEqual(x["playout_state"],"not_attempted")
 def test_expired_unconfirmed(self):
  x=classify_release(self.row,self.now); self.assertEqual(x["state"],"missed_or_unconfirmed")
 def test_completed_requires_timestamp(self):
  x=classify_release({**self.row,"playback_status":"completed"},self.now); self.assertEqual(x["state"],"completion_record_incomplete")
 def test_playout_completion(self):
  x=classify_release({**self.row,"playback_status":"completed","completed_at":"2026-12-23T04:08:00+00:00"},self.now); self.assertEqual(x["state"],"playout_completed")
 def test_failure(self):
  self.assertEqual(classify_release({**self.row,"playback_status":"failed"},self.now)["state"],"playout_failed")
 def test_duration(self):
  with self.assertRaises(ValueError): classify_release({**self.row,"duration_seconds":599},self.now)
 def test_timezone(self):
  with self.assertRaises(ValueError): classify_release({**self.row,"start_at":"2026-12-23T10:00:00"},self.now)
if __name__=="__main__": unittest.main()
