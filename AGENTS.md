# Daily Brew project instructions

## Project
Complete the Daily Brew Tech Intern take-home assignment: mandatory Part B (Brew Buddy) and Part C (order support tool).

## Conventions
- Python 3.10+; type hints for public functions.
- Keep secrets in `.env`; never commit credentials.
- Preserve `brew_buddy/baseline.py` as the unoptimized reference.
- Do not fabricate token usage, latency, cost, or answer-quality scores.
- Keep safety rules explicit: never provide medical advice; escalate order-specific questions.
- Use deterministic data generation for reproducible order fixtures.
- Prefer simple, readable code over unnecessary frameworks.

## Run
1. `python -m venv .venv`
2. Activate the environment.
3. `pip install -r requirements.txt`
4. Copy `.env.example` to `.env` and configure an OpenAI-compatible API endpoint/key/model.
5. `python run_eval.py`
6. `python -m order_tracker.app`

## Important
The supplied assignment asks for actual AI session exports in `ai-logs/` and honest notes about mistakes observed during development. These must be completed from real sessions; do not invent them.
