SELECT 'node_record' FROM node_record AS a JOIN node_record AS b
  ON b.item_id = a.item_id AND b.from_version > a.from_version
WHERE b.from_version < a.to_version OR (b.from_version = a.to_version
  AND (b.kind, b.source_code, b.source_text) = (a.kind, a.source_code, a.source_text))
UNION ALL
SELECT 'attribute_record' FROM attribute_record AS a JOIN attribute_record AS b
  ON b.item_id = a.item_id AND b.name = a.name AND b.from_version > a.from_version
WHERE b.from_version < a.to_version OR (b.from_version = a.to_version
  AND (b.source_order, b.source_text) = (a.source_order, a.source_text))
UNION ALL
SELECT 'relation_record' FROM relation_record AS a JOIN relation_record AS b
  ON b.parent_id = a.parent_id AND b.child_id = a.child_id
 AND b.relation_type = a.relation_type AND b.from_version > a.from_version
WHERE b.from_version <= a.to_version
UNION ALL
SELECT 'description_record' FROM description_record AS a JOIN description_record AS b
  ON b.item_id = a.item_id AND b.language = a.language
 AND b.description_type = a.description_type AND b.from_version > a.from_version
WHERE b.from_version < a.to_version OR (b.from_version = a.to_version
  AND (b.source_text, b.normalized_text) = (a.source_text, a.normalized_text))
UNION ALL
SELECT 'search_document' FROM search_document AS document WHERE NOT EXISTS (
    SELECT 1 FROM reference_node AS node
    WHERE node.source_release_id = document.source_release_id AND node.ordinal = document.node_ordinal)
UNION ALL
SELECT 'search_owner' FROM search_owner AS owner WHERE NOT EXISTS (
    SELECT 1 FROM concept
    WHERE concept.source_release_id = owner.source_release_id AND concept.node_ordinal = owner.concept_ordinal)
UNION ALL
SELECT 'characteristics_code' FROM characteristics_code AS code
WHERE code.reference_node IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM concept
    WHERE concept.source_release_id = code.reference_release_id AND concept.node_ordinal = code.reference_node)
LIMIT 1;
