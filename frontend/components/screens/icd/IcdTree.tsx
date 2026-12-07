/* components/screens/icd/IcdTree.tsx — cây 4 tầng của từ điển ICD.
 * ============================================================================
 *
 * Chương → Khối → Nhóm 3 ký tự → Mã chi tiết. Nạp lazy theo tầng qua
 * `GET /icd/tree` — 15,8k mã không tải hết một lần được.
 */

"use client";

import { useState } from "react";
import { icdTree } from "@/lib/api";
import type { IcdCatalogBlock, IcdCatalogChapter, IcdCatalogNode } from "@/lib/types";
import { Icon } from "@/components/ui/Icon";

type Props = {
  chapters: IcdCatalogChapter[];
  selectedCode: string | null;
  onSelectCode: (code: string) => void;
};

export function IcdTree({ chapters, selectedCode, onSelectCode }: Props) {
  const [openChapter, setOpenChapter] = useState<string | null>(null);
  const [blocks, setBlocks] = useState<IcdCatalogBlock[] | null>(null);
  const [blocksLoading, setBlocksLoading] = useState(false);

  const [openBlock, setOpenBlock] = useState<string | null>(null);
  const [groups, setGroups] = useState<IcdCatalogNode[] | null>(null);
  const [groupsLoading, setGroupsLoading] = useState(false);

  const [openGroup, setOpenGroup] = useState<string | null>(null);
  const [codes, setCodes] = useState<IcdCatalogNode[] | null>(null);
  const [codesLoading, setCodesLoading] = useState(false);

  async function toggleChapter(chapterNumber: string) {
    if (openChapter === chapterNumber) {
      setOpenChapter(null);
      setBlocks(null);
      return;
    }
    setOpenChapter(chapterNumber);
    setOpenBlock(null);
    setBlocks(null);
    setGroups(null);
    setOpenGroup(null);
    setCodes(null);
    setBlocksLoading(true);
    try {
      const response = await icdTree({ chapter: chapterNumber });
      setBlocks(response.ok ? (await response.json()) : []);
    } finally {
      setBlocksLoading(false);
    }
  }

  async function toggleBlock(blockCodeRange: string) {
    if (openBlock === blockCodeRange) {
      setOpenBlock(null);
      setGroups(null);
      return;
    }
    setOpenBlock(blockCodeRange);
    setGroups(null);
    setOpenGroup(null);
    setCodes(null);
    setGroupsLoading(true);
    try {
      const response = await icdTree({ block: blockCodeRange });
      setGroups(response.ok ? (await response.json()) : []);
    } finally {
      setGroupsLoading(false);
    }
  }

  async function selectGroup(group: IcdCatalogNode) {
    onSelectCode(group.code);
    if (openGroup === group.code) {
      setOpenGroup(null);
      setCodes(null);
      return;
    }
    setOpenGroup(group.code);
    setCodes(null);
    setCodesLoading(true);
    try {
      const response = await icdTree({ group: group.code });
      setCodes(response.ok ? (await response.json()) : []);
    } finally {
      setCodesLoading(false);
    }
  }

  return (
    <div className="icdtree" role="tree">
      {chapters.map((chapter) => {
        const isChapterOpen = openChapter === chapter.chapter_number;
        return (
          <div key={chapter.chapter_number} className={`icdtree__chapter-group${isChapterOpen ? " is-expanded" : ""}`}>
            <button
              type="button"
              className={`icdrow icdrow--chapter${isChapterOpen ? " is-active" : ""}`}
              onClick={() => void toggleChapter(chapter.chapter_number)}
            >
              <span className={`icdrow__chevron${isChapterOpen ? " is-open" : ""}`}>
                <Icon name="fwd" size={12} />
              </span>
              <span className="icdrow__tag">Chương {chapter.chapter_number}</span>
              <div className="icdrow__body">
                <div className="icdrow__title">{chapter.chapter_name_vi}</div>
              </div>
              <span className="icdrow__badge-count">{chapter.code_count} mã</span>
            </button>

            {isChapterOpen ? (
              <div className="icdtree__children icdtree__children--blocks">
                {blocksLoading ? (
                  <div className="icdtree__loading">
                    <Icon name="spinner" size={14} className="spin" />
                    <span>Đang tải danh sách khối…</span>
                  </div>
                ) : (
                  (blocks || []).map((block) => {
                    const isBlockOpen = openBlock === block.block_code_range;
                    return (
                      <div key={block.block_code_range} className={`icdtree__block-group${isBlockOpen ? " is-expanded" : ""}`}>
                        <button
                          type="button"
                          className={`icdrow icdrow--block${isBlockOpen ? " is-active" : ""}`}
                          onClick={() => void toggleBlock(block.block_code_range)}
                        >
                          <span className={`icdrow__chevron${isBlockOpen ? " is-open" : ""}`}>
                            <Icon name="fwd" size={11} />
                          </span>
                          <span className="icdcode icdcode--range">{block.block_code_range}</span>
                          <div className="icdrow__body">
                            <div className="icdrow__title">{block.block_name_vi}</div>
                          </div>
                          <span className="icdrow__badge-count">{block.code_count}</span>
                        </button>

                        {isBlockOpen ? (
                          <div className="icdtree__children icdtree__children--groups">
                            {groupsLoading ? (
                              <div className="icdtree__loading">
                                <Icon name="spinner" size={14} className="spin" />
                                <span>Đang tải nhóm mã…</span>
                              </div>
                            ) : (
                              (groups || []).map((group) => {
                                const isGroupOpen = openGroup === group.code;
                                const isGroupSelected = selectedCode === group.code;
                                return (
                                  <div key={group.code} className={`icdtree__sub-group${isGroupOpen ? " is-expanded" : ""}`}>
                                    <button
                                      type="button"
                                      className={`icdrow icdrow--group${isGroupSelected ? " is-selected" : ""}${isGroupOpen ? " is-active" : ""}`}
                                      onClick={() => void selectGroup(group)}
                                    >
                                      <span className={`icdrow__chevron${isGroupOpen ? " is-open" : ""}`}>
                                        <Icon name="fwd" size={10} />
                                      </span>
                                      <span className="icdcode icdcode--group">{group.code}</span>
                                      <div className="icdrow__body">
                                        <div className="icdrow__title">{group.name_vi}</div>
                                      </div>
                                    </button>

                                    {isGroupOpen ? (
                                      <div className="icdtree__children icdtree__children--codes">
                                        {codesLoading ? (
                                          <div className="icdtree__loading">
                                            <Icon name="spinner" size={14} className="spin" />
                                            <span>Đang tải các mã chi tiết…</span>
                                          </div>
                                        ) : (
                                          (codes || []).map((code) => {
                                            const isCodeSelected = selectedCode === code.code;
                                            return (
                                              <button
                                                key={code.code}
                                                type="button"
                                                className={`icdrow icdrow--code${isCodeSelected ? " is-selected" : ""}`}
                                                onClick={() => onSelectCode(code.code)}
                                              >
                                                <span className="icdcode icdcode--leaf">{code.code}</span>
                                                <div className="icdrow__body">
                                                  <div className="icdrow__title">{code.name_vi}</div>
                                                </div>
                                              </button>
                                            );
                                          })
                                        )}
                                      </div>
                                    ) : null}
                                  </div>
                                );
                              })
                            )}
                          </div>
                        ) : null}
                      </div>
                    );
                  })
                )}
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

