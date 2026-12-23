ALTER TABLE schema_migration RENAME TO previous_schema_migration;
CREATE TABLE schema_migration (
    version INTEGER PRIMARY KEY CHECK (version BETWEEN 1 AND 14),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64)
) STRICT;

DROP TABLE concept_description_fts;
DROP TABLE search_document_fts;
DROP TABLE search_token;
DROP TABLE search_word_folded;
DROP TABLE search_word_lemma;
DROP TABLE search_word;
DROP TABLE search_owner;
DROP TABLE search_document;
DROP TABLE characteristics_code_evidence;
DROP TABLE directional_member;
DROP TABLE characteristics_code;
DROP TABLE concept_description;
DROP TABLE concept;
DROP TABLE reference_relation;
DROP TABLE reference_node_attribute;
DROP TABLE reference_node;

CREATE TABLE release_version (
    id INTEGER PRIMARY KEY,
    release_id TEXT NOT NULL UNIQUE REFERENCES source_release(id),
    line INTEGER NOT NULL CHECK (line >= 1),
    version INTEGER NOT NULL CHECK (version BETWEEN 1 AND 999999),
    UNIQUE (line, version)
) STRICT;

CREATE TABLE terminology_item (
    id INTEGER PRIMARY KEY,
    line INTEGER NOT NULL,
    lookup_code TEXT CHECK (length(lookup_code) > 0)
) STRICT;
CREATE UNIQUE INDEX terminology_item_code ON terminology_item (line, lookup_code)
    WHERE lookup_code IS NOT NULL;

CREATE TABLE node_position (
    version_id INTEGER NOT NULL REFERENCES release_version(id),
    ordinal INTEGER NOT NULL CHECK (ordinal > 0),
    item_id INTEGER NOT NULL REFERENCES terminology_item(id),
    PRIMARY KEY (version_id, ordinal)
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX node_position_item ON node_position (version_id, item_id);

-- Why: to_version 1000000 means a record has not ended, since a NULL there would cost every query one more test.
CREATE TABLE node_record (
    item_id INTEGER NOT NULL REFERENCES terminology_item(id),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    kind TEXT NOT NULL CHECK (kind IN ('classification', 'range', 'modifier', 'text', 'container')),
    source_code TEXT NOT NULL,
    source_text TEXT NOT NULL,
    PRIMARY KEY (item_id, from_version)
) STRICT, WITHOUT ROWID;

CREATE TABLE attribute_record (
    item_id INTEGER NOT NULL REFERENCES terminology_item(id),
    name TEXT NOT NULL CHECK (length(name) > 0),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    source_order INTEGER NOT NULL CHECK (source_order > 0),
    source_text TEXT NOT NULL,
    PRIMARY KEY (item_id, name, from_version)
) STRICT, WITHOUT ROWID;

CREATE TABLE relation_record (
    parent_id INTEGER NOT NULL REFERENCES terminology_item(id),
    child_id INTEGER NOT NULL REFERENCES terminology_item(id),
    relation_type TEXT NOT NULL CHECK (relation_type IN ('contains', 'is_a')),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    CHECK (parent_id <> child_id),
    PRIMARY KEY (parent_id, child_id, relation_type, from_version)
) STRICT, WITHOUT ROWID;
CREATE INDEX relation_record_child ON relation_record (
    child_id, relation_type, parent_id, from_version, to_version
);

CREATE TABLE description_record (
    item_id INTEGER NOT NULL REFERENCES terminology_item(id),
    language TEXT NOT NULL CHECK (length(language) BETWEEN 2 AND 35),
    description_type TEXT NOT NULL CHECK (description_type IN ('preferred', 'translation', 'alternate')),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    source_text TEXT NOT NULL CHECK (length(trim(source_text)) > 0),
    normalized_text TEXT NOT NULL CHECK (length(normalized_text) > 0),
    PRIMARY KEY (item_id, language, description_type, from_version)
) STRICT, WITHOUT ROWID;

CREATE VIEW reference_line AS
SELECT release.release_id AS source_release_id, position.ordinal,
       record.source_code, record.source_text, record.kind, item.lookup_code
FROM release_version AS release
CROSS JOIN node_position AS position ON position.version_id = release.id
CROSS JOIN node_record AS record ON record.item_id = position.item_id
    AND record.from_version <= release.version AND record.to_version > release.version
CROSS JOIN terminology_item AS item ON item.id = position.item_id AND item.line = release.line;

CREATE VIEW reference_node AS
SELECT release.release_id AS source_release_id, position.ordinal,
       record.source_code, record.source_text, record.kind
FROM release_version AS release
CROSS JOIN node_position AS position ON position.version_id = release.id
CROSS JOIN node_record AS record ON record.item_id = position.item_id
    AND record.from_version <= release.version AND record.to_version > release.version;

CREATE VIEW reference_node_attribute AS
SELECT release.release_id AS source_release_id, position.ordinal AS node_ordinal,
       record.source_order, record.name, record.source_text
FROM release_version AS release
CROSS JOIN node_position AS position ON position.version_id = release.id
CROSS JOIN attribute_record AS record ON record.item_id = position.item_id
    AND record.from_version <= release.version AND record.to_version > release.version;

CREATE VIEW reference_relation AS
SELECT release.release_id AS source_release_id, parent.ordinal AS parent_ordinal,
       child.ordinal AS child_ordinal, record.relation_type
FROM release_version AS release
JOIN node_position AS child ON child.version_id = release.id
JOIN relation_record AS record ON record.child_id = child.item_id
    AND record.from_version <= release.version AND record.to_version > release.version
JOIN node_position AS parent ON parent.version_id = release.id
    AND parent.item_id = record.parent_id;

CREATE VIEW concept AS
SELECT release.release_id AS source_release_id, position.ordinal AS node_ordinal,
       item.lookup_code
FROM release_version AS release
JOIN node_position AS position ON position.version_id = release.id
JOIN terminology_item AS item ON item.id = position.item_id AND item.line = release.line
WHERE item.lookup_code IS NOT NULL;

CREATE VIEW concept_description AS
SELECT release.release_id AS source_release_id, position.ordinal AS node_ordinal,
       record.language, record.description_type, record.source_text, record.normalized_text
FROM release_version AS release
CROSS JOIN node_position AS position ON position.version_id = release.id
CROSS JOIN description_record AS record ON record.item_id = position.item_id
    AND record.from_version <= release.version AND record.to_version > release.version;

CREATE VIEW terminology_record AS
WITH record(fact, item_id, detail, value, from_version, to_version) AS (
    SELECT 'node', item_id, '',
           json_array(kind, source_code, source_text), from_version, to_version
    FROM node_record
    UNION ALL
    SELECT 'attribute', item_id, name,
           json_array(source_order, source_text), from_version, to_version
    FROM attribute_record
    UNION ALL
    SELECT 'relation', child_id, relation_type || ':' || parent_id,
           json_array(relation_type), from_version, to_version
    FROM relation_record
    UNION ALL
    SELECT 'description', item_id, language || ':' || description_type,
           json_array(source_text), from_version, to_version
    FROM description_record
)
SELECT record.fact, record.item_id, item.lookup_code, record.detail, record.value,
       record.from_version, record.to_version,
       introduced.id AS introduced_by, introduced.source_created_at AS published_at,
       introduced.fetched_at, introduced.valid_from,
       ended.id AS ended_by, ended.valid_from AS valid_to
FROM record
CROSS JOIN terminology_item AS item ON item.id = record.item_id
CROSS JOIN release_version AS opening
    ON opening.line = item.line AND opening.version = record.from_version
CROSS JOIN source_release AS introduced ON introduced.id = opening.release_id
LEFT JOIN release_version AS closing
    ON closing.line = item.line AND closing.version = record.to_version
LEFT JOIN source_release AS ended ON ended.id = closing.release_id;

CREATE VIEW terminology_change AS
SELECT introduced_by AS release_id, fact, item_id, lookup_code, detail, value,
       CASE WHEN EXISTS (
           SELECT 1 FROM terminology_record AS earlier
           WHERE earlier.fact = record.fact AND earlier.item_id = record.item_id
             AND earlier.detail = record.detail
             AND earlier.to_version = record.from_version
       ) THEN 'changed' ELSE 'introduced' END AS change
FROM terminology_record AS record
UNION ALL
SELECT ended_by, fact, item_id, lookup_code, detail, value, 'ended'
FROM terminology_record AS record
WHERE ended_by IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM terminology_record AS later
    WHERE later.fact = record.fact AND later.item_id = record.item_id
      AND later.detail = record.detail AND later.from_version = record.to_version
);

CREATE TABLE characteristics_code (
    release_id TEXT NOT NULL,
    catalog TEXT NOT NULL,
    system TEXT NOT NULL CHECK (system IN ('icd9-pl', 'icd10-pl')),
    code TEXT NOT NULL,
    reference_release_id TEXT NOT NULL REFERENCES source_release(id),
    reference_node INTEGER,
    correspondence TEXT NOT NULL CHECK (correspondence IN ('matched', 'not_in_reference')),
    CHECK ((reference_node IS NOT NULL) = (correspondence = 'matched')),
    PRIMARY KEY (release_id, catalog, system, code),
    FOREIGN KEY (release_id, catalog) REFERENCES characteristics_sheet(release_id, catalog)
) STRICT;
CREATE TABLE characteristics_code_evidence (
    release_id TEXT NOT NULL,
    catalog TEXT NOT NULL,
    system TEXT NOT NULL,
    code TEXT NOT NULL,
    row INTEGER NOT NULL,
    PRIMARY KEY (release_id, catalog, system, code, row),
    FOREIGN KEY (release_id, catalog, system, code) REFERENCES characteristics_code(release_id, catalog, system, code),
    FOREIGN KEY (release_id, catalog, row) REFERENCES characteristics_evidence(release_id, catalog, row)
) STRICT;
CREATE TABLE directional_member (
    release_id TEXT NOT NULL,
    catalog TEXT NOT NULL,
    list_id INTEGER NOT NULL,
    row INTEGER NOT NULL,
    system TEXT NOT NULL,
    code TEXT NOT NULL,
    marks_json TEXT NOT NULL CHECK (json_valid(marks_json) AND length(marks_json) <= 1024),
    PRIMARY KEY (release_id, catalog, row),
    FOREIGN KEY (release_id, catalog, list_id) REFERENCES directional_list(release_id, catalog, id),
    FOREIGN KEY (release_id, catalog, system, code) REFERENCES characteristics_code(release_id, catalog, system, code),
    FOREIGN KEY (release_id, catalog, row) REFERENCES characteristics_evidence(release_id, catalog, row)
) STRICT;
CREATE INDEX directional_member_code ON directional_member(release_id, catalog, system, code, list_id, row);
CREATE INDEX directional_member_list ON directional_member(release_id, catalog, list_id, row);

CREATE TABLE search_document_record (
    id INTEGER PRIMARY KEY,
    line INTEGER NOT NULL,
    item_id INTEGER NOT NULL REFERENCES terminology_item(id),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    language TEXT NOT NULL,
    description_type TEXT NOT NULL CHECK (description_type IN ('preferred', 'alternate', 'translation', 'context')),
    attribute_name TEXT CHECK (attribute_name IS NULL OR description_type = 'context'),
    normalized_text TEXT NOT NULL CHECK (length(normalized_text) > 0),
    token_text TEXT NOT NULL,
    folded_text TEXT NOT NULL
) STRICT;
CREATE INDEX search_document_record_exact ON search_document_record (
    line, language, from_version, to_version, normalized_text
);
CREATE INDEX search_document_record_item ON search_document_record (item_id);

CREATE TABLE search_life (
    line INTEGER NOT NULL,
    language TEXT NOT NULL,
    from_version INTEGER NOT NULL,
    to_version INTEGER NOT NULL,
    PRIMARY KEY (line, language, from_version, to_version)
) STRICT, WITHOUT ROWID;

CREATE TABLE search_owner_item (
    item_id INTEGER NOT NULL REFERENCES terminology_item(id),
    owner_id INTEGER NOT NULL REFERENCES terminology_item(id),
    PRIMARY KEY (item_id, owner_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE search_word_record (
    id INTEGER PRIMARY KEY,
    line INTEGER NOT NULL,
    language TEXT NOT NULL,
    word TEXT NOT NULL CHECK (length(word) BETWEEN 1 AND 64),
    characters INTEGER NOT NULL CHECK (characters = length(word)),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    covered_to INTEGER NOT NULL,
    UNIQUE (line, language, word, from_version, to_version)
) STRICT;
CREATE INDEX search_word_record_length ON search_word_record (
    line, language, from_version, to_version, characters, word, covered_to
);

CREATE TABLE search_token_record (
    word_id INTEGER NOT NULL REFERENCES search_word_record(id),
    document_id INTEGER NOT NULL REFERENCES search_document_record(id),
    PRIMARY KEY (word_id, document_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE search_lemma_record (
    line INTEGER NOT NULL,
    language TEXT NOT NULL,
    lemma TEXT NOT NULL CHECK (length(lemma) BETWEEN 1 AND 64),
    from_version INTEGER NOT NULL,
    to_version INTEGER NOT NULL,
    word_id INTEGER NOT NULL REFERENCES search_word_record(id),
    PRIMARY KEY (line, language, lemma, from_version, to_version, word_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE search_folded_record (
    line INTEGER NOT NULL,
    language TEXT NOT NULL,
    from_version INTEGER NOT NULL,
    to_version INTEGER NOT NULL,
    folded TEXT NOT NULL CHECK (length(folded) BETWEEN 1 AND 64),
    word_id INTEGER NOT NULL REFERENCES search_word_record(id),
    PRIMARY KEY (line, language, from_version, to_version, folded, word_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX search_folded_record_form ON search_folded_record (
    line, language, folded, from_version, to_version, word_id
);

CREATE VIRTUAL TABLE search_document_fts USING fts5(
    token_text, content='search_document_record', content_rowid='id',
    tokenize='unicode61 remove_diacritics 0', prefix='3 4'
);

CREATE VIEW search_document AS
SELECT document.id, release.release_id AS source_release_id, position.ordinal AS node_ordinal,
       document.language, document.description_type, document.attribute_name,
       document.normalized_text, document.token_text, document.folded_text
FROM release_version AS release
JOIN search_life AS life ON life.line = release.line
    AND life.from_version <= release.version AND life.to_version > release.version
JOIN search_document_record AS document
    ON document.line = life.line AND document.language = life.language
    AND document.from_version = life.from_version AND document.to_version = life.to_version
JOIN node_position AS position ON position.version_id = release.id
    AND position.item_id = document.item_id;

-- Why: a coded line is its own owner, so only the uncoded lines below one are stored.
CREATE VIEW search_owner AS
SELECT release.release_id AS source_release_id, document.id AS document_id,
       position.ordinal AS concept_ordinal
FROM release_version AS release
JOIN search_document_record AS document ON document.line = release.line
    AND document.from_version <= release.version AND document.to_version > release.version
JOIN terminology_item AS item ON item.id = document.item_id
LEFT JOIN search_owner_item AS owner ON owner.item_id = document.item_id
JOIN node_position AS position ON position.version_id = release.id
    AND position.item_id = coalesce(owner.owner_id, iif(item.lookup_code IS NULL, NULL, item.id));

CREATE VIEW search_word AS
SELECT release.release_id AS source_release_id, word.language, word.word, word.characters
FROM release_version AS release
JOIN search_word_record AS word ON word.line = release.line
    AND word.from_version <= release.version AND word.to_version > release.version
    AND word.covered_to <= release.version;

CREATE VIEW search_token AS
SELECT release.release_id AS source_release_id, word.language, word.word, token.document_id
FROM release_version AS release
JOIN search_word_record AS word ON word.line = release.line
    AND word.from_version <= release.version AND word.to_version > release.version
JOIN search_token_record AS token ON token.word_id = word.id;

CREATE VIEW search_word_lemma AS
SELECT release.release_id AS source_release_id, form.language, form.lemma, word.word
FROM release_version AS release
JOIN search_lemma_record AS form ON form.line = release.line
    AND form.from_version <= release.version AND form.to_version > release.version
JOIN search_word_record AS word ON word.id = form.word_id
    AND word.covered_to <= release.version;

CREATE VIEW search_word_folded AS
SELECT release.release_id AS source_release_id, form.language, form.folded, word.word
FROM release_version AS release
JOIN search_folded_record AS form ON form.line = release.line
    AND form.from_version <= release.version AND form.to_version > release.version
JOIN search_word_record AS word ON word.id = form.word_id
    AND word.covered_to <= release.version;

INSERT INTO schema_migration SELECT version, sha256 FROM previous_schema_migration;
DROP TABLE previous_schema_migration;
