"""Read-only verification of the NimbusDesk PostgreSQL schema and Qdrant collection."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sqlalchemy import create_engine, inspect, text  # noqa: E402
EXPECTED_TABLES = {
    "ingestion_runs", "documents", "document_metadata", "parents",
    "children", "quarantine_records", "evaluation_runs", "evaluation_results", "retrieval_events",
}


def verify_postgres() -> tuple[bool, list[str]]:
    """Check schema tables and Alembic revision without modifying the database."""
    from nimbus_rag.config.settings import get_settings

    settings = get_settings()
    engine = create_engine(settings.postgres_url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            version = connection.execute(text("SELECT version() ")).scalar_one()
            inspector = inspect(connection)
            schemas = set(inspector.get_schema_names())
            if "nimbusdesk" not in schemas:
                return False, [f"PostgreSQL reachable; schema 'nimbusdesk' is missing. {version}"]
            actual = set(inspector.get_table_names(schema="nimbusdesk"))
            missing = sorted(EXPECTED_TABLES - actual)
            extra = sorted(actual - EXPECTED_TABLES)
            revision = None
            if "alembic_version" in inspector.get_table_names(schema="public"):
                revision = connection.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one_or_none()
            details = [f"PostgreSQL: {version}", f"nimbusdesk tables: {len(actual)}/{len(EXPECTED_TABLES)}", f"Alembic revision: {revision}"]
            if missing:
                details.append(f"Missing tables: {', '.join(missing)}")
            if extra:
                details.append(f"Additional tables: {', '.join(extra)}")
            return not missing, details
    finally:
        engine.dispose()


def verify_qdrant() -> tuple[bool, list[str]]:
    """Check Qdrant collection vector configuration and payload-index names."""
    try:
        from qdrant_client import QdrantClient
    except ImportError:
        return False, ["qdrant-client is not installed in the active virtual environment."]
    from nimbus_rag.config.settings import get_settings

    settings = get_settings()
    client = QdrantClient(url=getattr(settings, "qdrant_url", "http://127.0.0.1:6335"), timeout=20)
    try:
        names = {item.name for item in client.get_collections().collections}
        if "nimbusdesk_chunks" not in names:
            return False, ["Qdrant is reachable; collection 'nimbusdesk_chunks' is missing."]
        info = client.get_collection("nimbusdesk_chunks")
        vectors = info.config.params.vectors
        vector = vectors.get("dense") if isinstance(vectors, dict) else None
        sparse_vectors = getattr(info.config.params, "sparse_vectors", None) or {}
        bm25_vector = sparse_vectors.get("bm25") if isinstance(sparse_vectors, dict) else None
        bm25_modifier = str(getattr(bm25_vector, "modifier", "")).split(".")[-1].lower() if bm25_vector else ""
        actual_indexes = set((getattr(info, "payload_schema", {}) or {}).keys())
        expected_indexes = {"document_type", "effective_year", "region", "plan", "product", "product_version", "error_code", "trust_status"}
        missing = sorted(expected_indexes - actual_indexes)
        actual_distance = str(getattr(vector, "distance", "")).split(".")[-1].lower() if vector else ""
        wrong_types: list[str] = []
        required_types = {
            "document_type": "keyword", "effective_year": "integer", "region": "keyword",
            "plan": "keyword", "product": "keyword", "product_version": "keyword",
            "error_code": "keyword", "trust_status": "keyword",
        }
        schema = getattr(info, "payload_schema", {}) or {}
        for field_name, expected_type in required_types.items():
            if field_name in schema:
                actual_type = str(getattr(schema[field_name], "data_type", "")).split(".")[-1].lower()
                if actual_type and actual_type != expected_type:
                    wrong_types.append(f"{field_name}={actual_type} (expected {expected_type})")
        details = [
            "Qdrant collection: nimbusdesk_chunks",
            f"Vector dense: size={getattr(vector, 'size', None)}, distance={getattr(vector, 'distance', None)}",
            f"Sparse vector bm25: {'present' if bm25_vector else 'missing'}, modifier={bm25_modifier or 'unknown'}",
            f"Points: {getattr(info, 'points_count', None)}",
        ]
        if missing:
            details.append(f"Missing payload indexes: {', '.join(missing)}")
        if wrong_types:
            details.append(f"Payload index type mismatches: {', '.join(wrong_types)}")
        valid = (
            vector is not None
            and getattr(vector, "size", None) == 384
            and actual_distance == "cosine"
            and bm25_vector is not None
            and bm25_modifier == "idf"
            and not missing
            and not wrong_types
        )
        return valid, details
    finally:
        client.close()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    all_ok = True
    for label, checker in (("PostgreSQL", verify_postgres), ("Qdrant", verify_qdrant)):
        try:
            ok, messages = checker()
        except Exception as exc:  # noqa: BLE001 - report diagnostic and continue to other service
            ok, messages = False, [f"Verification failed: {type(exc).__name__}: {exc}"]
        all_ok &= ok
        print(f"\n[{ 'PASS' if ok else 'FAIL' }] {label}")
        for message in messages:
            print(f"  {message}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
