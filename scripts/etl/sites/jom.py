from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from selenium.common.exceptions import ElementNotInteractableException, NoAlertPresentException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from ..settings import AppSettings


class JomSiteDownloader:
    site_name = "jom"
    _DEFAULT_BASE_URL = "https://jom.src-japan.net"
    _DEFAULT_SEARCH_URL = f"{_DEFAULT_BASE_URL}/progress_managements"
    _DEFAULT_DOWNLOAD_URL = f"{_DEFAULT_BASE_URL}/progress_management_lists"
    _DEFAULT_LOGIN_URL = f"{_DEFAULT_BASE_URL}/login"
    _TARGET_OWNER_KEYWORD = "平野"
    _ROW_WAIT_TIMEOUT_SECONDS = 20 * 60
    _ROW_POLL_INTERVAL_SECONDS = 10
    _LINK_POLL_INTERVAL_SECONDS = 30
    _DOWNLOAD_WAIT_TIMEOUT_SECONDS = 5 * 60
    _INTER_MONTH_WAIT_SECONDS = 30 * 60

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

        periods = self._resolve_periods(date_from=date_from, date_to=date_to)

        self.settings.raw_cost_dir_path.mkdir(parents=True, exist_ok=True)

        driver = downloader.build_driver(self.settings.raw_cost_dir_path)
        try:
            self._login(driver, downloader, username=username, password=password)
            downloaded_results: list[Path] = []
            for index, (date_start, date_end, target_filename) in enumerate(periods, start=1):
                self.logger.info("jomダウンロード対象期間 (%s/%s): %s - %s", index, len(periods), date_start, date_end)
                self._run_search(driver, downloader, date_start=date_start, date_end=date_end)

                downloader.log_step(6, self.site_name, "リスト出力管理ページへ移動")
                driver.get(self._download_url)
                WebDriverWait(driver, max(self.timeout_seconds, 30)).until(
                    EC.presence_of_element_located((By.ID, "list_table"))
                )

                text_to_match = self._wait_for_text_to_match(driver)
                downloaded_file = self._click_matching_link(driver, text_to_match=text_to_match)
                renamed_file = self._rename_download(downloaded_file, target_filename)
                downloaded_results.append(renamed_file)
                self.logger.info("jomダウンロード完了 (%s/%s): %s", index, len(periods), renamed_file)

                if index < len(periods):
                    self.logger.info(
                        "jomサイト制約待機: 次の月次取得まで %s 分待機します",
                        int(self._INTER_MONTH_WAIT_SECONDS / 60),
                    )
                    time.sleep(self._INTER_MONTH_WAIT_SECONDS)

            return downloaded_results
        finally:
            driver.quit()

    @property
    def _search_url(self) -> str:
        base_url = (self.settings.selenium_jom_base_url or "").strip().rstrip("/")
        if base_url:
            return f"{base_url}/progress_managements"
        return self._DEFAULT_SEARCH_URL

    @property
    def _download_url(self) -> str:
        base_url = (self.settings.selenium_jom_base_url or "").strip().rstrip("/")
        if base_url:
            return f"{base_url}/progress_management_lists"
        return self._DEFAULT_DOWNLOAD_URL

    @property
    def _login_url(self) -> str:
        login_url = (self.settings.selenium_jom_login_url or "").strip()
        if login_url:
            return login_url
        base_url = (self.settings.selenium_jom_base_url or "").strip().rstrip("/")
        if base_url:
            return f"{base_url}/login"
        return self._DEFAULT_LOGIN_URL

    def _login(self, driver: WebDriver, downloader, username: str, password: str) -> None:
        login_url = self._login_url
        wait_seconds = max(self.timeout_seconds, 30)

        downloader.log_step(1, self.site_name, "ログインページを開く")
        driver.get(login_url)

        state = WebDriverWait(driver, wait_seconds).until(
            lambda d: (
                "login"
                if d.find_elements(By.ID, "email")
                else ("search" if d.find_elements(By.XPATH, "//h2[text()='検索エリア']") else False)
            )
        )

        if state == "login":
            downloader.log_step(2, self.site_name, "ログイン情報を入力")
            downloader.fill(driver, "id", "email", username, 30)
            downloader.fill(driver, "id", "password", password, 30)

            downloader.log_step(3, self.site_name, "ログインボタンを押下")
            downloader.click(driver, "xpath", "//button[@type='submit']", 30)
        else:
            self.logger.info("jomログイン入力欄が見つからないため、ログイン済み画面として継続します")

        # ログイン後の遷移先は時期により変わるため、ここでは固定要素待機を行わない。
        # 実際の検索画面判定は _run_search 内で実施する。
        try:
            WebDriverWait(driver, wait_seconds).until(
                lambda d: (
                    "search"
                    if d.find_elements(By.XPATH, "//h2[text()='検索エリア']")
                    else ("login" if d.find_elements(By.ID, "email") else "other")
                )
            )
        except TimeoutException:
            self.logger.warning("jomログイン後の画面判定がタイムアウトしました。検索画面遷移で再判定します")

    def _run_search(self, driver: WebDriver, downloader, date_start: str, date_end: str) -> None:
        # ログインURLが別の場合もあるため、検索ページを明示的に開き直す。
        driver.get(self._search_url)
        wait_seconds = max(self.timeout_seconds, 30)

        if driver.find_elements(By.ID, "email"):
            raise TimeoutError(
                "jomログイン後に検索画面へ遷移できませんでした。"
                "ログイン情報またはアクセス権限を確認してください。"
            )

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

                links = cols[3].find_elements(By.TAG_NAME, "a")
                if not links:
                    break

                link = links[0]
                link_url = (link.get_attribute("href") or "").strip()
                if not link_url:
                    break

                resolved_url = urljoin(f"{self._download_url}/", link_url)
                self.logger.info("jomダウンロードURLを検出: %s", resolved_url)
                return self._download_via_http(
                    driver=driver,
                    link_url=resolved_url,
                    filename_hint=filename_hint,
                )

            self.logger.info("jomダウンロードリンク待機中: 30秒後に再読込します")
            time.sleep(self._LINK_POLL_INTERVAL_SECONDS)
            driver.refresh()

        raise TimeoutError(f"jomダウンロードリンクが有効化されませんでした: {text_to_match}")

    def _download_via_http(self, driver: WebDriver, link_url: str, filename_hint: str) -> Path:
        request_timeout = max(self.timeout_seconds, 30)
        user_agent = driver.execute_script("return navigator.userAgent;") or "Mozilla/5.0"
        headers = {
            "User-Agent": user_agent,
            "Referer": self._download_url,
            "Accept": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/octet-stream,*/*",
        }

        deadline = time.time() + self._DOWNLOAD_WAIT_TIMEOUT_SECONDS
        last_status: int | None = None
        last_content_type = ""

        with requests.Session() as session:
            for cookie in driver.get_cookies():
                name = cookie.get("name")
                if not name:
                    continue
                session.cookies.set(
                    name=name,
                    value=cookie.get("value", ""),
                    domain=cookie.get("domain"),
                    path=cookie.get("path", "/"),
                )

            while time.time() < deadline:
                with session.get(
                    link_url,
                    headers=headers,
                    stream=True,
                    allow_redirects=True,
                    timeout=(request_timeout, self._DOWNLOAD_WAIT_TIMEOUT_SECONDS),
                ) as response:
                    response.raise_for_status()
                    last_status = response.status_code
                    content_type = (response.headers.get("Content-Type") or "").lower()
                    last_content_type = content_type

                    if self._is_file_response(response, content_type=content_type):
                        output_path = self._build_download_path(
                            filename_hint=filename_hint,
                            response_url=response.url or link_url,
                        )
                        temp_path = output_path.with_suffix(f"{output_path.suffix}.part")
                        if temp_path.exists():
                            temp_path.unlink()
                        if output_path.exists():
                            output_path.unlink()

                        with temp_path.open("wb") as handle:
                            for chunk in response.iter_content(chunk_size=1024 * 256):
                                if chunk:
                                    handle.write(chunk)

                        temp_path.replace(output_path)
                        return output_path

                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                wait_seconds = min(self._ROW_POLL_INTERVAL_SECONDS, max(1, int(remaining)))
                self.logger.info(
                    "jomHTTP待機中: status=%s content_type=%s %s秒後に再試行します",
                    last_status,
                    last_content_type or "-",
                    wait_seconds,
                )
                time.sleep(wait_seconds)

        raise TimeoutError(
            "jomダウンロードURLがファイル応答になる前にタイムアウトしました: "
            f"status={last_status} content_type={last_content_type or '-'}"
        )

    @staticmethod
    def _is_file_response(response: requests.Response, content_type: str) -> bool:
        disposition = (response.headers.get("Content-Disposition") or "").lower()
        if "attachment" in disposition or ".xlsx" in disposition:
            return True

        if any(
            token in content_type
            for token in (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/vnd.ms-excel",
                "application/octet-stream",
            )
        ):
            return True

        if content_type.startswith("text/html"):
            return False

        response_path = urlparse(response.url or "").path.lower()
        return response_path.endswith(".xlsx")

    def _build_download_path(self, filename_hint: str, response_url: str) -> Path:
        candidate_name = Path(urlparse(response_url).path).name
        if not candidate_name:
            candidate_name = filename_hint
        if not candidate_name:
            candidate_name = "jom_download.xlsx"
        if not candidate_name.lower().endswith(".xlsx"):
            candidate_name = f"{Path(candidate_name).stem}.xlsx"

        invalid_chars = '<>:"/\\|?*'
        safe_name = "".join("_" if ch in invalid_chars else ch for ch in candidate_name).strip()
        if not safe_name:
            safe_name = "jom_download.xlsx"
        return self.settings.raw_cost_dir_path / safe_name

    def _rename_download(self, downloaded_file: Path, target_filename: str) -> Path:
        destination = self.settings.raw_cost_dir_path / target_filename
        if downloaded_file.resolve() == destination.resolve():
            return downloaded_file
        if destination.exists():
            destination.unlink()
        downloaded_file.rename(destination)
        return destination

    def _resolve_periods(self, date_from: str | None, date_to: str | None) -> list[tuple[str, str, str]]:
        if (date_from is None) != (date_to is None):
            raise ValueError("jom download requires both --date-from and --date-to, or neither of them.")

        if date_from and date_to:
            month_from = self._parse_year_month(date_from)
            month_to = self._parse_year_month(date_to)
            if month_from and month_to:
                if month_from > month_to:
                    raise ValueError(f"date_from must be <= date_to: {date_from} > {date_to}")

                periods: list[tuple[str, str, str]] = []
                cursor = month_from
                while cursor <= month_to:
                    if cursor.month == 12:
                        month_end = datetime(cursor.year + 1, 1, 1) - timedelta(days=1)
                        next_month = datetime(cursor.year + 1, 1, 1)
                    else:
                        month_end = datetime(cursor.year, cursor.month + 1, 1) - timedelta(days=1)
                        next_month = datetime(cursor.year, cursor.month + 1, 1)

                    periods.append(
                        (
                            cursor.strftime("%Y/%m/%d"),
                            month_end.strftime("%Y/%m/%d"),
                            f"{cursor.year}年{cursor.month}月_原稿料金.xlsx",
                        )
                    )
                    cursor = next_month

                return periods

            from_date = self._parse_date(date_from)
            to_date = self._parse_date(date_to)
            if from_date > to_date:
                raise ValueError(f"date_from must be <= date_to: {date_from} > {date_to}")

            # 日付指定が複数月にまたがる場合も、サイト制約に合わせて月単位に分割する。
            periods: list[tuple[str, str, str]] = []
            cursor = from_date
            while cursor <= to_date:
                if cursor.month == 12:
                    month_end = datetime(cursor.year + 1, 1, 1) - timedelta(days=1)
                else:
                    month_end = datetime(cursor.year, cursor.month + 1, 1) - timedelta(days=1)

                period_end = month_end if month_end <= to_date else to_date
                periods.append(
                    (
                        cursor.strftime("%Y/%m/%d"),
                        period_end.strftime("%Y/%m/%d"),
                        f"{cursor.year}年{cursor.month}月_原稿料金.xlsx",
                    )
                )
                cursor = period_end + timedelta(days=1)

            return periods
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
        return [(date_start, date_end, filename)]

    @staticmethod
    def _parse_year_month(value: str) -> datetime | None:
        normalized = value.strip()
        for fmt in ("%Y-%m", "%Y/%m"):
            try:
                parsed = datetime.strptime(normalized, fmt)
                return datetime(parsed.year, parsed.month, 1)
            except ValueError:
                continue
        return None

    @staticmethod
    def _parse_date(value: str) -> datetime:
        normalized = value.strip()
        for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(normalized, fmt)
            except ValueError:
                continue
        raise ValueError(f"Invalid date format: {value}. Use YYYY-MM-DD or YYYY/MM/DD.")
