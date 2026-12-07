# Deploy — AWS EC2

Runbook cho bản chạy công khai. Khác `scripts/demo_tunnel.sh` — tunnel chỉ sống
trong lúc script còn chạy.

**Đang chạy: https://app.example.com**

| | |
| --- | --- |
| Máy chủ | EC2 `t4g.small` — **ARM aarch64**, 2 GB, gp3 30 GB |
| Region | `ap-southeast-1` (Singapore, gần Việt Nam nhất) |
| Địa chỉ | Elastic IP (cố định qua stop/start) |
| TLS | Caddy tự xin + tự gia hạn Let's Encrypt |
| Chi phí | **~$9,8 cho 2 tuần** — instance $7,06 + Elastic IP $1,68 + EBS $1,10 |
| Cấu hình | [`main.tf`](main.tf) · [`../../docker-compose.prod.yml`](../../docker-compose.prod.yml) · [`../Caddyfile`](../Caddyfile) |

Vì sao ARM: rẻ hơn x86 ~20%, và toàn bộ stack đã kiểm trên `linux/arm64` — image
build xanh, 427 test pass trong container aarch64, ba image nền (pgvector, caddy,
node) đều có bản arm64.

Vì sao chọn AWS chứ không phải nền tảng khác — xem
[`../../docs/deployment/deploy-options.md`](../../docs/deployment/deploy-options.md), đặc biệt
phần số đo RAM đã được đo lại (300 MB, không phải 2 GB như tài liệu cũ ghi).

---

## Thứ tự không đổi được

DNS phải trỏ đúng **TRƯỚC** khi chạy `up` lần đầu. Caddy xin chứng chỉ bằng thử
thách HTTP-01, tức Let's Encrypt gọi ngược về `http://<domain>/.well-known/...`.
DNS sai mà cứ thử là đốt hạn mức **5 lần cấp trùng mỗi tuần** cho cùng bộ domain —
hết quota đúng lúc cần thì không có cách nào ép nhanh hơn, phải chờ sang tuần.

## 1. Tạo hạ tầng

```bash
cd deploy/terraform
terraform init      # chỉ lần đầu
terraform apply
```

In ra kế hoạch **4 tài nguyên** (key pair, security group, EC2, Elastic IP) rồi hỏi.
Gõ `yes`. Sau ~1 phút:

```
public_ip = "<APP_PUBLIC_IP>"
ssh       = "ssh ubuntu@<APP_PUBLIC_IP>"
```

Đổi cấu hình mà không sửa mã — ví dụ khi build bị OOM:

```bash
terraform apply -var instance_type=t4g.medium
```

## 2. Chờ cloud-init cài Docker

```bash
ssh ubuntu@<IP> 'cloud-init status --wait'
```

Chạy tới khi in `status: done` (~2 phút). Làm bước sau khi chưa thấy dòng đó thì
mọi lệnh `docker` đều lỗi.

Trục trặc: `ssh ubuntu@<IP> 'sudo tail -50 /var/log/cloud-init-output.log'`

## 3. Trỏ DNS

Tại nhà đăng ký tên miền, mục **quản lý DNS / DNS Zone** — **không phải** trang
"Domain Forwarders", cái đó chỉ redirect HTTP và không trỏ được vào máy chủ:

| Type | Name | Value | TTL |
| --- | --- | --- | --- |
| A | `@` | `<Public IP>` | 300 |
| A | `www` | `<Public IP>` | 300 |

**Không cần** record `api.` — [`../Caddyfile`](../Caddyfile) định tuyến `/api/v1/*`
sang backend và phần còn lại sang frontend, nên trang và API dùng chung một origin.
Đó cũng là lý do không phải cấu hình CORS.

Kiểm bằng resolver ngoài, **không phải bằng trình duyệt** (trình duyệt có cache DNS
riêng). Hỏi cả nameserver của zone lẫn resolver công cộng:

```bash
dig +short A app.example.com @<nameserver-của-bạn>    # nguồn sự thật
dig +short A app.example.com @8.8.8.8            # đã lan truyền chưa
```

Chỉ chạy bước 6 khi cả hai ra đúng IP.

### Chạy thử khi chưa có domain

Chưa có domain thật thì vẫn kiểm được gần hết, không cần chờ:

```bash
LOCALTEST_PORT=3100 docker compose \
  -f docker-compose.prod.yml -f docker-compose.prod.localtest.yml \
  --env-file .env.prod up -d
# mở http://localhost:3100
```

[`docker-compose.prod.localtest.yml`](../../docker-compose.prod.localtest.yml) gỡ
Caddy ra và mở cổng frontend vào `127.0.0.1`. Ba service còn lại chạy **đúng như
production**. Chỉ TLS và redirect `www` là không kiểm được.

`LOCALTEST_PORT` đổi được vì stack dev (`docker-compose.yml`) cũng dùng 3000.

## 4. Đưa mã lên máy chủ

```bash
ssh ubuntu@<IP>
git clone <URL repo> clinical-scribe-soap && cd clinical-scribe-soap
```

Repo riêng tư hoặc cần deploy nhánh chưa merge thì đồng bộ thẳng cây làm việc, khỏi
phải đặt credential lên máy chủ:

```bash
rsync -az --exclude='.git' --exclude='node_modules/' --exclude='.next/' \
  --exclude='.venv/' --exclude='.terraform/' --exclude='*.tfstate*' \
  --exclude='__pycache__/' --exclude='data/icd10/index/' --exclude='data/icd10/raw/' \
  --exclude='.env' --exclude='.env.prod' \
  ./ ubuntu@<IP>:clinical-scribe-soap/
```

**`--exclude='.env.prod'` là bắt buộc.** Thiếu nó thì `rsync` từ máy dev sẽ đè mất
`.env.prod` trên máy chủ, mà file đó chứa `POSTGRES_PASSWORD` khớp với volume
Postgres đã khởi tạo — mất là mất luôn kết nối CSDL.

## 5. Sinh .env.prod

```bash
bash deploy/make-env-prod.sh app.example.com
```

Tự sinh `JWT_SECRET_KEY`, `POSTGRES_PASSWORD`, `AUDIT_HMAC_SECRET`, `SEED_PASSWORD`;
hỏi bạn bốn thứ chỉ bạn mới có:

| Biến | Ghi chú |
| --- | --- |
| `ACME_EMAIL` | Let's Encrypt cảnh báo chứng chỉ sắp hết hạn về đây |
| `OPENROUTER_API_KEY` | **Bắt buộc.** `config/icd_retrieval.yaml` dùng `dense.backend: openrouter` nên **mỗi** lần tra ICD đều gọi API — phụ thuộc lúc chạy, không chỉ lúc dựng index |
| `OPENAI_API_KEY` | Sinh SOAP. Bỏ trống thì SOAP trả 503 |
| `OPENAI_BASE_URL` | Bỏ trống nếu dùng thẳng `api.openai.com`. Dự án này đi qua một cổng trung gian tương thích OpenAI — **quên biến này là triệu chứng khó đoán**: khoá hợp lệ ở cổng trung gian nhưng `api.openai.com` từ chối, log chỉ hiện `KHÔNG GỌI ĐƯỢC` mà không nói vì sao |

**Chép lại mật khẩu tài khoản demo mà nó in ra — chỉ hiện một lần.**

Script tự chọn Let's Encrypt staging khi domain có hậu tố dùng chung
(`*.sslip.io`, `*.nip.io`) vì các hậu tố đó không nằm trong Public Suffix List nên
hạn mức bị chia cho cả thế giới. Domain thật thì để `ACME_CA` trống = production.

## 6. Chạy

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
```

Lần đầu ~10 phút. Chỉ Caddy mở cổng ra ngoài (80/443); postgres, backend, frontend
nói chuyện qua mạng nội bộ Compose và không reachable từ Internet.

Chứng chỉ đã cấp xong khi:

```bash
curl -sI https://app.example.com | head -1     # 200, KHÔNG cần -k
```

## 7. Dựng index ICD — MỘT LẦN

```bash
nohup docker compose -f docker-compose.prod.yml --env-file .env.prod \
  --profile icd10-indexing run --rm icd10-indexer > /tmp/icd-build.log 2>&1 &
```

`nohup ... &` chứ không chạy tiền cảnh: nó mất **vài phút tới nửa giờ**, và phiên
SSH đứt giữa chừng sẽ giết luôn job.

Gọi OpenRouter **64.391 lần** (một lần cho mỗi dense view). Chi phí ~$0,03–0,1.
Đo thực tế: lần chạy đầy đủ khoảng 30 phút; resume phần còn thiếu mất 140 giây.

Bỏ qua bước này thì đăng nhập vẫn được nhưng **gợi ý mã ICD không ra kết quả** — và
đó là thứ người dùng thử sẽ bấm thử.

Kiểm trạng thái — `active=true` mới là dùng được:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod exec -T postgres \
  psql -U clinical -d clinical_notes -c \
  "select status, active, completed_view_count, expected_view_count, left(last_error,120) from icd10_embedding_sets;"
```

Gặp `status: failed` kèm `429 ... engine is currently overloaded` là OpenRouter quá
tải nhất thời, **không phải sai cấu hình**. Chạy lại đúng lệnh trên: nó resume theo
fingerprint nên chỉ embed phần còn thiếu, không làm lại từ đầu.

## 8. Tạo tài khoản demo

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod \
  exec -T -e PYTHONPATH=/app backend python scripts/seed_users.py
```

**`PYTHONPATH=/app` là bắt buộc** — thiếu nó thì `ModuleNotFoundError: No module
named 'src'`.

Mật khẩu lấy từ `SEED_PASSWORD`; cấp cho người dùng thử qua kênh riêng, **không** commit.

## 9. Kiểm tra — từ máy khác, không phải từ máy chủ

Không dùng `-k`: nếu `curl` từ chối thì chứng chỉ có vấn đề, và đó chính là điều cần
biết.

```bash
D=app.example.com
curl -s -o /dev/null -w "%{http_code} tls=%{ssl_verify_result}\n" "https://$D/"
curl -sI "http://$D/"      | grep -i location    # -> https
curl -sI "https://www.$D/" | grep -i location    # -> apex

# Đường mà trình duyệt thật sự đi. Caddy tách theo đường dẫn: /api/v1/* sang
# backend, còn lại sang frontend. Phải là 401 kèm JSON tiếng Việt.
curl -s -w '\n-> %{http_code}\n' "https://$D/api/v1/auth/login" \
  -X POST -H 'Content-Type: application/json' \
  -d '{"email":"khong-ton-tai@x.com","password":"sai"}'
```

`/health` **không** kiểm được từ ngoài, và đó là chủ ý: Caddy chỉ đưa `/api/v1/*`
sang backend, nên `https://<domain>/health` rơi vào frontend và trả 404 — không có
nghĩa backend chết. Muốn xem thì hỏi từ trong mạng Compose:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod exec backend \
  python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health').read())"
```

Một dòng log phải kiểm:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod logs backend | grep "LLM:"
```

Phải là `— GỌI ĐƯỢC`. Nếu `KHÔNG GỌI ĐƯỢC` thì sinh SOAP trả 503 trong khi mọi thứ
khác xanh — thường là sai `OPENAI_API_KEY` hoặc thiếu `OPENAI_BASE_URL`.

> README gốc dặn grep thêm dòng `Đã hâm nóng đường tra ICD trong ...s`. **Dòng đó
> không xuất hiện.** `warm_icd_retrieval()` trong `src/icd/warmup.py` vẫn còn nhưng
> không còn ai gọi — `src/main.py` lifespan chỉ gọi `check_llm_configuration`.

---

## Vận hành

**Cập nhật mã:**

```bash
git pull      # hoặc rsync như bước 4
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
```

Migration chạy trong `CMD` của container (`alembic upgrade head`) trước khi uvicorn
khởi động, nên không có bước riêng. Các migration hiện tại đều thuần bổ sung nên an
toàn. **Khi nào có migration phá vỡ tương thích thì phải đảo thứ tự**: deploy mã
trước, migrate sau.

**Xem log:**

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod logs -f backend
```

**Sao lưu CSDL** — chứa PHI, để trong một volume Docker trên một máy ảo là không đủ:

```bash
ssh ubuntu@<IP> 'cd clinical-scribe-soap && docker compose -f docker-compose.prod.yml \
  --env-file .env.prod exec -T postgres pg_dump -U clinical clinical_notes' \
  | gzip > backup-$(date +%F).sql.gz
```

## Dọn sau demo

```bash
cd deploy/terraform && terraform destroy
```

Xoá cả EC2, EBS và Elastic IP. Bấm tay trong Console thì rất hay sót Elastic IP —
**EIP không gắn vào instance nào vẫn bị tính tiền**, và đó là khoản âm thầm phổ biến
nhất sau khi dọn một bản demo.

> `destroy` xoá luôn ổ đĩa, tức xoá cả CSDL. Sao lưu trước nếu cần giữ.

Sau `destroy` rồi `apply` lại thì **Elastic IP là địa chỉ MỚI** — phải sửa lại A
record ở nhà đăng ký.

## Đừng làm

- **`docker compose down -v`** — `-v` xoá volume, tức xoá cả CSDL, cả transcript
  (PHI), và cả chứng chỉ đã cấp. Mất chứng chỉ thì lần khởi động sau phải xin lại và
  đụng giới hạn 5 lần/tuần của Let's Encrypt. Dừng stack thì `down` không có `-v`.
- **Thêm `ports:` cho postgres hay backend** để "debug cho nhanh". Máy này có IP
  công khai; làm vậy là phơi Postgres và một API chưa qua TLS ra Internet. Cần soi
  CSDL thì `docker compose exec postgres psql`, hoặc tunnel qua SSH.
- **Hạ `APP_ENV` xuống `development`** để vượt qua lỗi khởi động. Lỗi đó chính là
  hàng rào chặn một bản production chạy bằng khoá JWT nằm trong repo.
- **Dùng `docker-compose.yml`** (không có `.prod`) trên máy chủ. File đó mở
  5432/8000/3000 ra ngoài cho tiện lúc dev.
- **Để `ACME_CA` trỏ staging** khi chạy thật. Chứng chỉ staging không được trình
  duyệt tin, ai vào cũng thấy trang cảnh báo bảo mật.
