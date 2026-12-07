/* components/dialogs/CreateUserDialog.tsx — tạo tài khoản (chỉ admin). */

"use client";

import { useState, type ReactNode } from "react";
import { Modal } from "@/components/ui/overlay";
import { Banner } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import { closeLayers, toast } from "@/lib/overlay";
import { useAppState } from "@/providers/AppStateProvider";

export function CreateUserDialog() {
  const { createUser } = useAppState();
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("clinician");
  const [message, setMessage] = useState<ReactNode>(null);
  const [submitting, setSubmitting] = useState(false);

  async function submit() {
    if (!email.trim() || !displayName.trim() || password.length < 12) {
      setMessage(<Banner text="Nhập đủ email, tên hiển thị, và mật khẩu tối thiểu 12 ký tự." tone="warn" />);
      return;
    }

    setSubmitting(true);
    setMessage(<Banner text="Đang tạo…" tone="info" />);

    const error = await createUser({ email: email.trim(), display_name: displayName.trim(), password, role });
    if (error) {
      setMessage(<Banner text={error} tone="danger" />);
      setSubmitting(false);
      return;
    }

    closeLayers();
    toast(`Đã tạo tài khoản cho ${displayName.trim()}`);
  }

  return (
    <Modal
      title="Tạo tài khoản"
      body={
        <>
          <div className="formgrid">
            <div className="field formgrid__full">
              <span className="field__label">Email công vụ</span>
              <input
                className="input"
                type="email"
                placeholder="bacsi@benhvien.vn"
                value={email}
                disabled={submitting}
                onChange={(event) => setEmail(event.target.value)}
              />
            </div>

            <div className="field formgrid__full">
              <span className="field__label">Tên hiển thị</span>
              <input
                className="input"
                placeholder="BS. Nguyễn Văn A"
                value={displayName}
                disabled={submitting}
                onChange={(event) => setDisplayName(event.target.value)}
              />
            </div>

            <div className="field">
              <span className="field__label">Mật khẩu</span>
              <input
                className="input"
                type="password"
                placeholder="Tối thiểu 12 ký tự"
                value={password}
                disabled={submitting}
                onChange={(event) => setPassword(event.target.value)}
              />
            </div>

            <div className="field">
              <span className="field__label">Vai trò</span>
              <select
                className="select"
                value={role}
                disabled={submitting}
                onChange={(event) => setRole(event.target.value)}
              >
                <option value="clinician">Bác sĩ</option>
                <option value="admin">Quản trị viên</option>
              </select>
            </div>
          </div>

          <div style={{ marginTop: "14px" }}>{message}</div>
        </>
      }
      foot={
        <>
          <Btn label="Huỷ" onClick={closeLayers} />
          <Btn label="Tạo tài khoản" variant="primary" icon="plus" disabled={submitting} onClick={() => void submit()} />
        </>
      }
    />
  );
}
