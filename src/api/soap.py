"""Sinh bản nháp SOAP từ bản ghi hội thoại của một ca khám.

Workflow lâm sàng (`src/workflow/graph.py`) trước đây chỉ chạy được qua file
(`python -m src.workflow.run_file`), nên giao diện không có đường nào gọi tới.
Route này là lớp vỏ HTTP mỏng quanh đúng graph đó — KHÔNG cài lại logic lâm
sàng, không đổi hành vi của bất kỳ node nào.

Phân quyền: chỉ bác sĩ phụ trách ca khám. Admin bị chặn, giống
`get_accessible_transcript` — bản ghi và bản nháp SOAP đều là bệnh án.
"""

import asyncio
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select

from src.api.deps import CurrentUser, DbSession
from src.guardrails.audit import audit_action_for_guardrail
from src.llm.request import make_safety_identifier
from src.models.database import AuditAction, Encounter, Patient, Transcript, UserRole
from src.models.schemas import (
    SoapDraftIcdSuggestion,
    SoapDraftItem,
    SoapDraftMissingField,
    SoapDraftResponse,
)
from src.services.audit import append_audit_log, client_ip_address
from src.services.note_generation import get_clinical_graph
from src.services.soap_context import build_soap_render_context
from src.workflow.run_file import get_workflow_timeout_seconds
from src.workflow.state import initialize_workflow_state, validate_workflow_result

router = APIRouter(tags=["soap"])


def _items(section) -> list[SoapDraftItem]:
    return [
        SoapDraftItem(
            text=item.text,
            fact_ids=list(item.fact_ids),
            subsection=item.subsection,
        )
        for item in section or []
    ]


@router.post(
    "/encounters/{encounter_id}/soap-draft",
    response_model=SoapDraftResponse,
    status_code=status.HTTP_200_OK,
)
async def create_soap_draft(
    encounter_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    session: DbSession,
    graph: Annotated[Any, Depends(get_clinical_graph)],
) -> SoapDraftResponse:
    """Chạy workflow trên bản ghi mới nhất và trả về bản nháp SOAP.

    Đây là lượt gọi LLM nhiều bước (trích dữ kiện -> soạn SOAP -> tra ICD) nên
    có thể mất hàng chục giây; timeout lấy đúng theo cấu hình workflow.
    """
    # Admin không đọc bệnh án -> chặn trước cả khi tra ca khám, để không tiết lộ
    # ca khám đó có tồn tại hay không.
    if user.role == UserRole.ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản quản trị không xem được nội dung bệnh án",
        )

    encounter = session.get(Encounter, encounter_id)
    if encounter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy ca khám")
    if encounter.clinician_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ca khám này thuộc về bác sĩ khác",
        )

    transcript = session.scalars(
        select(Transcript)
        .where(Transcript.encounter_id == encounter.id)
        .order_by(Transcript.created_at.desc())
        .limit(1)
    ).first()
    if transcript is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ca khám chưa có bản ghi hội thoại để sinh SOAP",
        )
    if not (transcript.content or "").strip():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Bản ghi rỗng, không có nội dung để sinh SOAP",
        )

    patient = session.get(Patient, encounter.patient_id)
    soap_context = build_soap_render_context(
        date_of_birth=patient.date_of_birth if patient else None,
        occurred_at=encounter.occurred_at,
        gender=patient.gender if patient else "unknown",
        encounter_type=encounter.encounter_type,
    )
    encounter_snapshot_id = encounter.id
    transcript_snapshot_id = transcript.id
    transcript_snapshot_content = transcript.content
    user_id = user.id
    # Do not keep the request transaction open across the workflow's external APIs.
    if session.new or session.dirty or session.deleted:
        raise RuntimeError("Snapshot transaction unexpectedly contains pending writes")
    session.commit()

    try:
        raw_state = await asyncio.wait_for(
            graph.ainvoke(
                initialize_workflow_state(
                    transcript_snapshot_content,
                    str(transcript_snapshot_id),
                    safety_identifier=make_safety_identifier(user_id),
                    soap_context=soap_context,
                )
            ),
            timeout=get_workflow_timeout_seconds(),
        )
    except TimeoutError as error:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Workflow vượt thời gian cho phép. Bác sĩ thử lại hoặc rút ngắn bản ghi.",
        ) from error
    except Exception as error:
        # Không đưa thông điệp lỗi thô của LLM/SDK ra ngoài.
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Workflow thất bại: {type(error).__name__}",
        ) from error

    result = validate_workflow_result(raw_state)

    current_encounter = session.get(Encounter, encounter_snapshot_id)
    current_transcript = session.get(Transcript, transcript_snapshot_id)
    if current_encounter is None or current_transcript is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ca khám hoặc bản ghi đã thay đổi")
    if current_transcript.content != transcript_snapshot_content:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Bản ghi đã thay đổi; vui lòng chạy lại")

    # Ghi vết đã chạy agent. Cố ý KHÔNG ghi transcript hay nội dung SOAP —
    # `audit_logs` là bảng PHI-free.
    append_audit_log(
        session,
        actor_user_id=user_id,
        action=(
            audit_action_for_guardrail(result.guardrail_decision.reason_code if result.guardrail_decision else None)
            if result.workflow_status == "policy_review_required"
            else AuditAction.RUN_AGENT
        ),
        target_type="encounter",
        target_id=encounter_snapshot_id,
        ip_address=client_ip_address(request),
    )
    session.commit()

    soap = result.soap_output
    metadata = result.icd_retrieval_metadata

    return SoapDraftResponse(
        transcript_id=transcript_snapshot_id,
        workflow_status=str(result.workflow_status),
        subjective=_items(soap.subjective if soap else None),
        objective=_items(soap.objective if soap else None),
        assessment=_items(soap.assessment if soap else None),
        plan=_items(soap.plan if soap else None),
        disclaimer=(soap.disclaimer if soap else "Bản nháp AI, bác sĩ phải rà soát trước khi ký."),
        template_id=soap.template_id if soap else None,
        template_version=soap.template_version if soap else None,
        generation_mode=soap.generation_mode if soap else None,
        few_shot_example_ids=list(soap.few_shot_example_ids) if soap else [],
        retrieval_mode=soap.retrieval_mode if soap else "not_run",
        render_warnings=list(soap.render_warnings) if soap else [],
        icd_status=str(result.icd_retrieval_status),
        icd_error=(metadata.error if metadata else None),
        icd_retrieval_mode=(metadata.retrieval_mode if metadata else "none"),
        icd_suggestions_available=bool(result.icd_suggestions),
        icd_requires_review=True,
        icd_automation_eligible=False,
        icd_suggestions=[
            SoapDraftIcdSuggestion(
                code=item.code,
                title=item.title,
                rank=item.rank,
                retrieval_score=item.retrieval_score,
                retriever=item.retriever,
                assessment_fact_id=item.assessment_fact_id,
                retrieval_mode=item.retrieval_mode,
                reliability=item.reliability,
                requires_manual_confirmation=item.requires_manual_confirmation,
            )
            for item in result.icd_suggestions or []
        ],
        missing_fields=[
            SoapDraftMissingField(
                field=item.field,
                severity=str(item.severity),
                reason=item.reason,
                question_hint=item.question_hint,
            )
            for item in result.missing_fields or []
        ],
        clarification_questions=[item.question for item in result.clarification_questions or []],
        has_blocking_missing_fields=bool(result.has_blocking_missing_fields),
        errors=list(result.errors or []),
    )
