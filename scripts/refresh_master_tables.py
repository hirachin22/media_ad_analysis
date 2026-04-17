from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts.etl.db_loader import DatabasePipeline
from scripts.etl.logging_utils import build_logger
from scripts.etl.master_ingest import refresh_master_tables
from scripts.etl.settings import AppSettings


def main() -> None:
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    settings = AppSettings.from_env()
    settings.ensure_directories()

    logger = build_logger(run_id=run_id, log_dir=settings.log_dir_path)
    logger.info("マスタ更新開始: run_id=%s", run_id)

    db = DatabasePipeline(settings=settings, logger=logger)
    db.ensure_schemas()
    refresh_master_tables(settings, db, logger)

    logger.info("マスタ更新完了: run_id=%s", run_id)


if __name__ == "__main__":
    main()
