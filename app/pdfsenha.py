"""
PDF com senha (0.6.3): o documento exportado só abre com uma senha que a pessoa escolhe e combina com quem
recebe. É a criptografia padrão de PDF, a mesma do "Proteger com senha" do Prumo PDF para Windows
(pikepdf/qpdf, revisão 6, AES-256): abre em qualquer leitor de PDF (Adobe, Edge, Chrome, o do iPhone).

- O PDF é feito na memória e cifrado na memória: o arquivo sem senha não passa pelo disco.
- A senha segue as regras do cofre (passwords.problem): 12 ou mais caracteres, com letras, sem sequências.
- O Got It! não guarda a senha nem oferece copiá-la (pedido do Caio, 14/12/2026): quem exporta digita a senha
  e a passa a quem vai receber o PDF por outro canal.

Com senha comum, a proteção vale o que vale a senha: o arquivo pode ser atacado fora de qualquer programa,
sem espera entre tentativas. O AES-256 da revisão 6 deriva a chave com SHA-256/384/512 em rodadas (algoritmo
2.B da ISO 32000-2), o que não substitui uma senha longa.
"""

from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path

import passwords


class PdfPasswordError(ValueError):
    """Senha recusada pelas regras (o texto é o motivo, para a interface)."""


def check(password: str) -> str | None:
    """Motivo para recusar a senha do PDF, ou None."""
    return passwords.problem(password, generator=False)


def encrypt(pdf: bytes, password: str) -> bytes:
    """O mesmo PDF, cifrado com AES-256 (revisão 6). A mesma senha abre e dá todas as permissões, como no
    Prumo PDF: não há uma segunda senha "de dono" para esquecer."""
    reason = check(password)
    if reason:
        raise PdfPasswordError(reason)
    import pikepdf
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(pdf)) as doc:
        doc.save(out, encryption=pikepdf.Encryption(owner=password, user=password, R=6, aes=True),
                 object_stream_mode=pikepdf.ObjectStreamMode.generate)
    return out.getvalue()


def write(dest: str | Path, pdf: bytes, password: str) -> None:
    """Cifra e grava em `dest`. O arquivo temporário (na mesma pasta, já cifrado) só troca de nome no fim:
    uma gravação interrompida não deixa meio PDF com o nome escolhido."""
    data = encrypt(pdf, password)
    dest = Path(dest)
    fd, tmp = tempfile.mkstemp(prefix=".gotit-", suffix=".pdf.tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def is_protected(path_or_bytes) -> bool:
    """Para os testes e conferências: o PDF tem senha de abrir."""
    import pikepdf
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else str(path_or_bytes)
    try:
        with pikepdf.open(src):
            return False
    except pikepdf.PasswordError:
        return True
