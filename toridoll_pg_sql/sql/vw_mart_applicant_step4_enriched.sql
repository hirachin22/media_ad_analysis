CREATE SCHEMA IF NOT EXISTS mart_work;

DROP VIEW IF EXISTS public.vw_mart_applicant_step4_enriched CASCADE;
DROP VIEW IF EXISTS mart_work.vw_mart_applicant_step4_enriched CASCADE;

CREATE VIEW mart_work.vw_mart_applicant_step4_enriched AS
SELECT
    f."年月",
    to_char(f."年月", 'YYYY/MM/01') AS "年月文字列",
    COALESCE(
        NULLIF(TRIM(regexp_replace(COALESCE(f."店舗コード", ''), '\\.0$', '')), ''),
        'UNKNOWN'
    ) AS "店舗コード",
    f."媒体（大分類）",
    f."媒体（中分類）",
    f."媒体くくり",
    f."メディア",
    f."メディア備考",
    f."メディア元名",
    f."ステータス",
    CASE
        WHEN COALESCE(NULLIF(TRIM(f."性別"), ''), '') IN ('男性', '女性')
            THEN COALESCE(NULLIF(TRIM(f."性別"), ''), '')
        ELSE '未設定'
    END AS "性別",
    COALESCE(NULLIF(TRIM(f."国籍"), ''), '不明') AS "国籍",
    f."年齢" AS "応募時年齢",
    f."応募時年齢くくり",
    CASE
        WHEN f."年齢" IS NULL THEN '不明'
        WHEN f."年齢" <= 17 THEN '高校生以下_17歳以下'
        WHEN f."年齢" <= 22 THEN '学生_18歳から22歳'
        ELSE '-'
    END AS "学生チェック",
    f."職業",
    f."職業_元",
    f."現在の職業",
    f."重複フラグ",
    f."社員番号あり",
    f."応募数",
    f."有効応募数",
    f."面接設定者数",
    f."面接実施者数",
    f."合格者数",
    f."採用者数"
FROM public.vw_mart_findin_cleaned f;
