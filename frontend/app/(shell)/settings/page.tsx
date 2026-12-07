/* app/(shell)/settings/page.tsx — Hồ sơ & cài đặt.
 * ============================================================================
 *
 * Hồ sơ, chẩn đoán kết nối và "Mức rà soát bản nháp" là dữ liệu THẬT.
 *
 * Khối "Tuỳ chọn khác" bên dưới vẫn là nguyên mẫu: ba công tắc còn lại chưa có
 * endpoint lưu, và hai trong ba mô tả hành vi hệ thống chưa có. Chúng giữ nhãn
 * Demo cho tới khi được cài đặt thật hoặc gỡ bỏ.
 */

"use client";

import { useState } from "react";
import { Card, PageHead } from "@/components/ui/layout";
import { Banner } from "@/components/ui/states";
import { Avatar, Btn, Chip, DemoChip } from "@/components/ui/primitives";
import { DefList, DefRow } from "@/components/ui/lists";
import { ROLE_LABELS } from "@/lib/constants";
import { formatDateTime } from "@/lib/format";
import * as api from "@/lib/api";
import { apiBase } from "@/lib/api";
import { apiConfig } from "@/lib/config";
import { useAuth, useUser } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";
import { toast } from "@/lib/overlay";
import type { User } from "@/lib/types";

const REVIEW_PROFILE_COPY = {
  strict: {
    label: "Chặt (mặc định)",
    desc: "Dữ kiện trợ lý chưa chắc chắn được giữ NGOÀI bản nháp và liệt kê thành mục cần kiểm.",
  },
  minimal: {
    label: "Tối giản",
    desc: "Giữ chúng LẠI trong bản nháp kèm dấu “cần rà soát”, và chỉ hỏi khi thiếu Chẩn đoán hoặc Chỉ định.",
  },
} as const;

export default function SettingsPage() {
  const user = useUser();
  const { applyUser } = useAuth();
  const { prefs, togglePref, apiOnline, checkStatus, signOut } = useAppState();
  const config = apiConfig();
  const [savingProfile, setSavingProfile] = useState(false);

  const isMinimal = user.review_profile === "minimal";

  async function setReviewProfile(next: "strict" | "minimal") {
    if (savingProfile || next === user.review_profile) return;
    setSavingProfile(true);
    try {
      const response = await api.updateMyPreferences({ review_profile: next });
      if (!response.ok) {
        toast(await api.errorDetail(response, "Không lưu được tuỳ chọn"));
        return;
      }
      applyUser((await response.json()) as User);
      toast(
        next === "minimal"
          ? "Đã chuyển sang mức rà soát tối giản. Áp dụng cho bản nháp sinh từ giờ trở đi."
          : "Đã trở lại mức rà soát chặt. Áp dụng cho bản nháp sinh từ giờ trở đi.",
      );
    } catch (error) {
      toast(`Không gọi được API: ${(error as Error).message}`);
    } finally {
      setSavingProfile(false);
    }
  }

  return (
    <>
      <PageHead title="Hồ sơ & cài đặt" sub="Thông tin tài khoản và tuỳ chọn trợ lý." />

      <div className="grid grid--1-2">
        {/* Hồ sơ — dữ liệu THẬT từ /auth/me. */}
        <Card
          head={{ title: "Tài khoản", sub: "Dữ liệu từ /auth/me", divided: true }}
          body={
            <>
              <div style={{ display: "flex", alignItems: "center", gap: "14px", marginBottom: "18px" }}>
                <Avatar name={user.display_name} size="lg" />
                <div>
                  <div className="card__eyebrow">{ROLE_LABELS[user.role] || user.role}</div>
                  <div style={{ fontSize: "17px", fontWeight: 700 }}>{user.display_name}</div>
                  <div className="card__sub">{user.email}</div>
                </div>
              </div>

              <DefList>
                <DefRow label="Vai trò" value={<Chip label={ROLE_LABELS[user.role] || user.role} tone="brand" />} />
                <DefRow
                  label="Trạng thái"
                  value={
                    user.is_active ? (
                      <Chip label="Đang hoạt động" tone="ok" />
                    ) : (
                      <Chip label="Đã vô hiệu hoá" tone="danger" />
                    )
                  }
                />
                {/* Địa chỉ API cố tình KHÔNG lặp ở đây: thẻ "Chẩn đoán kết nối" bên
                    cạnh đã hiện đủ, mà cột này hẹp nên URL bị ngắt giữa từ. */}
                <DefRow label="Đăng nhập gần nhất" value={formatDateTime(user.last_login_at)} />
              </DefList>

              <div style={{ marginTop: "18px" }}>
                <Btn label="Đăng xuất" variant="danger" icon="logout" onClick={() => void signOut()} />
              </div>
            </>
          }
        />

        <div className="stack">
          {/* Mức rà soát — dữ liệu THẬT, lưu trên tài khoản của chính bác sĩ. */}
          <Card
            head={{
              title: "Mức rà soát bản nháp",
              sub: "Lưu trên tài khoản của bạn — không ảnh hưởng bác sĩ khác",
              divided: true,
            }}
            body={
              <>
                <div className="defrow">
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="defrow__v">{REVIEW_PROFILE_COPY.minimal.label}</div>
                    <div className="card__sub">{REVIEW_PROFILE_COPY.minimal.desc}</div>
                  </div>
                  <input
                    className="check"
                    type="checkbox"
                    checked={isMinimal}
                    disabled={savingProfile}
                    aria-label={REVIEW_PROFILE_COPY.minimal.label}
                    onChange={(event) => void setReviewProfile(event.target.checked ? "minimal" : "strict")}
                  />
                </div>
                <div style={{ marginTop: "12px" }}>
                  <Banner
                    text={
                      isMinimal
                        ? "Đang ở mức tối giản. Bản nháp đã sinh trước đó vẫn hiển thị theo mức lúc chúng được tạo."
                        : "Đang ở mức chặt — đây là luồng mặc định. Tắt công tắc này lại bất cứ lúc nào."
                    }
                    tone="info"
                  />
                </div>
              </>
            }
          />

          {/* Ba công tắc còn lại — vẫn là nguyên mẫu. */}
          <Card
            head={{ title: "Tuỳ chọn khác", tools: [<DemoChip key="demo" />], divided: true }}
            body={prefs.map((pref, index) => (
              <div className="defrow" key={pref.key}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="defrow__v">{pref.label}</div>
                  <div className="card__sub">{pref.desc}</div>
                </div>
                <input
                  className="check"
                  type="checkbox"
                  checked={pref.on}
                  aria-label={pref.label}
                  onChange={(event) => togglePref(index, event.target.checked)}
                />
              </div>
            ))}
          />

          {/* Chẩn đoán kết nối — dữ liệu THẬT. */}
          <Card
            head={{ title: "Chẩn đoán kết nối", sub: "Kiểm tra endpoint công khai /status", divided: true }}
            body={
              <>
                <DefList>
                  <DefRow label="Địa chỉ API" value={apiBase()} />
                  <DefRow label="Nguồn cấu hình" value={config.source || "mặc định"} />
                  <DefRow
                    label="Trạng thái"
                    value={
                      apiOnline === null ? (
                        <Chip label="Đang kiểm tra…" />
                      ) : apiOnline ? (
                        <Chip label="Kết nối được" tone="ok" />
                      ) : (
                        <Chip label="Không kết nối được" tone="danger" />
                      )
                    }
                  />
                </DefList>

                {config.warning ? (
                  <div style={{ marginTop: "14px" }}>
                    <Banner text={config.warning} tone="danger" />
                  </div>
                ) : null}

                <div style={{ marginTop: "16px" }}>
                  <Btn label="Kiểm tra lại" icon="refresh" size="sm" onClick={() => void checkStatus()} />
                </div>
              </>
            }
          />
        </div>
      </div>
    </>
  );
}
