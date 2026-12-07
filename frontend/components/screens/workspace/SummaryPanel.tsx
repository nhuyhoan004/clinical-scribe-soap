/* components/screens/workspace/SummaryPanel.tsx — tab Tóm tắt.
 * Toàn bộ trường lấy từ API. */

"use client";

import { Banner } from "@/components/ui/states";
import { DefList, DefRow } from "@/components/ui/lists";
import { Btn } from "@/components/ui/primitives";
import { StatusChip } from "@/components/screens/chips";
import { EditPatientDialog } from "@/components/dialogs/EditPatientDialog";
import { formatDateTime } from "@/lib/format";
import { GENDER_LABELS } from "@/lib/constants";
import { clinicianLabel, patientLabel } from "@/lib/people";
import { openOverlay } from "@/lib/overlay";
import { useAuth } from "@/providers/AuthProvider";
import { useAppState } from "@/providers/AppStateProvider";
import { ApprovedNoteSeal } from "./ApprovedNoteSeal";

export function SummaryPanel() {
  const { isAdmin } = useAuth();
  const { workspace, disclaimer, note } = useAppState();
  const encounter = workspace?.encounter;
  const isApproved = note?.status === "approved";

  return (
    <div className="card__body">
      {isApproved ? <ApprovedNoteSeal /> : null}

      {disclaimer ? (
        <div style={{ marginBottom: "16px" }}>
          <Banner text={disclaimer} tone="info" title="Lưu ý an toàn:" />
        </div>
      ) : null}

      <DefList>
        <DefRow label="Mã ca khám" value={encounter?.id} />
        <DefRow
          label="Bệnh nhân"
          value={
            encounter ? (
              <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                {patientLabel(encounter)}
                {/* Sửa tên gõ sai — chỉ bác sĩ, và chỉ khi tên là PHI thật (không phải
                    mã hồ sơ dự phòng cho admin) mới có gì để sửa. */}
                {!isAdmin && encounter.patient_name ? (
                  <Btn
                    label="Sửa"
                    size="sm"
                    onClick={() =>
                      openOverlay(
                        <EditPatientDialog
                          patientId={encounter.patient_id}
                          encounterId={encounter.id}
                          currentName={encounter.patient_name || ""}
                          currentGender={encounter.patient_gender || "unknown"}
                          currentDateOfBirth={encounter.patient_date_of_birth}
                        />,
                      )
                    }
                  />
                ) : null}
              </span>
            ) : (
              "—"
            )
          }
        />
        <DefRow label="Mã hồ sơ bệnh nhân" value={encounter?.patient_identifier || encounter?.patient_id} />
        <DefRow
          label="Giới tính"
          value={encounter?.patient_gender ? GENDER_LABELS[encounter.patient_gender] || encounter.patient_gender : "—"}
        />
        <DefRow label="Tuổi" value={encounter?.patient_age != null ? String(encounter.patient_age) : "—"} />
        <DefRow label="Bác sĩ phụ trách" value={encounter ? clinicianLabel(encounter) : "—"} />
        <DefRow label="Loại khám" value={encounter?.encounter_type} />
        <DefRow label="Thời điểm khám" value={formatDateTime(encounter?.occurred_at)} />
        <DefRow label="Trạng thái" value={<StatusChip status={encounter?.status} />} />
      </DefList>
    </div>
  );
}
