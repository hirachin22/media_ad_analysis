from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT_DIR / ".env"

if ENV_PATH.exists():
    load_dotenv(ENV_PATH)


def _to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _to_csv_list(value: str | None, default: list[str]) -> list[str]:
    if not value:
        return default
    items = [item.strip() for item in value.split(",")]
    return [item for item in items if item]


def _resolve_path(path_str: str, fallback_relative: str) -> Path:
    raw_path = path_str or fallback_relative
    expanded_path = os.path.expanduser(os.path.expandvars(raw_path))
    path = Path(expanded_path)
    return path if path.is_absolute() else (ROOT_DIR / path).resolve()


@dataclass(frozen=True)
class AppSettings:
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str

    download_dir: str
    raw_applicant_dir: str
    raw_cost_dir: str
    processed_dir: str
    dropbox_inbox_dir: str
    dropbox_export_dir: str
    dropbox_archive_dir: str
    log_dir: str
    state_dir: str
    sql_dir: str
    master_dir: str
    master_findin_media_bucket_file: str
    master_bi_media_bucket_file: str
    master_media_classification_file: str
    master_findin_job_bucket_file: str
    master_store_key_map_file: str
    master_store_list_file: str

    selenium_base_url: str
    selenium_login_url: str
    selenium_jom_base_url: str
    selenium_jom_login_url: str
    selenium_username: str
    selenium_password: str
    selenium_findin_username: str
    selenium_findin_password: str
    selenium_jom_username: str
    selenium_jom_password: str
    selenium_headless: bool
    selenium_site_name: str

    findin_raw_table: str
    findin_clean_table: str
    findin_clean_table_if_exists: str
    dropbox_table: str  # JOM広告費もこのテーブル（raw.ad_cost_raw）に投入する
    dropbox_table_if_exists: str
    stg_applicant_bucketed_table: str
    stg_ad_cost_bucketed_table: str
    mart_applicant_monthly_table: str
    mart_ad_cost_monthly_table: str
    mart_applicant_ad_cost_monthly_table: str
    dim_media_bucket_rule_table: str
    dim_media_bucket_classification_table: str
    dim_findin_job_bucket_rule_table: str
    dim_store_key_map_table: str
    store_master_table: str
    secure_applicant_pii_map_table: str
    applicant_mask_hmac_key: str
    applicant_mask_enc_key: str
    applicant_mask_hmac_credential_target: str
    applicant_mask_enc_credential_target: str
    dropbox_required_columns: list[str]
    mart_refresh_sql_files: list[str]
    view_sql_files: list[str]
    powerquery_view_name: str
    powerquery_export_filename: str
    powerquery_group_by_view_name: str
    powerquery_group_by_export_filename: str
    powerquery_findin_cleaned_view_name: str
    powerquery_findin_cleaned_export_filename: str
    findin_required_columns: list[str]
    zaiseki_target_table: str
    zaiseki_goal_dir: str
    zaiseki_monthly_dir: str
    zaiseki_export_csv_path: str

    @property
    def db_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def download_dir_path(self) -> Path:
        return _resolve_path(self.download_dir, "data/raw")

    @property
    def raw_applicant_dir_path(self) -> Path:
        return _resolve_path(self.raw_applicant_dir, "data/raw_applicant")

    @property
    def raw_cost_dir_path(self) -> Path:
        return _resolve_path(self.raw_cost_dir, "data/raw_cost")

    @property
    def processed_dir_path(self) -> Path:
        return _resolve_path(self.processed_dir, "data/processed")

    @property
    def dropbox_inbox_dir_path(self) -> Path:
        return _resolve_path(self.dropbox_inbox_dir, "data/dropbox/inbox")

    @property
    def dropbox_export_dir_path(self) -> Path:
        return _resolve_path(self.dropbox_export_dir, "data/dropbox/export")

    @property
    def dropbox_archive_dir_path(self) -> Path:
        return _resolve_path(self.dropbox_archive_dir, "data/dropbox/archive")

    @property
    def log_dir_path(self) -> Path:
        return _resolve_path(self.log_dir, "output/logs")

    @property
    def state_dir_path(self) -> Path:
        return _resolve_path(self.state_dir, "output/state")

    @property
    def sql_dir_path(self) -> Path:
        return _resolve_path(self.sql_dir, "toridoll_pg_sql/sql")

    @property
    def master_dir_path(self) -> Path:
        return _resolve_path(self.master_dir, "excel/transformation_masters")

    @property
    def master_findin_media_bucket_path(self) -> Path:
        return self.master_dir_path / self.master_findin_media_bucket_file

    @property
    def master_bi_media_bucket_path(self) -> Path:
        return self.master_dir_path / self.master_bi_media_bucket_file

    @property
    def master_media_classification_path(self) -> Path:
        return self.master_dir_path / self.master_media_classification_file

    @property
    def master_findin_job_bucket_path(self) -> Path:
        preferred = self.master_dir_path / self.master_findin_job_bucket_file
        if preferred.exists():
            return preferred

        for fallback_name in ("FI職業くくり変換マスタ.xlsx", "Findin職業くくり変換マスタ.xlsx"):
            fallback = self.master_dir_path / fallback_name
            if fallback.exists():
                return fallback

        discovered = sorted(self.master_dir_path.glob("*職業くくり*マスタ*.xlsx"))
        if discovered:
            return discovered[0]

        return preferred

    @property
    def master_store_key_map_path(self) -> Path:
        return self.master_dir_path / self.master_store_key_map_file

    @property
    def master_store_list_path(self) -> Path:
        return self.master_dir_path / self.master_store_list_file

    @property
    def zaiseki_goal_dir_path(self) -> Path:
        return _resolve_path(self.zaiseki_goal_dir, "data/raw_zaiseki/goal")

    @property
    def zaiseki_monthly_dir_path(self) -> Path:
        return _resolve_path(self.zaiseki_monthly_dir, "data/raw_zaiseki/monthly")

    @property
    def zaiseki_export_csv_path_value(self) -> Path | None:
        """設定があれば加工済みCSVの出力先パスを返す。空なら None。"""
        if not self.zaiseki_export_csv_path:
            return None
        return _resolve_path(self.zaiseki_export_csv_path, "data/processed/在籍目標データ.csv")

    def get_site_credentials(self, site_name: str) -> tuple[str, str]:
        normalized = site_name.strip().lower()
        if normalized == "findin":
            username = self.selenium_findin_username or self.selenium_username
            password = self.selenium_findin_password or self.selenium_password
            return username, password
        if normalized == "jom":
            username = self.selenium_jom_username or self.selenium_username
            password = self.selenium_jom_password or self.selenium_password
            return username, password
        return self.selenium_username, self.selenium_password

    def ensure_directories(self) -> None:
        directories = [
            self.download_dir_path,
            self.raw_applicant_dir_path,
            self.raw_cost_dir_path,
            self.processed_dir_path,
            self.dropbox_inbox_dir_path,
            self.dropbox_export_dir_path,
            self.dropbox_archive_dir_path,
            self.master_dir_path,
            self.log_dir_path,
            self.state_dir_path,
            self.zaiseki_goal_dir_path,
            self.zaiseki_monthly_dir_path,
        ]
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls) -> "AppSettings":
        return cls(
            db_host=os.getenv("DB_HOST", "localhost"),
            db_port=int(os.getenv("DB_PORT", "5432")),
            db_name=os.getenv("DB_NAME", "media_ad_analysis"),
            db_user=os.getenv("DB_USER", "postgres"),
            db_password=os.getenv("DB_PASSWORD", ""),
            download_dir=os.getenv("DOWNLOAD_DIR", "data/raw"),
            raw_applicant_dir=os.getenv("RAW_APPLICANT_DIR", "data/raw_applicant"),
            raw_cost_dir=os.getenv("RAW_COST_DIR", "data/raw_cost"),
            processed_dir=os.getenv("PROCESSED_DIR", "data/processed"),
            dropbox_inbox_dir=os.getenv("DROPBOX_INBOX_DIR", "data/dropbox/inbox"),
            dropbox_export_dir=os.getenv("DROPBOX_EXPORT_DIR", "data/dropbox/export"),
            dropbox_archive_dir=os.getenv("DROPBOX_ARCHIVE_DIR", "data/dropbox/archive"),
            log_dir=os.getenv("LOG_DIR", "output/logs"),
            state_dir=os.getenv("STATE_DIR", "output/state"),
            sql_dir=os.getenv("SQL_DIR", "toridoll_pg_sql/sql"),
            master_dir=os.getenv("MASTER_DIR", "excel/transformation_masters"),
            master_findin_media_bucket_file=os.getenv(
                "MASTER_FINDIN_MEDIA_BUCKET_FILE",
                "Findin媒体くくり変換マスタ.xlsx",
            ),
            master_bi_media_bucket_file=os.getenv(
                "MASTER_BI_MEDIA_BUCKET_FILE",
                "BI媒体くくり変換マスタ.xlsx",
            ),
            master_media_classification_file=os.getenv(
                "MASTER_MEDIA_CLASSIFICATION_FILE",
                "媒体くくり変換_大分類_中分類マスタ.xlsx",
            ),
            master_findin_job_bucket_file=os.getenv(
                "MASTER_FINDIN_JOB_BUCKET_FILE",
                "FI職業くくり変換マスタ.xlsx",
            ),
            master_store_key_map_file=os.getenv(
                "MASTER_STORE_KEY_MAP_FILE",
                "store_key_map.xlsx",
            ),
            master_store_list_file=os.getenv(
                "MASTER_STORE_LIST_FILE",
                "store_master.xlsx",
            ),
            selenium_base_url=os.getenv("SELENIUM_BASE_URL", ""),
            selenium_login_url=os.getenv("SELENIUM_LOGIN_URL", ""),
            selenium_jom_base_url=os.getenv("SELENIUM_JOM_BASE_URL", ""),
            selenium_jom_login_url=os.getenv("SELENIUM_JOM_LOGIN_URL", ""),
            selenium_username=os.getenv("SELENIUM_USERNAME", ""),
            selenium_password=os.getenv("SELENIUM_PASSWORD", ""),
            selenium_findin_username=os.getenv("SELENIUM_FINDIN_USERNAME", ""),
            selenium_findin_password=os.getenv("SELENIUM_FINDIN_PASSWORD", ""),
            selenium_jom_username=os.getenv("SELENIUM_JOM_USERNAME", ""),
            selenium_jom_password=os.getenv("SELENIUM_JOM_PASSWORD", ""),
            selenium_headless=_to_bool(os.getenv("SELENIUM_HEADLESS"), default=True),
            selenium_site_name=os.getenv("SELENIUM_SITE_NAME", "findin"),
            findin_raw_table=os.getenv("FINDIN_RAW_TABLE", "raw.applicant_raw"),
            findin_clean_table=os.getenv("FINDIN_CLEAN_TABLE", "stg.findin_legacy"),
            findin_clean_table_if_exists=os.getenv("FINDIN_CLEAN_TABLE_IF_EXISTS", "replace"),
            dropbox_table=os.getenv("DROPBOX_TABLE", "raw.ad_cost_raw"),
            dropbox_table_if_exists=os.getenv("DROPBOX_TABLE_IF_EXISTS", "append"),
            stg_applicant_bucketed_table=os.getenv(
                "STG_APPLICANT_BUCKETED_TABLE",
                "stg.applicant_bucketed",
            ),
            stg_ad_cost_bucketed_table=os.getenv(
                "STG_AD_COST_BUCKETED_TABLE",
                "stg.ad_cost_bucketed",
            ),
            mart_applicant_monthly_table=os.getenv(
                "MART_APPLICANT_MONTHLY_TABLE",
                "mart.applicant_monthly",
            ),
            mart_ad_cost_monthly_table=os.getenv(
                "MART_AD_COST_MONTHLY_TABLE",
                "mart.ad_cost_monthly",
            ),
            mart_applicant_ad_cost_monthly_table=os.getenv(
                "MART_APPLICANT_AD_COST_MONTHLY_TABLE",
                "mart.applicant_ad_cost_monthly",
            ),
            dim_media_bucket_rule_table=os.getenv(
                "DIM_MEDIA_BUCKET_RULE_TABLE",
                "dim.media_bucket_rule",
            ),
            dim_media_bucket_classification_table=os.getenv(
                "DIM_MEDIA_BUCKET_CLASSIFICATION_TABLE",
                "dim.media_bucket_classification",
            ),
            dim_findin_job_bucket_rule_table=os.getenv(
                "DIM_FINDIN_JOB_BUCKET_RULE_TABLE",
                "dim.findin_job_bucket_rule",
            ),
            dim_store_key_map_table=os.getenv(
                "DIM_STORE_KEY_MAP_TABLE",
                "dim.store_key_map",
            ),
            store_master_table=os.getenv(
                "STORE_MASTER_TABLE",
                "dim.store",
            ),
            secure_applicant_pii_map_table=os.getenv(
                "SECURE_APPLICANT_PII_MAP_TABLE",
                "secure.applicant_pii_map",
            ),
            applicant_mask_hmac_key=os.getenv("APPLICANT_MASK_HMAC_KEY", ""),
            applicant_mask_enc_key=os.getenv("APPLICANT_MASK_ENC_KEY", ""),
            applicant_mask_hmac_credential_target=os.getenv(
                "APPLICANT_MASK_HMAC_CRED_TARGET",
                "media_ad_analysis/prd/HMAC_KEY",
            ),
            applicant_mask_enc_credential_target=os.getenv(
                "APPLICANT_MASK_ENC_CRED_TARGET",
                "media_ad_analysis/prd/ENC_KEY",
            ),
            dropbox_required_columns=_to_csv_list(
                os.getenv("DROPBOX_REQUIRED_COLUMNS"),
                ["申請番号", "店舗コード", "取引先名", "掲載媒体名", "掲載日"],
            ),
            mart_refresh_sql_files=_to_csv_list(
                os.getenv("MART_REFRESH_SQL_FILES"),
                ["refresh_bucketed_mart.sql"],
            ),
            view_sql_files=_to_csv_list(
                os.getenv("VIEW_SQL_FILES"),
                [
                    "vw_mart_findin_cleaned.sql",
                    "vw_mart_applicant_step4_enriched.sql",
                    "vw_mart_applicant_step5_monthly_bucket.sql",
                    "vw_mart_ad_cost_step2_normalized.sql",
                    "vw_mart_ad_cost_step3_monthly_bucket.sql",
                    "vw_mart_applicant_ad_cost_with_store.sql",
                    "vw_mart_applicant_ad_cost_with_store_group_by.sql",
                ],
            ),
            powerquery_view_name=os.getenv("POWERQUERY_VIEW_NAME", "vw_mart_applicant_ad_cost_with_store"),
            powerquery_export_filename=os.getenv(
                "POWERQUERY_EXPORT_FILENAME",
                "vw_mart_applicant_ad_cost_with_store.csv",
            ),
            powerquery_group_by_view_name=os.getenv(
                "POWERQUERY_GROUP_BY_VIEW_NAME",
                "vw_mart_applicant_ad_cost_with_store_group_by",
            ),
            powerquery_group_by_export_filename=os.getenv(
                "POWERQUERY_GROUP_BY_EXPORT_FILENAME",
                "vw_mart_applicant_ad_cost_with_store_group_by.csv",
            ),
            powerquery_findin_cleaned_view_name=os.getenv(
                "POWERQUERY_FINDIN_CLEANED_VIEW_NAME",
                "vw_mart_findin_cleaned",
            ),
            powerquery_findin_cleaned_export_filename=os.getenv(
                "POWERQUERY_FINDIN_CLEANED_EXPORT_FILENAME",
                "vw_mart_findin_cleaned.csv",
            ),
            findin_required_columns=_to_csv_list(
                os.getenv("FINDIN_REQUIRED_COLUMNS"),
                ["応募者ID", "店舗コード", "応募日時"],
            ),
            zaiseki_target_table=os.getenv("ZAISEKI_TARGET_TABLE", "raw.zaiseki_target_raw"),
            zaiseki_goal_dir=os.getenv("ZAISEKI_GOAL_DIR", "data/raw_zaiseki/goal"),
            zaiseki_monthly_dir=os.getenv("ZAISEKI_MONTHLY_DIR", "data/raw_zaiseki/monthly"),
            zaiseki_export_csv_path=os.getenv(
                "ZAISEKI_EXPORT_CSV_PATH",
                "data/processed/在籍目標データ.csv",
            ),
        )
