/* app/(shell)/icd/page.tsx — Từ điển ICD-10 (BL-023).
 * ============================================================================
 *
 * Tra cứu độc lập với luồng gợi ý AI trong bàn làm việc (`IcdPanel`). Cột trái
 * là ô tìm kiếm (ưu tiên — bác sĩ thực tế gõ tìm là chính) và cây 4 tầng để
 * tra theo ngữ cảnh khi chưa biết tên chính xác; cột phải là chi tiết mã đang
 * chọn. Thiết kế dạng Master-Detail cân đối, hiện đại.
 */

"use client";

import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { PageHead } from "@/components/ui/layout";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/states";
import { Pager } from "@/components/ui/table";
import { errorDetail, icdChapters, icdSearch } from "@/lib/api";
import type { IcdCatalogChapter, IcdCatalogNode } from "@/lib/types";
import { toast } from "@/lib/overlay";
import { Icon } from "@/components/ui/Icon";
import { IcdTree } from "@/components/screens/icd/IcdTree";
import { IcdDetail } from "@/components/screens/icd/IcdDetail";

const SEARCH_LIMIT = 20;
const DEBOUNCE_MS = 250;

export default function IcdDictionaryPage() {
  return (
    <div className="icddict-page">
      <PageHead
        title="Từ điển ICD-10"
        sub="Tra cứu toàn diện hệ thống phân loại bệnh tật quốc tế ICD-10 và hướng dẫn mã hóa chuẩn WHO."
      />
      <IcdDictionaryWorkbench />
    </div>
  );
}

function IcdDictionaryWorkbench() {
  const [chapters, setChapters] = useState<IcdCatalogChapter[] | null>(null);
  const [chaptersError, setChaptersError] = useState<{ message: string; status?: number } | null>(null);

  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [results, setResults] = useState<IcdCatalogNode[] | null>(null);
  const [total, setTotal] = useState(0);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);

  // `?code=J18.1` mở thẳng một mã. Đây là đích của nút trích dẫn ở tab Mã ICD:
  // bác sĩ bấm để đối chiếu mã trợ lý gợi ý với danh mục, mở ở tab mới nên
  // không mất chỗ đang soạn dở.
  const codeFromUrl = useSearchParams().get("code");
  const [selectedCode, setSelectedCode] = useState<string | null>(codeFromUrl);

  useEffect(() => {
    if (codeFromUrl) setSelectedCode(codeFromUrl);
  }, [codeFromUrl]);

  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);

  async function loadChapters() {
    setChaptersError(null);
    try {
      const response = await icdChapters();
      if (!response.ok) {
        setChaptersError({ message: await errorDetail(response, "Không tải được danh sách chương"), status: response.status });
        return;
      }
      setChapters(await response.json());
    } catch {
      setChaptersError({ message: "Không gọi được API" });
    }
  }

  useEffect(() => {
    void loadChapters();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!query.trim()) {
      setResults(null);
      setSearchError(null);
      return;
    }
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => void runSearch(query, offset), DEBOUNCE_MS);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, offset]);

  async function runSearch(q: string, currentOffset: number) {
    setSearchLoading(true);
    setSearchError(null);
    try {
      const response = await icdSearch({ q, limit: SEARCH_LIMIT, offset: currentOffset });
      if (!response.ok) {
        setSearchError(await errorDetail(response, "Tìm kiếm thất bại"));
        return;
      }
      const body = await response.json();
      setResults(body.items);
      setTotal(body.total);
    } catch {
      setSearchError("Không gọi được API");
    } finally {
      setSearchLoading(false);
    }
  }

  function onSearchInput(value: string) {
    setQuery(value);
    setOffset(0);
  }

  function clearSearch() {
    setQuery("");
    setOffset(0);
    setResults(null);
    searchInputRef.current?.focus();
  }

  const isSearching = query.trim().length > 0;

  return (
    <div className="icddict__workbench">
      {/* CỘT TRÁI: Tìm kiếm & Cây danh mục */}
      <aside className="icddict__sidebar">
        {/* Thanh tìm kiếm Master */}
        <div className="icddict__search-bar">
          <div className="icddict__search-input-wrap">
            <span className="icddict__search-icon">
              {searchLoading ? <Icon name="spinner" size={16} className="spin" /> : <Icon name="search" size={16} />}
            </span>
            <input
              ref={searchInputRef}
              type="text"
              className="icddict__search-input"
              placeholder="Tìm mã hoặc tên bệnh (vd: A00, sốt xuất huyết, cúm...)"
              value={query}
              onChange={(e) => onSearchInput(e.target.value)}
            />
            {query.trim() ? (
              <button type="button" className="icddict__search-clear-btn" title="Xóa tìm kiếm" onClick={clearSearch}>
                <Icon name="x" size={13} />
              </button>
            ) : null}
          </div>
        </div>

        {/* Thanh thông tin trạng thái danh mục / tìm kiếm */}
        <div className="icddict__status-strip">
          {isSearching ? (
            <div className="icddict__status-text">
              {searchLoading ? (
                <span>Đang tìm kiếm...</span>
              ) : (
                <span>
                  Tìm thấy <strong>{total.toLocaleString("vi-VN")}</strong> kết quả cho &ldquo;{query}&rdquo;
                </span>
              )}
            </div>
          ) : (
            <div className="icddict__status-text">
              <span>Danh mục <strong>{chapters?.length || 21}</strong> chương · 15.844 mã bệnh</span>
            </div>
          )}
          {isSearching ? (
            <button type="button" className="icddict__reset-filter-btn" onClick={clearSearch}>
              Duyệt theo cây
            </button>
          ) : null}
        </div>

        {/* Thân danh sách cuốn mượt */}
        <div className="icddict__sidebar-scroll">
          {isSearching ? (
            searchLoading && !results ? (
              <div className="icddict__loading-state">
                <Skeleton lines={6} />
              </div>
            ) : searchError ? (
              <div className="icddict__error-state">
                <ErrorState message={searchError} onRetry={() => void runSearch(query, offset)} />
              </div>
            ) : !results || !results.length ? (
              <EmptyState title="Không tìm thấy mã nào" text="Thử tìm bằng mã hoặc tên bệnh khác không dấu." compact iconName="search" />
            ) : (
              <div className="icddict__search-results">
                {results.map((node) => {
                  const isSelected = selectedCode === node.code;
                  return (
                    <div
                      key={node.code}
                      role="button"
                      tabIndex={0}
                      className={`icddict__result-item${isSelected ? " is-selected" : ""}`}
                      onClick={() => setSelectedCode(node.code)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelectedCode(node.code);
                        }
                      }}
                    >
                      <div className="icddict__result-top">
                        <span className="icdcode icdcode--result">{node.code}</span>
                        <button
                          type="button"
                          className="icddict__item-copy-btn"
                          title={`Sao chép ${node.code}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            void navigator.clipboard?.writeText(`${node.code} - ${node.name_vi}`);
                            toast.success(`Đã sao chép: ${node.code} - ${node.name_vi}`);
                          }}
                        >
                          <Icon name="copy" size={13} />
                        </button>
                      </div>
                      <div className="icddict__result-title">{node.name_vi}</div>
                    </div>
                  );
                })}
                {total > SEARCH_LIMIT ? (
                  <div className="icddict__pagination-wrap">
                    <Pager
                      page={Math.floor(offset / SEARCH_LIMIT) + 1}
                      pages={Math.ceil(total / SEARCH_LIMIT)}
                      onGo={(page) => setOffset((page - 1) * SEARCH_LIMIT)}
                    />
                  </div>
                ) : null}
              </div>
            )
          ) : chaptersError ? (
            <div className="icddict__error-state">
              <ErrorState message={chaptersError.message} status={chaptersError.status} onRetry={() => void loadChapters()} />
            </div>
          ) : !chapters ? (
            <div className="icddict__loading-state">
              <Skeleton lines={7} />
            </div>
          ) : (
            <IcdTree chapters={chapters} selectedCode={selectedCode} onSelectCode={setSelectedCode} />
          )}
        </div>
      </aside>

      {/* CỘT PHẢI: Khung chi tiết lâm sàng (Inspector) */}
      <main className="icddict__inspector">
        <div className="icddict__inspector-scroll">
          <IcdDetail code={selectedCode} />
        </div>
      </main>
    </div>
  );
}

