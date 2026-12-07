"""Dọn dữ liệu lâm sàng cũ, chỉ giữ các ca demo có mã ``BN-MVP-*``.

Khác với xoá toàn bộ volume Postgres, script này giữ nguyên tài khoản, danh mục
ICD, cache và bộ 4 ca demo MVP. Mặc định chỉ in phạm vi sẽ xoá; thêm ``--yes``
mới thực hiện thay đổi. Không chạy được trên production.

    docker compose exec backend python -m scripts.clean_old_demo_data
    docker compose exec backend python -m scripts.clean_old_demo_data --yes
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import and_, delete, or_, select, text

from src.config import get_settings
from src.db.session import create_session_factory
from src.models.database import AuditLog, Encounter, Note, Patient, Recording, Transcript, TranscriptUpload

KEEP_PREFIX = "BN-MVP-"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="xoá thật; không có cờ này thì chỉ chạy thử")
    args = parser.parse_args(argv)

    if get_settings().app_env == "production":
        print("Từ chối dọn dữ liệu demo trên production.", file=sys.stderr)
        return 2

    with create_session_factory()() as session:
        patients = list(
            session.scalars(
                select(Patient).where(~Patient.patient_identifier.like(f"{KEEP_PREFIX}%")).order_by(Patient.patient_identifier)
            ).all()
        )
        patient_ids = [patient.id for patient in patients]
        encounters = list(
            session.scalars(select(Encounter).where(Encounter.patient_id.in_(patient_ids))).all()
        ) if patient_ids else []
        encounter_ids = [encounter.id for encounter in encounters]
        note_ids = list(session.scalars(select(Note.id).where(Note.encounter_id.in_(encounter_ids))).all()) if encounter_ids else []
        uploads = list(
            session.scalars(select(TranscriptUpload).where(TranscriptUpload.encounter_id.in_(encounter_ids))).all()
        ) if encounter_ids else []

        print(f"{'Sẽ xoá' if args.yes else 'CHẠY THỬ — sẽ xoá'} {len(encounters)} ca khám cũ của {len(patients)} bệnh nhân:")
        for patient in patients:
            print(f"  {patient.patient_identifier}  {patient.legal_name}")
        print(f"Kèm {len(note_ids)} note, {len(uploads)} tệp transcript và audit liên quan.")

        if not args.yes:
            print("\nChạy lại kèm --yes để xoá thật.")
            return 0
        if not patient_ids:
            return 0

        # Xoá tệp PHI trước khi mất metadata; cùng nguyên tắc với prune_test_encounters.
        for upload in uploads:
            try:
                Path(upload.storage_uri).unlink()
            except FileNotFoundError:
                pass

        # Chỉ tạm tắt trigger append-only cho đúng những audit của dữ liệu demo
        # bị xoá. Tất cả audit còn lại (gồm các ca MVP và hoạt động tài khoản) giữ nguyên.
        session.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_append_only"))
        audit_filter = or_(
            AuditLog.note_id.in_(note_ids) if note_ids else text("FALSE"),
            and_(AuditLog.target_type == "note", AuditLog.target_id.in_(note_ids)) if note_ids else text("FALSE"),
            and_(AuditLog.target_type == "encounter", AuditLog.target_id.in_(encounter_ids)),
        )
        session.execute(delete(AuditLog).where(audit_filter))
        session.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_append_only"))

        # Note phải đi trước transcript vì note giữ FK tới transcript; các bảng
        # con của note có ON DELETE CASCADE.
        session.execute(delete(Note).where(Note.encounter_id.in_(encounter_ids)))
        session.execute(delete(TranscriptUpload).where(TranscriptUpload.encounter_id.in_(encounter_ids)))
        session.execute(delete(Transcript).where(Transcript.encounter_id.in_(encounter_ids)))
        session.execute(delete(Recording).where(Recording.encounter_id.in_(encounter_ids)))
        session.execute(delete(Encounter).where(Encounter.id.in_(encounter_ids)))
        session.execute(delete(Patient).where(Patient.id.in_(patient_ids)))
        session.commit()

    print(f"\nĐã xoá dữ liệu cũ; chỉ giữ các bệnh nhân có mã {KEEP_PREFIX}*.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
