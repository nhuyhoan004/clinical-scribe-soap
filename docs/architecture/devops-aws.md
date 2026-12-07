# Kiến trúc DevOps & Hạ tầng AWS — Clinical Scribe SOAP

Tài liệu này mô tả hạ tầng AWS thật đang chạy (dựng bằng Terraform trong
[deploy/terraform/](../../deploy/terraform/)), cụm giám sát gồm Prometheus,
Grafana ([deploy/devops/docker-compose.yml](../../deploy/devops/docker-compose.yml)),
và CI/CD bằng GitHub Actions ([.github/workflows/](../../.github/workflows/)).

Mọi IP, port, tên container trong tài liệu lấy từ `terraform.tfstate` và
`docker inspect` trên máy thật, không phải giá trị ví dụ.

---

## 1. Tổng quan hạ tầng AWS

Hai EC2 instance tách biệt trong VPC mặc định, region `ap-southeast-1`
(Singapore), AZ `ap-southeast-1b`. Cả hai dùng họ **t4g.small** (ARM/Graviton)
— nên AMI bắt buộc là `arm64`.

```mermaid
flowchart TB
    user["Người dùng cuối"]
    dev["Lập trình viên"]
    gh["GitHub<br/>clinical-scribe-soap"]
    acme["Let's Encrypt<br/>ACME HTTP-01"]

    dns["DNS app.example.com<br/>A @ và www → <APP_PUBLIC_IP>"]

    subgraph aws["AWS · ap-southeast-1b · VPC mặc định"]
        direction TB

        subgraph sgdev["SG clinical-scribe-devops-sg"]
            devops["<b>EC2 clinical-scribe-devops</b><br/>t4g.small · 30 GB gp3<br/>EIP <DEVOPS_PUBLIC_IP><br/>private <DEVOPS_PRIVATE_IP>"]
        end

        subgraph sgapp["SG clinical-scribe-sg"]
            app["<b>EC2 clinical-scribe-app</b><br/>t4g.small · 30 GB gp3<br/>EIP <APP_PUBLIC_IP><br/>private <APP_PRIVATE_IP>"]
        end

        devops -->|"8000 scrape /metrics<br/>chỉ mở cho SG devops"| app
    end

    llm["OpenAI API"]

    user -->|"443 HTTPS"| dns
    dns --> app
    acme -->|"80 HTTP-01"| app
    dev -->|"22 SSH quản trị"| devops
    dev -->|"9090 / 3000 UI"| devops
    dev -->|"22 SSH"| app
    gh -->|"Actions: 22 SSH deploy"| app
    gh -->|"Actions: 443 smoke test"| dns
    app -->|"443 egress"| llm
```

### Vì sao tách hai máy

Máy app chỉ có 2 GB RAM và đang chạy Postgres + backend + frontend + Caddy.
Prometheus/Grafana đặt chung máy thì tranh RAM với production; tách máy cũng có
nghĩa cụm giám sát sập không kéo theo production. Lint/test/build chạy trên
runner của GitHub Actions, không tốn tài nguyên của cả hai máy.

### Security Group

`clinical-scribe-devops-sg` — máy DevOps:

| Port | Nguồn | Mục đích |
|---|---|---|
| 22 | `var.ssh_allowed_cidr` (hiện `0.0.0.0/0`) | SSH quản trị |
| 9090 | `0.0.0.0/0` | Prometheus UI |
| 3000 | `0.0.0.0/0` | Grafana UI |
| egress | tất cả | pull image, clone repo |

`clinical-scribe-sg` — máy app:

| Port | Nguồn | Mục đích |
|---|---|---|
| 80 | `0.0.0.0/0` | **Không phục vụ web** — dành cho thử thách ACME HTTP-01 của Let's Encrypt và redirect sang HTTPS. Đóng port này là không bao giờ xin được chứng chỉ, mà thông báo lỗi không hề nhắc tới port. |
| 443 | `0.0.0.0/0` | HTTPS (TCP + UDP cho HTTP/3) |
| 22 | `var.ssh_allowed_cidr` | SSH + deploy từ GitHub Actions (runner không có IP cố định) |
| 8000 | **`security_groups = [devops-sg]`** | Prometheus scrape `/metrics`. Cố ý không mở public: endpoint này không có auth. |
| egress | tất cả | pull image, gọi API LLM |

### Elastic IP

Cả hai máy đều gắn EIP. IP tự gán của EC2 đổi mỗi lần stop/start — với máy app
thì tên miền sẽ trỏ vào hư không cho tới khi sửa DNS và chờ lan truyền; với máy
DevOps thì địa chỉ Prometheus/Grafana đổi. Từ 01/02/2024 AWS tính tiền mọi IPv4
công khai ($0.005/giờ) kể cả IP tự gán, nên EIP đổi lấy sự ổn định gần như miễn phí.

### Những lựa chọn hạ tầng đáng lưu ý

- **VPC mặc định** thay vì VPC riêng — VPC riêng cần thêm Internet Gateway,
  route table, NAT nếu có subnet private. Bốn tài nguyên nữa để hỏng, trong khi
  nhu cầu chỉ là một IP công khai và vài port mở.
- **AMI lấy qua SSM parameter** của Canonical, không ghi cứng `ami-xxx` — AMI id
  khác nhau theo region và đổi mỗi bản vá.
- **Khoá SSH nạp public key sẵn có**, Terraform không sinh khoá — sinh bằng
  Terraform nghĩa là private key nằm trong `terraform.tfstate` dưới dạng chữ thường.
- **IMDSv2 bắt buộc** (`http_tokens = "required"`) — với IMDSv1 thì một lỗ SSRF
  trong ứng dụng là đọc được metadata instance.
- **cloud-init chỉ cài Docker + swap 2 GB, không deploy** — deploy cần
  `.env.prod` chứa `JWT_SECRET_KEY` và khoá API thật, mà `user_data` thì đọc
  được từ metadata service và nằm luôn trong tệp state. Bí mật không đi qua đó.

---

## 2. Cụm giám sát chạy gì

Các container trong `deploy/devops/docker-compose.yml`, compose project tên
`devops` → cùng nằm trên bridge network **`devops_default`**.

```mermaid
flowchart LR
    subgraph host["EC2 clinical-scribe-devops · Docker network devops_default"]
        prom["<b>devops-prometheus-1</b><br/>prom/prometheus:latest<br/>9090<br/>vol: prometheus_data"]
        graf["<b>devops-grafana-1</b><br/>grafana/grafana:latest<br/>3000<br/>vol: grafana_data"]
    end

    appbe["EC2 clinical-scribe-app<br/>backend:8000/metrics<br/>node_exporter:9100"]

    prom -->|"scrape /metrics"| appbe
    prom -->|"scrape localhost:9090"| prom
    graf -->|"datasource"| prom
```

| Service | Image | Port | Volume | Ghi chú |
|---|---|---|---|---|
| prometheus | `prom/prometheus:latest` | 9090 | `prometheus_data` | config mount read-only từ `./prometheus/prometheus.yml` |
| grafana | `grafana/grafana:latest` | 3000 | `grafana_data` | `GF_SECURITY_ADMIN_PASSWORD=admin`, `depends_on: prometheus` |
| sonarqube + db_sonar | `sonarqube:lts`, `postgres:15` | 9000 | `sonarqube_*` | tuỳ chọn; CI hiện không gửi phân tích lên đây |

Tất cả đều `restart: unless-stopped` nên sống lại sau khi reboot máy.

Truy cập:

```
Prometheus: http://<DEVOPS_PUBLIC_IP>:9090
Grafana:    http://<DEVOPS_PUBLIC_IP>:3000   (admin / admin)
```

### Prometheus scrape những gì

`scrape_interval: 15s`, các job trong
[deploy/devops/prometheus/prometheus.yml](../../deploy/devops/prometheus/prometheus.yml):

| Job | Target | Path | Điều kiện |
|---|---|---|---|
| `prometheus` | `localhost:9090` | `/metrics` | luôn có |
| `fastapi_backend` | `<APP_PRIVATE_IP>:8000` | `/metrics` | IP **private** của máy app; đã có `Instrumentator().instrument(app).expose(app)` tại [src/main.py:90](../../src/main.py#L90) |
| `node_exporter_app` | `<APP_PRIVATE_IP>:9100` | `/metrics` | cần chạy `prom/node-exporter` trên máy app |

Backend phải đi qua IP private + SG rule port 8000/9100 (chỉ mở cho SG devops).

> Nếu `terraform apply` tạo lại máy app, IP private sẽ đổi và phải sửa lại
> target trong `prometheus.yml` rồi restart Prometheus.

### Grafana

Hiện chỉ dựng sẵn container, chưa provision datasource/dashboard bằng code —
phải vào UI thêm datasource Prometheus trỏ `http://prometheus:9090` (dùng tên
service, không phải `localhost`).

---

## 3. CI/CD bằng GitHub Actions

Hai workflow trong `.github/workflows/`:

| Workflow | Trigger | Jobs |
|---|---|---|
| [`ci.yml`](../../.github/workflows/ci.yml) | PR vào `main`, push vào `main`, chạy tay | `lint-and-test`, `frontend`, `security-scan` |
| [`deploy.yml`](../../.github/workflows/deploy.yml) | `CI` hoàn tất trên `main` (sự kiện push) và **xanh**, hoặc chạy tay | `deploy` (upload + build + smoke test) |

```mermaid
flowchart TB
    push["push / PR vào main"]

    subgraph ci["ci.yml"]
        direction LR
        lt["<b>lint-and-test</b><br/>service pgvector/pgvector:pg16<br/>ruff check + format --check<br/>docker compose config<br/>alembic upgrade head<br/>pytest → fail nếu có test skip"]
        fe["<b>frontend</b><br/>npm ci · typecheck<br/>npm test · next build"]
        sec["<b>security-scan</b><br/>trivy fs HIGH,CRITICAL<br/>(chỉ báo cáo)"]
    end

    gate{"CI xanh<br/>và là push vào main<br/>và vars.APP_HOST có giá trị?"}
    skip["Không deploy<br/>(PR, nhánh khác, CI đỏ)"]

    subgraph dep["deploy.yml · environment production"]
        direction LR
        d1["checkout đúng<br/>head_sha của CI"]
        d2["git archive HEAD | ssh<br/>tar xf - -C $APP_DIR"]
        d3["compose --env-file .env.prod<br/>build · up -d<br/>up -d --force-recreate caddy"]
        d4["smoke test<br/>/health có env production<br/>/api/v1/encounters → 401"]
        d1 --> d2 --> d3 --> d4
    end

    push --> ci --> gate
    gate -->|"có"| dep
    gate -->|"không"| skip
```

### Cấu hình cần đặt trên GitHub

*Settings → Secrets and variables → Actions:*

| Loại | Tên | Giá trị |
|---|---|---|
| Variable | `APP_HOST` | IP/hostname máy app. **Để trống thì workflow deploy tự skip.** |
| Variable | `APP_USER` | user SSH, mặc định `ubuntu` |
| Variable | `APP_DIR` | thư mục code trên máy app, mặc định `clinical-scribe-soap` |
| Variable | `PROD_API_BASE_URL` | vd. `https://app.example.com`, dùng cho smoke test |
| Secret | `SSH_PRIVATE_KEY` | private key khớp public key đã nạp lên AWS |
| Secret | `SSH_KNOWN_HOSTS` | (khuyến nghị) kết quả `ssh-keyscan -H <APP_HOST>`; thiếu thì keyscan lúc chạy |

Branch protection cho `main`: *Settings → Branches* → bật **Require status checks
to pass before merging**, chọn `lint-and-test` và `frontend`.

### Vì sao deploy bằng `git archive` thay vì `git pull` trên máy app

1. Repo private — `git pull` trên máy app cần deploy key hoặc PAT nằm plaintext
   trong `.git/config` của production. `git archive` chạy trên runner, nơi đã có
   sẵn quyền đọc repo.
2. Deploy **đúng commit vừa pass CI**: `deploy.yml` checkout
   `github.event.workflow_run.head_sha`, không phải đầu nhánh `main` lúc chạy.
3. `git archive` chỉ xuất file tracked, nên `.env.prod` và tệp riêng của máy
   chủ không bị chạm. Đổi lại: tệp đã xoá trong commit không bị xoá trên máy app.

`up -d --force-recreate caddy` chứ không `caddy reload`: Docker bind-mount một
tệp đơn lẻ ghim theo inode; `tar` thay tệp bằng inode mới nên container vẫn thấy
Caddyfile cũ. Tạo lại container là cách duy nhất để nạp bản mới (~2 giây
proxy không phục vụ; chứng chỉ nằm trong volume `caddy_data` nên không xin lại).

`concurrency: deploy-production` với `cancel-in-progress: false` đảm bảo không
bao giờ có hai deploy chạy cùng lúc và không huỷ một deploy đang chạy dở.

### Vì sao DB test phải là `pgvector/pgvector:pg16`

Migration `20260820_15` chạy `CREATE EXTENSION IF NOT EXISTS vector`. Bản
`postgres:16` gốc không đóng gói pgvector, nên `alembic upgrade head` chết với:

```
psycopg.errors.FeatureNotSupported: extension "vector" is not available
```

Đây đúng là image mà `docker-compose.yml` và `docker-compose.prod.yml` dùng —
test phải chạy trên cùng loại DB với production, không phải một bản gần giống.

`DATABASE_URL` được đặt ở cấp job: không có nó thì
[src/config.py](../../src/config.py) rơi về default `@postgres:5432` và
[alembic.ini](../../alembic.ini) cũng hardcode `@postgres:5432`.

Thứ tự ưu tiên khi test chọn DB — [tests/conftest.py](../../tests/conftest.py):

```
TEST_DATABASE_URL  →  DATABASE_URL  →  DB của docker compose
```

### Test cần gì bên ngoài

Chỉ Postgres. LLM được mock bằng fixture `mock_llm`, không có test nào cần
Redis/Qdrant/HTTP ngoài. Các test cần Postgres sẽ **skip chứ không fail** nếu
không kết nối được — vì vậy `ci.yml` có bước đọc `pytest-report.xml` và làm đỏ
job nếu có bất kỳ test nào bị skip.

---

## 4. Luồng CI/CD đầu-cuối

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Lập trình viên
    participant GH as GitHub
    participant R as Runner GitHub Actions
    participant APP as EC2 app<br/><APP_PUBLIC_IP>
    participant P as Prometheus
    participant G as Grafana

    Dev->>GH: git push / mở PR
    GH->>R: ci.yml
    R->>R: ruff + alembic + pytest (service pgvector)
    R->>R: frontend typecheck + test + build
    R->>R: trivy scan

    alt push vào main và CI xanh
        GH->>R: deploy.yml (workflow_run)
        R->>APP: ssh: git archive | tar
        R->>APP: ssh: compose build + up -d + recreate caddy
        R->>APP: smoke /health có env production
        R->>APP: smoke /api/v1/encounters trả 401
    else PR hoặc CI đỏ
        R-->>Dev: chỉ báo kết quả CI
    end

    P->>APP: scrape port 8000 /metrics (15s)
    G->>P: query dashboard
```

---

## 5. Thiết lập lại từ đầu

```bash
# 1. Hạ tầng
cd deploy/terraform
terraform init && terraform apply
terraform output devops_urls          # in ra URL Prometheus/Grafana

# 2. Chờ cloud-init cài Docker (~2 phút)
ssh ubuntu@<devops_public_ip> 'cloud-init status --wait'

# 3. Cụm giám sát
ssh ubuntu@<devops_public_ip>
git clone <repo-url> clinical-scribe-soap
cd clinical-scribe-soap/deploy/devops
docker compose up -d                  # project name 'devops' → network devops_default
```

Sau đó:

1. Trên máy app, tạo `~/clinical-scribe-soap/.env.prod` bằng
   `deploy/make-env-prod.sh` (xem [deploy/terraform/README.md](../../deploy/terraform/README.md)).
2. Trên GitHub, đặt các variable/secret ở mục 3, rồi chạy tay workflow
   **Deploy** một lần (*Actions → Deploy → Run workflow*) để kiểm tra.
3. Grafana: thêm datasource Prometheus `http://prometheus:9090`.

---

## 6. Việc còn tồn

- **Grafana chưa có dashboard as-code** — datasource và dashboard vẫn phải thêm
  tay qua UI, mất khi xoá volume `grafana_data`.
- **Không có alerting** — Prometheus chưa có `rule_files`, chưa có Alertmanager.
- **Không có remote backend cho Terraform state** — đây là rủi ro lớn nhất.
  `terraform.tfstate` chỉ tồn tại trên một máy cá nhân và bị gitignore (đúng).
  Mất máy đó là mất bản đồ hạ tầng: `terraform apply` từ máy khác sẽ thấy state
  rỗng và định tạo lại toàn bộ, hoặc bỏ rơi tài nguyên đang chạy mà không ai xoá
  được bằng Terraform nữa. Nên chuyển sang backend S3 (+ khoá) trước khi có
  người thứ hai chạy `apply`.
- **`ssh_allowed_cidr` mặc định `0.0.0.0/0`** và Prometheus/Grafana đều
  mở public. Deploy từ GitHub Actions cần SSH từ IP runner (không cố định), nên
  muốn siết port 22 thì phải dùng self-hosted runner hoặc giới hạn theo dải IP
  của GitHub. Grafana còn đang dùng mật khẩu `admin`. Nên giới hạn CIDR trước khi
  coi là môi trường thật.
- **Dữ liệu Postgres nằm trên EBS gốc với `delete_on_termination = true`** —
  volume `postgres_data` của Docker sống trên đĩa gốc của máy app. Thay instance
  hay `terraform destroy` là mất CSDL. Không có snapshot tự động.
- **Prometheus target backend ghi cứng IP private** — tạo lại máy app là phải
  sửa tay. Đã thêm output `app_private_ip` để có chỗ tra giá trị mới, nhưng
  `prometheus.yml` vẫn cần sửa bằng tay và Prometheus phải restart.
- **`.gitignore` nhắc `terraform.tfvars.example` nhưng file đó không tồn tại** —
  người mới clone không biết cần đặt biến nào.
