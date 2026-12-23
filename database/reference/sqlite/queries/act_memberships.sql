WITH RECURSIVE seeds(sheet_id, group_code, selector_id) AS (
    SELECT sheet_id, group_code, json_extract(payload_json, '$.payload.selector_id')
    FROM group_condition_record WHERE json_type(payload_json, '$.payload.selector_id') = 'integer'
    UNION
    SELECT node.sheet_id, node.group_code, selector.value FROM group_condition_record AS node,
        json_each(node.payload_json, '$.payload.selector_ids') AS selector
    UNION
    SELECT node.sheet_id, node.group_code, selector.value FROM group_condition_record AS node,
        json_each(node.payload_json, '$.payload.occurrence_sets') AS sets, json_each(sets.value) AS selector
), reachable(sheet_id, group_code, selector_id, depth) AS (
    SELECT sheet_id, group_code, selector_id, 0 FROM seeds
    UNION
    SELECT r.sheet_id, r.group_code, selector.value, r.depth + 1 FROM reachable AS r
    CROSS JOIN condition_selector_record AS s ON s.sheet_id = r.sheet_id AND s.id = r.selector_id,
        json_each(s.payload_json, '$.body.selector_ids') AS selector WHERE r.depth < 32
), used(sheet_id, group_code, system, content_id) AS (
    SELECT r.sheet_id, r.group_code, list.system, list.content_id FROM reachable AS r
    CROSS JOIN condition_selector_record AS s ON s.sheet_id = r.sheet_id AND s.id = r.selector_id
    CROSS JOIN json_each(s.payload_json, '$.body.list_ids') AS named
    CROSS JOIN directional_list_record AS list ON list.sheet_id = r.sheet_id AND list.id = named.value
    UNION
    SELECT list.sheet_id, grouped.code, list.system, list.content_id FROM directional_list_record AS list
    CROSS JOIN characteristics_group_record AS grouped
        ON grouped.sheet_id = list.sheet_id AND grouped.code = trim(list.context)
)
SELECT DISTINCT sheet.line, sheet.version, used.system = 'icd9-pl' AS procedure, content.code, used.group_code
FROM used
CROSS JOIN characteristics_sheet AS sheet ON sheet.id = used.sheet_id
CROSS JOIN list_content AS content ON content.content_id = used.content_id
