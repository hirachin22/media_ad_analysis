BEGIN;

CREATE TABLE IF NOT EXISTS mart.application_result_final AS
SELECT *
FROM application_result
WHERE FALSE;

TRUNCATE TABLE mart.application_result_final;

INSERT INTO mart.application_result_final
SELECT *
FROM application_result;

CREATE INDEX IF NOT EXISTS ix_application_result_final_key
ON mart.application_result_final (
    "年月",
    "店舗コード",
    "媒体（大分類）",
    "媒体（中分類）",
    "媒体くくり"
);

COMMIT;