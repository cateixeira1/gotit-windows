"""
Regras de senha do cofre do Got It! (0.5.1), as mesmas do Prumo PDF para Windows (app/passwords.py) e do
cofre do Prumo para iPhone (VaultPassword.problem).

O arquivo de chaves do cofre (cofre.gotit) vai junto em toda cópia de segurança, que costuma ficar no
OneDrive ou num pendrive. Quem pegar a cópia pode testar senhas fora do Got It!, sem a espera entre
tentativas; o Argon2id atrasa cada tentativa, mas uma senha curta ou comum cai mesmo assim. Então:

- mínimo de 12 caracteres, com pelo menos uma letra (só números costuma ser data, telefone ou CPF);
- pelo menos 6 caracteres diferentes e nenhuma sequência ou repetição longa ("123456", "aaaaaa", "qwerty");
- um gerador de senha aleatória (20 caracteres em 4 grupos, cerca de 99 bits);
- copiar uma senha ou a chave de recuperação sem que ela entre no histórico da área de transferência do
  Windows (Win+V) nem na área de transferência na nuvem, e apagá-la depois de um minuto.
"""

from __future__ import annotations

import secrets

MIN_LENGTH = 12
MIN_DISTINCT = 6
MAX_RUN = 5          # 5 ou mais caracteres seguidos em sequência ou repetidos

# Letras minúsculas e números sem os que se confundem ao ler ou ditar (0/o, 1/l/i).
GEN_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
GEN_GROUPS, GEN_GROUP_LEN = 4, 5

_KEYBOARD_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890")


def _longest_run(pw: str) -> int:
    """Maior trecho de caracteres repetidos (aaaa), em sequência (abcd, 4321) ou vizinhos no teclado (qwer)."""
    s = pw.casefold()
    best = 1 if s else 0
    for step_ok in (lambda a, b: a == b,
                    lambda a, b: ord(b) - ord(a) == 1,
                    lambda a, b: ord(a) - ord(b) == 1,
                    lambda a, b: any(r.find(a + b) >= 0 or r.find(b + a) >= 0 for r in _KEYBOARD_ROWS)):
        run = 1
        for a, b in zip(s, s[1:]):
            run = run + 1 if step_ok(a, b) else 1
            best = max(best, run)
    return best


def problem(pw: str, generator: bool = True) -> str | None:
    """Motivo para recusar a senha (texto da interface), ou None se ela pode ser usada. `generator`: a janela
    tem o botão Gerar senha (o PDF com senha não tem: 0.6.3)."""
    if len(pw) < MIN_LENGTH:
        return "Use pelo menos 12 caracteres, ou clique em Gerar senha." if generator else "Use pelo menos 12 caracteres."
    if not any(c.isalpha() for c in pw):
        return "Use também letras: só números costuma ser data, telefone ou documento."
    if len(set(pw.casefold())) < MIN_DISTINCT:
        return "Senha repetitiva demais: use caracteres mais variados."
    if _longest_run(pw) >= MAX_RUN:
        return "Evite sequências como 12345, abcde ou qwert."
    return None


def strength(pw: str, generator: bool = True) -> tuple[str, str]:
    """Texto e cor do medidor de força."""
    if not pw:
        return ("Dica: use 12 ou mais caracteres, ou clique em Gerar senha." if generator else
                "Dica: use 12 ou mais caracteres, com letras, números e símbolos.", "secondary")
    if problem(pw, generator):
        return ("Senha fraca.", "red")
    kinds = sum(bool(f(pw)) for f in (lambda s: any(c.islower() for c in s),
                                       lambda s: any(c.isupper() for c in s),
                                       lambda s: any(c.isdigit() for c in s),
                                       lambda s: any(not c.isalnum() for c in s)))
    if len(pw) >= 16 or kinds >= 3:
        return ("Senha forte.", "green")
    return ("Senha média. Fica mais forte com mais caracteres, números e símbolos.", "orange")


def generate() -> str:
    """Senha aleatória, como hb7kq-3mzra-tw9pe-xc4nd (cerca de 99 bits)."""
    while True:
        groups = ["".join(secrets.choice(GEN_ALPHABET) for _ in range(GEN_GROUP_LEN)) for _ in range(GEN_GROUPS)]
        pw = "-".join(groups)
        if problem(pw) is None:          # raríssimo: um sorteio com sequência longa é refeito
            return pw


_clear = {"timer": None, "text": None}


def _clear_clipboard() -> None:
    from PySide6.QtGui import QGuiApplication
    cb = QGuiApplication.clipboard()
    if _clear["text"] is not None and cb.text() == _clear["text"]:
        cb.clear()
    _clear["text"] = None


def _on_quit() -> None:
    from PySide6.QtCore import QCoreApplication
    if QCoreApplication.instance() is None:
        return
    try:
        if _clear["timer"] is not None:
            _clear["timer"].stop()
    except RuntimeError:                 # o QTimer já foi destruído junto com o aplicativo
        pass
    _clear_clipboard()                   # ao fechar o Got It!, a senha copiada também sai da área de transferência


def copy_secret(text: str, clear_after_ms: int = 60_000) -> None:
    """
    Copia uma senha sem que ela entre no histórico da área de transferência do Windows (Win+V) nem na área
    de transferência na nuvem, e a apaga depois de um minuto (ou quando o Got It! fecha) se ela ainda estiver lá.
    """
    from PySide6.QtCore import QByteArray, QCoreApplication, QMimeData, QTimer
    from PySide6.QtGui import QGuiApplication
    mime = QMimeData()
    mime.setText(text)
    zero = QByteArray(b"\0\0\0\0")
    for fmt, value in (("ExcludeClipboardContentFromMonitorProcessing", QByteArray(b"1")),
                       ("CanIncludeInClipboardHistory", zero),
                       ("CanUploadToCloudClipboard", zero)):
        mime.setData(f'application/x-qt-windows-mime;value="{fmt}"', value)
    QGuiApplication.clipboard().setMimeData(mime)
    # Um QTimer só, filho do aplicativo, em vez de QTimer.singleShot com função: um singleShot ainda pendente
    # quando o processo termina derruba o Python ao ser destruído.
    if _clear["timer"] is None:
        app = QCoreApplication.instance()
        timer = QTimer(app)
        timer.setSingleShot(True)
        timer.timeout.connect(_clear_clipboard)
        app.aboutToQuit.connect(_on_quit)
        # Também no fim do Python: o Windows pede o conteúdo da área de transferência ao Qt quando ele fecha,
        # e esse conteúdo (um QMimeData do Python) não pode estar lá quando o interpretador já foi desmontado.
        import atexit
        atexit.register(_on_quit)
        _clear["timer"] = timer
    _clear["text"] = text
    _clear["timer"].start(clear_after_ms)
