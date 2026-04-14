from __future__ import annotations

import logging
from pathlib import Path


def build_logger(run_id: str, log_dir: Path) -> logging.Logger:
    """Create a run-scoped logger writing both to console and log file."""
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(f"media_ad_pipeline.{run_id}")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    file_handler = logging.FileHandler(log_dir / f"pipeline_{run_id}.log", encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logger
