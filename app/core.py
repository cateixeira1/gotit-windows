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


def is_packaged() -> bool:
    """True quando o Got It! roda instalado pelo pacote MSIX (Microsoft Store). Nesse caso o Windows guarda o
    que o app cria em AppData numa pasta só do pacote, apagada quando o app é desinstalado."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        length = ctypes.c_uint32(0)
        # APPMODEL_ERROR_NO_PACKAGE (15700) = processo fora de pacote; ERROR_INSUFFICIENT_BUFFER (122) = em pacote
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        return rc == 122
    except (AttributeError, OSError):
        return False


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
