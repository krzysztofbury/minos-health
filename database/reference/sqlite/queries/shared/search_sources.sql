SELECT item.line, record.item_id, record.from_version, record.to_version,
       record.language, record.description_type, NULL AS attribute_name, record.source_text
FROM description_record AS record JOIN terminology_item AS item ON item.id = record.item_id
UNION ALL
SELECT item.line, record.item_id, record.from_version, record.to_version,
       'pl', 'context', NULL, record.source_text
FROM node_record AS record JOIN terminology_item AS item ON item.id = record.item_id
WHERE record.kind = 'text' AND length(trim(record.source_text)) > 0
UNION ALL
SELECT item.line, record.item_id, record.from_version, record.to_version,
       'en', 'context', record.name, record.source_text
FROM attribute_record AS record JOIN terminology_item AS item ON item.id = record.item_id
WHERE record.name = 'EN' AND length(trim(record.source_text)) > 0
  AND EXISTS (SELECT 1 FROM node_record AS node
              WHERE node.item_id = record.item_id AND node.kind = 'text')
ORDER BY 2, 5, 6, 3;
