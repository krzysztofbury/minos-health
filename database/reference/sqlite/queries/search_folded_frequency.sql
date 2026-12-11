SELECT count(*) FROM (
    SELECT 1
    FROM json_each(:folded_ranges) AS requested
    CROSS JOIN search_word_folded AS folded
    CROSS JOIN search_token AS token
    WHERE json_extract(requested.value, '$.position') = :position
      AND folded.source_release_id = :release_id AND folded.language = :language
      AND folded.folded >= json_extract(requested.value, '$.lower')
      AND folded.folded < json_extract(requested.value, '$.upper')
      AND (json_extract(requested.value, '$.prefix') OR folded.folded = json_extract(requested.value, '$.lower'))
      AND token.source_release_id = folded.source_release_id
      AND token.language = folded.language AND token.word = folded.word
    LIMIT :cap
);
