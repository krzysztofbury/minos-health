SELECT word FROM search_word
WHERE source_release_id = :release_id AND language = :language
  AND characters BETWEEN :shortest AND :longest
ORDER BY word LIMIT :row_limit;
