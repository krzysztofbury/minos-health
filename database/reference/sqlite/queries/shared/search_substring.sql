WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT opening.version, closing.version
    FROM release_version AS opening
    CROSS JOIN (SELECT version FROM release_version WHERE line = :line
                UNION ALL SELECT 1000000) AS closing
    WHERE opening.line = :line AND opening.version <= :version AND closing.version > :version
), matching(document_id) AS MATERIALIZED (
    SELECT document.id
    FROM life
    CROSS JOIN search_document_record AS document INDEXED BY search_document_record_exact
      ON document.from_version = life.from_version AND document.to_version = life.to_version
    WHERE :driver_word = '' AND document.line = :line
      AND document.language = :language AND instr(document.normalized_text, :text) > 0
    UNION ALL
    SELECT document.id
    FROM search_word_record AS word
    CROSS JOIN life
    CROSS JOIN search_token_record AS token ON token.word_id = word.id
      AND token.from_version = life.from_version AND token.to_version = life.to_version
    CROSS JOIN search_document_record AS document ON document.id = token.document_id
    WHERE :driver_word <> '' AND word.line = :line
      AND word.language = :language AND word.word = :driver_word
      AND instr(document.normalized_text, :text) > 0
), candidates(item_id, document_id, title_rank, prefix_rank, ordinal, description_type) AS (
    SELECT coalesce(owner.owner_id, document.item_id), document.id,
           document.description_type = 'context',
           substr(document.normalized_text, 1, length(:text)) <> :text,
           place.ordinal, document.description_type
    FROM matching CROSS JOIN search_document_record AS document ON document.id = matching.document_id
    LEFT JOIN search_owner_item AS owner ON owner.item_id = document.item_id
    CROSS JOIN node_position AS place
      ON place.version_id = :version_id
     AND place.item_id = document.item_id
    WHERE NOT EXISTS (
        SELECT 1 FROM json_each(:ranges) AS requested
        WHERE NOT json_extract(requested.value, '$.prefix') AND NOT EXISTS (
            SELECT 1 FROM search_word_record AS word
            CROSS JOIN search_token_record AS token ON token.word_id = word.id
              AND token.from_version = document.from_version AND token.to_version = document.to_version
              AND token.document_id = document.id
            WHERE word.line = :line
              AND word.language = :language
              AND word.word = json_extract(requested.value, '$.lower')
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
