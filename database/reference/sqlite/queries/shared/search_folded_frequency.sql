WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT from_version, to_version FROM search_life
    WHERE line = :line AND language = :language
      AND from_version <= :version AND to_version > :version
)
SELECT count(*) FROM (
    SELECT 1
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN life
    CROSS JOIN search_folded_record AS form
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
    WHERE json_extract(requested.value, '$.position') = :position
      AND form.line = :line AND form.language = :language
      AND form.from_version = life.from_version AND form.to_version = life.to_version
      AND form.folded >= json_extract(requested.value, '$.lower')
      AND form.folded < iif(json_extract(requested.value, '$.prefix'),
          json_extract(requested.value, '$.upper'), json_extract(requested.value, '$.lower') || char(1))
    LIMIT :cap
);
