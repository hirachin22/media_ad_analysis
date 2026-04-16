from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts.etl.logging_utils import build_logger
from scripts.etl.selenium_downloader import SeleniumDownloader
from scripts.etl.settings import AppSettings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download applicant CSV with Selenium and save to a specified file",
    )
    parser.add_argument("--date-from", help="Download start date (YYYY-MM-DD, optional)")
    parser.add_argument("--date-to", help="Download end date (YYYY-MM-DD, optional)")
    parser.add_argument("--selenium-site", help="Site key in Selenium site implementation registry")
    parser.add_argument(
        "--output-csv",
        help="Destination CSV file path (single downloaded file only)",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()

    settings = AppSettings.from_env()
    settings.ensure_directories()

    run_id = date.today().strftime("%Y%m%d")
    logger = build_logger(run_id=f"download_{run_id}", log_dir=settings.log_dir_path)

    downloader = SeleniumDownloader(settings, logger)
    downloaded_files = downloader.download_csv(
        date_from=args.date_from,
        date_to=args.date_to,
        site_name=args.selenium_site,
        output_csv=args.output_csv,
    )
    for path in downloaded_files:
        print(path)


if __name__ == "__main__":
    main()
