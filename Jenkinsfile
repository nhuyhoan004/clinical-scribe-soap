pipeline {
    agent any

    environment {
        APP_ENV = 'test'
        OPENAI_API_KEY = 'test-key'
        DATABASE_URL = 'postgresql+psycopg://clinical:clinical@test-postgres:5432/clinical_notes'

        // Nhánh duy nhất được phép deploy lên production.
        //
        // So khớp qua isDeployBranch() ở cuối tệp. Nhánh nào khác — nhánh tính
        // năng, nhánh cá nhân — thì Lint and Test vẫn chạy đủ, còn Deploy và
        // Smoke Test tự skip, kèm dòng log nói rõ đã so sánh hai giá trị nào.
        //
        // Đây là gác duy nhất chặn việc một nhánh thử nghiệm deploy lên
        // production, nên đừng đổi thành tên nhánh đang phát triển: sửa branch
        // spec của job Jenkins thay vì sửa giá trị này.
        DEPLOY_BRANCH = 'main'

        // Cac gia tri rieng cua moi truong KHONG ghi trong repo. Khai bao trong
        // Manage Jenkins > System > Global properties > Environment variables:
        //   PROD_API_BASE_URL  vd. https://app.example.com
        //   NOTIFY_EMAIL       nguoi nhan thong bao khi pipeline do / xanh lai
        //   APP_HOST           IP hoac hostname may app (SSH user ubuntu)
        //   APP_DIR            thu muc chua repo tren may app, vd. clinical-scribe-soap
    }

    triggers {
        // Build ngay khi có push, nếu đã cấu hình webhook trên GitHub:
        // Settings > Webhooks > http://<DEVOPS_PUBLIC_IP>:8080/github-webhook/
        // (content type application/json). Cần plugin GitHub — đã có sẵn.
        githubPush()

        // Dự phòng cho lúc webhook chưa cấu hình hoặc GitHub không gọi tới được:
        // hỏi Git mỗi ~2 phút, chỉ build khi revision thay đổi. `H` để Jenkins
        // rải đều trong khoảng thay vì mọi job cùng đập vào phút 0.
        pollSCM('H/2 * * * *')
    }

    options {
        // BẮT BUỘC khi đã bật trigger tự động: stage test tạo container với tên
        // CỐ ĐỊNH `test-postgres`. Hai build chạy song song thì build thứ hai
        // không tạo được container, và khối `finally` của build nào xong trước
        // sẽ `docker rm -f` mất DB của build còn lại.
        disableConcurrentBuilds()

        // Máy DevOps là t4g.small với đĩa 30 GB, và `jenkins_home` nằm trên đó.
        // Mỗi build giữ log cộng workspace; không giới hạn thì đĩa đầy dần rồi
        // Jenkins chết vì hết chỗ ghi — triệu chứng lúc đó rất khó đoán.
        buildDiscarder(logRotator(numToKeepStr: '30', artifactNumToKeepStr: '10'))

        // Không có timeout thì một `docker compose build` treo hoặc một lệnh ssh
        // đợi vô hạn sẽ giữ executor mãi. Cộng với disableConcurrentBuilds() ở
        // trên thì không build nào khác chạy được nữa — pipeline đứng im mà
        // không có gì báo lỗi.
        timeout(time: 30, unit: 'MINUTES')

        // Gắn dấu thời gian vào mỗi dòng log. Cần khi đọc lại một build đã hỏng
        // để biết bước nào chậm bất thường.
        timestamps()
    }

    stages {
        stage('Lint and Test') {
            steps {
                script {
                    // Ghi ten stage de khoi `post` biet chinh xac cho nao do (xem notifyByEmail).
                    env.CURRENT_STAGE = 'Lint and Test'
                    try {
                        // Khởi động PostgreSQL tạm thời để chạy test.
                        //
                        // Phải dùng `--network devops_default` (network của compose
                        // project trong deploy/devops) chứ KHÔNG dùng `-p 5432:5432`:
                        // Jenkins chạy bên trong container, nên publish port chỉ đưa
                        // DB ra host EC2 — `localhost:5432` bên trong Jenkins vẫn
                        // không có gì lắng nghe. Cùng network thì gọi nhau được bằng
                        // tên container.
                        //
                        // Image phải là `pgvector/pgvector:pg16`, KHÔNG phải
                        // `postgres:16`: migration 20260820_15 chạy
                        // `CREATE EXTENSION IF NOT EXISTS vector`, mà bản postgres
                        // gốc không đóng gói pgvector nên `alembic upgrade head`
                        // chết với `extension "vector" is not available`. Đây cũng
                        // đúng image mà docker-compose.yml và
                        // docker-compose.prod.yml dùng — test phải chạy trên cùng
                        // loại DB với production.
                        sh '''
                        # Xoá container còn sót từ lần chạy trước. Khối `finally` lo
                        # trường hợp thường, nhưng build bị abort cứng (Jenkins restart,
                        # hết đĩa) thì nó không kịp chạy — và lần build sau chết ngay ở
                        # đây với "name is already in use", một lỗi không liên quan gì
                        # tới code đang test.
                        docker rm -f test-postgres || true

                        docker run --name test-postgres --network devops_default -e POSTGRES_DB=clinical_notes -e POSTGRES_USER=clinical -e POSTGRES_PASSWORD=clinical -d pgvector/pgvector:pg16
                        '''

                        // Chờ DB nhận kết nối — hỏi `pg_isready` thay vì `sleep` cố định.
                        //
                        // `sleep 10` vừa quá dài lúc DB lên nhanh, vừa quá ngắn khi máy
                        // t4g.small đang bận: hết 10 giây mà Postgres chưa xong thì
                        // `alembic upgrade head` đổ với "connection refused" — trông y
                        // như lỗi cấu hình mạng, mất thời gian truy sai hướng.
                        sh '''
                        for i in $(seq 1 30); do
                            if docker exec test-postgres pg_isready -U clinical -d clinical_notes >/dev/null 2>&1; then
                                echo "Postgres san sang sau ${i}s"
                                exit 0
                            fi
                            sleep 1
                        done
                        echo "Postgres khong san sang sau 30s — log container:"
                        docker logs --tail 40 test-postgres
                        exit 1
                        '''

                        // Cài đặt dependencies và chạy kiểm thử.
                        //
                        // export DATABASE_URL là cần thiết: không có nó thì
                        // src/config.py rơi về default `@postgres:5432` và
                        // alembic.ini cũng hardcode `@postgres:5432`.
                        sh '''
                        export DATABASE_URL="postgresql+psycopg://clinical:clinical@test-postgres:5432/clinical_notes"

                        # Workspace của Jenkins được TÁI SỬ DỤNG giữa các build (venv
                        # nằm lại để khỏi cài lại dependencies), và job không bật
                        # "Clean before checkout" nên file untracked như __pycache__
                        # sống sót qua `git checkout -f`. Bytecode cũ mang tên module
                        # theo cách đặt tên trước khi có tests/*/__init__.py, đủ để
                        # pytest báo "import file mismatch" trên một cây nguồn đã đúng.
                        find . -path ./venv -prune -o -name __pycache__ -type d -print0 2>/dev/null | xargs -0 rm -rf 2>/dev/null || true
                        rm -rf .pytest_cache || true

                        python3 -m venv venv
                        . venv/bin/activate
                        pip install -r requirements.txt
                        ruff check src/ tests/
                        ruff format --check src/ tests/
                        alembic upgrade head

                        # --junitxml de Jenkins doc ket qua test co cau truc (xem muc
                        # 3 duoi day), thay vi phai doi nguoi doc scrape console.
                        pytest tests/ -v --tb=short --junitxml=pytest-report.xml
                        '''
                    } finally {
                        // Nạp kết quả test vào Jenkins. Đặt trong `finally` vì lúc test
                        // ĐỎ mới là lúc cần nó nhất — Jenkins sẽ hiện đúng test nào
                        // hỏng và biểu đồ xu hướng qua các build, thay vì buộc người
                        // đọc cuộn 800 dòng console.
                        //
                        // allowEmptyResults: pipeline có thể đỏ TRƯỚC khi pytest chạy
                        // (ruff hỏng, alembic hỏng), lúc đó không có tệp XML nào — đó
                        // là bình thường, không phải lỗi thứ hai để báo.
                        junit allowEmptyResults: true, testResults: 'pytest-report.xml'

                        // Dọn dẹp DB sau khi test xong (bất kể thành công hay thất bại)
                        sh 'docker rm -f test-postgres || true'
                    }
                }
            }
        }
        stage('Trivy Security Scan') {
            steps {
                script {
                    env.CURRENT_STAGE = 'Trivy Security Scan'
                    // Quét lỗ hổng bảo mật mức HIGH và CRITICAL trong mã nguồn và file cấu hình.
                    // --exit-code 0: Tạm thời không làm vỡ build, chỉ hiển thị báo cáo.
                    sh '''
                    if command -v trivy >/dev/null 2>&1; then
                        trivy fs . --severity HIGH,CRITICAL --exit-code 0
                    else
                        echo "Trivy chưa được cài đặt trong môi trường chạy."
                    fi
                    '''
                }
            }
        }

        stage('SonarQube Analysis') {
            steps {
                script {
                    env.CURRENT_STAGE = 'SonarQube Analysis'
                    // Yêu cầu cấu hình plugin SonarQube trên Jenkins (tạo tool 'sonar-scanner' và server 'sonarqube')
                    try {
                        def scannerHome = tool 'sonar-scanner'
                        withSonarQubeEnv('sonarqube') {
                            sh "${scannerHome}/bin/sonar-scanner -Dsonar.projectKey=clinical-scribe-soap -Dsonar.sources=src"
                        }
                    } catch (err) {
                        echo "Bỏ qua SonarQube vì plugin chưa được cấu hình đầy đủ trên Jenkins UI: ${err.message}"
                        echo "Vui lòng xem hướng dẫn cấu hình ở bước sau."
                    }
                }
            }
        }


        stage('Deploy to EC2') {
            when {
                expression { isDeployBranch() }
            }
            steps {
                script { env.CURRENT_STAGE = 'Deploy to EC2' }
                // Sử dụng SSH Agent Plugin. Cần thiết lập credential ID là 'ec2-ssh-key' trong Jenkins
                sshagent(['ec2-ssh-key']) {
                    sh '''
                    # Kết nối SSH vào máy chủ ứng dụng chính và deploy code.
                    #
                    # `--env-file .env.prod` là BẮT BUỘC, không phải tuỳ chọn:
                    # docker-compose.prod.yml khai báo 7 biến dạng `${VAR:?...}`
                    # (APP_DOMAIN, ACME_EMAIL, JWT_SECRET_KEY, OPENROUTER_API_KEY,
                    # POSTGRES_*). Thiếu cờ này thì compose đọc `.env` mặc định —
                    # không có các biến đó — và chết ngay ở bước đọc cấu hình.
                    #
                    # `up -d --force-recreate caddy` — KHÔNG dùng `caddy reload`.
                    #
                    # Docker bind-mount một TỆP ĐƠN LẺ thì ghim theo inode. `tar`
                    # (và `git`, và phần lớn editor) không ghi đè tại chỗ mà THAY THẾ
                    # tệp, tạo inode mới. Container vẫn trỏ vào inode cũ, vĩnh viễn.
                    #
                    # Đo được trên production: host md5 e7ba734a inode 548365 CÓ
                    # `handle /health`, còn container thấy md5 1c770e18 inode 524709
                    # KHÔNG có. `caddy reload --config /etc/caddy/Caddyfile` đọc đường
                    # dẫn TỪ TRONG container, tức đọc lại inode cũ — nó báo thành công
                    # vì nó thành công thật, chỉ là nạp lại y nguyên cấu hình cũ.
                    # Build #19 đỏ ở Smoke Test đúng vì lý do này.
                    #
                    # Tạo lại container là cách duy nhất để bind mount phân giải lại.
                    # Giá: ~2 giây proxy không phục vụ mỗi lần deploy. Chứng chỉ nằm
                    # trong volume caddy_data nên không phải xin lại.
                    #
                    # Sửa tận gốc hơn: bind-mount THƯ MỤC thay vì tệp đơn lẻ
                    # (./deploy:/etc/caddy/site:ro + đổi `command`), vì mount thư mục
                    # không ghim inode của tệp bên trong — lúc đó `caddy reload` mới
                    # đúng và không mất giây nào.
                    # Day cay da test sang, KHONG cho may app tu `git pull`.
                    #
                    # Ba ly do, khong phai mot:
                    #
                    # 1. Repo la private. `git pull` tren may app doi credential o do —
                    #    hoac deploy key, hoac PAT nam plaintext trong .git/config cua
                    #    production. `git archive` thi dung ngay credential `github` ma
                    #    Jenkins da co san cho buoc checkout, khong ro ri di dau.
                    #
                    # 2. Deploy DUNG commit vua pass test. `git pull origin main` co mot
                    #    khe hoi: ai push vao giua luc stage test xong va stage nay chay
                    #    thi production nhan code chua duoc test. `git archive HEAD` lay
                    #    dung cay vua chay 816 test.
                    #
                    # 3. ~/$APP_DIR tren may app khong phai git repo (duoc copy tay, khong
                    #    clone), nen `git pull` do voi `fatal: not a git repository`.
                    #
                    # `git archive` chi xuat file TRACKED, nen .env.prod va cac tep rieng
                    # cua may chu khong bi cham. Doi lai: no khong xoa tep da bi xoa
                    # trong commit — can don thi them mot buoc ro rang, dung `--delete`
                    # ngam.
                    git archive --format=tar HEAD | ssh -o StrictHostKeyChecking=no ubuntu@$APP_HOST "tar xf - -C $APP_DIR"

                    ssh -o StrictHostKeyChecking=no ubuntu@$APP_HOST "
                        cd $APP_DIR &&
                        docker compose -f docker-compose.prod.yml --env-file .env.prod build &&
                        docker compose -f docker-compose.prod.yml --env-file .env.prod up -d &&
                        docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --force-recreate caddy
                    "

                    # Xoá image mồ côi trên máy app, SAU KHI `up -d` đã xong.
                    #
                    # Mỗi lần deploy `build` lại là image cũ mang cùng tag bị bỏ tag,
                    # thành `<none>` và nằm lại. Không ai xoá thì đĩa đầy dần, và cái
                    # đỏ đầu tiên sẽ là `docker compose build` chết vì "no space left
                    # on device" ở một build không liên quan gì tới code trong nó —
                    # tức là deploy tự động dừng hoạt động mà nguyên nhân nằm ở mười
                    # lần merge trước đó, chỗ khó nghĩ tới nhất khi đang đọc log.
                    #
                    # `image prune -f` KHÔNG có `-a`: chỉ xoá image đã mất tag hoàn
                    # toàn. Với `-a` thì mọi image không có container đang chạy đều bị
                    # xoá, gồm cả các lớp base mà lần build sau cần — deploy sau đó
                    # phải tải lại toàn bộ, chậm hơn nhiều mà chẳng được gì thêm.
                    #
                    # `|| true`: dọn rác không phải điều kiện thành công của deploy.
                    # Ứng dụng mới đã chạy ở lệnh trên rồi; để prune làm đỏ cả build
                    # là báo sai trạng thái production.
                    ssh -o StrictHostKeyChecking=no ubuntu@$APP_HOST "docker image prune -f" || true
                    '''
                }
            }
        }

        stage('Smoke Test') {
            when {
                expression { isDeployBranch() }
            }
            steps {
                script { env.CURRENT_STAGE = 'Smoke Test' }
                sh '''
                # Chờ tới khi /health trả lời đúng, KHÔNG phải `sleep 15` rồi thử một lần.
                #
                # `sleep` cố định là một cá cược về thời gian khởi động, và cược đó sai
                # theo cả hai chiều. Backend chạy `alembic upgrade head` TRƯỚC uvicorn
                # (Dockerfile:100): deploy nào mang theo migration nặng thì 15 giây là
                # thiếu, cộng thêm start_period 20s của healthcheck và ~2 giây Caddy bị
                # tạo lại. Lúc đó Smoke Test đỏ trên một bản deploy HOÀN TOÀN tốt — và
                # đỏ theo kiểu tệ nhất: code đã chạy trên production rồi, chỉ có Jenkins
                # báo sai. Ngược lại, khi deploy không đổi migration thì service xanh
                # sau ~3 giây và 12 giây còn lại là ngồi đợi vô ích.
                #
                # Hỏi 30 lần, mỗi lần cách 5 giây (tối đa 150s), thoát ngay khi đạt.
                for i in $(seq 1 30); do
                    if curl -fsS --max-time 10 "$PROD_API_BASE_URL/health" | grep -q '"env":"production"'; then
                        echo "Health xanh sau ~$((i * 5))s"
                        break
                    fi
                    if [ "$i" = 30 ]; then
                        echo "Health khong xanh sau 150s. Phan hoi cuoi cung:"
                        curl -sS -i --max-time 10 "$PROD_API_BASE_URL/health" || true
                        exit 1
                    fi
                    sleep 5
                done

                # Kiểm tra API yêu cầu xác thực.
                #
                # Không nằm trong vòng lặp trên: tới đây service đã lên rồi, nên 401 là
                # một khẳng định về PHÂN QUYỀN, không phải về thời gian. Thử lại một
                # khẳng định như vậy chỉ che mất lỗi thật nếu route bị mở công khai.
                code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "$PROD_API_BASE_URL/api/v1/encounters")
                if [ "$code" != "401" ]; then
                    echo "Lỗi: Mong đợi HTTP 401 khi không đăng nhập, nhưng nhận được $code"
                    exit 1
                fi

                echo "Smoke test thành công!"
                '''
            }
        }

    }

    post {
        success {
            echo "Pipeline xanh. Revision ${env.GIT_COMMIT?.take(8)} trên nhánh ${env.GIT_BRANCH}."
        }
        failure {
            // Chỉ ra chỗ để đọc, thay vì để người nhận thông báo tự đi tìm.
            echo "Pipeline ĐỎ. Xem kết quả test ở tab Tests, hoặc console log đầy đủ tại ${env.BUILD_URL}console"
            notifyByEmail('ĐỎ', true)
        }

        // pytest tra ve non-zero thi `sh` nem loi va build la FAILURE. Nhung
        // buoc `junit` co the ha build xuong UNSTABLE thay vi FAILURE (vi du
        // test do nhung shell van thoat 0, hoac ket qua khong on dinh). Thieu
        // khoi nay thi dung truong hop "co test do" lai la truong hop KHONG ai
        // nhan duoc mail — im lang, va im lang trong o nay khong phan biet duoc
        // voi thanh cong.
        unstable {
            echo "Pipeline KHÔNG ỔN ĐỊNH (thường là có test đỏ). Xem tab Tests tại ${env.BUILD_URL}testReport"
            notifyByEmail('KHÔNG ỔN ĐỊNH', true)
        }

        // `fixed` = build truoc do that bai, build nay xanh. Gui mail o day va
        // KHONG gui o `success`: mail moi lan xanh thi phan lon la tin nhac lai
        // dieu binh thuong, nguoi nhan lap filter cho vao thu muc khac, va roi
        // mail bao DO cung roi vao dung thu muc do. Chi bao hai chuyen dang doc:
        // vua vo, va vua lanh.
        fixed {
            notifyByEmail('ĐÃ XANH LẠI', false)
        }
        always {
            // Workspace giữ lại `venv` (cố ý — cài lại dependencies mỗi build thì
            // mỗi lần chạy đội thêm vài phút). Chỉ dọn thứ sinh ra trong build.
            sh 'rm -f pytest-report.xml || true'
        }
    }
}

// Nhánh hiện tại có phải nhánh được phép deploy không.
//
// KHÔNG dùng `when { branch 'main' }`: job này là Pipeline thường (Pipeline
// script from SCM), không phải Multibranch, nên `env.BRANCH_NAME` là null và
// điều kiện đó không bao giờ khớp — stage sẽ âm thầm skip kể cả khi build xanh.
//
// `env.GIT_BRANCH` do Git plugin đặt sau khi checkout, có dạng `origin/tien`.
// Vẫn đọc `BRANCH_NAME` làm phương án dự phòng để hàm này còn đúng nếu sau
// này job được chuyển sang Multibranch Pipeline.
//
// `echo` ở đây là cố ý: khi stage deploy bị skip, log build sẽ nói rõ nó so
// sánh hai giá trị nào — thay vì chỉ hiện "Stage skipped due to when conditional".
boolean isDeployBranch() {
    String raw = env.GIT_BRANCH ?: env.BRANCH_NAME ?: ''
    String branch = raw.replaceFirst(/^(refs\/)?(remotes\/)?origin\//, '')
    echo "Nhanh hien tai: '${branch}' | DEPLOY_BRANCH: '${env.DEPLOY_BRANCH}'"
    return branch == env.DEPLOY_BRANCH
}

// Gửi mail thông báo kết quả pipeline.
//
// BỌC TRONG try/catch LÀ CỐ Ý, không phải phòng xa cho vui. Tại thời điểm viết
// hàm này, SMTP trên Jenkins CHƯA được cấu hình: `smtpHost` ở
// Manage Jenkins > System còn trống (đã kiểm qua /configure). `emailext` gặp
// cấu hình trống thì ném lỗi, và một `post` block ném lỗi sẽ HẠ KẾT QUẢ BUILD.
//
// Nếu không bọc thì hậu quả đúng ngược điều ta muốn: bước báo tin làm đỏ chính
// cái build mà nó đang báo tin về. Tệ hơn, nó đỏ ở `fixed` — tức là build vừa
// lành lại bị đánh dấu hỏng, và deploy thì đã chạy xong rồi. Thông báo là việc
// PHỤ; nó không bao giờ được phép quyết định trạng thái của bản deploy.
//
// Vì vậy khi mail không gửi được, hàm chỉ ghi một dòng vào console rồi đi tiếp.
// Dòng đó nói rõ phải sửa ở đâu, để người đọc log không phải đoán.
void notifyByEmail(String outcome, boolean attachConsoleLog) {
    String sha = env.GIT_COMMIT?.take(8) ?: '(khong ro)'
    String branch = (env.GIT_BRANCH ?: env.BRANCH_NAME ?: '(khong ro)')
        .replaceFirst(/^(refs\/)?(remotes\/)?origin\//, '')

    // Nói luôn stage nào đỏ trong tiêu đề. Người nhận đọc trên điện thoại thì
    // "Lint and Test" so với "Deploy to EC2" là hai việc phải làm khác nhau
    // hoàn toàn — biết ngay từ dòng tiêu đề thì đỡ phải mở Jenkins để biết.
    //
    // Đọc `env.CURRENT_STAGE` — biến do CHÍNH các stage tự ghi ở dòng đầu của
    // chúng — chứ KHÔNG đọc `env.STAGE_NAME`. Trong khối `post` ở cấp pipeline,
    // `STAGE_NAME` không được Jenkins đảm bảo trỏ tới stage vừa đỏ: nó có thể
    // trống, hoặc mang tên khối post đang chạy. Một tiêu đề mail chỉ sai tên
    // stage còn tệ hơn là không có tên, vì nó đẩy người đọc đi tra đúng chỗ
    // không có lỗi.
    String failedStage = (currentBuild.result in [null, 'SUCCESS']) ? '' : " — ${env.CURRENT_STAGE ?: 'khong ro stage'}"

    try {
        emailext(
            to: env.NOTIFY_EMAIL,
            subject: "[clinical-scribe-soap] ${outcome}: build #${env.BUILD_NUMBER} tren ${branch}${failedStage}",
            mimeType: 'text/plain',
            // attachLog cho build đỏ: nguyên nhân gần như luôn nằm trong console,
            // và đọc ngay trong mail nhanh hơn mở Jenkins qua IP. compressLog vì
            // log một lần chạy pytest 862 test là vài trăm KB.
            attachLog: attachConsoleLog,
            compressLog: attachConsoleLog,
            body: """\
Pipeline clinical-scribe-soap: ${outcome}

  Build     : #${env.BUILD_NUMBER}
  Nhanh     : ${branch}
  Commit    : ${sha}
  Ket qua   : ${currentBuild.result ?: 'SUCCESS'}
  Thoi gian : ${currentBuild.durationString?.replace(' and counting', '') ?: '(khong ro)'}

Doc o dau:
  Console log : ${env.BUILD_URL}console
  Ket qua test: ${env.BUILD_URL}testReport
  Tong quan   : ${env.BUILD_URL}

Neu do o 'Lint and Test': chay `make fix` roi `make ci` o may minh truoc khi push.
Neu do o 'Smoke Test': code DA duoc deploy len production, chi la health check
khong dat trong 150s — kiem tra container trên máy app truoc khi rollback.
"""
        )
        echo "Da gui mail thong bao toi ${env.NOTIFY_EMAIL}."
    } catch (err) {
        // KHÔNG rethrow, và không đặt currentBuild.result ở đây.
        echo """Khong gui duoc mail thong bao (build KHONG bi anh huong): ${err.message}
Cau hinh SMTP tai Manage Jenkins > System > E-mail Notification (va Extended E-mail Notification):
  SMTP server : smtp.gmail.com
  SMTP port   : 587
  Credentials : Gmail App Password (KHONG phai mat khau tai khoan)
  Use TLS     : co"""
    }
}
