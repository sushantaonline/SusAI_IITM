-- Read-only verification for NimbusDesk's nimbusdesk PostgreSQL schema.
-- Run after: alembic upgrade head

WITH expected_tables(table_name) AS (
    VALUES
        ('ingestion_runs'),
        ('documents'),
        ('document_metadata'),
        ('parents'),
        ('children'),
        ('quarantine_records'),
        ('evaluation_runs'),
        ('evaluation_results'),
        ('retrieval_events')
)
SELECT
    e.table_name,
    CASE WHEN t.table_name IS NULL THEN 'MISSING' ELSE 'PASS' END AS verification
FROM expected_tables e
LEFT JOIN information_schema.tables t
    ON t.table_schema = 'nimbusdesk'
   AND t.table_name = e.table_name
   AND t.table_type = 'BASE TABLE'
ORDER BY e.table_name;

-- Required indexes created by the initial migration.
WITH expected_indexes(index_name) AS (
    VALUES
        ('ix_documents_scope'),
        ('ix_documents_trust_status'),
        ('ix_parents_document_pages'),
        ('ix_children_parent_id'),
        ('ix_children_document_pages'),
        ('ix_children_metadata_gin'),
        ('ix_quarantine_source_path'),
        ('ix_quarantine_sha256'),
        ('ix_evaluation_results_run'),
        ('ix_evaluation_results_passed'),
        ('ix_retrieval_events_evaluation_run'),
        ('ix_retrieval_events_question'),
        ('ix_retrieval_events_created_at')
)
SELECT
    e.index_name,
    CASE WHEN i.indexname IS NULL THEN 'MISSING' ELSE 'PASS' END AS verification
FROM expected_indexes e
LEFT JOIN pg_indexes i
    ON i.schemaname = 'nimbusdesk'
   AND i.indexname = e.index_name
ORDER BY e.index_name;

-- Alembic revision: expected value is 0001_nimbusdesk_schema.
SELECT version_num AS alembic_revision
FROM public.alembic_version;

-- Overall counts and extension verification.
SELECT
    (SELECT count(*) FROM information_schema.tables
      WHERE table_schema = 'nimbusdesk' AND table_type = 'BASE TABLE') AS actual_table_count,
    9 AS expected_table_count,
    (SELECT count(*) FROM pg_indexes
      WHERE schemaname = 'nimbusdesk') AS actual_index_count;
