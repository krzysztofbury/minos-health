WITH driver(document_id) AS MATERIALIZED (
    SELECT DISTINCT token.document_id
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN search_word_folded AS folded
    CROSS JOIN search_token AS token
    WHERE json_extract(requested.value, '$.position') = :driver_position
      AND folded.source_release_id = :release_id AND folded.language = :language
      AND folded.folded >= json_extract(requested.value, '$.lower')
      AND folded.folded < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR folded.folded = json_extract(requested.value, '$.lower'))
      AND token.source_release_id = folded.source_release_id
      AND token.language = folded.language AND token.word = folded.word
), second(document_id) AS MATERIALIZED (
    SELECT DISTINCT token.document_id
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN search_word_folded AS folded
    CROSS JOIN search_token AS token
    WHERE json_extract(requested.value, '$.position') = :second_position
      AND folded.source_release_id = :release_id AND folded.language = :language
      AND folded.folded >= json_extract(requested.value, '$.lower')
      AND folded.folded < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR folded.folded = json_extract(requested.value, '$.lower'))
      AND token.source_release_id = folded.source_release_id
      AND token.language = folded.language AND token.word = folded.word
), matching(document_id) AS (
    SELECT driver.document_id FROM driver
    WHERE (:second_position < 0 OR driver.document_id IN second) AND NOT EXISTS (
        SELECT 1 FROM json_each(:folded_positions) AS wanted
        WHERE wanted.value <> :driver_position AND NOT EXISTS (
            SELECT 1 FROM json_each(:folded_ranges) AS requested
            CROSS JOIN search_word_folded AS folded
            CROSS JOIN search_token AS token
            WHERE json_extract(requested.value, '$.position') = wanted.value
              AND folded.source_release_id = :release_id AND folded.language = :language
      AND folded.folded >= json_extract(requested.value, '$.lower')
      AND folded.folded < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR folded.folded = json_extract(requested.value, '$.lower'))
      AND token.source_release_id = folded.source_release_id
      AND token.language = folded.language AND token.word = folded.word
              AND token.document_id = driver.document_id
        )
    )
), candidates(ordinal, document_id, title_rank, prefix_rank) AS (
    SELECT coalesce(owner.concept_ordinal, document.node_ordinal), document.id,
        CASE WHEN document.description_type <> 'context'
            AND document.node_ordinal = coalesce(owner.concept_ordinal, document.node_ordinal)
        THEN 0 ELSE 1 END,
        CASE WHEN substr(document.folded_text, 1, length(:folded_text)) = :folded_text THEN 0 ELSE 1 END
    FROM matching CROSS JOIN search_document AS document ON document.id = matching.document_id
    LEFT JOIN search_owner AS owner ON owner.source_release_id = document.source_release_id
        AND owner.document_id = document.id
    WHERE document.source_release_id = :release_id
), ranked AS (
    SELECT candidates.ordinal, candidates.document_id, candidates.title_rank, candidates.prefix_rank,
        CASE WHEN :supplementary_prefix <> ''
              AND substr(concept.lookup_code, 1, 1) = :supplementary_prefix
        THEN 1 ELSE 0 END AS supplementary,
        coalesce(length(replace(concept.lookup_code, '.', '')), 99) AS code_depth,
        coalesce(json_extract(:jgp_counts, '$."' || concept.lookup_code || '"'), 0) AS jgp_count,
        row_number() OVER (PARTITION BY candidates.ordinal ORDER BY candidates.title_rank, candidates.prefix_rank, candidates.document_id) AS position
    FROM candidates LEFT JOIN node_position AS place
      ON place.version_id = (SELECT id FROM release_version WHERE release_id = :release_id)
     AND place.ordinal = candidates.ordinal
    LEFT JOIN terminology_item AS concept ON concept.id = place.item_id
    WHERE candidates.ordinal NOT IN (SELECT value FROM json_each(:excluded))
)
SELECT ordinal, document_id FROM ranked WHERE position = 1
ORDER BY supplementary, title_rank, prefix_rank, code_depth, jgp_count DESC, ordinal LIMIT :row_limit;
