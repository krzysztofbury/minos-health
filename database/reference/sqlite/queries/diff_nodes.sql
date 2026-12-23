SELECT node.ordinal, node.source_code, node.source_text, node.kind, concept.lookup_code
FROM reference_node AS node LEFT JOIN concept
  ON concept.source_release_id = node.source_release_id AND concept.node_ordinal = node.ordinal
WHERE node.source_release_id = ?
ORDER BY node.ordinal
