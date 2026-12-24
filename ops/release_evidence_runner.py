#!/usr/bin/env python3
"""Run RF983's production evidence checks and produce one redacted decision."""
from __future__ import annotations
import argparse, hashlib, ipaddress, json, math, os, re, stat, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parents[1]
OPS=ROOT/"ops"
MAX_REPORT_BYTES=2*1024*1024

def _reject_duplicate_json_keys(pairs:list[tuple[str,Any]])->dict[str,Any]:
    """Reject ambiguous duplicate fields in every nested evidence object."""
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key]=value
    return result

_REQUIRED_GO_CHECKS={"host_acceptance","independent_monitor","continuous_stream_soak",
    "concurrent_listener_smoke","media_decode_audit","broadcast_rights_clearance","public_audio_decode",
    "content_governance_clearance","part5_content_evidence_clearance"}

def _reject_symlink_components(path:Path,label:str)->None:
    """Require an absolute path and reject symlinks in every existing component."""
    if not path.is_absolute():
        raise ValueError(f"{label} path must be an absolute path")
    for component in (path,*path.parents):
        try:
            is_link=component.is_symlink()
        except OSError as exc:
            raise PermissionError(f"{label} path components could not be inspected") from exc
        if is_link:
            raise PermissionError(f"{label} path must not contain symbolic links (symbolic-link components are forbidden)")

def _private_directory(path:Path)->None:
    _reject_symlink_components(path,"evidence directory")
    path.mkdir(parents=True,exist_ok=True,mode=0o700)
    _reject_symlink_components(path,"evidence directory")
    if not path.is_dir():
        raise ValueError("evidence output path must be a directory")
    if os.name=="posix" and stat.S_IMODE(path.stat().st_mode)&0o077:
        raise PermissionError("evidence directory must be owner-only (mode 0700)")


def _write_json(path:Path,payload:dict)->None:
    _reject_symlink_components(path.parent,"evidence artifact directory")
    _reject_symlink_components(path,"evidence artifact")
    if not path.parent.is_dir():
        raise ValueError("evidence artifact parent must be a directory")
    if path.exists() and not path.is_file():
        raise ValueError("evidence artifact target must be a regular file")
    temp=path.with_name(path.name+".tmp")
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as handle:
            json.dump(payload,handle,ensure_ascii=False,indent=2); handle.write("\n")
            handle.flush(); os.fsync(handle.fileno())
        os.replace(temp,path)
        if os.name=="posix": os.chmod(path,0o600)
    finally: temp.unlink(missing_ok=True)

def _load_json(path:Path)->dict:
    """Load one bounded regular report and reject duplicate keys recursively."""
    _reject_symlink_components(path,"evidence report")
    flags=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)
    descriptor=os.open(path,flags)
    try:
        info=os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("report must be a regular file")
        if info.st_size>MAX_REPORT_BYTES:
            raise ValueError("report exceeds the 2 MiB limit")
        chunks=[]
        remaining=MAX_REPORT_BYTES+1
        while remaining:
            chunk=os.read(descriptor,min(65536,remaining))
            if not chunk: break
            chunks.append(chunk); remaining-=len(chunk)
        raw=b"".join(chunks)
        if len(raw)>MAX_REPORT_BYTES:
            raise ValueError("report exceeds the 2 MiB limit")
        value=json.loads(raw.decode("utf-8"),object_pairs_hook=_reject_duplicate_json_keys)
    finally:
        os.close(descriptor)
    if not isinstance(value,dict): raise ValueError("report must be a JSON object")
    return value

def _run(command:list[str],env:dict[str,str],timeout:int,stdout=None)->int:
    previous=os.umask(0o077)
    try:
        result=subprocess.run(command,env=env,stdin=subprocess.DEVNULL,
            stdout=stdout if stdout is not None else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=timeout,check=False)
        return result.returncode
    finally: os.umask(previous)

def _failed_report(name:str,code:int|None=None)->dict:
    detail="check did not produce a valid report" if code is None else "check process returned a non-zero exit status"
    return {"ok":False,"generated_at":datetime.now(timezone.utc).isoformat(),
            "checks":[{"name":name,"ok":False,"detail":detail}]}

def _valid_go_report(report:dict)->bool:
    """Accept only a complete, successful production-gate decision."""
    checks=report.get("checks")
    if not isinstance(checks,list) or len(checks)!=len(_REQUIRED_GO_CHECKS):
        return False
    if not all(isinstance(item,dict) and isinstance(item.get("name"),str)
            and item.get("ok") is True for item in checks):
        return False
    names=[item["name"] for item in checks]
    return (report.get("schema_version")==3 and report.get("decision")=="GO"
        and report.get("ok") is True and set(names)==_REQUIRED_GO_CHECKS
        and len(set(names))==len(names))

def _artifact_manifest(files:dict,*,gate_code:int,decision:dict,steps:list)->dict:
    artifacts=[]
    for name in ("host","monitor","soak","listeners","media","rights","audio","content_governance","part5","decision"):
        path=files[name]
        _reject_symlink_components(path,"release evidence artifact")
        if not path.is_file():
            raise OSError(f"release evidence artifact is missing or unsafe: {name}")
        digest=hashlib.sha256()
        size=0
        with path.open("rb") as handle:
            for chunk in iter(lambda:handle.read(1024*1024),b""):
                digest.update(chunk); size+=len(chunk)
        artifacts.append({"name":name,"bytes":size,"sha256":digest.hexdigest()})
    return {"schema_version":1,"generated_at":datetime.now(timezone.utc).isoformat(),
        "decision":decision.get("decision","INVALID"),"gate_exit_code":gate_code,
        "steps":steps,"artifacts":artifacts,
        "scope":"SHA-256 integrity manifest for these local evidence files; hashes do not prove report authenticity or live service health"}

_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_PLACEHOLDER_HOSTS = {"example.com", "example.org", "example.net"}


def _validate_public_stream_url(value: str) -> None:
    """Require the exact public HTTPS listener contract before production probes."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("RF983_PUBLIC_STREAM_URL must be a non-empty HTTPS /stream URL")
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except (TypeError, ValueError):
        raise ValueError("RF983_PUBLIC_STREAM_URL is malformed") from None
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("RF983_PUBLIC_STREAM_URL must use HTTPS and include a public hostname")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("RF983_PUBLIC_STREAM_URL must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("RF983_PUBLIC_STREAM_URL must not contain a query or fragment")
    if parsed.path != "/stream":
        raise ValueError("RF983_PUBLIC_STREAM_URL path must be exactly /stream")
    if port not in (None, 443):
        raise ValueError("RF983_PUBLIC_STREAM_URL must use standard HTTPS port 443")
    host = parsed.hostname.rstrip(".").lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (host in _PLACEHOLDER_HOSTS or host.endswith((".example", ".invalid", ".test", ".localhost", ".local"))
                or len(labels) < 2 or any(not _HOST_LABEL.fullmatch(label) for label in labels)):
            raise ValueError("RF983_PUBLIC_STREAM_URL must use a valid, non-placeholder public DNS hostname")
    else:
        if not address.is_global:
            raise ValueError("RF983_PUBLIC_STREAM_URL must not use a private or non-global IP address")


def run_release_checks(*,stream_url:str,media_root:Path,output_dir:Path,
        soak_seconds:int=300,listeners:int=5,audio_seconds:int=30,
        command_timeout:int=7200,env:dict[str,str]|None=None)->dict:
    """Run all evidence producers in a fresh private directory and invoke the gate."""
    _validate_public_stream_url(stream_url)
    child_env=dict(os.environ if env is None else env)
    rights_required=child_env.get("RF983_REQUIRE_MEDIA_RIGHTS","").strip().lower()
    if rights_required not in {"1","true","yes","on"}:
        raise ValueError("production release requires RF983_REQUIRE_MEDIA_RIGHTS=1 in the runtime environment")
    governance_required=child_env.get("RF983_REQUIRE_CONTENT_GOVERNANCE","").strip().lower()
    if governance_required not in {"1","true","yes","on"}:
        raise ValueError("production release requires RF983_REQUIRE_CONTENT_GOVERNANCE=1 in the runtime environment")
    registry_value=child_env.get("RF983_MEDIA_RIGHTS_REGISTRY","/etc/rf983/media-rights.json").strip()
    if not registry_value:
        raise ValueError("RF983_MEDIA_RIGHTS_REGISTRY must identify the runtime rights registry")
    registry_path=Path(registry_value)
    try:
        _reject_symlink_components(registry_path,"runtime rights registry")
    except PermissionError as exc:
        raise ValueError("runtime rights registry path must not contain symbolic-link components") from exc
    if not registry_path.is_file():
        raise ValueError("runtime rights registry must be an existing regular file")
    if os.name=="posix" and stat.S_IMODE(registry_path.stat().st_mode)&0o077:
        raise PermissionError("runtime rights registry must not have group/world permissions")
    evidence_root_value=child_env.get("RF983_MEDIA_RIGHTS_EVIDENCE_ROOT","").strip()
    if not evidence_root_value:
        raise ValueError("RF983_MEDIA_RIGHTS_EVIDENCE_ROOT must identify the private rights evidence directory")
    rights_evidence_root=Path(evidence_root_value)
    if not rights_evidence_root.is_absolute():
        raise ValueError("RF983_MEDIA_RIGHTS_EVIDENCE_ROOT must be an absolute path")
    _reject_symlink_components(rights_evidence_root,"rights evidence root")
    if not rights_evidence_root.is_dir():
        raise ValueError("RF983_MEDIA_RIGHTS_EVIDENCE_ROOT must be an existing directory")
    if os.name=="posix" and stat.S_IMODE(rights_evidence_root.stat().st_mode)&0o077:
        raise PermissionError("rights evidence root must be owner-only (mode 0700)")
    rights_territory=child_env.get("RF983_MEDIA_RIGHTS_TERRITORY","IN").strip()
    if len(rights_territory)!=2 or not rights_territory.isalpha() or rights_territory.upper()!=rights_territory:
        raise ValueError("RF983_MEDIA_RIGHTS_TERRITORY must be a two-letter uppercase country code")
    _reject_symlink_components(media_root,"media root")
    configured_media_root=child_env.get("RF983_MEDIA_ROOT",str(media_root)).strip()
    if not configured_media_root:
        raise ValueError("RF983_MEDIA_ROOT must match the media root used for release evidence")
    runtime_media_root=Path(configured_media_root)
    _reject_symlink_components(runtime_media_root,"runtime media root")
    if runtime_media_root.resolve() != media_root.resolve():
        raise ValueError("release media_root must exactly match RF983_MEDIA_ROOT used by playout")
    if not media_root.is_dir(): raise ValueError("media root must be an existing directory")
    if not 1<=soak_seconds<=86400 or not 2<=listeners<=100:
        raise ValueError("soak/listener thresholds are outside supported bounds")
    if not 20<=audio_seconds<=86365: raise ValueError("audio_seconds must be between 20 and 86365 so the timeout can include shutdown margin")
    if not max(60,soak_seconds+30,audio_seconds+35)<=command_timeout<=86400:
        raise ValueError("command_timeout must cover selected checks and be <= 86400")
    evidence_root_value=child_env.get("RF983_CONTENT_EVIDENCE_ROOT","").strip()
    if not evidence_root_value:
        raise ValueError("RF983_CONTENT_EVIDENCE_ROOT must identify the protected Part 5 evidence directory")
    evidence_root=Path(evidence_root_value)
    if not evidence_root.is_absolute():
        raise ValueError("RF983_CONTENT_EVIDENCE_ROOT must be an absolute path")
    _reject_symlink_components(evidence_root,"Part 5 content evidence root")
    if not evidence_root.is_dir():
        raise ValueError("RF983_CONTENT_EVIDENCE_ROOT must be an existing directory")
    source_manifest=child_env.get("RF983_SOURCE_PERMISSIONS_MANIFEST","source-permissions.json").strip()
    if not source_manifest:
        raise ValueError("RF983_SOURCE_PERMISSIONS_MANIFEST must not be empty")
    _private_directory(output_dir)
    run_dir=output_dir/("run-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    _private_directory(run_dir)
    child_env["STREAM_URL"]=stream_url; child_env["RF983_PUBLIC_STREAM_URL"]=stream_url
    py=sys.executable
    files={k:run_dir/(k+".json") for k in ("host","monitor","soak","listeners","media","rights","audio","content_governance","part5","decision")}
    steps=[]
    host_tmp=run_dir/"host.stdout.tmp"
    with host_tmp.open("x",encoding="utf-8") as handle:
        try: code=_run([py,str(OPS/"host_acceptance.py")],child_env,min(command_timeout,120),stdout=handle)
        except subprocess.TimeoutExpired: code=124
    try:
        report=_load_json(host_tmp)
        if code!=0: report["ok"]=False
        _write_json(files["host"],report)
    except (OSError,ValueError,json.JSONDecodeError): _write_json(files["host"],_failed_report("host_acceptance",code))
    finally: host_tmp.unlink(missing_ok=True)
    steps.append({"name":"host_acceptance","exit_code":code})
    rights_database=child_env.get("RF983_AUTOMATION_DB", "/var/lib/rf983/automation.sqlite3")
    rights_registry=str(registry_path)
    try:
        rights_code=_run([py,str(OPS/"media_rights.py"),"--database",rights_database,
            "--registry",rights_registry,"--territory",rights_territory,
            "--json-out",str(files["rights"])],child_env,60)
    except subprocess.TimeoutExpired:
        rights_code=124
    rights_integrity_tmp=run_dir/"rights-evidence-integrity.stdout.tmp"
    with rights_integrity_tmp.open("x",encoding="utf-8") as handle:
        try:
            rights_integrity_code=_run([py,str(OPS/"rights_evidence_audit.py"),
                "--registry",rights_registry,"--evidence-root",str(rights_evidence_root)],
                child_env,90,stdout=handle)
        except subprocess.TimeoutExpired:
            rights_integrity_code=124
    try:
        rights_integrity_report=_load_json(rights_integrity_tmp)
        if rights_integrity_code!=0:
            rights_integrity_report["ok"]=False
    except (OSError,ValueError,json.JSONDecodeError):
        rights_integrity_report={"schema_version":1,"ok":False,
            "summary":{"passed":0,"failed":1,"total":1},
            "checks":[{"ok":False,"code":"integrity_audit_unavailable"}]}
        rights_integrity_code=2
    finally:
        rights_integrity_tmp.unlink(missing_ok=True)
    try:
        rights_report=_load_json(files["rights"])
        if rights_code!=0: rights_report["ok"]=False
        rights_report["evidence_file_integrity"]=rights_integrity_report
        if rights_integrity_code!=0: rights_report["ok"]=False
        _write_json(files["rights"],rights_report)
    except (OSError,ValueError,json.JSONDecodeError):
        failed_rights=_failed_report("broadcast_rights_clearance",rights_code)
        failed_rights["evidence_file_integrity"]=rights_integrity_report
        _write_json(files["rights"],failed_rights)
    steps.append({"name":"broadcast_rights_clearance","exit_code":rights_code})
    steps.append({"name":"rights_evidence_file_integrity","exit_code":rights_integrity_code})
    governance_tmp=run_dir/"content-governance.stdout.tmp"
    with governance_tmp.open("x",encoding="utf-8") as handle:
        try:
            governance_code=_run([py,str(OPS/"content_governance_preflight.py"),
                "--database",rights_database,"--media-root",str(media_root),
                "--territory",rights_territory],child_env,60,stdout=handle)
        except subprocess.TimeoutExpired:
            governance_code=124
    try:
        governance_report=_load_json(governance_tmp)
        if governance_code!=0:
            governance_report["ok"]=False
        _write_json(files["content_governance"],governance_report)
    except (OSError,ValueError,json.JSONDecodeError):
        _write_json(files["content_governance"],_failed_report("content_governance_clearance",governance_code))
    finally:
        governance_tmp.unlink(missing_ok=True)
    steps.append({"name":"content_governance_clearance","exit_code":governance_code})
    part5_tmp=run_dir/"part5-readiness.stdout.tmp"
    with part5_tmp.open("x",encoding="utf-8") as handle:
        try:
            part5_code=_run([py,str(OPS/"part5_launch_readiness.py"),
                "--database",rights_database,"--media-root",str(media_root),
                "--rights-registry",rights_registry,"--territory",rights_territory,
                "--evidence-root",str(evidence_root),
                "--source-permissions-manifest",source_manifest],
                child_env,90,stdout=handle)
        except subprocess.TimeoutExpired:
            part5_code=124
    try:
        part5_report=_load_json(part5_tmp)
        if part5_code!=0:
            part5_report["ok"]=False
            part5_report["part5_ready"]=False
        _write_json(files["part5"],part5_report)
    except (OSError,ValueError,json.JSONDecodeError):
        _write_json(files["part5"],_failed_report("part5_content_evidence_clearance",part5_code))
    finally:
        part5_tmp.unlink(missing_ok=True)
    steps.append({"name":"part5_content_evidence_clearance","exit_code":part5_code})
    commands=[
      ("monitor",[py,str(OPS/"continuous_monitor.py"),"--once","--report",str(files["monitor"])],120),
      ("soak",[py,str(OPS/"stream_soak_test.py"),"--duration",str(soak_seconds),"--report",str(files["soak"])],min(command_timeout,soak_seconds+45)),
      ("listeners",[py,str(OPS/"listener_load_test.py"),"--listeners",str(listeners),"--report",str(files["listeners"])],min(command_timeout,120)),
      ("media",[py,str(OPS/"media_audit.py"),str(media_root),"--json-out",str(files["media"])],command_timeout),
      ("audio",[py,str(OPS/"audio_stream_probe.py"),"--duration",str(audio_seconds),"--timeout",str(audio_seconds+15),"--max-silence-seconds",child_env.get("RF983_WATCHDOG_MAX_SILENCE_SECONDS","3"),"--report",str(files["audio"])],min(command_timeout,audio_seconds+30))]
    for name,command,timeout in commands:
        try: code=_run(command,child_env,timeout)
        except subprocess.TimeoutExpired: code=124
        try:
            report=_load_json(files[name])
            if code!=0:
                report["ok"]=False
                if name=="monitor":
                    report["checks"]=[{"name":"runner_exit","ok":False,"detail":"monitor process failed"}]
                elif name=="media":
                    total=report.get("total")
                    if isinstance(total,int) and not isinstance(total,bool) and total>0:
                        report["passed"]=0
                        report["failed"]=total
            _write_json(files[name],report)
        except (OSError,ValueError,json.JSONDecodeError): _write_json(files[name],_failed_report(name,code))
        steps.append({"name":name,"exit_code":code})
    # Evidence producers run sequentially. Estimate their actual bounded
    # timeouts so a long audio soak does not make unrelated reports appear fresh
    # for eight full command_timeout windows.
    producer_timeouts = (
        min(command_timeout, 120),                 # host acceptance
        60,                                        # broadcast rights
        90,                                        # rights evidence-file integrity audit
        60,                                        # content governance
        90,                                        # complete Part 5 rights/catalogue/source evidence
        120,                                       # independent monitor
        min(command_timeout, soak_seconds + 45),  # stream soak
        min(command_timeout, 120),                 # listener smoke
        command_timeout,                           # media audit
        min(command_timeout, audio_seconds + 30),  # public audio decode
    )
    estimated_run_seconds = sum(producer_timeouts) + 180
    max_age_hours = min(720, max(24, (estimated_run_seconds + 3599) // 3600 + 1))
    gate=[py,str(OPS/"production_gate.py"),
      "--host-report",str(files["host"]),"--monitor-report",str(files["monitor"]),
      "--soak-report",str(files["soak"]),"--listener-report",str(files["listeners"]),
      "--media-report",str(files["media"]),"--rights-report",str(files["rights"]),
      "--rights-territory",rights_territory,"--audio-report",str(files["audio"]),
      "--content-governance-report",str(files["content_governance"]),
      "--part5-report",str(files["part5"]),
      "--min-soak-seconds",str(soak_seconds),"--min-listeners",str(listeners),
      "--min-audio-seconds",str(audio_seconds),"--max-age-hours",str(max_age_hours),"--max-silence-seconds",child_env.get("RF983_WATCHDOG_MAX_SILENCE_SECONDS","3"),"--report",str(files["decision"])]
    try: gate_code=_run(gate,child_env,120)
    except subprocess.TimeoutExpired: gate_code=124
    try: decision=_load_json(files["decision"])
    except (OSError,ValueError,json.JSONDecodeError):
        decision=_failed_report("production_gate",gate_code); _write_json(files["decision"],decision); gate_code=2
    if gate_code==0 and not _valid_go_report(decision):
        decision=_failed_report("production_gate",gate_code)
        _write_json(files["decision"],decision)
        gate_code=2
    manifest=_artifact_manifest(files,gate_code=gate_code,decision=decision,steps=steps)
    manifest_path=run_dir/"integrity-manifest.json"
    _write_json(manifest_path,manifest)
    return {"ok":gate_code==0 and _valid_go_report(decision),"gate_exit_code":gate_code,
      "steps":steps,"decision_report":str(files["decision"]),
      "integrity_manifest":str(manifest_path),"evidence_directory":str(run_dir),
      "note":"Evidence files are private local artifacts; review them on the RF983 host."}

def main()->int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media-root",default="/var/lib/rf983/media")
    parser.add_argument("--output-dir",default="/var/lib/rf983/release-evidence")
    parser.add_argument("--soak-seconds",type=int,default=300)
    parser.add_argument("--listeners",type=int,default=5)
    parser.add_argument("--audio-seconds",type=int,default=30)
    parser.add_argument("--command-timeout",type=int,default=7200)
    args=parser.parse_args()
    try:
        result=run_release_checks(stream_url=(os.environ.get("RF983_PUBLIC_STREAM_URL") or os.environ.get("STREAM_URL","")).strip(),
          media_root=Path(args.media_root),output_dir=Path(args.output_dir),
          soak_seconds=args.soak_seconds,listeners=args.listeners,
          audio_seconds=args.audio_seconds,command_timeout=args.command_timeout)
    except (OSError,ValueError) as exc:
        print(f"RF983 release checks could not start: {exc}",file=sys.stderr); return 2
    print(json.dumps(result,indent=2)); return 0 if result["ok"] else 1

if __name__=="__main__": raise SystemExit(main())
