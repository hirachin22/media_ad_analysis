from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pandas as pd
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .csv_transformer import add_metadata_columns, normalize_column_names, read_csv_with_fallback, trim_string_columns
from .settings import AppSettings


def split_schema_table(table_name: str) -> tuple[str, str]:
    if "." in table_name:
        schema, table = table_name.split(".", 1)
        return schema, table
    return "public", table_name


class DatabasePipeline:
    _APPLICANT_RAW_KEY_COLUMNS = ("応募者ID", "応募者NO")
    _AD_COST_KEY_COLUMNS = ("申請番号", "店舗コード")

    _RAW_COLUMN_ALIASES = {
        "応募者No": "応募者NO",
        "勤務希望ブランド": "勤務地希望ブランド",
        "勤務希望店舗": "勤務地希望店舗",
        "テレビCMが応募のきっかけとなりましたか？": "テレビCMが応募のきっかけ？",
        "何を見て応募しましたか（～230302）": "何を見て応募しましたか（〜230302）",
    }

    # 広告費（JOM原稿料金）ファイル取込時の列名別名
    # 元Excelの列名 -> raw.ad_cost_raw のDB列名
    # CSM店舗コード / CSM.店舗コード はいずれも 店舗コード（DB列名）へ統合する
    _AD_COST_COLUMN_ALIASES = {
        "CSM店舗コード": "店舗コード",
        "CSM.店舗コード": "店舗コード",
        "媒体大くくり": "媒体くくり",
        "媒体くくり(店舗費用)": "媒体くくり",
        "請求着更新日時": "請求末更新日",
        "請求確更新日時": "請求確更新日",
    }

    def __init__(self, settings: AppSettings, logger: logging.Logger) -> None:
        self.settings = settings
        self.logger = logger
        self.engine: Engine = create_engine(settings.db_url, pool_pre_ping=True)

    def ensure_schemas(self) -> None:
        targets = {
            "raw",
            "stg",
            "mart",
            "dim",
            "secure",
            split_schema_table(self.settings.findin_raw_table)[0],
            split_schema_table(self.settings.findin_clean_table)[0],
            split_schema_table(self.settings.dropbox_table)[0],
            split_schema_table(self.settings.stg_applicant_bucketed_table)[0],
            split_schema_table(self.settings.stg_ad_cost_bucketed_table)[0],
            split_schema_table(self.settings.mart_applicant_monthly_table)[0],
            split_schema_table(self.settings.mart_ad_cost_monthly_table)[0],
            split_schema_table(self.settings.mart_applicant_ad_cost_monthly_table)[0],
            split_schema_table(self.settings.dim_media_bucket_rule_table)[0],
            split_schema_table(self.settings.dim_media_bucket_classification_table)[0],
            split_schema_table(self.settings.dim_findin_job_bucket_rule_table)[0],
            split_schema_table(self.settings.dim_store_key_map_table)[0],
            split_schema_table(self.settings.store_master_table)[0],
            split_schema_table(self.settings.secure_applicant_pii_map_table)[0],
        }
        with self.engine.begin() as conn:
            for schema in sorted(targets):
                conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))

            job_schema, job_table = split_schema_table(self.settings.dim_findin_job_bucket_rule_table)
            conn.execute(
                text(
                    f"""
                    CREATE TABLE IF NOT EXISTS "{job_schema}"."{job_table}" (
                        rule_id BIGSERIAL PRIMARY KEY,
                        match_field TEXT NOT NULL CHECK (match_field IN ('職業', '職業_元', '現在の職業')),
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
                    )
                    """
                )
            )
            conn.execute(
                text(
                    f"""
                    CREATE UNIQUE INDEX IF NOT EXISTS "ux_{job_table}_nk"
                    ON "{job_schema}"."{job_table}" (match_field, match_type, match_value, valid_from)
                    """
                )
            )
            conn.execute(
                text(
                    f"""
                    CREATE INDEX IF NOT EXISTS "ix_{job_table}_active"
                    ON "{job_schema}"."{job_table}" (is_active, priority, match_field)
                    """
                )
            )
        self.logger.info("必要スキーマを確認/作成: %s", ", ".join(sorted(targets)))

    def load_dataframe_to_table(
        self,
        df: pd.DataFrame,
        table_name: str,
        if_exists: str = "append",
        align_to_existing_schema: bool = False,
    ) -> None:
        schema, table = split_schema_table(table_name)
        if align_to_existing_schema and if_exists in {"append", "replace"}:
            df = self._align_dataframe_to_table(df, table_name, exclude_identity=False)

        self.logger.info("テーブル投入開始: %s (rows=%s, if_exists=%s)", table_name, len(df), if_exists)
        try:
            df.to_sql(
                name=table,
                con=self.engine,
                schema=schema,
                if_exists=if_exists,
                index=False,
                method="multi",
                chunksize=2000,
            )
        except SQLAlchemyError as exc:
            # View依存などでreplaceが失敗する既存運用を吸収し、appendへフォールバックする。
            if if_exists == "replace" and "DependentObjectsStillExist" in str(exc):
                self.logger.warning("replace失敗のためappendへフォールバック: %s", table_name)
                fallback_df = self._align_dataframe_to_table(df, table_name, exclude_identity=False)
                fallback_df.to_sql(
                    name=table,
                    con=self.engine,
                    schema=schema,
                    if_exists="append",
                    index=False,
                    method="multi",
                    chunksize=2000,
                )
            else:
                raise
        self.logger.info("テーブル投入完了: %s", table_name)

    def load_raw_csv_file(self, source_csv: Path, target_table: str, run_id: str) -> None:
        self.logger.info("Raw取込: %s -> %s", source_csv, target_table)
        raw_df = read_csv_with_fallback(source_csv)
        raw_df = normalize_column_names(raw_df)
        raw_df = raw_df.rename(columns=self._RAW_COLUMN_ALIASES)
        raw_df = add_metadata_columns(raw_df, source_csv, run_id)
        raw_df = self._align_dataframe_to_table(raw_df, target_table, exclude_identity=True)
        self.load_dataframe_with_composite_key_dedup(
            raw_df,
            target_table,
            key_columns=list(self._APPLICANT_RAW_KEY_COLUMNS),
            if_exists="append",
        )

    def load_ad_cost_file(self, source_file: Path, target_table: str, run_id: str) -> None:
        self.logger.info("広告費Raw取込: %s -> %s", source_file, target_table)
        raw_df = self._read_tabular_file(source_file)
        raw_df = normalize_column_names(raw_df)
        raw_df = trim_string_columns(raw_df)
        raw_df = self._apply_ad_cost_column_aliases(raw_df)
        raw_df = add_metadata_columns(raw_df, source_file, run_id)

        missing_keys = [column for column in self._AD_COST_KEY_COLUMNS if column not in raw_df.columns]
        if missing_keys:
            self.logger.warning(
                "広告費キー列が不足しているため追記モードで投入します: %s",
                ", ".join(missing_keys),
            )
            aligned_df = self._align_dataframe_to_table(raw_df, target_table, exclude_identity=True)
            self.load_dataframe_to_table(aligned_df, target_table, if_exists="append")
            return

        self.load_dataframe_with_composite_key_dedup(
            raw_df,
            target_table,
            key_columns=list(self._AD_COST_KEY_COLUMNS),
            if_exists="append",
            align_to_existing_schema=True,
            exclude_identity=True,
        )

    @staticmethod
    def _read_tabular_file(source_file: Path) -> pd.DataFrame:
        suffix = source_file.suffix.lower()
        if suffix in {".xlsx", ".xlsm", ".xls"}:
            return pd.read_excel(source_file)
        return read_csv_with_fallback(source_file)

    def _apply_ad_cost_column_aliases(self, df: pd.DataFrame) -> pd.DataFrame:
        """広告費ファイルの列名ゆれを raw.ad_cost_raw のDB列名に揃える。

        - 既にcanonical列が存在する場合は欠損のみ別名列で補完し、別名列はドロップする
        - canonical列が存在しない場合は単純にリネーム
        """
        working = df
        for source_col, canonical_col in self._AD_COST_COLUMN_ALIASES.items():
            if source_col not in working.columns:
                continue
            if canonical_col in working.columns:
                needs_fill = working[canonical_col].isna() | (working[canonical_col].astype(str).str.strip() == "")
                if needs_fill.any():
                    working.loc[needs_fill, canonical_col] = working.loc[needs_fill, source_col]
                working = working.drop(columns=[source_col])
            else:
                working = working.rename(columns={source_col: canonical_col})
            self.logger.info("広告費列名統合: %s を %s に統合", source_col, canonical_col)
        return working

    def load_dataframe_with_composite_key_dedup(
        self,
        df: pd.DataFrame,
        table_name: str,
        key_columns: list[str],
        if_exists: str = "append",
        align_to_existing_schema: bool = False,
        exclude_identity: bool = False,
    ) -> None:
        if df.empty:
            self.logger.info("投入対象データなし: %s", table_name)
            return

        working_df = df.copy()
        if align_to_existing_schema and if_exists in {"append", "replace"}:
            working_df = self._align_dataframe_to_table(working_df, table_name, exclude_identity=exclude_identity)

        if if_exists == "append":
            self._sync_rows_by_composite_keys(working_df, table_name, key_columns)
            return

        self.load_dataframe_to_table(
            working_df,
            table_name,
            if_exists=if_exists,
            align_to_existing_schema=False,
        )

    def replace_table_contents(self, df: pd.DataFrame, table_name: str) -> None:
        schema, table = split_schema_table(table_name)
        aligned_df = self._align_dataframe_to_table(df.copy(), table_name, exclude_identity=True)

        self.logger.info("テーブル全量入替開始: %s (rows=%s)", table_name, len(aligned_df))
        with self.engine.begin() as conn:
            conn.execute(text(f'TRUNCATE TABLE "{schema}"."{table}" RESTART IDENTITY'))
            if not aligned_df.empty:
                aligned_df.to_sql(
                    name=table,
                    con=conn,
                    schema=schema,
                    if_exists="append",
                    index=False,
                    method="multi",
                    chunksize=2000,
                )
        self.logger.info("テーブル全量入替完了: %s", table_name)

    def _align_dataframe_to_table(self, df: pd.DataFrame, table_name: str, exclude_identity: bool) -> pd.DataFrame:
        schema, table = split_schema_table(table_name)
        inspector = inspect(self.engine)
        column_defs = inspector.get_columns(table, schema=schema)
        table_columns = [col["name"] for col in column_defs]
        column_def_by_name = {col["name"]: col for col in column_defs}

        identity_columns: set[str] = set()
        if exclude_identity:
            pk_columns = set(inspector.get_pk_constraint(table, schema=schema).get("constrained_columns") or [])
            for column in column_defs:
                name = column["name"]
                if name == "_id":
                    identity_columns.add(name)
                    continue

                default_text = str(column.get("default") or "").lower()
                has_identity = column.get("identity") is not None
                has_sequence_default = "nextval(" in default_text

                if name in pk_columns and (has_identity or has_sequence_default):
                    identity_columns.add(name)

        target_columns: list[str] = []
        missing_required_columns: list[str] = []
        for col_name in table_columns:
            if col_name in identity_columns:
                continue

            if col_name in df.columns:
                target_columns.append(col_name)
                continue

            column_def = column_def_by_name[col_name]
            default_text = str(column_def.get("default") or "").strip()
            has_identity = column_def.get("identity") is not None
            is_nullable = bool(column_def.get("nullable", True))
            has_server_default = bool(default_text)

            # サーバー側で値が自動設定される列はINSERT対象から外し、DBデフォルトを使う。
            if exclude_identity and (has_identity or has_server_default):
                continue

            # 非NULLかつデフォルトがない列だけは欠損を明示エラーにする。
            if (not is_nullable) and (not has_server_default):
                missing_required_columns.append(col_name)

        if missing_required_columns:
            raise ValueError(
                f"テーブル投入に必要な列が不足しています: {table_name} -> {', '.join(missing_required_columns)}"
            )

        extra_columns = [col for col in df.columns if col not in table_columns]
        if extra_columns:
            self.logger.info("Raw取込時に未定義列を除外: %s", ", ".join(extra_columns))

        return df[target_columns]

    def _sync_rows_by_composite_keys(
        self,
        df: pd.DataFrame,
        table_name: str,
        key_columns: list[str],
    ) -> None:
        missing_columns = [column for column in key_columns if column not in df.columns]
        if missing_columns:
            joined = ", ".join(missing_columns)
            raise ValueError(f"重複判定キー列が存在しません: {joined}")

        schema, table = split_schema_table(table_name)
        inspector = inspect(self.engine)
        table_columns = [col["name"] for col in inspector.get_columns(table, schema=schema)]
        target_columns = [col for col in table_columns if col != "_id"]

        working_df = df.copy()
        for col in target_columns:
            if col not in working_df.columns:
                working_df[col] = None
        working_df = working_df[target_columns]

        helper_columns: list[str] = []
        for idx, column in enumerate(key_columns):
            helper_col = f"__sync_key_{idx}"
            working_df[helper_col] = working_df[column].map(self._normalize_key_value)
            helper_columns.append(helper_col)

        key_valid_mask = working_df[helper_columns].notna().all(axis=1)
        keyed_df = working_df.loc[key_valid_mask].copy()
        missing_key_df = working_df.loc[~key_valid_mask].copy()
        rows_without_keys = len(missing_key_df)

        if not keyed_df.empty:
            keyed_df = keyed_df.drop_duplicates(subset=helper_columns, keep="last")

        keyed_df = keyed_df.drop(columns=helper_columns)
        missing_key_df = missing_key_df.drop(columns=helper_columns)

        source_files = self._collect_source_files(working_df)
        stage_table_name = f"_{table}_sync_stage_{uuid4().hex[:8]}"
        quoted_schema = self._quote_identifier(schema)
        quoted_table = self._quote_identifier(table)
        quoted_stage = self._quote_identifier(stage_table_name)

        key_match = self._build_key_match_sql("t", "s", key_columns)
        key_valid_target = self._build_key_valid_sql("t", key_columns)

        update_count = 0
        insert_count = 0
        delete_count = 0

        with self.engine.begin() as conn:
            if not keyed_df.empty:
                keyed_df.to_sql(
                    name=stage_table_name,
                    con=conn,
                    schema=schema,
                    if_exists="replace",
                    index=False,
                    method="multi",
                    chunksize=2000,
                )

                set_columns = [col for col in target_columns]
                set_clause = ", ".join(
                    f'{self._quote_identifier(col)} = s.{self._quote_identifier(col)}' for col in set_columns
                )
                update_sql = (
                    f"UPDATE {quoted_schema}.{quoted_table} AS t "
                    f"SET {set_clause} "
                    f"FROM {quoted_schema}.{quoted_stage} AS s "
                    f"WHERE {key_match}"
                )
                update_count = conn.execute(text(update_sql)).rowcount or 0

                column_list = ", ".join(self._quote_identifier(col) for col in target_columns)
                select_list = ", ".join(f's.{self._quote_identifier(col)}' for col in target_columns)
                insert_sql = (
                    f"INSERT INTO {quoted_schema}.{quoted_table} ({column_list}) "
                    f"SELECT {select_list} "
                    f"FROM {quoted_schema}.{quoted_stage} AS s "
                    f"WHERE NOT EXISTS ("
                    f"SELECT 1 FROM {quoted_schema}.{quoted_table} AS t WHERE {key_match}"
                    f")"
                )
                insert_count = conn.execute(text(insert_sql)).rowcount or 0

            if source_files and "_source_file" in target_columns:
                for source_file in source_files:
                    if keyed_df.empty:
                        delete_sql = (
                            f"DELETE FROM {quoted_schema}.{quoted_table} AS t "
                            f"WHERE t.\"_source_file\" = :source_file "
                            f"AND ({key_valid_target})"
                        )
                    else:
                        delete_sql = (
                            f"DELETE FROM {quoted_schema}.{quoted_table} AS t "
                            f"WHERE t.\"_source_file\" = :source_file "
                            f"AND ({key_valid_target}) "
                            f"AND NOT EXISTS ("
                            f"SELECT 1 FROM {quoted_schema}.{quoted_stage} AS s WHERE {key_match}"
                            f")"
                        )
                    delete_count += conn.execute(text(delete_sql), {"source_file": source_file}).rowcount or 0

                    delete_missing_key_sql = (
                        f"DELETE FROM {quoted_schema}.{quoted_table} AS t "
                        f"WHERE t.\"_source_file\" = :source_file "
                        f"AND NOT ({key_valid_target})"
                    )
                    delete_count += conn.execute(
                        text(delete_missing_key_sql),
                        {"source_file": source_file},
                    ).rowcount or 0

            if not missing_key_df.empty:
                missing_key_df.to_sql(
                    name=table,
                    con=conn,
                    schema=schema,
                    if_exists="append",
                    index=False,
                    method="multi",
                    chunksize=2000,
                )
                insert_count += len(missing_key_df)

            if not keyed_df.empty:
                conn.execute(text(f"DROP TABLE IF EXISTS {quoted_schema}.{quoted_stage}"))

        self.logger.info(
            "キー同期: %s (keys=%s, rows=%s, key有効=%s, key欠損=%s, 更新=%s, 追記=%s, 削除=%s)",
            table_name,
            "+".join(key_columns),
            len(df),
            len(keyed_df),
            rows_without_keys,
            update_count,
            insert_count,
            delete_count,
        )

    @staticmethod
    def _collect_source_files(df: pd.DataFrame) -> list[str]:
        if "_source_file" not in df.columns:
            return []
        source_series = df["_source_file"].map(lambda value: str(value).strip() if not pd.isna(value) else "")
        source_series = source_series[source_series != ""]
        return sorted(source_series.unique().tolist())

    def _build_key_match_sql(self, left_alias: str, right_alias: str, key_columns: list[str]) -> str:
        comparisons: list[str] = []
        for column in key_columns:
            quoted_col = self._quote_identifier(column)
            left_expr = f"BTRIM(CAST({left_alias}.{quoted_col} AS TEXT))"
            right_expr = f"BTRIM(CAST({right_alias}.{quoted_col} AS TEXT))"
            comparisons.append(f"{left_expr} = {right_expr}")
        return " AND ".join(comparisons)

    def _build_key_valid_sql(self, alias: str, key_columns: list[str]) -> str:
        checks: list[str] = []
        for column in key_columns:
            quoted_col = self._quote_identifier(column)
            checks.append(f"{alias}.{quoted_col} IS NOT NULL")
            checks.append(f"BTRIM(CAST({alias}.{quoted_col} AS TEXT)) <> ''")
        return " AND ".join(checks)

    @staticmethod
    def _normalize_key_value(value) -> str | None:
        if pd.isna(value):
            return None
        normalized = str(value).strip()
        if not normalized:
            return None
        return normalized

    @staticmethod
    def _quote_identifier(identifier: str) -> str:
        escaped = identifier.replace('"', '""')
        return f'"{escaped}"'

    def run_sql_files(self, sql_files: list[Path]) -> None:
        total_start = time.perf_counter()
        with self.engine.begin() as conn:
            for sql_file in sql_files:
                if not sql_file.exists():
                    self.logger.warning("SQLファイルが見つからないためスキップ: %s", sql_file)
                    continue
                sql = sql_file.read_text(encoding="utf-8")
                # text()経由で実行し、LIKE '%...%' を含むSQLでも
                # psycopg2のpyformat解釈に巻き込まれないようにする。
                file_start = time.perf_counter()
                conn.execute(text(sql))
                elapsed = time.perf_counter() - file_start
                self.logger.info("SQL実行完了: %s (%.2f秒)", sql_file.name, elapsed)
        total_elapsed = time.perf_counter() - total_start
        self.logger.info("SQLファイル群の実行合計時間: %.2f秒", total_elapsed)

    def ensure_applicant_masking_layer(self) -> None:
        check_sql = "SELECT to_regprocedure('secure.refresh_applicant_pii_map(text,text)')"
        with self.engine.begin() as conn:
            function_name = conn.execute(text(check_sql)).scalar()

        if not function_name:
            sql_file = self.settings.sql_dir_path / "create_applicant_masking_layer.sql"
            raise RuntimeError(
                "応募者PIIマスク層が未作成です。先に create_applicant_masking_layer.sql を適用してください: "
                f"{sql_file}"
            )

    def refresh_applicant_pii_map(self) -> None:
        hmac_key, enc_key = self._resolve_applicant_mask_keys()
        if not hmac_key or not enc_key:
            raise ValueError(
                "マスク更新キーが未設定です。"
                "APPLICANT_MASK_HMAC_KEY/APPLICANT_MASK_ENC_KEY を .env に設定するか、"
                "Windows Credential Manager の Target "
                f"{self.settings.applicant_mask_hmac_credential_target} / "
                f"{self.settings.applicant_mask_enc_credential_target} を登録してください。"
            )

        self.logger.info("応募者PIIマップを更新: %s", self.settings.secure_applicant_pii_map_table)
        start = time.perf_counter()
        with self.engine.begin() as conn:
            conn.execute(
                text("SELECT secure.refresh_applicant_pii_map(:hmac_key, :enc_key)"),
                {"hmac_key": hmac_key, "enc_key": enc_key},
            )
        elapsed = time.perf_counter() - start
        self.logger.info("応募者PIIマップ更新完了 (%.2f秒)", elapsed)

    def _resolve_applicant_mask_keys(self) -> tuple[str, str]:
        hmac_key = self.settings.applicant_mask_hmac_key.strip()
        enc_key = self.settings.applicant_mask_enc_key.strip()

        if hmac_key and enc_key:
            return hmac_key, enc_key

        cred_hmac, cred_enc = self._read_mask_keys_from_windows_credential_manager()
        if not hmac_key:
            hmac_key = cred_hmac
        if not enc_key:
            enc_key = cred_enc

        return hmac_key, enc_key

    def _read_mask_keys_from_windows_credential_manager(self) -> tuple[str, str]:
        if os.name != "nt":
            return "", ""

        hmac_target = self.settings.applicant_mask_hmac_credential_target.strip()
        enc_target = self.settings.applicant_mask_enc_credential_target.strip()

        hmac_key = ""
        enc_key = ""

        try:
            import win32cred  # type: ignore
        except Exception:
            win32cred = None

        if win32cred is not None:
            hmac_key = self._read_windows_credential_password(win32cred, hmac_target)
            enc_key = self._read_windows_credential_password(win32cred, enc_target)

        # pywin32で取得できない環境向けにPowerShellモジュールでも試行する。
        if not hmac_key:
            hmac_key = self._read_windows_credential_password_from_powershell(hmac_target)
        if not enc_key:
            enc_key = self._read_windows_credential_password_from_powershell(enc_target)

        return hmac_key, enc_key

    @staticmethod
    def _read_windows_credential_password(win32cred, target: str) -> str:
        if not target:
            return ""

        credential_types = [
            getattr(win32cred, "CRED_TYPE_GENERIC", 1),
            getattr(win32cred, "CRED_TYPE_DOMAIN_PASSWORD", 2),
        ]

        cred = None
        for credential_type in credential_types:
            try:
                cred = win32cred.CredRead(target, credential_type, 0)
                break
            except Exception:
                continue

        if not cred:
            return ""

        blob = cred.get("CredentialBlob")
        if blob is None:
            return ""

        if isinstance(blob, bytes):
            if b"\x00" in blob:
                try:
                    return blob.decode("utf-16-le").rstrip("\x00").strip()
                except UnicodeDecodeError:
                    pass
            for encoding in ("utf-8", "cp932"):
                try:
                    return blob.decode(encoding).strip()
                except UnicodeDecodeError:
                    continue
            return ""

        return str(blob).strip()

    @staticmethod
    def _read_windows_credential_password_from_powershell(target: str) -> str:
        if not target:
            return ""

        script = (
            "$ErrorActionPreference='SilentlyContinue'; "
            "Import-Module CredentialManager -ErrorAction SilentlyContinue | Out-Null; "
            "$target=[Environment]::GetEnvironmentVariable('COPILOT_CRED_TARGET'); "
            "if (-not $target) { exit 0 }; "
            "$cred=Get-StoredCredential -Target $target; "
            "if ($null -ne $cred -and $null -ne $cred.Password) { [Console]::Out.Write($cred.Password) }"
        )

        env = dict(os.environ)
        env["COPILOT_CRED_TARGET"] = target

        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                text=True,
                check=False,
                env=env,
            )
        except Exception:
            return ""

        return (result.stdout or "").strip()

    def export_query_to_csv(self, query: str, output_csv: Path) -> None:
        self.logger.info("PowerQuery向けCSV出力開始: %s", output_csv)
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        df = pd.read_sql_query(query, self.engine)
        df.to_csv(output_csv, index=False, encoding="utf-8-sig")
        self.logger.info("PowerQuery向けCSV出力完了: %s (rows=%s)", output_csv, len(df))
