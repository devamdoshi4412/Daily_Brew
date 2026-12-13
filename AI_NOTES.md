# AI development notes

> Recorded from real Google Antigravity development, debugging, and audit sessions (`ai-logs/antigravity-session-2026-12-11.md`) and live evaluation runs.

## Three AI mistakes caught and fixed

1. **Observed issue:** Runtime `TypeError: unsupported operand type(s) for |: 'type' and 'NoneType'` in `summarize_results.py` (line 7: `INPUT_PRICE_PER_MILLION_INR: float | None = None`) and similar eager `| None` PEP 604 union annotations added across `brew_buddy/common.py`, `run_eval.py`, and `order_tracker/service.py` without `from __future__ import annotations`.
   - **How I caught it:** Executing `summarize_results.py` triggered the `TypeError` on annotation evaluation (and `/usr/bin/python3` on macOS runs Python 3.9.6, which does not support runtime `float | None` evaluation).
   - **Fix:** Added `from __future__ import annotations` at the top of project Python modules, replaced `| None` annotations with `typing.Optional[...]` in `summarize_results.py`, `brew_buddy/common.py`, `run_eval.py`, and `order_tracker/service.py`, and added `test_summarize_results_import_and_cli_execution`.

2. **Observed issue:** Overly strict test assumption in `tests/test_brew_buddy.py` (`test_summarize_results_import_and_cli_execution`) asserting `reloaded.INPUT_PRICE_PER_MILLION_INR is None`, which assumed pricing placeholders would remain `None`.
   - **How I caught it:** Running `pytest -v` after entering the actual published model pricing (`15.75169`) in `summarize_results.py` failed with `AssertionError: assert 15.75169 is None`.
   - **Fix:** Updated the regression test to allow `None` or a numeric `(int, float)` pricing value so configured pricing passes automated tests without modifying actual pricing constants.

3. **Observed issue:** Early retrieval/routing and Part C fixture bugs in the initial codebase—`brew_buddy/optimized.py` gave all `brewing` KB entries a `+2` boost on `"brew"`, causing Gujarati/Hinglish storage query Q8 (`"Cold brew kholya pachi ketla divas chale?"`) to retrieve brewing snippets and miss `kb-001`, missed order-handoff phrases on Q5/Q7, and used double-escaped `"\\n\\n"`; in Part C, `order_tracker/generate_data.py` sampled `customer_phone` and `customer_name` independently (producing mismatched names on 149/150 phones), and `order_tracker/app.py` unconditionally called `INSERT OR REPLACE` `initialize()` on startup.
   - **How I caught it:** Running `classify()` and `retrieve()` across all 15 questions in `eval/questions.txt` and performing a read-only SQLite audit (`sqlite3` query checks + code inspection) on `order_tracker/data/orders.db`.
   - **Fix:** Added stopword filtering, Hinglish/Gujarati synonyms, and intent-specific topic boosts in `brew_buddy/optimized.py`; fixed newline joins in `common.py` and `optimized.py`; added deterministic `phone_to_name` mapping in `order_tracker/generate_data.py` (preserving existing CSV/DB fixtures untouched); and separated non-destructive `ensure_schema()` from `seed_if_empty()` in `order_tracker/db.py`.

## One independent decision

- **AI suggestion:** Using a generic OpenAI-compatible paid endpoint or switching providers / local models when Groq's free tier returned `HTTP 429` rate-limit errors on 8 of 15 questions during initial evaluation runs.
- **My decision:** Stay strictly on Groq's free tier (`https://api.groq.com/openai/v1`) with `openai/gpt-oss-20b` instead of enabling billing, upgrading plans, or switching to a paid or local model, and adapt `brew_buddy/common.py` and `run_eval.py` for reliable sequential execution.
- **Reason:** Keeps real evaluation spend at zero (`₹0`) without local hardware bottlenecks, preserves a fair apples-to-apples comparison on `openai/gpt-oss-20b` across all 15 questions using `Retry-After` / `x-ratelimit-reset-*` headers, exponential backoff with jitter, configurable pacing/cooldown, and incremental resume, and achieved `15/15` successful calls for both runs (`86.7%` → `100%` manual quality, `78.4%` input token reduction).

## Verification performed
- [x] Ran both Brew Buddy versions against the same 15 questions (`15/15` successful calls for baseline and optimized).
- [x] Checked token usage returned by the provider (`979.47` avg input / `144.60` avg output baseline vs. `211.60` avg input / `92.80` avg output optimized).
- [x] Manually graded answers against `eval/expected.md` (`13/15` good = `86.7%` baseline; `15/15` good = `100.0%` optimized).
- [x] Checked order search by all three supported identifiers (phone, order ID, AWB) via `pytest` and live Flask `GET` endpoints.
- [x] Checked delayed-shipment and multiple-ticket flags via `pytest` and live Flask dashboard rendering.
