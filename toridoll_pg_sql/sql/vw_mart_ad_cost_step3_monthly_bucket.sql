CREATE SCHEMA IF NOT EXISTS mart_work;

DROP VIEW IF EXISTS public.vw_mart_ad_cost_step3_monthly_bucket CASCADE;
DROP VIEW IF EXISTS mart_work.vw_mart_ad_cost_step3_monthly_bucket CASCADE;

CREATE VIEW mart_work.vw_mart_ad_cost_step3_monthly_bucket AS
SELECT
    s2."年月",
    to_char(s2."年月", 'YYYY/MM') AS "月",
    s2."媒体くくり",
    s2."店舗コード",
    SUM(s2."求人費")::numeric(14, 2) AS "求人費",
    COUNT(*)::integer AS "行数"
FROM mart_work.vw_mart_ad_cost_step2_normalized s2
GROUP BY
    s2."年月",
    to_char(s2."年月", 'YYYY/MM'),
    s2."媒体くくり",
    s2."店舗コード";
