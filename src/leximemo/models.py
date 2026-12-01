"""数据模型：单词、记忆状态、复习日志。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    return datetime.fromisoformat(value)


@dataclass
class Word:
    id: str
    term: str
    meaning: str
    phonetic: str = ""
    tags: List[str] = field(default_factory=list)
    note: str = ""
    created_at: Optional[str] = None

    def to_row(self) -> tuple:
        return (
            self.id,
            self.term,
            self.meaning,
            self.phonetic,
            json.dumps(self.tags, ensure_ascii=False),
            self.note,
            self.created_at or iso(utcnow()),
        )

    @classmethod
    def from_row(cls, row: tuple) -> "Word":
        return cls(
            id=row[0],
            term=row[1],
            meaning=row[2],
            phonetic=row[3] or "",
            tags=json.loads(row[4]) if row[4] else [],
            note=row[5] or "",
            created_at=row[6],
        )

    def note_dict(self) -> Dict[str, Any]:
        if not self.note:
            return {}
        try:
            return json.loads(self.note)
        except (ValueError, TypeError):
            return {"raw": self.note}


@dataclass
class MemoryState:
    word_id: str
    difficulty: float = 5.0
    stability: float = 0.0
    reps: int = 0
    lapses: int = 0
    last_review: Optional[str] = None
    due: Optional[str] = None
    state: str = "new"
    retired: bool = False  # 太简单：永久移出复习队列

    def to_row(self) -> tuple:
        return (
            self.word_id,
            self.difficulty,
            self.stability,
            self.reps,
            self.lapses,
            self.last_review,
            self.due,
            self.state,
            int(self.retired),
        )

    @classmethod
    def from_row(cls, row: tuple) -> "MemoryState":
        return cls(
            word_id=row[0],
            difficulty=row[1],
            stability=row[2],
            reps=row[3],
            lapses=row[4],
            last_review=row[5],
            due=row[6],
            state=row[7] or "new",
            retired=bool(row[8]) if len(row) > 8 else False,
        )


@dataclass
class ReviewLog:
    word_id: str
    reviewed_at: str
    rating: int
    correctness: Optional[float] = None
    confusion: Optional[float] = None
    interval_before: float = 0.0
    interval_after: float = 0.0
    source: str = "user"

    def to_row(self) -> tuple:
        return (
            self.word_id,
            self.reviewed_at,
            self.rating,
            self.correctness,
            self.confusion,
            self.interval_before,
            self.interval_after,
            self.source,
        )


@dataclass
class ReviewResult:
    state: MemoryState
    interval_days: float
    retention_before: float
    rating_used: int
