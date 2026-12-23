WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT opening.version, closing.version
    FROM release_version AS opening
    CROSS JOIN (SELECT version FROM release_version WHERE line = :line
                UNION ALL SELECT 1000000) AS closing
    WHERE opening.line = :line AND opening.version <= :version AND closing.version > :version
)
SELECT word.word
FROM life
CROSS JOIN search_word_record AS word INDEXED BY search_word_record_length
  ON word.from_version = life.from_version AND word.to_version = life.to_version
WHERE word.line = :line AND word.language = :language
  AND word.characters BETWEEN :shortest AND :longest
ORDER BY word.word LIMIT :row_limit;
