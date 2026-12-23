WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT opening.version, closing.version
    FROM release_version AS opening
    CROSS JOIN (SELECT version FROM release_version WHERE line = :line
                UNION ALL SELECT 1000000) AS closing
    WHERE opening.line = :line AND opening.version <= :version AND closing.version > :version
), matching(document_id) AS (
    SELECT token.document_id
    FROM json_each(:ranges) AS requested
    CROSS JOIN search_word_record AS word
    CROSS JOIN life
    CROSS JOIN search_token_record AS token ON token.word_id = word.id
      AND token.from_version = life.from_version AND token.to_version = life.to_version
    WHERE NOT :code_like AND word.line = :line
      AND word.language = :language
      AND word.word >= json_extract(requested.value, '$.lower')
      AND word.word < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR word.word = json_extract(requested.value, '$.lower'))
    GROUP BY token.document_id
    HAVING count(DISTINCT requested.key) = json_array_length(:ranges)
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
    UNION ALL
    SELECT item.id,
           (SELECT document.id FROM search_document_record AS document
            WHERE document.item_id = item.id
              AND document.from_version <= :version
              AND document.to_version > :version
            ORDER BY document.language = :language DESC, document.description_type = 'preferred' DESC,
                     document.language, document.description_type LIMIT 1),
           0, 1, 0, ''
    FROM terminology_item AS item
    WHERE :code_like AND item.line = :line
      AND item.lookup_code >= :code_key AND item.lookup_code < :code_upper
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
