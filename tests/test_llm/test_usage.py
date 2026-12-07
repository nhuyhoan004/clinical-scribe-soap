import json

from src.llm.usage import DailyUsageLogger


def test_daily_usage_logger_writes_token_cost_totals(tmp_path):
    logger = DailyUsageLogger(log_dir=tmp_path)

    logger.log(provider="groq", model="m", prompt_tokens=2, completion_tokens=3, cost_usd=0.5)
    logger.log(provider="groq", model="m", prompt_tokens=1, completion_tokens=1, cost_usd=0.25)

    total = logger.daily_total()
    lines = (tmp_path / "llm_usage.jsonl").read_text(encoding="utf-8").splitlines()

    assert len(lines) == 2
    first_record = json.loads(lines[0])
    assert first_record["total_tokens"] == 5
    assert first_record["attempts"] == 1
    assert first_record["latency_ms"] is None
    assert total["total_tokens"] == 7
    assert total["cost_usd"] == 0.75


def test_usage_logger_persists_only_phi_free_provider_response_metadata(tmp_path):
    logger = DailyUsageLogger(log_dir=tmp_path)

    logger.log(
        provider="openai",
        model="gpt-5-nano",
        finish_reason="stop",
        response_id="chatcmpl-safe-correlation",
        refusal_detected=True,
    )

    record = json.loads(logger.path.read_text(encoding="utf-8"))
    assert record["finish_reason"] == "stop"
    assert record["response_id"] == "chatcmpl-safe-correlation"
    assert record["refusal_detected"] is True
    assert "refusal_text" not in record
