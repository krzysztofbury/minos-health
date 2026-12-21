SELECT relation.source_release_id, relation.parent_ordinal, relation.child_ordinal
FROM json_each(:nodes) AS requested CROSS JOIN reference_relation AS relation
  ON relation.source_release_id = json_extract(requested.value, '$[0]')
  AND relation.child_ordinal = json_extract(requested.value, '$[1]')
  AND relation.relation_type = 'contains'
LIMIT :row_limit;
