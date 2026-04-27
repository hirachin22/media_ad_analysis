CREATE SCHEMA IF NOT EXISTS dim;
CREATE SCHEMA IF NOT EXISTS stg;
CREATE SCHEMA IF NOT EXISTS mart;

CREATE TABLE IF NOT EXISTS dim.media_bucket_rule (
    rule_id BIGSERIAL PRIMARY KEY,
    source_domain TEXT NOT NULL CHECK (source_domain IN ('applicant', 'ad_cost')),
    match_field TEXT NOT NULL,
    match_type TEXT NOT NULL DEFAULT 'exact' CHECK (match_type IN ('exact', 'prefix', 'contains', 'regex')),
    match_value TEXT NOT NULL,
    media_major TEXT NOT NULL DEFAULT 'unknown',
    media_middle TEXT NOT NULL DEFAULT 'unknown',
    media_bucket TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    valid_from DATE NOT NULL DEFAULT DATE '2000-01-01',
    valid_to DATE,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_media_bucket_rule_nk
    ON dim.media_bucket_rule (source_domain, match_field, match_type, match_value, valid_from);

CREATE INDEX IF NOT EXISTS ix_media_bucket_rule_active
    ON dim.media_bucket_rule (source_domain, is_active, priority);

CREATE TABLE IF NOT EXISTS dim.media_bucket_classification (
    classification_id BIGSERIAL PRIMARY KEY,
    media_bucket TEXT NOT NULL,
    media_major TEXT NOT NULL,
    media_middle TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    valid_from DATE NOT NULL DEFAULT DATE '2000-01-01',
    valid_to DATE,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_media_bucket_classification_nk
    ON dim.media_bucket_classification (media_bucket, valid_from);

CREATE INDEX IF NOT EXISTS ix_media_bucket_classification_active
    ON dim.media_bucket_classification (is_active, priority, media_bucket);

CREATE TABLE IF NOT EXISTS dim.findin_job_bucket_rule (
    rule_id BIGSERIAL PRIMARY KEY,
    match_field TEXT NOT NULL CHECK (match_field IN ('職業', '職業_元', '現在の職業', '国籍')),
    match_type TEXT NOT NULL DEFAULT 'exact' CHECK (match_type IN ('exact', 'prefix', 'contains', 'regex')),
    match_value TEXT NOT NULL,
    job_bucket TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    valid_from DATE NOT NULL DEFAULT DATE '2000-01-01',
    valid_to DATE,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_findin_job_bucket_rule_nk
    ON dim.findin_job_bucket_rule (match_field, match_type, match_value, valid_from);

CREATE INDEX IF NOT EXISTS ix_findin_job_bucket_rule_active
    ON dim.findin_job_bucket_rule (is_active, priority, match_field);

CREATE TABLE IF NOT EXISTS dim.store_key_map (
    map_id BIGSERIAL PRIMARY KEY,
    source_domain TEXT NOT NULL CHECK (source_domain IN ('applicant', 'ad_cost')),
    source_store_code TEXT,
    source_store_name TEXT,
    canonical_store_code TEXT NOT NULL,
    canonical_store_name TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    valid_from DATE NOT NULL DEFAULT DATE '2000-01-01',
    valid_to DATE,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_store_key_map_nk
    ON dim.store_key_map (
        source_domain,
        COALESCE(source_store_code, ''),
        COALESCE(source_store_name, ''),
        valid_from
    );

CREATE INDEX IF NOT EXISTS ix_store_key_map_active
    ON dim.store_key_map (source_domain, is_active);

-- UNLOGGED: table is fully rebuilt by refresh_bucketed_mart.sql; WAL overhead unnecessary.
CREATE UNLOGGED TABLE IF NOT EXISTS stg.applicant_bucketed (
    applicant_row_id BIGINT PRIMARY KEY
        REFERENCES raw.applicant_raw(_id) ON DELETE CASCADE,
    applicant_id TEXT,
    applicant_no TEXT,
    applied_at TIMESTAMP,
    ym DATE NOT NULL,
    source_store_code TEXT,
    source_store_name TEXT,
    canonical_store_code TEXT,
    canonical_store_name TEXT,
    media_major TEXT NOT NULL DEFAULT 'unknown',
    media_middle TEXT NOT NULL DEFAULT 'unknown',
    media_bucket TEXT NOT NULL DEFAULT 'unknown',
    status TEXT,
    is_duplicate SMALLINT NOT NULL DEFAULT 0 CHECK (is_duplicate IN (0, 1)),
    applicants_total SMALLINT NOT NULL DEFAULT 1 CHECK (applicants_total IN (0, 1)),
    applicants_effective SMALLINT NOT NULL DEFAULT 0 CHECK (applicants_effective IN (0, 1)),
    interviews_set SMALLINT NOT NULL DEFAULT 0 CHECK (interviews_set IN (0, 1)),
    interviews_done SMALLINT NOT NULL DEFAULT 0 CHECK (interviews_done IN (0, 1)),
    hires SMALLINT NOT NULL DEFAULT 0 CHECK (hires IN (0, 1)),
    source_file TEXT,
    run_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_applicant_bucketed_ym_store_media
    ON stg.applicant_bucketed (ym, canonical_store_code, media_major, media_middle, media_bucket);

CREATE INDEX IF NOT EXISTS ix_applicant_bucketed_source_store
    ON stg.applicant_bucketed (source_store_code);

-- UNLOGGED: table is fully rebuilt by refresh_bucketed_mart.sql; WAL overhead unnecessary.
CREATE UNLOGGED TABLE IF NOT EXISTS stg.ad_cost_bucketed (
    ad_cost_row_id BIGINT PRIMARY KEY
        REFERENCES raw.ad_cost_raw(_id) ON DELETE CASCADE,
    request_no TEXT,
    posted_date DATE,
    ym DATE NOT NULL,
    source_store_code TEXT,
    source_store_name TEXT,
    canonical_store_code TEXT,
    canonical_store_name TEXT,
    media_major TEXT NOT NULL DEFAULT 'unknown',
    media_middle TEXT NOT NULL DEFAULT 'unknown',
    media_bucket TEXT NOT NULL DEFAULT 'unknown',
    supplier_name TEXT,
    medium_name TEXT,
    ad_cost NUMERIC(14, 2) NOT NULL DEFAULT 0,
    source_file TEXT,
    run_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_ad_cost_bucketed_ym_store_media
    ON stg.ad_cost_bucketed (ym, canonical_store_code, media_major, media_middle, media_bucket);

CREATE INDEX IF NOT EXISTS ix_ad_cost_bucketed_source_store
    ON stg.ad_cost_bucketed (source_store_code);

-- UNLOGGED: rebuilt each refresh; no WAL needed.
CREATE UNLOGGED TABLE IF NOT EXISTS mart.applicant_monthly (
    ym DATE NOT NULL,
    canonical_store_code TEXT NOT NULL DEFAULT 'UNKNOWN',
    media_major TEXT NOT NULL DEFAULT 'unknown',
    media_middle TEXT NOT NULL DEFAULT 'unknown',
    media_bucket TEXT NOT NULL DEFAULT 'unknown',
    applicants_total INTEGER NOT NULL DEFAULT 0,
    applicants_effective INTEGER NOT NULL DEFAULT 0,
    interviews_set INTEGER NOT NULL DEFAULT 0,
    interviews_done INTEGER NOT NULL DEFAULT 0,
    hires INTEGER NOT NULL DEFAULT 0,
    refreshed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ym, canonical_store_code, media_major, media_middle, media_bucket)
);

-- UNLOGGED: rebuilt each refresh; no WAL needed.
CREATE UNLOGGED TABLE IF NOT EXISTS mart.ad_cost_monthly (
    ym DATE NOT NULL,
    canonical_store_code TEXT NOT NULL DEFAULT 'UNKNOWN',
    media_major TEXT NOT NULL DEFAULT 'unknown',
    media_middle TEXT NOT NULL DEFAULT 'unknown',
    media_bucket TEXT NOT NULL DEFAULT 'unknown',
    ad_cost_total NUMERIC(14, 2) NOT NULL DEFAULT 0,
    line_count INTEGER NOT NULL DEFAULT 0,
    refreshed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ym, canonical_store_code, media_major, media_middle, media_bucket)
);

-- UNLOGGED: rebuilt each refresh; no WAL needed.
CREATE UNLOGGED TABLE IF NOT EXISTS mart.applicant_ad_cost_monthly (
    ym DATE NOT NULL,
    canonical_store_code TEXT NOT NULL DEFAULT 'UNKNOWN',
    media_major TEXT NOT NULL DEFAULT 'unknown',
    media_middle TEXT NOT NULL DEFAULT 'unknown',
    media_bucket TEXT NOT NULL DEFAULT 'unknown',
    applicants_total INTEGER NOT NULL DEFAULT 0,
    applicants_effective INTEGER NOT NULL DEFAULT 0,
    interviews_set INTEGER NOT NULL DEFAULT 0,
    interviews_done INTEGER NOT NULL DEFAULT 0,
    hires INTEGER NOT NULL DEFAULT 0,
    ad_cost_total NUMERIC(14, 2) NOT NULL DEFAULT 0,
    cpa_per_applicant NUMERIC(14, 2),
    cpa_per_hire NUMERIC(14, 2),
    refreshed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ym, canonical_store_code, media_major, media_middle, media_bucket)
);
