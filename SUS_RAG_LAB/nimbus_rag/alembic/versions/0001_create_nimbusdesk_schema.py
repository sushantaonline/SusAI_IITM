"""Create the initial NimbusDesk knowledge-storage schema.

Revision ID: 0001_nimbusdesk_schema
Revises:
Create Date: 2026-11-26

This is the canonical schema migration. Do not execute the optional SQL snapshot
in addition to this migration; use either Alembic OR the SQL snapshot, never both.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_nimbusdesk_schema"
down_revision = None
branch_labels = None
depends_on = None
SCHEMA = "nimbusdesk"


def upgrade() -> None:
    op.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))

    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="running", nullable=False),
        sa.Column("manifest_version", sa.String(length=32)),
        sa.Column("source_root", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("discovered_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("approved_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("quarantined_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("pending_review_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("run_summary", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.CheckConstraint("status IN ('running', 'completed', 'completed_with_errors', 'failed')", name="ck_ingestion_runs_status"),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_runs"),
        schema=SCHEMA,
    )

    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("ingestion_run_id", sa.Uuid()),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("source_file", sa.String(length=512), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger()),
        sa.Column("page_count", sa.Integer()),
        sa.Column("document_type", sa.String(length=48)),
        sa.Column("title", sa.Text()),
        sa.Column("document_version", sa.String(length=80)),
        sa.Column("effective_year", sa.Integer()),
        sa.Column("effective_date", sa.Date()),
        sa.Column("expiry_date", sa.Date()),
        sa.Column("region", sa.String(length=48)),
        sa.Column("plan", sa.String(length=64)),
        sa.Column("product", sa.String(length=128)),
        sa.Column("product_version", sa.String(length=80)),
        sa.Column("approval_status", sa.String(length=64)),
        sa.Column("trust_status", sa.String(length=24), server_default="pending_review", nullable=False),
        sa.Column("parser", sa.String(length=48)),
        sa.Column("parsed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("page_count IS NULL OR page_count >= 0", name="ck_documents_page_count"),
        sa.CheckConstraint("effective_year IS NULL OR effective_year BETWEEN 1900 AND 2200", name="ck_documents_effective_year"),
        sa.CheckConstraint("trust_status IN ('approved', 'quarantined', 'pending_review')", name="ck_documents_trust_status"),
        sa.ForeignKeyConstraint(["ingestion_run_id"], [f"{SCHEMA}.ingestion_runs.id"], ondelete="SET NULL", name="fk_documents_ingestion_run_id_ingestion_runs"),
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
        sa.UniqueConstraint("source_path", name="uq_documents_source_path"),
        sa.UniqueConstraint("sha256", name="uq_documents_sha256"),
        schema=SCHEMA,
    )
    op.create_index("ix_documents_scope", "documents", ["document_type", "effective_year", "region", "plan"], schema=SCHEMA)
    op.create_index("ix_documents_trust_status", "documents", ["trust_status"], schema=SCHEMA)

    op.create_table(
        "document_metadata",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("field_provenance", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("extraction_conflicts", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("enriched_at", sa.DateTime(timezone=True)),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["document_id"], [f"{SCHEMA}.documents.id"], ondelete="CASCADE", name="fk_document_metadata_document_id_documents"),
        sa.PrimaryKeyConstraint("id", name="pk_document_metadata"),
        sa.UniqueConstraint("document_id", name="uq_document_metadata_document_id"),
        schema=SCHEMA,
    )

    op.create_table(
        "parents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("page_end", sa.Integer(), nullable=False),
        sa.Column("section", sa.Text()),
        sa.Column("original_text", sa.Text(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("page >= 1 AND page_end >= page", name="ck_parents_page_range"),
        sa.ForeignKeyConstraint(["document_id"], [f"{SCHEMA}.documents.id"], ondelete="CASCADE", name="fk_parents_document_id_documents"),
        sa.PrimaryKeyConstraint("id", name="pk_parents"),
        schema=SCHEMA,
    )
    op.create_index("ix_parents_document_pages", "parents", ["document_id", "page", "page_end"], schema=SCHEMA)

    op.create_table(
        "children",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("page_end", sa.Integer(), nullable=False),
        sa.Column("section", sa.Text()),
        sa.Column("original_text", sa.Text(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer()),
        sa.Column("embedding_model", sa.String(length=256)),
        sa.Column("embedding_dimensions", sa.Integer()),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("page >= 1 AND page_end >= page", name="ck_children_page_range"),
        sa.CheckConstraint("embedding_dimensions IS NULL OR embedding_dimensions > 0", name="ck_children_embedding_dimensions"),
        sa.ForeignKeyConstraint(["document_id"], [f"{SCHEMA}.documents.id"], ondelete="CASCADE", name="fk_children_document_id_documents"),
        sa.ForeignKeyConstraint(["parent_id"], [f"{SCHEMA}.parents.id"], ondelete="CASCADE", name="fk_children_parent_id_parents"),
        sa.PrimaryKeyConstraint("id", name="pk_children"),
        schema=SCHEMA,
    )
    op.create_index("ix_children_parent_id", "children", ["parent_id"], schema=SCHEMA)
    op.create_index("ix_children_document_pages", "children", ["document_id", "page", "page_end"], schema=SCHEMA)
    op.create_index("ix_children_metadata_gin", "children", ["metadata_json"], schema=SCHEMA, postgresql_using="gin")

    op.create_table(
        "quarantine_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("ingestion_run_id", sa.Uuid()),
        sa.Column("document_id", sa.Uuid()),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("trust_status", sa.String(length=24), nullable=False),
        sa.Column("detected_evidence", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("decision_reason", sa.Text(), nullable=False),
        sa.Column("reviewed_by", sa.String(length=256)),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("trust_status IN ('quarantined', 'pending_review')", name="ck_quarantine_trust_status"),
        sa.ForeignKeyConstraint(["ingestion_run_id"], [f"{SCHEMA}.ingestion_runs.id"], ondelete="SET NULL", name="fk_quarantine_records_ingestion_run_id_ingestion_runs"),
        sa.ForeignKeyConstraint(["document_id"], [f"{SCHEMA}.documents.id"], ondelete="SET NULL", name="fk_quarantine_records_document_id_documents"),
        sa.PrimaryKeyConstraint("id", name="pk_quarantine_records"),
        schema=SCHEMA,
    )
    op.create_index("ix_quarantine_source_path", "quarantine_records", ["source_path"], schema=SCHEMA)
    op.create_index("ix_quarantine_sha256", "quarantine_records", ["sha256"], schema=SCHEMA)

    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dataset_name", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="running", nullable=False),
        sa.Column("question_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("passed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('running', 'completed', 'completed_with_errors', 'failed')", name="ck_evaluation_runs_status"),
        sa.PrimaryKeyConstraint("id", name="pk_evaluation_runs"),
        schema=SCHEMA,
    )

    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("evaluation_run_id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.String(length=32), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("expected_behavior", sa.String(length=40)),
        sa.Column("observed_behavior", sa.String(length=40)),
        sa.Column("expected_evidence", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("retrieved_evidence", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("applied_filters", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("failure_reason", sa.Text()),
        sa.Column("latency_ms", sa.Numeric(precision=12, scale=3)),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="ck_evaluation_results_latency"),
        sa.ForeignKeyConstraint(["evaluation_run_id"], [f"{SCHEMA}.evaluation_runs.id"], ondelete="CASCADE", name="fk_evaluation_results_evaluation_run_id_evaluation_runs"),
        sa.PrimaryKeyConstraint("id", name="pk_evaluation_results"),
        sa.UniqueConstraint("evaluation_run_id", "question_id", name="uq_evaluation_results_run_question"),
        schema=SCHEMA,
    )
    op.create_index("ix_evaluation_results_run", "evaluation_results", ["evaluation_run_id"], schema=SCHEMA)
    op.create_index("ix_evaluation_results_passed", "evaluation_results", ["passed"], schema=SCHEMA)

    op.create_table(
        "retrieval_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("evaluation_run_id", sa.Uuid()),
        sa.Column("question_id", sa.String(length=32)),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("requested_context", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("applied_filters", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("returned_chunk_ids", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("sources", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("top_k", sa.SmallInteger()),
        sa.Column("latency_ms", sa.Numeric(precision=12, scale=3)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="ck_retrieval_events_latency"),
        sa.ForeignKeyConstraint(["evaluation_run_id"], [f"{SCHEMA}.evaluation_runs.id"], ondelete="SET NULL", name="fk_retrieval_events_evaluation_run_id_evaluation_runs"),
        sa.PrimaryKeyConstraint("id", name="pk_retrieval_events"),
        schema=SCHEMA,
    )
    op.create_index("ix_retrieval_events_evaluation_run", "retrieval_events", ["evaluation_run_id"], schema=SCHEMA)
    op.create_index("ix_retrieval_events_question", "retrieval_events", ["question_id"], schema=SCHEMA)
    op.create_index("ix_retrieval_events_created_at", "retrieval_events", ["created_at"], schema=SCHEMA)


def downgrade() -> None:
    """Remove only the NimbusDesk schema objects created by this revision."""
    op.drop_table("retrieval_events", schema=SCHEMA)
    op.drop_table("evaluation_results", schema=SCHEMA)
    op.drop_table("evaluation_runs", schema=SCHEMA)
    op.drop_table("quarantine_records", schema=SCHEMA)
    op.drop_table("children", schema=SCHEMA)
    op.drop_table("parents", schema=SCHEMA)
    op.drop_table("document_metadata", schema=SCHEMA)
    op.drop_table("documents", schema=SCHEMA)
    op.drop_table("ingestion_runs", schema=SCHEMA)
    op.execute(sa.text(f"DROP SCHEMA IF EXISTS {SCHEMA}"))
