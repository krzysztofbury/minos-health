SELECT document.id, place.ordinal, document.language, document.description_type,
       CASE
         WHEN document.description_type <> 'context' THEN (
           SELECT description.source_text FROM description_record AS description
           WHERE description.item_id = document.item_id AND description.language = document.language
             AND description.description_type = document.description_type
             AND description.from_version = document.from_version)
         WHEN document.attribute_name IS NOT NULL THEN (
           SELECT attribute.source_text FROM attribute_record AS attribute
           WHERE attribute.item_id = document.item_id AND attribute.name = document.attribute_name
             AND attribute.from_version = document.from_version)
         ELSE (
           SELECT node.source_text FROM node_record AS node
           WHERE node.item_id = document.item_id AND node.from_version = document.from_version)
       END
FROM json_each(:documents) AS requested
CROSS JOIN search_document_record AS document ON document.id = requested.value
CROSS JOIN node_position AS place
  ON place.version_id = (SELECT id FROM release_version WHERE release_id = :release_id)
 AND place.item_id = document.item_id
WHERE document.from_version <= (SELECT version FROM release_version WHERE release_id = :release_id)
  AND document.to_version > (SELECT version FROM release_version WHERE release_id = :release_id);
