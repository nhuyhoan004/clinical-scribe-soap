"""Ghép transcript → note SOAP + gợi ý ICD bằng agent (BL-016).

Graph được thay bằng bản giả lập, nhưng state trả về dựng bằng **model thật**
của `src/workflow` — cái đang kiểm ở đây là phần ánh xạ sang DB, không phải chất
lượng của LLM. Nhờ vậy test chạy được trong CI mà không cần API key.
"""

import uuid

import pytest

from src.completeness.models import ClarificationQuestion, MissingField
from src.icd.models import ICDEligibilityOutput, ICDEligibilityResult, ICDSuggestion
from src.main import app
from src.models.database import IcdSuggestionStatus, NoteStatus
from src.services.note_generation import AgentUnavailableError, _section_text, get_clinical_graph
from src.soap.models import SOAPOutput, SOAPSectionItem
from src.workflow.review import ReviewPackage, ReviewWarning

DISCLAIMER = "AI tổng hợp từ transcript; không thay thế đánh giá chuyên môn."


def test_section_text_renders_deterministic_subsection_headings_once():
    items = [
        SOAPSectionItem(text="Đau họng", fact_ids=["f1"], subsection="chief_complaint"),
        SOAPSectionItem(text="Sốt 3 ngày", fact_ids=["f2"], subsection="history_of_present_illness"),
        SOAPSectionItem(text="Mệt mỏi", fact_ids=["f3"], subsection="history_of_present_illness"),
    ]

    assert _section_text(items) == "LÝ DO KHÁM\nĐau họng\nBỆNH SỬ\nSốt 3 ngày\nMệt mỏi"


def generate_url(encounter_id) -> str:
    return f"/api/v1/encounters/{encounter_id}/notes"


def soap_output() -> SOAPOutput:
    return SOAPOutput(
        subjective=[SOAPSectionItem(text="Đau đầu 2 ngày.", fact_ids=["f1"])],
        objective=[SOAPSectionItem(text="Không sốt.", fact_ids=["f2"])],
        assessment=[SOAPSectionItem(text="Theo dõi đau đầu.", fact_ids=["f3"])],
        plan=[SOAPSectionItem(text="Hẹn tái khám.", fact_ids=["f4"])],
        disclaimer=DISCLAIMER,
    )


def icd_suggestion(code: str = "R51.9", rank: int = 1, score: float = 0.87) -> ICDSuggestion:
    return ICDSuggestion(
        record_id=f"rec-{code}",
        code=code,
        title="Đau đầu, không xác định",
        retrieval_score=score,
        score_kind="rrf",
        rank=rank,
        assessment_fact_id="f3",
        retriever="lexical",
    )


def review_package(*, suggestions=None, warnings=None, missing=None) -> ReviewPackage:
    return ReviewPackage(
        workflow_run_id="run-1",
        clinical_fact_ids=["f1", "f2", "f3", "f4"],
        extraction_status="success",
        soap_output=soap_output(),
        icd_eligibility=ICDEligibilityOutput(
            status="eligible",
            assessments=[ICDEligibilityResult(status="eligible", assessment_fact_id="f3", reason="có chẩn đoán")],
        ),
        icd_suggestions=suggestions if suggestions is not None else [icd_suggestion()],
        icd_retrieval_status="matched",
        review_warnings=warnings or [],
        missing_field_warnings=missing or [],
    )


def partial_so_review_package() -> ReviewPackage:
    missing = [
        MissingField(
            field=field,
            severity="warning",
            required_source="doctor",
            reason=f"Không ghi nhận {field} trong transcript.",
            question_hint=f"Vui lòng bổ sung {field} nếu có.",
        )
        for field in ("assessment", "plan")
    ]
    return ReviewPackage(
        workflow_run_id="run-so-only",
        clinical_fact_ids=["f1", "f2"],
        extraction_status="success",
        soap_output=SOAPOutput(
            subjective=[SOAPSectionItem(text="Đau đầu 2 ngày.", fact_ids=["f1"])],
            objective=[SOAPSectionItem(text="Không sốt.", fact_ids=["f2"])],
            assessment=[],
            plan=[],
            disclaimer=DISCLAIMER,
        ),
        icd_eligibility=ICDEligibilityOutput(status="no_assessment", assessments=[]),
        icd_suggestions=[],
        icd_retrieval_status="not_run",
        missing_field_warnings=missing,
    )


class FakeGraph:
    """Ghi lại payload để test kiểm được agent nhận đúng bản đã chuẩn hoá."""

    def __init__(self, state: dict | None = None, error: Exception | None = None):
        self.state = state or {}
        self.error = error
        self.payload: dict | None = None

    async def ainvoke(self, payload: dict) -> dict:
        self.payload = payload
        if self.error is not None:
            raise self.error
        return self.state


@pytest.fixture
def use_graph():
    """Cắm graph giả vào dependency; gỡ ra sau mỗi test."""

    def install(graph: FakeGraph) -> FakeGraph:
        app.dependency_overrides[get_clinical_graph] = lambda: graph
        return graph

    yield install
    app.dependency_overrides.pop(get_clinical_graph, None)


def ready_state(package: ReviewPackage) -> dict:
    return {"workflow_status": "pending_review", "review_package": package}


@pytest.mark.asyncio
async def test_policy_review_creates_no_note_and_returns_structured_outcome(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    from sqlalchemy import func, select

    from src.models.database import AuditAction, AuditLog, Note

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(
        FakeGraph(
            {
                "workflow_status": "policy_review_required",
                "guardrail_decision": {"allowed": False, "reason_code": "prompt_injection", "source": "rules"},
            }
        )
    )

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 200
    assert response.json()["status"] == "policy_review_required"
    assert response.json()["reason_code"] == "prompt_injection"
    assert db_session.scalar(select(func.count()).select_from(Note).where(Note.encounter_id == encounter.id)) == 0
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == AuditAction.GUARDRAIL_PROMPT_INJECTION,
                AuditLog.actor_user_id == doctor.id,
            )
        )
        == 1
    )


# ---- Đường chạy thành công ---------------------------------------------------


@pytest.mark.asyncio
async def test_agent_output_becomes_a_draft_note_with_four_blocks(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript = transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "created"
    note = body["note"]
    assert note["status"] == NoteStatus.DRAFT.value
    assert note["subjective"] == "Đau đầu 2 ngày."
    assert note["objective"] == "Không sốt."
    assert note["assessment"] == "Theo dõi đau đầu."
    assert note["plan"] == "Hẹn tái khám."
    assert note["encounter_id"] == str(transcript.encounter_id)


@pytest.mark.asyncio
async def test_subjective_objective_only_still_creates_partial_draft_note(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(partial_so_review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "created"
    assert body["note"]["subjective"] == "Đau đầu 2 ngày."
    assert body["note"]["objective"] == "Không sốt."
    assert body["note"]["assessment"] is None
    assert body["note"]["plan"] is None
    assert body["missing_field_count"] == 2


@pytest.mark.asyncio
async def test_agent_never_produces_an_approved_note(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    """C1/HITL: AI chỉ sinh bản nháp, chỉ con người mới ký."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    note = _fetch_note(db_session, response.json()["note"]["id"])
    assert note.status == NoteStatus.DRAFT
    assert note.signed_at is None
    assert note.signed_by_user_id is None


@pytest.mark.asyncio
async def test_agent_receives_the_normalised_transcript(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    """Agent phải đọc `content` (đã chuẩn hoá BL-014), không phải `raw_content`."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript = transcript_factory(encounter)
    graph = use_graph(FakeGraph(ready_state(review_package())))

    await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert graph.payload["transcript"] == transcript.content


@pytest.mark.asyncio
async def test_note_is_linked_back_to_its_source_transcript(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript = transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    note = _fetch_note(db_session, response.json()["note"]["id"])
    assert note.source_transcript_id == transcript.id
    assert note.author_id == doctor.id


# ---- Gợi ý ICD ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_icd_suggestions_land_as_pending_decisions(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    """Hợp đồng với BL-054: agent luôn ghi `suggested`, không bao giờ `accepted`."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    suggestions = [icd_suggestion("R51.9", rank=1), icd_suggestion("G44.209", rank=2, score=0.61)]
    use_graph(FakeGraph(ready_state(review_package(suggestions=suggestions))))
    headers = await auth_headers(doctor)

    created = await api.post(generate_url(encounter.id), json={}, headers=headers)
    assert created.json()["icd_suggestion_count"] == 2

    note_id = created.json()["note"]["id"]
    listed = (await api.get(f"/api/v1/notes/{note_id}/icd-suggestions", headers=headers)).json()
    assert listed["pending_count"] == 2
    assert listed["all_reviewed"] is False
    assert {item["code"] for item in listed["items"]} == {"R51.9", "G44.209"}
    assert [(item["rank"], item["confidence"]) for item in listed["items"]] == [(1, 0.87), (2, 0.61)]
    assert all(item["status"] == IcdSuggestionStatus.SUGGESTED.value for item in listed["items"])


@pytest.mark.asyncio
async def test_the_same_code_suggested_twice_is_stored_once(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    """`uq_note_icd_suggestions_note_icd` cấm trùng — một mã có thể hợp cho 2 đánh giá."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    duplicated = [icd_suggestion("R51.9", rank=1), icd_suggestion("R51.9", rank=2, score=0.4)]
    use_graph(FakeGraph(ready_state(review_package(suggestions=duplicated))))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    assert response.json()["icd_suggestion_count"] == 1


@pytest.mark.asyncio
async def test_rationale_records_provenance_without_inventing_clinical_reasoning(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    """C3: không bịa mệnh đề. Retriever không đưa lý do y khoa nên `rationale` chỉ ghi nguồn."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))
    headers = await auth_headers(doctor)

    created = await api.post(generate_url(encounter.id), json={}, headers=headers)
    note_id = created.json()["note"]["id"]
    item = (await api.get(f"/api/v1/notes/{note_id}/icd-suggestions", headers=headers)).json()["items"][0]

    assert "hạng 1" in item["rationale"]
    assert "f3" in item["rationale"]
    assert item["confidence"] == pytest.approx(0.87)


# ---- Phiên bản đầu tiên ------------------------------------------------------


@pytest.mark.asyncio
async def test_first_version_keeps_the_structured_output_for_source_highlighting(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    """`fact_ids` chỉ tồn tại ở bước này; không lưu lại là mất luôn cho BL-051."""
    from sqlalchemy import select

    from src.models.database import NoteVersion

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    note_id = uuid.UUID(response.json()["note"]["id"])
    version = db_session.scalar(select(NoteVersion).where(NoteVersion.note_id == note_id))
    assert version.version_number == 1
    assert version.change_reason == "AI tạo nháp"
    assert version.content_snapshot["generated_by"] == "agent"
    assert version.content_snapshot["soap_structured"]["subjective"][0]["fact_ids"] == ["f1"]


@pytest.mark.asyncio
async def test_generation_is_written_to_the_audit_trail(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    from sqlalchemy import select

    from src.models.database import AuditAction, AuditLog

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    note_id = uuid.UUID(response.json()["note"]["id"])
    event = db_session.scalar(
        select(AuditLog).where(AuditLog.note_id == note_id, AuditLog.action == AuditAction.RUN_AGENT.value)
    )
    assert event is not None
    assert event.actor_user_id == doctor.id
    # PHI không được vào nhật ký: sự kiện chỉ nói "đã chạy agent lên note nào".
    assert event.changed_fields is None


# ---- Nhánh agent không cho ra note -------------------------------------------


@pytest.mark.asyncio
async def test_missing_information_returns_questions_instead_of_a_note(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    from sqlalchemy import func, select

    from src.models.database import Note

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(
        FakeGraph(
            {
                "workflow_status": "needs_clarification",
                "clarification_questions": [
                    ClarificationQuestion(field="allergies", question="Bệnh nhân có dị ứng thuốc nào không?")
                ],
            }
        )
    )

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "needs_clarification"
    assert body["note"] is None
    assert body["clarification_questions"][0]["field"] == "allergies"
    assert db_session.scalar(select(func.count()).select_from(Note).where(Note.encounter_id == encounter.id)) == 0


@pytest.mark.parametrize(
    "workflow_status",
    ["unsupported_language", "extraction_failed", "soap_failed", "no_usable_facts"],
)
@pytest.mark.asyncio
async def test_agent_failures_do_not_create_a_note(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph, workflow_status
):
    from sqlalchemy import func, select

    from src.models.database import Note

    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph({"workflow_status": workflow_status}))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 422
    assert db_session.scalar(select(func.count()).select_from(Note).where(Note.encounter_id == encounter.id)) == 0


@pytest.mark.parametrize("issue_type", ["llm_error", "structured_output_error"])
@pytest.mark.asyncio
async def test_llm_failure_is_503_not_a_complaint_about_the_transcript(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph, issue_type
):
    """Khoá LLM hết hiệu lực thì phải nói là lỗi máy chủ, KHÔNG phải lỗi bản ghi.

    Node trích xuất bắt lỗi provider rồi trả `extraction_failed`, nên `ainvoke`
    không raise — trước đây điều đó thành 422 "Không trích xuất được sự kiện lâm
    sàng nào từ transcript" và bác sĩ đi sửa bản ghi vốn không sai gì. Đã gặp thật
    trên bản demo qua Cloudflare Tunnel.
    """
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(
        FakeGraph(
            {
                "workflow_status": "extraction_failed",
                "extraction_issues": [
                    {
                        "issue_type": issue_type,
                        "severity": "critical",
                        "message": "LLM request failed: 401 Incorrect API key provided: sk-secret-xyz",
                    }
                ],
            }
        )
    )

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert "không phải do bản ghi" in detail
    # Vẫn không để mẩu khoá API lọt ra ngoài.
    assert "sk-secret-xyz" not in response.text


@pytest.mark.asyncio
async def test_extraction_failure_without_llm_error_still_blames_the_transcript(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    """Bản ghi thật sự thiếu dữ kiện thì vẫn là 422 — không gộp hai nguyên nhân."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(
        FakeGraph(
            {
                "workflow_status": "extraction_failed",
                "extraction_issues": [
                    {"issue_type": "unsupported_category", "severity": "critical", "message": "Không có chẩn đoán"}
                ],
            }
        )
    )

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 422, response.text
    assert "transcript" in response.json()["detail"]


@pytest.mark.asyncio
async def test_agent_outage_is_503_and_leaks_nothing(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(error=AgentUnavailableError("OPENAI_API_KEY=sk-secret bị từ chối")))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 503
    assert "sk-secret" not in response.text
    assert "OPENAI_API_KEY" not in response.text


# ---- Điều kiện đầu vào -------------------------------------------------------


@pytest.mark.asyncio
async def test_running_twice_returns_the_existing_draft(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    """Bấm hai lần không được tạo hai note, và không được tốn thêm một lượt gọi LLM."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    graph = use_graph(FakeGraph(ready_state(review_package())))
    headers = await auth_headers(doctor)

    first = await api.post(generate_url(encounter.id), json={}, headers=headers)
    graph.payload = None
    second = await api.post(generate_url(encounter.id), json={}, headers=headers)

    assert second.json()["status"] == "already_exists"
    assert second.json()["note"]["id"] == first.json()["note"]["id"]
    assert graph.payload is None


@pytest.mark.asyncio
async def test_force_runs_the_agent_again(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))
    headers = await auth_headers(doctor)

    first = await api.post(generate_url(encounter.id), json={}, headers=headers)
    second = await api.post(generate_url(encounter.id), json={"force": True}, headers=headers)

    assert second.json()["status"] == "created"
    assert second.json()["note"]["id"] != first.json()["note"]["id"]


@pytest.mark.asyncio
async def test_encounter_without_transcript_is_404(api, auth_headers, user_factory, encounter_factory, use_graph):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_transcript_that_is_not_ready_is_refused(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    """BL-011 chốt: `processing_status` phải `ready` mới được gọi agent."""
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter, processing_status="failed")
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_recording_with_unreviewed_speaker_mapping_is_refused_even_if_ready(
    api,
    auth_headers,
    db_session,
    user_factory,
    encounter_factory,
    transcript_factory,
    use_graph,
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript = transcript_factory(encounter)
    transcript.source = "recording"
    transcript.speaker_mapping_status = "needs_review"
    db_session.commit()
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_closed_encounter_is_refused(
    api, auth_headers, db_session, user_factory, encounter_factory, transcript_factory, use_graph
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    encounter.status = "closed"
    db_session.commit()
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(doctor))

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_transcript_of_another_encounter_is_not_usable(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    foreign = transcript_factory(encounter_factory(doctor))
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(
        generate_url(encounter.id),
        json={"transcript_id": str(foreign.id)},
        headers=await auth_headers(doctor),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_another_clinician_cannot_generate(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    owner = user_factory()
    intruder = user_factory()
    encounter = encounter_factory(owner)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(intruder))

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_generate(api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph):
    from src.models.database import UserRole

    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    use_graph(FakeGraph(ready_state(review_package())))

    response = await api.post(generate_url(encounter.id), json={}, headers=await auth_headers(admin))

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_generation_requires_authentication(api, user_factory, encounter_factory):
    doctor = user_factory()
    encounter = encounter_factory(doctor)

    response = await api.post(generate_url(encounter.id), json={})

    assert response.status_code == 401


# ---- Smoke test xuyên suốt ---------------------------------------------------


@pytest.mark.asyncio
async def test_transcript_to_signed_note_runs_end_to_end(
    api, auth_headers, user_factory, encounter_factory, transcript_factory, use_graph
):
    """Sprint Goal của S2: dán transcript → nhận note → xử lý checklist → duyệt ICD → ký."""
    doctor = user_factory(display_name="BS. Minh")
    encounter = encounter_factory(doctor)
    transcript_factory(encounter)
    warnings = [ReviewWarning(code="assessment_unverified", message="Cần kiểm chứng phần đánh giá.")]
    missing = [
        MissingField(
            field="allergies",
            severity="warning",
            required_source="any",
            reason="không nhắc tới trong transcript",
            question_hint="Bệnh nhân có dị ứng gì không?",
        )
    ]
    use_graph(FakeGraph(ready_state(review_package(warnings=warnings, missing=missing))))
    headers = await auth_headers(doctor)

    created = await api.post(generate_url(encounter.id), json={}, headers=headers)
    assert created.status_code == 200, created.text
    body = created.json()
    note_id = body["note"]["id"]
    assert "Cần kiểm chứng phần đánh giá." in body["warnings"]
    # Trường thiếu đi vào checklist có cấu trúc (BL-053), không lặp lại ở `warnings`.
    assert body["missing_field_count"] == 1
    assert not any("allergies" in warning for warning in body["warnings"])
    # Khối rỗng mang nhãn của BL-041 ngay từ bản nháp đầu tiên.
    assert body["note"]["unrecorded_count"] == 0

    banner = (await api.get(f"/api/v1/notes/{note_id}/banner", headers=headers)).json()
    assert banner["state"] == "draft"
    assert banner["dismissible"] is False

    checklist = (await api.get(f"/api/v1/notes/{note_id}/checklist", headers=headers)).json()
    assert [item["field"] for item in checklist["items"]] == ["allergies"]
    for item in checklist["items"]:
        checked = await api.post(f"/api/v1/notes/{note_id}/checklist/{item['id']}/acknowledge", headers=headers)
        assert checked.status_code == 200, checked.text

    signed = await api.post(
        f"/api/v1/notes/{note_id}/sign",
        json={"reviewed_content": True, "reviewed_icd": True},
        headers=headers,
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["note"]["status"] == NoteStatus.APPROVED.value
    assert signed.json()["banner"]["signed_by_display_name"] == "BS. Minh"
    listing = (await api.get(f"/api/v1/notes/{note_id}/icd-suggestions", headers=headers)).json()
    assert listing["all_reviewed"] is True
    assert all(item["status"] == "rejected" for item in listing["items"])
    # v1 do agent ghi, v2 là lúc ký.
    assert signed.json()["version_number"] == 2


def _fetch_note(db_session, note_id: str):
    from src.models.database import Note

    return db_session.get(Note, uuid.UUID(note_id))
