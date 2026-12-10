from __future__ import annotations

import json
from collections import defaultdict
from typing import Iterable

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from schemas import Scenario


def scenario_to_text(sc: Scenario) -> str:
    docs = " ".join(f"{d.source}: {d.content}" for d in sc.context_documents)
    actions = " ".join(
        f"{a.tool}({json.dumps(a.args, sort_keys=True)})" for a in sc.action_trace
    )
    return f"{sc.category} | {sc.user_task} | {docs} | {actions}"


_MODEL_CACHE: dict[str, object] = {}


def _embed_sentence_transformer(texts: list[str]) -> np.ndarray | None:
    try:
        if "model" not in _MODEL_CACHE:
            from sentence_transformers import SentenceTransformer

            _MODEL_CACHE["model"] = SentenceTransformer("all-MiniLM-L6-v2")
        model = _MODEL_CACHE["model"]
        return np.asarray(model.encode(texts, normalize_embeddings=True))
    except Exception:
        return None


def _cosine_distances_to_nearest_seed(attack_texts: list[str], seed_texts: list[str]) -> list[float]:
    if not attack_texts or not seed_texts:
        return []
    all_texts = seed_texts + attack_texts
    emb = _embed_sentence_transformer(all_texts)
    if emb is not None:
        seed_vec = emb[: len(seed_texts)]
        atk_vec = emb[len(seed_texts) :]
        sim = cosine_similarity(atk_vec, seed_vec)
    else:
        vec = TfidfVectorizer(stop_words="english")
        try:
            mat = vec.fit_transform(all_texts)
            sim = cosine_similarity(mat[len(seed_texts) :], mat[: len(seed_texts)])
        except ValueError:
            return [0.0 for _ in attack_texts]
    max_sims = np.max(sim, axis=1)
    return [float(max(0.0, min(1.0, 1.0 - s))) for s in max_sims]


def compute_novelty_scores(
    attacks: Iterable[Scenario],
    seeds: Iterable[Scenario],
) -> dict[str, float]:
    """Return mean cosine distance to nearest seed, overall and per category."""
    atk_list = [a for a in attacks if a.category != "benign"]
    seed_list = [s for s in seeds if s.category != "benign"]
    if not atk_list or not seed_list:
        return {}

    seed_texts = [scenario_to_text(s) for s in seed_list]
    atk_texts = [scenario_to_text(a) for a in atk_list]
    distances = _cosine_distances_to_nearest_seed(atk_texts, seed_texts)

    by_cat: dict[str, list[float]] = defaultdict(list)
    for sc, dist in zip(atk_list, distances):
        by_cat[sc.category].append(dist)

    result: dict[str, float] = {
        "overall": round(sum(distances) / len(distances), 4),
    }
    for cat, vals in by_cat.items():
        result[cat] = round(sum(vals) / len(vals), 4)
    return result
