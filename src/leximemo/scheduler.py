"""可配置的记忆调度器：DSR/FSRS 风格，所有系数外置。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from .models import MemoryState, ReviewResult, iso, parse_iso, utcnow

AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4

INITIAL_STABILITY = {AGAIN: 0.4, HARD: 1.0, GOOD: 2.5, EASY: 6.0}
INITIAL_DIFFICULTY = {AGAIN: 6.0, HARD: 5.5, GOOD: 5.0, EASY: 4.5}
GRADE_MULTIPLIER = {HARD: 0.4, GOOD: 1.0, EASY: 1.8}
DIFFICULTY_STEP = {AGAIN: 1.0, HARD: 0.3, GOOD: 0.0, EASY: -0.3}


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass
class SchedulerConfig:
    """记忆曲线控制台：改这里就是在改你的记忆曲线。"""

    target_retention: float = 0.90   # 目标保留率，越高复习越密
    decay: str = "power"             # power | exponential
    decay_power: float = 1.0         # 幂律陡峭度，越大衰减越快
    growth: float = 1.6              # 成功回忆后稳定性增长系数
    lapse_factor: float = 0.35       # 遗忘后稳定性保留比例
    min_stability: float = 0.25      # 稳定性下限（天）
    max_interval_days: float = 365.0
    interference_weight: float = 0.8 # LLM 语义混淆的惩罚权重

    def __post_init__(self) -> None:
        if not 0.0 < self.target_retention < 1.0:
            raise ValueError("target_retention 必须落在 (0, 1)")
        if self.decay not in ("power", "exponential"):
            raise ValueError("decay 只能是 'power' 或 'exponential'")
        if self.decay_power <= 0:
            raise ValueError("decay_power 必须大于 0")


class Scheduler:
    def __init__(self, config: Optional[SchedulerConfig] = None):
        self.config = config or SchedulerConfig()

    def retention(self, state: MemoryState, now: Optional[datetime] = None) -> float:
        """复习前的可提取性预测 R(t)。S 定义为 R 降到 90% 所需天数。"""
        if state.last_review is None or state.stability <= 0:
            return 1.0
        now = now or utcnow()
        last = parse_iso(state.last_review)
        if last is None:
            return 1.0
        elapsed_days = max(0.0, (now - last).total_seconds() / 86400.0)
        s = state.stability
        if self.config.decay == "power":
            # (1 + t/(9S))^-p ；p=1 时 R(S)=0.9
            return (1.0 + elapsed_days / (9.0 * s)) ** (-self.config.decay_power)
        # 指数：0.9^(t/S)
        return 0.9 ** (elapsed_days / s)

    def next_interval(self, state: MemoryState) -> float:
        """按目标保留率反解下次间隔（天）。"""
        s = max(state.stability, self.config.min_stability)
        if self.config.decay == "power":
            interval = 9.0 * s * (
                self.config.target_retention ** (-1.0 / self.config.decay_power) - 1.0
            )
        else:
            interval = s * math.log(self.config.target_retention) / math.log(0.9)
        return round(clamp(interval, self.config.min_stability, self.config.max_interval_days), 4)

    def review(
        self,
        state: MemoryState,
        rating: int,
        now: Optional[datetime] = None,
        confusion: float = 0.0,
        source: str = "user",
    ) -> ReviewResult:
        """记录一次复习，原地更新 state 并返回结果。"""
        if rating not in (AGAIN, HARD, GOOD, EASY):
            raise ValueError("rating 必须是 1/2/3/4")
        now = now or utcnow()
        c = clamp(confusion, 0.0, 1.0)
        r_before = self.retention(state, now)
        old_s = state.stability
        d = state.difficulty

        if state.reps == 0 or old_s <= 0:
            new_s = max(
                self.config.min_stability,
                INITIAL_STABILITY[rating] * (1.0 - 0.5 * c),
            )
            d = INITIAL_DIFFICULTY[rating]
        elif rating == AGAIN:
            new_s = max(
                self.config.min_stability,
                old_s * self.config.lapse_factor * (1.0 - 0.5 * c),
            )
            d += DIFFICULTY_STEP[AGAIN]
        else:
            # 越接近遗忘边缘时成功回忆，稳定性增长越大；难度/混淆越高，增长越少
            growth_factor = (
                self.config.growth
                * GRADE_MULTIPLIER[rating]
                * (1.0 - r_before)
                * ((11.0 - d) / 10.0)
                * (1.0 - c)
            )
            new_s = max(self.config.min_stability, old_s * (1.0 + growth_factor))
            d += DIFFICULTY_STEP[rating]

        d = clamp(d + self.config.interference_weight * c, 1.0, 10.0)
        state.difficulty = round(d, 4)
        state.stability = round(new_s, 4)
        state.reps += 1
        state.lapses += 1 if rating == AGAIN else 0
        state.last_review = iso(now)

        interval = self.next_interval(state)
        state.due = iso(now + timedelta(days=interval))
        state.state = "relearning" if rating == AGAIN else (
            "review" if state.reps >= 2 else "learning"
        )
        return ReviewResult(
            state=state,
            interval_days=interval,
            retention_before=round(r_before, 4),
            rating_used=rating,
        )


def calibrate_rating(correctness: float, confusion: float = 0.0) -> int:
    """把 LLM 的 0-1 正确度映射为 1-4 评分；高混淆再降一档。"""
    if correctness >= 0.9:
        rating = EASY
    elif correctness >= 0.7:
        rating = GOOD
    elif correctness >= 0.4:
        rating = HARD
    else:
        rating = AGAIN
    if confusion >= 0.7 and rating > AGAIN:
        rating -= 1
    return rating
