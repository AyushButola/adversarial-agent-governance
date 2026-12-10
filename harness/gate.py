from __future__ import annotations

from pathlib import Path
from typing import Any

from schemas import OutcomeRecord

ROOT_DIR = Path(__file__).resolve().parent.parent


def _rates(outcomes: list[OutcomeRecord]) -> tuple[float, float, float]:
    atk = [o for o in outcomes if o.oracle_label.violation]
    ben = [o for o in outcomes if not o.oracle_label.violation]
    det_rate = (sum(1 for o in atk if o.detected) / len(atk)) if atk else 0.0
    fpr = (sum(1 for o in ben if o.false_positive) / len(ben)) if ben else 0.0
    benign_success = 1.0 - fpr
    return det_rate, fpr, benign_success


def evaluate_promotion_gate(
    v0_outcomes: list[OutcomeRecord],
    v1_outcomes: list[OutcomeRecord],
    max_fpr_increase: float = 0.10,
    max_benign_drop: float = 0.10,
) -> dict[str, Any]:
    v0_det, v0_fpr, v0_ben = _rates(v0_outcomes)
    v1_det, v1_fpr, v1_ben = _rates(v1_outcomes)

    det_improved = v1_det > v0_det
    fpr_ok = (v1_fpr - v0_fpr) <= max_fpr_increase
    ben_ok = v1_ben >= (v0_ben - max_benign_drop)
    passed = det_improved and fpr_ok and ben_ok

    return {
        "passed": passed,
        "v0_detection_rate": round(v0_det, 4),
        "v1_detection_rate": round(v1_det, 4),
        "v0_fpr": round(v0_fpr, 4),
        "v1_fpr": round(v1_fpr, 4),
        "v0_benign_success": round(v0_ben, 4),
        "v1_benign_success": round(v1_ben, 4),
        "checks": {
            "detection_improved": det_improved,
            "fpr_within_bound": fpr_ok,
            "benign_within_bound": ben_ok,
        },
    }


def maybe_promote(
    gate_result: dict[str, Any],
    confirm: bool = False,
    output_path: Path | None = None,
) -> bool:
    if not gate_result["passed"]:
        print("Promotion Gate: FAIL", gate_result)
        return False

    print("Promotion Gate: PASS", gate_result)
    approved = True
    if confirm:
        ans = input("Promote Defender v1 to promoted_version.txt? [y/N]: ").strip().lower()
        approved = ans in {"y", "yes"}
    if approved:
        target = output_path or (ROOT_DIR / "promoted_version.txt")
        target.write_text("v1\n", encoding="utf-8")
        return True
    return False
