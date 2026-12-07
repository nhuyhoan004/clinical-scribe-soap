from src.llm.prompts import get_prompt


def test_event_extractor_prompt_requires_exact_grounded_quotes():
    prompt = get_prompt("clinical_event_extractor", "v5")

    assert "OUTPUT SPARSE" in prompt.template
    assert "Chỉ trả turn có events hoặc unresolved_quotes" in prompt.template
    assert "concept_quote" in prompt.template
    assert "evidence_quote" in prompt.template
    assert "unresolved_quotes" in prompt.template
    assert "turn_index" in prompt.template
    assert "Source semantics" in prompt.template
    assert "bốn việc" in prompt.template
    assert "Code tự xử lý claim đầy đủ" in prompt.template
    assert "lời bệnh nhân không thành assessment" in prompt.template
    assert "bệnh nhân tự gọi tên bệnh hiện tại" in prompt.template
    assert "đã xác lập trước đây" in prompt.template
    assert "bỏ turn không có fact" in prompt.template
    assert "không output context" in prompt.template
    assert "đưa exact span vào unresolved_quotes" in prompt.template
    assert "recovery_clauses_by_turn" in prompt.template
    assert "không lặp already_extracted_evidence_quotes" in prompt.template
    assert "{turns}" in prompt.template


def test_soap_renderer_prompt_only_accepts_template_and_grounded_skeleton():
    prompt = get_prompt("soap_renderer", "v2")

    assert "{template}" in prompt.template
    assert "{skeleton}" in prompt.template
    assert "fact_id" in prompt.template
    assert "transcript" not in prompt.template.casefold()
    assert "few-shot" not in prompt.template.casefold()
    assert "Subjective và Objective" in prompt.template
    assert "Assessment và Plan do code dựng" in prompt.template
    assert "không được sinh" in prompt.template


def test_speaker_role_prompt_supports_one_to_three_speakers_without_forcing_roles():
    prompt = get_prompt("speaker_role_classifier", "v2")

    assert "one speaker" in prompt.template
    assert "two speakers" in prompt.template
    assert "three speakers" in prompt.template
    assert "speaker count alone is never a reason" in prompt.template
    assert "Interaction structure is stronger evidence" in prompt.template
