SELECT ordinal, kind, source_code, source_text, lookup_code
FROM reference_line
WHERE source_release_id = :release_id AND ordinal = :ordinal;
