# Cofre do Got It! — formato "cofre-gotit" versão 1

Got It! para Windows 0.4.0 (plano de segurança, etapa 3, pontos G01 e G03). Implementação: `app/vault.py`
(formato) e `app/store.py` (o que é cifrado na biblioteca).

Adaptado do cofre do Prumo PDF 1.19.0 ("Cofre Prumo v1"): mesmas primitivas e a mesma estrutura, com
rótulos próprios ("cofre-gotit"), para que um arquivo de um app não abra no outro por engano.

## Primitivas

| Uso | Algoritmo |
|---|---|
| Cifra | AES-256-GCM, nonce de 96 bits, tag de 128 bits (`cryptography` 51.0.1) |
| Senha → chave | Argon2id, 64 MiB, 3 passadas, 1 via, sal de 16 bytes, saída de 32 bytes |
| Chave de recuperação → chave | HKDF-SHA256, sal de 16 bytes, info `cofre-gotit v1 recuperacao` |
| Chaves derivadas | HKDF-SHA256(chave-mestra, sal = id do cofre (16 bytes), info = `cofre-gotit v1 <uso>`) |
| Nomes das mídias | HMAC-SHA256(chave `nomes`, SHA-256 da mídia em hexadecimal) |

Usos das chaves derivadas: `registros` (campos do banco), `midias` (embrulho da chave de cada mídia),
`nomes` (nomes dos arquivos), `local miniaturas` (miniaturas) e `controle` (valor de conferência).

## Arquivo de chaves: `cofre.gotit`

JSON (UTF-8, no máximo 1 MiB), na pasta de dados, ao lado de `gotit.sqlite`:

```json
{
 "format": "cofre-gotit", "version": 1, "vault_id": "<uuid hex>", "created": "AAAA-MM-DDThh:mm:ssZ",
 "check": "<base64 de 16 bytes>",
 "password": {"kdf": "argon2id", "memory_kib": 65536, "iterations": 3, "lanes": 1,
              "salt": "<b64>", "nonce": "<b64>", "wrapped": "<b64>"},
 "recovery": {"kdf": "hkdf-sha256", "salt": "<b64>", "nonce": "<b64>", "wrapped": "<b64>"}
}
```

- A chave-mestra (32 bytes aleatórios) é embrulhada duas vezes com AES-256-GCM: pela chave da senha e
  pela chave de recuperação. Os dados autenticados de cada embrulho são o JSON (chaves ordenadas) de
  `format`, `version`, `vault_id`, `wrap` (`password` ou `recovery`) e os parâmetros da derivação; trocar
  um parâmetro invalida o embrulho.
- `check` = os 16 primeiros bytes da chave derivada `controle`. Um embrulho que abre mas não confere com
  `check` é tratado como arquivo danificado.
- Parâmetros do Argon2id aceitos ao abrir: 8 MiB a 1 GiB (era 4 GiB até a 0.6.4: um iPhone não tem essa memória), 1 a 64 passadas, 1 a 64 vias. Fora disso, o
  arquivo é recusado (evita que um arquivo alterado trave o computador).
- Mudar a senha refaz só o embrulho `password`; nova chave de recuperação refaz só `recovery`. As notas não
  são recifradas.
- O arquivo é regravado de forma atômica (`.part` + troca).

## Chave de recuperação

20 bytes aleatórios (160 bits), mostrados em Base32 (RFC 4648) em 8 grupos de 4, mais um nono grupo de
conferência: os 4 primeiros caracteres Base32 de SHA-256(`cofre-gotit recuperacao` ‖ chave). Ao digitar,
espaços, hífens, pontos e sublinhados são ignorados, minúsculas viram maiúsculas e `0`, `1`, `8` viram `O`,
`I`, `B`. Um erro de digitação é apontado pelo grupo de conferência antes de qualquer tentativa.

## Campos do banco (`gotit.sqlite`)

`GIR1` ‖ nonce (12) ‖ AES-256-GCM(chave `registros`, texto UTF-8, dados autenticados = `tabela/campo/id`).

Cifrados: `documents.title`, `documents.json` (todo o conteúdo da nota), `folders.name`,
`clean_assets.clean` (qual é a cópia higienizada; o texto de erro `detail` não é gravado com o cofre), `asset_zone.zone` (marca de origem).
As chaves das tabelas `clean_assets` e `asset_zone` passam a ser o HMAC da mídia (como os nomes dos
arquivos). Os dados autenticados impedem trocar um valor de linha ou de coluna sem ser percebido.

O índice de busca (FTS5) e as ligações entre notas deixam de existir no disco: ficam em tabelas
temporárias, só na memória (`PRAGMA temp_store=MEMORY`), refeitas a cada destrancar. A busca por
significado guarda o texto dos trechos e os vetores cifrados (`chunks/text/<nota>/<hmac>` e
`chunks/vector/<nota>/<hmac>`); o banco antigo (`semantic.sqlite`) é apagado ao ligar o cofre e refeito.

Ao ligar o cofre, o banco é reescrito (`VACUUM`) e o registro de alterações é esvaziado
(`wal_checkpoint(TRUNCATE)`); `secure_delete` já estava ligado desde a 0.2.0.

## Mídias: `assets/<hh>/<hmac>.gotitc`

```
cabeçalho (120 bytes, little-endian)
  magia        8   "GOTITCF\x01"
  cofre       16   id do cofre
  arquivo     16   id aleatório deste arquivo
  bloco        4   1048576
  nonce       12   do embrulho da chave do arquivo
  embrulhada  48   AES-GCM(chave `midias`, chave do arquivo (32), dados autenticados = 44 primeiros bytes)
  meta_len     4   tamanho dos metadados cifrados (com a tag)
  meta_nonce  12
metadados    AES-GCM(chave do arquivo, JSON {"ext": ".mp4", "size": N}, dados autenticados = cabeçalho)
blocos       AES-GCM(chave do arquivo, até 1 MiB, nonce = índice (8, big-endian) ‖ 000000 ‖ 01 no último
             bloco / 00 nos outros, dados autenticados = id do arquivo)
```

- Chave de arquivo nova a cada gravação: o mesmo nonce nunca se repete sob a mesma chave.
- O nonce marca a posição e o último bloco: trocar a ordem, cortar ou emendar blocos é percebido.
- Leitura em qualquer posição (vídeo tocado direto do arquivo cifrado, por um `QIODevice`).
- Arquivo de outro cofre (id diferente) é recusado com uma mensagem própria.
- Mídia vazia ainda tem um bloco (só a tag).

## Miniaturas: `cache/thumbs/*`

`GIL1` ‖ nonce (12) ‖ AES-GCM(chave `local miniaturas`, PNG, dados autenticados = `miniaturas`).

## Cópia de segurança

A cópia de uma biblioteca com cofre leva `cofre.gotit`, o banco e as mídias como estão (cifrados). Ao
restaurar, se o cofre da cópia for o mesmo da biblioteca aberta, a chave já está na memória; se não for,
o Got It! pede a senha (ou a chave de recuperação) da cópia. Cada valor é aberto com a chave da cópia,
cada mídia é decifrada e conferida pelo SHA-256 e então gravada com a chave da biblioteca de destino (ou
às claras, se ela não tiver cofre).

## O que fica visível no disco

Número de notas, pastas e mídias; tamanhos; datas de criação e edição; tipo de cada nota (nota ou nota
simples); a ligação nota–pasta; se a nota está na Lixeira; e o estado de cada mídia no leitor isolado
(pronta, bloqueada, com falha). O PDF exportado para o Prumo PDF sai sem
cifra, na pasta Documentos.

## Limites conhecidos

- Trancar zera a chave-mestra e as chaves derivadas (bytearrays), mas o Python e a biblioteca de
  criptografia fazem cópias internas que não dá para zerar com garantia.
- "Abrir no leitor do Windows" entrega uma cópia decifrada ao outro programa, em `tmp\abertos`; ela é
  apagada ao bloquear, ao fechar e ao abrir o Got It!.
- O leitor isolado (0.3.0) recebe a mídia decifrada na pasta de troca dele enquanto trabalha.
