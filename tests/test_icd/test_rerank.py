from src.icd.models import ICDRecord, RetrievalHit
from src.icd.rerank import confidence_abstention_reason, rerank_hits
from src.icd.text import canonicalize_query


def _record(code: str, name: str, parent_name: str) -> ICDRecord:
    return ICDRecord(
        record_id=code,
        record_type="detailed_code",
        code=code,
        code_normalized=code.replace(".", ""),
        name_vi=name,
        parent_code=code.split(".")[0],
        parent_name_vi=parent_name,
        level=4,
        lexical_text=f"{code} {name}",
        dense_text=f"Chẩn đoán: {name}.",
    )


def _hit(record: ICDRecord, rank: int) -> RetrievalHit:
    return RetrievalHit(
        record=record,
        retrieval_score=1.0 / rank,
        score_kind="rrf",
        matched_step="rrf",
        lexical_rank=rank,
        dense_rank=rank,
        dense_score=1.0 / rank,
        fused_rrf_score=1.0 / rank,
    )


def test_reranker_prefers_supported_unspecified_leaf_over_nearby_anatomy():
    bronchiolitis = _record("J21.9", "Viêm tiểu phế quản cấp tính, không xác định", "Viêm tiểu phế quản cấp tính")
    bronchitis = _record("J20.9", "Viêm phế quản cấp tính, không xác định", "Viêm phế quản cấp tính")

    ranked = rerank_hits("viêm phế quản cấp", [_hit(bronchiolitis, 1), _hit(bronchitis, 2)], top_k=2)

    assert ranked[0].record.code == "J20.9"
    assert ranked[0].score_kind == "reranked"


def test_reranker_penalizes_unsupported_complication():
    coma = _record("E11.0", "Bệnh đái tháo đường típ 2, kèm hôn mê", "Bệnh đái tháo đường típ 2")
    unspecified = _record("E11.9", "Bệnh đái tháo đường típ 2, không xác định", "Bệnh đái tháo đường típ 2")

    ranked = rerank_hits("đái tháo đường típ 2", [_hit(coma, 1), _hit(unspecified, 2)], top_k=2)

    assert ranked[0].record.code == "E11.9"


def test_unspecified_other_leaf_does_not_require_explicit_other_modifier():
    knee_sprain = _record(
        "S83.6",
        "Giãn dây chằng [bong gân] và/hoặc căng cơ ở phần khớp gối khác và/hoặc không xác định",
        "Trật khớp, giãn dây chằng [bong gân] và/hoặc căng cơ ở khớp gối",
    )

    ranked = rerank_hits("bong gân phần mềm đầu gối", [_hit(knee_sprain, 1)], top_k=1)

    assert ranked[0].record.code == "S83.6"
    assert confidence_abstention_reason("bong gân phần mềm đầu gối", ranked) is None


def test_query_normalization_and_broad_query_abstention():
    assert canonicalize_query("Hiện tại là cao huyết áp") == "tăng huyết áp"
    assert confidence_abstention_reason("viêm", []) == "insufficient_specificity"


def test_reranker_removes_exact_exclusion_conflict():
    excluded = _record("A04.9", "Nhiễm trùng đường ruột do vi khuẩn, không xác định", "Nhiễm trùng ruột")
    excluded = excluded.model_copy(update={"exclusion_terms": ["viêm ruột do lao"]})
    tuberculosis = _record("A18.3", "Lao ruột", "Bệnh lao")

    ranked = rerank_hits("viêm ruột do lao", [_hit(excluded, 1), _hit(tuberculosis, 2)], top_k=2)

    assert all(hit.record.code != "A04.9" for hit in ranked)


def test_exact_exclusion_ignores_trailing_catalog_code_reference():
    excluded = _record("A04.9", "Nhiễm trùng đường ruột", "Nhiễm trùng ruột")
    excluded = excluded.model_copy(update={"exclusion_terms": ["viêm ruột do lao (A18.3)"]})

    ranked = rerank_hits("viêm ruột do lao", [_hit(excluded, 1)], top_k=1)

    assert ranked == []


def test_broad_partial_exclusion_only_gets_a_penalty():
    excluded = _record("A04.9", "Nhiễm trùng đường ruột", "Nhiễm trùng ruột")
    excluded = excluded.model_copy(update={"exclusion_terms": ["viêm ruột do lao (A18.3)"]})

    ranked = rerank_hits("viêm ruột", [_hit(excluded, 1)], top_k=1)

    assert len(ranked) == 1
