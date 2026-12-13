from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from brew_buddy.baseline import answer as baseline_answer
from brew_buddy.common import has_llm_config
from brew_buddy.optimized import answer as optimized_answer

ROOT = Path(__file__).resolve().parent


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    return float(raw) if raw else default


def is_successful_result(row: Optional[dict[str, Any]]) -> bool:
    """Return True only when a question result has a non-empty answer and no error."""
    if not isinstance(row, dict):
        return False
    if row.get("error"):
        return False
    ans = row.get("answer")
    return isinstance(ans, str) and bool(ans.strip())


def _load_existing_results(path: Path) -> dict[int, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    if not isinstance(rows, list):
        return {}
    indexed: dict[int, dict[str, Any]] = {}
    for idx, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            continue
        q_num = row.get("question_number", idx)
        if isinstance(q_num, int):
            indexed[q_num] = row
    return indexed


def _write_results(path: Path, results_by_num: dict[int, dict[str, Any]]) -> None:
    ordered = [results_by_num[k] for k in sorted(results_by_num)]
    path.write_text(json.dumps(ordered, indent=2, ensure_ascii=False), encoding="utf-8")


def run_phase(
    label: str,
    fn: Callable[[str], dict[str, Any]],
    questions: list[str],
    out_path: Path,
    request_delay_s: float,
    resume: bool = True,
) -> tuple[int, int, int]:
    """Run one evaluation phase sequentially with resume and failure preservation.

    Returns (succeeded_count, failed_count, live_llm_calls_made).
    """
    existing = _load_existing_results(out_path) if resume else {}
    results_by_num: dict[int, dict[str, Any]] = dict(existing)
    live_calls = 0
    resumed_count = 0

    for i, q in enumerate(questions, 1):
        prev = existing.get(i)
        if resume and prev and prev.get("question") == q and is_successful_result(prev):
            resumed_count += 1
            continue

        prior_failures: list[dict[str, Any]] = []
        if prev and prev.get("question") == q:
            if isinstance(prev.get("failed_attempts"), list):
                prior_failures.extend(prev["failed_attempts"])
            if prev.get("error"):
                # Keep previous error if it wasn't already recorded in failed_attempts.
                if not prior_failures or prior_failures[-1].get("error") != prev["error"]:
                    prior_failures.append(
                        {
                            "error": str(prev["error"]),
                            "recorded_at": prev.get("failed_at") or "previous_run",
                        }
                    )

        called_llm = True
        try:
            item = fn(q)
            item["question_number"] = i
            called_llm = bool(item.get("llm_called", True))
            if prior_failures:
                item["prior_failed_attempts"] = prior_failures
            results_by_num[i] = item
        except Exception as exc:
            err_msg = str(exc)
            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
            prior_failures.append({"error": err_msg, "recorded_at": now_iso})
            results_by_num[i] = {
                "question": q,
                "question_number": i,
                "error": err_msg,
                "failed_at": now_iso,
                "failed_attempts": prior_failures,
                "input_tokens": None,
                "output_tokens": None,
                "latency_s": None,
            }

        _write_results(out_path, results_by_num)
        if called_llm:
            live_calls += 1
            has_pending = any(
                not (
                    resume
                    and existing.get(j)
                    and existing[j].get("question") == questions[j - 1]
                    and is_successful_result(existing[j])
                )
                for j in range(i + 1, len(questions) + 1)
            )
            if request_delay_s > 0 and has_pending:
                time.sleep(request_delay_s)

    ordered = [results_by_num[k] for k in sorted(results_by_num)]
    succeeded = sum(1 for r in ordered if is_successful_result(r))
    failed = len(ordered) - succeeded
    print(
        f"{label}: {succeeded}/{len(questions)} succeeded ({resumed_count} resumed, "
        f"{live_calls} live LLM calls, {failed} failed); saved results/{label}.json"
    )
    return succeeded, failed, live_calls


def main(argv: Optional[list[str]] = None) -> int:
    """Run sequential baseline and optimized Brew Buddy evaluations against eval/questions.txt."""
    parser = argparse.ArgumentParser(description="Run sequential Brew Buddy evaluation.")
    parser.add_argument(
        "--delay",
        type=float,
        default=max(0.0, _env_float("EVAL_REQUEST_DELAY_SECONDS", 2.0)),
        help="Delay in seconds between live LLM requests (default: EVAL_REQUEST_DELAY_SECONDS or 2.0).",
    )
    parser.add_argument(
        "--cooldown",
        type=float,
        default=max(0.0, _env_float("EVAL_PHASE_COOLDOWN_SECONDS", 15.0)),
        help="Cooldown in seconds between baseline and optimized phases (default: EVAL_PHASE_COOLDOWN_SECONDS or 15.0).",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Ignore existing results and re-run all questions from scratch.",
    )
    args = parser.parse_args(argv)

    if not has_llm_config():
        print(
            "Live evaluation cannot run: configure LLM_BASE_URL, LLM_API_KEY, and LLM_MODEL in .env."
        )
        return 1

    questions = [
        x.strip()
        for x in (ROOT / "eval/questions.txt").read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]
    results_dir = ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    resume = not args.fresh

    _, base_failed, base_live_calls = run_phase(
        "baseline",
        baseline_answer,
        questions,
        results_dir / "baseline.json",
        request_delay_s=args.delay,
        resume=resume,
    )

    if base_live_calls > 0 and args.cooldown > 0:
        opt_existing = _load_existing_results(results_dir / "optimized.json") if resume else {}
        opt_needs_llm = any(
            not (
                resume
                and opt_existing.get(j)
                and opt_existing[j].get("question") == q
                and is_successful_result(opt_existing[j])
            )
            for j, q in enumerate(questions, 1)
        )
        if opt_needs_llm:
            print(f"Cooling down for {args.cooldown:.1f}s before optimized phase...")
            time.sleep(args.cooldown)

    _, opt_failed, _ = run_phase(
        "optimized",
        optimized_answer,
        questions,
        results_dir / "optimized.json",
        request_delay_s=args.delay,
        resume=resume,
    )

    return 1 if (base_failed > 0 or opt_failed > 0) else 0


if __name__ == "__main__":
    sys.exit(main())
