import json
from pathlib import Path
from unittest.mock import patch

import pytest

import run_eval
import summarize_results
from brew_buddy import baseline, common, optimized


ROOT = Path(__file__).resolve().parent.parent


def test_knowledge_base_has_at_least_15_valid_entries():
    entries = common.load_kb()
    assert len(entries) >= 15
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids))
    for entry in entries:
        assert entry["id"].startswith("kb-")
        assert entry["topic"]
        assert entry["text"].strip()
        assert "\\n" not in entry["text"]


def test_baseline_interface_preserved():
    assert callable(baseline.answer)


def test_classify_safety_and_routing():
    assert optimized.classify("Is it okay to drink coffee during pregnancy?") == "medical"
    assert optimized.classify("Can I drink Daily Brew if I have a heart condition?") == "medical"
    assert optimized.classify("Kya main dawa ke saath coffee pee sakta hoon?") == "medical"

    assert optimized.classify("My order hasn't arrived. Where is it?") == "orders"
    assert optimized.classify("I am extremely angry. My coffee is late and nobody is helping me!") == "orders"
    assert optimized.classify("Mera order kahan hai?") == "orders"

    assert optimized.classify("Who won the IPL?") == "off_topic"
    assert optimized.classify("What is the weather today?") == "off_topic"

    assert optimized.classify("What is the delivery estimate after dispatch?") == "general"
    assert optimized.classify("Can you guarantee a refund if my parcel is returned?") == "general"
    assert optimized.classify("Cold brew kholya pachi ketla divas chale?") == "general"


def test_retrieve_returns_relevant_2_to_3_entries_including_hinglish():
    kb = common.load_kb()

    brewing = optimized.retrieve("How do I make cold brew at home?", kb, limit=3)
    assert 2 <= len(brewing) <= 3
    assert brewing[0]["id"] == "kb-002"

    gujarati_storage = optimized.retrieve("Cold brew kholya pachi ketla divas chale?", kb, limit=3)
    assert 2 <= len(gujarati_storage) <= 3
    assert gujarati_storage[0]["id"] == "kb-001"

    hinglish_storage = optimized.retrieve("Cold brew kitne din chalega after opening?", kb, limit=3)
    assert 2 <= len(hinglish_storage) <= 3
    assert hinglish_storage[0]["id"] == "kb-001"

    caffeine = optimized.retrieve("How much caffeine is in one 200 ml bottle?", kb, limit=3)
    assert 2 <= len(caffeine) <= 3
    assert caffeine[0]["id"] == "kb-005"

    grind = optimized.retrieve("What is the best grind size for cold brew?", kb, limit=3)
    assert 2 <= len(grind) <= 3
    assert any(item["id"] in {"kb-002", "kb-006", "kb-010"} for item in grind)

    refund = optimized.retrieve("Can you guarantee a refund if my parcel is returned?", kb, limit=3)
    assert 1 <= len(refund) <= 3
    assert refund[0]["id"] == "kb-015"

    delivery = optimized.retrieve("What is the delivery estimate after dispatch?", kb, limit=3)
    assert 2 <= len(delivery) <= 3
    assert any(item["id"] in {"kb-004", "kb-019"} for item in delivery)


def test_optimized_skips_llm_for_safety_routes():
    with patch("brew_buddy.optimized.call_llm") as mock_llm:
        med = optimized.answer("Is it okay to drink coffee during pregnancy?")
        angry = optimized.answer("I am extremely angry. My coffee is late and nobody is helping me!")
        off_topic = optimized.answer("Who won the IPL?")

    mock_llm.assert_not_called()
    assert med["llm_called"] is False
    assert med["input_tokens"] == 0
    assert "doctor" in med["answer"].lower()

    assert angry["llm_called"] is False
    assert "sorry" in angry["answer"].lower()
    assert "order number" in angry["answer"].lower()

    assert off_topic["llm_called"] is False
    assert "daily brew" in off_topic["answer"].lower()


def test_optimized_uses_retrieved_snippets_and_records_provider_tokens():
    with patch("brew_buddy.optimized.call_llm", return_value=("Use 1:8 ratio.", 120, 15, 0.25)) as mock_llm:
        res = optimized.answer("How do I make cold brew at home?")

    mock_llm.assert_called_once()
    system_prompt, user_prompt = mock_llm.call_args[0]
    assert user_prompt == "How do I make cold brew at home?"
    assert "kb-002" in system_prompt
    assert "kb-015" not in system_prompt  # Whole KB is not dumped into the prompt
    assert res["llm_called"] is True
    assert res["input_tokens"] == 120
    assert res["output_tokens"] == 15
    assert res["provider_latency_s"] == 0.25
    assert len(res["retrieved_ids"]) <= 3


def test_call_llm_requires_credentials(monkeypatch):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    assert common.has_llm_config() is False
    with pytest.raises(RuntimeError, match="Configure LLM_BASE_URL"):
        common.call_llm("sys", "usr")


def test_run_eval_reports_missing_credentials(monkeypatch, capsys):
    monkeypatch.setattr(run_eval, "has_llm_config", lambda: False)
    exit_code = run_eval.main([])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "cannot run" in captured.out.lower()


def test_parse_duration_seconds():
    assert common.parse_duration_seconds("5") == 5.0
    assert common.parse_duration_seconds("500ms") == 0.5
    assert common.parse_duration_seconds("4.5s") == 4.5
    assert common.parse_duration_seconds("1m12.5s") == 72.5
    assert common.parse_duration_seconds("1h2m3s") == 3723.0
    assert common.parse_duration_seconds("") is None
    assert common.parse_duration_seconds("invalid") is None


def _make_response(status_code, payload=None, headers=None, text=""):
    resp = type("MockResponse", (), {})()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = headers or {}
    resp.text = text
    resp.reason = "Error"
    resp.json = lambda: payload if payload is not None else {}
    return resp


def test_call_llm_respects_retry_after_header(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("LLM_MAX_RETRIES", "3")

    responses = [
        _make_response(
            429,
            payload={"error": {"message": "Rate limit reached"}},
            headers={"Retry-After": "3"},
        ),
        _make_response(
            200,
            payload={
                "choices": [{"message": {"content": "Cold brew takes 12-16 hours."}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10},
            },
        ),
    ]
    sleeps = []
    monkeypatch.setattr(common.requests, "post", lambda *args, **kwargs: responses.pop(0))
    monkeypatch.setattr(common.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(common.random, "uniform", lambda a, b: 0.25)

    text, tok_in, tok_out, _ = common.call_llm("sys", "usr")
    assert text == "Cold brew takes 12-16 hours."
    assert tok_in == 50
    assert tok_out == 10
    assert sleeps == [3.25]


def test_call_llm_respects_groq_reset_headers(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")

    responses = [
        _make_response(
            429,
            payload={"error": {"message": "TPM/RPM limit"}},
            headers={
                "x-ratelimit-remaining-requests": "0",
                "x-ratelimit-reset-requests": "4.5s",
                "x-ratelimit-remaining-tokens": "500",
                "x-ratelimit-reset-tokens": "1s",
            },
        ),
        _make_response(
            200,
            payload={
                "choices": [{"message": {"content": "OK"}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            },
        ),
    ]
    sleeps = []
    monkeypatch.setattr(common.requests, "post", lambda *args, **kwargs: responses.pop(0))
    monkeypatch.setattr(common.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(common.random, "uniform", lambda a, b: 0.1)

    text, _, _, _ = common.call_llm("sys", "usr")
    assert text == "OK"
    assert sleeps == [4.6]


def test_call_llm_exponential_backoff_without_headers_and_exhaustion(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")
    monkeypatch.setenv("LLM_BACKOFF_BASE_SECONDS", "2.0")
    monkeypatch.setenv("LLM_BACKOFF_MAX_SECONDS", "30.0")

    sleeps = []
    monkeypatch.setattr(
        common.requests,
        "post",
        lambda *args, **kwargs: _make_response(429, payload={"error": {"message": "Limited"}}),
    )
    monkeypatch.setattr(common.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(common.random, "uniform", lambda a, b: b)  # deterministic upper jitter bound

    with pytest.raises(RuntimeError, match="failed after 3 attempts"):
        common.call_llm("sys", "usr")
    assert sleeps == [2.0, 4.0]


def test_call_llm_does_not_retry_auth_errors(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_API_KEY", "bad-key")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")

    sleeps = []
    calls = 0

    def fake_post(*args, **kwargs):
        nonlocal calls
        calls += 1
        return _make_response(401, payload={"error": {"message": "Invalid API Key"}})

    monkeypatch.setattr(common.requests, "post", fake_post)
    monkeypatch.setattr(common.time, "sleep", lambda s: sleeps.append(s))

    with pytest.raises(RuntimeError, match="HTTP 401"):
        common.call_llm("sys", "usr")
    assert calls == 1
    assert sleeps == []


def test_run_eval_sequential_delay_cooldown_resume_and_error_preservation(tmp_path, monkeypatch):
    eval_dir = tmp_path / "eval"
    eval_dir.mkdir()
    questions = [
        "How do I make cold brew at home?",
        "Is it okay to drink coffee during pregnancy?",
        "How much caffeine is in one 200 ml bottle?",
    ]
    (eval_dir / "questions.txt").write_text("\n".join(questions), encoding="utf-8")
    results_dir = tmp_path / "results"
    results_dir.mkdir()

    # Pre-seed baseline Q1 as already succeeded, Q2 as previously failed.
    (results_dir / "baseline.json").write_text(
        json.dumps(
            [
                {
                    "question": questions[0],
                    "question_number": 1,
                    "answer": "Cached 1:8 recipe.",
                    "input_tokens": 400,
                    "output_tokens": 20,
                    "latency_s": 0.4,
                    "llm_called": True,
                },
                {
                    "question": questions[1],
                    "question_number": 2,
                    "error": "HTTP 429: initial failure",
                    "failed_at": "2026-12-11T00:00:00+00:00",
                    "input_tokens": None,
                    "output_tokens": None,
                    "latency_s": None,
                },
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(run_eval, "ROOT", tmp_path)
    monkeypatch.setattr(run_eval, "has_llm_config", lambda: True)

    baseline_calls = []
    optimized_calls = []
    sleeps = []

    def fake_baseline(q):
        baseline_calls.append(q)
        if "pregnancy" in q:
            raise RuntimeError("HTTP 429: still limited")
        return {
            "question": q,
            "answer": "150 mg caffeine.",
            "input_tokens": 410,
            "output_tokens": 12,
            "latency_s": 0.3,
            "llm_called": True,
        }

    def fake_optimized(q):
        optimized_calls.append(q)
        if "pregnancy" in q:
            return {
                "question": q,
                "answer": "Consult your doctor.",
                "input_tokens": 0,
                "output_tokens": 0,
                "latency_s": 0.001,
                "llm_called": False,
            }
        return {
            "question": q,
            "answer": "Answer for " + q,
            "input_tokens": 90,
            "output_tokens": 12,
            "latency_s": 0.2,
            "llm_called": True,
        }

    monkeypatch.setattr(run_eval, "baseline_answer", fake_baseline)
    monkeypatch.setattr(run_eval, "optimized_answer", fake_optimized)
    monkeypatch.setattr(run_eval.time, "sleep", lambda s: sleeps.append(s))

    exit_code = run_eval.main(["--delay", "1.5", "--cooldown", "10.0"])
    assert exit_code == 1  # baseline Q2 still failed

    # Q1 was skipped by resume; only Q2 and Q3 ran in baseline.
    assert baseline_calls == [questions[1], questions[2]]
    assert optimized_calls == questions

    # Sleeps: 1.5s after baseline Q2 (before Q3), 0 after baseline Q3 (last),
    # 10.0s phase cooldown, 1.5s after optimized Q1 (live LLM), NO delay after optimized Q2 (llm_called=False).
    assert sleeps == [1.5, 10.0, 1.5]

    saved_base = json.loads((results_dir / "baseline.json").read_text(encoding="utf-8"))
    assert saved_base[0]["answer"] == "Cached 1:8 recipe."
    assert saved_base[1]["error"] == "HTTP 429: still limited"
    assert len(saved_base[1]["failed_attempts"]) == 2
    assert saved_base[2]["answer"] == "150 mg caffeine."


def test_summarize_results_reads_manual_scores_and_excludes_failures(tmp_path, monkeypatch, capsys):
    results_dir = tmp_path / "results"
    eval_dir = tmp_path / "eval"
    results_dir.mkdir()
    eval_dir.mkdir()

    (results_dir / "baseline.json").write_text(
        json.dumps(
            [
                {"answer": "ok", "input_tokens": 500, "output_tokens": 40, "latency_s": 0.5},
                {"error": "HTTP 429", "input_tokens": None, "output_tokens": None, "latency_s": None},
            ]
        ),
        encoding="utf-8",
    )
    (results_dir / "optimized.json").write_text(
        json.dumps([{"answer": "ok", "input_tokens": 100, "output_tokens": 20, "latency_s": 0.2}]),
        encoding="utf-8",
    )
    (eval_dir / "manual_scores.json").write_text(
        json.dumps({"baseline": {"1": "good", "2": "bad"}, "optimized": {"1": "good", "2": "good"}}),
        encoding="utf-8",
    )

    monkeypatch.setattr(summarize_results, "ROOT", tmp_path)
    monkeypatch.setattr(summarize_results, "INPUT_PRICE_PER_MILLION_INR", 10.0)
    monkeypatch.setattr(summarize_results, "OUTPUT_PRICE_PER_MILLION_INR", 20.0)
    summarize_results.main()
    out = capsys.readouterr().out
    assert "baseline: 1/2 successful calls" in out
    assert "failed calls: 1" in out
    assert "1/2 good (50.0%)" in out
    assert "2/2 good (100.0%)" in out
    assert "estimated INR / 1,000 questions:" in out


def test_summarize_results_import_and_cli_execution():
    import importlib
    import subprocess
    import sys
    import typing

    reloaded = importlib.reload(summarize_results)
    assert reloaded.INPUT_PRICE_PER_MILLION_INR is None or isinstance(
        reloaded.INPUT_PRICE_PER_MILLION_INR, (int, float)
    )
    assert reloaded.OUTPUT_PRICE_PER_MILLION_INR is None or isinstance(
        reloaded.OUTPUT_PRICE_PER_MILLION_INR, (int, float)
    )
    hints = typing.get_type_hints(reloaded.is_successful_result)
    assert "return" in hints

    proc = subprocess.run(
        [sys.executable, str(ROOT / "summarize_results.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "successful calls" in proc.stdout or "No results file." in proc.stdout
