/* components/dialogs/EditPatientDialog.tsx — sửa thông tin bệnh nhân gõ sai (luồng THẬT).
 *
 * PATCH /patients/{id}. Không xoá gì — máy chủ tự chụp lại giá trị CŨ vào
 * `patient_versions` trước khi ghi đè.
 */

"use client";

import { useMemo, useState, type ReactNode } from "react";
import { Modal } from "@/components/ui/overlay";
import { Banner } from "@/components/ui/states";
import { Btn } from "@/components/ui/primitives";
import * as api from "@/lib/api";
import { closeLayers, toast } from "@/lib/overlay";
import { useAppState } from "@/providers/AppStateProvider";

export function EditPatientDialog({
  patientId,
  encounterId,
  currentName,
  currentGender,
  currentDateOfBirth,
}: {
  patientId: string;
  encounterId: string;
  currentName: string;
  currentGender: string;
  currentDateOfBirth: string | null;
}) {
  const { loadWorkspace, loadEncounters } = useAppState();
  const [name, setName] = useState(currentName);
  const [gender, setGender] = useState(currentGender);
  const [dateOfBirth, setDateOfBirth] = useState(currentDateOfBirth || "");
  const [message, setMessage] = useState<ReactNode>(null);
  const [submitting, setSubmitting] = useState(false);

  // Chỉ nhận quá khứ tới hiện tại — chọn ngày ở tương lai (ví dụ 2028 lúc còn
  // 2026) sẽ ra tuổi âm.
  const today = useMemo(() => new Date().toISOString().slice(0, 10), []);

  async function submit() {
    const trimmed = name.trim();
    if (!trimmed) {
      setMessage(<Banner text="Tên không được để trống." tone="warn" />);
      return;
    }
    if (dateOfBirth && dateOfBirth > today) {
      setMessage(<Banner text="Ngày sinh không được ở tương lai." tone="warn" />);
      return;
    }
    if (
      trimmed === currentName &&
      gender === currentGender &&
      dateOfBirth === (currentDateOfBirth || "")
    ) {
      closeLayers();
      return;
    }

    setSubmitting(true);
    setMessage(<Banner text="Đang lưu…" tone="info" />);

    try {
      const response = await api.updatePatient(patientId, {
        legal_name: trimmed,
        gender,
        date_of_birth: dateOfBirth || null,
      });
      if (!response.ok) {
        setMessage(<Banner text={await api.errorDetail(response, "Không sửa được thông tin bệnh nhân")} tone="danger" />);
        setSubmitting(false);
        return;
      }
    } catch (error) {
      setMessage(<Banner text={`Không gọi được API: ${(error as Error).message}`} tone="danger" />);
      setSubmitting(false);
      return;
    }

    closeLayers();
    await Promise.all([loadWorkspace(encounterId, true), loadEncounters(true)]);
    toast("Đã lưu thông tin bệnh nhân. Bản cũ được giữ lại, không bị xoá.");
  }

  return (
    <Modal
      title="Sửa thông tin bệnh nhân"
      body={
        <>
          <div className="formgrid">
            <div className="field formgrid__full">
              <span className="field__label">Tên bệnh nhân</span>
              <input
                className="input"
                value={name}
                disabled={submitting}
                onChange={(event) => setName(event.target.value)}
              />
            </div>

            <div className="field">
              <span className="field__label">Giới tính</span>
              <select
                className="select"
                value={gender}
                disabled={submitting}
                onChange={(event) => setGender(event.target.value)}
              >
                <option value="unknown">Chưa rõ</option>
                <option value="male">Nam</option>
                <option value="female">Nữ</option>
                <option value="other">Khác</option>
              </select>
            </div>

            <div className="field">
              <span className="field__label">Ngày sinh</span>
              <input
                className="input"
                type="date"
                max={today}
                value={dateOfBirth}
                disabled={submitting}
                onChange={(event) => setDateOfBirth(event.target.value)}
              />
            </div>

            <div className="field formgrid__full">
              <span className="field__hint">Sửa xong là ghi bản mới; giá trị cũ vẫn được giữ lại, không bị xoá.</span>
            </div>
          </div>
          <div style={{ marginTop: "14px" }}>{message}</div>
        </>
      }
      foot={
        <>
          <Btn label="Huỷ" onClick={closeLayers} />
          <Btn label="Lưu" variant="primary" disabled={submitting} onClick={() => void submit()} />
        </>
      }
    />
  );
}
