"""Convert the Vietnamese ICD-10 XLSX catalogue to JSONL and Markdown.

The source workbook is read-only. This script uses only Python's standard
library so it can run in the project without adding an Excel dependency.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from src.icd.text import derive_retrieval_fields

from .xlsx_reader import CELL_RE, load_shared_strings, read_sheet, resolve_sheet_paths

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT_PATH = PROJECT_ROOT / "data" / "icd10" / "raw" / "icd10_vi.xlsx"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data" / "icd10" / "processed"


COLUMN_MAPPING = {
    "A": ("STT", "source.sequence", "Số thứ tự bản ghi trong danh mục"),
    "B": ("STT CHƯƠNG", "chapter.number", "Số chương ICD-10 dạng số La Mã"),
    "C": ("PHẠM VI MÃ NHÓM BỆNH", "chapter.code_range", "Khoảng mã của chương"),
    "D": ("CHAPTER NAME", "chapter.name_en", "Tên chương tiếng Anh"),
    "E": ("TÊN CHƯƠNG", "chapter.name_vi", "Tên chương tiếng Việt"),
    "F": ("MÃ KHỐI", "block.code_range", "Khoảng mã của khối"),
    "G": ("BLOCK NAME", "block.name_en", "Tên khối tiếng Anh"),
    "H": ("TÊN KHỐI", "block.name_vi", "Tên khối tiếng Việt"),
    "I": ("MÃ TIỂU KHỐI CẤP 1", "subdivision_level_1.code_range", "Khoảng mã tiểu khối cấp 1"),
    "J": ("FIRST SUB-DIVISION NAME", "subdivision_level_1.name_en", "Tên tiểu khối cấp 1 tiếng Anh"),
    "K": ("TÊN TIỂU KHỐI CẤP 1", "subdivision_level_1.name_vi", "Tên tiểu khối cấp 1 tiếng Việt"),
    "L": ("MÃ TIỂU KHỐI CẤP 2", "subdivision_level_2.code_range", "Khoảng mã tiểu khối cấp 2"),
    "M": ("SECOND SUB-DIVISION NAME", "subdivision_level_2.name_en", "Tên tiểu khối cấp 2 tiếng Anh"),
    "N": ("TÊN TIỂU KHỐI CẤP 2", "subdivision_level_2.name_vi", "Tên tiểu khối cấp 2 tiếng Việt"),
    "O": ("MÃ NHÓM BỆNH 3 KÝ TỰ", "three_character_group.code", "Mã nhóm bệnh ba ký tự"),
    "P": ("3-CHARACTER SUB-CATEGORY NAME", "three_character_group.name_en", "Tên nhóm bệnh ba ký tự tiếng Anh"),
    "Q": ("TÊN NHÓM BỆNH 3 KÝ TỰ", "three_character_group.name_vi", "Tên nhóm bệnh ba ký tự tiếng Việt"),
    "R": ("MÃ BỆNH", "code", "Mã ICD-10 của bản ghi"),
    "S": ("MÃ BỆNH KHÔNG DẤU", "source_code_without_dot", "Mã bệnh không có dấu chấm theo nguồn"),
    "T": ("DISEASE NAME WHO 2019 (ENGLISH)", "name_en", "Tên bệnh WHO 2019 tiếng Anh"),
    "U": (
        "ADDITIONAL CODING GUIDANCE WHO 2019 (ENGLISH)",
        "additional_coding_guidance_en",
        "Hướng dẫn mã hóa bổ sung WHO 2019 tiếng Anh",
    ),
    "V": ("TÊN BỆNH", "name_vi", "Tên bệnh tiếng Việt"),
    "W": (
        "HƯỚNG DẪN MÃ HÓA BỔ SUNG CỦA WHO 2019",
        "additional_coding_guidance_vi",
        "Hướng dẫn mã hóa bổ sung WHO 2019 tiếng Việt",
    ),
    "X": ("MÃ KHÔNG ĐƯỢC DÙNG LÀ BỆNH CHÍNH", "not_allowed_as_primary", "Cờ mã không được dùng làm bệnh chính"),
    "Y": (
        "MÃ KHÔNG KHUYẾN KHÍCH DÙNG LÀ BỆNH CHÍNH",
        "discouraged_as_primary",
        "Cờ mã không khuyến khích dùng làm bệnh chính",
    ),
    "Z": (
        "MÃ KHÔNG ĐƯỢC SỬ DỤNG VÌ CÓ MÃ 4 HOẶC 5 KÝ TỰ CỤ THỂ HƠN",
        "requires_more_specific_code",
        "Cờ yêu cầu dùng mã 4 hoặc 5 ký tự cụ thể hơn",
    ),
    "AA": ("CHỈ SỬ DỤNG MÃ HÓA NGUYÊN NHÂN TỬ VONG", "mortality_only", "Cờ chỉ sử dụng để mã hóa nguyên nhân tử vong"),
    "AB": (
        "CÁC MÃ BỆNH CHỈ CÓ HOẶC CHỦ YẾU CÓ Ở NỮ GIỚI",
        "female_specific",
        "Cờ mã bệnh chỉ có hoặc chủ yếu có ở nữ giới",
    ),
    "AC": (
        "CÁC MÃ BỆNH CHỈ CÓ HOẶC CHỦ YẾU CÓ Ở NAM GIỚI",
        "male_specific",
        "Cờ mã bệnh chỉ có hoặc chủ yếu có ở nam giới",
    ),
}

FLAG_COLUMNS = {
    "X": "not_allowed_as_primary",
    "Y": "discouraged_as_primary",
    "Z": "requires_more_specific_code",
    "AA": "mortality_only",
    "AB": "female_specific",
    "AC": "male_specific",
}

CODE_RE = re.compile(r"^(?P<code>[A-Z][0-9]{2}(?:\.[0-9A-Z]{1,4})?)(?P<annotation>[†*]+)?$")
RANGE_RE = re.compile(r"^[A-Z][0-9]{2}(?:\.[0-9A-Z]+)?\s*[-–]\s*[A-Z][0-9]{2}(?:\.[0-9A-Z]+)?$")
TRUE_MARKERS = {"x", "1", "có", "yes", "true", "✓", "✔", "☑"}
FALSE_MARKERS = {"0", "không", "no", "false"}


def normalize_cell(value):
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, bool):
        return value
    text = unicodedata.normalize("NFC", str(value)).replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[\t\f\v ]+", " ", line).strip()
        if line:
            lines.append(line)
    text = "\n".join(lines).strip()
    if not text or text.casefold() in {"nan", "nat"}:
        return None
    return text


def cells_by_column(row: dict) -> dict[str, object]:
    result = {}
    for ref, value in row["cells"].items():
        match = CELL_RE.match(ref)
        if match:
            result[match.group(1)] = normalize_cell(value)
    return result


def normalize_code_text(value) -> str | None:
    value = normalize_cell(value)
    if value is None:
        return None
    return str(value).upper()


def parse_source_code(value) -> tuple[str | None, str | None, bool]:
    source = normalize_code_text(value)
    if source is None:
        return None, None, False
    match = CODE_RE.fullmatch(source)
    if not match:
        return source, None, False
    return match.group("code"), match.group("annotation"), True


def compare_token(value) -> str:
    text = normalize_code_text(value) or ""
    return re.sub(r"[.\s]", "", text).casefold()


def parse_flag(raw, source_code, canonical_code):
    raw = normalize_cell(raw)
    if raw is None:
        return False, "blank_marker_column"
    if isinstance(raw, bool):
        return raw, "boolean"
    folded = str(raw).casefold()
    if folded in TRUE_MARKERS:
        return True, "explicit_true_marker"
    if folded in FALSE_MARKERS:
        return False, "explicit_false_marker"
    raw_cmp = compare_token(raw)
    known_codes = {compare_token(source_code), compare_token(canonical_code)}
    known_codes.discard("")
    if raw_cmp in known_codes:
        return True, "matching_code_marker"
    return None, "unrecognized"


def structure_level(code: str) -> int | None:
    match = CODE_RE.fullmatch(code)
    if not match:
        return None
    canonical = match.group("code")
    if "." not in canonical:
        return 3
    return 3 + len(canonical.split(".", 1)[1])


def structural_parent_candidates(code: str) -> list[str]:
    if "." not in code:
        return []
    base, suffix = code.split(".", 1)
    candidates = []
    for end in range(len(suffix) - 1, 0, -1):
        candidates.append(f"{base}.{suffix[:end]}")
    candidates.append(base)
    return candidates


def optional_node(**kwargs):
    return kwargs if any(value is not None for value in kwargs.values()) else None


def int_if_digits(value):
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return value


def classify_row(columns: dict[str, object], header_values: dict[str, str]) -> str:
    non_null = {key: value for key, value in columns.items() if value is not None}
    if not non_null:
        return "blank"
    if all(columns.get(col) == value for col, value in header_values.items()):
        return "repeated_header"
    if all(str(columns.get(col)) == str(index) for index, col in enumerate(COLUMN_MAPPING, start=1)):
        return "heading_or_description"
    raw_code = normalize_code_text(columns.get("R"))
    canonical, _, valid = parse_source_code(raw_code)
    if valid and canonical:
        return "three_character_group" if "." not in canonical else "detailed_code"
    if raw_code and RANGE_RE.fullmatch(raw_code):
        return "block"
    if raw_code:
        return "unknown"
    if columns.get("C") and not raw_code and not columns.get("F"):
        return "chapter"
    if columns.get("F") and not raw_code:
        return "block"
    if any(columns.get(col) for col in ("A", "D", "E", "T", "V")):
        return "heading_or_description"
    return "unknown"


def find_header_row(rows: list[dict]) -> tuple[int, dict[str, str]] | None:
    for row in rows:
        columns = cells_by_column(row)
        if columns.get("R") == "MÃ BỆNH" and columns.get("V") == "TÊN BỆNH":
            return row["row"], {col: str(columns.get(col)) for col in COLUMN_MAPPING}
    return None


def make_source_fields(columns: dict[str, object], actual_headers: dict[str, str]):
    return {actual_headers[col]: columns.get(col) for col in COLUMN_MAPPING}


def make_search_text(record: dict) -> str:
    parts = [f"Mã ICD-10 {record['code']}"]
    for key in ("name_vi", "name_en"):
        if record.get(key):
            parts.append(record[key])
    chapter = record.get("chapter") or {}
    block = record.get("block") or {}
    group = record.get("three_character_group") or {}
    if chapter.get("name_vi"):
        parts.append(f"Chương {chapter.get('number') or ''}: {chapter['name_vi']}")
    if block.get("code_range"):
        parts.append(f"Khối {block['code_range']}: {block.get('name_vi') or ''}")
    if group.get("code"):
        parts.append(f"Nhóm {group['code']}: {group.get('name_vi') or ''}")
    if record.get("additional_coding_guidance_vi"):
        parts.append(record["additional_coding_guidance_vi"])
    return ". ".join(part for part in parts if part).strip() + "."


def md_text(value) -> str:
    if value is None:
        return "null"
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def write_markdown(path: Path, records: list[dict], metadata: dict, mapping: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("---\n")
        handle.write('title: "Danh mục ICD-10 Việt Nam"\n')
        handle.write(f'source_file: "{metadata["source_file"]}"\n')
        handle.write(f'source_sheet: "{metadata["data_sheet"]}"\n')
        handle.write(f"record_count: {len(records)}\n")
        handle.write(f'generated_at: "{metadata["generated_at"]}"\n')
        handle.write('language: "vi"\n')
        handle.write("---\n\n")
        handle.write("# Danh mục ICD-10 Việt Nam\n\n")
        handle.write("Tài liệu được tạo từ workbook nguồn, giữ nguyên tiếng Việt và thuật ngữ y khoa. ")
        handle.write("Mỗi mục chứa mã chuẩn, phân cấp, tên bệnh, hướng dẫn mã hóa và các cờ cảnh báo.\n\n")
        handle.write("## Mapping cột nguồn\n\n")
        handle.write("| Cột | Tên cột Excel | Trường chuẩn | Ý nghĩa |\n")
        handle.write("|---|---|---|---|\n")
        for item in mapping:
            handle.write(
                f"| {item['excel_column']} | {md_text(item['excel_header'])} | "
                f"`{item['standard_field']}` | {md_text(item['meaning'])} |\n"
            )
        handle.write("\n")

        previous_chapter = None
        previous_block = None
        previous_group = None
        for record in records:
            chapter = record.get("chapter") or {}
            block = record.get("block") or {}
            group = record.get("three_character_group") or {}
            chapter_key = (chapter.get("number"), chapter.get("code_range"), chapter.get("name_vi"))
            block_key = (block.get("code_range"), block.get("name_vi"))
            group_key = (group.get("code"), group.get("name_vi"))
            if chapter_key != previous_chapter:
                handle.write(
                    f"# Chương {md_text(chapter.get('number'))}: {md_text(chapter.get('name_vi'))} "
                    f"({md_text(chapter.get('code_range'))})\n\n"
                )
                if chapter.get("name_en"):
                    handle.write(f"Tên tiếng Anh: {md_text(chapter['name_en'])}.\n\n")
                previous_chapter = chapter_key
                previous_block = None
                previous_group = None
            if block_key != previous_block:
                handle.write(f"## Khối {md_text(block.get('code_range'))}: {md_text(block.get('name_vi'))}\n\n")
                if block.get("name_en"):
                    handle.write(f"Tên tiếng Anh: {md_text(block['name_en'])}.\n\n")
                previous_block = block_key
                previous_group = None
            if group_key != previous_group:
                handle.write(f"### Nhóm {md_text(group.get('code'))}: {md_text(group.get('name_vi'))}\n\n")
                if group.get("name_en"):
                    handle.write(f"Tên tiếng Anh: {md_text(group['name_en'])}.\n\n")
                previous_group = group_key

            title = record.get("name_vi") or record.get("name_en") or "Không có tên"
            handle.write(f"#### {record['code']} — {md_text(title)}\n\n")
            handle.write(f"- Loại bản ghi: `{record['record_type']}`\n")
            handle.write(f"- Mã tìm kiếm chính xác: `{record['code_normalized']}`\n")
            if record.get("code_annotation"):
                handle.write(f"- Ký hiệu chú thích trong nguồn: `{record['code_annotation']}`\n")
            handle.write(f"- Cấp mã: {record['level']}\n")
            handle.write(f"- Mã cha: `{md_text(record.get('parent_code'))}`\n")
            handle.write(f"- Liên kết mã cha được suy ra: `{str(record['parent_code_inferred']).lower()}`\n")
            handle.write(f"- Tên tiếng Việt: {md_text(record.get('name_vi'))}\n")
            handle.write(f"- Tên tiếng Anh: {md_text(record.get('name_en'))}\n")
            if record.get("subdivision_level_1"):
                node = record["subdivision_level_1"]
                handle.write(f"- Tiểu khối cấp 1: {md_text(node.get('code_range'))} — {md_text(node.get('name_vi'))}\n")
            if record.get("subdivision_level_2"):
                node = record["subdivision_level_2"]
                handle.write(f"- Tiểu khối cấp 2: {md_text(node.get('code_range'))} — {md_text(node.get('name_vi'))}\n")
            if record.get("additional_coding_guidance_vi"):
                handle.write(f"- Hướng dẫn mã hóa (VI): {md_text(record['additional_coding_guidance_vi'])}\n")
            if record.get("additional_coding_guidance_en"):
                handle.write(f"- Hướng dẫn mã hóa (EN): {md_text(record['additional_coding_guidance_en'])}\n")
            handle.write("- Cờ cảnh báo:\n")
            for flag in FLAG_COLUMNS.values():
                value = record[flag]
                text_value = "null" if value is None else str(value).lower()
                handle.write(f"  - `{flag}`: `{text_value}`\n")
            handle.write(f"- Nguồn: sheet `{metadata['data_sheet']}`, dòng {record['source']['row']}\n\n")


def write_validation_markdown(path: Path, report: dict) -> None:
    validation = report["validation"]
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("# Báo cáo kiểm tra chuyển đổi ICD-10 Việt Nam\n\n")
        handle.write(f"- File nguồn: `{report['source']['file']}`\n")
        handle.write(f"- SHA-256: `{report['source']['sha256']}`\n")
        handle.write(f"- Sheet dữ liệu: `{report['survey']['data_sheet']}`\n")
        handle.write(
            f"- Kích thước: {report['survey']['dimension']} ({report['survey']['row_count']} dòng, {report['survey']['column_count']} cột)\n"
        )
        handle.write(f"- Số bản ghi mã xuất ra: {report['output']['record_count']}\n\n")
        handle.write("## Phân loại dòng\n\n")
        for key, value in report["row_classification_counts"].items():
            handle.write(f"- `{key}`: {value}\n")
        handle.write("\n## Kết quả validation\n\n")
        checks = [
            ("Dòng không xác định", len(validation["unknown_rows"])),
            ("Mã không đúng cấu trúc", len(validation["invalid_codes"])),
            ("Mã trùng sau chuẩn hóa", len(validation["duplicate_canonical_codes"])),
            ("Cờ không nhận diện", len(validation["unrecognized_flag_values"])),
            ("Sai khác với cột mã không dấu nguồn", len(validation["source_code_without_dot_mismatches"])),
            ("Thiếu mã cha trực tiếp", len(validation["missing_direct_parent_warnings"])),
        ]
        for label, count in checks:
            handle.write(f"- {label}: {count}\n")
        handle.write("\nChi tiết đầy đủ của mọi cảnh báo nằm trong `validation_report.json`.\n")


def convert(input_path: Path, output_dir: Path) -> dict:
    source_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
    generated_at = datetime.now(UTC).isoformat()
    with zipfile.ZipFile(input_path) as archive:
        shared_strings = load_shared_strings(archive)
        sheet_refs = resolve_sheet_paths(archive)
        loaded_sheets = []
        for sheet_ref in sheet_refs:
            sheet_data = read_sheet(archive, str(sheet_ref["path"]), shared_strings)
            loaded_sheets.append({**sheet_ref, **sheet_data})

    candidates = []
    for sheet in loaded_sheets:
        header = find_header_row(sheet["rows"])
        if header:
            candidates.append((sheet, header))
    if len(candidates) != 1:
        raise RuntimeError(f"Expected exactly one ICD-10 data sheet, found {len(candidates)}")
    data_sheet, (header_row_number, actual_headers) = candidates[0]

    header_mismatches = []
    mapping = []
    for col, (expected_header, standard_field, meaning) in COLUMN_MAPPING.items():
        actual = actual_headers.get(col)
        if actual != expected_header:
            header_mismatches.append({"column": col, "expected": expected_header, "actual": actual})
        mapping.append(
            {
                "excel_column": col,
                "excel_header": actual,
                "standard_field": standard_field,
                "meaning": meaning,
                "meaning_identified": True,
            }
        )

    row_by_number = {row["row"]: row for row in data_sheet["rows"]}
    dimension = data_sheet["dimension"] or ""
    dimension_match = re.search(r":([A-Z]+)([0-9]+)$", dimension)
    last_row = int(dimension_match.group(2)) if dimension_match else max(row_by_number, default=0)
    classification_counts = Counter()
    classified_rows = []
    record_rows = []
    unknown_rows = []
    invalid_codes = []
    for row_number in range(1, last_row + 1):
        row = row_by_number.get(row_number, {"row": row_number, "cells": {}, "formulas": None})
        columns = cells_by_column(row)
        classification = classify_row(columns, actual_headers)
        classification_counts[classification] += 1
        classified_rows.append({"row": row_number, "classification": classification})
        if classification in {"three_character_group", "detailed_code"}:
            record_rows.append((row, columns, classification))
        elif classification == "unknown":
            unknown_rows.append({"row": row_number, "source_fields": make_source_fields(columns, actual_headers)})
            if columns.get("R") is not None:
                invalid_codes.append({"row": row_number, "value": normalize_code_text(columns.get("R"))})

    preliminary = []
    canonical_rows: dict[str, list[int]] = defaultdict(list)
    for row, columns, classification in record_rows:
        source_code = normalize_code_text(columns.get("R"))
        canonical, annotation, valid = parse_source_code(source_code)
        if not valid or canonical is None:
            invalid_codes.append({"row": row["row"], "value": source_code})
            continue
        canonical_rows[canonical].append(row["row"])
        preliminary.append((row, columns, classification, source_code, canonical, annotation))

    canonical_set = set(canonical_rows)
    records = []
    unrecognized_flags = []
    flag_method_counts = {flag: Counter() for flag in FLAG_COLUMNS.values()}
    source_no_dot_mismatches = []
    missing_direct_parent_warnings = []
    for row, columns, classification, source_code, canonical, annotation in preliminary:
        code_normalized = canonical.replace(".", "")
        source_code_without_dot = normalize_code_text(columns.get("S"))
        expected_source_without_dot = canonical.replace(".", "")
        if source_code_without_dot != expected_source_without_dot:
            source_no_dot_mismatches.append(
                {
                    "row": row["row"],
                    "code": source_code,
                    "expected": expected_source_without_dot,
                    "actual": source_code_without_dot,
                }
            )

        candidates = structural_parent_candidates(canonical)
        parent_code = None
        parent_exists = None
        if candidates:
            direct_candidate = candidates[0]
            parent_code = next((candidate for candidate in candidates if candidate in canonical_set), direct_candidate)
            parent_exists = parent_code in canonical_set
            if direct_candidate not in canonical_set:
                missing_direct_parent_warnings.append(
                    {
                        "row": row["row"],
                        "code": canonical,
                        "missing_direct_parent": direct_candidate,
                        "fallback_parent": parent_code if parent_exists else None,
                    }
                )

        flags = {}
        for col, flag_name in FLAG_COLUMNS.items():
            value, method = parse_flag(columns.get(col), source_code, canonical)
            flags[flag_name] = value
            flag_method_counts[flag_name][method] += 1
            if method == "unrecognized":
                unrecognized_flags.append(
                    {
                        "row": row["row"],
                        "code": source_code,
                        "column": col,
                        "field": flag_name,
                        "value": columns.get(col),
                    }
                )

        chapter = {
            "number": columns.get("B"),
            "code_range": normalize_code_text(columns.get("C")),
            "name_en": columns.get("D"),
            "name_vi": columns.get("E"),
        }
        block = {
            "code_range": normalize_code_text(columns.get("F")),
            "name_en": columns.get("G"),
            "name_vi": columns.get("H"),
        }
        group = {
            "code": normalize_code_text(columns.get("O")),
            "name_en": columns.get("P"),
            "name_vi": columns.get("Q"),
        }
        record = {
            "record_id": f"icd10_vi:{source_code}:row_{row['row']}",
            "record_type": classification,
            "source": {
                "file": input_path.name,
                "sheet": data_sheet["name"],
                "row": row["row"],
                "sequence": int_if_digits(columns.get("A")),
            },
            "code": canonical,
            "code_normalized": code_normalized,
            "code_annotation": annotation,
            "source_code": source_code,
            "source_code_without_dot": source_code_without_dot,
            "name_vi": columns.get("V"),
            "name_en": columns.get("T"),
            "additional_coding_guidance_vi": columns.get("W"),
            "additional_coding_guidance_en": columns.get("U"),
            "chapter": chapter,
            "block": block,
            "subdivision_level_1": optional_node(
                code_range=normalize_code_text(columns.get("I")),
                name_en=columns.get("J"),
                name_vi=columns.get("K"),
            ),
            "subdivision_level_2": optional_node(
                code_range=normalize_code_text(columns.get("L")),
                name_en=columns.get("M"),
                name_vi=columns.get("N"),
            ),
            "three_character_group": group,
            "parent_code": parent_code,
            "parent_code_inferred": bool(candidates),
            "parent_code_exists_in_source": parent_exists,
            "level": structure_level(canonical),
            **flags,
            "source_fields": make_source_fields(columns, actual_headers),
        }
        record["search_text"] = make_search_text(record)
        record.update(derive_retrieval_fields(record))
        records.append(record)

    duplicate_canonical_codes = [
        {"code": code, "rows": rows} for code, rows in sorted(canonical_rows.items()) if len(rows) > 1
    ]
    flag_counts = {
        flag: {
            "true": sum(record[flag] is True for record in records),
            "false": sum(record[flag] is False for record in records),
            "null": sum(record[flag] is None for record in records),
            "recognition_methods": dict(sorted(flag_method_counts[flag].items())),
        }
        for flag in FLAG_COLUMNS.values()
    }

    sample_indexes = sorted(
        {
            0,
            1,
            2,
            max(0, len(records) // 2 - 1),
            len(records) // 2,
            min(len(records) - 1, len(records) // 2 + 1),
            max(0, len(records) - 3),
            max(0, len(records) - 2),
            max(0, len(records) - 1),
        }
    )
    sample_records = [
        {
            "source_row": records[index]["source"]["row"],
            "code": records[index]["source_code"],
            "name_vi": records[index]["name_vi"],
            "chapter_range": records[index]["chapter"]["code_range"],
            "block_range": records[index]["block"]["code_range"],
        }
        for index in sample_indexes
        if records
    ]

    survey_sheets = [
        {
            "name": sheet["name"],
            "state": sheet["state"],
            "dimension": sheet["dimension"],
            "non_empty_row_count": len(sheet["rows"]),
            "max_column_count": sheet["max_col"],
            "formula_count": sheet["formula_count"],
        }
        for sheet in loaded_sheets
    ]
    metadata = {
        "source_file": input_path.name,
        "data_sheet": data_sheet["name"],
        "generated_at": generated_at,
    }
    report = {
        "source": {"file": str(input_path), "sha256": source_hash},
        "generated_at": generated_at,
        "survey": {
            "sheets": survey_sheets,
            "data_sheet": data_sheet["name"],
            "dimension": data_sheet["dimension"],
            "row_count": last_row,
            "column_count": data_sheet["max_col"],
            "header_row": header_row_number,
            "headers": actual_headers,
            "representative_data_rows": sample_records,
        },
        "column_mapping": mapping,
        "row_classification_counts": dict(sorted(classification_counts.items())),
        "row_classifications": classified_rows,
        "output": {
            "record_count": len(records),
            "three_character_group_count": classification_counts["three_character_group"],
            "detailed_code_count": classification_counts["detailed_code"],
            "chapter_count": len({(r["chapter"]["number"], r["chapter"]["code_range"]) for r in records}),
            "block_count": len({r["block"]["code_range"] for r in records if r["block"]["code_range"]}),
        },
        "flag_counts": flag_counts,
        "validation": {
            "header_mismatches": header_mismatches,
            "unknown_rows": unknown_rows,
            "invalid_codes": invalid_codes,
            "duplicate_canonical_codes": duplicate_canonical_codes,
            "unrecognized_flag_values": unrecognized_flags,
            "source_code_without_dot_mismatches": source_no_dot_mismatches,
            "missing_direct_parent_warnings": missing_direct_parent_warnings,
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "icd10_vi.jsonl"
    markdown_path = output_dir / "icd10_vi.md"
    mapping_path = output_dir / "column_mapping.json"
    validation_json_path = output_dir / "validation_report.json"
    validation_md_path = output_dir / "validation_report.md"
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    write_markdown(markdown_path, records, metadata, mapping)
    with mapping_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(mapping, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with validation_json_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    write_validation_markdown(validation_md_path, report)

    return {
        "files": [
            str(jsonl_path),
            str(markdown_path),
            str(mapping_path),
            str(validation_json_path),
            str(validation_md_path),
        ],
        "record_count": len(records),
        "classification_counts": dict(classification_counts),
        "validation_counts": {key: len(value) for key, value in report["validation"].items()},
        "flag_counts": flag_counts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert the Vietnamese ICD-10 workbook to JSONL and Markdown.")
    parser.add_argument("input", type=Path, nargs="?", default=DEFAULT_INPUT_PATH)
    parser.add_argument("output_dir", type=Path, nargs="?", default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()
    result = convert(args.input, args.output_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
