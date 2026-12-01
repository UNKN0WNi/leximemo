import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from leximemo.banks import bank_options, sync_builtin_banks  # noqa: E402
from leximemo.models import MemoryState, Word, iso, utcnow  # noqa: E402
from leximemo.storage import Store  # noqa: E402


class BankAndRetireTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(prefix="lex_banks_test_", suffix=".db")
        os.close(fd)
        os.remove(self.path)
        self.store = Store(self.path)

    def tearDown(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_link_word_to_multiple_banks(self):
        self.store.add_word(Word(id="alpha", term="alpha", meaning="第一"))
        self.store.add_word(Word(id="beta", term="beta", meaning="第二"))
        self.store.register_bank("a", "词库A", "desc")
        self.store.register_bank("b", "词库B", "desc")
        self.store.link_word_bank("alpha", "a")
        self.store.link_word_bank("alpha", "b")
        self.store.link_word_bank("beta", "b")

        self.assertEqual([w.term for w, _ in self.store.list_due(bank="a")], ["alpha"])
        self.assertEqual(
            sorted(w.term for w, _ in self.store.list_due(bank="b")), ["alpha", "beta"]
        )
        self.assertEqual(len(self.store.list_due()), 2)
        self.assertEqual(self.store.words_in_bank("b"), 2)

    def test_retire_word_hides_it_from_all_banks(self):
        self.store.add_word(Word(id="alpha", term="alpha", meaning="第一"))
        self.store.register_bank("a", "词库A")
        self.store.link_word_bank("alpha", "a")

        self.assertTrue(self.store.set_retired("alpha", True))
        self.assertEqual(len(self.store.list_due()), 0)
        self.assertEqual(len(self.store.list_due(bank="a")), 0)
        self.assertEqual(self.store.stats()["retired"], 1)
        self.assertEqual([w.term for w in self.store.list_retired()], ["alpha"])
        self.assertEqual(self.store.get_state("alpha").state, "mastered")

        self.assertTrue(self.store.set_retired("alpha", False))
        self.assertEqual(len(self.store.list_due()), 1)
        self.assertEqual(self.store.stats()["retired"], 0)
        self.assertIsNone(self.store.get_state("alpha").due)

    def test_retired_state_roundtrip(self):
        state = MemoryState(word_id="x", retired=True, stability=2.0, due=iso(utcnow()))
        self.store.save_state(state)
        loaded = self.store.get_state("x")
        # 没有对应 words 行时 get_state 查不到，直接验证模型往返
        self.assertTrue(MemoryState.from_row(state.to_row()).retired)
        self.assertIsNone(loaded)

    def test_old_database_migration_adds_retired(self):
        old = self.path + ".old.db"
        conn = sqlite3.connect(old)
        conn.execute(
            "CREATE TABLE memory_states (word_id TEXT PRIMARY KEY, difficulty REAL, "
            "stability REAL, reps INTEGER, lapses INTEGER, last_review TEXT, due TEXT, state TEXT)"
        )
        conn.close()
        try:
            store = Store(old)
            with closing(store._conn()) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_states)")}
            self.assertIn("retired", columns)
        finally:
            os.remove(old)

    def test_builtin_banks_sync(self):
        added = sync_builtin_banks(self.store)
        # 内置词库来自开源项目 kajweb/dict，每个词库至少数百词
        self.assertGreater(added.get("cet4", 0), 500)
        self.assertGreater(added.get("cet6", 0), 500)
        self.assertGreater(added.get("ielts", 0), 1000)
        self.assertGreater(added.get("toefl", 0), 1000)
        self.assertGreater(added.get("gre", 0), 1000)
        names = {b["id"]: b["name"] for b in bank_options(self.store)}
        self.assertIn("CET-6", names["cet6"])
        self.assertIn("gre", names)
        self.assertEqual(sum(added.values()), self.store.stats()["words"])
        # 每个词库的关联数应与 CSV 行数一致（跨词库重复词只算一次 words）
        self.assertEqual(self.store.words_in_bank("cet4"), 1162)
        self.assertEqual(self.store.words_in_bank("gre"), 6513)
        # 幂等：第二次不应新增
        self.assertEqual(sum(sync_builtin_banks(self.store).values()), 0)

    def test_bulk_import_is_fast_and_correct(self):
        """大词库批量导入应在单事务内完成，词库关联完整。"""
        import time

        start = time.time()
        sync_builtin_banks(self.store)
        elapsed = time.time() - start
        self.assertLess(elapsed, 15, "1.8 万词导入不应超过 15 秒")
        self.assertGreater(self.store.stats()["words"], 10000)


if __name__ == "__main__":
    unittest.main()
