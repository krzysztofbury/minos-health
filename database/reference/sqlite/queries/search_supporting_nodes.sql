SELECT own.node_ordinal, supporting.source_release_id, supporting.node_ordinal
FROM json_each(coalesce((SELECT value FROM build_metadata WHERE key = 'supporting_sources'), '{}')) AS policy
CROSS JOIN json_each(:ordinals) AS requested
CROSS JOIN concept AS own ON own.source_release_id = :release_id AND own.node_ordinal = requested.value
CROSS JOIN concept AS supporting ON supporting.source_release_id = policy.key AND supporting.lookup_code = own.lookup_code
WHERE policy.value = :release_id
ORDER BY own.node_ordinal, supporting.source_release_id
LIMIT :row_limit;
