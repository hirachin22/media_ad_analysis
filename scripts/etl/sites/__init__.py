from __future__ import annotations

import logging
from typing import Type

from ..settings import AppSettings
from .base import SiteDownloader
from .findin import FindinSiteDownloader
from .jom import JomSiteDownloader

_SITE_DOWNLOADER_MAP: dict[str, Type] = {
    FindinSiteDownloader.site_name: FindinSiteDownloader,
    JomSiteDownloader.site_name: JomSiteDownloader,
}


def get_site_downloader(
    site_name: str,
    settings: AppSettings,
    logger: logging.Logger,
    timeout_seconds: int = 30,
) -> SiteDownloader:
    normalized_site = site_name.strip().lower()
    downloader_class = _SITE_DOWNLOADER_MAP.get(normalized_site)
    if downloader_class is None:
        available = ", ".join(sorted(_SITE_DOWNLOADER_MAP.keys()))
        raise ValueError(f"Unsupported Selenium site: {site_name}. Available sites: {available}")
    return downloader_class(settings=settings, logger=logger, timeout_seconds=timeout_seconds)
