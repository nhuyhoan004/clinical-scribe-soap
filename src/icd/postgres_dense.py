"""Persistent ICD-10 semantic index and exact pgvector retrieval."""

from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from pgvector.sqlalchemy import VECTOR
from sqlalchemy import Integer, bindparam, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from src.db.session import create_session_factory, get_engine
from src.icd.config import load_icd_retrieval_config
from src.icd.dense import (
    DenseBackendUnavailable,
    TransformerDenseRetriever,
    _encode_model,
)
from src.icd.index import DEFAULT_CATALOG_ID, ICDCatalogIndex
from src.icd.models import RetrievalHit
from src.icd.text_normalization import normalize_whitespace
from src.models.database import Icd10EmbeddingSet, Icd10EmbeddingView, IcdCode

EMBEDDING_DIMENSION = 1024
VIEW_BUILDER_VERSION = "icd10-pgvector-multiview-v1"
EXACT_NORMALIZATION_VERSION = "unicode-nfkc-casefold-punctuation-v1"
MIN_STATEMENT_TIMEOUT_MS = 100
MAX_STATEMENT_TIMEOUT_MS = 30_000


class ApplicationDatabaseUnavailableError(RuntimeError):
    """The application database connection failed; lexical fallback must not hide it."""


class Icd10IndexBuildInProgressError(RuntimeError):
    """Another process already owns the lock for this embedding fingerprint."""


@dataclass(frozen=True)
class PersistentDenseView:
    record_id: str
    code: str
    view_key: str
    view_type: str
    source_text: str
    normalized_text: str
    content_hash: str
    weight: float


def normalize_exact_term(value: str) -> str:
    """Normalize conservatively without removing Vietnamese diacritics."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = "".join(
        " " if unicodedata.category(character)[0] in {"P", "S"} else character for character in normalized
    )
    return normalize_whitespace(normalized)


def derive_persistent_views(index: ICDCatalogIndex) -> list[PersistentDenseView]:
    views: list[PersistentDenseView] = []
    for record in index.records():
        candidates: list[tuple[str, str, float]] = [
            (
                "canonical",
                " ".join(
                    part
                    for part in (
                        f"Mã ICD-10: {record.code}.",
                        f"Chẩn đoán: {record.name_vi}.",
                        f"Tên tiếng Anh: {record.name_en}." if record.name_en else "",
                    )
                    if part
                ),
                1.0,
            )
        ]
        candidates.extend(
            ("alias", f"Chẩn đoán: {record.name_vi}. Tên thường dùng: {alias}.", 1.0) for alias in record.aliases_vi
        )
        if record.parent_name_vi and normalize_exact_term(record.parent_name_vi) != normalize_exact_term(
            record.name_vi
        ):
            candidates.append(("modifier", f"Chẩn đoán: {record.name_vi}. Nhóm bệnh: {record.parent_name_vi}.", 0.9))
        if record.block_name_vi and normalize_exact_term(record.block_name_vi) not in {
            normalize_exact_term(record.name_vi),
            normalize_exact_term(record.parent_name_vi),
        }:
            candidates.append(("modifier", f"Chẩn đoán: {record.name_vi}. Khối bệnh: {record.block_name_vi}.", 0.9))
        candidates.extend(
            ("modifier", f"Chẩn đoán: {record.name_vi}. Bao gồm: {term}.", 1.0)
            for term in record.positive_guidance_terms
        )

        seen: set[str] = set()
        for view_type, source_text, weight in candidates:
            source_text = normalize_whitespace(source_text)
            normalized_text = normalize_exact_term(source_text)
            if not normalized_text or normalized_text in seen:
                continue
            seen.add(normalized_text)
            content_hash = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
            view_key = hashlib.sha256(f"{record.record_id}\0{view_type}\0{normalized_text}".encode()).hexdigest()
            views.append(
                PersistentDenseView(
                    record_id=record.record_id,
                    code=record.code,
                    view_key=view_key,
                    view_type=view_type,
                    source_text=source_text,
                    normalized_text=normalized_text,
                    content_hash=content_hash,
                    weight=weight,
                )
            )
    return views


def embedding_fingerprint(index: ICDCatalogIndex, *, provider: str, model: str, dimension: int) -> str:
    payload = {
        "catalog_checksum": _catalog_checksum(index),
        "catalog_version": str(index.metadata.get("catalog_id", DEFAULT_CATALOG_ID)),
        "dimension": dimension,
        "model": model,
        "normalization_version": EXACT_NORMALIZATION_VERSION,
        "provider": provider,
        "view_builder_version": VIEW_BUILDER_VERSION,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _catalog_checksum(index: ICDCatalogIndex) -> str:
    return hashlib.sha256(
        (
            str(index.metadata["source_sha256"]) + "|" + str(index.metadata.get("retrieval_config_sha256", "missing"))
        ).encode()
    ).hexdigest()


def _advisory_key(fingerprint: str) -> int:
    return int.from_bytes(bytes.fromhex(fingerprint[:16]), byteorder="big", signed=True)


def _normalized_vectors(values: Sequence[Sequence[float]], *, expected: int) -> list[list[float]]:
    matrix = np.asarray(values, dtype=np.float32)
    if matrix.ndim != 2 or matrix.shape[1] != expected or not np.isfinite(matrix).all():
        raise DenseBackendUnavailable(f"Embedding response must be a finite matrix with dimension {expected}")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise DenseBackendUnavailable("Embedding response contains a zero vector")
    return (matrix / norms).tolist()


class Icd10PgVectorIndexer:
    def __init__(
        self,
        *,
        engine=None,
        model_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.engine = engine or get_engine()
        self.model_factory = model_factory

    def run(self, index: ICDCatalogIndex) -> dict[str, Any]:
        config = load_icd_retrieval_config().dense
        dimension = config.embedding_dimension
        if dimension != EMBEDDING_DIMENSION:
            raise ValueError(f"ICD-10 pgvector schema requires dimension {EMBEDDING_DIMENSION}")
        fingerprint = embedding_fingerprint(
            index,
            provider=config.backend,
            model=config.model_identifier,
            dimension=dimension,
        )
        views = derive_persistent_views(index)
        lock_key = _advisory_key(fingerprint)

        with self.engine.connect() as lock_connection:
            acquired = lock_connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key})
            lock_connection.commit()
            if not acquired:
                raise Icd10IndexBuildInProgressError(
                    "An ICD-10 index build for this fingerprint is already in progress"
                )
            try:
                # Every sequential transaction uses this externally-bound
                # connection. Session.begin() therefore never checks out a
                # second pool connection while the advisory lock is held.
                with Session(bind=lock_connection, autoflush=False) as session:
                    report = self._run_locked(index, views, fingerprint, session)
            finally:
                lock_connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
                lock_connection.commit()
        return report

    def _run_locked(
        self,
        index: ICDCatalogIndex,
        views: list[PersistentDenseView],
        fingerprint: str,
        session: Session,
    ) -> dict[str, Any]:
        config = load_icd_retrieval_config().dense
        code_ids = self._upsert_catalog(index, session)
        with session.begin():
            embedding_set = session.scalar(
                select(Icd10EmbeddingSet).where(Icd10EmbeddingSet.fingerprint == fingerprint)
            )
            if embedding_set is None:
                embedding_set = Icd10EmbeddingSet(
                    fingerprint=fingerprint,
                    catalog_version=str(index.metadata.get("catalog_id", DEFAULT_CATALOG_ID)),
                    catalog_checksum=_catalog_checksum(index),
                    embedding_provider=config.backend,
                    embedding_model=config.model_identifier,
                    embedding_dimension=config.embedding_dimension,
                    view_builder_version=VIEW_BUILDER_VERSION,
                    normalization_version=EXACT_NORMALIZATION_VERSION,
                    expected_view_count=len(views),
                )
                session.add(embedding_set)
                session.flush()
            completed = (
                session.scalar(
                    select(func.count())
                    .select_from(Icd10EmbeddingView)
                    .where(Icd10EmbeddingView.set_id == embedding_set.id)
                )
                or 0
            )
            if embedding_set.status == "ready" and completed == len(views):
                self._activate(session, embedding_set)
                return self._report(embedding_set, completed, api_request_count=0, no_op=True)
            embedding_set.status = "building"
            embedding_set.active = False
            embedding_set.expected_view_count = len(views)
            embedding_set.completed_view_count = completed
            embedding_set.attempt_count += 1
            embedding_set.last_attempt_at = datetime.now(UTC)
            embedding_set.last_error = None
            set_id = embedding_set.id

        try:
            with session.begin():
                existing = set(
                    session.scalars(
                        select(Icd10EmbeddingView.view_key).where(Icd10EmbeddingView.set_id == set_id)
                    ).all()
                )
            missing = [view for view in views if view.view_key not in existing]
            model = None
            if missing:
                owner = TransformerDenseRetriever(
                    model_identifier=config.model_identifier,
                    backend=config.backend,
                )
                model = self.model_factory() if self.model_factory else owner._load_model()
            for offset in range(0, len(missing), config.index_batch_size):
                batch = missing[offset : offset + config.index_batch_size]
                raw_vectors = _encode_model(
                    model,
                    [view.source_text for view in batch],
                    batch_size=config.index_batch_size,
                    max_length=config.max_length,
                )
                vectors = _normalized_vectors(raw_vectors, expected=config.embedding_dimension)
                rows = [
                    {
                        "id": uuid.uuid4(),
                        "set_id": set_id,
                        "icd_code_id": code_ids[view.code],
                        "view_key": view.view_key,
                        "view_type": view.view_type,
                        "source_text": view.source_text,
                        "normalized_text": view.normalized_text,
                        "content_hash": view.content_hash,
                        "view_weight": view.weight,
                        "embedding": vector,
                    }
                    for view, vector in zip(batch, vectors, strict=True)
                ]
                with session.begin():
                    session.execute(
                        pg_insert(Icd10EmbeddingView)
                        .values(rows)
                        .on_conflict_do_nothing(constraint="uq_icd10_embedding_views_set_view_key")
                    )
                    completed = (
                        session.scalar(
                            select(func.count())
                            .select_from(Icd10EmbeddingView)
                            .where(Icd10EmbeddingView.set_id == set_id)
                        )
                        or 0
                    )
                    target = session.get(Icd10EmbeddingSet, set_id)
                    if target is not None:
                        target.completed_view_count = completed

            with session.begin():
                target = session.get(Icd10EmbeddingSet, set_id)
                completed = (
                    session.scalar(
                        select(func.count()).select_from(Icd10EmbeddingView).where(Icd10EmbeddingView.set_id == set_id)
                    )
                    or 0
                )
                if target is None or completed != len(views):
                    raise RuntimeError(f"ICD-10 embedding set incomplete: {completed}/{len(views)}")
                target.completed_view_count = completed
                target.status = "ready"
                target.completed_at = datetime.now(UTC)
                self._activate(session, target)
                report = self._report(
                    target,
                    completed,
                    api_request_count=int(getattr(model, "request_count", 0)) if model else 0,
                    no_op=not missing,
                )
            return report
        except Exception as exc:
            with session.begin():
                target = session.get(Icd10EmbeddingSet, set_id)
                if target is not None:
                    target.status = "failed"
                    target.active = False
                    target.last_error = f"{type(exc).__name__}: {exc}"[:4000]
            raise

    def _upsert_catalog(self, index: ICDCatalogIndex, session: Session) -> dict[str, uuid.UUID]:
        records = index.records()
        rows = [
            {
                "id": uuid.uuid4(),
                "code": record.code,
                "description": record.name_vi or record.name_en,
                "coding_system": "ICD-10",
                "code_version": str(index.metadata.get("catalog_id", DEFAULT_CATALOG_ID)),
            }
            for record in records
        ]
        with session.begin():
            for offset in range(0, len(rows), 1000):
                session.execute(
                    pg_insert(IcdCode)
                    .values(rows[offset : offset + 1000])
                    .on_conflict_do_update(
                        index_elements=[IcdCode.code],
                        set_={
                            "description": pg_insert(IcdCode).excluded.description,
                            "coding_system": "ICD-10",
                            "code_version": str(index.metadata.get("catalog_id", DEFAULT_CATALOG_ID)),
                        },
                    )
                )
            return dict(session.execute(select(IcdCode.code, IcdCode.id)).all())

    @staticmethod
    def _activate(session: Session, target: Icd10EmbeddingSet) -> None:
        # This self-conflicting lock serializes activation across different
        # fingerprints. The deactivate/activate writes remain invisible until
        # the surrounding transaction commits, and the partial unique index is
        # a final invariant check rather than the concurrency mechanism.
        session.execute(text("LOCK TABLE icd10_embedding_sets IN SHARE ROW EXCLUSIVE MODE"))
        session.query(Icd10EmbeddingSet).filter(
            Icd10EmbeddingSet.active.is_(True), Icd10EmbeddingSet.id != target.id
        ).update({Icd10EmbeddingSet.active: False}, synchronize_session=False)
        target.status = "ready"
        target.active = True

    @staticmethod
    def _report(target: Icd10EmbeddingSet, completed: int, *, api_request_count: int, no_op: bool) -> dict[str, Any]:
        return {
            "set_id": str(target.id),
            "fingerprint": target.fingerprint,
            "status": target.status,
            "active": True,
            "view_count": completed,
            "model_identifier": target.embedding_model,
            "embedding_dimension": target.embedding_dimension,
            "api_request_count": api_request_count,
            "no_op": no_op,
        }


class PgVectorDenseRetriever:
    backend_name = "pgvector"

    @staticmethod
    def _query_vector_parameter(dimension: int):
        return bindparam("query_vector", type_=VECTOR(dimension))

    @staticmethod
    def _statement_timeout_parameter():
        return bindparam("timeout_ms", type_=Integer)

    @staticmethod
    def _validated_statement_timeout_ms(value: object) -> int:
        # Keep this trust-boundary check beside the SQL use even if a caller
        # bypasses the Pydantic configuration model.
        if type(value) is not int or not MIN_STATEMENT_TIMEOUT_MS <= value <= MAX_STATEMENT_TIMEOUT_MS:
            raise ValueError(
                "statement_timeout_ms must be an integer between "
                f"{MIN_STATEMENT_TIMEOUT_MS} and {MAX_STATEMENT_TIMEOUT_MS}"
            )
        return value

    def __init__(self, *, session_factory: sessionmaker[Session] | None = None) -> None:
        config = load_icd_retrieval_config().dense
        self.session_factory = session_factory or create_session_factory()
        self.embedding_provider = config.backend
        self.model_identifier = config.model_identifier
        self.view_schema_version = VIEW_BUILDER_VERSION
        self.statement_timeout_ms = config.statement_timeout_ms
        self.embedding_dimension = config.embedding_dimension
        self._encoder_owner = TransformerDenseRetriever(
            model_identifier=config.model_identifier,
            backend=config.backend,
        )

    def retrieve(self, index: ICDCatalogIndex, query: str, top_k: int) -> list[RetrievalHit]:
        if top_k < 1:
            return []
        statement_timeout_ms = self._validated_statement_timeout_ms(self.statement_timeout_ms)
        expected_fingerprint = embedding_fingerprint(
            index,
            provider=self.embedding_provider,
            model=self.model_identifier,
            dimension=self.embedding_dimension,
        )
        try:
            with self.session_factory() as session:
                active = session.scalar(
                    select(Icd10EmbeddingSet).where(
                        Icd10EmbeddingSet.active.is_(True),
                        Icd10EmbeddingSet.status == "ready",
                        Icd10EmbeddingSet.embedding_model == self.model_identifier,
                        Icd10EmbeddingSet.embedding_dimension == self.embedding_dimension,
                        Icd10EmbeddingSet.fingerprint == expected_fingerprint,
                    )
                )
                active_id = active.id if active is not None else None
        except DBAPIError as exc:
            self._raise_database_error(exc)
        if active_id is None:
            raise DenseBackendUnavailable("No ready active ICD-10 embedding set")

        model = self._encoder_owner._load_model()
        raw = _encode_model(model, [query], batch_size=1, max_length=256)
        query_vector = _normalized_vectors(raw, expected=self.embedding_dimension)[0]
        statement = text(
            """
            WITH scored AS (
                SELECT v.icd_code_id,
                       c.code,
                       ((1 - (v.embedding <=> CAST(:query_vector AS vector))) * v.view_weight) AS dense_score,
                       row_number() OVER (
                           PARTITION BY v.icd_code_id
                           ORDER BY ((1 - (v.embedding <=> CAST(:query_vector AS vector))) * v.view_weight) DESC,
                                    v.view_key ASC
                       ) AS best_view
                FROM icd10_embedding_views v
                JOIN icd_codes c ON c.id = v.icd_code_id
                WHERE v.set_id = :set_id
            )
            SELECT icd_code_id, code, dense_score
            FROM scored
            WHERE best_view = 1
            ORDER BY dense_score DESC, icd_code_id ASC
            LIMIT :top_k
            """
        ).bindparams(self._query_vector_parameter(self.embedding_dimension))
        timeout_statement = text("SELECT set_config('statement_timeout', CAST(:timeout_ms AS text), true)").bindparams(
            self._statement_timeout_parameter()
        )
        try:
            with self.session_factory() as session, session.begin():
                session.execute(
                    timeout_statement,
                    {"timeout_ms": statement_timeout_ms},
                )
                rows = session.execute(
                    statement,
                    {"query_vector": query_vector, "set_id": active_id, "top_k": top_k},
                ).all()
        except DBAPIError as exc:
            self._raise_database_error(exc)

        hits: list[RetrievalHit] = []
        for rank, row in enumerate(rows, start=1):
            try:
                record = index.get(row.code)
            except KeyError:
                continue
            score = float(row.dense_score)
            hits.append(
                RetrievalHit(
                    record=record,
                    retrieval_score=score,
                    score_kind="dense",
                    matched_step="pgvector_exact_cosine",
                    dense_rank=rank,
                    dense_score=score,
                )
            )
        return hits

    @staticmethod
    def _raise_database_error(exc: DBAPIError) -> None:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if exc.connection_invalidated or sqlstate is None:
            raise ApplicationDatabaseUnavailableError("PostgreSQL application database unavailable") from exc
        raise DenseBackendUnavailable(f"pgvector query failed: {type(exc.orig).__name__}") from exc


def dense_service_status(
    session_factory: sessionmaker[Session] | None = None,
    *,
    session: Session | None = None,
) -> dict[str, Any]:
    if session is None:
        factory = session_factory or create_session_factory()
        with factory() as owned_session:
            return dense_service_status(session=owned_session)
    try:
        config = load_icd_retrieval_config().dense
        index = ICDCatalogIndex.ensure()
        expected_fingerprint = embedding_fingerprint(
            index,
            provider=config.backend,
            model=config.model_identifier,
            dimension=config.embedding_dimension,
        )
    except (OSError, ValueError):
        expected_fingerprint = None
    active = session.scalar(
        select(Icd10EmbeddingSet).where(
            Icd10EmbeddingSet.active.is_(True),
            Icd10EmbeddingSet.status == "ready",
            Icd10EmbeddingSet.fingerprint == expected_fingerprint,
        )
    )
    rebuild_query = select(Icd10EmbeddingSet).where(Icd10EmbeddingSet.status.in_(("building", "failed")))
    if active is not None and active.completed_at is not None:
        rebuild_query = rebuild_query.where(Icd10EmbeddingSet.updated_at > active.completed_at)
    rebuild = session.scalar(rebuild_query.order_by(Icd10EmbeddingSet.updated_at.desc()))
    return {
        "icd_dense_status": "ready" if active else "missing",
        "icd_dense_model": active.embedding_model if active else None,
        "icd_dense_view_count": active.completed_view_count if active else 0,
        "icd_dense_rebuild_status": rebuild.status if rebuild else "idle",
    }
