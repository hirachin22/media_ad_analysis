DROP VIEW IF EXISTS vw_mart_applicant_ad_cost_with_store_group_by;

CREATE VIEW vw_mart_applicant_ad_cost_with_store_group_by AS
SELECT
    ("年月")::text AS "年月",
    "媒体（大分類）",
    "媒体（中分類）",
    "媒体くくり",
    "店舗コード",
    SUM("求人費"::numeric::integer) AS "求人費_sum"
FROM vw_mart_applicant_ad_cost_with_store
GROUP BY 1, 2, 3, 4, 5;
