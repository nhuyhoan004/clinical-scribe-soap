"""BL-023 — method duyệt cây và tìm kiếm cho từ điển ICD (`ICDCatalogIndex`).

Không dùng `LexicalRetriever` cho các test này: nó bỏ qua FTS khi query "trông
giống mã" không khớp tuyệt đối và không có offset — hai điều `browse_search`
phải làm ngược lại cho ô tìm kiếm của từ điển (xem docstring `browse_search`).
"""

import json

from src.icd.index import ICDCatalogIndex


def _record(
    record_id: str,
    code: str,
    name: str,
    *,
    record_type: str = "detailed_code",
    chapter_number: str = "",
    chapter_name_vi: str = "",
    block_code_range: str = "",
    block_name_vi: str = "",
    mortality_only: bool = False,
) -> dict:
    return {
        "record_id": record_id,
        "record_type": record_type,
        "code": code,
        "code_normalized": code.replace(".", "").upper(),
        "name_vi": name,
        "name_en": "",
        "additional_coding_guidance_vi": None,
        "additional_coding_guidance_en": None,
        "parent_code": code.split(".")[0] if "." in code else None,
        "level": 4 if "." in code else 3,
        "search_text": f"{code} {name}",
        "not_allowed_as_primary": False,
        "discouraged_as_primary": False,
        "requires_more_specific_code": False,
        "mortality_only": mortality_only,
        "female_specific": False,
        "male_specific": False,
        "chapter": {"number": chapter_number, "name_vi": chapter_name_vi} if chapter_number else None,
        "block": {"code_range": block_code_range, "name_vi": block_name_vi} if block_code_range else None,
    }


def _write_catalog(path, records):
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )


_CATALOG = [
    _record(
        "A00",
        "A00",
        "Bệnh tả",
        record_type="three_character_group",
        chapter_number="I",
        chapter_name_vi="Bệnh truyền nhiễm và ký sinh trùng",
        block_code_range="A00-A09",
        block_name_vi="Bệnh truyền nhiễm đường ruột",
    ),
    _record(
        "A00.0",
        "A00.0",
        "Bệnh tả do vi khuẩn Vibrio cholerae 01",
        chapter_number="I",
        chapter_name_vi="Bệnh truyền nhiễm và ký sinh trùng",
        block_code_range="A00-A09",
        block_name_vi="Bệnh truyền nhiễm đường ruột",
    ),
    _record(
        "A00.9",
        "A00.9",
        "Bệnh tả, không xác định",
        chapter_number="I",
        chapter_name_vi="Bệnh truyền nhiễm và ký sinh trùng",
        block_code_range="A00-A09",
        block_name_vi="Bệnh truyền nhiễm đường ruột",
    ),
    _record(
        "A01",
        "A01",
        "Bệnh thương hàn",
        record_type="three_character_group",
        chapter_number="I",
        chapter_name_vi="Bệnh truyền nhiễm và ký sinh trùng",
        block_code_range="A00-A09",
        block_name_vi="Bệnh truyền nhiễm đường ruột",
    ),
    _record(
        "J20",
        "J20",
        "Viêm phế quản cấp tính",
        record_type="three_character_group",
        chapter_number="X",
        chapter_name_vi="Bệnh hệ hô hấp",
        block_code_range="J20-J22",
        block_name_vi="Nhiễm trùng đường hô hấp dưới cấp khác",
    ),
]


def _index(tmp_path):
    source = tmp_path / "catalog.jsonl"
    cache = tmp_path / "index.db"
    _write_catalog(source, _CATALOG)
    return ICDCatalogIndex.ensure(source, cache)


def test_chapters_returns_who_order_not_alphabetical(tmp_path):
    """`X` phải đứng sau `I` — dù theo bảng chữ cái `"I" < "X"` là đúng ngẫu
    nhiên ở ví dụ 2 chương này, cái cần khoá lại là thứ tự KHÔNG dựa vào
    ORDER BY chapter_number (chuỗi) mà dựa vào vị trí trong file nguồn."""
    idx = _index(tmp_path)
    chapters = idx.chapters()
    assert [c["chapter_number"] for c in chapters] == ["I", "X"]
    assert chapters[0]["code_count"] == 4
    assert chapters[1]["code_count"] == 1


def test_blocks_in_chapter_scoped_to_chapter(tmp_path):
    idx = _index(tmp_path)
    blocks = idx.blocks_in_chapter("I")
    assert [b["block_code_range"] for b in blocks] == ["A00-A09"]
    assert blocks[0]["code_count"] == 4
    assert idx.blocks_in_chapter("XVI") == []


def test_groups_in_block_returns_only_group_headers(tmp_path):
    idx = _index(tmp_path)
    groups = idx.groups_in_block("A00-A09")
    assert [g.code for g in groups] == ["A00", "A01"]
    assert all(g.record_type == "three_character_group" for g in groups)


def test_codes_in_group_returns_children_ordered_by_code(tmp_path):
    idx = _index(tmp_path)
    codes = idx.codes_in_group("A00")
    assert [c.code for c in codes] == ["A00.0", "A00.9"]


def test_codes_in_group_empty_when_group_has_no_detailed_children(tmp_path):
    """A01 không có mã 4-5 ký tự con trong catalog test này — client phải tự
    tra `get("A01")` để lấy chi tiết, đúng như docstring của method."""
    idx = _index(tmp_path)
    assert idx.codes_in_group("A01") == []


def test_browse_search_ranks_exact_phrase_over_loose_token_match(tmp_path):
    idx = _index(tmp_path)
    rows, total = idx.browse_search("benh ta")
    assert total >= 1
    assert rows[0].code == "A00"


def test_browse_search_matches_without_diacritics(tmp_path):
    idx = _index(tmp_path)
    rows, _ = idx.browse_search("viem phe quan")
    assert rows and rows[0].code == "J20"


def test_browse_search_code_prefix_beats_name_match(tmp_path):
    idx = _index(tmp_path)
    rows, total = idx.browse_search("A00")
    assert total == 3
    assert [r.code for r in rows] == ["A00", "A00.0", "A00.9"]


def test_browse_search_empty_query_lists_everything_paginated(tmp_path):
    idx = _index(tmp_path)
    rows, total = idx.browse_search("", limit=2, offset=0)
    assert total == len(_CATALOG)
    assert len(rows) == 2


def test_browse_search_offset_paginates_without_duplicates_or_gaps(tmp_path):
    idx = _index(tmp_path)
    page1, total = idx.browse_search("", limit=2, offset=0)
    page2, _ = idx.browse_search("", limit=2, offset=2)
    seen = {r.code for r in page1} | {r.code for r in page2}
    assert len(seen) == len(page1) + len(page2)
    assert total == len(_CATALOG)


def test_browse_search_no_match_returns_empty_not_error(tmp_path):
    idx = _index(tmp_path)
    rows, total = idx.browse_search("xyzkhongtontai123")
    assert rows == []
    assert total == 0
