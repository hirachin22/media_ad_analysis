CREATE SCHEMA IF NOT EXISTS mart_work;

DROP VIEW IF EXISTS public.vw_mart_ad_cost_step2_normalized CASCADE;
DROP VIEW IF EXISTS mart_work.vw_mart_ad_cost_step2_normalized CASCADE;

CREATE VIEW mart_work.vw_mart_ad_cost_step2_normalized AS
SELECT
    c.ym AS "年月",
    to_char(c.ym, 'YYYY/MM/01') AS "年月文字列",
    COALESCE(
        NULLIF(
            TRIM(
                regexp_replace(
                    COALESCE(c.source_store_code, c.canonical_store_code, ''),
                    '\\.0$',
                    ''
                )
            ),
            ''
        ),
        'UNKNOWN'
    ) AS "店舗コード",
    c.source_store_name AS "店舗名称",
    COALESCE(NULLIF(TRIM(c.media_bucket), ''), 'unknown') AS "媒体くくり",
    c.supplier_name AS "取引先名",
    c.medium_name AS "掲載媒体名",
    c.posted_date AS "掲載日",
    c.request_no AS "申請番号",
    COALESCE(c.ad_cost, 0)::numeric(14, 2) AS "求人費"
FROM stg.ad_cost_bucketed c;
