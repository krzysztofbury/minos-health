CREATE TEMP TABLE reference_node (
    source_release_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal > 0),
    source_code TEXT NOT NULL,
    source_text TEXT NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (source_release_id, ordinal)
) STRICT, WITHOUT ROWID;
CREATE TEMP TABLE reference_node_attribute (
    source_release_id TEXT NOT NULL,
    node_ordinal INTEGER NOT NULL,
    source_order INTEGER NOT NULL,
    name TEXT NOT NULL,
    source_text TEXT NOT NULL,
    PRIMARY KEY (source_release_id, node_ordinal, name),
    UNIQUE (source_release_id, node_ordinal, source_order)
) STRICT, WITHOUT ROWID;
CREATE TEMP TABLE reference_relation (
    source_release_id TEXT NOT NULL,
    parent_ordinal INTEGER NOT NULL,
    child_ordinal INTEGER NOT NULL,
    relation_type TEXT NOT NULL,
    PRIMARY KEY (source_release_id, child_ordinal, parent_ordinal, relation_type),
    FOREIGN KEY (source_release_id, parent_ordinal)
        REFERENCES reference_node(source_release_id, ordinal) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (source_release_id, child_ordinal)
        REFERENCES reference_node(source_release_id, ordinal) DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
CREATE TEMP TABLE concept (
    source_release_id TEXT NOT NULL,
    node_ordinal INTEGER NOT NULL,
    lookup_code TEXT NOT NULL,
    PRIMARY KEY (source_release_id, node_ordinal),
    UNIQUE (source_release_id, lookup_code)
) STRICT, WITHOUT ROWID;
CREATE TEMP TABLE concept_description (
    source_release_id TEXT NOT NULL,
    node_ordinal INTEGER NOT NULL,
    language TEXT NOT NULL,
    description_type TEXT NOT NULL,
    source_text TEXT NOT NULL,
    normalized_text TEXT NOT NULL,
    PRIMARY KEY (source_release_id, node_ordinal, language, description_type)
) STRICT, WITHOUT ROWID;
CREATE TEMP TABLE staged_identity (
    ordinal INTEGER PRIMARY KEY,
    identity BLOB NOT NULL UNIQUE,
    lookup_code TEXT
) STRICT;
