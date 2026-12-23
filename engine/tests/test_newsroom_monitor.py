import unittest
from newsroom_monitor import inspect_releases

class NewsroomMonitorTests(unittest.TestCase):
 def row(self,**changes):
  value={"schedule_id":"slot-1","news_id":"story-1","starts_at":"2026-12-23T10:00:00+05:30","ends_at":"2026-12-23T10:10:00+05:30","governance_state":"approved","validation_state":"passed","broadcast_state":"not_broadcast"}
  value.update(changes); return value
 def test_future_is_scheduled_not_broadcast(self):
  x=inspect_releases([self.row()],now="2026-12-23T04:00:00Z")
  self.assertEqual(x["items"][0]["release_state"],"scheduled"); self.assertEqual(x["summary"]["broadcast_confirmed"],0)
 def test_expired_without_confirmation_is_blocked(self):
  x=inspect_releases([self.row()],now="2026-12-23T05:00:00Z")
  self.assertIn("slot_ended_without_broadcast_confirmation",x["items"][0]["blockers"])
 def test_missing_reference_is_blocked(self):
  x=inspect_releases([self.row(news_id=None)],now="2026-12-23T04:00:00Z")
  self.assertIn("missing_news_reference",x["items"][0]["blockers"])
 def test_validation_failure_is_blocked(self):
  x=inspect_releases([self.row(validation_state="failed")],now="2026-12-23T04:00:00Z")
  self.assertIn("validation_failed",x["items"][0]["blockers"])
 def test_explicit_broadcast_is_separate(self):
  x=inspect_releases([self.row(broadcast_state="broadcast")],now="2026-12-23T04:00:00Z")
  self.assertEqual(x["summary"]["broadcast_confirmed"],1)
 def test_timezone_required(self):
  with self.assertRaises(ValueError): inspect_releases([self.row(starts_at="2026-12-23T10:00:00")])
 def test_duplicate_ids_rejected(self):
  with self.assertRaises(ValueError): inspect_releases([self.row(),self.row()])
 def test_unknown_governance_fails_closed(self):
  x=inspect_releases([self.row(governance_state="maybe")],now="2026-12-23T04:00:00Z")
  self.assertIn("governance_unknown",x["items"][0]["blockers"])
if __name__=="__main__": unittest.main()
