SELECT listed.code, node.source_text, json_group_array(DISTINCT listed.group_code)
FROM search_jgp_member AS diagnosis
JOIN search_jgp_member AS listed ON listed.release_id = diagnosis.release_id
  AND listed.catalog = diagnosis.catalog AND listed.group_code = diagnosis.group_code
  AND listed.system = 'icd9-pl'
JOIN concept ON concept.source_release_id = :icd9_release AND concept.lookup_code = listed.code
JOIN reference_node AS node ON node.source_release_id = concept.source_release_id
  AND node.ordinal = concept.node_ordinal
WHERE diagnosis.release_id = :release AND diagnosis.catalog = :catalog
  AND diagnosis.system = 'icd10-pl' AND diagnosis.code = :code
GROUP BY listed.code
ORDER BY count(DISTINCT listed.group_code) DESC, listed.code
LIMIT 21;
