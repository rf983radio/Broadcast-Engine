import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from content_governance_admin import build_parser, run


class ContentGovernanceAdminCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "song.mp3").write_bytes(b"synthetic-audio")
        self.database = self.root / "automation.sqlite3"

    def parse(self, *args):
        return build_parser().parse_args([
            "--database", str(self.database),
            "--media-root", str(self.media), *args
        ])

    def test_register_asset_command_creates_quarantined_record(self):
        args = self.parse("register-asset", "--asset-type", "music",
            "--asset-id", "track-1", "--media-path", "song.mp3",
            "--metadata-json", '{"language":"en"}', "--actor", "operator")
        result = run(args)
        self.assertEqual(result["asset_id"], "track-1")
        self.assertEqual(result["state"], "quarantined")

    def test_rights_status_command_parses(self):
        args = self.parse("set-rights-status", "--rights-id", "rights-1",
            "--status", "revoked", "--actor", "operator")
        self.assertEqual(args.rights_status, "revoked")


if __name__ == "__main__":
    unittest.main()
