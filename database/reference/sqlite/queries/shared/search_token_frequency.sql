SELECT count(*) FROM (
    SELECT 1
    FROM search_word_record AS word
    CROSS JOIN search_token_record AS token ON token.word_id = word.id
    WHERE word.line = :line
      AND word.language = :language AND word.word = :word
      AND word.from_version <= :version AND word.to_version > :version
    LIMIT :cap
);
