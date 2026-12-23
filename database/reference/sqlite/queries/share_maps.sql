INSERT INTO icd11_map_table (release_id, kind)
SELECT DISTINCT release_id, kind FROM temp.icd11_map_row ORDER BY release_id, kind;
INSERT INTO icd11_map_icd10 (code, title)
SELECT DISTINCT icd10_code, icd10_title FROM temp.icd11_map_row ORDER BY icd10_code, icd10_title;
INSERT INTO icd11_map_icd11 (code, uri, title)
SELECT DISTINCT icd11_code, icd11_uri, icd11_title FROM temp.icd11_map_row
ORDER BY icd11_code, icd11_uri, icd11_title;
INSERT INTO icd11_map_record
SELECT source.id, staged.source_row, icd10.id, icd11.id
FROM temp.icd11_map_row AS staged
CROSS JOIN icd11_map_table AS source
  ON source.release_id = staged.release_id AND source.kind = staged.kind
CROSS JOIN icd11_map_icd10 AS icd10
  ON icd10.code IS staged.icd10_code AND icd10.title IS staged.icd10_title
CROSS JOIN icd11_map_icd11 AS icd11
  ON icd11.code IS staged.icd11_code AND icd11.uri IS staged.icd11_uri
 AND icd11.title IS staged.icd11_title
ORDER BY source.id, staged.source_row;
