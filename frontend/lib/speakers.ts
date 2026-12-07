/* lib/speakers.ts — tách lượt thoại và tự nhận diện ai là bác sĩ, ai là bệnh nhân.
 * ============================================================================
 *
 * VÌ SAO CÓ FILE NÀY
 * Bản ghi thật thường KHÔNG có nhãn người nói. Người gõ (hoặc máy đọc chính tả)
 * cho ra từng lượt trên một dòng, nhiều khi chỉ có dấu gạch đầu dòng:
 *
 *     Chào anh, hôm nay trong người thế nào?
 *     – Mấy hôm nay tôi bị đau âm ỉ ở vùng bụng trên.
 *     – Cơn đau có lan đi đâu không?
 *
 * Trước đây giao diện chỉ nhận nhãn "Bác sĩ:" / "Bệnh nhân:" viết sẵn, dòng nào
 * không có nhãn thì nối vào lượt trước — nên cả hội thoại trên dồn thành MỘT bóng
 * thoại gán cho bệnh nhân. Không ai ngồi điền nhãn cho từng lượt, nên chỗ này tự
 * suy ra vai từ chính nội dung hội thoại.
 *
 * ĐÂY LÀ SUY LUẬN CỦA MÁY, KHÔNG PHẢI DỮ LIỆU NGUỒN
 * `parseTranscript` trả về `inferred: true` khi nhãn do suy ra, và giao diện phải
 * hiện nhãn cảnh báo đó cho bác sĩ biết. Không bao giờ im lặng gán lời cho người
 * khác trong một bệnh án.
 *
 * TẠM THỜI Ở FRONTEND
 * Chỗ đúng nhất để làm việc này là bộ chuẩn hoá phía máy chủ
 * (`src/transcript/normalizer.py`): nó có bản gốc, có offset map để neo dữ kiện,
 * và kết quả sẽ dùng chung cho cả workflow SOAP/ICD (những bước đó lọc theo
 * `turn.speaker == "doctor"`). File này CỐ TÌNH không đổi gì phía đó.
 *
 * Khi máy chủ bắt đầu tự gắn nhãn, `parseTranscript` thấy nhãn rõ ràng và bỏ qua
 * toàn bộ phần suy luận — không cần sửa giao diện, và file này xoá được.
 *
 * ĐỘ CHÍNH XÁC ĐÃ ĐO
 * Bộ dấu hiệu dưới đây chọn bằng cách đối chiếu trên 24 bản ghi mẫu có nhãn ở
 * `data/mock_data/transcripts_txt` (xoá nhãn đi rồi đoán lại): 800/800 lượt đúng.
 * Lưu ý các file mẫu đó sinh từ cùng một khuôn nên nhiều câu lặp lại y nguyên —
 * con số 100% là phép thử tỉnh táo, KHÔNG phải mức chính xác kỳ vọng trên bản ghi
 * thật. Trên một bản ghi thật ngoài bộ mẫu, kết quả là 18/18 lượt đúng.
 */

export type SpeakerName = "Bác sĩ" | "Bệnh nhân";

export type TurnData = {
  who: SpeakerName;
  text: string;
  time: string;
  low?: boolean;
};

export type ParsedTranscript = {
  turns: TurnData[];
  /** true khi nhãn người nói do suy ra từ nội dung, không có trong bản ghi. */
  inferred: boolean;
};

const DOCTOR: SpeakerName = "Bác sĩ";
const PATIENT: SpeakerName = "Bệnh nhân";

/** Nhãn người nói do máy chủ chuẩn hoá sẵn (`_normalize_speaker_labels`). */
const EXPLICIT_LABEL = /^(Bác sĩ|Bệnh nhân)\s*:\s*(.*)$/;

/** Gạch đầu dòng đánh dấu một lượt thoại mới: "– Nội dung", "- Nội dung". */
const DIALOGUE_DASH = /^[-–—]\s*/;

/* ---- Bộ dấu hiệu -----------------------------------------------------------
 *
 * `atStart` = chỉ tính khi đứng ĐẦU lượt và đứng một mình (theo sau là dấu câu).
 * Tiểu từ mở đầu câu trả lời là dấu hiệu luân phiên mạnh nhất trong hội thoại,
 * nên weight 2; nhưng phải chặn "Có thấy đau không?" (bác sĩ hỏi) khỏi bị tính
 * như "Có, đau lắm" (bệnh nhân trả lời).
 *
 * `requiresNumber` = chỉ tính khi ngay sau đó là con số. "huyết áp 130/85" là bác
 * sĩ đọc sinh hiệu; "thuốc huyết áp tôi vẫn uống" là bệnh nhân kể thuốc đang dùng.
 */
type Cue = {
  phrase: string;
  weight?: number;
  atStart?: boolean;
  requiresNumber?: boolean;
};

/** Từ bác sĩ dùng để gọi bệnh nhân. Bệnh nhân gọi lại là "bác sĩ" — xem cue dưới. */
const ADDRESS_TERMS = ["bác", "anh", "chị", "em", "cô", "chú", "ông", "bà", "cháu", "con"];

const DOCTOR_CUES: Cue[] = [
  // Bác sĩ nói với bệnh nhân.
  { phrase: "chào {address}" },
  { phrase: "{address} có" },
  { phrase: "{address} thấy" },
  { phrase: "{address} bị" },
  { phrase: "{address} nằm" },
  { phrase: "của {address}" },
  { phrase: "cho {address}" },
  { phrase: "mời {address}" },
  { phrase: "nhé" },
  { phrase: "tôi hỏi" },
  { phrase: "tôi khám" },
  { phrase: "tôi sẽ khám" },
  { phrase: "để tôi" },
  { phrase: "được rồi", atStart: true, weight: 2 },

  // Thao tác khám và sinh hiệu do bác sĩ đọc ra.
  { phrase: "hít sâu" },
  { phrase: "há miệng" },
  { phrase: "nghe phổi" },
  { phrase: "thăm khám" },
  { phrase: "kiểm tra" },
  { phrase: "bất thường" },
  { phrase: "huyết áp", requiresNumber: true },
  { phrase: "mạch", requiresNumber: true },
  { phrase: "nhiệt độ", requiresNumber: true },
  { phrase: "nhịp thở", requiresNumber: true },
  { phrase: "spo2", requiresNumber: true },

  // Chẩn đoán, chỉ định, kế hoạch — chỉ bác sĩ đưa ra.
  { phrase: "chẩn đoán" },
  // Cách nói giảm nhẹ khi đưa chẩn đoán sơ bộ — chỉ bác sĩ dùng.
  { phrase: "nhiều khả năng" },
  { phrase: "khả năng là" },
  { phrase: "nghi ngờ" },
  { phrase: "theo dõi thêm" },
  { phrase: "chỉ định" },
  { phrase: "kê đơn" },
  { phrase: "đơn thuốc" },
  { phrase: "xét nghiệm" },
  { phrase: "công thức máu" },
  { phrase: "siêu âm" },
  { phrase: "x-quang" },
  { phrase: "kết quả" },
  { phrase: "tái khám" },
];

const PATIENT_CUES: Cue[] = [
  // Bệnh nhân gọi bác sĩ.
  { phrase: "bác sĩ" },

  // Kể triệu chứng ở ngôi thứ nhất.
  { phrase: "tôi bị" },
  { phrase: "tôi có" },
  { phrase: "tôi thấy" },
  { phrase: "tôi đau" },
  { phrase: "tôi đến" },
  { phrase: "tôi hiểu" },
  { phrase: "tôi hay" },
  { phrase: "tôi không" },
  { phrase: "tôi chưa" },
  { phrase: "tôi vẫn" },
  { phrase: "tôi cũng" },
  { phrase: "em bị" },
  { phrase: "cháu bị" },
  { phrase: "đúng rồi" },

  // Tiểu từ mở đầu lượt trả lời.
  { phrase: "vâng", atStart: true, weight: 2 },
  { phrase: "dạ", atStart: true, weight: 2 },
  { phrase: "ừ", atStart: true, weight: 2 },
  { phrase: "có", atStart: true, weight: 2 },
  { phrase: "không", atStart: true, weight: 2 },
  { phrase: "á", atStart: true, weight: 2 },
  { phrase: "ồ", atStart: true, weight: 2 },
];

/** Câu hỏi nghiêng về bác sĩ: đo trên bộ mẫu, 64% lượt bác sĩ có dấu "?" so với 7% ở bệnh nhân. */
const QUESTION_WEIGHT = 1;

/* ---- Biên từ ---------------------------------------------------------------
 * KHÔNG dùng `\w`/`\b`: trong JavaScript `\w` chỉ là [A-Za-z0-9_], nên chữ có dấu
 * không được coi là ký tự từ và cue sẽ khớp cả vào giữa từ tiếng Việt.
 */
const WORD = "[\\p{L}\\p{N}_]";

type CompiledCue = { pattern: RegExp; weight: number };

function compileCue({ phrase, weight = 1, atStart, requiresNumber }: Cue): CompiledCue {
  const body = phrase
    .split("{address}")
    .map(escapeRegExp)
    .join(`(?:${ADDRESS_TERMS.map(escapeRegExp).join("|")})`);

  if (atStart) {
    return { pattern: new RegExp(`^(?:${body})(?=\\s*[,.!?…]|$)`, "u"), weight };
  }

  const numeric = requiresNumber ? "\\s*:?\\s*\\d" : "";
  return {
    pattern: new RegExp(`(?<!${WORD})(?:${body})(?!${WORD})${numeric}`, "gu"),
    weight,
  };
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

const COMPILED_DOCTOR = DOCTOR_CUES.map(compileCue);
const COMPILED_PATIENT = PATIENT_CUES.map(compileCue);

function countCues(text: string, cues: CompiledCue[]): number {
  let total = 0;
  for (const { pattern, weight } of cues) {
    if (pattern.global) {
      // `matchAll` cần cờ `g`; cue đầu lượt neo `^` nên chỉ khớp một lần.
      total += [...text.matchAll(pattern)].length * weight;
    } else if (pattern.test(text)) {
      total += weight;
    }
  }
  return total;
}

/** Vai của một lượt xét riêng lẻ, hoặc null khi dấu hiệu hai bên ngang nhau. */
function scoreUtterance(utterance: string): SpeakerName | null {
  const text = utterance.toLowerCase();
  let doctor = countCues(text, COMPILED_DOCTOR);
  const patient = countCues(text, COMPILED_PATIENT);
  if (utterance.includes("?")) doctor += QUESTION_WEIGHT;

  if (doctor > patient) return DOCTOR;
  if (patient > doctor) return PATIENT;
  return null;
}

const otherSpeaker = (speaker: SpeakerName): SpeakerName => (speaker === DOCTOR ? PATIENT : DOCTOR);

/**
 * Gán vai cho từng lượt.
 *
 * Chấm điểm từng lượt trước, rồi lan từ mỗi lượt đã chắc chắn ra hai phía và đổi
 * vai mỗi bước: hội thoại khám bệnh gần như luôn luân phiên hỏi - đáp, nên một mốc
 * chắc chắn đủ để suy ra cả đoạn xung quanh. Trả về toàn null khi không lượt nào
 * có dấu hiệu — khi đó bên gọi phải giữ nguyên cách hiển thị cũ chứ không đoán bừa.
 */
function inferSpeakers(utterances: string[]): (SpeakerName | null)[] {
  const labels = utterances.map(scoreUtterance);
  const firstKnown = labels.findIndex((label) => label !== null);
  if (firstKnown === -1) return labels;

  for (let index = firstKnown - 1; index >= 0; index -= 1) {
    labels[index] = otherSpeaker(labels[index + 1] as SpeakerName);
  }
  for (let index = firstKnown + 1; index < labels.length; index += 1) {
    if (labels[index] === null) labels[index] = otherSpeaker(labels[index - 1] as SpeakerName);
  }
  return labels;
}

/**
 * Cách hiểu cũ: chỉ nhận nhãn viết sẵn. Dòng không có nhãn được nối vào lượt liền
 * trước — đó là đoạn xuống dòng giữa câu, không phải người mới nói.
 *
 * Giữ nguyên cho hai trường hợp: bản ghi ĐÃ có nhãn (người hoặc máy chủ gắn, không
 * đoán lại), và bản ghi không có dấu hiệu nào để suy ra (không bịa).
 */
function parseLabelled(content: string): TurnData[] {
  const turns: TurnData[] = [];

  for (const line of String(content || "").split("\n")) {
    const text = line.trim();
    if (!text) continue;

    const match = text.match(EXPLICIT_LABEL);
    if (match) {
      turns.push({ who: match[1] as SpeakerName, text: match[2], time: "" });
    } else if (turns.length) {
      turns[turns.length - 1].text += ` ${text}`;
    } else {
      // Không nhãn, không suy ra được: vẫn hiện, gán về phía bệnh nhân để không
      // bịa ra lời của bác sĩ.
      turns.push({ who: PATIENT, text, time: "" });
    }
  }

  return turns;
}

/** Ranh giới câu: dấu kết câu + khoảng trắng. Dùng khi cả bản ghi nằm trên một dòng. */
const SENTENCE_BREAK = /(?<=[.!?…])\s+/;

/**
 * Cắt bản ghi thành lượt. Hai mức, giống hệt `_segment_utterances` phía máy chủ:
 *
 *   1. THEO DÒNG — bản ghi gõ tay hoặc tải từ tệp, mỗi dòng người dùng tự xuống là
 *      một lượt. Gạch đầu dòng là dấu lượt, không phải nội dung.
 *   2. THEO CÂU — nội dung dán vào nằm trên một dòng duy nhất. Không có mức này thì
 *      cả khối là một lượt và không nhận diện được gì.
 *
 * Không có mức thứ ba cho văn bản không có cả dấu chấm: đo trên bộ mẫu, cắt bằng
 * từ khoá chỉ đúng 60% — với bài toán hai lớp thì gần như tung đồng xu, mà đoán sai
 * ở đây là gán lời bệnh nhân cho bác sĩ.
 */
function segmentUtterances(content: string, minUtterances: number): string[] {
  const byLine = String(content || "")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => line.replace(DIALOGUE_DASH, "").trim())
    .filter(Boolean);
  if (byLine.length >= minUtterances) return byLine;

  const bySentence = String(content || "")
    .split(SENTENCE_BREAK)
    .map((piece) => piece.trim())
    .filter(Boolean);
  return bySentence.length >= minUtterances ? bySentence : byLine;
}

/**
 * Tách nội dung bản ghi thành các lượt thoại.
 *
 * Có nhãn viết sẵn thì dùng nhãn đó. Không có thì suy ra vai từ nội dung và bật
 * `inferred` để giao diện dán nhãn cảnh báo.
 */
/**
 * Nhãn trong `content` có phải do MÁY thêm vào không?
 *
 * Từ khi bộ chuẩn hoá phía máy chủ tự gắn nhãn, `parseTranscript` nhìn vào `content`
 * chỉ thấy "đã có nhãn" và báo `inferred: false` — đúng theo nghĩa của nó, nhưng làm
 * mất lời cảnh báo mà bác sĩ cần. So `content` với `raw_content` thì biết ngay: bản
 * thô không có nhãn mà bản chuẩn hoá có, nghĩa là nhãn do máy suy ra.
 *
 * Suy từ dữ liệu API đang có sẵn nên không cần thêm cột CSDL nào.
 */
export function labelsWereAddedByServer(rawContent: string | null, content: string): boolean {
  if (!rawContent) return false;
  const hasLabel = (text: string) => text.split("\n").some((line) => EXPLICIT_LABEL.test(line.trim()));
  return !hasLabel(rawContent) && hasLabel(content);
}

export function parseTranscript(content: string | null | undefined): ParsedTranscript {
  const text = String(content || "");
  if (EXPLICIT_LABEL.test(text) || text.split("\n").some((line) => EXPLICIT_LABEL.test(line.trim()))) {
    return { turns: parseLabelled(text), inferred: false };
  }

  const utterances = segmentUtterances(text, 2);
  // Một đoạn văn liền không phải hội thoại: không có gì để luân phiên.
  if (utterances.length < 2) {
    return { turns: parseLabelled(text), inferred: false };
  }

  const labels = inferSpeakers(utterances);
  if (labels.every((label) => label === null)) {
    return { turns: parseLabelled(text), inferred: false };
  }

  return {
    turns: utterances.map((utterance, index) => ({
      who: labels[index] as SpeakerName,
      text: utterance,
      time: "",
    })),
    inferred: true,
  };
}
