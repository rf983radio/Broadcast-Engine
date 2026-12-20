import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from host_acceptance import evaluate_runtime_status
class HostAcceptanceTests(unittest.TestCase):
    def test_fresh_playing_and_on_air_pass(self):
        now=datetime.now(timezone.utc)
        for state in ("playing","on_air"):
            self.assertTrue(evaluate_runtime_status({"state":state,"updated_at":now.isoformat(),"stale":False},now=now)[0])
    def test_idle_stale_and_invalid_fail(self):
        now=datetime.now(timezone.utc)
        for snapshot in (
            {"state":"idle","updated_at":now.isoformat(),"stale":False},
            {"state":"playing","updated_at":now.isoformat(),"stale":True},
            {"state":"playing","updated_at":"bad","stale":False},
        ):
            self.assertFalse(evaluate_runtime_status(snapshot,now=now)[0])
    def test_old_heartbeat_fails(self):
        now=datetime.now(timezone.utc)
        old={"state":"playing","updated_at":(now-timedelta(minutes=2)).isoformat(),"stale":False}
        self.assertFalse(evaluate_runtime_status(old,now=now)[0])
if __name__=="__main__": unittest.main()
