from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path

from .csv_transformer import (
    add_metadata_columns,
    normalize_column_names,
    read_csv_with_fallback,
    trim_string_columns,
    validate_required_columns,
)
from .db_loader import DatabasePipeline
from .settings import AppSettings


def _sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_state(state_file: Path) -> dict:
    if not state_file.exists():
        return {"processed_hashes": []}
    return json.loads(state_file.read_text(encoding="utf-8"))


def _save_state(state_file: Path, state: dict) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _merge_column_alias(df, logger: logging.Logger, source_col: str, canonical_col: str):
    if source_col not in df.columns:
        return df

    if canonical_col not in df.columns:
        logger.info("Dropbox列名補正: %s -> %s", source_col, canonical_col)
        return df.rename(columns={source_col: canonical_col})

    canonical = df[canonical_col].astype("string")
    source = df[source_col].astype("string")
    needs_fill = canonical.isna() | (canonical.str.strip() == "")
    if needs_fill.any():
        df.loc[needs_fill, canonical_col] = source[needs_fill]

    logger.info("Dropbox列名統合: %s を %s に統合", source_col, canonical_col)
    return df.drop(columns=[source_col])


def _align_dropbox_column_names(df, logger: logging.Logger):
    """Normalize ad-cost naming differences for media/store code fields."""
    alias_pairs = [
        ("媒体大くくり", "媒体くくり"),
        ("媒体くくり(店舗費用)", "媒体くくり"),
        ("CSM店舗コード", "店舗コード"),
        ("CSM.店舗コード", "店舗コード"),
    ]

    for source_col, canonical_col in alias_pairs:
        df = _merge_column_alias(df, logger, source_col, canonical_col)
    return df


def ingest_dropbox_folder(
    settings: AppSettings,
    db: DatabasePipeline,
    logger: logging.Logger,
    run_id: str,
) -> None:
    inbox = settings.dropbox_inbox_dir_path
    archive = settings.dropbox_archive_dir_path
    state_file = settings.state_dir_path / "dropbox_ingest_state.json"

    inbox.mkdir(parents=True, exist_ok=True)
    archive.mkdir(parents=True, exist_ok=True)

    state = _load_state(state_file)
    processed_hashes = set(state.get("processed_hashes", []))

    csv_files = sorted(inbox.glob("*.csv"))
    if not csv_files:
        logger.info("Dropbox取込対象なし: %s", inbox)
        return

    logger.info("Dropbox取込開始: %s 件", len(csv_files))
    for csv_file in csv_files:
        file_hash = _sha256(csv_file)
        if file_hash in processed_hashes:
            logger.info("既処理のためスキップ: %s", csv_file.name)
            continue

        logger.info("Dropbox CSV読込: %s", csv_file.name)
        df = read_csv_with_fallback(csv_file)
        df = normalize_column_names(df)
        df = trim_string_columns(df)
        df = _align_dropbox_column_names(df, logger)
        validate_required_columns(df, settings.dropbox_required_columns)
        df = add_metadata_columns(df, csv_file, run_id)
        db.load_dataframe_with_composite_key_dedup(
            df,
            settings.dropbox_table,
            key_columns=["申請番号", "店舗コード"],
            if_exists=settings.dropbox_table_if_exists,
            align_to_existing_schema=True,
            exclude_identity=True,
        )

        processed_hashes.add(file_hash)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        archived_file = archive / f"{csv_file.stem}_{timestamp}{csv_file.suffix}"
        csv_file.rename(archived_file)
        logger.info("Dropbox CSVをアーカイブへ移動: %s", archived_file.name)

    state["processed_hashes"] = sorted(processed_hashes)
    _save_state(state_file, state)
    logger.info("Dropbox取込完了")
