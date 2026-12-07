"""Ghép luồng AI vào DB: transcript → note SOAP + gợi ý ICD (BL-016).

Ranh giới của module này: nó **không** chứa logic lâm sàng nào. Toàn bộ việc
trích xuất, dựng SOAP và tra ICD nằm ở `src/workflow`; ở đây chỉ đọc transcript
từ DB, gọi graph, rồi ghi kết quả xuống `notes` và `note_icd_suggestions`.
"""

import hashlib
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.extraction.models import ClinicalFactsOutput
from src.extraction.review_policy import DEFAULT_REVIEW_PROFILE
from src.guardrails.models import GuardrailReason
from src.llm.request import make_safety_identifier
from src.models.database import (
    Encounter,
    EncounterStatus,
    IcdCode,
    IcdSuggestionStatus,
    Note,
    NoteIcdSuggestion,
    NoteMissingField,
    NoteStatus,
    Patient,
    Transcript,
    User,
)
from src.services.note_review import snapshot_note
from src.services.soap_context import build_soap_render_context
from src.workflow.nodes.normalize import _normalization_from_state

FIRST_VERSION_REASON = "AI tạo nháp"


def _facts_from_state(value: object) -> ClinicalFactsOutput | None:
    """Cùng cách đọc `state["clinical_facts"]` như các node khác trong graph."""
    if isinstance(value, ClinicalFactsOutput):
        return value
    if isinstance(value, dict):
        return ClinicalFactsOutput.model_validate(value)
    return None


# Trạng thái pipeline dừng giữa chừng, kèm câu giải thích cho bác sĩ.
WORKFLOW_FAILURES = {
    "unsupported_language": "Transcript không phải tiếng Việt nên agent không xử lý được",
    "extraction_failed": "Không trích xuất được sự kiện lâm sàng nào từ transcript",
    "soap_failed": "Không dựng được note SOAP từ các sự kiện đã trích xuất",
    "no_usable_facts": "Không có dữ kiện đủ an toàn để tạo bản nháp",
}
CLARIFICATION_STATUSES = {"needs_clarification", "clarification_exhausted"}


class NoteGenerationError(RuntimeError):
    """Pipeline chạy xong nhưng không cho ra note dùng được."""


class AgentUnavailableError(RuntimeError):
    """Không gọi được agent (thiếu API key, hết quota, mạng lỗi)."""


def _llm_unavailable(state: dict[str, Any]) -> bool:
    """Pipeline dừng vì gọi LLM thất bại, chứ không vì nội dung transcript.

    Event grounding gắn `issue_type="llm_error"` đúng cho
    trường hợp này (và `structured_output_error` khi provider trả về rác) — đó là
    chỗ duy nhất phân biệt được "trợ lý đang chết" với "bản ghi thiếu dữ kiện".
    """
    issues = state.get("event_extraction_issues") or state.get("extraction_issues") or []
    for issue in issues:
        issue_type = issue.get("issue_type") if isinstance(issue, dict) else getattr(issue, "issue_type", None)
        if issue_type in {"llm_error", "structured_output_error"}:
            return True
    return False


@dataclass(frozen=True)
class ClarificationRequest:
    field_name: str
    question: str


@dataclass(frozen=True)
class DraftChecklistItem:
    field: str
    severity: Literal["blocking", "warning"]
    reason: str
    question_hint: str


_REVIEW_REASON_TEXT = {
    "assertion_conflict": "Trợ lý chưa xác định chắc chắn câu này đang khẳng định hay phủ định",
    "temporality_conflict": "Trợ lý chưa xác định chắc chắn thông tin này thuộc hiện tại, quá khứ hay kế hoạch",
    "provenance_conflict": "Trợ lý chưa xác định chắc chắn thông tin này do bệnh nhân hay bác sĩ xác nhận",
    "modifier_not_grounded": "Một chi tiết về phủ định, thời gian hoặc mức độ chưa khớp rõ với transcript",
    "safety_qualifier_missing": "Thông tin thuốc còn thiếu chi tiết an toàn cần thiết",
    "semantic_contract_error": "Nội dung này chưa đủ rõ để xếp an toàn vào đúng mục SOAP",
}
_REVIEW_FIELD_LABELS = {
    "assessment": "mục Đánh giá (A)",
    "plan": "mục Kế hoạch (P)",
    "allergy": "mục Dị ứng",
    "medication": "mục Thuốc đang dùng",
}


@dataclass(frozen=True)
class GenerationOutcome:
    status: Literal["created", "needs_clarification", "policy_review_required", "already_exists"]
    reason_code: GuardrailReason | None = None
    note: Note | None = None
    clarification_questions: list[ClarificationRequest] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    icd_suggestion_count: int = 0
    missing_field_count: int = 0


@lru_cache(maxsize=1)
def clinical_graph():
    """Graph dựng một lần cho cả tiến trình — compile lại mỗi request là phí.

    Chỉ truyền tham số có trên cả nhánh AI lẫn nhánh này, để lần merge sau không
    vỡ vì chữ ký hàm đã đổi.
    """
    from src.workflow.graph import build_clinical_note_graph

    return build_clinical_note_graph(final_top_k=get_settings().icd_final_top_k)


def get_clinical_graph():
    """Dependency của FastAPI — test ghi đè bằng graph giả để không gọi LLM thật."""
    try:
        return clinical_graph()
    except Exception as error:
        raise AgentUnavailableError(str(error)) from error


def select_source_transcript(
    session: Session, *, encounter: Encounter, transcript_id: uuid.UUID | None
) -> Transcript | None:
    """Transcript được chỉ định, hoặc bản mới nhất của ca khám khi không chỉ định."""
    query = select(Transcript).where(Transcript.encounter_id == encounter.id)
    if transcript_id is not None:
        return session.scalar(query.where(Transcript.id == transcript_id))
    return session.scalar(query.order_by(Transcript.created_at.desc()))


def transcript_is_ai_ready(transcript: Transcript) -> bool:
    """Accept only canonical speaker-labelled recording transcripts."""

    if transcript.processing_status != "ready":
        return False
    if transcript.source == "recording":
        return transcript.speaker_mapping_status in {"suggested", "confirmed"}
    return True


def existing_draft_for_transcript(session: Session, *, transcript: Transcript) -> Note | None:
    """Bản nháp đã sinh từ đúng transcript này, nếu có.

    Dùng để bấm hai lần không tạo hai note — và không tốn thêm một lượt gọi LLM.
    """
    query = (
        select(Note)
        .where(
            Note.source_transcript_id == transcript.id,
            Note.status == NoteStatus.DRAFT,
            # Bản nháp đã xoá thì coi như không có: nếu không, bấm "Sinh bản nháp"
            # sau khi xoá sẽ trả lại đúng bản vừa xoá kèm `already_exists`.
            Note.deleted_at.is_(None),
        )
        .order_by(Note.created_at.desc())
    )
    return session.scalar(query)


def _as_model(value: Any, model_type: type) -> Any:
    """Node trả về pydantic model, nhưng state của LangGraph có thể là dict."""
    if value is None or isinstance(value, model_type):
        return value
    return model_type.model_validate(value)


def _section_text(items: list[Any]) -> str | None:
    """Gộp các subsection và câu SOAP thành văn bản cho editor (BL-050).

    Heading là metadata do organizer sinh, không phải nội dung do LLM suy luận.
    Mỗi heading và mỗi câu nằm trên một dòng để bác sĩ vẫn sửa được trong editor
    văn bản thuần. Artifact cũ không có subsection tiếp tục chỉ lưu nội dung.
    """
    from src.soap.organizer import SOAP_SUBSECTION_TITLES

    lines: list[str] = []
    previous_subsection = None
    for item in items:
        text = item.text.strip()
        if not text:
            continue
        if item.subsection is not None and item.subsection != previous_subsection:
            lines.append(SOAP_SUBSECTION_TITLES[item.subsection])
        lines.append(text)
        previous_subsection = item.subsection
    return "\n".join(lines) or None


def _rationale(suggestion: Any) -> str:
    """Vì sao mã này được gợi ý, viết cho BÁC SĨ đọc.

    Vẫn cố ý **không** sinh lý do y khoa: retriever không đưa ra căn cứ lâm sàng
    nào, viết hộ nó là bịa ra một mệnh đề không có trong transcript. Câu ở đây chỉ
    nói đúng hai điều có thật — mã này khớp tới mức nào, và nó đến từ chẩn đoán nào.

    Bản trước ghi thẳng tên biến và tên tầng truy xuất:

        "Truy xuất hạng 1 cho đánh giá fact_009 (stage_4_hybrid_rrf/rrf)."

    Không đưa tên tầng truy xuất ra UI. `assessment_fact_id` vẫn được giữ như mã
    nguồn truy vết kỹ thuật trong rationale/audit, còn thứ hạng được nói bằng lời.
    """
    rank = getattr(suggestion, "rank", None)
    if rank == 1:
        parts = ["Mã ở hạng 1, khớp nhất với chẩn đoán trong bản ghi."]
    elif isinstance(rank, int):
        parts = [f"Mã khớp thứ {rank} với chẩn đoán trong bản ghi."]
    else:
        parts = ["Mã do trợ lý tra từ chẩn đoán trong bản ghi."]

    assessment_fact_id = getattr(suggestion, "assessment_fact_id", None)
    if assessment_fact_id:
        parts.append(f"Nguồn truy vết: {assessment_fact_id}.")

    # Cảnh báo của danh mục (ví dụ "mã không dùng làm chẩn đoán chính") là câu đã
    # viết cho người đọc, giữ nguyên văn.
    parts.extend(warning.message for warning in suggestion.warnings)
    if suggestion.provisional:
        parts.append("Chẩn đoán còn tạm thời nên mã có thể đổi.")
    return " ".join(parts)


def persist_icd_suggestions(session: Session, *, note: Note, suggestions: list[Any]) -> int:
    stored = 0
    seen_codes: set[str] = set()
    for suggestion in suggestions:
        # `uq_note_icd_suggestions_note_icd`: cùng một mã có thể được gợi ý cho
        # hai đánh giá khác nhau; giữ lần đầu (hạng cao hơn) và bỏ bản trùng.
        if suggestion.code in seen_codes:
            continue
        seen_codes.add(suggestion.code)

        code = session.scalar(select(IcdCode).where(IcdCode.code == suggestion.code))
        if code is None:
            code = IcdCode(code=suggestion.code, description=suggestion.title)
            session.add(code)
            session.flush()

        session.add(
            NoteIcdSuggestion(
                note_id=note.id,
                icd_code_id=code.id,
                # Thứ hạng của bước xếp lại. Không lưu thì đường đọc buộc phải sắp
                # theo `confidence`, và điểm bộ tra thì ngược thứ tự lâm sàng — nó
                # từng đẩy C34.3 (ung thư phổi) lên trên J18.1 ở ca viêm phổi.
                rank=suggestion.rank,
                confidence=suggestion.retrieval_score,
                rationale=_rationale(suggestion),
                # BL-054 phụ thuộc vào đúng chỗ này: AI không bao giờ ghi `accepted`.
                status=IcdSuggestionStatus.SUGGESTED.value,
                retrieval_mode=suggestion.retrieval_mode,
                reliability=suggestion.reliability,
                requires_manual_confirmation=True,
            )
        )
        stored += 1
    return stored


def _persist_missing_fields(session: Session, *, note: Note, missing_fields: list[Any]) -> int:
    """Lưu checklist để BL-053 cho bác sĩ tick từng mục.

    Draft-first giữ cả trường thiếu lẫn extraction blocker ở biên review. Mọi
    mục chưa xác nhận đều chặn ký, không chặn việc tạo bản nháp.
    """
    stored = 0
    seen_fields: set[str] = set()
    for missing in missing_fields:
        if missing.field in seen_fields:
            continue
        seen_fields.add(missing.field)
        session.add(
            NoteMissingField(
                note_id=note.id,
                field=missing.field,
                severity=missing.severity,
                reason=missing.reason,
                question_hint=missing.question_hint,
            )
        )
        stored += 1
    return stored


def _review_checklist_items(actionable_items: list[Any]) -> list[DraftChecklistItem]:
    """Project blocking extraction reviews into the existing draft checklist."""

    projected: list[DraftChecklistItem] = []
    for item in actionable_items:
        if getattr(item, "severity", None) != "blocking":
            continue
        review_key = str(getattr(item, "review_key", ""))
        field = f"review:{review_key}"
        if len(field) > 100:
            field = "review:" + hashlib.sha256(review_key.encode("utf-8")).hexdigest()
        quote = str(getattr(item, "quote", "")).strip()
        if len(quote) > 160:
            quote = quote[:157].rstrip() + "…"
        issue_types = list(getattr(item, "issue_types", []) or [])
        issue_type = issue_types[0] if issue_types else str(getattr(item, "reason", ""))
        explanation = _REVIEW_REASON_TEXT.get(
            issue_type,
            "Trợ lý chưa đủ chắc chắn để đưa nội dung này vào bản nháp",
        )
        subject = f"câu “{quote}”" if quote else "nội dung này"
        reason = f"Cần kiểm tra lại {subject}: {explanation}, nên nội dung chưa được đưa vào bản nháp."
        field_label = _REVIEW_FIELD_LABELS.get(
            getattr(item, "related_field", None),
            "mục SOAP liên quan",
        )
        projected.append(
            DraftChecklistItem(
                field=field,
                severity="blocking",
                reason=reason,
                question_hint=(
                    f"Mở transcript tại câu này. Nếu thông tin đúng, bổ sung hoặc chỉnh sửa {field_label}; "
                    "nếu không liên quan, đánh dấu đã kiểm."
                ),
            )
        )
    return projected


def _soap_has_content(soap: Any) -> bool:
    return any(getattr(soap, section, []) for section in ("subjective", "objective", "assessment", "plan"))


async def generate_note_from_transcript(
    session: Session,
    *,
    graph: Any,
    encounter: Encounter,
    transcript: Transcript,
    author: User,
    allow_duplicate: bool = False,
) -> GenerationOutcome:
    """Chạy pipeline rồi ghi kết quả thành một note `draft`. Không commit."""
    from src.workflow.review import ReviewPackage

    encounter_id = encounter.id
    patient_id = encounter.patient_id
    transcript_id = transcript.id
    transcript_content = transcript.content
    author_id = author.id
    # Đọc TRƯỚC `session.commit()` bên dưới: sau commit, ORM object hết hạn và
    # mọi thuộc tính lại sinh thêm một truy vấn.
    review_profile = getattr(author, "review_profile", None) or get_settings().review_profile or DEFAULT_REVIEW_PROFILE
    patient = session.get(Patient, patient_id)
    soap_context = build_soap_render_context(
        date_of_birth=patient.date_of_birth if patient else None,
        occurred_at=encounter.occurred_at,
        gender=patient.gender if patient else "unknown",
        encounter_type=encounter.encounter_type,
    )
    # End the snapshot transaction before any external LLM/embedding request.
    if session.new or session.dirty or session.deleted:
        raise RuntimeError("Snapshot transaction unexpectedly contains pending writes")
    session.commit()

    try:
        state = await graph.ainvoke(
            {
                "workflow_run_id": str(transcript_id),
                "transcript": transcript_content,
                "review_profile": review_profile,
                "safety_identifier": make_safety_identifier(author_id),
                "soap_context": soap_context.model_dump(mode="python"),
            },
        )
    except Exception as error:
        raise AgentUnavailableError(str(error)) from error

    workflow_status = state.get("workflow_status")
    if workflow_status == "policy_review_required":
        decision = state.get("guardrail_decision")
        reason = decision.get("reason_code") if isinstance(decision, dict) else getattr(decision, "reason_code", None)
        return GenerationOutcome(status="policy_review_required", reason_code=reason)
    if workflow_status in WORKFLOW_FAILURES:
        # Node trích xuất BẮT lỗi provider rồi trả `status="failed"`, nên
        # `graph.ainvoke` ở trên không raise và nhánh `AgentUnavailableError` không
        # bao giờ chạy. Hệ quả đã gặp thật: khoá LLM hết hiệu lực, mà giao diện báo
        # "Không trích xuất được sự kiện lâm sàng nào từ transcript" — bác sĩ đi sửa
        # bản ghi của mình trong khi bản ghi không có vấn đề gì.
        if _llm_unavailable(state):
            raise AgentUnavailableError("Nhà cung cấp LLM từ chối yêu cầu")
        raise NoteGenerationError(WORKFLOW_FAILURES[workflow_status])

    if workflow_status in CLARIFICATION_STATUSES:
        questions = [
            ClarificationRequest(field_name=question.field, question=question.question)
            for question in (
                _as_model(item, _clarification_model()) for item in state.get("clarification_questions", [])
            )
        ]
        return GenerationOutcome(status="needs_clarification", clarification_questions=questions)

    package = _as_model(state.get("review_package"), ReviewPackage)
    if package is None:
        raise NoteGenerationError("Agent kết thúc mà không tạo được gói review")

    soap = package.soap_output
    if not _soap_has_content(soap):
        raise NoteGenerationError("Không có dữ kiện đủ an toàn để tạo bản nháp")
    # Revalidate the mutable application records immediately before the short
    # persistence transaction. PostgreSQL connection failures intentionally
    # propagate instead of being mislabeled as ICD degraded mode.
    encounter = session.get(Encounter, encounter_id)
    transcript = session.scalar(select(Transcript).where(Transcript.id == transcript_id).with_for_update())
    if encounter is None or transcript is None or transcript.encounter_id != encounter_id:
        raise NoteGenerationError("Ca khám hoặc transcript đã thay đổi trong khi workflow đang chạy")
    if encounter.status != EncounterStatus.OPEN.value or not transcript_is_ai_ready(transcript):
        raise NoteGenerationError("Ca khám hoặc transcript không còn ở trạng thái cho phép lưu note")
    if transcript.content != transcript_content:
        raise NoteGenerationError("Transcript đã thay đổi trong khi workflow đang chạy; vui lòng chạy lại")
    if not allow_duplicate:
        existing = existing_draft_for_transcript(session, transcript=transcript)
        if existing is not None:
            return GenerationOutcome(status="already_exists", note=existing)

    note = Note(
        patient_id=patient_id,
        encounter_id=encounter_id,
        source_transcript_id=transcript_id,
        author_id=author_id,
        status=NoteStatus.DRAFT,
        subjective=_section_text(soap.subjective),
        objective=_section_text(soap.objective),
        assessment=_section_text(soap.assessment),
        plan=_section_text(soap.plan),
    )
    session.add(note)
    session.flush()

    stored = persist_icd_suggestions(session, note=note, suggestions=package.icd_suggestions)
    checklist_items = [
        *package.missing_field_warnings,
        *_review_checklist_items(package.actionable_review_items),
    ]
    # `_review_checklist_items` keeps only blocking items, which is exactly the
    # content withheld from the draft. Under `minimal` almost nothing is withheld,
    # so the checklist narrows to Assessment/Plan on its own — no branch needed.
    missing_count = _persist_missing_fields(session, note=note, missing_fields=checklist_items)
    # BL-051 cần cả ba thứ dưới đây, và sau bước này không còn chỗ nào khác lưu
    # được nữa (`state` biến mất cùng lượt chạy graph):
    #   - `soap_structured`: fact_ids của từng câu SOAP.
    #   - `clinical_facts`: evidence (turn_index, quote) của từng fact_id.
    #   - `transcript_turns`: PHẢI lấy từ `state["normalization"]`, không tính lại
    #     từ `transcript.raw_content` — node `normalize_transcript_node` chuẩn hoá
    #     LẦN NỮA trên `transcript.content` (đã chuẩn hoá sẵn ở BL-014), nên turn
    #     index/offset mà evidence trỏ vào chỉ đúng với chính bản trong `state`.
    normalization = _normalization_from_state(state)
    facts = _facts_from_state(state.get("clinical_facts"))
    snapshot_note(
        session,
        note=note,
        actor_user_id=author_id,
        change_reason=FIRST_VERSION_REASON,
        extra={
            "generated_by": "agent",
            # A signed record must stay readable under the profile that produced
            # it, not under whatever the server is configured for later.
            "review_profile": review_profile,
            "soap_structured": soap.model_dump(mode="json"),
            "clinical_facts": [fact.model_dump(mode="json") for fact in facts.facts] if facts else [],
            "transcript_turns": [
                {"turn_index": index, "speaker": turn.speaker, "text": turn.text}
                for index, turn in enumerate(normalization.turns)
            ],
        },
    )

    # Trường thiếu không lặp lại vào `warnings`: chúng có kênh riêng có cấu trúc
    # là checklist của BL-053, và bác sĩ phải tick từng mục chứ không chỉ đọc.
    return GenerationOutcome(
        status="created",
        note=note,
        warnings=[warning.message for warning in package.review_warnings],
        icd_suggestion_count=stored,
        missing_field_count=missing_count,
    )


def _clarification_model() -> type:
    from src.completeness.models import ClarificationQuestion

    return ClarificationQuestion
