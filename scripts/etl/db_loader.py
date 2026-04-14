from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .csv_transformer import add_metadata_columns, read_csv_with_fallback
from .settings import AppSettings


def split_schema_table(table_name: str) -> tuple[str, str]:
    if "." in table_name:
        schema, table = table_name.split(".", 1)
        return schema, table
    return "public", table_name


class DatabasePipeline:
    def __init__(self, settings: AppSettings, logger: logging.Logger) -> None:
        self.settings = settings
        self.logger = logger
        self.engine: Engine = create_engine(settings.db_url, pool_pre_ping=True)

    def ensure_schemas(self) -> None:
        targets = {
            "raw",
            "stg",
            "mart",
            split_schema_table(self.settings.findin_raw_table)[0],
            split_schema_table(self.settings.findin_clean_table)[0],
            split_schema_table(self.settings.dropbox_table)[0],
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
    ) -> None:
        schema, table = split_schema_table(table_name)
        self.logger.info("テーブル投入開始: %s (rows=%s, if_exists=%s)", table_name, len(df), if_exists)
        df.to_sql(
            name=table,
            con=self.engine,
            schema=schema,
            if_exists=if_exists,
            index=False,
            method="multi",
            chunksize=2000,
        )
        self.logger.info("テーブル投入完了: %s", table_name)

    def load_raw_csv_file(self, source_csv: Path, target_table: str, run_id: str) -> None:
        self.logger.info("Raw取込: %s -> %s", source_csv, target_table)
        raw_df = read_csv_with_fallback(source_csv)
        raw_df = add_metadata_columns(raw_df, source_csv, run_id)
        self.load_dataframe_to_table(raw_df, target_table, if_exists="append")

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
