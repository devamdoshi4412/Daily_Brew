# Daily Brew – Tech Intern Take-home Assignment

Implementation scope: **Part B (mandatory) + Part C** from the supplied assignment.

## Features

### Part B – Brew Buddy
- Knowledge base in `kb/` (20 entries).
- Original whole-KB baseline in `brew_buddy/baseline.py`.
- Retrieval-optimized assistant in `brew_buddy/optimized.py`.
- Safety handling for medical, off-topic, and order-status questions.
- 15-question evaluation set and expected-answer rubric.
- Evaluation runner records token usage, latency, estimated cost inputs, and manual quality scores.

### Part C – Order support
- Deterministic generator for 1,000 orders and sample tickets (with consistent customer phone-to-name mapping).
- SQLite-backed order lookup by phone, order ID, or AWB, plus status and ticket channel filters.
- Dashboard summary statistics (total, packed, shipped, delivered, returned, delayed shipments, open tickets).
- Validated order status transitions (`packed → shipped` with required AWB; `shipped → delivered` or `returned`) with timestamps and status history.
- Newest-first customer order history.
- Editable suggested replies for open tickets (drafts persisted locally in SQLite without sending external messages).
- Flags for shipments older than seven days and customers with multiple open tickets.
- Flask dashboard with session CSRF protection, custom 400/404/500 handlers, and debug mode disabled by default.

## Run in under 5 minutes

```bash
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows:
# .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# Optional (only when generating fresh fixtures from scratch):
# python -m order_tracker.generate_data
python -m order_tracker.db
python -m order_tracker.app
```

Open http://127.0.0.1:5000.

> **Security note:** This local demo includes session CSRF protection and disables Flask debug mode by default, but it does **not** include user authentication or role-based access control. Add authentication and set a strong `FLASK_SECRET_KEY` in `.env` before any real production deployment.

### SQLite backup and recovery
- Schema initialization (`ensure_schema`) and fixture seeding (`seed_if_empty`) are separated so normal application startup never overwrites existing orders, statuses, tickets, or edited reply drafts.
- Back up the SQLite database before manual maintenance:
  ```bash
  python -m order_tracker.db --backup
  ```
  This creates a consistent snapshot at `order_tracker/data/orders.backup.db`.
- To restore from backup, stop the server and copy `order_tracker/data/orders.backup.db` back to `order_tracker/data/orders.db`.
- To explicitly reset `orders` and `tickets` back to the CSV fixtures (without deleting `ticket_drafts`), run `python -m order_tracker.db --backup --reset-fixtures`.

To run the automated test suite:

```bash
pytest -v
```

To run the Brew Buddy evaluation on Groq's free tier (`LLM_BASE_URL=https://api.groq.com/openai/v1`, `LLM_MODEL=openai/gpt-oss-20b`), configure `.env` from `.env.example`, then run:

```bash
python run_eval.py
```

### Free-tier evaluation behavior
- **Sequential execution**: Questions run one at a time; deterministic optimized routes (`medical_safety`, `support_handoff`, `off_topic`) do not call the LLM or incur request delays.
- **Dynamic rate-limit handling**: On HTTP `429` or transient `5xx`/network errors, `call_llm()` respects `Retry-After` and Groq `x-ratelimit-reset-requests` / `x-ratelimit-reset-tokens` headers dynamically, falling back to exponential backoff with jitter when reset headers are absent.
- **Configurable pacing & cooldown**: Set `EVAL_REQUEST_DELAY_SECONDS` (default `2.0`) and `EVAL_PHASE_COOLDOWN_SECONDS` (default `15.0`) in `.env`, or override with `--delay` and `--cooldown`.
- **Automatic resume & failure preservation**: Results are saved incrementally to `results/baseline.json` and `results/optimized.json`. Rerunning `python run_eval.py` skips already-successful questions and retries only failed or missing ones while keeping `failed_attempts` history. Use `python run_eval.py --fresh` to start a clean run.
- **Honest reporting**: Failed requests are never counted as successful. If no API credentials are configured, `run_eval.py` reports that live evaluation cannot run and exits without inventing results.

## Evaluation and honest reporting

Both implementations were run on the same 15 questions in `eval/questions.txt` using `openai/gpt-oss-20b` via Groq (`https://api.groq.com/openai/v1`), and each response was manually graded against `eval/expected.md` in `eval/manual_scores.json`.

### Final evaluation results (Part B – Brew Buddy)

| Metric | Baseline | Optimized |
|---|---:|---:|
| Successful calls | 15/15 | 15/15 |
| Average input tokens | 979.47 | 211.60 |
| Average output tokens | 144.60 | 92.80 |
| Average latency | 0.775 sec | 0.487 sec |
| Estimated INR / 1,000 questions | ₹20.2516 | ₹6.4285 |
| Manual quality score | 86.7% | 100% |

**Observed improvements (Optimized vs. Baseline):**
- Input tokens reduced by 78.4%.
- Output tokens reduced by 35.8%.
- Latency reduced by 37.2%.
- Estimated cost reduced by 68.3%.
- Manual quality improved by 13.3 percentage points.

> **Methodology note:** Quality scores (`86.7%` baseline vs. `100%` optimized) are based on manual evaluation of the 15 questions in `eval/questions.txt`. Cost figures (`₹20.2516` vs. `₹6.4285` per 1,000 questions) are theoretical estimates calculated from the selected model's published per-million-token pricing; the live evaluation runs used Groq's free tier.

To re-summarize recorded results after updating `eval/manual_scores.json` or model pricing in `summarize_results.py`, run:

```bash
python summarize_results.py
```

Cost is estimated as:

`(input_tokens × input_price_per_million + output_tokens × output_price_per_million) / 1,000,000`

Set the actual model's per-million-token prices in `summarize_results.py` before reporting cost. Do not present placeholder or unrun measurements as results.

## Architecture notes

- Retrieval uses lightweight token overlap with topic boosts. It is intentionally transparent and dependency-light.
- The optimized assistant skips the LLM for order-status handoff, medical safety, and off-topic questions where a fixed response is safer or cheaper.
- SQLite indexes `order_id`, `customer_phone`, and `awb`. At 100,000 orders these indexed equality lookups remain appropriate; use `EXPLAIN QUERY PLAN` and consider pagination and query-plan monitoring.
- Country-specific behavior should move into configuration (currency, locale, delivery SLA, shipping rules, language) rather than branching/copying business logic.

## What remains before submission

1. Add actual AI tool transcripts to `ai-logs/`.
2. Complete `AI_NOTES.md` with three real AI mistakes caught and one real independent decision.
3. Record a five-minute walkthrough and add its link here.
4. Push the repository to GitHub and share the repository URL.

## Next week
Add semantic retrieval with a measured benchmark, authenticated support-agent accounts, audit logs for edited replies, pagination, and a real order-management API integration.
