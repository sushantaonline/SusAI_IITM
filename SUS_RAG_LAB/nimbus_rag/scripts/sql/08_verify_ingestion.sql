SELECT 'documents' AS table_name, COUNT(*) FROM nimbusdesk.documents
UNION ALL
SELECT 'document_metadata', COUNT(*) FROM nimbusdesk.document_metadata
UNION ALL
SELECT 'parents', COUNT(*) FROM nimbusdesk.parents
UNION ALL
SELECT 'children', COUNT(*) FROM nimbusdesk.children;