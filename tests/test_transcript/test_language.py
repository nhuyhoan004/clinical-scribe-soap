from src.transcript.language import validate_vietnamese_transcript


def test_accepts_vietnamese_clinical_transcript():
    result = validate_vietnamese_transcript("BN: Tôi ho và đau họng ba ngày.\nBS: Chẩn đoán viêm họng cấp.")

    assert result.supported is True
    assert result.language == "vi"


def test_rejects_clearly_english_transcript():
    result = validate_vietnamese_transcript("Patient: I have cough and fever. Doctor: Diagnosis is acute bronchitis.")

    assert result.supported is False
    assert result.language == "en"


def test_rejects_unknown_or_content_free_language():
    result = validate_vietnamese_transcript("12345 --")

    assert result.supported is False
    assert result.language == "unknown"


def test_accepts_vietnamese_with_english_medical_terms():
    result = validate_vietnamese_transcript("BN: Tôi đã làm CT ngực và xét nghiệm HbA1c, hiện đang ho.")

    assert result.supported is True
    assert result.language == "vi"


def test_rejects_mixed_vietnamese_and_english_prose():
    result = validate_vietnamese_transcript("BN: Tôi đang ho và have fever trong hai ngày.")

    assert result.supported is False
    assert result.language == "mixed"
