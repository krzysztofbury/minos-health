WITH sheet AS MATERIALIZED (
    SELECT line, version FROM characteristics_sheet
    WHERE release_id = :release AND catalog = :catalog
), shared AS MATERIALIZED (
    SELECT listed.code, listed.group_code
    FROM sheet
    CROSS JOIN jgp_life AS life ON life.line = sheet.line
      AND life.from_version <= sheet.version AND life.to_version > sheet.version
    CROSS JOIN jgp_member_record AS diagnosis ON diagnosis.line = +life.line
      AND diagnosis.from_version = +life.from_version
      AND diagnosis.to_version = +life.to_version
      AND diagnosis.procedure = 0 AND diagnosis.code = :code
    CROSS JOIN jgp_member_record AS listed ON listed.line = +sheet.line
      AND listed.procedure = 1 AND listed.group_code = diagnosis.group_code
      AND listed.from_version <= +sheet.version AND listed.to_version > +sheet.version
)
SELECT shared.code, node.source_text, json_group_array(shared.group_code ORDER BY shared.group_code)
FROM shared
CROSS JOIN concept ON concept.source_release_id = :icd9_release AND concept.lookup_code = shared.code
CROSS JOIN reference_node AS node ON node.source_release_id = concept.source_release_id
  AND node.ordinal = concept.node_ordinal
GROUP BY shared.code
ORDER BY count(*) DESC, shared.code
LIMIT 21;
