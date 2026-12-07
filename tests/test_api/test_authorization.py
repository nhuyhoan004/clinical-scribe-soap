"""AC 3 của BL-004: bác sĩ A không truy cập được ca khám của bác sĩ B."""

import uuid

import pytest

from src.api.middleware import PUBLIC_API_PATHS
from src.models.database import UserRole


@pytest.mark.asyncio
async def test_clinician_reads_own_encounter(api, user_factory, encounter_factory, auth_headers):
    doctor = user_factory()
    encounter = encounter_factory(doctor)

    response = await api.get(f"/api/v1/encounters/{encounter.id}", headers=await auth_headers(doctor))

    assert response.status_code == 200
    assert response.json()["id"] == str(encounter.id)


@pytest.mark.asyncio
async def test_clinician_gets_403_on_another_clinicians_encounter(api, user_factory, encounter_factory, auth_headers):
    doctor_a = user_factory(display_name="BS. A")
    doctor_b = user_factory(display_name="BS. B")
    encounter_of_b = encounter_factory(doctor_b)

    response = await api.get(f"/api/v1/encounters/{encounter_of_b.id}", headers=await auth_headers(doctor_a))

    assert response.status_code == 403
    # Không rò rỉ dữ liệu ca khám trong thông điệp lỗi.
    assert str(encounter_of_b.patient_id) not in response.text


@pytest.mark.asyncio
async def test_encounter_list_only_contains_own_encounters(api, user_factory, encounter_factory, auth_headers):
    doctor_a = user_factory()
    doctor_b = user_factory()
    mine = encounter_factory(doctor_a)
    theirs = encounter_factory(doctor_b)

    response = await api.get("/api/v1/encounters", headers=await auth_headers(doctor_a))

    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert str(mine.id) in ids
    assert str(theirs.id) not in ids


@pytest.mark.asyncio
async def test_admin_may_read_encounter_metadata(api, user_factory, encounter_factory, auth_headers):
    doctor = user_factory()
    admin = user_factory(role=UserRole.ADMIN)
    encounter = encounter_factory(doctor)

    response = await api.get(f"/api/v1/encounters/{encounter.id}", headers=await auth_headers(admin))

    # Theo bảng phân quyền ở docs/architecture/database_guide.md mục 4: admin
    # đọc được metadata ca khám (không phải nội dung lâm sàng).
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_unknown_encounter_is_404_not_403(api, user_factory, auth_headers):
    doctor = user_factory()

    response = await api.get(f"/api/v1/encounters/{uuid.uuid4()}", headers=await auth_headers(doctor))

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_encounter_routes_reject_requests_without_a_token(api, user_factory, encounter_factory):
    doctor = user_factory()
    encounter = encounter_factory(doctor)

    assert (await api.get("/api/v1/encounters")).status_code == 401
    assert (await api.get(f"/api/v1/encounters/{encounter.id}")).status_code == 401


def test_public_path_list_stays_minimal():
    """Hàng rào ở `AccessTokenPerimeterMiddleware` chỉ có ý nghĩa khi danh sách
    công khai được giữ ngắn. Test này buộc mọi lần nới danh sách phải sửa cả ở
    đây — tức là phải có người review nhìn thấy."""
    assert PUBLIC_API_PATHS == frozenset(
        {
            "/api/v1/auth/login",
            "/api/v1/auth/refresh",
            "/api/v1/auth/logout",
            "/api/v1/status",
        }
    )
