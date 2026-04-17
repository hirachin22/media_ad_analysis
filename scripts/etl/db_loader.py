from __future__ import annotations

import logging
from pathlib import Path
from uuid import uuid4

import pandas as pd
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .csv_transformer import add_metadata_columns, normalize_column_names, read_csv_with_fallback
from .settings import AppSettings


def split_schema_table(table_name: str) -> tuple[str, str]:
    if "." in table_name:
        schema, table = table_name.split(".", 1)
        return schema, table
    return "public", table_name


class DatabasePipeline:
    _APPLICANT_RAW_KEY_COLUMNS = ("応募者ID", "応募者NO")

    _RAW_COLUMN_ALIASES = {
        "応募者No": "応募者NO",
        "勤務希望ブランド": "勤務地希望ブランド",
        "勤務希望店舗": "勤務地希望店舗",
        "テレビCMが応募のきっかけとなりましたか？": "テレビCMが応募のきっかけ？",
        "何を見て応募しましたか（～230302）": "何を見て応募しましたか（〜230302）",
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
            split_schema_table(self.settings.dim_store_key_map_table)[0],
            split_schema_table(self.settings.store_master_table)[0],
            split_schema_table(self.settings.secure_applicant_pii_map_table)[0],
        }
        with self.engine.begin() as conn:
            for schema in sorted(targets):
                conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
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
        table_columns = [col["name"] for col in inspector.get_columns(table, schema=schema)]

        target_columns = [col for col in table_columns if not (exclude_identity and col == "_id")]
        for col in target_columns:
            if col not in df.columns:
                df[col] = None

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
        with self.engine.begin() as conn:
            for sql_file in sql_files:
                if not sql_file.exists():
                    self.logger.warning("SQLファイルが見つからないためスキップ: %s", sql_file)
                    continue
                sql = sql_file.read_text(encoding="utf-8")
                conn.exec_driver_sql(sql)
                self.logger.info("SQL実行完了: %s", sql_file.name)

    def export_query_to_csv(self, query: str, output_csv: Path) -> None:
        self.logger.info("PowerQuery向けCSV出力開始: %s", output_csv)
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        df = pd.read_sql_query(query, self.engine)
        df.to_csv(output_csv, index=False, encoding="utf-8-sig")
        self.logger.info("PowerQuery向けCSV出力完了: %s (rows=%s)", output_csv, len(df))
