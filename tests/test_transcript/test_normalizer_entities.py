from src.transcript import normalize_transcript


def test_layout_entities_decode_and_keep_original_offsets():
    raw = "BN: Đau bụng&#xD;BS: Không sốt&nbsp;hôm nay."
    result = normalize_transcript(raw)

    assert "&#xD;" not in result.normalized_text
    assert "&nbsp;" not in result.normalized_text
    start = result.normalized_text.index("Không sốt")
    end = start + len("Không sốt")
    raw_start, raw_end = result.map_span_to_original(start, end)
    assert raw[raw_start:raw_end] == "Không sốt"
