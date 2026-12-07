import json

import src.icd.index as index_module
from src.icd.index import ICDCatalogIndex


def _record(record_id: str, code: str, name: str, *, record_type: str = "detailed_code", **flags: bool) -> dict:
    return {
        "record_id": record_id,
        "record_type": record_type,
        "code": code,
        "code_normalized": code.replace(".", "").upper(),
        "name_vi": name,
        "name_en": name,
        "additional_coding_guidance_vi": None,
        "additional_coding_guidance_en": None,
        "parent_code": code.split(".")[0] if "." in code else None,
        "level": 4 if "." in code else 3,
        "search_text": f"{code} {name}",
        "not_allowed_as_primary": False,
        "discouraged_as_primary": False,
        "requires_more_specific_code": False,
        "mortality_only": False,
        "female_specific": False,
        "male_specific": False,
        **flags,
    }


def _write_catalog(path, records):
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )


def test_index_builds_from_jsonl_and_exposes_metadata_and_records(tmp_path):
    source = tmp_path / "catalog.jsonl"
    cache = tmp_path / "index.db"
    _write_catalog(
        source,
        [
            _record(
                "J20", "J20", "Acute bronchitis", record_type="three_character_group", requires_more_specific_code=True
            ),
            _record("J209", "J20.9", "Acute bronchitis, unspecified"),
        ],
    )

    index = ICDCatalogIndex.ensure(source, cache)

    assert cache.exists()
    assert index.metadata["index_schema_version"]
    assert index.metadata["source_sha256"]
    assert index.record_count == 2
    assert index.get("J209").code == "J20.9"


def test_index_rebuilds_when_source_hash_changes(tmp_path):
    source = tmp_path / "catalog.jsonl"
    cache = tmp_path / "index.db"
    _write_catalog(source, [_record("J20", "J20", "Acute bronchitis")])
    first = ICDCatalogIndex.ensure(source, cache)

    with source.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_record("J06", "J06.9", "Acute upper respiratory infection")) + "\n")

    second = ICDCatalogIndex.ensure(source, cache)

    assert second.metadata["source_sha256"] != first.metadata["source_sha256"]
    assert second.record_count == 2
    assert second.get("J06").code == "J06.9"


def test_index_rebuilds_when_schema_version_changes(tmp_path, monkeypatch):
    source = tmp_path / "catalog.jsonl"
    cache = tmp_path / "index.db"
    _write_catalog(source, [_record("J20", "J20", "Acute bronchitis")])
    original_version = index_module.INDEX_SCHEMA_VERSION
    first = ICDCatalogIndex.ensure(source, cache)
    assert first.metadata["index_schema_version"] == original_version

    monkeypatch.setattr(index_module, "INDEX_SCHEMA_VERSION", f"{original_version}-next")
    second = ICDCatalogIndex.ensure(source, cache)

    assert second.metadata["index_schema_version"] == f"{original_version}-next"


def test_index_derives_separate_lexical_and_dense_retrieval_fields(tmp_path):
    source = tmp_path / "catalog.jsonl"
    cache = tmp_path / "index.db"
    _write_catalog(source, [_record("I10", "I10", "Tăng huyết áp")])

    record = ICDCatalogIndex.ensure(source, cache).get("I10")

    assert "cao huyết áp" in record.aliases_vi
    assert "I10" in record.lexical_text
    assert record.dense_text.startswith("Chẩn đoán: Tăng huyết áp")


def test_index_parses_guidance_without_adding_exclusion_to_positive_lexical_text(tmp_path):
    source = tmp_path / "catalog-guidance.jsonl"
    cache = tmp_path / "index-guidance.db"
    record_payload = _record("A04", "A04", "Nhiễm trùng đường ruột do vi khuẩn khác")
    record_payload["additional_coding_guidance_vi"] = "Bao gồm:\n- nhiễm khuẩn ruột khác\nLoại trừ:\n- viêm ruột do lao"
    _write_catalog(source, [record_payload])

    record = ICDCatalogIndex.ensure(source, cache).get("A04")

    assert record.positive_guidance_terms == ["nhiễm khuẩn ruột khác"]
    assert record.exclusion_terms == ["viêm ruột do lao"]
    assert "nhiễm khuẩn ruột khác" in record.lexical_text
    assert "viêm ruột do lao" not in record.lexical_text
