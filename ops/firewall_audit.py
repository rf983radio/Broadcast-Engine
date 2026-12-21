#!/usr/bin/env python3
"""Read-only, fail-closed audit of the RF983 host's UFW inbound policy."""
from __future__ import annotations
import argparse, json, re, shutil, subprocess, sys
from typing import Callable

_ALLOWED_ACTIONS = {"ALLOW", "LIMIT"}

def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}

def evaluate_ufw(status: str, *, ssh_port: int = 22) -> dict:
    """Evaluate captured UFW verbose status without executing commands."""
    lines = [line.strip() for line in status.splitlines() if line.strip()]
    checks = []
    active = any(re.fullmatch(r"Status:\s*active", line, re.IGNORECASE) for line in lines)
    checks.append(_check("ufw_active", active, "UFW is active" if active else "UFW must be active"))
    default_line = next((line for line in lines if line.lower().startswith("default:")), "")
    defaults = {name: value.lower() for value, name in re.findall(
        r"(deny|reject|allow)\s+\((incoming|routed|outgoing)\)", default_line, re.IGNORECASE)}
    incoming_ok = defaults.get("incoming") in {"deny", "reject"}
    routed_ok = defaults.get("routed") in {"deny", "reject"}
    checks.append(_check("default_incoming_deny", incoming_ok,
        "default inbound policy denies traffic" if incoming_ok else "default incoming policy must be deny or reject"))
    checks.append(_check("default_routed_deny", routed_ok,
        "default routed policy denies forwarding" if routed_ok else "default routed policy must be deny or reject"))
    allowed_ports = {f"{ssh_port}/tcp", "80/tcp", "443/tcp"}
    unexpected, parsed_rules = [], 0
    ssh_rule_present = False
    for original in lines:
        line = re.sub(r"^\[\s*\d+\]\s*", "", original)
        tokens = line.split()
        idx = next((i for i, token in enumerate(tokens) if token.upper() in _ALLOWED_ACTIONS), None)
        if idx is None or idx + 1 >= len(tokens) or tokens[idx + 1].upper() not in {"IN", "FWD"}:
            continue
        direction = tokens[idx + 1].upper()
        parsed_rules += 1
        rule = re.sub(r"\s*\(v6\)$", "", tokens[0].rstrip(","), flags=re.IGNORECASE)
        match = re.fullmatch(r"([0-9,]+)/tcp", rule, re.IGNORECASE)
        ports = {f"{part}/tcp" for part in match.group(1).split(",")} if match else set()
        if direction == "IN" and f"{ssh_port}/tcp" in ports:
            ssh_rule_present = True
        if direction == "FWD" or not ports or not ports.issubset(allowed_ports):
            unexpected.append(original)
    rules_ok = not unexpected
    checks.append(_check("inbound_allowlist", rules_ok,
        "all inbound allow/limit rules are explicit SSH/HTTP/HTTPS TCP ports" if rules_ok
        else "unsupported or unexpected inbound allow/forward rule(s): " + "; ".join(unexpected[:8])))
    checks.append(_check("ssh_access_rule", ssh_rule_present,
        f"an explicit inbound TCP rule exists for SSH port {ssh_port}" if ssh_rule_present
        else f"an explicit inbound TCP allow/limit rule for SSH port {ssh_port} is required"))
    checks.append(_check("rules_detected", parsed_rules > 0,
        f"inspected {parsed_rules} inbound allow/limit rule(s)" if parsed_rules
        else "no inbound allow/limit rules were found; verify SSH access"))
    failed = sum(not item["ok"] for item in checks)
    return {"schema_version": 1, "ready": failed == 0, "passed": len(checks)-failed,
            "failed": failed, "checks": checks,
            "scope": "read-only UFW policy audit; does not inspect raw nftables/iptables rules, upstream provider firewalls, NAT, or prove public reachability"}

def build_report(*, ssh_port: int = 22, which: Callable[[str], str | None] = shutil.which,
                 run: Callable = subprocess.run) -> dict:
    binary = which("ufw")
    if not binary:
        return evaluate_ufw("")
    try:
        result = run([binary, "status", "verbose"], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return evaluate_ufw("")
    return evaluate_ufw(result.stdout or "", ssh_port=ssh_port) if result.returncode == 0 else evaluate_ufw("")

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh-port", type=int, default=22)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.ssh_port <= 65535:
        parser.error("--ssh-port must be from 1 to 65535")
    report = build_report(ssh_port=args.ssh_port)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed")
        print(report["scope"])
    return 0 if report["ready"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
