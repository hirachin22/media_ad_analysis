from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from .settings import AppSettings
from .sites import get_site_downloader


class SeleniumDownloader:
    """Route Selenium download flow to site-specific Python implementations."""

    def __init__(self, settings: AppSettings, logger: logging.Logger, timeout_seconds: int = 30) -> None:
        self.settings = settings
        self.logger = logger
        self.timeout_seconds = timeout_seconds

    def download_csv(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        site_name: str | None = None,
        output_csv: str | Path | None = None,
    ) -> list[Path]:
        selected_site = (site_name or self.settings.selenium_site_name).strip().lower()
        if not selected_site:
            raise ValueError("No Selenium site configured. Set SELENIUM_SITE_NAME or pass --selenium-site.")

        site_downloader = get_site_downloader(
            selected_site,
            settings=self.settings,
            logger=self.logger,
            timeout_seconds=self.timeout_seconds,
        )
        downloaded_files = site_downloader.download(self, date_from=date_from, date_to=date_to)
        if not downloaded_files:
            raise FileNotFoundError(f"No CSV files were downloaded for site: {selected_site}")

        if output_csv:
            if len(downloaded_files) != 1:
                raise ValueError(
                    "--output-csv can be used only when exactly one file is downloaded. "
                    "Specify --date-from/--date-to for a single period, or omit --output-csv."
                )
            moved = self._move_download_to_output(downloaded_files[0], output_csv)
            downloaded_files = [moved]

        self.logger.info("Seleniumダウンロード完了: site=%s files=%s", selected_site, len(downloaded_files))
        return downloaded_files

    def build_driver(self, download_dir: Path) -> WebDriver:
        options = Options()
        if self.settings.selenium_headless:
            options.add_argument("--headless=new")
        options.add_argument("--disable-gpu")
        options.add_argument("--window-size=1920,1080")

        prefs = {
            "download.default_directory": str(download_dir),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
        }
        options.add_experimental_option("prefs", prefs)
        return webdriver.Chrome(options=options)

    def click(self, driver: WebDriver, by: str, selector: str, timeout_seconds: int) -> None:
        locator = (self.resolve_by(by), selector)
        element = WebDriverWait(driver, timeout_seconds).until(EC.element_to_be_clickable(locator))
        element.click()

    def fill(
        self,
        driver: WebDriver,
        by: str,
        selector: str,
        value: str,
        timeout_seconds: int,
    ) -> None:
        locator = (self.resolve_by(by), selector)
        element = WebDriverWait(driver, timeout_seconds).until(EC.presence_of_element_located(locator))
        element.clear()
        element.send_keys(value)

    def select_by_visible_text(
        self,
        driver: WebDriver,
        by: str,
        selector: str,
        value: str,
        timeout_seconds: int,
    ) -> None:
        locator = (self.resolve_by(by), selector)
        element = WebDriverWait(driver, timeout_seconds).until(EC.presence_of_element_located(locator))
        select = Select(element)
        WebDriverWait(driver, timeout_seconds).until(lambda _: value in [option.text.strip() for option in select.options])
        select.select_by_visible_text(value)

    def wait_visible(self, driver: WebDriver, by: str, selector: str, timeout_seconds: int) -> None:
        locator = (self.resolve_by(by), selector)
        WebDriverWait(driver, timeout_seconds).until(EC.visibility_of_element_located(locator))

    def wait_for_download(
        self,
        before_files: set[str],
        file_glob: str = "*.csv",
        timeout_seconds: int = 180,
        download_dir: Path | None = None,
    ) -> Path:
        target_dir = download_dir or self.settings.download_dir_path
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            all_files = list(target_dir.glob(file_glob))
            new_files = [
                path
                for path in all_files
                if path.name not in before_files and not path.name.endswith(".crdownload")
            ]
            if new_files:
                new_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                return new_files[0]
            time.sleep(1)
        raise TimeoutError("Download did not complete within timeout.")

    def log_step(self, step_no: int, site_name: str, title: str) -> None:
        self.logger.info("[SELENIUM STEP %s][%s] %s", step_no, site_name, title)

    def _move_download_to_output(self, downloaded_file: Path, output_csv: str | Path) -> Path:
        raw_output = os.path.expandvars(os.path.expanduser(str(output_csv)))
        output_path = Path(raw_output)
        if not output_path.is_absolute():
            output_path = (Path.cwd() / output_path).resolve()

        output_path.parent.mkdir(parents=True, exist_ok=True)
        if downloaded_file.resolve() == output_path.resolve():
            return downloaded_file

        if output_path.exists():
            output_path.unlink()

        shutil.move(str(downloaded_file), str(output_path))
        self.logger.info("ダウンロードCSVを指定先へ移動: %s", output_path)
        return output_path

    @staticmethod
    def resolve_by(by: str) -> str:
        by_lower = by.strip().lower()
        if by_lower == "css":
            return By.CSS_SELECTOR
        if by_lower == "xpath":
            return By.XPATH
        if by_lower == "id":
            return By.ID
        if by_lower == "name":
            return By.NAME
        raise ValueError(f"Unsupported locator type: {by}")
