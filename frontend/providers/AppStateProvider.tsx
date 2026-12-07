/* providers/AppStateProvider.tsx — trạng thái ứng dụng và mọi lệnh nạp dữ liệu.
 * ============================================================================
 *
 * Đây là port của object `state` + nhóm hàm "Nạp dữ liệu THẬT" trong `app.js`.
 * Giữ nguyên một chỗ chứa trạng thái duy nhất thay vì rải state vào từng trang,
 * vì phần lớn trạng thái được nhiều màn hình cùng đọc: danh sách ca khám vừa
 * nuôi bảng Ca khám, vừa nuôi số đếm trên điều hướng, vừa nuôi bốn ô chỉ số ở
 * Tổng quan.
 *
 * Ranh giới dữ liệu (giữ đúng như bản tĩnh):
 *   • THẬT  — đăng nhập, phiên, /auth/me, danh sách & chi tiết ca khám,
 *             transcript, bản nháp SOAP, chat, nhật ký kiểm toán.
 *   • DEMO  — tuỳ chọn trợ lý (`lib/mock.ts`), LUÔN kèm nhãn
 *             "Demo UI — API integration pending".
 */

"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useRouter } from "next/navigation";
import * as api from "@/lib/api";
import { closeLayers, toast } from "@/lib/overlay";
import { PREFERENCES, type Preference } from "@/lib/mock";
import { sttFailureMessage } from "@/lib/upload";
import {
  ENCOUNTER_STATUS,
  SOAP_SUBSECTION_TITLES,
  type SoapKey,
  type WorkTabKey,
} from "@/lib/constants";
import type {
  ApiError,
  ChatResponse,
  Encounter,
  GenerateNoteResponse,
  IcdSuggestionItem,
  MissingFieldChecklist,
  NoteBanner,
  NoteDetail,
  NoteSourceMap,
  NoteSourceTurnItem,
  RecordingTranscriptionResult,
  SoapDraftResponse,
  SoapDraftItem,
  TranscriptDetail,
  TranscriptSummary,
  User,
} from "@/lib/types";
import { useAuth } from "./AuthProvider";

/** Một lượt tin trong khung trợ lý. `pending` là tin tạm "đang hỏi". */
export type ChatMessage = {
  from: "me" | "ai";
  text: string;
  cite?: string;
  pending?: boolean;
  error?: boolean;
  policy?: boolean;
};

function formatSoapDraftItems(items: SoapDraftItem[]): string {
  const lines: string[] = [];
  let previousSubsection: SoapDraftItem["subsection"] = null;
  for (const item of items) {
    if (item.subsection && item.subsection !== previousSubsection) {
      lines.push(SOAP_SUBSECTION_TITLES[item.subsection]);
    }
    lines.push(item.text);
    previousSubsection = item.subsection;
  }
  return lines.join("\n");
}

export type WorkspaceState = {
  id: string;
  loading: boolean;
  encounter: Encounter | null;
  error: ApiError | null;
  transcripts: TranscriptSummary[] | null;
  transcriptsError: string | null;
  selectedTranscriptId: string | null;
  transcriptDetail: TranscriptDetail | null;
  transcriptDetailError: string | null;
  soapDraft: SoapDraftResponse | null;
  soapDraftLoading: boolean;
  soapDraftError: string | null;
};

export type AuditState = {
  rows: AuditRow[] | null;
  loading: boolean;
  error: ApiError | null;
  action: string;
  limit: number;
};

type AuditRow = import("@/lib/types").AuditLog;

export type UsersState = {
  rows: User[] | null;
  loading: boolean;
  error: ApiError | null;
};

export type SoapText = Record<SoapKey, string>;

/** Lựa chọn hiện tại của bảng đối chiếu nguồn (BL-051) — null khi đang đóng. */
export type SourceEvidenceSelection = {
  sectionLabel: string;
  lineText: string;
  turns: NoteSourceTurnItem[];
  matchedTurnIndices: number[];
  recordingId: string | null;
  turnAudio: NoteSourceMap["turn_audio"];
};

type RecordingTrackingRequest = {
  encounterId: string;
  recordingId: string;
  filename?: string | null;
};

const PENDING_STT_STORAGE_KEY = "pendingSttRecordings";

function readPendingSttRecordings(): RecordingTrackingRequest[] {
  if (typeof window === "undefined") return [];
  try {
    const parsed: unknown = JSON.parse(window.sessionStorage.getItem(PENDING_STT_STORAGE_KEY) || "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed.flatMap((item) => {
      if (!item || typeof item !== "object") return [];
      const candidate = item as Partial<RecordingTrackingRequest>;
      if (typeof candidate.encounterId !== "string" || typeof candidate.recordingId !== "string") return [];
      return [{ encounterId: candidate.encounterId, recordingId: candidate.recordingId }];
    }).slice(0, 20);
  } catch {
    return [];
  }
}

function rememberPendingSttRecording(request: RecordingTrackingRequest) {
  if (typeof window === "undefined") return;
  try {
    const current = readPendingSttRecordings().filter((item) => item.recordingId !== request.recordingId);
    window.sessionStorage.setItem(
      PENDING_STT_STORAGE_KEY,
      JSON.stringify([...current, { encounterId: request.encounterId, recordingId: request.recordingId }]),
    );
  } catch {
    // Trình duyệt chặn storage không được làm gián đoạn polling trong phiên hiện tại.
  }
}

function forgetPendingSttRecording(recordingId: string) {
  if (typeof window === "undefined") return;
  try {
    const next = readPendingSttRecordings().filter((item) => item.recordingId !== recordingId);
    if (next.length) window.sessionStorage.setItem(PENDING_STT_STORAGE_KEY, JSON.stringify(next));
    else window.sessionStorage.removeItem(PENDING_STT_STORAGE_KEY);
  } catch {
    // Không ảnh hưởng trạng thái đang theo dõi trong bộ nhớ.
  }
}

type AppStateValue = {
  encounters: Encounter[] | null;
  encountersLoading: boolean;
  encountersError: ApiError | null;
  openEncounters: Encounter[];
  loadEncounters: (force?: boolean) => Promise<void>;
  transcribingEncounterIds: string[];
  trackRecordingTranscription: (request: RecordingTrackingRequest) => void;

  search: string;
  setSearch: (value: string) => void;
  statusFilter: string;
  setStatusFilter: (value: string) => void;
  page: number;
  setPage: (value: number) => void;

  disclaimer: string | null;
  loadDisclaimer: () => Promise<void>;

  apiOnline: boolean | null;
  checkStatus: () => Promise<void>;

  prefs: Preference[];
  togglePref: (index: number, on: boolean) => void;

  soapText: SoapText;
  setSoapBlock: (key: SoapKey, value: string) => void;

  // Note đã lưu trên máy chủ.
  note: NoteDetail | null;
  checklist: MissingFieldChecklist | null;
  icdSuggestions: IcdSuggestionItem[] | null;
  /** BL-043 — câu chữ + trạng thái banner do server quyết định. */
  noteBanner: NoteBanner | null;
  noteBusy: boolean;
  /** Id các ca khám đang sinh bản nháp — kể cả khi không phải ca đang mở (BL-016 UX). */
  generatingNoteEncounterIds: string[];
  noteError: string | null;
  /** Ô soạn thảo đã khác bản trên máy chủ — phần sửa này chưa được lưu. */
  noteDirty: boolean;
  generateNote: (force?: boolean) => Promise<void>;
  saveNote: () => Promise<void>;
  acknowledgeMissingField: (itemId: string) => Promise<void>;
  decideIcd: (suggestionId: string, decision: "accepted" | "rejected") => Promise<void>;
  /** Trả về câu lỗi để hộp thoại hiện tại chỗ, hoặc null nếu thêm thành công. */
  addIcdCode: (code: string) => Promise<string | null>;
  signNote: (attest: { reviewedContent: boolean; reviewedIcd: boolean }) => Promise<string | null>;
  /** Xoá bản nháp để sinh lại từ đầu. */
  discardNote: () => Promise<void>;

  chat: ChatMessage[];
  sendChat: (text: string) => Promise<void>;

  audit: AuditState;
  setAuditAction: (action: string) => void;
  setAuditLimit: (limit: number) => void;
  loadAudit: () => Promise<void>;

  users: UsersState;
  loadUsers: () => Promise<void>;
  createUser: (payload: { email: string; display_name: string; password: string; role: string }) => Promise<string | null>;
  setUserActive: (userId: string, isActive: boolean) => Promise<string | null>;
  deleteUser: (userId: string) => Promise<string | null>;

  workspace: WorkspaceState | null;
  workspaceTab: WorkTabKey;
  setWorkspaceTab: (tab: WorkTabKey) => void;
  loadWorkspace: (id: string, force?: boolean) => Promise<void>;
  reloadTranscripts: (id: string) => Promise<void>;
  selectTranscript: (id: string) => void;
  generateSoapDraft: () => Promise<void>;
  changeEncounterStatus: (status: string) => Promise<void>;
  deleteEncounter: () => Promise<string | null>;

  /** BL-051 — câu SOAP đang đối chiếu với transcript, hiện ở panel cột phải. */
  sourceEvidence: SourceEvidenceSelection | null;
  openSourceEvidence: (selection: SourceEvidenceSelection) => void;
  closeSourceEvidence: () => void;

  signOut: () => Promise<void>;
};

const AppStateContext = createContext<AppStateValue | null>(null);

export function useAppState(): AppStateValue {
  const value = useContext(AppStateContext);
  if (!value) throw new Error("useAppState phải nằm trong AppStateProvider");
  return value;
}

const EMPTY_SOAP: SoapText = { S: "", O: "", A: "", P: "" };
const NO_CHAT: ChatMessage[] = [];

function freshWorkspace(id: string): WorkspaceState {
  return {
    id,
    loading: true,
    encounter: null,
    error: null,
    transcripts: null,
    transcriptsError: null,
    selectedTranscriptId: null,
    transcriptDetail: null,
    transcriptDetailError: null,
    soapDraft: null,
    soapDraftLoading: false,
    soapDraftError: null,
  };
}

export function AppStateProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const { status: authStatus, isAdmin, goAnon } = useAuth();

  const [encounters, setEncounters] = useState<Encounter[] | null>(null);
  const [encountersLoading, setEncountersLoading] = useState(false);
  const [encountersError, setEncountersError] = useState<ApiError | null>(null);
  const [transcribingByRecording, setTranscribingByRecording] = useState<Record<string, string>>({});
  const recordingTrackersRef = useRef(new Map<string, { token: symbol; toastId: number }>());

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(1);

  const [disclaimer, setDisclaimer] = useState<string | null>(null);
  const [apiOnline, setApiOnline] = useState<boolean | null>(null);

  const [prefs, setPrefs] = useState<Preference[]>(() => PREFERENCES.map((pref) => ({ ...pref })));

  // Bắt đầu RỖNG, không mồi bệnh án mẫu. Sinh nháp giờ là luồng thật, nên nội
  // dung bịa nằm sẵn trong ô soạn thảo của một ca khám thật là chỗ dễ nhầm nhất:
  // bác sĩ tưởng đó là nội dung máy đọc ra từ bản ghi.
  //
  // KHOÁ THEO CA KHÁM. Bản trước giữ đúng MỘT bản nháp dùng chung cho mọi ca (đúng
  // như `state.soapDraft` của bản tĩnh cũ) — nghĩa là sinh SOAP cho bệnh nhân A rồi
  // mở ca của bệnh nhân B thì thấy nguyên bệnh án của A trong ô soạn thảo. Đó là lộ
  // dữ liệu bệnh nhân giữa hai hồ sơ, không phải chỉ là phiền.
  const [soapByEncounter, setSoapByEncounter] = useState<Record<string, SoapText>>({});

  // Hội thoại trợ lý bắt đầu RỖNG: mọi câu trả lời từ đây là của agent thật qua
  // POST /chat, không mồi sẵn tin giả nữa. Cũng khoá theo ca khám vì cùng lý do:
  // câu trả lời của trợ lý về bệnh nhân A không được hiện ở ca của bệnh nhân B.
  const [chatByEncounter, setChatByEncounter] = useState<Record<string, ChatMessage[]>>({});

  // Note ĐÃ LƯU của từng ca khám (BL-016). Khác `soapByEncounter` — cái đó là chữ
  // trong ô soạn thảo, còn cái này là bản ghi thật trên máy chủ, có id để lưu và ký.
  const [noteByEncounter, setNoteByEncounter] = useState<Record<string, NoteDetail>>({});
  const [checklistByNote, setChecklistByNote] = useState<Record<string, MissingFieldChecklist>>({});
  const [icdByNote, setIcdByNote] = useState<Record<string, IcdSuggestionItem[]>>({});
  // BL-043: câu chữ + trạng thái banner do SERVER quyết định (draft/approved),
  // không phải suy từ `note.status` ở phía client — máy chủ có thể đổi câu chữ
  // mà không cần đổi code frontend.
  const [bannerByNote, setBannerByNote] = useState<Record<string, NoteBanner>>({});
  // KHOÁ THEO CA KHÁM (không phải một cờ toàn cục): sinh nháp chạy vài chục
  // giây, và bác sĩ có thể bấm sinh rồi rời sang ca khám khác trong lúc chờ —
  // danh sách /encounters cần biết ĐÚNG ca nào đang chạy để hiện icon xoay,
  // không phải "có cái gì đó, ở đâu đó, đang chạy".
  const [noteBusyByEncounter, setNoteBusyByEncounter] = useState<Record<string, boolean>>({});
  const setNoteBusyFor = useCallback((encounterId: string, busy: boolean) => {
    setNoteBusyByEncounter((current) => {
      if (!busy) {
        if (!(encounterId in current)) return current;
        const { [encounterId]: _removed, ...rest } = current;
        return rest;
      }
      return { ...current, [encounterId]: true };
    });
  }, []);
  const [noteError, setNoteError] = useState<string | null>(null);

  const [audit, setAudit] = useState<AuditState>({
    rows: null,
    loading: false,
    error: null,
    action: "",
    limit: 50,
  });

  const [users, setUsers] = useState<UsersState>({ rows: null, loading: false, error: null });

  const [workspace, setWorkspace] = useState<WorkspaceState | null>(null);
  const [workspaceTab, setWorkspaceTab] = useState<WorkTabKey>("summary");

  // BL-051: câu SOAP đang đối chiếu, đẩy panel transcript nhỏ mở ở cột phải
  // (thay chỗ trợ lý AI khi đang mở — chỉ một thứ chiếm cột đó tại một thời điểm).
  const [sourceEvidence, setSourceEvidence] = useState<SourceEvidenceSelection | null>(null);
  const openSourceEvidence = useCallback((selection: SourceEvidenceSelection) => {
    setSourceEvidence(selection);
  }, []);
  const closeSourceEvidence = useCallback(() => setSourceEvidence(null), []);

  // Không có ca khám nào đang mở thì không có bản nháp nào để hiện.
  const note = (workspace && noteByEncounter[workspace.id]) || null;
  const checklist = (note && checklistByNote[note.id]) || null;
  const icdSuggestions = (note && icdByNote[note.id]) || null;
  const noteBanner = (note && bannerByNote[note.id]) || null;
  const soapText = (workspace && soapByEncounter[workspace.id]) || EMPTY_SOAP;
  const chat = (workspace && chatByEncounter[workspace.id]) || NO_CHAT;
  const noteBusy = Boolean(workspace && noteBusyByEncounter[workspace.id]);
  // Danh sách /encounters đọc thẳng cái này để hiện icon xoay đúng dòng, kể cả
  // khi bác sĩ đã rời khỏi ca khám đang sinh — khoá NÀY chạy ngầm, không phụ
  // thuộc trang nào đang mở.
  const generatingNoteEncounterIds = Object.keys(noteBusyByEncounter);
  const transcribingEncounterIds = useMemo(
    () => Array.from(new Set(Object.values(transcribingByRecording))),
    [transcribingByRecording],
  );

  // Ô soạn thảo đã khác bản trên máy chủ chưa. Phần sửa tay chỉ nằm trong bộ nhớ
  // trình duyệt, nên phải nói ra: tải lại trang là mất, còn note đã sinh thì
  // không (nó nằm trong CSDL và được nạp lại khi mở ca khám).
  const noteDirty = Boolean(
    note &&
    note.status !== "approved" &&
    (soapText.S !== (note.subjective || "") ||
      soapText.O !== (note.objective || "") ||
      soapText.A !== (note.assessment || "") ||
      soapText.P !== (note.plan || "")),
  );

  // Bản sao đọc-đồng-bộ của những giá trị mà các hàm async phải kiểm tra lại sau
  // khi `await`: đọc từ state trong closure sẽ ra giá trị cũ.
  const encountersRef = useRef<Encounter[] | null>(null);
  const workspaceRef = useRef<WorkspaceState | null>(null);
  const disclaimerRef = useRef<string | null>(null);
  const auditRef = useRef(audit);
  const noteByEncounterRef = useRef<Record<string, NoteDetail>>({});
  const soapRef = useRef<Record<string, SoapText>>({});

  encountersRef.current = encounters;
  workspaceRef.current = workspace;
  auditRef.current = audit;
  noteByEncounterRef.current = noteByEncounter;
  soapRef.current = soapByEncounter;

  /* ---- Ca khám ----------------------------------------------------------- */

  const loadEncounters = useCallback(async (force = false) => {
    if (encountersRef.current && !force) return;

    setEncountersLoading(true);
    setEncountersError(null);

    try {
      const response = await api.encounters();
      if (!response.ok) {
        setEncountersError({
          status: response.status,
          message: await api.errorDetail(response, "Không tải được danh sách ca khám"),
        });
      } else {
        const rows: Encounter[] = await response.json();
        encountersRef.current = rows;
        setEncounters(rows);
      }
    } catch (error) {
      setEncountersError({
        status: 0,
        message: `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`,
      });
    }

    setEncountersLoading(false);
  }, []);

  const openEncounters = useMemo(
    () => (encounters || []).filter((encounter) => encounter.status === "open"),
    [encounters],
  );

  /* ---- Lưu ý an toàn ----------------------------------------------------- */

  /**
   * Dải "Lưu ý an toàn" ở Tổng quan và tab Tóm tắt.
   *
   * Giữ đúng cách đọc của bản tĩnh (`body.text || body.disclaimer`).
   * `GET /notes/disclaimer` hiện trả về `{draft, approved}` — không có hai khoá
   * đó — nên trên thực tế dải này chưa hiện. Cố ý KHÔNG sửa ở bước chuyển sang
   * Next.js: đổi cách đọc là làm xuất hiện một dải mới trên giao diện, tức là
   * đổi UI, việc đó nên đi kèm quyết định riêng về nội dung sẽ hiện.
   */
  const loadDisclaimer = useCallback(async () => {
    if (disclaimerRef.current) return;
    try {
      const response = await api.disclaimer();
      if (!response.ok) return;
      const body = await response.json();
      const text = body.text || body.disclaimer || null;
      disclaimerRef.current = text;
      setDisclaimer(text);
    } catch {
      /* Không có disclaimer thì bỏ qua — đây là thông tin bổ trợ. */
    }
  }, []);

  /* ---- Bàn làm việc ------------------------------------------------------ */

  /**
   * Sửa một phần trạng thái bàn làm việc, chỉ khi vẫn đang ở đúng ca khám đó.
   *
   * Cập nhật cả `workspaceRef` ngay tại đây: các hàm async bên dưới gọi liên tiếp
   * nhiều lần patch rồi lại đọc ref để biết còn đúng ca khám hay không, mà state
   * thì chỉ mới ở lần render sau.
   */
  const patchWorkspace = useCallback((id: string, patch: Partial<WorkspaceState>) => {
    const current = workspaceRef.current;
    if (!current || current.id !== id) return;
    const next = { ...current, ...patch };
    workspaceRef.current = next;
    setWorkspace(next);
  }, []);

  /** Nội dung đầy đủ của một bản ghi. Chỉ bác sĩ phụ trách đọc được (PHI). */
  const loadTranscriptDetail = useCallback(
    async (encounterId: string, transcriptId: string) => {
      const stillCurrent = () =>
        workspaceRef.current?.id === encounterId && workspaceRef.current?.selectedTranscriptId === transcriptId;

      try {
        const response = await api.transcript(transcriptId);
        if (!stillCurrent()) return;

        if (!response.ok) {
          patchWorkspace(encounterId, {
            transcriptDetailError: await api.errorDetail(response, "Không tải được nội dung bản ghi"),
          });
        } else {
          patchWorkspace(encounterId, { transcriptDetail: await response.json() });
        }
      } catch (error) {
        if (!stillCurrent()) return;
        patchWorkspace(encounterId, {
          transcriptDetailError: `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`,
        });
      }
    },
    [patchWorkspace],
  );

  const selectTranscript = useCallback(
    (transcriptId: string) => {
      const current = workspaceRef.current;
      if (!current) return;
      patchWorkspace(current.id, {
        selectedTranscriptId: transcriptId,
        transcriptDetail: null,
        transcriptDetailError: null,
      });
      void loadTranscriptDetail(current.id, transcriptId);
    },
    [patchWorkspace, loadTranscriptDetail],
  );

  const loadWorkspace = useCallback(
    async (id: string, force = false) => {
      // Vào lại đúng ca khám đang mở thì không nạp lại: tab, bản nháp SOAP và
      // bản ghi đang chọn phải giữ nguyên khi người dùng bấm qua lại.
      if (!force && workspaceRef.current?.id === id) return;

      const fresh = freshWorkspace(id);
      workspaceRef.current = fresh;
      setWorkspace(fresh);
      setWorkspaceTab("summary");
      setSourceEvidence(null);

      // SONG SONG, không nối tiếp. Ba lời gọi này độc lập với nhau, mà qua
      // Cloudflare Quick Tunnel mỗi request mất 0,3–1,0 giây — xếp hàng chúng lại
      // là bắt bác sĩ chờ ba lần khứ hồi để thấy một trang.
      //
      // Vẫn gọi `transcripts` kể cả khi `encounter` lỗi: chờ kết quả cái trước để
      // quyết định có gọi cái sau hay không thì đúng là thứ vừa bỏ đi. Nếu ca khám
      // trả 403 thì bản ghi cũng 403, và phần hiện lỗi bên dưới chỉ ưu tiên lỗi ca
      // khám nên không hiện hai câu lỗi cho cùng một nguyên nhân.
      const [encounterResult, transcriptsResult] = await Promise.allSettled([
        api.encounter(id),
        // Transcript chỉ bác sĩ phụ trách đọc được; admin không có quyền.
        isAdmin ? Promise.resolve(null) : api.transcripts(id),
        loadDisclaimer(),
      ]);

      if (workspaceRef.current?.id !== id) return;

      let failed = false;
      if (encounterResult.status === "rejected") {
        failed = true;
        patchWorkspace(id, {
          error: {
            status: 0,
            message: `Không gọi được API tại ${api.apiBase()}: ${(encounterResult.reason as Error)?.message ?? "lỗi không rõ"
              }`,
          },
        });
      } else {
        const response = encounterResult.value;
        if (!response.ok) {
          failed = true;
          patchWorkspace(id, {
            error: {
              status: response.status,
              message: await api.errorDetail(response, "Không tải được chi tiết ca khám"),
            },
          });
        } else {
          patchWorkspace(id, { encounter: await response.json() });
        }
      }

      if (transcriptsResult.status === "rejected") {
        if (!failed) patchWorkspace(id, { transcriptsError: (transcriptsResult.reason as Error)?.message ?? null });
      } else if (transcriptsResult.value) {
        const listResponse = transcriptsResult.value;
        if (workspaceRef.current?.id !== id) return;
        if (listResponse.ok) patchWorkspace(id, { transcripts: await listResponse.json() });
        else if (!failed) {
          patchWorkspace(id, {
            transcriptsError: await api.errorDetail(listResponse, "Không tải được bản ghi"),
          });
        }
      }

      patchWorkspace(id, { loading: false });
    },
    [isAdmin, loadDisclaimer, patchWorkspace],
  );

  /** Nạp lại danh sách bản ghi sau khi vừa lưu thêm một bản. */
  const reloadTranscripts = useCallback(
    async (id: string) => {
      try {
        const response = await api.transcripts(id);
        if (workspaceRef.current?.id !== id) return;
        if (response.ok) {
          patchWorkspace(id, {
            transcripts: await response.json(),
            transcriptsError: null,
            selectedTranscriptId: null,
            transcriptDetail: null,
            transcriptDetailError: null,
          });
        } else {
          patchWorkspace(id, {
            transcriptsError: await api.errorDetail(response, "Không tải được bản ghi"),
          });
        }
      } catch (error) {
        if (workspaceRef.current?.id !== id) return;
        patchWorkspace(id, {
          transcriptsError: `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`,
        });
      }
    },
    [patchWorkspace],
  );

  /**
   * Theo dõi một job STT ở cấp ứng dụng, độc lập với dialog/tab đang mở.
   *
   * POST recording chỉ trả 202 sau khi file đã được lưu bền vững. Từ thời điểm
   * đó bác sĩ được quay về danh sách ca khám; provider tiếp tục polling và phát
   * thông báo cuối mà không phụ thuộc TranscriptPanel còn mount hay không.
   */
  const trackRecordingTranscription = useCallback(
    (request: RecordingTrackingRequest) => {
      const { encounterId, recordingId, filename } = request;
      if (recordingTrackersRef.current.has(recordingId)) return;

      const token = Symbol(recordingId);
      const pendingDestination = `/encounters/${encodeURIComponent(encounterId)}?tab=transcript&recording=${encodeURIComponent(recordingId)}`;
      const finalDestination = `/encounters/${encodeURIComponent(encounterId)}?tab=transcript`;
      const toastId = toast.loading("Audio đã tải lên an toàn. Hệ thống đang phiên âm và phân loại người nói.", {
        title: "Đang xử lý bản ghi",
        description: filename ? `Tệp “${filename}” đang được xử lý.` : "Bạn có thể tiếp tục làm việc ở ca khám khác.",
        action: { label: "Mở ca khám", onClick: () => router.push(pendingDestination) },
      });

      recordingTrackersRef.current.set(recordingId, { token, toastId });
      setTranscribingByRecording((current) => ({ ...current, [recordingId]: encounterId }));
      rememberPendingSttRecording(request);

      const stillActive = () => recordingTrackersRef.current.get(recordingId)?.token === token;
      const finishTracking = (): number | null => {
        const tracker = recordingTrackersRef.current.get(recordingId);
        if (!tracker || tracker.token !== token) return null;
        recordingTrackersRef.current.delete(recordingId);
        setTranscribingByRecording((current) => {
          const next = { ...current };
          delete next[recordingId];
          return next;
        });
        forgetPendingSttRecording(recordingId);
        return tracker.toastId;
      };

      void (async () => {
        let transientFailures = 0;
        try {
          while (stillActive()) {
            let response: Response;
            try {
              response = await api.recordingTranscription(recordingId);
            } catch (error) {
              transientFailures += 1;
              if (transientFailures < 3 && stillActive()) {
                await new Promise((resolve) => window.setTimeout(resolve, 1_500));
                continue;
              }
              throw error;
            }

            if (!stillActive()) return;
            if (!response.ok) {
              throw new Error(await api.errorDetail(response, "Không đọc được tiến trình STT"));
            }

            transientFailures = 0;
            const current: RecordingTranscriptionResult = await response.json();
            if (current.status === "succeeded") {
              const loadingToastId = finishTracking();
              if (loadingToastId === null) return;
              toast.dismiss(loadingToastId);
              void reloadTranscripts(encounterId);
              toast.success(`Đã tạo bản ghi ${current.character_count} ký tự, có mốc audio theo từng câu.`, {
                title: "Phiên âm hoàn tất",
                duration: 12_000,
                action: { label: "Mở bản ghi", onClick: () => router.push(finalDestination) },
              });
              return;
            }
            if (current.status === "failed") {
              const loadingToastId = finishTracking();
              if (loadingToastId === null) return;
              toast.dismiss(loadingToastId);
              toast.error(sttFailureMessage(current.error_code), {
                title: "Phiên âm thất bại",
                duration: 12_000,
                action: { label: "Mở ca khám", onClick: () => router.push(pendingDestination) },
              });
              return;
            }

            await new Promise((resolve) => window.setTimeout(resolve, 1_500));
          }
        } catch (error) {
          const loadingToastId = finishTracking();
          if (loadingToastId === null) return;
          toast.dismiss(loadingToastId);
          toast.error(`Không theo dõi được tiến trình phiên âm: ${(error as Error).message}`, {
            title: "Mất kết nối STT",
            duration: 12_000,
            action: { label: "Mở ca khám", onClick: () => router.push(pendingDestination) },
          });
        }
      })();
    },
    [reloadTranscripts, router],
  );

  // Reload tab trong cùng cửa sổ không làm mất job đang theo dõi. Chỉ lưu UUID,
  // không lưu tên tệp hay nội dung lâm sàng trong sessionStorage.
  useEffect(() => {
    if (authStatus !== "ready" || isAdmin) return;
    for (const pending of readPendingSttRecordings()) trackRecordingTranscription(pending);
  }, [authStatus, isAdmin, trackRecordingTranscription]);

  /** Chạy workflow sinh SOAP rồi đổ kết quả vào ô soạn thảo. */
  const generateSoapDraft = useCallback(async () => {
    const current = workspaceRef.current;
    if (!current) return;
    const id = current.id;

    patchWorkspace(id, { soapDraftLoading: true, soapDraftError: null });

    try {
      const response = await api.soapDraft(id);
      if (workspaceRef.current?.id !== id) return;

      if (!response.ok) {
        patchWorkspace(id, {
          soapDraftError: await api.errorDetail(response, "Workflow không chạy được"),
        });
      } else {
        const draft: SoapDraftResponse = await response.json();
        patchWorkspace(id, { soapDraft: draft });

        // Mỗi mục là danh sách câu đã neo vào dữ kiện nguồn; ghép thành từng
        // dòng để bác sĩ đọc và sửa trực tiếp trong ô soạn thảo.
        setSoapByEncounter((current) => ({
          ...current,
          [id]: {
            S: formatSoapDraftItems(draft.subjective || []),
            O: formatSoapDraftItems(draft.objective || []),
            A: formatSoapDraftItems(draft.assessment || []),
            P: formatSoapDraftItems(draft.plan || []),
          },
        }));
      }
    } catch (error) {
      patchWorkspace(id, {
        soapDraftError: `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`,
      });
    }

    patchWorkspace(id, { soapDraftLoading: false });
  }, [patchWorkspace]);

  /** Đổi trạng thái ca khám — luồng THẬT (PATCH /encounters/{id}). */
  const changeEncounterStatus = useCallback(
    async (status: string) => {
      const current = workspaceRef.current;
      if (!current) return;
      const id = current.id;

      try {
        const response = await api.updateEncounter(id, { status });
        if (!response.ok) {
          toast(await api.errorDetail(response, "Không đổi được trạng thái"));
          return;
        }

        patchWorkspace(id, { encounter: await response.json() });
        // Danh sách ngoài trang Ca khám cũng phải phản ánh trạng thái mới.
        await loadEncounters(true);
        toast(`Ca khám đã chuyển sang "${ENCOUNTER_STATUS[status]?.label || status}".`);
      } catch (error) {
        toast(`Không gọi được API: ${(error as Error).message}`);
      }
    },
    [loadEncounters, patchWorkspace],
  );

  /** Xoá mềm ca khám tạo nhầm — chặn ở server nếu đã có note ký duyệt. */
  const deleteEncounter = useCallback(async () => {
    const current = workspaceRef.current;
    if (!current) return "Không có ca khám đang mở.";

    try {
      const response = await api.deleteEncounter(current.id);
      if (!response.ok) return await api.errorDetail(response, "Không xoá được ca khám");
    } catch (error) {
      return `Không gọi được API: ${(error as Error).message}`;
    }
    await loadEncounters(true);
    return null;
  }, [loadEncounters]);


  /* ---- Note đã lưu (BL-016 / 053 / 054 / 055) ---------------------------- */

  const applyNote = useCallback((encounterId: string, next: NoteDetail) => {
    setNoteByEncounter((current) => ({ ...current, [encounterId]: next }));
    setSoapByEncounter((current) => ({
      ...current,
      [encounterId]: {
        S: next.subjective || "",
        O: next.objective || "",
        A: next.assessment || "",
        P: next.plan || "",
      },
    }));
  }, []);

  /**
   * Đổ note lấy từ máy chủ vào state khi mở ca khám.
   *
   * Khác `applyNote`: KHÔNG ghi đè ô soạn thảo nếu ca khám đã có chữ trong đó.
   * Bác sĩ sửa SOAP rồi bấm qua ca khác và bấm về mà chưa lưu thì phần sửa vẫn
   * còn — nạp lại từ máy chủ mà đè lên là làm mất việc họ vừa làm.
   */
  const hydrateNote = useCallback((encounterId: string, next: NoteDetail) => {
    setNoteByEncounter((current) => ({ ...current, [encounterId]: next }));
    setSoapByEncounter((current) =>
      current[encounterId]
        ? current
        : {
          ...current,
          [encounterId]: {
            S: next.subjective || "",
            O: next.objective || "",
            A: next.assessment || "",
            P: next.plan || "",
          },
        },
    );
  }, []);

  const refreshNoteExtras = useCallback(async (noteId: string) => {
    const [checklistResponse, icdResponse, bannerResponse] = await Promise.all([
      api.noteChecklist(noteId),
      api.noteIcdSuggestions(noteId),
      api.noteBanner(noteId),
    ]);
    if (checklistResponse.ok) {
      const checklistBody: MissingFieldChecklist = await checklistResponse.json();
      setChecklistByNote((current) => ({ ...current, [noteId]: checklistBody }));
    }
    if (icdResponse.ok) {
      const body = await icdResponse.json();
      setIcdByNote((current) => ({ ...current, [noteId]: body.items ?? body }));
    }
    if (bannerResponse.ok) {
      const bannerBody: NoteBanner = await bannerResponse.json();
      setBannerByNote((current) => ({ ...current, [noteId]: bannerBody }));
    }
  }, []);

  /**
   * Mở lại note đã lưu của ca khám — GET, không chạy agent.
   *
   * Chạy tự động khi mở ca khám (xem useEffect phía dưới), nên sau khi tải lại
   * trang thì SOAP, checklist và mã ICD trở lại đúng như trước: bản nháp nằm
   * trong CSDL ngay khi agent chạy xong, chỉ có state của React là mất.
   */
  const loadSavedNote = useCallback(
    async (encounterId: string) => {
      try {
        const response = await api.encounterNotes(encounterId);
        if (!response.ok) return;
        const notes: NoteDetail[] = await response.json();
        // Mới nhất trước — bản nháp đang làm việc là phần tử đầu.
        const latest = notes[0];
        if (!latest) return;
        hydrateNote(encounterId, latest);
        await refreshNoteExtras(latest.id);
      } catch {
        /* Không đọc được note cũ thì màn hình vẫn dùng được: bấm "Sinh bản nháp"
           sẽ trả về đúng bản đã lưu (already_exists) chứ không tạo thêm. */
      }
    },
    [hydrateNote, refreshNoteExtras],
  );

  /**
   * Sinh (hoặc mở lại) bản nháp note. `force` để chạy lại agent trên cùng transcript.
   *
   * KHÔNG tự gọi lúc mở tab: với ca khám chưa có bản nháp thì lời gọi này chạy agent
   * thật, và luật của dự án là AI chỉ chạy khi bác sĩ bấm.
   */
  const generateNote = useCallback(
    async (force = false) => {
      const encounterId = workspaceRef.current?.id;
      if (!encounterId) return;

      setNoteBusyFor(encounterId, true);
      setNoteError(null);
      try {
        const response = await api.generateNote(encounterId, force);
        if (!response.ok) {
          setNoteError(await api.errorDetail(response, "Không sinh được bản nháp"));
        } else {
          const body: GenerateNoteResponse = await response.json();
          if (body.note) {
            applyNote(encounterId, body.note);
            await refreshNoteExtras(body.note.id);
            if (body.status === "already_exists") toast("Ca khám đã có bản nháp — mở lại bản đã lưu.");
          } else if (body.status === "needs_clarification") {
            const questions = body.clarification_questions.map((item) => item.question).filter(Boolean);
            setNoteError(
              questions.length
                ? "Trợ lý cần thêm dữ kiện trước khi dựng được note: " + questions.join(" · ")
                : "Trợ lý chưa thể dựng note; bản ghi cần được rà soát lại.",
            );
          } else if (body.status === "policy_review_required") {
            setNoteError("Transcript có dấu hiệu cần rà soát chính sách. Chưa tạo bản nháp và chưa chạy SOAP/ICD.");
          }
        }
      } catch (error) {
        setNoteError(`Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`);
      } finally {
        setNoteBusyFor(encounterId, false);
      }
    },
    [applyNote, refreshNoteExtras, setNoteBusyFor],
  );

  /** BL-054: lưu thật 4 khối SOAP lên máy chủ. */
  const saveNote = useCallback(async () => {
    const encounterId = workspaceRef.current?.id;
    if (!encounterId) return;
    const current = noteByEncounterRef.current[encounterId];
    if (!current) return void toast("Chưa có bản nháp để lưu.");

    const text = soapRef.current[encounterId] || EMPTY_SOAP;
    setNoteBusyFor(encounterId, true);
    try {
      const response = await api.saveNoteContent(current.id, {
        subjective: text.S,
        objective: text.O,
        assessment: text.A,
        plan: text.P,
      });
      if (!response.ok) {
        toast(await api.errorDetail(response, "Không lưu được bản nháp"));
      } else {
        const saved: NoteDetail = await response.json();
        setNoteByEncounter((existing) => ({ ...existing, [encounterId]: saved }));
        await refreshNoteExtras(saved.id);
        toast(
          text.A !== (current.assessment || "")
            ? "Đã lưu bản nháp và cập nhật gợi ý ICD từ phần Đánh giá."
            : "Đã lưu bản nháp lên máy chủ.",
        );
      }
      } catch (error) {
        toast(`Không gọi được API: ${(error as Error).message}`);
      } finally {
        setNoteBusyFor(encounterId, false);
      }
  }, [refreshNoteExtras, setNoteBusyFor]);

  const acknowledgeMissingField = useCallback(
    async (itemId: string) => {
      const encounterId = workspaceRef.current?.id;
      const current = encounterId ? noteByEncounterRef.current[encounterId] : null;
      if (!current) return;
      const response = await api.acknowledgeChecklistItem(current.id, itemId);
      if (!response.ok) return void toast(await api.errorDetail(response, "Không xác nhận được mục này"));
      await refreshNoteExtras(current.id);
    },
    [refreshNoteExtras],
  );

  const decideIcd = useCallback(
    async (suggestionId: string, decision: "accepted" | "rejected") => {
      const encounterId = workspaceRef.current?.id;
      const current = encounterId ? noteByEncounterRef.current[encounterId] : null;
      if (!current) return;
      const response = await api.decideIcdSuggestion(current.id, suggestionId, decision);
      if (!response.ok) return void toast(await api.errorDetail(response, "Không ghi được quyết định"));
      await refreshNoteExtras(current.id);
    },
    [refreshNoteExtras],
  );

  const addIcdCode = useCallback(
    async (code: string): Promise<string | null> => {
      const encounterId = workspaceRef.current?.id;
      const current = encounterId ? noteByEncounterRef.current[encounterId] : null;
      if (!current) return "Chưa có bản nháp để thêm mã.";
      const response = await api.addIcdSuggestion(current.id, code);
      if (!response.ok) return await api.errorDetail(response, "Không thêm được mã ICD");
      await refreshNoteExtras(current.id);
      return null;
    },
    [refreshNoteExtras],
  );

  /** BL-055: ký duyệt. Trả về câu lỗi để hộp thoại hiện tại chỗ, hoặc null nếu xong. */
  const signNote = useCallback(
    async (attest: { reviewedContent: boolean; reviewedIcd: boolean }): Promise<string | null> => {
    const encounterId = workspaceRef.current?.id;
    const current = encounterId ? noteByEncounterRef.current[encounterId] : null;
    if (!current) return "Chưa có bản nháp để ký.";

    // Lưu phần sửa chưa lưu TRƯỚC khi ký. Máy chủ ký nội dung trong CSDL, còn hộp
    // thoại lại cho bác sĩ soát chữ trong ô soạn thảo — không lưu trước thì bác sĩ
    // soát một bản mà ký một bản khác, và ký xong là note bị khoá.
    const text = soapRef.current[encounterId as string] || EMPTY_SOAP;
    const unsaved =
      text.S !== (current.subjective || "") ||
      text.O !== (current.objective || "") ||
      text.A !== (current.assessment || "") ||
      text.P !== (current.plan || "");
    const assessmentChanged = text.A !== (current.assessment || "");
    if (unsaved) {
      try {
        const saveResponse = await api.saveNoteContent(current.id, {
          subjective: text.S,
          objective: text.O,
          assessment: text.A,
          plan: text.P,
        });
        if (!saveResponse.ok) {
          return await api.errorDetail(saveResponse, "Không lưu được phần vừa sửa nên chưa ký");
        }
        const saved: NoteDetail = await saveResponse.json();
        applyNote(encounterId as string, saved);
        await refreshNoteExtras(saved.id);
        if (assessmentChanged) {
          return "Đã lưu phần Đánh giá và cập nhật gợi ý ICD. Vui lòng rà soát tab Mã ICD trước khi ký.";
        }
      } catch (error) {
        return `Không lưu được phần vừa sửa nên chưa ký: ${(error as Error).message}`;
      }
    }

    try {
      const response = await api.signNote(current.id, attest);
      if (!response.ok) return await api.errorDetail(response, "Không ký được note");
      const body = await response.json();
      applyNote(encounterId as string, body.note);
      await refreshNoteExtras(current.id);

      if (body.banner) setBannerByNote((existing) => ({ ...existing, [body.note.id]: body.banner }));

      // Máy chủ đóng ca khám ngay khi ký. Không đổ trạng thái mới vào state thì
      // bàn làm việc vẫn hiện nút "Đóng ca khám" cho một ca đã đóng, và các màn
      // tổng hợp (Tổng quan, Việc cần làm) vẫn đếm nó là việc chưa xong.
      const closed = body.encounter_status && body.encounter_status !== workspaceRef.current?.encounter?.status;
      if (closed) {
        const currentWorkspace = workspaceRef.current;
        if (currentWorkspace?.encounter) {
          patchWorkspace(currentWorkspace.id, {
            encounter: { ...currentWorkspace.encounter, status: body.encounter_status },
          });
        }
        await loadEncounters(true);
      }

      toast(
        body.encounter_status === "closed"
          ? `Đã ký duyệt (phiên bản ${body.version_number}) và đóng ca khám.`
          : `Đã ký duyệt. Phiên bản ${body.version_number}.`,
      );
      return null;
      } catch (error) {
        return `Không gọi được API: ${(error as Error).message}`;
      }
    },
    [applyNote, loadEncounters, patchWorkspace, refreshNoteExtras],
  );

  /** Xoá bản nháp: máy chủ xoá mềm, giao diện quay về trạng thái "chưa có bản nháp". */
  const discardNote = useCallback(async () => {
    const encounterId = workspaceRef.current?.id;
    const current = encounterId ? noteByEncounterRef.current[encounterId] : null;
    if (!current) return void toast("Chưa có bản nháp để xoá.");
    const id = encounterId as string;

    setNoteBusyFor(id, true);
    try {
      const response = await api.deleteNote(current.id);
      if (!response.ok && response.status !== 204) {
        toast(await api.errorDetail(response, "Không xoá được bản nháp"));
      } else {
        // Dọn cả ba map: bỏ note nhưng để lại checklist/ICD của nó thì lần sinh
        // sau vẫn thấy dữ liệu cũ của một note không còn tồn tại.
        setNoteByEncounter(({ [id]: _removed, ...rest }) => rest);
        setSoapByEncounter(({ [id]: _dropped, ...rest }) => rest);
        setChecklistByNote(({ [current.id]: _c, ...rest }) => rest);
        setIcdByNote(({ [current.id]: _i, ...rest }) => rest);
        setNoteError(null);
        toast("Đã xoá bản nháp. Bấm “Sinh bản nháp từ bản ghi” để soạn lại.");
      }
    } catch (error) {
      toast(`Không gọi được API: ${(error as Error).message}`);
    } finally {
      setNoteBusyFor(id, false);
    }
  }, [setNoteBusyFor]);

  // Mở ca khám nào thì nạp luôn note đã lưu của ca đó. Đặt ở effect chứ không
  // gọi trong `loadWorkspace` vì `loadSavedNote` được khai báo sau nó; cũng nhờ
  // vậy mà lần vào đầu tiên sau khi tải lại trang cũng chạy.
  const workspaceId = workspace?.id ?? null;
  useEffect(() => {
    // Admin không đọc được bệnh án (C2) — gọi vào chỉ nhận 403.
    if (!workspaceId || isAdmin) return;
    if (noteByEncounterRef.current[workspaceId]) return;
    void loadSavedNote(workspaceId);
  }, [workspaceId, isAdmin, loadSavedNote]);

  // Còn sửa chưa lưu thì hỏi lại trước khi rời trang. Trình duyệt bắt buộc dùng
  // câu chữ của nó, không cho đặt câu riêng — nên chỉ cần bật cờ.
  useEffect(() => {
    if (!noteDirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [noteDirty]);

  /* ---- Trợ lý ------------------------------------------------------------ */

  /** Gọi agent LangGraph thật qua POST /chat. */
  const sendChat = useCallback(async (text: string) => {
    const encounterId = workspaceRef.current?.id;
    if (!encounterId) return;

    const append = (updater: (current: ChatMessage[]) => ChatMessage[]) =>
      setChatByEncounter((current) => ({
        ...current,
        [encounterId]: updater(current[encounterId] || []),
      }));

    append((current) => [
      ...current,
      { from: "me", text },
      { from: "ai", text: "Đang hỏi trợ lý…", pending: true },
    ]);

    let reply: ChatMessage;
    try {
      // Gắn ca khám đang mở để trợ lý trả lời đúng ca này, thay vì phải hỏi
      // ngược lại bác sĩ "cho tôi xin dữ kiện".
      const response = await api.chat(text, encounterId);
      if (!response.ok) {
        reply = {
          from: "ai",
          text: await api.errorDetail(response, "Trợ lý không trả lời được"),
          error: true,
        };
      } else {
        const body: ChatResponse = await response.json();
        reply = {
          from: "ai",
          text: body.response || "(trợ lý trả về nội dung rỗng)",
          // `analysis` là phân tích nội bộ của agent; hiện dưới dạng chú thích
          // nhỏ để bác sĩ biết căn cứ, không trộn vào câu trả lời chính.
          cite: body.analysis || "",
          policy: body.status === "refused",
        };
      }
    } catch (error) {
      reply = { from: "ai", text: `Không gọi được API: ${(error as Error).message}`, error: true };
    }

    // Thay chỗ tin "đang hỏi" thay vì nối thêm, để không đọng lại tin tạm.
    append((current) => [...current.slice(0, -1), reply]);
  }, []);

  /* ---- Nhật ký kiểm toán ------------------------------------------------- */

  const loadAudit = useCallback(async () => {
    setAudit((current) => ({ ...current, loading: true, error: null }));
    const { action, limit } = auditRef.current;

    try {
      const response = await api.auditLogs({ action, limit });
      if (!response.ok) {
        const message = await api.errorDetail(response, "Không tải được nhật ký kiểm toán");
        setAudit((current) => ({
          ...current,
          loading: false,
          error: { status: response.status, message },
        }));
        return;
      }
      const rows: AuditRow[] = await response.json();
      setAudit((current) => ({ ...current, loading: false, rows }));
    } catch (error) {
      setAudit((current) => ({
        ...current,
        loading: false,
        error: {
          status: 0,
          message: `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}`,
        },
      }));
    }
  }, []);

  const setAuditAction = useCallback((action: string) => {
    setAudit((current) => ({ ...current, action }));
  }, []);

  const setAuditLimit = useCallback((limit: number) => {
    setAudit((current) => ({ ...current, limit }));
  }, []);

  /* ---- Quản lý tài khoản (admin) ------------------------------------------ */

  const loadUsers = useCallback(async () => {
    setUsers((current) => ({ ...current, loading: true, error: null }));
    try {
      const response = await api.users();
      if (!response.ok) {
        const message = await api.errorDetail(response, "Không tải được danh sách tài khoản");
        setUsers((current) => ({ ...current, loading: false, error: { status: response.status, message } }));
        return;
      }
      const rows: User[] = await response.json();
      setUsers((current) => ({ ...current, loading: false, rows }));
    } catch (error) {
      setUsers((current) => ({
        ...current,
        loading: false,
        error: { status: 0, message: `Không gọi được API tại ${api.apiBase()}: ${(error as Error).message}` },
      }));
    }
  }, []);

  const createUser = useCallback(
    async (payload: { email: string; display_name: string; password: string; role: string }) => {
      try {
        const response = await api.createUser(payload);
        if (!response.ok) return await api.errorDetail(response, "Không tạo được tài khoản");
      } catch (error) {
        return `Không gọi được API: ${(error as Error).message}`;
      }
      await loadUsers();
      return null;
    },
    [loadUsers],
  );

  const setUserActive = useCallback(
    async (userId: string, isActive: boolean) => {
      try {
        const response = await api.setUserActive(userId, isActive);
        if (!response.ok) return await api.errorDetail(response, "Không đổi được trạng thái tài khoản");
      } catch (error) {
        return `Không gọi được API: ${(error as Error).message}`;
      }
      await loadUsers();
      return null;
    },
    [loadUsers],
  );

  const deleteUser = useCallback(
    async (userId: string) => {
      try {
        const response = await api.deleteUser(userId);
        if (!response.ok) return await api.errorDetail(response, "Không xoá được tài khoản");
      } catch (error) {
        return `Không gọi được API: ${(error as Error).message}`;
      }
      await loadUsers();
      return null;
    },
    [loadUsers],
  );

  /* ---- Khác --------------------------------------------------------------- */

  const checkStatus = useCallback(async () => {
    try {
      const response = await api.status();
      setApiOnline(response.ok);
    } catch {
      setApiOnline(false);
    }
  }, []);

  const togglePref = useCallback((index: number, on: boolean) => {
    setPrefs((current) => current.map((pref, i) => (i === index ? { ...pref, on } : pref)));
  }, []);

  const setSoapBlock = useCallback((key: SoapKey, value: string) => {
    const encounterId = workspaceRef.current?.id;
    if (!encounterId) return;
    setSoapByEncounter((current) => ({
      ...current,
      [encounterId]: { ...(current[encounterId] || EMPTY_SOAP), [key]: value },
    }));
  }, []);

  const resetState = useCallback(() => {
    for (const tracker of recordingTrackersRef.current.values()) toast.dismiss(tracker.toastId);
    recordingTrackersRef.current.clear();
    setTranscribingByRecording({});
    if (typeof window !== "undefined") {
      try {
        window.sessionStorage.removeItem(PENDING_STT_STORAGE_KEY);
      } catch {
        // Storage có thể bị chặn; state trong bộ nhớ vẫn đã được xoá.
      }
    }
    encountersRef.current = null;
    workspaceRef.current = null;
    setEncounters(null);
    setEncountersError(null);
    setWorkspace(null);
    setAudit((current) => ({ ...current, rows: null }));
    // Đăng xuất là phải sạch: bản nháp SOAP và hội thoại trợ lý đều là PHI.
    setSoapByEncounter({});
    setChatByEncounter({});
    setNoteByEncounter({});
    setChecklistByNote({});
    setIcdByNote({});
    setSearch("");
    setStatusFilter("");
    setPage(1);
  }, []);

  const signOut = useCallback(async () => {
    closeLayers();
    await api.logout();
    resetState();
    goAnon(null);
  }, [goAnon, resetState]);

  // Phiên hết hiệu lực ở bất kỳ request nào cũng đưa người dùng về đăng nhập.
  useEffect(() => {
    api.setSessionLostHandler((message) => {
      resetState();
      goAnon({ text: message, kind: "danger" });
    });
  }, [goAnon, resetState]);

  const value = useMemo<AppStateValue>(
    () => ({
      encounters,
      encountersLoading,
      encountersError,
      openEncounters,
      loadEncounters,
      transcribingEncounterIds,
      trackRecordingTranscription,

      search,
      setSearch,
      statusFilter,
      setStatusFilter,
      page,
      setPage,

      disclaimer,
      loadDisclaimer,

      apiOnline,
      checkStatus,

      prefs,
      togglePref,

      soapText,
      setSoapBlock,

      note,
      checklist,
      icdSuggestions,
      noteBanner,
      noteBusy,
      generatingNoteEncounterIds,
      noteError,
      noteDirty,
      generateNote,
      saveNote,
      acknowledgeMissingField,
      decideIcd,
      addIcdCode,
      signNote,
      discardNote,

      chat,
      sendChat,

      audit,
      setAuditAction,
      setAuditLimit,
      loadAudit,

      users,
      loadUsers,
      createUser,
      setUserActive,
      deleteUser,

      workspace,
      workspaceTab,
      setWorkspaceTab,
      loadWorkspace,
      reloadTranscripts,
      selectTranscript,
      generateSoapDraft,
      changeEncounterStatus,
      deleteEncounter,

      sourceEvidence,
      openSourceEvidence,
      closeSourceEvidence,

      signOut,
    }),
    [
      encounters,
      encountersLoading,
      encountersError,
      openEncounters,
      loadEncounters,
      transcribingEncounterIds,
      trackRecordingTranscription,
      search,
      statusFilter,
      page,
      disclaimer,
      loadDisclaimer,
      apiOnline,
      checkStatus,
      prefs,
      togglePref,
      soapText,
      setSoapBlock,
      note,
      checklist,
      icdSuggestions,
      noteBanner,
      noteBusy,
      generatingNoteEncounterIds,
      noteError,
      noteDirty,
      generateNote,
      saveNote,
      acknowledgeMissingField,
      decideIcd,
      addIcdCode,
      signNote,
      discardNote,
      chat,
      sendChat,
      audit,
      setAuditAction,
      setAuditLimit,
      loadAudit,
      users,
      loadUsers,
      createUser,
      setUserActive,
      deleteUser,
      workspace,
      workspaceTab,
      loadWorkspace,
      reloadTranscripts,
      selectTranscript,
      generateSoapDraft,
      changeEncounterStatus,
      deleteEncounter,
      sourceEvidence,
      openSourceEvidence,
      closeSourceEvidence,
      signOut,
    ],
  );

  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>;
}
