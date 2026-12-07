from src.llm.request import make_safety_identifier


def test_safety_identifier_is_stable_and_does_not_contain_raw_user_id():
    raw = "clinician-123"
    first = make_safety_identifier(raw)
    second = make_safety_identifier(raw)

    assert first == second
    assert first.startswith("usr_")
    assert raw not in first
    assert make_safety_identifier("clinician-456") != first
