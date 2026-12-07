from src.icd.models import ICDRecord, RetrievalHit
from src.icd.safety import apply_catalog_safety


def _record(
    record_id: str,
    code: str,
    *,
    record_type: str = "detailed_code",
    name: str | None = None,
    **flags: bool,
) -> ICDRecord:
    return ICDRecord(
        record_id=record_id,
        record_type=record_type,
        code=code,
        code_normalized=code.replace(".", "").upper(),
        name_vi=name or code,
        level=3 if record_type == "three_character_group" else 4,
        search_text=f"{code} {name or code}",
        **flags,
    )


def _hit(record: ICDRecord, score: float, rank: int) -> RetrievalHit:
    return RetrievalHit(
        record=record,
        retrieval_score=score,
        score_kind="rrf",
        matched_step="rrf",
        lexical_rank=rank,
        fused_rrf_score=score,
    )


def test_hard_primary_safety_filters_mortality_and_not_allowed_rows():
    result = apply_catalog_safety(
        [
            _hit(_record("M", "M00", mortality_only=True), 0.9, 1),
            _hit(_record("N", "N00", not_allowed_as_primary=True), 0.8, 2),
            _hit(_record("A", "A00"), 0.7, 3),
        ],
        final_top_k=2,
    )

    assert [candidate.hit.record.code for candidate in result.candidates] == ["A00"]


def test_lower_ranked_detailed_candidate_recovers_from_group_record():
    result = apply_catalog_safety(
        [
            _hit(_record("G", "J20", record_type="three_character_group", requires_more_specific_code=True), 0.9, 1),
            _hit(_record("D", "J20.9"), 0.5, 2),
        ],
        final_top_k=1,
    )

    assert [candidate.hit.record.code for candidate in result.candidates] == ["J20.9"]
    assert result.abstention_reason is None


def test_specificity_only_pool_abstains_without_fabricating_descendant():
    result = apply_catalog_safety(
        [_hit(_record("G", "J20", record_type="three_character_group", requires_more_specific_code=True), 0.9, 1)],
        final_top_k=1,
    )

    assert result.candidates == []
    assert result.abstention_reason == "requires_more_specific_code"


def test_valid_three_character_code_is_not_removed_only_because_of_its_length():
    result = apply_catalog_safety(
        [_hit(_record("I10", "I10", record_type="three_character_group"), 0.9, 1)],
        final_top_k=1,
    )

    assert [candidate.hit.record.code for candidate in result.candidates] == ["I10"]


def test_discouraged_rows_preserve_relevance_order_and_add_warning():
    normal = _hit(_record("A", "A00"), 0.5, 1)
    discouraged = _hit(_record("B", "B00", discouraged_as_primary=True), 0.9, 2)

    result = apply_catalog_safety([discouraged, normal], final_top_k=2)

    assert [candidate.hit.record.code for candidate in result.candidates] == ["B00", "A00"]
    assert result.candidates[0].hit.retrieval_score == 0.9
    assert result.candidates[0].warnings[0].code == "discouraged_as_primary"


def test_sex_specific_rows_warn_when_unknown_and_filter_known_contradiction():
    female = _hit(_record("F", "F00", female_specific=True), 0.8, 1)
    male = _hit(_record("M", "M00", male_specific=True), 0.7, 2)

    unknown = apply_catalog_safety([female], final_top_k=1)
    contradictory = apply_catalog_safety([male], final_top_k=1, demographic_sex="female")

    assert unknown.candidates[0].warnings[0].code == "demographic_confirmation_required"
    assert contradictory.candidates == []


def test_safety_candidates_reference_only_catalog_rows():
    record = _record("A", "A00")
    result = apply_catalog_safety([_hit(record, 0.4, 1)], final_top_k=1)

    assert result.candidates[0].hit.record is record


def test_coding_instruction_is_surfaced_for_clinician_review():
    record = _record("A", "A00").model_copy(update={"coding_instructions": ["Dùng mã bổ sung để xác định tác nhân"]})

    result = apply_catalog_safety([_hit(record, 0.8, 1)], final_top_k=1)

    assert result.candidates[0].warnings[0].code == "coding_instruction_review_required"
    assert "Dùng mã bổ sung" in result.candidates[0].warnings[0].message
