"""1.0.0: o painel Ferramentas cabe na própria largura (a última cor, a barra de largura e a fonte saíam cortadas)."""

import pytest

import i18n


@pytest.mark.parametrize("lang", i18n.CODES)
def test_painel_cabe_em_todos_os_idiomas(window, qapp, lang):
    from editor_ui import ToolsPanel
    before = i18n.current()
    i18n.set_language(lang)
    i18n.install_hooks()
    try:
        panel = ToolsPanel(window.editor)
        panel.resize(300, 700)
        panel.show()
        qapp.processEvents()
        room = panel.viewport().rect().width()
        assert panel.widget().rect().width() <= room
        for b in panel.swatches + [panel.hw_font, panel.recognize, panel.equations, panel.whole, panel.handwriting]:
            right = b.mapTo(panel.widget(), b.rect().topRight()).x()
            assert right < room, (lang, b.text() if hasattr(b, "text") else b)
            assert b.rect().width() >= b.minimumSizeHint().width() or b in panel.swatches
        panel.close()
        panel.deleteLater()
    finally:
        i18n.set_language(before)
