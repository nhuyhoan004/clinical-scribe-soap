import json
from typing import get_args

import pytest

from src.extraction.models import FactCategory
from src.services.soap_templates import (
    SOAP_SECTION_ORDER,
    SoapTemplateError,
    SoapTemplateRegistry,
)
from src.soap.template import SOAPFewShotError, SOAPFewShotRegistry, SOAPTemplateRegistry


def test_default_registry_contains_six_complete_specialty_templates():
    templates = SoapTemplateRegistry().load_all()

    assert 5 <= len(templates) <= 8
    assert {
        "general_internal_medicine",
        "cardiology",
        "respiratory",
        "endocrinology",
        "pediatrics",
        "obstetrics_gynecology",
    } == set(templates)

    for template in templates.values():
        assert tuple(template.sections) == SOAP_SECTION_ORDER
        assert template.few_shot_examples
        categories = [category for section in template.sections.values() for category in section.category_order]
        assert set(categories) == set(get_args(FactCategory))
        assert len(categories) == len(set(categories))
        for section in template.sections.values():
            assert section.category_order
            assert section.required_fields
            assert section.instructions
        for example in template.few_shot_examples:
            assert example.metadata is None
            assert "Bác sĩ:" in example.input
            assert "Bệnh nhân:" in example.input or "Người chăm sóc:" in example.input
            assert tuple(example.output) == SOAP_SECTION_ORDER
            assert all(content.strip() for content in example.output.values())
            assert example.output["assessment"].casefold() in example.input.casefold()
            assert example.output["plan"].casefold() in example.input.casefold()
            rendered = " ".join(example.output.values()).casefold()
            source = example.input.casefold()
            for missing_marker in ("chưa được khai thác", "chưa đo", "chưa có kết quả"):
                if missing_marker in rendered:
                    assert missing_marker in source


def test_service_registry_delegates_to_canonical_registry():
    assert SoapTemplateRegistry is SOAPTemplateRegistry


def test_default_few_shot_catalog_contains_only_approved_train_examples():
    examples = SOAPFewShotRegistry().load_all()

    assert len(examples) == 46
    assert len({example.metadata.source_case_id for example in examples.values()}) == 46
    splits = [example.metadata.source_split for example in examples.values()]
    assert splits.count("train") == 35
    assert splits.count("valid") == 11
    for example in examples.values():
        assert example.metadata.source == "aci_benchmark"
        assert example.input.startswith(("Bác sĩ:", "Bệnh nhân:"))
        assert "[doctor]" not in example.input
        assert "[patient]" not in example.input
        assert tuple(example.output) == SOAP_SECTION_ORDER
        assert all(content.strip() for content in example.output.values())


def test_few_shot_catalog_rejects_duplicate_example_ids(tmp_path):
    example = next(iter(SOAPFewShotRegistry().load_all().values()))
    payload = example.model_dump(mode="json")
    (tmp_path / "first.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    payload["metadata"]["source_case_id"] = "different-source-case"
    (tmp_path / "second.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(SOAPFewShotError, match="Duplicate SOAP few-shot example id"):
        SOAPFewShotRegistry(tmp_path).load_all()


def test_few_shot_catalog_rejects_empty_input(tmp_path):
    example = next(iter(SOAPFewShotRegistry().load_all().values()))
    payload = example.model_dump(mode="json")
    payload["input"] = " "
    (tmp_path / "invalid.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(SOAPFewShotError, match="input"):
        SOAPFewShotRegistry(tmp_path).load_all()


def test_build_prompt_uses_file_content_and_omits_missing_data():
    prompt = SoapTemplateRegistry().build_prompt("cardiology", "Bệnh nhân: Tôi thấy hồi hộp.")

    assert "Template: Tim mạch" in prompt
    assert "Trường cần trình bày khi có fact nguồn" in prompt
    assert "FEW-SHOT" in prompt
    assert "INPUT" in prompt
    assert "OUTPUT" in prompt
    assert "Bỏ qua trường không có fact nguồn" in prompt
    assert "không tự thêm chẩn đoán, thuốc, lời khuyên" in prompt
    assert "Bệnh nhân: Tôi thấy hồi hộp." in prompt


def test_new_template_is_discovered_without_registry_code_change(tmp_path):
    source = SoapTemplateRegistry().get("general_internal_medicine")
    new_template = source.model_dump(mode="json")
    new_template["template_id"] = "new_specialty"
    new_template["display_name"] = "Chuyên khoa mới"
    (tmp_path / "new_specialty.json").write_text(
        json.dumps(new_template, ensure_ascii=False),
        encoding="utf-8",
    )

    templates = SoapTemplateRegistry(tmp_path).load_all()

    assert set(templates) == {"new_specialty"}


def test_unknown_template_lists_available_ids():
    with pytest.raises(SoapTemplateError, match="Available:.*cardiology"):
        SoapTemplateRegistry().get("not_registered")


def test_empty_transcript_is_rejected():
    with pytest.raises(SoapTemplateError, match="cannot be empty"):
        SoapTemplateRegistry().build_prompt("cardiology", "   ")


def test_duplicate_category_mapping_is_rejected(tmp_path):
    source = SoapTemplateRegistry().get("general_internal_medicine")
    invalid = source.model_dump(mode="json")
    invalid["sections"]["objective"]["category_order"].append("symptom")
    (tmp_path / "invalid.json").write_text(
        json.dumps(invalid, ensure_ascii=False),
        encoding="utf-8",
    )

    with pytest.raises(SoapTemplateError, match="exactly one SOAP section"):
        SoapTemplateRegistry(tmp_path).load_all()
