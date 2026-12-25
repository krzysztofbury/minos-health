SELECT place.ordinal,
       (SELECT document.id FROM search_document_record AS document
        WHERE document.item_id = item.id
          AND document.from_version <= :version
          AND document.to_version > :version
        ORDER BY document.language = :language DESC, document.description_type = 'preferred' DESC,
                 document.language, document.description_type LIMIT 1)
FROM terminology_item AS item
CROSS JOIN node_position AS place
  ON place.version_id = :version_id
 AND place.item_id = item.id
WHERE item.line = :line
  AND item.lookup_code = :code_key;
