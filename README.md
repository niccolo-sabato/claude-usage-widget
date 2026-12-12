# Claude Usage Widget para Windows (fork em português)

> **Acompanhe em tempo real os limites de uso do Claude.ai, do Claude Code e do Antigravity CLI em um widget minúsculo que fica num espaço livre da barra de tarefas do Windows 11.** Gratuito, código aberto, sem telemetria.

[![Licença: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Windows](https://img.shields.io/badge/Windows-10%2F11-blue.svg)](https://github.com/marcosjmfilho/ia-usage-widget/releases/latest)
[![Última versão](https://img.shields.io/github/v/release/marcosjmfilho/ia-usage-widget)](https://github.com/marcosjmfilho/ia-usage-widget/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/marcosjmfilho/ia-usage-widget/total.svg)](https://github.com/marcosjmfilho/ia-usage-widget/releases)

Este repositório é um **fork** do [Claude Usage Widget](https://github.com/niccolo-sabato/claude-usage-widget), de Niccolò Sabato (licença MIT). Tudo o que o original faz continua aqui; o fork acrescenta a tradução para o português do Brasil, contas do Antigravity CLI, todas as contas na tela ao mesmo tempo, um layout em anéis e a leitura de um segundo login do Claude Code.

![O layout em anéis, com uma conta do Antigravity e uma do Claude](docs/images/rings.png)

![A faixa de anéis, em uma linha, para a barra de tarefas](docs/images/rings-strip.png)

## O que este fork acrescenta

- **Português (Brasil):** interface, instalador, guia da chave de sessão e extensão do navegador traduzidos
- **Contas do Antigravity CLI:** a cota do Google é lida pelo próprio `agy` (`agy usage --json`); nada é colado e o widget não guarda nenhuma credencial do Google
- **Todas as contas de uma vez:** a conta principal nas barras e cada uma das outras num bloco próprio, com o nome e as mesmas barras
- **Contas e barras:** um submenu para escolher quais contas ficam no widget e, em cada conta, quais indicadores aparecem
- **Layout em anéis:** um anel por limite, com o ícone do modelo, o percentual e o horário do reset; no modo essencial vira uma faixa de uma linha (cerca de 36 px) para a barra de tarefas
- **Segundo login do Claude Code:** uma pasta própria (por exemplo `~/.claude-trabalho`, usada por um comando como `claude-trabalho`) entra como conta; o login é só lido, nunca renovado nem alterado
- **Barras do mesmo tamanho** em todas as contas, e a janela não sai mais do monitor quando chegam mais contas
- **Atualizações do próprio fork:** o widget procura versões novas nas [releases deste repositório](https://github.com/marcosjmfilho/ia-usage-widget/releases)

Cada item está detalhado mais abaixo, em [Funcionalidades](#funcionalidades).

## Download

[**Baixar a última versão**](https://github.com/marcosjmfilho/ia-usage-widget/releases/latest) - instalador de um clique (~14 MB)

| | |
|---|---|
| **Plataforma** | Windows 10 (1809+) e Windows 11, x64 |
| **Espaço em disco** | ~50 MB |
| **Atualização automática** | Sim, pelo próprio widget, via GitHub Releases deste fork |
| **Telemetria** | Nenhuma |
| **Código** | 100 % aberto ([widget.pyw](src/widget.pyw)) |

> **O instalador não é assinado.** O Windows SmartScreen pode avisar na primeira execução: use **Mais informações → Executar assim mesmo**. Cada release traz o SHA-256 do instalador para conferência.

## Visão geral

Uma ferramenta leve de área de trabalho que mostra o **limite da sessão, o limite semanal e o limite por modelo** como barras (ou anéis) de progresso ao vivo, para você nunca ser cortado no meio de uma conversa. Ela foi **pensada para ficar num espaço livre da barra de tarefas do Windows 11**, no **modo essencial**: perfil baixo, nunca ultrapassa a tela, nunca atrapalha o trabalho. A posição escolhida é lembrada entre reinícios.

![O widget na barra de tarefas do Windows 11 com uma barra de sessão](docs/images/taskbar-single.png)

![O widget na barra de tarefas do Windows 11 com as barras de sessão e semanal](docs/images/taskbar-double.png)

*As capturas das barras são do projeto original, com a interface em inglês. O widget abre em inglês na primeira vez: para usar em português, abra o menu e escolha **General > Language > Português (Brasil)**.*

- **Fica na barra de tarefas** num modo essencial compacto, ou vira uma janela completa quando você quer o detalhe
- **Três indicadores ao vivo:** sessão (5h), semanal (7d) e o limite semanal por modelo, cada um com a contagem até o reset
- **Escolha o que aparece:** um, dois ou três indicadores, lado a lado ou empilhados, por conta
- **Várias contas e vários serviços:** Claude.ai, Claude Code e Antigravity CLI, todas na tela ou só as selecionadas
- **Troca do Claude Code entre contas** pelo widget, com cada login salvo renovado e conferido antes de entrar em uso
- **Cores do seu jeito:** uma cor fixa por barra (com seletor embutido) ou uma paleta dinâmica que acompanha o nível de uso
- **Notificações por faixa** quando o uso da sessão cruza 25 / 50 / 75 / 90 / 95 / 100 %
- **Iniciar com o Windows:** uma opção no menu (Geral)
- **Sempre no topo, nunca rouba o foco,** posição lembrada entre reinícios e atualizações
- **Quatro idiomas** (EN / IT / JA / PT-BR), **sem telemetria**

## Por que este widget

Se você usa o **Claude.ai** por horas todos os dias (quem programa com o Claude Code, escreve, pesquisa ou estuda), provavelmente já recebeu o temido *"You've reached your usage limit"* no pior momento possível. A Anthropic não mostra o uso em nenhum lugar enquanto você trabalha: é preciso ir até uma página de configurações.

Este widget deixa essa informação a um olhar de distância:

- **Barra da sessão (5 horas):** quanto da janela móvel de 5 horas já foi consumido
- **Barra semanal (7 dias):** quanto da cota semanal foi usado, somando todos os modelos
- **Barra por modelo (7 dias):** o limite semanal do modelo que o Claude.ai trata à parte; a barra leva o nome desse modelo
- **Contagem até o reset:** exatamente quando cada barra zera (`reset 22:10 (52min)`)

Cada barra tem a sua cor fixa, para distinguir de relance, e qualquer uma pode ser trocada no seletor de cores. Prefere uma cor que indique urgência? Ligue a paleta **dinâmica** e cada barra passa a ser colorida pelo nível de uso: azul quando baixo, âmbar no meio, vermelho quando alto.

## Feito para a barra de tarefas do Windows 11

É o que diferencia o widget. No **modo essencial** ele se reduz a uma faixa fina que cabe no trecho vazio da barra de tarefas, ao lado do relógio ou dos ícones fixados. O uso fica sempre à vista e nunca atrapalha.

- **Do tamanho de um espaço livre da barra de tarefas.** Mude para o modo essencial (clique direito na barra, ou duplo clique no ponto laranja do canto) e o widget encolhe para uma faixa baixa, que fica sobre a barra de tarefas sem invadir a área de trabalho. Arraste o ponto laranja para deixá-lo tão estreito quanto o espaço que você tem: uma barra chega a 150 px, três lado a lado a 315 px.
- **Não disputa espaço com as outras janelas.** O widget é uma ferramenta flutuante, fora da lista de botões da barra de tarefas e do Win+Tab: não rouba o foco e não entra no alt-tab. Usa `WS_EX_NOACTIVATE` do Win32, então clicar nele nunca tira a sua janela do primeiro plano.
- **Sempre no topo, inclusive sobre a barra de tarefas.** A condição de janela no topo é reafirmada continuamente, para ele nunca ficar atrás de outro aplicativo.
- **A posição é sempre salva.** Arraste uma vez para onde quiser (sobre a barra de tarefas, num segundo monitor, num canto) e ele fica lá entre reinícios, atualizações de dados e de versão.
- **Sobrevive a mudanças de monitor.** Se você desconectar um monitor ou reorganizar as telas, o widget continua visível em vez de sumir, e volta ao lugar quando o monitor original retorna.
- **Cresce para cima.** As barras e as contas extras aparecem **para cima**, nunca para baixo: a borda inferior fica ancorada exatamente onde você a colocou.

## Uma exibição compacta, do seu jeito

O modo essencial é flexível. Mostre só a barra da sessão, para ocupar o mínimo, ou ponha duas ou três barras **lado a lado numa única linha**.

![Modo essencial com as barras de sessão e semanal lado a lado](docs/images/essential-multibar.png)

- **Escolha as barras.** O menu **Barras a exibir** define quais aparecem (pelo menos uma fica sempre). As larguras se ajustam sozinhas e a janela alarga apenas o necessário, crescendo para a esquerda, para o botão do menu não sair do lugar.
- **Os pontos do canto dizem o que fazem.** Passe o mouse sobre o laranja e ele informa que arrastar redimensiona e que o duplo clique troca de modo; sobre o branco, se o clique abre a visão completa ou a fecha.
- **Rótulos de reset que encolhem com o widget.** Uma barra mostra `reset sáb 11:00 (2d 5h)` quando há espaço, reduz para `sáb 11:00 (2d 5h)` conforme você estreita, e mostra `11:00 (2d 5h)` sob cada barra da faixa lado a lado.
- **Ou decida o que essa linha carrega.** **Exibição > Abaixo das barras** liga e desliga, separadamente, o horário do reset e o tempo restante. Nada se perde: passar o mouse sobre uma barra mostra o reset por extenso e a conta a que os números pertencem.
- **Contagem regressiva, do seu jeito.** O tempo até a próxima leitura aparece como um ponto pulsante discreto (padrão) ou como número, em **Contagem regressiva > Numérica**. **Hora da sincronização na barra** mostra ou esconde o horário da última atualização.

### Até onde ele estreita

| Na tela | Largura mínima |
|---|---|
| Uma barra, só o tempo restante | 150 px |
| Duas barras, só o tempo restante | 242 px |
| Três barras, só o tempo restante | 315 px |

![Uma barra na largura mínima](docs/images/essential-time-left.png)

![Duas barras na largura mínima](docs/images/essential-time-left-2bars.png)

![Três barras na largura mínima](docs/images/essential-time-left-3bars.png)

Essas medidas valem com **Hora da sincronização na barra** desligada e **Abaixo das barras** só com o tempo restante. O padrão mostra mais e pede mais: 193 px para uma barra e 418 px para três.

## Uma visão completa quando você quer o detalhe

Quer uma janela de verdade? Dê um duplo clique no ponto laranja (ou escolha **Modo normal** no menu) e o widget vira uma janela padrão, com barra de título, rótulos e horários de reset. Ela empilha as mesmas barras que você selecionou.

![Modo normal com as barras empilhadas](docs/images/normal-expanded.png)

Volte ao modo essencial do mesmo jeito. O modo escolhido é lembrado.

## Configuração em menos de um minuto

Há três formas de conectar uma conta; a tela **Adicionar conta** começa perguntando qual delas.

**Com o Claude Code já instalado (nada para colar):**

1. **Instale** o `ClaudeUsage-Setup.exe` e abra o widget.
2. Em **Adicionar conta**, escolha **Login do Claude Code**. O widget lê o login que o Claude Code já mantém na máquina.

**Com a chave de sessão do navegador:**

1. **Instale** o `ClaudeUsage-Setup.exe` e abra o widget.
2. **Instale a extensão [Claude Session Key](https://chromewebstore.google.com/detail/claude-session-key/ppofmhjkjfinjpidlidepeonimpjmadj)** (Chrome / Edge / Brave / qualquer navegador Chromium). A extensão na loja é a do autor original.
3. Abra o Claude.ai, clique no ícone da extensão e em **Copiar**. No Chrome ela abre no painel lateral.
4. Cole a chave na tela de configuração do widget. Pronto.

> **Não quer instalar a extensão?** O guia embutido no widget mostra como pegar a chave de sessão manualmente, pelas configurações do navegador ou pelo DevTools.

**Com o Antigravity CLI:** em **Adicionar conta**, escolha **Login do Antigravity CLI**. Veja [Contas do Antigravity CLI](#contas-do-antigravity-cli).

## Funcionalidades

### Monitoramento ao vivo
- Três indicadores com horário de reset e contagem regressiva até a próxima leitura
- Atualização automática a cada 3 minutos por padrão, configurável de 10 segundos a 1 hora
- Atualização imediata quando um horário de reset é atingido
- **Notificações por faixa:** notificação nativa do Windows quando o uso da sessão cruza 25 / 50 / 75 / 90 / 95 / 100 %. Liga e desliga pelo menu
- **Progresso no ícone da barra de tarefas do Win11** (opcional): o preenchimento acompanha o uso da sessão e a cor vai do destaque (0-74 %) ao amarelo (75-89 %) e ao vermelho (90 % ou mais)

### Exibição
- **Modo essencial** para a barra de tarefas: compacto, sem barra de título, uma ou várias barras lado a lado
- **Modo normal** para a área de trabalho: barra de título completa e as barras selecionadas empilhadas
- **Layout em barras ou em anéis**, escolhido no menu
- **Cores das barras:** uma cor fixa por barra, escolhida num seletor (quatro predefinições e um círculo cromático), ou uma paleta dinâmica pelo nível de uso
- **Tema escuro ou claro:** o claro é uma paleta completa, não o escuro invertido. A escolha vale a partir do início do widget, e o menu traz um botão de reinício logo abaixo
- **Divisão semanal:** a barra de 7 dias pode ser dividida em 3 a 7 partes iguais, por exemplo uma para cada dia de trabalho. Desligada por padrão, em Exibição > Divisão semanal
- Visual nativo do Windows 11: cantos arredondados do DWM, fundo translúcido, botões suavizados
- Compatível com DPI: testado em 100 %, 125 %, 150 %, 175 % e 200 %

![O widget no tema claro](docs/images/normal-light.png)

### Layout em anéis

![O layout em anéis](docs/images/rings.png)

- **Menu → Layout em anéis** troca as barras por anéis: uma linha por conta, um anel por limite, desenhado em volta do ícone dos modelos que ele conta, com o percentual embaixo e depois a janela e o horário do reset (`5h · 14:04`). **Layout em barras** traz as barras de volta
- A cor do anel acompanha o uso: azul abaixo de 50 %, âmbar abaixo de 85 %, vermelho daí em diante
- Não há barra de título neste layout: uma linha fina no topo mantém o relógio, a atualização e o menu, e o widget é arrastado por qualquer ponto dela
- Cada linha fica sob o nome da sua conta: a principal na linha do topo, as outras acima dos seus anéis, onde um clique torna aquela conta a principal
- Passar o mouse sobre um anel diz de quem é a conta, qual é o limite e o reset por extenso. Uma conta que não pôde ser lida diz o motivo na sua linha
- O **modo essencial** (pelo menu, ou duplo clique no ponto do canto) dobra o layout em anéis numa linha só, para a barra de tarefas: todas as contas lado a lado, um anel pequeno por limite com o percentual ao lado e um traço entre as contas. Cerca de 36 px de altura, e da largura exata do conteúdo
- O modo acompanha a troca de layout: uma faixa de barras vira a faixa de anéis, e vice-versa

![A faixa de anéis](docs/images/rings-strip.png)

### Todas as contas de uma vez

- Com mais de uma conta na lista, o widget mostra todas: a conta principal nas barras, como sempre, e cada uma das outras num bloco abaixo, com o nome e as barras escolhidas para ela, desenhadas do mesmo tamanho, com o reset sob cada uma
- A barra de título passa a trazer o nome da conta principal (*Trabalho · Claude*), e um clique no nome de um bloco coloca aquela conta nas barras
- Todas as contas são lidas na mesma atualização, uma depois da outra; uma conta que não está nas barras é lida no máximo uma vez por minuto. A que não puder ser lida diz o motivo no próprio bloco, sem afetar as demais
- Os blocos aparecem no modo normal e na visão essencial expandida; a faixa essencial recolhida de barras mostra só a conta principal. No layout em anéis, a faixa mostra todas

### Contas e barras: escolher o que aparece

![O submenu Contas e barras](docs/images/accounts-and-bars.png)

Com mais de uma conta, o menu ganha a página **Contas e barras**:

- **Contas a exibir** escolhe quais contas ficam no widget. Uma conta retirada não é desenhada nem lida; a última em exibição sempre fica, e a conta principal, se retirada, passa as barras para a próxima
- **Barras a exibir** lista cada conta em exibição com os seus limites, pelos nomes que eles têm naquele serviço, e cada conta guarda a própria escolha: uma pode mostrar só a sessão enquanto outra mostra os três. Barras, blocos e anéis seguem essa escolha; pelo menos um indicador por conta sempre fica
- Uma conta que ainda não fez a própria escolha segue a do widget

Com uma única conta, **Barras a exibir** continua em **Exibição**, como no original.

### Contas
- **Salve vários logins** e alterne entre eles na hora
- Cada linha mostra o **nome, o e-mail, o plano e como aquela conta é lida**, ao lado de um avatar seu: iniciais, um texto de até três caracteres ou um de trinta ícones, sobre as cores que você escolher
- A janela de contas também informa **com qual conta o Claude Code está conectado naquela máquina**, que não é necessariamente a que o widget está mostrando
- **Uma página por conta:** abra com **Gerenciar** para ver o plano, a situação da assinatura, a organização e o uso extra, renomear, escolher a cor e administrar as credenciais
- **Resets de limite:** quando a Anthropic concede a uma conta um reset de limite, a página mostra quantos restam e até quando, e usa um depois de uma confirmação. Isso exige a chave de sessão da conta
- Adicionar uma conta que **já está na lista** atualiza a existente em vez de duplicar
- Um login que pertence a **mais de uma organização** (pessoal e de equipe, por exemplo) pode ser adicionado uma vez para cada

![A janela de contas](docs/images/accounts.png)

A página da conta, atrás de **Gerenciar**, e o seletor de avatar:

![A página da conta](docs/images/account-page.png)
![Escolhendo o avatar de uma conta](docs/images/account-avatar.png)

### Entrar com o Claude Code

- O widget pode ler o uso pelo **token OAuth que o Claude Code já mantém na máquina**, em vez de uma chave de sessão colada. Nada para copiar, e ele se renova a cada execução do CLI
- Funciona com o **Claude Code do terminal e da extensão do VS Code**, que compartilham o mesmo login. **Não** funciona com o aplicativo Claude Desktop, que guarda as credenciais em outro lugar
- Uma conta pode ter **as duas credenciais ao mesmo tempo**. O login é preferido porque se mantém sozinho; se o token expirou, o widget recorre à chave de sessão sem avisar. Também dá para fixar a conta em uma das duas
- O token pertence a quem entrou por último. O widget confere se ele é da conta que vai exibir, então trocar de conta no Claude Code nunca mostra os números de uma conta sob o nome de outra
- Tokens duram horas, não semanas. Quando um expira e não há chave de reserva, o widget pede para rodar `claude` uma vez
- **Troque o Claude Code de conta** pela lista de contas ou pela página de uma conta. O widget guarda um login salvo por conta e o recoloca na troca, que vale na hora, em todas as sessões abertas do Claude Code
- Antes de um login salvo entrar em uso, o widget o renova com a mesma requisição que o Claude Code usa: um login que o servidor não aceita mais é recusado com o motivo, em vez de ser gravado. **Verificar** confere sob demanda
- Os logins salvos ficam em `%USERPROFILE%\.claude-accounts\`, legíveis só pelo seu usuário do Windows. Antes de gravar o arquivo de credenciais do Claude Code, o widget guarda uma cópia dele
- **Por script**, com as mesmas regras: `"Claude Usage.exe" --cc list | save NOME | switch NOME [--force] | verify NOME | resolve NOME | sync | doctor`. `--quiet` responde em uma linha, `--out ARQUIVO` grava a resposta num arquivo (o widget não tem console). Códigos de saída: 0 feito, 2 recusado sem nada gravado, 3 parou antes de trocar o login, 4 gravado mas não lido de volta como esperado, 1 erro inesperado

### Um segundo login do Claude Code, em outra pasta

Há quem mantenha dois logins do Claude Code no mesmo computador, o segundo numa pasta própria: um comando como `claude-trabalho`, que define `CLAUDE_CONFIG_DIR` como `~/.claude-trabalho`. O widget lê esse login onde ele está.

- **Contas → Adicionar conta** oferece cada pasta `~/.claude-…` que contém um login (*Login do Claude Code em outra pasta*). Um clique a adiciona como conta, com o nome da pasta. Nada é colado e nada é pedido ao servidor para adicioná-la
- A conta é a pasta: o uso exibido é o de quem estiver conectado no Claude Code ali. Dois assentos de uma mesma equipe compartilham a organização e têm limites próprios; o que os distingue é a pasta
- O login é **lido, nunca renovado nem alterado**. Renová-lo de fora o invalidaria para o Claude Code que usa a pasta. Por isso ele pode ser lido por algumas horas depois da última execução do Claude Code com aquela pasta; depois disso a conta diz *o login expirou, rode o Claude Code com essa pasta uma vez*, e volta a ler assim que você rodar
- Se a pasta estiver conectada na mesma conta do login principal, o widget avisa antes de adicionar: mostraria o mesmo uso duas vezes

### Contas do Antigravity CLI

- Uma conta pode ser de um segundo serviço: o **Antigravity CLI do Google** (`agy`). **Contas → Adicionar conta → Login do Antigravity CLI** mostra a cota da conta em que esse CLI está conectado no computador; não há nada para colar
- O widget **pergunta ao próprio CLI**: roda `agy usage --json`, o comando que o Google oferece para isso, no máximo uma vez a cada cinco minutos, e desenha a resposta. O widget não guarda nenhuma credencial do Google e não envia nada ao Google por conta própria
- A primeira barra fica com a janela mais apertada da conta (a de **5 horas** quando o plano tem, senão a **semanal**), a segunda com a seguinte e a terceira com o mais usado dos outros limites, como *Claude and GPT models (5h)*. Cada barra leva o nome do que realmente mostra
- A cota pertence a quem entrou no `agy` por último. O widget lê esse endereço, e só o endereço, na entrada do CLI no Gerenciador de Credenciais do Windows (`gemini:antigravity`, nunca gravada); quando é outra conta do Google que não a da lista, ele avisa em vez de desenhar aqueles números sob o nome desta conta
- O CLI é chamado com a atualização automática dele desligada naquela chamada (`AGY_CLI_DISABLE_AUTO_UPDATE=true`): o atualizador abre um console próprio, que aparecia na tela como uma janela do Terminal por cerca de um segundo. O `agy` continua se atualizando normalmente quando você o usa
- Requer o Antigravity CLI instalado e conectado, numa versão que tenha `agy usage` (conferido com a 1.5.9 e a 1.5.29)
- `"Claude Usage.exe" --agy doctor [--out ARQUIVO]` confere o conector passo a passo (CLI, login, uso, barras) e não imprime nenhum endereço completo. A partir do código, `python scripts/test-agy-live.py --raw` também mostra a resposta do CLI

### Idiomas
- Quatro idiomas: **inglês, italiano, japonês e português do Brasil**
- O instalador escolhe sozinho o idioma do Windows. O widget abre em inglês na primeira vez; o idioma é trocado em **Geral > Idioma** (*General > Language*) e fica gravado

### Atualizações e manutenção
- Atualização a partir das [releases deste fork](https://github.com/marcosjmfilho/ia-usage-widget/releases) com um clique: o instalador novo é baixado, executado em silêncio, e o widget reabre sozinho
- Instância única: abrir o executável duas vezes só traz o widget em execução para a frente
- Resistente a falhas: registros em `%LOCALAPPDATA%\Claude Usage\widget.log`, `crash.log` separado e limitado a 256 KB, posição salva a cada atualização

### Privacidade
- Para uma conta do Claude, os seus dados vão **somente** à Anthropic: `claude.ai/api/organizations/*/usage` com a chave de sessão, o mesmo endereço que o próprio Claude.ai usa (e `.../reset_rate_limits` quando você usa um reset de limite), `api.anthropic.com` com o token do Claude Code e `platform.claude.com` para renovar um login salvo antes de uma troca ou em Verificar. A única outra requisição é a verificação de atualização no GitHub, que não leva credencial nem nada sobre você (`"update_check_enabled": false` a desliga)
- Para uma conta do Antigravity, o widget não envia nada por conta própria: ele roda o Antigravity CLI instalado no computador (`agy usage --json`), e esse CLI fala com o Google como faz sempre que você o usa
- Sem análise de uso, sem telemetria, sem serviços de terceiros
- A chave de sessão fica guardada localmente em `%LOCALAPPDATA%\Claude Usage\config.json`; os logins salvos do Claude Code, em `%USERPROFILE%\.claude-accounts\`. Os detalhes estão em [PRIVACY.md](PRIVACY.md) (em inglês)
- 100 % código aberto: cada linha pode ser auditada

## Controles

### Barra de título (modo normal)
| Elemento | Ação |
|---|---|
| Ícone do Claude + "Claude Usage" | Arrastar para mover |
| Hora atual | Relógio do sistema (HH:MM) |
| ↻ | Atualizar agora |
| ≡ | Menu de configurações |
| ✕ | Sair (salva a posição) |

### Pontos do canto e menu
| Controle | Gesto | Ação |
|---|---|---|
| Ponto branco (esquerda, modo essencial) | Clique | Expande a linha compacta na visão empilhada completa |
| Ponto laranja (direita) | Arrastar na horizontal | Redimensiona a largura |
| Ponto laranja (direita) | Duplo clique | Alterna entre modo essencial e normal |
| ☰ (modo essencial) | Clique | Abre o menu de configurações |
| Qualquer ponto | Passar o mouse | Uma dica diz o que o gesto faz |
| A linha sob uma barra, ou um anel | Passar o mouse | O reset por extenso e a conta a que os números pertencem |

### Menu de configurações

Abra com **≡**, com o botão **☰** ou com o clique direito na barra no modo essencial. As ações rápidas ficam no topo; depois vêm as categorias, que abrem num painel lateral.

- **Atualizar**, a troca **Modo normal / Modo essencial** e a troca **Layout em anéis / Layout em barras**
- **Exibição:** contagem regressiva como ponto ou número, a hora da sincronização, cores fixas ou dinâmicas, o tema escuro ou claro com o botão de reinício, o ícone na barra de tarefas, o que a linha **Abaixo das barras** carrega, a divisão semanal e, com uma única conta, as barras a exibir
- **Contas e barras** (com mais de uma conta): as contas a exibir e as barras de cada uma
- **Dados e alertas:** intervalo de atualização (10 a 3600 s) e notificações por faixa
- **Contas…:** abre a janela de contas (adicionar, alternar, renomear, remover, atualizar a chave de sessão)
- **Geral:** idioma, iniciar com o Windows, verificar atualizações, abrir o repositório no GitHub, abrir o `config.json`, rodar o autoteste de conexão
- **Sair**

## Configuração avançada

O widget administra a própria configuração em `%LOCALAPPDATA%\Claude Usage\config.json`. Quase ninguém precisa editá-la. Opções relevantes:

```jsonc
{
  "accounts": [ /* uma entrada por conta: nome, credenciais, cor e avatar;
                   "hidden": true tira a conta do widget, "bars" guarda as
                   barras escolhidas para ela e "cc_dir" a pasta de um
                   segundo login do Claude Code */ ],
  "active_account": "…",                 // id da conta principal
  "language": "pt-BR",                   // "en" | "it" | "ja" | "pt-BR"
  "theme": "dark",                       // "dark" | "light", aplicado ao iniciar
  "layout": "bars",                      // "bars" | "rings"
  "rings_strip": false,                  // layout em anéis na faixa de uma linha
  "refresh_ms": 180000,                  // intervalo da atualização automática
  "countdown_display": "dot",            // "dot" (ponto) | "full" (numérica)
  "show_sync_time": true,                // mostra a hora da última atualização
  "show_reset_time": true,               // o horário do reset na linha sob as barras
  "show_reset_left": true,               // o tempo restante nessa mesma linha
  "essential_bars": ["session"],         // barras a exibir quando a conta não tem escolha própria
  "bar_dynamic": false,                  // colorir pelo nível de uso em vez de uma cor por barra
  "bar_colors": {},                      // cores trocadas no seletor
  "weekly_split": 0,                     // 3-7: a barra semanal em partes iguais; 0 desliga
  "update_check_enabled": true,          // false: nunca consulta o GitHub
  "always_check_updates": false          // ignora o intervalo de 24h entre verificações
}
```

## Compilar a partir do código

Requisitos: Python 3.11+, [PyInstaller](https://pyinstaller.org/), [Inno Setup 6+](https://jrsoftware.org/isdl.php), [Pillow](https://python-pillow.org/). O curl já vem com o Windows 10/11.

```powershell
.\scripts\build.ps1
```

Resultado: `releases/ClaudeUsage-Setup.exe`. O script cuida do PyInstaller, copia o guia, roda o Inno Setup e compacta a extensão do Chrome.

O widget é um único arquivo Python (`src/widget.pyw`) com tkinter na interface, Pillow no desenho suavizado dos pontos, botões e anéis, e chamadas Win32 via ctypes para a integração com a barra de tarefas.

Verificações que acompanham o fork:

```powershell
python scripts\check-i18n.py          # os quatro idiomas têm as mesmas chaves
python scripts\test-agy-accounts.py   # conector do Antigravity, com respostas simuladas
python scripts\test-agy-widget.py     # o widget inteiro sobre contas simuladas
```

## Comportamentos conhecidos

- **Windows 10:** cantos retos (os cantos arredondados do DWM exigem o Windows 11)
- **Sessão expirada:** as chaves de sessão do Claude.ai costumam durar cerca de 30 dias, ou até você sair. O widget avisa com clareza quando isso acontece; atualize a chave em **≡ > Contas…**
- **TLS pelo curl:** o widget chama o `curl` encontrado no `PATH` em vez do `urllib` do Python, porque o Cloudflare à frente do claude.ai identifica o handshake TLS e bloqueia a pilha OpenSSL do Python. O Windows traz uma versão que usa o repositório de certificados do sistema

## Solução de problemas

### O widget não alcança o claude.ai

Abra **≡ > Geral > Autoteste de conexão**. Ele segue o caminho real de uma requisição: o curl e a sua biblioteca de TLS, a resolução de nomes, o handshake TLS com e sem a verificação de revogação do certificado, um proxy no caminho, o arquivo de configuração do curl e, por fim, o endereço de uso com a sua chave. A primeira linha que falha é a causa. **Copiar relatório** põe o resultado na área de transferência, pronto para colar numa issue; ele não contém chave de sessão, id de organização nem e-mail.

| O que o relatório mostra | O que significa |
|---|---|
| O handshake falha por causa da consulta de revogação bloqueada, e funciona sem ela | Uma VPN, um firewall ou um antivírus está bloqueando o endereço de revogação da autoridade certificadora (OCSP/CRL). O certificado é válido, e o widget repete as requisições sem essa consulta quando esbarra nisso. |
| O handshake falha dos dois jeitos, com `SEC_E_UNTRUSTED_ROOT` ou `unable to get local issuer certificate` | Algo está inspecionando o tráfego HTTPS e assinando de novo: um proxy corporativo ou um antivírus com varredura de HTTPS. O certificado raiz dele precisa ser confiável para o Windows. |
| Um aviso em `curl and TLS backend` | Um curl que não usa o repositório de certificados do Windows vem primeiro no `PATH` (MSYS2, conda ou uma ferramenta que traz o seu). |
| A API de uso informa que a chave foi rejeitada | A chave de sessão expirou. Renove em **≡ > Contas…**. |

### Uma conta do Antigravity não aparece ou mostra erro

Rode `"Claude Usage.exe" --agy doctor --out resultado.txt` e leia o arquivo: ele confere, em ordem, se o `agy` foi encontrado, se há login, se `agy usage` respondeu e quais barras saíram da resposta.

### Onde ficam os registros

`%LOCALAPPDATA%\Claude Usage\` guarda o `widget.log` (atividade recente, incluindo cada autoteste) e o `crash.log`, se o widget alguma vez não conseguir iniciar. Nenhum dos dois contém a sua chave de sessão.

## Contribuições

Problemas, sugestões e pull requests deste fork são bem-vindos nas [Issues do GitHub](https://github.com/marcosjmfilho/ia-usage-widget/issues). O que disser respeito ao widget original pode ir direto ao [projeto de origem](https://github.com/niccolo-sabato/claude-usage-widget).

## Aviso

O widget lê dados de uso em `claude.ai/api/organizations/{id}/usage`, o mesmo endereço interno que o Claude.ai usa para montar a página de uso no navegador. Esse endereço pode mudar sem aviso. O projeto não é afiliado à Anthropic nem ao Google, nem endossado por eles.

## Licença

Licença MIT © 2026 Niccolò Sabato, autor do [projeto original](https://github.com/niccolo-sabato/claude-usage-widget). As alterações deste fork são distribuídas sob a mesma licença. Veja [LICENSE](LICENSE).

---

**Palavras-chave:** widget de uso do Claude para Windows, barra de uso do Claude, monitor de limites do Claude.ai, limite de sessão do Claude, limite semanal do Claude, uso do Claude Code, cota do Antigravity CLI, widget para a barra de tarefas do Windows 11, Claude usage widget Windows.
