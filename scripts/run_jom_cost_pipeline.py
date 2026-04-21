from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts.etl.db_loader import DatabasePipeline
from scripts.etl.logging_utils import build_logger
from scripts.etl.selenium_downloader import SeleniumDownloader
from scripts.etl.settings import AppSettings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run JOM cost pipeline (download + load raw.ad_cost_raw)")
    parser.add_argument("--date-from", help="JOM download start date (YYYY-MM-DD, optional)")
    parser.add_argument("--date-to", help="JOM download end date (YYYY-MM-DD, optional)")
    parser.add_argument("--source-file", help="Use local cost file (xlsx/csv) instead of Selenium download")
    parser.add_argument("--source-folder", help="Use all cost files in folder recursively (xlsx/xls/csv)")
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip Selenium and use latest file in raw_cost directory",
    )
    return parser


def _find_latest_cost_file(settings: AppSettings) -> Path | None:
    patterns = ("*.xlsx", "*.xlsm", "*.xls", "*.csv")
    files: list[Path] = []
    for pattern in patterns:
        files.extend(settings.raw_cost_dir_path.glob(pattern))
    if not files:
        for pattern in patterns:
            files.extend(settings.download_dir_path.glob(pattern))
    if not files:
        return None
    files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    return files[0]


def _find_cost_files_in_folder(folder: Path) -> list[Path]:
    patterns = ("*.xlsx", "*.xlsm", "*.xls", "*.csv")
    found_files: set[Path] = set()
    for pattern in patterns:
        for path in folder.rglob(pattern):
            found_files.add(path.resolve())
    return sorted(found_files)


def main() -> None:
    args = build_parser().parse_args()

    if args.source_file and args.source_folder:
        raise ValueError("--source-file and --source-folder cannot be used together")

    settings = AppSettings.from_env()
    settings.ensure_directories()

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    logger = build_logger(run_id=f"jom_cost_{run_id}", log_dir=settings.log_dir_path)

    source_paths: list[Path]

    if args.source_file:
        source_path = Path(args.source_file)
        if not source_path.is_absolute():
            source_path = (Path.cwd() / source_path).resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"source file not found: {source_path}")
        source_paths = [source_path]
    elif args.source_folder:
        source_folder = Path(args.source_folder)
        if not source_folder.is_absolute():
            source_folder = (Path.cwd() / source_folder).resolve()
        if not source_folder.exists() or not source_folder.is_dir():
            raise FileNotFoundError(f"source folder not found: {source_folder}")
        source_paths = _find_cost_files_in_folder(source_folder)
        if not source_paths:
            raise FileNotFoundError(f"No cost files found in source folder: {source_folder}")
    elif not args.skip_download:
        downloader = SeleniumDownloader(settings, logger)
        downloaded_files = downloader.download_csv(
            date_from=args.date_from,
            date_to=args.date_to,
            site_name="jom",
        )
        source_paths = [path.resolve() for path in downloaded_files]
    else:
        latest = _find_latest_cost_file(settings)
        if latest is None:
            raise FileNotFoundError(
                "No cost file found. Run without --skip-download or pass --source-file."
            )
        source_paths = [latest.resolve()]

    db = DatabasePipeline(settings=settings, logger=logger)
    db.ensure_schemas()
    for index, source_path in enumerate(source_paths, start=1):
        logger.info("JOM費用ファイル投入中 (%s/%s): %s", index, len(source_paths), source_path)
        db.load_ad_cost_file(source_path, settings.dropbox_table, run_id=run_id)

    logger.info("JOM費用パイプライン完了: files=%s", len(source_paths))
    print("\n".join(str(path) for path in source_paths))


if __name__ == "__main__":
    main()
