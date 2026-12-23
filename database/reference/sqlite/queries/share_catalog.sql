INSERT INTO main.catalog_sheet (release_id, catalog, layout, worksheet, title)
SELECT release_id, catalog, layout, worksheet, title FROM temp.catalog_sheet ORDER BY catalog;
INSERT INTO catalog_scope_record
SELECT sheet.id, staged.position, staged.source_column, staged.label
FROM temp.catalog_scope AS staged
CROSS JOIN main.catalog_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.position;
INSERT INTO group_definition_record
SELECT sheet.id, staged.source_row, staged.ordinal, staged.code, staged.product_code, staged.name,
       staged.procedural, staged.chapter, staged.chapter_position, staged.notes,
       staged.service_from, staged.service_to, staged.applicability_evidence
FROM temp.group_definition AS staged
CROSS JOIN main.catalog_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.source_row;
INSERT INTO group_base_value_record
SELECT sheet.id, staged.source_row, staged.measure, staged.unit, staged.amount, staged.source_column
FROM temp.group_base_value AS staged
CROSS JOIN main.catalog_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.source_row, staged.measure;
INSERT INTO group_scope_record
SELECT sheet.id, staged.source_row, staged.position, staged.marker
FROM temp.group_scope AS staged
CROSS JOIN main.catalog_sheet AS sheet
    ON sheet.release_id = staged.release_id AND sheet.catalog = staged.catalog
ORDER BY sheet.id, staged.source_row, staged.position;
