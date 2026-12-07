/* components/screens/workspace/CopilotCard.tsx — thẻ trợ lý ở cột phải bàn làm việc.
 * ============================================================================
 *
 * Câu trả lời do agent LangGraph thật sinh ra (POST /chat). Danh sách câu gợi ý là
 * mẫu câu hỏi trong `lib/mock.ts`, KHÔNG phải dữ liệu bệnh nhân.
 */

"use client";

import { useEffect, useRef, useState } from "react";
import { Card } from "@/components/ui/layout";
import { EmptyState } from "@/components/ui/states";
import { Btn, IconBtn } from "@/components/ui/primitives";
import { SUGGESTIONS } from "@/lib/mock";
import { renderAssistantMessage } from "@/lib/richtext";
import { useAppState } from "@/providers/AppStateProvider";

export function CopilotCard({ onClose }: { onClose?: () => void }) {
  const { chat, sendChat, workspaceTab } = useAppState();
  const [question, setQuestion] = useState("");
  const logRef = useRef<HTMLDivElement>(null);

  // Cuộn xuống tin mới nhất, nếu không người dùng gửi xong vẫn nhìn tin cũ.
  useEffect(() => {
    const log = logRef.current;
    if (log) log.scrollTop = log.scrollHeight;
  }, [chat]);

  // Gợi ý thông minh thay đổi linh hoạt theo tab bác sĩ đang thao tác
  const suggestions =
    workspaceTab === "note"
      ? [
          "Tóm tắt ngắn gọn phần Kế hoạch",
          "Kiểm tra tương tác thuốc và chống chỉ định",
          "Đề xuất thêm chẩn đoán phân biệt",
        ]
      : workspaceTab === "icd"
        ? [
            "Giải thích tiêu chuẩn chẩn đoán mã ICD này",
            "Tìm thêm mã ICD liên quan đến triệu chứng",
            "Phân biệt mã chính và mã phụ kèm theo",
          ]
        : workspaceTab === "transcript"
          ? [
              "Trích xuất các mốc thời gian và triệu chứng",
              "Tóm tắt các phát hiện lâm sàng chính",
              "Kiểm tra thông tin tiền sử và dị ứng",
            ]
          : [
              "Tóm tắt diễn biến ca khám này",
              "Những điểm bất thường cần lưu ý",
              "Đề xuất kế hoạch theo dõi tiếp theo",
            ];

  return (
    <Card
      head={{
        icon: "copilot",
        title: "Trợ lý ghi chú",
        sub: "LangGraph agent · POST /chat",
        divided: true,
        tools: onClose
          ? [
              <IconBtn
                key="close"
                name="x"
                label="Thu gọn trợ lý"
                onClick={onClose}
              />,
            ]
          : undefined,
      }}
      className="card--fill"
      body={
        <>
          <div className="copilot" id="copilot-log" ref={logRef}>
            {chat.length ? (
              chat.map((message, index) => (
                <div
                  key={index}
                  className={
                    `bubble bubble--${message.from === "ai" ? "ai" : "me"}` +
                    (message.pending ? " is-pending" : "") +
                    (message.error ? " is-error" : "") +
                    (message.policy ? " is-policy" : "")
                  }
                >
                  {message.from === "ai" ? (
                    <span>{renderAssistantMessage(message.text)}</span>
                  ) : (
                    <span>{message.text}</span>
                  )}
                  {message.cite ? <span className="bubble__cite">{message.cite}</span> : null}
                </div>
              ))
            ) : (
              <EmptyState
                title="Hỏi trợ lý về ca khám này"
                text="Câu trả lời do agent trên máy chủ sinh ra; bác sĩ vẫn là người quyết định cuối cùng."
                compact
                iconName="copilot"
              />
            )}
          </div>

          {/* Gợi ý + ô nhập ghim đáy, không cuộn theo danh sách tin nhắn. */}
          <div className="copilot__foot">
            <div className="suggests">
              {suggestions.map((text) => (
                <button className="suggest" type="button" key={text} onClick={() => void sendChat(text)}>
                  {text}
                </button>
              ))}
            </div>
            <form
              className="copilot__ask"
              onSubmit={(event) => {
                event.preventDefault();
                const text = question.trim();
                if (text) void sendChat(text);
                setQuestion("");
              }}
            >
              <input
                className="input"
                placeholder="Hỏi trợ lý…"
                aria-label="Hỏi trợ lý"
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
              />
              <Btn label="Gửi" variant="primary" type="submit" size="sm" />
            </form>
          </div>
        </>
      }
    />
  );
}
