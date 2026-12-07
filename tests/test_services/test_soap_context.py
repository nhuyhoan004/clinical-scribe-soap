from datetime import UTC, date, datetime

from src.services.soap_context import build_soap_render_context


def test_build_context_calculates_age_at_encounter_without_identifiers():
    context = build_soap_render_context(
        date_of_birth=date(2010, 8, 20),
        occurred_at=datetime(2026, 8, 19, tzinfo=UTC),
        gender="female",
        encounter_type="Khám mới",
    )

    assert context.age_bucket == "pediatric"
    assert context.gender == "female"
    assert context.encounter_type == "Khám mới"
    assert set(context.model_dump()) == {
        "age_bucket",
        "gender",
        "encounter_type",
        "exclude_case_id",
    }


def test_build_context_rejects_implausible_age_and_unknown_gender():
    context = build_soap_render_context(
        date_of_birth=date(1800, 1, 1),
        occurred_at=datetime(2026, 8, 19),
        gender="not-recorded",
        encounter_type=" ",
    )

    assert context.age_bucket == "unknown"
    assert context.gender == "unknown"
    assert context.encounter_type is None
