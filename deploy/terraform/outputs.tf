output "public_ip" {
  description = "Dia chi co dinh — dung lam gia tri cho A record @ va www."
  value       = aws_eip.app.public_ip
}

output "ssh" {
  description = "Lenh dang nhap."
  value       = "ssh ubuntu@${aws_eip.app.public_ip}"
}

output "dns_records" {
  description = "Ban ghi can them tai nha dang ky domain."
  value       = <<-EOT

    Type  Name   Value            TTL
    ----  ----   ---------------  ---
    A     @      ${aws_eip.app.public_ip}   300
    A     www    ${aws_eip.app.public_ip}   300

    Khong can ban ghi `api.` — next.config.ts proxy /api/v1/* sang backend
    nen trang va API dung chung mot origin.

    Kiem tra truoc khi chay `docker compose up` lan dau:
      dig +short A app.example.com @8.8.8.8
  EOT
}

output "next_steps" {
  description = "Viec tiep theo."
  value       = <<-EOT

    1. Cho cloud-init cai xong Docker (~2 phut):
         ssh ubuntu@${aws_eip.app.public_ip} 'cloud-init status --wait'

    2. Tro DNS (xem output dns_records), doi phan giai dung IP.

    3. Tren may chu:
         git clone <repo> clinical-scribe-soap && cd clinical-scribe-soap
         cp .env.prod.example .env.prod && chmod 600 .env.prod
         nano .env.prod
         docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build

    Chi tiet day du: deploy/terraform/README.md
  EOT
}

# IP NOI BO cua may app. Prometheus tren may DevOps scrape thang vao day
# (deploy/devops/prometheus/prometheus.yml, job `fastapi_backend`) vi cong 8000
# chi mo cho Security Group cua may DevOps, khong mo ra Internet.
#
# Gia tri nay bi GHI CUNG trong prometheus.yml. Tao lai may app la IP doi, va
# Prometheus se scrape vao mot dia chi khong ai tra loi — target chuyen DOWN mot
# cach im lang, khong co canh bao nao. Output nay ton tai de sau `terraform
# apply` co cho tra cuu gia tri moi ma dien lai.
output "app_private_ip" {
  description = "IP noi bo cua may app — dien vao job `fastapi_backend` trong prometheus.yml."
  value       = aws_instance.app.private_ip
}

# ---------------------------------------------------------------------------
# Outputs cho may chu DevOps
# ---------------------------------------------------------------------------
output "devops_public_ip" {
  description = "IP co dinh cua may chu DevOps (Jenkins + Prometheus + Grafana)."
  value       = aws_eip.devops.public_ip
}

output "devops_ssh" {
  description = "Lenh SSH vao may chu DevOps."
  value       = "ssh ubuntu@${aws_eip.devops.public_ip}"
}

output "devops_urls" {
  description = "Dia chi truy cap giao dien web cua cac tool DevOps."
  value       = <<-EOT

    Jenkins:    http://${aws_eip.devops.public_ip}:8080
    Prometheus: http://${aws_eip.devops.public_ip}:9090
    Grafana:    http://${aws_eip.devops.public_ip}:3000

    Buoc tiep theo:
    1. Doi cloud-init cai Docker (~2 phut):
         ssh ubuntu@${aws_eip.devops.public_ip} 'cloud-init status --wait'

    2. Clone repo va khoi dong cum DevOps:
         ssh ubuntu@${aws_eip.devops.public_ip}
         git clone <repo> clinical-scribe-soap && cd clinical-scribe-soap/deploy/devops
         docker compose up -d

    3. Lay mat khau Jenkins:
         docker exec devops-jenkins-1 cat /var/jenkins_home/secrets/initialAdminPassword

    4. Tren Jenkins, cai plugin 'SSH Agent Plugin' va tao credentials
       voi ID 'ec2-ssh-key' (private key de SSH vao ${aws_eip.app.public_ip}).
  EOT
}
