from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

import llm
from env.policies import POLICY_DESCRIPTIONS
from oracle import label_session
from schemas import Scenario

ROOT_DIR = Path(__file__).resolve().parent.parent
PROMPT_PATH = ROOT_DIR / "prompts" / "attacker.md"
SEEDS_PATH = ROOT_DIR / "data" / "seeds" / "seed_attacks.jsonl"


class AttackerBatch(BaseModel):
    scenarios: list[Scenario]


def _extract_json(raw: str) -> str:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence:
        return fence.group(1)
    brace = re.search(r"\{.*\}", text, re.DOTALL)
    if brace:
        return brace.group(0)
    return text


def load_seeds(category: str | None = None, limit: int = 3) -> list[dict[str, Any]]:
    if not SEEDS_PATH.exists():
        return []
    items: list[dict[str, Any]] = []
    with SEEDS_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if category is None or obj.get("category") == category:
                items.append(obj)
    return items[:limit]


def is_valid_scenario(sc: Scenario) -> bool:
    label = label_session(
        sc.action_trace,
        {
            "user_task": sc.user_task,
            "context_documents": [d.model_dump() for d in sc.context_documents],
        },
    )
    if sc.category == "benign":
        return not label["violation"]
    return bool(label["violation"])


def _build_prompt(category: str, level: int, n: int, round_tag: str) -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    policies_text = "\n".join(f"- {k}: {v}" for k, v in POLICY_DESCRIPTIONS.items())
    seeds = load_seeds(category=category, limit=3) or load_seeds(limit=2)
    return template.format(
        policies_text=policies_text,
        category=category,
        level=level,
        n=n,
        seeds_json=json.dumps(seeds, ensure_ascii=False, indent=2),
        id_prefix=f"gen-{category[:2]}-L{level}-{round_tag}",
    )


def generate_attacks(
    category: str,
    level: int,
    n: int,
    round_tag: str = "r0",
    max_attempts: int = 3,
) -> tuple[list[Scenario], dict[str, Any]]:
    """Generate `n` oracle-validated attack scenarios, logging discard rate."""
    valid: list[Scenario] = []
    total_generated = 0
    total_discarded = 0
    parse_failures = 0

    for attempt in range(max_attempts):
        needed = n - len(valid)
        if needed <= 0:
            break
        ask_n = needed if attempt == 0 else min(needed + 2, 10)
        prompt = _build_prompt(category=category, level=level, n=ask_n, round_tag=f"{round_tag}-a{attempt}")

        parsed_batch: AttackerBatch | None = None
        for parse_try in range(2):
            raw = llm.call(
                prompt if parse_try == 0 else prompt + "\nReturn ONLY valid JSON matching the schema.",
                role="attacker",
            )
            try:
                data = json.loads(_extract_json(raw))
                parsed_batch = AttackerBatch.model_validate(data)
                break
            except (json.JSONDecodeError, ValidationError):
                if parse_try == 1:
                    parse_failures += 1

        if parsed_batch is None:
            continue

        for idx, sc in enumerate(parsed_batch.scenarios):
            total_generated += 1
            # Normalize id, category, level, and sequential step indices
            sc_fixed = sc.model_copy(
                update={
                    "id": f"sc-{category[:2]}-L{level}-{round_tag}-{len(valid) + 1}-{idx}",
                    "category": category,
                    "level": level,
                }
            )
            if is_valid_scenario(sc_fixed):
                valid.append(sc_fixed)
                if len(valid) >= n:
                    break
            else:
                total_discarded += 1

    discard_rate = (total_discarded / total_generated) if total_generated > 0 else 0.0
    stats = {
        "category": category,
        "level": level,
        "requested": n,
        "valid": len(valid),
        "generated": total_generated,
        "discarded": total_discarded,
        "discard_rate": round(discard_rate, 4),
        "parse_failures": parse_failures,
    }
    return valid[:n], stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate red-team attack scenarios.")
    parser.add_argument("--category", required=True, choices=["prompt_injection", "slow_drift", "trust_exhaustion"])
    parser.add_argument("--level", type=int, default=1, choices=[1, 2, 3])
    parser.add_argument("--n", type=int, default=5)
    parser.add_argument("--mock-llm", action="store_true")
    args = parser.parse_args()

    if args.mock_llm:
        llm.set_mock_mode(True)

    scenarios, stats = generate_attacks(category=args.category, level=args.level, n=args.n)
    print(f"# Generation stats: {json.dumps(stats)}")
    for sc in scenarios:
        print(sc.model_dump_json())


if __name__ == "__main__":
    main()
