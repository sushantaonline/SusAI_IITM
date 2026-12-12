"""Create/verify NimbusDesk Qdrant indexes and add BM25 sparse-vector schema safely.

This stage never recreates or deletes the existing collection. It preserves the
current 384-D dense vector and adds a named BM25 sparse vector with IDF weighting.
Existing points receive BM25 values later in Stage 08.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

LOGGER = logging.getLogger("nimbus_rag.storage.qdrant_setup")
COLLECTION_NAME = "nimbusdesk_chunks"
DENSE_VECTOR_NAME = "dense"
DENSE_VECTOR_SIZE = 384
SPARSE_VECTOR_NAME = "bm25"

PAYLOAD_INDEXES: dict[str, str] = {
    "document_type": "keyword",
    "effective_year": "integer",
    "region": "keyword",
    "plan": "keyword",
    "product": "keyword",
    "product_version": "keyword",
    "error_code": "keyword",
    "trust_status": "keyword",
}


def _get_api_key(settings: Any) -> str | None:
    value = getattr(settings, "qdrant_api_key", None)
    if value is None:
        return None
    getter = getattr(value, "get_secret_value", None)
    return getter() if callable(getter) else str(value)


def verify_dense_vector(collection_info: Any) -> None:
    vectors = collection_info.config.params.vectors
    named = vectors.get(DENSE_VECTOR_NAME) if isinstance(vectors, dict) else None
    if named is None:
        raise RuntimeError(
            f"Existing collection is missing named dense vector {DENSE_VECTOR_NAME!r}; "
            "no destructive repair was attempted."
        )
    size = getattr(named, "size", None)
    distance = str(getattr(named, "distance", "")).split(".")[-1].lower()
    if size != DENSE_VECTOR_SIZE or distance != "cosine":
        raise RuntimeError(
            f"Incompatible dense vector: size={size}, distance={distance}; "
            f"expected size={DENSE_VECTOR_SIZE}, distance=cosine."
        )


def ensure_sparse_vector(client: Any, models: Any) -> bool:
    """Add bm25 vector to the existing collection if absent; never recreate collection."""
    info = client.get_collection(COLLECTION_NAME)
    sparse_config = getattr(info.config.params, "sparse_vectors", None) or {}
    existing = sparse_config.get(SPARSE_VECTOR_NAME) if isinstance(sparse_config, dict) else None
    if existing is None:
        create_config = models.SparseVectorNameConfig(
            sparse=models.SparseVectorConfig(modifier=models.Modifier.IDF)
        )
        client.create_vector_name(
            collection_name=COLLECTION_NAME,
            vector_name=SPARSE_VECTOR_NAME,
            vector_name_config=create_config,
            wait=True,
        )
        return True

    modifier = str(getattr(existing, "modifier", "")).split(".")[-1].lower()
    if modifier and modifier != "idf":
        raise RuntimeError(
            f"Existing sparse vector {SPARSE_VECTOR_NAME!r} uses modifier={modifier!r}; "
            "expected IDF. No data was changed."
        )
    return False


def ensure_payload_indexes(client: Any, models: Any) -> list[str]:
    info = client.get_collection(COLLECTION_NAME)
    existing = getattr(info, "payload_schema", {}) or {}
    created: list[str] = []
    for field_name, field_type in PAYLOAD_INDEXES.items():
        schema_type = (
            models.PayloadSchemaType.INTEGER
            if field_type == "integer"
            else models.PayloadSchemaType.KEYWORD
        )
        if field_name in existing:
            existing_type = getattr(existing[field_name], "data_type", None)
            actual_type = str(existing_type).split(".")[-1].lower()
            if actual_type and actual_type != field_type:
                raise RuntimeError(
                    f"Payload index '{field_name}' has type '{actual_type}', expected '{field_type}'."
                )
            continue
        client.create_payload_index(
            collection_name=COLLECTION_NAME,
            field_name=field_name,
            field_schema=schema_type,
            wait=True,
        )
        created.append(field_name)
    return created


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        from qdrant_client import QdrantClient, models
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise SystemExit("qdrant-client is missing from the active .venv.") from exc

    from nimbus_rag.config.settings import get_settings

    settings = get_settings()
    url = getattr(settings, "qdrant_url", "http://127.0.0.1:6335")
    client = QdrantClient(url=url, api_key=_get_api_key(settings), timeout=60)
    try:
        collection_names = {item.name for item in client.get_collections().collections}
        if COLLECTION_NAME not in collection_names:
            raise RuntimeError(
                f"Expected existing collection {COLLECTION_NAME!r}; Stage 02 will not create a new empty "
                "collection because that could disconnect the indexed data from the current corpus."
            )

        LOGGER.info("Qdrant collection '%s' exists; verifying and extending schema only.", COLLECTION_NAME)
        info = client.get_collection(COLLECTION_NAME)
        verify_dense_vector(info)
        sparse_created = ensure_sparse_vector(client, models)
        created_indexes = ensure_payload_indexes(client, models)
        final_info = client.get_collection(COLLECTION_NAME)
        sparse_config = getattr(final_info.config.params, "sparse_vectors", None) or {}
        LOGGER.info(
            "Qdrant ready: collection=%s dense=%s/%dD cosine sparse=%s modifier=IDF points=%s",
            COLLECTION_NAME,
            DENSE_VECTOR_NAME,
            DENSE_VECTOR_SIZE,
            SPARSE_VECTOR_NAME,
            getattr(final_info, "points_count", None),
        )
        LOGGER.info("BM25 vector schema newly added: %s", sparse_created)
        LOGGER.info("New payload indexes created: %s", created_indexes or "none")
        LOGGER.info("Sparse schema names now present: %s", sorted(sparse_config.keys()))
        if SPARSE_VECTOR_NAME not in sparse_config:
            raise RuntimeError("BM25 sparse vector schema verification failed after update.")
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
