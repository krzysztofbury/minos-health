SELECT count(*) FROM (
    SELECT 1
    FROM json_each(:alternatives) AS alternative
    CROSS JOIN search_lemma_record AS form ON form.line = :line
      AND form.language = :language AND form.lemma = alternative.value
      AND form.from_version <= :version AND form.to_version > :version
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
    LIMIT :cap
);
