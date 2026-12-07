from datetime import UTC, datetime, timedelta

from src.services.admin_analytics import classify_backlog


def test_classify_backlog_uses_disjoint_age_bands_and_keeps_future_encounters_new():
    now = datetime(2026, 8, 31, 12, tzinfo=UTC)

    result = classify_backlog(
        [
            now + timedelta(hours=1),
            now - timedelta(hours=23),
            now - timedelta(days=1),
            now - timedelta(days=2, hours=23),
            now - timedelta(days=3),
            now - timedelta(days=7, hours=23),
            now - timedelta(days=8),
        ],
        now=now,
    )

    assert result.model_dump() == {
        "total_open": 7,
        "under_24h": 2,
        "days_1_2": 2,
        "days_3_7": 2,
        "over_7_days": 1,
    }
