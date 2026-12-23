SELECT kind, source_row, icd10_code, icd10_title, icd11_code, icd11_uri, icd11_title
FROM icd11_map_row INDEXED BY icd11_map_by_icd10
WHERE release_id = :release_id AND kind IN ('10to11_one', '10to11_many') AND icd10_code = :code
ORDER BY kind, source_row LIMIT :limit;
