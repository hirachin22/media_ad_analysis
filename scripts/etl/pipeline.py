from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .db_loader import DatabasePipeline
from .dropbox_ingest import ingest_dropbox_folder
from .logging_utils import build_logger
from .master_ingest import refresh_master_tables
from .selenium_downloader import SeleniumDownloader
from .settings import AppSettings


class ETLPipeline:
    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or AppSettings.from_env()

    def run(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        source_csv: str | None = None,
        source_folder: str | None = None,
        selenium_site: str | None = None,
        skip_download: bool = False,
        skip_dropbox_ingest: bool = True,
        skip_master_refresh: bool = False,
        skip_mart_refresh: bool = False,
        skip_view_refresh: bool = False,
        export_powerquery_csv: bool = False,
    ) -> None:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.settings.ensure_directories()
        logger = build_logger(run_id=run_id, log_dir=self.settings.log_dir_path)
        logger.info("ETL開始: run_id=%s", run_id)

        selected_site = (selenium_site or self.settings.selenium_site_name or "findin").strip().lower()
        if selected_site != "findin":
            raise ValueError(
                "ETLPipeline は応募者データ(findin)専用です。"
                "JOM費用は scripts/run_jom_cost_pipeline.py を使用してください。"
            )

        db = DatabasePipeline(settings=self.settings, logger=logger)
        db.ensure_schemas()

        source_paths = self._resolve_source_csvs(
            source_csv=source_csv,
            source_folder=source_folder,
            selenium_site=selenium_site,
            skip_download=skip_download,
            date_from=date_from,
            date_to=date_to,
            logger=logger,
        )
        logger.info("対象CSV件数: %s", len(source_paths))

        logger.info("[PIPELINE STEP 1/7] rawテーブルへ取込")
        for source_path in source_paths:
            db.load_raw_csv_file(source_path, self.settings.findin_raw_table, run_id=run_id)

        logger.info("[PIPELINE STEP 2/7] 応募者PIIマスク対応表を更新")
        db.ensure_applicant_masking_layer()
        db.refresh_applicant_pii_map()

        if not skip_dropbox_ingest:
            logger.info("[PIPELINE STEP 3/7] Dropboxフォルダ取込")
            ingest_dropbox_folder(self.settings, db, logger, run_id)
        else:
            logger.info("[PIPELINE STEP 3/7] Dropboxフォルダ取込をスキップ")

        if not skip_master_refresh:
            logger.info("[PIPELINE STEP 4/7] マスタテーブルを全量更新")
            refresh_master_tables(self.settings, db, logger)
        else:
            logger.info("[PIPELINE STEP 4/7] マスタテーブル更新をスキップ")

        if not skip_mart_refresh:
            logger.info("[PIPELINE STEP 5/7] stg/mart集計SQLを実行")
            sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.mart_refresh_sql_files]
            db.run_sql_files(sql_files)
        else:
            logger.info("[PIPELINE STEP 5/7] stg/mart集計SQLをスキップ")

        if not skip_view_refresh:
            logger.info("[PIPELINE STEP 6/7] View更新SQLを実行")
            sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.view_sql_files]
            db.run_sql_files(sql_files)
        else:
            logger.info("[PIPELINE STEP 6/7] View更新をスキップ")

        if export_powerquery_csv:
            logger.info("[PIPELINE STEP 7/7] PowerQuery向けCSV出力")
            output_csv = self.settings.dropbox_export_dir_path / self.settings.powerquery_export_filename
            db.export_query_to_csv(
                f"SELECT * FROM {self.settings.powerquery_view_name}",
                output_csv,
            )

            output_group_by_csv = (
                self.settings.dropbox_export_dir_path / self.settings.powerquery_group_by_export_filename
            )
            db.export_query_to_csv(
                f"SELECT * FROM {self.settings.powerquery_group_by_view_name}",
                output_group_by_csv,
            )

            output_findin_cleaned_csv = (
                self.settings.dropbox_export_dir_path
                / self.settings.powerquery_findin_cleaned_export_filename
            )
            db.export_query_to_csv(
                f"SELECT * FROM {self.settings.powerquery_findin_cleaned_view_name}",
                output_findin_cleaned_csv,
            )
        else:
            logger.info("[PIPELINE STEP 7/7] PowerQuery向けCSV出力をスキップ")

        logger.info("ETL完了: run_id=%s", run_id)

    def _resolve_source_csvs(
        self,
        source_csv: str | None,
        source_folder: str | None,
        selenium_site: str | None,
        skip_download: bool,
        date_from: str | None,
        date_to: str | None,
        logger,
    ) -> list[Path]:
        if source_csv and source_folder:
            raise ValueError("Specify either source_csv or source_folder, not both.")

        if source_csv:
            source_path = Path(source_csv)
            if not source_path.is_absolute():
                source_path = (Path.cwd() / source_path).resolve()
            if not source_path.exists():
                raise FileNotFoundError(f"source_csv not found: {source_path}")
            logger.info("入力CSVを指定利用: %s", source_path)
            return [source_path]

        if source_folder:
            folder_path = Path(source_folder)
            if not folder_path.is_absolute():
                folder_path = (Path.cwd() / folder_path).resolve()
            if not folder_path.exists() or not folder_path.is_dir():
                raise FileNotFoundError(f"source_folder not found: {folder_path}")

            source_paths = sorted(folder_path.rglob("*.csv"))
            if not source_paths:
                raise FileNotFoundError(f"No CSV files found in source_folder: {folder_path}")

            logger.info("入力フォルダを指定利用: %s (files=%s)", folder_path, len(source_paths))
            return source_paths

        if not skip_download:
            logger.info("SeleniumでCSVを取得")
            downloader = SeleniumDownloader(self.settings, logger)
            return downloader.download_csv(
                date_from=date_from,
                date_to=date_to,
                site_name=selenium_site,
            )

        logger.info("ダウンロードをスキップし、最新CSVを利用")
        latest = self._find_latest_csv(self.settings.raw_applicant_dir_path)
        if latest is None:
            latest = self._find_latest_csv(self.settings.download_dir_path)
        if latest is None:
            raise FileNotFoundError(
                "No CSV found in download directory. "
                "Run without --skip-download or set --source-csv."
            )
        return [latest]

    @staticmethod
    def _find_latest_csv(directory: Path) -> Path | None:
        csv_files = list(directory.glob("*.csv"))
        if not csv_files:
            return None
        csv_files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        return csv_files[0]
