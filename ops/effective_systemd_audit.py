#!/usr/bin/env python3
"""Audit effective loaded systemd security properties for RF983 services."""
from __future__ import annotations
import argparse,json,subprocess
from typing import Callable
UNIT_POLICY={
"rf983-control.service":{"restart":"on-failure","rw":{"/var/lib/rf983"},"ro":set()},
"rf983-playout.service":{"restart":"on-failure","rw":{"/var/lib/rf983"},"ro":{"/opt/rf983/Broadcast-Engine"},"type":"notify","notify_access":"main","watchdog":"30s"},
"rf983-monitor.service":{"restart":"always","rw":{"/var/lib/rf983"},"ro":{"/opt/rf983/Broadcast-Engine"}},
"rf983-watchdog.service":{"restart":"always","rw":{"/var/lib/rf983","/var/log/rf983"},"ro":set()},
"rf983-backup.service":{"restart":None,"rw":{"/var/backups/rf983"},"ro":{"/var/lib/rf983"}},
"rf983-media-backup.service":{"restart":None,"rw":{"/var/backups/rf983/media"},"ro":{"/var/lib/rf983/media"},},
"rf983-egress.service":{"restart":None,"rw":{"/var/lib/rf983"},"ro":{"/opt/rf983/Broadcast-Engine"}}}
PROPERTIES=("LoadState","FragmentPath","NeedDaemonReload","User","Group","NoNewPrivileges","PrivateTmp","ProtectSystem","ProtectHome","UMask","Restart","ReadWritePaths","ReadOnlyPaths","Type","NotifyAccess","WatchdogUSec")
def parse_properties(output):
 result={}
 for line in output.splitlines():
  key,sep,value=line.partition("=")
  if sep and key in PROPERTIES: result[key]=value.strip()
 return result
def _paths(value): return {x.lstrip("-") for x in value.split() if x}
def audit_effective_units(runner:Callable=subprocess.run,*,timeout:float=8.0,unit_dir:str="/etc/systemd/system"):
 checks=[]
 def add(name,ok,detail): checks.append({"name":name,"ok":bool(ok),"detail":detail})
 for unit,policy in UNIT_POLICY.items():
  try:
   result=runner(["systemctl","show","--no-pager","--property="+",".join(PROPERTIES),unit],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,timeout=timeout,check=False)
   queried=result.returncode==0; values=parse_properties(result.stdout or "") if queried else {}
  except(OSError,subprocess.SubprocessError): queried,values=False,{}
  add(unit+"_query",queried,"effective properties queried" if queried else "systemd query failed")
  if not queried: continue
  missing=set(PROPERTIES)-values.keys()
  add(unit+"_properties_complete",not missing,"required properties available" if not missing else "required properties missing")
  if missing: continue
  expected={"LoadState":"loaded","FragmentPath":f"{unit_dir.rstrip('/')}/{unit}","NeedDaemonReload":"no","User":"rf983","Group":"rf983","ProtectSystem":"strict","UMask":"0077"}
  for key,wanted in expected.items():
   actual=values[key].lower() if key in {"LoadState","NeedDaemonReload","ProtectSystem","UMask"} else values[key]
   add(unit+"_"+key,actual==wanted,key+" matches RF983 policy" if actual==wanted else key+" violates RF983 policy")
  if policy.get("type"):
   for key,wanted in (("Type",policy["type"]),("NotifyAccess",policy["notify_access"]),("WatchdogUSec",policy["watchdog"])):
    ok=values[key]==wanted
    add(unit+"_"+key,ok,key+" matches RF983 watchdog policy" if ok else key+" violates RF983 watchdog policy")
  for key in ("NoNewPrivileges","PrivateTmp","ProtectHome"):
   ok=values[key].lower() in {"yes","true","1"}
   add(unit+"_"+key,ok,key+" enabled" if ok else key+" must be enabled")
  if policy["restart"] is not None:
   ok=values["Restart"]==policy["restart"]
   add(unit+"_Restart",ok,"restart policy matches" if ok else "effective restart policy differs")
  rw=_paths(values["ReadWritePaths"])==policy["rw"]; ro=_paths(values["ReadOnlyPaths"])==policy["ro"]
  add(unit+"_ReadWritePaths",rw,"writable paths match allowlist" if rw else "writable paths exceed or differ from allowlist")
  add(unit+"_ReadOnlyPaths",ro,"read-only paths match policy" if ro else "read-only paths differ from policy")
 failed=sum(not x["ok"] for x in checks)
 return {"schema_version":1,"ready":failed==0,"passed":len(checks)-failed,"failed":failed,"checks":checks,"scope":"read-only effective systemd property audit for seven RF983 services; drop-in effects included; no service changes or audio/uptime certification"}
def main():
 p=argparse.ArgumentParser(description=__doc__); p.add_argument("--unit-dir",default="/etc/systemd/system"); p.add_argument("--json",action="store_true"); a=p.parse_args()
 r=audit_effective_units(unit_dir=a.unit_dir)
 if a.json: print(json.dumps(r,indent=2))
 else:
  for x in r["checks"]: print(f"[{'PASS' if x['ok'] else 'FAIL'}] {x['name']}: {x['detail']}")
  print(f"Summary: {r['passed']} passed, {r['failed']} failed"); print(r["scope"])
 return 0 if r["ready"] else 1
if __name__=="__main__": raise SystemExit(main())
}
