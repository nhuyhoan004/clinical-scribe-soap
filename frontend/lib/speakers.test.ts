/* lib/speakers.test.ts — kiểm tra bộ nhận diện người nói.
 * ============================================================================
 *
 * Chạy bằng test runner có sẵn của Node (`npm test`), không thêm dependency nào.
 *
 * Phép đo chính lấy 24 bản ghi mẫu ĐÃ CÓ NHÃN ở `data/mock_data/transcripts_txt`
 * làm đáp án: xoá nhãn đi, cho `parseTranscript` đoán lại, rồi đối chiếu. Sửa bộ
 * dấu hiệu mà làm tụt độ chính xác là test này đổ.
 *
 * Ngưỡng đặt ở 0.95 chứ không phải 1.0 dù hiện đo được 100%: các file mẫu sinh từ
 * cùng một khuôn nên nhiều câu lặp y nguyên, chốt cứng 1.0 sẽ biến một khác biệt
 * vô hại thành lỗi đỏ.
 */

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { parseTranscript } from "./speakers.ts";

const SAMPLE_DIR = path.join(import.meta.dirname, "..", "..", "data", "mock_data", "transcripts_txt");

test("giữ nguyên nhãn có sẵn, không đoán lại", () => {
  const { turns, inferred } = parseTranscript("Bác sĩ: Anh thấy thế nào?\nBệnh nhân: Tôi đau bụng.");

  assert.equal(inferred, false);
  assert.deepEqual(
    turns.map((turn) => turn.who),
    ["Bác sĩ", "Bệnh nhân"],
  );
  assert.equal(turns[1].text, "Tôi đau bụng.");
});

test("nối dòng không nhãn vào lượt liền trước khi bản ghi đã có nhãn", () => {
  const { turns } = parseTranscript("Bác sĩ: Anh thấy thế nào\nvà từ khi nào?");

  assert.equal(turns.length, 1);
  assert.equal(turns[0].text, "Anh thấy thế nào và từ khi nào?");
});

test("suy ra vai cho hội thoại có gạch đầu dòng, không có nhãn", () => {
  const { turns, inferred } = parseTranscript(
    [
      "Chào anh, hôm nay trong người thế nào?",
      "– Mấy hôm nay tôi bị đau âm ỉ ở vùng bụng trên.",
      "– Cơn đau có lan ra sau lưng không?",
      "– Không, chỉ đau cố định ở vùng trên bụng thôi.",
    ].join("\n"),
  );

  assert.equal(inferred, true);
  assert.deepEqual(
    turns.map((turn) => turn.who),
    ["Bác sĩ", "Bệnh nhân", "Bác sĩ", "Bệnh nhân"],
  );
  // Gạch đầu dòng là dấu lượt, không phải nội dung.
  assert.equal(turns[1].text, "Mấy hôm nay tôi bị đau âm ỉ ở vùng bụng trên.");
});

test("tiểu từ mở đầu thắng dấu hiệu chuyên môn trong cùng lượt", () => {
  // "xét nghiệm" và "nhé" là dấu hiệu bác sĩ, nhưng "Vâng," mở đầu lượt trả lời.
  const { turns } = parseTranscript(
    ["Chúng ta sẽ làm thêm xét nghiệm để kiểm tra.", "– Vâng, làm xét nghiệm giúp tôi nhé."].join("\n"),
  );

  assert.deepEqual(
    turns.map((turn) => turn.who),
    ["Bác sĩ", "Bệnh nhân"],
  );
});

test("không lẫn câu hỏi 'Có thấy…' của bác sĩ với câu đáp 'Có,' của bệnh nhân", () => {
  const { turns } = parseTranscript(
    ["Tôi hỏi thêm: có thấy phân đen không?", "– Có, mấy hôm nay phân sẫm màu."].join("\n"),
  );

  assert.deepEqual(
    turns.map((turn) => turn.who),
    ["Bác sĩ", "Bệnh nhân"],
  );
});

test("sinh hiệu chỉ tính cho bác sĩ khi kèm con số", () => {
  // "thuốc huyết áp" là bệnh nhân kể thuốc đang dùng, không phải bác sĩ đọc sinh hiệu.
  const { turns } = parseTranscript(
    ["Huyết áp 130/85, mạch 92 lần/phút.", "– Thuốc huyết áp tôi vẫn uống hằng ngày."].join("\n"),
  );

  assert.deepEqual(
    turns.map((turn) => turn.who),
    ["Bác sĩ", "Bệnh nhân"],
  );
});

test("một đoạn văn liền không bị coi là hội thoại", () => {
  const { turns, inferred } = parseTranscript("Bệnh nhân đau bụng ba ngày, không sốt.");

  assert.equal(inferred, false);
  assert.equal(turns.length, 1);
});

test("chuỗi rỗng không sinh lượt nào", () => {
  assert.deepEqual(parseTranscript("").turns, []);
  assert.deepEqual(parseTranscript(null).turns, []);
});

test("không đổi kết quả khi chạy lại trên chính đầu ra của mình", () => {
  const source = ["Chào anh, anh thấy thế nào?", "– Tôi bị đau bụng ba ngày rồi."].join("\n");
  const first = parseTranscript(source);
  const relabelled = first.turns.map((turn) => `${turn.who}: ${turn.text}`).join("\n");
  const second = parseTranscript(relabelled);

  assert.deepEqual(
    second.turns.map((turn) => turn.who),
    first.turns.map((turn) => turn.who),
  );
  // Lần hai đọc được nhãn rõ ràng nên không còn là suy luận.
  assert.equal(second.inferred, false);
});

test("đoán đúng trên 95% lượt của bộ bản ghi mẫu có nhãn", () => {
  const files = readdirSync(SAMPLE_DIR).filter((name) => name.startsWith("ENC-") && name.endsWith(".txt"));
  assert.ok(files.length >= 20, `cần ít nhất 20 bản ghi mẫu, thấy ${files.length}`);

  let total = 0;
  let correct = 0;

  for (const name of files.sort()) {
    const expected: string[] = [];
    const stripped: string[] = [];

    for (const raw of readFileSync(path.join(SAMPLE_DIR, name), "utf8").split("\n")) {
      const line = raw.trim();
      const match = line.match(/^(Bác sĩ|Bệnh nhân)\s*:\s*(.*)$/);
      if (!match || !match[2]) continue;
      expected.push(match[1]);
      stripped.push(match[2]);
    }

    const { turns, inferred } = parseTranscript(stripped.join("\n"));
    assert.equal(inferred, true, `${name}: phải suy ra được vai`);
    assert.equal(turns.length, expected.length, `${name}: số lượt phải khớp`);

    total += expected.length;
    correct += turns.filter((turn, index) => turn.who === expected[index]).length;
  }

  const accuracy = correct / total;
  console.log(`    → ${correct}/${total} lượt đúng = ${(accuracy * 100).toFixed(2)}%`);
  assert.ok(accuracy > 0.95, `độ chính xác ${(accuracy * 100).toFixed(2)}% phải trên 95%`);
});
