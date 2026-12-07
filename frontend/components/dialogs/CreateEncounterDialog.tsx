/* components/dialogs/CreateEncounterDialog.tsx — tạo ca khám (luồng THẬT).
 * ============================================================================
 *
 * POST /encounters, rồi POST .../transcripts (hoặc .../recordings) nếu có hội
 * thoại.
 *
 * Bệnh nhân CHỌN từ `GET /patients`, không còn gõ tay UUID. Ô UUID cũ khiến trên
 * thực tế không ai tạo được ca khám: gõ sai một ký tự là 404 "Không tìm thấy bệnh
 * nhân", mà không có chỗ nào để tra ra mã đúng.
 *
 * Ghi âm (trực tiếp hoặc tải tệp) buổi khám giữ NGAY TẠI ĐÂY (không đợi vào bàn
 * làm việc): đây là cách bác sĩ dùng nhiều nhất để có bản ghi ngay khi tạo ca
 * khám, tách thành hai bước sẽ chậm hơn. Cả hai đường ghi âm đều cho ra một
 * `File` rồi gửi qua pipeline Gemini STT có diarization — xem `useAudioRecorder.ts`. Tải TỆP
 * VĂN BẢN có sẵn (.txt/.md/.docx) thì để lại ở tab "Bản ghi" trong bàn làm việc
 * (`AddTranscript.tsx`) — trường hợp này hiếm hơn và không cần có ngay lúc tạo.
 */

"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Modal } from "@/components/ui/overlay";
import { Banner } from "@/components/ui/states";
import { Btn, Chip } from "@/components/ui/primitives";
import { Icon } from "@/components/ui/Icon";
import { Tabs, Toolbar } from "@/components/ui/table";
import * as api from "@/lib/api";
import { closeLayers, toast } from "@/lib/overlay";
import { formatBytes } from "@/lib/format";
import { AUDIO_ACCEPT, audioKindLabel, validateAudioFile } from "@/lib/upload";
import { useAudioRecorder } from "./useAudioRecorder";
import type { Encounter, Patient, RecordingUploadResult } from "@/lib/types";
import { useAppState } from "@/providers/AppStateProvider";

/** datetime-local cần đúng định dạng YYYY-MM-DDTHH:mm theo giờ máy. */
function localNow(): string {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function CreateEncounterDialog() {
  const router = useRouter();
  const { loadEncounters, trackRecordingTranscription } = useAppState();

  const [patientId, setPatientId] = useState("");
  const [patients, setPatients] = useState<Patient[] | null>(null);
  const [patientsError, setPatientsError] = useState<string | null>(null);
  // Lọc theo tên hoặc mã hồ sơ trong danh sách bệnh nhân cũ — chỉ hữu ích khi
  // danh sách dài, nên chỉ hiện ô tìm khi có nhiều hơn một bệnh nhân.
  const [patientSearch, setPatientSearch] = useState("");
  // Bệnh nhân mới hay có sẵn là hai luồng nhập TÁCH BIỆT — chọn trước ở đây rồi
  // trường thứ hai mới đổi hình dạng theo, thay vì hai ô cùng hiện một lúc và ô
  // nào có chữ thì thắng (dễ gõ nhầm cả hai, hoặc quên đã gõ ô nào).
  const [patientMode, setPatientMode] = useState<"existing" | "new">("existing");
  // Tên bệnh nhân mới — chỉ dùng khi `patientMode === "new"`.
  const [newPatientName, setNewPatientName] = useState("");
  const [encounterType, setEncounterType] = useState("Khám mới");
  const [when, setWhen] = useState(localNow);
  const [transcriptText, setTranscriptText] = useState("");
  const [message, setMessage] = useState<ReactNode>(null);
  const [submitting, setSubmitting] = useState(false);
  // Ghi âm buổi khám (BL-013) — tệp chọn ở đây chưa gửi đi được: ca khám chưa
  // tồn tại nên chưa có `/encounters/{id}/recordings` để gọi. Giữ lại, tải lên
  // ngay sau khi tạo xong ca khám — cùng cách đang làm với ô hội thoại.
  const [audioFile, setAudioFile] = useState<File | null>(null);
  // Nếu tạo encounter thành công nhưng upload audio lỗi, giữ ID để nút thử lại
  // không tạo thêm một encounter trùng.
  const [createdEncounterId, setCreatedEncounterId] = useState<string | null>(null);
  const audioFileInputRef = useRef<HTMLInputElement>(null);

  // Ghi âm trực tiếp cho ra đúng một `File` — đưa thẳng vào CÙNG chỗ chứa với
  // tệp chọn tay (`audioFile`), nên phần xem trước/"Bỏ chọn"/nhãn "Sẽ phiên âm
  // sau khi tạo ca khám" bên dưới dùng chung cho cả hai đường.
  const recorder = useAudioRecorder((file) => {
    setMessage(null);
    setAudioFile(file);
  }, { encounterType });

  // Nạp danh sách bệnh nhân khi mở hộp thoại. Tự chọn người đầu tiên: hộp thoại
  // chỉ có một mục đích, và bắt bác sĩ mở danh sách rồi chọn lại đúng người duy
  // nhất trong đó là một bước vô ích.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const response = await api.patients();
        if (cancelled) return;
        if (!response.ok) {
          setPatientsError(await api.errorDetail(response, "Không tải được danh sách bệnh nhân"));
          return;
        }
        const rows: Patient[] = await response.json();
        setPatients(rows);
        setPatientId((current) => current || rows[0]?.id || "");
        // Chưa ai trong danh sách thì chuyển thẳng sang "bệnh nhân mới" — bắt
        // chọn một danh sách rỗng là một bước vô ích.
        if (rows.length === 0) setPatientMode("new");
      } catch (error) {
        if (!cancelled) setPatientsError(`Không gọi được API: ${(error as Error).message}`);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  async function submit() {
    if (recorder.preparing || recorder.recording || recorder.finalizing) {
      setMessage(
        <Banner
          text="Hãy dừng ghi và chờ đến khi tệp audio hiện bên dưới rồi mới tạo ca khám."
          tone="warn"
        />,
      );
      return;
    }

    const typedName = newPatientName.trim();
    let patient = patientId.trim();

    if (!createdEncounterId && patientMode === "new" && !typedName) {
      setMessage(<Banner text="Nhập tên bệnh nhân mới." tone="warn" />);
      return;
    }
    if (!createdEncounterId && patientMode === "existing" && !patient) {
      setMessage(<Banner text="Chọn một bệnh nhân trong danh sách." tone="warn" />);
      return;
    }

    setSubmitting(true);
    setMessage(
      <Banner text={createdEncounterId ? "Đang thử tải audio lại…" : "Đang tạo…"} tone="info" />,
    );

    try {
      let encounterId = createdEncounterId;
      let acceptedRecordingId: string | null = null;

      // Máy chủ tự dùng lại hồ sơ cũ nếu tên đó đã có, nên gõ trùng tên KHÔNG
      // tách một người thành hai hồ sơ. Khi retry upload thì encounter đã tồn tại,
      // bỏ qua toàn bộ nhánh tạo bệnh nhân/ca khám này.
      if (!encounterId && patientMode === "new") {
        const response = await api.createPatient({ legal_name: typedName });
        if (!response.ok) {
          setMessage(<Banner text={await api.errorDetail(response, "Không lập được hồ sơ bệnh nhân")} tone="danger" />);
          setSubmitting(false);
          return;
        }
        const created: Patient = await response.json();
        patient = created.id;
        setMessage(
          <Banner
            text={
              created.reused
                ? `“${created.legal_name}” đã có hồ sơ (${created.patient_identifier}) — dùng lại, không tạo trùng. Đang tạo ca khám…`
                : `Đã lập hồ sơ ${created.patient_identifier} cho “${created.legal_name}”. Đang tạo ca khám…`
            }
            tone="info"
          />,
        );
      }

      if (!encounterId) {
        const response = await api.createEncounter({
          patient_id: patient,
          // Gửi kèm offset để máy chủ hiểu đúng múi giờ.
          occurred_at: new Date(when).toISOString(),
          encounter_type: encounterType.trim() || "Khám mới",
        });
        if (!response.ok) {
          setMessage(<Banner text={await api.errorDetail(response, "Không tạo được ca khám")} tone="danger" />);
          setSubmitting(false);
          return;
        }
        const created: Encounter = await response.json();
        encounterId = created.id;
        setCreatedEncounterId(encounterId);
      }

      // Audio là dữ liệu chính của thao tác này: chỉ rời dialog sau khi endpoint
      // ingest trả payload 202 hợp lệ, nghĩa là file và STT job đã được lưu bền
      // vững. Lỗi mạng/HTTP giữ nguyên File trong state để thử lại.
      if (audioFile) {
        setMessage(
          <Banner text={`Đã tạo ca khám, đang tải “${audioFile.name}” lên…`} tone="info" />,
        );
        const uploaded = await api.uploadRecording(encounterId, audioFile);
        if (!uploaded.ok) {
          const detail = await api.errorDetail(uploaded, "Không tải được tệp ghi âm");
          setMessage(
            <Banner text={`Ca khám đã được tạo nhưng audio chưa được nhận: ${detail}. Bấm thử lại để tải đúng ca này.`} tone="danger" />,
          );
          setSubmitting(false);
          return;
        }
        const accepted = (await uploaded.json()) as Partial<RecordingUploadResult>;
        if (
          accepted.status !== "queued" ||
          !accepted.recording_id ||
          !accepted.job_id ||
          accepted.encounter_id !== encounterId
        ) {
          setMessage(
            <Banner
              text="Ca khám đã được tạo nhưng máy chủ chưa xác nhận lưu audio và STT job. Bấm thử lại."
              tone="danger"
            />,
          );
          setSubmitting(false);
          return;
        }
        acceptedRecordingId = accepted.recording_id;
      }

      // Có hội thoại thì lưu luôn, để bác sĩ sinh SOAP được ngay. Transcript chữ
      // là dữ liệu phụ; audio ở trên đã được xác nhận trước khi tới đây.
      let transcriptWarning = "";
      const raw = transcriptText.trim();
      if (raw) {
        setMessage(<Banner text="Audio đã được nhận, đang lưu bản ghi chữ…" tone="info" />);
        try {
          const saved = await api.createTranscript(encounterId, raw);
          if (!saved.ok) {
            transcriptWarning = await api.errorDetail(saved, "Không lưu được bản ghi");
          }
        } catch (error) {
          transcriptWarning = (error as Error).message;
        }
      }

      closeLayers();
      await loadEncounters(true);
      const encounterDestination = `/encounters/${encodeURIComponent(encounterId)}`;
      if (acceptedRecordingId) {
        // File và job đã được server commit trước khi tới đây. Chuyển về danh
        // sách; AppStateProvider tiếp tục polling ở nền và phát toast hoàn tất,
        // nên đóng dialog/chuyển trang không làm mất tiến trình theo dõi.
        trackRecordingTranscription({
          encounterId,
          recordingId: acceptedRecordingId,
          filename: audioFile?.name,
        });
        router.push("/encounters");
      } else {
        router.push(encounterDestination);
      }
      if (transcriptWarning) toast(`Đã tạo ca khám nhưng bản ghi chữ chưa lưu: ${transcriptWarning}`);
      return;
    } catch (error) {
      setMessage(
        <Banner
          text={
            createdEncounterId
              ? `Audio chưa được tải lên: ${(error as Error).message}. Tệp vẫn được giữ để thử lại.`
              : `Không gọi được API: ${(error as Error).message}`
          }
          tone="danger"
        />,
      );
    }

    setSubmitting(false);
  }

  return (
    <Modal
      title="Ca khám mới"
      wide
      body={
        <>
          <div className="formgrid">
            <div className="field formgrid__full">
              <span className="field__label">Bệnh nhân</span>

              <Tabs
                items={[
                  { key: "existing", label: "Bệnh nhân có sẵn" },
                  { key: "new", label: "Bệnh nhân mới" },
                ]}
                activeKey={patientMode}
                onPick={(key) => setPatientMode(key as "existing" | "new")}
              />

              {patientMode === "existing" ? (
                patientsError ? (
                  <Banner text={patientsError} tone="danger" />
                ) : patients === null ? (
                  <span className="field__hint">Đang tải danh sách bệnh nhân…</span>
                ) : patients.length === 0 ? (
                  <Banner text="Chưa có bệnh nhân nào — chuyển sang tab “Bệnh nhân mới”." tone="info" />
                ) : (
                  <>
                    {patients.length > 1 ? (
                      <div style={{ marginTop: "8px" }}>
                        <Toolbar
                          placeholder="Tìm theo tên hoặc mã hồ sơ…"
                          value={patientSearch}
                          onSearch={setPatientSearch}
                        />
                      </div>
                    ) : null}
                    {(() => {
                      const term = patientSearch.trim().toLowerCase();
                      const filtered = term
                        ? patients.filter((patient) =>
                            [patient.legal_name, patient.patient_identifier]
                              .filter(Boolean)
                              .some((field) => (field as string).toLowerCase().includes(term)),
                          )
                        : patients;

                      if (filtered.length === 0) {
                        return (
                          <div style={{ marginTop: "8px" }}>
                            <Banner text="Không tìm thấy bệnh nhân khớp từ khoá." tone="info" />
                          </div>
                        );
                      }

                      return (
                        <div style={{ maxHeight: "230px", overflowY: "auto", marginTop: "8px" }}>
                          {filtered.map((patient) => (
                            <button
                              key={patient.id}
                              type="button"
                              className={`transcriptpick${patient.id === patientId ? " is-active" : ""}`}
                              disabled={submitting}
                              onClick={() => setPatientId(patient.id)}
                            >
                              <Icon name="user" size={15} />
                              <div style={{ minWidth: 0, textAlign: "left" }}>
                                {/* Tên là PHI nên admin nhận null — khi đó mã hồ sơ là
                                    tất cả những gì hiện được. */}
                                <div className="personrow__name">
                                  {patient.legal_name || patient.patient_identifier}
                                </div>
                                {patient.legal_name ? (
                                  <div className="personrow__sub">{patient.patient_identifier}</div>
                                ) : null}
                              </div>
                            </button>
                          ))}
                        </div>
                      );
                    })()}
                  </>
                )
              ) : (
                // Bệnh nhân mới đến khám. Chỉ đòi TÊN: mã hồ sơ do máy chủ sinh, vì
                // bắt người tiếp nhận tự nghĩ ra mã ngay tại quầy là cách chắc chắn
                // tạo ra mã trùng và mã đánh máy sai.
                <>
                  <input
                    className="input"
                    style={{ marginTop: "8px" }}
                    placeholder="Ví dụ: Nguyễn Văn A"
                    aria-label="Tên bệnh nhân mới"
                    value={newPatientName}
                    disabled={submitting}
                    onChange={(event) => setNewPatientName(event.target.value)}
                  />
                  <span className="field__hint">
                    Tên đã có hồ sơ thì máy chủ tự dùng lại hồ sơ cũ, không tạo trùng.
                  </span>
                </>
              )}
            </div>

            <div className="field">
              <span className="field__label">Loại khám</span>
              <input
                className="input"
                aria-label="Loại khám"
                value={encounterType}
                onChange={(event) => setEncounterType(event.target.value)}
              />
            </div>

            <div className="field">
              <span className="field__label">Thời điểm khám</span>
              <input
                className="input"
                type="datetime-local"
                aria-label="Thời điểm khám"
                value={when}
                onChange={(event) => setWhen(event.target.value)}
              />
            </div>

            <div className="field formgrid__full">
              <span className="field__label">Hội thoại (không bắt buộc)</span>

              <textarea
                className="textarea"
                rows={7}
                placeholder={"Bác sĩ: Chào anh, hôm nay anh thấy thế nào?\nBệnh nhân: Tôi ho nhiều mấy hôm nay…"}
                aria-label="Nội dung hội thoại"
                value={transcriptText}
                onChange={(event) => setTranscriptText(event.target.value)}
              />

              <span className="field__hint">
                Dán nội dung hội thoại nếu có sẵn — lưu xong là sinh SOAP được ngay. Bỏ trống thì ghi âm bên dưới,
                hoặc dán/tải tệp văn bản sau ở tab “Bản ghi” trong bàn làm việc.
              </span>
            </div>

            {/* Ghi âm trực tiếp HOẶC tải tệp ghi âm buổi khám (BL-013) — cả hai
                cùng đổ vào `audioFile`, gửi NGAY SAU khi ca khám được tạo (chưa có
                encounter_id lúc này nên chưa gọi endpoint upload được); máy chủ
                xếp vào cùng pipeline STT với audio tải lên. */}
            <div className="field formgrid__full">
              <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                <span className="field__label">Ghi âm buổi khám (không bắt buộc)</span>
                <span className="field__hint">.mp3, .wav, .m4a, .webm, .mp4, .ogg · tối đa 100 MB</span>
                <span style={{ marginLeft: "auto", display: "flex", gap: "8px" }}>
                  {recorder.supported ? (
                    <Btn
                      label={
                        recorder.preparing
                          ? "Đang mở micro…"
                          : recorder.finalizing
                            ? "Đang tạo tệp…"
                            : recorder.recording
                              ? "Dừng ghi"
                              : "Ghi âm trực tiếp"
                      }
                      icon={recorder.recording ? "stop" : "mic"}
                      variant={recorder.recording ? "danger" : "primary"}
                      size="sm"
                      disabled={submitting || recorder.preparing || recorder.finalizing}
                      onClick={recorder.toggle}
                    />
                  ) : null}
                  <Btn
                    label="Chọn tệp có sẵn"
                    icon="mic"
                    size="sm"
                    disabled={submitting || recorder.preparing || recorder.recording || recorder.finalizing}
                    onClick={() => audioFileInputRef.current?.click()}
                  />
                </span>
              </div>

              {/* Giao diện Sóng âm động trực tiếp khi bác sĩ ghi âm */}
              {recorder.recording ? (
                <div className="waveform-box is-recording" style={{ marginTop: "14px" }}>
                  <div className="waveform-bars">
                    {Array.from({ length: 28 }).map((_, i) => (
                      <span key={i} className="waveform-bar" />
                    ))}
                  </div>
                  <div className="waveform-timer">
                    <span className="rec-pulse-dot" />
                    <span>
                      {String(Math.floor(recorder.seconds / 60)).padStart(2, "0")}:
                      {String(recorder.seconds % 60).padStart(2, "0")}
                    </span>
                  </div>
                  <span style={{ fontSize: "12px", color: "#be123c", marginTop: "6px", fontWeight: 500 }}>
                    Đang ghi âm buổi khám trực tiếp… Bác sĩ nói vào micro và bấm “Dừng ghi” khi hoàn tất.
                  </span>
                  <div
                    aria-live="polite"
                    aria-label="Phiên âm realtime"
                    style={{
                      alignSelf: "stretch",
                      minHeight: "76px",
                      marginTop: "12px",
                      padding: "12px 14px",
                      border: "1px solid #fecdd3",
                      borderRadius: "10px",
                      background: "rgba(255,255,255,.78)",
                      color: recorder.realtimeText ? "#1f2937" : "#9f1239",
                      fontSize: "14px",
                      lineHeight: 1.55,
                      textAlign: "left",
                      whiteSpace: "pre-wrap",
                    }}
                  >
                    {recorder.realtimeText ||
                      (recorder.realtimeStatus === "connecting"
                        ? "Đang khởi tạo Gemini Live…"
                        : recorder.realtimeStatus === "reconnecting"
                          ? "Gemini Live đang kết nối lại; file ghi âm vẫn được lưu an toàn."
                        : recorder.realtimeStatus === "unavailable"
                          ? "Không kết nối được phiên âm realtime. Bản ghi vẫn được lưu để phiên âm chính xác sau khi dừng."
                          : "Đang nghe… Chữ phiên âm realtime sẽ xuất hiện tại đây.")}
                  </div>
                </div>
              ) : null}

              {recorder.status && !recorder.recording ? <span className="field__hint">{recorder.status}</span> : null}
              {recorder.error ? (
                <div style={{ marginTop: "8px" }}>
                  <Banner text={recorder.error} tone="danger" />
                </div>
              ) : null}

              <input
                ref={audioFileInputRef}
                type="file"
                accept={AUDIO_ACCEPT}
                aria-label="Chọn tệp ghi âm"
                style={{ display: "none" }}
                onChange={(event) => {
                  const selected = event.target.files?.[0] ?? null;
                  if (!selected) return setAudioFile(null);
                  const problem = validateAudioFile(selected);
                  if (problem) {
                    setAudioFile(null);
                    setMessage(<Banner text={problem} tone="danger" />);
                    return;
                  }
                  setMessage(null);
                  setAudioFile(selected);
                }}
              />

              {audioFile ? (
                <div className="defrow">
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="defrow__v">{audioFile.name}</div>
                    <div className="card__sub">{`${audioKindLabel(audioFile.name)} · ${formatBytes(audioFile.size)}`}</div>
                  </div>
                  <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                    <Chip label="Sẽ phiên âm sau khi tạo ca khám" tone="warn" />
                    <Btn
                      label="Bỏ chọn"
                      size="sm"
                      disabled={submitting}
                      onClick={() => {
                        setAudioFile(null);
                        if (audioFileInputRef.current) audioFileInputRef.current.value = "";
                      }}
                    />
                  </div>
                </div>
              ) : null}
            </div>
          </div>

          <div style={{ marginTop: "14px" }}>{message}</div>
        </>
      }
      foot={
        <>
          <Btn label="Huỷ" onClick={closeLayers} disabled={submitting} />
          <Btn
            label={createdEncounterId ? "Thử tải audio lại" : "Tạo ca khám"}
            variant="primary"
            icon={createdEncounterId ? "mic" : "plus"}
            disabled={submitting || recorder.preparing || recorder.recording || recorder.finalizing}
            onClick={() => void submit()}
          />
        </>
      }
    />
  );
}
