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
DROP TABLE search_jgp_count;
DROP TABLE search_jgp_member;
DROP TABLE group_condition;
DROP TABLE condition_selector;
DROP TABLE characteristics_code_evidence;
DROP TABLE directional_member;
DROP TABLE characteristics_code;
DROP TABLE directional_list;
DROP TABLE characteristics_catalog_row;
DROP TABLE characteristics_group_catalog;
DROP TABLE characteristics_group;
DROP TABLE characteristics_evidence;
DROP TABLE characteristics_sheet;
DROP TABLE group_scope;
DROP TABLE group_base_value;
DROP TABLE group_definition;
DROP TABLE catalog_scope;
DROP TABLE catalog_sheet;
DROP TABLE modifier_group;
DROP TABLE modifier_period;
DROP TABLE tariff_modifier;
DROP TABLE concept_description;
DROP TABLE concept;
DROP TABLE reference_relation;
DROP TABLE reference_node_attribute;
DROP TABLE reference_node;
DROP TABLE jgp_section_statistic;
DROP TABLE jgp_group_statistic;
DROP TABLE jgp_statistics_report;
DROP TABLE icd11_map_row;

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
    source_text TEXT CHECK (length(trim(source_text)) > 0),
    CHECK ((source_text IS NOT NULL) = (description_type = 'alternate')),
    PRIMARY KEY (item_id, language, description_type, from_version)
) STRICT, WITHOUT ROWID;

-- Why: a preferred name is the text of its line and a translation is its EN attribute, so neither is stored again.
CREATE VIEW description_text AS
SELECT record.item_id, record.language, record.description_type, record.from_version,
       record.to_version,
       coalesce(record.source_text, CASE record.description_type
         WHEN 'preferred' THEN (
           SELECT line.source_text FROM node_record AS line
           WHERE line.item_id = record.item_id AND line.from_version <= record.from_version
             AND line.to_version > record.from_version)
         WHEN 'translation' THEN (
           SELECT attribute.source_text FROM attribute_record AS attribute
           WHERE attribute.item_id = record.item_id AND attribute.name = 'EN'
             AND attribute.from_version <= record.from_version
             AND attribute.to_version > record.from_version)
       END) AS source_text
FROM description_record AS record;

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
       record.language, record.description_type, record.source_text,
       (SELECT document.normalized_text FROM search_document_record AS document
        WHERE document.item_id = record.item_id AND document.language = record.language
          AND document.description_type = record.description_type
          AND document.from_version = record.from_version) AS normalized_text
FROM release_version AS release
CROSS JOIN node_position AS position ON position.version_id = release.id
CROSS JOIN description_text AS record ON record.item_id = position.item_id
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
    FROM description_text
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

CREATE TABLE catalog_sheet (
    id INTEGER PRIMARY KEY,
    release_id TEXT NOT NULL REFERENCES catalog_release(id),
    catalog TEXT NOT NULL CHECK (catalog IN ('1a', '1ae')),
    layout TEXT NOT NULL,
    worksheet TEXT NOT NULL,
    title TEXT NOT NULL,
    UNIQUE (release_id, catalog)
) STRICT;

CREATE TABLE catalog_scope_record (
    sheet_id INTEGER NOT NULL REFERENCES catalog_sheet(id),
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 200),
    source_column TEXT NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (sheet_id, position)
) STRICT, WITHOUT ROWID;

CREATE TABLE group_definition_record (
    sheet_id INTEGER NOT NULL REFERENCES catalog_sheet(id),
    source_row INTEGER NOT NULL CHECK (source_row BETWEEN 6 AND 20000),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    code TEXT NOT NULL,
    product_code TEXT NOT NULL,
    name TEXT NOT NULL,
    procedural INTEGER NOT NULL CHECK (procedural IN (0, 1)),
    chapter TEXT NOT NULL,
    chapter_position INTEGER NOT NULL CHECK (chapter_position BETWEEN 1 AND 200),
    notes TEXT,
    service_from TEXT NOT NULL CHECK (service_from = date(service_from)),
    service_to TEXT CHECK (
        service_to IS NULL OR (service_to = date(service_to) AND service_to >= service_from)
    ),
    applicability_evidence TEXT NOT NULL,
    PRIMARY KEY (sheet_id, source_row)
) STRICT, WITHOUT ROWID;
CREATE INDEX group_definition_record_code ON group_definition_record (sheet_id, code);

CREATE TABLE group_base_value_record (
    sheet_id INTEGER NOT NULL,
    source_row INTEGER NOT NULL,
    measure TEXT NOT NULL,
    unit TEXT NOT NULL CHECK (unit IN ('points_hundredths', 'days')),
    amount INTEGER NOT NULL CHECK (amount > 0),
    source_column TEXT NOT NULL,
    CHECK (
        (unit = 'days')
        = (measure IN ('financed_stay', 'financed_stay_excluding_day_stay'))
    ),
    PRIMARY KEY (sheet_id, source_row, measure),
    FOREIGN KEY (sheet_id, source_row) REFERENCES group_definition_record(sheet_id, source_row)
) STRICT, WITHOUT ROWID;

CREATE TABLE group_scope_record (
    sheet_id INTEGER NOT NULL,
    source_row INTEGER NOT NULL,
    position INTEGER NOT NULL,
    marker INTEGER NOT NULL CHECK (marker IN (1, 2, 3)),
    PRIMARY KEY (sheet_id, source_row, position),
    FOREIGN KEY (sheet_id, source_row) REFERENCES group_definition_record(sheet_id, source_row),
    FOREIGN KEY (sheet_id, position) REFERENCES catalog_scope_record(sheet_id, position)
) STRICT, WITHOUT ROWID;

CREATE VIEW catalog_scope AS
SELECT sheet.release_id, sheet.catalog, record.position, record.source_column, record.label
FROM catalog_sheet AS sheet
CROSS JOIN catalog_scope_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW group_definition AS
SELECT sheet.release_id, sheet.catalog, record.source_row, record.ordinal, record.code,
       record.product_code, record.name, record.procedural, record.chapter,
       record.chapter_position, record.notes, record.service_from, record.service_to,
       record.applicability_evidence
FROM catalog_sheet AS sheet
CROSS JOIN group_definition_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW group_base_value AS
SELECT sheet.release_id, sheet.catalog, record.source_row, record.measure, record.unit,
       record.amount, record.source_column
FROM catalog_sheet AS sheet
CROSS JOIN group_base_value_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW group_scope AS
SELECT sheet.release_id, sheet.catalog, record.source_row, record.position, record.marker
FROM catalog_sheet AS sheet
CROSS JOIN group_scope_record AS record ON record.sheet_id = sheet.id;

CREATE TABLE modifier_number (
    id INTEGER PRIMARY KEY,
    release_id TEXT NOT NULL UNIQUE REFERENCES modifier_release(id)
) STRICT;

CREATE TABLE tariff_modifier_record (
    release_number INTEGER NOT NULL REFERENCES modifier_number(id),
    source_order INTEGER NOT NULL CHECK (source_order BETWEEN 1 AND 10000),
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 80),
    description TEXT NOT NULL CHECK (length(description) BETWEEN 1 AND 8192),
    status TEXT NOT NULL CHECK (status IN ('A', 'N')),
    PRIMARY KEY (release_number, source_order)
) STRICT, WITHOUT ROWID;

CREATE TABLE modifier_period_record (
    release_number INTEGER NOT NULL,
    modifier_order INTEGER NOT NULL,
    source_order INTEGER NOT NULL CHECK (source_order BETWEEN 1 AND 24),
    month_from INTEGER NOT NULL CHECK (month_from BETWEEN 1 AND 12),
    month_to INTEGER NOT NULL CHECK (month_to BETWEEN month_from AND 12),
    coefficient_text TEXT NOT NULL,
    coefficient_millionths INTEGER NOT NULL CHECK (coefficient_millionths BETWEEN 0 AND 999999999),
    PRIMARY KEY (release_number, modifier_order, source_order),
    FOREIGN KEY (release_number, modifier_order)
        REFERENCES tariff_modifier_record(release_number, source_order)
) STRICT, WITHOUT ROWID;

CREATE TABLE modifier_group_record (
    release_number INTEGER NOT NULL,
    modifier_order INTEGER NOT NULL,
    period_order INTEGER NOT NULL,
    source_order INTEGER NOT NULL CHECK (source_order BETWEEN 1 AND 2000),
    code TEXT NOT NULL,
    PRIMARY KEY (release_number, modifier_order, period_order, source_order),
    FOREIGN KEY (release_number, modifier_order, period_order)
        REFERENCES modifier_period_record(release_number, modifier_order, source_order)
) STRICT, WITHOUT ROWID;

CREATE VIEW tariff_modifier AS
SELECT number.release_id, record.source_order, record.symbol, record.description, record.status
FROM modifier_number AS number
CROSS JOIN tariff_modifier_record AS record ON record.release_number = number.id;

CREATE VIEW modifier_period AS
SELECT number.release_id, record.modifier_order, record.source_order, record.month_from,
       record.month_to, record.coefficient_text, record.coefficient_millionths
FROM modifier_number AS number
CROSS JOIN modifier_period_record AS record ON record.release_number = number.id;

CREATE VIEW modifier_group AS
SELECT number.release_id, record.modifier_order, record.period_order, record.source_order,
       record.code
FROM modifier_number AS number
CROSS JOIN modifier_group_record AS record ON record.release_number = number.id;

CREATE TABLE characteristics_sheet (
    id INTEGER PRIMARY KEY,
    release_id TEXT NOT NULL REFERENCES characteristics_release(id),
    catalog TEXT NOT NULL CHECK (catalog IN ('1a', '1ae')),
    line INTEGER NOT NULL CHECK (line = iif(catalog = '1a', 1, 2)),
    version INTEGER NOT NULL CHECK (version BETWEEN 1 AND 999999),
    worksheet TEXT NOT NULL,
    UNIQUE (release_id, catalog),
    UNIQUE (line, version)
) STRICT;

CREATE TABLE evidence_text (
    id INTEGER PRIMARY KEY,
    source_text TEXT NOT NULL CHECK (length(source_text) <= 8192)
) STRICT;

CREATE TABLE evidence_record (
    sheet_id INTEGER NOT NULL REFERENCES characteristics_sheet(id),
    row INTEGER NOT NULL CHECK (row BETWEEN 1 AND 50000),
    section TEXT,
    context TEXT,
    text_id INTEGER NOT NULL REFERENCES evidence_text(id),
    category TEXT NOT NULL CHECK (category IN ('section', 'title', 'list_heading', 'marker', 'member', 'unbound_member', 'label', 'connector')),
    PRIMARY KEY (sheet_id, row)
) STRICT, WITHOUT ROWID;
CREATE INDEX evidence_record_context ON evidence_record (sheet_id, context, category, row)
    WHERE category <> 'member';

CREATE TABLE characteristics_group_record (
    sheet_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    title_row INTEGER NOT NULL,
    roots_json TEXT NOT NULL CHECK (json_valid(roots_json) AND length(roots_json) <= 65536),
    PRIMARY KEY (sheet_id, code),
    FOREIGN KEY (sheet_id, title_row) REFERENCES evidence_record(sheet_id, row)
) STRICT, WITHOUT ROWID;

CREATE TABLE group_catalog_record (
    sheet_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    correspondence TEXT NOT NULL CHECK (correspondence IN ('matched', 'not_in_catalog', 'catalog_unbound')),
    PRIMARY KEY (sheet_id, code),
    FOREIGN KEY (sheet_id, code) REFERENCES characteristics_group_record(sheet_id, code)
) STRICT, WITHOUT ROWID;

CREATE TABLE catalog_row_record (
    sheet_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    source_row INTEGER NOT NULL,
    PRIMARY KEY (sheet_id, code, source_row),
    FOREIGN KEY (sheet_id, code) REFERENCES group_catalog_record(sheet_id, code)
) STRICT, WITHOUT ROWID;

-- Why: a list keeps its codes by their distance from its marker, so equal lists of different acts are one content.
CREATE TABLE list_content (
    content_id INTEGER NOT NULL CHECK (content_id >= 1),
    distance INTEGER NOT NULL CHECK (distance >= 1),
    code TEXT NOT NULL,
    marks_json TEXT NOT NULL CHECK (json_valid(marks_json) AND length(marks_json) <= 1024),
    PRIMARY KEY (content_id, distance)
) STRICT, WITHOUT ROWID;
CREATE INDEX list_content_code ON list_content (code, content_id, distance);

CREATE TABLE directional_list_record (
    sheet_id INTEGER NOT NULL,
    id INTEGER NOT NULL CHECK (id BETWEEN 1 AND 3000),
    label TEXT NOT NULL,
    system TEXT NOT NULL CHECK (system IN ('icd9-pl', 'icd10-pl')),
    context TEXT NOT NULL,
    marker_row INTEGER NOT NULL,
    naming_rows_json TEXT NOT NULL CHECK (json_valid(naming_rows_json) AND length(naming_rows_json) <= 65536),
    content_id INTEGER NOT NULL,
    PRIMARY KEY (sheet_id, id),
    FOREIGN KEY (sheet_id, marker_row) REFERENCES evidence_record(sheet_id, row)
) STRICT, WITHOUT ROWID;
CREATE INDEX directional_list_record_content ON directional_list_record (sheet_id, content_id, id);

CREATE TABLE characteristics_code_record (
    sheet_id INTEGER NOT NULL REFERENCES characteristics_sheet(id),
    system TEXT NOT NULL CHECK (system IN ('icd9-pl', 'icd10-pl')),
    code TEXT NOT NULL,
    reference_node INTEGER,
    PRIMARY KEY (sheet_id, system, code)
) STRICT, WITHOUT ROWID;

CREATE TABLE selector_code_record (
    sheet_id INTEGER NOT NULL,
    system TEXT NOT NULL,
    code TEXT NOT NULL,
    row INTEGER NOT NULL,
    PRIMARY KEY (sheet_id, system, code, row),
    FOREIGN KEY (sheet_id, system, code) REFERENCES characteristics_code_record(sheet_id, system, code),
    FOREIGN KEY (sheet_id, row) REFERENCES evidence_record(sheet_id, row)
) STRICT, WITHOUT ROWID;

CREATE TABLE condition_selector_record (
    sheet_id INTEGER NOT NULL REFERENCES characteristics_sheet(id),
    id INTEGER NOT NULL CHECK (id BETWEEN 1 AND 20000),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 65536),
    PRIMARY KEY (sheet_id, id)
) STRICT, WITHOUT ROWID;

CREATE TABLE group_condition_record (
    sheet_id INTEGER NOT NULL,
    id INTEGER NOT NULL CHECK (id BETWEEN 1 AND 20000),
    source_order INTEGER NOT NULL CHECK (source_order BETWEEN 1 AND 20000),
    group_code TEXT NOT NULL,
    kind TEXT CHECK (kind IS NULL OR kind IN ('procedure_presence', 'procedure_count', 'procedure_all_members', 'procedure_list_coverage', 'procedure_date_relation', 'procedure_laterality', 'procedure_duration', 'diagnosis_presence', 'diagnosis_count', 'patient_age', 'episode_duration', 'ward_duration', 'discharge_mode', 'clinical_measure', 'program_membership', 'external_disease_code', 'all', 'any', 'not', 'when')),
    interpretation_status TEXT NOT NULL CHECK (interpretation_status IN ('proposed', 'unsupported')),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND length(payload_json) <= 65536),
    PRIMARY KEY (sheet_id, id),
    UNIQUE (sheet_id, source_order),
    CHECK (kind IS NOT NULL OR interpretation_status = 'unsupported'),
    FOREIGN KEY (sheet_id, group_code) REFERENCES characteristics_group_record(sheet_id, code)
) STRICT, WITHOUT ROWID;
CREATE INDEX group_condition_record_group ON group_condition_record (sheet_id, group_code, source_order);

CREATE VIEW characteristics_evidence AS
SELECT sheet.release_id, sheet.catalog, record.row, record.section, record.context,
       text.source_text, record.category
FROM characteristics_sheet AS sheet
CROSS JOIN evidence_record AS record ON record.sheet_id = sheet.id
CROSS JOIN evidence_text AS text ON text.id = record.text_id;

CREATE VIEW characteristics_group AS
SELECT sheet.release_id, sheet.catalog, record.code, record.title_row, record.roots_json
FROM characteristics_sheet AS sheet
CROSS JOIN characteristics_group_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW directional_list AS
SELECT sheet.release_id, sheet.catalog, record.id, record.label, record.system,
       record.context, record.marker_row, record.naming_rows_json
FROM characteristics_sheet AS sheet
CROSS JOIN directional_list_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW characteristics_group_catalog AS
SELECT sheet.release_id, sheet.catalog, record.code, release.catalog_release_id,
       record.correspondence
FROM characteristics_sheet AS sheet
CROSS JOIN group_catalog_record AS record ON record.sheet_id = sheet.id
CROSS JOIN characteristics_release AS release ON release.id = sheet.release_id;

CREATE VIEW characteristics_catalog_row AS
SELECT sheet.release_id, sheet.catalog, record.code, release.catalog_release_id,
       record.source_row
FROM characteristics_sheet AS sheet
CROSS JOIN catalog_row_record AS record ON record.sheet_id = sheet.id
CROSS JOIN characteristics_release AS release ON release.id = sheet.release_id;

CREATE VIEW characteristics_code AS
SELECT sheet.release_id, sheet.catalog, record.system, record.code,
       iif(record.system = 'icd9-pl', release.icd9_release_id, release.icd10_release_id)
           AS reference_release_id,
       record.reference_node,
       iif(record.reference_node IS NULL, 'not_in_reference', 'matched') AS correspondence
FROM characteristics_sheet AS sheet
CROSS JOIN characteristics_release AS release ON release.id = sheet.release_id
CROSS JOIN characteristics_code_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW directional_member AS
SELECT sheet.release_id, sheet.catalog, list.id AS list_id,
       list.marker_row + content.distance AS row, list.system, content.code, content.marks_json
FROM characteristics_sheet AS sheet
JOIN directional_list_record AS list ON list.sheet_id = sheet.id
JOIN list_content AS content ON content.content_id = list.content_id;

CREATE VIEW characteristics_code_evidence AS
SELECT sheet.release_id, sheet.catalog, list.system, content.code,
       list.marker_row + content.distance AS row
FROM characteristics_sheet AS sheet
CROSS JOIN directional_list_record AS list ON list.sheet_id = sheet.id
CROSS JOIN list_content AS content ON content.content_id = list.content_id
UNION ALL
SELECT sheet.release_id, sheet.catalog, record.system, record.code, record.row
FROM characteristics_sheet AS sheet
CROSS JOIN selector_code_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW condition_selector AS
SELECT sheet.release_id, sheet.catalog, record.id, record.payload_json
FROM characteristics_sheet AS sheet
CROSS JOIN condition_selector_record AS record ON record.sheet_id = sheet.id;

CREATE VIEW group_condition AS
SELECT sheet.release_id, sheet.catalog, record.id, record.source_order, record.group_code,
       record.kind, record.interpretation_status, record.payload_json
FROM characteristics_sheet AS sheet
CROSS JOIN group_condition_record AS record ON record.sheet_id = sheet.id;

CREATE TABLE jgp_member_record (
    line INTEGER NOT NULL CHECK (line IN (1, 2)),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    procedure INTEGER NOT NULL CHECK (procedure IN (0, 1)),
    code TEXT NOT NULL,
    group_code TEXT NOT NULL,
    PRIMARY KEY (line, from_version, to_version, procedure, code, group_code)
) STRICT, WITHOUT ROWID;

CREATE TABLE group_procedure_set (
    set_id INTEGER NOT NULL CHECK (set_id >= 1),
    code TEXT NOT NULL,
    PRIMARY KEY (set_id, code)
) STRICT, WITHOUT ROWID;

CREATE TABLE group_procedure_record (
    sheet_id INTEGER NOT NULL,
    group_code TEXT NOT NULL,
    set_id INTEGER NOT NULL,
    PRIMARY KEY (sheet_id, group_code),
    FOREIGN KEY (sheet_id, group_code) REFERENCES characteristics_group_record(sheet_id, code)
) STRICT, WITHOUT ROWID;

CREATE TABLE jgp_count_record (
    line INTEGER NOT NULL CHECK (line IN (1, 2)),
    from_version INTEGER NOT NULL CHECK (from_version >= 1),
    to_version INTEGER NOT NULL CHECK (to_version > from_version AND to_version <= 1000000),
    procedure INTEGER NOT NULL CHECK (procedure IN (0, 1)),
    code TEXT NOT NULL,
    group_count INTEGER NOT NULL CHECK (group_count BETWEEN 1 AND 2000),
    PRIMARY KEY (line, from_version, to_version, procedure, code)
) STRICT, WITHOUT ROWID;

CREATE TABLE jgp_life (
    line INTEGER NOT NULL,
    from_version INTEGER NOT NULL,
    to_version INTEGER NOT NULL,
    PRIMARY KEY (line, from_version, to_version)
) STRICT, WITHOUT ROWID;

-- Why: the plus keeps SQLite on the whole key, instead of the bounds it infers from the life.
CREATE VIEW search_jgp_member AS
SELECT sheet.release_id, sheet.catalog,
       iif(record.procedure = 1, 'icd9-pl', 'icd10-pl') AS system, record.code, record.group_code
FROM characteristics_sheet AS sheet
CROSS JOIN jgp_life AS life ON life.line = sheet.line
    AND life.from_version <= sheet.version AND life.to_version > sheet.version
CROSS JOIN jgp_member_record AS record ON record.line = +life.line
    AND record.from_version = +life.from_version AND record.to_version = +life.to_version;

CREATE VIEW search_jgp_count AS
SELECT sheet.release_id, sheet.catalog,
       iif(record.procedure = 1, 'icd9-pl', 'icd10-pl') AS system, record.code, record.group_count
FROM characteristics_sheet AS sheet
CROSS JOIN jgp_life AS life ON life.line = sheet.line
    AND life.from_version <= sheet.version AND life.to_version > sheet.version
CROSS JOIN jgp_count_record AS record ON record.line = +life.line
    AND record.from_version = +life.from_version AND record.to_version = +life.to_version;

CREATE VIEW jgp_membership AS
SELECT opening.catalog, iif(record.procedure = 1, 'icd9-pl', 'icd10-pl') AS system,
       record.code, record.group_code,
       introduced.id AS introduced_by, introduced.published_on, introduced.recorded_at,
       introduced.valid_from,
       ended.id AS ended_by, ended.published_on AS ended_on, ended.valid_from AS valid_to
FROM jgp_member_record AS record
CROSS JOIN characteristics_sheet AS opening
    ON opening.line = record.line AND opening.version = record.from_version
CROSS JOIN characteristics_release AS introduced ON introduced.id = opening.release_id
LEFT JOIN characteristics_sheet AS closing
    ON closing.line = record.line AND closing.version = record.to_version
LEFT JOIN characteristics_release AS ended ON ended.id = closing.release_id;

CREATE VIEW jgp_change AS
WITH shown(sheet_id, fact, subject, value) AS MATERIALIZED (
    SELECT DISTINCT record.sheet_id, 'group', record.context,
           json_group_array(text.source_text) OVER (
               PARTITION BY record.sheet_id, record.context ORDER BY record.row
               ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
    FROM characteristics_group_record AS grouped
    CROSS JOIN evidence_record AS record
        ON record.sheet_id = grouped.sheet_id AND record.context = grouped.code
       AND record.category IN ('title', 'label', 'connector', 'unbound_member')
       AND record.category <> 'member'
    CROSS JOIN evidence_text AS text ON text.id = record.text_id
    UNION ALL
    SELECT list.sheet_id, 'list',
           json_array(list.system, list.context, list.label, row_number() OVER (
               PARTITION BY list.sheet_id, list.system, list.context, list.label
               ORDER BY list.id)),
           (SELECT json_group_array(iif(marks_json = '[]', code, code || ' ' || marks_json))
            FROM (SELECT code, marks_json FROM list_content
                  WHERE content_id = list.content_id ORDER BY distance))
    FROM directional_list_record AS list
)
SELECT sheet.release_id, sheet.catalog, present.fact, present.subject, present.value,
       iif(earlier.value IS NULL, 'introduced', 'changed') AS change
FROM characteristics_sheet AS sheet
JOIN shown AS present ON present.sheet_id = sheet.id
LEFT JOIN characteristics_sheet AS previous
    ON previous.line = sheet.line AND previous.version = sheet.version - 1
LEFT JOIN shown AS earlier ON earlier.sheet_id = previous.id
    AND earlier.fact = present.fact AND earlier.subject = present.subject
WHERE earlier.value IS NOT present.value
UNION ALL
SELECT sheet.release_id, sheet.catalog, earlier.fact, earlier.subject, earlier.value, 'ended'
FROM characteristics_sheet AS sheet
JOIN characteristics_sheet AS previous
    ON previous.line = sheet.line AND previous.version = sheet.version - 1
JOIN shown AS earlier ON earlier.sheet_id = previous.id
WHERE NOT EXISTS (
    SELECT 1 FROM shown AS present WHERE present.sheet_id = sheet.id
      AND present.fact = earlier.fact AND present.subject = earlier.subject)
UNION ALL
SELECT introduced_by, catalog, 'membership', json_array(system, code, group_code), NULL, 'introduced'
FROM jgp_membership
UNION ALL
SELECT ended_by, catalog, 'membership', json_array(system, code, group_code), NULL, 'ended'
FROM jgp_membership WHERE ended_by IS NOT NULL;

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
    folded_text TEXT CHECK (folded_text <> normalized_text)
) STRICT;
CREATE INDEX search_document_record_exact ON search_document_record (
    line, language, from_version, to_version, normalized_text
);
CREATE INDEX search_document_record_item ON search_document_record (item_id, from_version);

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

CREATE VIEW search_document_words AS
SELECT token.document_id, group_concat(word.word, ' ' ORDER BY word.word) AS token_text
FROM search_token_record AS token
CROSS JOIN search_word_record AS word ON word.id = token.word_id
GROUP BY token.document_id;

CREATE VIRTUAL TABLE search_document_fts USING fts5(
    token_text, content='search_document_words', content_rowid='document_id',
    tokenize='unicode61 remove_diacritics 0', prefix='3 4', columnsize=0
);

CREATE VIEW search_document AS
SELECT document.id, release.release_id AS source_release_id, position.ordinal AS node_ordinal,
       document.language, document.description_type, document.attribute_name,
       document.normalized_text,
       coalesce(document.folded_text, document.normalized_text) AS folded_text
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

CREATE TABLE jgp_statistics_report (
    id INTEGER PRIMARY KEY,
    release_id TEXT NOT NULL REFERENCES jgp_statistics_release(id),
    report_month TEXT NOT NULL CHECK (report_month GLOB '20[0-9][0-9]-0[1-9]' OR report_month GLOB '20[0-9][0-9]-1[0-2]'),
    published_on TEXT NOT NULL CHECK (published_on = date(published_on)),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    UNIQUE (release_id, report_month)
) STRICT;

CREATE TABLE jgp_statistics_section (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (length(name) BETWEEN 1 AND 160)
) STRICT;

CREATE TABLE jgp_statistics_level (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (name IN ('POZA PSZ', 'SZPITAL I STOPNIA', 'SZPITAL II STOPNIA', 'SZPITAL III STOPNIA', 'SZPITAL OGÓLNOPOLSKI', 'SZPITAL ONKOLOGICZNY', 'SZPITAL PEDIATRYCZNY', 'SZPITAL PULMONOLOGICZNY'))
) STRICT;

CREATE TABLE jgp_group_statistic_record (
    code TEXT NOT NULL CHECK (length(code) BETWEEN 2 AND 8),
    report_id INTEGER NOT NULL REFERENCES jgp_statistics_report(id),
    age_months INTEGER NOT NULL CHECK (age_months IN (0, 1, 12)),
    level_id INTEGER NOT NULL REFERENCES jgp_statistics_level(id),
    section_id INTEGER NOT NULL REFERENCES jgp_statistics_section(id),
    hospitalizations INTEGER CHECK (hospitalizations >= 0),
    suppressed INTEGER NOT NULL CHECK (suppressed IN (0, 1)),
    points_ten_thousandths INTEGER CHECK (points_ten_thousandths >= 0),
    CHECK (NOT (suppressed = 1 AND hospitalizations IS NOT NULL)),
    CHECK (hospitalizations IS NOT NULL OR suppressed = 1 OR points_ten_thousandths IS NOT NULL),
    PRIMARY KEY (code, report_id, age_months, level_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE jgp_section_statistic_record (
    section_id INTEGER NOT NULL REFERENCES jgp_statistics_section(id),
    report_id INTEGER NOT NULL REFERENCES jgp_statistics_report(id),
    age_months INTEGER NOT NULL CHECK (age_months IN (0, 1, 12)),
    admission TEXT NOT NULL CHECK (admission IN ('planned', 'other')),
    character TEXT NOT NULL CHECK (character IN ('procedural', 'conservative')),
    hospitalizations INTEGER CHECK (hospitalizations >= 0),
    suppressed INTEGER NOT NULL CHECK (suppressed IN (0, 1)),
    mean_stay_hundredths INTEGER CHECK (mean_stay_hundredths >= 0),
    mean_age_tenths INTEGER CHECK (mean_age_tenths >= 0),
    CHECK (NOT (suppressed = 1 AND hospitalizations IS NOT NULL)),
    CHECK (hospitalizations IS NOT NULL OR suppressed = 1 OR mean_stay_hundredths IS NOT NULL OR mean_age_tenths IS NOT NULL),
    PRIMARY KEY (section_id, report_id, age_months, admission, character)
) STRICT, WITHOUT ROWID;

CREATE VIEW jgp_group_statistic AS
SELECT report.release_id, record.code, level.name AS hospital_level,
       strftime('%Y-%m', report.report_month || '-01', '-' || record.age_months || ' months') AS month,
       report.report_month, record.age_months, section.name AS section, record.hospitalizations,
       record.suppressed, record.points_ten_thousandths
FROM jgp_group_statistic_record AS record
CROSS JOIN jgp_statistics_report AS report ON report.id = record.report_id
CROSS JOIN jgp_statistics_level AS level ON level.id = record.level_id
CROSS JOIN jgp_statistics_section AS section ON section.id = record.section_id;

CREATE VIEW jgp_section_statistic AS
SELECT report.release_id, section.name AS section, record.admission, record.character,
       strftime('%Y-%m', report.report_month || '-01', '-' || record.age_months || ' months') AS month,
       report.report_month, record.age_months, record.hospitalizations, record.suppressed,
       record.mean_stay_hundredths, record.mean_age_tenths
FROM jgp_section_statistic_record AS record
CROSS JOIN jgp_statistics_report AS report ON report.id = record.report_id
CROSS JOIN jgp_statistics_section AS section ON section.id = record.section_id;

CREATE TABLE icd11_map_table (
    id INTEGER PRIMARY KEY,
    release_id TEXT NOT NULL REFERENCES icd11_map_release(id),
    kind TEXT NOT NULL CHECK (kind IN ('10to11_one', '10to11_many', '11to10_one')),
    UNIQUE (release_id, kind)
) STRICT;

CREATE TABLE icd11_map_icd10 (
    id INTEGER PRIMARY KEY,
    code TEXT CHECK (length(code) BETWEEN 1 AND 16),
    title TEXT CHECK (length(title) <= 4096)
) STRICT;
CREATE INDEX icd11_map_icd10_code ON icd11_map_icd10 (code);

CREATE TABLE icd11_map_icd11 (
    id INTEGER PRIMARY KEY,
    code TEXT CHECK (length(code) BETWEEN 1 AND 64),
    uri TEXT CHECK (length(uri) <= 256),
    title TEXT CHECK (length(title) <= 4096)
) STRICT;
CREATE INDEX icd11_map_icd11_code ON icd11_map_icd11 (code);

CREATE TABLE icd11_map_record (
    table_id INTEGER NOT NULL REFERENCES icd11_map_table(id),
    source_row INTEGER NOT NULL CHECK (source_row BETWEEN 2 AND 40001),
    icd10_id INTEGER NOT NULL REFERENCES icd11_map_icd10(id),
    icd11_id INTEGER NOT NULL REFERENCES icd11_map_icd11(id),
    PRIMARY KEY (table_id, source_row)
) STRICT, WITHOUT ROWID;
CREATE INDEX icd11_map_record_icd10 ON icd11_map_record (icd10_id, table_id, source_row);
CREATE INDEX icd11_map_record_icd11 ON icd11_map_record (icd11_id, table_id, source_row);

CREATE VIEW icd11_map_row AS
SELECT source.release_id, source.kind, record.source_row, icd10.code AS icd10_code,
       icd10.title AS icd10_title, icd11.code AS icd11_code, icd11.uri AS icd11_uri,
       icd11.title AS icd11_title
FROM icd11_map_table AS source
CROSS JOIN icd11_map_record AS record ON record.table_id = source.id
CROSS JOIN icd11_map_icd10 AS icd10 ON icd10.id = record.icd10_id
CROSS JOIN icd11_map_icd11 AS icd11 ON icd11.id = record.icd11_id;

INSERT INTO schema_migration SELECT version, sha256 FROM previous_schema_migration;
DROP TABLE previous_schema_migration;
