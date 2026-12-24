# Análise do MTG Commander Online (Beta 0.8.0) — dezembro de 2026

Análise feita lendo o código inteiro (backend, mesa de jogo, lobby, ferramentas de cartas e decks)
e testando o fluxo real em produção por script (login, lobby, partida, WebSocket).
Os itens de interface **não foram testados em navegador**: "confirmado" abaixo quer dizer
confirmado lendo o código. As referências de linha são da versão 0.8.0.

> **Atualização:** a interface foi refeita e a entrada por apelido deu lugar a perfis com foto. Veja `docs/VISUAL-E-PERFIS.md`. As descrições de tela abaixo são do app antes disso.

## 1. O que o app é hoje

Uma **mesa virtual manual** de Commander no navegador, para 2 a 6 jogadores, com:

- catálogo de ~110 mil impressões do Scryfall e ferramentas de apoio (assistente, ideias de
  comandante, arquétipos, analisador, base de mana, comparador);
- importação de deck por lista colada, com validação de Commander;
- lobby em tempo real e mesa com arrastar e soltar, tokens, marcadores, setas, vidência,
  cartas de duas faces, chat, emotes, dados e log.

Não existe motor de regras: o servidor não sabe o que as cartas fazem. Cada jogador move as
próprias cartas e o grupo aplica as regras, como numa mesa física.

## 2. Comparação com os jogos conhecidos

| | Regras automáticas | Commander 4 jogadores | Roda no navegador | Celular | Custo |
|---|---|---|---|---|---|
| MTG Arena | sim | não (só Brawl 1x1) | não | sim | grátis com coleção paga |
| Magic Online | sim | sim | não (Windows) | não | cartas pagas |
| XMage / Forge | sim | sim | não (Java) | Forge sim | grátis |
| Cockatrice | não (manual) | sim | não (programa) | não | grátis |
| untap.in | não (manual) | sim | sim | parcial | grátis |
| SpellTable | não (cartas físicas por webcam) | sim | sim | sim | grátis |
| **Este app** | não (manual) | sim | sim | não | grátis |

**Onde o app se encaixa:** na família Cockatrice / untap.in. Tentar virar um XMage (regras
para ~30 mil cartas diferentes) é trabalho de anos e não compensa. O caminho de maior retorno
é ser a mesa manual mais confortável para um grupo de amigos: nada para instalar, deck colado
em um minuto, e automação só do que é mecânico e sem ambiguidade (desvirar, comprar, contar
vida e dano de comandante, avisar de quem é a vez).

**O que os manuais já fazem e aqui falta:** digitar a vida, dano de comandante e veneno
visíveis a todos, marcadores de jogador sincronizados, espectadores, desfazer, anexar carta a
carta (auras e equipamentos), virar carta para baixo, clonar carta, revelar a mão a um
jogador, banco de tokens oficiais, replay da partida.

**O que o app já tem de diferencial:** ferramentas de construção de deck integradas, setas em
tempo real, auto-pagamento de mana (beta), temas, guia de palavras-chave, cartas de duas faces.

## 3. Jogabilidade: o que atrapalha uma partida de 4 jogadores

Em ordem de quanto incomoda no dia a dia:

1. **Terrenos básicos saem em bloco.** Ao iniciar a partida, todas as cópias de uma mesma carta
   recebem a mesma posição na biblioteca (`realtime/consumers.py:241-250`). Quem tem 10
   Florestas compra as 10 seguidas, até alguém embaralhar manualmente. Correção de poucas linhas.
2. **Vida só de 1 em 1** (`game.html:4005-4007`). Levar 7 de dano são 7 cliques e 7 reenvios do
   estado completo para todos.
3. **Dano de comandante e veneno não têm lugar na tela**, embora o servidor já guarde e envie
   os dois (`cmd_damage`, `poison_counters`). Os marcadores coloridos por jogador são só locais:
   os outros não veem.
4. **Começo de turno todo manual:** três vezes "próxima fase" até a Principal 1, mais a compra.
   Não há desvirar e comprar automáticos.
5. **Eliminação por engano e sem volta.** Vida ≤ 0 marca o jogador como morto e pode encerrar a
   partida (`consumers.py:799-805`). Apertar `D` com a biblioteca vazia também elimina
   (`consumers.py:950-955`). O botão "+" não revive.
6. **Atalhos destrutivos sem confirmação** (`game.html:7253-7285`): `S` embaralha (destrói uma
   vidência), `X` apaga as setas de todos. Como o código não checa Ctrl, um Ctrl+R ou Ctrl+S
   também dispara.
7. **Nada avisa "é a sua vez"**: sem som, sem destaque forte, sem notificação.
8. **Mão escondida por padrão** e sem duplo clique para jogar carta.
9. **Mesa dos oponentes pequena**, sem poder/resistência legível.
10. **Combate e pilha são só setas e chat.** Não há "respondo" nem passagem de prioridade.
11. **Mulligan** feito no navegador em ~15 mensagens, devolve ao topo em vez do fundo, e a
    contagem se perde com F5.
12. **Mensagens por `alert`/`prompt`/`confirm` nativos**, que interrompem a partida.
13. **Celular e tablet não funcionam:** não há nenhum tratamento de toque, e o arrastar do HTML5
    não funciona em toque.
14. **Reconexão desiste após 5 tentativas sem avisar** (`game.html:3319-3325`).

## 4. Defeitos confirmados na mesa

- **Cartas com apóstrofo não saem da biblioteca pelo visualizador** (`game.html:6966-6967`): o
  nome vai cru para dentro de um `onclick`. Afeta "Urza's Saga", "Sensei's Divining Top" e
  comandantes como "Atraxa, Praetors' Voice" (`:4347`).
- **Carta reanimada some para quem a moveu:** a lista de remoções pendentes não é limpa quando
  a carta ainda existe em outra zona (`game.html:3347-3351`, `:3805`).
- **Mudar a carta de fileira não aparece para os outros** até recarregarem (`:3836-3848`).
- **Preview de carta fica preso** em cartas adicionadas de forma incremental (`:3869-3909`).
- **Setas e pilhas visuais se perdem com F5**: o servidor só repassa, não guarda.
- **"Próxima fase" na Limpeza volta para Desvirar do mesmo turno** em vez de passar o turno
  (`consumers.py:866-872`).
- **Conexões duplicadas:** enviar ação com o socket ainda conectando abre outro sem fechar o
  primeiro (`game.html:3413-3419`), duplicando mensagens.
- **Esc não fecha** vários modais (auto-pay, token, configurações, biblioteca).

## 5. Segurança e trapaça

Aceitável para um grupo fechado de amigos; **não** para um site aberto ao público.

- **A mão de todos é enviada a todos.** O servidor monta um único estado, com as cartas da mão
  de cada jogador, e manda igual para a mesa inteira (`consumers.py:453-551`). Qualquer um vê a
  mão dos outros pelo console do navegador.
- **Dá para se passar por outro jogador:** o `player_id` vem da URL do WebSocket
  (`consumers.py:396-398`) e o servidor não confere dono da carta nem de quem é a vez.
- **Senha única, fixa no código e publicada no GitHub** (`accounts/views.py:12-13`). Depois dela,
  quem digitar um apelido existente assume aquele perfil e seus decks.
- **Injeção de script (XSS)** em chat, log, apelido e nome de token, tanto na mesa
  (`game.html:3434`, `:4472`, `:3994`, `:4168`) quanto no lobby (`lobby_detail.html:1031`, `:891`).
  Um token com nome malicioso executa código no navegador de todos.
- **O resultado dos dados vem do navegador** de quem rola (`game.html:7450`).
- Corrigido neste deploy: XSS público no catálogo (`?color=`), `DEBUG` ligado, chave secreta
  de desenvolvimento, cookies sem `Secure` e colisão de cookies com o site do CEIPARM.

## 6. Ferramentas de cartas e decks

**Faltas que mais pesam**

- **Não existe editar deck.** Trocar uma carta exige apagar e reimportar. O "Deck Builder" só
  sugere cartas, não adiciona nem salva.
- **Importador não entende os formatos exportados** por Moxfield, Archidekt e Arena
  (`1 Sol Ring (CMM) 410 *F*`), e casa nomes errados em silêncio pelo fallback "contém"
  (`decks/views.py:42`, `:156`, `:221`): um cabeçalho "Sideboard" pode virar uma carta qualquer.
- **Importação sem transação** (`decks/views.py:200-223`): duas linhas que resolvem para a mesma
  carta dão erro 500 e deixam um deck pela metade.
- **Sem banlist nem legalidade real.** O detalhe da carta mostra "legal em Commander" sempre
  (`cards/views.py:273-279`).
- **Validador rejeita comandantes válidos** (`engine/validators.py`): "Partner with", Background,
  Friends forever, Doctor's companion, veículos e espaçonaves lendários. O singleton compara
  maiúsculas (`30 forest` é acusado) e faltam exceções (Seven Dwarves, Nazgûl, Hare Apparent,
  Slime Against Humanity, Templar Knight).
- **Não dá para escolher a arte/impressão**; vale a primeira encontrada.
- **Tokens oficiais não são importados** do Scryfall; só os 12 pré-definidos e os personalizados.

**Defeitos**

- **Base de mana a partir de deck salvo não funciona:** a identidade é gravada como `"WUB"` e
  lida com `split(',')` (`decks/views.py:853`).
- **Filtros de poder e resistência comparam texto** (`cards/views.py:120-146`): "poder ≥ 10"
  devolve criaturas de poder 2 a 9.
- **Assistente, ideias de comandante e arquétipos só olham o começo do alfabeto:** cortam em
  3000, 200 e 500 cartas antes de pontuar (`cards/views.py:759`, `:1203`, `:2285`).
- **Filtro "no máximo essas cores"** percorre as 110 mil cartas em Python (`cards/views.py:86-92`)
  e pode travar o site por vários segundos.
- **Erro 500 com valor inválido** em CMC e em número de terrenos (`cards/views.py:115-118`,
  `decks/views.py:841`).

## 7. Estrutura e desempenho

- **A mesa é um único arquivo de 8.431 linhas** (`game.html`: ~2.500 de CSS, ~5.200 de JS, 241
  funções globais). É enviado inteiro a cada carregamento, sem cache. A carta do campo é
  montada em 4 lugares que já divergiram, o que origina os defeitos de preview e de escape.
- **Cada ação reenvia o estado completo** (todas as cartas de todas as zonas, com texto, mais 50
  linhas de log) para todos. No teste em produção, o estado inicial com 2 jogadores pesou 16 KB;
  ele cresce com o campo, o cemitério e o número de jogadores.
- **Buscas por nome varrem a tabela inteira** (`LIKE` no SQLite não usa o índice). Importar um
  deck de 100 cartas faz centenas de varreduras.
- **Processo único com fila de mensagens em memória:** suficiente para o grupo atual; reiniciar
  o serviço derruba as conexões (o estado da partida fica salvo no banco).
- **Sem testes automatizados.**

## 8. Roteiro sugerido

**Etapa 1 — correções rápidas** (feita em 23/12/2026; testada por protocolo e no Edge.
Além dos itens abaixo: dados sorteados no servidor, remetente do chat definido pelo servidor,
validação de zona, fileira, quantidade de tokens e cor do avatar.)

1. Embaralhar a biblioteca de verdade no início da partida.
2. Escapar todo texto de jogador (chat, apelido, token, log) e parar de montar `onclick` com
   nomes de carta.
3. Enviar a cada jogador só a própria mão; aos outros, apenas a quantidade.
4. Identificar o jogador pela sessão, não pela URL.
5. Confirmar `S`, `X` e a eliminação; ignorar atalhos com Ctrl; permitir reviver.
6. Limpeza → próximo turno; reconexão sem limite e com aviso.
7. Corrigir carta reanimada que some, fileira que não sincroniza e preview preso.

**Etapa 2 — conforto de jogo (cerca de 1 semana)**

1. Vida digitável e botões ±5; dano de comandante e veneno na tela (o servidor já tem os dados).
2. Opção de desvirar e comprar automaticamente no início do turno.
3. Aviso sonoro e visual de "sua vez"; mão aberta por padrão; duplo clique joga a carta.
4. Mulligan no servidor, em uma mensagem, pelo método London.
5. Avisos na própria tela em vez de `alert`; desfazer a última ação.
6. Marcadores de jogador sincronizados (energia, experiência, storm).

**Etapa 3 — completude**

1. Editar deck, importar formatos do Moxfield/Archidekt, banlist e legalidade do Scryfall.
2. Tokens oficiais, anexar carta a carta, carta virada para baixo, clonar.
3. Botões "respondo" e "passo", e declaração simples de atacantes.
4. Espectadores e replay a partir do log.
5. Toque (celular e tablet).
6. Conta por jogador, com senha própria.

**Etapa 4 — estrutura**

1. Separar `game.html` em arquivos JS/CSS estáticos, com uma única função de montar carta.
2. Enviar só o que mudou em vez do estado completo.
3. Testes para o consumer do jogo e para o validador.
4. Redis como fila de mensagens se o público crescer.

## 9. Situação do roteiro em 24/12/2026

**Etapa 2 — conforto de jogo: feita.** Vida digitável (perder, ganhar, definir) e botões de 5,
dano de comandante e veneno numa janela própria, desvirar automático no início do turno e compra
automática opcional (cada jogador liga ou desliga a sua), aviso de "sua vez" com som, mão aberta por padrão, duplo clique joga a carta,
mulligan London no servidor, janelas da própria mesa no lugar de `alert` e `confirm`, desfazer a
última ação e marcadores de jogador com nome (energia, experiência, storm e os que a mesa criar).

**Etapa 3 — completude: feita, menos o replay.**

- Decks: editor completo, importação nos formatos do Moxfield e do Archidekt (com dupla de
  comandantes e arte escolhida), banlist e legalidade conferidas, exportação que reimporta igual.
- Mesa: busca de fichas oficiais no Scryfall, anexar carta a carta, carta e ficha viradas para
  baixo, cópia de carta, "Respondo" e "Sem resposta", declaração simples de atacantes,
  espectadores (entram pelo endereço da partida, sem ver a mão de ninguém).
- Toque: mesa adaptada a celular e tablet (um jogador por vez no celular, painel da carta por
  toque, toque longo abre o menu, arrastar com o dedo).
- Conta por jogador: perfis com foto e PIN opcional (ver `docs/VISUAL-E-PERFIS.md`).
- Falta: replay a partir do log.

**Etapa 4 — estrutura: só os testes.** O consumer da partida e o validador de decks têm testes
(284 no total). Continuam por fazer: separar `game.html` em arquivos estáticos, enviar só o que
mudou em vez do estado completo e Redis como fila de mensagens.

**Fora do roteiro, feito no caminho:** identidade visual escura com amarelo como único destaque,
catálogo com impressão principal marcada (busca rápida), análises nas páginas de jogador,
partida e deck, encerrar partida à mão, reações com voz, setas e marcadores sincronizados,
reorganização da mesa quando alguém perde.

**Conferência:** além dos testes do Django, a mesa é conferida no navegador por roteiros
automáticos (dois a quatro jogadores, com queda e volta de conexão, e em tela de celular).
Aparelho de verdade e Safari do iPhone ainda não foram testados.
