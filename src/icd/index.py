from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from src.icd.models import ICDRecord
from src.icd.query import DEFAULT_MODIFIER_CONFIG_PATH
from src.icd.text import DEFAULT_ALIAS_PATH, derive_retrieval_fields
from src.icd.text_normalization import normalize_whitespace

# Trọng số bm25 khớp với `LexicalRetriever._fts` (src/icd/lexical.py) — cùng một
# bảng FTS, cùng cách xếp hạng cột. Từ điển không dùng lại `LexicalRetriever` vì
# nó bỏ qua FTS khi query "trông giống mã" mà không khớp tuyệt đối, và không có
# offset — không hợp với ô tìm kiếm gõ dở dang.
_BM25_WEIGHTS = "0.0, 12.0, 10.0, 8.0, 7.0, 3.0, 1.0, 0.25"

INDEX_SCHEMA_VERSION = "icd-fts-v5"
DEFAULT_CATALOG_ID = "ICD-10-VI"
DEFAULT_SOURCE_PATH = Path(__file__).resolve().parents[2] / "data" / "icd10" / "processed" / "icd10_vi.jsonl"
DEFAULT_CACHE_PATH = Path(__file__).resolve().parents[2] / "data" / "icd10" / "index" / "icd10_fts.db"
_OPEN_INDEXES: dict[str, ICDCatalogIndex] = {}


class ICDCatalogIndex:
    def __init__(self, cache_path: Path, metadata: dict[str, Any], connection: sqlite3.Connection):
        self.cache_path = cache_path
        self.metadata = metadata
        self._connection = connection
        self._lock = threading.RLock()
        # Danh mục dựng một lần cho mỗi instance — xem ghi chú ở `records()`.
        self._records_cache: list[ICDRecord] | None = None

    @classmethod
    def ensure(
        cls,
        source_jsonl: str | Path = DEFAULT_SOURCE_PATH,
        cache_path: str | Path = DEFAULT_CACHE_PATH,
    ) -> ICDCatalogIndex:
        source = Path(source_jsonl).resolve()
        cache = Path(cache_path).resolve()
        if not source.exists():
            raise FileNotFoundError(f"ICD catalog JSONL not found: {source}")

        source_sha256 = _sha256(source)
        retrieval_config_sha256 = _combined_sha256(
            DEFAULT_ALIAS_PATH,
            DEFAULT_MODIFIER_CONFIG_PATH,
        )
        cache_key = str(cache)
        active = _OPEN_INDEXES.get(cache_key)
        if active is not None:
            if (
                active.metadata.get("source_sha256") == source_sha256
                and active.metadata.get("retrieval_config_sha256") == retrieval_config_sha256
                and active.metadata.get("index_schema_version") == INDEX_SCHEMA_VERSION
            ):
                return active
            active.close()
        if cache.exists():
            existing = _open_if_valid(cache, source_sha256, retrieval_config_sha256)
            if existing is not None:
                _OPEN_INDEXES[cache_key] = existing
                return existing

        cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache.with_name(f"{cache.name}.tmp")
        if temporary.exists():
            temporary.unlink()
        _build_index(source, temporary, source_sha256, retrieval_config_sha256)
        temporary.replace(cache)
        connection = _connect(cache)
        index = cls(cache, _read_metadata(connection), connection)
        _OPEN_INDEXES[cache_key] = index
        return index

    @property
    def record_count(self) -> int:
        return int(self.metadata["record_count"])

    def records(self) -> list[ICDRecord]:
        """Toàn bộ danh mục, dựng một lần rồi giữ lại.

        Bản trước quét lại cả bảng và dựng lại ~15.800 object pydantic ở MỖI lần
        gọi, mà bộ tra dense gọi nó cho từng lượt tra mã — đo được 7,6 giây cho một
        truy vấn, và một note có vài chẩn đoán thì riêng bước ICD đã mất gần một
        phút.

        Giữ trong instance là an toàn: danh mục chỉ đổi khi tệp nguồn đổi, mà lúc đó
        `ICDCatalogIndex.ensure()` dựng lại index mới (khớp theo `source_sha256`)
        chứ không sửa cái đang có. Các `ICDRecord` là model chỉ đọc.
        """
        if self._records_cache is None:
            with self._lock:
                rows = self._connection.execute("SELECT * FROM icd_entries ORDER BY record_id").fetchall()
            self._records_cache = [_record_from_row(row) for row in rows]
        return self._records_cache

    def get(self, identifier: str) -> ICDRecord:
        with self._lock:
            row = self._connection.execute(
                """
                SELECT * FROM icd_entries
                WHERE record_id = ? OR code = ? OR code_normalized = ?
                ORDER BY CASE WHEN record_id = ? THEN 0 WHEN code = ? THEN 1 ELSE 2 END, record_id
                LIMIT 1
                """,
                (identifier, identifier, identifier, identifier, identifier),
            ).fetchone()
        if row is None:
            raise KeyError(f"ICD catalog record not found: {identifier}")
        return _record_from_row(row)

    def chapters(self) -> list[dict[str, Any]]:
        """22 chương, theo đúng thứ tự phân loại WHO (không phải thứ tự chữ cái của
        số La Mã — `"II"` < `"IX"` theo bảng chữ cái nhưng chương IX đứng sau).
        Sắp theo `rowid`, tức đúng thứ tự dòng trong JSONL nguồn."""
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT chapter_number, chapter_name_vi, COUNT(*) AS code_count
                FROM icd_entries
                WHERE chapter_number != ''
                GROUP BY chapter_number, chapter_name_vi
                ORDER BY MIN(rowid)
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def blocks_in_chapter(self, chapter_number: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT block_code_range, block_name_vi, COUNT(*) AS code_count
                FROM icd_entries
                WHERE chapter_number = ? AND block_code_range != ''
                GROUP BY block_code_range, block_name_vi
                ORDER BY MIN(rowid)
                """,
                (chapter_number,),
            ).fetchall()
        return [dict(row) for row in rows]

    def groups_in_block(self, block_code_range: str) -> list[ICDRecord]:
        """Các nhóm 3 ký tự (tầng gấp lại trong cây) thuộc một khối."""
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM icd_entries
                WHERE block_code_range = ? AND record_type = 'three_character_group'
                ORDER BY code
                """,
                (block_code_range,),
            ).fetchall()
        return [_record_from_row(row) for row in rows]

    def codes_in_group(self, parent_code: str) -> list[ICDRecord]:
        """Mã con của một nhóm 3 ký tự. Rỗng nếu nhóm đó tự nó đã là mã dùng được
        (không có mã 4-5 ký tự cụ thể hơn) — khi đó tra chính `parent_code` qua
        `get()` để lấy chi tiết."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM icd_entries WHERE parent_code = ? ORDER BY code",
                (parent_code,),
            ).fetchall()
        return [_record_from_row(row) for row in rows]

    def browse_search(self, q: str, *, limit: int = 20, offset: int = 0) -> tuple[list[ICDRecord], int]:
        """Tìm kiếm cho từ điển: tiền tố mã trước, rồi FTS trên tên/alias/khối,
        theo offset/limit phía server (15,8k mã không render phẳng được ở client).

        Không dùng `LexicalRetriever.retrieve`: nó trả `[]` ngay khi query "trông
        giống mã" mà không khớp tuyệt đối (đúng cho truy xuất lâm sàng, sai cho ô
        tìm kiếm gõ dở dang), không có offset, và trả kèm điểm số lâm sàng không
        nên lộ ra ở màn tra cứu.
        """
        query = normalize_whitespace(q or "")
        with self._lock:
            if not query:
                total = self._connection.execute("SELECT COUNT(*) FROM icd_entries").fetchone()[0]
                rows = self._connection.execute(
                    "SELECT * FROM icd_entries ORDER BY code LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
                return [_record_from_row(row) for row in rows], total

            code_prefix = query.upper().replace(" ", "")
            code_rows = self._connection.execute(
                "SELECT record_id FROM icd_entries WHERE code LIKE ? ORDER BY code",
                (f"{code_prefix}%",),
            ).fetchall()

            tokens = query.split()
            escaped = [token.replace(chr(34), chr(34) * 2) for token in tokens]
            # Cụm liền kề trước ("benh ta"* đòi "ta"-prefix đi NGAY SAU "benh"):
            # AND rời từng token xếp "Bệnh sán dây taenia" trên "Bệnh tả" khi gõ
            # "benh ta", vì bm25 hạ điểm "benh" (từ quá phổ biến) mà không thưởng
            # cho việc hai từ đứng cạnh nhau. Cụm liền kề không có nhược điểm đó.
            phrase_expr = '"' + " ".join(escaped) + '"*' if len(escaped) > 1 else f'"{escaped[0]}"*'
            and_expr = " ".join(f'"{token}"*' for token in escaped)
            fts_rows: list[sqlite3.Row] = []
            for expr in dict.fromkeys((phrase_expr, and_expr)):
                try:
                    fts_rows = self._connection.execute(
                        f"""
                        SELECT e.record_id
                        FROM icd_fts
                        JOIN icd_entries e ON e.record_id = icd_fts.record_id
                        WHERE icd_fts MATCH ?
                        ORDER BY bm25(icd_fts, {_BM25_WEIGHTS})
                        """,
                        (expr,),
                    ).fetchall()
                except sqlite3.OperationalError:
                    fts_rows = []
                if fts_rows:
                    break

            ordered_ids = list(dict.fromkeys([row["record_id"] for row in (*code_rows, *fts_rows)]))
            total = len(ordered_ids)
            page_ids = ordered_ids[offset : offset + limit]
            if not page_ids:
                return [], total
            placeholders = ",".join("?" for _ in page_ids)
            rows = self._connection.execute(
                f"SELECT * FROM icd_entries WHERE record_id IN ({placeholders})",
                page_ids,
            ).fetchall()
        by_id = {row["record_id"]: _record_from_row(row) for row in rows}
        return [by_id[record_id] for record_id in page_ids if record_id in by_id], total

    def close(self) -> None:
        if _OPEN_INDEXES.get(str(self.cache_path)) is self:
            _OPEN_INDEXES.pop(str(self.cache_path), None)
        with self._lock:
            self._connection.close()

    def __enter__(self) -> ICDCatalogIndex:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    return connection


def _open_if_valid(
    cache: Path,
    source_sha256: str,
    retrieval_config_sha256: str,
) -> ICDCatalogIndex | None:
    connection: sqlite3.Connection | None = None
    try:
        connection = _connect(cache)
        metadata = _read_metadata(connection)
        if (
            metadata.get("source_sha256") == source_sha256
            and metadata.get("retrieval_config_sha256") == retrieval_config_sha256
            and metadata.get("index_schema_version") == INDEX_SCHEMA_VERSION
        ):
            return ICDCatalogIndex(cache, metadata, connection)
    except (OSError, sqlite3.Error, ValueError):
        pass
    if connection is not None:
        connection.close()
    return None


def _build_index(
    source: Path,
    target: Path,
    source_sha256: str,
    retrieval_config_sha256: str,
) -> None:
    connection = sqlite3.connect(target)
    try:
        connection.execute("PRAGMA journal_mode = DELETE")
        connection.executescript(
            """
            CREATE TABLE icd_entries (
                record_id TEXT PRIMARY KEY,
                record_type TEXT NOT NULL,
                code TEXT NOT NULL UNIQUE,
                code_normalized TEXT NOT NULL,
                name_vi TEXT NOT NULL,
                name_en TEXT NOT NULL,
                additional_coding_guidance_vi TEXT,
                additional_coding_guidance_en TEXT,
                parent_code TEXT,
                parent_name_vi TEXT NOT NULL,
                block_name_vi TEXT NOT NULL,
                chapter_number TEXT NOT NULL,
                chapter_name_vi TEXT NOT NULL,
                block_code_range TEXT NOT NULL,
                level INTEGER NOT NULL,
                not_allowed_as_primary INTEGER,
                discouraged_as_primary INTEGER,
                requires_more_specific_code INTEGER,
                mortality_only INTEGER,
                female_specific INTEGER,
                male_specific INTEGER,
                search_text TEXT NOT NULL,
                aliases_vi TEXT NOT NULL,
                positive_guidance_terms TEXT NOT NULL,
                exclusion_terms TEXT NOT NULL,
                coding_instructions TEXT NOT NULL,
                neutral_guidance TEXT NOT NULL,
                lexical_text TEXT NOT NULL,
                dense_text TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE icd_fts USING fts5(
                record_id UNINDEXED,
                code,
                code_normalized,
                name_vi,
                aliases_vi,
                name_en,
                lexical_text,
                context_text,
                tokenize='unicode61 remove_diacritics 2'
            );
            CREATE TABLE index_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )
        record_count = 0
        with source.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    raw = json.loads(line)
                    record = _record_from_payload(raw)
                except (json.JSONDecodeError, TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid ICD catalog JSONL at line {line_number}: {exc}") from exc
                connection.execute(
                    "INSERT INTO icd_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    _record_values(record),
                )
                connection.execute(
                    "INSERT INTO icd_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record.record_id,
                        record.code,
                        record.code_normalized,
                        record.name_vi,
                        "\n".join(record.aliases_vi),
                        record.name_en,
                        record.lexical_text,
                        "\n".join(part for part in (record.parent_name_vi, record.block_name_vi) if part),
                    ),
                )
                record_count += 1
        metadata = {
            "catalog_id": DEFAULT_CATALOG_ID,
            "source_sha256": source_sha256,
            "retrieval_config_sha256": retrieval_config_sha256,
            "index_schema_version": INDEX_SCHEMA_VERSION,
            "record_count": str(record_count),
        }
        connection.executemany("INSERT INTO index_metadata VALUES (?, ?)", metadata.items())
        connection.commit()
    except Exception:
        connection.rollback()
        connection.close()
        if target.exists():
            target.unlink()
        raise
    connection.close()


def _record_from_payload(raw: Any) -> ICDRecord:
    if not isinstance(raw, dict):
        raise TypeError("catalog row must be an object")
    fields = {
        "record_id",
        "record_type",
        "code",
        "code_normalized",
        "name_vi",
        "name_en",
        "additional_coding_guidance_vi",
        "additional_coding_guidance_en",
        "parent_code",
        "parent_name_vi",
        "block_name_vi",
        "chapter_number",
        "chapter_name_vi",
        "block_code_range",
        "level",
        "not_allowed_as_primary",
        "discouraged_as_primary",
        "requires_more_specific_code",
        "mortality_only",
        "female_specific",
        "male_specific",
        "search_text",
        "aliases_vi",
        "positive_guidance_terms",
        "exclusion_terms",
        "coding_instructions",
        "neutral_guidance",
        "lexical_text",
        "dense_text",
    }
    enriched = derive_retrieval_fields(raw)
    value = {key: raw.get(key) for key in fields if key in raw}
    value.update(enriched)
    value["name_en"] = value.get("name_en") or ""
    value["search_text"] = value.get("search_text") or " ".join(
        part for part in (value.get("code"), value.get("name_vi"), value.get("name_en")) if part
    )
    return ICDRecord.model_validate(value)


def _record_values(record: ICDRecord) -> tuple[Any, ...]:
    return (
        record.record_id,
        record.record_type,
        record.code,
        record.code_normalized,
        record.name_vi,
        record.name_en,
        record.additional_coding_guidance_vi,
        record.additional_coding_guidance_en,
        record.parent_code,
        record.parent_name_vi,
        record.block_name_vi,
        record.chapter_number,
        record.chapter_name_vi,
        record.block_code_range,
        record.level,
        _sqlite_bool(record.not_allowed_as_primary),
        _sqlite_bool(record.discouraged_as_primary),
        _sqlite_bool(record.requires_more_specific_code),
        _sqlite_bool(record.mortality_only),
        _sqlite_bool(record.female_specific),
        _sqlite_bool(record.male_specific),
        record.search_text,
        json.dumps(record.aliases_vi, ensure_ascii=False),
        json.dumps(record.positive_guidance_terms, ensure_ascii=False),
        json.dumps(record.exclusion_terms, ensure_ascii=False),
        json.dumps(record.coding_instructions, ensure_ascii=False),
        json.dumps(record.neutral_guidance, ensure_ascii=False),
        record.lexical_text,
        record.dense_text,
    )


def _record_from_row(row: sqlite3.Row) -> ICDRecord:
    payload = dict(row)
    payload.pop("bm25_score", None)
    for field in (
        "aliases_vi",
        "positive_guidance_terms",
        "exclusion_terms",
        "coding_instructions",
        "neutral_guidance",
    ):
        value = payload.get(field)
        if isinstance(value, str):
            payload[field] = json.loads(value) if value else []
    return ICDRecord.model_validate(payload)


def _sqlite_bool(value: bool | None) -> int | None:
    return None if value is None else int(value)


def _read_metadata(connection: sqlite3.Connection) -> dict[str, Any]:
    rows = connection.execute("SELECT key, value FROM index_metadata").fetchall()
    metadata = {row[0]: row[1] for row in rows}
    if "record_count" in metadata:
        metadata["record_count"] = int(metadata["record_count"])
    return metadata


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _combined_sha256(*paths: Path) -> str:
    digest = hashlib.sha256()
    found = False
    for path in paths:
        digest.update(str(path.name).encode("utf-8"))
        if path.exists():
            found = True
            digest.update(bytes.fromhex(_sha256(path)))
        else:
            digest.update(b"missing")
    return digest.hexdigest() if found else "missing"
