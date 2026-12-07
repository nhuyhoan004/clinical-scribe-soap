/* app/login/page.tsx — màn hình đăng nhập.
 * ============================================================================
 *
 * Đây là luồng nối backend THẬT (POST /auth/login), không phải nguyên mẫu — nên
 * không gắn nhãn "Demo UI".
 */

"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Banner } from "@/components/ui/states";
import { useAuth } from "@/providers/AuthProvider";
import { apiBase } from "@/lib/api";

const DEMO_CLINICIAN = {
  email: "bs.an@clinic.example",
  password: "demo-doi-mat-khau-ngay",
};

const DEMO_ADMIN = {
  email: "admin@clinic.example",
  password: "demo-doi-mat-khau-ngay",
};

export default function LoginPage() {
  const router = useRouter();
  const { status, notice, setNotice, signIn } = useAuth();
  const [submitting, setSubmitting] = useState(false);

  // Đã đăng nhập rồi thì chuyển sang màn hình tổng quan /.
  useEffect(() => {
    if (status === "ready") router.replace("/");
  }, [status, router]);

  // Trong lúc chưa biết đã đăng nhập chưa thì không vẽ gì — bản tĩnh cũng để cả
  // hai màn hình ở trạng thái `hidden` cho tới khi boot() xong.
  if (status !== "anon") return null;

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();

    const form = new FormData(event.currentTarget);
    const email = String(form.get("email") || "").trim();
    const password = String(form.get("password") || "");

    if (!email || !password) {
      setNotice({ text: "Nhập đủ email và mật khẩu.", kind: "danger" });
      return;
    }

    setSubmitting(true);
    setNotice(null);

    const error = await signIn(email, password);
    if (error) {
      setNotice({ text: error, kind: "danger" });
      setSubmitting(false);
    }
    // Không có lỗi: `status` chuyển sang "ready" và effect trên đưa sang Tổng
    // quan, nên cứ để nút ở trạng thái "Đang đăng nhập…" cho tới lúc chuyển trang.
  }

  async function signInAs(credentials: { email: string; password: string }) {
    setSubmitting(true);
    setNotice(null);
    const error = await signIn(credentials.email, credentials.password);
    if (error) {
      setNotice({ text: error, kind: "danger" });
      setSubmitting(false);
    }
  }

  return (
    <main id="login" className="login">
      {/* Nền + hoạ tiết trang trí: cùng dải màu thương hiệu như bản trước, chỉ
       * không còn tách thành cột riêng — giờ nằm phía sau khung đăng nhập. */}
      <svg className="login__pulse" viewBox="0 0 600 80" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 40h180l14-26 18 52 16-40 14 22 12-8h50l14-18 16 36 14-28 12 10h240" />
      </svg>

      <div className="login__content">
        <p className="login__tagline">
          Ghi chú lâm sàng chính xác hơn,
          <br />
          <span>ít thời gian gõ máy hơn.</span>
        </p>

        <section className="login__card">
          <div className="login__brand" style={{ display: "flex", justifyContent: "center", marginBottom: "16px" }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/logo-soapy.svg"
              alt="Soapy"
              style={{ height: "42px", width: "auto", display: "block" }}
            />
          </div>

          <h1 className="login__title">Đăng nhập</h1>
          <p className="login__sub">Dùng tài khoản bệnh viện để mở bàn làm việc ghi chú lâm sàng.</p>

          <form id="login-form" className="login__fields" noValidate onSubmit={onSubmit}>
            <div className="field">
              <label className="field__label" htmlFor="email">
                Email công vụ
              </label>
              <input
                id="email"
                className="input"
                type="email"
                name="email"
                autoComplete="username"
                placeholder="bacsi@benhvien.vn"
                required
              />
            </div>

            <div className="field">
              <label className="field__label" htmlFor="password">
                Mật khẩu
              </label>
              <input
                id="password"
                className="input"
                type="password"
                name="password"
                autoComplete="current-password"
                placeholder="Nhập mật khẩu"
                required
              />
            </div>

            {notice ? (
              <div id="login-msg" role="alert" aria-live="polite">
                <Banner text={notice.text} tone={notice.kind} />
              </div>
            ) : null}

            <button id="login-submit" className="btn btn--primary" type="submit" disabled={submitting}>
              {submitting ? "Đang đăng nhập…" : "Đăng nhập"}
            </button>

            <div style={{ display: "flex", gap: "8px" }}>
              <button
                className="btn"
                type="button"
                style={{ flex: 1 }}
                disabled={submitting}
                onClick={() => void signInAs(DEMO_CLINICIAN)}
              >
                Vào demo ngay
              </button>
              <button
                className="btn"
                type="button"
                style={{ flex: 1 }}
                disabled={submitting}
                onClick={() => void signInAs(DEMO_ADMIN)}
              >
                Vào demo Admin
              </button>
            </div>
          </form>

          <p className="login__foot" style={{ marginTop: "12px" }}>
            Tài khoản demo: <strong>BS. Nguyễn An</strong> · <strong>Quản trị viên</strong>
          </p>

          <p className="login__foot">
            Máy chủ API: <span id="login-api">{apiBase()}</span>
          </p>

          <p className="login__foot">
            <Link href="/welcome">Tìm hiểu về Soapy →</Link>
          </p>
        </section>

        <div className="login__trust">
          <div className="login__trust-item">
            <b>SOAP</b>
            <span>Cấu trúc chuẩn</span>
          </div>
          <div className="login__trust-item">
            <b>ICD-10</b>
            <span>Gợi ý mã bệnh</span>
          </div>
          <div className="login__trust-item">
            <b>Ký số</b>
            <span>Có vết kiểm toán</span>
          </div>
        </div>
      </div>
    </main>
  );
}
