"""在籍目標データ取込バッチ / Zaiseki target ingestion CLI.

タスクスケジューラから呼び出す想定。引数なしの場合は ``.env`` で指定された
既定フォルダから入力ファイルを自動探索し、DB更新追記 + CSV出力を行う。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts.etl.logging_utils import build_logger
from scripts.etl.settings import AppSettings
from scripts.etl.zaiseki_ingest import run_zaiseki_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run zaiseki target ingestion")
    parser.add_argument(
        "--goal-csv",
        default=None,
        help="QlikSense-目標数データ.csv のパス。未指定なら ZAISEKI_GOAL_DIR から自動取得。",
    )
    parser.add_argument(
        "--monthly-xlsx",
        action="append",
        default=None,
        help="月別集計 Excel のパス（複数指定可）。未指定なら ZAISEKI_MONTHLY_DIR を検索。",
    )
    parser.add_argument(
        "--export-csv",
        default=None,
        help="加工済みCSVの出力先。未指定なら ZAISEKI_EXPORT_CSV_PATH 設定値を使用。",
    )
    parser.add_argument(
        "--no-export-csv",
        action="store_true",
        help="加工済みCSV出力を行わない（DB更新のみ）。",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()

    settings = AppSettings.from_env()
    settings.ensure_directories()

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    logger = build_logger(run_id=f"zaiseki_{run_id}", log_dir=settings.log_dir_path)

    monthly_xlsx_paths = (
        [Path(p) for p in args.monthly_xlsx] if args.monthly_xlsx is not None else None
    )
    goal_csv_path = Path(args.goal_csv) if args.goal_csv else None

    if args.no_export_csv:
        export_csv_path: Path | None = None
    elif args.export_csv:
        export_csv_path = Path(args.export_csv)
    else:
        export_csv_path = settings.zaiseki_export_csv_path_value

    try:
        rows = run_zaiseki_pipeline(
            settings=settings,
            logger=logger,
            goal_csv_path=goal_csv_path,
            monthly_xlsx_paths=monthly_xlsx_paths,
            export_csv_path=export_csv_path,
        )
    except Exception:
        logger.exception("在籍目標バッチが失敗しました")
        return 1

    logger.info("在籍目標バッチ完了 (rows=%d)", rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
