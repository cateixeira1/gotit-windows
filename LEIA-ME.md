# Got It! para Windows

App de documentos e notas da Color Software para Windows 10 e 11, irmão do Got It! para iPhone e iPad: texto como no Word, objetos soltos na página, tinta com a pressão da caneta, todas as mídias, Teias e inteligência que roda no próprio computador. Nada sai do computador, a não ser para a nuvem que você escolher (cifrado, com o cofre).

## Instalar

1. Na página **Releases** deste repositório, baixe o **GotIt_Setup_x.y.z.exe** (“Got It! para Windows (última versão)”).
2. Dê dois cliques. Como o instalador não tem assinatura digital de empresa, o Windows pode mostrar “O Windows protegeu o computador”: clique em **Mais informações** e depois em **Executar assim mesmo**.
3. O instalador não pede senha de administrador (instala para a sua conta). Para atualizar, rode a versão nova por cima: os documentos e as notas continuam.

O instalador é gerado no GitHub a cada mudança, num Windows de verdade, com os testes rodando antes. Só a branch `main` publica a "última versão" na página Releases; as versões de teste das outras branches ficam em **Actions** › a execução › **Artifacts** › `instalador` (pede login no GitHub). Para gerar no próprio computador, dê dois cliques em **GERAR_INSTALADOR.bat**.


### Novidades da 1.0.0 (lançamento na Microsoft Store: idiomas da 0.7.0 e nuvem revisada)
- **Junta a 0.7.0 (cinco idiomas, abaixo) com a revisão da nuvem para o iPhone/iPad.** O workflow
  "Windows - pacote MSIX (teste)" gera também o pacote da Store (sem assinatura) quando recebe a identidade do
  Partner Center (campos do Run workflow ou as variáveis STORE_IDENTITY_NAME e STORE_PUBLISHER do repositório).
- **Nuvem entre o Windows e o iPhone/iPad, revisada antes do lançamento:**
  - Arquivo da nuvem que o programa da nuvem ainda não baixou (ou que está em uso) não é mais sobrescrito pela
    versão deste computador: fica para a próxima rodada, e aí vale a regra de sempre (o mais novo vence, a outra
    versão vira cópia de conflito). Antes, a edição feita no outro aparelho podia se perder.
  - Ao ligar o cofre numa nuvem que estava às claras, as fotos e mídias que outro aparelho mandou chegam antes de
    saírem da nuvem. Antes, elas eram tiradas da nuvem sem chegar a este computador.
  - Os arquivos "só na nuvem" do OneDrive e do iCloud para Windows (espaços reservados da nuvem do Windows) são
    aceitos como arquivos comuns. Atalhos e pontos de montagem continuam recusados.

- **Privacidade:**
  - Apagar um documento para sempre também tira da nuvem as imagens, os áudios, os vídeos e os PDFs dele que nenhum
    outro documento usa. Antes, eles continuavam na pasta Got It da nuvem.
  - A telemetria do ONNX Runtime (componente da Microsoft usado na transcrição) é desligada antes do uso.

### Novidades da 0.7.0 (idiomas e pacote da Microsoft Store)
- **Got It! em cinco idiomas**: português, inglês, espanhol, alemão e chinês simplificado. Em Ajustes › Idioma, fica
  em "Automático (idioma do Windows)" ou num idioma escolhido; a mudança vale ao abrir o Got It! de novo. Num Windows
  em outro idioma (francês, por exemplo), o automático abre em inglês. Tudo da tela é traduzido: menus, barras, dicas
  dos botões, janelas, avisos, a lista, a Teia, o assistente e a revisão do texto. A data por extenso da assinatura e
  os números de página seguem o idioma. O assistente responde no idioma da tela, e a transcrição começa nele.
- **Fica em português de propósito**: o que a citação ABNT põe no documento (a norma é brasileira) e o que você
  escreveu (títulos, textos, nomes de pastas).
- **Pacote MSIX de teste** (para a Microsoft Store): Actions › "Windows - pacote MSIX (teste)" › Artifacts ›
  `msix-resultados`. Para instalar no seu computador: clique com o botão direito em `GotIt_teste.cer` › Instalar
  certificado › Máquina local › "Pessoas Confiáveis"; depois dê dois cliques no `.msix`. A conferência automática
  do pacote fica em `msix-check.txt` (nuvens encontradas, onde a biblioteca foi criada, o que sobra ao desinstalar).
- **Atenção no pacote MSIX**: o Windows guarda a biblioteca do Got It! instalado pela Store numa pasta só do pacote
  e apaga essa pasta quando o app é desinstalado. Antes de desinstalar, use a nuvem ou Ajustes › Cópia de segurança.
- Correção: fechar a janela de gravação de áudio pelo X ou pelo Esc dava erro.

### Novidades da 0.6.5 (segurança)
- **Desconectar o Prumo PDF vale para sempre, também pela nuvem.** A desconexão fica guardada (cifrada) no registro das
  conexões. Antes, quem tivesse acesso à conta da nuvem podia repor uma cópia antiga desse registro e o Prumo
  desconectado voltava a ser parceiro em todos os aparelhos. Conectar de novo, de propósito, continua funcionando.

### Novidades da 0.6.4 (paridade com o iPhone e o iPad)
- **Reduzir vídeo**: botão direito no vídeo › Reduzir vídeo (Alta, até 1080p; Média, até 720p). A cópia menor passa a
  ser o vídeo do documento e ocupa bem menos espaço na biblioteca e na nuvem. Em Ajustes › Vídeos, dá para reduzir
  todo vídeo ao inserir. Se a cópia não economizar ao menos 10 %, nada muda.
- **Importar fonte (.ttf, .otf)**: em Ferramentas › Escrita vira texto › Fonte. A fonte fica guardada no Got It! e
  aparece também na lista de fontes do texto.
- **Exportar traços** (menu do documento): os traços desenhados num arquivo JSON, no mesmo formato do iPhone.
- **Envios cifrados e nuvem**: com o cofre e a nuvem ligados, as conexões com o Prumo PDF passam a ir pela nuvem,
  cifradas, para o iPhone e o iPad com o mesmo cofre usarem as mesmas chaves (o Prumo guarda uma conexão por cofre).
- **Mais leve e mais rápido**: a busca mostra os resultados de documentos longos bem mais depressa (o trecho de cada
  resultado não relê mais o documento todo); a cópia de exibição de fotos muito grandes (48 megapixels ou mais) fica
  com até 4096 pixels, sem mudar o original; o instalador deixou de levar partes do Qt e um acelerador de downloads
  que o Got It! não usa, e as fontes de escrita à mão ficaram só com os alfabetos latinos.
- **Mídia nova ocupa a metade**: fotos, áudios e vídeos inseridos a partir desta versão ficam guardados uma vez só,
  na cópia segura feita pelo leitor isolado (fotos até 4096 pixels, vídeo até Full HD, áudio AAC). O original deixa
  de ser guardado, então "Salvar como" e a nuvem entregam essa cópia. Prints em PNG continuam PNG. As mídias que já
  estavam na biblioteca não mudam.

### Novidades da 0.6.3 (PDF com senha)
- **Exportar como PDF com senha…** (menu do documento): o PDF só abre com a senha que você escolher, em qualquer
  leitor de PDF (Adobe, Edge, Chrome, iPhone). É a criptografia padrão de PDF com AES-256, a mesma do “Proteger com
  senha” do Prumo PDF para Windows. A senha precisa de 12 ou mais caracteres, com letras e sem sequências como
  12345.
- O Got It! não guarda essa senha e não tem botão para gerar nem para copiar: os campos não deixam copiar nem
  recortar, mesmo com “Mostrar a senha”. Mande a senha por um canal diferente do PDF (se o PDF vai por e-mail, a
  senha vai por mensagem). Se ela for esquecida, não há como abrir o PDF.
- O PDF é feito e cifrado na memória: nenhuma cópia sem senha passa pelo disco.
- **Exportar como PDF** continua como antes, sem senha, para mandar uma versão que qualquer pessoa abre.
- Com senha comum, a proteção vale o que vale a senha: quem tiver o arquivo pode testar senhas fora de qualquer
  programa. Prefira senhas longas (uma frase de quatro ou cinco palavras serve).


### Novidades da 0.6.2 (segurança)
Correções da auditoria de 11/12/2026, sobre a 0.6.1:
- **Nuvem com cofre:** o aviso de que um documento ou pasta foi apagado também vai cifrado e selado. Antes, quem
  tivesse acesso à sua conta da nuvem podia escrever esse aviso à mão e mandar todos os documentos para a Lixeira
  em todos os computadores.
- **Nuvem com cofre:** depois que a pasta da nuvem foi cifrada, o Got It! não aceita mais que ela “volte” a ser sem
  cifra só porque o gotit-nuvem.json mudou. Antes, mudar esse arquivo fazia o computador aceitar documentos
  escritos às claras por outra pessoa. Agora a sincronização para e avisa.
- Mídias cifradas que chegam pela nuvem ou de uma cópia de segurança entram no cofre sem passar decifradas pelo disco.
- Ao usar o cofre de outro computador pela nuvem, o arquivo de chaves gravado é o mesmo que foi conferido com a senha
  e precisa ser o cofre que a pasta da nuvem indica.
- O caminho do arquivo do Word neste computador (que tem o seu nome de usuário) não vai mais para a nuvem; a ligação
  com o Word continua valendo depois de receber uma edição de outro computador.


### Novidades da 0.6.1 (tudo junto)
A 0.6.1 junta numa versão só o trabalho recente: os nomes novos (documentos e notas), a nuvem, a galeria de
cabeçalhos e rodapés e o ícone no tamanho normal, sobre a 0.5.3 (Word, envios cifrados e correções da auditoria).

#### Documentos e notas
- Os nomes mudaram no app: o que era “nota” agora é **documento** e a antiga “nota simples” agora é **nota**
  (menu: **Novo documento** e **Nova nota**). Só os textos da tela mudaram: os arquivos, a biblioteca, as cópias
  de segurança e os links entre documentos continuam iguais.

#### Nuvem
- **Ajustes › Nuvem › Escolher nuvem…**: como no Prumo PDF, o Got It! encontra o OneDrive, o Google Drive, o iCloud
  Drive e o Dropbox instalados no computador (ou qualquer pasta sincronizada, em “Outra pasta…”) e guarda os
  documentos e as notas numa pasta **Got It** dentro da nuvem. É o backup automático e também a sincronização: no
  outro computador, escolha a mesma nuvem no Got It! e os documentos, as pastas e as mídias aparecem lá. Ele
  sincroniza ao abrir, a cada minuto, logo depois de gravar e ao fechar.
- **Com o cofre, tudo vai cifrado**: o conteúdo e o título dos documentos, os nomes das pastas e as mídias. Na nuvem
  só abrem com a senha do cofre. O outro computador passa a usar o mesmo cofre (o Got It! pede a senha dele uma vez).
  Uma pasta da nuvem cifrada nunca recebe nada sem cifra; se ela estava sem cifra e o cofre for ligado, ela é
  cifrada (a nuvem pode guardar versões antigas no histórico dela: o Got It! avisa).
- **Sem o cofre**, o Got It! avisa antes que os documentos vão sem cifra e oferece ligar o cofre primeiro.
- O mesmo documento editado em dois computadores ao mesmo tempo não se perde: fica o mais novo e o outro vira um
  documento “(conflito …)”. O que for apagado em outro computador vai para a Lixeira deste.
- O banco do Got It! continua fora da nuvem (um banco aberto sincronizado arquivo a arquivo pode se corromper): na
  nuvem fica um arquivo por documento e por pasta. Tudo o que vem de lá passa pelas mesmas conferências da
  restauração de cópia. Formato: `docs/nuvem-gotit-v1.md`. O Got It! para iPhone e iPad ainda não lê esta pasta.

#### Galeria de cabeçalhos e rodapés e cabeçalho/rodapé padrão
- Em **Cabeçalho e rodapé**, o botão **Da galeria…** mostra as imagens guardadas no app (PNG, JPG…), como no Word.
  Toda imagem escolhida por **Arquivo…** já fica guardada na galeria; nela dá para guardar outras, renomear e tirar
  (tirar não muda os documentos que já usam a imagem).
- **Usar este cabeçalho (ou rodapé) em todo documento novo**: o documento novo já abre com ele (a nota e a Teia não).
  Desmarcar deixa de ter padrão.
- Com o cofre ligado, a galeria e os padrões ficam cifrados no banco, e as imagens são mídias cifradas como as
  outras. A cópia de segurança leva a galeria.

#### Ícone
- O ícone do Got It! no Windows ficou do tamanho dos outros (preenche o quadro como o do Prumo PDF).

### Novidades da 0.5.3 (Word + envios + mídia do cofre)
- Junta a 0.5.2 (Word) com as correções dos envios cifrados: código de conferência maior (a impressão de cada
  cartão) e envios grandes lidos e gravados aos blocos, até 1 GiB.
- Com o cofre ligado, vídeos e áudios não passam mais decifrados pelo disco quando o leitor isolado os confere,
  converte ou prepara para a transcrição: a pasta de troca do leitor recebe só uma cópia cifrada com uma chave de
  uso único, e o resultado vai direto para o cofre (a pasta dados\tmp deixou de ser usada nisso).

### Novidades da 0.5.2 (Word, sobre a 0.5.1)
- Tudo o que veio na 0.4.1 (abaixo) passa a valer junto com o cofre de envios da 0.5.x.
- O .docx aberto com o Got It! já aberto usa o mesmo canal de "uma janela só" dos envios do Prumo, que confere se o
  programa do outro lado é o próprio Got It! da mesma conta (o canal próprio da 0.4.1 saiu).
- "Salvar no arquivo do Word" só grava em arquivos .docx, e a primeira gravação mostra o caminho inteiro do arquivo.
  Notas que voltam de uma cópia de segurança chegam desligadas do arquivo do Word (use Exportar como Word).

### Novidades da 0.5.1 (auditoria de segurança)

- A senha do cofre segue as mesmas regras do Prumo PDF: 12 ou mais caracteres, com letras, sem sequências como
  12345 ou qwert. Há um botão "Gerar senha". Quem já tem cofre com uma senha mais curta recebe, ao destrancar,
  a sugestão de trocá-la (as notas não precisam ser cifradas de novo).
- A chave de recuperação e a senha gerada são copiadas sem entrar no histórico da área de transferência
  (Win+V) nem na área de transferência na nuvem, e saem dela depois de 1 minuto.
- Trancar o Got It! também tira da memória as chaves dos envios cifrados com o Prumo.
- Cópia de segurança sem o cofre: o Got It! avisa antes que ela sai sem cifra.

### Novidades da 0.5.0 (envios cifrados com o Prumo PDF)
- **Conectar ao Prumo PDF** (uma vez só): com o cofre ligado nos dois apps, escolha Ajustes › Segurança › **Conectar ao Prumo PDF…** no Got It! e Ajustes › Cofre › **Conectar ao Got It!…** no Prumo PDF 1.23 ou mais novo. Os dois mostram o mesmo código de 24 algarismos: confirme só se for igual.
- **Exportar para o Prumo PDF**, com o Prumo conectado, faz o PDF da nota na memória e o manda cifrado para o cofre do Prumo (`Documentos\Color Software\Envios cifrados`, arquivo `.prumoenv`). O Windows abre o envio no Prumo, inclusive o da Microsoft Store, e o Prumo guarda o PDF no cofre dele. Nenhum PDF fica às claras no disco. Com o cofre e sem a conexão, o Got It! pergunta antes de exportar sem cifra.
- **Envios do Prumo** (`.gotitenv`) abertos no Got It! viram uma nota nova com o PDF, guardado no cofre; o arquivo do envio é apagado. Com o Got It! bloqueado, o envio espera a senha.
- Só abre envio de um cofre conectado, com a assinatura conferida; qualquer alteração no arquivo é recusada. Formato em `docs/envelope-color-v1.md`.
- O Got It! passa a ter uma janela só: um envio aberto com o Got It! já aberto vai para a janela que existe.

### Novidades da 0.4.1
- **Documentos do Word (.docx)**: menu › **Abrir arquivo do Word… (Ctrl+O)**, arrastar o .docx para a janela ou, no Explorador, botão direito › **Abrir com › Got It!**. O arquivo vira uma nota, com fonte, tamanho, negrito, itálico, sublinhado, tachado, cores, marca-texto, alinhamento, recuos, espaçamentos, títulos, listas (com marcadores, numeradas e de tarefas ☐ ☑), tabelas (com células mescladas), imagens, links, tamanho da página, margens, cabeçalho, rodapé e número de página. Imagens soltas do Word viram imagens soltas na nota, no mesmo lugar.
- O .docx é lido no **leitor isolado**, como as outras mídias: a janela só recebe o texto e a formatação já separados, e cada imagem do documento é redesenhada pelo leitor antes de entrar na nota (com o cofre, fica cifrada como as outras).
- **Salvar no arquivo do Word (Ctrl+S)** grava a nota de volta no mesmo .docx. Na primeira vez, o Got It! guarda uma cópia do original (“nome (original).docx”, na mesma pasta) e avisa se o arquivo tinha algo que ele não traz. O .docx gravado fica fora do cofre, como o PDF exportado.
- **Exportar como Word (.docx)…** (menu da nota) grava qualquer nota em .docx. Post-its, formas, caixas, imagens soltas e desenhos vão como imagens presas à página, no mesmo lugar.
- Ainda não vêm do Word (o Got It! avisa ao abrir): comentários, controle de alterações (aparecem já aceitas), equações (ficam como texto), caixas de texto e formas do Word (o texto delas fica no parágrafo), gráficos/SmartArt, objetos incorporados e imagens EMF/WMF/SVG. Notas de rodapé vão para o fim, em “Notas”. Arquivos .doc antigos precisam ser salvos como .docx no Word antes.
- Títulos com tamanho próprio não crescem mais ao reabrir a nota (o Qt aumentava a letra de todo título).
- O Got It! abre uma janela só: abrir um .docx com ele já aberto leva o arquivo para a janela que está aberta.

### Novidades da 0.4.0 (segurança, etapa 3: o cofre)
- **Cofre**: as notas, os títulos, os nomes das pastas, as imagens, os PDFs, os áudios, os vídeos, as miniaturas da lista e o índice da busca ficam cifrados no disco (AES-256-GCM). Sem a senha, quem copiar a pasta do Got It! (ou o disco inteiro) vê só dados embaralhados. O formato é o mesmo do cofre do Prumo PDF.
- **Ligar o cofre**: na primeira abertura da 0.4.0 o Got It! oferece o cofre (já marcado). Também dá para ligar em Ajustes › Segurança › **Ligar o cofre…**. As notas que já existem passam para o cofre na hora; numa biblioteca grande isso leva alguns minutos.
- **Senha**: com o cofre, a senha do Got It! é a senha do cofre. Ela é pedida ao abrir, depois do tempo sem uso, no Win+L e no Ctrl+Shift+L. Quando o Got It! bloqueia, a chave sai da memória junto com tudo o que estava decifrado.
- **Chave de recuperação** (9 grupos de 4 letras e números): aparece uma vez, ao ligar o cofre. Guarde-a impressa ou num lugar só seu, fora do computador. Ela destranca o cofre se a senha for esquecida. Dá para gerar outra em Ajustes › Segurança › **Nova chave de recuperação…** (a antiga deixa de valer).
- **Mudar a senha** não recifra as notas: é imediato.
- **Cópia de segurança** feita com o cofre ligado sai cifrada, com o arquivo `cofre.gotit` junto. Para restaurar, o Got It! pede a senha (ou a chave de recuperação) daquela cópia.
- **Vídeos e áudios** tocam decifrados aos pedaços, na memória, sem cópia aberta no disco. "Abrir no leitor do Windows" precisa entregar um arquivo aberto ao outro programa: essa cópia fica em `tmp\abertos` e é apagada ao bloquear e ao fechar o Got It!.
- Continuam visíveis no disco: quantas notas e mídias existem, os tamanhos e as datas. O PDF enviado ao Prumo PDF continua saindo sem cifra, em Documentos.

### Novidades da 0.3.0 (segurança, etapa 2)
- **Leitor isolado**: imagens, PDFs, áudios e vídeos que entram numa nota são lidos num processo à parte, preso numa caixa de areia do Windows (AppContainer), sem acesso às notas, aos seus arquivos, à internet e sem poder abrir programas. Um arquivo preparado para atacar um leitor de imagem, de PDF ou de vídeo fica preso lá dentro.
- **Cópia segura de cada mídia**: o Got It! mostra uma cópia refeita pelo leitor isolado (a imagem é redesenhada do zero, sem os metadados escondidos; o áudio e o vídeo são reconvertidos para AAC e H.264). O original fica guardado e é o que sai em "Salvar como".
- **Vídeos e áudios**: a cópia é feita em segundo plano logo depois de inserir. Se você tentar tocar antes, o Got It! avisa e toca assim que ficar pronta. Mídias de notas antigas são preparadas aos poucos, na primeira vez que aparecem.
- **Arquivo que derruba o leitor** fica bloqueado: a nota mostra "bloqueado" no lugar dele e o Got It! segue funcionando.
- **PDF**: as páginas são desenhadas no leitor isolado; a transcrição de áudio também lê o arquivo lá.
- **Marca "baixado da internet"**: o Got It! guarda a marca do arquivo original e a devolve no "Salvar como", no PDF exportado e ao abrir o PDF no leitor do Windows (que então abre no modo protegido).

### Novidades da 0.2.1
- **Tabela colada** do Word, do Excel ou de uma página vira tabela de verdade, com as linhas e cada informação na sua célula (antes chegava sem as linhas, parecendo texto solto). Texto de planilha colado (separado por tabulação) também vira tabela.
- **Selecionar dentro de uma tabela**: arrastar dentro das células seleciona o texto, como no Word. Para mover a tabela, arraste pela borda de fora (o cursor vira uma cruz) ou selecione o texto e arraste a seleção, que leva a tabela inteira.

### Novidades da 0.2.0 (segurança, etapa 1)
- **Senha para abrir o Got It!** (Ajustes › Segurança): pede a senha ao abrir, depois de um tempo sem uso e quando o Windows é bloqueado (Win+L, tampa fechada, suspensão); **Ctrl+Shift+L** bloqueia na hora. Depois de 5 senhas erradas, cada tentativa espera mais. Por enquanto a senha protege a tela, não os arquivos: o cofre, numa próxima versão, vai cifrar as notas.
- **Esconder o Got It! em capturas de tela** (Ajustes › Segurança): a janela sai preta em capturas, gravações e reuniões por vídeo.
- **Colar** texto de páginas e documentos não deixa mais o Windows buscar imagens em pastas de rede ou no disco (um trecho preparado podia fazer o computador se identificar a um servidor de fora). Imagens continuam entrando como objeto.
- **Restaurar uma cópia** confere cada mídia pelo SHA-256 e cada nota pelo formato; o que não confere é recusado e avisado. A cópia de segurança continua sem senha: guarde-a num lugar só seu.
- **Exportar para o Prumo PDF** só abre o Prumo instalado em Arquivos de Programas (antes, um programa qualquer da conta podia se registrar no lugar dele).
- **Modelos de IA** conferidos pelo SHA-256 também antes de carregar, quando o arquivo mudou e uma vez por semana.
- **Lixeira**: esvaziar apaga o texto das notas também de dentro do arquivo do banco. Gravações canceladas não ficam mais na pasta temporária do Windows.
- Arquivos grandes demais (imagens com mais de 100 milhões de pixels, por exemplo) são recusados ao entrar, em vez de travar a nota.
- Montagem: bibliotecas com versão e SHA-256 fixos, uv conferido, e só a branch `main` publica o instalador.

### Esqueci a senha do Got It!
**Com o cofre ligado (0.4.0)**: na tela da senha, clique em **Usar a chave de recuperação**, digite a chave e crie uma senha nova. Sem a senha e sem a chave de recuperação, **não há como abrir as notas**: nem a Color Software consegue. Apagar valores do Registro não adianta com o cofre.

**Sem o cofre** (só a senha de abrir, da 0.2.0): não há como ver a senha. Para tirar o bloqueio (as notas não são afetadas):
1. Feche o Got It!.
2. Abra o **Editor do Registro** (tecla Windows, digite `regedit`).
3. Vá até `HKEY_CURRENT_USER\Software\Color Software\Got It`.
4. Apague o valor **appLockHash** (e, se existirem, **appLockFailures** e **appLockWaitUntil**).
5. Abra o Got It! e crie uma senha nova em Ajustes › Segurança.

### Novidades da 0.1.6
- **Copiar e colar perto de um objeto**: a cópia não leva mais o quadro invisível do contorno (colado, ele virava um espaço vazio que nunca saía). Notas com esses quadros antigos são limpas ao abrir.
- **Primeira linha torta ao lado de um objeto**: a primeira letra digitada caía dentro do quadro do contorno; agora fica no parágrafo.
- **Arrastar um trecho**: solto numa área livre da folha, volta para o texto da nota (na mesma camada dos objetos, contornando-os); solto em cima de um objeto, fica por cima dele. Uma caixa que saiu do texto, arrastada de volta para a folha, volta para o texto. Sem linhas vazias nem pedaços deixados para trás.
- **Desfazer** volta exatamente uma ação também quando o texto contorna objetos.
- **Marca-texto**: as cores do painel da direita ("Destacar") também escolhem a cor do botão direito do mouse e ficam marcadas.
- **Barra de cima** centralizada sobre a página (com o menu da esquerda escondido ou não).
- **Graus de inclinação**: ao girar um objeto ou puxar a ponta de uma linha aparecem os graus; linhas grudam em 0°, 45°, 90°…; menu do objeto › Inclinação… para digitar os graus exatos.
- **Tracejado e pontilhado** com todos os traços do mesmo tamanho, terminando com um traço inteiro.
- **Ajustes**: Gemma 4 E2B e EmbeddingGemma 2, da Google.

### Novidades da 0.1.5
- **O texto contorna os objetos** (como no Word): ao lado de uma imagem, post-it ou forma as linhas começam depois dele; abaixo, voltam à margem. Cada objeto pode ficar "por cima do texto" (menu do objeto › O texto do documento contorna).
- **Clicar e digitar** usa o recuo só da primeira linha: a seta de baixo da régua fica na margem.
- **Arrastar o texto selecionado** leva o trecho para fora do parágrafo, como uma caixa por cima de tudo. **Tabelas**: clicar numa célula põe o cursor nela; arrastar de qualquer ponto move a tabela.
- **Agrupar** (Ctrl+G) e **Desagrupar** (Ctrl+Shift+G): o grupo se seleciona, move e muda de tamanho junto, com uma moldura de 8 alças.
- **Post-it**: texto colado que não cabe faz a letra diminuir até caber.
- **Régua**: ao arrastar um marcador, uma linha azul mostra até o pé da página onde o texto vai começar.
- Cursor: clicar numa página nova não leva mais para a página de cima; o que se insere (tabela, link, assinatura) entra no ponto clicado; desfazer mostra o lugar que se estava editando.
- Marca-texto: a cor escolhida (na barra ou no menu "Destacar") fica marcada e é a do arrastar com o botão direito.
- Erros ficam registrados em `%LOCALAPPDATA%\Color Software\Got It\logs\gotit.log`.

## O que tem

**Menu (à esquerda, como no iPad)**
- Novo documento, nova nota, nova Teia e nova pasta; os 9 documentos e notas e as 9 Teias mais recentes da pasta mostrada, com a prévia da primeira página, e “Todos os documentos e notas” / “Todas as Teias”.
- **Pastas por arrastar:** solte um documento sobre outro e nasce uma pasta com as duas (“Pasta N”, dá para dar nome na hora). Solte sobre uma pasta para mover; sobre “Voltar para…” para subir; sobre a Lixeira para apagar.
- **Busca** em todos os documentos e notas: acentos e maiúsculas não contam e o começo da palavra basta (“indeniz” acha “Indenização”). Entram texto, caixas, post-its, formas, tabelas, transcrições e legendas. Com a busca por significado ligada, aparece também “Por significado”.
- **Lixeira**: nada é apagado sozinho; restaurar, apagar para sempre ou esvaziar.
- Marca da Color Software no rodapé.

**O documento**
- Página A4 (ou outro tamanho, em cm), uma embaixo da outra, com as margens “Normal” do Word (2,5 cm em cima e embaixo, 3 cm nos lados). O texto passa sozinho para a página seguinte.
- **Barra de cima em duas linhas, com tudo à vista**: na 1ª, o que se faz com as palavras (desfazer, estilo, fonte e tamanho, A+ A−, negrito, itálico, sublinhado, tachado, cor do texto e marca-texto); na 2ª, o que se faz com o parágrafo (alinhamentos, listas com marcadores, numeradas e **de tarefas**, recuos, espaçamento, sobrescrito/subscrito, limpar formatação) e inserir/revisar (link, ligar a outra nota, tabela, localizar, revisar o texto, citação ABNT, assinatura, manter com o seguinte, régua). Em janela estreita, a barra quebra em mais linhas e os painéis laterais se recolhem sozinhos.
- Formatação como no Word: estilos (Título, Subtítulo, Título 1 e 2, Corpo, Citação), marca-texto em 5 cores, links (web, e-mail e **links entre documentos**), localizar e substituir. A barra mostra o que está ligado onde está o cursor. Títulos não ficam sozinhos no pé da página e mantêm o recuo do texto; Enter no fim de um título volta ao Corpo.
- **Régua** (como a do Word): recuo da primeira linha, recuo deslocado, recuo esquerdo e direito e paradas de tabulação, de 0,25 em 0,25 cm (com Alt, livre). A tecla Tab leva o texto até a parada.
- **Marca-texto com o botão direito** (como no Prumo): escolha a cor no marca-texto e arraste com o botão direito do mouse sobre o texto. Um clique direito sem arrastar abre o menu.
- **Lista de tarefas**: botão próprio ou escreva "[] " no começo da linha; clique na caixinha para marcar.
- **Tabelas** no texto ou soltas na página: linhas, colunas, linha de cabeçalho, cor da célula, borda; Tab passa de célula.
- **Objetos** que se arrastam, redimensionam e giram, com guias de alinhamento (estilo Canva): caixa de texto, formas (retângulo, elipse, losango, triângulo, linha, seta) com texto dentro e cores de contorno e preenchimento, **conexões** entre objetos que acompanham quando eles se mexem, **post-it** em 5 cores, **calendário** com o dia (dois cliques mudam a data), **stickers** (emoji ou imagem), imagens (alças como no Canva — os cantos aumentam sem deformar, as dos lados esticam à vontade; recortar, formato em elipse/losango/triângulo, remover o fundo de papel, legenda embaixo), **PDF** (abre num leitor) e **PDF para anotar** (cada página do PDF vira uma página da nota, para escrever por cima), **áudio** (gravar pelo microfone ou importar; toca no próprio bloco) e **vídeo**. Objetos novos entram no primeiro espaço livre; objeto arrastado fica por cima.
- **Tinta**: caneta com pressão (Windows Ink), marcador, lápis, borracha (o traço inteiro ou só a parte tocada) e laço para selecionar e mover. O mouse também desenha.
- **Formas perfeitas**: retângulo, elipse, losango, triângulo, linha e seta desenhados à mão viram formas editáveis; uma linha ligando duas formas vira conexão.
- **Página**: cabeçalho e rodapé (texto, imagem ou a primeira página de um PDF; o texto do documento fica entre eles; aviso quando um objeto invade), números de página (posição, formato, número inicial, tamanho), **papel** liso, caderno (o texto cai nas pautas), quadriculado ou xadrez, na nota toda, numa página ou em meia página.
- **Nota**: meia folha A4 amarela pautada, com margem vermelha, só para escrever.
- Painel de páginas com miniaturas, zoom (Ctrl + roda), desfazer e refazer de tudo (Ctrl+Z / Ctrl+Y), gravação automática.
- **Exportar como PDF** (texto continua texto), **Exportar como PDF com senha** (AES-256), **Exportar para o Prumo PDF** (o PDF abre no Prumo; sem ele instalado, abre a Microsoft Store) e **imprimir**. Duplicar o documento, mover para pasta, “Citado em…”.

**Teias**
- Página em paisagem com cartões dos documentos escolhidos (nome, data de criação e prévia). O documento não é copiado: dois cliques o abrem. Setas discretas mostram a ordem de criação; ligações próprias, post-its, formas e tinta como num documento.

**Inteligência no computador** (cada modelo é baixado uma vez, só quando você pede, e conferido pelo SHA-256)
- **Assistente** (Gemma 4 E2B, 2,6 GB — o mesmo modelo e o mesmo motor, LiteRT-LM, do Got It! para iPhone): resumir o documento (cerca de 1/5 dele, com as pendências no fim), perguntas para revisar (cobrindo o documento inteiro, com as respostas no fim, para você se testar), organizar a nota (título, pasta e pendências propostos para você aceitar) e perguntar às notas, com as fontes citadas. A resposta pode ser copiada ou inserida na nota. O balão fica sempre dentro da janela.
- **Revisar o texto**: o assistente devolve só as frases com erro, já corrigidas, e o app aponta o que mudou; os erros aparecem enquanto ele lê. Usa decodificação especulativa (MTP) e os núcleos físicos do processador: num texto de 3.500 caracteres, 38 s contra cerca de 4 min do jeito anterior (medido num computador de 2 núcleos).
- **Busca por significado** (EmbeddingGemma, 165 MB).
- **Transcrição de áudio** (Whisper small, 484 MB): num bloco próprio ao lado do áudio ou no texto do documento.
- **Escrita vira texto** e **equações escritas à mão resolvidas** (até o 2º grau), pelo reconhecimento de escrita do próprio Windows. Para português, instale o manuscrito em Configurações › Hora e idioma › Idioma e região › Português (Brasil) › Opções de idioma.

## Onde ficam os documentos

Em `%LOCALAPPDATA%\Color Software\Got It` (banco SQLite + mídias por SHA-256). Em **Ajustes** dá para abrir a pasta, fazer uma **cópia de segurança** completa numa pasta comum (pendrive, HD externo, OneDrive) e restaurar sem duplicar documentos.

## Diferenças em relação ao iPhone (adaptações do Windows)

- **Remover o fundo**: no iPhone, fotos usam o recorte de objeto da Apple (Vision). No Windows não há equivalente pronto; aqui o recurso funciona para desenhos e textos em papel ou quadro branco (o papel fica transparente), com prévia e sensibilidade.
- **Transcrição**: no iPhone é o SpeechAnalyzer da Apple; aqui é o Whisper, também no computador.
- **Escrita vira texto**: no iPhone é o Vision; aqui é o reconhecedor de escrita do Windows.
- **Texto em volta dos objetos**: os objetos ficam por cima do texto (no iPhone o texto contorna). O espaço livre para objetos novos considera o texto já escrito.
- **Apagar deslizando** vira: tecla Delete, botão direito › Apagar, ou arrastar o documento até a Lixeira.

## Para quem for mexer no código

```
app/                Python + Qt (PySide6)
  main.py           entrada (--demo, --screen, --shot, --self-test)
  window.py         janela principal; sidebar.py: menu, pastas, busca
  editor.py         editor da nota; editor_ui.py: barra, ferramentas, páginas
  canvas.py         páginas, texto paginado, papel, cabeçalho e rodapé; canvas_view.py: zoom, caneta
  items.py          objetos; ink.py: tinta e borracha; shapes.py: formas perfeitas
  textfmt.py        formatação; undo.py: desfazer único; store.py: SQLite, FTS5, pastas, Lixeira
  assistant.py      Gemma 4 E2B; semantic.py: EmbeddingGemma; speech.py: Whisper; models.py: downloads
  handwriting.py    Windows Ink; mathsolve.py: equações; cutout.py: remover o fundo
build/              PyInstaller, Inno Setup e build.ps1
tests/              pytest (rodam no Linux sem tela e no Windows do CI)
```

Formato das notas: JSON com os mesmos nomes de campos do Got It! para iPhone (`CanvasDocument`), com o texto principal em HTML do Qt.

Licença: AGPL-3.0 (arquivo LICENSE). Fontes Caveat, Patrick Hand, Kalam e Indie Flower: SIL Open Font License (assets/fonts).
