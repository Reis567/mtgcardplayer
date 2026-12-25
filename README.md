<p align="center">
  <img src="static/img/brand/compartilhar.jpg" alt="New XMagé" width="640">
</p>

<p align="center">
  Mesa online de <strong>Magic: The Gathering</strong> para jogar Commander e draft com os amigos,<br>
  no computador ou no celular, sem instalar nada.
</p>

---

O New XMagé é um site que você hospeda para o seu grupo. Ele junta uma mesa ao vivo para até seis jogadores, bots, draft com torneio suíço, construtor de decks e ferramentas de análise, tudo em português.

A mesa é **manual**, como a de verdade: você move as cartas, e o app não obriga ninguém a seguir as regras. Por cima dela há assistentes opcionais que calculam mana, lembram gatilhos e fazem a conta do combate. Os assistentes de jogo só agem quando você confirma.

![Mesa com o painel de ataque aberto](docs/img/mesa.jpg)

## Índice

- [O que dá para fazer](#o-que-dá-para-fazer)
- [Como rodar](#como-rodar)
- [Configuração](#configuração)
- [Como o código está organizado](#como-o-código-está-organizado)
- [Comandos de manutenção](#comandos-de-manutenção)
- [Testes](#testes)
- [Publicar em um servidor](#publicar-em-um-servidor)
- [Limites conhecidos](#limites-conhecidos)
- [Fontes de dados e direitos](#fontes-de-dados-e-direitos)

## O que dá para fazer

### Jogar

- **Mesa ao vivo** de Commander: zonas, vida, dano de comandante, veneno, marcadores, fichas, fases, dados, conversa e reações.
- **Mão privada de verdade**: o servidor manda aos outros jogadores só a quantidade de cartas.
- **Queda de conexão**: a mesa reconecta sozinha e não repete a jogada.
- **Desfazer** a última jogada, mesmo se o servidor reiniciar no meio da partida.
- **Celular**: um jogador por vez na tela, com arrastar, toque duplo e toque longo.
- **Assistir** a uma partida sem ver nada privado.
- **Replay** jogada a jogada, com linha do tempo, e resumo ao fim da partida.

<p align="center"><img src="docs/img/celular.jpg" alt="A mesa no celular" width="300"></p>

### Assistentes de jogo

Cada um liga e desliga nas configurações da mesa.

| Assistente | O que faz |
|---|---|
| Auto-Pay | Sugere quais fontes virar para pagar uma mágica |
| Habilidades | Lista as habilidades que dá para ativar e mostra a prévia do custo e do efeito |
| Gatilhos | Lembra os gatilhos disparados por cada jogada |
| Marcadores | Ajuda a colocar marcadores e a proliferar |

### Jogar contra bots

Os bots montam a mesa com decks do grupo e jogam em quatro níveis.

| Nível | Como joga |
|---|---|
| Noob | Quase ao acaso, mas sempre faz alguma coisa no turno |
| Médio | Usa a mana na curva, joga o comandante e ataca quando a troca compensa |
| Bom | Avalia a mesa, guarda remoção para o que importa e considera as palavras-chave no combate |
| Hard | Escolhe a sequência do turno pensando no próximo e simula os combates |

Cada jogada aparece grande na tela, com o alvo ao lado. Você pode pausar, avançar passo a passo e rever tudo turno a turno. Os bots não leem a mão nem o grimório dos outros.

### Draft e torneio

![Escolha de cartas no draft](docs/img/draft.jpg)

- De 2 a 8 lugares, com bots nas vagas livres.
- Pacotes **por coleção**, **por ano**, **geral**, **tribal**, **só comuns** ou do **cubo do grupo**, feito com as cartas dos decks de vocês.
- Montagem do deck de 40 cartas com terrenos básicos grátis.
- **Torneio suíço** automático em seguida: partidas de um contra um com 20 de vida, classificação ao vivo e pódio.

![Criação de um draft](docs/img/draft-criar.jpg)

### Decks

- **Importar** listas do Moxfield, Archidekt, Arena, MTGO e Liga Magic, com aviso do que não foi encontrado.
- **Construtor** que parte do comandante e pergunta como você quer montar.
- **Médico do deck**: examina a lista, lê as partidas já jogadas e receita trocas com o motivo de cada uma.
- **Laboratório**: o deck joga dezenas de partidas sozinho contra os do grupo, com os bots no comando.
- **Teste de mão**, **base de mana**, **comparador** de cartas, sideboard, lista de talvez e escolha de arte.

### Descobrir cartas

- Catálogo com filtros por cor, tipo, custo, texto, força e coleção.
- Comandantes por estilo de jogo e por tribo, arquétipos, cartas parecidas e cartas que combinam.
- Combos: os mais jogados, os que o seu deck já tem e os que ficam completos com mais uma carta.
- Regras rápidas de Commander, com palavras-chave explicadas e a lista de banidas.

### O grupo

Perfis com foto, cor e senha opcional, histórico de partidas, ranking, comandantes mais jogados e recordes.

## Como rodar

Precisa de **Python 3.10 ou mais novo** (o projeto é desenvolvido no 3.12) e Git.

```bash
git clone https://github.com/Reis567/mtgcardplayer.git
cd mtgcardplayer

python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

python manage.py migrate
python manage.py import_cards   # baixa as cartas do Scryfall; pode passar de 30 minutos
python manage.py import_combos  # opcional: combos do Commander Spellbook

export MTG_ACCESS_CODE="um-codigo-seu"      # Windows (PowerShell): $env:MTG_ACCESS_CODE="um-codigo-seu"
python manage.py runserver
```

Abra `http://127.0.0.1:8000`, entre com o código que você definiu e crie o primeiro perfil.

Para o Laboratório e para as partidas entre bots do torneio, deixe o trabalhador rodando em **outro terminal**, com o ambiente virtual ativado:

```bash
python manage.py trabalhador
```

Sem ele o site funciona, mas as simulações ficam na fila e os confrontos entre bots do torneio acabam decididos por sorteio, com aviso na tela.

## Configuração

Tudo vem de variáveis de ambiente. Sem nenhuma, valem os padrões de desenvolvimento.

| Variável | Para que serve |
|---|---|
| `DJANGO_SECRET_KEY` | Chave secreta do Django. **Obrigatória em produção** |
| `MTG_ACCESS_CODE` | Código que o grupo digita para entrar. **Defina sempre o seu**: o padrão está visível no código |
| `DJANGO_DEBUG` | `0` em produção |
| `DJANGO_ALLOWED_HOSTS` | Endereços aceitos, separados por vírgula |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Origens HTTPS confiáveis, com a porta quando não for a 443 |
| `DJANGO_BEHIND_HTTPS_PROXY` | `1` quando houver um proxy HTTPS na frente |
| `DJANGO_DB_PATH` | Caminho do banco SQLite |
| `DJANGO_STATIC_ROOT` | Pasta dos arquivos estáticos publicados |
| `DJANGO_MEDIA_ROOT` | Pasta das fotos de perfil |
| `DJANGO_SESSION_COOKIE_NAME`, `DJANGO_CSRF_COOKIE_NAME` | Nomes próprios dos cookies, úteis quando outro site Django divide o domínio |
| `CARD_USAGE_ONLINE` | `0` para não consultar dados de uso das cartas na internet |

Nunca coloque o arquivo com esses valores no repositório.

## Como o código está organizado

Django renderiza as páginas, e Django Channels cuida do que é ao vivo por WebSocket. O front-end é HTML, CSS e JavaScript puros, sem etapa de build. O banco é SQLite.

| Pasta | Responsabilidade |
|---|---|
| `accounts` | Acesso por código, perfis e página do grupo |
| `cards` | Catálogo, busca, comandantes, sinergia e importação |
| `decks` | Decks, importação, construtor e ferramentas |
| `lobby` | Salas de espera e entrada na partida contra bots |
| `game` | Modelos da partida, tela da mesa, resumo e replay |
| `realtime` | WebSocket da mesa: valida e aplica cada ação, e a transmite |
| `engine/assist` | Assistentes de jogo |
| `engine/bot` | Bots: leitura das cartas, decisões, combate e simulação |
| `draft` | Pacotes, escolhas, relógio, bots do draft e montagem |
| `torneio` | Emparceiramento suíço, rodadas e classificação |
| `medico`, `laboratorio` | Análise de decks, simulações e fila de trabalho |
| `combos`, `ajuda` | Combos, guia, regras e novidades |

O caminho de uma jogada:

```
navegador --WebSocket--> realtime/consumers.py --> banco SQLite
                                  |
                                  +--> cada jogador recebe só o que pode ver
```

A camada de canais fica na memória, então o servidor da mesa roda em **um único processo**. As simulações pesadas ficam no trabalhador, à parte, para não atrasar a mesa.

## Comandos de manutenção

| Comando | O que faz |
|---|---|
| `import_cards` | Baixa ou atualiza as cartas e refaz os índices e o catálogo do draft |
| `import_combos` | Baixa ou atualiza os combos |
| `build_card_index` | Refaz os índices de comandantes e de sinergia |
| `build_draft_catalog` | Refaz o catálogo do draft |
| `warm_usage` | Guarda antes os dados de uso dos comandantes mais jogados |
| `revalidate_decks` | Confere todos os decks com as regras e as banidas atuais |
| `limpar_senha_perfil <slug>` | Tira a senha de um perfil |
| `bot_sim` | Roda partidas entre bots e confere o estado da mesa a cada passo |
| `trabalhador` | Executa a fila de simulações |

Todos rodam com `python manage.py <comando>` e aceitam `--help`.

## Testes

São quase 2 mil testes automáticos:

```bash
python manage.py test                 # tudo
python manage.py test engine.bot      # só os bots
python manage.py test draft torneio   # draft e torneio
```

Alguns testes medem tempo e podem falhar com a máquina muito carregada. Nesse caso, rode o teste sozinho antes de investigar.

## Publicar em um servidor

Um servidor pequeno atende um grupo de amigos. O desenho recomendado:

1. **Daphne** servindo `mtg_cards.asgi:application` em uma porta interna, em um processo só.
2. **nginx** na frente, com HTTPS, repassando o WebSocket (`/ws/`) e entregando os arquivos estáticos e as fotos.
3. **Trabalhador** como serviço separado. O modelo comentado, com limites de processador e memória, está em [`deploy/newxmage-trabalhador.service`](deploy/newxmage-trabalhador.service).

A cada atualização:

```bash
cp db.sqlite3 backup-antes-da-atualizacao.sqlite3
git pull --ff-only
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py check
# reinicie o serviço da mesa e o do trabalhador
```

O reinício derruba as conexões por alguns segundos. A mesa volta sozinha, mas prefira um horário sem partida.

## Limites conhecidos

- A mesa não valida as regras de Magic. Quem decide se a jogada vale é o grupo.
- Os bots não entendem todas as cartas por completo. O que eles não sabem resolver aparece como "A fazer", para você aplicar à mão.
- Os resultados do Laboratório dependem dos bots e valem menos para decks que eles jogam mal.
- SQLite e um processo único bastam para um grupo de amigos, não para um serviço aberto ao público.

## Fontes de dados e direitos

- Cartas e imagens: [Scryfall](https://scryfall.com).
- Combos: [Commander Spellbook](https://commanderspellbook.com).
- Uso das cartas em Commander: [EDHREC](https://edhrec.com).

Este é um projeto de fã, sem fins comerciais e sem ligação com esses serviços nem com o projeto [XMage](https://github.com/magefree/mage). Magic: The Gathering, os nomes, os textos e as artes das cartas pertencem à Wizards of the Coast, que não aprova nem patrocina este projeto.

O repositório ainda não tem licença de código aberto. Para reutilizar o código, fale antes com o autor.
