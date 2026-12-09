"""SQLite 持久化：学习状态、复习日志、LLM 缓存。"""
from __future__ import annotations

import csv
import json
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import MemoryState, ReviewLog, Word, iso, parse_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS words (
  id TEXT PRIMARY KEY,
  term TEXT UNIQUE NOT NULL,
  meaning TEXT NOT NULL,
  phonetic TEXT,
  tags TEXT,
  note TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS memory_states (
  word_id TEXT PRIMARY KEY,
  difficulty REAL DEFAULT 5.0,
  stability REAL DEFAULT 0.0,
  reps INTEGER DEFAULT 0,
  lapses INTEGER DEFAULT 0,
  last_review TEXT,
  due TEXT,
  state TEXT DEFAULT 'new',
  retired INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS banks (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  builtin INTEGER DEFAULT 0,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS word_banks (
  word_id TEXT NOT NULL,
  bank_id TEXT NOT NULL,
  PRIMARY KEY (word_id, bank_id)
);
CREATE TABLE IF NOT EXISTS review_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  word_id TEXT NOT NULL,
  reviewed_at TEXT NOT NULL,
  rating INTEGER,
  correctness REAL,
  confusion REAL,
  interval_before REAL,
  interval_after REAL,
  source TEXT
);
CREATE TABLE IF NOT EXISTS llm_cache (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audio_cache (
  key TEXT PRIMARY KEY,
  audio BLOB NOT NULL,
  content_type TEXT NOT NULL,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_due ON memory_states(due);
CREATE INDEX IF NOT EXISTS idx_logs_word ON review_logs(word_id);
CREATE INDEX IF NOT EXISTS idx_word_banks_bank ON word_banks(bank_id);
"""


def default_db_path() -> str:
    """默认数据库放在用户主目录，避免项目目录被清理/重置时丢失学习进度。"""
    return str(Path.home() / ".leximemo" / "leximemo.db")


def resolve_db_path(path: str | None = None, legacy: str | None = None) -> str:
    """确定数据库路径：显式 path 优先；否则用用户目录默认路径。

    从项目内旧路径迁移：当用户目录还没有数据库、而旧的 leximemo.db 存在时，
    把它复制到新位置，保住已有进度。迁移只做一次，之后只读新路径。
    """
    if path:
        target = Path(path).expanduser()
    else:
        target = Path(default_db_path())
        old = Path(legacy).expanduser() if legacy else Path("leximemo.db")
        if not target.exists() and old.exists() and old.resolve() != target.resolve():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(old), str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    return str(target)


class Store:
    def __init__(self, path: str = "leximemo.db"):
        self.path = path
        self.init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        with closing(self._conn()) as conn:
            conn.executescript(SCHEMA)
            # 兼容旧库：补列，不重建表
            columns = {row[1] for row in conn.execute("PRAGMA table_info(memory_states)")}
            if "retired" not in columns:
                conn.execute("ALTER TABLE memory_states ADD COLUMN retired INTEGER DEFAULT 0")
            # 已移除默认词库：不再注册 default，也不再把单词自动归入任何词库。
            # 词库归属完全由 banks/manifest.json 定义、sync_builtin_banks 导入。
            conn.commit()

    # ---------- 词库 ----------
    def register_bank(self, bank_id: str, name: str, description: str = "",
                      builtin: bool = True) -> None:
        with closing(self._conn()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO banks (id,name,description,builtin,created_at) "
                "VALUES (?,?,?,?,?)",
                (bank_id, name, description, int(builtin), iso(datetime.now(timezone.utc))),
            )
            conn.commit()

    def link_word_bank(self, term: str, bank_id: str) -> None:
        with closing(self._conn()) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO word_banks (word_id,bank_id) "
                "SELECT id, ? FROM words WHERE term=?",
                (bank_id, term),
            )
            conn.commit()

    def list_banks(self) -> List[Dict]:
        with closing(self._conn()) as conn:
            rows = conn.execute(
                "SELECT b.id, b.name, b.description, b.builtin, "
                "(SELECT COUNT(*) FROM word_banks wb WHERE wb.bank_id=b.id) AS count "
                "FROM banks b ORDER BY b.builtin DESC, b.id"
            ).fetchall()
        return [dict(r) for r in rows]

    def words_in_bank(self, bank_id: str) -> int:
        with closing(self._conn()) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM word_banks WHERE bank_id=?", (bank_id,)
            ).fetchone()[0]

    # ---------- 单词 ----------
    def add_word(self, word: Word) -> bool:
        with closing(self._conn()) as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO words "
                "(id,term,meaning,phonetic,tags,note,created_at) VALUES (?,?,?,?,?,?,?)",
                word.to_row(),
            )
            inserted = cur.rowcount > 0
            conn.execute(
                "INSERT OR IGNORE INTO memory_states (word_id) VALUES (?)", (word.id,)
            )
            conn.commit()
            return inserted

    def import_csv(self, path: str, bank: Optional[str] = None) -> int:
        """CSV 列：term,meaning,phonetic,tags（tags 用 | 分隔）。bank 指定时归入该词库。

        整批在单个连接/事务内完成，避免逐词开连接导致的大词库导入缓慢。
        返回本次实际新增的单词数。
        """
        count = 0
        now_s = iso(datetime.now(timezone.utc))
        with closing(self._conn()) as conn:
            with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    term = (row.get("term") or "").strip()
                    meaning = (row.get("meaning") or "").strip()
                    if not term or not meaning:
                        continue
                    tags = [t.strip() for t in (row.get("tags") or "").split("|") if t.strip()]
                    word = Word(
                        id=term.lower(),
                        term=term,
                        meaning=meaning,
                        phonetic=(row.get("phonetic") or "").strip(),
                        tags=tags,
                    )
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO words "
                        "(id,term,meaning,phonetic,tags,note,created_at) VALUES (?,?,?,?,?,?,?)",
                        word.to_row(),
                    )
                    if cur.rowcount > 0:
                        count += 1
                    conn.execute(
                        "INSERT OR IGNORE INTO memory_states (word_id) VALUES (?)", (word.id,)
                    )
                    if bank:
                        conn.execute(
                            "INSERT OR IGNORE INTO word_banks (word_id,bank_id) VALUES (?,?)",
                            (word.id, bank),
                        )
            conn.commit()
        return count

    def get_word(self, term: str) -> Optional[Word]:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT * FROM words WHERE term=?", (term,)).fetchone()
            return Word.from_row(tuple(row)) if row else None

    def all_words(self) -> List[Word]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT * FROM words ORDER BY term").fetchall()
            return [Word.from_row(tuple(r)) for r in rows]

    def set_note(self, term: str, note: str) -> None:
        with closing(self._conn()) as conn:
            conn.execute("UPDATE words SET note=? WHERE term=?", (note, term))
            conn.commit()

    # ---------- 记忆状态 ----------
    def get_state(self, term: str) -> Optional[MemoryState]:
        with closing(self._conn()) as conn:
            row = conn.execute(
                "SELECT ms.* FROM memory_states ms "
                "JOIN words w ON w.id=ms.word_id WHERE w.term=?",
                (term,),
            ).fetchone()
            return MemoryState.from_row(tuple(row)) if row else None

    def save_state(self, state: MemoryState) -> None:
        with closing(self._conn()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO memory_states "
                "(word_id,difficulty,stability,reps,lapses,last_review,due,state,retired) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                state.to_row(),
            )
            conn.commit()

    def list_due(self, now: Optional[datetime] = None, limit: int = 50,
                 bank: Optional[str] = None) -> List[Tuple[Word, MemoryState]]:
        """返回到期单词；bank 为 None 表示全部词库；已标记 retired 的永不返回。"""
        now_s = iso(now) if now else iso(datetime.now(timezone.utc))
        sql = (
            "SELECT w.*, ms.difficulty, ms.stability, ms.reps, ms.lapses, "
            "ms.last_review, ms.due, ms.state, ms.retired "
            "FROM memory_states ms JOIN words w ON w.id=ms.word_id "
        )
        params: List = []
        if bank:
            sql += "JOIN word_banks wb ON wb.word_id=w.id AND wb.bank_id=? "
            params.append(bank)
        sql += (
            "WHERE COALESCE(ms.retired,0)=0 AND (ms.due IS NULL OR ms.due <= ?) "
            "ORDER BY ms.due ASC LIMIT ?"
        )
        params.extend([now_s, limit])
        with closing(self._conn()) as conn:
            rows = conn.execute(sql, params).fetchall()
        result = []
        for r in rows:
            w = Word.from_row(tuple(r)[:7])
            s = MemoryState.from_row((
                w.id, r["difficulty"], r["stability"], r["reps"], r["lapses"],
                r["last_review"], r["due"], r["state"], r["retired"],
            ))
            result.append((w, s))
        return result

    # ---------- 太简单 / 移除 ----------
    def set_retired(self, term: str, retired: bool = True) -> bool:
        """标记/取消标记「太简单，不再复习」。返回是否确实改动了一行。"""
        with closing(self._conn()) as conn:
            cur = conn.execute(
                "UPDATE memory_states SET retired=?, "
                "state=CASE WHEN ?=1 THEN 'mastered' ELSE 'new' END, "
                "due=CASE WHEN ?=1 THEN NULL ELSE due END "
                "WHERE word_id=(SELECT id FROM words WHERE term=?)",
                (int(retired), int(retired), int(retired), term),
            )
            conn.commit()
            return cur.rowcount > 0

    def list_retired(self) -> List[Word]:
        with closing(self._conn()) as conn:
            rows = conn.execute(
                "SELECT w.* FROM words w JOIN memory_states ms ON ms.word_id=w.id "
                "WHERE COALESCE(ms.retired,0)=1 ORDER BY w.term"
            ).fetchall()
        return [Word.from_row(tuple(r)) for r in rows]

    # ---------- 日志与统计 ----------
    def add_log(self, log: ReviewLog) -> None:
        with closing(self._conn()) as conn:
            conn.execute(
                "INSERT INTO review_logs (word_id,reviewed_at,rating,correctness,confusion,"
                "interval_before,interval_after,source) VALUES (?,?,?,?,?,?,?,?)",
                log.to_row(),
            )
            conn.commit()

    def stats(self) -> Dict[str, int]:
        now = datetime.now(timezone.utc)
        with closing(self._conn()) as conn:
            due_rows = conn.execute(
                "SELECT due FROM memory_states WHERE COALESCE(retired,0)=0"
            ).fetchall()
            retired = conn.execute(
                "SELECT COUNT(*) FROM memory_states WHERE COALESCE(retired,0)=1"
            ).fetchone()[0]
            total = conn.execute("SELECT COUNT(*) FROM words").fetchone()[0]
            return {
                "words": total,
                "active": total - retired,
                "retired": retired,
                "reviews": conn.execute("SELECT COUNT(*) FROM review_logs").fetchone()[0],
                "due": sum(
                    1 for (value,) in due_rows
                    if value is None or (parse_iso(value) or now) <= now
                ),
                "cache": conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0],
            }

    # ---------- LLM 缓存 ----------
    def cache_get(self, key: str) -> Optional[str]:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT value FROM llm_cache WHERE key=?", (key,)).fetchone()
            return row[0] if row else None

    def cache_set(self, key: str, value: str) -> None:
        with closing(self._conn()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache (key,value,created_at) VALUES (?,?,?)",
                (key, value, iso(datetime.now().astimezone())),
            )
            conn.commit()

    # ---------- 用户设置 ----------
    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with closing(self._conn()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)", (key, str(value))
            )
            conn.commit()

    def get_scheduler_config(self) -> Optional[Dict]:
        """读取用户保存的记忆曲线配置；未保存过返回 None。"""
        raw = self.get_setting("scheduler_config")
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except (ValueError, TypeError):
            return None

    def set_scheduler_config(self, config: Dict) -> None:
        self.set_setting("scheduler_config", json.dumps(config, ensure_ascii=False))

    def reset_scheduler_config(self) -> None:
        with closing(self._conn()) as conn:
            conn.execute("DELETE FROM settings WHERE key='scheduler_config'")
            conn.commit()

    def count_new_words_today(self) -> int:
        """今日已学习的新词数：区间为 0 的复习日志即首次学习。"""
        today = datetime.now().astimezone().date()
        with closing(self._conn()) as conn:
            rows = conn.execute(
                "SELECT reviewed_at, interval_before FROM review_logs"
            ).fetchall()
        count = 0
        for reviewed_at, interval_before in rows:
            if interval_before not in (0, 0.0):
                continue
            dt = parse_iso(reviewed_at)
            if dt and dt.astimezone().date() == today:
                count += 1
        return count

    # ---------- 音频缓存 ----------
    def audio_get(self, key: str) -> Optional[bytes]:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT audio FROM audio_cache WHERE key=?", (key,)).fetchone()
            return bytes(row[0]) if row and row[0] else None

    def audio_set(self, key: str, data: bytes, content_type: str = "audio/mpeg") -> None:
        with closing(self._conn()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO audio_cache (key,audio,content_type,created_at) "
                "VALUES (?,?,?,?)",
                (key, sqlite3.Binary(data), content_type, iso(datetime.now().astimezone())),
            )
            conn.commit()
