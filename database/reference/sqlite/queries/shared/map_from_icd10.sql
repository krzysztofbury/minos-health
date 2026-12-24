SELECT source.kind, record.source_row, icd10.code, icd10.title, icd11.code, icd11.uri, icd11.title
FROM icd11_map_table AS source
CROSS JOIN icd11_map_icd10 AS icd10
CROSS JOIN icd11_map_record AS record ON record.icd10_id = icd10.id AND record.table_id = source.id
CROSS JOIN icd11_map_icd11 AS icd11 ON icd11.id = record.icd11_id
WHERE source.release_id = :release_id AND source.kind IN ('10to11_one', '10to11_many')
  AND icd10.code = :code
ORDER BY source.kind, record.source_row LIMIT :limit;
