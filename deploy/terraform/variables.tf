variable "aws_region" {
  description = "Region. Singapore la region AWS gan Viet Nam nhat."
  type        = string
  default     = "ap-southeast-1"
}

variable "aws_profile" {
  description = "Profile trong ~/.aws/credentials."
  type        = string
  default     = "default"
}

variable "project" {
  description = "Tien to dat ten cho moi tai nguyen."
  type        = string
  default     = "clinical-scribe"
}

# t4g = Graviton (ARM). Chọn ARM chứ không phải x86 vì hai lý do đo được:
#
#   1. Rẻ hơn ~20% cùng cấu hình.
#   2. Toàn bộ stack đã được kiểm trên linux/arm64 — image backend build xanh,
#      427 test pass trong container aarch64, và ba image nền (pgvector, caddy,
#      node) đều có bản arm64.
#
# t4g.small = 2 GB. Stack cần ~950 MB lúc chạy (backend 300 + postgres ~150 +
# frontend ~100 + hệ điều hành), nên 2 GB là đủ với biên an toàn.
#
# Chỗ căng KHÔNG phải lúc chạy mà lúc BUILD: `next build` ngốn bộ nhớ theo đợt và
# có thể bị OOM trên 2 GB. cloud-init.yaml tạo sẵn 2 GB swap để xử lý đúng việc
# này. Nếu build vẫn chết thì đổi sang t4g.medium (4 GB) — thêm khoảng 7 USD cho
# hai tuần, rẻ hơn nhiều so với thời gian ngồi dò.
variable "instance_type" {
  description = "Loai instance EC2 (ARM/Graviton)."
  type        = string
  default     = "t4g.small"
}

variable "disk_gb" {
  description = "Dung luong o goc (GB). Image backend ~905 MB + Postgres + volume."
  type        = number
  default     = 30
}

variable "ssh_public_key_path" {
  description = "Khoa CONG KHAI (.pub) se duoc nap len AWS."
  type        = string
  default     = "~/.ssh/id_ed25519.pub"
}

# Mặc định mở SSH cho mọi nơi vì bản demo này được chấm từ nhiều mạng khác nhau và
# IP của bạn có thể đổi. Xác thực là bằng khoá chứ không phải mật khẩu nên vẫn an
# toàn ở mức chấp nhận được.
#
# Nếu biết chắc chỉ SSH từ một mạng cố định thì thu hẹp lại — đó là cách rẻ nhất
# để loại toàn bộ lưu lượng dò quét cổng 22:
#   ssh_allowed_cidr = ["<IP cua ban>/32"]
variable "ssh_allowed_cidr" {
  description = "Dai IP duoc phep SSH."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}
