from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from pathlib import Path

from selenium.common.exceptions import ElementNotInteractableException, NoAlertPresentException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from ..settings import AppSettings


class JomSiteDownloader:
    site_name = "jom"
    _DEFAULT_SEARCH_URL = "https://jom.src-japan.net/progress_managements"
    _DEFAULT_DOWNLOAD_URL = "https://jom.src-japan.net/progress_management_lists"
    _TARGET_OWNER_KEYWORD = "平野"
    _ROW_WAIT_TIMEOUT_SECONDS = 20 * 60
    _ROW_POLL_INTERVAL_SECONDS = 10
    _LINK_POLL_INTERVAL_SECONDS = 30
    _DOWNLOAD_WAIT_TIMEOUT_SECONDS = 5 * 60

    def __init__(self, settings: AppSettings, logger: logging.Logger, timeout_seconds: int = 30) -> None:
        self.settings = settings
        self.logger = logger
        self.timeout_seconds = timeout_seconds

    def download(self, downloader, date_from: str | None, date_to: str | None) -> list[Path]:
        username, password = self.settings.get_site_credentials(self.site_name)
        if not username or not password:
            raise ValueError(
                "JOM credentials are required. "
                "Set SELENIUM_JOM_USERNAME/SELENIUM_JOM_PASSWORD "
                "or fallback SELENIUM_USERNAME/SELENIUM_PASSWORD."
            )

        date_start, date_end, target_filename = self._resolve_period(date_from=date_from, date_to=date_to)

        self.settings.download_dir_path.mkdir(parents=True, exist_ok=True)

        driver = downloader.build_driver(self.settings.download_dir_path)
        try:
            self._login(driver, downloader, username=username, password=password)
            self._run_search(driver, downloader, date_start=date_start, date_end=date_end)

            downloader.log_step(6, self.site_name, "リスト出力管理ページへ移動")
            driver.get(self._download_url)
            WebDriverWait(driver, max(self.timeout_seconds, 30)).until(
                EC.presence_of_element_located((By.ID, "list_table"))
            )

            text_to_match = self._wait_for_text_to_match(driver)
            downloaded_file = self._click_matching_link(driver, text_to_match=text_to_match)
            renamed_file = self._rename_download(downloaded_file, target_filename)
            self.logger.info("jomダウンロード完了: %s", renamed_file)
            return [renamed_file]
        finally:
            driver.quit()

    @property
    def _search_url(self) -> str:
        if self.settings.selenium_base_url:
            return f"{self.settings.selenium_base_url.rstrip('/')}/progress_managements"
        return self._DEFAULT_SEARCH_URL

    @property
    def _download_url(self) -> str:
        if self.settings.selenium_base_url:
            return f"{self.settings.selenium_base_url.rstrip('/')}/progress_management_lists"
        return self._DEFAULT_DOWNLOAD_URL

    def _login(self, driver: WebDriver, downloader, username: str, password: str) -> None:
        login_url = self.settings.selenium_login_url or self._search_url

        downloader.log_step(1, self.site_name, "ログインページを開く")
        driver.get(login_url)

        downloader.log_step(2, self.site_name, "ログイン情報を入力")
        downloader.fill(driver, "id", "email", username, 30)
        downloader.fill(driver, "id", "password", password, 30)

        downloader.log_step(3, self.site_name, "ログインボタンを押下")
        downloader.click(driver, "xpath", "//button[@type='submit']", 30)

        WebDriverWait(driver, max(self.timeout_seconds, 30)).until(
            EC.presence_of_element_located((By.XPATH, "//h2[text()='検索エリア']"))
        )

    def _run_search(self, driver: WebDriver, downloader, date_start: str, date_end: str) -> None:
        # ログインURLが別の場合もあるため、検索ページを明示的に開き直す。
        driver.get(self._search_url)
        wait_seconds = max(self.timeout_seconds, 30)

        downloader.log_step(4, self.site_name, f"検索条件を入力: {date_start} - {date_end}")
        self._ensure_search_area_open(driver, wait_seconds)
        self._set_input_value(driver, "listing_date_start", date_start, wait_seconds)
        self._set_input_value(driver, "listing_date_end", date_end, wait_seconds)

        downloader.click(
            driver,
            "xpath",
            "//button[@name='status_deletion' and @value='2']",
            wait_seconds,
        )
        downloader.click(driver, "id", "plus_detail_chk_flg", wait_seconds)

        downloader.log_step(5, self.site_name, "全選択とリスト出力を実行")
        downloader.click(driver, "xpath", "//div[normalize-space(text())='全選択']", wait_seconds)
        self._accept_alerts(driver, max_alerts=1)

        downloader.click(driver, "xpath", "//div[normalize-space(text())='リスト出力']", wait_seconds)
        self._accept_alerts(driver, max_alerts=4)

    def _ensure_search_area_open(self, driver: WebDriver, wait_seconds: int) -> None:
        header = WebDriverWait(driver, wait_seconds).until(
            EC.presence_of_element_located((By.XPATH, "//h2[text()='検索エリア']"))
        )
        date_input = WebDriverWait(driver, wait_seconds).until(
            EC.presence_of_element_located((By.ID, "listing_date_start"))
        )
        if not date_input.is_displayed():
            header.click()
            WebDriverWait(driver, wait_seconds).until(lambda _: date_input.is_displayed())

    def _set_input_value(self, driver: WebDriver, element_id: str, value: str, wait_seconds: int) -> None:
        element = WebDriverWait(driver, wait_seconds).until(
            EC.presence_of_element_located((By.ID, element_id))
        )

        try:
            if element.is_displayed() and element.is_enabled():
                element.clear()
                element.send_keys(value)
                return
        except ElementNotInteractableException:
            pass

        # hidden/readOnly入力のケースはJSで値を入れてchangeイベントを発火する。
        driver.execute_script(
            """
            arguments[0].removeAttribute('readonly');
            arguments[0].value = arguments[1];
            arguments[0].dispatchEvent(new Event('input', { bubbles: true }));
            arguments[0].dispatchEvent(new Event('change', { bubbles: true }));
            """,
            element,
            value,
        )

    def _accept_alerts(self, driver: WebDriver, max_alerts: int) -> None:
        for _ in range(max_alerts):
            try:
                WebDriverWait(driver, 5).until(EC.alert_is_present())
                driver.switch_to.alert.accept()
                time.sleep(1)
            except (TimeoutException, NoAlertPresentException):
                break

    def _wait_for_text_to_match(self, driver: WebDriver) -> str:
        deadline = time.time() + self._ROW_WAIT_TIMEOUT_SECONDS

        while time.time() < deadline:
            text_to_match = self._check_pending_row(driver)
            if text_to_match:
                return text_to_match

            self.logger.info("jomリスト出力待機中: 対象行未検出のため再読込します")
            time.sleep(self._ROW_POLL_INTERVAL_SECONDS)
            driver.refresh()

        raise TimeoutError("jomリスト出力管理で対象行が見つかりませんでした。")

    def _check_pending_row(self, driver: WebDriver) -> str | None:
        table = WebDriverWait(driver, max(self.timeout_seconds, 30)).until(
            EC.presence_of_element_located((By.ID, "list_table"))
        )
        rows = table.find_elements(By.TAG_NAME, "tr")

        for row in rows[1:5]:
            cols = row.find_elements(By.TAG_NAME, "td")
            if len(cols) < 4:
                continue
            if self._TARGET_OWNER_KEYWORD not in cols[2].text:
                continue
            if cols[3].find_elements(By.TAG_NAME, "a"):
                continue

            text_to_match = cols[0].text.strip()
            if text_to_match:
                self.logger.info("jom対象行を検出: %s", text_to_match)
                return text_to_match

        return None

    def _click_matching_link(self, driver: WebDriver, text_to_match: str) -> Path:
        before_files = {path.name for path in self.settings.download_dir_path.glob("*.xlsx")}
        filename_hint = text_to_match.split()[0] if text_to_match else ""
        deadline = time.time() + self._ROW_WAIT_TIMEOUT_SECONDS

        while time.time() < deadline:
            table = WebDriverWait(driver, max(self.timeout_seconds, 30)).until(
                EC.presence_of_element_located((By.ID, "list_table"))
            )
            rows = table.find_elements(By.TAG_NAME, "tr")

            for row in rows[1:]:
                cols = row.find_elements(By.TAG_NAME, "td")
                if len(cols) < 4:
                    continue
                if cols[0].text.strip() != text_to_match:
                    continue

                spans = cols[3].find_elements(By.CSS_SELECTOR, "a > span")
                if not spans:
                    break

                span = spans[0]
                WebDriverWait(driver, 10).until(EC.element_to_be_clickable(span))
                driver.execute_script(
                    """
                    var evt = document.createEvent('MouseEvents');
                    evt.initEvent('click', true, true);
                    arguments[0].dispatchEvent(evt);
                    """,
                    span,
                )

                return self._wait_for_download(
                    before_files=before_files,
                    filename_hint=filename_hint,
                    started_at=time.time(),
                )

            self.logger.info("jomダウンロードリンク待機中: 30秒後に再読込します")
            time.sleep(self._LINK_POLL_INTERVAL_SECONDS)
            driver.refresh()

        raise TimeoutError(f"jomダウンロードリンクが有効化されませんでした: {text_to_match}")

    def _wait_for_download(self, before_files: set[str], filename_hint: str, started_at: float) -> Path:
        deadline = time.time() + self._DOWNLOAD_WAIT_TIMEOUT_SECONDS
        fallback_path: Path | None = None
        fallback_seen_at: float | None = None

        while time.time() < deadline:
            candidates: list[Path] = []
            for path in self.settings.download_dir_path.glob("*.xlsx"):
                if path.name.endswith(".crdownload"):
                    continue
                is_new_name = path.name not in before_files
                is_updated_same_name = path.name in before_files and path.stat().st_mtime >= started_at
                if is_new_name or is_updated_same_name:
                    candidates.append(path)

            if not candidates:
                time.sleep(1)
                continue

            candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            if not filename_hint:
                return candidates[0]

            hinted = [path for path in candidates if filename_hint in path.name]
            if hinted:
                return hinted[0]

            # 期待ヒントに一致しない場合でも、取得済みファイルがあれば末尾で返却できるよう保持する。
            newest = candidates[0]
            if fallback_path is None or fallback_path.name != newest.name:
                fallback_path = newest
                fallback_seen_at = time.time()
            elif fallback_seen_at is not None and time.time() - fallback_seen_at >= 5:
                return fallback_path

            time.sleep(1)

        if fallback_path is not None:
            return fallback_path
        raise TimeoutError("jomファイルのダウンロード完了を確認できませんでした。")

    def _rename_download(self, downloaded_file: Path, target_filename: str) -> Path:
        destination = self.settings.download_dir_path / target_filename
        if downloaded_file.resolve() == destination.resolve():
            return downloaded_file
        if destination.exists():
            destination.unlink()
        downloaded_file.rename(destination)
        return destination

    def _resolve_period(self, date_from: str | None, date_to: str | None) -> tuple[str, str, str]:
        if (date_from is None) != (date_to is None):
            raise ValueError("jom download requires both --date-from and --date-to, or neither of them.")

        if date_from and date_to:
            from_date = self._parse_date(date_from)
            to_date = self._parse_date(date_to)
            if from_date > to_date:
                raise ValueError(f"date_from must be <= date_to: {date_from} > {date_to}")
        else:
            today = datetime.today()
            from_date = datetime(today.year, today.month, 1)
            if today.month == 12:
                to_date = datetime(today.year + 1, 1, 1) - timedelta(days=1)
            else:
                to_date = datetime(today.year, today.month + 1, 1) - timedelta(days=1)

        date_start = from_date.strftime("%Y/%m/%d")
        date_end = to_date.strftime("%Y/%m/%d")
        filename = f"{from_date.year}年{from_date.month}月_原稿料金.xlsx"
        return date_start, date_end, filename

    @staticmethod
    def _parse_date(value: str) -> datetime:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
        raise ValueError(f"Invalid date format: {value}. Use YYYY-MM-DD or YYYY/MM/DD.")
