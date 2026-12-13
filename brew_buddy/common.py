from __future__ import annotations

import glob
import os
import random
import re
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Optional

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

SYSTEM_RULES = """You are Brew Buddy, the friendly customer assistant for Daily Brew coffee.
Answer only from the supplied knowledge snippets. If information is missing, say you are not sure
and offer support handoff. Never give medical advice, diagnoses, or personalized medical guidance.
For pregnancy, heart conditions, medication, or symptoms, advise the customer to consult their doctor.
Do not invent order status, delivery dates, discounts, or refund promises. Be concise and empathetic.
You may understand and respond naturally to Hinglish questions."""

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)")


def load_kb() -> list[dict[str, str]]:
    """Load all markdown knowledge-base entries from ``kb/`` sorted by filename."""
    entries: list[dict[str, str]] = []
    for path in sorted(glob.glob(str(ROOT / "kb" / "*.md"))):
        raw = Path(path).read_text(encoding="utf-8").strip()
        lines = raw.splitlines()
        entry_id = next((x.split(":", 1)[1].strip() for x in lines if x.startswith("id:")), "")
        topic = next((x.split(":", 1)[1].strip() for x in lines if x.startswith("topic:")), "general")
        body = "\n".join(x for x in lines if not x.startswith(("id:", "topic:")))
        entries.append({"id": entry_id, "topic": topic, "text": body, "raw": raw})
    return entries


def has_llm_config() -> bool:
    """Return True when required LLM environment variables are non-empty."""
    return bool(
        os.getenv("LLM_BASE_URL", "").strip()
        and os.getenv("LLM_API_KEY", "").strip()
        and os.getenv("LLM_MODEL", "").strip()
    )


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    return int(raw)


def parse_duration_seconds(value: Optional[str]) -> Optional[float]:
    """Parse Retry-After or Groq reset header durations (e.g. '5', '500ms', '1m12.5s', HTTP-date)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        seconds = float(text)
        return max(0.0, seconds)
    except ValueError:
        pass

    parts = _DURATION_PART_RE.findall(text.lower())
    if parts and "".join(f"{n}{u}" for n, u in parts) == re.sub(r"\s+", "", text.lower()):
        total = 0.0
        for num_str, unit in parts:
            num = float(num_str)
            if unit == "ms":
                total += num / 1000.0
            elif unit == "s":
                total += num
            elif unit == "m":
                total += num * 60.0
            elif unit == "h":
                total += num * 3600.0
        return max(0.0, total)

    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError):
        return None


def _get_header_ci(headers: Mapping[str, str], name: str) -> Optional[str]:
    target = name.lower()
    for key, val in headers.items():
        if key.lower() == target:
            return val
    return None


def compute_retry_wait(
    headers: Optional[Mapping[str, str]],
    attempt: int,
    base_backoff: float = 2.0,
    max_backoff: float = 60.0,
    max_wait: float = 120.0,
) -> tuple[float, str]:
    """Return (wait_seconds, reason) using Retry-After / reset headers, else exponential backoff with jitter."""
    header_waits: list[tuple[float, str]] = []
    if headers:
        retry_after = parse_duration_seconds(_get_header_ci(headers, "Retry-After"))
        if retry_after is not None:
            header_waits.append((retry_after, "Retry-After"))

        for limit_kind in ("requests", "tokens"):
            reset_val = parse_duration_seconds(
                _get_header_ci(headers, f"x-ratelimit-reset-{limit_kind}")
            )
            if reset_val is None:
                continue
            rem_raw = _get_header_ci(headers, f"x-ratelimit-remaining-{limit_kind}")
            if rem_raw is not None:
                try:
                    if float(rem_raw) > 0 and retry_after is not None:
                        continue
                except ValueError:
                    pass
            header_waits.append((reset_val, f"x-ratelimit-reset-{limit_kind}"))

    if header_waits:
        wait_s, source = max(header_waits, key=lambda x: x[0])
        jitter = random.uniform(0.1, 0.5)
        return min(max_wait, wait_s + jitter), f"header:{source}"

    exp_delay = min(max_backoff, base_backoff * (2**attempt))
    jittered = random.uniform(0.5 * exp_delay, exp_delay)
    return min(max_wait, jittered), "exponential_backoff"


def _extract_error_message(response: requests.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if err:
                return str(err)
    except ValueError:
        pass
    text = (response.text or "").strip()
    return text[:200] if text else response.reason or "HTTP error"


def call_llm(system: str, user: str) -> tuple[str, Optional[int], Optional[int], float]:
    """Call an OpenAI-compatible chat completions endpoint with dynamic rate-limit retry handling."""
    base = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
    key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    if not base or not key or not model:
        raise RuntimeError("Configure LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in .env")

    timeout_s = _env_int("LLM_TIMEOUT_SECONDS", 30)
    max_retries = max(0, _env_int("LLM_MAX_RETRIES", 5))
    base_backoff = max(0.1, _env_float("LLM_BACKOFF_BASE_SECONDS", 2.0))
    max_backoff = max(base_backoff, _env_float("LLM_BACKOFF_MAX_SECONDS", 60.0))
    max_wait = max(1.0, _env_float("LLM_MAX_RETRY_WAIT_SECONDS", 120.0))

    last_error = "Unknown LLM request failure"
    for attempt in range(max_retries + 1):
        start = time.perf_counter()
        try:
            response = requests.post(
                f"{base}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "temperature": 0.2,
                },
                timeout=timeout_s,
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt >= max_retries:
                raise RuntimeError(f"LLM request failed after {attempt + 1} attempts: {last_error}") from exc
            wait_s, _ = compute_retry_wait(None, attempt, base_backoff, max_backoff, max_wait)
            time.sleep(wait_s)
            continue

        if response.status_code in RETRYABLE_STATUS_CODES:
            detail = _extract_error_message(response)
            last_error = f"HTTP {response.status_code}: {detail}"
            if attempt >= max_retries:
                raise RuntimeError(f"LLM request failed after {attempt + 1} attempts ({last_error})")
            wait_s, _ = compute_retry_wait(
                response.headers, attempt, base_backoff, max_backoff, max_wait
            )
            time.sleep(wait_s)
            continue

        if not response.ok:
            detail = _extract_error_message(response)
            raise RuntimeError(f"LLM request failed with HTTP {response.status_code}: {detail}")

        payload: dict[str, Any] = response.json()
        choices = payload.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise RuntimeError("LLM provider returned no choices in response")
        message = choices[0].get("message") or {}
        answer = message.get("content")
        if answer is None:
            raise RuntimeError("LLM provider returned empty message content")
        usage = payload.get("usage") or {}
        return (
            str(answer),
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
            round(time.perf_counter() - start, 3),
        )

    raise RuntimeError(last_error)
