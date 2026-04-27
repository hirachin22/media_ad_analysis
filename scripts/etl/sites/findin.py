from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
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
    _FIND_ELEMENT_TIMEOUT_SECONDS = 60

    _CSV_TEMPLATE_BUTTON_LOCATORS: tuple[tuple[str, str], ...] = (
        (By.ID, "js_csv_template_select_btn"),
        (By.CSS_SELECTOR, "button[id*='csv_template'][id*='select']"),
        (
            By.XPATH,
            "//button[contains(@id,'csv_template') and (contains(@id,'select') or contains(normalize-space(.),'CSV'))]",
        ),
        (
            By.XPATH,
            "//button[contains(normalize-space(.),'CSV') and (contains(normalize-space(.),'テンプレ') or contains(normalize-space(.),'出力'))]",
        ),
    )
    _CSV_TEMPLATE_SELECT_LOCATORS: tuple[tuple[str, str], ...] = (
        (By.ID, "js_csv_template_modal_select"),
        (By.CSS_SELECTOR, "select[id*='csv_template']"),
        (By.XPATH, "//select[contains(@id,'csv_template') or contains(@name,'csv_template')]"),
    )
    _CSV_EXECUTE_BUTTON_LOCATORS: tuple[tuple[str, str], ...] = (
        (By.ID, "js_csv_operate_action_button"),
        (By.CSS_SELECTOR, "button[id*='csv_operate']"),
        (
            By.XPATH,
            "//button[contains(@id,'csv_operate') or (contains(normalize-space(.),'CSV') and contains(normalize-space(.),'出力'))]",
        ),
        (By.XPATH, "//a[contains(@id,'csv_operate') or contains(normalize-space(.),'CSV出力')]"),
    )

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
        candidates = self._build_credential_candidates()
        if not candidates:
            raise ValueError(
                "Findin credentials are required. "
                "Set SELENIUM_FINDIN_USERNAME/SELENIUM_FINDIN_PASSWORD "
                "or fallback SELENIUM_USERNAME/SELENIUM_PASSWORD."
            )

        for index, (credential_source, username, password) in enumerate(candidates, start=1):
            downloader.log_step(1, self.site_name, "ログインページを開く")
            driver.get(self.settings.selenium_login_url)

            downloader.log_step(2, self.site_name, "ログイン情報を入力")
            downloader.fill(driver, "xpath", "//input[@type='email']", username, 30)
            downloader.fill(driver, "xpath", "//input[@type='password']", password, 30)

            downloader.log_step(3, self.site_name, "ログインボタンを押下")
            downloader.click(driver, "xpath", "//button[contains(@class,'login__btn')]", 30)

            if self._wait_until_logged_in(driver, timeout_seconds=max(self.timeout_seconds, 20)):
                if index > 1:
                    self.logger.warning(
                        "findinログインで資格情報をフォールバックしました: source=%s",
                        credential_source,
                    )
                return

            self.logger.warning(
                "findinログインに失敗: source=%s current_url=%s title=%s",
                credential_source,
                driver.current_url,
                driver.title,
            )

        raise RuntimeError(
            "findinログインに失敗しました。"
            "SELENIUM_FINDIN_* または SELENIUM_USERNAME/SELENIUM_PASSWORD を確認してください。"
        )

    def _download_period(self, driver: WebDriver, downloader, period: FindinPeriod) -> Path:
        wait_seconds = max(self.timeout_seconds, self._FIND_ELEMENT_TIMEOUT_SECONDS)
        # 新規ダウンロード分だけ判定するため、実行前のファイル一覧を保持する。
        before_files = {p.name for p in self.settings.raw_applicant_dir_path.glob("*.csv")}

        target_url = self._build_period_url(period.start_date, period.end_date)
        driver.get(target_url)
        WebDriverWait(driver, wait_seconds).until(lambda d: d.execute_script("return document.readyState") == "complete")
        time.sleep(1)

        csv_template_button = self._wait_for_first_clickable(
            driver=driver,
            locators=self._CSV_TEMPLATE_BUTTON_LOCATORS,
            timeout_seconds=wait_seconds,
            period=period,
            target_name="CSVテンプレートボタン",
        )
        csv_template_button.click()

        select_element = self._wait_for_first_present(
            driver=driver,
            locators=self._CSV_TEMPLATE_SELECT_LOCATORS,
            timeout_seconds=wait_seconds,
            period=period,
            target_name="CSVテンプレート選択",
        )
        select = Select(select_element)
        option_labels = [option.text.strip() for option in select.options if option.text.strip()]
        if "全項目" in option_labels:
            select.select_by_visible_text("全項目")
        else:
            fallback_option = self._pick_template_option(option_labels)
            if not fallback_option:
                raise RuntimeError(
                    "findin CSVテンプレートに利用可能な選択肢が見つかりません。"
                    f" options={option_labels[:10]}"
                )
            self.logger.warning(
                "findin CSVテンプレート '全項目' が見つからないため代替を使用します: %s",
                fallback_option,
            )
            select.select_by_visible_text(fallback_option)

        csv_execute_button = self._wait_for_first_clickable(
            driver=driver,
            locators=self._CSV_EXECUTE_BUTTON_LOCATORS,
            timeout_seconds=wait_seconds,
            period=period,
            target_name="CSV出力実行ボタン",
        )
        csv_execute_button.click()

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

    def _wait_for_first_clickable(
        self,
        driver: WebDriver,
        locators: tuple[tuple[str, str], ...],
        timeout_seconds: int,
        period: FindinPeriod,
        target_name: str,
    ) -> WebElement:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self._is_gateway_timeout_page(driver):
                raise TimeoutError("findin CSV download endpoint returned Gateway Timeout (504).")
            if self._looks_like_login_page(driver):
                raise RuntimeError("findin画面がログインページへ戻りました。ID/パスワードまたは権限を確認してください。")

            for locator in locators:
                for element in self._safe_find_elements(driver, locator):
                    try:
                        if element.is_displayed() and element.is_enabled():
                            return element
                    except StaleElementReferenceException:
                        continue
            time.sleep(0.5)

        self._log_ui_timeout_diagnostics(driver, period=period, target_name=target_name, locators=locators)
        locator_text = ", ".join([self._format_locator(locator) for locator in locators])
        raise TimeoutError(f"findin画面で {target_name} を見つけられませんでした。 locators={locator_text}")

    def _wait_for_first_present(
        self,
        driver: WebDriver,
        locators: tuple[tuple[str, str], ...],
        timeout_seconds: int,
        period: FindinPeriod,
        target_name: str,
    ) -> WebElement:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self._is_gateway_timeout_page(driver):
                raise TimeoutError("findin CSV download endpoint returned Gateway Timeout (504).")
            if self._looks_like_login_page(driver):
                raise RuntimeError("findin画面がログインページへ戻りました。ID/パスワードまたは権限を確認してください。")

            for locator in locators:
                elements = self._safe_find_elements(driver, locator)
                if elements:
                    return elements[0]
            time.sleep(0.5)

        self._log_ui_timeout_diagnostics(driver, period=period, target_name=target_name, locators=locators)
        locator_text = ", ".join([self._format_locator(locator) for locator in locators])
        raise TimeoutError(f"findin画面で {target_name} を見つけられませんでした。 locators={locator_text}")

    def _safe_find_elements(self, driver: WebDriver, locator: tuple[str, str]) -> list[WebElement]:
        try:
            return driver.find_elements(*locator)
        except WebDriverException:
            return []

    def _build_credential_candidates(self) -> list[tuple[str, str, str]]:
        candidates: list[tuple[str, str, str]] = []
        seen_pairs: set[tuple[str, str]] = set()

        raw_candidates = [
            ("findin-specific", self.settings.selenium_findin_username, self.settings.selenium_findin_password),
            ("global-fallback", self.settings.selenium_username, self.settings.selenium_password),
        ]
        for source, username, password in raw_candidates:
            normalized_user = username.strip()
            normalized_password = password.strip()
            if not normalized_user or not normalized_password:
                continue

            key = (normalized_user, normalized_password)
            if key in seen_pairs:
                continue

            seen_pairs.add(key)
            candidates.append((source, normalized_user, normalized_password))

        return candidates

    def _wait_until_logged_in(self, driver: WebDriver, timeout_seconds: int) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self._is_gateway_timeout_page(driver):
                # ログイン直後の一時的な5xxを明示的に失敗扱いにする。
                return False
            if not self._looks_like_login_page(driver):
                return True
            time.sleep(0.5)
        return False

    @staticmethod
    def _pick_template_option(option_labels: list[str]) -> str | None:
        # まずは実運用で期待される候補を優先し、なければプレースホルダ以外の先頭を使う。
        preferred_keywords = ("全項目", "応募", "一覧", "詳細")
        for keyword in preferred_keywords:
            for label in option_labels:
                if keyword in label:
                    return label

        for label in option_labels:
            if "選択" not in label and label not in {"-", "--", "---"}:
                return label
        return None

    def _looks_like_login_page(self, driver: WebDriver) -> bool:
        current_url = (driver.current_url or "").lower()
        if "login" in current_url:
            return True

        has_email = bool(driver.find_elements(By.XPATH, "//input[@type='email']"))
        has_password = bool(driver.find_elements(By.XPATH, "//input[@type='password']"))
        return has_email and has_password

    def _log_ui_timeout_diagnostics(
        self,
        driver: WebDriver,
        period: FindinPeriod,
        target_name: str,
        locators: tuple[tuple[str, str], ...],
    ) -> None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_period = re.sub(r"[^0-9A-Za-z_-]+", "_", period.label)
        safe_target = re.sub(r"[^0-9A-Za-z_-]+", "_", target_name)
        base_name = f"findin_diag_{safe_period}_{safe_target}_{timestamp}"

        diag_dir = self.settings.log_dir_path / "selenium_diag"
        diag_dir.mkdir(parents=True, exist_ok=True)
        html_path = diag_dir / f"{base_name}.html"
        screenshot_path = diag_dir / f"{base_name}.png"

        current_url = driver.current_url or ""
        title = driver.title or ""
        locator_text = ", ".join([self._format_locator(locator) for locator in locators])
        csv_ids = self._extract_candidate_ids(driver)

        try:
            html_path.write_text(driver.page_source or "", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - diagnostics best-effort
            self.logger.warning("findin診断HTML保存に失敗: %s", exc)
        try:
            driver.save_screenshot(str(screenshot_path))
        except Exception as exc:  # noqa: BLE001 - diagnostics best-effort
            self.logger.warning("findin診断スクリーンショット保存に失敗: %s", exc)

        self.logger.error(
            "findin UI timeout: target=%s url=%s title=%s login_page=%s locators=%s csv_related_ids=%s html=%s screenshot=%s",
            target_name,
            current_url,
            title,
            self._looks_like_login_page(driver),
            locator_text,
            csv_ids,
            html_path,
            screenshot_path,
        )

    @staticmethod
    def _format_locator(locator: tuple[str, str]) -> str:
        by, selector = locator
        return f"{by}={selector}"

    @staticmethod
    def _extract_candidate_ids(driver: WebDriver) -> list[str]:
        try:
            raw_ids = driver.execute_script(
                """
                return Array.from(document.querySelectorAll('[id]'))
                    .map((e) => e.id)
                    .filter((id) => id)
                    .filter((id) => /csv|download|export/i.test(id))
                    .slice(0, 30);
                """
            )
        except Exception:
            return []

        if not isinstance(raw_ids, list):
            return []
        return [str(value) for value in raw_ids]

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
