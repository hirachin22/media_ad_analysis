from __future__ import annotations

from pathlib import Path
from typing import Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from ..selenium_downloader import SeleniumDownloader


class SiteDownloader(Protocol):
    site_name: str

    def download(
        self,
        downloader: SeleniumDownloader,
        date_from: str | None,
        date_to: str | None,
    ) -> list[Path]:
        ...
