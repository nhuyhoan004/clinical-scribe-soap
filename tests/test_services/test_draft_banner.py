"""Quy tắc chọn banner bản nháp (BL-043). Không cần Postgres."""

from datetime import UTC, datetime

import pytest

from src.services.draft_banner import note_disclaimer_catalogue, resolve_note_banner

SIGNED_AT = datetime(2026, 8, 1, 10, 42, tzinfo=UTC)


def test_draft_note_gets_draft_banner():
    banner = resolve_note_banner(status="draft")

    assert banner.state == "draft"
    assert banner.label == "BẢN NHÁP"
    assert banner.requires_review is True
    assert banner.signed_at is None
    assert banner.signed_by_display_name is None


def test_signed_note_gets_approved_banner_with_signature():
    banner = resolve_note_banner(status="approved", signed_at=SIGNED_AT, signed_by_display_name="BS. Minh")

    assert banner.state == "approved"
    assert banner.label == "ĐÃ KÝ"
    assert banner.requires_review is False
    assert banner.signed_at == SIGNED_AT
    assert banner.signed_by_display_name == "BS. Minh"


@pytest.mark.parametrize(
    ("status", "signed_at", "signer"),
    [
        # approved nhưng thiếu bằng chứng ký
        ("approved", None, "BS. Minh"),
        ("approved", SIGNED_AT, None),
        ("approved", None, None),
        # trạng thái không xác định
        (None, None, None),
        ("", None, None),
        ("pending_review", None, None),
        # sai hoa/thường
        ("APPROVED", SIGNED_AT, "BS. Minh"),
    ],
)
def test_anything_short_of_a_complete_signature_stays_a_draft(status, signed_at, signer):
    banner = resolve_note_banner(status=status, signed_at=signed_at, signed_by_display_name=signer)

    assert banner.state == "draft"
    assert banner.requires_review is True


def test_banner_can_never_be_dismissed():
    assert resolve_note_banner(status="draft").dismissible is False
    assert (
        resolve_note_banner(status="approved", signed_at=SIGNED_AT, signed_by_display_name="BS. A").dismissible is False
    )


def test_disclaimer_catalogue_carries_both_templates_without_a_signature():
    catalogue = note_disclaimer_catalogue()

    assert catalogue.draft.state == "draft"
    assert catalogue.approved.state == "approved"
    # mẫu không gắn note nào -> không kèm chữ ký
    assert catalogue.approved.signed_at is None
    assert catalogue.approved.signed_by_display_name is None
