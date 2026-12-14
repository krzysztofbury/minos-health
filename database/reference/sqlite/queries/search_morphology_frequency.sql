SELECT count(*) FROM (
    SELECT 1
    FROM json_each(:alternatives) AS alternative
    CROSS JOIN search_word_lemma AS mapping ON mapping.source_release_id = :release_id
      AND mapping.language = :language AND mapping.lemma = alternative.value
    CROSS JOIN search_token AS token ON token.source_release_id = mapping.source_release_id
      AND token.language = mapping.language AND token.word = mapping.word
    LIMIT :cap
);
