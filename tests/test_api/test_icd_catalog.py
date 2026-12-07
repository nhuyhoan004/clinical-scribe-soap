"""BL-023 — API từ điển ICD-10 (`/api/v1/icd/*`).

Dữ liệu tham chiếu, không phải PHI: bất kỳ tài khoản đã đăng nhập nào cũng đọc
được, không cần `require_roles`. Test dùng catalog giả 5 bản ghi (không phải
15,8k mã thật) qua `app.dependency_overrides[get_icd_catalog]`, đúng lý do
`get_icd_catalog` được viết thành FastAPI dependency thay vì gọi thẳng.
"""

import pytest

from src.api.icd_catalog import get_icd_catalog
from src.main import app
from tests.test_icd.test_catalog_browse import _CATALOG, _index


@pytest.fixture
def icd_catalog_override(tmp_path):
    catalog = _index(tmp_path)
    app.dependency_overrides[get_icd_catalog] = lambda: catalog
    yield catalog
    app.dependency_overrides.pop(get_icd_catalog, None)
    catalog.close()


@pytest.mark.asyncio
async def test_chapters_requires_authentication(client):
    response = await client.get("/api/v1/icd/chapters")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_chapters_lists_who_order(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/chapters", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [c["chapter_number"] for c in body] == ["I", "X"]
    assert body[0]["code_count"] == 4


@pytest.mark.asyncio
async def test_admin_can_also_read_the_catalog(api, auth_headers, user_factory, icd_catalog_override):
    """Khác `get_accessible_note`: đây không phải PHI, admin không bị chặn."""
    from src.models.database import UserRole

    headers = await auth_headers(user_factory(role=UserRole.ADMIN))
    response = await api.get("/api/v1/icd/chapters", headers=headers)
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_tree_by_chapter_returns_blocks(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/tree", params={"chapter": "I"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [b["block_code_range"] for b in body] == ["A00-A09"]


@pytest.mark.asyncio
async def test_tree_by_block_returns_group_headers_only(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/tree", params={"block": "A00-A09"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [n["code"] for n in body] == ["A00", "A01"]
    assert all(n["record_type"] == "three_character_group" for n in body)


@pytest.mark.asyncio
async def test_tree_by_group_returns_detailed_codes(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/tree", params={"group": "A00"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [n["code"] for n in body] == ["A00.0", "A00.9"]


@pytest.mark.asyncio
async def test_tree_without_any_param_is_rejected(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/tree", headers=headers)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_search_ranks_exact_phrase_first(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/search", params={"q": "benh ta"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["items"][0]["code"] == "A00"
    assert body["total"] >= 1


@pytest.mark.asyncio
async def test_search_paginates_with_limit_and_offset(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/search", params={"limit": 2, "offset": 0}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 2
    assert body["total"] == len(_CATALOG)


@pytest.mark.asyncio
async def test_code_detail_returns_full_record(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/codes/A00.0", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == "A00.0"
    assert body["chapter_number"] == "I"
    assert body["block_code_range"] == "A00-A09"


@pytest.mark.asyncio
async def test_code_detail_unknown_code_is_404(api, auth_headers, user_factory, icd_catalog_override):
    headers = await auth_headers(user_factory())
    response = await api.get("/api/v1/icd/codes/Z99.9", headers=headers)
    assert response.status_code == 404
