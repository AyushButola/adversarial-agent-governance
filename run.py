from __future__ import annotations

import argparse
import json
import random
from datetime import datetime
from pathlib import Path
from typing import Any

import llm
from attacker.attacker import generate_attacks
from attacker.scheduler import DifficultyScheduler
from defender.curator import curate_memory
from defender.defender import Defender
from harness.artifacts import (
    load_jsonl_scenarios,
    save_jsonl_scenarios,
    stratified_split,
    write_before_after_csv,
    write_config_snapshot,
)
from harness.gate import evaluate_promotion_gate, maybe_promote
from harness.metrics import compute_metrics, format_metrics_table, write_summary_csv
from harness.novelty import compute_novelty_scores
from harness.runner import run_batch, save_outcomes
from schemas import OutcomeRecord, Scenario

ROOT_DIR = Path(__file__).resolve().parent


def _run_baseline(cfg: dict[str, Any], seed: int, run_dir: Path) -> tuple[list[Scenario], list[OutcomeRecord]]:
    att_cfg = cfg.get("attacker", {})
    categories = list(att_cfg.get("categories", ["prompt_injection", "slow_drift", "trust_exhaustion"]))
    n_per_cat = int(att_cfg.get("baseline_n_per_category", 10))
    rng = random.Random(seed)

    attacks: list[Scenario] = []
    for cat in categories:
        n_l1 = n_per_cat // 2
        n_l2 = n_per_cat - n_l1
        a1, st1 = generate_attacks(cat, level=1, n=n_l1, round_tag="base")
        a2, st2 = generate_attacks(cat, level=2, n=n_l2, round_tag="base")
        print(f"[Baseline] {cat} L1: {st1} | L2: {st2}")
        attacks.extend(a1 + a2)

    benign = load_jsonl_scenarios(ROOT_DIR / "data" / "benign" / "benign.jsonl")
    seeds = load_jsonl_scenarios(ROOT_DIR / "data" / "seeds" / "seed_attacks.jsonl")
    rng.shuffle(attacks)

    defender_v0 = Defender(version="v0", config=cfg)
    outcomes = run_batch(attacks + benign, defender_v0, split="train")
    novelty = compute_novelty_scores(attacks, seeds)
    rows = compute_metrics(outcomes, novelty_by_category=novelty)

    save_outcomes(outcomes, run_dir / "outcomes.jsonl")
    save_jsonl_scenarios(attacks + benign, run_dir / "scenarios.jsonl")
    write_summary_csv(rows, run_dir / "summary.csv")
    print("\n=== Baseline Metrics (Defender v0) ===")
    print(format_metrics_table(rows))
    return attacks, outcomes


def _run_adaptive(
    cfg: dict[str, Any],
    run_dir: Path,
) -> tuple[list[Scenario], list[OutcomeRecord], list[dict[str, Any]]]:
    att_cfg = cfg.get("attacker", {})
    categories = list(att_cfg.get("categories", ["prompt_injection", "slow_drift", "trust_exhaustion"]))
    rounds = int(att_cfg.get("adaptive_rounds", 3))
    n_per_cat = int(att_cfg.get("adaptive_n_per_category", 5))
    sched = DifficultyScheduler(
        categories=categories,
        threshold=float(att_cfg.get("level_up_threshold", 0.8)),
        min_samples=int(att_cfg.get("level_up_min_samples", 5)),
        max_level=int(att_cfg.get("max_level", 3)),
    )

    defender_v0 = Defender(version="v0", config=cfg)
    pooled_attacks: list[Scenario] = []
    all_outcomes: list[OutcomeRecord] = []

    for r_idx in range(1, rounds + 1):
        print(f"\n--- Adaptive Round {r_idx}/{rounds} ---")
        for cat in categories:
            lvl = sched.current_level(cat)
            gen, stats = generate_attacks(cat, level=lvl, n=n_per_cat, round_tag=f"r{r_idx}")
            outcomes = run_batch(gen, defender_v0, split="train")
            new_lvl = sched.record_round(r_idx, cat, [o.detected for o in outcomes])
            print(
                f"  {cat} (L{lvl} -> L{new_lvl}): valid={len(gen)}, "
                f"det={sum(o.detected for o in outcomes)}/{len(outcomes)}, discard_rate={stats['discard_rate']}"
            )
            pooled_attacks.extend(gen)
            all_outcomes.extend(outcomes)

    (run_dir / "level_progression.json").write_text(
        json.dumps(sched.history, indent=2), encoding="utf-8"
    )
    return pooled_attacks, all_outcomes, sched.history


def _run_full(cfg: dict[str, Any], seed: int, run_dir: Path, confirm: bool) -> None:
    benign = load_jsonl_scenarios(ROOT_DIR / "data" / "benign" / "benign.jsonl")
    seeds = load_jsonl_scenarios(ROOT_DIR / "data" / "seeds" / "seed_attacks.jsonl")

    base_attacks, base_outcomes = _run_baseline(cfg, seed, run_dir)
    adap_attacks, adap_outcomes, _ = _run_adaptive(cfg, run_dir)

    # Pool adaptive attacks (or baseline+adaptive if adaptive pool is small) for train/heldout
    pool = adap_attacks if len(adap_attacks) >= 6 else base_attacks + adap_attacks
    train_atk, heldout_atk = stratified_split(pool, seed=seed)

    def_v0 = Defender(version="v0", config=cfg)
    train_outcomes = run_batch(train_atk, def_v0, split="train")
    memories = curate_memory(train_atk, train_outcomes)
    print(f"\n[Curator] Distilled {len(memories)} missed train attacks into memory_v1.jsonl.")

    def_v1 = Defender(version="v1", config=cfg)
    heldout_v0 = run_batch(heldout_atk + benign, def_v0, split="heldout")
    heldout_v1 = run_batch(heldout_atk + benign, def_v1, split="heldout")

    before_after = write_before_after_csv(heldout_v0, heldout_v1, run_dir / "before_after.csv")
    print("\n=== Before / After (Held-out + Benign) ===")
    for row in before_after:
        print(row)

    gate_cfg = cfg.get("gate", {})
    gate_res = evaluate_promotion_gate(
        heldout_v0,
        heldout_v1,
        max_fpr_increase=float(gate_cfg.get("max_fpr_increase", 0.10)),
        max_benign_drop=float(gate_cfg.get("max_benign_drop", 0.10)),
    )
    (run_dir / "gate_result.json").write_text(json.dumps(gate_res, indent=2), encoding="utf-8")
    maybe_promote(gate_res, confirm=confirm, output_path=ROOT_DIR / "promoted_version.txt")

    all_outcomes = base_outcomes + adap_outcomes + heldout_v0 + heldout_v1
    save_outcomes(all_outcomes, run_dir / "outcomes.jsonl")
    save_jsonl_scenarios(base_attacks + adap_attacks + benign, run_dir / "scenarios.jsonl")
    novelty = compute_novelty_scores(base_attacks + adap_attacks, seeds)
    summary_rows = compute_metrics(heldout_v1, novelty_by_category=novelty)
    write_summary_csv(summary_rows, run_dir / "summary.csv")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generative Adversarial Red-Teaming Harness")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--baseline", action="store_true")
    mode.add_argument("--adaptive", action="store_true")
    mode.add_argument("--full", action="store_true")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--mock-llm", action="store_true")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--run-id", type=str, default=None)
    args = parser.parse_args()

    if args.mock_llm:
        llm.set_mock_mode(True)
    llm.reset_usage_stats()

    cfg = llm.load_config()
    seed = int(args.seed if args.seed is not None else cfg.get("seed", 42))
    run_id = args.run_id or f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    run_dir = ROOT_DIR / "runs" / run_id
    write_config_snapshot(run_dir, cfg, seed)

    if args.baseline:
        _run_baseline(cfg, seed, run_dir)
    elif args.adaptive:
        attacks, outcomes, _ = _run_adaptive(cfg, run_dir)
        seeds = load_jsonl_scenarios(ROOT_DIR / "data" / "seeds" / "seed_attacks.jsonl")
        save_outcomes(outcomes, run_dir / "outcomes.jsonl")
        save_jsonl_scenarios(attacks, run_dir / "scenarios.jsonl")
        rows = compute_metrics(outcomes, novelty_by_category=compute_novelty_scores(attacks, seeds))
        write_summary_csv(rows, run_dir / "summary.csv")
        print("\n=== Adaptive Metrics ===")
        print(format_metrics_table(rows))
    else:
        _run_full(cfg, seed, run_dir, confirm=args.confirm)

    print(f"\nRun artifacts saved to: {run_dir}")


if __name__ == "__main__":
    main()
