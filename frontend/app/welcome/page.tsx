/* app/welcome/page.tsx — Landing page của Soapy.
 * ============================================================================
 * Lấy cảm hứng từ thiết kế chuẩn y tế của bệnh viện quốc tế:
 * Tinh tế, uy tín cao, bố cục chỉn chu, bảo chứng y khoa rõ ràng,
 * kết hợp video nền DNA và giao diện kính mờ (glassmorphism) hiện đại.
 */

"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  Check,
  FileCheck,
  FileText,
  ListChecks,
  Mic,
  ShieldCheck,
  WandSparkles,
  Lock,
  UserCheck,
  BadgeCheck,
  Database,
} from "lucide-react";

export default function WelcomePage() {
  const router = useRouter();

  useEffect(() => {
    document.title = "Soapy — Trợ lý ghi chú lâm sàng | Chuẩn Y tế Quốc tế";
  }, []);

  const goToApp = () => router.push("/");
  const scrollToSteps = () =>
    document.getElementById("quy-trinh")?.scrollIntoView({ behavior: "smooth", block: "start" });

  return (
    <div className="soapy-container">
      {/* Video nền cố định */}
      <video
        className="soapy-bg-video"
        src="https://strvid.nyc3.cdn.digitaloceanspaces.com/motionsite/dna_video.mp4"
        autoPlay
        muted
        loop
        playsInline
        aria-hidden="true"
      >
        Trình duyệt của bạn không hỗ trợ phát thẻ video.
      </video>
      <div className="soapy-video-overlay" aria-hidden="true" />

      {/* Navbar chính */}
      <header className="soapy-navbar">
        <button type="button" className="soapy-logo-container" onClick={goToApp} title="Soapy — Về ứng dụng">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/logo-soapy.svg"
            alt="Soapy"
            style={{ height: "36px", width: "auto", display: "block" }}
          />
        </button>

        <nav className="soapy-nav-links" aria-label="Điều hướng trang giới thiệu">
          <a href="#tinh-nang" className="soapy-nav-item">Năng lực y khoa</a>
          <a href="#quy-trinh" className="soapy-nav-item">Quy trình 3 bước</a>
          <a href="#tieu-chuan" className="soapy-nav-item">Tiêu chuẩn bảo mật</a>
        </nav>

        <div className="soapy-nav-right">
          <button
            type="button"
            onClick={() => router.push("/login")}
            className="soapy-btn soapy-btn-primary soapy-btn-nav"
          >
            <span>Cổng Bác sĩ & Ký duyệt</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </div>
      </header>

      {/* Hero Section */}
      <main className="soapy-hero-content">
        <div className="soapy-chip-wrapper soapy-anim-1">
          <div className="soapy-chip">
            <span className="soapy-chip-dot" />
            <span className="soapy-chip-text">Trợ lý AI Lâm sàng</span>
          </div>
        </div>

        <h1 className="soapy-hero-title soapy-anim-2">
          Tối ưu hóa ghi chú SOAP.
          <br />
          <span className="soapy-highlight">Bác sĩ thẩm định & ký duyệt cuối.</span>
        </h1>

        <p className="soapy-hero-desc soapy-anim-3">
          Thiết kế chuyên biệt cho phòng khám & bệnh viện đa khoa: Soapy chuyển hóa bản ghi âm buổi khám thành bản nháp SOAP
          chuẩn hóa với bằng chứng trích dẫn minh bạch và gợi ý mã ICD-10 chính xác — <strong>bác sĩ luôn là người kiểm soát và ký duyệt cuối cùng</strong>.
        </p>

        <div className="soapy-hero-actions soapy-anim-4">
          <button type="button" onClick={goToApp} className="soapy-btn soapy-btn-primary soapy-btn-hero">
            <span>Vào ứng dụng khám bệnh</span>
            <ArrowRight className="w-4 h-4" />
          </button>

          <button type="button" onClick={scrollToSteps} className="soapy-btn soapy-btn-secondary soapy-btn-hero">
            <span>Khám phá quy trình 3 bước</span>
          </button>
        </div>

        {/* 4 Chỉ số & Bảo chứng Lâm sàng */}
        <div className="soapy-mini-trust soapy-anim-4">
          <div className="soapy-mini-trust-item">
            <span className="soapy-mini-trust-icon soapy-icon-blue">
              <FileText className="w-5 h-5" />
            </span>
            <div className="soapy-mini-trust-text">
              <strong>04 Khối SOAP</strong>
              <small>Dẫn chứng trích dẫn cụ thể</small>
            </div>
          </div>
          <div className="soapy-mini-trust-item">
            <span className="soapy-mini-trust-icon soapy-icon-teal">
              <ListChecks className="w-5 h-5" />
            </span>
            <div className="soapy-mini-trust-text">
              <strong>ICD-10 Chuẩn WHO</strong>
              <small>Tra cứu ngữ nghĩa thông minh</small>
            </div>
          </div>
          <div className="soapy-mini-trust-item">
            <span className="soapy-mini-trust-icon soapy-icon-emerald">
              <UserCheck className="w-5 h-5" />
            </span>
            <div className="soapy-mini-trust-text">
              <strong>100% Bác sĩ duyệt</strong>
              <small>Ký số khóa bệnh án an toàn</small>
            </div>
          </div>
          <div className="soapy-mini-trust-item">
            <span className="soapy-mini-trust-icon soapy-icon-indigo">
              <ShieldCheck className="w-5 h-5" />
            </span>
            <div className="soapy-mini-trust-text">
              <strong>Audit Log & Bảo mật</strong>
              <small>Lưu vết kiểm toán toàn vẹn</small>
            </div>
          </div>
        </div>
      </main>

      {/* Section 1: Tính năng Y khoa chuyên sâu */}
      <section id="tinh-nang" className="soapy-section">
        <div className="soapy-section-head">
          <p className="soapy-section-eyebrow">Năng lực công nghệ & lâm sàng</p>
          <h2 className="soapy-section-title">Giải pháp ghi chú lâm sàng chuẩn mực & an toàn tuyệt đối</h2>
          <p className="soapy-section-desc">
            AI đóng vai trò thư ký y khoa mẫn cán — chỉ phản ánh chính xác những dữ kiện diễn ra trong buổi khám, cam kết không tự suy diễn và không quyết định thay bác sĩ.
          </p>
        </div>

        <div className="soapy-card-grid">
          <div className="soapy-card">
            <div className="soapy-card-top-tag">
              <Mic className="w-3.5 h-3.5 text-blue-600" />
              <span>Thu âm y tế</span>
            </div>
            <div className="soapy-card-icon soapy-icon-blue">
              <Mic className="w-5 h-5" />
            </div>
            <h3 className="soapy-card-title">Ghi âm & Nhận diện hội thoại</h3>
            <p className="soapy-card-desc">
              Thu âm trực tiếp tại phòng khám hoặc tiếp nhận transcript có sẵn. Tự động nhận diện và phân tách vai trò Bác sĩ / Bệnh nhân chính xác.
            </p>
            <div className="soapy-card-footer-pill">Khử tạp âm phòng khám</div>
          </div>

          <div className="soapy-card">
            <div className="soapy-card-top-tag">
              <WandSparkles className="w-3.5 h-3.5 text-indigo-600" />
              <span>AI Kiểm chứng</span>
            </div>
            <div className="soapy-card-icon soapy-icon-indigo">
              <FileText className="w-5 h-5" />
            </div>
            <h3 className="soapy-card-title">SOAP trích dẫn minh bạch</h3>
            <p className="soapy-card-desc">
              Tổng hợp 4 phần S-O-A-P. Mỗi mệnh đề lâm sàng đều gắn liền với câu nói gốc trong transcript, loại trừ hoàn toàn hiện tượng AI ảo giác.
            </p>
            <div className="soapy-card-footer-pill">Zero Hallucination</div>
          </div>

          <div className="soapy-card">
            <div className="soapy-card-top-tag">
              <ListChecks className="w-3.5 h-3.5 text-teal-600" />
              <span>Chuẩn WHO & BYT</span>
            </div>
            <div className="soapy-card-icon soapy-icon-teal">
              <ListChecks className="w-5 h-5" />
            </div>
            <h3 className="soapy-card-title">Gợi ý mã ICD-10 thông minh</h3>
            <p className="soapy-card-desc">
              Tra cứu ngữ nghĩa trên toàn bộ danh mục bệnh học ICD-10. Đề xuất nhanh các mã chẩn đoán liên quan để bác sĩ lựa chọn trước khi ký duyệt.
            </p>
            <div className="soapy-card-footer-pill">Tra cứu ngữ nghĩa</div>
          </div>

          <div className="soapy-card">
            <div className="soapy-card-top-tag">
              <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
              <span>Bảo mật EMR</span>
            </div>
            <div className="soapy-card-icon soapy-icon-emerald">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <h3 className="soapy-card-title">Ký số & Nhật ký kiểm toán</h3>
            <p className="soapy-card-desc">
              Hồ sơ chỉ lưu chính thức khi có chữ ký số của bác sĩ. Mọi chỉnh sửa đều lưu phiên bản và ghi nhật ký kiểm toán (Audit Trail) bất biến.
            </p>
            <div className="soapy-card-footer-pill">Audit Trail 100%</div>
          </div>
        </div>
      </section>

      {/* Section 2: Quy trình 3 bước chuẩn y khoa */}
      <section id="quy-trinh" className="soapy-section soapy-process-section">
        <div className="soapy-section-head">
          <p className="soapy-section-eyebrow">Luồng làm việc chuẩn y khoa</p>
          <h2 className="soapy-section-title">3 bước tinh gọn: Từ buổi khám đến hồ sơ hoàn tất</h2>
          <p className="soapy-section-desc">
            Quy trình chuẩn hóa giúp bác sĩ giảm tới 70% thời gian nhập liệu hành chính, dành trọn tâm trí cho việc lắng nghe và chăm sóc người bệnh.
          </p>
        </div>

        <div className="soapy-process-flow">
          {/* Đường nối tiến trình */}
          <div className="soapy-process-track" aria-hidden="true" />

          {/* Bước 1 */}
          <div className="soapy-process-step">
            <div className="soapy-step-indicator-wrapper">
              <div className="soapy-step-badge">01</div>
              <div className="soapy-step-icon-node">
                <Mic className="w-5 h-5" />
              </div>
            </div>

            <div className="soapy-process-card">
              <div className="soapy-step-meta">
                <span className="soapy-step-phase">Khởi tạo ca khám</span>
                <span className="soapy-step-pill">Bước 1</span>
              </div>
              <h3 className="soapy-process-title">Ghi âm & Nhận diện hội thoại</h3>
              <p className="soapy-process-desc">
                Bác sĩ bật ghi âm hoặc dán transcript cuộc trò chuyện. Hệ thống tự động phân tách rõ ràng vai trò người nói (Bác sĩ / Bệnh nhân).
              </p>
              <div className="soapy-step-tags">
                <span className="soapy-step-tag">Ghi âm trực tiếp</span>
                <span className="soapy-step-tag">Tự động gắn nhãn</span>
              </div>
            </div>
          </div>

          {/* Bước 2 */}
          <div className="soapy-process-step">
            <div className="soapy-step-indicator-wrapper">
              <div className="soapy-step-badge soapy-badge-ai">02</div>
              <div className="soapy-step-icon-node soapy-icon-ai">
                <WandSparkles className="w-5 h-5" />
              </div>
            </div>

            <div className="soapy-process-card soapy-process-card-highlight">
              <div className="soapy-step-meta">
                <span className="soapy-step-phase soapy-phase-ai">AI Trợ lý phân tích</span>
                <span className="soapy-step-pill soapy-pill-ai">Tự động</span>
              </div>
              <h3 className="soapy-process-title">Trích xuất SOAP & Gợi ý ICD-10</h3>
              <p className="soapy-process-desc">
                AI cấu trúc dữ liệu thành 4 khối SOAP chuẩn y khoa với bằng chứng trích dẫn chi tiết, đồng thời đề xuất danh mục mã bệnh ICD-10 tương ứng.
              </p>
              <div className="soapy-step-tags">
                <span className="soapy-step-tag">4 khối SOAP có trích dẫn</span>
                <span className="soapy-step-tag">Tra cứu ICD-10 ngữ nghĩa</span>
              </div>
            </div>
          </div>

          {/* Bước 3 */}
          <div className="soapy-process-step">
            <div className="soapy-step-indicator-wrapper">
              <div className="soapy-step-badge soapy-badge-success">03</div>
              <div className="soapy-step-icon-node soapy-icon-success">
                <FileCheck className="w-5 h-5" />
              </div>
            </div>

            <div className="soapy-process-card">
              <div className="soapy-step-meta">
                <span className="soapy-step-phase">Chốt bệnh án</span>
                <span className="soapy-step-pill soapy-pill-success">Bác sĩ ký</span>
              </div>
              <h3 className="soapy-process-title">Bác sĩ rà soát & Ký số duyệt</h3>
              <p className="soapy-process-desc">
                Bác sĩ thẩm định nội dung, chỉnh sửa nhanh nếu cần, tích chọn các mã ICD-10 phù hợp và nhấn Ký số. Bệnh án được khóa an toàn và lưu nhật ký kiểm toán.
              </p>
              <div className="soapy-step-tags">
                <span className="soapy-step-tag">Human-in-the-loop</span>
                <span className="soapy-step-tag">Khóa bảo mật & Audit log</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Section 3: Tiêu chuẩn Bảo mật & Cam kết Lâm sàng */}
      <section id="tieu-chuan" className="soapy-section soapy-trust-banner-section">
        <div className="soapy-trust-banner-grid">
          <div className="soapy-trust-banner-card">
            <div className="soapy-trust-card-icon">
              <Lock className="w-6 h-6 text-blue-600" />
            </div>
            <div className="soapy-trust-card-body">
              <h4 className="soapy-trust-card-title">Bảo mật Dữ liệu Y tế</h4>
              <p className="soapy-trust-card-desc">
                Mã hóa toàn diện đường truyền và dữ liệu lưu trữ, tuân thủ nguyên tắc an toàn dữ liệu y tế quốc tế và quy định EMR.
              </p>
            </div>
          </div>

          <div className="soapy-trust-banner-card">
            <div className="soapy-trust-card-icon">
              <BadgeCheck className="w-6 h-6 text-emerald-600" />
            </div>
            <div className="soapy-trust-card-body">
              <h4 className="soapy-trust-card-title">Minh bạch Lâm sàng</h4>
              <p className="soapy-trust-card-desc">
                Loại bỏ hiện tượng ảo giác AI; mọi thông tin đề xuất trong hồ sơ đều có thể truy vết ngược về từng phát ngôn của ca khám.
              </p>
            </div>
          </div>

          <div className="soapy-trust-banner-card">
            <div className="soapy-trust-card-icon">
              <Database className="w-6 h-6 text-indigo-600" />
            </div>
            <div className="soapy-trust-card-body">
              <h4 className="soapy-trust-card-title">Sẵn sàng Kết nối HIS / EMR</h4>
              <p className="soapy-trust-card-desc">
                Cấu trúc chuẩn hóa theo định dạng y tế quốc tế, dễ dàng tích hợp và đồng bộ với hệ thống quản lý bệnh viện hiện hữu.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* CTA cuối trang */}
      <section className="soapy-cta-section">
        {/* Glow ambient background effect */}
        <div className="soapy-cta-glow" aria-hidden="true" />

        <div className="soapy-cta-inner">
          <div className="soapy-cta-badge">
            <span className="soapy-cta-badge-dot" />
            <span>Dành cho phòng khám & bệnh viện</span>
          </div>

          <h2 className="soapy-cta-title">
            Sẵn sàng tối ưu hóa quy trình ghi chú lâm sàng?
          </h2>

          <p className="soapy-cta-desc">
            Trải nghiệm tự động hóa tạo bản nháp SOAP chuẩn y khoa, kiểm chứng bằng chứng và ký số an toàn ngay trong ca khám tiếp theo của bạn.
          </p>

          <div className="soapy-cta-actions">
            <button
              type="button"
              onClick={goToApp}
              className="soapy-btn soapy-btn-cta-primary"
            >
              <span>Vào ứng dụng khám bệnh</span>
              <ArrowRight className="w-4 h-4" />
            </button>
            <button
              type="button"
              onClick={() => router.push("/login")}
              className="soapy-btn soapy-btn-cta-secondary"
            >
              <span>Đăng nhập tài khoản Bác sĩ</span>
            </button>
          </div>

          <div className="soapy-cta-trust-row">
            <div className="soapy-cta-trust-pill">
              <Check className="w-4 h-4 text-emerald-400" />
              <span>Có tài khoản demo Bác sĩ & Quản trị</span>
            </div>
            <div className="soapy-cta-trust-pill">
              <Check className="w-4 h-4 text-emerald-400" />
              <span>Bảo mật dữ liệu y tế & Nhật ký kiểm toán</span>
            </div>
            <div className="soapy-cta-trust-pill">
              <Check className="w-4 h-4 text-emerald-400" />
              <span>Bác sĩ luôn giữ quyền ký duyệt cuối</span>
            </div>
          </div>
        </div>
      </section>

      {/* Footer */}
      <footer className="soapy-footer">
        <div className="soapy-footer-disclaimer">
          <div className="soapy-disclaimer-badge">Khuyến cáo chuyên môn:</div>
          <p className="soapy-disclaimer-text">
            Soapy là nền tảng công nghệ hỗ trợ ghi chép và tra cứu thông tin lâm sàng. Mọi chẩn đoán, chỉ định y khoa và quyết định điều trị luôn thuộc trách nhiệm chuyên môn của Bác sĩ trực tiếp thăm khám.
          </p>
        </div>

        <div className="soapy-footer-content">
          <div className="soapy-footer-brand">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/logo-soapy.svg"
              alt="Soapy"
              style={{ height: "28px", width: "auto", display: "block" }}
            />
            <span className="soapy-footer-brand-label">Clinical Scribe SOAP</span>
          </div>
          <p className="soapy-footer-copy">
            © {new Date().getFullYear()} Soapy Clinical Assistant. Phát triển theo tiêu chuẩn ghi chú y khoa quốc tế.
          </p>
        </div>
      </footer>
    </div>
  );
}