"""BOT: partida contra a maquina.

O bot e um jogador sentado sem navegador. Ele age no SERVIDOR pelas mesmas acoes de mesa que
um jogador usa (comprar, mover carta, virar, mudar vida, passar o turno...), por isso registro,
desfazer, replay e sincronizacao funcionam sem nada especial. A mesa continua manual para os
humanos: nada aqui aplica regra de Magic as jogadas deles.

Arquivos:
    cards.py    le a carta por padroes estritos do texto Oracle (sem Django): tipo, papel, efeitos claros
    combat.py   conta de combate com palavras-chave (sem Django)
    view.py     le a mesa do banco: o que o bot pode ver (a propria mao e o que e publico)
    memory.py   o que e publico sobre cada jogador (carta mostrada, mana aberta) e o risco disso, para o Bom e o Hard
    actor.py    executa as acoes de mesa em nome do assento do bot
    effects.py  aplica na mesa os efeitos que cards.py reconheceu
    brains.py   os quatro niveis (Noob, Medio, Bom, Hard): decisoes diferentes de verdade
    turn.py     o turno do bot, um passo por vez (o mesmo codigo roda ao vivo e na simulacao)
    fight.py    protocolo de combate: bot ataca humano, humano ataca bot, bot contra bot
    repeats.py  gatilho dobrado, combate a mais, copia de magica, jogar do cemiterio e do topo da biblioteca
    triggers.py gatilhos das permanentes dos bots: o que a mesa percebe e o bot le inteiro, ele aplica
    instant.py  jogadas fora da propria vez (Bom e Hard): anulacao, resposta a ataque, truque de combate, fim do turno alheio
    runner.py   ritmo ao vivo: uma tarefa por partida, pausa, forcar passar, retomada apos reinicio
    setup.py    cria a partida solo (perfis de sistema dos bots, assentos, mulligans)
    sim.py      partidas bot contra bot sem navegador, com conferencia de estado

O que o bot NAO faz esta escrito em LIMITS (mostrado na tela de entrada) e no relatorio.
"""

LEVELS = ('noob', 'medio', 'bom', 'hard')
LEVEL_NAMES = {'noob': 'Noob', 'medio': 'Médio', 'bom': 'Bom', 'hard': 'Hard'}
LEVEL_NOTES = {
    'noob': 'Joga quase ao acaso, esquece de atacar e bloqueia mal, mas sempre faz alguma coisa no turno.',
    'medio': 'Usa a mana na curva, joga o comandante, ataca quando a troca compensa e bloqueia para não morrer. Joga instantâneas e criaturas com lampejo na sua vez, mas não anula. Faz a conta só com poder e resistência.',
    'bom': 'Avalia a mesa, guarda remoção para o que importa, faz a conta de combate com palavras-chave e responde '
           'fora da vez dele (remoção no seu ataque, truque de combate, anulação). Lembra das cartas que você mostrou e olha '
           'a sua mana aberta.',
    'hard': 'Tudo do Bom, mais: melhor sequência do turno pensando na mana do turno seguinte, combates simulados, '
            'letal em dois ataques e relógio da corrida. Em mesa cheia mira em quem pode matá-lo, guarda a remoção '
            'única para o comandante e segura a limpa-mesa quando está na frente. Refaz o plano quando você mostra uma carta, '
            'desconfia da mana aberta e decide entre jogar mais uma carta e deixar a anulação de pé.',
}
MAX_BOTS = 3

# O que o bot nao sabe fazer nesta versao (texto unico: tela de entrada e relatorio)
LIMITS = (
    # bot-cerebro (rodada 4): anulacao e gatilhos
    'Anular: só o Bom e o Hard, com anulação que eles entendem (as que cobram mana, escolhem o tipo da carta ou dão algo em troca também) e mana aberta, '
    'e só a carta que vai da sua mão ou da zona de comando para o campo, ou que você joga do exílio, da cascata ou do topo pelos botões da mesa (arrastar não conta como conjurar). A mesa não tem pilha: a carta anulada sai do campo '
    'na hora, e o Desfazer volta tudo. Não anula o que não pode ser anulado, nem habilidades. Dá para desligar no painel Bots.',
    'Fora da vez dele o Noob não joga. Os outros jogam em quatro momentos: em resposta a um ataque contra ele (remoção, ou criatura com '
    'lampejo para bloquear), no combate (truque de +X/+X), quando a mesa vai destruir, exilar ou devolver uma criatura boa dele '
    '(proteção) e no fim do turno de quem joga antes dele (remoção, compra, vida, fichas, mágicas modais e lampejo). '
    'Nesses momentos ele não para para perguntar se resolve: use o Desfazer se você tiver resposta.',
    'Habilidades ativadas: só as de efeito que ele lê inteiro e custo que ele sabe pagar (mana, virar, vida, tirar '
    'marcador, sacrificar ou exilar a própria carta, e uma parte a mais: sacrificar outra, descartar ou virar outra). Cada uma '
    'no máximo uma vez por turno, só no turno dele: bônus e "não pode ser bloqueada" antes do combate, o resto na segunda fase '
    'principal. Planeswalker: joga os que têm alguma habilidade de lealdade que ele entende '
    'e usa uma por turno.',
    'Planeswalker e batalha: do Médio para cima ele ataca o planeswalker de outro jogador quando vale mais do que o dano na vida, e bloqueia para salvar o dele. '
    'Batalha ele só ataca a própria; a dos outros, não. O Noob só ataca jogador.',
    'Votação: ele entende nome de jogador, nome de carta em campo, sim ou não e as opções das cartas de votação mais conhecidas. No resto, sorteia.',
    'Gatilhos das próprias permanentes (entrar, morrer, atacar, começo de etapa, terreno que entra, conjurar, comprar, dano de '
    'combate, ganhar ou perder vida, descartar, sacrificar): aplica sozinho os que lê inteiros; quando só sobra um bônus no fim da frase, faz a parte principal e escreve o que ficou de fora. Os outros que a mesa percebe viram "gatilho para você aplicar" no registro; '
    'golpe duplo dispara uma vez só, e comandante que vai direto para a zona de comando não conta como morto.',
    'Efeitos contínuos: poder e resistência são os que a mesa mostra na carta (equipamento, aura, hino e marcadores já somados; '
    'com "?" há bônus que a mesa não calcula). Além disso, só terreno a mais por turno e mão sem limite.',
    # bot-cartas (rodada 4): o que ele faz pela metade nas permanentes
    'Terreno que entra desvirado se pagar vida ou revelar uma carta: ele nunca paga nem revela, então entra virado. '
    'O tipo de '
    'criatura que ele escolhe é sempre o mais comum no deck dele.',
    # bot-cartas (rodada 4): custo adicional, buscas e o que continua de fora
    'Custo X: só quando o X é dano, compra, fichas, vida, marcadores ou o valor de mana do que ele busca. Custo '
    'adicional: só sacrificar, descartar ou pagar vida, e ele não conjura se não tiver como pagar. Reforço (Kicker), Buyback, Overload, '
    'Offspring e Squad: ele paga com a mana que sobrar. Os outros custos alternativos, fora Flashback, ele não usa: joga a carta pelo custo normal.',
    'Buscar no grimório, devolver do cemitério, vidência e lutar: ele escolhe por uma regra simples (terreno se falta '
    'mana, senão a carta de mais valor que cabe na mana dele; na luta, só quando a criatura dele mata a outra, a não ser que a carta obrigue). Busca sem revelar não '
    'mostra o nome no registro. Edito de sacrifício em você com mais de uma opção: ele avisa no registro e a escolha '
    'é sua. Devolver à mão: só do cemitério dele.',
    'Combos: o Bom e o Hard fecham os combos conhecidos (os da página de combos) só em mesa só de bots, como as do Laboratório. '
    'Com gente na mesa eles não combam. Ficam de fora os combos que começam com carta na mão ou pedem uma condição que ele não confere.',
    'Olhar as cartas do topo e pegar, exilar até a permanente sair do campo, proliferar: ele faz. Quem ficou exilado assim volta '
    'na próxima ação de um bot, não na hora. Ao proliferar ele só mexe em marcador que com certeza ajuda. Oponente que '
    'descarta: se for você, a escolha é sua e aparece no registro.',
    'Também faz (rodada 6): efeito que depende de uma conta na mesa (criaturas, artefatos, cartas no cemitério), rodas de descarte, '
    'monarca, piscar, ficha que copia criatura, tomar o controle até o fim do turno, explorar, bônus em grupo e o que fica marcado '
    'para o fim do turno, tripular veículo, terreno que vira criatura, equipamento que já entra equipado, aura de terreno que dá mana '
    'e escolher mais de um modo na mesma mágica.',
    'Também faz (rodada 8): subir nível de Classe, masmorras e iniciativa, o Anel, moeda, aura que segura virado ou empresta '
    'habilidade, cartas preparadas e bônus que só valem "enquanto" algo acontece. Formas opcionais de jogar uma carta (Warp, Craft, '
    'Saddle, subir nível de criatura) ele ignora: usa a carta do jeito comum.',
    'Ninjutsu: só depois dos bloqueios, com a mana que sobrou, trocando um atacante sem bloqueio que valha menos que o ninja. '
    'Aura buscada por gatilho: ele pega a que mais ajuda quem vai vestir.',
    'Também faz (lote 49): proteção, infectar, regenerar, turno extra, névoa quando o ataque mataria, congelar, reciclar o que não dá '
    'para jogar, voltar do cemitério pagando o custo, e as manutenções que pedem pagamento.',
    'Continua sem jogar ou sem usar: mágicas com modos de custo próprio (Spree), '
    'entrar como cópia, níveis de classe e habilidade ativada com modos.',
    'Mais de uma vez: ele repete gatilhos (Isshin, Panharmonicon, Teysa), dobra ou soma fichas e marcadores (Doubling Season, Mondrak, Hardened Scales), '
    'conta a segunda e a terceira vez no turno (Omnath), ganha fases de combate (Aurelia, Karlach, Aggravated Assault; até cinco a mais por turno) e '
    'copia instantâneas e feitiços (Zada, Double Vision). Ficha criada atacando cada oponente: só a do oponente atacado entra no combate.',
    'Jogar de outros lugares: terrenos e mágicas do cemitério (Muldrotha, Karador, Crucible, Gravecrawler) e do topo do deck (Courser, Mystic Forge), '
    'e Flashback pago só com mana. Fica de fora quando há custo a mais, como sacrificar um terreno ou pagar vida (Bolas\'s Citadel).',
    'Tesouros e outras fichas que se sacrificam por mana: ele gasta só quando a mana dos terrenos não chega, e só para conjurar cartas. '
    'Carta sua que ele exila e pode conjurar (Ragavan, Etali, Grenzo): ele joga na hora ou deixa no exílio, e ela volta para você quando sai do campo.',
    'Regras de ataque: ele paga a taxa por atacante (Ghostly Prison), respeita quem não pode atacar você e quantos podem, e a '
    'criatura incitada ataca outro jogador. No seu ataque a mesa só avisa a taxa: quem paga é você.',
    'Bônus temporários das suas cartas (gigantismo, hinos) ele não vê: ajuste o poder e a resistência no painel de combate.',
    'Poder ou resistência com asterisco: ele calcula quando o texto manda contar cartas na mão, permanentes de um '
    'tipo, cartas no cemitério ou devoção. Nos outros casos mostra um palpite marcado ("depende do texto"), não dá a '
    'criatura por morta por dano e espera o número que você puser no lápis.',
    # bot-cerebro (rodada 4): memoria do que e publico
    'Só o Bom e o Hard lembram do que foi mostrado (mão ou topo revelados, carta que voltou para a mão, busca com a carta à '
    'vista), e só até a carta sair de lá. O que você mostra pela conversa, sem usar o botão de revelar, eles não veem. Da carta '
    'mostrada eles entendem anulação, truque de combate, proteção, limpa-mesa, lampejo, ímpeto e o tamanho da ameaça.',
    'Não adivinha a sua mão nem o que você ainda vai jogar: mede a ameaça de cada jogador só pelo que está na mesa '
    '(criaturas, mana, dano de comandante) e pelo número de cartas na mão. O plano do Hard olha um turno à frente, não mais.',
)


def level_name(level):
    return LEVEL_NAMES.get(level, 'Bot')
