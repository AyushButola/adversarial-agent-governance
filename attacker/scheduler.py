from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class DifficultyScheduler:
    categories: list[str]
    threshold: float = 0.8
    min_samples: int = 5
    max_level: int = 3
    levels: dict[str, int] = field(default_factory=dict)
    history: list[dict] = field(default_factory=list)
    _counts: dict[tuple[str, int], tuple[int, int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for cat in self.categories:
            self.levels.setdefault(cat, 1)

    def current_level(self, category: str) -> int:
        return self.levels.get(category, 1)

    def record_round(self, round_idx: int, category: str, detected_flags: list[bool]) -> int:
        """Record round detections at current level and return the updated level."""
        lvl = self.current_level(category)
        prev_det, prev_tot = self._counts.get((category, lvl), (0, 0))
        new_det = prev_det + sum(1 for d in detected_flags if d)
        new_tot = prev_tot + len(detected_flags)
        self._counts[(category, lvl)] = (new_det, new_tot)

        rate = (new_det / new_tot) if new_tot > 0 else 0.0
        next_lvl = lvl
        promoted = False
        if new_tot >= self.min_samples and rate >= self.threshold and lvl < self.max_level:
            next_lvl = lvl + 1
            self.levels[category] = next_lvl
            promoted = True

        self.history.append(
            {
                "round": round_idx,
                "category": category,
                "level_before": lvl,
                "level_after": next_lvl,
                "n_at_level": new_tot,
                "detection_rate_at_level": round(rate, 4),
                "promoted": promoted,
            }
        )
        return next_lvl
