"""Duyệt từng mã ICD (BL-054) và ký duyệt note (BL-055)."""

import uuid

import pytest
from sqlalchemy import select

import src.api.notes as notes_api
from src.icd.models import ICDRetrievalMetadata, ICDRetrievalOutput, ICDSuggestion
from src.models.database import (
    AuditAction,
    AuditLog,
    EncounterStatus,
    IcdSuggestionStatus,
    NoteStatus,
    NoteVersion,
    UserRole,
)

SIGN_PAYLOAD = {"reviewed_content": True, "reviewed_icd": True}


def suggestions_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/icd-suggestions"


def decision_url(note_id, suggestion_id) -> str:
    return f"/api/v1/notes/{note_id}/icd-suggestions/{suggestion_id}/decision"


def sign_url(note_id) -> str:
    return f"/api/v1/notes/{note_id}/sign"


# ---- BL-054: duyệt từng mã ---------------------------------------------------


@pytest.mark.asyncio
async def test_editing_assessment_replaces_stale_icd_and_resolves_missing_warning(
    api,
    auth_headers,
    db_session,
    monkeypatch,
    user_factory,
    encounter_factory,
    note_factory,
    icd_suggestion_factory,
    missing_field_factory,
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    stale = icd_suggestion_factory(note)
    missing = missing_field_factory(note, field="assessment")
    stale_id = stale.id
    missing_id = missing.id
    calls: list[str] = []

    def retrieve(assessment: str) -> ICDRetrievalOutput:
        calls.append(assessment)
        return ICDRetrievalOutput(
            status="matched",
            suggestions=[
                ICDSuggestion(
                    record_id="J209",
                    code="J20.9",
                    title="Viêm phế quản cấp, không đặc hiệu",
                    retrieval_score=1.0,
                    score_kind="lexical",
                    rank=1,
                    assessment_fact_id="manual_a_test",
                    retriever="manual_test",
                    provisional=True,
                )
            ],
            metadata=ICDRetrievalMetadata(
                requested_retriever="manual_test",
                effective_retriever="manual_test",
                dense_backend="test_stub",
                suggestions_available=True,
            ),
        )

    monkeypatch.setattr(notes_api, "retrieve_manual_assessment_icd", retrieve)

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"assessment": "Viêm phế quản cấp"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 200, response.text
    assert response.json()["assessment"] == "Viêm phế quản cấp"
    assert calls == ["Viêm phế quản cấp"]
    db_session.expire_all()
    assert db_session.get(type(stale), stale_id) is None
    assert db_session.get(type(missing), missing_id) is None
    listed = (await api.get(suggestions_url(note.id), headers=await auth_headers(doctor))).json()
    assert [item["code"] for item in listed["items"]] == ["J20.9"]
    assert listed["pending_count"] == 1


@pytest.mark.asyncio
async def test_clearing_assessment_clears_icd_and_reopens_checklist(
    api,
    auth_headers,
    db_session,
    monkeypatch,
    user_factory,
    encounter_factory,
    note_factory,
    icd_suggestion_factory,
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    note.assessment = "Viêm phế quản cấp"
    db_session.add(note)
    db_session.commit()
    icd_suggestion_factory(note)
    monkeypatch.setattr(
        notes_api,
        "retrieve_manual_assessment_icd",
        lambda _assessment: pytest.fail("Blank Assessment must not run ICD retrieval"),
    )

    response = await api.patch(
        f"/api/v1/notes/{note.id}",
        json={"assessment": ""},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 200, response.text
    listed = (await api.get(suggestions_url(note.id), headers=await auth_headers(doctor))).json()
    checklist = (await api.get(f"/api/v1/notes/{note.id}/checklist", headers=await auth_headers(doctor))).json()
    assert listed["items"] == []
    assert [item["field"] for item in checklist["items"]] == ["assessment"]


@pytest.mark.asyncio
async def test_suggestions_are_listed_as_reference_only_and_pending(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    icd_suggestion_factory(note)
    icd_suggestion_factory(note)

    response = await api.get(suggestions_url(note.id), headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["pending_count"] == 2
    assert body["all_reviewed"] is False
    # Wireframe mục 2: mã ICD luôn mang nhãn tham khảo, không có ngoại lệ.
    assert all(item["is_reference_only"] is True for item in body["items"])


@pytest.mark.asyncio
async def test_ai_never_produces_an_accepted_suggestion(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """C2/HITL: mã do AI đưa vào luôn là `suggested`, chỉ bác sĩ chuyển trạng thái."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    suggestion = icd_suggestion_factory(note)

    assert suggestion.status == IcdSuggestionStatus.SUGGESTED.value

    response = await api.get(suggestions_url(note.id), headers=await auth_headers(doctor))
    assert response.json()["items"][0]["status"] == "suggested"


@pytest.mark.asyncio
async def test_accepting_one_code_leaves_the_others_pending(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """Bác sĩ duyệt từng mã một, không phải duyệt cả cụm (database_guide mục 3)."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    accepted = icd_suggestion_factory(note)
    icd_suggestion_factory(note)
    headers = await auth_headers(doctor)

    response = await api.post(decision_url(note.id, accepted.id), json={"decision": "accepted"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "accepted"

    body = (await api.get(suggestions_url(note.id), headers=headers)).json()
    assert body["accepted_count"] == 1
    assert body["pending_count"] == 1
    assert body["all_reviewed"] is False


@pytest.mark.asyncio
async def test_rejecting_a_code_is_recorded_and_counted(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    suggestion = icd_suggestion_factory(note)
    headers = await auth_headers(doctor)

    response = await api.post(decision_url(note.id, suggestion.id), json={"decision": "rejected"}, headers=headers)

    assert response.status_code == 200, response.text
    body = (await api.get(suggestions_url(note.id), headers=headers)).json()
    assert body["rejected_count"] == 1
    assert body["all_reviewed"] is True


@pytest.mark.asyncio
async def test_doctor_can_change_their_mind_while_the_note_is_a_draft(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    suggestion = icd_suggestion_factory(note)
    headers = await auth_headers(doctor)

    await api.post(decision_url(note.id, suggestion.id), json={"decision": "accepted"}, headers=headers)
    response = await api.post(decision_url(note.id, suggestion.id), json={"decision": "rejected"}, headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"


@pytest.mark.asyncio
async def test_decision_writes_an_audit_event_naming_only_the_field(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    suggestion = icd_suggestion_factory(note)

    await api.post(
        decision_url(note.id, suggestion.id),
        json={"decision": "accepted"},
        headers=await auth_headers(doctor),
    )

    event = db_session.scalar(
        select(AuditLog).where(AuditLog.target_id == suggestion.id, AuditLog.action == AuditAction.APPROVE_ICD.value)
    )
    assert event is not None
    assert event.note_id == note.id
    assert event.changed_fields == ["status"]


@pytest.mark.asyncio
async def test_suggestion_of_another_note_is_not_reachable(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """`note_id` trên URL phải khớp chủ sở hữu thật của gợi ý, không chỉ để trang trí."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    own_note = note_factory(encounter, doctor)
    other_note = note_factory(encounter, doctor)
    foreign = icd_suggestion_factory(other_note)

    response = await api.post(
        decision_url(own_note.id, foreign.id),
        json={"decision": "accepted"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_another_clinician_cannot_read_or_decide(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    owner = user_factory()
    intruder = user_factory()
    note = note_factory(encounter_factory(owner), owner)
    suggestion = icd_suggestion_factory(note)
    headers = await auth_headers(intruder)

    assert (await api.get(suggestions_url(note.id), headers=headers)).status_code == 403
    decided = await api.post(decision_url(note.id, suggestion.id), json={"decision": "accepted"}, headers=headers)
    assert decided.status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_read_icd_suggestions(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """`rationale` trích từ bệnh án nên là PHI — admin không đọc (wireframe mục 6)."""
    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    note = note_factory(encounter_factory(doctor), doctor)
    icd_suggestion_factory(note)

    response = await api.get(suggestions_url(note.id), headers=await auth_headers(admin))

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_suggested_is_not_a_decision_the_client_may_send(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    suggestion = icd_suggestion_factory(note)

    response = await api.post(
        decision_url(note.id, suggestion.id),
        json={"decision": "suggested"},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 422


# ---- BL-055: ký duyệt --------------------------------------------------------


@pytest.mark.asyncio
async def test_signing_locks_the_note_and_records_the_signer(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    doctor = user_factory(display_name="BS. Minh")
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["note"]["status"] == NoteStatus.APPROVED.value
    assert body["banner"]["state"] == "approved"
    assert body["banner"]["signed_by_display_name"] == "BS. Minh"

    db_session.expire_all()
    db_session.refresh(note)
    assert note.signed_by_user_id == doctor.id
    assert note.signed_at is not None


@pytest.mark.asyncio
async def test_signed_note_rejects_further_edits(api, auth_headers, user_factory, encounter_factory, note_factory):
    """C1: ký xong là khoá — sửa tiếp phải qua addendum, không ghi đè."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)
    await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    response = await api.patch(f"/api/v1/notes/{note.id}", json={"plan": "Sửa lén"}, headers=headers)

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_pending_icd_codes_default_to_rejected_when_signing(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    """Bác sĩ không chọn mã nào thì thao tác ký mặc định bỏ toàn bộ mã đó."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    suggestions = [icd_suggestion_factory(note), icd_suggestion_factory(note)]

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert [db_session.get(type(item), item.id).status for item in suggestions] == ["rejected", "rejected"]
    events = list(
        db_session.scalars(
            select(AuditLog).where(
                AuditLog.target_id.in_([item.id for item in suggestions]),
                AuditLog.action == AuditAction.REJECT_ICD.value,
            )
        )
    )
    assert {event.target_id for event in events} == {item.id for item in suggestions}
    assert all(event.changed_fields == ["status"] for event in events)


@pytest.mark.asyncio
async def test_signing_succeeds_once_every_code_is_decided(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    accepted = icd_suggestion_factory(note)
    rejected = icd_suggestion_factory(note)
    headers = await auth_headers(doctor)

    await api.post(decision_url(note.id, accepted.id), json={"decision": "accepted"}, headers=headers)
    await api.post(decision_url(note.id, rejected.id), json={"decision": "rejected"}, headers=headers)
    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_signing_closes_the_encounter(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    """Ký xong là hết buổi khám.

    Trước đây hai việc này rời nhau, mà mọi màn hình tổng hợp đều dựng từ
    `GET /encounters` — nên ký xong xuôi thì ca vẫn nằm trong "việc cần làm" và
    bác sĩ không có cách nào thấy mình đã ký.
    """
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    note = note_factory(encounter, doctor)
    assert encounter.status == EncounterStatus.OPEN.value

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    assert response.json()["encounter_status"] == EncounterStatus.CLOSED.value

    db_session.expire_all()
    db_session.refresh(encounter)
    assert encounter.status == EncounterStatus.CLOSED.value


@pytest.mark.asyncio
async def test_signing_leaves_a_cancelled_encounter_alone(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    """Chỉ ca đang MỞ mới bị đóng — ký không được phép hồi sinh một ca đã huỷ."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    note = note_factory(encounter, doctor)
    encounter.status = EncounterStatus.CANCELLED.value
    db_session.commit()

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    assert response.json()["encounter_status"] == EncounterStatus.CANCELLED.value

    db_session.expire_all()
    db_session.refresh(encounter)
    assert encounter.status == EncounterStatus.CANCELLED.value


@pytest.mark.asyncio
async def test_client_attestation_is_recorded_not_enforced(
    api, auth_headers, user_factory, encounter_factory, note_factory
):
    """Lời khai không còn chặn ký — bác sĩ đã thấy cảnh báo và vẫn chọn ký.

    Nó được LƯU vào phiên bản đã ký thay vì dùng để từ chối; xem
    tests/test_api/test_note_signoff_gate.py cho phần kiểm dấu vết đó.
    """

    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    response = await api.post(
        sign_url(note.id),
        json={"reviewed_content": True, "reviewed_icd": False},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_signing_preserves_accepted_codes_and_rejects_only_unselected_codes(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    accepted = icd_suggestion_factory(note)
    unselected = icd_suggestion_factory(note)
    headers = await auth_headers(doctor)
    await api.post(decision_url(note.id, accepted.id), json={"decision": "accepted"}, headers=headers)

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(type(accepted), accepted.id).status == "accepted"
    assert db_session.get(type(unselected), unselected.id).status == "rejected"


@pytest.mark.asyncio
async def test_empty_note_cannot_be_signed(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    note.subjective = None
    db_session.commit()

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(doctor))

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_signing_twice_is_refused(api, auth_headers, user_factory, encounter_factory, note_factory):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    headers = await auth_headers(doctor)
    await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_signed_note_freezes_icd_decisions(
    api, auth_headers, user_factory, encounter_factory, note_factory, icd_suggestion_factory
):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)
    suggestion = icd_suggestion_factory(note, status=IcdSuggestionStatus.ACCEPTED)
    headers = await auth_headers(doctor)
    await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=headers)

    response = await api.post(decision_url(note.id, suggestion.id), json={"decision": "rejected"}, headers=headers)

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_another_clinician_cannot_sign(api, auth_headers, user_factory, encounter_factory, note_factory):
    owner = user_factory()
    intruder = user_factory()
    note = note_factory(encounter_factory(owner), owner)

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(intruder))

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_signing_writes_audit_event_and_a_version(
    api, auth_headers, db_session, user_factory, encounter_factory, note_factory
):
    """BL-043 ghi rằng `note.sign` chưa có call site nào — đây là call site đó."""
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    response = await api.post(sign_url(note.id), json=SIGN_PAYLOAD, headers=await auth_headers(doctor))
    assert response.status_code == 200, response.text

    event = db_session.scalar(
        select(AuditLog).where(AuditLog.note_id == note.id, AuditLog.action == AuditAction.SIGN_NOTE.value)
    )
    assert event is not None
    assert sorted(event.changed_fields) == ["signed_at", "signed_by_user_id", "status"]

    version = db_session.scalar(select(NoteVersion).where(NoteVersion.note_id == note.id))
    assert version is not None
    assert version.change_reason == "Ký duyệt"
    assert version.content_snapshot["status"] == NoteStatus.APPROVED.value
    assert response.json()["version_number"] == version.version_number


@pytest.mark.asyncio
async def test_review_routes_require_authentication(api, user_factory, encounter_factory, note_factory):
    doctor = user_factory()
    note = note_factory(encounter_factory(doctor), doctor)

    assert (await api.get(suggestions_url(note.id))).status_code == 401
    assert (await api.post(sign_url(note.id), json=SIGN_PAYLOAD)).status_code == 401


@pytest.mark.asyncio
async def test_unknown_note_is_404(api, auth_headers, user_factory):
    doctor = user_factory()

    response = await api.get(suggestions_url(uuid.uuid4()), headers=await auth_headers(doctor))

    assert response.status_code == 404
