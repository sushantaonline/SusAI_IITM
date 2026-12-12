from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import importlib.util
import sys


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "02_create_qdrant_collection.py"
SPEC = importlib.util.spec_from_file_location("qdrant_setup", SCRIPT)
assert SPEC and SPEC.loader
qdrant_setup = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = qdrant_setup
SPEC.loader.exec_module(qdrant_setup)


class FakeDistance(Enum):
    COSINE = "Cosine"


@dataclass
class FakeVector:
    size: int
    distance: FakeDistance


@dataclass
class FakeParams:
    vectors: dict[str, FakeVector]


@dataclass
class FakeConfig:
    params: FakeParams


@dataclass
class FakeCollectionInfo:
    config: FakeConfig
    payload_schema: dict


def test_qdrant_vector_config_accepts_required_named_vector() -> None:
    info = FakeCollectionInfo(
        config=FakeConfig(FakeParams({"dense": FakeVector(384, FakeDistance.COSINE)})),
        payload_schema={},
    )
    qdrant_setup.verify_vector_configuration(info)


def test_qdrant_vector_config_rejects_wrong_dimension() -> None:
    info = FakeCollectionInfo(
        config=FakeConfig(FakeParams({"dense": FakeVector(768, FakeDistance.COSINE)})),
        payload_schema={},
    )
    try:
        qdrant_setup.verify_vector_configuration(info)
    except RuntimeError as exc:
        assert "expected size=384" in str(exc)
    else:
        raise AssertionError("Wrong vector dimension should fail verification")


def test_payload_index_schema_matches_manifest_fields() -> None:
    assert qdrant_setup.PAYLOAD_INDEXES == {
        "document_type": "keyword",
        "effective_year": "integer",
        "region": "keyword",
        "plan": "keyword",
        "product": "keyword",
        "product_version": "keyword",
        "trust_status": "keyword",
    }
