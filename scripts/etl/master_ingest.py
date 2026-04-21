from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from .csv_transformer import normalize_column_names
from .db_loader import DatabasePipeline, split_schema_table
from .settings import AppSettings

_FINDIN_SHEET_TO_MATCH_FIELD = {
    "メディア": "メディア",
    "メディア備考": "メディア備考",
    "メディア元名": "メディア元名",
}

_FINDIN_JOB_SHEET_TO_MATCH_FIELD = {
    "職業": "職業",
    "職業くくり": "職業",
    "職業_元": "職業_元",
    "現在の職業": "現在の職業",
}

_BI_PRIMARY_SHEET = "掲載媒体略名"
_DEFAULT_VALID_FROM = date(2000, 1, 1)
_STORE_VIEW_SQL_FILE = "vw_mart_applicant_ad_cost_with_store.sql"
_STORE_SOURCE_FIELDS = [
    "CSM店舗コード",
    "店舗名称",
    "店舗カナ名称",
    "屋号コード",
    "屋号名",
    "屋号詳細コード",
    "屋号詳細名",
    "開店日",
    "閉店日",
    "都道府県コード",
    "都道府県名",
    "店舗ステータス_名称",
    "会社名",
    "営業部コード",
    "営業部名",
    "課コード",
    "課名",
    "課略名",
    "組織エリアコード",
    "組織エリア名",
    "組織エリア略名",
    "事業部長従業員コード",
    "営業部長氏名",
    "事業部長貸与携帯番号",
    "CMGR従業員コード",
    "CMGR氏名",
    "CMGR貸与携帯番号",
    "MGR従業員コード",
    "MGR氏名",
    "MGR貸与携帯番号",
    "店長従業員コード",
    "店長氏名",
    "店長貸与携帯番号",
    "JMGR区分",
    "社員1氏名",
    "社員2氏名",
    "時間帯責任者1氏名",
    "時間帯責任者2氏名",
    "事業部長貸与携帯メルアド",
    "CMGR貸与携帯メールアドレス",
    "MGR貸与携帯メールアドレス",
    "店長貸与携帯メールアドレス",
    "郵便番号",
    "住所",
    "電話番号",
    "EMAILアドレス",
    "開店時刻",
    "閉店時刻",
    "立地名",
    "立地詳細名",
    "最高日商",
    "最高日商発生日",
    "最高月商",
    "最高月商発生月",
    "30分最高売上",
    "30分最高売上発生時間帯",
    "ディベロッパー名",
    "プレオープン日",
    "緯度",
    "経度",
    "席数",
    "駐車台数",
    "売上入金形態コード",
    "売上入金形態名称",
    "配送エリア",
    "Infoコード",
]
_STORE_COLUMN_ALIASES = {
    "都道府県名": "都道府県コード_名称",
    "住所": "住所1",
    "電話番号": "電話番号1",
    "屋号名": "屋号コード_名称",
    "屋号詳細コード": "屋号詳細",
    "屋号詳細名": "屋号詳細_名称",
    "立地名": "立地コード_名称",
    "立地詳細名": "立地詳細コード_名称",
    "営業部コード": "事業部コード",
    "営業部名": "事業部コード_名称",
    "営業部長氏名": "事業部長従業員コード_名称",
    "CMGR氏名": "CMGR従業員コード_名称",
    "MGR氏名": "MGR従業員コード_名称",
    "店長氏名": "店長従業員コード_名称",
    "社員1氏名": "社員1従業員コード_名称",
    "社員2氏名": "社員2従業員コード_名称",
    "時間帯責任者1氏名": "時間帯責任者1従業員コード_名称",
    "時間帯責任者2氏名": "時間帯責任者2従業員コード_名称",
    "緯度": "GoogleMap緯度",
    "経度": "GoogleMap経度",
}


def refresh_master_tables(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
) -> None:
    replace_media_bucket_rule_table_from_files(
        settings=settings,
        db=db,
        logger=logger,
        findin_media_bucket_path=settings.master_findin_media_bucket_path,
        bi_media_bucket_path=settings.master_bi_media_bucket_path,
        media_classification_path=settings.master_media_classification_path,
    )

    if settings.master_findin_job_bucket_path.exists():
        replace_findin_job_bucket_rule_table_from_file(
            settings=settings,
            db=db,
            logger=logger,
            findin_job_bucket_path=settings.master_findin_job_bucket_path,
        )
    else:
        logger.info(
            "Findin職業くくりマスタファイル未配置のため、%s の更新をスキップ",
            settings.dim_findin_job_bucket_rule_table,
        )

    if settings.master_store_list_path.exists():
        replace_store_master_table_from_file(
            settings=settings,
            db=db,
            logger=logger,
            store_master_path=settings.master_store_list_path,
        )
    else:
        logger.info("店舗一覧マスタファイル未配置のため、%s の更新をスキップ", settings.store_master_table)

    if settings.master_store_key_map_path.exists():
        replace_store_key_map_table_from_file(
            settings=settings,
            db=db,
            logger=logger,
            store_key_map_path=settings.master_store_key_map_path,
        )
    else:
        logger.info("store_key_mapマスタファイル未配置のため、%s の更新をスキップ", settings.dim_store_key_map_table)


def replace_media_bucket_rule_table_from_files(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    findin_media_bucket_path: Path,
    bi_media_bucket_path: Path,
    media_classification_path: Path,
) -> None:
    media_rows = build_media_bucket_rule_rows_from_files(
        findin_media_bucket_path=findin_media_bucket_path,
        bi_media_bucket_path=bi_media_bucket_path,
        media_classification_path=media_classification_path,
        logger=logger,
    )
    if media_rows.empty:
        raise ValueError("No media bucket master rows generated. Check master Excel files.")

    db.replace_table_contents(media_rows, settings.dim_media_bucket_rule_table)


def replace_findin_job_bucket_rule_table_from_file(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    findin_job_bucket_path: Path,
) -> None:
    findin_job_rows = build_findin_job_bucket_rule_rows_from_file(
        path=findin_job_bucket_path,
        logger=logger,
    )
    if findin_job_rows is None:
        raise FileNotFoundError(f"Findin job bucket master file not found: {findin_job_bucket_path}")

    if findin_job_rows.empty:
        raise ValueError("No Findin job bucket rows generated. Check master Excel file.")

    _ensure_findin_job_bucket_rule_table(db, settings.dim_findin_job_bucket_rule_table, logger)
    db.replace_table_contents(findin_job_rows, settings.dim_findin_job_bucket_rule_table)


def replace_store_master_table_from_file(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    store_master_path: Path,
) -> None:
    store_master_rows = build_store_master_rows_from_file(
        path=store_master_path,
        sql_dir_path=settings.sql_dir_path,
        logger=logger,
    )
    if store_master_rows is None:
        raise FileNotFoundError(f"Store master file not found: {store_master_path}")

    _ensure_table_columns(db, settings.store_master_table, store_master_rows.columns.tolist(), logger)
    db.replace_table_contents(store_master_rows, settings.store_master_table)


def replace_store_key_map_table_from_file(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    store_key_map_path: Path,
) -> None:
    store_rows = build_store_key_map_rows_from_file(path=store_key_map_path, logger=logger)
    if store_rows is None:
        raise FileNotFoundError(f"Store key map file not found: {store_key_map_path}")

    db.replace_table_contents(store_rows, settings.dim_store_key_map_table)


def build_media_bucket_rule_rows(settings: AppSettings, logger: logging.Logger) -> pd.DataFrame:
    return build_media_bucket_rule_rows_from_files(
        findin_media_bucket_path=settings.master_findin_media_bucket_path,
        bi_media_bucket_path=settings.master_bi_media_bucket_path,
        media_classification_path=settings.master_media_classification_path,
        logger=logger,
    )


def build_findin_job_bucket_rule_rows(
    settings: AppSettings,
    logger: logging.Logger,
) -> pd.DataFrame | None:
    return build_findin_job_bucket_rule_rows_from_file(
        path=settings.master_findin_job_bucket_path,
        logger=logger,
    )


def build_findin_job_bucket_rule_rows_from_file(
    path: Path,
    logger: logging.Logger,
) -> pd.DataFrame | None:
    if not path.exists():
        return None

    rows = _load_findin_job_bucket_rules(path=path, logger=logger)
    out = pd.DataFrame(rows)
    if out.empty:
        return _empty_findin_job_bucket_rule_df()

    dedupe_cols = ["match_field", "match_type", "match_value", "valid_from"]
    out = out.drop_duplicates(subset=dedupe_cols, keep="first")
    out = out.sort_values(["priority", "match_field", "match_value"]).reset_index(drop=True)

    expected = _empty_findin_job_bucket_rule_df().columns.tolist()
    for col in expected:
        if col not in out.columns:
            out[col] = None
    return out[expected]


def build_media_bucket_rule_rows_from_files(
    findin_media_bucket_path: Path,
    bi_media_bucket_path: Path,
    media_classification_path: Path,
    logger: logging.Logger,
) -> pd.DataFrame:
    hierarchy = _load_media_hierarchy(media_classification_path, logger)
    rows: list[dict] = []

    rows.extend(_load_findin_media_rules(findin_media_bucket_path, hierarchy, logger))
    rows.extend(
        _load_ad_cost_media_rules(
            bi_media_bucket_path,
            hierarchy,
            media_classification_path.name,
            logger,
        )
    )

    df = pd.DataFrame(rows)
    if df.empty:
        return _empty_media_rule_df()

    dedupe_cols = ["source_domain", "match_field", "match_type", "match_value", "valid_from"]
    df = df.drop_duplicates(subset=dedupe_cols, keep="first")
    df = df.sort_values(["source_domain", "priority", "match_field", "match_value"]).reset_index(drop=True)

    expected = _empty_media_rule_df().columns.tolist()
    for col in expected:
        if col not in df.columns:
            df[col] = None
    return df[expected]


def build_store_master_rows(settings: AppSettings, logger: logging.Logger) -> pd.DataFrame | None:
    return build_store_master_rows_from_file(
        path=settings.master_store_list_path,
        sql_dir_path=settings.sql_dir_path,
        logger=logger,
    )


def build_store_master_rows_from_file(
    path: Path,
    sql_dir_path: Path,
    logger: logging.Logger,
) -> pd.DataFrame | None:
    if not path.exists():
        return None

    source_df = pd.read_excel(path)
    source_df = normalize_column_names(source_df)

    view_columns = _extract_store_view_columns(sql_dir_path, logger)
    target_columns = _merge_unique_columns(list(source_df.columns), _STORE_SOURCE_FIELDS, view_columns)
    if "CSM店舗コード" not in target_columns:
        raise ValueError(f"store master must include CSM店舗コード: {path.name}")

    if source_df.empty:
        logger.warning("店舗一覧マスタが空のため、%s を空で更新します", path.name)
        return pd.DataFrame(columns=target_columns)

    out = pd.DataFrame(index=source_df.index)
    for column in target_columns:
        out[column] = source_df[column] if column in source_df.columns else None

    for source_col, target_col in _STORE_COLUMN_ALIASES.items():
        if source_col not in source_df.columns:
            continue
        if target_col not in out.columns:
            out[target_col] = None

        source_values = source_df[source_col].astype("string")
        target_values = out[target_col].astype("string")
        needs_fill = target_values.isna() | (target_values.str.strip() == "")
        out.loc[needs_fill, target_col] = source_values[needs_fill]

    out["CSM店舗コード"] = out["CSM店舗コード"].map(_normalize_store_code)
    before_drop = len(out)
    out = out[out["CSM店舗コード"].notna()].copy()
    dropped_missing_key = before_drop - len(out)
    if dropped_missing_key > 0:
        logger.warning("店舗一覧マスタでキー欠損行を除外: %s 行", dropped_missing_key)

    before_dedupe = len(out)
    out = out.drop_duplicates(subset=["CSM店舗コード"], keep="last")
    dropped_duplicates = before_dedupe - len(out)
    if dropped_duplicates > 0:
        logger.warning("店舗一覧マスタで重複キーを検出し後勝ちで採用: %s 行", dropped_duplicates)

    out = out.sort_values(["CSM店舗コード"]).reset_index(drop=True)
    logger.info("店舗一覧マスタ読込: %s (rows=%s)", path.name, len(out))
    return out[target_columns]


def build_store_key_map_rows(settings: AppSettings, logger: logging.Logger) -> pd.DataFrame | None:
    return build_store_key_map_rows_from_file(path=settings.master_store_key_map_path, logger=logger)


def build_store_key_map_rows_from_file(path: Path, logger: logging.Logger) -> pd.DataFrame | None:
    if not path.exists():
        return None

    df = pd.read_excel(path)
    if df.empty:
        logger.warning("store_key_mapマスタが空のため、%s を空で更新します", path.name)
        return _empty_store_key_map_df()

    source_domain_col = _pick_column(df.columns, ["source_domain", "source domain", "ソース区分"])
    source_store_code_col = _pick_column(df.columns, ["source_store_code", "元店舗コード", "店舗コード", "source code"])
    source_store_name_col = _pick_column(df.columns, ["source_store_name", "元店舗名", "店舗名", "source name"])
    canonical_store_code_col = _pick_column(
        df.columns,
        ["canonical_store_code", "正規店舗コード", "変換後店舗コード", "CSM店舗コード"],
    )
    canonical_store_name_col = _pick_column(
        df.columns,
        ["canonical_store_name", "正規店舗名", "変換後店舗名"],
    )
    is_active_col = _pick_column(df.columns, ["is_active", "有効", "enabled"])
    valid_from_col = _pick_column(df.columns, ["valid_from", "適用開始日"])
    valid_to_col = _pick_column(df.columns, ["valid_to", "適用終了日"])
    note_col = _pick_column(df.columns, ["note", "備考"])

    if canonical_store_code_col is None:
        raise ValueError(
            f"store_key_map master is missing canonical store code column: {path.name}"
        )

    records: list[dict] = []
    for _, row in df.iterrows():
        source_domain = _normalize_text(row[source_domain_col]) if source_domain_col else "ad_cost"
        source_domain = _normalize_source_domain(source_domain)
        if source_domain is None:
            continue

        source_store_code = _normalize_text(row[source_store_code_col]) if source_store_code_col else None
        source_store_name = _normalize_text(row[source_store_name_col]) if source_store_name_col else None
        canonical_store_code = _normalize_text(row[canonical_store_code_col])
        canonical_store_name = _normalize_text(row[canonical_store_name_col]) if canonical_store_name_col else None

        if canonical_store_code is None:
            continue
        if source_store_code is None and source_store_name is None:
            continue

        records.append(
            {
                "source_domain": source_domain,
                "source_store_code": source_store_code,
                "source_store_name": source_store_name,
                "canonical_store_code": canonical_store_code,
                "canonical_store_name": canonical_store_name,
                "is_active": _normalize_bool(row[is_active_col], default=True) if is_active_col else True,
                "valid_from": _normalize_date(row[valid_from_col], default=_DEFAULT_VALID_FROM)
                if valid_from_col
                else _DEFAULT_VALID_FROM,
                "valid_to": _normalize_date(row[valid_to_col], default=None) if valid_to_col else None,
                "note": _normalize_text(row[note_col]) if note_col else f"{path.name}",
            }
        )

    out = pd.DataFrame(records)
    if out.empty:
        return _empty_store_key_map_df()

    dedupe_cols = ["source_domain", "source_store_code", "source_store_name", "valid_from"]
    out = out.drop_duplicates(subset=dedupe_cols, keep="first")
    out = out.sort_values(["source_domain", "canonical_store_code", "source_store_code", "source_store_name"])
    out = out.reset_index(drop=True)

    expected = _empty_store_key_map_df().columns.tolist()
    for col in expected:
        if col not in out.columns:
            out[col] = None
    return out[expected]


def _extract_store_view_columns(sql_dir_path: Path, logger: logging.Logger) -> list[str]:
    sql_path = sql_dir_path / _STORE_VIEW_SQL_FILE
    if not sql_path.exists():
        logger.warning("store列抽出対象SQLが見つからないため、店舗一覧の既定列のみ使用: %s", sql_path)
        return []

    sql_text = sql_path.read_text(encoding="utf-8")
    matches = re.findall(r'st\."([^"]+)"', sql_text)
    columns = _merge_unique_columns(matches)
    logger.info("store参照列をSQLから抽出: %s (cols=%s)", sql_path.name, len(columns))
    return columns


def _merge_unique_columns(*column_groups) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for group in column_groups:
        for column in group:
            name = str(column).strip()
            if not name or name in seen:
                continue
            seen.add(name)
            merged.append(name)
    return merged


def _ensure_table_columns(
    db: DatabasePipeline,
    table_name: str,
    columns: list[str],
    logger: logging.Logger,
) -> None:
    if not columns:
        raise ValueError(f"No columns to ensure for table: {table_name}")

    schema, table = split_schema_table(table_name)
    quoted_schema = _quote_identifier(schema)
    quoted_table = _quote_identifier(table)

    first_col = _quote_identifier(columns[0])
    create_sql = f"CREATE TABLE IF NOT EXISTS {quoted_schema}.{quoted_table} ({first_col} TEXT)"

    with db.engine.begin() as conn:
        conn.execute(text(create_sql))

        rows = conn.execute(
            text(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = :schema_name AND table_name = :table_name
                ORDER BY ordinal_position
                """
            ),
            {"schema_name": schema, "table_name": table},
        ).fetchall()
        existing_columns = {row[0] for row in rows}

        added = 0
        for column in columns:
            if column in existing_columns:
                continue
            conn.execute(
                text(
                    f"ALTER TABLE {quoted_schema}.{quoted_table} "
                    f"ADD COLUMN {_quote_identifier(column)} TEXT"
                )
            )
            added += 1

        if "CSM店舗コード" in columns:
            index_name = _quote_identifier(f"ix_{table}_csm_store_code")
            conn.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS {index_name} "
                    f"ON {quoted_schema}.{quoted_table} ({_quote_identifier('CSM店舗コード')})"
                )
            )

    if added > 0:
        logger.info("店舗テーブル列を追加: %s (added=%s)", table_name, added)


def _ensure_findin_job_bucket_rule_table(
    db: DatabasePipeline,
    table_name: str,
    logger: logging.Logger,
) -> None:
    schema, table = split_schema_table(table_name)
    quoted_schema = _quote_identifier(schema)
    quoted_table = _quote_identifier(table)
    unique_index = _quote_identifier(f"ux_{table}_nk")
    active_index = _quote_identifier(f"ix_{table}_active")

    create_sql = f"""
    CREATE TABLE IF NOT EXISTS {quoted_schema}.{quoted_table} (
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

    with db.engine.begin() as conn:
        conn.execute(text(create_sql))
        conn.execute(
            text(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {unique_index} "
                f"ON {quoted_schema}.{quoted_table} (match_field, match_type, match_value, valid_from)"
            )
        )
        conn.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS {active_index} "
                f"ON {quoted_schema}.{quoted_table} (is_active, priority, match_field)"
            )
        )

    logger.info("Findin職業くくりルールテーブルを確認/作成: %s", table_name)


def _normalize_store_code(value) -> str | None:
    text_value = _normalize_text(value)
    if text_value is None:
        return None
    if re.fullmatch(r"\d+\.0", text_value):
        return text_value[:-2]
    return text_value


def _quote_identifier(identifier: str) -> str:
    escaped = identifier.replace('"', '""')
    return f'"{escaped}"'


def _load_media_hierarchy(path: Path, logger: logging.Logger) -> dict[str, tuple[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Media classification master file not found: {path}")

    xls = pd.ExcelFile(path)
    sheet = "分類" if "分類" in xls.sheet_names else xls.sheet_names[0]
    df = pd.read_excel(path, sheet_name=sheet)

    bucket_col = _pick_column(df.columns, ["媒体くくり"])
    major_col = _pick_column(df.columns, ["大分類", "媒体（大分類）"])
    middle_col = _pick_column(df.columns, ["中分類", "媒体（中分類）"])
    if not bucket_col or not major_col or not middle_col:
        raise ValueError(f"Unexpected columns in media classification master: {path.name}")

    hierarchy: dict[str, tuple[str, str]] = {}
    for _, row in df.iterrows():
        bucket = _normalize_text(row[bucket_col])
        if bucket is None or bucket == "-":
            continue
        major = _normalize_text(row[major_col]) or "unknown"
        middle = _normalize_text(row[middle_col]) or "unknown"
        hierarchy[bucket] = (major, middle)

    logger.info("媒体分類マスタ読込: %s (rows=%s)", path.name, len(hierarchy))
    return hierarchy


def _load_findin_media_rules(
    path: Path,
    hierarchy: dict[str, tuple[str, str]],
    logger: logging.Logger,
) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"Findin media master file not found: {path}")

    xls = pd.ExcelFile(path)
    rows: list[dict] = []
    priority = 1000

    for sheet, match_field in _FINDIN_SHEET_TO_MATCH_FIELD.items():
        if sheet not in xls.sheet_names:
            logger.warning("Findinマスタにシートが無いためスキップ: %s (%s)", sheet, path.name)
            continue

        df = pd.read_excel(path, sheet_name=sheet)
        df = normalize_column_names(df)
        if df.empty:
            continue

        keyword_col = _pick_keyword_column(df.columns)
        bucket_col = _pick_column(df.columns, ["媒体くくり"])
        if keyword_col is None or bucket_col is None:
            logger.warning("Findinマスタの列不足でスキップ: sheet=%s file=%s", sheet, path.name)
            continue

        for _, row in df.iterrows():
            keyword = _normalize_text(row[keyword_col])
            bucket = _normalize_text(row[bucket_col])
            if keyword is None or bucket is None:
                continue
            if bucket == "-":
                continue

            match_type, match_value = _parse_keyword_to_match_rule(keyword)
            major, middle = hierarchy.get(bucket, ("unknown", "unknown"))
            rows.append(
                {
                    "source_domain": "applicant",
                    "match_field": match_field,
                    "match_type": match_type,
                    "match_value": match_value,
                    "media_major": major,
                    "media_middle": middle,
                    "media_bucket": bucket,
                    "priority": priority,
                    "is_active": True,
                    "valid_from": _DEFAULT_VALID_FROM,
                    "valid_to": None,
                    "note": f"{path.name}:{sheet}",
                }
            )
            priority += 1

    logger.info("Findin媒体マスタ読込: %s (rows=%s)", path.name, len(rows))
    return rows


def _load_ad_cost_media_rules(
    path: Path,
    hierarchy: dict[str, tuple[str, str]],
    classification_source_name: str,
    logger: logging.Logger,
) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"BI media master file not found: {path}")

    xls = pd.ExcelFile(path)
    sheet = _BI_PRIMARY_SHEET if _BI_PRIMARY_SHEET in xls.sheet_names else xls.sheet_names[0]
    df = pd.read_excel(path, sheet_name=sheet)

    keyword_col = _pick_column(
        df.columns,
        [
            "掲載媒体略名_検索キーワード",
            "掲載媒体略名",
            "掲載媒体名",
            "募集媒体",
        ],
    )
    bucket_col = _pick_column(df.columns, ["媒体くくり", "媒体大くくり"])
    if keyword_col is None or bucket_col is None:
        raise ValueError(f"Unexpected columns in BI media master: {path.name}")

    rows: list[dict] = []
    priority = 2000
    for _, row in df.iterrows():
        keyword = _normalize_text(row[keyword_col])
        bucket = _normalize_text(row[bucket_col])
        if keyword is None or bucket is None:
            continue
        if bucket == "-":
            continue

        match_type, match_value = _parse_keyword_to_match_rule(keyword)
        major, middle = hierarchy.get(bucket, ("unknown", "unknown"))
        rows.append(
            {
                "source_domain": "ad_cost",
                "match_field": "掲載媒体名",
                "match_type": match_type,
                "match_value": match_value,
                "media_major": major,
                "media_middle": middle,
                "media_bucket": bucket,
                "priority": priority,
                "is_active": True,
                "valid_from": _DEFAULT_VALID_FROM,
                "valid_to": None,
                "note": f"{path.name}:{sheet}",
            }
        )
        priority += 1

    # 媒体くくりそのものが ad_cost_raw に入るケース向けのフォールバックルール。
    fallback_priority = 9000
    for bucket, (major, middle) in sorted(hierarchy.items()):
        rows.append(
            {
                "source_domain": "ad_cost",
                "match_field": "媒体くくり",
                "match_type": "exact",
                "match_value": bucket,
                "media_major": major,
                "media_middle": middle,
                "media_bucket": bucket,
                "priority": fallback_priority,
                "is_active": True,
                "valid_from": _DEFAULT_VALID_FROM,
                "valid_to": None,
                "note": f"{classification_source_name}:分類",
            }
        )
        fallback_priority += 1

    logger.info("BI媒体マスタ読込: %s (rows=%s)", path.name, len(rows))
    return rows


def _load_findin_job_bucket_rules(path: Path, logger: logging.Logger) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"Findin job bucket master file not found: {path}")

    xls = pd.ExcelFile(path)
    rows: list[dict] = []
    priority = 1000

    targets: list[tuple[str, str]] = []
    for sheet, match_field in _FINDIN_JOB_SHEET_TO_MATCH_FIELD.items():
        if sheet in xls.sheet_names:
            targets.append((sheet, match_field))

    if not targets and xls.sheet_names:
        inferred_targets: list[tuple[str, str]] = []
        for sheet in xls.sheet_names:
            inferred_field = _infer_findin_job_match_field_from_sheet(sheet)
            if inferred_field is None:
                continue
            inferred_targets.append((sheet, inferred_field))

        if inferred_targets:
            targets = inferred_targets
            logger.warning(
                "Findin職業くくりマスタの既定シート名が見つからないため、シート名から推定して割当: %s",
                ", ".join(f"{sheet}->{field}" for sheet, field in targets),
            )
        else:
            logger.warning(
                "Findin職業くくりマスタで対象シートを判定できません: %s",
                path.name,
            )
            return rows

    for sheet, match_field in targets:
        df = pd.read_excel(path, sheet_name=sheet)
        df = normalize_column_names(df)
        if df.empty:
            continue

        keyword_col = _pick_job_keyword_column(df.columns, default_match_field=match_field)
        bucket_col = _pick_column(
            df.columns,
            [
                "職業_変換後",
                "職業（変換後）",
                "変換後_職業",
                "職業くくり",
                "職業区分",
                "職業分類",
                "変換後",
                "職業",
            ],
        )
        if keyword_col is None or bucket_col is None:
            logger.warning("Findin職業マスタの列不足でスキップ: sheet=%s file=%s", sheet, path.name)
            continue

        for _, row in df.iterrows():
            keyword = _normalize_text(row[keyword_col])
            bucket = _normalize_text(row[bucket_col])
            if keyword is None or bucket is None:
                continue
            if bucket == "-":
                continue

            match_type, match_value = _parse_keyword_to_match_rule(keyword)
            rows.append(
                {
                    "match_field": match_field,
                    "match_type": match_type,
                    "match_value": match_value,
                    "job_bucket": bucket,
                    "priority": priority,
                    "is_active": True,
                    "valid_from": _DEFAULT_VALID_FROM,
                    "valid_to": None,
                    "note": f"{path.name}:{sheet}",
                }
            )
            priority += 1

    logger.info("Findin職業くくりマスタ読込: %s (rows=%s)", path.name, len(rows))
    return rows


def _parse_keyword_to_match_rule(keyword: str) -> tuple[str, str]:
    value = keyword.strip()
    if value == "(空白)":
        return "exact", ""
    if value.lower().startswith("regex:"):
        return "regex", value[6:].strip()
    if value.endswith("*") and len(value) > 1:
        return "prefix", value[:-1]
    return "contains", value


def _normalize_source_domain(value: str | None) -> str | None:
    normalized = (value or "").strip().lower()
    if normalized in {"applicant", "応募", "fi", "findin"}:
        return "applicant"
    if normalized in {"ad_cost", "adcost", "advertising", "bi", "広告費"}:
        return "ad_cost"
    return None


def _normalize_text(value) -> str | None:
    if pd.isna(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.lower() == "nan":
        return None
    return text


def _normalize_bool(value, default: bool) -> bool:
    if pd.isna(value):
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on", "有効"}:
        return True
    if text in {"0", "false", "no", "n", "off", "無効"}:
        return False
    return default


def _normalize_date(value, default: date | None) -> date | None:
    if pd.isna(value):
        return default
    dt = pd.to_datetime(value, errors="coerce")
    if pd.isna(dt):
        return default
    return dt.date()


def _pick_keyword_column(columns) -> str | None:
    keyword_like = [
        col for col in columns if isinstance(col, str) and ("検索キーワード" in col or col == "key")
    ]
    if keyword_like:
        return keyword_like[0]
    return _pick_column(columns, ["掲載媒体略名", "掲載媒体名", "メディア", "メディア備考", "メディア元名"])


def _pick_job_keyword_column(columns, default_match_field: str) -> str | None:
    keyword_like = [
        col
        for col in columns
        if isinstance(col, str) and ("検索キーワード" in col or col == "key" or "変換前" in col)
    ]
    if keyword_like:
        return keyword_like[0]

    candidates = [
        default_match_field,
        "職業",
        "職業_元",
        "現在の職業",
        "キーワード",
    ]
    return _pick_column(columns, candidates)


def _infer_findin_job_match_field_from_sheet(sheet_name: str) -> str | None:
    name = str(sheet_name).strip()
    if not name:
        return None

    if "現在" in name and "職業" in name:
        return "現在の職業"
    if "職業" in name and ("_元" in name or "元" in name):
        return "職業_元"
    if "職業" in name:
        return "職業"
    return None


def _pick_column(columns, candidates: list[str]) -> str | None:
    column_set = {str(col): col for col in columns}
    for candidate in candidates:
        if candidate in column_set:
            return column_set[candidate]
    return None


def _empty_media_rule_df() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "source_domain",
            "match_field",
            "match_type",
            "match_value",
            "media_major",
            "media_middle",
            "media_bucket",
            "priority",
            "is_active",
            "valid_from",
            "valid_to",
            "note",
        ]
    )


def _empty_store_key_map_df() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "source_domain",
            "source_store_code",
            "source_store_name",
            "canonical_store_code",
            "canonical_store_name",
            "is_active",
            "valid_from",
            "valid_to",
            "note",
        ]
    )


def _empty_findin_job_bucket_rule_df() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "match_field",
            "match_type",
            "match_value",
            "job_bucket",
            "priority",
            "is_active",
            "valid_from",
            "valid_to",
            "note",
        ]
    )
