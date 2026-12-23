#!/usr/bin/env python3
"""Fail-closed public-edge preflight for RF983's self-hosted Nginx/Icecast stack."""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping

DEFAULT_NGINX_CONFIG = "/etc/nginx/nginx.conf"
DEFAULT_ICECAST_PORT = 8000
DEFAULT_CONTROL_PORT = 8783
DEFAULT_CERT_DAYS = 30


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _run(command: list[str], run: Callable) -> tuple[bool, str]:
    try:
        result = run(command, capture_output=True, text=True, timeout=15, check=False)
        return result.returncode == 0, (result.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False, ""


def _listen_directives(config: str) -> list[tuple[int, bool]]:
    found: list[tuple[int, bool]] = []
    for line in config.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(r"listen\s+([^;]+);", stripped)
        if not match:
            continue
        args = match.group(1).split()
        endpoint = args[0]
        port_text = endpoint.rsplit(":", 1)[-1] if ":" in endpoint else endpoint
        if not port_text.isdigit():
            continue
        found.append((int(port_text), any(item == "ssl" for item in args[1:])))
    return found


def _certificate_paths(config: str) -> tuple[list[str], list[str]]:
    certificates: list[str] = []
    keys: list[str] = []
    for line in config.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(r"(ssl_certificate|ssl_certificate_key)\s+([^;]+);", stripped)
        if match:
            target = certificates if match.group(1) == "ssl_certificate" else keys
            target.append(match.group(2).strip().strip('"').strip("'"))
    return certificates, keys


def _socket_rows(output: str) -> dict[int, list[str]]:
    sockets: dict[int, list[str]] = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0] != "LISTEN":
            continue
        local = fields[3]
        host, separator, port_text = local.rpartition(":")
        if not separator or not port_text.isdigit():
            continue
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        sockets.setdefault(int(port_text), []).append(host or "*")
    return sockets


def _is_loopback(host: str) -> bool:
    if host in {"*", "0.0.0.0", "::", "[::]"}:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def _server_names(config: str) -> list[str]:
    """Return concrete, non-placeholder Nginx server_name values."""
    names: list[str] = []
    for line in config.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(r"server_name\s+([^;]+);", stripped)
        if match:
            names.extend(match.group(1).split())
    return sorted({name for name in names
                   if name not in {"_", "localhost", "*"}
                   and not name.endswith(".invalid") and "*" not in name})


def evaluate_edge(*, nginx_config: str, socket_output: str,
                  certificate_paths: list[str], key_paths: list[str],
                  certificate_valid: Mapping[str, bool],
                  key_modes: Mapping[str, int], active_services: Mapping[str, bool],
                  certificate_host_valid: Mapping[str, bool] | None = None,
                  icecast_port: int = DEFAULT_ICECAST_PORT,
                  control_port: int = DEFAULT_CONTROL_PORT) -> dict:
    """Evaluate captured host facts without running commands or exposing secrets."""
    checks: list[dict] = []

    directives = _listen_directives(nginx_config)
    tls_listeners = [port for port, ssl in directives if port == 443 and ssl]
    checks.append(_check("nginx_tls_listener", bool(tls_listeners),
                         "Nginx config contains a TLS-enabled 443 listener" if tls_listeners
                         else "Nginx config must contain listen 443 ssl"))

    concrete = _server_names(nginx_config)
    checks.append(_check("nginx_real_server_name", bool(concrete),
                         "a non-placeholder public server_name is configured" if concrete
                         else "replace example/placeholder server_name with the real RF983 domain"))

    hidden_routes = (
        (r"location\s*=\s*/operator\s*\{[^}]*return\s+404\s*;", "operator"),
        (r"location\s+\^~\s+/api/v2/\s*\{[^}]*return\s+404\s*;", "operator API"),
        (r"location\s+\^~\s+/admin/\s*\{[^}]*return\s+404\s*;", "Icecast admin"),
        (r"location\s*=\s*/status\.xsl\s*\{[^}]*return\s+404\s*;", "Icecast status"),
    )
    for pattern, label in hidden_routes:
        protected = re.search(pattern, nginx_config, flags=re.DOTALL) is not None
        checks.append(_check(f"private_route_{label.lower().replace(' ', '_')}", protected,
                             f"{label} route is explicitly hidden" if protected
                             else f"{label} route must return 404 at the public edge"))

    proxy_targets = re.findall(r"proxy_pass\s+https?://([^/;\s]+)", nginx_config)
    proxy_hosts = [target.rsplit("@", 1)[-1].split(":", 1)[0].strip("[]").lower()
                   for target in proxy_targets]
    private_proxies = bool(proxy_hosts) and all(
        host in {"127.0.0.1", "localhost", "::1"} for host in proxy_hosts
    )
    checks.append(_check("private_proxy_upstreams", private_proxies,
                         "all configured proxy upstreams are loopback-only" if private_proxies
                         else "every proxy_pass upstream must target a loopback address"))

    checks.append(_check("nginx_certificate_config", bool(certificate_paths) and bool(key_paths),
                         "TLS certificate and private-key directives are present"
                         if certificate_paths and key_paths
                         else "TLS certificate and private-key directives are required"))

    certs_ok = bool(certificate_paths) and all(
        path in certificate_valid and certificate_valid[path] for path in certificate_paths
    )
    checks.append(_check("tls_certificate_validity", certs_ok,
                         "all configured certificates exist and meet the expiry threshold"
                         if certs_ok else "a configured TLS certificate is missing, unreadable or expires too soon"))

    host_valid = certificate_host_valid or {}
    hostnames_ok = bool(concrete) and all(host_valid.get(name) is True for name in concrete)
    checks.append(_check("tls_certificate_hostname", hostnames_ok,
                         "a configured certificate covers every concrete Nginx server name"
                         if hostnames_ok else "TLS certificate SAN/CN does not cover every configured public server name"))

    keys_ok = bool(key_paths) and all(
        path in key_modes and (key_modes[path] & 0o077) == 0 for path in key_paths
    )
    checks.append(_check("tls_private_key_permissions", keys_ok,
                         "all TLS private keys are not group/world accessible"
                         if keys_ok else "a TLS private key is missing or has unsafe group/world permissions"))

    sockets = _socket_rows(socket_output)
    public_addresses = sockets.get(443, [])
    public_ok = bool(public_addresses) and any(not _is_loopback(host) for host in public_addresses)
    checks.append(_check("public_https_socket", public_ok,
                         "HTTPS is listening on a non-loopback interface" if public_ok
                         else "no public/non-loopback HTTPS listener was found on port 443"))

    for name, port in (("icecast_private_socket", icecast_port),
                       ("control_api_private_socket", control_port)):
        addresses = sockets.get(port, [])
        private_ok = bool(addresses) and all(_is_loopback(host) for host in addresses)
        checks.append(_check(name, private_ok,
                             f"port {port} is bound only to loopback" if private_ok
                             else f"port {port} is missing or exposed beyond loopback"))

    for service in ("nginx", "icecast2"):
        active = active_services.get(service) is True
        checks.append(_check(f"service_{service}", active,
                             f"{service} is active" if active else f"{service} is not active"))

    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "ready": failed == 0,
        "passed": len(checks) - failed,
        "failed": failed,
        "checks": checks,
        "scope": "read-only public-edge configuration and socket preflight; not a firewall, DNS, audio or uptime certification",
    }


def build_report(*, config_path: str = DEFAULT_NGINX_CONFIG,
                 env: Mapping[str, str] | None = None,
                 which: Callable[[str], str | None] = shutil.which,
                 run: Callable = subprocess.run,
                 is_file: Callable[[str | Path], bool] = Path.is_file,
                 stat_path: Callable[[str | Path], os.stat_result] = Path.stat) -> dict:
    values = os.environ if env is None else env
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append(_check(name, ok, detail))

    binaries = {name: which(name) for name in ("nginx", "ss", "systemctl", "openssl")}
    for name, path in binaries.items():
        add(f"binary_{name}", bool(path), f"{name} is installed" if path else f"{name} is not installed")
    if any(not path for path in binaries.values()):
        return {"schema_version": 1, "ready": False, "passed": 0,
                "failed": len(checks), "checks": checks,
                "scope": "read-only public-edge configuration and socket preflight"}

    config = Path(config_path)
    if not is_file(config):
        add("nginx_config_file", False, "Nginx configuration file does not exist")
        return {"schema_version": 1, "ready": False, "passed": 0,
                "failed": len(checks), "checks": checks,
                "scope": "read-only public-edge configuration and socket preflight"}
    add("nginx_config_file", True, "Nginx configuration file exists")

    syntax_ok, _ = _run([binaries["nginx"], "-t", "-c", str(config)], run)
    add("nginx_config_syntax", syntax_ok,
        "nginx -t passed" if syntax_ok else "nginx -t failed")

    dump_ok, dump = _run([binaries["nginx"], "-T", "-c", str(config)], run)
    add("nginx_effective_config", dump_ok,
        "effective Nginx configuration was read successfully" if dump_ok
        else "nginx -T could not read the effective configuration")
    if not dump_ok:
        dump = ""

    certs, keys = _certificate_paths(dump)
    def configured_port(name: str, default: int) -> tuple[int, bool]:
        try:
            value = int(values.get(name, default))
            return value, 1 <= value <= 65535
        except (TypeError, ValueError):
            return default, False

    try:
        cert_days = int(values.get("RF983_TLS_MIN_VALID_DAYS", DEFAULT_CERT_DAYS))
        cert_days_ok = 1 <= cert_days <= 365
    except (TypeError, ValueError):
        cert_days, cert_days_ok = DEFAULT_CERT_DAYS, False
    if not cert_days_ok:
        cert_days = DEFAULT_CERT_DAYS
    add("tls_expiry_threshold", cert_days_ok,
        f"certificate must remain valid for at least {cert_days} days"
        if cert_days_ok else "RF983_TLS_MIN_VALID_DAYS must be an integer from 1 to 365")

    icecast_port, icecast_port_ok = configured_port("RF983_ICECAST_PORT", DEFAULT_ICECAST_PORT)
    control_port, control_port_ok = configured_port("RF983_PORT", DEFAULT_CONTROL_PORT)
    add("configured_ports", icecast_port_ok and control_port_ok,
        "configured local service ports are valid" if icecast_port_ok and control_port_ok
        else "RF983_ICECAST_PORT and RF983_PORT must be integers from 1 to 65535")

    cert_valid: dict[str, bool] = {}
    for path in certs:
        exists = is_file(path)
        valid = False
        if exists:
            valid, _ = _run([binaries["openssl"], "x509", "-in", path, "-noout",
                             "-checkend", str(cert_days * 86400)], run)
        cert_valid[path] = valid

    key_modes: dict[str, int] = {}
    for path in keys:
        try:
            key_modes[path] = stat_path(path).st_mode & 0o777
        except OSError:
            continue

    concrete_names = _server_names(dump)
    certificate_host_valid: dict[str, bool] = {}
    for hostname in concrete_names:
        certificate_host_valid[hostname] = any(
            _run([binaries["openssl"], "x509", "-in", path, "-noout",
                  "-checkhost", hostname], run)[0]
            for path in certs if cert_valid.get(path) is True
        )

    socket_ok, socket_output = _run([binaries["ss"], "-H", "-ltn"], run)
    add("socket_table", socket_ok, "listening TCP sockets were inspected" if socket_ok
        else "ss could not inspect listening TCP sockets")
    active_services: dict[str, bool] = {}
    for service in ("nginx", "icecast2"):
        ok, _ = _run([binaries["systemctl"], "is-active", "--quiet", service], run)
        active_services[service] = ok

    report = evaluate_edge(
        nginx_config=dump, socket_output=socket_output if socket_ok else "",
        certificate_paths=certs, key_paths=keys,
        certificate_valid=cert_valid, key_modes=key_modes,
        active_services=active_services,
        certificate_host_valid=certificate_host_valid,
        icecast_port=icecast_port,
        control_port=control_port,
    )
    report["checks"] = checks + report["checks"]
    report["passed"] = sum(item["ok"] for item in report["checks"])
    report["failed"] = len(report["checks"]) - report["passed"]
    report["ready"] = report["failed"] == 0
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nginx-config", default=DEFAULT_NGINX_CONFIG)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = build_report(config_path=args.nginx_config)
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
