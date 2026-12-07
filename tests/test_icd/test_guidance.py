from src.icd.guidance import parse_coding_guidance
from src.icd.models import ICDRecord
from src.icd.views import derive_dense_views


def _record(**updates):
    payload = {
        "record_id": "A04",
        "record_type": "three_character_group",
        "code": "A04",
        "code_normalized": "A04",
        "name_vi": "Nhiễm trùng đường ruột do vi khuẩn khác",
        "name_en": "Other bacterial intestinal infections",
        "level": 3,
        "parent_name_vi": "",
        "block_name_vi": "Bệnh truyền nhiễm đường ruột",
    }
    payload.update(updates)
    return ICDRecord.model_validate(payload)


def test_guidance_parser_separates_positive_exclusion_instruction_and_neutral():
    parsed = parse_coding_guidance(
        "Bao gồm:\n- bệnh tả cổ điển\nLoại trừ:\n- viêm ruột do lao",
        "Use additional code to identify organism.",
        "Một câu giải thích dài có nhiều hơn mười hai từ và không nên trở thành synonym trong vector",
    )

    assert parsed.positive_terms == ("bệnh tả cổ điển",)
    assert parsed.exclusion_terms == ("viêm ruột do lao",)
    assert parsed.coding_instructions == ("Use additional code to identify organism.",)
    assert parsed.neutral_guidance


def test_dense_views_include_positive_guidance_but_never_exclusion():
    record = _record(
        aliases_vi=["nhiễm khuẩn ruột"],
        positive_guidance_terms=["bệnh ruột do vi khuẩn khác"],
        exclusion_terms=["viêm ruột do lao"],
    )

    views = derive_dense_views(record)
    combined = " ".join(view.text for view in views)

    assert {view.name for view in views} == {"canonical", "alias", "hierarchy", "guidance"}
    assert "bệnh ruột do vi khuẩn khác" in combined
    assert "viêm ruột do lao" not in combined
    assert next(view for view in views if view.name == "hierarchy").weight == 0.9


def test_instruction_overrides_an_active_positive_section():
    parsed = parse_coding_guidance("Bao gồm:\n- nhiễm khuẩn huyết\n- Dùng mã bổ sung để xác định tác nhân")

    assert parsed.positive_terms == ("nhiễm khuẩn huyết",)
    assert parsed.coding_instructions == ("Dùng mã bổ sung để xác định tác nhân",)
