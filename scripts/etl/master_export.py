"""Export current DB master tables back to Excel files matching the source format.

マスタ更新時に上書きされてしまう危険があるため、現在 DB に格納されている
マスタを `excel/transformation_masters` と同じ形式の Excel に書き戻す。
出力先は既定で `%USERPROFILE%\\SRCグループ Dropbox\\システム用_TSC\\medhia_ad-analysis_data\\export`。
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from .db_loader import DatabasePipeline
from .settings import AppSettings


# match_field (DB) -> (sheet_name, keyword_column_name)
_FINDIN_MATCH_FIELD_TO_SHEET: dict[str, tuple[str, str]] = {
    "メディア": ("メディア", "メディア（検索キーワード）"),
    "メディア備考": ("メディア備考", "メディア備考（検索キーワード）"),
    "メディア元名": ("メディア元名", "メディア元名（検索キーワード）"),
    "何を見て応募しましたか（〜230302）": (
        "何を見て応募しましたか（～230302）",
        "何を見て応募しましたか（～230302）",
    ),
    "何を見て応募しましたか（特定ブランド）": (
        "何を見て応募しましたか（特定ブランド）",
        "何を見て応募しましたか（特定ブランド）",
    ),
    "何を見て応募しましたか": ("何を見て応募しましたか", "何を見て応募しましたか"),
    "店舗へ共有事項": ("店舗へ共有事項", "店舗へ共有事項"),
}

# match_field (DB) -> (sheet_name, keyword_column, bucket_column)
_FINDIN_JOB_MATCH_FIELD_TO_SHEET: dict[str, tuple[str, str, str]] = {
    "職業": ("職業くくり", "key", "職業_変換後"),
    "職業_元": ("職業_元", "職業_元（検索キーワード）", "職業_変換後"),
    "現在の職業": ("現在の職業", "現在の職業（検索キーワード）", "職業_変換後"),
    "国籍": ("国籍", "国籍", "職業"),
}


def _default_output_dir() -> Path:
    return (
        Path.home()
        / "SRCグループ Dropbox"
        / "システム用_TSC"
        / "medhia_ad-analysis_data"
        / "export"
    )


def _match_rule_to_keyword(match_type: str | None, match_value: str | None) -> str:
    mtype = (match_type or "contains").lower()
    value = "" if match_value is None else str(match_value)
    if mtype == "exact" and value == "":
        return "(空白)"
    if mtype == "regex":
        return f"regex:{value}"
    if mtype == "prefix":
        return f"{value}*"
    # exact 非空 / contains はそのまま（contains 取り込みは既定挙動）
    return value


def _quote_table(table: str) -> str:
    if "." not in table:
        return f'"{table}"'
    schema, name = table.split(".", 1)
    return f'"{schema}"."{name}"'


def _read_sql(db: DatabasePipeline, sql: str) -> pd.DataFrame:
    with db.engine.connect() as conn:
        return pd.read_sql(text(sql), conn)


# 出力対象キー -> (表示名, エクスポート関数名)
EXPORT_TARGETS: dict[str, str] = {
    "findin_media": "Findin媒体くくり変換マスタ",
    "bi_media": "BI媒体くくり変換マスタ",
    "media_classification": "媒体分類マスタ",
    "findin_job": "Findin職業くくり変換マスタ",
    "store_master": "店舗一覧マスタ",
    "store_key_map": "店舗キー対応マスタ",
}


def export_all_masters_to_excel(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    output_dir: Path | None = None,
    timestamp: str | None = None,
    targets: list[str] | None = None,
) -> list[Path]:
    """Export master tables currently in DB to Excel files under ``output_dir``.

    ``targets`` に ``EXPORT_TARGETS`` のキーの集合を渡すと、該当マスタのみ書き出す。
    None の場合は全マスタを書き出す。
    """
    out_dir = Path(output_dir) if output_dir is not None else _default_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    selected = set(targets) if targets is not None else set(EXPORT_TARGETS.keys())
    unknown = selected - set(EXPORT_TARGETS.keys())
    if unknown:
        raise ValueError(f"未知の出力対象: {sorted(unknown)}")
    logger.info(
        "マスタDBエクスポート開始: out_dir=%s ts=%s targets=%s",
        out_dir, ts, sorted(selected),
    )

    written: list[Path] = []

    if "findin_media" in selected:
        path = _export_findin_media_bucket(settings, db, logger, out_dir, ts)
        if path is not None:
            written.append(path)

    if "bi_media" in selected:
        path = _export_bi_media_bucket(settings, db, logger, out_dir, ts)
        if path is not None:
            written.append(path)

    if "media_classification" in selected:
        path = _export_media_classification(settings, db, logger, out_dir, ts)
        if path is not None:
            written.append(path)

    if "findin_job" in selected:
        path = _export_findin_job_bucket(settings, db, logger, out_dir, ts)
        if path is not None:
            written.append(path)

    if "store_master" in selected:
        path = _export_store_master(settings, db, logger, out_dir, ts)
        if path is not None:
            written.append(path)

    if "store_key_map" in selected:
        path = _export_store_key_map(settings, db, logger, out_dir, ts)
        if path is not None:
            written.append(path)

    logger.info("マスタDBエクスポート完了: files=%s", len(written))
    return written


def _stamped_path(out_dir: Path, base_filename: str, ts: str) -> Path:
    stem = Path(base_filename).stem
    suffix = Path(base_filename).suffix or ".xlsx"
    return out_dir / f"{stem}_{ts}{suffix}"


def _export_findin_media_bucket(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    out_dir: Path,
    ts: str,
) -> Path | None:
    table = _quote_table(settings.dim_media_bucket_rule_table)
    df = _read_sql(
        db,
        f"""
        SELECT match_field, match_type, match_value, media_bucket,
               priority, valid_from, valid_to, note
        FROM {table}
        WHERE is_active = TRUE
          AND source_domain = 'applicant'
        ORDER BY match_field, priority, match_value
        """,
    )

    if df.empty:
        logger.warning("Findin媒体くくりマスタ: DBに該当ルールなし。出力をスキップ。")
        return None

    # システム正規化行（shiftworksなど note が 'system:' で始まる）はExcelに出さない
    if "note" in df.columns:
        df = df[~df["note"].fillna("").str.startswith("system:")].copy()

    default_from = pd.Timestamp("2000-01-01").date()

    def _fmt_date(v) -> str:
        if v is None or pd.isna(v):
            return ""
        try:
            if hasattr(v, "date"):
                return v.date().isoformat()
            return pd.Timestamp(v).date().isoformat()
        except Exception:
            return str(v)

    def _fmt_from(v) -> str:
        # デフォルト(2000-01-01)は空欄で書き出し、ユーザーが編集しやすいようにする
        if v is None or pd.isna(v):
            return ""
        try:
            d = v.date() if hasattr(v, "date") else pd.Timestamp(v).date()
        except Exception:
            return str(v)
        if d == default_from:
            return ""
        return d.isoformat()

    out_path = _stamped_path(out_dir, settings.master_findin_media_bucket_file, ts)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        # 既知シート順を優先
        written_sheets: set[str] = set()
        for match_field, (sheet_name, keyword_col) in _FINDIN_MATCH_FIELD_TO_SHEET.items():
            part = df[df["match_field"] == match_field]
            if part.empty:
                continue
            sheet_df = pd.DataFrame(
                {
                    keyword_col: [
                        _match_rule_to_keyword(mt, mv)
                        for mt, mv in zip(part["match_type"], part["match_value"])
                    ],
                    "媒体くくり": part["media_bucket"].astype("string").tolist(),
                    "適応開始日": [_fmt_from(v) for v in part["valid_from"]],
                    "適応終了日": [_fmt_date(v) for v in part["valid_to"]],
                }
            )
            sheet_df.to_excel(writer, sheet_name=sheet_name[:31], index=False)
            written_sheets.add(match_field)

        # 未知の match_field もフォールバックで書き出す
        for match_field, part in df.groupby("match_field"):
            if match_field in written_sheets:
                continue
            sheet_name = str(match_field)[:31] or "その他"
            keyword_col = f"{match_field}（検索キーワード）"
            sheet_df = pd.DataFrame(
                {
                    keyword_col: [
                        _match_rule_to_keyword(mt, mv)
                        for mt, mv in zip(part["match_type"], part["match_value"])
                    ],
                    "媒体くくり": part["media_bucket"].astype("string").tolist(),
                    "適応開始日": [_fmt_from(v) for v in part["valid_from"]],
                    "適応終了日": [_fmt_date(v) for v in part["valid_to"]],
                }
            )
            sheet_df.to_excel(writer, sheet_name=sheet_name, index=False)

    logger.info("Findin媒体くくりマスタを出力: %s (rows=%s)", out_path, len(df))
    return out_path


def _export_bi_media_bucket(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    out_dir: Path,
    ts: str,
) -> Path | None:
    table = _quote_table(settings.dim_media_bucket_rule_table)
    df = _read_sql(
        db,
        f"""
        SELECT match_field, match_type, match_value, media_bucket, priority, note
        FROM {table}
        WHERE is_active = TRUE
          AND source_domain = 'ad_cost'
        ORDER BY match_field, priority, match_value
        """,
    )

    if df.empty:
        logger.warning("BI媒体くくりマスタ: DBに該当ルールなし。出力をスキップ。")
        return None

    out_path = _stamped_path(out_dir, settings.master_bi_media_bucket_file, ts)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        primary = df[df["match_field"] == "掲載媒体名"]
        if not primary.empty:
            sheet_df = pd.DataFrame(
                {
                    "掲載媒体略名_検索キーワード": [
                        _match_rule_to_keyword(mt, mv)
                        for mt, mv in zip(primary["match_type"], primary["match_value"])
                    ],
                    "媒体くくり": primary["media_bucket"].astype("string").tolist(),
                }
            )
            sheet_df.to_excel(writer, sheet_name="掲載媒体略名", index=False)

        # その他の match_field（例: 媒体くくり フォールバック、取引先名）を参考シートとして出力
        for match_field, part in df.groupby("match_field"):
            if match_field == "掲載媒体名":
                continue
            sheet_name = f"参考_{match_field}"[:31]
            sheet_df = pd.DataFrame(
                {
                    "検索キーワード": [
                        _match_rule_to_keyword(mt, mv)
                        for mt, mv in zip(part["match_type"], part["match_value"])
                    ],
                    "媒体くくり": part["media_bucket"].astype("string").tolist(),
                    "match_field": part["match_field"].astype("string").tolist(),
                }
            )
            sheet_df.to_excel(writer, sheet_name=sheet_name, index=False)

    logger.info("BI媒体くくりマスタを出力: %s (rows=%s)", out_path, len(df))
    return out_path


def _export_media_classification(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    out_dir: Path,
    ts: str,
) -> Path | None:
    table = _quote_table(settings.dim_media_bucket_classification_table)
    df = _read_sql(
        db,
        f"""
        SELECT media_bucket, media_major, media_middle, priority
        FROM {table}
        WHERE is_active = TRUE
        ORDER BY priority, media_bucket
        """,
    )

    if df.empty:
        logger.warning("媒体分類マスタ: DBに該当行なし。出力をスキップ。")
        return None

    out_path = _stamped_path(out_dir, settings.master_media_classification_file, ts)
    sheet_df = pd.DataFrame(
        {
            "媒体くくり": df["media_bucket"].astype("string").tolist(),
            "大分類": df["media_major"].astype("string").tolist(),
            "中分類": df["media_middle"].astype("string").tolist(),
        }
    )
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        sheet_df.to_excel(writer, sheet_name="分類", index=False)

    logger.info("媒体分類マスタを出力: %s (rows=%s)", out_path, len(df))
    return out_path


def _export_findin_job_bucket(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    out_dir: Path,
    ts: str,
) -> Path | None:
    table = _quote_table(settings.dim_findin_job_bucket_rule_table)
    try:
        df = _read_sql(
            db,
            f"""
            SELECT match_field, match_type, match_value, job_bucket, priority
            FROM {table}
            WHERE is_active = TRUE
            ORDER BY match_field, priority, match_value
            """,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Findin職業くくりマスタの取得に失敗したためスキップ: %s", exc)
        return None

    if df.empty:
        logger.warning("Findin職業くくりマスタ: DBに該当ルールなし。出力をスキップ。")
        return None

    out_path = _stamped_path(out_dir, settings.master_findin_job_bucket_file, ts)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        written_fields: set[str] = set()
        for match_field, (sheet_name, keyword_col, bucket_col) in _FINDIN_JOB_MATCH_FIELD_TO_SHEET.items():
            part = df[df["match_field"] == match_field]
            if part.empty:
                continue
            sheet_df = pd.DataFrame(
                {
                    keyword_col: [
                        _match_rule_to_keyword(mt, mv)
                        for mt, mv in zip(part["match_type"], part["match_value"])
                    ],
                    bucket_col: part["job_bucket"].astype("string").tolist(),
                }
            )
            sheet_df.to_excel(writer, sheet_name=sheet_name[:31], index=False)
            written_fields.add(match_field)

        for match_field, part in df.groupby("match_field"):
            if match_field in written_fields:
                continue
            sheet_name = str(match_field)[:31] or "その他"
            sheet_df = pd.DataFrame(
                {
                    f"{match_field}（検索キーワード）": [
                        _match_rule_to_keyword(mt, mv)
                        for mt, mv in zip(part["match_type"], part["match_value"])
                    ],
                    "職業_変換後": part["job_bucket"].astype("string").tolist(),
                }
            )
            sheet_df.to_excel(writer, sheet_name=sheet_name, index=False)

    logger.info("Findin職業くくりマスタを出力: %s (rows=%s)", out_path, len(df))
    return out_path


def _export_store_master(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    out_dir: Path,
    ts: str,
) -> Path | None:
    table = _quote_table(settings.store_master_table)
    try:
        df = _read_sql(db, f"SELECT * FROM {table}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("店舗一覧マスタの取得に失敗したためスキップ: %s", exc)
        return None

    if df.empty:
        logger.info("店舗一覧マスタ: 空のためスキップ")
        return None

    out_path = _stamped_path(out_dir, settings.master_store_list_file, ts)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="店舗一覧", index=False)

    logger.info("店舗一覧マスタを出力: %s (rows=%s)", out_path, len(df))
    return out_path


def _export_store_key_map(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    out_dir: Path,
    ts: str,
) -> Path | None:
    table = _quote_table(settings.dim_store_key_map_table)
    try:
        df = _read_sql(
            db,
            f"""
            SELECT source_domain, source_store_code, source_store_name,
                   canonical_store_code, canonical_store_name,
                   is_active, valid_from, valid_to, note
            FROM {table}
            ORDER BY source_domain, canonical_store_code, source_store_code
            """,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("店舗キー対応マスタの取得に失敗したためスキップ: %s", exc)
        return None

    if df.empty:
        logger.info("店舗キー対応マスタ: 空のためスキップ")
        return None

    out_path = _stamped_path(out_dir, settings.master_store_key_map_file, ts)
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="store_key_map", index=False)

    logger.info("店舗キー対応マスタを出力: %s (rows=%s)", out_path, len(df))
    return out_path
