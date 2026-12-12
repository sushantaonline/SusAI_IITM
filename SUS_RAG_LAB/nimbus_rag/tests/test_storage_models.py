from __future__ import annotations

from nimbus_rag.storage.models import Base, SCHEMA_NAME


def test_expected_tables_are_in_nimbusdesk_schema() -> None:
    expected = {
        "ingestion_runs",
        "documents",
        "document_metadata",
        "parents",
        "children",
        "quarantine_records",
        "evaluation_runs",
        "evaluation_results",
        "retrieval_events",
    }
    actual = {table.name for table in Base.metadata.tables.values()}
    assert actual == expected
    assert {table.schema for table in Base.metadata.tables.values()} == {SCHEMA_NAME}


def test_child_chunk_uuid_is_the_qdrant_point_identity() -> None:
    children = Base.metadata.tables[f"{SCHEMA_NAME}.children"]
    assert children.c.id.primary_key
    assert "vector" not in children.c
    assert children.c.parent_id.foreign_keys
    assert children.c.document_id.foreign_keys


def test_document_metadata_is_one_to_one_with_document() -> None:
    metadata = Base.metadata.tables[f"{SCHEMA_NAME}.document_metadata"]
    assert any(constraint.name == "uq_document_metadata_document_id" for constraint in metadata.constraints)


def test_child_records_keep_original_and_search_text_separate() -> None:
    children = Base.metadata.tables[f"{SCHEMA_NAME}.children"]
    assert "original_text" in children.c
    assert "search_text" in children.c
