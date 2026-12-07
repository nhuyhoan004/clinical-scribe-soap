/* components/screens/icd/IcdDetail.tsx — khung chi tiết bên phải của từ điển.
 * ============================================================================
 *
 * Hiện tên vi/en, đường dẫn phân cấp đầy đủ (gồm cả tiểu khối), hướng
 * dẫn mã hóa WHO 2019, và các chip cờ an toàn lâm sàng.
 */

"use client";

import { useEffect, useState } from "react";
import { errorDetail, icdCodeDetail } from "@/lib/api";
import type { IcdCatalogDetail } from "@/lib/types";
import { Btn } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { ErrorState, Skeleton } from "@/components/ui/states";
import { toast } from "@/lib/overlay";

const SAFETY_FLAGS: { key: keyof IcdCatalogDetail; label: string; severity: "danger" | "warn" | "info" }[] = [
  { key: "mortality_only", label: "Chỉ dùng cho nguyên nhân tử vong", severity: "danger" },
  { key: "not_allowed_as_primary", label: "Không được dùng làm bệnh chính", severity: "danger" },
  { key: "discouraged_as_primary", label: "Không khuyến khích dùng làm bệnh chính", severity: "warn" },
  { key: "requires_more_specific_code", label: "Cần mã cụ thể hơn", severity: "warn" },
  { key: "female_specific", label: "Chỉ dùng cho nữ", severity: "info" },
  { key: "male_specific", label: "Chỉ dùng cho nam", severity: "info" },
];

export function IcdDetail({ code }: { code: string | null }) {
  const [detail, setDetail] = useState<IcdCatalogDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!code) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    (async () => {
      try {
        const response = await icdCodeDetail(code);
        if (cancelled) return;
        if (!response.ok) {
          setError(await errorDetail(response, "Không tải được chi tiết mã"));
          setDetail(null);
        } else {
          setDetail(await response.json());
        }
      } catch {
        if (!cancelled) setError("Không gọi được API");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [code]);

  if (!code) {
    return (
      <div className="icddetail__empty">
        <div className="icddetail__empty-icon">
          <Icon name="icd" size={36} />
        </div>
        <div className="icddetail__empty-title">Chi tiết mã ICD-10</div>
        <div className="icddetail__empty-text">
          Chọn một mã bệnh từ danh mục cây hoặc tìm kiếm theo từ khoá để xem hướng dẫn mã hoá WHO, phân loại và cảnh báo an toàn.
        </div>
      </div>
    );
  }

  if (loading) {
    return (
      <div className="icddetail__loading-wrap">
        <Skeleton lines={7} />
      </div>
    );
  }

  if (error) {
    return (
      <div className="icddetail__error-wrap">
        <ErrorState message={error} />
      </div>
    );
  }

  if (!detail) return null;

  const activeFlags = SAFETY_FLAGS.filter((flag) => Boolean(detail[flag.key]));
  const worstSeverity = activeFlags.some((flag) => flag.severity === "danger")
    ? "danger"
    : activeFlags.some((flag) => flag.severity === "warn")
      ? "warn"
      : "info";

  const breadcrumbItems = [
    detail.chapter_name_vi,
    detail.block_name_vi,
    detail.parent_name_vi,
  ].filter((part, index, all) => part && all.indexOf(part) === index);

  return (
    <div className="icddetail">
      {/* Top Breadcrumb Trail */}
      {breadcrumbItems.length > 0 ? (
        <div className="icddetail__nav-trail">
          {breadcrumbItems.map((item, idx) => (
            <span key={item} className="icddetail__trail-item">
              {idx > 0 && <span className="icddetail__trail-sep">›</span>}
              <span>{item}</span>
            </span>
          ))}
        </div>
      ) : null}

      {/* Hero Header Card */}
      <div className="icddetail__hero">
        <div className="icddetail__hero-main">
          <div className="icddetail__hero-top-row">
            <span className="icddetail__code-pill">{detail.code}</span>
            <div className="icddetail__hero-actions">
              <Btn
                size="sm"
                icon="copy"
                label="Sao chép mã"
                onClick={() => {
                  void navigator.clipboard?.writeText(detail.code);
                  toast.success(`Đã sao chép mã: ${detail.code}`);
                }}
              />
              <Btn
                size="sm"
                label="Sao chép đầy đủ"
                onClick={() => {
                  void navigator.clipboard?.writeText(`${detail.code} - ${detail.name_vi}`);
                  toast.success(`Đã sao chép: ${detail.code} - ${detail.name_vi}`);
                }}
              />
            </div>
          </div>
          <h2 className="icddetail__title-vi">{detail.name_vi}</h2>
          {detail.name_en ? (
            <div className="icddetail__title-en">
              <span className="icddetail__en-label">EN</span>
              <span>{detail.name_en}</span>
            </div>
          ) : null}
        </div>
      </div>

      {/* Clinical Safety Alerts Banner */}
      {activeFlags.length > 0 ? (
        <div className={`icddetail__safety-banner icddetail__safety-banner--${worstSeverity}`}>
          <div className="icddetail__safety-header">
            <Icon name="alert" size={16} />
            <span>Lưu ý & Cảnh báo an toàn lâm sàng</span>
          </div>
          <div className="icddetail__safety-list">
            {activeFlags.map((flag) => (
              <div key={flag.key} className="icddetail__safety-item">
                <span className="icddetail__safety-bullet">•</span>
                <span>{flag.label}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* Structured Content Cards */}
      <div className="icddetail__cards-stack">
        {/* WHO 2019 Guidance */}
        {detail.additional_coding_guidance_vi ? (
          <div className="icddetail__card">
            <div className="icddetail__card-header">
              <Icon name="info" size={15} />
              <span>Hướng dẫn mã hóa WHO 2019</span>
            </div>
            <div className="icddetail__card-content icddetail__guidance-text">
              {detail.additional_coding_guidance_vi}
            </div>
          </div>
        ) : null}

        {/* Coding Instructions */}
        {detail.coding_instructions && detail.coding_instructions.length > 0 ? (
          <div className="icddetail__card">
            <div className="icddetail__card-header">
              <Icon name="check" size={15} />
              <span>Chỉ dẫn mã hóa chi tiết</span>
            </div>
            <ul className="icddetail__card-list">
              {detail.coding_instructions.map((inst, i) => (
                <li key={i}>{inst}</li>
              ))}
            </ul>
          </div>
        ) : null}

        {/* Aliases / Synonyms */}
        {detail.aliases_vi && detail.aliases_vi.length > 0 ? (
          <div className="icddetail__card">
            <div className="icddetail__card-header">
              <Icon name="transcript" size={15} />
              <span>Tên gọi khác & Thuật ngữ đồng nghĩa</span>
            </div>
            <div className="icddetail__aliases-tags">
              {detail.aliases_vi.map((alias, i) => (
                <span key={i} className="icddetail__alias-chip">
                  {alias}
                </span>
              ))}
            </div>
          </div>
        ) : null}

        {/* Hierarchy Summary Card */}
        <div className="icddetail__card icddetail__card--subtle">
          <div className="icddetail__card-header">
            <Icon name="filter" size={15} />
            <span>Cấu trúc phân loại hệ thống</span>
          </div>
          <div className="icddetail__meta-grid">
            <div className="icddetail__meta-cell">
              <span className="icddetail__meta-label">Chương</span>
              <span className="icddetail__meta-val">{detail.chapter_name_vi || "—"}</span>
            </div>
            <div className="icddetail__meta-cell">
              <span className="icddetail__meta-label">Khối</span>
              <span className="icddetail__meta-val">{detail.block_name_vi || "—"}</span>
            </div>
            {detail.parent_name_vi ? (
              <div className="icddetail__meta-cell">
                <span className="icddetail__meta-label">Nhóm cấp trên</span>
                <span className="icddetail__meta-val">{detail.parent_name_vi}</span>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}

