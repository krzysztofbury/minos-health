WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT opening.version, closing.version
    FROM release_version AS opening
    CROSS JOIN (SELECT version FROM release_version WHERE line = :line
                UNION ALL SELECT 1000000) AS closing
    WHERE opening.line = :line AND opening.version <= :version AND closing.version > :version
)
SELECT count(*) FROM (
    SELECT 1
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN search_folded_record AS form
    CROSS JOIN life
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
      AND token.from_version = life.from_version AND token.to_version = life.to_version
    WHERE json_extract(requested.value, '$.position') = :position
      AND form.line = :line AND form.language = :language
      AND form.folded >= json_extract(requested.value, '$.lower')
      AND form.folded < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR form.folded = json_extract(requested.value, '$.lower'))
    LIMIT :cap
);
