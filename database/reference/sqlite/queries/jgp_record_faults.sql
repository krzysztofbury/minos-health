SELECT 'characteristics_sheet' FROM (
    SELECT sheet.version, row_number() OVER (
        PARTITION BY sheet.line ORDER BY release.published_on, release.id) AS place
    FROM characteristics_sheet AS sheet
    CROSS JOIN characteristics_release AS release ON release.id = sheet.release_id)
WHERE version <> place
UNION ALL
SELECT 'list_content' FROM (
    SELECT content_id FROM list_content EXCEPT SELECT content_id FROM directional_list_record)
UNION ALL
SELECT 'directional_list_record' FROM (
    SELECT content_id FROM directional_list_record EXCEPT SELECT content_id FROM list_content)
UNION ALL
SELECT 'evidence_text' FROM (
    SELECT id FROM evidence_text EXCEPT SELECT text_id FROM evidence_record)
UNION ALL
SELECT 'selector_code_record' FROM selector_code_record AS named
CROSS JOIN directional_list_record AS list
    ON list.sheet_id = named.sheet_id AND list.system = named.system
CROSS JOIN list_content AS content
    ON content.content_id = list.content_id AND content.distance = named.row - list.marker_row
   AND content.code = named.code
LIMIT 1;
