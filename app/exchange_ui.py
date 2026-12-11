"""
Envios cifrados entre o Got It! e o Prumo PDF (0.5.0, Envelope Color v1).

O formato está em envelope.py e a guarda das chaves em exchange.py (os dois arquivos são os mesmos no Prumo PDF
para Windows 1.23.0). Aqui fica a conversa com o usuário:
- Ajustes › Segurança › Conectar ao Prumo PDF: os dois apps mostram o mesmo código; só com a confirmação do
  usuário o cofre do Prumo passa a ser um parceiro.
- Mais › Exportar para o Prumo PDF: com o cofre ligado e o Prumo conectado, a nota sai em PDF cifrado para o cofre
  do Prumo (Documentos › Color Software › Envios cifrados), e o Windows abre o envio no Prumo. O PDF nunca fica
  às claras no disco.
- Um envio do Prumo (.gotitenv) aberto pelo Windows vira uma nota nova com o PDF, guardado no cofre do Got It!, e o
  envio é apagado.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox

import envelope
import exchange

APP, PEER = "gotit", "prumo"
STORE_NAME = "troca.gotit"
TITLE = "Prumo PDF"


def exchange_for(window) -> exchange.Exchange | None:
    """As conexões do cofre aberto (None sem cofre ou com ele trancado)."""
    store = window.store
    v = store.vault
    if v is None or not v.unlocked:
        return None
    ex = getattr(window, "_exchange", None)
    if ex is None or ex.vault_id != v.vault_id:
        ex = exchange.Exchange(APP, v.vault_id, store.data_dir / STORE_NAME,
                               seal=lambda b: v.seal_blob(b, "troca"), unseal=lambda b: v.open_blob(b, "troca"))
        window._exchange = ex
    return ex


def _ask(parent, title: str, text: str, buttons: list[tuple[str, QMessageBox.ButtonRole]]) -> int | None:
    """Pergunta com botões em português; devolve o índice do botão escolhido (None se fechar)."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    made = [box.addButton(label, role) for label, role in buttons]
    box.exec()
    clicked = box.clickedButton()
    return made.index(clicked) if clicked in made else None


def connect(window, parent=None) -> bool:
    """Ajustes › Segurança › Conectar ao Prumo PDF."""
    parent = parent or window
    ex = exchange_for(window)
    if ex is None:
        QMessageBox.information(parent, TITLE, "Ligue o cofre do Got It! primeiro (Ajustes › Segurança › Ligar o "
                                               "cofre). Os envios cifrados usam o cofre dos dois apps.")
        return False
    try:
        current = ex.partner(PEER)
    except Exception as exc:  # noqa: BLE001 - registro danificado: dá para recomeçar
        return _broken(window, parent, ex, exc)
    if current is not None:
        idx = _ask(parent, TITLE, f"O cofre do Prumo PDF ({current['vault_id'][:8]}) está conectado a este. "
                                  "Os documentos mandados ao Prumo saem cifrados.",
                   [("Fechar", QMessageBox.ButtonRole.RejectRole),
                    ("Desconectar", QMessageBox.ButtonRole.DestructiveRole),
                    ("Conectar de novo", QMessageBox.ButtonRole.AcceptRole)])
        if idx == 1:
            ex.disconnect(current)
            return False
        if idx != 2:
            return True
    try:
        ex.publish_card()
    except OSError as exc:
        QMessageBox.warning(parent, TITLE, f"Não foi possível gravar na pasta de troca: {exc.strerror or exc}")
        return False
    card = ex.published_card(PEER)
    if card is None:
        QMessageBox.information(parent, TITLE,
                                "No Prumo PDF, ligue o cofre e escolha Ajustes › Cofre › Conectar ao Got It!. Depois "
                                "volte aqui e escolha Conectar ao Prumo PDF de novo.")
        return False
    code = ex.code_with(card)
    idx = _ask(parent, "Conectar ao Prumo PDF?",
               f"Confira se o Prumo PDF mostra exatamente este código:\n\n{code}\n\n"
               "Se o código for diferente, não conecte: alguém pode ter trocado o cartão de conexão.",
               [("Cancelar", QMessageBox.ButtonRole.RejectRole),
                ("O código é igual", QMessageBox.ButtonRole.AcceptRole)])
    if idx != 1:
        return False
    ex.connect(card)
    _toast(window, "Prumo PDF conectado: os documentos mandados a ele saem cifrados.")
    return True


def _broken(window, parent, ex, exc) -> bool:
    idx = _ask(parent, TITLE, f"{exc}\n\nDá para apagar as conexões e conectar de novo ao Prumo PDF.",
               [("Cancelar", QMessageBox.ButtonRole.RejectRole),
                ("Apagar as conexões", QMessageBox.ButtonRole.DestructiveRole)])
    if idx == 1:
        ex.store.unlink(missing_ok=True)
        window._exchange = None
    return False


def status_text(window) -> str | None:
    ex = exchange_for(window)
    if ex is None:
        return None
    try:
        p = ex.partner(PEER)
    except Exception:  # noqa: BLE001
        return None
    return f"Conectado ao cofre do Prumo PDF ({p['vault_id'][:8]}): os documentos mandados a ele saem cifrados." if p else None


def partner(window) -> dict | None:
    ex = exchange_for(window)
    if ex is None:
        return None
    try:
        return ex.partner(PEER)
    except Exception:  # noqa: BLE001
        return None


def send_pdf(window, data: bytes, name: str) -> Path | None:
    """O PDF (já na memória) vai cifrado para o cofre do Prumo conectado; o Windows abre o envio no Prumo."""
    import core
    ex = exchange_for(window)
    peer = partner(window)
    if ex is None or peer is None:
        return None
    dest = ex.send(data, name, peer, {"from_version": core.APP_VERSION})
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest)))
    return dest


def _toast(window, text: str) -> None:
    try:
        window.editor.toast(text, 4500)
    except Exception:  # noqa: BLE001
        pass


def is_envelope(path) -> bool:
    return exchange.is_envelope_path(path)


def receive(window, paths) -> list[str]:
    """Envios do Prumo abertos pelo Windows: cada PDF vira uma nota nova, no cofre; o envio é apagado.
    Devolve os ids das notas criadas."""
    import winzone
    paths = [Path(p) for p in paths]
    ex = exchange_for(window)
    if ex is None:
        QMessageBox.information(window, "Envio cifrado do Prumo PDF",
                                "Para receber envios cifrados, ligue o cofre do Got It! (Ajustes › Segurança) e "
                                "conecte-o ao Prumo PDF.")
        return []
    made = []
    for p in paths:
        try:
            opened = ex.receive(p)
        except envelope.UnknownSender:
            if _ask(window, "Envio de um cofre não conectado",
                    "Este envio veio de um cofre do Prumo PDF que não está conectado ao Got It!. Conecte os dois e "
                    "abra o envio de novo.",
                    [("Agora não", QMessageBox.ButtonRole.RejectRole),
                     ("Conectar", QMessageBox.ButtonRole.AcceptRole)]) == 1:
                connect(window)
            continue
        except envelope.EnvelopeError as exc:
            QMessageBox.warning(window, "Não foi possível abrir o envio", str(exc))
            continue
        except OSError:
            QMessageBox.warning(window, "Não foi possível abrir o envio", "O arquivo não pôde ser lido.")
            continue
        name = envelope.safe_name(opened.meta.get("name"))
        if not name.lower().endswith(".pdf") or opened.data[:5] != b"%PDF-":
            QMessageBox.warning(window, "Não foi possível abrir o envio", "O envio não é um PDF.")
            continue
        zone = winzone.read_zone(p)
        if zone is None and isinstance(opened.meta.get("zone"), str):
            zone = opened.meta["zone"]
        doc_id = window.note_from_pdf(opened.data, Path(name).stem or "PDF", zone)
        if doc_id:
            made.append(doc_id)
            try:
                p.unlink()
            except OSError:
                pass
    return made
