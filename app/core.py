"""Versão, pastas e ajustes do Got It! para Windows."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Got It!"
APP_VERSION = "1.0.0"
APP_USER_MODEL_ID = "ColorSoftware.GotIt"
ORG_NAME = "Color Software"
SETTINGS_APP = "Got It"


def resource_dir() -> Path:
    """Pasta dos recursos (fontes, ícones): ao lado do app empacotado ou na raiz do repositório."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def asset_path(*parts: str) -> Path:
    return resource_dir().joinpath("assets", *parts)


def default_data_dir() -> Path:
    """Notas, mídias e índice de busca. Fora do OneDrive de propósito: um banco SQLite aberto não
    deve ser sincronizado arquivo a arquivo (a cópia de segurança fica em Ajustes)."""
    import hardening
    override = hardening.test_env("GOTIT_DATA")      # só fora da versão montada
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / ORG_NAME / "Got It"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "gotit"


def cache_dir(data_dir: Path) -> Path:
    path = data_dir / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def models_dir(data_dir: Path) -> Path:
    path = data_dir / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_packaged() -> bool:
    """
    1.0.0: rodando como pacote MSIX (Microsoft Store)? Como no Prumo PDF: GetCurrentPackageFullName sem espaço
    para a resposta devolve ERROR_INSUFFICIENT_BUFFER (122) num processo empacotado e APPMODEL_ERROR_NO_PACKAGE
    (15700) nos outros.
    """
    import sys
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        size = wintypes.UINT(0)
        return ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(size), None) == 122
    except Exception:  # noqa: BLE001  (Windows antigo, sem a função)
        return "\\windowsapps\\" in sys.executable.lower()
