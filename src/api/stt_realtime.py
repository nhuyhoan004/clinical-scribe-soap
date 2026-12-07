"""Authenticated Gemini Live session provisioning for realtime STT preview."""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from src.api.deps import DbSession, require_roles
from src.config import get_settings
from src.models.database import Encounter, User, UserRole
from src.stt.realtime.gemini_live import (
    VERBATIM_MODE,
    GeminiLiveTokenError,
    GeminiLiveTokenIssuer,
    get_live_token_issuer,
)
from src.stt.realtime.vocabulary import build_medical_vocabulary

logger = logging.getLogger(__name__)
router = APIRouter(tags=["stt-realtime"])
Clinician = Annotated[User, Depends(require_roles(UserRole.CLINICIAN))]


class RealtimeSessionRequest(BaseModel):
    encounter_id: uuid.UUID | None = None
    encounter_type: str = Field(default="", max_length=100)
    medical_hints: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("encounter_type")
    @classmethod
    def trim_encounter_type(cls, value: str) -> str:
        return value.strip()


class RealtimeSessionResponse(BaseModel):
    token: str
    expires_at: str
    model: str
    websocket_url: str
    audio_mime_type: Literal["audio/pcm;rate=16000"] = "audio/pcm;rate=16000"
    language_codes: list[str]
    mode: Literal["VERBATIM"] = "VERBATIM"
    custom_vocabulary: list[str]
    rotate_after_seconds: int


@router.post("/stt/realtime/session", response_model=RealtimeSessionResponse)
async def create_realtime_session(
    payload: RealtimeSessionRequest,
    user: Clinician,
    session: DbSession,
    issuer: Annotated[GeminiLiveTokenIssuer, Depends(get_live_token_issuer)],
) -> RealtimeSessionResponse:
    """Mint a one-use token; the browser streams audio directly to Gemini."""

    settings = get_settings()
    if not settings.stt_realtime_enabled:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Phiên âm trực tiếp đang tắt")

    encounter_type = payload.encounter_type
    if payload.encounter_id is not None:
        encounter = session.get(Encounter, payload.encounter_id)
        if encounter is None or encounter.deleted_at is not None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy ca khám")
        if encounter.clinician_id != user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Ca khám này thuộc về bác sĩ khác")
        # Database-owned metadata wins over an arbitrary browser hint.
        encounter_type = encounter.encounter_type

    vocabulary = build_medical_vocabulary(
        encounter_type=encounter_type,
        hints=payload.medical_hints,
        path=settings.stt_realtime_vocabulary_path,
        max_terms=settings.stt_realtime_max_vocabulary_terms,
    )
    try:
        issued = await issuer.issue(vocabulary=vocabulary)
    except GeminiLiveTokenError as error:
        logger.warning("Gemini Live token provisioning failed: %s", error.code)
        detail = {
            "provider_not_configured": "Chưa cấu hình Gemini cho phiên âm trực tiếp",
            "provider_timeout": "Gemini Live phản hồi quá chậm",
            "provider_rate_limited": "Gemini Live đang giới hạn lượt kết nối",
            "provider_ip_restricted": "Gemini từ chối IP ra mạng hiện tại của máy chủ",
            "provider_auth_failed": "Gemini từ chối thông tin xác thực của máy chủ",
        }.get(error.code, "Không tạo được phiên Gemini Live")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail) from error

    model = settings.stt_realtime_model.strip()
    qualified_model = model if model.startswith("models/") else f"models/{model}"
    logger.info("Gemini Live session provisioned with %d vocabulary terms", len(vocabulary))
    return RealtimeSessionResponse(
        token=issued.token,
        expires_at=issued.expires_at.isoformat(),
        model=qualified_model,
        websocket_url=settings.stt_realtime_websocket_url,
        language_codes=[settings.stt_realtime_language],
        mode=VERBATIM_MODE,
        custom_vocabulary=list(vocabulary),
        rotate_after_seconds=settings.stt_realtime_rotate_seconds,
    )
