"""Inspect an XLSX workbook using only Python's standard library.

This avoids adding a spreadsheet dependency to the project and is intentionally
read-only. It prints workbook/sheet metadata plus representative non-empty rows.
"""

from __future__ import annotations

import argparse
import json
import re
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"m": MAIN_NS, "r": REL_NS, "pr": PKG_REL_NS}
CELL_RE = re.compile(r"^([A-Z]+)([0-9]+)$")


def column_number(cell_ref: str) -> int:
    match = CELL_RE.match(cell_ref)
    if not match:
        raise ValueError(f"Invalid cell reference: {cell_ref}")
    value = 0
    for char in match.group(1):
        value = value * 26 + ord(char) - ord("A") + 1
    return value


def load_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    name = "xl/sharedStrings.xml"
    if name not in archive.namelist():
        return []
    root = ET.fromstring(archive.read(name))
    return ["".join(node.text or "" for node in item.findall(".//m:t", NS)) for item in root.findall("m:si", NS)]


def resolve_sheet_paths(archive: zipfile.ZipFile) -> list[dict[str, str | None]]:
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels.findall("pr:Relationship", NS)}
    sheets: list[dict[str, str | None]] = []
    for sheet in workbook.findall("m:sheets/m:sheet", NS):
        rel_id = sheet.attrib[f"{{{REL_NS}}}id"]
        target = targets[rel_id].replace("\\", "/")
        if target.startswith("/"):
            path = target.lstrip("/")
        else:
            path = str(PurePosixPath("xl") / target)
        sheets.append(
            {
                "name": sheet.attrib["name"],
                "state": sheet.attrib.get("state", "visible"),
                "path": path,
            }
        )
    return sheets


def cell_value(cell: ET.Element, shared_strings: list[str]):
    data_type = cell.attrib.get("t")
    if data_type == "inlineStr":
        return "".join(node.text or "" for node in cell.findall(".//m:t", NS))
    value_node = cell.find("m:v", NS)
    if value_node is None:
        return None
    raw = value_node.text
    if data_type == "s" and raw is not None:
        return shared_strings[int(raw)]
    if data_type == "b":
        return raw == "1"
    return raw


def read_sheet(archive: zipfile.ZipFile, path: str, shared_strings: list[str]):
    root = ET.fromstring(archive.read(path))
    dimension = root.find("m:dimension", NS)
    rows: list[dict] = []
    max_col = 0
    formula_count = 0
    styled_blank_count = 0
    for row in root.findall("m:sheetData/m:row", NS):
        cells = {}
        formulas = {}
        for cell in row.findall("m:c", NS):
            ref = cell.attrib["r"]
            max_col = max(max_col, column_number(ref))
            value = cell_value(cell, shared_strings)
            formula = cell.find("m:f", NS)
            if formula is not None:
                formula_count += 1
                formulas[ref] = formula.text
            if value is None and cell.attrib.get("s") is not None:
                styled_blank_count += 1
            if value is not None or formula is not None:
                cells[ref] = value
        if cells:
            rows.append({"row": int(row.attrib["r"]), "cells": cells, "formulas": formulas or None})
    merged = [node.attrib["ref"] for node in root.findall("m:mergeCells/m:mergeCell", NS)]
    return {
        "dimension": dimension.attrib.get("ref") if dimension is not None else None,
        "rows": rows,
        "max_col": max_col,
        "formula_count": formula_count,
        "styled_blank_count": styled_blank_count,
        "merged_ranges": merged,
    }


def representative_rows(rows: list[dict], count: int = 8):
    if len(rows) <= count * 3:
        return {"first": rows, "middle": [], "last": []}
    midpoint = len(rows) // 2
    half = count // 2
    return {
        "first": rows[:count],
        "middle": rows[max(0, midpoint - half) : midpoint + (count - half)],
        "last": rows[-count:],
    }


def column_stats(rows: list[dict]) -> dict[str, dict]:
    values: dict[str, list] = {}
    for row in rows:
        for ref, value in row["cells"].items():
            col = CELL_RE.match(ref).group(1)
            values.setdefault(col, []).append(value)
    stats = {}
    for col, items in values.items():
        strings = [str(item) for item in items if item is not None]
        counts = Counter(strings)
        stats[col] = {
            "non_null_count": len(strings),
            "distinct_count": len(counts),
            "most_common": counts.most_common(15),
        }
    return stats


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--sample-count", type=int, default=8)
    parser.add_argument("--no-column-stats", action="store_true")
    args = parser.parse_args()

    with zipfile.ZipFile(args.workbook) as archive:
        shared_strings = load_shared_strings(archive)
        sheets = resolve_sheet_paths(archive)
        result = {
            "workbook": str(args.workbook),
            "shared_string_count": len(shared_strings),
            "sheets": [],
        }
        for sheet in sheets:
            data = read_sheet(archive, str(sheet["path"]), shared_strings)
            rows = data.pop("rows")
            result["sheets"].append(
                {
                    **sheet,
                    **data,
                    "non_empty_row_count": len(rows),
                    "first_non_empty_row": rows[0]["row"] if rows else None,
                    "last_non_empty_row": rows[-1]["row"] if rows else None,
                    "samples": representative_rows(rows, args.sample_count),
                    "column_stats": None if args.no_column_stats else column_stats(rows),
                }
            )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
