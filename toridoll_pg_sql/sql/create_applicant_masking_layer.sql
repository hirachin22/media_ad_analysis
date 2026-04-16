CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS secure;
CREATE SCHEMA IF NOT EXISTS stg;

CREATE TABLE IF NOT EXISTS secure.applicant_pii_map (
    applicant_row_id BIGINT PRIMARY KEY,
    "氏名_hash" TEXT NOT NULL,
    "氏名かな_hash" TEXT NOT NULL,
    "電話番号_hash" TEXT NOT NULL,
    "メール_hash" TEXT NOT NULL,
    "住所_hash" TEXT NOT NULL,
    "応募者ID_hash" TEXT NOT NULL,
    "応募者NO_hash" TEXT NOT NULL,
    "氏名_enc" BYTEA NOT NULL,
    "氏名かな_enc" BYTEA NOT NULL,
    "電話番号_enc" BYTEA NOT NULL,
    "メール_enc" BYTEA NOT NULL,
    "住所_enc" BYTEA NOT NULL,
    "応募者ID_enc" BYTEA NOT NULL,
    "応募者NO_enc" BYTEA NOT NULL,
    source_run_id TEXT,
    updated_at TIMESTAMP NOT NULL DEFAULT now()
);

COMMENT ON TABLE secure.applicant_pii_map IS
'PII mapping table for reversible masking. Keep access tightly restricted.';

CREATE OR REPLACE FUNCTION secure.refresh_applicant_pii_map(
    hmac_key TEXT,
    enc_key TEXT
)
RETURNS VOID
LANGUAGE SQL
AS $$
INSERT INTO secure.applicant_pii_map (
    applicant_row_id,
    "氏名_hash",
    "氏名かな_hash",
    "電話番号_hash",
    "メール_hash",
    "住所_hash",
    "応募者ID_hash",
    "応募者NO_hash",
    "氏名_enc",
    "氏名かな_enc",
    "電話番号_enc",
    "メール_enc",
    "住所_enc",
    "応募者ID_enc",
    "応募者NO_enc",
    source_run_id,
    updated_at
)
SELECT
    a._id,
    encode(hmac(lower(trim(coalesce(a."氏名", ''))), hmac_key, 'sha256'), 'hex'),
    encode(hmac(lower(trim(coalesce(a."氏名かな", ''))), hmac_key, 'sha256'), 'hex'),
    encode(hmac(regexp_replace(coalesce(a."電話番号", ''), '[^0-9]', '', 'g'), hmac_key, 'sha256'), 'hex'),
    encode(hmac(lower(trim(coalesce(a."メール", ''))), hmac_key, 'sha256'), 'hex'),
    encode(hmac(lower(trim(coalesce(a."住所", ''))), hmac_key, 'sha256'), 'hex'),
    encode(hmac(trim(coalesce(a."応募者ID", '')), hmac_key, 'sha256'), 'hex'),
    encode(hmac(trim(coalesce(a."応募者NO", '')), hmac_key, 'sha256'), 'hex'),
    pgp_sym_encrypt(coalesce(a."氏名", ''), enc_key),
    pgp_sym_encrypt(coalesce(a."氏名かな", ''), enc_key),
    pgp_sym_encrypt(coalesce(a."電話番号", ''), enc_key),
    pgp_sym_encrypt(coalesce(a."メール", ''), enc_key),
    pgp_sym_encrypt(coalesce(a."住所", ''), enc_key),
    pgp_sym_encrypt(coalesce(a."応募者ID", ''), enc_key),
    pgp_sym_encrypt(coalesce(a."応募者NO", ''), enc_key),
    a._run_id,
    now()
FROM raw.applicant_raw a
ON CONFLICT (applicant_row_id) DO UPDATE
SET
    "氏名_hash" = EXCLUDED."氏名_hash",
    "氏名かな_hash" = EXCLUDED."氏名かな_hash",
    "電話番号_hash" = EXCLUDED."電話番号_hash",
    "メール_hash" = EXCLUDED."メール_hash",
    "住所_hash" = EXCLUDED."住所_hash",
    "応募者ID_hash" = EXCLUDED."応募者ID_hash",
    "応募者NO_hash" = EXCLUDED."応募者NO_hash",
    "氏名_enc" = EXCLUDED."氏名_enc",
    "氏名かな_enc" = EXCLUDED."氏名かな_enc",
    "電話番号_enc" = EXCLUDED."電話番号_enc",
    "メール_enc" = EXCLUDED."メール_enc",
    "住所_enc" = EXCLUDED."住所_enc",
    "応募者ID_enc" = EXCLUDED."応募者ID_enc",
    "応募者NO_enc" = EXCLUDED."応募者NO_enc",
    source_run_id = EXCLUDED.source_run_id,
    updated_at = now();
$$;

COMMENT ON FUNCTION secure.refresh_applicant_pii_map(TEXT, TEXT) IS
'Refresh secure hash/encrypted mapping from raw.applicant_raw. Keys must be supplied by caller.';

CREATE OR REPLACE VIEW stg.v_applicant_masked AS
SELECT
    a._id,
    a."店舗",
    a."店舗へ共有事項",
    a."希望連絡時間帯",
    m."氏名_hash",
    m."氏名かな_hash",
    a."性別",
    a."生年月日",
    a."応募時年齢",
    m."電話番号_hash",
    m."メール_hash",
    a."職業",
    a."交通",
    m."住所_hash",
    a."国籍",
    a."応募日時",
    a."メディア",
    a."メディア備考",
    a."メディア元名",
    a."メディア求人ID",
    a."職種名",
    a."勤務地",
    a."会社名",
    a."ステータス",
    a."サブステータス",
    a."メモ",
    a."面接会場名",
    a."面接開始日時",
    a."面接設定日時",
    a."面接用メモ",
    a."種別",
    a."重複",
    a."フィルター",
    a."カスタムデータ",
    a."ステータス更新日時",
    a."クロールサイト",
    a."サブメール",
    m."応募者ID_hash",
    a."現在の職業",
    m."応募者NO_hash",
    a."店舗コード",
    a."チャットボット開封日時",
    a."現在の職業（プルダウン）",
    a."テレビCMを見ましたか？",
    a."テレビCMが応募のきっかけ？",
    a."何を見て応募しましたか",
    a."何を見て応募しましたか（特定ブランド）",
    a."何を見て応募しましたか（〜230302）",
    a."勤務地希望ブランド",
    a."勤務地希望店舗",
    a."面接会場名（管理用）",
    a."録画面接アップロード日時",
    a."求人メモ1",
    a."求人メモ2",
    a."求人メモ3",
    a."面接終了日時",
    a."社員番号",
    a._source_file,
    a._ingested_at,
    a._run_id
FROM raw.applicant_raw a
LEFT JOIN secure.applicant_pii_map m ON m.applicant_row_id = a._id;

COMMENT ON VIEW stg.v_applicant_masked IS
'Masked applicant view for general analytics. PII is exposed as hash only.';

CREATE OR REPLACE VIEW stg.v_applicant_with_applicant_id AS
SELECT
    v.*,
    a."応募者ID"
FROM stg.v_applicant_masked v
JOIN raw.applicant_raw a ON a._id = v._id;

COMMENT ON VIEW stg.v_applicant_with_applicant_id IS
'Business view that keeps 応募者ID only, while other sensitive fields remain masked.';

CREATE OR REPLACE VIEW secure.v_applicant_restore AS
SELECT
    a._id,
    pgp_sym_decrypt(m."氏名_enc", current_setting('app.mask_enc_key'))::TEXT AS "氏名",
    pgp_sym_decrypt(m."氏名かな_enc", current_setting('app.mask_enc_key'))::TEXT AS "氏名かな",
    pgp_sym_decrypt(m."電話番号_enc", current_setting('app.mask_enc_key'))::TEXT AS "電話番号",
    pgp_sym_decrypt(m."メール_enc", current_setting('app.mask_enc_key'))::TEXT AS "メール",
    pgp_sym_decrypt(m."住所_enc", current_setting('app.mask_enc_key'))::TEXT AS "住所",
    pgp_sym_decrypt(m."応募者ID_enc", current_setting('app.mask_enc_key'))::TEXT AS "応募者ID",
    pgp_sym_decrypt(m."応募者NO_enc", current_setting('app.mask_enc_key'))::TEXT AS "応募者NO",
    a._source_file,
    a._ingested_at,
    a._run_id
FROM raw.applicant_raw a
JOIN secure.applicant_pii_map m ON m.applicant_row_id = a._id;

COMMENT ON VIEW secure.v_applicant_restore IS
'Restore view for authorized users. Before SELECT, run: SET app.mask_enc_key = ''<key>'';';