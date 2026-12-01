import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from leximemo.tts import DEFAULT_TTS_MODEL, MiniMaxTTS, TTSError


class FakeCache:
    def __init__(self, audio=None):
        self.audio = audio
        self.saved = None

    def audio_get(self, key):
        return self.audio

    def audio_set(self, key, data, content_type):
        self.saved = (key, data, content_type)


class TTSOfflineTests(unittest.TestCase):
    def setUp(self):
        self.no_env = os.path.join(tempfile.gettempdir(), "__leximemo_missing_env__")

    def test_offline_raises(self):
        client = MiniMaxTTS(api_key="", dotenv_path=self.no_env)
        self.assertFalse(client.available)
        with self.assertRaises(TTSError):
            client.synthesize("abundant")

    def test_cache_hit_without_key(self):
        cache = FakeCache(b"fake mp3")
        client = MiniMaxTTS(api_key="", dotenv_path=self.no_env, cache=cache)
        self.assertEqual(client.synthesize("abundant"), b"fake mp3")
        self.assertEqual(client.model, DEFAULT_TTS_MODEL)

    def test_empty_text(self):
        client = MiniMaxTTS(api_key="x", dotenv_path=self.no_env)
        with self.assertRaises(TTSError):
            client.synthesize("   ")


if __name__ == "__main__":
    unittest.main()
