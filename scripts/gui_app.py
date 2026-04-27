from __future__ import annotations

import queue
import threading
import time
from datetime import date, datetime
from pathlib import Path
from tkinter import BOTH, END, LEFT, W, X, filedialog, messagebox, scrolledtext, ttk
import tkinter as tk

import pandas as pd
from sqlalchemy import text

from scripts.etl.csv_transformer import clean_findin_csv
from scripts.etl.db_loader import DatabasePipeline
from scripts.etl.logging_utils import build_logger
from scripts.etl.master_export import EXPORT_TARGETS, export_all_masters_to_excel
from scripts.etl.master_ingest import (
    refresh_master_tables,
    replace_findin_job_bucket_rule_table_from_file,
    replace_media_bucket_rule_table_from_files,
    replace_store_key_map_table_from_file,
    replace_store_master_table_from_file,
)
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
    _JOM_INTER_MONTH_WAIT_MINUTES = 30

    _USAGE_GUIDE = (
        "1) ダウンロード -> 2)/3) raw取込 -> 4) raw起点のマスク更新+集計更新 が基本運用です。\n"
        "5) はPowerQuery出力専用。マスタ更新は M1-1 ~ M3、一括は「全工程を実行」を使います。\n"
        "実行条件は各ボタン押下時のダイアログで指定します。"
    )

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("メディア広告ETL管理 / Media Ad ETL Control")
        self.root.geometry("980x740")
        self.root.minsize(900, 640)

        self.settings = AppSettings.from_env()
        self.settings.ensure_directories()

        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.busy = False

        self.last_downloaded_applicant_files: list[Path] = []
        self.last_downloaded_cost_file: Path | None = None
        self.last_cleaned_csv: Path | None = None
        self.selected_applicant_raw_files: list[Path] = []
        self.selected_cost_raw_files: list[Path] = []

        current_month = date.today().replace(day=1).strftime("%Y-%m")
        self.date_from_var = tk.StringVar(value=current_month)
        self.date_to_var = tk.StringVar(value=current_month)
        self.selenium_site_var = tk.StringVar(value=self.settings.selenium_site_name)

        self.source_csv_var = tk.StringVar()
        self.cost_source_var = tk.StringVar()
        self.cleaned_csv_var = tk.StringVar()
        self.applicant_folder_var = tk.StringVar()
        self.cost_folder_var = tk.StringVar()

        self._build_ui()
        self._drain_log_queue()

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=8)
        container.pack(fill=BOTH, expand=True)

        guide_frame = ttk.LabelFrame(container, text="操作ガイド / Quick Guide", padding=6)
        guide_frame.pack(fill=X, pady=(0, 6))
        ttk.Label(guide_frame, text=self._USAGE_GUIDE, justify=LEFT, wraplength=920).pack(anchor=W, fill=X)

        button_frame = ttk.LabelFrame(container, text="機能実行 / Actions", padding=6)
        button_frame.pack(fill=X, pady=(0, 0))

        buttons = [
            (
                "1) Seleniumで元データをダウンロード（応募者データ・掲載費用データ）",
                self._action_download,
            ),
            (
                "2) 応募者データ元を選択してrawテーブルへ投入",
                self._action_load_raw,
            ),
            (
                "3) 掲載費用データ元を選択してrawテーブルへ投入",
                self._action_jom_cost_load,
            ),
            (
                "4) 応募者rawのマスク更新＋stg/mart集計＋View更新",
                self._action_clean_and_load_applicant,
            ),
            (
                "5) PowerQuery CSVを出力",
                self._action_export_powerquery,
            ),
            (
                "全工程を実行 / Run Full Pipeline (応募者+費用+mart)",
                self._action_full_pipeline,
            ),
        ]

        button_frame.columnconfigure(0, weight=1)
        button_frame.columnconfigure(1, weight=1)
        self.action_buttons: list[ttk.Button] = []
        for index, (label, command) in enumerate(buttons):
            row = index // 2
            col = index % 2
            btn = ttk.Button(button_frame, text=label, command=command)
            btn.grid(row=row, column=col, sticky="ew", padx=4, pady=3)
            self.action_buttons.append(btn)

        master_frame = ttk.LabelFrame(container, text="マスタ更新 / Master Replace (全入替)", padding=6)
        master_frame.pack(fill=X, pady=(6, 0))

        master_buttons = [
            (
                "M1-1) 媒体分類マスタをファイル指定して全入替",
                self._action_replace_media_classification_master,
            ),
            (
                "M1-2) Findin媒体くくり変換マスタをファイル指定して全入替",
                self._action_replace_findin_media_bucket_master,
            ),
            (
                "M1-3) BI媒体くくり変換マスタをファイル指定して全入替",
                self._action_replace_bi_media_bucket_master,
            ),
            (
                "M1-4) Findin職業くくり変換マスタをファイル指定して全入替",
                self._action_replace_findin_job_bucket_master,
            ),
            (
                "M2) 店舗キー対応マスタをファイル指定して全入替",
                self._action_replace_store_key_map_master,
            ),
            (
                "M3) 店舗一覧マスタをファイル指定して全入替",
                self._action_replace_store_master,
            ),
            (
                "M-EX) 現在のDBマスタをExcelに書き出し（バックアップ用）",
                self._action_export_masters_to_excel,
            ),
        ]

        master_frame.columnconfigure(0, weight=1)
        master_frame.columnconfigure(1, weight=1)
        for index, (label, command) in enumerate(master_buttons):
            row = index // 2
            col = index % 2
            btn = ttk.Button(master_frame, text=label, command=command)
            btn.grid(row=row, column=col, sticky="ew", padx=4, pady=3)
            self.action_buttons.append(btn)

        utility_frame = ttk.LabelFrame(container, text="低頻度機能 / Optional Utilities", padding=6)
        utility_frame.pack(fill=X, pady=(6, 0))
        utility_frame.columnconfigure(0, weight=1)
        utility_frame.columnconfigure(1, weight=1)

        utility_buttons = [
            (
                "U1) 媒体くくりパターン一覧CSVを出力（cp932）",
                self._action_export_applicant_bucketed_media_join_csv,
            ),
        ]

        for index, (label, command) in enumerate(utility_buttons):
            row = index // 2
            col = index % 2
            btn = ttk.Button(utility_frame, text=label, command=command)
            btn.grid(row=row, column=col, sticky="ew", padx=4, pady=3)
            self.action_buttons.append(btn)

        zaiseki_frame = ttk.LabelFrame(container, text="在籍目標データ / Zaiseki Target", padding=6)
        zaiseki_frame.pack(fill=X, pady=(6, 0))
        zaiseki_frame.columnconfigure(0, weight=1)
        zaiseki_frame.columnconfigure(1, weight=1)

        zaiseki_buttons = [
            (
                "Z1) 在籍目標データを更新（既定フォルダ自動取込）",
                self._action_load_zaiseki_auto,
            ),
            (
                "Z2) 在籍目標データを更新（ファイル個別指定）",
                self._action_load_zaiseki_pick,
            ),
        ]
        for index, (label, command) in enumerate(zaiseki_buttons):
            row = index // 2
            col = index % 2
            btn = ttk.Button(zaiseki_frame, text=label, command=command)
            btn.grid(row=row, column=col, sticky="ew", padx=4, pady=3)
            self.action_buttons.append(btn)

        log_frame = ttk.LabelFrame(container, text="実行ログ / Execution Log", padding=6)
        log_frame.pack(fill=BOTH, expand=True, pady=(6, 0))

        self.log_text = scrolledtext.ScrolledText(log_frame, height=14, wrap="word")
        self.log_text.pack(fill=BOTH, expand=True)
        self.log_text.configure(state="disabled")

        self.status_var = tk.StringVar(value="待機中 / Ready")
        ttk.Label(container, textvariable=self.status_var).pack(anchor=W, pady=(8, 0))

    def _pick_source_csv(self) -> None:
        file_path = filedialog.askopenfilename(
            title="応募者元CSVを選択",
            filetypes=[("CSVファイル", "*.csv"), ("すべてのファイル", "*.*")],
            initialdir=str(self.settings.raw_applicant_dir_path),
        )
        if file_path:
            self.source_csv_var.set(file_path)

    def _pick_cost_source_file(self) -> None:
        file_path = filedialog.askopenfilename(
            title="費用ファイルを選択",
            filetypes=[
                ("Excel/CSV", "*.xlsx *.xlsm *.xls *.csv"),
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("CSV", "*.csv"),
                ("すべてのファイル", "*.*"),
            ],
            initialdir=str(self.settings.raw_cost_dir_path),
        )
        if file_path:
            self.cost_source_var.set(file_path)

    def _pick_applicant_folder(self) -> None:
        folder_path = filedialog.askdirectory(
            title="応募者CSVフォルダを選択",
            initialdir=str(self.settings.raw_applicant_dir_path),
        )
        if folder_path:
            self.applicant_folder_var.set(folder_path)

    def _pick_cost_folder(self) -> None:
        folder_path = filedialog.askdirectory(
            title="費用ファイルフォルダを選択",
            initialdir=str(self.settings.raw_cost_dir_path),
        )
        if folder_path:
            self.cost_folder_var.set(folder_path)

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

    def _run_async(self, action_name: str, task_fn, confirm_message: str | None = None) -> None:
        if self.busy:
            messagebox.showwarning("実行中", "別の処理が実行中です。完了まで待ってください。")
            return

        if confirm_message and not messagebox.askyesno("実行確認", confirm_message):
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

    @staticmethod
    def _initial_dir_from_var(folder_var: tk.StringVar, fallback: Path) -> Path:
        raw_value = folder_var.get().strip()
        if not raw_value:
            return fallback

        path = Path(raw_value)
        if not path.is_absolute():
            path = (Path.cwd() / path).resolve()
        else:
            path = path.resolve()

        if path.exists() and path.is_dir():
            return path
        return fallback

    def _choose_folder_dialog(self, title: str, initial_dir: Path) -> Path | None:
        folder_path = filedialog.askdirectory(title=title, initialdir=str(initial_dir))
        if not folder_path:
            return None

        folder = Path(folder_path)
        if not folder.is_absolute():
            folder = (Path.cwd() / folder).resolve()
        else:
            folder = folder.resolve()
        return folder

    def _choose_master_file_dialog(
        self,
        title: str,
        initial_dir: Path,
        filetypes: list[tuple[str, str]],
    ) -> Path | None:
        file_path = filedialog.askopenfilename(
            title=title,
            initialdir=str(initial_dir),
            filetypes=filetypes,
        )
        if not file_path:
            return None

        selected = Path(file_path)
        if not selected.is_absolute():
            selected = (Path.cwd() / selected).resolve()
        else:
            selected = selected.resolve()

        if not selected.exists():
            messagebox.showerror("ファイル未検出", f"ファイルが見つかりません: {selected}")
            return None
        return selected

    def _run_media_bucket_replace(
        self,
        *,
        action_name: str,
        findin_path: Path,
        bi_path: Path,
        classification_path: Path,
        selected_label: str,
        selected_path: Path,
    ) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            replace_media_bucket_rule_table_from_files(
                settings=self.settings,
                db=db,
                logger=logger,
                findin_media_bucket_path=findin_path,
                bi_media_bucket_path=bi_path,
                media_classification_path=classification_path,
            )

        self._run_async(
            action_name,
            _task,
            confirm_message=(
                "dim.media_bucket_rule / dim.media_bucket_classification を全入替します。\n"
                f"- 選択対象: {selected_label} = {selected_path.name}\n"
                f"- 媒体分類: {classification_path.name}\n"
                f"- Findin媒体: {findin_path.name}\n"
                f"- BI媒体: {bi_path.name}\n"
                "実行しますか？"
            ),
        )

    def _action_replace_media_classification_master(self) -> None:
        classification_path = self._choose_master_file_dialog(
            title="媒体分類マスタを選択",
            initial_dir=self.settings.master_dir_path,
            filetypes=[
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("すべてのファイル", "*.*"),
            ],
        )
        if classification_path is None:
            return

        self._run_media_bucket_replace(
            action_name="媒体分類マスタを反映して媒体ルールを全入替",
            findin_path=self.settings.master_findin_media_bucket_path,
            bi_path=self.settings.master_bi_media_bucket_path,
            classification_path=classification_path,
            selected_label="媒体分類",
            selected_path=classification_path,
        )

    def _action_replace_findin_media_bucket_master(self) -> None:
        findin_path = self._choose_master_file_dialog(
            title="Findin媒体くくり変換マスタを選択",
            initial_dir=self.settings.master_dir_path,
            filetypes=[
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("すべてのファイル", "*.*"),
            ],
        )
        if findin_path is None:
            return

        self._run_media_bucket_replace(
            action_name="Findin媒体マスタを反映して媒体ルールを全入替",
            findin_path=findin_path,
            bi_path=self.settings.master_bi_media_bucket_path,
            classification_path=self.settings.master_media_classification_path,
            selected_label="Findin媒体",
            selected_path=findin_path,
        )

    def _action_replace_bi_media_bucket_master(self) -> None:
        bi_path = self._choose_master_file_dialog(
            title="BI媒体くくり変換マスタを選択",
            initial_dir=self.settings.master_dir_path,
            filetypes=[
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("すべてのファイル", "*.*"),
            ],
        )
        if bi_path is None:
            return

        self._run_media_bucket_replace(
            action_name="BI媒体マスタを反映して媒体ルールを全入替",
            findin_path=self.settings.master_findin_media_bucket_path,
            bi_path=bi_path,
            classification_path=self.settings.master_media_classification_path,
            selected_label="BI媒体",
            selected_path=bi_path,
        )

    def _action_replace_findin_job_bucket_master(self) -> None:
        findin_job_path = self._choose_master_file_dialog(
            title="Findin職業くくり変換マスタを選択",
            initial_dir=self.settings.master_dir_path,
            filetypes=[
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("すべてのファイル", "*.*"),
            ],
        )
        if findin_job_path is None:
            return

        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            replace_findin_job_bucket_rule_table_from_file(
                settings=self.settings,
                db=db,
                logger=logger,
                findin_job_bucket_path=findin_job_path,
            )

        self._run_async(
            "Findin職業くくりマスタを全入替",
            _task,
            confirm_message=(
                "dim.findin_job_bucket_rule を全入替します。\n"
                f"- ファイル: {findin_job_path.name}\n"
                "（2シートを順に読み込みます）\n"
                "実行しますか？"
            ),
        )

    def _action_replace_store_key_map_master(self) -> None:
        store_key_map_path = self._choose_master_file_dialog(
            title="store_key_mapマスタを選択",
            initial_dir=self.settings.master_dir_path,
            filetypes=[
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("すべてのファイル", "*.*"),
            ],
        )
        if store_key_map_path is None:
            return

        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            replace_store_key_map_table_from_file(
                settings=self.settings,
                db=db,
                logger=logger,
                store_key_map_path=store_key_map_path,
            )

        self._run_async(
            "店舗キー対応マスタを全入替",
            _task,
            confirm_message=(
                "dim.store_key_map を全入替します。\n"
                f"- ファイル: {store_key_map_path.name}\n"
                "実行しますか？"
            ),
        )

    def _action_replace_store_master(self) -> None:
        store_master_path = self._choose_master_file_dialog(
            title="店舗一覧マスタを選択",
            initial_dir=self.settings.master_dir_path,
            filetypes=[
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("すべてのファイル", "*.*"),
            ],
        )
        if store_master_path is None:
            return

        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            replace_store_master_table_from_file(
                settings=self.settings,
                db=db,
                logger=logger,
                store_master_path=store_master_path,
            )

        self._run_async(
            "店舗一覧マスタを全入替",
            _task,
            confirm_message=(
                "dim.store を全入替します。\n"
                f"- ファイル: {store_master_path.name}\n"
                "実行しますか？"
            ),
        )

    def _action_export_masters_to_excel(self) -> None:
        # 対象マスタの選択ダイアログ
        selected_targets = self._ask_master_export_targets()
        if selected_targets is None:
            return  # キャンセル
        if not selected_targets:
            messagebox.showinfo("マスタ書き出し", "対象が選択されていません。")
            return

        default_dir = (
            Path.home()
            / "SRCグループ Dropbox"
            / "システム用_TSC"
            / "medhia_ad-analysis_data"
            / "export"
        )

        chosen = filedialog.askdirectory(
            title="マスタ出力先フォルダを選択（キャンセルで既定Dropboxフォルダ）",
            initialdir=str(default_dir.parent if default_dir.parent.exists() else Path.home()),
            mustexist=False,
        )
        output_dir = Path(chosen) if chosen else default_dir

        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            written = export_all_masters_to_excel(
                settings=self.settings,
                db=db,
                logger=logger,
                output_dir=output_dir,
                targets=selected_targets,
            )
            if not written:
                logger.warning("出力対象のマスタがありませんでした。")
                return
            logger.info("出力件数: %s", len(written))
            for path in written:
                logger.info(" - %s", path)

        target_labels = "\n".join(
            f"  - {EXPORT_TARGETS[k]}" for k in selected_targets
        )
        self._run_async(
            "現在のDBマスタをExcelに書き出し",
            _task,
            confirm_message=(
                "現在DBに登録されているマスタをExcel形式で書き出します。\n"
                f"- 出力先: {output_dir}\n"
                f"- 対象:\n{target_labels}\n"
                "ファイル名にはタイムスタンプが付与されます。実行しますか？"
            ),
        )

    def _ask_master_export_targets(self) -> list[str] | None:
        """マスタ書き出し対象を選択するダイアログ。

        Returns:
            選択されたキーのリスト（EXPORT_TARGETSのキー順）。
            キャンセル時はNone。
        """
        dialog = tk.Toplevel(self.root)
        dialog.title("書き出すマスタを選択")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        ttk.Label(
            dialog,
            text="書き出したいマスタファイルを選択してください:",
        ).pack(padx=16, pady=(16, 8), anchor=W)

        vars_map: dict[str, tk.BooleanVar] = {}
        frame = ttk.Frame(dialog)
        frame.pack(padx=16, pady=4, fill=X)
        for key, label in EXPORT_TARGETS.items():
            var = tk.BooleanVar(value=True)
            vars_map[key] = var
            ttk.Checkbutton(frame, text=label, variable=var).pack(anchor=W)

        # 全選択/全解除ボタン
        btn_frame = ttk.Frame(dialog)
        btn_frame.pack(padx=16, pady=(4, 0), fill=X)

        def _select_all() -> None:
            for v in vars_map.values():
                v.set(True)

        def _clear_all() -> None:
            for v in vars_map.values():
                v.set(False)

        ttk.Button(btn_frame, text="全選択", command=_select_all).pack(side=LEFT, padx=(0, 4))
        ttk.Button(btn_frame, text="全解除", command=_clear_all).pack(side=LEFT)

        result: dict[str, list[str] | None] = {"value": None}

        def _on_ok() -> None:
            result["value"] = [k for k, v in vars_map.items() if v.get()]
            dialog.destroy()

        def _on_cancel() -> None:
            result["value"] = None
            dialog.destroy()

        action_frame = ttk.Frame(dialog)
        action_frame.pack(padx=16, pady=12, fill=X)
        ttk.Button(action_frame, text="OK", command=_on_ok).pack(side=LEFT, padx=(0, 8))
        ttk.Button(action_frame, text="キャンセル", command=_on_cancel).pack(side=LEFT)

        dialog.protocol("WM_DELETE_WINDOW", _on_cancel)
        dialog.wait_window()
        return result["value"]



    def _action_export_applicant_bucketed_media_join_csv(self) -> None:
        default_dir = self.settings.dropbox_export_dir_path
        chosen = filedialog.askdirectory(
            title="CSV出力先フォルダを選択（キャンセルで既定フォルダ）",
            initialdir=str(default_dir if default_dir.exists() else Path.cwd()),
            mustexist=False,
        )
        output_dir = Path(chosen) if chosen else default_dir

        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()

            sql = """
            SELECT DISTINCT
                s.media_bucket AS "媒体くくり",
                a."メディア",
                a."メディア備考",
                a."メディア元名",
                a."何を見て応募しましたか",
                a."何を見て応募しましたか（特定ブランド）",
                a."何を見て応募しましたか（〜230302）" AS "何を見て応募しましたか（～230302）",
                a."店舗へ共有事項"
            FROM stg.applicant_bucketed s
            LEFT JOIN raw.applicant_raw a
              ON a._id = s.applicant_row_id
            WHERE COALESCE(NULLIF(TRIM(COALESCE(s.media_bucket, '')), ''), 'unknown') <> ''
            """

            logger.info("媒体くくりパターン抽出クエリを実行中（applicant_row_idでrawに直接JOIN）")
            with db.engine.connect() as conn:
                df = pd.read_sql(text(sql), conn)
            logger.info("クエリ取得完了: rows=%s", len(df))

            output_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = output_dir / f"applicant_bucketed_media_patterns_{ts}.csv"
            df.to_csv(out_path, index=False, encoding="cp932", errors="replace")

            logger.info("CSV出力完了: %s (rows=%s, encoding=cp932)", out_path, len(df))

        self._run_async(
            "媒体くくりパターン一覧CSVを出力",
            _task,
            confirm_message=(
                "stg.applicant_bucketed と raw.applicant_raw を\n"
                "キー（applicant_no + 応募者ID）で突合し、\n"
                "媒体くくりと媒体関連項目のユニーク組み合わせのみCSV出力します。\n"
                "（応募者ID / applicant_no は出力しません）\n"
                f"- 出力先: {output_dir}\n"
                "- 文字コード: cp932\n"
                "実行しますか？"
            ),
        )

    def _action_load_zaiseki_auto(self) -> None:
        """既定フォルダから在籍目標データを自動取込（タスクスケジューラと同じ動作）。"""
        from scripts.etl.zaiseki_ingest import discover_zaiseki_inputs, run_zaiseki_pipeline

        goal_csv, monthly_xlsxs = discover_zaiseki_inputs(self.settings)
        export_path = self.settings.zaiseki_export_csv_path_value
        confirm = (
            "在籍目標データを既定フォルダから取込み、DBへ更新追記します。\n"
            f"- 目標数CSV: {goal_csv if goal_csv else '(未検出)'}\n"
            f"- 月別集計 ({len(monthly_xlsxs)}件): {self.settings.zaiseki_monthly_dir_path}\n"
            f"- 投入先テーブル: {self.settings.zaiseki_target_table}\n"
            f"- CSV出力: {export_path if export_path else '(無効)'}\n"
            "実行しますか？"
        )

        def _task(logger, _run_id: str) -> None:
            run_zaiseki_pipeline(settings=self.settings, logger=logger)

        self._run_async("在籍目標データ取込（自動）", _task, confirm_message=confirm)

    def _action_load_zaiseki_pick(self) -> None:
        """ファイルを個別に選択して在籍目標データを取込む。"""
        from scripts.etl.zaiseki_ingest import run_zaiseki_pipeline

        goal_csv = filedialog.askopenfilename(
            title="QlikSense-目標数データ.csv を選択",
            filetypes=[("CSVファイル", "*.csv"), ("すべてのファイル", "*.*")],
            initialdir=str(self.settings.zaiseki_goal_dir_path),
        )
        if not goal_csv:
            messagebox.showwarning("中断", "目標数データCSVが未選択のため中止しました。")
            return
        monthly_files = filedialog.askopenfilenames(
            title="QlikSense月別集計 Excel（複数可・スキップ可）を選択",
            filetypes=[
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("すべてのファイル", "*.*"),
            ],
            initialdir=str(self.settings.zaiseki_monthly_dir_path),
        )

        export_default = self.settings.zaiseki_export_csv_path_value
        export_chosen = filedialog.asksaveasfilename(
            title="加工済みCSVの出力先（キャンセルで設定値を使用、空ならスキップ）",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialdir=str(export_default.parent) if export_default else str(self.settings.processed_dir_path),
            initialfile=export_default.name if export_default else "在籍目標データ.csv",
        )
        export_path = Path(export_chosen) if export_chosen else export_default

        monthly_paths = [Path(p) for p in monthly_files]

        confirm = (
            "選択ファイルで在籍目標データを取込み、DBへ更新追記します。\n"
            f"- 目標数CSV: {Path(goal_csv).name}\n"
            f"- 月別集計: {len(monthly_paths)} 件\n"
            f"- 投入先テーブル: {self.settings.zaiseki_target_table}\n"
            f"- CSV出力: {export_path if export_path else '(無効)'}\n"
            "実行しますか？"
        )

        def _task(logger, _run_id: str) -> None:
            run_zaiseki_pipeline(
                settings=self.settings,
                logger=logger,
                goal_csv_path=Path(goal_csv),
                monthly_xlsx_paths=monthly_paths,
                export_csv_path=export_path,
            )

        self._run_async("在籍目標データ取込（個別指定）", _task, confirm_message=confirm)

    def _ask_download_request_dialog(self, title: str, include_site: bool = True) -> tuple[str, str, str] | None:
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()

        default_site = (self.selenium_site_var.get().strip() or self.settings.selenium_site_name or "findin").lower()
        if default_site not in {"findin", "jom"}:
            default_site = "findin"

        current_month = date.today().replace(day=1).strftime("%Y-%m")
        site_var = tk.StringVar(value=default_site)
        start_month_var = tk.StringVar(value=self.date_from_var.get().strip() or current_month)
        end_month_var = tk.StringVar(value=self.date_to_var.get().strip() or current_month)
        error_var = tk.StringVar(value="")
        result: dict[str, str] = {}

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=BOTH, expand=True)

        row = 0
        if include_site:
            ttk.Label(frame, text="データ種別").grid(row=row, column=0, sticky=W, padx=4, pady=4)
            ttk.Radiobutton(frame, text="応募者データ (findin)", value="findin", variable=site_var).grid(
                row=row,
                column=1,
                sticky=W,
                padx=4,
                pady=4,
            )
            row += 1
            ttk.Radiobutton(frame, text="掲載費用データ (jom)", value="jom", variable=site_var).grid(
                row=row,
                column=1,
                sticky=W,
                padx=4,
                pady=4,
            )
            row += 1

        ttk.Label(frame, text="開始月 (YYYY-MM)").grid(row=row, column=0, sticky=W, padx=4, pady=4)
        start_entry = ttk.Entry(frame, textvariable=start_month_var, width=14)
        start_entry.grid(row=row, column=1, sticky=W, padx=4, pady=4)
        row += 1

        ttk.Label(frame, text="終了月 (YYYY-MM)").grid(row=row, column=0, sticky=W, padx=4, pady=4)
        ttk.Entry(frame, textvariable=end_month_var, width=14).grid(row=row, column=1, sticky=W, padx=4, pady=4)
        row += 1

        tk.Label(frame, textvariable=error_var, fg="#b91c1c", anchor="w", justify="left").grid(
            row=row,
            column=0,
            columnspan=2,
            sticky=W,
            padx=4,
            pady=(0, 4),
        )
        row += 1

        def _on_ok() -> None:
            selected_site = site_var.get().strip().lower() if include_site else "findin"
            if selected_site not in {"findin", "jom"}:
                error_var.set("データ種別を選択してください。")
                return

            month_from_raw = start_month_var.get().strip()
            month_to_raw = end_month_var.get().strip()
            month_from = self._parse_ym(month_from_raw)
            month_to = self._parse_ym(month_to_raw)
            if not month_from or not month_to:
                error_var.set("開始月/終了月は YYYY-MM 形式で入力してください。")
                return
            if month_from > month_to:
                error_var.set("開始月は終了月以前を指定してください。")
                return

            result["site"] = selected_site
            result["date_from"] = month_from.strftime("%Y-%m")
            result["date_to"] = month_to.strftime("%Y-%m")
            dialog.destroy()

        def _on_cancel() -> None:
            dialog.destroy()

        button_frame = ttk.Frame(frame)
        button_frame.grid(row=row, column=0, columnspan=2, sticky="e", padx=4, pady=(4, 0))
        ttk.Button(button_frame, text="キャンセル", command=_on_cancel).pack(side=LEFT, padx=(0, 8))
        ttk.Button(button_frame, text="進む", command=_on_ok).pack(side=LEFT)

        dialog.bind("<Return>", lambda _event: _on_ok())
        dialog.bind("<Escape>", lambda _event: _on_cancel())
        start_entry.focus_set()

        self.root.wait_window(dialog)
        if not result:
            return None
        return result["site"], result["date_from"], result["date_to"]

    def _ask_applicant_files_dialog(self, title_prefix: str) -> list[Path] | None:
        initial_dir = self._initial_dir_from_var(self.applicant_folder_var, self.settings.raw_applicant_dir_path)
        selected_folder = self._choose_folder_dialog(f"{title_prefix}: 応募者フォルダを選択", initial_dir=initial_dir)
        if selected_folder is None:
            return None

        self.applicant_folder_var.set(str(selected_folder))
        selected_files = self._select_files_in_folder_dialog(
            folder=selected_folder,
            title=f"{title_prefix}: 応募者CSVを選択（複数可）",
            filetypes=[("CSVファイル", "*.csv"), ("すべてのファイル", "*.*")],
        )
        return selected_files

    def _ask_cost_files_dialog(self, title_prefix: str) -> list[Path] | None:
        initial_dir = self._initial_dir_from_var(self.cost_folder_var, self.settings.raw_cost_dir_path)
        selected_folder = self._choose_folder_dialog(f"{title_prefix}: 費用フォルダを選択", initial_dir=initial_dir)
        if selected_folder is None:
            return None

        self.cost_folder_var.set(str(selected_folder))
        selected_files = self._select_files_in_folder_dialog(
            folder=selected_folder,
            title=f"{title_prefix}: 掲載費用ファイルを選択（複数可）",
            filetypes=[
                ("Excel/CSV", "*.xlsx *.xlsm *.xls *.csv"),
                ("Excel", "*.xlsx *.xlsm *.xls"),
                ("CSV", "*.csv"),
                ("すべてのファイル", "*.*"),
            ],
        )
        return selected_files

    def _build_powerquery_export_targets(self) -> list[tuple[str, str, Path]]:
        return [
            (
                "媒体×店舗（詳細）",
                self.settings.powerquery_view_name,
                self.settings.dropbox_export_dir_path / self.settings.powerquery_export_filename,
            ),
            (
                "媒体×店舗（group by）",
                self.settings.powerquery_group_by_view_name,
                self.settings.dropbox_export_dir_path / self.settings.powerquery_group_by_export_filename,
            ),
            (
                "応募者クレンジング（新）",
                self.settings.powerquery_findin_cleaned_view_name,
                self.settings.dropbox_export_dir_path / self.settings.powerquery_findin_cleaned_export_filename,
            ),
        ]

    def _ask_powerquery_export_targets_dialog(self, title: str) -> list[tuple[str, str, Path]] | None:
        targets = self._build_powerquery_export_targets()

        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=BOTH, expand=True)

        ttk.Label(frame, text="出力するCSVを選択してください（複数可）").grid(
            row=0,
            column=0,
            sticky=W,
            padx=4,
            pady=(0, 6),
        )

        selected_vars: list[tk.BooleanVar] = []
        for index, (label, view_name, output_path) in enumerate(targets, start=1):
            var = tk.BooleanVar(value=True)
            selected_vars.append(var)
            text = f"{label}: {output_path.name} ({view_name})"
            ttk.Checkbutton(frame, text=text, variable=var).grid(
                row=index,
                column=0,
                sticky=W,
                padx=4,
                pady=2,
            )

        error_var = tk.StringVar(value="")
        tk.Label(frame, textvariable=error_var, fg="#b91c1c", anchor="w", justify="left").grid(
            row=len(targets) + 1,
            column=0,
            sticky=W,
            padx=4,
            pady=(6, 0),
        )

        result: dict[str, list[tuple[str, str, Path]]] = {}

        def _on_ok() -> None:
            selected: list[tuple[str, str, Path]] = []
            for target, var in zip(targets, selected_vars):
                if var.get():
                    selected.append(target)

            if not selected:
                error_var.set("少なくとも1件選択してください。")
                return

            result["targets"] = selected
            dialog.destroy()

        def _on_cancel() -> None:
            dialog.destroy()

        button_frame = ttk.Frame(frame)
        button_frame.grid(row=len(targets) + 2, column=0, sticky="e", padx=4, pady=(8, 0))
        ttk.Button(button_frame, text="キャンセル", command=_on_cancel).pack(side=LEFT, padx=(0, 8))
        ttk.Button(button_frame, text="出力", command=_on_ok).pack(side=LEFT)

        dialog.bind("<Return>", lambda _event: _on_ok())
        dialog.bind("<Escape>", lambda _event: _on_cancel())

        self.root.wait_window(dialog)
        if "targets" not in result:
            return None
        return result["targets"]

    def _resolve_source_csv(self) -> Path:
        if self.source_csv_var.get().strip():
            source = Path(self.source_csv_var.get().strip())
            if not source.exists():
                raise FileNotFoundError(f"Applicant source CSV not found: {source}")
            return source

        for path in reversed(self.last_downloaded_applicant_files):
            if path.exists() and path.suffix.lower() == ".csv":
                return path

        latest = self._latest_file(self.settings.raw_applicant_dir_path, patterns=["*.csv"])
        if latest:
            return latest

        latest_legacy = self._latest_file(self.settings.download_dir_path, patterns=["*.csv"])
        if latest_legacy:
            return latest_legacy

        raise FileNotFoundError("No applicant source CSV available. Download or choose a file first.")

    def _resolve_applicant_folder(self) -> Path:
        folder_text = self.applicant_folder_var.get().strip()
        folder = Path(folder_text) if folder_text else self.settings.raw_applicant_dir_path
        if not folder.is_absolute():
            folder = (Path.cwd() / folder).resolve()
        if not folder.exists() or not folder.is_dir():
            raise FileNotFoundError(f"Applicant folder not found: {folder}")
        return folder

    def _resolve_cost_source_file(self) -> Path:
        if self.cost_source_var.get().strip():
            source = Path(self.cost_source_var.get().strip())
            if not source.exists():
                raise FileNotFoundError(f"Cost source file not found: {source}")
            return source

        if self.last_downloaded_cost_file and self.last_downloaded_cost_file.exists():
            return self.last_downloaded_cost_file

        patterns = ["*.xlsx", "*.xlsm", "*.xls", "*.csv"]
        latest = self._latest_file(self.settings.raw_cost_dir_path, patterns=patterns)
        if latest:
            return latest

        latest_legacy = self._latest_file(self.settings.download_dir_path, patterns=patterns)
        if latest_legacy:
            return latest_legacy

        raise FileNotFoundError("No cost source file available. Run JOM download or choose a file first.")

    def _resolve_cost_folder(self) -> Path:
        folder_text = self.cost_folder_var.get().strip()
        folder = Path(folder_text) if folder_text else self.settings.raw_cost_dir_path
        if not folder.is_absolute():
            folder = (Path.cwd() / folder).resolve()
        if not folder.exists() or not folder.is_dir():
            raise FileNotFoundError(f"Cost folder not found: {folder}")
        return folder

    def _resolve_cleaned_csv(self) -> Path:
        if self.cleaned_csv_var.get().strip():
            cleaned = Path(self.cleaned_csv_var.get().strip())
            if not cleaned.exists():
                raise FileNotFoundError(f"Cleaned CSV not found: {cleaned}")
            return cleaned

        if self.last_cleaned_csv and self.last_cleaned_csv.exists():
            return self.last_cleaned_csv

        latest = self._latest_file(self.settings.processed_dir_path, patterns=["*.csv"])
        if latest:
            return latest

        raise FileNotFoundError("No cleaned CSV available. Run clean step or choose a file first.")

    @staticmethod
    def _latest_file(directory: Path, patterns: list[str]) -> Path | None:
        files: list[Path] = []
        for pattern in patterns:
            files.extend(directory.glob(pattern))
        if not files:
            return None
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files[0]

    @staticmethod
    def _collect_files(directory: Path, patterns: list[str]) -> list[Path]:
        paths: set[Path] = set()
        for pattern in patterns:
            for file_path in directory.rglob(pattern):
                paths.add(file_path.resolve())
        return sorted(paths)

    @staticmethod
    def _normalize_paths(raw_paths: tuple[str, ...]) -> list[Path]:
        paths: list[Path] = []
        for value in raw_paths:
            path = Path(value)
            if not path.is_absolute():
                path = (Path.cwd() / path).resolve()
            else:
                path = path.resolve()
            paths.append(path)
        return paths

    def _select_files_in_folder_dialog(
        self,
        folder: Path,
        title: str,
        filetypes: list[tuple[str, str]],
    ) -> list[Path]:
        selected_raw = filedialog.askopenfilenames(
            title=title,
            initialdir=str(folder),
            filetypes=filetypes,
        )
        if not selected_raw:
            return []

        selected_paths = self._normalize_paths(selected_raw)
        in_folder: list[Path] = []
        out_of_folder: list[Path] = []
        for path in selected_paths:
            if path == folder or folder in path.parents:
                in_folder.append(path)
            else:
                out_of_folder.append(path)

        if out_of_folder:
            messagebox.showwarning(
                "選択制限",
                "指定フォルダ外のファイルは除外されました。",
            )

        return in_folder

    def _current_selected_applicant_files(self) -> list[Path]:
        selected = [path for path in self.selected_applicant_raw_files if path.exists()]
        if selected:
            return selected
        return [self._resolve_source_csv()]

    @staticmethod
    def _parse_ym(value: str) -> datetime | None:
        normalized = value.strip()
        for fmt in ("%Y-%m", "%Y/%m"):
            try:
                parsed = datetime.strptime(normalized, fmt)
                return datetime(parsed.year, parsed.month, 1)
            except ValueError:
                continue
        return None

    @staticmethod
    def _parse_date(value: str) -> datetime | None:
        normalized = value.strip()
        for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(normalized, fmt)
            except ValueError:
                continue
        return None

    def _estimate_jom_month_count(self, date_from: str | None, date_to: str | None) -> int | None:
        if not date_from or not date_to:
            return None

        month_from = self._parse_ym(date_from)
        month_to = self._parse_ym(date_to)
        if month_from and month_to:
            start = month_from
            end = month_to
        else:
            from_date = self._parse_date(date_from)
            to_date = self._parse_date(date_to)
            if not from_date or not to_date:
                return None
            start = datetime(from_date.year, from_date.month, 1)
            end = datetime(to_date.year, to_date.month, 1)

        if start > end:
            return None

        month_count = (end.year - start.year) * 12 + (end.month - start.month) + 1
        return month_count

    def _apply_download_result(self, downloaded_files: list[Path], site_name: str) -> None:
        normalized_site = site_name.strip().lower()
        if normalized_site == "jom":
            latest_cost = downloaded_files[-1]
            self.last_downloaded_cost_file = latest_cost
            self._set_var_threadsafe(self.cost_source_var, str(latest_cost))
            return

        applicant_files = [p for p in downloaded_files if p.suffix.lower() == ".csv"]
        if applicant_files:
            self.last_downloaded_applicant_files = applicant_files
            self._set_var_threadsafe(self.source_csv_var, str(applicant_files[-1]))

    def _action_download(self) -> None:
        request = self._ask_download_request_dialog("ダウンロード条件を指定", include_site=True)
        if request is None:
            return

        selected_site, date_from, date_to = request
        self.selenium_site_var.set(selected_site)
        self.date_from_var.set(date_from)
        self.date_to_var.set(date_to)

        if selected_site == "jom":
            month_count = self._estimate_jom_month_count(date_from=date_from, date_to=date_to)
            if month_count and month_count > 1:
                wait_minutes = (month_count - 1) * self._JOM_INTER_MONTH_WAIT_MINUTES
                proceed = messagebox.askyesno(
                    "実行確認",
                    (
                        f"JOMは {month_count} か月分を順次取得します。\n"
                        f"サイト制約により、月ごとに {self._JOM_INTER_MONTH_WAIT_MINUTES} 分待機するため、\n"
                        f"待機時間の目安は約 {wait_minutes} 分です。実行しますか？"
                    ),
                )
                if not proceed:
                    return

        def _task(logger, _run_id: str) -> None:
            downloader = SeleniumDownloader(self.settings, logger)
            downloaded_files = downloader.download_csv(
                date_from=date_from,
                date_to=date_to,
                site_name=selected_site,
            )
            self._apply_download_result(downloaded_files, selected_site)

        self._run_async("Seleniumで元データをダウンロード", _task)

    def _action_load_raw(self) -> None:
        selected_files = self._ask_applicant_files_dialog("応募者raw投入")
        if selected_files is None:
            return

        if not selected_files:
            messagebox.showinfo("未選択", "投入する応募者CSVが選択されていません。")
            return

        self.selected_applicant_raw_files = selected_files
        self.source_csv_var.set(str(selected_files[-1]))

        def _task(logger, run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            for index, source_csv in enumerate(selected_files, start=1):
                logger.info("応募者raw投入中 (%s/%s): %s", index, len(selected_files), source_csv)
                db.load_raw_csv_file(source_csv, self.settings.findin_raw_table, run_id=run_id)

        confirm_message = (
            f"応募者CSVを {len(selected_files)} 件、raw.applicant_rawへ投入します。実行しますか？"
            if len(selected_files) > 1
            else None
        )
        self._run_async("応募者データ元を選択してrawテーブルへ投入", _task, confirm_message=confirm_message)

    def _action_load_applicant_folder_raw(self) -> None:
        def _task(logger, run_id: str) -> None:
            source_folder = self._resolve_applicant_folder()
            source_files = self._collect_files(source_folder, patterns=["*.csv"])
            if not source_files:
                raise FileNotFoundError(f"No applicant CSV files found in folder: {source_folder}")

            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            for index, source_csv in enumerate(source_files, start=1):
                logger.info("応募者raw投入中 (%s/%s): %s", index, len(source_files), source_csv)
                db.load_raw_csv_file(source_csv, self.settings.findin_raw_table, run_id=run_id)

        self._run_async(
            "応募者フォルダを一括raw投入",
            _task,
            confirm_message="応募者フォルダ配下のCSVをすべてrawへ投入します。実行しますか？",
        )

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

        self._run_async("応募者元CSVをクレンジング", _task)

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

        self._run_async("応募者加工済みCSVをDB反映", _task)

    def _action_jom_cost_load(self) -> None:
        selected_files = self._ask_cost_files_dialog("掲載費用raw投入")
        if selected_files is None:
            return

        if not selected_files:
            messagebox.showinfo("未選択", "投入する費用ファイルが選択されていません。")
            return

        self.selected_cost_raw_files = selected_files
        self.cost_source_var.set(str(selected_files[-1]))

        def _task(logger, run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            for index, source_file in enumerate(selected_files, start=1):
                logger.info("広告費raw投入中 (%s/%s): %s", index, len(selected_files), source_file)
                db.load_ad_cost_file(source_file, self.settings.dropbox_table, run_id=run_id)

        confirm_message = (
            f"費用ファイルを {len(selected_files)} 件、raw.ad_cost_rawへ投入します。実行しますか？"
            if len(selected_files) > 1
            else None
        )
        self._run_async("掲載費用データ元を選択してrawテーブルへ投入", _task, confirm_message=confirm_message)

    def _action_clean_and_load_applicant(self) -> None:
        def _task(logger, run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            total_start = time.perf_counter()

            logger.info("[4統合 1/3] 応募者PIIマスク層を作成/更新")
            step_start = time.perf_counter()
            db.ensure_applicant_masking_layer()
            db.refresh_applicant_pii_map()
            logger.info("[4統合 1/3] 完了 (%.2f秒)", time.perf_counter() - step_start)

            logger.info("[4統合 2/3] stg/mart再集計を開始（マスタ更新は M1〜M3 で実施済みのものを使用）")
            step_start = time.perf_counter()
            self._run_mart_refresh_sql(db)
            logger.info("[4統合 2/3] 完了 (%.2f秒)", time.perf_counter() - step_start)

            logger.info("[4統合 3/3] View更新を開始")
            step_start = time.perf_counter()
            sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.view_sql_files]
            db.run_sql_files(sql_files)
            logger.info("[4統合 3/3] 完了 (%.2f秒)", time.perf_counter() - step_start)

            logger.info("raw起点の更新処理が完了 (総時間 %.2f秒)", time.perf_counter() - total_start)

        self._run_async(
            "応募者raw起点のマスク更新＋stg/mart集計＋View更新",
            _task,
            confirm_message=(
                "raw.applicant_raw を起点にPIIマスク対応表を更新し、"
                "stg/mart再集計・View更新を連続実行します。\n"
                "（マスタ更新は M1〜M3 のマスタ取込時のみ行われます。本処理では更新しません）\n"
                "（事前に 2) で応募者raw投入を完了していることを確認してください）\n"
                "実行しますか？"
            ),
        )

    def _action_load_cost_folder_raw(self) -> None:
        def _task(logger, run_id: str) -> None:
            source_folder = self._resolve_cost_folder()
            source_files = self._collect_files(source_folder, patterns=["*.xlsx", "*.xlsm", "*.xls", "*.csv"])
            if not source_files:
                raise FileNotFoundError(f"No cost files found in folder: {source_folder}")

            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            for index, source_file in enumerate(source_files, start=1):
                logger.info("広告費raw投入中 (%s/%s): %s", index, len(source_files), source_file)
                db.load_ad_cost_file(source_file, self.settings.dropbox_table, run_id=run_id)

        self._run_async(
            "費用フォルダを一括raw投入",
            _task,
            confirm_message="費用フォルダ配下のファイルをすべてrawへ投入します。実行しますか？",
        )

    def _action_refresh_masters(self) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            refresh_master_tables(self.settings, db, logger)

        self._run_async(
            "マスタテーブル更新",
            _task,
            confirm_message="マスタテーブルを更新します。実行しますか？",
        )

    def _run_mart_refresh_sql(self, db: DatabasePipeline) -> None:
        sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.mart_refresh_sql_files]
        db.run_sql_files(sql_files)

    def _action_refresh_mart(self) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            self._run_mart_refresh_sql(db)

        self._run_async(
            "stg/mart集計SQLを実行",
            _task,
            confirm_message="stg/mart再集計SQLを実行します。完了まで時間がかかる場合があります。実行しますか？",
        )

    def _action_refresh_master_and_mart(self) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            refresh_master_tables(self.settings, db, logger)
            self._run_mart_refresh_sql(db)

        self._run_async(
            "マスタ更新＋stg/mart集計",
            _task,
            confirm_message="マスタ更新とstg/mart再集計を連続実行します。実行しますか？",
        )

    def _action_refresh_views(self) -> None:
        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.view_sql_files]
            db.run_sql_files(sql_files)

        self._run_async("Viewを更新", _task)

    def _action_export_powerquery(self) -> None:
        selected_targets = self._ask_powerquery_export_targets_dialog("PowerQuery CSV出力: 対象を選択")
        if selected_targets is None:
            return

        def _task(logger, _run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()
            for label, view_name, output_path in selected_targets:
                logger.info("PowerQuery CSV出力: %s (%s) -> %s", label, view_name, output_path)
                db.export_query_to_csv(
                    f"SELECT * FROM {view_name}",
                    output_path,
                )

        self._run_async("PowerQuery CSVを出力", _task)

    def _action_full_pipeline(self) -> None:
        use_local_applicant = messagebox.askyesno(
            "全工程設定",
            "応募者データは手元ファイルから取り込みますか？\n（いいえを選ぶとSeleniumダウンロードを実行します）",
        )

        applicant_paths: list[Path] = []
        applicant_period: tuple[str, str] | None = None
        if use_local_applicant:
            selected_files = self._ask_applicant_files_dialog("全工程")
            if selected_files is None:
                return
            if not selected_files:
                messagebox.showinfo("未選択", "応募者データが選択されていません。")
                return
            applicant_paths = selected_files
            self.selected_applicant_raw_files = selected_files
            self.source_csv_var.set(str(selected_files[-1]))
        else:
            request = self._ask_download_request_dialog("全工程: 応募者ダウンロード期間を指定", include_site=False)
            if request is None:
                return
            _site, date_from, date_to = request
            applicant_period = (date_from, date_to)
            self.selenium_site_var.set("findin")
            self.date_from_var.set(date_from)
            self.date_to_var.set(date_to)

        include_cost_ingest = messagebox.askyesno(
            "全工程設定",
            "今回の全工程で掲載費用データも取り込みますか？",
        )

        cost_paths: list[Path] = []
        if include_cost_ingest:
            selected_cost_files = self._ask_cost_files_dialog("全工程")
            if selected_cost_files is None:
                return
            if not selected_cost_files:
                messagebox.showinfo("未選択", "掲載費用データが選択されていません。")
                return
            cost_paths = selected_cost_files
            self.selected_cost_raw_files = selected_cost_files
            self.cost_source_var.set(str(selected_cost_files[-1]))

        run_master_refresh = messagebox.askyesno("全工程設定", "マスタ更新を実行しますか？")
        run_mart_refresh = messagebox.askyesno("全工程設定", "stg/mart集計SQLを実行しますか？")
        run_view_refresh = messagebox.askyesno("全工程設定", "View更新を実行しますか？")
        export_powerquery = messagebox.askyesno("全工程設定", "PowerQuery CSVを出力しますか？")

        selected_export_targets: list[tuple[str, str, Path]] = []
        if export_powerquery:
            selected = self._ask_powerquery_export_targets_dialog("全工程: PowerQuery CSV出力対象を選択")
            if selected is None:
                return
            selected_export_targets = selected

        def _task(logger, run_id: str) -> None:
            db = DatabasePipeline(settings=self.settings, logger=logger)
            db.ensure_schemas()

            logger.info("[FULL 1/6] 応募者raw取込を開始")
            source_paths: list[Path]
            if applicant_paths:
                source_paths = applicant_paths
            else:
                if applicant_period is None:
                    raise ValueError("応募者データの期間指定が取得できませんでした。")
                date_from, date_to = applicant_period

                downloader = SeleniumDownloader(self.settings, logger)
                source_paths = downloader.download_csv(
                    date_from=date_from,
                    date_to=date_to,
                    site_name="findin",
                )
                self._apply_download_result(source_paths, "findin")

            for source_path in source_paths:
                db.load_raw_csv_file(source_path, self.settings.findin_raw_table, run_id=run_id)

            logger.info("[FULL 2/6] 応募者PIIマスク層を作成/更新")
            db.ensure_applicant_masking_layer()
            db.refresh_applicant_pii_map()

            logger.info("[FULL 3/6] 費用データ取込を開始")
            if cost_paths:
                for index, source_path in enumerate(cost_paths, start=1):
                    logger.info("広告費raw投入中 (%s/%s): %s", index, len(cost_paths), source_path)
                    db.load_ad_cost_file(source_path, self.settings.dropbox_table, run_id=run_id)
            else:
                logger.info("費用データの追加取込はスキップ: 既存raw.ad_cost_rawを利用します")

            logger.info("[FULL 4/6] マスタ更新")
            if run_master_refresh:
                refresh_master_tables(self.settings, db, logger)
            else:
                logger.info("マスタ更新をスキップ")

            logger.info("[FULL 5/6] stg/mart更新")
            if run_mart_refresh:
                self._run_mart_refresh_sql(db)
            else:
                logger.info("stg/mart更新をスキップ")

            logger.info("[FULL 6/6] View更新と必要に応じたCSV出力")
            if run_view_refresh:
                sql_files = [self.settings.sql_dir_path / filename for filename in self.settings.view_sql_files]
                db.run_sql_files(sql_files)
            else:
                logger.info("View更新をスキップ")

            if export_powerquery:
                for label, view_name, output_path in selected_export_targets:
                    logger.info("PowerQuery CSV出力: %s (%s) -> %s", label, view_name, output_path)
                    db.export_query_to_csv(
                        f"SELECT * FROM {view_name}",
                        output_path,
                    )

        self._run_async(
            "全工程を実行",
            _task,
            confirm_message=(
                "応募者raw取込・PIIマスク更新・費用取込・stg/mart・View更新を順番に実行します。"
                "処理に時間がかかる場合があります。実行しますか？"
            ),
        )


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
