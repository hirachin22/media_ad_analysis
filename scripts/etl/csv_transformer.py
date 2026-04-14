from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path

import pandas as pd

FULLWIDTH_TO_ASCII = str.maketrans("０１２３４５６７８９　", "0123456789 ")


def _log_step(logger: logging.Logger, step_no: int, title: str) -> None:
    logger.info("[CSV STEP %s] %s", step_no, title)


def read_csv_with_fallback(csv_path: Path) -> pd.DataFrame:
    """Read CSV with common Japanese encodings fallback."""
    for encoding in ("utf-8-sig", "cp932", "utf-8"):
        try:
            return pd.read_csv(csv_path, encoding=encoding)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(csv_path)


def normalize_column_names(df: pd.DataFrame) -> pd.DataFrame:
    cleaned_columns = []
    for column in df.columns:
        normalized = str(column).replace("\n", " ").strip()
        normalized = re.sub(r"[ \u3000]+", " ", normalized)
        cleaned_columns.append(normalized)
    df.columns = cleaned_columns
    return df


def trim_string_columns(df: pd.DataFrame) -> pd.DataFrame:
    for column in df.select_dtypes(include=["object", "string"]).columns:
        df[column] = df[column].astype("string").str.strip()
    return df


def normalize_fullwidth_digits(df: pd.DataFrame) -> pd.DataFrame:
    for column in df.select_dtypes(include=["object", "string"]).columns:
        df[column] = df[column].astype("string").str.translate(FULLWIDTH_TO_ASCII)
    return df


def parse_datetime_like_columns(df: pd.DataFrame) -> pd.DataFrame:
    datetime_columns = [
        column
        for column in df.columns
        if ("日時" in column) or column.endswith("日") or column.endswith("時間")
    ]
    for column in datetime_columns:
        df[column] = pd.to_datetime(df[column], errors="coerce")
    return df


def add_metadata_columns(df: pd.DataFrame, source_path: Path, run_id: str) -> pd.DataFrame:
    now = datetime.now().replace(microsecond=0)
    df["_source_file"] = source_path.name
    df["_ingested_at"] = now
    df["_run_id"] = run_id
    return df


def validate_required_columns(df: pd.DataFrame, required_columns: list[str]) -> None:
    missing = [column for column in required_columns if column not in df.columns]
    if missing:
        joined = ", ".join(missing)
        raise ValueError(f"Required column(s) missing: {joined}")


def clean_findin_csv(
    source_csv: Path,
    output_csv: Path,
    required_columns: list[str],
    logger: logging.Logger,
    run_id: str,
) -> pd.DataFrame:
    """Run a readable, step-oriented CSV cleaning pipeline."""
    _log_step(logger, 1, f"CSVを読み込み: {source_csv}")
    df = read_csv_with_fallback(source_csv)

    _log_step(logger, 2, "列名を正規化")
    df = normalize_column_names(df)

    _log_step(logger, 3, "文字列の前後空白を除去")
    df = trim_string_columns(df)

    _log_step(logger, 4, "全角数字を半角に統一")
    df = normalize_fullwidth_digits(df)

    _log_step(logger, 5, "日時系カラムをdatetimeへ変換")
    df = parse_datetime_like_columns(df)

    _log_step(logger, 6, "必須カラムを検証")
    validate_required_columns(df, required_columns)

    _log_step(logger, 7, "監査用メタ列を追加")
    df = add_metadata_columns(df, source_csv, run_id)

    _log_step(logger, 8, f"加工済CSVを出力: {output_csv}")
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_csv, index=False, encoding="utf-8-sig")

    return df
