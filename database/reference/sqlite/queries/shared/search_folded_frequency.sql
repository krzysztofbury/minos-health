WITH wanted(position, lower, upper) AS MATERIALIZED (
    SELECT json_extract(value, '$.position'), json_extract(value, '$.lower'),
           iif(json_extract(value, '$.prefix'), json_extract(value, '$.upper'),
               json_extract(value, '$.lower') || char(1))
    FROM json_each(:folded_ranges)
)
SELECT count(*) FROM (
    SELECT 1
    FROM wanted
    CROSS JOIN search_folded_record AS form INDEXED BY search_folded_record_form
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
    WHERE wanted.position = :position
      AND form.line = :line AND form.language = :language
      AND form.from_version <= :version AND form.to_version > :version
      AND form.folded >= wanted.lower AND form.folded < wanted.upper
    LIMIT :cap
);
