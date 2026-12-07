/* components/screens/landing/LandingGuide.tsx — Landing page giới thiệu & hướng dẫn sử dụng sau khi đăng nhập.
 * ============================================================================
 *
 * Thiết kế theo chuẩn Modern Medical Pro (Linear / Apple Health aesthetic):
 *  - Giới thiệu tổng quan hệ thống AI Ambient Clinical Documentation.
 *  - Quy trình 4 bước lâm sàng (Ghi âm -> Sinh SOAP -> Mã hóa ICD -> Ký duyệt).
 *  - Giới thiệu các tính năng cao cấp & Phím tắt bàn phím tiện dụng.
 *  - Hành động nhanh: Tạo ca khám mới, Thử ca khám demo tức thì.
 */

"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Btn, Chip } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { CreateEncounterDialog } from "@/components/dialogs/CreateEncounterDialog";
import { openOverlay, toast } from "@/lib/overlay";
import { DEMO_TRANSCRIPT } from "@/lib/mock";
import * as api from "@/lib/api";
import { useAppState } from "@/providers/AppStateProvider";

export function LandingGuide() {
  const router = useRouter();
  const { loadEncounters } = useAppState();
  const [demoBusy, setDemoBusy] = useState(false);
  const [activeStep, setActiveStep] = useState(0);

  /** Dựng nhanh 1 ca khám Demo kèm bản ghi audio/text và nhảy thẳng vào bàn làm việc */
  async function createDemoEncounter() {
    setDemoBusy(true);
    toast.info("Đang khởi tạo ca khám demo kèm bản ghi…");

    let patientId: string;
    try {
      const listed = await api.patients();
      if (!listed.ok) {
        toast.error(await api.errorDetail(listed, "Không tải được danh sách bệnh nhân"));
        setDemoBusy(false);
        return;
      }
      const patients = await listed.json();
      if (!patients.length) {
        toast.warn("Chưa có bệnh nhân nào. Mở form tạo bệnh nhân mới.");
        openOverlay(<CreateEncounterDialog />);
        setDemoBusy(false);
        return;
      }
      patientId = patients[0].id;
    } catch (error) {
      toast.error(`Không gọi được API: ${(error as Error).message}`);
      setDemoBusy(false);
      return;
    }

    try {
      const created = await api.createEncounter({
        patient_id: patientId,
        occurred_at: new Date().toISOString(),
        encounter_type: "Khám mới (demo)",
      });
      if (!created.ok) {
        toast.error(await api.errorDetail(created, "Không tạo được ca khám demo"));
        setDemoBusy(false);
        return;
      }

      const encounter = await created.json();
      const saved = await api.createTranscript(encounter.id, DEMO_TRANSCRIPT);
      if (!saved.ok) {
        await loadEncounters(true);
        router.push(`/encounters/${encodeURIComponent(encounter.id)}`);
        toast.warn("Tạo được ca khám nhưng không lưu được bản ghi");
        setDemoBusy(false);
        return;
      }

      await loadEncounters(true);
      router.push(`/encounters/${encodeURIComponent(encounter.id)}?tab=note`);
      toast.success("Đã khởi tạo ca khám demo! Hãy bấm “Sinh bản nháp từ bản ghi” để thử nghiệm.");
    } catch (error) {
      toast.error(`Không gọi được API: ${(error as Error).message}`);
    } finally {
      setDemoBusy(false);
    }
  }

  const steps = [
    {
      step: 1,
      icon: "mic",
      title: "Ghi âm hoặc Tải bản ghi",
      badge: "Sóng âm động & STT",
      summary: "Ghi âm trực tiếp buổi khám với hiển thị sóng âm thời gian thực hoặc tải tệp âm thanh/văn bản (.mp3, .wav, .m4a, .txt, .docx).",
      details: [
        "Hỗ trợ microphone trực tiếp với đồng hồ đếm giây live ticker.",
        "Mô hình Speech-to-Text phiên âm chuẩn xác tiếng Việt y khoa.",
        "Tự động tách lượt thoại giữa Bác sĩ và Bệnh nhân.",
      ],
    },
    {
      step: 2,
      icon: "note",
      title: "AI Sinh bệnh án SOAP",
      badge: "LangGraph Multi-Agent",
      summary: "Agent AI tự động trích xuất các sự kiện lâm sàng và cấu trúc thành 4 khối SOAP hoàn chỉnh, kèm trích dẫn bằng chứng.",
      details: [
        "[S] Chủ quan: Triệu chứng cơ năng, bệnh sử, tiền sử bệnh án.",
        "[O] Khách quan: Sinh hiệu, kết quả khám lâm sàng & cận lâm sàng.",
        "[A] Đánh giá: Chẩn đoán sơ bộ, chẩn đoán phân biệt.",
        "[P] Kế hoạch: Phác đồ điều trị, đơn thuốc, dặn dò tái khám.",
      ],
    },
    {
      step: 3,
      icon: "icd",
      title: "Gợi ý & Tra cứu Mã ICD-10",
      badge: "Hybrid Semantic + Lexical",
      summary: "Hệ thống tự động tra cứu danh mục ICD-10 kết hợp Semantic Dense Vector (BGE-M3) và Text Matching, xếp hạng mức độ tin cậy.",
      details: [
        "So khớp ngữ nghĩa sâu (hiểu triệu chứng ➔ mã bệnh tương ứng).",
        "Bộ lọc an toàn (Safety Filters) loại trừ mã không phù hợp làm chẩn đoán chính.",
        "Bác sĩ duyệt mã nhanh với 1 cú click [✓ Chấp nhận] hoặc [✕ Bỏ qua].",
      ],
    },
    {
      step: 4,
      icon: "sign",
      title: "Ký duyệt & Quản lý Phiên bản",
      badge: "Visual Diff Viewer",
      summary: "Khóa bảo mật bệnh án, tạo con dấu chính thức và lưu trữ nhật ký chỉnh sửa bất biến, hỗ trợ đối chiếu khác biệt trực quan.",
      details: [
        "Con dấu xác thực chính thức sau khi ký duyệt.",
        "Trình so sánh Visual Diff Viewer highlight rõ từng dòng (+) thêm mới / (-) sửa đổi.",
        "Tuân thủ tiêu chuẩn an toàn dữ liệu y tế & bảo vệ PHI.",
      ],
    },
  ];

  return (
    <div className="landing-container">
      {/* 1. Hero Section: Giới thiệu tổng quan */}
      <div className="landing-hero">
        <div className="landing-hero__content">
          <div className="landing-hero__badge">
            <span className="landing-hero__badge-dot" />
            <span>AI Ambient Clinical Documentation · v2.5 Pro</span>
          </div>

          <h1 className="landing-hero__title">
            Trợ lý Thông minh Soạn Ghi chú Lâm sàng & Mã hóa ICD-10
          </h1>

          <p className="landing-hero__sub">
            Giải pháp ghi chú bệnh án tự động hóa dành riêng cho bác sĩ. Chuyển đổi cuộc hội thoại khám bệnh thành hồ sơ SOAP chuẩn hóa, gợi ý mã ICD-10 chính xác và quản lý phiên bản y khoa an toàn, bảo mật.
          </p>

          <div className="landing-hero__actions">
            <Btn
              label="Tạo ca khám mới"
              variant="primary"
              iconEnd="plus"
              onClick={() => openOverlay(<CreateEncounterDialog />)}
            />
            <Btn
              label={demoBusy ? "Đang khởi tạo…" : "Thử ca khám Demo (1-Click)"}
              icon="copilot"
              disabled={demoBusy}
              onClick={() => void createDemoEncounter()}
            />
            <Btn
              label="Từ điển ICD-10"
              icon="icd"
              onClick={() => router.push("/icd")}
            />
          </div>
        </div>
      </div>

      {/* 2. Quy trình 4 bước chuẩn lâm sàng (Interactive Workflow Tour) */}
      <div className="landing-section">
        <div className="landing-section__head">
          <div>
            <div className="landing-section__eyebrow">Quy trình làm việc</div>
            <h2 className="landing-section__title">4 Bước Soạn Bệnh án Tự động</h2>
          </div>
          <p className="landing-section__desc">
            Từ lúc bắt đầu buổi khám đến khi ký duyệt và lưu trữ hồ sơ bệnh án điện tử.
          </p>
        </div>

        <div className="landing-workflow-grid">
          {steps.map((s, idx) => {
            const isActive = activeStep === idx;
            return (
              <div
                key={s.step}
                className={`landing-step-card${isActive ? " is-active" : ""}`}
                onClick={() => setActiveStep(idx)}
              >
                <div className="landing-step-card__top">
                  <div className="landing-step-card__num">{s.step}</div>
                  <Chip label={s.badge} tone={isActive ? "ok" : ""} />
                </div>

                <div className="landing-step-card__title">
                  <Icon name={s.icon} size={18} />
                  <span>{s.title}</span>
                </div>

                <p className="landing-step-card__summary">{s.summary}</p>

                <ul className="landing-step-card__list">
                  {s.details.map((d, i) => (
                    <li key={i}>{d}</li>
                  ))}
                </ul>
              </div>
            );
          })}
        </div>
      </div>

      {/* 3. Điểm nhấn tính năng nâng cao (Modern Medical Pro Features) */}
      <div className="landing-section">
        <div className="landing-section__head">
          <div>
            <div className="landing-section__eyebrow">Công cụ hỗ trợ</div>
            <h2 className="landing-section__title">Tính năng Nâng cao Dành cho Bác sĩ</h2>
          </div>
        </div>

        <div className="landing-feature-grid">
          <div className="landing-feature-card">
            <div className="landing-feature-card__icon landing-feature-card__icon--teal">
              <Icon name="search" size={20} />
            </div>
            <div className="landing-feature-card__title">Command Palette toàn cục (Ctrl + K)</div>
            <p className="landing-feature-card__desc">
              Tìm kiếm tức thì bệnh nhân theo tên, mã hồ sơ, tra cứu nhanh toàn bộ 14,000+ mã ICD-10 và điều hướng nhanh bằng bàn phím.
            </p>
          </div>

          <div className="landing-feature-card">
            <div className="landing-feature-card__icon landing-feature-card__icon--blue">
              <Icon name="history" size={20} />
            </div>
            <div className="landing-feature-card__title">Visual Diff Viewer (Đối chiếu phiên bản)</div>
            <p className="landing-feature-card__desc">
              Xem rõ từng dòng dữ kiện thêm mới (+) màu xanh lá hoặc chỉnh sửa (-) màu đỏ gạch ngang giữa các lần sửa đổi ghi chú SOAP.
            </p>
          </div>

          <div className="landing-feature-card">
            <div className="landing-feature-card__icon landing-feature-card__icon--purple">
              <Icon name="copilot" size={20} />
            </div>
            <div className="landing-feature-card__title">Trợ lý Hỏi đáp Lâm sàng AI (Copilot)</div>
            <p className="landing-feature-card__desc">
              Hỏi đáp trực tiếp với AI về chẩn đoán phân biệt, tương tác thuốc, tóm tắt diễn biến ca khám với ngữ cảnh tự động theo từng tab.
            </p>
          </div>

          <div className="landing-feature-card">
            <div className="landing-feature-card__icon landing-feature-card__icon--rose">
              <Icon name="mic" size={20} />
            </div>
            <div className="landing-feature-card__title">Live Audio Waveform Visualizer</div>
            <p className="landing-feature-card__desc">
              Hiển thị 28 cột sóng âm dao động sống động theo giọng nói bác sĩ kèm đồng hồ đếm thời gian dạng ticker trực quan khi ghi âm.
            </p>
          </div>
        </div>
      </div>

      {/* 4. Bảng phím tắt bàn phím (Keyboard Shortcuts Cheat Sheet) */}
      <div className="landing-section">
        <div className="landing-shortcuts-card">
          <div className="landing-shortcuts-card__head">
            <Icon name="settings" size={18} />
            <span style={{ fontWeight: 700, fontSize: "15px" }}>Phím tắt Bàn phím Thao tác Nhanh</span>
          </div>

          <div className="landing-shortcuts-grid">
            <div className="landing-shortcut-item">
              <div className="landing-shortcut-keys">
                <kbd>Ctrl</kbd> + <kbd>K</kbd>
              </div>
              <span className="landing-shortcut-label">Mở thanh tìm kiếm toàn cục Command Palette</span>
            </div>

            <div className="landing-shortcut-item">
              <div className="landing-shortcut-keys">
                <kbd>Ctrl</kbd> + <kbd>S</kbd>
              </div>
              <span className="landing-shortcut-label">Lưu nhanh bản nháp ghi chú SOAP</span>
            </div>

            <div className="landing-shortcut-item">
              <div className="landing-shortcut-keys">
                <kbd>1</kbd> - <kbd>5</kbd>
              </div>
              <span className="landing-shortcut-label">Chuyển đổi nhanh 5 Tab trong bàn làm việc</span>
            </div>

            <div className="landing-shortcut-item">
              <div className="landing-shortcut-keys">
                <kbd>Esc</kbd>
              </div>
              <span className="landing-shortcut-label">Đóng popup hoặc hủy tìm kiếm nhanh</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
