# Hạ tầng AWS cho Clinical Scribe SOAP — một máy chủ EC2 chạy toàn bộ stack Docker.
#
#   cd deploy/terraform
#   terraform init
#   terraform plan      # xem sẽ tạo gì
#   terraform apply
#
# Vì sao Terraform thay vì bấm Console — cùng lý do với render.yaml: cấu hình hạ
# tầng bấm trong dashboard thì không ai review được và không có lịch sử thay đổi.
# Thêm nữa `terraform destroy` dọn sạch được sau demo, còn bấm tay thì hay sót
# Elastic IP hoặc EBS volume và bị tính tiền tiếp.

# Dùng VPC MẶC ĐỊNH thay vì tạo VPC riêng.
#
# Không phải vì lười: VPC riêng cần thêm Internet Gateway, route table, và NAT nếu
# có subnet riêng — bốn tài nguyên nữa để hỏng. Máy chủ này chỉ cần một địa chỉ
# công khai và ba cổng mở, mà VPC mặc định đã có sẵn Internet Gateway và route
# 0.0.0.0/0. Nếu tổ chức có chính sách bắt dùng VPC riêng thì đổi ở đây.
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

# Lấy AMI qua tham số SSM công khai của Canonical thay vì ghi cứng `ami-...`.
#
# AMI id KHÁC NHAU theo từng region và đổi mỗi lần Canonical phát hành bản vá.
# Ghi cứng thì file này chỉ chạy được ở đúng một region tại đúng một thời điểm.
#
# `arm64` là bắt buộc chứ không phải tuỳ chọn: instance dùng họ t4g (Graviton).
# Ghép nhầm AMI x86 với instance ARM thì lỗi hiện ra lúc RunInstances, khá tối nghĩa.
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/arm64/hvm/ebs-gp3/ami-id"
}

# Khoá SSH: nạp khoá CÔNG KHAI đang có trên máy bạn lên AWS.
#
# Terraform không sinh khoá mới — sinh khoá bằng Terraform nghĩa là khoá RIÊNG nằm
# trong tệp state dưới dạng chữ thường, và state là tệp rất dễ bị commit nhầm.
resource "aws_key_pair" "deployer" {
  key_name   = "${var.project}-key"
  public_key = file(var.ssh_public_key_path)
  tags       = local.tags
}

resource "aws_security_group" "app" {
  name        = "${var.project}-sg"
  description = "clinical-scribe-soap: SSH + HTTP + HTTPS"
  vpc_id      = data.aws_vpc.default.id
  tags        = local.tags

  # Cổng 80 KHÔNG phải để phục vụ trang web — Caddy chuyển hết sang https. Nó cần
  # cho thử thách HTTP-01 của Let's Encrypt: máy chủ ACME gọi ngược về
  # http://<domain>/.well-known/... để xác minh bạn sở hữu tên miền. Đóng 80 thì
  # không bao giờ xin được chứng chỉ, và thông báo lỗi không hề nhắc tới cổng.
  ingress {
    description = "HTTP - thu thach ACME va redirect sang https"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.ssh_allowed_cidr
  }

  # Cổng 8000 chỉ mở cho máy chủ DevOps để Prometheus lấy metrics của FastAPI backend.
  # Không mở public: backend không có auth trên /metrics, nếu mở rộng thì lộ thông
  # tin nội bộ của ứng dụng.
  ingress {
    description     = "Prometheus scrape FastAPI metrics - chi tu may DevOps"
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.devops.id]
  }

  # Cổng 9100: node_exporter thu metrics OS (CPU, RAM, disk, network) của App Server.
  # Chỉ mở cho máy DevOps — cùng lý do với 8000.
  ingress {
    description = "Prometheus scrape node_exporter - chi tu may DevOps"
    from_port       = 9100
    to_port         = 9100
    protocol        = "tcp"
    security_groups = [aws_security_group.devops.id]
  }

  egress {
    description = "Tat ca - can de pull image va goi API LLM"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---------------------------------------------------------------------------
# Security Group cho máy chủ DevOps (Jenkins + Prometheus + Grafana)
# ---------------------------------------------------------------------------
resource "aws_security_group" "devops" {
  name        = "${var.project}-devops-sg"
  description = "clinical-scribe-soap DevOps: SSH + Jenkins + Prometheus + Grafana"
  vpc_id      = data.aws_vpc.default.id
  tags        = local.tags

  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.ssh_allowed_cidr
  }

  # Jenkins Web UI. Cân nhắc giới hạn IP nếu không muốn expose public.
  ingress {
    description = "Jenkins Web UI"
    from_port   = 8080
    to_port     = 8080
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  # Jenkins JNLP Agent port (nếu sau này dùng Jenkins Agent từ xa)
  ingress {
    description = "Jenkins JNLP agent"
    from_port   = 50000
    to_port     = 50000
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  # Prometheus UI. Cân nhắc giới hạn IP nếu không muốn expose public.
  ingress {
    description = "Prometheus UI"
    from_port   = 9090
    to_port     = 9090
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  # Grafana UI
  ingress {
    description = "Grafana UI"
    from_port   = 3000
    to_port     = 3000
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  # SonarQube UI
  ingress {
    description = "SonarQube UI"
    from_port   = 9000
    to_port     = 9000
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    description = "Tat ca - can de pull image, clone repo va SSH vao may app"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "app" {
  ami           = data.aws_ssm_parameter.ubuntu.value
  instance_type = var.instance_type
  subnet_id     = data.aws_subnets.default.ids[0]
  key_name      = aws_key_pair.deployer.key_name

  vpc_security_group_ids = [aws_security_group.app.id]

  root_block_device {
    volume_size = var.disk_gb
    volume_type = "gp3"
    encrypted   = true
    # Xoá volume khi huỷ instance. Mặc định của AWS cũng là true cho volume gốc,
    # nhưng ghi rõ ra vì EBS mồ côi là khoản bị tính tiền âm thầm phổ biến nhất
    # sau khi dọn dẹp một bản demo.
    delete_on_termination = true
  }

  user_data                   = file("${path.module}/cloud-init.yaml")
  user_data_replace_on_change = false

  # Metadata service v2. Không phải trang trí: IMDSv1 cho phép bất kỳ tiến trình
  # nào gọi được HTTP từ trong máy đọc thông tin instance, nên một lỗ SSRF trong
  # ứng dụng là đọc được metadata. v2 bắt phải có token PUT nên SSRF thường không
  # khai thác được.
  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  # Canonical cập nhật AMI thường xuyên (bản vá OS). SSM parameter trỏ vào AMI
  # mới nhất nên mỗi lần `terraform apply` Terraform thấy AMI khác và muốn
  # replace instance — tức xoá cả EBS, mất toàn bộ data.
  # ignore_changes = [ami] giữ instance nguyên; cập nhật AMI bằng cách tạo
  # instance mới có kế hoạch (sau khi backup), không phải apply tự động.
  lifecycle {
    ignore_changes = [ami]
  }

  tags = merge(local.tags, { Name = "${var.project}-app" })
}

# Elastic IP: địa chỉ CỐ ĐỊNH.
#
# IP công khai tự gán của EC2 đổi mỗi lần stop/start. Địa chỉ đó lại là thứ được
# ghi vào A record của app.example.com, nên IP đổi nghĩa là tên miền trỏ vào hư
# không cho tới khi sửa DNS và chờ lan truyền lại.
#
# Về giá thì không đắt thêm: từ 01/02/2024 AWS tính tiền MỌI địa chỉ IPv4 công
# khai ($0,005/giờ), kể cả IP tự gán. Nên EIP đổi lấy sự ổn định gần như miễn phí.
resource "aws_eip" "app" {
  instance = aws_instance.app.id
  domain   = "vpc"
  tags     = merge(local.tags, { Name = "${var.project}-eip" })
}

# ---------------------------------------------------------------------------
# EC2 instance cho máy chủ DevOps (Jenkins + Prometheus + Grafana)
# ---------------------------------------------------------------------------
resource "aws_instance" "devops" {
  ami           = data.aws_ssm_parameter.ubuntu.value
  instance_type = "t4g.medium"
  subnet_id     = data.aws_subnets.default.ids[0]
  key_name      = aws_key_pair.deployer.key_name

  vpc_security_group_ids = [aws_security_group.devops.id]

  root_block_device {
    volume_size           = 30
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  # Dùng lại cloud-init.yaml: cài Docker, tạo swap 2 GB. Không deploy gì hết —
  # sau khi máy lên thì SSH vào và chạy `docker compose up -d` trong deploy/devops/.
  user_data                   = file("${path.module}/cloud-init.yaml")
  user_data_replace_on_change = false

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  # Cùng lý do với aws_instance.app — bỏ qua AMI drift để không replace instance.
  lifecycle {
    ignore_changes = [ami]
  }

  tags = merge(local.tags, { Name = "${var.project}-devops" })
}

# IP tĩnh cho máy DevOps để webhook GitHub -> Jenkins không bị đổi địa chỉ.
resource "aws_eip" "devops" {
  instance = aws_instance.devops.id
  domain   = "vpc"
  tags     = merge(local.tags, { Name = "${var.project}-devops-eip" })
}

locals {
  tags = {
    Project   = var.project
    ManagedBy = "terraform"
    Repo      = "clinical-scribe-soap"
  }
}
