"""Immutable document contract used to export a clinician-signed note.

The PDF layer consumes only this snapshot. It must never rebuild a historical
document from mutable patient or encounter rows after sign-off.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.models.database import (
    Encounter,
    IcdCode,
    IcdSuggestionStatus,
    Note,
    NoteIcdSuggestion,
    NoteStatus,
    NoteVersion,
    Patient,
    User,
)

DOCUMENT_SCHEMA_VERSION = "1.0"
DOCUMENT_SNAPSHOT_KEY = "document_snapshot"


class _DocumentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SignedPatientDocument(_DocumentModel):
    id: uuid.UUID
    identifier: str
    legal_name: str
    date_of_birth: date | None = None
    gender: str


class SignedEncounterDocument(_DocumentModel):
    id: uuid.UUID
    encounter_type: str
    occurred_at: datetime


class SignedSOAPDocument(_DocumentModel):
    subjective: str | None = None
    objective: str | None = None
    assessment: str | None = None
    plan: str | None = None


class SignedICDCodeDocument(_DocumentModel):
    code: str
    description: str
    coding_system: str
    code_version: str | None = None


class SignedAttestationDocument(_DocumentModel):
    signer_id: uuid.UUID
    signer_display_name: str
    signed_at: datetime
    statement: Literal["Đã ký duyệt trong hệ thống"] = "Đã ký duyệt trong hệ thống"


class SignedNoteDocument(_DocumentModel):
    """Complete, versioned payload needed to reproduce a signed-note PDF."""

    schema_version: Literal["1.0"] = DOCUMENT_SCHEMA_VERSION
    note_id: uuid.UUID
    note_version_number: int = Field(ge=1)
    note_type: str
    patient: SignedPatientDocument
    encounter: SignedEncounterDocument
    soap: SignedSOAPDocument
    accepted_icd_codes: list[SignedICDCodeDocument] = Field(default_factory=list)
    attestation: SignedAttestationDocument


def build_signed_note_document(
    session: Session,
    *,
    note: Note,
    signer: User,
    version_number: int,
) -> SignedNoteDocument:
    """Capture the signed note and its mutable joins inside the sign transaction."""

    if note.status != NoteStatus.APPROVED.value or note.signed_at is None or note.signed_by_user_id is None:
        raise ValueError("Only a completely signed note can be snapshotted")
    if signer.id != note.signed_by_user_id:
        raise ValueError("Signer does not match the note attestation")

    patient = session.get(Patient, note.patient_id)
    encounter = session.get(Encounter, note.encounter_id)
    if patient is None or encounter is None:
        raise ValueError("Signed note is missing its patient or encounter")

    accepted_query = (
        select(NoteIcdSuggestion, IcdCode)
        .join(IcdCode, IcdCode.id == NoteIcdSuggestion.icd_code_id)
        .where(
            NoteIcdSuggestion.note_id == note.id,
            NoteIcdSuggestion.status == IcdSuggestionStatus.ACCEPTED.value,
        )
        .order_by(
            NoteIcdSuggestion.rank.asc().nullslast(),
            IcdCode.code,
        )
    )
    accepted_codes = [
        SignedICDCodeDocument(
            code=code.code,
            description=code.description,
            coding_system=code.coding_system,
            code_version=code.code_version,
        )
        for _suggestion, code in session.execute(accepted_query).all()
    ]

    return SignedNoteDocument(
        note_id=note.id,
        note_version_number=version_number,
        note_type=note.note_type,
        patient=SignedPatientDocument(
            id=patient.id,
            identifier=patient.patient_identifier,
            legal_name=patient.legal_name,
            date_of_birth=patient.date_of_birth,
            gender=patient.gender,
        ),
        encounter=SignedEncounterDocument(
            id=encounter.id,
            encounter_type=encounter.encounter_type,
            occurred_at=encounter.occurred_at,
        ),
        soap=SignedSOAPDocument(
            subjective=note.subjective,
            objective=note.objective,
            assessment=note.assessment,
            plan=note.plan,
        ),
        accepted_icd_codes=accepted_codes,
        attestation=SignedAttestationDocument(
            signer_id=signer.id,
            signer_display_name=signer.display_name,
            signed_at=note.signed_at,
        ),
    )


def attach_signed_document_snapshot(version: NoteVersion, document: SignedNoteDocument) -> None:
    """Attach by replacing the JSONB value so SQLAlchemy always sees the change."""

    version.content_snapshot = {
        **version.content_snapshot,
        "document_schema_version": document.schema_version,
        DOCUMENT_SNAPSHOT_KEY: document.model_dump(mode="json"),
    }


def load_signed_note_document(session: Session, note_id: uuid.UUID) -> SignedNoteDocument | None:
    """Load the newest immutable export snapshot, never reconstructing one silently."""

    versions = session.scalars(
        select(NoteVersion).where(NoteVersion.note_id == note_id).order_by(NoteVersion.version_number.desc())
    )
    for version in versions:
        raw = (version.content_snapshot or {}).get(DOCUMENT_SNAPSHOT_KEY)
        if raw is not None:
            return SignedNoteDocument.model_validate(raw)
    return None


__all__ = [
    "DOCUMENT_SCHEMA_VERSION",
    "SignedICDCodeDocument",
    "SignedNoteDocument",
    "attach_signed_document_snapshot",
    "build_signed_note_document",
    "load_signed_note_document",
]
