from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from .settings import AppSettings


@dataclass(frozen=True)
class SeleniumAction:
    name: str
    action: str
    by: str = "css"
    selector: str = ""
    value: str = ""
    target: str = ""
    timeout_seconds: int | None = None

    @classmethod
    def from_dict(cls, payload: dict) -> "SeleniumAction":
        return cls(
            name=str(payload["name"]),
            action=str(payload["action"]),
            by=str(payload.get("by", "css")),
            selector=str(payload.get("selector", "")),
            value=str(payload.get("value", "")),
            target=str(payload.get("target", "")),
            timeout_seconds=payload.get("timeout_seconds"),
        )


@dataclass(frozen=True)
class SeleniumSiteConfig:
    site_name: str
    start_url: str
    download_glob: str
    download_timeout_seconds: int
    steps: list[SeleniumAction]

    @classmethod
    def from_dict(cls, site_name: str, payload: dict) -> "SeleniumSiteConfig":
        steps = [SeleniumAction.from_dict(item) for item in payload.get("steps", [])]
        return cls(
            site_name=site_name,
            start_url=str(payload.get("start_url", "")),
            download_glob=str(payload.get("download_glob", "*.csv")),
            download_timeout_seconds=int(payload.get("download_timeout_seconds", 180)),
            steps=steps,
        )

    def contains_placeholder(self) -> bool:
        values = [self.start_url]
        for step in self.steps:
            values.extend([step.name, step.selector, step.value, step.target])
        return any("TODO" in value for value in values)


@dataclass(frozen=True)
class SeleniumWorkflowConfig:
    default_site: str
    sites: dict[str, SeleniumSiteConfig]

    @classmethod
    def from_json_file(cls, file_path: Path) -> "SeleniumWorkflowConfig":
        payload = json.loads(file_path.read_text(encoding="utf-8"))
        raw_sites = payload.get("sites", {})
        sites = {
            site_name: SeleniumSiteConfig.from_dict(site_name, site_payload)
            for site_name, site_payload in raw_sites.items()
        }
        default_site = str(payload.get("default_site", ""))
        return cls(default_site=default_site, sites=sites)


class SeleniumDownloader:
    """Run a reusable Selenium workflow to download CSV from configurable sites."""

    def __init__(self, settings: AppSettings, logger: logging.Logger, timeout_seconds: int = 30) -> None:
        self.settings = settings
        self.logger = logger
        self.timeout_seconds = timeout_seconds

    def download_csv(self, date_from: str, date_to: str, site_name: str | None = None) -> Path:
        workflow = SeleniumWorkflowConfig.from_json_file(self.settings.selenium_workflows_file_path)
        selected_site = site_name or self.settings.selenium_site_name or workflow.default_site
        if not selected_site:
            raise ValueError("No Selenium site configured. Set SELENIUM_SITE_NAME or default_site in workflow file.")
        if selected_site not in workflow.sites:
            raise ValueError(f"Selenium site not found in workflow file: {selected_site}")

        site = workflow.sites[selected_site]
        if site.contains_placeholder():
            raise ValueError(
                "Selenium workflow file contains TODO placeholders. "
                "Please update workflow steps before running download."
            )

        self.settings.download_dir_path.mkdir(parents=True, exist_ok=True)
        before_files = {p.name for p in self.settings.download_dir_path.glob(site.download_glob)}
        driver = self._build_driver(self.settings.download_dir_path)
        context = self._build_context(date_from=date_from, date_to=date_to)

        try:
            if site.start_url:
                driver.get(self._resolve_template(site.start_url, context))

            for step_no, step in enumerate(site.steps, start=1):
                self._step(step_no, site.site_name, step.name)
                self._execute_step(driver, step, context)

            downloaded = self._wait_for_download(
                before_files,
                file_glob=site.download_glob,
                timeout_seconds=site.download_timeout_seconds,
            )
            self.logger.info("Seleniumダウンロード完了: site=%s file=%s", site.site_name, downloaded)
            return downloaded
        finally:
            driver.quit()

    def _build_driver(self, download_dir: Path) -> WebDriver:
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

    def _execute_step(self, driver: WebDriver, step: SeleniumAction, context: dict[str, str]) -> None:
        action = step.action.strip().lower()
        timeout = step.timeout_seconds or self.timeout_seconds

        if action == "open":
            target = self._resolve_template(step.target, context)
            driver.get(target)
            return

        if action == "fill":
            selector = self._resolve_template(step.selector, context)
            value = self._resolve_template(step.value, context)
            self._fill(driver, step.by, selector, value, timeout)
            return

        if action == "click":
            selector = self._resolve_template(step.selector, context)
            self._click(driver, step.by, selector, timeout)
            return

        if action == "wait_visible":
            selector = self._resolve_template(step.selector, context)
            locator = (self._resolve_by(step.by), selector)
            WebDriverWait(driver, timeout).until(EC.visibility_of_element_located(locator))
            return

        if action == "sleep":
            seconds = step.timeout_seconds if step.timeout_seconds is not None else 1
            time.sleep(seconds)
            return

        raise ValueError(f"Unsupported Selenium action: {step.action}")

    def _click(self, driver: WebDriver, by: str, selector: str, timeout_seconds: int) -> None:
        locator = (self._resolve_by(by), selector)
        element = WebDriverWait(driver, timeout_seconds).until(EC.element_to_be_clickable(locator))
        element.click()

    def _fill(
        self,
        driver: WebDriver,
        by: str,
        selector: str,
        value: str,
        timeout_seconds: int,
    ) -> None:
        locator = (self._resolve_by(by), selector)
        element = WebDriverWait(driver, timeout_seconds).until(EC.presence_of_element_located(locator))
        element.clear()
        element.send_keys(value)

    def _wait_for_download(self, before_files: set[str], file_glob: str, timeout_seconds: int = 180) -> Path:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            all_files = list(self.settings.download_dir_path.glob(file_glob))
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

    @staticmethod
    def _resolve_by(by: str) -> str:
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

    def _step(self, step_no: int, site_name: str, title: str) -> None:
        self.logger.info("[SELENIUM STEP %s][%s] %s", step_no, site_name, title)

    def _build_context(self, date_from: str, date_to: str) -> dict[str, str]:
        context = dict(os.environ)
        context.update(
            {
                "date_from": date_from,
                "date_to": date_to,
                "SELENIUM_BASE_URL": self.settings.selenium_base_url,
                "SELENIUM_LOGIN_URL": self.settings.selenium_login_url,
                "SELENIUM_USERNAME": self.settings.selenium_username,
                "SELENIUM_PASSWORD": self.settings.selenium_password,
                "selenium_base_url": self.settings.selenium_base_url,
                "selenium_login_url": self.settings.selenium_login_url,
                "selenium_username": self.settings.selenium_username,
                "selenium_password": self.settings.selenium_password,
            }
        )
        return context

    def _resolve_template(self, template: str, context: dict[str, str]) -> str:
        pattern = re.compile(r"\$\{([^}]+)\}")

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in context:
                raise ValueError(f"Template variable not found: {key}")
            return str(context[key])

        return pattern.sub(_replace, template)
