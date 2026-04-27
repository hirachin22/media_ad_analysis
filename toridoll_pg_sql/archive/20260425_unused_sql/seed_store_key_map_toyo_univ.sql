BEGIN;

-- 111401(豚屋とん一東洋大学) を 111402(丸亀製麺東洋大学) へ正規化する。
DELETE FROM dim.store_key_map
WHERE source_domain IN ('applicant', 'ad_cost')
  AND (
      source_store_code = '111401'
      OR source_store_name = '豚屋とん一東洋大学'
      OR (
          canonical_store_code = '111402'
          AND canonical_store_name = '丸亀製麺東洋大学'
          AND note = 'seed_store_key_map_toyo_univ.sql'
      )
  );

INSERT INTO dim.store_key_map (
    source_domain,
    source_store_code,
    source_store_name,
    canonical_store_code,
    canonical_store_name,
    is_active,
    valid_from,
    valid_to,
    note
)
VALUES
    (
        'applicant',
        '111401',
        '豚屋とん一東洋大学',
        '111402',
        '丸亀製麺東洋大学',
        TRUE,
        DATE '2000-01-01',
        NULL,
        'seed_store_key_map_toyo_univ.sql'
    ),
    (
        'applicant',
        NULL,
        '豚屋とん一東洋大学',
        '111402',
        '丸亀製麺東洋大学',
        TRUE,
        DATE '2000-01-01',
        NULL,
        'seed_store_key_map_toyo_univ.sql'
    ),
    (
        'ad_cost',
        '111401',
        '豚屋とん一東洋大学',
        '111402',
        '丸亀製麺東洋大学',
        TRUE,
        DATE '2000-01-01',
        NULL,
        'seed_store_key_map_toyo_univ.sql'
    ),
    (
        'ad_cost',
        NULL,
        '豚屋とん一東洋大学',
        '111402',
        '丸亀製麺東洋大学',
        TRUE,
        DATE '2000-01-01',
        NULL,
        'seed_store_key_map_toyo_univ.sql'
    );

COMMIT;
