WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT opening.version, closing.version
    FROM release_version AS opening
    CROSS JOIN (SELECT version FROM release_version WHERE line = :line
                UNION ALL SELECT 1000000) AS closing
    WHERE opening.line = :line AND opening.version <= :version AND closing.version > :version
)
SELECT count(*) FROM (
    SELECT 1
    FROM json_each(:alternatives) AS alternative
    CROSS JOIN search_lemma_record AS form ON form.line = :line
      AND form.language = :language AND form.lemma = alternative.value
    CROSS JOIN life
    CROSS JOIN search_token_record AS token ON token.word_id = form.word_id
      AND token.from_version = life.from_version AND token.to_version = life.to_version
    LIMIT :cap
);
