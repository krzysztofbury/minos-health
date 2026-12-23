SELECT kind, source_row, icd10_code, icd10_title, icd11_code, icd11_uri, icd11_title
FROM icd11_map_row INDEXED BY icd11_map_by_icd11
WHERE release_id = :release_id AND kind = '11to10_one' AND icd11_code = :code
ORDER BY kind, source_row LIMIT :limit;
