"""Tạo tài khoản demo và dữ liệu ca khám mẫu.

    docker compose exec backend python -m scripts.seed_users

Chạy dạng `-m` (không phải `python scripts/seed_users.py`) để thư mục gốc dự án
nằm trong sys.path và `import src...` hoạt động.

Chạy được nhiều lần. Bệnh nhân và ca khám đã có thì bỏ qua. Tài khoản demo thì
LUÔN được đặt lại mật khẩu và mở khoá — chúng là tài khoản cố định mà trang đăng
nhập ghi cứng, nên trạng thái đúng quan trọng hơn việc không ghi đè.

MẬT KHẨU LÀ CÔNG KHAI, CỐ Ý. Trang đăng nhập có hai nút "Vào demo ngay" và "Vào
demo Admin" (frontend/app/login/page.tsx) ghi cứng đúng cặp email/mật khẩu dưới
đây, nên chúng phải khớp. Không có biến `SEED_PASSWORD` nữa: giấu một giá trị đã
nằm trong bundle JavaScript gửi tới trình duyệt là công sức vô nghĩa, và cơ chế
đó chỉ khiến hai nút kia im lặng không hoạt động trên production.

HỆ QUẢ: bất kỳ ai mở được trang đăng nhập đều vào được với quyền bác sĩ VÀ quyền
admin. Chỉ chạy script này khi CSDL không chứa dữ liệu bệnh nhân thật.
"""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select

from src.db.session import create_session_factory
from src.models.database import (
    Encounter,
    Patient,
    Transcript,
    User,
    UserRole,
)
from src.services.security import hash_password

# Phải khớp DEMO_CLINICIAN / DEMO_ADMIN trong frontend/app/login/page.tsx.
DEMO_PASSWORD = "demo-doi-mat-khau-ngay"

DEMO_USERS = [
    ("bs.an@clinic.example", "BS. Nguyễn An", UserRole.CLINICIAN),
    ("bs.binh@clinic.example", "BS. Trần Bình", UserRole.CLINICIAN),
    ("admin@clinic.example", "Quản trị hệ thống", UserRole.ADMIN),
]

# Bệnh nhân mẫu. Tên cố ý ghi rõ "(mẫu)" để không ai nhầm với dữ liệu thật.
DEMO_PATIENTS = [
    ("BN-DEMO-001", "Lê Thị Hoa (mẫu)", date(1972, 4, 18), "female"),
    ("BN-DEMO-002", "Phạm Văn Cường (mẫu)", date(1958, 11, 2), "male"),
    ("BN-DEMO-003", "Ngô Minh Khoa (mẫu)", date(1995, 7, 25), "male"),
]

# Ca khám mẫu: (mã bệnh nhân, loại khám, số ngày trước, trạng thái, transcript).
#
# Transcript là hội thoại bác sĩ–bệnh nhân dạng thô, đúng thứ mà luồng sinh SOAP
# nhận vào. Không có nó thì ca khám mở ra trống trơn và bản demo không cho thấy
# được gì.
DEMO_ENCOUNTERS = [
    (
        "BN-DEMO-001",
        "Khám mới",
        2,
        "open",
        "Bác sĩ: Chào chị, hôm nay chị thấy thế nào?\n"
        "Bệnh nhân: Dạ em đau đầu ba ngày nay rồi, đau âm ỉ hai bên thái dương, "
        "chiều tối thì nặng hơn.\n"
        "Bác sĩ: Chị có buồn nôn hay sợ ánh sáng không?\n"
        "Bệnh nhân: Buồn nôn thì có, hôm qua nôn một lần. Ánh sáng thì em thấy "
        "hơi chói mắt.\n"
        "Bác sĩ: Chị có tiền sử cao huyết áp đúng không? Có đang uống thuốc gì?\n"
        "Bệnh nhân: Dạ có, em uống amlodipin 5mg mỗi sáng, uống đều.\n"
        "Bác sĩ: Đo huyết áp thấy 150 trên 95. Tôi cho chị làm thêm xét nghiệm "
        "máu, và theo dõi huyết áp hai lần mỗi ngày trong một tuần.",
    ),
    (
        "BN-DEMO-002",
        "Tái khám",
        9,
        "closed",
        "Bác sĩ: Lần trước tôi cho bác thuốc tiểu đường, bác uống thế nào?\n"
        "Bệnh nhân: Tôi uống metformin đủ, ngày hai viên sau ăn.\n"
        "Bác sĩ: Đường huyết lúc đói hôm nay là 7,8. Có giảm so với lần trước là "
        "9,2. Bác có tê chân tay không?\n"
        "Bệnh nhân: Có, mấy tháng nay hai bàn chân tôi tê tê, nhất là buổi đêm.\n"
        "Bác sĩ: Đó có thể là biến chứng thần kinh ngoại biên. Tôi giữ nguyên "
        "metformin, thêm khám mắt định kỳ, và hẹn bác một tháng nữa.",
    ),
    (
        "BN-DEMO-003",
        "Khám mới",
        1,
        "open",
        "Bác sĩ: Em bị ho bao lâu rồi?\n"
        "Bệnh nhân: Dạ khoảng năm ngày. Ho khan, không có đờm, ho nhiều về đêm.\n"
        "Bác sĩ: Có sốt không? Có khó thở không?\n"
        "Bệnh nhân: Sốt nhẹ hai ngày đầu, giờ hết rồi. Khó thở thì không.\n"
        "Bác sĩ: Em có hút thuốc, hay dị ứng gì không?\n"
        "Bệnh nhân: Em không hút thuốc. Nhưng em bị viêm mũi dị ứng từ nhỏ.\n"
        "Bác sĩ: Nghe phổi hai bên trong, không rale. Có thể là ho sau nhiễm "
        "virus trên nền dị ứng. Tôi cho thuốc giảm ho, nếu sau một tuần không "
        "đỡ thì em quay lại chụp phổi.",
    ),
]


def main() -> int:
    hashed = hash_password(DEMO_PASSWORD)
    factory = create_session_factory()

    with factory() as session:
        # --- Tài khoản ---
        users: dict[str, User] = {}
        for email, display_name, role in DEMO_USERS:
            existing = session.scalar(select(User).where(func.lower(User.email) == email))
            if existing is not None:
                # ĐẶT LẠI mật khẩu, không bỏ qua.
                #
                # Ba email này là tài khoản demo cố định mà trang đăng nhập ghi cứng.
                # Nếu chúng đã tồn tại từ một lần seed cũ với mật khẩu khác thì hai
                # nút demo bấm vào là 401 — đúng lỗi đã gặp: build #22 in "bỏ qua"
                # rồi bước xác minh đăng nhập đổ. Bỏ qua ở đây nghĩa là không bao
                # giờ tự sửa được.
                #
                # Mở khoá luôn: mỗi lần bấm nút thất bại đều tăng
                # `failed_login_count`, và BL-004 khoá tài khoản khi vượt ngưỡng.
                # Đặt lại mật khẩu mà để nguyên trạng khoá thì nút vẫn không vào được.
                existing.hashed_password = hashed
                existing.is_active = True
                existing.failed_login_count = 0
                existing.locked_until = None
                print(f"cập nhật user      {email:<28} (đặt lại mật khẩu, mở khoá, role={existing.role})")
                users[email] = existing
                continue
            user = User(
                email=email,
                display_name=display_name,
                hashed_password=hashed,
                role=role.value,
            )
            session.add(user)
            users[email] = user
            print(f"tạo mới user       {email:<28} role={role.value}")
        session.flush()

        # Bác sĩ đứng tên bệnh nhân và ca khám mẫu là tài khoản mà nút
        # "Vào demo ngay" đăng nhập vào — nếu không thì bấm nút xong màn hình
        # trống, vì danh sách ca khám lọc theo bác sĩ phụ trách.
        owner = users["bs.an@clinic.example"]

        # --- Bệnh nhân ---
        patients: dict[str, Patient] = {}
        for identifier, legal_name, dob, gender in DEMO_PATIENTS:
            existing = session.scalar(select(Patient).where(Patient.patient_identifier == identifier))
            if existing is not None:
                print(f"bỏ qua  patient    {identifier:<28} (đã có)")
                patients[identifier] = existing
                continue
            patient = Patient(
                patient_identifier=identifier,
                legal_name=legal_name,
                date_of_birth=dob,
                gender=gender,
                created_by_user_id=owner.id,
            )
            session.add(patient)
            patients[identifier] = patient
            print(f"tạo mới patient    {identifier:<28} {legal_name}")
        session.flush()

        # --- Ca khám + transcript ---
        now = datetime.now(UTC)
        for identifier, encounter_type, days_ago, status, transcript_text in DEMO_ENCOUNTERS:
            patient = patients[identifier]
            occurred_at = now - timedelta(days=days_ago)

            existing = session.scalar(
                select(Encounter).where(
                    Encounter.patient_id == patient.id,
                    Encounter.encounter_type == encounter_type,
                    Encounter.clinician_id == owner.id,
                )
            )
            if existing is not None:
                print(f"bỏ qua  encounter  {identifier} / {encounter_type:<14} (đã có)")
                continue

            encounter = Encounter(
                patient_id=patient.id,
                clinician_id=owner.id,
                occurred_at=occurred_at,
                encounter_type=encounter_type,
                status=status,
            )
            session.add(encounter)
            session.flush()

            session.add(
                Transcript(
                    encounter_id=encounter.id,
                    source="seed",
                    content=transcript_text,
                    language="vi",
                    processing_status="ready",
                    # Transcript gõ tay, không tách người nói từ ghi âm, nên
                    # không có gì để bác sĩ đối chiếu.
                    speaker_mapping_status="not_applicable",
                )
            )
            print(f"tạo mới encounter  {identifier} / {encounter_type:<14} status={status}, có transcript")

        session.commit()

    print(f"\nMật khẩu cho mọi tài khoản demo: {DEMO_PASSWORD}")
    print("Hai nút trên trang đăng nhập dùng bs.an@clinic.example và admin@clinic.example.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
