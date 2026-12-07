/* lib/api.ts — lớp gọi API thật và quản lý phiên đăng nhập.
 * ============================================================================
 *
 * Đây là nơi DUY NHẤT chạm tới backend. Hành vi giữ nguyên từ `api.js`: đăng
 * nhập, xoay refresh token một lần duy nhất, thử lại request sau 401, đăng xuất
 * thu hồi phiên ở server.
 *
 * Không nhập dữ liệu mẫu vào đây. Mọi thứ trong file này là dữ liệu thật do
 * backend trả về; phần nguyên mẫu nằm ở `lib/mock.ts`.
 */

import { apiConfig } from "./config";
import type { Tokens } from "./types";

/**
 * Địa chỉ API đến từ `lib/config.ts`, KHÔNG hardcode ở đây.
 *
 * Là hàm chứ không phải hằng số ở đầu module: module này cũng được nạp khi
 * Next.js dựng HTML trên máy chủ, lúc đó chưa có `location` để suy ra địa chỉ.
 */
export function apiBase(): string {
  return apiConfig().base;
}

// Token để trong localStorage: refresh token đi trong body chứ không trong
// cookie httpOnly, vì frontend và API khác origin nên cookie SameSite=Lax không
// được gửi kèm, còn SameSite=None thì bắt buộc HTTPS (không có trên
// http://localhost khi demo). Đánh đổi có ý thức: dính XSS là mất token.
// Xem docs/evidence/BL-004.md, mục "Hạn chế đã biết".
export const store = {
  get access(): string | null {
    if (typeof window === "undefined") return null;
    return localStorage.getItem("accessToken");
  },
  get refresh(): string | null {
    if (typeof window === "undefined") return null;
    return localStorage.getItem("refreshToken");
  },
  save(tokens: Tokens) {
    localStorage.setItem("accessToken", tokens.access_token);
    localStorage.setItem("refreshToken", tokens.refresh_token);
  },
  clear() {
    if (typeof window === "undefined") return;
    localStorage.removeItem("accessToken");
    localStorage.removeItem("refreshToken");
  },
};

/* ---- Nhật ký kỹ thuật ----------------------------------------------------- */

const logLines: string[] = [];
const logListeners: ((snapshot: string) => void)[] = [];

export function log(line: string) {
  logLines.push(`${new Date().toLocaleTimeString("vi-VN")}  ${line}`);
  const snapshot = logLines.slice(-60).join("\n");
  for (const listener of logListeners) listener(snapshot);
}

export function onLog(listener: (snapshot: string) => void) {
  logListeners.push(listener);
  if (logLines.length) listener(logLines.slice(-60).join("\n"));
}

export function clearLog() {
  logLines.length = 0;
  for (const listener of logListeners) listener("");
}

/* ---- Vòng đời phiên ------------------------------------------------------- */

// Nhiều request cùng gặp 401 thì chỉ được refresh MỘT lần: refresh token xoay
// vòng, hai lời gọi song song sẽ khiến cái thứ hai gửi token đã bị thu hồi và bị
// coi là token bị đánh cắp -> server cắt sạch phiên.
let refreshInFlight: Promise<boolean> | null = null;

// Provider đăng ký hàm này để đưa người dùng về màn hình đăng nhập khi phiên hết
// hiệu lực. Tách ra để api.ts không cần biết gì về React hay DOM.
let onSessionLost: (message: string) => Promise<void> | void = async () => { };

export function setSessionLostHandler(handler: (message: string) => Promise<void> | void) {
  onSessionLost = handler;
}

async function refreshTokens(): Promise<boolean> {
  if (!store.refresh) return false;
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      log("POST /auth/refresh (access token hết hạn)");
      const response = await fetch(`${apiBase()}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: store.refresh }),
      });
      if (!response.ok) {
        log(`  -> ${response.status}: phiên hết hiệu lực`);
        return false;
      }
      store.save(await response.json());
      log("  -> 200: đã có access token mới, thử lại request cũ");
      return true;
    })().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

export async function request(path: string, options: RequestInit = {}, allowRefresh = true): Promise<Response> {
  const headers: Record<string, string> = { ...((options.headers as Record<string, string>) || {}) };
  if (store.access) headers.Authorization = `Bearer ${store.access}`;
  const response = await fetch(`${apiBase()}${path}`, { ...options, headers });
  log(`${options.method || "GET"} ${path} -> ${response.status}`);

  if (response.status === 401 && allowRefresh) {
    const refreshed = await refreshTokens();
    if (refreshed) return request(path, options, false);
    await onSessionLost("Phiên đăng nhập đã kết thúc, vui lòng đăng nhập lại.");
  }
  return response;
}

/** Đọc `detail` của FastAPI mà không để lộ payload lỗi thô ra giao diện. */
export async function errorDetail(response: Response, fallback: string): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
  } catch {
    /* body rỗng hoặc không phải JSON — dùng câu mặc định */
  }
  return `${fallback} (HTTP ${response.status})`;
}

/* ---- Các endpoint có thật ------------------------------------------------- */

export async function login(email: string, password: string) {
  log("POST /auth/login");
  const response = await fetch(`${apiBase()}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  const body = await response.json().catch(() => ({}));
  log(`  -> ${response.status}`);
  return { response, body } as { response: Response; body: Record<string, unknown> };
}

export async function logout() {
  const refreshToken = store.refresh;
  store.clear();
  if (!refreshToken) return;
  await fetch(`${apiBase()}/auth/logout`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  }).catch(() => { });
  log("POST /auth/logout -> phiên đã bị thu hồi ở server");
}

/** POST/PATCH có body JSON. Vẫn đi qua `request` nên giữ nguyên cơ chế gắn token
 *  và tự refresh khi gặp 401. */
const send = (path: string, method: string, body: unknown) =>
  request(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const me = () => request("/auth/me");

/** Bác sĩ đổi tuỳ chọn của chính mình. Trả về bản ghi người dùng đã cập nhật. */
export const updateMyPreferences = (payload: { review_profile: "strict" | "minimal" }) =>
  send("/auth/me/preferences", "PATCH", payload);
export const encounters = () => request("/encounters");
/** Dashboard vận hành admin: chỉ trả số đếm tổng hợp, không có PHI. */
export function adminAnalytics({ fromAt, toAt }: { fromAt: string; toAt: string }) {
  const params = new URLSearchParams({ from_at: fromAt, to_at: toAt });
  return request(`/admin/analytics?${params.toString()}`);
}
/** Bệnh nhân để chọn khi tạo ca khám — thay cho việc bắt gõ tay UUID. */
export const patients = () => request("/patients");

/**
 * Tạo bệnh nhân từ tên gõ tay.
 *
 * Máy chủ trả 200 kèm `reused: true` nếu tên đó đã có hồ sơ, 201 nếu tạo mới —
 * nên gọi hàm này hai lần với cùng một tên KHÔNG sinh ra hai bệnh nhân.
 */
export const createPatient = (payload: { legal_name: string; gender?: string }) =>
  send("/patients", "POST", payload);
export const encounter = (id: string) => request(`/encounters/${encodeURIComponent(id)}`);
export const transcripts = (encounterId: string) =>
  request(`/encounters/${encodeURIComponent(encounterId)}/transcripts`);
export const transcript = (id: string) => request(`/transcripts/${encodeURIComponent(id)}`);
export const disclaimer = () => request("/notes/disclaimer");
export const noteBanner = (noteId: string) => request(`/notes/${encodeURIComponent(noteId)}/banner`);

/* ---- Bổ sung sau khi merge origin/main ----------------------------------- */

// BL-010: tạo và cập nhật ca khám.
export const createEncounter = (payload: { patient_id: string; occurred_at: string; encounter_type: string }) =>
  send("/encounters", "POST", payload);
export const updateEncounter = (id: string, payload: { status: string }) =>
  send(`/encounters/${encodeURIComponent(id)}`, "PATCH", payload);
export const deleteEncounter = (id: string) =>
  request(`/encounters/${encodeURIComponent(id)}`, { method: "DELETE" });

// BL-011: dán transcript thô, server tự chuẩn hoá.
export const createTranscript = (encounterId: string, rawContent: string) =>
  send(`/encounters/${encodeURIComponent(encounterId)}/transcripts`, "POST", { raw_content: rawContent });

/**
 * BL-012: tải tệp transcript (.txt/.md/.docx) lên một ca khám.
 *
 * KHÔNG tự đặt `Content-Type`: multipart cần một `boundary` mà chỉ trình duyệt
 * sinh đúng được. `request()` chỉ thêm `Authorization`, nên header do fetch tự
 * đặt từ `FormData` được giữ nguyên — và vì `FormData` gửi lại được, cơ chế thử
 * lại sau 401 (xoay refresh token) vẫn hoạt động y như các endpoint khác.
 */
export const uploadTranscript = (encounterId: string, file: File) => {
  const form = new FormData();
  form.append("file", file);
  return request(`/encounters/${encodeURIComponent(encounterId)}/transcripts/upload`, {
    method: "POST",
    body: form,
  });
};

/**
 * BL-013: tải ghi âm buổi khám (.mp3/.wav/.m4a/.webm/.mp4/.ogg), máy chủ phiên
 * âm theo pipeline Gemini có diarization ở worker. Request chỉ ingest và xếp job nên
 * trả 202 nhanh; giao diện theo dõi qua `recordingTranscription`.
 */
export const uploadRecording = (encounterId: string, file: File) => {
  const form = new FormData();
  form.append("file", file);
  return request(`/encounters/${encodeURIComponent(encounterId)}/recordings`, {
    method: "POST",
    body: form,
  });
};

/** Sửa chữ của một lượt thoại. Chỉ chữ — mốc thời gian và vai giữ nguyên. */
export const updateUtteranceText = (transcriptId: string, utteranceId: string, text: string) =>
  send(
    `/transcripts/${encodeURIComponent(transcriptId)}/utterances/${encodeURIComponent(utteranceId)}`,
    "PATCH",
    { text },
  );

export const recordingTranscription = (recordingId: string) =>
  request(`/recordings/${encodeURIComponent(recordingId)}/transcription`);

/**
 * Cấp token một lần cho kết nối browser -> Gemini Live. API key dài hạn không
 * bao giờ đi xuống frontend; token trả về bị khóa vào VERBATIM và vocabulary
 * của đúng session này.
 */
export const createRealtimeSttSession = (payload: {
  encounter_id?: string;
  encounter_type?: string;
  medical_hints?: string[];
}) => send("/stt/realtime/session", "POST", payload);

/** URL audio cần fetch có Authorization; dùng helper này thay vì lộ storage path. */
export const recordingAudio = (recordingId: string) =>
  request(`/recordings/${encodeURIComponent(recordingId)}/audio`);

// BL-050: đọc và sửa 4 khối SOAP.
export const note = (noteId: string) => request(`/notes/${encodeURIComponent(noteId)}`);
/** Tải PDF từ snapshot bất biến được tạo lúc bác sĩ ký duyệt. */
export const notePdf = (noteId: string) => request(`/notes/${encodeURIComponent(noteId)}/pdf`);
export const updateNote = (noteId: string, payload: Record<string, string>) =>
  send(`/notes/${encodeURIComponent(noteId)}`, "PATCH", payload);

/** Lịch sử phiên bản của note — mỗi lần sửa hoặc ký đều để lại một bản snapshot. */
export const noteVersions = (noteId: string) => request(`/notes/${encodeURIComponent(noteId)}/versions`);

/** Câu SOAP -> dữ kiện nguồn trong transcript, để bấm câu là nhảy tới đúng lượt thoại (BL-051). */
export const noteSourceMap = (noteId: string) => request(`/notes/${encodeURIComponent(noteId)}/source-map`);

// Sửa thông tin bệnh nhân gõ sai — TẠO BẢN MỚI đè lên, không xoá; xem
// GET .../versions để tra lại bản trước khi sửa.
export const updatePatient = (
  patientId: string,
  payload: { legal_name?: string; gender?: string; date_of_birth?: string | null },
) => send(`/patients/${encodeURIComponent(patientId)}`, "PATCH", payload);
export const patientVersions = (patientId: string) => request(`/patients/${encodeURIComponent(patientId)}/versions`);

// Agent LangGraph. Gửi kèm MÃ ca khám để server tự nạp bối cảnh (bệnh án không
// đi qua đường này — xem ghi chú ở ChatRequest phía backend).
export const chat = (message: string, encounterId?: string | null) =>
  send("/chat", "POST", encounterId ? { message, encounter_id: encounterId } : { message });

/* ---- Note đã lưu (BL-016, BL-053, BL-054, BL-055) ------------------------- */

/**
 * Sinh bản nháp note từ transcript và LƯU lại.
 *
 * `force: false` mà ca khám đã có bản nháp thì máy chủ trả `already_exists` kèm
 * note cũ và KHÔNG chạy lại agent — nên đây cũng là cách mở lại bản nháp đã lưu.
 */
export const generateNote = (encounterId: string, force = false) =>
  send(`/encounters/${encodeURIComponent(encounterId)}/notes`, "POST", { force });

/**
 * Note đã lưu của một ca khám, mới nhất trước.
 *
 * Đây là đường để mở lại bản nháp sau khi tải lại trang. Phải là GET chứ không
 * dùng `generateNote(id, false)`: với ca khám chưa có note thì POST chạy agent
 * thật, tức là chỉ mở lại tab cũng tốn một lượt gọi LLM.
 */
export const encounterNotes = (encounterId: string) =>
  request(`/encounters/${encodeURIComponent(encounterId)}/notes`);

/** BL-054: lưu 4 khối SOAP bác sĩ vừa sửa. */
export const saveNoteContent = (
  noteId: string,
  payload: { subjective?: string; objective?: string; assessment?: string; plan?: string },
) => send(`/notes/${encodeURIComponent(noteId)}`, "PATCH", payload);

/** Bỏ bản nháp để soạn lại. Xoá MỀM phía máy chủ — xem DELETE /notes/{id}. */
export const deleteNote = (noteId: string) =>
  request(`/notes/${encodeURIComponent(noteId)}`, { method: "DELETE" });

export const noteChecklist = (noteId: string) => request(`/notes/${encodeURIComponent(noteId)}/checklist`);
export const acknowledgeChecklistItem = (noteId: string, itemId: string) =>
  send(`/notes/${encodeURIComponent(noteId)}/checklist/${encodeURIComponent(itemId)}/acknowledge`, "POST", {});

export const noteIcdSuggestions = (noteId: string) =>
  request(`/notes/${encodeURIComponent(noteId)}/icd-suggestions`);
export const decideIcdSuggestion = (noteId: string, suggestionId: string, decision: string) =>
  send(
    `/notes/${encodeURIComponent(noteId)}/icd-suggestions/${encodeURIComponent(suggestionId)}/decision`,
    "POST",
    { decision },
  );
export const addIcdSuggestion = (noteId: string, code: string) =>
  send(`/notes/${encodeURIComponent(noteId)}/icd-suggestions`, "POST", { code });

// Từ điển ICD (BL-023) — dữ liệu tham chiếu, không phải PHI.
export const icdChapters = () => request("/icd/chapters");
export function icdTree({ chapter, block, group }: { chapter?: string; block?: string; group?: string }) {
  const params = new URLSearchParams();
  if (group) params.set("group", group);
  else if (block) params.set("block", block);
  else if (chapter) params.set("chapter", chapter);
  return request(`/icd/tree?${params.toString()}`);
}
export function icdSearch({ q, limit, offset }: { q: string; limit: number; offset: number }) {
  const params = new URLSearchParams({ q, limit: String(limit), offset: String(offset) });
  return request(`/icd/search?${params.toString()}`);
}
export const icdCodeDetail = (code: string) => request(`/icd/codes/${encodeURIComponent(code)}`);

/** BL-055: ký duyệt. Máy chủ vẫn kiểm lại checklist và ICD từ CSDL, không tin client. */
export const signNote = (
  noteId: string,
  attest: { reviewedContent: boolean; reviewedIcd: boolean },
) =>
  send(`/notes/${encodeURIComponent(noteId)}/sign`, "POST", {
    reviewed_content: attest.reviewedContent,
    reviewed_icd: attest.reviewedIcd,
  });

/**
 * Chạy workflow lâm sàng trên bản ghi mới nhất của ca khám để sinh SOAP.
 * Nhiều lượt gọi LLM (trích dữ kiện -> soạn SOAP -> tra ICD) nên có thể mất
 * hàng chục giây; phía gọi phải hiện trạng thái đang chạy.
 */
export const soapDraft = (encounterId: string) =>
  send(`/encounters/${encodeURIComponent(encounterId)}/soap-draft`, "POST", {});

// Quản lý tài khoản — chỉ admin gọi được, backend tự chặn nếu không phải.
export const users = () => request("/auth/users");
export const createUser = (payload: { email: string; display_name: string; password: string; role: string }) =>
  send("/auth/users", "POST", payload);
export const setUserActive = (userId: string, isActive: boolean) =>
  send(`/auth/users/${encodeURIComponent(userId)}`, "PATCH", { is_active: isActive });
export const deleteUser = (userId: string) =>
  request(`/auth/users/${encodeURIComponent(userId)}`, { method: "DELETE" });

export function auditLogs({ action, limit }: { action: string; limit: number }) {
  const params = new URLSearchParams({ limit: String(limit) });
  if (action) params.set("action", action);
  return request(`/audit-logs?${params.toString()}`);
}

/** `/status` là endpoint công khai, gọi thẳng không kèm token. */
export async function status() {
  const response = await fetch(`${apiBase()}/status`);
  log(`GET /status -> ${response.status}`);
  return response;
}
