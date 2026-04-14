from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _venv_python_path() -> Path:
    return Path(__file__).resolve().parent / ".venv" / "Scripts" / "python.exe"


def _is_running_in_venv() -> bool:
    return str(Path(sys.executable).resolve()).lower().find("\\.venv\\") != -1


def _relaunch_with_venv_python() -> None:
    venv_python = _venv_python_path()
    if not _is_running_in_venv() and venv_python.exists():
        subprocess.run([str(venv_python), str(Path(__file__).resolve())], check=True)
        raise SystemExit(0)


if __name__ == "__main__":
    _relaunch_with_venv_python()
    from scripts.gui_app import main

    main()
