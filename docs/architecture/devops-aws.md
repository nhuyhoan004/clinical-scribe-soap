# Kiến trúc DevOps & Hạ tầng AWS — Clinical Scribe SOAP

Tài liệu này mô tả hạ tầng AWS thật đang chạy (dựng bằng Terraform trong
[deploy/terraform/](../../deploy/terraform/)) và cụm DevOps gồm Jenkins,
Prometheus, Grafana ([deploy/devops/docker-compose.yml](../../deploy/devops/docker-compose.yml)).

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

        devops -->|"22 SSH deploy · ec2-ssh-key"| app
        devops -->|"8000 scrape /metrics<br/>chỉ mở cho SG devops"| app
    end

    llm["OpenAI API"]

    user -->|"443 HTTPS"| dns
    dns --> app
    acme -->|"80 HTTP-01"| app
    dev -->|"22 SSH quản trị"| devops
    dev -->|"8080 / 9090 / 3000 UI"| devops
    dev -->|"22 SSH"| app
    gh -->|"git fetch / clone + webhook"| devops
    devops -->|"443 smoke test qua tên miền"| dns
    app -->|"443 egress"| llm
```

### Vì sao tách hai máy

Máy app chỉ có 2 GB RAM và đang chạy Postgres + backend + frontend + Caddy.
Đặt Jenkins chung máy thì mỗi lần build (`next build` đặc biệt ngốn bộ nhớ theo
đợt) sẽ tranh RAM với production và bị OOM killer giết — triệu chứng rất khó
đoán vì thường chỉ báo `Killed`. Tách máy cũng có nghĩa Jenkins sập không kéo
theo production.

### Security Group

`clinical-scribe-devops-sg` — máy DevOps:

| Port | Nguồn | Mục đích |
|---|---|---|
| 22 | `var.ssh_allowed_cidr` (hiện `0.0.0.0/0`) | SSH quản trị |
| 8080 | `0.0.0.0/0` | Jenkins Web UI + webhook từ GitHub |
| 50000 | `0.0.0.0/0` | Jenkins JNLP agent (chưa dùng) |
| 9090 | `0.0.0.0/0` | Prometheus UI |
| 3000 | `0.0.0.0/0` | Grafana UI |
| egress | tất cả | pull image, clone repo, SSH sang máy app |

`clinical-scribe-sg` — máy app:

| Port | Nguồn | Mục đích |
|---|---|---|
| 80 | `0.0.0.0/0` | **Không phục vụ web** — dành cho thử thách ACME HTTP-01 của Let's Encrypt và redirect sang HTTPS. Đóng port này là không bao giờ xin được chứng chỉ, mà thông báo lỗi không hề nhắc tới port. |
| 443 | `0.0.0.0/0` | HTTPS (TCP + UDP cho HTTP/3) |
| 22 | `var.ssh_allowed_cidr` | SSH + deploy từ Jenkins |
| 8000 | **`security_groups = [devops-sg]`** | Prometheus scrape `/metrics`. Cố ý không mở public: endpoint này không có auth. |
| egress | tất cả | pull image, gọi API LLM |

### Elastic IP

Cả hai máy đều gắn EIP. IP tự gán của EC2 đổi mỗi lần stop/start — với máy app
thì tên miền sẽ trỏ vào hư không cho tới khi sửa DNS và chờ lan truyền; với máy
DevOps thì webhook GitHub → Jenkins đứt. Từ 01/02/2024 AWS tính tiền mọi IPv4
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

## 2. Cụm DevOps chạy gì

Ba container trong `deploy/devops/docker-compose.yml`, compose project tên
`devops` → tất cả nằm trên bridge network **`devops_default`**. Chi tiết này
quan trọng: pipeline dựa vào nó để nói chuyện với Postgres tạm.

```mermaid
flowchart LR
    subgraph host["EC2 clinical-scribe-devops · Docker network devops_default"]
        jenkins["<b>devops-jenkins-1</b><br/>jenkins/jenkins:lts<br/>user: root<br/>8080, 50000<br/>vol: jenkins_home<br/>mount: ~/.ssh"]
        prom["<b>devops-prometheus-1</b><br/>prom/prometheus:latest<br/>9090<br/>vol: prometheus_data"]
        graf["<b>devops-grafana-1</b><br/>grafana/grafana:latest<br/>3000<br/>vol: grafana_data"]
        pg["<i>test-postgres</i><br/>postgres:16<br/>container tạm, tạo & xoá<br/>trong mỗi lần build"]
    end

    appbe["EC2 clinical-scribe-app<br/>backend:8000/metrics"]

    jenkins -.->|"docker run --network devops_default<br/>rồi docker rm -f"| pg
    jenkins -->|"DATABASE_URL=...@test-postgres:5432"| pg
    prom -->|"scrape /prometheus"| jenkins
    prom -->|"scrape /metrics"| appbe
    prom -->|"scrape localhost:9090"| prom
    graf -->|"datasource"| prom
```

| Service | Image | Port | Volume | Ghi chú |
|---|---|---|---|---|
| jenkins | `jenkins/jenkins:lts` | 8080, 50000 | `jenkins_home` | `user: root`; mount `~/.ssh` của host vào `/var/jenkins_home/.ssh` |
| prometheus | `prom/prometheus:latest` | 9090 | `prometheus_data` | config mount read-only từ `./prometheus/prometheus.yml` |
| grafana | `grafana/grafana:latest` | 3000 | `grafana_data` | `GF_SECURITY_ADMIN_PASSWORD=admin`, `depends_on: prometheus` |

Cả ba đều `restart: unless-stopped` nên sống lại sau khi reboot máy.

Truy cập:

```
Jenkins:    http://<DEVOPS_PUBLIC_IP>:8080
Prometheus: http://<DEVOPS_PUBLIC_IP>:9090
Grafana:    http://<DEVOPS_PUBLIC_IP>:3000   (admin / admin)
```

### Prometheus scrape những gì

`scrape_interval: 15s`, ba job trong
[deploy/devops/prometheus/prometheus.yml](../../deploy/devops/prometheus/prometheus.yml):

| Job | Target | Path | Điều kiện |
|---|---|---|---|
| `prometheus` | `localhost:9090` | `/metrics` | luôn có |
| `jenkins` | `jenkins:8080` | `/prometheus` | **cần cài plugin "Prometheus metrics" trên Jenkins**, chưa cài thì target DOWN |
| `fastapi_backend` | `<APP_PRIVATE_IP>:8000` | `/metrics` | IP **private** của máy app; đã có `Instrumentator().instrument(app).expose(app)` tại [src/main.py:90](../../src/main.py#L90) |

Target `jenkins:8080` dùng được tên service vì Prometheus và Jenkins cùng
`devops_default`. Còn backend thì phải đi qua IP private + SG rule port 8000.

> Nếu `terraform apply` tạo lại máy app, IP private sẽ đổi và phải sửa lại
> target `fastapi_backend` trong `prometheus.yml` rồi restart Prometheus.

### Grafana

Hiện chỉ dựng sẵn container, chưa provision datasource/dashboard bằng code —
phải vào UI thêm datasource Prometheus trỏ `http://prometheus:9090` (dùng tên
service, không phải `localhost`).

---

## 3. Jenkins pipeline chạy gì

Job **`clinical-scribe-soap-CI-CD`** — kiểu Pipeline script from SCM (không phải Multibranch),
`scriptPath = Jenkinsfile`, credentials `github`, branch spec `*/main`.

```mermaid
flowchart TB
    trig["<b>Trigger</b><br/>githubPush() hoặc pollSCM H/2"]
    co["<b>Declarative: Checkout SCM</b><br/>fetch + checkout branch main"]

    subgraph lt["Stage 1 · Lint and Test — luôn chạy ở mọi nhánh"]
        direction LR
        a1["<b>Dựng DB tạm</b><br/>docker rm -f (sót lại) rồi docker run<br/>--network devops_default<br/>pgvector/pgvector:pg16<br/>chờ bằng pg_isready, tối đa 30s"]
        a2["<b>Môi trường</b><br/>python3 -m venv venv<br/>pip install -r requirements.txt"]
        a3["<b>Lint</b><br/>ruff check src/ tests/<br/>ruff format --check src/ tests/"]
        a4["<b>Migrate + Test</b><br/>alembic upgrade head<br/>pytest tests/ -v --tb=short"]
        a5["<i>finally</i><br/>docker rm -f test-postgres"]
        a1 --> a2 --> a3 --> a4 --> a5
    end

    gate{"isDeployBranch()<br/>GIT_BRANCH == DEPLOY_BRANCH?"}
    skip["<b>Skip deploy</b><br/>chỉ báo kết quả CI<br/>(nhánh tính năng, nhánh cá nhân)"]

    subgraph dep["Stage 2 · Deploy to EC2"]
        direction LR
        b1["sshagent ec2-ssh-key<br/>ssh ubuntu@<APP_PUBLIC_IP>"]
        b2["cd clinical-scribe-soap<br/>git pull origin $DEPLOY_BRANCH"]
        b3["docker compose --env-file .env.prod<br/>build rồi up -d<br/>rồi caddy reload"]
        b1 --> b2 --> b3
    end

    subgraph sm["Stage 3 · Smoke Test"]
        direction LR
        c1["sleep 15"]
        c2["curl /health<br/>phải chứa env production"]
        c3["curl /api/v1/encounters<br/>phải trả HTTP 401"]
        c1 --> c2 --> c3
    end

    trig --> co
    co --> lt
    lt --> gate
    gate -->|"khớp"| dep
    gate -->|"không khớp"| skip
    dep --> sm
```

### Biến môi trường của pipeline

```groovy
APP_ENV           = 'test'
OPENAI_API_KEY    = 'test-key'                                   // test mock LLM, không gọi thật
DATABASE_URL      = 'postgresql+psycopg://clinical:clinical@test-postgres:5432/clinical_notes'
PROD_API_BASE_URL = 'https://app.example.com'
DEPLOY_BRANCH     = 'main'                                       // nhánh được phép deploy
```

### Trigger tự động

Khai báo trong `triggers { }` của Jenkinsfile — **hai lớp**:

| Trigger | Cơ chế | Độ trễ |
|---|---|---|
| `githubPush()` | GitHub gọi webhook `POST /github-webhook/` khi có push | gần như tức thì |
| `pollSCM('H/2 * * * *')` | Jenkins hỏi Git mỗi ~2 phút, chỉ build khi revision đổi | tối đa ~2 phút |

`pollSCM` là lớp dự phòng: webhook đòi GitHub gọi được vào
`http://<DEVOPS_PUBLIC_IP>:8080` — nếu chưa cấu hình webhook, hoặc IP bị chặn, thì
poll vẫn bắt được commit. `H` (hash) để Jenkins rải lịch đều thay vì mọi job
cùng chạy vào phút 0.

Cấu hình webhook phía GitHub (tuỳ chọn, để bỏ độ trễ 2 phút):

```
Repo Settings > Webhooks > Add webhook
  Payload URL:  http://<DEVOPS_PUBLIC_IP>:8080/github-webhook/     (có dấu / cuối)
  Content type: application/json
  Events:       Just the push event
```

> **Chicken-and-egg:** trigger nằm *trong* `Jenkinsfile`, nên Jenkins chỉ biết
> tới nó sau khi đã đọc file đó qua một build SCM thật. Lần đầu tiên vẫn phải
> bấm **Build Now** một lần; từ đó về sau tự động.

Đồng thời `options { disableConcurrentBuilds() }` là bắt buộc khi đã bật trigger
tự động: stage test tạo container với tên **cố định** `test-postgres`. Hai build
song song thì build thứ hai không tạo được container, và khối `finally` của build
nào xong trước sẽ `docker rm -f` mất DB của build còn lại.

### Điều kiện deploy

`DEPLOY_BRANCH = 'main'` trong `environment`, so sánh qua hàm `isDeployBranch()`
đặt cuối Jenkinsfile. Nhánh nào khác `main` thì **Deploy + Smoke Test tự skip** —
Lint and Test vẫn chạy đủ, nhưng không có nguy cơ một nhánh thử nghiệm deploy
lên production.

Hàm này đọc `env.GIT_BRANCH` (Git plugin đặt sau checkout, dạng `origin/main`)
chứ không dùng `when { branch 'main' }`, vì job là Pipeline thường nên
`env.BRANCH_NAME` là `null` và điều kiện đó không bao giờ khớp — stage sẽ âm
thầm skip kể cả khi build xanh. Hàm có `echo` in ra hai giá trị đang so sánh, để
log build nói rõ vì sao skip.

Muốn CI gác cả nhánh tính năng: chuyển job sang **Multibranch Pipeline**, khi
đó `env.BRANCH_NAME` có giá trị và `isDeployBranch()` vẫn đúng nhờ nhánh dự
phòng đã có trong hàm. Không cần sửa Jenkinsfile.

### Tại sao hostname phải là `test-postgres`, không phải `localhost`

Jenkins **chạy bên trong container**. Nếu tạo Postgres bằng `docker run -p 5432:5432`
thì port được publish ra *host EC2*, còn `localhost` bên trong container Jenkins
không có gì lắng nghe ở 5432 → `Connection refused`. Cách đúng là cho container
Postgres vào cùng network `devops_default` rồi gọi nhau bằng **tên container**.

Đồng thời `DATABASE_URL` phải được export vào shell: không có nó thì
[src/config.py:81](../../src/config.py#L81) rơi về default `@postgres:5432` và
[alembic.ini:4](../../alembic.ini#L4) cũng hardcode `@postgres:5432`, resolve
thất bại rồi rơi về loopback.

Thứ tự ưu tiên khi test chọn DB — [tests/conftest.py:62-68](../../tests/conftest.py#L62-L68):

```
TEST_DATABASE_URL  →  DATABASE_URL  →  postgresql+psycopg://clinical:clinical@test-postgres:5432/clinical_notes
```

### Vì sao DB test phải là `pgvector/pgvector:pg16`

Migration `20260820_15` chạy `CREATE EXTENSION IF NOT EXISTS vector`. Bản
`postgres:16` gốc không đóng gói pgvector, nên `alembic upgrade head` chết với:

```
psycopg.errors.FeatureNotSupported: extension "vector" is not available
```

Đây đúng là image mà `docker-compose.yml` và `docker-compose.prod.yml` dùng —
test phải chạy trên cùng loại DB với production, không phải một bản gần giống.
Image có manifest `linux/arm64` nên chạy được trên máy t4g (Graviton).

> `.github/workflows/ci.yml` từng mắc **đúng bug này** và không ai thấy, vì
> GitHub Actions bị chặn bởi billing (`The job was not started because recent
> account payments have failed`) nên chưa bao giờ chạy tới migration. Workflow đó
> đã được xoá — dự án dùng Jenkins làm CI/CD duy nhất. Job `seed-demo-users` của
> nó được chuyển thành stage cùng tên trong Jenkinsfile, gác bằng tham số
> `SEED_DEMO_USERS`. Job `deploy` (bắn sang Render) thì bỏ hẳn: production chạy
> trên EC2 và Jenkins deploy thẳng vào đó.

### Chờ DB bằng `pg_isready`, không bằng `sleep`

Đo trên chính máy devops: Postgres nhận kết nối sau **2 giây**. `sleep 10` vừa
lãng phí 8 giây mỗi build, vừa không đủ an toàn khi máy `t4g.small` đang bận —
quá 10 giây thì `alembic` đổ với `connection refused`, trông y như lỗi cấu hình
mạng và dẫn đi truy sai hướng. Vòng lặp `pg_isready` tối đa 30s, hết thời gian
thì in `docker logs` của container DB ra để biết vì sao.

### Test cần gì bên ngoài

Chỉ Postgres. LLM được mock bằng fixture `mock_llm`, không có test nào cần
Redis/Qdrant/HTTP ngoài. Các test cần Postgres sẽ **skip chứ không fail** nếu
không kết nối được, nên `alembic upgrade head` là bước thật sự chặn pipeline.

### Bẫy "Replay" — nguyên nhân build #7–#10 fail giả

Nút **Rerun / Replay** trên trang một build **không đọc lại `Jenkinsfile` từ Git**.
Nó chạy lại đúng script đã nằm trong replay editor của build gốc, chỉ checkout
code mới. Build #7→#8→#9→#10 kế thừa nhau từ #5 nên suốt 4 build đều chạy script
cũ (`-p 5432:5432`, không có `--network`), dù log ghi rõ đang checkout revision
đã chứa bản sửa.

> **Sửa Jenkinsfile thì phải bấm `Build Now` ở trang job, không bao giờ dùng Replay.**
> Log build sẽ ghi `Obtained Jenkinsfile from git ...` — nếu ghi `Replayed #N`
> thì đó là script cũ.

---

## 4. Luồng CI/CD đầu-cuối

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Lập trình viên
    participant GH as GitHub
    participant J as Jenkins<br/><DEVOPS_PUBLIC_IP> port 8080
    participant PG as test-postgres<br/>(tạm)
    participant APP as EC2 app<br/><APP_PUBLIC_IP>
    participant P as Prometheus
    participant G as Grafana

    Dev->>GH: git push
    Note over J: pollSCM H/2 phát hiện commit mới<br/>(hoặc webhook githubPush)
    J->>GH: fetch + checkout
    J->>PG: docker run --network devops_default
    J->>J: ruff check + format --check
    J->>PG: alembic upgrade head
    J->>PG: pytest tests/
    J->>PG: docker rm -f (finally)

    alt branch == DEPLOY_BRANCH
        J->>APP: ssh + git pull + compose build + up -d
        J->>APP: smoke /health có env production
        J->>APP: smoke /api/v1/encounters trả 401
    else nhánh khác
        J-->>Dev: chỉ báo kết quả CI
    end

    P->>J: scrape /prometheus (15s)
    P->>APP: scrape port 8000 /metrics (15s)
    G->>P: query dashboard
```

---

## 5. Thiết lập lại từ đầu

```bash
# 1. Hạ tầng
cd deploy/terraform
terraform init && terraform apply
terraform output devops_urls          # in ra URL Jenkins/Prometheus/Grafana

# 2. Chờ cloud-init cài Docker (~2 phút)
ssh ubuntu@<devops_public_ip> 'cloud-init status --wait'

# 3. Cụm DevOps
ssh ubuntu@<devops_public_ip>
git clone <repo-url> clinical-scribe-soap
cd clinical-scribe-soap/deploy/devops
docker compose up -d                  # project name 'devops' → network devops_default

# 4. Mật khẩu Jenkins lần đầu
docker exec devops-jenkins-1 cat /var/jenkins_home/secrets/initialAdminPassword
```

Sau đó trên Jenkins UI:

1. Cài plugin: **SSH Agent**, **Git**, **Pipeline**, **GitHub**,
   **Prometheus metrics** (job `jenkins` trong Prometheus cần plugin này mới UP).
2. Tạo credentials:
   - ID `github` — username + PAT, để clone repo.
   - ID `ec2-ssh-key` — SSH private key khớp `~/.ssh/id_ed25519` đã nạp lên AWS,
     dùng để SSH vào máy app (`<APP_PUBLIC_IP>`).
3. Tạo job Pipeline `clinical-scribe-soap-CI-CD` → *Pipeline script from SCM* → Git →
   branch `*/main` → `scriptPath = Jenkinsfile`.
4. **Bấm `Build Now` một lần** — trigger khai báo trong `Jenkinsfile` chỉ được
   Jenkins ghi nhận sau khi nó đọc file đó qua một build SCM thật.
5. Grafana: thêm datasource Prometheus `http://prometheus:9090`.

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
- **`ssh_allowed_cidr` mặc định `0.0.0.0/0`** và Jenkins/Prometheus/Grafana đều
  mở public. Grafana còn đang dùng mật khẩu `admin`. Nên giới hạn CIDR trước khi
  coi là môi trường thật.
- **Dữ liệu Postgres nằm trên EBS gốc với `delete_on_termination = true`** —
  volume `postgres_data` của Docker sống trên đĩa gốc của máy app. Thay instance
  hay `terraform destroy` là mất CSDL. Không có snapshot tự động.
- **Prometheus target backend ghi cứng IP private** — tạo lại máy app là phải
  sửa tay. Đã thêm output `app_private_ip` để có chỗ tra giá trị mới, nhưng
  `prometheus.yml` vẫn cần sửa bằng tay và Prometheus phải restart.
- **`.gitignore` nhắc `terraform.tfvars.example` nhưng file đó không tồn tại** —
  người mới clone không biết cần đặt biến nào.
- **Jenkins không mount `/var/run/docker.sock` trong compose file** nhưng pipeline
  vẫn `docker run` được, nghĩa là cấu hình trên máy thật đã lệch khỏi repo. Cần
  đồng bộ lại để dựng lại từ đầu không hỏng.
- **Job là Pipeline thường, không phải Multibranch** — nên `env.BRANCH_NAME` là
  `null`. Đó là lý do pipeline dùng `env.GIT_BRANCH` để so nhánh thay vì
  `when { branch ... }`.
