"""Dọn ca khám thử nghiệm khỏi CSDL demo.

Sau vài tuần phát triển, DB dev đầy ca khám tạo bằng curl và bằng các seed script
cũ ("Benh nhan cua BS An", "Kiểm tra khối liền"…). Đến buổi demo thì 4 bệnh nhân
thật của `seed_demo` lẫn giữa hai chục dòng rác, và người xem không biết nhìn đâu.

Script này xoá ca khám của những bệnh nhân có mã khớp tiền tố cho trước (mặc định
`BN-DEMO-`) cùng transcript, tệp tải lên và bản ghi âm của chúng.

BA RÀNG BUỘC ĐƯỢC TÔN TRỌNG, KHÔNG LÁCH:

1.  **Ca khám đã có note thì KHÔNG xoá.** `audit_logs.note_id` là FK ON DELETE
    RESTRICT — dấu vết kiểm toán được thiết kế để không xoá được, kể cả từ đây.
    Script bỏ qua và báo lại, không thử tắt constraint.
2.  **Mặc định là chạy thử.** Không có `--yes` thì chỉ in ra sẽ xoá gì.
3.  **Không chạy trên production.** `APP_ENV=production` là dừng ngay.

    docker compose exec backend python -m scripts.prune_test_encounters
    docker compose exec backend python -m scripts.prune_test_encounters --yes
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.db.session import create_session_factory
from src.models.database import (
    Encounter,
    Note,
    Patient,
    Recording,
    Transcript,
    TranscriptUpload,
)

DEFAULT_PREFIX = "BN-DEMO-"


def _encounters_to_prune(session: Session, prefix: str) -> tuple[list[Encounter], list[Encounter]]:
    """Trả về (xoá được, phải bỏ qua vì đã có note)."""
    rows = list(
        session.scalars(
            select(Encounter)
            .join(Patient, Patient.id == Encounter.patient_id)
            .where(Patient.patient_identifier.like(f"{prefix}%"))
            .order_by(Encounter.created_at)
        ).all()
    )
    with_note = set(
        session.scalars(select(Note.encounter_id).where(Note.encounter_id.in_([row.id for row in rows]))).all()
    )
    return (
        [row for row in rows if row.id not in with_note],
        [row for row in rows if row.id in with_note],
    )


def _delete_encounter(session: Session, encounter: Encounter) -> int:
    """Xoá một ca khám và mọi thứ trỏ vào nó. Trả về số tệp gốc đã xoá khỏi đĩa."""
    uploads = list(session.scalars(select(TranscriptUpload).where(TranscriptUpload.encounter_id == encounter.id)).all())

    # Xoá tệp trên đĩa TRƯỚC khi mất dòng metadata: `storage_uri` là chỗ duy nhất
    # biết tệp nào thuộc ca khám nào, xoá dòng trước là để lại tệp PHI mồ côi mà
    # không còn gì lần ra.
    removed_files = 0
    for upload in uploads:
        path = Path(upload.storage_uri)
        try:
            path.unlink()
            removed_files += 1
        except FileNotFoundError:
            pass  # Tệp đã không còn — vẫn xoá dòng metadata cho khớp.

    # Thứ tự bắt buộc: tệp tải lên và transcript đều RESTRICT, phải đi từ ngoài vào.
    session.execute(delete(TranscriptUpload).where(TranscriptUpload.encounter_id == encounter.id))
    session.execute(delete(Transcript).where(Transcript.encounter_id == encounter.id))
    session.execute(delete(Recording).where(Recording.encounter_id == encounter.id))
    session.delete(encounter)
    return removed_files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default=DEFAULT_PREFIX, help=f"tiền tố mã bệnh nhân (mặc định {DEFAULT_PREFIX})")
    parser.add_argument("--yes", action="store_true", help="xoá thật; không có cờ này thì chỉ chạy thử")
    args = parser.parse_args(argv)

    if get_settings().app_env == "production":
        print("Từ chối chạy trên production.", file=sys.stderr)
        return 2

    with create_session_factory()() as session:
        removable, skipped = _encounters_to_prune(session, args.prefix)

        if not removable and not skipped:
            print(f"Không có ca khám nào của bệnh nhân {args.prefix}* — không có gì phải dọn.")
            return 0

        print(f"{'Sẽ xoá' if args.yes else 'CHẠY THỬ — sẽ xoá'} {len(removable)} ca khám:")
        for encounter in removable:
            print(f"  {encounter.id}  {encounter.occurred_at:%Y-%m-%d}  {encounter.encounter_type}")

        if skipped:
            print(f"\nBỏ qua {len(skipped)} ca khám vì đã có note (audit trỏ vào, FK RESTRICT):")
            for encounter in skipped:
                print(f"  {encounter.id}  {encounter.encounter_type}")

        if not args.yes:
            print("\nChạy lại kèm --yes để xoá thật.")
            return 0

        removed_files = sum(_delete_encounter(session, encounter) for encounter in removable)
        session.commit()
        print(f"\nĐã xoá {len(removable)} ca khám và {removed_files} tệp gốc trên đĩa.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
