"""Dựng bộ dữ liệu demo MVP: bệnh nhân, ca khám và bản ghi hội thoại.

Chạy sau `scripts/seed_users.py`. Mỗi ca khám dựng sẵn ở một trạng thái khác nhau
để buổi demo đi được trọn đường mà không phải chờ:

    1. "Chưa có bản ghi"  — mở ra là thấy màn hình ghi âm / tải tệp / dán.
    2. "Có bản ghi"       — bấm một cái là chạy trợ lý sinh SOAP + ICD ngay.
    3. "Có bản ghi khác"  — bệnh cảnh tiêu hoá, để kiểm tra SOAP theo từng ca.
    4. "Có bản ghi khác"  — bệnh cảnh tăng huyết áp, để kiểm tra SOAP theo từng ca.

Hội thoại được viết đủ dữ kiện cho workflow chạy hết: có chủ quan, sinh hiệu,
khám thực thể, CHẨN ĐOÁN và kế hoạch. Thiếu chẩn đoán thì workflow dừng ở
`needs_clarification` và không soạn SOAP — đúng thiết kế, nhưng khi đó demo không
đi hết được đường.

An toàn khi chạy lại: nhận diện theo `patient_identifier` và `encounter_type` nên
lần chạy thứ hai không nhân đôi dữ liệu.

    docker compose exec backend python -m scripts.seed_demo
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from src.db.session import create_session_factory
from src.models.database import Encounter, EncounterStatus, Patient, User
from src.services.transcripts import create_pasted_transcript

CLINICIAN_EMAIL = "bs.an@clinic.example"

# Bản ghi KHÔNG có nhãn "Bác sĩ:"/"Bệnh nhân:" — đúng như bản ghi thật do đọc chính
# tả hay dán từ nơi khác. Bộ chuẩn hoá tự nhận diện người nói (BL-014 mở rộng), và
# đó cũng là một thứ đáng cho người xem thấy trong buổi demo.
TRANSCRIPT_DA_DAY = """Chào chị, hôm nay chị thấy trong người thế nào?
Mấy hôm nay tôi đau âm ỉ vùng bụng trên, ngay dưới xương ức, đau khoảng 4 ngày rồi.
Cơn đau có liên quan tới bữa ăn không?
Có, cứ đói quá hoặc vừa ăn xong là đau nhói lên, kèm ợ chua và đầy bụng.
Chị có buồn nôn hay nôn ra máu lần nào chưa?
Buồn nôn nhẹ thôi, chưa nôn lần nào.
Chị có đang dùng thuốc giảm đau hay thuốc khớp gì dài ngày không?
Không, tôi không dùng thuốc khớp. Khoảng 1 năm trước tôi bị viêm dạ dày một lần, uống thuốc xong thì khỏi.
Mạch 88 lần/phút, huyết áp 120/75, nhiệt độ 36.8 độ C.
Tôi khám bụng: ấn vùng thượng vị chị thấy đau nhói, các vùng khác ấn vào bình thường.
Vâng, đúng chỗ đó đau.
Nhiều khả năng là đợt cấp của viêm dạ dày, liên quan tới ăn uống thất thường.
Kế hoạch: xét nghiệm tìm vi khuẩn H. pylori qua hơi thở, siêu âm bụng tổng quát.
Kê thuốc giảm tiết acid, dặn ăn đúng bữa, tránh cà phê và đồ cay. Hẹn tái khám sau 2 tuần."""

TRANSCRIPT_HO_SOT = """Chào anh, anh đến khám vì vấn đề gì?
Tôi ho có đờm vàng 5 ngày nay, sốt về chiều, tức ngực nhẹ khi ho.
Anh đo nhiệt độ ở nhà được bao nhiêu?
38 độ 5, thường sốt vào buổi chiều.
Anh có khó thở khi đi lại không?
Có, leo cầu thang thì thấy hụt hơi hơn bình thường.
Anh có dị ứng thuốc gì không?
Tôi dị ứng penicillin, hồi nhỏ có bị hen nhưng nhiều năm nay không lên cơn.
Huyết áp 130/85, mạch 92 lần/phút, nhịp thở 20 lần/phút, SpO2 96 phần trăm.
Nghe phổi có ran ẩm đáy phổi phải, không nghe ran rít.
Chẩn đoán viêm phổi mắc phải cộng đồng thuỳ dưới phổi phải, mức độ nhẹ.
Kế hoạch: chụp X-quang ngực thẳng, công thức máu, CRP.
Dùng kháng sinh nhóm macrolid vì anh dị ứng penicillin, tránh nhóm beta-lactam.
Hạ sốt khi trên 38 độ 5, hẹn tái khám sau 3 ngày hoặc đến ngay nếu khó thở tăng."""

TRANSCRIPT_TANG_HUYET_AP = """Chào cô, hôm nay cô tới tái khám vì gì?
Tôi theo dõi huyết áp ở nhà một tuần nay, thường khoảng 150 trên 95, đôi lúc đau đầu nhẹ buổi sáng.
Cô có đau ngực, khó thở, nhìn mờ hoặc yếu liệt tay chân không?
Không có các triệu chứng đó. Tôi vẫn đi bộ được bình thường.
Cô đang dùng thuốc gì đều đặn?
Tôi đang uống amlodipine 5 mg mỗi tối, nhưng tuần trước quên thuốc hai ngày. Tôi không dị ứng thuốc.
Huyết áp tại phòng khám 148/92 mmHg, mạch 76 lần/phút, nhiệt độ 36.7 độ C.
Khám tim đều, không có phù chân, phổi thông khí tốt.
Đánh giá: tăng huyết áp chưa kiểm soát, có thể liên quan việc dùng thuốc chưa đều.
Kế hoạch: tiếp tục amlodipine 5 mg mỗi tối, ghi huyết áp sáng và tối trong 7 ngày, giảm muối.
Làm creatinine máu, điện giải đồ và tổng phân tích nước tiểu. Hẹn tái khám sau 1 tuần, đến ngay nếu đau ngực hoặc yếu liệt."""

# (mã hồ sơ, họ tên, giới, loại khám, số ngày trước, trạng thái, bản ghi)
DEMO_ROWS: list[tuple[str, str, str, str, int, EncounterStatus, str | None]] = [
    ("BN-MVP-001", "Lê Thu Hà", "female", "Khám mới", 0, EncounterStatus.OPEN, None),
    ("BN-MVP-002", "Trần Văn Dũng", "male", "Khám mới", 0, EncounterStatus.OPEN, TRANSCRIPT_HO_SOT),
    ("BN-MVP-003", "Phạm Thị Lan", "female", "Khám mới", 0, EncounterStatus.OPEN, TRANSCRIPT_DA_DAY),
    ("BN-MVP-004", "Nguyễn Minh Anh", "female", "Tái khám", 0, EncounterStatus.OPEN, TRANSCRIPT_TANG_HUYET_AP),
]


def main() -> int:
    with create_session_factory()() as session:
        clinician = session.scalar(select(User).where(func.lower(User.email) == CLINICIAN_EMAIL))
        if clinician is None:
            print(
                f"Chưa có tài khoản {CLINICIAN_EMAIL}. Chạy `python -m scripts.seed_users` trước.",
                file=sys.stderr,
            )
            return 1

        now = datetime.now(UTC)
        for index, (identifier, name, gender, encounter_type, days_ago, status, transcript) in enumerate(DEMO_ROWS):
            patient = session.scalar(select(Patient).where(Patient.patient_identifier == identifier))
            if patient is None:
                patient = Patient(
                    patient_identifier=identifier,
                    legal_name=name,
                    gender=gender,
                    created_by_user_id=clinician.id,
                )
                session.add(patient)
                session.flush()
                print(f"tạo bệnh nhân  {identifier:<14} {name}")
            else:
                print(f"đã có bệnh nhân {identifier:<13} {name}")

            existing = session.scalar(
                select(Encounter).where(
                    Encounter.patient_id == patient.id,
                    Encounter.encounter_type == encounter_type,
                    Encounter.clinician_id == clinician.id,
                )
            )
            if existing is not None:
                print(f"  bỏ qua ca khám ({encounter_type}) — đã có")
                continue

            encounter = Encounter(
                patient_id=patient.id,
                clinician_id=clinician.id,
                # Lệch vài phút để danh sách ca khám có thứ tự ổn định nhưng tất
                # cả vẫn là ca của buổi demo hiện tại.
                occurred_at=now - timedelta(days=days_ago, minutes=index * 5),
                encounter_type=encounter_type,
                status=status.value,
            )
            session.add(encounter)
            session.flush()
            print(f"  tạo ca khám  {encounter_type:<12} {status.value}")

            if transcript:
                # Đi qua đúng service của BL-011: cùng đường chuẩn hoá, cùng bước tự
                # nhận diện người nói như khi bác sĩ dán tay trên giao diện.
                saved = create_pasted_transcript(session, encounter_id=encounter.id, raw_content=transcript)
                print(f"    + bản ghi {len(saved.content)} ký tự, trạng thái {saved.processing_status}")

        session.commit()

    print("\nXong. Đăng nhập bằng bs.an@clinic.example để xem.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
