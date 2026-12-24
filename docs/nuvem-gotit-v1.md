# Nuvem do Got It! v1 (Windows 0.6.0)

Backup e sincronização das notas pela nuvem que a pessoa já usa, como o Prumo PDF faz com os PDFs. O Got It! não
fala com nenhum servidor: grava numa pasta que o programa da nuvem (OneDrive, Google Drive, iCloud para Windows,
Dropbox) sincroniza. Código: `app/nuvem.py` (sem interface) e `app/nuvem_ui.py` (Ajustes › Nuvem).

## Por que não pôr o banco na nuvem

O `gotit.sqlite` continua na pasta de dados (`%LOCALAPPDATA%\Color Software\Got It`). Copiar um banco SQLite aberto
arquivo a arquivo (banco, `-wal`, `-shm`) pode corrompê-lo ([How To Corrupt An SQLite Database File](https://sqlite.org/howtocorrupt.html),
seção 1), e dois computadores gravando o mesmo arquivo gerariam cópias de conflito do banco inteiro. Por isso a nuvem
recebe um arquivo por nota e por pasta.

## Pasta

```
<nuvem>/Got It/
  gotit-nuvem.json       {"format": "gotit-nuvem", "version": 1, "vault": <vault_id> | null [, "converting": true]}
  cofre.gotit            arquivo de chaves (cofre-gotit v1), quando "vault" não é null
  notas/<id>.json        uma nota
  pastas/<id>.json       uma pasta
  midias/<xx>/<nome>     mídias, com os mesmos nomes da pasta assets da biblioteca
```

Arquivo de item:

```
{"format": "gotit-nuvem-item", "version": 1, "kind": "note" | "folder", "id": <id>, "stamp": <ISO-8601 UTC>,
 "data": {...}            sem cofre
 "sealed": <Base64>       com cofre: vault.seal_value(json(data), aad = "gotit-nuvem/<kind>/<id>/<stamp>")
 "gone": true             apagada (sem data; com cofre, também "sealed" = seal_value('{"gone": true}', mesmo aad), 0.6.2)
}
```

- Nota: `data = {kind, title, created, updated, revision, folder_id, trashed_at, doc}` (`doc` = o JSON da nota).
- Pasta: `data = {name, parent_id, created}`.
- Com o cofre, `sealed` usa a chave derivada "registros" do cofre (AES-256-GCM, nonce de 96 bits aleatório) e os
  dados autenticados prendem o arquivo ao item e ao carimbo: trocar o carimbo, o id ou o conteúdo é recusado.
  Ficam visíveis o id, o carimbo, se foi apagada, o número de itens e o tamanho (o mesmo que o cofre já deixa visível
  no disco: datas e número de notas).
- Mídias: com o cofre, o próprio arquivo cifrado da biblioteca (`.gotitc`, nome em HMAC); sem o cofre,
  `<sha256><ext>`.
- Gravação: arquivo temporário `.<nome>.<aleatório>.tmp` na mesma pasta e `os.replace`. Nomes que não sejam
  `<id>.json` (cópias de conflito do programa da nuvem, temporários) são ignorados.

## Regras

Cada computador guarda, por item (`sync_items`, no banco local): a assinatura local na última sincronização
(hash de kind/updated/revision/folder_id/trashed_at; da pasta, parent_id/nome), o carimbo combinado e a assinatura
do arquivo da nuvem (data em ns e tamanho). Só os arquivos da nuvem cuja data ou tamanho mudou são lidos de novo.

- Mudou só aqui: sobe, com carimbo = data de edição (ou da Lixeira) se for nova; senão, agora.
- Mudou só na nuvem: desce. `gone` manda a nota para a Lixeira daqui (não apaga de vez) e tira a pasta (as notas
  sobem para a pasta de cima, como em "Apagar pasta").
- Mudou dos dois lados: vale o carimbo mais novo. Se o conteúdo das duas notas era diferente, a outra versão vira uma
  nota nova "(conflito dd/mm hh:mm)" na mesma pasta, que sobe na mesma rodada.
- Apagada para sempre aqui (`sync_gone`): sobe como `gone`, a não ser que a nuvem tenha mudado depois (aí a versão
  da nuvem volta).
- Mídias de uma nota apagada para sempre saem da nuvem junto com ela. Quem apaga lê a nota da nuvem antes de gravar o
  `gone`, guarda a lista das mídias (meta `sync_media_gone`) e só tira as que nenhuma outra nota da nuvem cita
  (inclusive em `doc["ios"]`) e que a biblioteca daqui não usa. Se alguma nota não puder ser lida, nada sai e a
  conferência fica para outra rodada. Mídias que não eram de uma nota apagada nunca são tocadas. Os outros aparelhos
  não mandam de volta as mídias de uma nota que só está na Lixeira deles por causa do `gone`; restaurada, ela sobe de
  novo com as mídias.
- Mídias: as das notas que sobem vão junto; a primeira rodada de cada abertura confere todas. Até 2 GiB por rodada.
  As que as notas usam e ainda não chegaram pela nuvem são procuradas de novo a cada rodada.

## O que vem da nuvem não é confiável

Outra pessoa com acesso à conta da nuvem pode ter mexido na pasta. Tudo passa pelas conferências da restauração de
cópia (0.2.0, G03/G11): arquivo comum (sem atalhos nem pontos de montagem), tamanho máximo, formato do Got It!,
`safehtml.clean_document`, pastas sem volta, e cada mídia só entra se o conteúdo bater com o SHA-256 que a nota
cita. Mídias que chegam passam depois pelo leitor isolado, como qualquer mídia recebida. Itens recusados aparecem
nos Ajustes.

Numa pasta cifrada, item sem `sealed` é recusado (exceto durante a conversão, abaixo), inclusive o aviso de
"apagada" (0.6.2). Depois da primeira rodada cifrada, cada computador guarda (meta `sync_sealed`: pasta + cofre) que
aquela pasta é cifrada: se o `gotit-nuvem.json` passar a dizer `vault: null` ou `converting`, a sincronização para
com um aviso em vez de aceitar itens às claras (0.6.2). O que o cofre não impede:
alguém com acesso à conta pode apagar arquivos, ou repor uma versão antiga e inteira de um item (com o carimbo
antigo); como o carimbo antigo perde para o combinado, ela só entra se o item não mudou desde então.

## Cofre

| Nuvem \ este computador | sem cofre | cofre X | cofre Y |
|---|---|---|---|
| nova | cria sem cifra (depois de avisar) | cria com X | cria com Y |
| sem cifra | sincroniza | **cifra a pasta** com X | cifra com Y |
| cofre X | **adota X** (pede a senha) | sincroniza | recusa (outro cofre) |

- Cifrar a pasta: `gotit-nuvem.json` passa a dizer `vault` com `"converting": true` (computadores sem cofre param
  ali), o arquivo de chaves sobe, uma rodada normal traz o que só estava na nuvem, todos os itens são regravados
  cifrados e as mídias sem cifra saem da pasta. No fim, `converting` sai. O programa da nuvem pode guardar versões
  antigas no histórico/lixeira dele: o Got It! avisa.
- Adotar: o arquivo de chaves da nuvem é conferido (`Vault.load`), destrancado com a senha (ou chave de
  recuperação), copiado para a pasta de dados e a biblioteca passa para o cofre como em "Ligar o cofre".
- Senha ou chave de recuperação trocada num computador: o arquivo de chaves dele sobe (se for mais novo que o da
  nuvem). Os outros computadores continuam abrindo com a senha que já tinham até adotarem o arquivo de novo.
- Trancado, nada sincroniza.

## Fora desta versão

- Got It! para iPhone e iPad (ainda sem cofre e sem esta pasta).
- Juntar duas bibliotecas com cofres diferentes.
