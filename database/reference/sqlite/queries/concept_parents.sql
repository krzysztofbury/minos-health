SELECT node.ordinal, node.kind, node.source_code, node.source_text, concept.lookup_code, relation.relation_type
FROM reference_relation AS relation JOIN reference_node AS node
  ON node.source_release_id = relation.source_release_id AND node.ordinal = relation.parent_ordinal
LEFT JOIN concept
  ON concept.source_release_id = node.source_release_id AND concept.node_ordinal = node.ordinal
WHERE relation.source_release_id = :release_id AND relation.child_ordinal = :ordinal
ORDER BY node.ordinal, relation.relation_type
LIMIT :row_limit;
