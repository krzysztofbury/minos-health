SELECT 'jgp_statistics_section' FROM (
    SELECT id FROM jgp_statistics_section
    EXCEPT SELECT section_id FROM jgp_group_statistic_record
    EXCEPT SELECT section_id FROM jgp_section_statistic_record)
UNION ALL
SELECT 'jgp_statistics_level' FROM (
    SELECT id FROM jgp_statistics_level EXCEPT SELECT level_id FROM jgp_group_statistic_record)
UNION ALL
SELECT 'icd11_map_table' FROM (
    SELECT id FROM icd11_map_table EXCEPT SELECT table_id FROM icd11_map_record)
UNION ALL
SELECT 'icd11_map_icd10' FROM (
    SELECT id FROM icd11_map_icd10 EXCEPT SELECT icd10_id FROM icd11_map_record)
UNION ALL
SELECT 'icd11_map_icd11' FROM (
    SELECT id FROM icd11_map_icd11 EXCEPT SELECT icd11_id FROM icd11_map_record)
UNION ALL
SELECT 'icd11_map_icd10' FROM icd11_map_icd10 GROUP BY code, title HAVING count(*) > 1
UNION ALL
SELECT 'icd11_map_icd11' FROM icd11_map_icd11 GROUP BY code, uri, title HAVING count(*) > 1
LIMIT 1;
