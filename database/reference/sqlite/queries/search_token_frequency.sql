SELECT count(*) FROM (
    SELECT 1 FROM search_token
    WHERE source_release_id = :release_id AND language = :language AND word = :word
    LIMIT :cap
);
