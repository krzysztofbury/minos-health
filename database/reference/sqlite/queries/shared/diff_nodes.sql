SELECT ordinal, source_code, source_text, kind, lookup_code
FROM reference_line
WHERE source_release_id = ?
ORDER BY ordinal
