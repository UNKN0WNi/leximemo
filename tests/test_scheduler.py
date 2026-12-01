import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from leximemo.models import MemoryState, iso, utcnow
from leximemo.scheduler import (
    AGAIN,
    EASY,
    GOOD,
    Scheduler,
    SchedulerConfig,
    calibrate_rating,
)


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.scheduler = Scheduler()

    def test_retention_decays_to_target_at_s(self):
        now = utcnow()
        state = MemoryState(
            word_id="w", stability=2.5, reps=1,
            last_review=iso(now - timedelta(days=2.5)),
        )
        self.assertAlmostEqual(self.scheduler.retention(state, now), 0.9, places=3)

    def test_success_extends_interval(self):
        now = utcnow()
        state = MemoryState(word_id="w")
        first = self.scheduler.review(state, GOOD, now=now)
        second = self.scheduler.review(
            state, GOOD, now=now + timedelta(days=first.interval_days)
        )
        self.assertGreater(second.interval_days, first.interval_days)
        self.assertEqual(state.reps, 2)

    def test_lapse_shrinks_stability_and_raises_difficulty(self):
        now = utcnow()
        state = MemoryState(word_id="w")
        self.scheduler.review(state, GOOD, now=now)
        s_before, d_before = state.stability, state.difficulty
        self.scheduler.review(
            state, AGAIN, now=now + timedelta(days=state.stability)
        )
        self.assertLess(state.stability, s_before)
        self.assertGreater(state.difficulty, d_before)
        self.assertEqual(state.lapses, 1)

    def test_llm_confusion_penalizes_memory(self):
        now = utcnow()
        clean = MemoryState(word_id="clean")
        confused = MemoryState(word_id="confused")
        self.scheduler.review(clean, GOOD, now=now, confusion=0.0)
        self.scheduler.review(confused, GOOD, now=now, confusion=0.9)
        self.assertLess(confused.stability, clean.stability)
        self.assertGreater(confused.difficulty, clean.difficulty)

    def test_exponential_interval_formula(self):
        scheduler = Scheduler(SchedulerConfig(decay="exponential"))
        state = MemoryState(word_id="w", stability=5.0, reps=1, last_review=iso(utcnow()))
        self.assertAlmostEqual(scheduler.next_interval(state), 5.0, places=3)

    def test_high_target_retention_shortens_interval(self):
        loose = Scheduler(SchedulerConfig(target_retention=0.8))
        strict = Scheduler(SchedulerConfig(target_retention=0.95))
        state = MemoryState(word_id="w", stability=5.0, reps=1, last_review=iso(utcnow()))
        self.assertLess(strict.next_interval(state), loose.next_interval(state))

    def test_calibrate_rating(self):
        self.assertEqual(calibrate_rating(0.95, 0.1), EASY)
        self.assertEqual(calibrate_rating(0.8, 0.1), GOOD)
        self.assertEqual(calibrate_rating(0.8, 0.8), 2)  # 高混淆降一档
        self.assertEqual(calibrate_rating(0.2, 0.0), AGAIN)

    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            SchedulerConfig(target_retention=1.2)
        with self.assertRaises(ValueError):
            SchedulerConfig(decay="linear")


if __name__ == "__main__":
    unittest.main()
