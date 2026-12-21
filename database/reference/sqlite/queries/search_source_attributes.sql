SELECT attribute.node_ordinal, attribute.source_order, attribute.name, attribute.source_text
FROM json_each(:ordinals) AS requested CROSS JOIN reference_node_attribute AS attribute
  ON attribute.source_release_id = :release_id AND attribute.node_ordinal = requested.value
LIMIT :row_limit;
