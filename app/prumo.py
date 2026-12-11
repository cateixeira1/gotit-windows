"""Exportar para o Prumo PDF: a nota sai em PDF e abre no Prumo PDF (o leitor de PDF da Color
Software), para destacar, anotar, assinar e fazer OCR lá. Se o Prumo não estiver instalado neste
computador, abre a página dele na Microsoft Store.

Como o Got It! acha o Prumo no Windows (0.2.0, ponto G07 da segurança). O instalador do Prumo pede
administrador e grava em HKLM e em Arquivos de Programas (build/PrumoPDF.iss em prumo-pdf-windows),
lugares que os programas comuns da conta não conseguem alterar. Por isso o Got It! só aceita:
- o comando "abrir" do tipo de arquivo ``PrumoPDF.Document`` em HKLM\\Software\\Classes;
- o local da instalação na lista de programas de HKLM (AppId {6F1B2C4E-8D3A-4F5B-9C7E-2A1D0E3F4B5C});
- a pasta padrão em Arquivos de Programas;
e, em qualquer caso, só um PrumoPDF.exe dentro de Arquivos de Programas. Antes, valiam também HKCU (que
qualquer programa da conta altera, sem administrador), a pasta de programas do usuário e a variável
GOTIT_PRUMO_EXE: um programa malicioso podia se registrar ali e passaria a ser executado com o PDF da nota
a cada exportação. A variável continua só para os testes, fora da versão montada.
O Prumo abre o arquivo passado na linha de comando e, se já estiver aberto, recebe o arquivo na
janela que já existe."""

from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path

# Quando o Prumo PDF for publicado na Microsoft Store, ponha aqui o Store ID (Product ID, 12
# caracteres, ex.: 9NBLGGH4R32N): o botão passa a abrir a página do app. Sem ele, abre a busca
# da Store por "Prumo PDF".
STORE_PRODUCT_ID = ""
STORE_SEARCH = "ms-windows-store://search/?query=Prumo PDF"
RELEASES = "https://github.com/cateixeira1/prumo-pdf-windows/releases"
EXE = "PrumoPDF.exe"
APP_ID = "{6F1B2C4E-8D3A-4F5B-9C7E-2A1D0E3F4B5C}_is1"


def store_url() -> str:
    return f"ms-windows-store://pdp/?ProductId={STORE_PRODUCT_ID}" if STORE_PRODUCT_ID else STORE_SEARCH


def _exe_from_command(command: str) -> str | None:
    """'"C:\\Program Files\\Prumo PDF\\PrumoPDF.exe" "%1"' -> caminho do .exe."""
    command = (command or "").strip()
    if not command:
        return None
    m = re.match(r'^"([^"]+)"', command)
    path = m.group(1) if m else (shlex.split(command, posix=False) or [""])[0]
    return path if path.lower().endswith(".exe") else None


def _registry_candidates() -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg
    out = []
    roots = (winreg.HKEY_LOCAL_MACHINE,)        # só HKLM: HKCU qualquer programa da conta altera
    for root in roots:
        try:
            with winreg.OpenKey(root, r"Software\Classes\PrumoPDF.Document\shell\open\command") as k:
                exe = _exe_from_command(winreg.QueryValueEx(k, "")[0])
                if exe:
                    out.append(exe)
        except OSError:
            pass
    for root in roots:
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}", 0,
                                    winreg.KEY_READ | view) as k:
                    loc = winreg.QueryValueEx(k, "InstallLocation")[0]
                    if loc:
                        out.append(str(Path(loc) / EXE))
            except OSError:
                pass
    return out


def program_files_dirs() -> list[str]:
    """Pastas de Arquivos de Programas, lidas do Windows (e não de variáveis de ambiente, que a conta muda)."""
    if sys.platform != "win32":
        return []
    out = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            for name in ("ProgramFilesDir", "ProgramW6432Dir", "ProgramFilesDir (x86)"):
                try:
                    value = winreg.QueryValueEx(k, name)[0]
                    if value and value not in out:
                        out.append(value)
                except OSError:
                    pass
    except OSError:
        pass
    return out


def _inside(path: str, folders: list[str]) -> bool:
    try:
        real = os.path.normcase(os.path.realpath(path))
        for f in folders:
            base = os.path.normcase(os.path.realpath(f))
            if os.path.commonpath([real, base]) == base:
                return True
    except (OSError, ValueError):
        pass
    return False


def acceptable(path: str, protected: list[str] | None = None) -> bool:
    """Só um PrumoPDF.exe que exista dentro de Arquivos de Programas (que pede administrador para mudar)."""
    try:
        if not path or Path(path).name.lower() != EXE.lower() or not Path(path).is_file():
            return False
    except OSError:
        return False
    if path.startswith("\\\\") or path.startswith("//"):          # nunca de uma pasta de rede
        return False
    return _inside(path, program_files_dirs() if protected is None else protected)


def find() -> str | None:
    """Caminho do PrumoPDF.exe instalado, ou None."""
    import hardening
    env = hardening.test_env("GOTIT_PRUMO_EXE")          # só nos testes, nunca na versão montada
    if env:
        return env if Path(env).is_file() else None
    candidates = _registry_candidates()
    candidates += [str(Path(base) / "Prumo PDF" / EXE) for base in program_files_dirs()]
    for c in candidates:
        if acceptable(c):
            return c
    return None


def open_pdf(exe: str, pdf: str) -> bool:
    from PySide6.QtCore import QProcess
    ok, _pid = QProcess.startDetached(exe, [pdf], str(Path(exe).parent))
    return bool(ok)


def open_store() -> bool:
    """Página do Prumo na Microsoft Store (ou a busca por ele); sem a Store, a página de downloads."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    if QDesktopServices.openUrl(QUrl(store_url())):
        return True
    return QDesktopServices.openUrl(QUrl(RELEASES))


def export_folder() -> Path:
    """Documentos\\Got It — PDFs: os PDFs mandados ao Prumo ficam num lugar fácil de achar (fora de
    qualquer proteção do Got It!; a etapa 4 da segurança muda isso)."""
    from PySide6.QtCore import QStandardPaths
    docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
    folder = Path(docs) / "Got It — PDFs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def pdf_path(title: str) -> Path:
    name = re.sub(r'[\\/:*?"<>|]+', "-", (title or "Documento").strip()) or "Documento"
    folder = export_folder()
    path = folder / f"{name}.pdf"
    n = 2
    while path.exists():             # nunca por cima: o PDF anterior pode ter anotações do Prumo
        path = folder / f"{name} ({n}).pdf"
        n += 1
    return path
