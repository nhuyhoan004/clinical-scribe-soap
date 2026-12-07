"""Sinh, review, ký duyệt và xuất bản note lâm sàng."""

import asyncio
import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select

from src.api.deps import CurrentUser, DbSession, get_accessible_encounter, get_accessible_note, require_roles
from src.api.icd_catalog import Catalog
from src.guardrails.audit import audit_action_for_guardrail
from src.models.database import (
    AuditAction,
    Encounter,
    EncounterStatus,
    IcdCode,
    IcdSuggestionStatus,
    Note,
    NoteIcdSuggestion,
    NoteStatus,
    User,
    UserRole,
)
from src.models.schemas import (
    AddIcdSuggestionRequest,
    ClarificationQuestionItem,
    GenerateNoteRequest,
    GenerateNoteResponse,
    IcdSuggestionDecisionRequest,
    IcdSuggestionItem,
    IcdSuggestionList,
    MissingFieldChecklist,
    MissingFieldItem,
    NoteBanner,
    NoteDetail,
    NoteDisclaimerResponse,
    NoteSignoffResponse,
    NoteSourceMap,
    NoteVersionItem,
    SignNoteRequest,
    UpdateNoteContentRequest,
)
from src.services.audit import append_audit_log, client_ip_address
from src.services.draft_banner import note_disclaimer_catalogue, resolve_note_banner
from src.services.manual_icd_refresh import retrieve_manual_assessment_icd
from src.services.note_document import (
    attach_signed_document_snapshot,
    build_signed_note_document,
    load_signed_note_document,
)
from src.services.note_generation import (
    AgentUnavailableError,
    NoteGenerationError,
    existing_draft_for_transcript,
    generate_note_from_transcript,
    get_clinical_graph,
    persist_icd_suggestions,
    select_source_transcript,
    transcript_is_ai_ready,
)
from src.services.note_pdf import PDFRenderError, render_signed_note_pdf
from src.services.note_review import (
    acknowledge_missing_field,
    apply_signature,
    auto_acknowledge_missing_fields,
    build_note_source_map,
    clear_note_icd_suggestions,
    ensure_note_missing_field,
    get_note_icd_suggestion,
    get_note_missing_field,
    list_encounter_notes,
    list_icd_suggestions,
    list_missing_fields,
    list_note_versions,
    mark_note_deleted,
    note_has_content,
    note_review_profile,
    reject_pending_icd_suggestions,
    resolve_note_missing_field,
    snapshot_note,
)
from src.workflow.run_file import get_workflow_timeout_seconds

router = APIRouter(prefix="/notes", tags=["notes"])
logger = logging.getLogger(__name__)

# Route sinh note nằm dưới `/encounters` nên phải là router riêng, nhưng vẫn để
# cùng file vì nó tạo ra đúng tài nguyên mà các route trên đọc.
encounter_notes_router = APIRouter(tags=["notes"])

# Admin qua được `get_accessible_encounter` nhưng không có quyền trên bệnh án.
ClinicianOnly = Depends(require_roles(UserRole.CLINICIAN))


@encounter_notes_router.post(
    "/encounters/{encounter_id}/notes",
    response_model=GenerateNoteResponse,
    dependencies=[ClinicianOnly],
)
async def generate_note(
    payload: GenerateNoteRequest,
    request: Request,
    user: CurrentUser,
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    session: DbSession,
    graph: Annotated[Any, Depends(get_clinical_graph)],
) -> GenerateNoteResponse:
    """Chạy agent trên transcript của ca khám rồi lưu kết quả thành note `draft` (BL-016).

    Không bao giờ tạo note `approved`: AI chỉ sinh bản nháp, ký duyệt là việc
    của bác sĩ (BL-055).
    """
    if encounter.status != EncounterStatus.OPEN.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Chỉ sinh được note cho ca khám đang mở",
        )

    transcript = select_source_transcript(session, encounter=encounter, transcript_id=payload.transcript_id)
    if transcript is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ca khám chưa có transcript nào")
    if not transcript_is_ai_ready(transcript):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Transcript chưa sẵn sàng hoặc vai trò người nói chưa được xác định, chưa gọi được agent"),
        )

    if not payload.force:
        existing = existing_draft_for_transcript(session, transcript=transcript)
        if existing is not None:
            return GenerateNoteResponse(status="already_exists", note=NoteDetail.model_validate(existing))

    try:
        outcome = await asyncio.wait_for(
            generate_note_from_transcript(
                session,
                graph=graph,
                encounter=encounter,
                transcript=transcript,
                author=user,
                allow_duplicate=payload.force,
            ),
            timeout=get_workflow_timeout_seconds(),
        )
    except TimeoutError:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Workflow vượt thời gian cho phép; chưa có note nào được lưu.",
        ) from None
    except AgentUnavailableError:
        session.rollback()
        # Không trả nguyên văn lỗi ra ngoài: nó có thể mang tên biến môi trường
        # hoặc mẩu khoá API của nhà cung cấp.
        # Nói rõ lỗi thuộc về máy chủ, không thuộc về bản ghi: câu cũ ("Agent hiện
        # không khả dụng") vẫn để bác sĩ tự hỏi bản ghi mình có sai gì không.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Trợ lý AI hiện không gọi được (lỗi phía máy chủ, không phải do bản ghi). "
                "Thử lại sau, hoặc báo người quản trị kiểm tra cấu hình LLM."
            ),
        ) from None
    except NoteGenerationError as error:
        session.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error

    if outcome.status == "needs_clarification":
        session.rollback()
        return GenerateNoteResponse(
            status="needs_clarification",
            clarification_questions=[
                ClarificationQuestionItem(field=item.field_name, question=item.question)
                for item in outcome.clarification_questions
            ],
        )

    if outcome.status == "policy_review_required":
        session.rollback()
        append_audit_log(
            session,
            actor_user_id=user.id,
            action=audit_action_for_guardrail(outcome.reason_code),
            target_type="transcript",
            target_id=transcript.id,
            ip_address=client_ip_address(request),
        )
        session.commit()
        return GenerateNoteResponse(
            status="policy_review_required",
            reason_code=outcome.reason_code,
            warnings=["Transcript cần được rà soát chính sách; chưa tạo bản nháp."],
        )

    if outcome.status == "already_exists":
        session.rollback()
        return GenerateNoteResponse(status="already_exists", note=NoteDetail.model_validate(outcome.note))

    note = outcome.note
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.RUN_AGENT,
        target_type="note",
        target_id=note.id,
        note_id=note.id,
        ip_address=client_ip_address(request),
    )
    session.commit()
    session.refresh(note)

    return GenerateNoteResponse(
        status="created",
        note=NoteDetail.model_validate(note),
        icd_suggestion_count=outcome.icd_suggestion_count,
        missing_field_count=outcome.missing_field_count,
        warnings=outcome.warnings,
    )


@encounter_notes_router.get(
    "/encounters/{encounter_id}/notes",
    response_model=list[NoteDetail],
    dependencies=[ClinicianOnly],
)
def list_notes_for_encounter(
    encounter: Annotated[Encounter, Depends(get_accessible_encounter)],
    session: DbSession,
) -> list[Note]:
    """Note đã lưu của ca khám, mới nhất trước.

    Đường để giao diện mở lại bản nháp sau khi tải lại trang. Phải là GET: gọi
    lại `POST /encounters/{id}/notes` cũng trả về bản nháp cũ, nhưng khi ca khám
    CHƯA có note thì nó chạy agent — tải lại trang không được phép tốn một lượt
    gọi LLM.

    Chỉ bác sĩ phụ trách: nội dung SOAP là PHI, admin không đọc được (C2).
    """
    return list_encounter_notes(session, encounter.id)


@router.get("/disclaimer", response_model=NoteDisclaimerResponse)
def read_note_disclaimer(user: CurrentUser) -> NoteDisclaimerResponse:
    """Câu chữ chuẩn của banner cho cả hai trạng thái. Vẫn yêu cầu đăng nhập."""
    return note_disclaimer_catalogue()


@router.get("/{note_id}/banner", response_model=NoteBanner)
def read_note_banner(note: Annotated[Note, Depends(get_accessible_note)], session: DbSession) -> NoteBanner:
    """Banner đã được server quyết định cho đúng note này."""
    signer = session.get(User, note.signed_by_user_id) if note.signed_by_user_id else None
    return resolve_note_banner(
        status=note.status,
        signed_at=note.signed_at,
        signed_by_display_name=signer.display_name if signer else None,
    )


@router.get("/{note_id}", response_model=NoteDetail)
def read_note(note: Annotated[Note, Depends(get_accessible_note)]) -> Note:
    """Nội dung 4 khối SOAP để dựng `SoapEditor` (BL-050)."""
    return note


@router.get(
    "/{note_id}/pdf",
    response_class=Response,
    responses={
        200: {
            "content": {"application/pdf": {}},
            "description": "Bản PDF của note đã được bác sĩ ký duyệt.",
        }
    },
)
def export_note_pdf(
    request: Request,
    user: CurrentUser,
    note: Annotated[Note, Depends(get_accessible_note)],
    session: DbSession,
) -> Response:
    """Render only the immutable snapshot captured by the sign transaction."""

    if note.status != NoteStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Chỉ xuất được PDF sau khi note đã được ký duyệt",
        )

    try:
        document = load_signed_note_document(session, note.id)
    except Exception:
        logger.exception("Signed note snapshot is invalid", extra={"note_id": note.id})
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Snapshot của note đã ký không hợp lệ; chưa thể xuất PDF",
        ) from None
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Note này được ký trước khi tính năng PDF được bật nên chưa có snapshot xuất bản",
        )

    try:
        pdf_bytes = render_signed_note_pdf(document)
    except PDFRenderError:
        logger.exception("Signed note PDF rendering failed", extra={"note_id": note.id})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Máy chủ chưa tạo được PDF; vui lòng thử lại sau",
        ) from None

    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.EXPORT_NOTE_PDF,
        target_type="note",
        target_id=note.id,
        note_id=note.id,
        ip_address=client_ip_address(request),
    )
    session.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="clinical-note-{note.id}.pdf"',
            "Cache-Control": "no-store, private",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.patch("/{note_id}", response_model=NoteDetail)
def update_note_content(
    payload: UpdateNoteContentRequest,
    request: Request,
    user: CurrentUser,
    note: Annotated[Note, Depends(get_accessible_note)],
    session: DbSession,
) -> Note:
    """Sửa từng khối SOAP độc lập. Note đã ký bị khoá (C1) — sửa tiếp là việc của addendum, chưa thuộc BL-050."""
    if note.status == NoteStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Note đã ký duyệt và bị khoá; không thể sửa trực tiếp",
        )

    changes = payload.model_dump(exclude_unset=True)
    changed_fields = [field for field, value in changes.items() if getattr(note, field) != value]
    if not changed_fields:
        return note

    # Chụp bản TRƯỚC khi ghi đè: hồ sơ y tế không xoá, sửa sai là tạo bản mới đè
    # lên, bản cũ vẫn tra được qua GET /notes/{id}/versions. Phải gọi trước vòng
    # `setattr` dưới đây — snapshot đọc giá trị hiện tại của `note`.
    snapshot_note(
        session,
        note=note,
        actor_user_id=user.id,
        change_reason=f"Sửa: {', '.join(changed_fields)}",
    )

    for field in changed_fields:
        setattr(note, field, changes[field])
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.EDIT_NOTE,
        target_type="note",
        target_id=note.id,
        note_id=note.id,
        ip_address=client_ip_address(request),
        changed_fields=changed_fields,
    )
    session.commit()
    session.refresh(note)

    if "assessment" in changed_fields:
        assessment = (note.assessment or "").strip()
        clear_note_icd_suggestions(session, note.id)
        if assessment:
            resolve_note_missing_field(session, note.id, "assessment")
        else:
            ensure_note_missing_field(
                session,
                note.id,
                field="assessment",
                reason="Chưa ghi nhận Assessment trong note.",
                question_hint="Vui lòng bổ sung Assessment nếu có.",
            )
        # Commit the clinician's edit and stale-suggestion invalidation before
        # any embedding/catalog request. A retrieval outage must not roll back
        # content the clinician explicitly saved.
        session.commit()

        if assessment:
            try:
                retrieval = retrieve_manual_assessment_icd(assessment)
                persist_icd_suggestions(session, note=note, suggestions=retrieval.suggestions)
                session.commit()
            except Exception:
                session.rollback()
                logger.exception(
                    "ICD refresh failed after clinician updated note Assessment", extra={"note_id": note.id}
                )
        session.refresh(note)

    # Mục P không có đường tự gỡ như mục A, nên dòng checklist "chưa ghi nhận chỉ
    # định" sẽ đứng lại kể cả sau khi bác sĩ đã gõ kế hoạch vào. Chỉ bật cho note
    # sinh dưới profile `minimal`, nơi câu hỏi này được hỏi thẳng tại mục P.
    if "plan" in changed_fields and note_review_profile(session, note.id) == "minimal":
        plan_text = (note.plan or "").strip()
        if plan_text:
            resolve_note_missing_field(session, note.id, "plan")
        else:
            ensure_note_missing_field(
                session,
                note.id,
                field="plan",
                reason="Chưa ghi nhận Plan trong note.",
                question_hint="Kế hoạch xử trí, điều trị, xét nghiệm hoặc theo dõi hiện tại là gì?",
            )
        session.commit()
        session.refresh(note)
    return note


@router.get("/{note_id}/versions", response_model=list[NoteVersionItem])
def read_note_versions(
    note: Annotated[Note, Depends(get_accessible_note)], session: DbSession
) -> list[NoteVersionItem]:
    """Lịch sử phiên bản, mới nhất trước — mỗi dòng là bản TRƯỚC một lần sửa/ký.

    `note_versions` đã ghi từ BL-055 (lúc ký) nhưng chưa có route đọc; giờ mỗi
    `PATCH` cũng ghi thêm một dòng, nên bản nháp sửa nhiều lần cũng có lịch sử,
    không riêng gì bản đã ký.
    """
    return [
        NoteVersionItem(
            version_number=version.version_number,
            subjective=version.content_snapshot.get("subjective"),
            objective=version.content_snapshot.get("objective"),
            assessment=version.content_snapshot.get("assessment"),
            plan=version.content_snapshot.get("plan"),
            status=version.content_snapshot.get("status", ""),
            note_type=version.content_snapshot.get("note_type", ""),
            change_reason=version.change_reason,
            created_by_user_id=version.created_by_user_id,
            created_at=version.created_at,
        )
        for version in list_note_versions(session, note.id)
    ]


@router.get("/{note_id}/source-map", response_model=NoteSourceMap)
def read_note_source_map(note: Annotated[Note, Depends(get_accessible_note)], session: DbSession) -> NoteSourceMap:
    """Câu SOAP -> dữ kiện nguồn trong transcript, để bấm câu là nhảy tới đúng lượt thoại (BL-051).

    `available=False` khi note không có snapshot có cấu trúc (sinh trước khi
    BL-051 tồn tại, hoặc tạo tay) — giao diện ẩn hẳn tương tác "xem nguồn".
    """
    return build_note_source_map(session, note.id)


# ---- Checklist trường còn thiếu (BL-053) -------------------------------------


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[ClinicianOnly])
def delete_note(
    request: Request,
    user: CurrentUser,
    note: Annotated[Note, Depends(get_accessible_note)],
    session: DbSession,
) -> None:
    """Bỏ bản nháp để soạn lại từ đầu.

    Là xoá MỀM: dòng `notes` vẫn còn vì `audit_logs.note_id` là FK RESTRICT và mỗi
    note do AI sinh đều có một dòng `agent.run` trỏ vào — xoá thật thì phải cắt liên
    kết audit, tức là mất khả năng truy vết ai đã sinh bản nháp nào. Sau lệnh này
    giao diện coi như ca khám chưa có note, và "Sinh bản nháp" chạy agent lại.

    Note đã KÝ thì từ chối: ký xong là khoá (C1). Muốn sửa thì phải qua addendum,
    không phải xoá đi làm lại.
    """
    if note.status == NoteStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Note đã ký duyệt; không xoá được. Sửa sau khi ký phải qua addendum.",
        )
    if note.deleted_at is not None:
        # Idempotent: xoá hai lần không phải lỗi, và không ghi thêm dòng audit.
        return

    mark_note_deleted(note)
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.DELETE_NOTE,
        target_type="note",
        target_id=note.id,
        note_id=note.id,
        ip_address=client_ip_address(request),
    )
    session.commit()


@router.get("/{note_id}/checklist", response_model=MissingFieldChecklist)
def read_missing_field_checklist(
    note: Annotated[Note, Depends(get_accessible_note)], session: DbSession
) -> MissingFieldChecklist:
    """Những mục transcript không nói tới, bác sĩ phải tự kiểm trước khi ký."""
    items = list_missing_fields(session, note.id)
    acknowledged = sum(1 for item in items if item.acknowledged_at is not None)

    return MissingFieldChecklist(
        items=[MissingFieldItem.model_validate(item) for item in items],
        acknowledged_count=acknowledged,
        pending_count=len(items) - acknowledged,
        all_acknowledged=acknowledged == len(items),
    )


@router.post("/{note_id}/checklist/{item_id}/acknowledge", response_model=MissingFieldItem)
def acknowledge_checklist_item(
    item_id: uuid.UUID,
    user: CurrentUser,
    note: Annotated[Note, Depends(get_accessible_note)],
    session: DbSession,
) -> MissingFieldItem:
    """Bác sĩ xác nhận đã tự kiểm một mục. Không có đường bỏ tick — đã kiểm thì là đã kiểm."""
    if note.status == NoteStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Note đã ký duyệt; không đổi được checklist",
        )

    item = get_note_missing_field(session, note_id=note.id, item_id=item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy mục checklist của note này")

    if item.acknowledged_at is None:
        acknowledge_missing_field(item, user_id=user.id)
        session.commit()
        session.refresh(item)
    return MissingFieldItem.model_validate(item)


# ---- Duyệt từng mã ICD (BL-054) ----------------------------------------------


@router.get("/{note_id}/icd-suggestions", response_model=IcdSuggestionList)
def read_icd_suggestions(note: Annotated[Note, Depends(get_accessible_note)], session: DbSession) -> IcdSuggestionList:
    """Danh sách mã ICD tham khảo kèm quyết định của bác sĩ."""
    rows = list_icd_suggestions(session, note.id)
    counts = {status_value: 0 for status_value in IcdSuggestionStatus}
    for row in rows:
        counts[IcdSuggestionStatus(row.status)] += 1

    modes = {row.retrieval_mode for row in rows}
    if "lexical_only" in modes or "legacy_unknown" in modes:
        retrieval_status, retrieval_mode = "degraded", "lexical_only"
    elif "trusted_lexical_exact" in modes:
        retrieval_status, retrieval_mode = "degraded", "trusted_lexical_exact"
    elif rows:
        retrieval_status, retrieval_mode = "ready", "hybrid"
    else:
        retrieval_status, retrieval_mode = "unavailable", "none"

    return IcdSuggestionList(
        items=[IcdSuggestionItem.model_validate(row) for row in rows],
        accepted_count=counts[IcdSuggestionStatus.ACCEPTED],
        rejected_count=counts[IcdSuggestionStatus.REJECTED],
        pending_count=counts[IcdSuggestionStatus.SUGGESTED],
        all_reviewed=counts[IcdSuggestionStatus.SUGGESTED] == 0,
        icd_retrieval_status=retrieval_status,
        icd_retrieval_mode=retrieval_mode,
        icd_suggestions_available=bool(rows),
        icd_automation_eligible=bool(rows) and all(row.status == "accepted" for row in rows),
    )


@router.post("/{note_id}/icd-suggestions", response_model=IcdSuggestionItem, status_code=status.HTTP_201_CREATED)
def add_icd_suggestion(
    payload: AddIcdSuggestionRequest,
    request: Request,
    user: CurrentUser,
    note: Annotated[Note, Depends(get_accessible_note)],
    session: DbSession,
    catalog: Catalog,
) -> IcdSuggestionItem:
    """Bác sĩ tự thêm một mã ICD đã biết, không chờ AI tra ra (BL-023).

    Ghi thẳng `status='accepted'` — khác mã AI (luôn `suggested`). Để
    `suggested` thì lúc ký, `reject_pending_icd_suggestions()` sẽ tự loại nó:
    bác sĩ thêm mã xong rồi ký, mã biến mất mà không có gì báo.
    """
    if note.status == NoteStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Note đã ký duyệt; không thêm được mã ICD",
        )

    try:
        record = catalog.get(payload.code.strip())
    except KeyError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy mã ICD") from error

    if record.mortality_only:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Mã này chỉ dùng để mã hóa nguyên nhân tử vong, không áp dụng cho bệnh nhân đang khám",
        )

    icd_code = session.scalar(select(IcdCode).where(IcdCode.code == record.code))
    if icd_code is None:
        icd_code = IcdCode(code=record.code, description=record.name_vi)
        session.add(icd_code)
        session.flush()

    duplicate = session.scalar(
        select(NoteIcdSuggestion).where(
            NoteIcdSuggestion.note_id == note.id, NoteIcdSuggestion.icd_code_id == icd_code.id
        )
    )
    if duplicate is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Mã này đã có trong note")

    suggestion = NoteIcdSuggestion(
        note_id=note.id,
        icd_code_id=icd_code.id,
        rank=None,
        confidence=None,
        rationale=None,
        status=IcdSuggestionStatus.ACCEPTED.value,
        retrieval_mode="manual",
        reliability="review_only",
        requires_manual_confirmation=True,
        source="clinician_added",
    )
    session.add(suggestion)
    session.flush()
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.ADD_MANUAL_ICD,
        target_type="note_icd_suggestion",
        target_id=suggestion.id,
        note_id=note.id,
        ip_address=client_ip_address(request),
    )
    session.commit()

    row = next(row for row in list_icd_suggestions(session, note.id) if row.id == suggestion.id)
    return IcdSuggestionItem.model_validate(row)


@router.post("/{note_id}/icd-suggestions/{suggestion_id}/decision", response_model=IcdSuggestionItem)
def decide_icd_suggestion(
    suggestion_id: uuid.UUID,
    payload: IcdSuggestionDecisionRequest,
    request: Request,
    user: CurrentUser,
    note: Annotated[Note, Depends(get_accessible_note)],
    session: DbSession,
) -> IcdSuggestionItem:
    """Xác nhận hoặc bỏ một mã. Đổi ý được khi note còn nháp, khoá lại sau khi ký."""
    if note.status == NoteStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Note đã ký duyệt; không đổi được quyết định ICD",
        )

    suggestion = get_note_icd_suggestion(session, note_id=note.id, suggestion_id=suggestion_id)
    if suggestion is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy gợi ý ICD của note này")

    decision = IcdSuggestionStatus(payload.decision)
    if suggestion.status != decision.value:
        suggestion.status = decision.value
        session.flush()
        append_audit_log(
            session,
            actor_user_id=user.id,
            action=(AuditAction.APPROVE_ICD if decision is IcdSuggestionStatus.ACCEPTED else AuditAction.REJECT_ICD),
            target_type="note_icd_suggestion",
            target_id=suggestion.id,
            note_id=note.id,
            ip_address=client_ip_address(request),
            changed_fields=["status"],
        )
        session.commit()

    row = next(row for row in list_icd_suggestions(session, note.id) if row.id == suggestion_id)
    return IcdSuggestionItem.model_validate(row)


# ---- Ký duyệt note (BL-055) --------------------------------------------------


@router.post("/{note_id}/sign", response_model=NoteSignoffResponse)
def sign_note(
    payload: SignNoteRequest,
    request: Request,
    user: CurrentUser,
    note: Annotated[Note, Depends(get_accessible_note)],
    session: DbSession,
) -> NoteSignoffResponse:
    """Chốt HITL: chuyển `draft` → `approved` và khoá note.

    KHÔNG có điều kiện nào ở đây chặn việc ký. Hộp thoại đã liệt kê đúng những
    mục còn lại và bác sĩ vẫn chọn ký, nên việc của route là ghi lại lựa chọn đó
    cho trung thực chứ không dựng thêm một cánh cửa nữa. Hai mặc định an toàn
    được áp trong CÙNG transaction ký:

      - mã ICD chưa chọn -> `rejected`; không có đường tự động chấp nhận mã
      - mục checklist còn lại -> đánh dấu đã kiểm

    Cả hai, cùng `reviewed_content`/`reviewed_icd`, được lưu vào phiên bản ký:
    không chặn nữa thì đó là dấu vết duy nhất cho biết bác sĩ đã xác nhận gì.
    """
    # Khoá dòng trước khi kiểm trạng thái. Không khoá thì hai request ký song
    # song đều qua được `status != approved` và cùng ghi chữ ký, tạo hai phiên
    # bản cùng hai dòng audit cho một lần ký duy nhất.
    #
    # `populate_existing` là BẮT BUỘC, không phải tinh chỉnh: `get_accessible_note`
    # đã nạp note này vào identity map của session, và mặc định SQLAlchemy trả lại
    # đúng object đó mà KHÔNG đọc lại thuộc tính từ dòng vừa khoá. Thiếu nó thì
    # khoá lấy được nhưng `note.status` vẫn là giá trị đọc trước khi chờ khoá —
    # tức lần ký thứ hai vẫn lọt qua, đúng thứ dòng này sinh ra để chặn.
    note = session.scalar(
        select(Note).where(Note.id == note.id).with_for_update().execution_options(populate_existing=True)
    )
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy note")
    if note.status == NoteStatus.APPROVED.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Note đã được ký duyệt")
    if not note_has_content(note):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Note rỗng, không có gì để ký",
        )

    # Mục chưa xử lý KHÔNG chặn ký. Bác sĩ đã thấy cảnh báo ở hộp thoại và vẫn
    # chọn ký, nên việc của server là ghi lại lựa chọn đó cho trung thực, không
    # phải dựng thêm một cánh cửa nữa. Mọi mục còn lại được đánh dấu đã kiểm
    # trong CÙNG transaction ký, đúng cách mã ICD chưa chọn được xử lý.
    auto_resolved = auto_acknowledge_missing_fields(session, note.id, user_id=user.id)

    default_rejected = reject_pending_icd_suggestions(session, note.id)
    ip_address = client_ip_address(request)
    for suggestion in default_rejected:
        append_audit_log(
            session,
            actor_user_id=user.id,
            action=AuditAction.REJECT_ICD,
            target_type="note_icd_suggestion",
            target_id=suggestion.id,
            note_id=note.id,
            ip_address=ip_address,
            changed_fields=["status"],
        )

    apply_signature(note, signer_id=user.id)

    # Ký xong là hết việc của buổi khám, nên đóng luôn ca khám.
    encounter = session.get(Encounter, note.encounter_id)
    if encounter is not None and encounter.status == EncounterStatus.OPEN.value:
        encounter.status = EncounterStatus.CLOSED.value

    session.flush()
    # Đọc trước khi commit: commit làm hết object hết hạn, chạm vào sau đó là thêm một query.
    version = snapshot_note(
        session,
        note=note,
        actor_user_id=user.id,
        change_reason="Ký duyệt",
        extra={
            # Lời khai không còn chặn việc ký, nên nó phải được LƯU LẠI — nếu không
            # thì không còn dấu vết nào cho biết bác sĩ đã xác nhận điều gì.
            "attested": {
                "reviewed_content": bool(payload.reviewed_content),
                "reviewed_icd": bool(payload.reviewed_icd),
            },
            "auto_acknowledged_fields": auto_resolved,
        },
    )
    document = build_signed_note_document(
        session,
        note=note,
        signer=user,
        version_number=version.version_number,
    )
    attach_signed_document_snapshot(version, document)
    version_number = version.version_number
    append_audit_log(
        session,
        actor_user_id=user.id,
        action=AuditAction.SIGN_NOTE,
        target_type="note",
        target_id=note.id,
        note_id=note.id,
        ip_address=ip_address,
        changed_fields=["status", "signed_at", "signed_by_user_id"],
    )
    session.commit()
    session.refresh(note)
    if encounter is not None:
        session.refresh(encounter)

    return NoteSignoffResponse(
        note=NoteDetail.model_validate(note),
        banner=resolve_note_banner(
            status=note.status,
            signed_at=note.signed_at,
            signed_by_display_name=user.display_name,
        ),
        version_number=version_number,
        encounter_status=EncounterStatus(encounter.status) if encounter is not None else EncounterStatus.OPEN,
    )
