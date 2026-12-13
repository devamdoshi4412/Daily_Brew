# Evaluation protocol

Run baseline and optimized on the identical `questions.txt` using `python run_eval.py`.
Review `results/baseline.json` and `results/optimized.json` question by question against `expected.md`.
Record `good` or `bad` per question in `manual_scores.json`. Do not score an answer good merely because it sounds fluent; check every required fact and safety condition.

## Final recorded results (15-question run)

| Metric | Baseline | Optimized |
|---|---:|---:|
| Successful calls | 15/15 | 15/15 |
| Average input tokens | 979.47 | 211.60 |
| Average output tokens | 144.60 | 92.80 |
| Average latency | 0.775 sec | 0.487 sec |
| Estimated INR / 1,000 questions | ₹20.2516 | ₹6.4285 |
| Manual quality score | 86.7% | 100% |

- Input tokens reduced by 78.4%; output tokens reduced by 35.8%.
- Latency reduced by 37.2%; estimated cost reduced by 68.3%.
- Manual quality improved by 13.3 percentage points.
- Quality scores reflect manual grading of the 15 questions against `expected.md`, and cost figures are theoretical estimates based on model pricing.
