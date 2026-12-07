from __future__ import annotations

from datetime import date, datetime

from src.soap.models import SOAPRenderContext


def build_soap_render_context(
    *,
    date_of_birth: date | None,
    occurred_at: datetime,
    gender: str | None,
    encounter_type: str | None,
    exclude_case_id: str | None = None,
) -> SOAPRenderContext:
    """Build the small PHI-free context used by SOAP template selection."""

    age_bucket = "unknown"
    if date_of_birth is not None:
        encounter_date = occurred_at.date()
        age_years = (
            encounter_date.year
            - date_of_birth.year
            - ((encounter_date.month, encounter_date.day) < (date_of_birth.month, date_of_birth.day))
        )
        if 0 <= age_years <= 130:
            if age_years < 18:
                age_bucket = "pediatric"
            elif age_years < 65:
                age_bucket = "adult"
            else:
                age_bucket = "older_adult"

    normalized_gender = gender if gender in {"male", "female", "other", "unknown"} else "unknown"
    return SOAPRenderContext(
        age_bucket=age_bucket,
        gender=normalized_gender,
        encounter_type=(encounter_type or "").strip() or None,
        exclude_case_id=exclude_case_id,
    )


__all__ = ["build_soap_render_context"]
