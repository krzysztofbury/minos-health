SELECT 'node_record' FROM node_record AS a JOIN node_record AS b
  ON b.item_id = a.item_id AND b.from_version > a.from_version
WHERE b.from_version < a.to_version OR (b.from_version = a.to_version
  AND (b.kind, b.source_code, b.source_text) = (a.kind, a.source_code, a.source_text))
UNION ALL
SELECT 'attribute_record' FROM attribute_record AS a JOIN attribute_record AS b
  ON b.item_id = a.item_id AND b.name = a.name AND b.from_version > a.from_version
WHERE b.from_version < a.to_version OR (b.from_version = a.to_version
  AND (b.source_order, b.source_text) = (a.source_order, a.source_text))
UNION ALL
SELECT 'relation_record' FROM relation_record AS a JOIN relation_record AS b
  ON b.parent_id = a.parent_id AND b.child_id = a.child_id
 AND b.relation_type = a.relation_type AND b.from_version > a.from_version
WHERE b.from_version <= a.to_version
UNION ALL
SELECT 'description_record' FROM description_text AS a JOIN description_text AS b
  ON b.item_id = a.item_id AND b.language = a.language
 AND b.description_type = a.description_type AND b.from_version > a.from_version
WHERE b.from_version < a.to_version OR (b.from_version = a.to_version
  AND b.source_text = a.source_text)
UNION ALL
SELECT 'description_record' FROM description_text AS record
CROSS JOIN terminology_item AS item ON item.id = record.item_id
CROSS JOIN release_version AS release ON release.line = item.line
 AND release.version >= record.from_version AND release.version < record.to_version
WHERE coalesce(length(trim(record.source_text)), 0) = 0
   OR record.description_type = 'preferred' AND record.source_text IS NOT (
    SELECT line.source_text FROM node_record AS line
    WHERE line.item_id = record.item_id AND line.from_version <= release.version
      AND line.to_version > release.version)
   OR record.description_type = 'translation' AND record.source_text IS NOT (
    SELECT attribute.source_text FROM attribute_record AS attribute
    WHERE attribute.item_id = record.item_id AND attribute.name = 'EN'
      AND attribute.from_version <= release.version AND attribute.to_version > release.version)
UNION ALL
SELECT 'search_document_record' FROM search_document_record AS document
WHERE NOT CASE
  WHEN document.description_type <> 'context' THEN EXISTS (
    SELECT 1 FROM description_text AS record
    WHERE record.item_id = document.item_id AND record.language = document.language
      AND record.description_type = document.description_type
      AND normalized(record.source_text) = document.normalized_text
      AND (record.from_version, record.to_version) = (document.from_version, document.to_version))
  WHEN document.attribute_name IS NOT NULL THEN EXISTS (
    SELECT 1 FROM attribute_record AS record
    WHERE record.item_id = document.item_id AND record.name = document.attribute_name
      AND normalized(record.source_text) = document.normalized_text
      AND (record.from_version, record.to_version) = (document.from_version, document.to_version))
  ELSE EXISTS (
    SELECT 1 FROM node_record AS record
    WHERE record.item_id = document.item_id AND record.kind = 'text'
      AND normalized(record.source_text) = document.normalized_text
      AND (record.from_version, record.to_version) = (document.from_version, document.to_version))
  END
  OR document.line <> (SELECT line FROM terminology_item WHERE id = document.item_id)
  OR document.folded_text IS NOT nullif(folded(document.normalized_text), document.normalized_text)
UNION ALL
SELECT 'search_document_record' FROM search_document_record
GROUP BY item_id, language, description_type, attribute_name, from_version HAVING count(*) > 1
UNION ALL
SELECT 'search_life' FROM (
    SELECT line, language, from_version, to_version FROM search_life
    EXCEPT SELECT line, language, from_version, to_version FROM search_document_record)
UNION ALL
SELECT 'search_life' FROM (
    SELECT line, language, from_version, to_version FROM search_document_record
    EXCEPT SELECT line, language, from_version, to_version FROM search_life)
UNION ALL
SELECT 'search_owner_item' FROM search_owner_item AS owner
WHERE NOT EXISTS (SELECT 1 FROM terminology_item WHERE id = owner.owner_id AND lookup_code IS NOT NULL)
   OR EXISTS (SELECT 1 FROM terminology_item WHERE id = owner.item_id AND lookup_code IS NOT NULL)
   OR EXISTS (
    SELECT 1 FROM release_version AS release
    CROSS JOIN node_position AS place ON place.version_id = release.id AND place.item_id = owner.item_id
    WHERE NOT EXISTS (SELECT 1 FROM node_position AS above
                      WHERE above.version_id = release.id AND above.item_id = owner.owner_id))
UNION ALL
SELECT 'search_token_record' FROM search_token_record AS token
CROSS JOIN search_document_record AS document ON document.id = token.document_id
CROSS JOIN search_word_record AS word ON word.id = token.word_id
WHERE (word.from_version, word.to_version, word.line, word.language)
   <> (document.from_version, document.to_version, document.line, document.language)
UNION ALL
SELECT 'search_word_record' FROM search_word_record AS word
WHERE NOT EXISTS (SELECT 1 FROM search_token_record AS token WHERE token.word_id = word.id)
   OR word.covered_to <> (
    SELECT coalesce(max(earlier.to_version), 0) FROM search_word_record AS earlier
    WHERE earlier.line = word.line AND earlier.language = word.language AND earlier.word = word.word
      AND (earlier.from_version, earlier.to_version) < (word.from_version, word.to_version))
UNION ALL
SELECT 'search_lemma_record' FROM search_lemma_record AS form
CROSS JOIN search_word_record AS word ON word.id = form.word_id
WHERE (form.line, form.language, form.from_version, form.to_version)
   <> (word.line, word.language, word.from_version, word.to_version)
UNION ALL
SELECT 'search_folded_record' FROM search_folded_record AS form
CROSS JOIN search_word_record AS word ON word.id = form.word_id
WHERE (form.line, form.language, form.from_version, form.to_version)
   <> (word.line, word.language, word.from_version, word.to_version)
UNION ALL
SELECT 'search_lemma_record' FROM search_lemma_record AS form
CROSS JOIN search_word_record AS word ON word.id = form.word_id
GROUP BY word.line, word.language, form.lemma, word.word
HAVING count(*) <> (
    SELECT count(*) FROM search_word_record AS same
    WHERE same.line = word.line AND same.language = word.language AND same.word = word.word)
UNION ALL
SELECT 'search_folded_record' FROM search_folded_record AS form
CROSS JOIN search_word_record AS word ON word.id = form.word_id
GROUP BY word.line, word.language, form.folded, word.word
HAVING count(*) <> (
    SELECT count(*) FROM search_word_record AS same
    WHERE same.line = word.line AND same.language = word.language AND same.word = word.word)
UNION ALL
SELECT 'search_token_record' FROM search_document_record AS document
LEFT JOIN search_document_words AS words ON words.document_id = document.id
WHERE coalesce(words.token_text, '') <> indexed(document.normalized_text)
UNION ALL
SELECT 'node_position' FROM node_position AS place
CROSS JOIN release_version AS release ON release.id = place.version_id
CROSS JOIN terminology_item AS item ON item.id = place.item_id
WHERE item.line <> release.line
UNION ALL
SELECT 'relation_record' FROM relation_record AS relation
CROSS JOIN terminology_item AS parent ON parent.id = relation.parent_id
CROSS JOIN terminology_item AS child ON child.id = relation.child_id
WHERE parent.line <> child.line
UNION ALL
SELECT 'terminology_record' FROM (
    SELECT item_id, from_version, to_version FROM node_record
    UNION ALL SELECT item_id, from_version, to_version FROM attribute_record
    UNION ALL SELECT item_id, from_version, to_version FROM description_record
    UNION ALL SELECT parent_id, from_version, to_version FROM relation_record
    UNION ALL SELECT child_id, from_version, to_version FROM relation_record
) AS record CROSS JOIN terminology_item AS item ON item.id = record.item_id
WHERE NOT EXISTS (SELECT 1 FROM release_version AS opening
                  WHERE opening.line = item.line AND opening.version = record.from_version)
   OR record.to_version <> 1000000 AND NOT EXISTS (
    SELECT 1 FROM release_version AS closing
    WHERE closing.line = item.line AND closing.version = record.to_version)
   OR EXISTS (
    SELECT 1 FROM release_version AS release
    WHERE release.line = item.line
      AND release.version >= record.from_version AND release.version < record.to_version
      AND NOT EXISTS (SELECT 1 FROM node_position AS place
                      WHERE place.version_id = release.id AND place.item_id = record.item_id))
UNION ALL
SELECT 'characteristics_code' FROM characteristics_code AS code
WHERE code.reference_node IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM concept
    WHERE concept.source_release_id = code.reference_release_id AND concept.node_ordinal = code.reference_node)
LIMIT 1;
