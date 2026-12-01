import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from leximemo.llm import MiniMaxClient, _parse_json_object


class OfflineLLMTests(unittest.TestCase):
    def setUp(self):
        self.no_env = os.path.join(tempfile.gettempdir(), "__leximemo_missing_env__")
        self.client = MiniMaxClient(api_key="", dotenv_path=self.no_env)

    def test_offline_enrich_and_grade(self):
        self.assertFalse(self.client.available)
        enriched = self.client.enrich("abundant", "丰富的")
        self.assertTrue(enriched["offline"])
        graded = self.client.grade_answer("abundant", "丰富的", "丰富的")
        self.assertTrue(graded["offline"])
        self.assertEqual(graded["confusion"], 0.0)

    def test_parse_json_with_code_fence(self):
        text = '```json\n{"correctness": 0.9, "confusion": 0.1}\n```'
        data = _parse_json_object(text)
        self.assertEqual(data["correctness"], 0.9)

    def test_parse_json_with_surrounding_text(self):
        data = _parse_json_object('好的：{"a": 1} 完毕')
        self.assertEqual(data["a"], 1)


if __name__ == "__main__":
    unittest.main()
