INSERT INTO modifier_number (release_id) SELECT DISTINCT release_id FROM temp.tariff_modifier;
INSERT INTO tariff_modifier_record
SELECT number.id, staged.source_order, staged.symbol, staged.description, staged.status
FROM temp.tariff_modifier AS staged
CROSS JOIN modifier_number AS number ON number.release_id = staged.release_id
ORDER BY number.id, staged.source_order;
INSERT INTO modifier_period_record
SELECT number.id, staged.modifier_order, staged.source_order, staged.month_from, staged.month_to,
       staged.coefficient_text, staged.coefficient_millionths
FROM temp.modifier_period AS staged
CROSS JOIN modifier_number AS number ON number.release_id = staged.release_id
ORDER BY number.id, staged.modifier_order, staged.source_order;
INSERT INTO modifier_group_record
SELECT number.id, staged.modifier_order, staged.period_order, staged.source_order, staged.code
FROM temp.modifier_group AS staged
CROSS JOIN modifier_number AS number ON number.release_id = staged.release_id
ORDER BY number.id, staged.modifier_order, staged.period_order, staged.source_order;
