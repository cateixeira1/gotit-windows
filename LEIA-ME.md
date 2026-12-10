# Got It! para Windows

App de notas da Color Software para Windows 10 e 11, irmão do Got It! para iPhone e iPad: texto como no Word, objetos soltos na página, tinta com a pressão da caneta, todas as mídias, Teias e inteligência que roda no próprio computador. Nada das notas sai do computador.

## Instalar

1. Na página **Releases** deste repositório, baixe o **GotIt_Setup_x.y.z.exe** (“Got It! para Windows (última versão)”).
2. Dê dois cliques. Como o instalador não tem assinatura digital de empresa, o Windows pode mostrar “O Windows protegeu o computador”: clique em **Mais informações** e depois em **Executar assim mesmo**.
3. O instalador não pede senha de administrador (instala para a sua conta). Para atualizar, rode a versão nova por cima: as notas continuam.

O instalador é gerado no GitHub a cada mudança, num Windows de verdade, com os testes rodando antes. Para gerar no próprio computador, dê dois cliques em **GERAR_INSTALADOR.bat**.


### Novidades da 0.1.7
- **Documentos do Word (.docx)**: menu › **Abrir arquivo do Word… (Ctrl+O)**, arrastar o .docx para a janela ou, no Explorador, botão direito › **Abrir com › Got It!**. O arquivo vira uma nota, com fonte, tamanho, negrito, itálico, sublinhado, tachado, cores, marca-texto, alinhamento, recuos, espaçamentos, títulos, listas (com marcadores, numeradas e de tarefas ☐ ☑), tabelas (com células mescladas), imagens, links, tamanho da página, margens, cabeçalho, rodapé e número de página. Imagens soltas do Word viram imagens soltas na nota, no mesmo lugar.
- **Salvar no arquivo do Word (Ctrl+S)** grava a nota de volta no mesmo .docx. Na primeira vez, o Got It! guarda uma cópia do original (“nome (original).docx”, na mesma pasta) e avisa se o arquivo tinha algo que ele não traz.
- **Exportar como Word (.docx)…** (menu da nota) grava qualquer nota em .docx. Post-its, formas, caixas, imagens soltas e desenhos vão como imagens presas à página, no mesmo lugar.
- Ainda não vêm do Word (o Got It! avisa ao abrir): comentários, controle de alterações (aparecem já aceitas), equações (ficam como texto), caixas de texto e formas do Word (o texto delas fica no parágrafo), gráficos/SmartArt e objetos incorporados. Notas de rodapé vão para o fim, em “Notas”. Arquivos .doc antigos precisam ser salvos como .docx no Word antes.
- Títulos com tamanho próprio não crescem mais ao reabrir a nota.
- O Got It! abre uma janela só: abrir um .docx com ele já aberto leva o arquivo para a janela que está aberta.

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
- **O texto contorna os objetos** (como no Word): ao lado de uma imagem, post-it ou forma as linhas começam depois dele; abaixo, voltam à margem. Cada objeto pode ficar "por cima do texto" (menu do objeto › O texto da nota contorna).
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
- Nova nota, nova nota simples, nova Teia e nova pasta; as 9 notas e as 9 Teias mais recentes da pasta mostrada, com a prévia da primeira página, e “Todas as Notas” / “Todas as Teias”.
- **Pastas por arrastar:** solte uma nota sobre outra e nasce uma pasta com as duas (“Pasta N”, dá para dar nome na hora). Solte sobre uma pasta para mover; sobre “Voltar para…” para subir; sobre a Lixeira para apagar.
- **Busca** em todas as notas: acentos e maiúsculas não contam e o começo da palavra basta (“indeniz” acha “Indenização”). Entram texto, caixas, post-its, formas, tabelas, transcrições e legendas. Com a busca por significado ligada, aparece também “Por significado”.
- **Lixeira**: nada é apagado sozinho; restaurar, apagar para sempre ou esvaziar.
- Marca da Color Software no rodapé.

**A nota**
- Página A4 (ou outro tamanho, em cm), uma embaixo da outra, com as margens “Normal” do Word (2,5 cm em cima e embaixo, 3 cm nos lados). O texto passa sozinho para a página seguinte.
- **Barra de cima em duas linhas, com tudo à vista**: na 1ª, o que se faz com as palavras (desfazer, estilo, fonte e tamanho, A+ A−, negrito, itálico, sublinhado, tachado, cor do texto e marca-texto); na 2ª, o que se faz com o parágrafo (alinhamentos, listas com marcadores, numeradas e **de tarefas**, recuos, espaçamento, sobrescrito/subscrito, limpar formatação) e inserir/revisar (link, ligar a outra nota, tabela, localizar, revisar o texto, citação ABNT, assinatura, manter com o seguinte, régua). Em janela estreita, a barra quebra em mais linhas e os painéis laterais se recolhem sozinhos.
- Formatação como no Word: estilos (Título, Subtítulo, Título 1 e 2, Corpo, Citação), marca-texto em 5 cores, links (web, e-mail e **links entre notas**), localizar e substituir. A barra mostra o que está ligado onde está o cursor. Títulos não ficam sozinhos no pé da página e mantêm o recuo do texto; Enter no fim de um título volta ao Corpo.
- **Régua** (como a do Word): recuo da primeira linha, recuo deslocado, recuo esquerdo e direito e paradas de tabulação, de 0,25 em 0,25 cm (com Alt, livre). A tecla Tab leva o texto até a parada.
- **Marca-texto com o botão direito** (como no Prumo): escolha a cor no marca-texto e arraste com o botão direito do mouse sobre o texto. Um clique direito sem arrastar abre o menu.
- **Lista de tarefas**: botão próprio ou escreva "[] " no começo da linha; clique na caixinha para marcar.
- **Tabelas** no texto ou soltas na página: linhas, colunas, linha de cabeçalho, cor da célula, borda; Tab passa de célula.
- **Objetos** que se arrastam, redimensionam e giram, com guias de alinhamento (estilo Canva): caixa de texto, formas (retângulo, elipse, losango, triângulo, linha, seta) com texto dentro e cores de contorno e preenchimento, **conexões** entre objetos que acompanham quando eles se mexem, **post-it** em 5 cores, **calendário** com o dia (dois cliques mudam a data), **stickers** (emoji ou imagem), imagens (alças como no Canva — os cantos aumentam sem deformar, as dos lados esticam à vontade; recortar, formato em elipse/losango/triângulo, remover o fundo de papel, legenda embaixo), **PDF** (abre num leitor) e **PDF para anotar** (cada página do PDF vira uma página da nota, para escrever por cima), **áudio** (gravar pelo microfone ou importar; toca no próprio bloco) e **vídeo**. Objetos novos entram no primeiro espaço livre; objeto arrastado fica por cima.
- **Tinta**: caneta com pressão (Windows Ink), marcador, lápis, borracha (o traço inteiro ou só a parte tocada) e laço para selecionar e mover. O mouse também desenha.
- **Formas perfeitas**: retângulo, elipse, losango, triângulo, linha e seta desenhados à mão viram formas editáveis; uma linha ligando duas formas vira conexão.
- **Página**: cabeçalho e rodapé (texto, imagem ou a primeira página de um PDF; o texto da nota fica entre eles; aviso quando um objeto invade), números de página (posição, formato, número inicial, tamanho), **papel** liso, caderno (o texto cai nas pautas), quadriculado ou xadrez, na nota toda, numa página ou em meia página.
- **Nota simples**: meia folha A4 amarela pautada, com margem vermelha, só para escrever.
- Painel de páginas com miniaturas, zoom (Ctrl + roda), desfazer e refazer de tudo (Ctrl+Z / Ctrl+Y), gravação automática.
- **Exportar como PDF** (texto continua texto), **Exportar para o Prumo PDF** (o PDF abre no Prumo; sem ele instalado, abre a Microsoft Store) e **imprimir**. Duplicar a nota, mover para pasta, “Citada em…”.

**Teias**
- Página em paisagem com cartões das notas escolhidas (nome, data de criação e prévia). A nota não é copiada: dois cliques abrem a nota. Setas discretas mostram a ordem de criação; ligações próprias, post-its, formas e tinta como numa nota.

**Inteligência no computador** (cada modelo é baixado uma vez, só quando você pede, e conferido pelo SHA-256)
- **Assistente** (Gemma 4 E2B, 2,6 GB — o mesmo modelo e o mesmo motor, LiteRT-LM, do Got It! para iPhone): resumir a nota (cerca de 1/5 dela, com as pendências no fim), perguntas para revisar (cobrindo a nota inteira, com as respostas no fim, para você se testar), organizar a nota (título, pasta e pendências propostos para você aceitar) e perguntar às notas, com as fontes citadas. A resposta pode ser copiada ou inserida na nota. O balão fica sempre dentro da janela.
- **Revisar o texto**: o assistente devolve só as frases com erro, já corrigidas, e o app aponta o que mudou; os erros aparecem enquanto ele lê. Usa decodificação especulativa (MTP) e os núcleos físicos do processador: num texto de 3.500 caracteres, 38 s contra cerca de 4 min do jeito anterior (medido num computador de 2 núcleos).
- **Busca por significado** (EmbeddingGemma, 165 MB).
- **Transcrição de áudio** (Whisper small, 484 MB): num bloco próprio ao lado do áudio ou no texto da nota.
- **Escrita vira texto** e **equações escritas à mão resolvidas** (até o 2º grau), pelo reconhecimento de escrita do próprio Windows. Para português, instale o manuscrito em Configurações › Hora e idioma › Idioma e região › Português (Brasil) › Opções de idioma.

## Onde ficam as notas

Em `%LOCALAPPDATA%\Color Software\Got It` (banco SQLite + mídias por SHA-256). Em **Ajustes** dá para abrir a pasta, fazer uma **cópia de segurança** completa numa pasta comum (pendrive, HD externo, OneDrive) e restaurar sem duplicar notas.

## Diferenças em relação ao iPhone (adaptações do Windows)

- **Remover o fundo**: no iPhone, fotos usam o recorte de objeto da Apple (Vision). No Windows não há equivalente pronto; aqui o recurso funciona para desenhos e textos em papel ou quadro branco (o papel fica transparente), com prévia e sensibilidade.
- **Transcrição**: no iPhone é o SpeechAnalyzer da Apple; aqui é o Whisper, também no computador.
- **Escrita vira texto**: no iPhone é o Vision; aqui é o reconhecedor de escrita do Windows.
- **Texto em volta dos objetos**: os objetos ficam por cima do texto (no iPhone o texto contorna). O espaço livre para objetos novos considera o texto já escrito.
- **Apagar deslizando** vira: tecla Delete, botão direito › Apagar, ou arrastar a nota até a Lixeira.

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
