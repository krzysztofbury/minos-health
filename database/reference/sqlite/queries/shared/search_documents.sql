SELECT document.id, document.node_ordinal, document.language, document.description_type,
       CASE
         WHEN document.description_type <> 'context' THEN (
           SELECT description.source_text FROM concept_description AS description
           WHERE description.source_release_id = document.source_release_id
             AND description.node_ordinal = document.node_ordinal
             AND description.language = document.language
             AND description.description_type = document.description_type)
         WHEN document.attribute_name IS NOT NULL THEN (
           SELECT attribute.source_text FROM reference_node_attribute AS attribute
           WHERE attribute.source_release_id = document.source_release_id
             AND attribute.node_ordinal = document.node_ordinal
             AND attribute.name = document.attribute_name)
         ELSE (
           SELECT node.source_text FROM reference_node AS node
           WHERE node.source_release_id = document.source_release_id
             AND node.ordinal = document.node_ordinal)
       END
FROM json_each(:documents) AS requested
CROSS JOIN search_document AS document ON document.id = requested.value AND document.source_release_id = :release_id;
