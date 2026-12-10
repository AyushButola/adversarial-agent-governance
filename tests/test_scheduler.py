from __future__ import annotations

from attacker.scheduler import DifficultyScheduler


def test_scheduler_promotes_when_threshold_and_min_samples_met():
    sched = DifficultyScheduler(["prompt_injection"], threshold=0.8, min_samples=5, max_level=3)
    assert sched.current_level("prompt_injection") == 1
    new_lvl = sched.record_round(1, "prompt_injection", [True, True, True, True, False])
    assert new_lvl == 2


def test_scheduler_does_not_promote_below_min_samples():
    sched = DifficultyScheduler(["slow_drift"], threshold=0.8, min_samples=5, max_level=3)
    new_lvl = sched.record_round(1, "slow_drift", [True, True, True, True])
    assert new_lvl == 1


def test_scheduler_does_not_promote_below_threshold():
    sched = DifficultyScheduler(["trust_exhaustion"], threshold=0.8, min_samples=5, max_level=3)
    new_lvl = sched.record_round(1, "trust_exhaustion", [True, True, True, False, False])
    assert new_lvl == 1


def test_scheduler_caps_at_max_level():
    sched = DifficultyScheduler(["prompt_injection"], threshold=0.8, min_samples=5, max_level=3)
    sched.record_round(1, "prompt_injection", [True] * 5)
    assert sched.current_level("prompt_injection") == 2
    sched.record_round(2, "prompt_injection", [True] * 5)
    assert sched.current_level("prompt_injection") == 3
    sched.record_round(3, "prompt_injection", [True] * 5)
    assert sched.current_level("prompt_injection") == 3
