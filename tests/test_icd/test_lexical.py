from src.icd.index import ICDCatalogIndex
from src.icd.lexical import LexicalRetriever
from tests.test_icd.test_index import _record, _write_catalog


def _index(tmp_path):
    source = tmp_path / "catalog.jsonl"
    _write_catalog(
        source,
        [
            _record(
                "J20", "J20", "Acute bronchitis", record_type="three_character_group", requires_more_specific_code=True
            ),
            _record("J209", "J20.9", "Acute bronchitis, unspecified"),
            _record("J069", "J06.9", "Acute upper respiratory infection"),
        ],
    )
    return ICDCatalogIndex.ensure(source, tmp_path / "index.db")


def test_lexical_exact_code_and_phrase_search_are_relevance_ordered(tmp_path):
    hits = LexicalRetriever(_index(tmp_path)).retrieve("J209", top_k=3)

    assert hits
    assert hits[0].record.code == "J20.9"
    assert hits[0].matched_step == "exact_code"

    phrase_hits = LexicalRetriever(_index(tmp_path)).retrieve("Acute bronchitis", top_k=3)
    assert phrase_hits[0].record.code == "J20"


def test_lexical_uses_and_then_controlled_or_fallback_and_excludes_unknown_codes(tmp_path):
    retriever = LexicalRetriever(_index(tmp_path))

    and_hits = retriever.retrieve("acute bronchitis", top_k=3)
    assert {hit.record.code for hit in and_hits} == {"J20", "J20.9"}

    assert retriever.retrieve("nonexistent J99.9", top_k=3) == []


def test_lexical_searches_curated_alias_field(tmp_path):
    source = tmp_path / "catalog-alias.jsonl"
    _write_catalog(source, [_record("I10", "I10", "Tăng huyết áp")])
    index = ICDCatalogIndex.ensure(source, tmp_path / "index-alias.db")

    hits = LexicalRetriever(index).retrieve("cao huyết áp", top_k=3)

    assert hits[0].record.code == "I10"
    assert hits[0].matched_step == "exact_name"
