"""
CI e desenvolvimento no Windows: libera para o AppContainer do leitor isolado a leitura das pastas do
Python, das bibliotecas e do app, para os testes rodarem o leitor isolado de verdade. Na versão montada
isso é automático (sandbox._grant_own_folder libera a pasta do programa na primeira vez).

Uso: python build\\sandbox_grant.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import sandbox  # noqa: E402
import winsandbox  # noqa: E402

for d in sandbox.read_dirs():
    winsandbox.grant_read(d)
    print("liberada para leitura:", d)
print("AppContainer:", winsandbox.container().sid_string)
