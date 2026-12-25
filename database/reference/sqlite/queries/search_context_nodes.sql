SELECT node.source_release_id, node.ordinal, node.lookup_code, node.source_code, node.source_text, node.kind
FROM json_each(:nodes) AS requested CROSS JOIN reference_line AS node
  ON node.source_release_id = json_extract(requested.value, '$[0]')
  AND node.ordinal = json_extract(requested.value, '$[1]');
