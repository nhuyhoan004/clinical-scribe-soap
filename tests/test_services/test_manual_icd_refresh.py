from src.icd.dense import DeterministicDenseStub
from src.icd.index import ICDCatalogIndex
from src.services.manual_icd_refresh import manual_assessment_facts, retrieve_manual_assessment_icd
from tests.test_icd.test_index import _record, _write_catalog


def test_manual_assessment_lines_become_provisional_clinician_facts():
    output = manual_assessment_facts("1. Viêm phế quản cấp\n- Tăng huyết áp\nTăng huyết áp")

    assert [fact.concept for fact in output.facts] == ["Viêm phế quản cấp", "Tăng huyết áp"]
    assert all(fact.assessment_type == "working_diagnosis" for fact in output.facts)
    assert all(fact.evidence[0].provenance == "clinician_review" for fact in output.facts)


def test_manual_assessment_runs_safe_icd_retrieval(tmp_path):
    source = tmp_path / "manual-icd.jsonl"
    _write_catalog(source, [_record("J209", "J20.9", "Viêm phế quản cấp")])
    index = ICDCatalogIndex.ensure(source, tmp_path / "manual-icd.db")

    output = retrieve_manual_assessment_icd(
        "Viêm phế quản cấp",
        catalog=index,
        dense_strategy=DeterministicDenseStub({"Viêm phế quản cấp": ["J209"]}),
        final_top_k=1,
    )

    assert output.status == "matched"
    assert output.suggestions[0].code == "J20.9"
    assert output.suggestions[0].provisional is True
    assert output.suggestions[0].requires_manual_confirmation is True
