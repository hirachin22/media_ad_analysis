"""在籍目標データ取込モジュール / Zaiseki target ingestion.

入力:
  - QlikSense-目標数データ.csv (goal_csv_path)
  - QlikSense月別集計 Excel群 (monthly_xlsx_paths)

出力:
  - DB: raw.zaiseki_target_raw （店舗CD + 年月 をキーにupsert）
  - 任意: 加工済みCSV (settings.zaiseki_export_csv_path)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable, Sequence
from uuid import uuid4

import pandas as pd
from sqlalchemy import text

from .db_loader import DatabasePipeline, split_schema_table
from .settings import AppSettings


# DB列順 / CSV出力列順（旧データ + 最新データの列を網羅）
OUTPUT_COLUMNS: list[str] = [
    "店舗CD",
    "年月",
    "在籍目標数",
    "在籍者数",
    "充足率",
    "入社数",
    "退社数",
    "採用離職差分",
    "面接までの日数",
    "早期退職者数",
    "入社数_短期以外",
    "退社数_短期以外",
    "早期退職者数_短期以外",
    "稼働人数",
]


def discover_zaiseki_inputs(settings: AppSettings) -> tuple[Path | None, list[Path]]:
    """設定フォルダから既定入力ファイルを自動発見する（タスクスケジューラ用）。

    Returns: (goal_csv, monthly_xlsxs)
    """
    goal_dir = settings.zaiseki_goal_dir_path
    monthly_dir = settings.zaiseki_monthly_dir_path

    goal_csv: Path | None = None
    if goal_dir.exists():
        preferred = goal_dir / "QlikSense-目標数データ.csv"
        if preferred.exists():
            goal_csv = preferred
        else:
            csvs = sorted(goal_dir.glob("*.csv"))
            if csvs:
                goal_csv = max(csvs, key=lambda p: p.stat().st_mtime)

    monthly_xlsxs: list[Path] = []
    if monthly_dir.exists():
        monthly_xlsxs = (
            sorted(monthly_dir.glob("*.xlsx"))
            + sorted(monthly_dir.glob("*.xlsm"))
            + sorted(monthly_dir.glob("*.xls"))
        )

    return goal_csv, monthly_xlsxs


def _read_csv_safely(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"在籍目標: 入力ファイルが存在しません: {path}")

    last_error: Exception | None = None
    for enc in ("utf-8-sig", "utf-8", "cp932"):
        try:
            return pd.read_csv(path, encoding=enc)
        except UnicodeDecodeError as exc:
            last_error = exc

    if last_error is not None:
        raise last_error
    return pd.read_csv(path)


def _normalize_store_codes(values: pd.Series) -> pd.Series:
    normalized = values.astype("string").str.strip().str.replace(r"\.0$", "", regex=True)
    normalized = normalized.replace({"": pd.NA, "nan": pd.NA, "None": pd.NA, "<NA>": pd.NA})
    return normalized


def _normalize_month_start(values: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(values, errors="coerce")
    return parsed.dt.to_period("M").dt.to_timestamp().dt.date


def _to_numeric(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce")


def _column_or_na(df: pd.DataFrame, column_name: str) -> pd.Series:
    if column_name in df.columns:
        return df[column_name]
    return pd.Series(pd.NA, index=df.index)


def _build_monthly_enrichment(
    monthly_xlsx_paths: Sequence[Path],
    logger: logging.Logger,
) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for xlsx_path in monthly_xlsx_paths:
        if not xlsx_path.exists():
            logger.warning("月別集計ファイルが見つからないためスキップ: %s", xlsx_path)
            continue
        frames.append(pd.read_excel(xlsx_path, sheet_name="Sheet1"))
        logger.info("在籍目標: 月別集計を読込 (%s)", xlsx_path.name)

    if not frames:
        return pd.DataFrame(columns=["店舗CD", "年月", "早期退職者数__monthly", "稼働人数__monthly"])

    src = pd.concat(frames, ignore_index=True)

    if "店舗コード" in src.columns:
        store_raw = src["店舗コード"]
    elif "店舗CD" in src.columns:
        store_raw = src["店舗CD"]
    else:
        store_raw = pd.Series(pd.NA, index=src.index)

    if "年" in src.columns and "月" in src.columns:
        ym = pd.to_datetime(
            {
                "year": pd.to_numeric(src["年"], errors="coerce"),
                "month": pd.to_numeric(src["月"], errors="coerce"),
                "day": 1,
            },
            errors="coerce",
        ).dt.date
    elif "年月" in src.columns:
        ym = _normalize_month_start(src["年月"])
    else:
        ym = pd.Series(pd.NA, index=src.index)

    early_col = "早期離職\n人数" if "早期離職\n人数" in src.columns else "早期離職人数"
    if early_col not in src.columns and "早期退職者数" in src.columns:
        early_col = "早期退職者数"

    work_col = "稼働\n人数" if "稼働\n人数" in src.columns else "稼働人数"

    enriched = pd.DataFrame(
        {
            "店舗CD": _normalize_store_codes(store_raw),
            "年月": ym,
            "早期退職者数__monthly": _to_numeric(_column_or_na(src, early_col)),
            "稼働人数__monthly": _to_numeric(_column_or_na(src, work_col)),
        }
    )

    enriched = enriched.loc[enriched["店舗CD"].notna() & enriched["年月"].notna()].copy()
    enriched = enriched.drop_duplicates(subset=["店舗CD", "年月"], keep="last").reset_index(drop=True)
    return enriched


def build_zaiseki_dataframe(
    *,
    goal_csv_path: Path,
    monthly_xlsx_paths: Sequence[Path],
    logger: logging.Logger,
) -> pd.DataFrame:
    """Qlik目標数データを正規化し、DB投入用DataFrameを返す。"""

    qlik = _read_csv_safely(goal_csv_path)

    if "年月" not in qlik.columns:
        raise ValueError(f"在籍目標: 必須列 '年月' が見つかりません ({goal_csv_path})")
    if "店舗コード" not in qlik.columns and "店舗CD" not in qlik.columns:
        raise ValueError(f"在籍目標: 必須列 '店舗コード/店舗CD' が見つかりません ({goal_csv_path})")

    if "在籍目標数" in qlik.columns:
        qlik = qlik.loc[qlik["在籍目標数"] != "-"].copy()

    store_source = qlik["店舗コード"] if "店舗コード" in qlik.columns else qlik["店舗CD"]

    base = pd.DataFrame(
        {
            "店舗CD": _normalize_store_codes(store_source),
            "年月": _normalize_month_start(qlik["年月"]),
            "在籍目標数": _to_numeric(_column_or_na(qlik, "在籍目標数")),
            "在籍者数": _to_numeric(_column_or_na(qlik, "在籍者数")),
            "充足率": _to_numeric(_column_or_na(qlik, "充足率")),
            "入社数": _to_numeric(
                _column_or_na(qlik, "採用人数") if "採用人数" in qlik.columns else _column_or_na(qlik, "入社数")
            ),
            "退社数": _to_numeric(
                _column_or_na(qlik, "離職人数") if "離職人数" in qlik.columns else _column_or_na(qlik, "退社数")
            ),
            "採用離職差分": _to_numeric(
                _column_or_na(qlik, "採用-離職") if "採用-離職" in qlik.columns else _column_or_na(qlik, "採用離職差分")
            ),
            "面接までの日数": _to_numeric(_column_or_na(qlik, "面接までの日数")),
            "早期退職者数": _to_numeric(_column_or_na(qlik, "早期退職者数")),
            "入社数_短期以外": _to_numeric(_column_or_na(qlik, "入社数_短期以外")),
            "退社数_短期以外": _to_numeric(_column_or_na(qlik, "退社数_短期以外")),
            "早期退職者数_短期以外": _to_numeric(_column_or_na(qlik, "早期退職者数_短期以外")),
            "稼働人数": _to_numeric(_column_or_na(qlik, "稼働人数")),
        }
    )

    logger.info("在籍目標: 目標数データ %d 行を読込 (%s)", len(base), goal_csv_path.name)

    monthly = _build_monthly_enrichment(monthly_xlsx_paths, logger)
    if not monthly.empty:
        base = base.merge(monthly, on=["店舗CD", "年月"], how="left")
        base["早期退職者数"] = base["早期退職者数__monthly"].combine_first(base["早期退職者数"])
        base["稼働人数"] = base["稼働人数__monthly"].combine_first(base["稼働人数"])
        base = base.drop(columns=["早期退職者数__monthly", "稼働人数__monthly"])

    base = base.loc[base["店舗CD"].notna() & (base["店舗CD"].astype(str).str.strip() != "")]
    base = base.loc[base["年月"].notna()].copy()

    # DB投入前に列順を固定
    for col in OUTPUT_COLUMNS:
        if col not in base.columns:
            base[col] = pd.NA
    base = base[OUTPUT_COLUMNS]

    # 重複キーは最後勝ち（同月複数行がある場合の上書き優先）
    base = base.drop_duplicates(subset=["店舗CD", "年月"], keep="last").reset_index(drop=True)

    logger.info("在籍目標: 投入対象 %d 行を構築", len(base))
    return base


def ensure_zaiseki_target_table(pipeline: DatabasePipeline, table_name: str) -> None:
    schema, table = split_schema_table(table_name)
    with pipeline.engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
        conn.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS "{schema}"."{table}" (
                    "店舗CD" TEXT NOT NULL,
                    "年月" DATE NOT NULL,
                    "在籍目標数" NUMERIC,
                    "在籍者数" NUMERIC,
                    "充足率" NUMERIC,
                    "入社数" NUMERIC,
                    "退社数" NUMERIC,
                    "採用離職差分" NUMERIC,
                    "面接までの日数" NUMERIC,
                    "早期退職者数" NUMERIC,
                    "入社数_短期以外" NUMERIC,
                    "退社数_短期以外" NUMERIC,
                    "早期退職者数_短期以外" NUMERIC,
                    "稼働人数" NUMERIC,
                    loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY ("店舗CD", "年月")
                )
                """
            )
        )

        # 既存テーブルに対しても不足カラムを補完する。
        required_columns = {
            "在籍目標数": "NUMERIC",
            "在籍者数": "NUMERIC",
            "充足率": "NUMERIC",
            "入社数": "NUMERIC",
            "退社数": "NUMERIC",
            "採用離職差分": "NUMERIC",
            "面接までの日数": "NUMERIC",
            "早期退職者数": "NUMERIC",
            "入社数_短期以外": "NUMERIC",
            "退社数_短期以外": "NUMERIC",
            "早期退職者数_短期以外": "NUMERIC",
            "稼働人数": "NUMERIC",
            "loaded_at": "TIMESTAMPTZ NOT NULL DEFAULT now()",
        }
        for col_name, col_type in required_columns.items():
            conn.execute(
                text(
                    f'ALTER TABLE "{schema}"."{table}" '
                    f'ADD COLUMN IF NOT EXISTS "{col_name}" {col_type}'
                )
            )


def upsert_zaiseki_target(
    *,
    pipeline: DatabasePipeline,
    df: pd.DataFrame,
    table_name: str,
    logger: logging.Logger,
) -> int:
    """店舗CD+年月をキーにupsert。同一キーは更新、未存在キーは追記。"""
    if df.empty:
        logger.info("在籍目標: 投入対象0件のためスキップ")
        return 0

    schema, table = split_schema_table(table_name)
    temp_table = f"tmp_zaiseki_{uuid4().hex[:12]}"

    data_columns = OUTPUT_COLUMNS
    key_columns = ["店舗CD", "年月"]
    update_columns = [col for col in data_columns if col not in key_columns]

    quoted_data_columns = ", ".join(f'"{col}"' for col in data_columns)
    update_set_clause = ",\n                        ".join(
        [f'"{col}" = COALESCE(EXCLUDED."{col}", "{table}"."{col}")' for col in update_columns]
        + ["loaded_at = now()"]
    )

    with pipeline.engine.begin() as conn:
        # 一時テーブルにロードしてからUPSERT（キー一致は更新、なければ追記）
        df.to_sql(
            name=temp_table,
            con=conn,
            schema=schema,
            if_exists="replace",
            index=False,
            method="multi",
            chunksize=1000,
        )

        conn.execute(
            text(
                f"""
                INSERT INTO "{schema}"."{table}" ({quoted_data_columns})
                SELECT {quoted_data_columns}
                FROM "{schema}"."{temp_table}"
                ON CONFLICT ("店舗CD", "年月")
                DO UPDATE SET
                        {update_set_clause}
                """
            )
        )

        conn.execute(text(f'DROP TABLE IF EXISTS "{schema}"."{temp_table}"'))

    logger.info("在籍目標: %d 行を upsert -> %s.%s", len(df), schema, table)
    return len(df)


def export_csv(df: pd.DataFrame, output_path: Path, logger: logging.Logger) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False, encoding="utf-8-sig")
    logger.info("在籍目標: 加工済みCSVを出力 -> %s", output_path)


def run_zaiseki_pipeline(
    *,
    settings: AppSettings,
    logger: logging.Logger,
    goal_csv_path: Path | None = None,
    monthly_xlsx_paths: Iterable[Path] | None = None,
    export_csv_path: Path | None = None,
) -> int:
    """GUI/バッチ共通エントリ。指定無い項目は設定フォルダから自動探索する。"""
    if goal_csv_path is None or monthly_xlsx_paths is None:
        auto_goal, auto_monthly = discover_zaiseki_inputs(settings)
        goal_csv_path = goal_csv_path or auto_goal
        monthly_xlsx_paths = list(monthly_xlsx_paths) if monthly_xlsx_paths is not None else auto_monthly

    if goal_csv_path is None:
        raise FileNotFoundError(
            "在籍目標: 目標数データCSV (QlikSense-目標数データ.csv) が見つかりません。"
            f" 探索フォルダ: {settings.zaiseki_goal_dir_path}"
        )

    monthly_xlsx_paths = [Path(p) for p in monthly_xlsx_paths or []]

    df = build_zaiseki_dataframe(
        goal_csv_path=Path(goal_csv_path),
        monthly_xlsx_paths=monthly_xlsx_paths,
        logger=logger,
    )

    pipeline = DatabasePipeline(settings, logger)
    ensure_zaiseki_target_table(pipeline, settings.zaiseki_target_table)
    rows = upsert_zaiseki_target(
        pipeline=pipeline,
        df=df,
        table_name=settings.zaiseki_target_table,
        logger=logger,
    )

    target_export_path = export_csv_path or settings.zaiseki_export_csv_path_value
    if target_export_path is not None:
        export_csv(df, Path(target_export_path), logger)

    return rows
