# Deploy ở đâu — và vì sao gói free hay không đủ

Cloudflare Quick Tunnel (`scripts/demo_tunnel.sh`) chỉ sống trong lúc script còn
chạy, và mỗi request mất thêm **0,3–1,0 giây** khứ hồi. Được cho lúc đưa link cho
ai xem thử, không được cho một bản demo thường trực.

Tài liệu này ghi **số đo**, vì chọn nền tảng cho backend này là bài toán bị chặn bởi
bộ nhớ, không phải bởi giá.

## Ràng buộc đã đo

RSS của tiến trình backend, đo bằng `/proc/self/status` khi nạp từng phần:

| sau khi | RSS |
| --- | --- |
| python trần | 8 MB |
| + app FastAPI + SQLAlchemy | 116 MB |
| + danh mục ICD (15.843 bản ghi, SQLite FTS) | **184 MB** |
| + `import torch` | 626 MB |
| + model dense + ma trận embedding + 1 truy vấn | **1404 MB** |

Ổn định sau khi hâm nóng: **~2,0 GB** (`docker stats`).

Điểm mấu chốt: **`import torch` một mình đã +442 MB**, và cả bộ tra dense đưa tiến
trình từ 184 MB lên 1,4 GB. Không phải rò rỉ — đó là chủ ý: model và embedding được
giữ trong tiến trình vì nạp lại mỗi lần tra mất 7,6 giây mỗi truy vấn
(`src/icd/warmup.py`).

Ràng buộc khác:

| | |
| --- | --- |
| Dung lượng image | 9,03 GB trước khi ghim torch bản CPU; ~3 GB sau (xem dưới) |
| Thời gian một request | Sinh note **12–60 giây**. Nền tảng nào cắt request ở 10–30 giây là không dùng được |
| Khởi động | Lần tra ICD đầu tiên tốn ~77 giây; đã trả trước ở luồng nền, nhưng tiến trình phải sống đủ lâu |
| Đĩa | `icd10_dense.npz` 46 MB + SQLite FTS, và tệp transcript gốc là **PHI** — cần volume, không được để trong image |
| CSDL | PostgreSQL. Hiện dùng Supabase (xem `docs/evidence/BL-005.md`) |

### Image 9 GB — nguyên nhân và cách sửa

`pip install sentence-transformers` kéo wheel torch mặc định của PyPI, mà bản đó
mang theo cả runtime CUDA:

```
site-packages/nvidia   2876 MB
site-packages/torch     918 MB
site-packages/triton    652 MB
```

Máy chủ chạy CPU nên gần **3,5 GB đó không bao giờ được dùng**. `Dockerfile` giờ cài
torch từ chỉ mục CPU trước khi xử lý `requirements.txt`:

```dockerfile
RUN pip install --prefix=/install --index-url https://download.pytorch.org/whl/cpu torch
```

## Nền tảng: đối chiếu với số đo trên

| Nền tảng | RAM | Chạy được? | Ghi chú |
| --- | --- | --- | --- |
| **Render free** | 512 MB | **Không** với dense (1,4 GB) · **Có** nếu bỏ dense (184 MB) | `render.yaml` đã có sẵn; free không có persistent disk |
| **Render Standard** | 2 GB | Có | ~25 USD/tháng. `plan: standard` trong `render.yaml` |
| **Fly.io** | tuỳ máy | Có với máy 2 GB | ~10–15 USD/tháng; có volume; region Singapore |
| **Hugging Face Spaces (Docker)** | **16 GB, 2 vCPU, miễn phí** | Có | Ngủ sau 48 giờ không dùng; đĩa bền phải trả phí (nướng `icd10_dense.npz` vào image là xong); Space public mặc định — đặt private |
| **Google Cloud Run** | 512 MB–32 GB | Có | Trả theo request, có bậc miễn phí. Không có đĩa bền (dùng GCS). Cold start phải kéo cả image |
| **Vercel** | serverless | **Không** cho backend | Hobby cắt request ở 10 giây, bundle giới hạn 250 MB. **Đúng cho frontend** |
| **Railway / Koyeb free** | ~512 MB | Không với dense | Cùng lý do như Render free |

### Khuyến nghị

**Frontend → Vercel** (đã có `frontend/vercel.json`). Next.js build native, không
đụng tới ràng buộc nào ở trên. Đặt `NEXT_PUBLIC_API_BASE` trỏ vào backend.

**Backend → chọn theo việc có giữ bộ tra dense hay không:**

- **Giữ dense** (chất lượng tra ICD như hiện tại): Hugging Face Spaces nếu muốn miễn
  phí và chấp nhận việc Space ngủ; Fly.io hoặc Render Standard nếu cần thường trực.
- **Bỏ dense** (`ICD_RETRIEVER=stage_2_lexical_safety`, không cài torch): 184 MB,
  vừa mọi gói free, image còn ~400 MB. **Cái giá là chất lượng tra mã** — đo bằng
  `python -m src.icd.benchmark --stage all` trước khi quyết, đừng đoán.

**CSDL → Supabase** như hiện tại. Postgres free của Render bị xoá sau 30 ngày.

## Việc phải làm dù chọn nền tảng nào

1. **`APP_ENV=production`** — khi đó `src/config.py` từ chối khởi động nếu
   `JWT_SECRET_KEY` vẫn là giá trị dev. Đó là hàng rào, không phải cảnh báo.
2. **`CORS_ORIGINS`** = đúng origin của frontend. Đừng ghi cứng nó vào file compose
   override — xem chú thích trong `docker-compose.override.yml`.
3. **Đổi mật khẩu tài khoản demo.** `scripts/seed_users.py` từ chối dùng mật khẩu
   mặc định khi `APP_ENV=production`, nhưng phải đặt `SEED_PASSWORD` thật.
4. **Volume cho `TRANSCRIPT_UPLOAD_DIR`.** Tệp transcript gốc là PHI; để trong image
   hay trong thư mục ephemeral là mất bằng chứng đối chiếu sau mỗi lần deploy.
5. **Kiểm hai dòng log sau khi deploy** — cùng runbook với demo cục bộ:

   ```
   LLM: provider=... — GỌI ĐƯỢC
   Đã hâm nóng đường tra ICD trong ...s
   ```

   Thiếu dòng đầu là sinh SOAP sẽ trả 503; xem `docs/evidence/demo-mvp-persistence.md`
   mục 4.
