terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source = "hashicorp/aws"
      # Ghim theo minor: bản 6.x có phá vỡ tương thích so với 5.x (ví dụ `domain`
      # thay cho `vpc` ở aws_eip). Không ghim thì `terraform init` trên máy đồng
      # đội vài tháng nữa có thể kéo về bản khác và plan ra kết quả khác.
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region  = var.aws_region
  profile = var.aws_profile

  # Gắn nhãn cho MỌI tài nguyên, kể cả những cái Terraform tạo gián tiếp.
  # Trên tài khoản dùng chung của trường, tài nguyên không nhãn là tài nguyên
  # không ai biết của ai và không ai dám xoá.
  default_tags {
    tags = {
      Project   = var.project
      ManagedBy = "terraform"
    }
  }
}
