from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from ..settings import AppSettings


@dataclass(frozen=True)
class FindinPeriod:
    label: str
    start_date: str
    end_date: str


class FindinSiteDownloader:
    site_name = "findin"
    _DOWNLOAD_RETRY_COUNT = 3
    _DOWNLOAD_WAIT_TIMEOUT_SECONDS = 300

    # Findin応募一覧の検索条件クエリ。開始日/終了日だけ動的に置換して使う。
    _LIST_BASE_URL = "https://cl-toridoll-recruit.ats-indival.jp/ats-entry/list"
    _QUERY_TEMPLATE = (
        "?store_group_id=&status_update_date_start=&status_update_date_end="
        "&search_entry_date_start=2021-01-01+00%3A00"
        "&search_entry_date_end=2021-01-31+23%3A59"
        "&interview_date_start=&interview_date_end=&crawler_site_code=&crawler_media_id="
        "&free_word=&age_start=&age_end=&%E5%BA%97%E8%88%97%E3%81%B8%E5%85%B1%E6%9C%89%E4%BA%8B%E9%A0%85="
        "&page_count=01&order_list=01"
    )

    def __init__(self, settings: AppSettings, logger: logging.Logger, timeout_seconds: int = 30) -> None:
        self.settings = settings
        self.logger = logger
        self.timeout_seconds = timeout_seconds

    def download(
        self,
        downloader,
        date_from: str | None,
        date_to: str | None,
    ) -> list[Path]:
        # 日付指定あり: 指定期間1本。日付指定なし: 直近3か月を前半/後半に分割して取得する。
        periods = self._build_periods(date_from=date_from, date_to=date_to)
        self.settings.raw_applicant_dir_path.mkdir(parents=True, exist_ok=True)

        driver = downloader.build_driver(self.settings.raw_applicant_dir_path)
        try:
            self._login(driver, downloader)
            downloaded_files: list[Path] = []
            for period_no, period in enumerate(periods, start=1):
                downloader.log_step(period_no, self.site_name, f"CSVダウンロード対象期間: {period.label}")
                downloaded = self._download_period_with_retry(driver, downloader, period)
                renamed = self._rename_download(downloaded, period.label)
                downloaded_files.append(renamed)

            if not downloaded_files:
                raise FileNotFoundError("No CSV files were downloaded from findin.")
            self.logger.info("findinダウンロード完了: files=%s", len(downloaded_files))
            # 半月ファイルを保持したまま返す。
            return downloaded_files
        finally:
            driver.quit()

    def _login(self, driver: WebDriver, downloader) -> None:
        if not self.settings.selenium_login_url:
            raise ValueError("SELENIUM_LOGIN_URL is required for findin download.")
        username, password = self.settings.get_site_credentials(self.site_name)
        if not username or not password:
            raise ValueError(
                "Findin credentials are required. "
                "Set SELENIUM_FINDIN_USERNAME/SELENIUM_FINDIN_PASSWORD "
                "or fallback SELENIUM_USERNAME/SELENIUM_PASSWORD."
            )

        downloader.log_step(1, self.site_name, "ログインページを開く")
        driver.get(self.settings.selenium_login_url)

        downloader.log_step(2, self.site_name, "ログイン情報を入力")
        downloader.fill(driver, "xpath", "//input[@type='email']", username, 30)
        downloader.fill(driver, "xpath", "//input[@type='password']", password, 30)

        downloader.log_step(3, self.site_name, "ログインボタンを押下")
        downloader.click(driver, "xpath", "//button[contains(@class,'login__btn')]", 30)

    def _download_period(self, driver: WebDriver, downloader, period: FindinPeriod) -> Path:
        wait = WebDriverWait(driver, max(self.timeout_seconds, 30))
        # 新規ダウンロード分だけ判定するため、実行前のファイル一覧を保持する。
        before_files = {p.name for p in self.settings.raw_applicant_dir_path.glob("*.csv")}

        target_url = self._build_period_url(period.start_date, period.end_date)
        driver.get(target_url)
        time.sleep(2)

        wait.until(EC.presence_of_element_located((By.ID, "js_csv_template_select_btn"))).click()

        select_element = wait.until(EC.presence_of_element_located((By.ID, "js_csv_template_modal_select")))
        select = Select(select_element)
        wait.until(lambda _: "全項目" in [option.text.strip() for option in select.options])
        select.select_by_visible_text("全項目")

        wait.until(EC.element_to_be_clickable((By.ID, "js_csv_operate_action_button"))).click()

        # 504画面に遷移した場合は即時失敗として再試行へ回す。
        time.sleep(2)
        if self._is_gateway_timeout_page(driver):
            raise TimeoutError("findin CSV download endpoint returned Gateway Timeout (504).")

        return downloader.wait_for_download(
            before_files,
            file_glob="*.csv",
            timeout_seconds=self._DOWNLOAD_WAIT_TIMEOUT_SECONDS,
            download_dir=self.settings.raw_applicant_dir_path,
        )

    def _download_period_with_retry(self, driver: WebDriver, downloader, period: FindinPeriod) -> Path:
        last_error: Exception | None = None
        for attempt in range(1, self._DOWNLOAD_RETRY_COUNT + 1):
            try:
                return self._download_period(driver, downloader, period)
            except TimeoutError as exc:
                last_error = exc
                if attempt >= self._DOWNLOAD_RETRY_COUNT:
                    break
                wait_seconds = attempt * 10
                self.logger.warning(
                    "findin download timeout (period=%s attempt=%s/%s). retry in %ss",
                    period.label,
                    attempt,
                    self._DOWNLOAD_RETRY_COUNT,
                    wait_seconds,
                )
                time.sleep(wait_seconds)

        assert last_error is not None
        raise last_error

    @staticmethod
    def _is_gateway_timeout_page(driver: WebDriver) -> bool:
        title = (driver.title or "").lower()
        page_source = (driver.page_source or "").lower()
        return "gateway timeout" in title or "gateway timeout" in page_source

    def _build_periods(self, date_from: str | None, date_to: str | None) -> list[FindinPeriod]:
        if (date_from is None) != (date_to is None):
            raise ValueError("findin download requires both --date-from and --date-to, or neither of them.")

        if date_from and date_to:
            month_from = self._parse_year_month(date_from)
            month_to = self._parse_year_month(date_to)
            if month_from and month_to:
                if month_from > month_to:
                    raise ValueError(f"date_from must be <= date_to: {date_from} > {date_to}")
                periods: list[FindinPeriod] = []
                for month in self._month_range(month_from, month_to):
                    for period_index, (start_date, end_date) in enumerate(self._get_half_month_periods(month)):
                        label_suffix = "前半" if period_index == 0 else "後半"
                        periods.append(
                            FindinPeriod(
                                label=f"{month.replace('-', '年')}月_{label_suffix}",
                                start_date=start_date,
                                end_date=end_date,
                            )
                        )
                return periods

            return [FindinPeriod(label=f"{date_from}_to_{date_to}", start_date=date_from, end_date=date_to)]

        # 旧運用互換: 直近3か月を月前半/後半に分割して6期間を作る。
        periods: list[FindinPeriod] = []
        for month in self._get_last_n_months(3):
            for period_index, (start_date, end_date) in enumerate(self._get_half_month_periods(month)):
                label_suffix = "前半" if period_index == 0 else "後半"
                periods.append(
                    FindinPeriod(
                        label=f"{month.replace('-', '年')}月_{label_suffix}",
                        start_date=start_date,
                        end_date=end_date,
                    )
                )
        return periods

    def _build_period_url(self, start_date: str, end_date: str) -> str:
        query = self._QUERY_TEMPLATE.replace(
            "search_entry_date_start=2021-01-01",
            f"search_entry_date_start={start_date}",
        ).replace(
            "search_entry_date_end=2021-01-31",
            f"search_entry_date_end={end_date}",
        )
        return f"{self._LIST_BASE_URL}{query}"

    def _rename_download(self, downloaded_file: Path, label: str) -> Path:
        # ファイル名に使えない文字を除去して期間ラベル付きで保存する。
        safe_label = label.replace("/", "-").replace("\\", "-").replace(":", "-")
        renamed = downloaded_file.with_name(f"Findin_{safe_label}.csv")
        if renamed.exists():
            renamed.unlink()
        downloaded_file.rename(renamed)
        return renamed

    @staticmethod
    def _get_half_month_periods(year_month: str) -> tuple[tuple[str, str], tuple[str, str]]:
        year, month = map(int, year_month.split("-"))
        first_day = datetime(year, month, 1).strftime("%Y-%m-%d")
        mid_day_end = datetime(year, month, 15).strftime("%Y-%m-%d")
        mid_day_start = datetime(year, month, 16).strftime("%Y-%m-%d")
        if month == 12:
            last_day = datetime(year + 1, 1, 1) - timedelta(days=1)
        else:
            last_day = datetime(year, month + 1, 1) - timedelta(days=1)
        return (first_day, mid_day_end), (mid_day_start, last_day.strftime("%Y-%m-%d"))

    @staticmethod
    def _get_last_n_months(n: int = 3) -> list[str]:
        today = datetime.today()
        months = [today.strftime("%Y-%m")]
        for _ in range(n - 1):
            first_day_of_month = datetime(today.year, today.month, 1)
            last_day_of_previous_month = first_day_of_month - timedelta(days=1)
            today = last_day_of_previous_month
            months.append(today.strftime("%Y-%m"))
        return months[::-1]

    @staticmethod
    def _parse_year_month(value: str) -> str | None:
        normalized = value.strip()
        for fmt in ("%Y-%m", "%Y/%m"):
            try:
                parsed = datetime.strptime(normalized, fmt)
                return parsed.strftime("%Y-%m")
            except ValueError:
                continue
        return None

    @staticmethod
    def _month_range(start_ym: str, end_ym: str) -> list[str]:
        start = datetime.strptime(start_ym, "%Y-%m")
        end = datetime.strptime(end_ym, "%Y-%m")
        cursor = start
        months: list[str] = []
        while cursor <= end:
            months.append(cursor.strftime("%Y-%m"))
            if cursor.month == 12:
                cursor = datetime(cursor.year + 1, 1, 1)
            else:
                cursor = datetime(cursor.year, cursor.month + 1, 1)
        return months
