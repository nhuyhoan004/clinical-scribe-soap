"""API nhập/dán transcript (BL-011)."""

import uuid

import pytest

from src.models.database import EncounterStatus, UserRole
from src.services.transcripts import MAX_TRANSCRIPT_CHARS

pytestmark = pytest.mark.asyncio

PASTED = "BS: Chào anh.\nBN: Tôi bị đau đầu 2 ngày, sốt 38 độ C."


async def test_clinician_pastes_transcript_into_own_encounter(api, auth_headers, user_factory, encounter_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": PASTED},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["encounter_id"] == str(encounter.id)
    assert body["source"] == "paste"
    assert body["processing_status"] == "ready"
    assert body["language"] == "vi"
    assert body["normalizer_version"] == "v1"


async def test_raw_content_is_kept_verbatim_while_content_is_normalized(
    api, auth_headers, user_factory, encounter_factory
):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": PASTED},
        headers=await auth_headers(clinician),
    )

    body = response.json()
    assert body["raw_content"] == PASTED
    # Chuẩn hoá của BL-014: nhãn người nói và đơn vị đo được viết lại.
    assert body["content"] != PASTED
    assert "Bác sĩ:" in body["content"]
    assert "38 °C" in body["content"]


async def test_transcript_can_be_read_back_in_full(api, auth_headers, user_factory, encounter_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    created = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": PASTED},
        headers=await auth_headers(clinician),
    )

    response = await api.get(f"/api/v1/transcripts/{created.json()['id']}", headers=await auth_headers(clinician))

    assert response.status_code == 200, response.text
    assert response.json()["raw_content"] == PASTED


async def test_list_returns_newest_first_without_content(api, auth_headers, user_factory, encounter_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    headers = await auth_headers(clinician)
    for text in ("BS: lần một.", "BS: lần hai."):
        await api.post(f"/api/v1/encounters/{encounter.id}/transcripts", json={"raw_content": text}, headers=headers)

    response = await api.get(f"/api/v1/encounters/{encounter.id}/transcripts", headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 2
    assert body[0]["created_at"] >= body[1]["created_at"]
    assert "content" not in body[0]
    assert "raw_content" not in body[0]
    assert body[0]["character_count"] > 0


async def test_whitespace_only_transcript_is_rejected(api, auth_headers, user_factory, encounter_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": "   \n\t  "},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text


async def test_empty_transcript_is_rejected(api, auth_headers, user_factory, encounter_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": ""},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text


async def test_transcript_over_the_character_limit_is_rejected(api, auth_headers, user_factory, encounter_factory):
    clinician = user_factory()
    encounter = encounter_factory(clinician)

    response = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": "a" * (MAX_TRANSCRIPT_CHARS + 1)},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 422, response.text


async def test_closed_encounter_rejects_new_transcript(api, auth_headers, user_factory, encounter_factory, db_session):
    clinician = user_factory()
    encounter = encounter_factory(clinician)
    encounter.status = EncounterStatus.CLOSED.value
    db_session.commit()

    response = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": PASTED},
        headers=await auth_headers(clinician),
    )

    assert response.status_code == 409, response.text


async def test_clinician_cannot_paste_into_another_clinicians_encounter(
    api, auth_headers, user_factory, encounter_factory
):
    owner = user_factory()
    intruder = user_factory()
    encounter = encounter_factory(owner)

    response = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": PASTED},
        headers=await auth_headers(intruder),
    )

    assert response.status_code == 403, response.text


async def test_admin_has_no_access_to_transcripts(api, auth_headers, user_factory, encounter_factory):
    """database_guide.md mục 4: `transcripts` là `—` với admin."""
    clinician = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(clinician)
    created = await api.post(
        f"/api/v1/encounters/{encounter.id}/transcripts",
        json={"raw_content": PASTED},
        headers=await auth_headers(clinician),
    )
    admin_headers = await auth_headers(admin)

    assert (
        await api.post(
            f"/api/v1/encounters/{encounter.id}/transcripts", json={"raw_content": PASTED}, headers=admin_headers
        )
    ).status_code == 403
    assert (await api.get(f"/api/v1/encounters/{encounter.id}/transcripts", headers=admin_headers)).status_code == 403
    assert (await api.get(f"/api/v1/transcripts/{created.json()['id']}", headers=admin_headers)).status_code == 403


async def test_unknown_encounter_and_transcript_are_404(api, auth_headers, user_factory):
    headers = await auth_headers(user_factory())

    assert (
        await api.post(f"/api/v1/encounters/{uuid.uuid4()}/transcripts", json={"raw_content": PASTED}, headers=headers)
    ).status_code == 404
    assert (await api.get(f"/api/v1/transcripts/{uuid.uuid4()}", headers=headers)).status_code == 404


async def test_transcript_routes_require_auth(api, user_factory, encounter_factory):
    encounter = encounter_factory(user_factory())

    response = await api.post(f"/api/v1/encounters/{encounter.id}/transcripts", json={"raw_content": PASTED})

    assert response.status_code == 401, response.text
