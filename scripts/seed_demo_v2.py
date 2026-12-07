"""Dựng bộ ca khám demo MỚI và dẹp ca cũ khỏi màn hình.

Vì sao có script này thay vì sửa `seed_demo.py`: bộ cũ đã bị các lần thử tay làm
loãng (bệnh nhân "Test", "Nguyễn Văn B"…), và vài bản ghi trong đó cố ý KHÔNG có
chẩn đoán — đúng để minh hoạ nhánh `needs_clarification`, nhưng khi demo thì nó
hiện thành dải đỏ và trông như lỗi.

Bản ghi ở đây đều có ĐỦ bốn phần để workflow chạy hết: chủ quan, sinh hiệu/khám
thực thể, **một câu chẩn đoán rõ ràng của bác sĩ**, và kế hoạch. Thiếu câu chẩn
đoán là pipeline dừng ở `needs_clarification` — đúng thiết kế, nhưng không demo
được đường đầy-đủ.

Bản ghi KHÔNG kèm nhãn `Bác sĩ:`/`Bệnh nhân:` — để bộ chuẩn hoá tự nhận diện người
nói, và đó cũng là một thứ đáng cho người xem thấy.

Ca khám cũ được chuyển sang `cancelled`, KHÔNG xoá: `audit_logs` là bảng chỉ-thêm
và FK của nó là RESTRICT, nên xoá ca khám đã có note là bất khả — mà cũng không nên.
Chuyển trạng thái là đủ để chúng rời khỏi danh sách việc cần làm.

    docker compose exec backend python -m scripts.seed_demo_v2
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from src.db.session import create_session_factory
from src.models.database import Encounter, EncounterStatus, Patient, User
from src.services.transcripts import create_pasted_transcript

CLINICIAN_EMAIL = "bs.an@clinic.example"

# Mỗi ca một hệ cơ quan khác nhau, để mã ICD sinh ra khác nhau rõ rệt khi demo.
HO_HAP = """Chào chị, hôm nay chị đến khám vì vấn đề gì?
Tôi ho có đờm vàng đặc bốn ngày nay, sốt về chiều, tức ngực khi ho mạnh.
Chị đo nhiệt độ ở nhà được bao nhiêu?
Cao nhất 38 độ 6, thường vào khoảng bốn giờ chiều.
Chị có khó thở khi đi lại không?
Có, leo một tầng cầu thang là phải dừng lại nghỉ.
Chị có dị ứng thuốc nào không?
Tôi dị ứng penicillin, nổi mề đay sau khi uống hồi năm ngoái.
Nhiệt độ 38.4 độ C, mạch 96 lần/phút, huyết áp 118/74 mmHg, nhịp thở 22 lần/phút, SpO2 95 phần trăm.
Nghe phổi có ran ẩm đáy phổi phải, không nghe ran rít.
Chẩn đoán viêm phổi mắc phải cộng đồng thuỳ dưới phổi phải, mức độ trung bình.
Kế hoạch: chụp X-quang ngực thẳng, công thức máu và CRP.
Dùng kháng sinh nhóm macrolid vì chị dị ứng penicillin, tuyệt đối tránh nhóm beta-lactam.
Hạ sốt khi trên 38 độ 5, uống nhiều nước. Hẹn tái khám sau ba ngày, đến ngay nếu khó thở tăng."""

TIEU_HOA = """Chào anh, anh thấy trong người thế nào?
Tôi đau âm ỉ vùng bụng trên, ngay dưới xương ức, đã năm ngày nay.
Cơn đau có liên quan tới bữa ăn không?
Có, để bụng đói là đau nhói lên, ăn xong đỡ một lúc rồi lại đầy bụng, ợ chua.
Anh có nôn ra máu hoặc đi ngoài phân đen lần nào chưa?
Chưa, tôi không thấy máu. Buồn nôn nhẹ thôi.
Anh có dùng thuốc giảm đau xương khớp dài ngày không?
Không. Hai năm trước tôi bị viêm dạ dày một lần, uống thuốc thì khỏi.
Mạch 84 lần/phút, huyết áp 122/78 mmHg, nhiệt độ 36.8 độ C.
Khám bụng: ấn vùng thượng vị anh đau nhói, các vùng khác ấn vào bình thường, không phản ứng thành bụng.
Chẩn đoán đợt cấp viêm dạ dày, nghi ngờ liên quan vi khuẩn Helicobacter pylori.
Kế hoạch: xét nghiệm hơi thở tìm H. pylori, siêu âm bụng tổng quát.
Kê thuốc ức chế bơm proton hai tuần, dặn ăn đúng bữa, tránh cà phê, rượu và đồ cay.
Hẹn tái khám sau hai tuần kèm kết quả xét nghiệm."""

# Bản ghi tim mạch viết lại cho gọn. Bản đầu tiên bị bộ neo dữ kiện từ chối với 4
# vấn đề `critical`: một `semantic_contradiction` (nhiều câu phủ định liền nhau như
# "Không có.", "không có tiếng thổi", "không có phù chân") và ba
# `occurrence_out_of_range` (LLM trích dẫn "lần xuất hiện thứ 2/3" của một cụm chỉ
# có một lần). Cả hai là hàng rào an toàn ĐÚNG — không nới chúng để demo chạy.
#
# Nên bản này: mỗi triệu chứng âm tính nói MỘT lần và nói thẳng, không lặp cụm
# "không có", và không nhắc lại nguyên văn cụm nào hai lần.
TIM_MACH = """Chào bác, hôm nay bác tới tái khám phải không?
Đúng rồi, tôi theo dõi huyết áp ở nhà mười ngày nay, thường quanh 155/95.
Bác có triệu chứng gì thêm không?
Buổi sáng tôi hơi đau đầu vùng chẩm. Ngực tôi vẫn bình thường, thở dễ, chân không sưng.
Bác đang dùng thuốc gì?
Amlodipine 5 mg mỗi tối, nhưng tuần rồi tôi quên mất ba ngày.
Huyết áp tại phòng khám 152/94 mmHg, mạch 78 lần/phút, nhiệt độ 36.7 độ C.
Khám tim nhịp đều rõ, phổi thông khí tốt hai bên.
Chẩn đoán tăng huyết áp nguyên phát chưa kiểm soát.
Kế hoạch: tăng amlodipine lên 10 mg mỗi tối, ghi huyết áp sáng và tối trong bảy ngày.
Làm creatinine máu, điện giải đồ và điện tâm đồ.
Dặn giảm muối dưới năm gam mỗi ngày, đi bộ ba mươi phút mỗi ngày. Hẹn tái khám sau một tuần."""

DA_LIEU = """Chào em, em đến khám vì gì?
Em bị nổi mẩn đỏ ngứa ở hai cẳng tay ba ngày nay, càng về đêm càng ngứa.
Trước khi nổi mẩn em có dùng gì mới không?
Em mới đổi sữa tắm, dùng hai ngày thì bắt đầu nổi.
Em có sưng môi, khó thở hay chóng mặt không?
Không, chỉ ngứa ngoài da thôi.
Em có tiền sử dị ứng gì không?
Em bị viêm mũi dị ứng theo mùa, không dị ứng thuốc.
Nhiệt độ 36.6 độ C, mạch 76 lần/phút, huyết áp 110/70 mmHg.
Khám da: nhiều sẩn đỏ ranh giới rõ ở mặt trong hai cẳng tay, không có mụn nước, không loét.
Chẩn đoán viêm da tiếp xúc dị ứng do sữa tắm mới.
Kế hoạch: ngừng ngay loại sữa tắm đó, kê kháng histamin uống và kem bôi corticoid nhẹ bảy ngày.
Dặn không chà xát mạnh, tránh nước quá nóng. Hẹn tái khám sau một tuần nếu chưa hết."""

# (mã hồ sơ, tên, giới, loại khám, ngày trước, transcript)
ROWS: list[tuple[str, str, str, str, int, str | None]] = [
    ("BN-D2-101", "Vũ Thị Hương", "female", "Khám mới", 0, HO_HAP),
    ("BN-D2-102", "Đặng Quốc Bảo", "male", "Khám mới", 0, TIEU_HOA),
    ("BN-D2-103", "Ngô Thị Kim", "female", "Tái khám", 1, TIM_MACH),
    ("BN-D2-104", "Lý Hoàng Nam", "male", "Khám mới", 0, DA_LIEU),
    # Ca chưa có bản ghi: mở ra là thấy màn ghi âm / tải tệp / dán.
    ("BN-D2-105", "Trịnh Mai Anh", "female", "Khám mới", 0, None),
]


def main() -> int:
    with create_session_factory()() as session:
        clinician = session.scalar(select(User).where(func.lower(User.email) == CLINICIAN_EMAIL))
        if clinician is None:
            print(f"Chưa có {CLINICIAN_EMAIL}. Chạy `python -m scripts.seed_users` trước.", file=sys.stderr)
            return 1

        # 1. Dẹp ca khám cũ khỏi màn hình. `cancelled` chứ không xoá — xem docstring.
        stale = session.scalars(
            select(Encounter).where(
                Encounter.clinician_id == clinician.id,
                Encounter.status == EncounterStatus.OPEN.value,
            )
        ).all()
        for encounter in stale:
            encounter.status = EncounterStatus.CANCELLED.value
        print(f"đã huỷ {len(stale)} ca khám cũ đang mở (không xoá, chỉ đổi trạng thái)")

        # 2. Dựng ca mới.
        now = datetime.now(UTC)
        for identifier, name, gender, kind, days_ago, transcript in ROWS:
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

            encounter = Encounter(
                patient_id=patient.id,
                clinician_id=clinician.id,
                occurred_at=now - timedelta(days=days_ago, minutes=30),
                encounter_type=kind,
                status=EncounterStatus.OPEN.value,
            )
            session.add(encounter)
            session.flush()

            note = "chưa có bản ghi"
            if transcript:
                saved = create_pasted_transcript(session, encounter_id=encounter.id, raw_content=transcript)
                note = f"bản ghi {len(saved.content)} ký tự, {saved.processing_status}"
            print(f"  {identifier}  {name:<16} {kind:<10} {note}")

        session.commit()

    print("\nXong. Đăng nhập bs.an@clinic.example — 5 ca mới đang mở, ca cũ đã rời danh sách.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
