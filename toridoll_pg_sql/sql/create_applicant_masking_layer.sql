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
LANGUAGE plpgsql
AS $$
BEGIN
    WITH candidate AS (
        SELECT
            a._id AS applicant_row_id,
            coalesce(a."氏名", '') AS name_plain,
            coalesce(a."氏名かな", '') AS name_kana_plain,
            coalesce(a."電話番号", '') AS phone_plain,
            coalesce(a."メール", '') AS email_plain,
            coalesce(a."住所", '') AS address_plain,
            coalesce(a."応募者ID", '') AS applicant_id_plain,
            coalesce(a."応募者NO", '') AS applicant_no_plain,
            a._run_id AS source_run_id
        FROM raw.applicant_raw a
        LEFT JOIN secure.applicant_pii_map m
            ON m.applicant_row_id = a._id
        WHERE
            m.applicant_row_id IS NULL
            OR m.source_run_id IS DISTINCT FROM a._run_id
    ),
    hashed AS (
        SELECT
            c.applicant_row_id,
            encode(hmac(lower(trim(c.name_plain)), hmac_key, 'sha256'), 'hex') AS name_hash,
            encode(hmac(lower(trim(c.name_kana_plain)), hmac_key, 'sha256'), 'hex') AS name_kana_hash,
            encode(hmac(regexp_replace(c.phone_plain, '[^0-9]', '', 'g'), hmac_key, 'sha256'), 'hex') AS phone_hash,
            encode(hmac(lower(trim(c.email_plain)), hmac_key, 'sha256'), 'hex') AS email_hash,
            encode(hmac(lower(trim(c.address_plain)), hmac_key, 'sha256'), 'hex') AS address_hash,
            encode(hmac(trim(c.applicant_id_plain), hmac_key, 'sha256'), 'hex') AS applicant_id_hash,
            encode(hmac(trim(c.applicant_no_plain), hmac_key, 'sha256'), 'hex') AS applicant_no_hash,
            c.name_plain,
            c.name_kana_plain,
            c.phone_plain,
            c.email_plain,
            c.address_plain,
            c.applicant_id_plain,
            c.applicant_no_plain,
            c.source_run_id
        FROM candidate c
    ),
    encryption_delta AS (
        SELECT h.*
        FROM hashed h
        LEFT JOIN secure.applicant_pii_map m
            ON m.applicant_row_id = h.applicant_row_id
        WHERE
            m.applicant_row_id IS NULL
            OR m."氏名_hash" IS DISTINCT FROM h.name_hash
            OR m."氏名かな_hash" IS DISTINCT FROM h.name_kana_hash
            OR m."電話番号_hash" IS DISTINCT FROM h.phone_hash
            OR m."メール_hash" IS DISTINCT FROM h.email_hash
            OR m."住所_hash" IS DISTINCT FROM h.address_hash
            OR m."応募者ID_hash" IS DISTINCT FROM h.applicant_id_hash
            OR m."応募者NO_hash" IS DISTINCT FROM h.applicant_no_hash
    ),
    upserted AS (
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
            d.applicant_row_id,
            d.name_hash,
            d.name_kana_hash,
            d.phone_hash,
            d.email_hash,
            d.address_hash,
            d.applicant_id_hash,
            d.applicant_no_hash,
            pgp_sym_encrypt(d.name_plain, enc_key),
            pgp_sym_encrypt(d.name_kana_plain, enc_key),
            pgp_sym_encrypt(d.phone_plain, enc_key),
            pgp_sym_encrypt(d.email_plain, enc_key),
            pgp_sym_encrypt(d.address_plain, enc_key),
            pgp_sym_encrypt(d.applicant_id_plain, enc_key),
            pgp_sym_encrypt(d.applicant_no_plain, enc_key),
            d.source_run_id,
            now()
        FROM encryption_delta d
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
            updated_at = now()
        RETURNING applicant_row_id
    )
    UPDATE secure.applicant_pii_map m
    SET
        source_run_id = h.source_run_id,
        updated_at = now()
    FROM hashed h
    WHERE
        m.applicant_row_id = h.applicant_row_id
        AND NOT EXISTS (
            SELECT 1
            FROM upserted u
            WHERE u.applicant_row_id = h.applicant_row_id
        )
        AND m.source_run_id IS DISTINCT FROM h.source_run_id;
END;
$$;

COMMENT ON FUNCTION secure.refresh_applicant_pii_map(TEXT, TEXT) IS
'Refresh secure hash/encrypted mapping from raw.applicant_raw with delta updates. Keys must be supplied by caller.';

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