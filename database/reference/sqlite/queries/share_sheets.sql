INSERT INTO main.characteristics_sheet (release_id, catalog, line, version, worksheet)
SELECT staged.release_id, staged.catalog, iif(staged.catalog = '1a', 1, 2),
       (SELECT count(*) + 1 FROM main.characteristics_sheet AS earlier
        WHERE earlier.catalog = staged.catalog), staged.worksheet
FROM temp.characteristics_sheet AS staged
ORDER BY staged.catalog;

INSERT INTO evidence_text (source_text)
SELECT DISTINCT source_text FROM temp.characteristics_evidence AS staged
WHERE NOT EXISTS (SELECT 1 FROM temp.known_text AS known WHERE known.source_text = staged.source_text)
ORDER BY source_text;
INSERT INTO temp.known_text
SELECT source_text, id FROM evidence_text
WHERE id > (SELECT coalesce(max(id), 0) FROM temp.known_text);
INSERT INTO evidence_record
SELECT sheet.id, staged.row, staged.section, staged.context, known.id, staged.category
FROM temp.characteristics_evidence AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
CROSS JOIN temp.known_text AS known ON known.source_text = staged.source_text
ORDER BY sheet.id, staged.row;

INSERT INTO characteristics_group_record
SELECT sheet.id, staged.code, staged.title_row, staged.roots_json
FROM temp.characteristics_group AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.code;
INSERT INTO group_catalog_record
SELECT sheet.id, staged.code, staged.correspondence
FROM temp.characteristics_group_catalog AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.code;
INSERT INTO catalog_row_record
SELECT sheet.id, staged.code, staged.source_row
FROM temp.characteristics_catalog_row AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.code, staged.source_row;

INSERT INTO list_content
SELECT content.content_id, member.row - list.marker_row, member.code, member.marks_json
FROM temp.staged_content AS content
CROSS JOIN temp.directional_list AS list
    ON list.catalog = content.catalog AND list.id = content.list_id
CROSS JOIN temp.directional_member AS member
    ON member.catalog = content.catalog AND member.list_id = content.list_id
WHERE content.added = 1
ORDER BY content.content_id, member.row;
INSERT INTO directional_list_record
SELECT sheet.id, staged.id, staged.label, staged.system, staged.context, staged.marker_row,
       staged.naming_rows_json, content.content_id
FROM temp.directional_list AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
CROSS JOIN temp.staged_content AS content
    ON content.catalog = staged.catalog AND content.list_id = staged.id
ORDER BY sheet.id, staged.id;

INSERT INTO characteristics_code_record
SELECT sheet.id, staged.system, staged.code, staged.reference_node
FROM temp.characteristics_code AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.system, staged.code;
INSERT INTO selector_code_record
SELECT sheet.id, named.system, named.code, named.row
FROM (SELECT catalog, system, code, row FROM temp.characteristics_code_evidence
      EXCEPT SELECT catalog, system, code, row FROM temp.directional_member) AS named
CROSS JOIN temp.characteristics_sheet AS staged ON staged.catalog = named.catalog
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, named.system, named.code, named.row;

INSERT INTO condition_selector_record
SELECT sheet.id, staged.id, staged.payload_json
FROM temp.condition_selector AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.id;
INSERT INTO group_condition_record
SELECT sheet.id, staged.id, staged.source_order, staged.group_code, staged.kind,
       staged.interpretation_status, staged.payload_json
FROM temp.group_condition AS staged
CROSS JOIN main.characteristics_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.id;
