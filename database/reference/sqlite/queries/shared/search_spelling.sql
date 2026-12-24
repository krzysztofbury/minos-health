WITH life(from_version, to_version) AS MATERIALIZED (
    SELECT from_version, to_version FROM search_life
    WHERE line = :line AND language = :language
      AND from_version <= :version AND to_version > :version
)
SELECT word.word
FROM life
CROSS JOIN search_word_record AS word INDEXED BY search_word_record_length
  ON word.line = :line AND word.language = :language
 AND word.from_version = life.from_version AND word.to_version = life.to_version
WHERE word.characters BETWEEN :shortest AND :longest AND word.covered_to <= :version
ORDER BY word.word LIMIT :row_limit;
