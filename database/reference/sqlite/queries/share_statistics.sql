INSERT INTO main.jgp_statistics_report (release_id, report_month, published_on, sha256)
SELECT release_id, report_month, published_on, sha256 FROM temp.jgp_statistics_report
ORDER BY release_id, report_month;
INSERT INTO jgp_statistics_section (name)
SELECT section FROM temp.jgp_group_statistic UNION SELECT section FROM temp.jgp_section_statistic
ORDER BY 1;
INSERT INTO jgp_statistics_level (name)
SELECT DISTINCT hospital_level FROM temp.jgp_group_statistic ORDER BY 1;
INSERT INTO jgp_group_statistic_record
SELECT staged.code, report.id, staged.age_months, level.id, section.id, staged.hospitalizations,
       staged.suppressed, staged.points_ten_thousandths
FROM temp.jgp_group_statistic AS staged
CROSS JOIN main.jgp_statistics_report AS report
  ON report.release_id = staged.release_id AND report.report_month = staged.report_month
CROSS JOIN jgp_statistics_level AS level ON level.name = staged.hospital_level
CROSS JOIN jgp_statistics_section AS section ON section.name = staged.section
ORDER BY staged.code, report.id, staged.age_months, level.id;
INSERT INTO jgp_section_statistic_record
SELECT section.id, report.id, staged.age_months, staged.admission, staged.character,
       staged.hospitalizations, staged.suppressed, staged.mean_stay_hundredths, staged.mean_age_tenths
FROM temp.jgp_section_statistic AS staged
CROSS JOIN main.jgp_statistics_report AS report
  ON report.release_id = staged.release_id AND report.report_month = staged.report_month
CROSS JOIN jgp_statistics_section AS section ON section.name = staged.section
ORDER BY section.id, report.id, staged.age_months, staged.admission, staged.character;
