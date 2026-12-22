from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLOUD = ROOT / "cloud"


class CloudScaffoldTests(unittest.TestCase):
    def test_compose_keeps_web_listener_on_loopback(self):
        compose = (CLOUD / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn('127.0.0.1:', compose)
        self.assertNotIn('"80:80"', compose)
        self.assertNotIn('"3306:3306"', compose)
        self.assertNotIn('"6379:6379"', compose)

    def test_compose_requires_database_secrets(self):
        compose = (CLOUD / "compose.yaml").read_text(encoding="utf-8")
        for name in ("MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD", "MYSQL_DATABASE", "MYSQL_USER"):
            self.assertIn("${" + name + ":?", compose)

    def test_example_env_contains_placeholders_not_real_secrets(self):
        env = (CLOUD / ".env.example").read_text(encoding="utf-8")
        self.assertIn("REPLACE_WITH_UNIQUE_RANDOM_DATABASE_PASSWORD", env)
        self.assertIn("REPLACE_WITH_DIFFERENT_RANDOM_ROOT_PASSWORD", env)

    def test_console_does_not_embed_credentials_or_claim_live_storage(self):
        app = (CLOUD / "console" / "app.js").read_text(encoding="utf-8")
        html = (CLOUD / "console" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("Bearer ", app)
        self.assertIn("Not available", html)
        self.assertIn("Not verified", html)
        self.assertIn("Not connected", html)

    def test_workspace_link_accepts_https_only(self):
        app = (CLOUD / "console" / "app.js").read_text(encoding="utf-8")
        self.assertIn('parsed.protocol === "https:"', app)


if __name__ == "__main__":
    unittest.main()
