import sys, unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from firewall_audit import evaluate_ufw, build_report

GOOD = """Status: active
Logging: on (low)
Default: deny (incoming), deny (routed), allow (outgoing)
New profiles: skip

To                         Action      From
--                         ------      ----
22/tcp                     LIMIT IN    Anywhere
80/tcp                     ALLOW IN    Anywhere
443/tcp                    ALLOW IN    Anywhere
22/tcp (v6)                LIMIT IN    Anywhere (v6)
80/tcp (v6)                ALLOW IN    Anywhere (v6)
443/tcp                    ALLOW IN    Anywhere (v6)
"""

class FirewallAuditTests(unittest.TestCase):
    def test_explicit_policy_passes(self):
        report = evaluate_ufw(GOOD)
        self.assertTrue(report["ready"], report["checks"])
        self.assertEqual(report["failed"], 0)
    def test_inactive_firewall_fails(self):
        self.assertFalse(evaluate_ufw(GOOD.replace("Status: active", "Status: inactive"))["ready"])
    def test_default_allow_incoming_fails(self):
        self.assertFalse(evaluate_ufw(GOOD.replace("deny (incoming)", "allow (incoming)"))["ready"])
    def test_default_allow_routed_fails(self):
        self.assertFalse(evaluate_ufw(GOOD.replace("deny (routed)", "allow (routed)"))["ready"])
    def test_public_icecast_port_fails(self):
        self.assertFalse(evaluate_ufw(GOOD + "8000/tcp ALLOW IN Anywhere\n")["ready"])
    def test_control_api_port_fails(self):
        self.assertFalse(evaluate_ufw(GOOD + "8783/tcp ALLOW IN Anywhere\n")["ready"])
    def test_service_alias_fails_closed(self):
        self.assertFalse(evaluate_ufw(GOOD + "Nginx Full ALLOW IN Anywhere\n")["ready"])
    def test_forwarding_rule_fails(self):
        self.assertFalse(evaluate_ufw(GOOD + "8000/tcp ALLOW FWD Anywhere\n")["ready"])
    def test_missing_ssh_rule_fails(self):
        status = "\\n".join(line for line in GOOD.splitlines() if not line.startswith("22/tcp"))
        self.assertFalse(evaluate_ufw(status)["ready"])
    def test_custom_ssh_port_passes(self):
        self.assertTrue(evaluate_ufw(GOOD.replace("22/tcp", "2222/tcp"), ssh_port=2222)["ready"])
    def test_custom_ssh_port_does_not_allow_default_ssh(self):
        status = GOOD.replace("22/tcp", "2222/tcp") + "22/tcp ALLOW IN Anywhere\n"
        self.assertFalse(evaluate_ufw(status, ssh_port=2222)["ready"])
    def test_empty_status_fails_closed(self):
        self.assertFalse(evaluate_ufw("")["ready"])
    def test_command_failure_fails_closed(self):
        report = build_report(which=lambda _: "/usr/sbin/ufw",
                              run=Mock(return_value=Mock(returncode=1, stdout="Status: inactive")))
        self.assertFalse(report["ready"])

if __name__ == "__main__":
    unittest.main()
