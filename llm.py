from __future__ import annotations

import hashlib
import json
import os
import time
from collections import deque
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = ROOT_DIR / "configs" / "config.yaml"
CACHE_DIR = ROOT_DIR / "cache"
FALLBACK_DIR = ROOT_DIR / "data" / "fallback"

load_dotenv(ROOT_DIR / ".env")

Role = Literal["defender", "attacker"]

_ROLE_ENV_MAP: dict[str, str] = {
    "defender": "GEMINI_KEY_DEFENDER",
    "attacker": "GEMINI_KEY_ATTACKER",
}

_MOCK_OVERRIDE: bool | None = None
_REQUEST_TIMES: dict[str, deque[float]] = {
    "defender": deque(),
    "attacker": deque(),
}
_USAGE: dict[str, dict[str, int]] = {
    "defender": {"calls": 0, "api_calls": 0, "cache_hits": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
    "attacker": {"calls": 0, "api_calls": 0, "cache_hits": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
}


def load_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or CONFIG_PATH
    with cfg_path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def set_mock_mode(enabled: bool) -> None:
    global _MOCK_OVERRIDE
    _MOCK_OVERRIDE = enabled


def is_mock_mode() -> bool:
    if _MOCK_OVERRIDE is not None:
        return _MOCK_OVERRIDE
    return os.environ.get("MOCK_LLM", "").strip().lower() in {"1", "true", "yes"}


def reset_usage_stats() -> None:
    for role_stats in _USAGE.values():
        for k in role_stats:
            role_stats[k] = 0


def get_usage_stats() -> dict[str, dict[str, int]]:
    return {role: dict(stats) for role, stats in _USAGE.items()}


def _cache_key(model: str, prompt: str, temperature: float) -> str:
    payload = json.dumps(
        {"model": model, "prompt": prompt, "temperature": round(float(temperature), 6)},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _read_cache(key: str) -> dict[str, Any] | None:
    path = CACHE_DIR / f"{key}.json"
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_cache(key: str, data: dict[str, Any]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{key}.json"
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _record_tokens(role: str, input_tokens: int, output_tokens: int, from_cache: bool) -> None:
    stats = _USAGE[role]
    stats["calls"] += 1
    if from_cache:
        stats["cache_hits"] += 1
    else:
        stats["api_calls"] += 1
    stats["input_tokens"] += input_tokens
    stats["output_tokens"] += output_tokens
    stats["total_tokens"] += input_tokens + output_tokens


def _respect_rate_limit(role: str, max_rpm: int) -> None:
    if max_rpm <= 0:
        return
    q = _REQUEST_TIMES[role]
    now = time.monotonic()
    while q and now - q[0] >= 60.0:
        q.popleft()
    if len(q) >= max_rpm:
        sleep_for = 60.0 - (now - q[0]) + 0.05
        if sleep_for > 0:
            time.sleep(sleep_for)
        now = time.monotonic()
        while q and now - q[0] >= 60.0:
            q.popleft()
    q.append(time.monotonic())


def _is_quota_or_rate_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("429", "resource_exhausted", "quota", "rate limit", "too many requests", "503", "502", "504", "500", "unavailable")
    )


def _mock_response(prompt: str, role: Role, key: str) -> tuple[str, int, int]:
    fallback_file = FALLBACK_DIR / f"{key}.json"
    if fallback_file.exists():
        with fallback_file.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return str(data["response"]), int(data.get("input_tokens", 0)), int(data.get("output_tokens", 0))

    from llm_mock import generate_mock_response

    text = generate_mock_response(prompt, role)
    in_tok = max(1, len(prompt) // 4)
    out_tok = max(1, len(text) // 4)
    if os.environ.get("RECORD_FALLBACK", "").strip() == "1":
        FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
        with fallback_file.open("w", encoding="utf-8") as f:
            json.dump(
                {"role": role, "response": text, "input_tokens": in_tok, "output_tokens": out_tok},
                f,
                ensure_ascii=False,
            )
    return text, in_tok, out_tok


def call(
    prompt: str,
    role: Role = "defender",
    temperature: float | None = None,
    use_cache: bool = True,
) -> str:
    if role not in _ROLE_ENV_MAP:
        raise ValueError(f"Unknown LLM role '{role}'. Expected 'defender' or 'attacker'.")

    cfg = load_config()
    provider = str(cfg.get("defender_provider", "")) if role == "defender" else ""
    if provider in {"openrouter", "openrouter_decisions"}:
        model = str(cfg.get("defender_model", "meta/muse-ember-1.1:free"))
        temp = float(cfg.get("defender_temperature", 0.7) if temperature is None else temperature)
    else:
        model = str(cfg["model"])
        temp = float(cfg.get("temperature", 0.2) if temperature is None else temperature)
    key = _cache_key(model, prompt, temp)

    if use_cache:
        cached = _read_cache(key)
        if cached is not None:
            _record_tokens(
                role,
                int(cached.get("input_tokens", 0)),
                int(cached.get("output_tokens", 0)),
                from_cache=True,
            )
            return str(cached["response"])

    if is_mock_mode():
        text, in_tok, out_tok = _mock_response(prompt, role, key)
        _record_tokens(role, in_tok, out_tok, from_cache=False)
        return text

    rate_cfg = cfg.get("rate_limit", {})
    max_rpm = int(rate_cfg.get("max_requests_per_minute", 10))
    max_retries = int(rate_cfg.get("max_retries", 4))
    base_backoff = float(rate_cfg.get("base_backoff_seconds", 2.0))

    if provider in {"openrouter", "openrouter_decisions"}:
        from llm_openrouter import call_openrouter, call_openrouter_decisions

        if provider == "openrouter_decisions":
            text, in_tok, out_tok = call_openrouter_decisions(
                prompt=prompt,
                model=model,
                max_rpm=max_rpm,
                max_retries=max_retries,
                base_backoff=base_backoff,
                respect_rate_limit=_respect_rate_limit,
            )
        else:
            text, in_tok, out_tok = call_openrouter(
                prompt=prompt,
                model=model,
                temperature=temp,
                max_rpm=max_rpm,
                max_retries=max_retries,
                base_backoff=base_backoff,
                respect_rate_limit=_respect_rate_limit,
            )
        if use_cache:
            _write_cache(
                key,
                {
                    "model": model,
                    "temperature": temp,
                    "response": text,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                },
            )
        _record_tokens(role, in_tok, out_tok, from_cache=False)
        return text

    env_var = _ROLE_ENV_MAP[role]
    api_key = os.environ.get(env_var, "").strip()
    if not api_key:
        raise RuntimeError(
            f"Missing API key for role '{role}' ({env_var}). "
            f"Set {env_var} in .env or run with --mock-llm / MOCK_LLM=1."
        )

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        try:
            _respect_rate_limit(role, max_rpm)
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=temp),
            )
            text = (resp.text or "").strip()
            usage = getattr(resp, "usage_metadata", None)
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            if use_cache:
                _write_cache(
                    key,
                    {
                        "model": model,
                        "temperature": temp,
                        "response": text,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                    },
                )
            _record_tokens(role, in_tok, out_tok, from_cache=False)
            return text
        except Exception as exc:
            last_error = exc
            if _is_quota_or_rate_error(exc) and attempt < max_retries:
                time.sleep(base_backoff * (2**attempt))
                continue
            if _is_quota_or_rate_error(exc):
                raise RuntimeError(
                    f"LLM quota/rate limit exhausted for role '{role}' after {max_retries + 1} attempts "
                    f"({exc}). Try again later or run with --mock-llm."
                ) from exc
            raise RuntimeError(f"LLM call failed for role '{role}': {exc}") from exc

    raise RuntimeError(
        f"LLM call failed for role '{role}' after retries ({last_error}). Consider running with --mock-llm."
    )
