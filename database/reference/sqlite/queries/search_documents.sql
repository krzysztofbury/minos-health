SELECT document.id, document.node_ordinal, document.language, document.description_type,
       coalesce(description.source_text, attribute.source_text, node.source_text)
FROM json_each(:documents) AS requested
CROSS JOIN search_document AS document ON document.id = requested.value AND document.source_release_id = :release_id
JOIN reference_node AS node ON node.source_release_id = document.source_release_id AND node.ordinal = document.node_ordinal
LEFT JOIN concept_description AS description ON description.id = document.description_id
LEFT JOIN reference_node_attribute AS attribute ON attribute.source_release_id = document.source_release_id
    AND attribute.node_ordinal = document.node_ordinal AND attribute.name = document.attribute_name;
