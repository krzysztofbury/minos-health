WITH RECURSIVE above(item_id, owner_id, depth) AS (
    SELECT DISTINCT item_id, item_id, 0 FROM search_document_record
    UNION
    SELECT above.item_id, relation.parent_id, above.depth + 1
    FROM above
    CROSS JOIN terminology_item AS item ON item.id = above.owner_id AND item.lookup_code IS NULL
    CROSS JOIN relation_record AS relation
      ON relation.child_id = above.owner_id AND relation.relation_type = 'contains'
    WHERE above.depth < 65
)
SELECT above.item_id, above.owner_id, min(above.depth)
FROM above CROSS JOIN terminology_item AS item ON item.id = above.owner_id
WHERE above.depth > 0 AND (item.lookup_code IS NOT NULL OR above.depth >= 65)
GROUP BY above.item_id, above.owner_id;
