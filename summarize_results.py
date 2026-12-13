from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent
# Replace these with the selected provider/model's published prices, in INR per 1M tokens.
INPUT_PRICE_PER_MILLION_INR = 15.75169
OUTPUT_PRICE_PER_MILLION_INR = 33.35652


def is_successful_result(row: dict[str, Any]) -> bool:
    """Return True only when a result succeeded with a non-empty answer and no error."""
    if not isinstance(row, dict) or row.get("error"):
        return False
    ans = row.get("answer")
    return isinstance(ans, str) and bool(ans.strip())


def load_manual_scores() -> dict[str, dict[str, str]]:
    """Load manual quality judgments from eval/manual_scores.json if available."""
    scores_path = ROOT / "eval/manual_scores.json"
    if not scores_path.exists():
        return {}
    return json.loads(scores_path.read_text(encoding="utf-8"))


def main() -> None:
    """Print token usage, latency, estimated cost, and manual quality summaries."""
    manual_scores = load_manual_scores()

    for label in ("baseline", "optimized"):
        path = ROOT / f"results/{label}.json"
        if not path.exists():
            print(label, "No results file. Run python run_eval.py first.")
            continue
        rows = json.loads(path.read_text(encoding="utf-8"))
        valid = [r for r in rows if is_successful_result(r)]
        failed = len(rows) - len(valid)
        inputs = [r["input_tokens"] for r in valid if isinstance(r.get("input_tokens"), (int, float))]
        outputs = [r["output_tokens"] for r in valid if isinstance(r.get("output_tokens"), (int, float))]
        latencies = [r["latency_s"] for r in valid if isinstance(r.get("latency_s"), (int, float))]
        print(f"\n{label}: {len(valid)}/{len(rows)} successful calls")
        if failed > 0:
            print(f"failed calls: {failed} (excluded from averages; rerun python run_eval.py to resume)")
        print("avg input tokens:", round(sum(inputs) / len(inputs), 2) if inputs else "not available")
        print("avg output tokens:", round(sum(outputs) / len(outputs), 2) if outputs else "not available")
        print("avg latency seconds:", round(sum(latencies) / len(latencies), 3) if latencies else "not available")
        if (
            inputs
            and outputs
            and INPUT_PRICE_PER_MILLION_INR is not None
            and OUTPUT_PRICE_PER_MILLION_INR is not None
        ):
            avg_in = sum(inputs) / len(inputs)
            avg_out = sum(outputs) / len(outputs)
            cost_1000 = (
                avg_in * 1000 * INPUT_PRICE_PER_MILLION_INR
                + avg_out * 1000 * OUTPUT_PRICE_PER_MILLION_INR
            ) / 1_000_000
            print("estimated INR / 1,000 questions:", round(cost_1000, 4))
        else:
            print("estimated cost: set actual model prices before reporting")

        label_scores = manual_scores.get(label, {})
        if label_scores:
            judgments = [str(v).strip().lower() for v in label_scores.values()]
            good_count = sum(1 for v in judgments if v == "good")
            total_scored = len(judgments)
            pct = round((good_count / total_scored) * 100, 1) if total_scored else 0.0
            print(f"manual quality score: {good_count}/{total_scored} good ({pct}%)")
        else:
            print("manual quality score: enter judgments in eval/manual_scores.json")


if __name__ == "__main__":
    main()
