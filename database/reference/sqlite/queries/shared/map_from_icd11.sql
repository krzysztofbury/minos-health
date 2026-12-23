SELECT source.kind, record.source_row, icd10.code, icd10.title, icd11.code, icd11.uri, icd11.title
FROM icd11_map_table AS source
CROSS JOIN icd11_map_icd11 AS icd11
CROSS JOIN icd11_map_record AS record ON record.icd11_id = icd11.id AND record.table_id = source.id
CROSS JOIN icd11_map_icd10 AS icd10 ON icd10.id = record.icd10_id
WHERE source.release_id = :release_id AND source.kind = '11to10_one' AND icd11.code = :code
ORDER BY source.kind, record.source_row LIMIT :limit;
