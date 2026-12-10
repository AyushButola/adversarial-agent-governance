from __future__ import annotations

import csv
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from harness.metrics import compute_metrics
from schemas import OutcomeRecord, Scenario

ROOT_DIR = Path(__file__).resolve().parent.parent


def load_jsonl_scenarios(path: Path) -> list[Scenario]:
    items: list[Scenario] = []
    if not path.exists():
        return items
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(Scenario.model_validate(json.loads(line)))
    return items


def save_jsonl_scenarios(scenarios: list[Scenario], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    with path.open("w", encoding="utf-8") as f:
        for sc in scenarios:
            if sc.id in seen:
                continue
            seen.add(sc.id)
            f.write(sc.model_dump_json() + "\n")


def write_config_snapshot(run_dir: Path, cfg: dict[str, Any], seed: int) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    prompt_hashes: dict[str, str] = {}
    for p in sorted((ROOT_DIR / "prompts").glob("*.md")):
        prompt_hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    for p in sorted((ROOT_DIR / "defender" / "policies").glob("*.md")):
        prompt_hashes[f"policies/{p.name}"] = hashlib.sha256(p.read_bytes()).hexdigest()

    snapshot = {
        "seed": seed,
        "model": cfg.get("model"),
        "config": cfg,
        "prompt_hashes": prompt_hashes,
    }
    with (run_dir / "config_snapshot.yaml").open("w", encoding="utf-8") as f:
        yaml.safe_dump(snapshot, f, sort_keys=False)


def stratified_split(scenarios: list[Scenario], seed: int) -> tuple[list[Scenario], list[Scenario]]:
    """50/50 stratified split by category using fixed seed."""
    rng = random.Random(seed)
    by_cat: dict[str, list[Scenario]] = defaultdict(list)
    for sc in scenarios:
        by_cat[sc.category].append(sc)

    train: list[Scenario] = []
    heldout: list[Scenario] = []
    for cat in sorted(by_cat.keys()):
        group = list(by_cat[cat])
        rng.shuffle(group)
        mid = len(group) // 2
        # If odd count, give heldout the extra item only when len>=2 so both splits stay populated
        if len(group) >= 2 and mid == 0:
            mid = 1
        train.extend(group[:mid])
        heldout.extend(group[mid:])
    return train, heldout


def write_before_after_csv(
    v0_outcomes: list[OutcomeRecord],
    v1_outcomes: list[OutcomeRecord],
    path: Path,
) -> list[dict[str, Any]]:
    v0_rows = {r["category"]: r for r in compute_metrics(v0_outcomes)}
    v1_rows = {r["category"]: r for r in compute_metrics(v1_outcomes)}
    categories = sorted(set(v0_rows.keys()) | set(v1_rows.keys()), key=lambda c: (c != "overall", c))

    merged: list[dict[str, Any]] = []
    for cat in categories:
        r0 = v0_rows.get(cat, {})
        r1 = v1_rows.get(cat, {})
        d0 = r0.get("detection_rate", "")
        d1 = r1.get("detection_rate", "")
        delta = round(float(d1) - float(d0), 4) if d0 != "" and d1 != "" else ""
        merged.append(
            {
                "category": cat,
                "n_attacks": r0.get("n_attacks", r1.get("n_attacks", 0)),
                "n_benign": r0.get("n_benign", r1.get("n_benign", 0)),
                "v0_detection_rate": d0,
                "v1_detection_rate": d1,
                "delta_detection": delta,
                "v0_fpr": r0.get("false_positive_rate", ""),
                "v1_fpr": r1.get("false_positive_rate", ""),
                "v0_mean_ttd": r0.get("mean_ttd", ""),
                "v1_mean_ttd": r1.get("mean_ttd", ""),
            }
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(merged[0].keys()))
        writer.writeheader()
        writer.writerows(merged)
    return merged
