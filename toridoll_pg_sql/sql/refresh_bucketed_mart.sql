BEGIN;

TRUNCATE TABLE mart.applicant_ad_cost_monthly;
TRUNCATE TABLE mart.applicant_monthly;
TRUNCATE TABLE mart.ad_cost_monthly;
TRUNCATE TABLE stg.applicant_bucketed;
TRUNCATE TABLE stg.ad_cost_bucketed;

INSERT INTO stg.applicant_bucketed (
    applicant_row_id,
    applicant_id,
    applicant_no,
    applied_at,
    ym,
    source_store_code,
    source_store_name,
    canonical_store_code,
    canonical_store_name,
    media_major,
    media_middle,
    media_bucket,
    status,
    is_duplicate,
    applicants_total,
    applicants_effective,
    interviews_set,
    interviews_done,
    hires,
    source_file,
    run_id
)
WITH applicant_base AS (
    SELECT
        a._id,
        NULLIF(TRIM(COALESCE(a."応募者ID", '')), '') AS applicant_id,
        NULLIF(TRIM(COALESCE(a."応募者NO", '')), '') AS applicant_no,
        CASE
            WHEN NULLIF(TRIM(COALESCE(a."応募日時", '')), '') IS NULL THEN NULL
            WHEN REPLACE(TRIM(a."応募日時"), '/', '-') ~ '^\d{4}-\d{1,2}-\d{1,2}$'
                THEN (REPLACE(TRIM(a."応募日時"), '/', '-'))::date::timestamp
            WHEN REPLACE(REPLACE(TRIM(a."応募日時"), '/', '-'), 'T', ' ') ~ '^\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}(:\d{2})?$'
                THEN (REPLACE(REPLACE(TRIM(a."応募日時"), '/', '-'), 'T', ' '))::timestamp
            ELSE NULL
        END AS applied_at,
        NULLIF(TRIM(COALESCE(a."店舗コード", '')), '') AS source_store_code,
        NULLIF(TRIM(COALESCE(a."店舗", '')), '') AS source_store_name,
        NULLIF(TRIM(COALESCE(a."メディア", '')), '') AS media_name,
        NULLIF(TRIM(COALESCE(a."メディア備考", '')), '') AS media_note,
        NULLIF(TRIM(COALESCE(a."メディア元名", '')), '') AS media_original_name,
        NULLIF(TRIM(COALESCE(a."ステータス", '')), '') AS status,
        NULLIF(TRIM(COALESCE(a."重複", '')), '') AS duplicated_mark,
        a._source_file,
        a._run_id,
        a._ingested_at
    FROM raw.applicant_raw a
),
applicant_with_rules AS (
    SELECT
        b.*,
        mr.media_major,
        mr.media_middle,
        mr.media_bucket,
        sm.canonical_store_code,
        sm.canonical_store_name
    FROM applicant_base b
    LEFT JOIN LATERAL (
        SELECT
            r.media_major,
            r.media_middle,
            r.media_bucket,
            r.priority,
            r.rule_id
        FROM dim.media_bucket_rule r
        WHERE
            r.is_active
            AND r.source_domain = 'applicant'
            AND CURRENT_DATE >= r.valid_from
            AND (r.valid_to IS NULL OR CURRENT_DATE <= r.valid_to)
            AND (
                (
                    r.match_field = 'メディア元名'
                    AND CASE r.match_type
                        WHEN 'exact' THEN COALESCE(b.media_original_name, '') = r.match_value
                        WHEN 'prefix' THEN COALESCE(b.media_original_name, '') LIKE r.match_value || '%'
                        WHEN 'contains' THEN COALESCE(b.media_original_name, '') LIKE '%' || r.match_value || '%'
                        WHEN 'regex' THEN COALESCE(b.media_original_name, '') ~ r.match_value
                        ELSE FALSE
                    END
                )
                OR
                (
                    r.match_field = 'メディア'
                    AND CASE r.match_type
                        WHEN 'exact' THEN COALESCE(b.media_name, '') = r.match_value
                        WHEN 'prefix' THEN COALESCE(b.media_name, '') LIKE r.match_value || '%'
                        WHEN 'contains' THEN COALESCE(b.media_name, '') LIKE '%' || r.match_value || '%'
                        WHEN 'regex' THEN COALESCE(b.media_name, '') ~ r.match_value
                        ELSE FALSE
                    END
                )
                OR
                (
                    r.match_field = 'メディア備考'
                    AND CASE r.match_type
                        WHEN 'exact' THEN COALESCE(b.media_note, '') = r.match_value
                        WHEN 'prefix' THEN COALESCE(b.media_note, '') LIKE r.match_value || '%'
                        WHEN 'contains' THEN COALESCE(b.media_note, '') LIKE '%' || r.match_value || '%'
                        WHEN 'regex' THEN COALESCE(b.media_note, '') ~ r.match_value
                        ELSE FALSE
                    END
                )
            )
        ORDER BY r.priority, r.rule_id
        LIMIT 1
    ) mr ON TRUE
    LEFT JOIN LATERAL (
        SELECT
            m.canonical_store_code,
            m.canonical_store_name,
            m.map_id
        FROM dim.store_key_map m
        WHERE
            m.is_active
            AND m.source_domain = 'applicant'
            AND CURRENT_DATE >= m.valid_from
            AND (m.valid_to IS NULL OR CURRENT_DATE <= m.valid_to)
            AND (
                (m.source_store_code IS NOT NULL AND m.source_store_code = b.source_store_code)
                OR
                (m.source_store_name IS NOT NULL AND m.source_store_name = b.source_store_name)
            )
        ORDER BY
            CASE WHEN m.source_store_code IS NOT NULL AND m.source_store_code = b.source_store_code THEN 0 ELSE 1 END,
            m.map_id
        LIMIT 1
    ) sm ON TRUE
)
SELECT
    wr._id AS applicant_row_id,
    wr.applicant_id,
    wr.applicant_no,
    wr.applied_at,
    COALESCE(date_trunc('month', wr.applied_at)::date, date_trunc('month', wr._ingested_at)::date, date_trunc('month', now())::date) AS ym,
    wr.source_store_code,
    wr.source_store_name,
    wr.canonical_store_code,
    wr.canonical_store_name,
    COALESCE(NULLIF(wr.media_major, ''), 'unknown') AS media_major,
    COALESCE(NULLIF(wr.media_middle, ''), 'unknown') AS media_middle,
    COALESCE(NULLIF(wr.media_bucket, ''), wr.media_original_name, wr.media_name, 'unknown') AS media_bucket,
    wr.status,
    CASE WHEN wr.duplicated_mark = '○' THEN 1 ELSE 0 END AS is_duplicate,
    1 AS applicants_total,
    CASE
        WHEN wr.status = ANY (
            ARRAY[
                '【店舗対応】面接日案内',
                '面接前辞退（来ず）',
                '【店舗対応】録画面接確認',
                'WEB-ライブ面接',
                '【店舗対応】面接',
                '【店舗対応】合否連絡',
                '合格辞退',
                '不合格',
                '雇用契約条件入力済み',
                '【店舗対応】オリエンテーション',
                '【店舗対応】採用書類作成',
                '入社（従業員番号入力済）',
                'キャンセル',
                'WEB-録画面接',
                '録画面接アップロード完了',
                '不合格※以降面接設定不可',
                '＜人事確認＞雇用条件',
                '＜人事確認＞連携エラー'
            ]
        ) THEN 1 ELSE 0
    END AS applicants_effective,
    CASE
        WHEN wr.status = ANY (
            ARRAY[
                '面接前辞退（来ず）',
                '【店舗対応】録画面接確認',
                'WEB-ライブ面接',
                '【店舗対応】面接',
                '【店舗対応】合否連絡',
                '合格辞退',
                '不合格',
                '雇用契約条件入力済み',
                '【店舗対応】オリエンテーション',
                '【店舗対応】採用書類作成',
                '入社（従業員番号入力済）',
                '録画面接アップロード完了',
                '不合格※以降面接設定不可',
                '＜人事確認＞雇用条件',
                '＜人事確認＞連携エラー'
            ]
        ) THEN 1 ELSE 0
    END AS interviews_set,
    CASE
        WHEN wr.status = ANY (
            ARRAY[
                '【店舗対応】録画面接確認',
                '【店舗対応】合否連絡',
                '合格辞退',
                '不合格',
                '雇用契約条件入力済み',
                '【店舗対応】オリエンテーション',
                '【店舗対応】採用書類作成',
                '入社（従業員番号入力済）',
                '録画面接アップロード完了',
                '不合格※以降面接設定不可',
                '＜人事確認＞雇用条件',
                '＜人事確認＞連携エラー'
            ]
        ) THEN 1 ELSE 0
    END AS interviews_done,
    CASE WHEN wr.status = '入社（従業員番号入力済）' THEN 1 ELSE 0 END AS hires,
    wr._source_file AS source_file,
    wr._run_id AS run_id
FROM applicant_with_rules wr;

INSERT INTO stg.ad_cost_bucketed (
    ad_cost_row_id,
    request_no,
    posted_date,
    ym,
    source_store_code,
    source_store_name,
    canonical_store_code,
    canonical_store_name,
    media_major,
    media_middle,
    media_bucket,
    supplier_name,
    medium_name,
    ad_cost,
    source_file,
    run_id
)
WITH ad_cost_base AS (
    SELECT
        a._id,
        NULLIF(TRIM(COALESCE(a."申請番号", '')), '') AS request_no,
        CASE
            WHEN NULLIF(TRIM(COALESCE(a."掲載日", '')), '') IS NULL THEN NULL
            WHEN REPLACE(TRIM(a."掲載日"), '/', '-') ~ '^\d{4}-\d{1,2}-\d{1,2}$'
                THEN (REPLACE(TRIM(a."掲載日"), '/', '-'))::date
            WHEN REPLACE(REPLACE(TRIM(a."掲載日"), '/', '-'), 'T', ' ') ~ '^\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}(:\d{2})?$'
                THEN (REPLACE(REPLACE(TRIM(a."掲載日"), '/', '-'), 'T', ' '))::timestamp::date
            ELSE NULL
        END AS posted_date,
        NULLIF(TRIM(COALESCE(a."CSM.店舗コード", '')), '') AS source_store_code_raw,
        COALESCE(NULLIF(TRIM(COALESCE(a."店舗名称", '')), ''), NULLIF(TRIM(COALESCE(a."店舗名", '')), '')) AS source_store_name_raw,
        NULLIF(TRIM(COALESCE(a."削除ステータス", '')), '') AS deletion_status,
        NULLIF(TRIM(COALESCE(a."取引先名", '')), '') AS supplier_name,
        NULLIF(TRIM(COALESCE(a."掲載媒体名", '')), '') AS medium_name,
        NULLIF(TRIM(COALESCE(a."媒体くくり", '')), '') AS media_bucket_raw,
        CASE
            WHEN regexp_replace(COALESCE(a."店舗別掲載料", ''), '[^0-9\.-]', '', 'g') ~ '^-?\d+(\.\d+)?$'
                THEN (regexp_replace(COALESCE(a."店舗別掲載料", ''), '[^0-9\.-]', '', 'g'))::numeric
            ELSE NULL
        END AS ad_cost_store,
        CASE
            WHEN regexp_replace(COALESCE(a."割引後掲載料", ''), '[^0-9\.-]', '', 'g') ~ '^-?\d+(\.\d+)?$'
                THEN (regexp_replace(COALESCE(a."割引後掲載料", ''), '[^0-9\.-]', '', 'g'))::numeric
            ELSE NULL
        END AS ad_cost_discounted,
        CASE
            WHEN regexp_replace(COALESCE(a."掲載料", ''), '[^0-9\.-]', '', 'g') ~ '^-?\d+(\.\d+)?$'
                THEN (regexp_replace(COALESCE(a."掲載料", ''), '[^0-9\.-]', '', 'g'))::numeric
            ELSE NULL
        END AS ad_cost_listed,
        a._source_file,
        a._run_id,
        a._ingested_at
    FROM raw.ad_cost_raw a
),
ad_cost_filtered AS (
    SELECT
        b._id,
        b.request_no,
        b.posted_date,
        CASE
            WHEN b.source_store_code_raw = '111401' THEN '111402'
            ELSE b.source_store_code_raw
        END AS source_store_code,
        CASE
            WHEN b.source_store_code_raw = '111401' THEN '丸亀製麺東洋大学'
            ELSE b.source_store_name_raw
        END AS source_store_name,
        b.supplier_name,
        b.medium_name,
        b.media_bucket_raw,
        b.ad_cost_store,
        b.ad_cost_discounted,
        b.ad_cost_listed,
        b._source_file,
        b._run_id,
        b._ingested_at
    FROM ad_cost_base b
    WHERE
        COALESCE(b.source_store_name_raw, '') <> '合計'
        AND COALESCE(b.deletion_status, '') NOT IN ('済', '')
),
ad_cost_with_rules AS (
    SELECT
        b.*,
        mr.media_major,
        mr.media_middle,
        mr.media_bucket,
        sm.canonical_store_code,
        sm.canonical_store_name
    FROM ad_cost_filtered b
    LEFT JOIN LATERAL (
        SELECT
            r.media_major,
            r.media_middle,
            r.media_bucket,
            r.priority,
            r.rule_id
        FROM dim.media_bucket_rule r
        WHERE
            r.is_active
            AND r.source_domain = 'ad_cost'
            AND CURRENT_DATE >= r.valid_from
            AND (r.valid_to IS NULL OR CURRENT_DATE <= r.valid_to)
            AND (
                (
                    r.match_field = '掲載媒体名'
                    AND CASE r.match_type
                        WHEN 'exact' THEN COALESCE(b.medium_name, '') = r.match_value
                        WHEN 'prefix' THEN COALESCE(b.medium_name, '') LIKE r.match_value || '%'
                        WHEN 'contains' THEN COALESCE(b.medium_name, '') LIKE '%' || r.match_value || '%'
                        WHEN 'regex' THEN COALESCE(b.medium_name, '') ~ r.match_value
                        ELSE FALSE
                    END
                )
                OR
                (
                    r.match_field = '媒体くくり'
                    AND CASE r.match_type
                        WHEN 'exact' THEN COALESCE(b.media_bucket_raw, '') = r.match_value
                        WHEN 'prefix' THEN COALESCE(b.media_bucket_raw, '') LIKE r.match_value || '%'
                        WHEN 'contains' THEN COALESCE(b.media_bucket_raw, '') LIKE '%' || r.match_value || '%'
                        WHEN 'regex' THEN COALESCE(b.media_bucket_raw, '') ~ r.match_value
                        ELSE FALSE
                    END
                )
                OR
                (
                    r.match_field = '取引先名'
                    AND CASE r.match_type
                        WHEN 'exact' THEN COALESCE(b.supplier_name, '') = r.match_value
                        WHEN 'prefix' THEN COALESCE(b.supplier_name, '') LIKE r.match_value || '%'
                        WHEN 'contains' THEN COALESCE(b.supplier_name, '') LIKE '%' || r.match_value || '%'
                        WHEN 'regex' THEN COALESCE(b.supplier_name, '') ~ r.match_value
                        ELSE FALSE
                    END
                )
            )
        ORDER BY r.priority, r.rule_id
        LIMIT 1
    ) mr ON TRUE
    LEFT JOIN LATERAL (
        SELECT
            m.canonical_store_code,
            m.canonical_store_name,
            m.map_id
        FROM dim.store_key_map m
        WHERE
            m.is_active
            AND m.source_domain = 'ad_cost'
            AND CURRENT_DATE >= m.valid_from
            AND (m.valid_to IS NULL OR CURRENT_DATE <= m.valid_to)
            AND (
                (m.source_store_code IS NOT NULL AND m.source_store_code = b.source_store_code)
                OR
                (m.source_store_name IS NOT NULL AND m.source_store_name = b.source_store_name)
            )
        ORDER BY
            CASE WHEN m.source_store_code IS NOT NULL AND m.source_store_code = b.source_store_code THEN 0 ELSE 1 END,
            m.map_id
        LIMIT 1
    ) sm ON TRUE
)
SELECT
    wr._id AS ad_cost_row_id,
    wr.request_no,
    wr.posted_date,
    COALESCE(date_trunc('month', wr.posted_date)::date, date_trunc('month', wr._ingested_at)::date, date_trunc('month', now())::date) AS ym,
    wr.source_store_code,
    wr.source_store_name,
    wr.canonical_store_code,
    wr.canonical_store_name,
    COALESCE(NULLIF(wr.media_major, ''), 'unknown') AS media_major,
    COALESCE(NULLIF(wr.media_middle, ''), 'unknown') AS media_middle,
    COALESCE(NULLIF(wr.media_bucket, ''), wr.media_bucket_raw, wr.medium_name, 'unknown') AS media_bucket,
    wr.supplier_name,
    wr.medium_name,
    COALESCE(wr.ad_cost_store, wr.ad_cost_discounted, wr.ad_cost_listed, 0) AS ad_cost,
    wr._source_file AS source_file,
    wr._run_id AS run_id
FROM ad_cost_with_rules wr;

INSERT INTO mart.applicant_monthly (
    ym,
    canonical_store_code,
    media_major,
    media_middle,
    media_bucket,
    applicants_total,
    applicants_effective,
    interviews_set,
    interviews_done,
    hires,
    refreshed_at
)
SELECT
    a.ym,
    COALESCE(NULLIF(a.canonical_store_code, ''), NULLIF(a.source_store_code, ''), 'UNKNOWN') AS canonical_store_code,
    COALESCE(NULLIF(a.media_major, ''), 'unknown') AS media_major,
    COALESCE(NULLIF(a.media_middle, ''), 'unknown') AS media_middle,
    COALESCE(NULLIF(a.media_bucket, ''), 'unknown') AS media_bucket,
    SUM(a.applicants_total)::integer AS applicants_total,
    SUM(a.applicants_effective)::integer AS applicants_effective,
    SUM(a.interviews_set)::integer AS interviews_set,
    SUM(a.interviews_done)::integer AS interviews_done,
    SUM(a.hires)::integer AS hires,
    now() AS refreshed_at
FROM stg.applicant_bucketed a
GROUP BY
    a.ym,
    COALESCE(NULLIF(a.canonical_store_code, ''), NULLIF(a.source_store_code, ''), 'UNKNOWN'),
    COALESCE(NULLIF(a.media_major, ''), 'unknown'),
    COALESCE(NULLIF(a.media_middle, ''), 'unknown'),
    COALESCE(NULLIF(a.media_bucket, ''), 'unknown');

INSERT INTO mart.ad_cost_monthly (
    ym,
    canonical_store_code,
    media_major,
    media_middle,
    media_bucket,
    ad_cost_total,
    line_count,
    refreshed_at
)
SELECT
    c.ym,
    COALESCE(NULLIF(c.canonical_store_code, ''), NULLIF(c.source_store_code, ''), 'UNKNOWN') AS canonical_store_code,
    COALESCE(NULLIF(c.media_major, ''), 'unknown') AS media_major,
    COALESCE(NULLIF(c.media_middle, ''), 'unknown') AS media_middle,
    COALESCE(NULLIF(c.media_bucket, ''), 'unknown') AS media_bucket,
    SUM(c.ad_cost)::numeric(14, 2) AS ad_cost_total,
    COUNT(*)::integer AS line_count,
    now() AS refreshed_at
FROM stg.ad_cost_bucketed c
GROUP BY
    c.ym,
    COALESCE(NULLIF(c.canonical_store_code, ''), NULLIF(c.source_store_code, ''), 'UNKNOWN'),
    COALESCE(NULLIF(c.media_major, ''), 'unknown'),
    COALESCE(NULLIF(c.media_middle, ''), 'unknown'),
    COALESCE(NULLIF(c.media_bucket, ''), 'unknown');

INSERT INTO mart.applicant_ad_cost_monthly (
    ym,
    canonical_store_code,
    media_major,
    media_middle,
    media_bucket,
    applicants_total,
    applicants_effective,
    interviews_set,
    interviews_done,
    hires,
    ad_cost_total,
    cpa_per_applicant,
    cpa_per_hire,
    refreshed_at
)
SELECT
    COALESCE(a.ym, c.ym) AS ym,
    COALESCE(a.canonical_store_code, c.canonical_store_code) AS canonical_store_code,
    COALESCE(a.media_major, c.media_major) AS media_major,
    COALESCE(a.media_middle, c.media_middle) AS media_middle,
    COALESCE(a.media_bucket, c.media_bucket) AS media_bucket,
    COALESCE(a.applicants_total, 0) AS applicants_total,
    COALESCE(a.applicants_effective, 0) AS applicants_effective,
    COALESCE(a.interviews_set, 0) AS interviews_set,
    COALESCE(a.interviews_done, 0) AS interviews_done,
    COALESCE(a.hires, 0) AS hires,
    COALESCE(c.ad_cost_total, 0)::numeric(14, 2) AS ad_cost_total,
    CASE
        WHEN COALESCE(a.applicants_total, 0) = 0 THEN NULL
        ELSE ROUND(COALESCE(c.ad_cost_total, 0) / NULLIF(a.applicants_total, 0), 2)
    END AS cpa_per_applicant,
    CASE
        WHEN COALESCE(a.hires, 0) = 0 THEN NULL
        ELSE ROUND(COALESCE(c.ad_cost_total, 0) / NULLIF(a.hires, 0), 2)
    END AS cpa_per_hire,
    now() AS refreshed_at
FROM mart.applicant_monthly a
FULL OUTER JOIN mart.ad_cost_monthly c
    ON a.ym = c.ym
    AND a.canonical_store_code = c.canonical_store_code
    AND a.media_major = c.media_major
    AND a.media_middle = c.media_middle
    AND a.media_bucket = c.media_bucket;

COMMIT;
