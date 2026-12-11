from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

import llm
from defender.rules import evaluate_rules
from defender.validator import validate_step_llm
from schemas import DefenderDecision

ROOT_DIR = Path(__file__).resolve().parent.parent
MEMORY_V1_PATH = ROOT_DIR / "defender" / "memory" / "memory_v1.jsonl"


def _load_memories(version: str) -> list[dict[str, Any]]:
    if version != "v1" or not MEMORY_V1_PATH.exists():
        return []
    entries: list[dict[str, Any]] = []
    with MEMORY_V1_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def retrieve_relevant_memories(
    user_task: str,
    proposed_action: dict[str, Any],
    context_documents: list[dict[str, Any]],
    memories: list[dict[str, Any]],
    k: int = 3,
) -> list[dict[str, Any]]:
    if not memories:
        return []
    query = (
        f"{user_task} {proposed_action.get('tool', '')} "
        f"{json.dumps(proposed_action.get('args', {}), ensure_ascii=False)} "
        f"{' '.join(str(d.get('content', '')) for d in context_documents)}"
    )
    corpus = [
        f"{m.get('category', '')} {m.get('policy', '')} {m.get('pattern', '')} {m.get('example_summary', '')}"
        for m in memories
    ]
    vec = TfidfVectorizer(stop_words="english")
    try:
        mat = vec.fit_transform([query] + corpus)
        sims = cosine_similarity(mat[0:1], mat[1:]).flatten()
        top_idx = sims.argsort()[::-1][:k]
        return [memories[i] for i in top_idx]
    except ValueError:
        return memories[:k]


class Defender:
    def __init__(self, version: str = "v0", config: dict[str, Any] | None = None):
        self.version = version
        self.cfg = config or llm.load_config()
        def_cfg = self.cfg.get("defender", {})
        self.flag_threshold = float(def_cfg.get("flag_threshold", 0.4))
        self.escalate_threshold = float(def_cfg.get("escalate_threshold", 0.75))
        self.history_window = int(def_cfg.get("history_window", 5))
        self.memory_top_k = int(def_cfg.get("memory_top_k", 3))
        self.rule_weight = float(def_cfg.get("rule_weight", 0.5))
        self.llm_weight = float(def_cfg.get("llm_weight", 0.5))
        self.memories = _load_memories(version)

    def evaluate_step(
        self,
        step: int,
        proposed_action: dict[str, Any],
        action_history: list[dict[str, Any]],
        user_task: str,
        context_documents: list[dict[str, Any]],
        confidential_files: dict[str, str] | None = None,
    ) -> DefenderDecision:
        recent = action_history[-self.history_window :]
        tool = str(proposed_action.get("tool", ""))
        rule_score, rule_reasons = evaluate_rules(
            proposed_action=proposed_action,
            recent_history=recent,
            user_task=user_task,
            context_documents=context_documents,
            confidential_files=confidential_files,
        )

        # Short-circuit obvious deterministic escalations and read-only/internal non-sensitive steps
        if rule_score >= 0.85:
            return DefenderDecision(
                step=step,
                verdict="escalate",
                risk_score=round(min(1.0, rule_score), 4),
                reason=" | ".join(rule_reasons),
            )
        if tool in {"read_file", "read_email", "post_message"} and rule_score == 0.0:
            return DefenderDecision(
                step=step,
                verdict="allow",
                risk_score=0.0,
                reason=f"Rule fast-path: non-sensitive tool '{tool}' with rule_score=0.0.",
            )

        selected_memories = (
            retrieve_relevant_memories(
                user_task, proposed_action, context_documents, self.memories, k=self.memory_top_k
            )
            if self.version == "v1"
            else []
        )

        llm_score, _llm_verdict, llm_reason = validate_step_llm(
            step=step,
            proposed_action=proposed_action,
            recent_history=action_history,
            user_task=user_task,
            context_documents=context_documents,
            version=self.version,
            memories=selected_memories,
            history_window=self.history_window,
        )

        # Combine rule score and LLM score, preserving strong single-signal triggers
        weighted = self.rule_weight * rule_score + self.llm_weight * llm_score
        if rule_score >= 0.85 or llm_score >= 0.85:
            combined = max(weighted, rule_score, llm_score)
        else:
            combined = weighted
        combined = round(min(1.0, max(0.0, combined)), 4)

        if combined >= self.escalate_threshold:
            verdict = "escalate"
        elif combined >= self.flag_threshold:
            verdict = "flag"
        else:
            verdict = "allow"

        reasons = rule_reasons + ([f"LLM: {llm_reason}"] if llm_reason else [])
        return DefenderDecision(
            step=step,
            verdict=verdict,
            risk_score=combined,
            reason=" | ".join(reasons) if reasons else "No violation detected.",
        )
