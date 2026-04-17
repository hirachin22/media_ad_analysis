from __future__ import annotations

import queue
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import END, BOTH, LEFT, RIGHT, W, X, filedialog, messagebox, scrolledtext, ttk
import tkinter as tk

import pandas as pd

from scripts.etl.csv_transformer import clean_findin_csv
from scripts.etl.db_loader import DatabasePipeline
from scripts.etl.dropbox_ingest import ingest_dropbox_folder
from scripts.etl.logging_utils import build_logger
from scripts.etl.master_ingest import refresh_master_tables
from scripts.etl.selenium_downloader import SeleniumDownloader
from scripts.etl.settings import AppSettings


class QueueLogHandler:
    def __init__(self, log_queue: "queue.Queue[str]") -> None:
        self.log_queue = log_queue

    def write(self, message: str) -> None:
        text = message.strip()
        if text:
            self.log_queue.put(text)


class ETLControlApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("メディア広告ETL管理 / Media Ad ETL Control")
        self.root.geometry("1100x760")

        self.settings = AppSettings.from_env()
        self.settings.ensure_directories()

        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.busy = False
        self.last_downloaded_csv: Path | None = None
        self.last_cleaned_csv: Path | None = None

        self.date_from_var = tk.StringVar(value=(date.today() - timedelta(days=7)).strftime("%Y-%m-%d"))
        self.date_to_var = tk.StringVar(value=date.today().strftime("%Y-%m-%d"))
        self.selenium_site_var = tk.StringVar(value=self.settings.selenium_site_name)
        self.source_csv_var = tk.StringVar()
        self.cleaned_csv_var = tk.StringVar()
        self.skip_dropbox_var = tk.BooleanVar(value=False)
        self.skip_master_var = tk.BooleanVar(value=False)
        self.skip_view_var = tk.BooleanVar(value=False)
        self.export_powerquery_var = tk.BooleanVar(value=False)

        self._build_ui()
        self._drain_log_queue()

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=BOTH, expand=True)

        input_frame = ttk.LabelFrame(container, text="実行パラメータ / Run Parameters", padding=10)
        input_frame.pack(fill=X)

        ttk.Label(input_frame, text="開始日 (YYYY-MM-DD)").grid(row=0, column=0, sticky=W, padx=4, pady=4)
        ttk.Entry(input_frame, textvariable=self.date_from_var, width=18).grid(row=0, column=1, sticky=W, padx=4, pady=4)

        ttk.Label(input_frame, text="終了日 (YYYY-MM-DD)").grid(row=0, column=2, sticky=W, padx=4, pady=4)
        ttk.Entry(input_frame, textvariable=self.date_to_var, width=18).grid(row=0, column=3, sticky=W, padx=4, pady=4)

        ttk.Label(input_frame, text="Seleniumサイト").grid(row=0, column=4, sticky=W, padx=4, pady=4)
        ttk.Entry(input_frame, textvariable=self.selenium_site_var, width=16).grid(row=0, column=5, sticky=W, padx=4, pady=4)

        ttk.Label(input_frame, text="元CSV / Source CSV").grid(row=1, column=0, sticky=W, padx=4, pady=4)
        ttk.Entry(input_frame, textvariable=self.source_csv_var, width=74).grid(
            row=1,
            column=1,
            columnspan=4,
            sticky=W,
            padx=4,
            pady=4,
        )
        ttk.Button(input_frame, text="参照 / Browse", command=self._pick_source_csv).grid(row=1, column=5, sticky=W, padx=4, pady=4)

        ttk.Label(input_frame, text="加工済みCSV / Cleaned CSV").grid(row=2, column=0, sticky=W, padx=4, pady=4)
        ttk.Entry(input_frame, textvariable=self.cleaned_csv_var, width=74).grid(
            row=2,
            column=1,
            columnspan=4,
            sticky=W,
            padx=4,
            pady=4,
        )
        ttk.Button(input_frame, text="参照 / Browse", command=self._pick_cleaned_csv).grid(row=2, column=5, sticky=W, padx=4, pady=4)

        options_frame = ttk.Frame(input_frame)
        options_frame.grid(row=3, column=0, columnspan=6, sticky=W, padx=4, pady=(6, 2))
        ttk.Checkbutton(options_frame, text="Dropbox取込をスキップ（全体実行時）", variable=self.skip_dropbox_var).pack(side=LEFT, padx=(0, 10))
        ttk.Checkbutton(options_frame, text="マスタ更新をスキップ（全体実行時）", variable=self.skip_master_var).pack(side=LEFT, padx=(0, 10))
        ttk.Checkbutton(options_frame, text="View更新をスキップ（全体実行時）", variable=self.skip_view_var).pack(side=LEFT, padx=(0, 10))
        ttk.Checkbutton(options_frame, text="PowerQuery CSVを出力（全体実行時）", variable=self.export_powerquery_var).pack(side=LEFT)

        button_frame = ttk.LabelFrame(container, text="機能実行 / Actions", padding=10)
        button_frame.pack(fill=X, pady=(10, 0))

        buttons = [
            ("1) SeleniumでCSV取得", self._action_download),
            ("2) 元CSVをrawテーブルへ投入", self._action_load_raw),
            ("3) 元CSVをクレンジング", self._action_clean_csv),
            ("4) 加工済みCSVをDB反映", self._action_load_cleaned),
            ("5) Dropboxフォルダ取込", self._action_ingest_dropbox),
            ("6) マスタテーブル更新（全量入替）", self._action_refresh_masters),
            ("7) Viewを更新", self._action_refresh_views),
            ("8) PowerQuery CSVを出力", self._action_export_powerquery),
            ("全工程を実行 / Run Full Pipeline", self._action_full_pipeline),
        ]

        self.action_buttons: list[ttk.Button] = []
        for index, (label, command) in enumerate(buttons):
            row = index // 2
            col = index % 2
            btn = ttk.Button(button_frame, text=label, command=command)
            btn.grid(row=row, column=col, sticky=W, padx=6, pady=6)
            self.action_buttons.append(btn)

        log_frame = ttk.LabelFrame(container, text="実行ログ / Execution Log", padding=10)
        log_frame.pack(fill=BOTH, expand=True, pady=(10, 0))

        self.log_text = scrolledtext.ScrolledText(log_frame, height=20, wrap="word")
        self.log_text.pack(fill=BOTH, expand=True)
        self.log_text.configure(state="disabled")

        self.status_var = tk.StringVar(value="待機中 / Ready")
        ttk.Label(container, textvariable=self.status_var).pack(anchor=W, pady=(8, 0))

    def _pick_source_csv(self) -> None:
        file_path = filedialog.askopenfilename(
            title="元CSVを選択",
            filetypes=[("CSVファイル", "*.csv"), ("すべてのファイル", "*.*")],
            initialdir=str(self.settings.download_dir_path),
        )
        if file_path:
            self.source_csv_var.set(file_path)

    def _pick_cleaned_csv(self) -> None:
        file_path = filedialog.askopenfilename(
            title="加工済みCSVを選択",
            filetypes=[("CSVファイル", "*.csv"), ("すべてのファイル", "*.*")],
            initialdir=str(self.settings.processed_dir_path),
        )
        if file_path:
            self.cleaned_csv_var.set(file_path)

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert(END, f"{message}\n")
        self.log_text.see(END)
        self.log_text.configure(state="disabled")

    def _drain_log_queue(self) -> None:
        while not self.log_queue.empty():
            self._append_log(self.log_queue.get_nowait())
        self.root.after(150, self._drain_log_queue)

    def _set_busy(self, is_busy: bool, status_text: str) -> None:
        self.busy = is_busy
        self.status_var.set(status_text)
        state = "disabled" if is_busy else "normal"
        for button in self.action_buttons:
            button.configure(state=state)

    def _run_async(self, action_name: str, task_fn) -> None:
        if self.busy:
            messagebox.showwarning("実行中", "別の処理が実行中です。完了まで待ってください。")
            return

        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._set_busy(True, f"実行中: {action_name}")
        self.log_queue.put(f"=== 開始 {action_name} | run_id={run_id} ===")

        def _runner() -> None:
            try:
                logger = self._build_logger_for_ui(run_id)
                task_fn(logger, run_id)
                self.log_queue.put(f"=== 完了 {action_name} ===")
            except Exception as exc:
                self.log_queue.put(f"=== エラー {action_name}: {exc} ===")
            finally:
                self.root.after(0, lambda: self._set_busy(False, "待機中 / Ready"))

        threading.Thread(target=_runner, daemon=True).start()

    def _set_var_threadsafe(self, variable: tk.StringVar, value: str) -> None:
        self.root.after(0, lambda: variable.set(value))

    def _build_logger_for_ui(self, run_id: str):
        logger = build_logger(run_id=run_id, log_dir=self.settings.log_dir_path)
        ui_handler = QueueLogHandler(self.log_queue)
        return _UILogProxy(logger, ui_handler)

    def _resolve_source_csv(self) -> Path:
        if self.source_csv_var.get().strip():
            source = Path(self.source_csv_var.get().strip())
            if not source.exists():
                raise FileNotFoundError(f"Source CSV not found: {source}")
            return source
        if self.last_downloaded_csv and self.last_downloaded_csv.exists():
            return self.last_downloaded_csv
        latest = self._latest_csv(self.settings.download_dir_path)
        if latest:
            return latest
        raise FileNotFoundError("No source CSV available. Download or choose a file first.")

    def _resolve_cleaned_csv(self) -> Path:
        if self.cleaned_csv_var.get().strip():
            cleaned = Path(self.cleaned_csv_var.get().strip())
            if not cleaned.exists():
                raise FileNotFoundError(f"Cleaned CSV not found: {cleaned}")
            return cleaned
        if self.last_cleaned_csv and self.last_cleaned_csv.exists():
            return self.last_cleaned_csv
        latest = self._latest_csv(self.settings.processed_dir_path)
        if latest:
            return latest
        raise FileNotFoundError("No cleaned CSV available. Run clean step or choose a file first.")

    @staticmethod
    def _latest_csv(directory: Path) -> Path | None:
        files = list(directory.glob("*.csv"))
        if not files:
            return None
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files[0]

    def _action_download(self) -> None:
        def _task(logger, _run_id: str) -> None:
            downloader = SeleniumDownloader(self.settings, logger)
            downloaded = downloader.download_csv(
                date_from=self.date_from_var.get().strip(),
                date_to=self.date_to_var.get().strip(),
                site_name=self.selenium_site_var.get().strip() or None,
            )
            self.last_downloaded_csv = downloaded
            self._set_var_threadsafe(self.source_csv_var, str(downloaded))

        self._run_async("SeleniumでCSV取得", _task)

    def _action_load_raw(self) -> None:
        def _task(logger, run_id: str) -> None:
            source_csv = self._resolve_source_csv()
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            db.load_raw_csv_file(source_csv, self.settings.findin_raw_table, run_id=run_id)

        self._run_async("元CSVをrawテーブルへ投入", _task)

    def _action_clean_csv(self) -> None:
        def _task(logger, run_id: str) -> None:
            source_csv = self._resolve_source_csv()
            output_csv = self.settings.processed_dir_path / f"findin_cleaned_{run_id}.csv"
            clean_findin_csv(
                source_csv=source_csv,
                output_csv=output_csv,
                required_columns=self.settings.findin_required_columns,
                logger=logger,
                run_id=run_id,
            )
            self.last_cleaned_csv = output_csv
            self._set_var_threadsafe(self.cleaned_csv_var, str(output_csv))

        self._run_async("元CSVをクレンジング", _task)

    def _action_load_cleaned(self) -> None:
        def _task(logger, _run_id: str) -> None:
            cleaned_csv = self._resolve_cleaned_csv()
            cleaned_df = pd.read_csv(cleaned_csv, encoding="utf-8-sig")
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            db.load_dataframe_to_table(
                cleaned_df,
                self.settings.findin_clean_table,
                if_exists=self.settings.findin_clean_table_if_exists,
            )

        self._run_async("加工済みCSVをDB反映", _task)

    def _action_ingest_dropbox(self) -> None:
        def _task(logger, run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            ingest_dropbox_folder(self.settings, db, logger, run_id)

        self._run_async("Dropboxフォルダ取込", _task)

    def _action_refresh_masters(self) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            refresh_master_tables(self.settings, db, logger)

        self._run_async("マスタテーブル更新", _task)

    def _action_refresh_views(self) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.view_sql_files]
            db.run_sql_files(sql_files)

        self._run_async("Viewを更新", _task)

    def _action_export_powerquery(self) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            output_csv = self.settings.dropbox_export_dir_path / self.settings.powerquery_export_filename
            db.export_query_to_csv(
                f"SELECT * FROM {self.settings.powerquery_view_name}",
                output_csv,
            )

        self._run_async("PowerQuery CSVを出力", _task)

    def _action_full_pipeline(self) -> None:
        def _task(logger, run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()

            source_csv = self.source_csv_var.get().strip()
            if source_csv:
                source_path = Path(source_csv)
                if not source_path.exists():
                    raise FileNotFoundError(f"Source CSV not found: {source_path}")
            else:
                downloader = SeleniumDownloader(self.settings, logger)
                source_path = downloader.download_csv(
                    date_from=self.date_from_var.get().strip(),
                    date_to=self.date_to_var.get().strip(),
                    site_name=self.selenium_site_var.get().strip() or None,
                )
                self.last_downloaded_csv = source_path
                self._set_var_threadsafe(self.source_csv_var, str(source_path))

            db.load_raw_csv_file(source_path, self.settings.findin_raw_table, run_id=run_id)

            output_csv = self.settings.processed_dir_path / f"findin_cleaned_{run_id}.csv"
            cleaned_df = clean_findin_csv(
                source_csv=source_path,
                output_csv=output_csv,
                required_columns=self.settings.findin_required_columns,
                logger=logger,
                run_id=run_id,
            )
            self.last_cleaned_csv = output_csv
            self._set_var_threadsafe(self.cleaned_csv_var, str(output_csv))

            db.load_dataframe_to_table(
                cleaned_df,
                self.settings.findin_clean_table,
                if_exists=self.settings.findin_clean_table_if_exists,
            )

            if not self.skip_dropbox_var.get():
                ingest_dropbox_folder(self.settings, db, logger, run_id)

            if not self.skip_master_var.get():
                refresh_master_tables(self.settings, db, logger)

            if not self.skip_view_var.get():
                sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.view_sql_files]
                db.run_sql_files(sql_files)

            if self.export_powerquery_var.get():
                output_powerquery = self.settings.dropbox_export_dir_path / self.settings.powerquery_export_filename
                db.export_query_to_csv(
                    f"SELECT * FROM {self.settings.powerquery_view_name}",
                    output_powerquery,
                )

        self._run_async("全工程を実行", _task)


class _UILogProxy:
    def __init__(self, logger, ui_handler: QueueLogHandler) -> None:
        self._logger = logger
        self._ui_handler = ui_handler

    def info(self, message: str, *args) -> None:
        self._logger.info(message, *args)
        self._ui_handler.write(message % args if args else message)

    def warning(self, message: str, *args) -> None:
        self._logger.warning(message, *args)
        self._ui_handler.write("WARNING: " + (message % args if args else message))

    def error(self, message: str, *args) -> None:
        self._logger.error(message, *args)
        self._ui_handler.write("ERROR: " + (message % args if args else message))


def main() -> None:
    root = tk.Tk()
    ETLControlApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
