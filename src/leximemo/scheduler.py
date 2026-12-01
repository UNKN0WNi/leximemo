"""可配置的记忆调度器：DSR/FSRS 风格，所有系数外置。"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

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


# 记忆曲线控制台：每个参数的展示信息与合法范围（供 UI 与后端校验共用）。
# kind: float | choice；choices 为选项列表；min/max/step 仅 float 使用。
PARAM_SPECS: List[Dict[str, Any]] = [
    {
        "key": "target_retention", "label": "目标保留率", "kind": "float",
        "min": 0.50, "max": 0.99, "step": 0.01,
        "desc": "希望复习时仍能记住的概率。调高→间隔变短、复习更密；调低→间隔变长、更省时间但忘得更多。",
    },
    {
        "key": "decay", "label": "遗忘曲线类型", "kind": "choice",
        "choices": [
            {"value": "power", "label": "幂律（推荐，更贴合真实遗忘）"},
            {"value": "exponential", "label": "指数（衰减更快、更简单）"},
        ],
        "desc": "记忆随时间衰减的形状。幂律前期快后期慢，指数是固定比例衰减。",
    },
    {
        "key": "decay_power", "label": "曲线陡峭度", "kind": "float",
        "min": 0.30, "max": 3.0, "step": 0.05,
        "desc": "遗忘曲线的陡峭程度。越大→忘得越快、复习越密；仅在幂律曲线下生效。",
    },
    {
        "key": "growth", "label": "成功增长系数", "kind": "float",
        "min": 0.50, "max": 4.0, "step": 0.1,
        "desc": "答对之后记忆稳定性的增长幅度。越大→间隔拉得越长、复习越少；觉得太轻松可调高。",
    },
    {
        "key": "lapse_factor", "label": "遗忘保留比例", "kind": "float",
        "min": 0.05, "max": 0.90, "step": 0.05,
        "desc": "选「忘了」后保留多少稳定性。越小→惩罚越重、更快再见；调高则忘一次影响小一些。",
    },
    {
        "key": "min_stability", "label": "最小稳定性（天）", "kind": "float",
        "min": 0.10, "max": 7.0, "step": 0.05,
        "desc": "稳定性下限，也就是最短复习间隔。防止刚学的词间隔被压得过短。",
    },
    {
        "key": "max_interval_days", "label": "最长间隔（天）", "kind": "float",
        "min": 30, "max": 1095, "step": 5,
        "desc": "复习间隔的上限，防止记得很好的词隔太久才出现。",
    },
    {
        "key": "interference_weight", "label": "混淆惩罚权重", "kind": "float",
        "min": 0.0, "max": 3.0, "step": 0.1,
        "desc": "LLM 判定近义词混淆时，对难度的加重程度。设 0 表示忽略混淆，只按对错排期。",
    },
]


def default_config_dict() -> Dict[str, Any]:
    """返回默认配置的可序列化字典。"""
    return asdict(SchedulerConfig())


def normalize_config(raw: Dict[str, Any]) -> Tuple[SchedulerConfig, List[str]]:
    """把用户输入的配置字典校验、裁剪到合法范围，返回 (配置, 被修正的字段说明列表)。

    未提供的字段沿用默认值；未知字段忽略。任何用户输入都不会让构造抛异常。
    """
    defaults = default_config_dict()
    merged = dict(defaults)
    fixed: List[str] = []
    spec_by_key = {s["key"]: s for s in PARAM_SPECS}

    for key, spec in spec_by_key.items():
        if key not in raw:
            continue
        value = raw[key]
        if spec["kind"] == "choice":
            allowed = [c["value"] for c in spec["choices"]]
            if value in allowed:
                merged[key] = value
            else:
                fixed.append(f"{spec['label']} 值无效，已恢复默认")
        else:
            try:
                num = float(value)
            except (TypeError, ValueError):
                fixed.append(f"{spec['label']} 不是数字，已恢复默认")
                continue
            low, high = spec["min"], spec["max"]
            if not math.isfinite(num):
                fixed.append(f"{spec['label']} 不是有效数字，已恢复默认")
                continue
            if num < low or num > high:
                fixed.append(f"{spec['label']} 已限制在 {low}–{high} 之间")
            merged[key] = round(clamp(num, low, high), 4)

    # SchedulerConfig 的 __post_init__ 仍做最终守卫（保留率 0-1、decay 枚举等）
    try:
        config = SchedulerConfig(**{
            f.name: merged[f.name] for f in fields(SchedulerConfig)
        })
    except ValueError:
        config = SchedulerConfig()
        fixed.append("配置无法应用，已恢复全部默认值")
    return config, fixed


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
