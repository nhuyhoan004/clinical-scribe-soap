from pathlib import Path

import pytest

from src.transcript import TranscriptNormalizer, normalize_transcript

TRANSCRIPT_DIR = Path("data/mock_data/transcripts_txt")


def test_normalizes_speakers_clinical_abbreviations_and_units():
    original = "BS: HA 120 trên 80, M 72 lần/phút, T° 37 độ C.\nBN: Có tiền sử THA và ĐTĐ."

    result = normalize_transcript(original)

    assert result.normalized_text == (
        "Bác sĩ: huyết áp 120/80 mmHg, mạch 72 bpm, nhiệt độ 37 °C.\n"
        "Bệnh nhân: Có tiền sử tăng huyết áp và đái tháo đường."
    )
    assert [turn.speaker for turn in result.turns] == ["doctor", "patient"]
    assert result.turns[0].text.startswith("huyết áp 120/80 mmHg")
    assert result.turns[1].text == "Có tiền sử tăng huyết áp và đái tháo đường."


def test_normalizes_english_speaker_labels():
    result = normalize_transcript("doctor: Chào bạn.\npatient: Tôi bị ho.")

    assert result.normalized_text == "Bác sĩ: Chào bạn.\nBệnh nhân: Tôi bị ho."
    assert [turn.speaker for turn in result.turns] == ["doctor", "patient"]


def test_can_disable_inferred_speaker_labels_for_acoustically_owned_stt():
    original = "Anh thấy đau ở đâu? Tôi bị đau ngực."

    result = normalize_transcript(original, infer_speaker_labels=False)

    assert result.normalized_text == original
    assert result.speaker_labels_inferred is False
    assert result.turns == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("120/80 mm hg", "120/80 mmHg"),
        ("36,8° C", "36,8 °C"),
        ("84 lần một phút", "84 bpm"),
        ("84 nhịp/phút", "84 bpm"),
    ],
)
def test_normalizes_common_unit_variants(source: str, expected: str):
    assert normalize_transcript(source).normalized_text == expected


def test_maps_expanded_and_reformatted_spans_to_original_text():
    original = "BS: HA 120 trên 80 và M 72 lần/phút, đau ngực."
    result = normalize_transcript(original)

    abbreviation_start = result.normalized_text.index("huyết áp")
    vital_start = result.normalized_text.index("120/80 mmHg")
    symptom_start = result.normalized_text.index("đau ngực")

    assert result.original_text_for_span(abbreviation_start, abbreviation_start + len("huyết áp")) == "HA"
    assert result.original_text_for_span(abbreviation_start + 2, abbreviation_start + 5) == "HA"
    assert result.original_text_for_span(vital_start, vital_start + len("120/80 mmHg")) == "120 trên 80"
    assert result.original_text_for_span(symptom_start, symptom_start + len("đau ngực")) == "đau ngực"
    turn = result.turns[0]
    assert original[turn.original_start : turn.original_end] == "HA 120 trên 80 và M 72 lần/phút, đau ngực."


def test_normalization_is_idempotent_for_twenty_sample_transcripts():
    for path in sorted(TRANSCRIPT_DIR.glob("ENC-*.txt"))[:20]:
        first = normalize_transcript(path.read_text(encoding="utf-8")).normalized_text
        second = normalize_transcript(first).normalized_text
        assert second == first, path.name


def test_recognizes_more_than_85_percent_of_turns_in_twenty_samples():
    expected_turns = 0
    correctly_recognized = 0

    for path in sorted(TRANSCRIPT_DIR.glob("ENC-*.txt"))[:20]:
        original = path.read_text(encoding="utf-8")
        expected = [
            "doctor" if line.startswith("Bác sĩ:") else "patient"
            for line in original.splitlines()
            if line.startswith(("Bác sĩ:", "Bệnh nhân:"))
        ]
        actual = [turn.speaker for turn in normalize_transcript(original).turns]
        expected_turns += len(expected)
        correctly_recognized += sum(predicted == reference for predicted, reference in zip(actual, expected))
        correctly_recognized -= abs(len(actual) - len(expected))

    accuracy = correctly_recognized / expected_turns
    assert accuracy > 0.85
    assert accuracy == 1.0


def test_config_changes_take_effect_on_same_normalizer_instance(tmp_path: Path):
    config_path = tmp_path / "normalization.yaml"
    config_path.write_text(_config_with_abbreviation("XN", "xét nghiệm"), encoding="utf-8")
    normalizer = TranscriptNormalizer(config_path)

    assert normalizer.normalize("BS: Làm XN.").normalized_text == "Bác sĩ: Làm xét nghiệm."

    config_path.write_text(_config_with_abbreviation("XN", "kiểm tra"), encoding="utf-8")

    assert normalizer.normalize("BS: Làm XN.").normalized_text == "Bác sĩ: Làm kiểm tra."


def test_rejects_spans_outside_normalized_text():
    result = normalize_transcript("BN: ổn.")

    with pytest.raises(ValueError, match="outside"):
        result.map_span_to_original(0, len(result.normalized_text) + 1)


def _config_with_abbreviation(source: str, target: str) -> str:
    return f'''version: 1
speaker_aliases:
  doctor:
    canonical: "Bác sĩ"
    aliases: ["Bác sĩ", "BS"]
  patient:
    canonical: "Bệnh nhân"
    aliases: ["Bệnh nhân", "BN"]
abbreviations:
  - source: "{source}"
    target: "{target}"
    case_sensitive: true
'''
