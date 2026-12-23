SELECT count(*) FROM (
    SELECT 1
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN search_folded_record AS form
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
    WHERE json_extract(requested.value, '$.position') = :position
      AND form.line = :line AND form.language = :language
      AND form.from_version <= :version AND form.to_version > :version
      AND form.folded >= json_extract(requested.value, '$.lower')
      AND form.folded < iif(json_extract(requested.value, '$.prefix'),
          json_extract(requested.value, '$.upper'), json_extract(requested.value, '$.lower') || char(1))
    LIMIT :cap
);
