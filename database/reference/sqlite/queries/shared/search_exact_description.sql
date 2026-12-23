WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT from_version, to_version FROM search_life
    WHERE line = :line AND language = :language
      AND from_version <= :version AND to_version > :version
)
SELECT ordinal, document_id FROM (
    SELECT place.ordinal, document.id AS document_id, min(document.description_type)
    FROM life
    CROSS JOIN search_document_record AS document INDEXED BY search_document_record_exact
      ON document.line = :line AND document.language = :language
     AND document.from_version = life.from_version AND document.to_version = life.to_version
    CROSS JOIN node_position AS place
      ON place.version_id = :version_id
     AND place.item_id = document.item_id
    WHERE document.normalized_text = :literal_text
      AND document.description_type <> 'context'
      AND place.ordinal NOT IN (SELECT value FROM json_each(:excluded))
    GROUP BY place.ordinal
)
ORDER BY ordinal LIMIT :row_limit;
