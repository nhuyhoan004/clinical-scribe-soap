from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator

from src.api.analytics import router as analytics_router
from src.api.audit import router as audit_router
from src.api.auth import router as auth_router
from src.api.encounters import router as encounters_router
from src.api.icd_catalog import router as icd_catalog_router
from src.api.middleware import AccessTokenPerimeterMiddleware
from src.api.notes import encounter_notes_router
from src.api.notes import router as notes_router
from src.api.patients import router as patients_router
from src.api.recordings import router as recordings_router
from src.api.routes import router
from src.api.soap import router as soap_router
from src.api.stt_realtime import router as stt_realtime_router
from src.api.transcripts import router as transcripts_router
from src.config import get_settings
from src.llm.preflight import check_llm_configuration
from src.services.stt_jobs import stt_worker_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    print(f"Starting {settings.app_name} in {settings.app_env} mode")

    # Gọi thử LLM một lần và IN kết quả. Cấu hình LLM sai mà chỉ lộ ra lúc bác sĩ
    # bấm "Sinh bản nháp" thì nó hiện thành lỗi ở chỗ chẳng liên quan — đã mất thời
    # gian thật vì đúng chuyện này. Không chặn khởi động: đăng nhập, danh sách ca
    # khám và xem bản ghi vẫn phải chạy khi trợ lý AI đang chết.
    preflight = None
    stt_worker = None
    if settings.app_env != "test":
        import asyncio

        preflight = asyncio.create_task(check_llm_configuration())
        stt_worker = asyncio.create_task(stt_worker_loop())

    yield

    # Đang chạy mà tắt thì huỷ, đừng để tiến trình treo chờ luồng nạp model.
    for task in (preflight, stt_worker):
        if task is not None:
            task.cancel()
    print("Shutting down...")


app = FastAPI(
    title="Clinical Scribe SOAP",
    description="AI Agent built with LangGraph",
    version="1.0.0",
    lifespan=lifespan,
)

settings = get_settings()

# Thứ tự quan trọng: middleware thêm SAU nằm ở vòng NGOÀI. CORS phải bọc ngoài
# hàng rào token, nếu không thì response 401 sẽ thiếu header CORS và trình
# duyệt báo "CORS error" thay vì trả 401 — frontend mất tín hiệu để tự refresh.
app.add_middleware(AccessTokenPerimeterMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins.split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Frontend đọc Retry-After để đếm ngược thời gian khoá tài khoản.
    expose_headers=["Retry-After"],
)

app.include_router(auth_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(audit_router, prefix="/api/v1")
app.include_router(encounters_router, prefix="/api/v1")
app.include_router(icd_catalog_router, prefix="/api/v1")
app.include_router(patients_router, prefix="/api/v1")
app.include_router(notes_router, prefix="/api/v1")
app.include_router(encounter_notes_router, prefix="/api/v1")
app.include_router(transcripts_router, prefix="/api/v1")
app.include_router(recordings_router, prefix="/api/v1")
app.include_router(stt_realtime_router, prefix="/api/v1")
app.include_router(soap_router, prefix="/api/v1")
app.include_router(router, prefix="/api/v1")


@app.get("/health")
async def health():
    return {"status": "ok", "env": settings.app_env}


# Expose /metrics cho Prometheus. Đặt SAU khi app đã có đủ middleware, để các
# request đi qua hàng rào token cũng được đếm.
#
# Endpoint này trả dữ liệu thu thập KHÔNG chứa PHI — chỉ số lượng request,
# latency histogram, mã trạng thái. Prometheus trên máy DevOps truy cập qua cổng
# 8000, mà cổng đó chỉ mở cho Security Group của máy DevOps (xem
# deploy/terraform/main.tf), không mở ra Internet — nên không cần auth.
Instrumentator().instrument(app).expose(app, include_in_schema=False)
