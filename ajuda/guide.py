"""PAGINAS: o conteudo do Guia do app (/ajuda/).

Tudo o que esta aqui foi tirado do codigo da mesa. Duas marcas no texto:

    [[Rotulo]]   texto que aparece ESCRITO ASSIM na tela (botao, item de menu, titulo).
                 ajuda/tests.py confere que cada um existe no codigo: se a mesa mudar o
                 rotulo, o teste avisa que o guia ficou velho.
    ((Tecla))    tecla ou combinacao de teclas.

O que muda com o codigo vem do proprio codigo na hora de montar a pagina: os quatro
assistentes (engine.assist.MODULES), os niveis e os limites do bot (engine.bot), o ritmo
dos bots (lobby.solo.SPEEDS), os prazos de guarda (game.history) e o que da para desfazer
(realtime.consumers.UNDOABLE). As teclas da mesa sao conferidas contra o `switch` de
teclado de game.html pelo mesmo teste.
"""

# Teclas do `switch (e.key.toLowerCase())` de game.html, na ordem em que o guia mostra.
# (tecla como esta no codigo, como aparece no guia, o que faz)
TABLE_KEYS = (
    ('d', 'D', 'Compra uma carta. Só na sua vez; fora dela a mesa avisa [[Não é a sua vez.]]'),
    ('n', 'N', 'Avança para a próxima fase. Só na sua vez; depois da Limpeza o turno passa.'),
    ('a', 'A', 'Abre o painel de ataque, na sua vez.'),
    ('p', 'P', 'Passa o turno. Se a vez é de outro jogador, a mesa pergunta antes de passar o turno dele.'),
    ('u', 'U', 'Desvira todas as suas permanentes, sem perguntar.'),
    ('s', 'S', 'Embaralha a sua biblioteca, depois de confirmar.'),
    ('l', 'L', 'Abre o menu da biblioteca (comprar, ver o topo, vidência, triturar, mulligan...).'),
    ('g', 'G', 'Abre o seu cemitério.'),
    ('e', 'E', 'Abre o seu exílio.'),
    ('f', 'F', 'Transforma as cartas de duas faces que estão selecionadas.'),
    ('c', 'C', 'Abre e fecha a lateral com o [[Registro]] e a [[Conversa]].'),
    ('q', 'Q', 'Abre a barra de reações.'),
    ('r', 'R', 'Abre a janela de dados e moeda.'),
    ('x', 'X', 'Apaga todas as setas da mesa, de todos os jogadores, depois de confirmar.'),
    ('h', 'H', 'Abre o guia rápido dentro da mesa.'),
    ('k', 'K', 'Abre o dicionário de palavras-chave dentro da mesa.'),
    ('escape', 'Esc', 'Fecha a janela aberta, cancela seta ou anexo em andamento e limpa a seleção. '
                      'Atenção: fechar a biblioteca aberta embaralha a biblioteca.'),
)
SPECTATOR_KEYS = ('escape', 'c', 'h', 'k')   # as unicas que valem para quem assiste


def keys(*rows):
    return {'kind': 'keys', 'rows': [{'key': key, 'text': text} for key, text in rows]}


def bullets(*rows):
    return {'kind': 'list', 'rows': list(rows)}


def terms(*rows):
    return {'kind': 'terms', 'rows': [{'term': term, 'text': text} for term, text in rows]}


def block(title, *parts, note=''):
    return {'title': title, 'parts': list(parts), 'note': note}


def static_sections():
    return [
        {
            'id': 'comecar', 'icon': 'sword', 'title': 'Começar uma partida',
            'intro': 'Do início até a primeira compra.',
            'blocks': [
                block('Abrir a mesa e chamar a turma', bullets(
                    'No início, em [[Commander]], dê um nome à mesa, escolha os lugares (de 2 a 6) e use [[Abrir mesa]]. '
                    'O botão só libera quando existe pelo menos um deck válido.',
                    'Dentro da sala, [[Copiar convite]] copia o link. Quem abre o link senta, se houver lugar.',
                    'Cada um escolhe o deck (qualquer deck válido do grupo, os seus primeiro) e marca [[Estou pronto]]. '
                    'Com o pronto marcado o deck fica travado.',
                    'Com pelo menos 2 jogadores e todos prontos, qualquer um pode usar [[Iniciar partida]].',
                    'Na página de um deck, [[Levar para a mesa]] abre uma sala nova com aquele deck já escolhido.',
                )),
                block('Combinar uma noite', bullets(
                    'Em [[Combinar uma noite]], marque dia e hora e mande o link. Cada um diz se vai e já deixa o deck.',
                    'A sala abre a partir de uma hora antes. Quem confirmou tem o lugar guardado; quem não chegar não segura '
                    'a mesa e fica fora da partida.',
                )),
                block('Pedir algo na carta do outro', bullets(
                    'Solte a sua carta em cima da dele. Nada muda até o dono aplicar.',
                    'Limpa-mesa: em [[Resolver]], cada jogador recebe as próprias cartas marcadas, ajusta e confirma.',
                    'Rhystic Study e parecidas perguntam se você paga: responda [[Paguei]] ou [[Pode]]. '
                    'O alto-falante riscado para de perguntar sobre aquela carta.',
                    'Resolver: instantânea e feitiço ficam marcados no campo; toque em [[Resolver]] e a carta vai para o lugar certo.',
                    'Hideaway (Mosswort Bridge, Fight Rigging): ao entrar, escolha a carta que fica escondida. Depois, no menu da carta, '
                    'use [[Ver a carta escondida]] ou jogue-a sem pagar; a mesa diz se a condição está cumprida.',
                    'Foi atacado? Escolha os bloqueadores, confira a conta e confirme. Se o texto de uma carta muda a conta, use [[Resolver à mão]].',
                    'Ver um campo grande: clique no nome do jogador. ((Esc)) volta.',
                )),
                block('Como a partida começa', bullets(
                    'Cada jogador começa com 40 de vida e 7 cartas na mão, na fase Principal 1 do turno 1. '
                    'A mesa sorteia quem joga primeiro.',
                    'Para decidir no dado, use [[Quem começa]] no menu da mesa: cada jogador rola um d20 e o maior começa; '
                    'empate rola de novo. Vale uma vez, no turno 1. Só quem abriu a mesa pode refazer o sorteio.',
                    'Mulligan: no menu da biblioteca (tecla ((L))), em Mulligan. Você compra 7 de novo e, ao ficar com a mão, '
                    'devolve ao fundo as cartas que deve. Com 3 ou mais jogadores o primeiro mulligan é grátis.',
                )),
                block('A mesa é manual', bullets(
                    'A mesa não aplica as regras de Magic por você: ela move cartas, conta vida e marcadores e registra tudo. '
                    'Quem resolve os efeitos são os jogadores, como na mesa de verdade.',
                    'A única coisa que tira um jogador da partida é a vida chegar a 0 (a mesa pergunta antes). '
                    '21 de dano de comandante e 10 de veneno geram só um aviso: quem decide é a mesa.',
                    'Comprar de biblioteca vazia não elimina ninguém: a mesa só recusa a compra.',
                )),
            ],
        },
        {
            'id': 'teclado', 'icon': 'keyboard', 'title': 'Atalhos de teclado',
            'intro': 'Valem na mesa, no computador. Não funcionam enquanto você digita num campo nem com Ctrl, Alt ou Cmd apertados '
                     '(esses continuam sendo do navegador).',
            'blocks': [
                block('Na mesa', {'kind': 'keys', 'rows': [{'key': shown, 'text': text} for _, shown, text in TABLE_KEYS]}),
                block('Outras teclas', keys(
                    ('Ctrl+Z', 'Desfaz a sua última jogada (no Mac, Cmd+Z). Veja “Desfazer” mais abaixo.'),
                    ('Enter', 'Nas perguntas da mesa, confirma. Na conversa, envia a mensagem. Na caixa de vida, aplica o valor.'),
                    ('Esc', 'Nas perguntas da mesa, cancela. Não fecha a janela de dano de comandante nem a de mulligan: use o botão delas.'),
                    ('Shift + clique', 'Seleciona várias cartas suas no campo. Nos botões de vida, Shift troca o passo de 1 para 5.'),
                ), note='Quem está assistindo só tem Esc, C, H e K.'),
            ],
        },
        {
            'id': 'mouse', 'icon': 'cursor-click', 'title': 'Mouse',
            'intro': 'O que cada clique faz no computador.',
            'blocks': [
                block('No campo', terms(
                    ('Clique', 'Seleciona ou tira da seleção a sua carta. Clicar no espaço vazio limpa a seleção.'),
                    ('Clique duplo', 'Vira ou desvira a carta. Numa carta selecionada, vale para a seleção inteira.'),
                    ('Clique direito', 'Abre o menu da carta (veja “Menu da carta”).'),
                    ('Arrastar a carta', 'Move para outra fileira, para o cemitério, o exílio, a zona de comando, a mão ou a biblioteca '
                                         '(a biblioteca pergunta: [[No topo da biblioteca]], [[No fundo da biblioteca]] ou [[Embaralhar na biblioteca]]). '
                                         'Soltar no campo de outro jogador passa o controle para ele.'),
                    ('Arrastar sobre outra carta sua', 'Empilha as duas.'),
                    ('Arrastar no espaço vazio', 'Seleciona em caixa. Arrastar uma carta selecionada leva todas.'),
                    ('Passar o mouse', 'Mostra a carta ampliada.'),
                )),
                block('Mão, pilhas e comandante', terms(
                    ('Mão', 'Clique abre a carta ampliada com as ações; clique duplo joga na fileira do tipo dela; arrastar muda a ordem.'),
                    ('Biblioteca, cemitério e exílio', 'Arrastar a partir da pilha leva a carta do topo. Clicar na biblioteca abre o menu dela.'),
                    ('Zona de comando', 'Clique abre a carta, clique duplo lança o comandante, clique direito abre o menu.'),
                )),
                block('Vida e marcadores', terms(
                    ('− e + da vida', 'Mudam 1 ponto; com Shift, 5. Clicar no número abre a caixa de vida, onde você digita o total (32) ou a diferença (-7, +3).'),
                    ('Marcador na carta', 'Clique soma 1, clique direito tira 1.'),
                    ('Linha de uma seta', 'Clique apaga a seta.'),
                )),
            ],
        },
        {
            'id': 'celular', 'icon': 'hand-tap', 'title': 'No celular',
            'intro': 'Em tela estreita a mesa mostra um jogador por vez e os comandos ficam no alto e num menu.',
            'blocks': [
                block('Gestos', terms(
                    ('Tocar na carta', 'Abre a folha de ações da carta, embaixo da tela.'),
                    ('Tocar duas vezes', 'No campo, vira ou desvira. Na mão e na zona de comando, joga a carta.'),
                    ('Segurar', 'Abre o mesmo menu do clique direito do computador, com o título [[Ações]].'),
                    ('Segurar e arrastar', 'Move a carta. Um rótulo diz onde ela vai cair. Parar em cima de uma carta sua empilha; '
                                           'parar em cima de um jogador abre a mesa dele.'),
                    ('Deslizar para o lado', 'Troca o jogador que está na tela. Tocar no nome dele na faixa de jogadores faz o mesmo.'),
                    ('Tocar na vida', 'Abre os botões −10, −5, −1, +1, +5, +10, [[Digitar o valor]] e [[Dano de comandante e veneno]].'),
                    ('Tocar na biblioteca', 'Abre o menu da biblioteca.'),
                )),
                block('Várias cartas de uma vez', bullets(
                    'Na folha de uma carta do campo, [[Várias]] liga a seleção: toque nas suas cartas para marcar ou desmarcar. '
                    'Arrastar uma delas leva todas.',
                    'Nas janelas de cemitério e exílio, marque [[Selecionar várias]].',
                )),
                block('Menu da mesa', bullets(
                    'O botão [[Menu da mesa]], no alto, reúne o que no computador fica em botões e teclas: comprar carta, desfazer, '
                    'desvirar tudo, criar ficha, dados, reações, registro e conversa, quem começa, guia, palavras-chave, '
                    'configurações, assistente de jogo, tela cheia, limpar setas, voltar às mesas e conceder.',
                    'Conceder e limpar as setas pedem um segundo toque: [[Toque de novo para confirmar]].',
                    'Vidência no toque: tocar na carta manda para o topo, tocar de novo manda para o fundo; ou arraste.',
                )),
            ],
        },
        {
            'id': 'menu-da-carta', 'icon': 'cards', 'title': 'Menu da carta',
            'intro': 'Clique direito no computador, segurar o dedo no celular. As entradas mudam conforme onde a carta está.',
            'blocks': [
                block('Carta sua no campo', bullets(
                    '[[Ver carta]], [[Virar]] ou [[Desvirar]], [[Transformar]] (duas faces).',
                    'Ler em português: abra a carta e toque em EN/PT. A escolha vale para todas as cartas neste aparelho. Se a impressão for antiga, aparece um aviso: vale o texto em inglês.',
                    'Atacar um jogador (criaturas e veículos) e [[Tirar do ataque]].',
                    '[[Esconder (virar para baixo)]] e [[Mostrar a face (virar para cima)]]: virada para baixo, só você vê qual é a carta.',
                    '[[Anexar a uma carta...]] para auras e equipamentos, e [[Anotar na carta...]] para um recado curto que todos veem.',
                    '[[Criar seta]] para apontar um alvo (carta ou avatar de um jogador). As setas somem quando o turno passa.',
                    '[[Enviar para Cemitério]], [[Exilar]], [[Devolver à Mão]], [[Devolver à Zona de Comando]] (comandante) e '
                    '[[Colocar na biblioteca]] (topo, fundo ou embaralhar).',
                    '[[Dar o controle para]] outro jogador.',
                    '[[Adicionar +1/+1]], [[Remover +1/+1]], [[Adicionar -1/-1]], [[Remover -1/-1]] e [[Adicionar Marcador]] (por cor).',
                    '[[Criar ficha de cópia]], [[Criar várias cópias...]] e, quando o texto da carta cita uma ficha, a entrada que cria essa ficha.',
                    'Com várias cartas selecionadas o menu vale para todas e ganha [[Marcadores]] e a opção de empilhar as selecionadas.',
                )),
                block('Carta na mão', bullets(
                    '[[Jogar no Campo]], [[Jogar (Auto-Pay)]] (abre o pagamento sugerido só para essa jogada) e [[Jogar virada para baixo]].',
                    '[[Descartar]], [[Exilar]], [[Revelar para todos]], [[Devolver ao topo]], [[Devolver ao fundo]] e [[Embaralhar na biblioteca]].',
                    '[[A mão toda]] abre as ações para a mão inteira: revelar para todos, descartar ao acaso, descartar tudo, exilar tudo, '
                    'embaralhar a mão na biblioteca.',
                )),
                block('Cemitério, exílio e comando', bullets(
                    'No cemitério: [[Devolver para Mão]], [[Reanimar (Campo)]], [[Exilar]], [[Topo do Deck]], [[Fundo do Deck]], [[Embaralhar no Deck]].',
                    'No exílio: [[Devolver para Mão]], [[Colocar no Campo]], [[Enviar Cemitério]] e as mesmas três opções de biblioteca.',
                    'Na zona de comando: [[Lançar Comandante]], [[Colocar na Mão]], [[Enviar para Cemitério]], [[Exilar]], [[Colocar na biblioteca]].',
                )),
                block('Menu da biblioteca', bullets(
                    '[[Comprar carta]] e [[Comprar cartas...]] (várias de uma vez).',
                    '[[Ver topo (1)]], [[Ver topo (3)]], [[Revelar o topo para todos]] e [[Passar o topo para o fundo]].',
                    '[[Vidência (Scry)...]]: você escolhe quantas cartas olhar e arrasta cada uma para o topo ou para o fundo.',
                    '[[Triturar 1 (mill)]] e [[Triturar várias (mill)...]].',
                    '[[Manifestar o topo (virada para baixo)]].',
                    '[[Ver toda biblioteca]] para buscar uma carta: clique nela e escolha para onde vai. Ao fechar, a biblioteca é embaralhada.',
                    '[[Embaralhar]] e o mulligan.',
                )),
            ],
        },
        {
            'id': 'zonas', 'icon': 'stack', 'title': 'Zonas e janelas',
            'intro': 'Onde fica cada coisa.',
            'blocks': [
                block('As suas zonas', bullets(
                    'O campo tem três fileiras: criaturas, outras permanentes (encantamentos, artefatos...) e terrenos. '
                    'A carta jogada cai na fileira do tipo dela; você pode arrastar para outra.',
                    'Na base ficam [[Biblioteca]], [[Cemitério]], [[Exílio]] e [[Comando]], além do botão da mão.',
                    'As janelas de cemitério, exílio e biblioteca têm busca por nome, tipo ou texto, ordenação e [[Agrupar por tipo]].',
                )),
                block('As zonas dos outros', bullets(
                    'Do oponente você vê o campo, e pode abrir o cemitério e o exílio. Biblioteca e mão aparecem só como número de cartas.',
                    'A mesa mostra quando alguém está olhando uma carta, procurando na própria biblioteca ou vendo o seu cemitério.',
                    'Jogador eliminado vira uma etiqueta recolhida; dá para abrir e ver o campo dele.',
                )),
            ],
        },
        {
            'id': 'marcadores', 'icon': 'heart', 'title': 'Vida, marcadores e dano de comandante',
            'intro': 'Tudo o que é número na mesa.',
            'blocks': [
                block('Vida', bullets(
                    'Qualquer jogador pode ajustar a vida de qualquer jogador (como numa mesa de verdade, alguém anota).',
                    'Toques seguidos no − e no + viram uma mudança só, mostrada em cima do número até valer.',
                    'O escudo ao lado da sua vida diz quanto dano os oponentes conseguem causar no próximo turno, contra as suas criaturas em pé. Toque para ver um por um.',
                    'A caixa de vida tem [[Perder]], [[Ganhar]] e [[Definir]], e botões de 1, 5 e 10.',
                    'Vida em 0 ou menos tira o jogador da partida, depois de uma confirmação. Subir a vida de novo traz o jogador de volta.',
                )),
                block('Dano de comandante e veneno', bullets(
                    'O botão [[Dano cmd]] abre a janela com o dano recebido de cada comandante (até 21) e o veneno (até 10).',
                    '[[Descontar também da vida]] vem ligado: o dano de comandante anotado também baixa a vida.',
                    'Ao chegar em 21 de um mesmo comandante ou em 10 de veneno a mesa avisa, mas não elimina ninguém sozinha.',
                    'A etiqueta de taxa do comandante conta quantas vezes ele já foi lançado da zona de comando (cada vez custa 2 a mais). '
                    'Com o Auto-Pay ligado, o imposto entra no custo sugerido.',
                )),
                block('Marcadores', bullets(
                    'Na carta: +1/+1, -1/-1 e marcadores coloridos, pelo menu da carta. Clicar no marcador soma 1; clique direito tira 1.',
                    'No jogador: cinco marcadores coloridos de uso livre, e os marcadores com nome [[Energia]], [[Experiência]], '
                    '[[Radiação]], [[Storm]] e [[Ingressos]], além de um de nome livre.',
                    'Monarca, iniciativa e dia e noite ficam na mesma janela do dano de comandante, em [[Títulos da mesa]] e [[Dia e noite]].',
                )),
                block('Alterar uma carta do campo', bullets(
                    'No menu da carta (ou na folha dela, no celular), [[Alterar]] junta tudo: poder, habilidades, marcadores, tipo e cópia.',
                    'Escolha em quem vale: só ela, as selecionadas ou todas as suas criaturas. E até quando: fim do turno, seu próximo turno, enquanto outra carta estiver no campo, ou sempre.',
                    'O que está valendo aparece no fim do painel. Cada efeito sai no X dele.',
                    'Marcador de atordoamento é gasto no lugar de desvirar. O de finalidade manda para o exílio em vez do cemitério. O de escudo pergunta antes.',
                    'Saga, planeswalker, batalha, Sala e Caso abrem numa aba própria. A Saga anda um capítulo no começo de cada turno seu e avisa quando é o último.',
                )),
                block('Combate entre pessoas', bullets(
                    'Quando alguém ataca você, abre o painel de bloqueio. Escolha quem bloqueia e confirme. Quem atacou vê a mesma conta e toca em [[Aplicar o combate]]. Até lá nada muda na mesa.',
                    'Mudou de ideia? [[Mudar bloqueios]]. Não quer a conta? [[Resolver à mão]]. Se quem atacou não responde, depois de 30 segundos aparece [[Aplicar sem esperar]].',
                    'Para obrigar a criatura de outro jogador a atacar, abra o menu dela e toque em [[Incitar (tem de atacar)]]. A marca some no seu próximo turno.',
                )),
                block('Exílio, turnos e o botão Mesa', bullets(
                    'Jogar do exílio: no menu da carta, abra [[Exílio e tempo]], escolha quem pode jogar e até quando. Ela aparece no alto da mesa de quem pode jogar, com o botão Jogar.',
                    'Turno extra: [[Mesa]], Turnos e etapas, escolha a pessoa e toque no mais. Ele vem logo depois do turno atual.',
                    'Votação: [[Mesa]], Votação. No voto secreto, os votos só aparecem quando a votação termina.',
                    'Maldição em jogador: no menu da carta, Prender em um jogador. O nome dela aparece junto da pessoa.',
                )),
                block('Fichas, dados e anotações', bullets(
                    '[[Criar Token...]] (clique direito num espaço vazio do seu campo) tem fichas prontas, como Treasure, Food e Clue, '
                    'busca das fichas oficiais pelo nome em inglês e ficha livre. Dá para criar várias e já viradas.',
                    'Ficha que sai do campo deixa de existir (menos quando vai para o exílio). Cópia de carta também deixa de existir ao sair do campo.',
                    '[[Rolar dados]] (tecla ((R))): d4, d6, d8, d10, d12, d20, d100 e [[Moeda]]. O resultado sai do servidor e todos veem.',
                )),
            ],
        },
        {
            'id': 'turno', 'icon': 'hourglass', 'title': 'Turno e fases',
            'intro': 'A barra de fases fica no alto da mesa.',
            'blocks': [
                block('Fases', bullets(
                    'A barra tem [[Início]] (desvirar, manutenção, compra), [[Principal 1]], [[Combate]] (início, atacantes, bloqueadores, '
                    'dano, fim), [[Principal 2]] e [[Final]] (etapa final, limpeza). Na sua vez, clique numa fase para ir direto a ela.',
                    '[[Próxima fase]] (tecla ((N))) avança uma etapa; [[Passar turno]] (tecla ((P))) entrega a vez.',
                    'Ao passar o turno, as permanentes de quem vai jogar desviram sozinhas e a reserva de mana esvazia. '
                    'A compra do turno é manual, a não ser que você ligue [[Compra automática]] nas configurações.',
                    'Declarar um ataque na sua vez leva a fase para Atacantes.',
                )),
                block('Fora da sua vez', bullets(
                    '[[Respondo]] e [[Sem resposta]] avisam a mesa se você quer responder a alguma coisa naquela fase. É só comunicação: nada é bloqueado.',
                    'Quando chega a sua vez aparece o aviso [[Sua vez]], com som (se ligado) e o título da aba muda.',
                    'Se quem está na vez perde a conexão por mais de um minuto, os outros ganham o botão para passar a vez dele.',
                    'O relógio mostra o tempo da partida, do turno e o total de cada jogador. Não há limite de tempo.',
                )),
            ],
        },
        {
            'id': 'pagar', 'icon': 'arrow-clockwise', 'title': 'Pagar mana',
            'intro': 'Dois jeitos de não virar terreno por terreno.',
            'blocks': [block('Como funciona', bullets(
                '[[Auto-Pay]]: ao jogar uma carta, a mesa mostra o que vai virar e você confirma. Já vem ligado; a etiqueta com o nome dele liga e desliga.',
                '[[Pagar]], perto dos seus terrenos: escolha a cor, se precisar, e toque no total. A mesa vira os terrenos certos. Dá para desfazer.',
            ))],
        },
        {
            'id': 'conversa', 'icon': 'chat-circle', 'title': 'Conversa, reações e conexão',
            'intro': 'A lateral da mesa e o que acontece quando a internet falha.',
            'blocks': [
                block('Registro e conversa', bullets(
                    'A lateral (tecla ((C))) tem o [[Registro]], com cada jogada da mesa, e a [[Conversa]].',
                    'A barra de reações (tecla ((Q))) manda uma reação pronta ou um recado curto que aparece na mesa de todos.',
                    'Nas configurações dá para silenciar as reações dos outros (a mesa mostra que você silenciou) e pedir para o aparelho ler as reações em voz alta.',
                )),
                block('Se a conexão cair', bullets(
                    'A mesa tenta reconectar sozinha e mostra uma faixa com [[Tentar agora]]. O seu lugar continua guardado.',
                    'Jogada enviada antes da queda e ainda sem resposta é reenviada quando a conexão volta. '
                    'Jogada tentada com a mesa fora do ar não é enviada: refaça depois de reconectar.',
                    'Para os outros, o seu nome aparece como sem conexão, com o tempo desde a queda.',
                )),
            ],
        },
        {
            'id': 'replay', 'icon': 'film-strip', 'title': 'Replay',
            'intro': 'Toda partida pode ser revista, turno a turno.',
            'blocks': [
                block('Como abrir e controlar', bullets(
                    'Abra por [[Ver o replay]] na tela de fim de jogo ou pelo botão de replay no resumo da partida.',
                    'Os controles tocam e pausam, andam uma jogada ou um turno para trás e para frente e vão ao começo ou ao fim. '
                    'A velocidade pode ser 1x, 2x ou 4x.',
                ), keys(
                    ('Espaço', 'Toca ou pausa.'),
                    ('← e →', 'Turno anterior e próximo turno. Com Shift, uma jogada por vez.'),
                    (', e .', 'Volta uma jogada e avança uma jogada.'),
                    ('Home e End', 'Começo e fim da partida.'),
                    ('F', 'Tela cheia.'),
                )),
                block('O que o replay mostra', bullets(
                    'Campo, cemitério, exílio, zona de comando, vida de cada jogador e as jogadas de cada turno.',
                    'Mão e biblioteca não aparecem (só a quantidade de cartas), e carta virada para baixo continua escondida.',
                    'Partidas antigas, de antes de a mesa ser gravada, mostram só a lista de jogadas.',
                )),
            ],
        },
        {
            'id': 'assistir', 'icon': 'eye', 'title': 'Assistir a uma partida',
            'intro': 'Quem não está sentado pode acompanhar.',
            'blocks': [
                block('Como entrar', bullets(
                    'No início, o bloco [[Partidas em andamento]] lista as partidas dos outros que tiveram jogada nas últimas 12 horas, com o botão [[Assistir]].',
                    'Abrir o link de uma partida em que você não está sentado também entra como espectador.',
                    'Partida contra a máquina não tem plateia: só quem joga nela entra.',
                )),
                block('O que o espectador vê e faz', bullets(
                    'Vê os campos, as vidas, os cemitérios, o registro e as setas. Mão, biblioteca e cartas viradas para baixo ficam escondidas.',
                    'Não joga nem escreve na conversa. O menu da carta só tem [[Ver carta]].',
                    'A mesa mostra para os jogadores quantas pessoas estão assistindo.',
                )),
            ],
        },
    ]


def dynamic_sections():
    """As secoes que dependem de texto que mora no codigo de outras frentes."""
    from draft.surprises import SURPRISES
    from draft.service import MAX_SEATS, MIN_DECK, MIN_SEATS, MISSES_TO_AUTO
    from engine import assist
    from engine.bot import LEVEL_NAMES, LEVEL_NOTES, LEVELS, LIMITS, MAX_BOTS
    from game.history import KEEP_HOURS, SOLO_KEEP_DAYS
    from lobby.solo import SPEEDS
    from realtime.consumers import UNDO_DEPTH, UNDOABLE
    from torneio.service import ABSENCE_SECONDS, BETWEEN_SECONDS

    modules = [module for module in assist.MODULES if module.get('available')]
    assistants = {
        'id': 'assistentes', 'icon': 'magic-wand', 'title': 'Os assistentes de jogo',
        'intro': 'Ajuda opcional, só para você: o assistente sugere e você confirma. Começam desligados, menos '
                 'Habilidades e Gatilhos nas partidas contra bots, e a escolha fica no seu perfil, então vale em qualquer aparelho.',
        'blocks': [
            block('Como ligar cada um', bullets(
                'Na mesa, abra as configurações (a engrenagem; no celular, [[Menu da mesa]] e depois [[Configurações]]). '
                'A primeira seção é [[Assistente de Jogo]], com uma chave para cada assistente.',
                'Cada jogador liga os seus. Quem assiste não tem assistentes.',
                'Na sua área da mesa fica também a etiqueta do Auto-Pay: um clique nela liga ou desliga, sem abrir as configurações.',
            )),
        ] + [
            block('%s · %s' % (module['name'], module['title']), terms(*(
                [('O que faz', module['description'])]
                + ([('O que cobre', module['covers'])] if module.get('covers') else [])
                + ([('O que não faz', module['limits'])] if module.get('limits') else [])
            )))
            for module in modules
        ] + [
            block('No dia a dia', bullets(
                'Auto-Pay: ao jogar da mão ou da zona de comando uma carta que não é terreno, abre o pagamento sugerido com '
                '[[Confirmar pagamento]], [[Alterar pagamento]], [[Pagar à mão]] e [[Cancelar]]. Jogar várias cartas de uma vez não abre o painel.',
                'Habilidades: o menu das suas cartas no campo ganha [[Ativar habilidade...]]. Você confere a prévia e usa [[Confirmar e ativar]].',
                'Gatilhos: um sino na sua área junta os lembretes. Em cada um você escolhe [[Feito]] ou [[Ignorar]]; '
                'efeito simples ganha o botão de aplicar. Só você vê a lista.',
                'Contra bots: quando um efeito seu dispara, um aviso na sua área traz [[Resolver]] e [[Depois]]. No menu de qualquer carta sua, '
                '[[Resolver efeito]] abre cada habilidade, e [[Aplicar no bot]] deixa você escolher o que fazer (exilar, destruir, tomar, triturar...) e em quem.',
                'Marcadores: as sugestões aparecem na mesma lista do sino e em [[Marcadores sugeridos...]] no menu da carta. '
                '[[Proliferar...]] abre a escolha do que ganha mais um marcador.',
            )),
        ],
    }

    undo = {
        'id': 'desfazer', 'icon': 'arrow-counter-clockwise', 'title': 'Desfazer',
        'intro': 'Voltar a última jogada, sem mexer na dos outros.',
        'blocks': [
            block('Como funciona', bullets(
                'Use o botão de desfazer da mesa ou ((Ctrl+Z)). No celular, [[Desfazer]] fica no menu da mesa.',
                'Só dá para desfazer quando a última jogada da mesa foi sua. Se outro jogador já jogou depois, a mesa recusa: '
                '[[A última jogada da mesa não foi sua.]]',
                'A mesa guarda as últimas %d jogadas. Jogadas iguais em sequência (virar dez terrenos) voltam de uma vez.' % UNDO_DEPTH,
                'Não dá para voltar para antes de um embaralhamento, de uma vidência confirmada, de um descarte ao acaso, '
                'do sorteio de quem começa, de um mulligan, de conceder ou de encerrar a partida.',
                'Contra a máquina, desfazer um combate também volta o que os bots jogaram depois dele.',
            )),
            block('O que dá para desfazer', {'kind': 'chips', 'rows': sorted(set(UNDOABLE.values()))}),
        ],
    }

    solo = {
        'id': 'contra-a-maquina', 'icon': 'robot', 'title': 'Partida contra a máquina',
        'intro': 'Para testar um deck sozinho. Não entra no histórico nem nas estatísticas, e só você vê a partida.',
        'blocks': [
            block('Como começar', bullets(
                'No início, [[Jogar contra a máquina]]; ou, na página de um deck válido, o botão de mesmo nome.',
                'Escolha o seu deck e de 1 a %d bots. Cada bot tem um nível e joga com um deck escolhido por você ou sorteado.' % MAX_BOTS,
                'Ritmo dos bots: ' + '; '.join('%s (%s)' % (name, note.rstrip('.').lower()) for _, name, note in SPEEDS) + '.',
            )),
            block('Os níveis', terms(*[(LEVEL_NAMES[level], LEVEL_NOTES[level]) for level in LEVELS])),
            block('Na mesa', bullets(
                'No começo, um cartão oferece [[Mulligan]] e [[Ficar com a mão e começar]]; os bots esperam você.',
                'Os controles dos bots ficam na mesa: [[Pausar]] e [[Continuar]], [[Forçar a passar]] (se um bot travar) e o painel [[Bots]], '
                'com o nível de cada um, as últimas jogadas e o texto de carta que o bot não aplicou, para você conferir.',
                'Quando um bot conjura, a mesa pergunta se resolve: [[Resolve]], [[Vou responder]] (jogue a sua carta e depois [[Pronto, pode seguir]]) ou [[Foi anulada]]. '
                'Em [[Quando perguntar]] você escolhe entre toda mágica, só quando puder responder ou nunca. Com mais gente na mesa, quem não responde em 30 segundos deixa passar.',
                'Para jogar com amigos e bots, abra uma mesa e use [[Pôr um bot]] nos lugares vagos. Essas partidas não entram nas estatísticas.',
                'Quando um bot ataca você, abre o painel de bloqueio: escolha os bloqueadores e confirme, ou use o botão de não bloquear. '
                'O lápis ajusta poder e resistência quando há bônus que o bot não vê.',
                'Para atacar, use [[Atacar]] na sua vez: no topo da mesa, ao lado de [[Passar turno]], ou no botão amarelo do celular. O número diz quantas criaturas podem. '
                'Marque as criaturas no painel ou direto na mesa e toque no jogador que vai apanhar. Entrar na etapa dos atacantes também abre o painel. A mesa aplica a vida, o dano de comandante '
                'e as criaturas mortas do bot; as suas criaturas mortas você move.',
                'Conceder com um bot vivo dá a vitória a ele; com dois ou mais, a partida é encerrada sem vencedor.',
                'No fim, [[Jogar de novo]] repete a partida com o mesmo deck e os mesmos bots, e [[Trocar oponentes]] volta para a escolha.',
                'A partida encerrada fica guardada por %d dias (resumo e replay) e depois é apagada. '
                'Para voltar a uma partida aberta, use [[Continuar]] no alto do início.' % SOLO_KEEP_DAYS,
            )),
            block('Testar o deck sem jogar', bullets(
                'No menu [[Decks]], em Laboratório. Os bots jogam as partidas e a página conta o resultado.',
                'Em que turno isso sai: escolha até quatro cartas e veja a chance de ter todas na mão a cada turno, já com os tutores do deck.',
                'Contra os decks de loja: o deck enfrenta até 12 Commander oficiais, para ver em que nível ele está.',
                '[[Comparar decks]]: até quatro de uma vez. Quando um deck seu é cópia de outro, a página dele mostra as outras versões e o botão que já leva todas para o teste.',
                'O teste para sozinho quando já dá para concluir, ou quando as partidas que faltam dificilmente dariam uma conclusão. Marque [[Jogar todas]] para ir até o fim.',
                'O placar mostra o normal da mesa: com quatro jogadores, um deck na média ganha 1 em 4. Os bots Bom e Hard fecham os combos conhecidos do deck.',
            )),
            block('Rodadas de melhoria', bullets(
                'Sem saber por onde começar, use [[Descobrir o que melhora este deck]], na aba Testar: três versões do deck, uma para cada lado, jogam as mesmas mesas que a lista de agora.',
                'Em Melhorar o deck, cada [[Gerar cópia]] cria uma rodada. Abra a cópia e melhore de novo: as trocas novas não desfazem as anteriores.',
                'O quadro de rodadas mostra o original e as cópias. Marque de 2 a 4 e toque em [[Testar juntas]]: cada lista joga as mesmas mesas contra o grupo, ou todas sentam na mesma mesa.',
            )),
            block('Versões do deck', bullets(
                'Na página do deck, em [[Versões]]. A lista de antes de cada edição fica guardada sozinha, e dá para guardar a de agora com um nome.',
                'Dá para ver o que mudou, voltar a uma lista antiga ou pôr as duas para jogar e comparar.',
            )),
            block('Criar cartas', bullets(
                'No menu [[Decks]], em Criar cartas. Comece do zero ou de uma carta que existe e mude nome, custo, tipo, texto e arte.',
                '[[Guardar e testar]] abre a mesa de treino com a carta na sua mão e os terrenos para jogar. Lá também dá para embaralhar a carta no deck.',
                'A carta criada só existe na mesa de treino. Ela não aparece nas buscas nem pode entrar num deck.',
                'Todo o grupo vê e testa as cartas criadas; só quem criou edita ou apaga.',
            )),
            block('Mesa de treino', bullets(
                'No menu [[Decks]], em Mesa de treino. Aceita qualquer deck, até um que ainda não está completo.',
                'Contra o [[Boneco]] ninguém reage: ele só recebe os ataques. Contra [[Um bot]] o jogo é de verdade.',
                'Em De uma situação você escolhe o que já está na mão, no campo, no cemitério e no topo do deck, dos dois lados. '
                'Vale carta que não está no deck, para testar antes de pôr.',
                'Na mesa, o botão [[Treino]] recomeça a partida, volta ao começo de qualquer turno seu e guarda a mesa como está, para jogar de novo outro dia.',
            )),
            block('O que o bot ainda não faz', bullets(*LIMITS)),
        ],
    }

    keep = {
        'id': 'teste-e-historico', 'icon': 'flask', 'title': 'Partida de teste, encerrar e apagar',
        'intro': 'O que fica e o que não fica guardado.',
        'blocks': [
            block('Partida de teste', bullets(
                'Ao abrir a mesa, ligue [[Partida de teste]]. Ela não entra no histórico nem nas estatísticas e é apagada %d horas depois de encerrada.' % KEEP_HOURS,
                'Dentro da sala, qualquer jogador sentado pode ligar ou desligar o teste até a partida começar. Na mesa aparece a etiqueta [[Teste]].',
            )),
            block('Encerrar, apagar e tirar do histórico', terms(
                ('Encerrar partida', 'Termina a partida para todos, sem vencedor. Ela continua no histórico e não dá para reabrir. '
                                     'Fica nas configurações da mesa, no início e no perfil.'),
                ('Apagar partida', 'Fica no início, em cada partida em andamento, e só para quem está sentado nela. Partida de teste, contra a máquina '
                                   'ou sem mais ninguém sentado some de vez na hora. Partida normal com outras pessoas é encerrada e sai do histórico de todos, '
                                   'e quem jogou tem %d horas para devolvê-la pelo perfil; depois é apagada.' % KEEP_HOURS),
                ('Tirar do histórico', 'No resumo de uma partida encerrada, para quem jogou nela. A partida sai do histórico e das estatísticas de todos, '
                                       'e por %d horas dá para devolver com [[Devolver ao histórico]]. Depois é apagada, com o replay.' % KEEP_HOURS),
            )),
        ],
    }

    settings = {
        'id': 'configuracoes', 'icon': 'gear', 'title': 'Configurações da mesa',
        'intro': 'A engrenagem da mesa. No celular, pelo menu da mesa.',
        'blocks': [
            block('O que tem lá', terms(
                ('Assistente de Jogo', 'As chaves dos assistentes (%s).' % ', '.join(module['name'] for module in modules)),
                ('Mesa e cartas', '[[Avisar antes de passar o turno]] lembra do terreno que ficou na mão e de quem consegue te matar na volta; '
                 '[[Compra automática]] compra a carta do turno quando a vez chega em você; [[Desvirar tudo]] desvira as suas permanentes na hora.'),
                ('Som e reações', '[[Tremer quando me atacam]] e [[Animação de ataque]] ligam e desligam o tremor e a carta que voa. [[Som da sua vez]] (vale só naquele aparelho), [[Silenciar reações dos outros]] e [[Ler reações em voz alta]].'),
                ('Partida', '[[Encerrar a partida]] termina para a mesa inteira, sem vencedor, depois de confirmar.'),
                ('Atalhos do teclado', 'A lista das teclas, para consulta rápida (no computador).'),
            ), note='Quem assiste só vê a parte de som e reações.'),
        ],
    }
    draft = {
        'id': 'draft', 'icon': 'cards-three', 'title': 'Draft e torneio',
        'intro': 'Abrir pacotes, montar o deck na hora e jogar um torneio curto, todo mundo junto. Não precisa ter deck nem saber as cartas antes.',
        'blocks': [
            block('Criar o draft', bullets(
                'No menu [[Eventos]], em Draft e selado, use [[Criar draft]]. Já vem tudo pronto; para mudar, abra um dos quatro passos: o formato, as cartas, a mesa e as surpresas.',
                'Escolha primeiro [[Draft]] ou [[Selado]], depois o jeito. Cada opção explica como funciona.',
                'Em quase todo tipo dá para escolher a época das cartas, as raridades e [[Só cartas fortes]]. As cartas dos anos 90 são bem mais fracas, por isso tribal, tema, cores e comuns começam em 2003.',
                '[[Escolha dupla]]: leve duas cartas antes de passar o pacote. [[Carta queimada]]: leve uma e tire outra do jogo.',
                '[[Tamanho do pacote]]: inteiro, 12 ou 9 cartas. O menor passa mais depressa.',
                'A mesa vai de %d a %d lugares. Mande o link da sala para a turma; com [[Completar com bots]] ligado, lugar vazio vira bot na hora de começar.' % (MIN_SEATS, MAX_SEATS),
                'Enquanto espera, quem criou pode mudar em [[Ajustes]] os lugares, o nível dos bots, o tempo e o tamanho de cada confronto.',
                'Para experimentar, ligue [[Só teste]]: o draft não entra no histórico, só aparece para quem está nele e é apagado um dia depois de terminar.',
                'Terminou um draft só contra bots? Na página dele, [[Apagar]] some com tudo na hora.',
                'Na sala, [[Como funciona]] mostra as regras do jeito escolhido.',
                'Quando todos sentarem, quem criou usa [[Começar o draft]].',
            )),
            block('Surpresas', terms(*[(label, f'{when}. {text}') for label, when, _icon, text in SURPRISES.values()]),
                  note='São opcionais, no passo [[Surpresas]]. Cada uma ligada tem 25%, 50% ou 100% de chance, e fora do [[Sempre]] saem no máximo duas por draft.'),
            block('Draft de Commander', bullets(
                'No primeiro passo, escolha [[Draft de Commander]]. Vai de 2 a 6 lugares, e lugar vazio pode virar bot.',
                'Cada pacote tem três lendas que podem comandar e duas cartas de mana. Você leva duas cartas por vez.',
                'Na montagem, comece por quem vai comandar. Só entram no deck as cartas das cores dele, e dá para trocar de comandante até o fim.',
                'O deck tem 60 cartas contando o comandante, com terreno básico grátis e sem limite de cópias. Quem chegar sem nenhuma lenda ganha uma sorteada.',
                'Com todos prontos, abre uma mesa só, com 40 de vida e regras de Commander. Ela não entra no histórico do grupo.',
            )),
            block('Selado', bullets(
                'Ninguém passa pacote: cada um abre os seus e monta o deck.',
                '[[Liga]]: cada partida perdida abre mais um pacote, e as cartas ficam com você até o fim do torneio.',
                '[[Duas metades]]: escolha duas de quatro metades prontas e o deck sai montado.',
                '[[Selado espelho]]: todo mundo abre as mesmas cartas.',
                '[[Selado de Commander]]: pacotes com lendas, deck de 60 e todos na mesma mesa, de 2 a 6.',
            )),
            block('Cartas no meio da mesa', bullets(
                '[[Winston]], só para dois: três pilhas viradas. Olhe uma e leve, ou deixe crescer e olhe a próxima.',
                '[[Grade]], de 2 a 4: nove cartas abertas, e cada um leva uma linha ou uma coluna.',
                '[[Mesa aberta]], de 2 a 4: um pacote aberto para todos, uma carta por vez, em ida e volta.',
            )),
            block('Draft para dois', bullets(
                'No primeiro passo, escolha [[Draft para dois]]. Se ninguém sentar, joga um bot.',
                'Há três pilhas abertas na mesa. Na sua vez, leve uma inteira; depois cada pilha ganha uma carta do monte, e as que você deixou crescem para o outro.',
                'Tudo é aberto: em [[Suas cartas]] dá para ver também o que o outro já levou.',
                'Quando as cartas acabam, cada um monta 40 e vocês jogam um contra o outro.',
            )),
            block('Os tipos', terms(
                ('Por coleção', 'Pacotes de uma coleção de verdade, ou uma coleção diferente em cada pacote.'),
                ('Por ano', 'Cartas lançadas em um ano ou em uma faixa de anos. Vale a primeira vez que a carta saiu, não as reimpressões.'),
                ('Geral', 'Cartas de toda a história do jogo.'),
                ('Tribal', 'De 2 a 8 tribos, com as criaturas delas e cartas que ajudam. Escolha as tribos ou use [[Sortear para mim]].'),
                ('Só comuns', 'Pacotes só com cartas comuns.'),
                ('Cubo', 'Uma lista fixa de cartas, com uma cópia de cada. Use um cubo famoso, o do grupo (as cartas dos decks de vocês) ou monte o seu colando a lista ou o endereço do CubeCobra.'),
            )),
            block('Escolher as cartas', bullets(
                'Cada um abre um pacote, fica com uma carta e passa o resto. Todos escolhem ao mesmo tempo, até os pacotes acabarem.',
                'No computador, clique para marcar e use [[Escolher]], ou dê dois cliques na carta. Parar o mouse em cima mostra a carta grande.',
                'No celular, toque na carta para marcar e confirme em [[Escolher]].',
                'Se o tempo acabar, vai a carta que você marcou; sem nada marcado, o servidor escolhe uma boa para o seu deck. '
                'Depois de %d vezes seguidas ele escolhe sozinho, até você voltar a mexer.' % MISSES_TO_AUTO,
                'Precisa sair? Um bot segura o seu lugar até você voltar. Quem criou pode pausar para todos.',
                'A lâmpada mostra uma sugestão e o motivo. É só uma opinião do app.',
                'Primeira vez? Fique em duas cores, pegue criaturas e as cartas que tiram criaturas do adversário.',
            ), note='Ninguém vê o pacote, as escolhas nem o deck dos outros até o torneio acabar.'),
            block('Montar o deck', bullets(
                'O deck tem no mínimo %d cartas. Uma boa medida é 17 terrenos e 23 das cartas que você pegou. Os terrenos básicos são grátis.' % MIN_DECK,
                'Clique ou arraste para pôr e tirar. [[Montar para mim]] faz um deck inteiro, e [[Desfazer]] volta ao que era.',
                'Já sabe as suas cores? Marque os símbolos delas em cima da pilha e só aparece o que dá para jogar com essas cores. Dá para filtrar também por tipo e por nome.',
                'Os terrenos básicos entram sozinhos, nas cores das suas cartas. Para escolher na mão, mexa nos números ou desligue [[Automático]].',
                '[[Completar com as melhores]] fecha o deck sem tirar nada do que você já escolheu.',
                '[[Montar para mim]] mostra as duplas de cores que cabem nas suas cartas; escolha uma.',
                'Terminou, use [[Pronto para jogar]]. Enquanto faltar alguém, [[Voltar a mexer]] reabre o seu deck.',
                'O que ficar de fora é o seu sideboard: dá para trocar cartas entre um jogo e outro.',
            )),
            block('O torneio', bullets(
                'Começa sozinho quando todos estão prontos. As partidas são de um contra um, com 20 de vida e sem comandante.',
                'Os decks ficam em Meus decks de draft, para copiar a lista ou jogar um amistoso contra um bot.',
                'Ninguém é eliminado: a cada rodada você enfrenta alguém com pontuação parecida. De 3 a 8 jogadores são 3 rodadas; com 2, uma só.',
                'Vitória vale 3 pontos e empate vale 1. Com número ímpar, quem folga na rodada ganha os 3 pontos.',
                'Na sua vez de jogar, a página do torneio mostra [[Entrar no jogo]]. Em melhor de 3, a troca de cartas entre os jogos dura até %d minutos.' % (BETWEEN_SECONDS // 60),
                'No fim, a página do draft fica guardada, com a classificação, as escolhas de cada um e os decks.',
                'Essas partidas contam para o torneio, não para os números de Commander.',
            )),
            block('Se a conexão cair', bullets(
                'A tela avisa e reconecta sozinha, no mesmo pacote ou com o deck do jeito que estava.',
                'Se o adversário sumir da mesa por mais de um minuto, dá para avisar a ausência no torneio: ele tem %d minutos para voltar.' % (ABSENCE_SECONDS // 60),
            )),
        ],
    }
    ready = {
        'id': 'decks-prontos', 'icon': 'archive', 'title': 'Decks prontos',
        'intro': 'Para sentar e jogar sem montar nada. Fica no menu [[Decks]], em Decks prontos.',
        'blocks': [
            block('Commander de loja', bullets(
                'São os decks de 100 cartas vendidos montados, com a lista oficial. Procure por nome, comandante, cor ou ano.',
                '[[Abrir mesa]] cria a sala já com ele. Em qualquer sala ou partida contra bots, a aba [[De loja]] mostra os mesmos decks.',
                'Quer mudar cartas? Na página do deck, [[Copiar para os meus decks]] cria um igual que é só seu.',
                'Se uma carta foi banida depois que o deck saiu, ele continua valendo na mesa e a carta aparece marcada.',
            )),
            block('Campeonatos mundiais', bullets(
                'Decks de 60 cartas que jogaram os mundiais de 1997 a 2004. É um contra um, com 20 de vida e sem comandante.',
                'Escolha o seu, o do adversário e se é contra um bot ou um amigo. Com um amigo você recebe um link; a partida começa quando ele aceitar.',
                'Em [[Melhor de 3]], entre uma partida e outra cada um troca cartas com a reserva de 15.',
                'O bot se sai melhor com os decks agressivos. Os de controle e de combo pedem alguém que saiba conduzir.',
            )),
        ],
    }
    better = {
        'id': 'melhorar-deck', 'icon': 'wrench', 'title': 'Melhorar um deck',
        'intro': 'Na página do deck, em [[Melhorar o deck]]. O app sugere mudanças, testa em partidas entre bots e você decide.',
        'blocks': [
            block('Escolher as mudanças', bullets(
                'As sugestões vêm em ordem, com o motivo e o preço. Toque numa carta para comparar as duas de perto e em [[Marcar esta troca]] para escolher.',
                'Para ir mais rápido, use [[Marcar de uma vez]]. A barra de baixo sempre mostra quantas você marcou.',
                'As marcadas como [[Aposta]] quase empatam no papel. Só o teste diz se valem.',
                '[[Não tirar esta]] tranca a carta: nenhuma sugestão, receita ou evolução mexe nela.',
                '[[Pensar no meu grupo]] olha os decks dos seus amigos e sobe as cartas que respondem a eles.',
            )),
            block('Testar', bullets(
                '[[Mesão das versões]]: a lista de agora joga na mesma mesa com as versões mudadas.',
                '[[Contra o meu grupo]]: cada versão joga as mesmas partidas contra os decks dos seus amigos.',
                '[[Evolução automática]]: mistura até 10 mudanças em rodadas, elimina as piores e confirma o que sobrou.',
                '[[Três caminhos]]: monta uma versão agressiva, uma de controle e uma de combo, e joga as três contra a sua.',
            )),
            block('Ficar com a melhor', bullets(
                'No fim do teste, [[Aplicar no deck]] troca as cartas e guarda a lista de antes em Versões. [[Gerar cópia]] cria outro deck.',
                'Diferença pequena pode ser sorte. O resultado avisa quando não dá para separar.',
                'Quem joga são bots: carta que eles não entendem vale mais na sua mão do que no teste.',
            )),
        ],
    }
    return {'melhorar-deck': better, 'draft': draft, 'decks-prontos': ready, 'assistentes': assistants, 'desfazer': undo, 'contra-a-maquina': solo,
            'teste-e-historico': keep, 'configuracoes': settings}


ORDER = ('comecar', 'teclado', 'mouse', 'celular', 'menu-da-carta', 'zonas', 'marcadores', 'turno', 'desfazer',
         'assistentes', 'configuracoes', 'contra-a-maquina', 'decks-prontos', 'melhorar-deck', 'draft', 'replay', 'assistir', 'teste-e-historico', 'conversa')


def build_guide():
    """As secoes do guia, na ordem da pagina."""
    sections = {section['id']: section for section in static_sections()}
    sections.update(dynamic_sections())
    return [sections[key] for key in ORDER]


def all_text(sections=None):
    """Todo o texto do guia numa lista (para os testes que conferem os rotulos)."""
    found = []
    for section in sections or build_guide():
        found.append(section['intro'])
        for part_block in section['blocks']:
            found.append(part_block['note'])
            for part in part_block['parts']:
                for row in part['rows']:
                    found.extend(row.values() if isinstance(row, dict) else [row])
    return found
