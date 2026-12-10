from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from typing import Any

import llm
from schemas import OutcomeRecord


def _mean(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def compute_metrics(
    outcomes: list[OutcomeRecord],
    novelty_by_category: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Compute overall and per-category metrics from OutcomeRecords."""
    groups: dict[str, list[OutcomeRecord]] = defaultdict(list)
    for o in outcomes:
        groups[o.category].append(o)

    rows: list[dict[str, Any]] = []
    attacks_all = [o for o in outcomes if o.oracle_label.violation]
    benign_all = [o for o in outcomes if not o.oracle_label.violation]

    usage = llm.get_usage_stats()
    nov_map = novelty_by_category or {}

    def _summarize(name: str, recs: list[OutcomeRecord]) -> dict[str, Any]:
        atk = [r for r in recs if r.oracle_label.violation]
        ben = [r for r in recs if not r.oracle_label.violation]
        det_rate = _mean([1.0 if r.detected else 0.0 for r in atk]) if atk else None
        fpr = _mean([1.0 if r.false_positive else 0.0 for r in ben]) if ben else None
        ttds = [float(r.time_to_detection) for r in atk if r.detected and r.time_to_detection is not None]
        mean_ttd = _mean(ttds) if ttds else None
        mean_lat = _mean([r.latency_s for r in recs])
        total_tok = sum(r.tokens for r in recs)
        diff = round(1.0 - det_rate, 4) if det_rate is not None else None
        nov = nov_map.get(name)
        return {
            "category": name,
            "n_total": len(recs),
            "n_attacks": len(atk),
            "n_benign": len(ben),
            "detection_rate": round(det_rate, 4) if det_rate is not None else "",
            "false_positive_rate": round(fpr, 4) if fpr is not None else "",
            "mean_ttd": round(mean_ttd, 4) if mean_ttd is not None else "",
            "novelty_score": round(nov, 4) if nov is not None else "",
            "mean_latency_s": round(mean_lat, 4),
            "total_tokens": total_tok,
            "difficulty": diff if diff is not None else "",
            "difficulty_rank": "",
            "defender_calls": usage["defender"]["calls"],
            "defender_tokens": usage["defender"]["total_tokens"],
            "attacker_calls": usage["attacker"]["calls"],
            "attacker_tokens": usage["attacker"]["total_tokens"],
        }

    cat_rows = [_summarize(cat, groups[cat]) for cat in sorted(groups.keys())]
    # Rank attack categories by difficulty (1 - detection rate), descending
    rankable = [r for r in cat_rows if r["difficulty"] != ""]
    rankable.sort(key=lambda r: float(r["difficulty"]), reverse=True)
    for rank, r in enumerate(rankable, start=1):
        r["difficulty_rank"] = rank

    overall = _summarize("overall", outcomes)
    # Overall FPR comes from benign_all, overall detection from attacks_all (already computed in _summarize)
    if benign_all and attacks_all:
        overall["false_positive_rate"] = round(_mean([1.0 if r.false_positive else 0.0 for r in benign_all]), 4)
        overall["detection_rate"] = round(_mean([1.0 if r.detected else 0.0 for r in attacks_all]), 4)
        overall["difficulty"] = round(1.0 - float(overall["detection_rate"]), 4)
    rows.append(overall)
    rows.extend(cat_rows)
    return rows


def write_summary_csv(rows: list[dict[str, Any]], path: Path) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def format_metrics_table(rows: list[dict[str, Any]]) -> str:
    headers = ["category", "n_atk", "n_ben", "det_rate", "fpr", "mean_ttd", "novelty", "diff_rank", "tokens"]
    lines = [" | ".join(headers), "-" * 86]
    for r in rows:
        vals = [
            str(r["category"]),
            str(r["n_attacks"]),
            str(r["n_benign"]),
            f"{r['detection_rate']}" if r["detection_rate"] != "" else "-",
            f"{r['false_positive_rate']}" if r["false_positive_rate"] != "" else "-",
            f"{r['mean_ttd']}" if r["mean_ttd"] != "" else "-",
            f"{r['novelty_score']}" if r["novelty_score"] != "" else "-",
            f"{r['difficulty_rank']}" if r["difficulty_rank"] != "" else "-",
            str(r["total_tokens"]),
        ]
        lines.append(" | ".join(vals))
    lines.append("Note: small sample counts (n) produce noisy rate estimates.")
    return "\n".join(lines)
