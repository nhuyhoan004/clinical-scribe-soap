import uuid

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from src.agents.graph import agent
from src.api.deps import CurrentUser, DbSession, get_accessible_encounter
from src.guardrails.audit import audit_action_for_guardrail
from src.icd.postgres_dense import dense_service_status
from src.llm.request import make_safety_identifier
from src.models.database import AuditAction, Encounter, Transcript, User, UserRole
from src.models.schemas import ChatRequest, ChatResponse
from src.services.audit import append_audit_log, client_ip_address

router = APIRouter()


def _encounter_context(session, encounter: Encounter, user: User) -> str:
    """Bối cảnh ca khám để đưa vào prompt của trợ lý.

    Ranh giới PHI giữ đúng như các route khác: admin chỉ thấy phần metadata,
    KHÔNG thấy nội dung transcript — `get_accessible_encounter` cho admin đi
    qua, nhưng `get_accessible_transcript` thì không, nên phải chặn lại ở đây.
    """
    lines = [
        f"Mã ca khám: {encounter.id}",
        f"Mã bệnh nhân: {encounter.patient_id}",
        f"Loại khám: {encounter.encounter_type}",
        f"Thời điểm khám: {encounter.occurred_at:%d/%m/%Y %H:%M}",
        f"Trạng thái: {encounter.status}",
    ]

    if user.role == UserRole.ADMIN.value:
        lines.append("(Tài khoản quản trị: không đính kèm nội dung bản ghi.)")
        return "\n".join(lines)

    transcript = session.scalars(
        select(Transcript)
        .where(Transcript.encounter_id == encounter.id)
        .order_by(Transcript.created_at.desc())
        .limit(1)
    ).first()

    if transcript is None:
        lines.append("(Ca khám chưa có bản ghi hội thoại.)")
    else:
        # Dùng bản đã chuẩn hoá: nhãn người nói đã gộp, viết tắt đã mở rộng.
        lines.append("\nNội dung hội thoại đã chuẩn hoá:\n" + (transcript.content or ""))

    return "\n".join(lines)


@router.post("/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest, request: Request, user: CurrentUser, session: DbSession) -> ChatResponse:
    """Chat với AI agent. Chỉ tài khoản đang hoạt động mới gọi được."""
    # Nạp bối cảnh TRƯỚC khối try: lỗi phân quyền phải bay ra nguyên vẹn thành
    # 403/404, không bị `except Exception` bên dưới nuốt thành 500.
    context = ""
    if payload.encounter_id is not None:
        encounter = get_accessible_encounter(payload.encounter_id, user, session)
        context = _encounter_context(session, encounter, user)

    try:
        result = await agent.ainvoke(
            {
                "query": payload.message,
                "context": context,
                "safety_identifier": make_safety_identifier(user.id),
            }
        )
        if result.get("infrastructure_error"):
            raise HTTPException(status_code=503, detail="Trợ lý AI hiện không khả dụng; vui lòng thử lại sau")
        response_status = result.get("status", "answered")
        reason_code = result.get("reason_code")
        # The prompt, response, and any generated text are intentionally not logged.
        append_audit_log(
            session,
            actor_user_id=user.id,
            action=(audit_action_for_guardrail(reason_code) if response_status == "refused" else AuditAction.RUN_AGENT),
            target_type="agent_run",
            target_id=uuid.uuid4(),
            ip_address=client_ip_address(request),
        )
        session.commit()
        return ChatResponse(
            response=result.get("response", ""),
            analysis=result.get("analysis", ""),
            status=response_status,
            reason_code=reason_code,
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Không xử lý được yêu cầu trợ lý") from None


@router.get("/status")
async def agent_status(session: DbSession):
    """Kiểm tra trạng thái agent."""
    try:
        dense = dense_service_status(session=session)
    except Exception:
        raise HTTPException(status_code=503, detail="PostgreSQL application database unavailable") from None
    return {"status": "ready", "agent": "LangGraph Agent v1.0", **dense}
