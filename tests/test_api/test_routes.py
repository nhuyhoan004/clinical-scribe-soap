import pytest


@pytest.mark.asyncio
async def test_health(client):
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"


@pytest.mark.asyncio
async def test_chat_requires_authentication(client):
    response = await client.post("/api/v1/chat", json={"message": ""})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_chat_rejects_empty_message_for_an_authenticated_caller(api, user_factory, auth_headers):
    # Hàng rào token chạy trước cả validation, nên phải đăng nhập thật thì mới
    # chạm tới được lỗi 422 của schema.
    headers = await auth_headers(user_factory())
    response = await api.post("/api/v1/chat", json={"message": ""}, headers=headers)
    assert response.status_code == 422  # Validation error


@pytest.mark.asyncio
async def test_agent_status(api):
    response = await api.get("/api/v1/status")
    assert response.status_code == 200
    assert response.json()["icd_dense_status"] in {"ready", "missing"}
