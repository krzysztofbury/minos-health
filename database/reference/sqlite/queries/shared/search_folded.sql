WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT opening.version, closing.version
    FROM release_version AS opening
    CROSS JOIN (SELECT version FROM release_version WHERE line = :line
                UNION ALL SELECT 1000000) AS closing
    WHERE opening.line = :line AND opening.version <= :version AND closing.version > :version
), driver(document_id) AS (
    SELECT DISTINCT token.document_id
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN search_folded_record AS form
    CROSS JOIN life
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
      AND token.from_version = life.from_version AND token.to_version = life.to_version
    WHERE json_extract(requested.value, '$.position') = :driver_position
      AND form.line = :line AND form.language = :language
      AND form.folded >= json_extract(requested.value, '$.lower')
      AND form.folded < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR form.folded = json_extract(requested.value, '$.lower'))
), second(document_id) AS (
    SELECT token.document_id
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN search_folded_record AS form
    CROSS JOIN life
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
      AND token.from_version = life.from_version AND token.to_version = life.to_version
    WHERE json_extract(requested.value, '$.position') = :second_position
      AND form.line = :line AND form.language = :language
      AND form.folded >= json_extract(requested.value, '$.lower')
      AND form.folded < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR form.folded = json_extract(requested.value, '$.lower'))
), candidates(item_id, document_id, title_rank, prefix_rank, ordinal, description_type) AS (
    SELECT coalesce(owner.owner_id, document.item_id), document.id,
           document.description_type = 'context',
           substr(document.folded_text, 1, length(:folded_text)) <> :folded_text,
           place.ordinal, document.description_type
    FROM driver CROSS JOIN search_document_record AS document ON document.id = driver.document_id
    LEFT JOIN search_owner_item AS owner ON owner.item_id = document.item_id
    CROSS JOIN node_position AS place
      ON place.version_id = :version_id
     AND place.item_id = document.item_id
    WHERE (:second_position < 0 OR driver.document_id IN second)
      AND NOT EXISTS (
        SELECT 1 FROM json_each(:folded_positions) AS wanted
        WHERE wanted.value NOT IN (:driver_position, :second_position) AND NOT EXISTS (
            SELECT 1
            FROM json_each(:folded_ranges) AS requested
            CROSS JOIN search_folded_record AS form
            CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
              AND token.from_version = document.from_version AND token.to_version = document.to_version
              AND token.document_id = document.id
            WHERE json_extract(requested.value, '$.position') = wanted.value
              AND form.line = :line AND form.language = :language
              AND form.folded >= json_extract(requested.value, '$.lower')
              AND form.folded < json_extract(requested.value, '$.upper')
              AND (json_extract(requested.value, '$.prefix') OR form.folded = json_extract(requested.value, '$.lower'))
        )
    )
), ranked AS (
    SELECT item_id, document_id, title_rank, prefix_rank,
           row_number() OVER (
               PARTITION BY item_id ORDER BY title_rank, prefix_rank, ordinal, description_type
           ) AS position
    FROM candidates
)
SELECT place.ordinal, ranked.document_id
FROM ranked
CROSS JOIN node_position AS place
  ON place.version_id = :version_id
 AND place.item_id = ranked.item_id
CROSS JOIN terminology_item AS concept ON concept.id = ranked.item_id
WHERE ranked.position = 1 AND place.ordinal NOT IN (SELECT value FROM json_each(:excluded))
ORDER BY CASE WHEN :supplementary_prefix <> ''
               AND substr(concept.lookup_code, 1, 1) = :supplementary_prefix
         THEN 1 ELSE 0 END,
         ranked.title_rank, ranked.prefix_rank,
         coalesce(length(replace(concept.lookup_code, '.', '')), 99),
         coalesce(json_extract(:jgp_counts, '$."' || concept.lookup_code || '"'), 0) DESC,
         place.ordinal
LIMIT :row_limit;
