from src.extraction.models import ClinicalFact, FactEvidence, SourceSpan
from src.icd.query import ICDQueryFallbackOutput, apply_llm_fallback, prepare_retrieval_query


def _fact(concept: str, context: str, quote: str) -> ClinicalFact:
    return ClinicalFact(
        fact_id="assessment-1",
        category="assessment",
        concept=concept,
        text=context,
        assertion="present",
        temporality="current",
        assessment_type="confirmed_diagnosis",
        evidence=[FactEvidence(turn_index=0, quote=quote, source_span=SourceSpan(start=0, end=len(quote)))],
    )


def test_query_uses_grounded_clause_and_keeps_neighboring_diagnosis_out():
    query = prepare_retrieval_query(
        _fact(
            "đái tháo đường type 2",
            "Đái tháo đường type 2 chưa có biến chứng; đồng thời tăng huyết áp.",
            "Đái tháo đường type 2",
        )
    )

    assert "chưa có biến chứng" in query.scoped_context
    assert "tăng huyết áp" not in query.scoped_context
    assert any(item.category == "absence_of_complication" for item in query.validated_modifiers)
    assert "chưa có biến chứng" in query.rerank_text


def test_llm_fallback_accepts_only_exact_grounded_quotes():
    query = prepare_retrieval_query(_fact("viêm", "Viêm phế quản cấp.", "Viêm"))
    output = ICDQueryFallbackOutput.model_validate(
        {
            "assessments": [
                {
                    "assessment_fact_id": "assessment-1",
                    "modifiers": [
                        {"category": "anatomical_site", "quote": "phế quản"},
                        {"category": "complication", "quote": "áp xe"},
                    ],
                }
            ]
        }
    )

    enriched = apply_llm_fallback({query.assessment_fact_id: query}, output)[query.assessment_fact_id]

    assert enriched.strategy == "llm_fallback"
    assert [item.quote for item in enriched.validated_modifiers if item.category == "anatomical_site"] == ["phế quản"]
    assert all(item.quote != "áp xe" for item in enriched.validated_modifiers)


def test_unmatched_evidence_does_not_fall_back_to_the_full_fact_text():
    query = prepare_retrieval_query(
        _fact(
            "viêm phế quản",
            "Viêm phế quản. Đái tháo đường type 2 có biến chứng.",
            "quote không tồn tại",
        )
    )

    assert query.scoped_context == "viêm phế quản"
    assert "đái tháo đường" not in query.dense_text.casefold()


def test_deterministic_modifier_extraction_drops_nested_positive_complication():
    query = prepare_retrieval_query(
        _fact(
            "đái tháo đường type 2",
            "Đái tháo đường type 2 không có biến chứng.",
            "Đái tháo đường type 2",
        )
    )

    categories = [item.category for item in query.validated_modifiers]
    assert "absence_of_complication" in categories
    assert "complication" not in categories


def test_knee_site_from_grounded_assessment_context_is_kept_for_icd_reranking():
    query = prepare_retrieval_query(
        _fact(
            "bong gân phần mềm",
            "Đầu gối của bệnh nhân có thể bị bong gân phần mềm.",
            "Tôi nghĩ đầu gối của anh có thể bị bong gân phần mềm",
        )
    )

    assert any(
        item.category == "anatomical_site" and item.quote.casefold() == "đầu gối" for item in query.validated_modifiers
    )
    assert "đầu gối" in query.rerank_text.casefold()


def test_llm_cannot_change_negative_complication_polarity():
    query = prepare_retrieval_query(_fact("tiểu đường", "Tiểu đường không biến chứng.", "Tiểu đường"))
    output = ICDQueryFallbackOutput.model_validate(
        {
            "assessments": [
                {
                    "assessment_fact_id": "assessment-1",
                    "modifiers": [
                        {"category": "complication", "quote": "không biến chứng"},
                    ],
                }
            ]
        }
    )

    enriched = apply_llm_fallback({query.assessment_fact_id: query}, output)[query.assessment_fact_id]

    assert all(item.category != "complication" for item in enriched.validated_modifiers)
