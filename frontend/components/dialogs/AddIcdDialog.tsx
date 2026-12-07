/* components/dialogs/AddIcdDialog.tsx — bác sĩ tự thêm một mã ICD vào note.
 * ============================================================================
 *
 * Dùng lại `IcdTree` (đúng cây 4 tầng của trang từ điển) cho lúc chưa biết mã
 * chính xác, cộng ô tìm kiếm cho lúc gõ tìm nhanh — cùng component, khác chỗ
 * gắn (`onPick` thay vì điều hướng trang). Mã tử vong bị chặn ở server
 * (422) — dialog chỉ hiện lại đúng câu lỗi, không tự đoán trước.
 */

"use client";

import { useEffect, useState } from "react";
import { Modal } from "@/components/ui/overlay";
import { Btn } from "@/components/ui/primitives";
import { Banner } from "@/components/ui/states";
import { Toolbar } from "@/components/ui/table";
import { closeLayers, toast } from "@/lib/overlay";
import { icdChapters, icdCodeDetail, icdSearch } from "@/lib/api";
import type { IcdCatalogChapter, IcdCatalogNode } from "@/lib/types";
import { IcdTree } from "@/components/screens/icd/IcdTree";
import { useAppState } from "@/providers/AppStateProvider";

export function AddIcdDialog() {
  const { addIcdCode } = useAppState();

  const [chapters, setChapters] = useState<IcdCatalogChapter[] | null>(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<IcdCatalogNode[] | null>(null);

  const [selected, setSelected] = useState<{ code: string; name_vi: string } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessage] = useState<React.ReactNode>(null);

  async function pickFromTree(code: string) {
    const cached = results?.find((r) => r.code === code);
    if (cached) {
      setSelected({ code, name_vi: cached.name_vi });
      return;
    }
    setSelected({ code, name_vi: "…" });
    const response = await icdCodeDetail(code);
    if (response.ok) {
      const detail = await response.json();
      setSelected({ code, name_vi: detail.name_vi });
    }
  }

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const response = await icdChapters();
      if (!cancelled && response.ok) setChapters(await response.json());
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!query.trim()) {
      setResults(null);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(async () => {
      const response = await icdSearch({ q: query, limit: 15, offset: 0 });
      if (!cancelled && response.ok) {
        const body = await response.json();
        setResults(body.items);
      }
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query]);

  async function submit() {
    if (!selected) return;
    setSubmitting(true);
    setMessage(null);
    const error = await addIcdCode(selected.code);
    setSubmitting(false);
    if (error) {
      setMessage(<Banner text={error} tone="danger" />);
      return;
    }
    closeLayers();
    toast(`Đã thêm mã ${selected.code}`);
  }

  return (
    <Modal
      title="Thêm mã ICD"
      wide
      body={
        <div className="icddict">
          <Banner text="Mã bác sĩ tự thêm được ghi nhận ngay, không qua bước chờ xác nhận như mã trợ lý gợi ý." tone="info" />

          <div style={{ marginTop: "12px" }}>
            <Toolbar placeholder="Tìm mã hoặc tên bệnh — không cần gõ dấu" value={query} onSearch={setQuery} />
          </div>

          <div style={{ marginTop: "10px", maxHeight: "320px", overflowY: "auto" }}>
            {query.trim() ? (
              (results || []).map((node) => (
                <button
                  key={node.code}
                  type="button"
                  className={`transcriptpick${selected?.code === node.code ? " is-active" : ""}`}
                  onClick={() => setSelected({ code: node.code, name_vi: node.name_vi })}
                >
                  <div style={{ minWidth: 0, textAlign: "left" }}>
                    <div className="personrow__name">{node.code}</div>
                    <div className="personrow__sub">{node.name_vi}</div>
                  </div>
                </button>
              ))
            ) : chapters ? (
              <IcdTree chapters={chapters} selectedCode={selected?.code || null} onSelectCode={pickFromTree} />
            ) : null}
          </div>

          {selected ? (
            <div className="table__meta" style={{ marginTop: "10px" }}>
              Đã chọn: <strong>{selected.code}</strong> — {selected.name_vi}
            </div>
          ) : null}

          {message}
        </div>
      }
      foot={
        <>
          <Btn label="Huỷ" onClick={closeLayers} />
          <Btn
            label="Thêm mã"
            variant="primary"
            icon="plus"
            disabled={submitting || !selected}
            onClick={() => void submit()}
          />
        </>
      }
    />
  );
}
