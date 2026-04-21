from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts.etl.pipeline import ETLPipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run media ad ETL pipeline")
    parser.add_argument("--date-from", help="Selenium download start date (YYYY-MM-DD, optional)")
    parser.add_argument("--date-to", help="Selenium download end date (YYYY-MM-DD, optional)")
    parser.add_argument("--selenium-site", help="Site key in Selenium site implementation registry")
    parser.add_argument("--source-csv", help="Use local CSV instead of Selenium download")
    parser.add_argument("--source-folder", help="CSVを一括投入するフォルダパス（配下を再帰検索）")
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip Selenium download and use latest CSV in download folder",
    )
    parser.add_argument(
        "--with-dropbox-ingest",
        action="store_true",
        help="Enable Dropbox ingestion step (disabled by default)",
    )
    parser.add_argument(
        "--skip-master-refresh",
        action="store_true",
        help="Skip master table refresh step",
    )
    parser.add_argument(
        "--skip-mart-refresh",
        action="store_true",
        help="Skip stg/mart refresh SQL step",
    )
    parser.add_argument(
        "--skip-view-refresh",
        action="store_true",
        help="Skip SQL view refresh step",
    )
    parser.add_argument(
        "--export-powerquery-csv",
        action="store_true",
        help="Export PowerQuery target view to Dropbox export folder",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    pipeline = ETLPipeline()
    pipeline.run(
        date_from=args.date_from,
        date_to=args.date_to,
        selenium_site=args.selenium_site,
        source_csv=args.source_csv,
        source_folder=args.source_folder,
        skip_download=args.skip_download,
        skip_dropbox_ingest=not args.with_dropbox_ingest,
        skip_master_refresh=args.skip_master_refresh,
        skip_mart_refresh=args.skip_mart_refresh,
        skip_view_refresh=args.skip_view_refresh,
        export_powerquery_csv=args.export_powerquery_csv,
    )


if __name__ == "__main__":
    main()
