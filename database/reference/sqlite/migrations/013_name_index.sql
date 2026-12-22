ALTER TABLE schema_migration RENAME TO previous_schema_migration;
CREATE TABLE schema_migration (
    version INTEGER PRIMARY KEY CHECK (version BETWEEN 1 AND 13),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64)
) STRICT;

CREATE TABLE name_index (
    kind TEXT NOT NULL CHECK (kind IN ('dictionary', 'catalog')),
    release_id TEXT NOT NULL CHECK (length(release_id) BETWEEN 1 AND 120),
    language TEXT NOT NULL CHECK (language = 'pl'),
    version INTEGER NOT NULL CHECK (version >= 1),
    words BLOB NOT NULL,
    posting_starts BLOB NOT NULL CHECK (length(posting_starts) >= 4 AND length(posting_starts) % 4 = 0),
    postings BLOB NOT NULL CHECK (length(postings) <= 16000000 AND length(postings) % 4 = 0),
    norms BLOB NOT NULL CHECK (length(norms) <= 3200000 AND length(norms) % 8 = 0),
    lemmas BLOB NOT NULL,
    lemma_starts BLOB NOT NULL CHECK (length(lemma_starts) >= 4 AND length(lemma_starts) % 4 = 0),
    lemma_words BLOB NOT NULL CHECK (length(lemma_words) <= 1600000 AND length(lemma_words) % 4 = 0),
    documents BLOB CHECK (length(documents) <= 1600000 AND length(documents) % 4 = 0),
    owners BLOB CHECK (length(owners) = length(documents)),
    CHECK ((kind = 'dictionary') = (documents IS NOT NULL)),
    CHECK ((documents IS NULL) = (owners IS NULL)),
    PRIMARY KEY (kind, release_id, language)
) STRICT;

INSERT INTO schema_migration SELECT version, sha256 FROM previous_schema_migration;
DROP TABLE previous_schema_migration;
