import subprocess,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from effective_systemd_audit import audit_effective_units,UNIT_POLICY,PROPERTIES
def good(unit):
 p=UNIT_POLICY[unit]; v={"LoadState":"loaded","FragmentPath":f"/etc/systemd/system/{unit}","NeedDaemonReload":"no","User":"rf983","Group":"rf983","NoNewPrivileges":"yes","PrivateTmp":"yes","ProtectSystem":"strict","ProtectHome":"yes","UMask":"0077","Restart":p["restart"] or "no","ReadWritePaths":" ".join(sorted(p["rw"])),"ReadOnlyPaths":" ".join(sorted(p["ro"])),"Type":p.get("type","simple"),"NotifyAccess":p.get("notify_access","main"),"WatchdogUSec":p.get("watchdog","0")}
 return "".join(f"{k}={v[k]}\n" for k in PROPERTIES)
class EffectiveSystemdAuditTests(unittest.TestCase):
 def test_all_units_pass(self):
  def run(c,**kw): return subprocess.CompletedProcess(c,0,good(c[-1]),"")
  r=audit_effective_units(run); self.assertTrue(r["ready"],r["checks"]); self.assertEqual(len(UNIT_POLICY),6)
 def test_weakened_dropin_fails(self):
  def run(c,**kw): return subprocess.CompletedProcess(c,0,good(c[-1]).replace("ProtectSystem=strict","ProtectSystem=full"),"")
  r=audit_effective_units(run); self.assertFalse(r["ready"]); self.assertIn("rf983-control.service_ProtectSystem",[x["name"] for x in r["checks"] if not x["ok"]])
 def test_extra_writable_path_fails(self):
  def run(c,**kw):
   o=good(c[-1])
   if c[-1]=="rf983-playout.service": o=o.replace("ReadWritePaths=/var/lib/rf983","ReadWritePaths=/var/lib/rf983 /etc")
   return subprocess.CompletedProcess(c,0,o,"")
  r=audit_effective_units(run); self.assertFalse(r["ready"]); self.assertIn("rf983-playout.service_ReadWritePaths",[x["name"] for x in r["checks"] if not x["ok"]])
 def test_root_identity_fails(self):
  def run(c,**kw): return subprocess.CompletedProcess(c,0,good(c[-1]).replace("User=rf983","User=root"),"")
  r=audit_effective_units(run); self.assertFalse(r["ready"]); self.assertIn("rf983-control.service_User",[x["name"] for x in r["checks"] if not x["ok"]])
 def test_timeout_fails_closed(self):
  def run(c,**kw): raise subprocess.TimeoutExpired(c,kw.get("timeout"))
  r=audit_effective_units(run); self.assertFalse(r["ready"]); self.assertEqual(r["failed"],len(UNIT_POLICY))
 def test_disabled_effective_playout_watchdog_fails(self):
  def run(c,**kw):
   output=good(c[-1])
   if c[-1]=="rf983-playout.service": output=output.replace("WatchdogUSec=30s","WatchdogUSec=0")
   return subprocess.CompletedProcess(c,0,output,"")
  r=audit_effective_units(run); self.assertFalse(r["ready"]); self.assertIn("rf983-playout.service_WatchdogUSec",[x["name"] for x in r["checks"] if not x["ok"]])
 def test_missing_properties_fail_closed(self):
  def run(c,**kw): return subprocess.CompletedProcess(c,0,"LoadState=loaded\n","")
  r=audit_effective_units(run); self.assertFalse(r["ready"]); self.assertTrue(any(x["name"].endswith("_properties_complete") and not x["ok"] for x in r["checks"]))
if __name__=="__main__": unittest.main()
