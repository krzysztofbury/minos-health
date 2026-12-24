INSERT INTO temp.known_identity
SELECT :line, staged.identity,
       (SELECT coalesce(max(id), 0) FROM terminology_item) + row_number() OVER (ORDER BY staged.ordinal)
FROM temp.staged_identity AS staged
WHERE NOT EXISTS (SELECT 1 FROM temp.known_identity AS known
                  WHERE known.line = :line AND known.identity = staged.identity);
INSERT INTO terminology_item
SELECT known.item_id, :line, staged.lookup_code
FROM temp.staged_identity AS staged
JOIN temp.known_identity AS known ON known.line = :line AND known.identity = staged.identity
WHERE NOT EXISTS (SELECT 1 FROM terminology_item WHERE id = known.item_id)
ORDER BY known.item_id;
INSERT INTO node_position
SELECT :version_id, staged.ordinal, known.item_id
FROM temp.staged_identity AS staged
CROSS JOIN temp.known_identity AS known ON known.line = :line AND known.identity = staged.identity
ORDER BY staged.ordinal;

UPDATE node_record AS record SET to_version = :version
WHERE record.to_version = :open
  AND EXISTS (SELECT 1 FROM terminology_item WHERE id = record.item_id AND line = :line)
  AND NOT EXISTS (
    SELECT 1 FROM node_position AS position
    CROSS JOIN temp.reference_node AS staged
      ON staged.source_release_id = :release_id AND staged.ordinal = position.ordinal
    WHERE position.version_id = :version_id AND position.item_id = record.item_id
      AND staged.kind = record.kind AND staged.source_code = record.source_code
      AND staged.source_text = record.source_text);
INSERT INTO node_record
SELECT position.item_id, :version, :open, staged.kind, staged.source_code, staged.source_text
FROM node_position AS position
CROSS JOIN temp.reference_node AS staged
  ON staged.source_release_id = :release_id AND staged.ordinal = position.ordinal
WHERE position.version_id = :version_id AND NOT EXISTS (
    SELECT 1 FROM node_record AS record
    WHERE record.item_id = position.item_id AND record.to_version = :open)
ORDER BY position.item_id;

UPDATE attribute_record AS record SET to_version = :version
WHERE record.to_version = :open
  AND EXISTS (SELECT 1 FROM terminology_item WHERE id = record.item_id AND line = :line)
  AND NOT EXISTS (
    SELECT 1 FROM node_position AS position
    CROSS JOIN temp.reference_node_attribute AS staged
      ON staged.source_release_id = :release_id AND staged.node_ordinal = position.ordinal
     AND staged.name = record.name
    WHERE position.version_id = :version_id AND position.item_id = record.item_id
      AND staged.source_order = record.source_order AND staged.source_text = record.source_text);
INSERT INTO attribute_record
SELECT position.item_id, staged.name, :version, :open, staged.source_order, staged.source_text
FROM node_position AS position
CROSS JOIN temp.reference_node_attribute AS staged
  ON staged.source_release_id = :release_id AND staged.node_ordinal = position.ordinal
WHERE position.version_id = :version_id AND NOT EXISTS (
    SELECT 1 FROM attribute_record AS record
    WHERE record.item_id = position.item_id AND record.name = staged.name AND record.to_version = :open)
ORDER BY position.item_id, staged.name;

UPDATE relation_record AS record SET to_version = :version
WHERE record.to_version = :open
  AND EXISTS (SELECT 1 FROM terminology_item WHERE id = record.child_id AND line = :line)
  AND NOT EXISTS (
    SELECT 1 FROM node_position AS child
    CROSS JOIN node_position AS parent
      ON parent.version_id = :version_id AND parent.item_id = record.parent_id
    CROSS JOIN temp.reference_relation AS staged
      ON staged.source_release_id = :release_id AND staged.child_ordinal = child.ordinal
     AND staged.parent_ordinal = parent.ordinal AND staged.relation_type = record.relation_type
    WHERE child.version_id = :version_id AND child.item_id = record.child_id);
INSERT INTO relation_record
SELECT parent.item_id, child.item_id, staged.relation_type, :version, :open
FROM temp.reference_relation AS staged
CROSS JOIN node_position AS parent
  ON parent.version_id = :version_id AND parent.ordinal = staged.parent_ordinal
CROSS JOIN node_position AS child
  ON child.version_id = :version_id AND child.ordinal = staged.child_ordinal
WHERE staged.source_release_id = :release_id AND NOT EXISTS (
    SELECT 1 FROM relation_record AS record
    WHERE record.parent_id = parent.item_id AND record.child_id = child.item_id
      AND record.relation_type = staged.relation_type AND record.to_version = :open)
ORDER BY parent.item_id, child.item_id, staged.relation_type;

UPDATE description_record AS record SET to_version = :version
WHERE record.to_version = :open
  AND EXISTS (SELECT 1 FROM terminology_item WHERE id = record.item_id AND line = :line)
  AND NOT EXISTS (
    SELECT 1 FROM node_position AS position
    CROSS JOIN temp.concept_description AS staged
      ON staged.source_release_id = :release_id AND staged.node_ordinal = position.ordinal
     AND staged.language = record.language AND staged.description_type = record.description_type
    WHERE position.version_id = :version_id AND position.item_id = record.item_id
      AND staged.source_text = (
        SELECT stored.source_text FROM description_text AS stored
        WHERE stored.item_id = record.item_id AND stored.language = record.language
          AND stored.description_type = record.description_type
          AND stored.from_version = record.from_version));
INSERT INTO description_record
SELECT position.item_id, staged.language, staged.description_type, :version, :open,
       iif(staged.description_type = 'alternate', staged.source_text, NULL)
FROM node_position AS position
CROSS JOIN temp.concept_description AS staged
  ON staged.source_release_id = :release_id AND staged.node_ordinal = position.ordinal
WHERE position.version_id = :version_id AND NOT EXISTS (
    SELECT 1 FROM description_record AS record
    WHERE record.item_id = position.item_id AND record.language = staged.language
      AND record.description_type = staged.description_type AND record.to_version = :open)
ORDER BY position.item_id, staged.language, staged.description_type;
