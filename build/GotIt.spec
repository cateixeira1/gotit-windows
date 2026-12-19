# -*- mode: python ; coding: utf-8 -*-
# Empacotamento do Got It! com o PyInstaller (modo pasta, que abre mais rápido que arquivo único).
# Uso: pyinstaller build/GotIt.spec --noconfirm

import os
import re
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
APP = os.path.join(ROOT, "app")

datas = [(os.path.join(ROOT, "assets"), "assets"),
         # 0.7.0: idiomas da interface (app/i18n.py lê <pacote>/locales/<idioma>.json)
         (os.path.join(APP, "locales"), "locales")]
binaries = []
hiddenimports = [m[:-3] for m in os.listdir(APP) if m.endswith(".py")]

# Inteligência no computador: motores e arquivos que vêm com cada pacote (os modelos são baixados depois).
for pkg in ("litert_lm", "faster_whisper", "ctranslate2", "av", "onnxruntime", "tokenizers"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as exc:  # pacote opcional ausente: o app explica o que falta
        print(f"[GotIt.spec] {pkg} ausente: {exc}")
hiddenimports += collect_submodules("winrt")
binaries += collect_dynamic_libs("pillow_heif")
datas += collect_data_files("pypdfium2_raw") + collect_data_files("pypdfium2")
datas += collect_data_files("docx")          # modelo em branco do python-docx (exportar para o Word)
# PDF com senha (0.6.3): o pikepdf traz o qpdf compilado (DLLs) junto do módulo.
_d, _b, _h = collect_all("pikepdf")
datas += _d
binaries += _b
hiddenimports += _h

a = Analysis(
    [os.path.join(APP, "main.py")],
    pathex=[APP],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter", "matplotlib", "IPython", "pytest", "torch", "tensorflow",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick",
        "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtDataVisualization",
        # 0.6.4: acelerador de downloads do Hugging Face (9 MB). Os modelos vêm pelo próprio models.py.
        "hf_xet",
    ],
    noarchive=False,
)

# Traduções do próprio Qt (botões padrão dos diálogos, menu do botão direito nos campos): só os idiomas do
# Got It! (0.7.0: português, inglês, espanhol, alemão e chinês simplificado).
_QT_LANGS = ("_pt_br", "_pt", "_en", "_es", "_de", "_zh_cn")


def _drop_data(entry):
    dest = entry[0].replace("\\", "/").lower()
    # 0.7.0 (MSIX): a pasta default-docx-template é o modelo do python-docx descompactado, que ele não usa (usa o
    # default.docx); ela tem um "[Content_Types].xml", nome reservado que o makeappx recusa (0x8007007b).
    if "docx/templates/default-docx-template/" in dest:
        return True
    if "pyside6/translations/" in dest and dest.endswith(".qm"):
        stem = os.path.basename(dest)[:-3]
        return not stem.endswith(_QT_LANGS)
    return False


a.datas = [d for d in a.datas if not _drop_data(d)]
# 0.6.4 (conferência de espaço): o teclado virtual do próprio Qt (não é o teclado de toque do Windows) era o
# único motivo para o Qt Quick, o QML e o OpenGL do Qt virem junto (~16 MB); o plug-in de tela Direct2D e o
# de toque por rede (TUIO) também não são usados. Conferido com a tabela de importações das DLLs do PySide6 6.12.
_DROP_BINARIES = {
    "opengl32sw.dll", "qtvirtualkeyboardplugin.dll", "qt6virtualkeyboard.dll", "qt6quick.dll", "qt6qml.dll",
    "qt6qmlmodels.dll", "qt6qmlmeta.dll", "qt6qmlworkerscript.dll", "qt6opengl.dll", "qdirect2d.dll",
    "qtuiotouchplugin.dll",
}
a.binaries = [b for b in a.binaries if os.path.basename(b[0]).lower() not in _DROP_BINARIES]

pyz = PYZ(a.pure)

_ver = re.search(r'APP_VERSION = "([0-9.]+)"', open(os.path.join(APP, "core.py"), encoding="utf-8").read()).group(1)
_nums = tuple(int(x) for x in (_ver.split(".") + ["0", "0", "0"])[:4])
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=_nums, prodvers=_nums),
    kids=[StringFileInfo([StringTable("041604B0", [
        StringStruct("CompanyName", "Color Software"),
        StringStruct("FileDescription", "Got It!"),
        StringStruct("FileVersion", _ver),
        StringStruct("ProductName", "Got It!"),
        StringStruct("ProductVersion", _ver),
        StringStruct("OriginalFilename", "GotIt.exe"),
        StringStruct("LegalCopyright", "Color Software"),
    ])]), VarFileInfo([VarStruct("Translation", [0x0416, 1200])])])

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GotIt",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(ROOT, "assets", "GotIt.ico"),
    version=version_info,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="GotIt")
