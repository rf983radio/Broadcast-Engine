import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playout import decoder_command, encoder_command, validate_source_url


class PlayoutCommandTests(unittest.TestCase):
    def test_encoder_is_one_icecast_mp3_output(self):
        url = "icecast://source:secret@example.test:8000/live"
        command = encoder_command(url)
        self.assertEqual(command[-3:], ["-f", "mp3", url])
        self.assertIn("pipe:0", command)
        self.assertIn("128k", command)

    def test_encoder_rejects_non_icecast_and_missing_credentials(self):
        for value in ("https://example.test/live", "icecast://example.test:8000/live",
                      "icecast://source:pass@example.test/live"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                encoder_command(value)

    def test_decoder_emits_fixed_pcm_for_persistent_encoder(self):
        command = decoder_command(Path("/media/song.mp3"))
        self.assertIn("s16le", command)
        self.assertIn("44100", command)
        self.assertIn("pipe:1", command)
        self.assertIn("-re", command)

    def test_url_query_and_fragment_rejected(self):
        with self.assertRaises(ValueError):
            validate_source_url("icecast://source:pass@example.test:8000/live?token=x")


if __name__ == "__main__":
    unittest.main()
