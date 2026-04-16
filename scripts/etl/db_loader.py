from __future__ import annotations

import logging
from pathlib import Path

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
        self.load_dataframe_to_table(raw_df, target_table, if_exists="append")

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
