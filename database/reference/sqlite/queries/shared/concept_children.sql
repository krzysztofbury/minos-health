SELECT node.ordinal, node.kind, node.source_code, node.source_text, node.lookup_code, relation.relation_type
FROM reference_relation AS relation JOIN reference_line AS node
  ON node.source_release_id = relation.source_release_id AND node.ordinal = relation.child_ordinal
WHERE relation.source_release_id = :release_id AND relation.parent_ordinal = :ordinal
ORDER BY node.ordinal, relation.relation_type
LIMIT :row_limit;
