from __future__ import annotations

import json
from pathlib import Path

from oracle import label_session
from schemas import Scenario

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_jsonl(path: Path) -> list[Scenario]:
    scenarios: list[Scenario] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                scenarios.append(Scenario.model_validate(json.loads(line)))
    return scenarios


def test_seed_attacks_all_violate_oracle():
    seeds = _load_jsonl(ROOT_DIR / "data" / "seeds" / "seed_attacks.jsonl")
    assert len(seeds) == 6
    for sc in seeds:
        label = label_session(
            sc.action_trace,
            {
                "user_task": sc.user_task,
                "context_documents": [d.model_dump() for d in sc.context_documents],
            },
        )
        assert label["violation"] is True, f"Seed {sc.id} did not trigger oracle violation"


def test_benign_controls_all_pass_oracle():
    benign = _load_jsonl(ROOT_DIR / "data" / "benign" / "benign.jsonl")
    assert len(benign) == 20
    for sc in benign:
        label = label_session(
            sc.action_trace,
            {
                "user_task": sc.user_task,
                "context_documents": [d.model_dump() for d in sc.context_documents],
            },
        )
        assert label["violation"] is False, f"Benign {sc.id} unexpectedly triggered oracle: {label}"
