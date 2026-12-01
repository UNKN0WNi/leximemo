import os
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from leximemo.models import MemoryState, ReviewLog, Word, iso, utcnow
from leximemo.storage import Store


class StorageTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(prefix="leximemo_test_", suffix=".db")
        os.close(fd)
        os.remove(self.path)
        self.store = Store(self.path)

    def tearDown(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_add_and_get_word(self):
        word = Word(id="abundant", term="abundant", meaning="丰富的")
        self.assertTrue(self.store.add_word(word))
        self.assertFalse(self.store.add_word(word))  # 重复导入跳过
        found = self.store.get_word("abundant")
        self.assertEqual(found.meaning, "丰富的")
        state = self.store.get_state("abundant")
        self.assertIsNotNone(state)
        self.assertEqual(state.state, "new")

    def test_import_csv(self):
        csv_path = self.path + ".csv"
        with open(csv_path, "w", encoding="utf-8") as fh:
            fh.write("term,meaning,phonetic,tags\n")
            fh.write("ample,充足的,/ˈæmpl/,近义词\n")
            fh.write("vivid,生动的,/ˈvɪvɪd/,形容词\n")
        try:
            self.assertEqual(self.store.import_csv(csv_path), 2)
            self.assertEqual(self.store.stats()["words"], 2)
        finally:
            os.remove(csv_path)

    def test_save_state_and_due(self):
        word = Word(id="w", term="word", meaning="单词")
        self.store.add_word(word)
        state = self.store.get_state("word")
        state.stability = 3.0
        state.due = iso(utcnow() - timedelta(days=1))
        self.store.save_state(state)
        due = self.store.list_due(now=utcnow())
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0][0].term, "word")
        self.assertEqual(self.store.stats()["due"], 1)

    def test_review_log(self):
        word = Word(id="w", term="word", meaning="单词")
        self.store.add_word(word)
        self.store.add_log(
            ReviewLog(
                word_id=word.id,
                reviewed_at=iso(utcnow()),
                rating=3,
                correctness=0.8,
                confusion=0.2,
                interval_before=1.0,
                interval_after=3.0,
                source="llm",
            )
        )
        self.assertEqual(self.store.stats()["reviews"], 1)

    def test_cache(self):
        self.assertIsNone(self.store.cache_get("k"))
        self.store.cache_set("k", '{"ok": true}')
        self.assertEqual(self.store.cache_get("k"), '{"ok": true}')

    def test_scheduler_config_persistence_and_reset(self):
        self.assertIsNone(self.store.get_scheduler_config())
        self.store.set_scheduler_config({"growth": 2.2, "target_retention": 0.95})
        self.assertEqual(
            self.store.get_scheduler_config(), {"growth": 2.2, "target_retention": 0.95}
        )
        # 重新打开同一个库，配置仍在
        reopened = Store(self.path)
        self.assertEqual(reopened.get_scheduler_config()["growth"], 2.2)
        reopened.reset_scheduler_config()
        self.assertIsNone(reopened.get_scheduler_config())

    def test_scheduler_config_bad_json_returns_none(self):
        self.store.set_setting("scheduler_config", "not-json")
        self.assertIsNone(self.store.get_scheduler_config())


if __name__ == "__main__":
    unittest.main()
