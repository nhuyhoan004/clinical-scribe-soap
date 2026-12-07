from __future__ import annotations

import json
import re
import sqlite3

from src.icd.index import ICDCatalogIndex
from src.icd.models import RetrievalHit


class LexicalRetriever:
    def __init__(self, index: ICDCatalogIndex):
        self.index = index

    def retrieve(self, query: str, top_k: int = 50) -> list[RetrievalHit]:
        with self.index._lock:
            return self._retrieve_locked(query, top_k)

    def _retrieve_locked(self, query: str, top_k: int) -> list[RetrievalHit]:
        if top_k < 1:
            return []
        clean = " ".join(query.strip().split())
        if not clean:
            return []
        tokens = _tokens(clean)
        rows: list[tuple[sqlite3.Row, str, float | None]] = []
        seen: set[str] = set()

        def add(result_rows, step: str) -> None:
            for row in result_rows:
                if row["record_id"] in seen:
                    continue
                seen.add(row["record_id"])
                rows.append((row, step, row["bm25_score"] if "bm25_score" in row.keys() else None))

        code_like = re.findall(r"\b[A-Za-z]\d{2,}(?:\.\d+)?\b", clean)
        normalized_code = clean.replace(".", "").upper()
        add(
            self.index._connection.execute(
                "SELECT * FROM icd_entries WHERE code = ? OR code_normalized = ? ORDER BY code, record_id LIMIT ?",
                (clean, normalized_code, top_k),
            ).fetchall(),
            "exact_code",
        )
        if code_like:
            code_rows = []
            for candidate in code_like:
                normalized_candidate = candidate.replace(".", "").upper()
                code_rows.extend(
                    self.index._connection.execute(
                        "SELECT * FROM icd_entries WHERE code = ? OR code_normalized = ? ORDER BY code, record_id LIMIT ?",
                        (candidate.upper(), normalized_candidate, top_k),
                    ).fetchall()
                )
            if not code_rows:
                return []
            add(code_rows, "exact_code")
        normalized_name = clean.casefold()
        add(
            self.index._connection.execute(
                """
                SELECT * FROM icd_entries
                WHERE lower(name_vi) = ? OR lower(name_en) = ?
                   OR EXISTS (
                       SELECT 1 FROM json_each(icd_entries.aliases_vi)
                       WHERE lower(json_each.value) = ?
                   )
                ORDER BY code, record_id LIMIT ?
                """,
                (normalized_name, normalized_name, normalized_name, top_k),
            ).fetchall(),
            "exact_name",
        )
        if tokens:
            escaped_phrase = '"' + clean.replace('"', '""') + '"'
            add(self._fts(escaped_phrase, top_k), "phrase_fts")
            if len(rows) < top_k:
                and_rows = self._fts(" AND ".join(f'"{token}"' for token in tokens), top_k)
                add(and_rows, "and_fts")
                if not and_rows:
                    add(self._fts(" OR ".join(f'"{token}"' for token in tokens), top_k), "or_fts")

        hits: list[RetrievalHit] = []
        for rank, (row, step, bm25_score) in enumerate(rows[:top_k], start=1):
            hits.append(
                RetrievalHit(
                    record=_row_to_record(row),
                    retrieval_score=_lexical_score(step, bm25_score, rank),
                    score_kind="lexical",
                    matched_step=step,
                    lexical_rank=rank,
                )
            )
        return hits

    def _fts(self, expression: str, limit: int) -> list[sqlite3.Row]:
        try:
            return self.index._connection.execute(
                """
                SELECT e.*, bm25(icd_fts, 0.0, 12.0, 10.0, 8.0, 7.0, 3.0, 1.0, 0.25) AS bm25_score
                FROM icd_fts
                JOIN icd_entries e ON e.record_id = icd_fts.record_id
                WHERE icd_fts MATCH ?
                ORDER BY bm25(icd_fts, 0.0, 12.0, 10.0, 8.0, 7.0, 3.0, 1.0, 0.25), e.code, e.record_id
                LIMIT ?
                """,
                (expression, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []


def _tokens(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\w+", text.casefold(), flags=re.UNICODE)))


def _lexical_score(step: str, bm25_score: float | None, rank: int) -> float:
    if step == "exact_code":
        return 1.0
    if step == "exact_name":
        return 0.99
    if bm25_score is not None:
        return max(0.0, -float(bm25_score))
    return 1.0 / rank


def _row_to_record(row: sqlite3.Row):
    from src.icd.models import ICDRecord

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
