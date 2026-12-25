SELECT 0, position.ordinal, record.kind, record.source_code, record.source_text, item.lookup_code
FROM release_version AS release
CROSS JOIN node_position AS position ON position.version_id = release.id
CROSS JOIN node_record AS record ON record.item_id = position.item_id
  AND record.from_version <= release.version AND record.to_version > release.version
CROSS JOIN terminology_item AS item ON item.id = position.item_id AND item.line = release.line
WHERE release.release_id = :release_id
  AND record.kind <> 'text'
  AND NOT EXISTS (
    SELECT 1 FROM relation_record AS relation
    WHERE relation.child_id = position.item_id
      AND relation.relation_type = 'contains'
      AND relation.from_version <= release.version AND relation.to_version > release.version
  )
ORDER BY position.ordinal
LIMIT :row_limit;
