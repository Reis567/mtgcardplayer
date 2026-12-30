"""DRAFT: as surpresas opcionais. O anfitriao marca quais PODEM acontecer; o servidor sorteia no comeco.

O que saiu fica em DraftEvent.fate e e segredo ate a hora de cada uma: a tela so recebe o que ja aconteceu.

fate = {
    'drawn': ['swap', ...],
    'golden': {'pack': 2, 'origin': 0} ou {'pack': 3, 'seat': 1} no selado,
    'blind': 2,                                                     rodada em que as cartas vem viradas
    'gift': {'until': ms, 'given': {'0': token}, 'done': bool, 'list': [{'from', 'to', 'token', 'pack', 'pick'}]},
    'swap': {'a': 0, 'b': 2, 'until': ms, 'ok': [0], 'done': bool},
}
Lugares sao sempre a posicao na mesa, que nao muda depois do comeco.
"""
import random

GOLDEN, BLIND, GIFT, SWAP, REMATCH = 'golden', 'blind', 'gift', 'swap', 'rematch'
CHANCES = (25, 50, 100)
MOST = 2                   # no maximo tantas por draft, menos em "sempre"
GIFT_SECONDS = 120
SWAP_SECONDS = 120
GIFT_PACK = 90             # numero de pacote da carta recebida de presente

# chave: (nome, quando, icone, explicacao)
SURPRISES = {
    GOLDEN: ('Pacote dourado', 'Nos pacotes', 'star',
             'Um dos pacotes da mesa vem só com raras e míticas. Ninguém sabe qual é até ele chegar na mão de alguém.'),
    BLIND: ('Carta às cegas', 'Nas escolhas', 'eye-closed',
            'Em uma das rodadas as cartas vêm viradas: você vê só a cor e o custo. Depois de escolher, a carta aparece na sua pilha.'),
    GIFT: ('Presente de grego', 'Na montagem', 'bomb',
           'Antes de montar, cada um dá uma carta da própria pilha ao vizinho, que tem de usá-la no deck. Terreno não vale. São 2 minutos para escolher.'),
    SWAP: ('Troca surpresa de deck', 'Antes do torneio', 'swap',
           'Com todos prontos, dois jogadores são sorteados e trocam de deck até o fim do torneio. Os dois são avisados e têm 2 minutos para conhecer o deck novo.'),
    REMATCH: ('Revanche trocada', 'No torneio', 'arrows-left-right',
              'Quando um confronto chega a 1 a 1, os dois jogam a terceira partida com o deck do outro. Precisa de melhor de 3.'),
}


def listed():
    return [{'key': key, 'label': label, 'when': when, 'icon': icon, 'text': text}
            for key, (label, when, icon, text) in SURPRISES.items()]


def clean(config):
    """O que vale do pedido: {'surprises': [...], 'chance': 25} ou {}."""
    asked = config.get('surprises')
    if not isinstance(asked, (list, tuple)):
        return {}
    chosen = [key for key in SURPRISES if key in asked]
    if not chosen:
        return {}
    chance = config.get('chance')
    return {'surprises': chosen, 'chance': chance if chance in CHANCES and not isinstance(chance, bool) else CHANCES[0]}


def possible(event):
    """As surpresas marcadas que cabem neste draft, do jeito que ele esta agora."""
    out = []
    for key in event.config.get('surprises') or []:
        if key == BLIND and event.mode == 'sealed' or key == REMATCH and event.best_of < 3 or key == GOLDEN and event.config.get('mix') == 'rares':
            continue
        if event.mode not in ('draft', 'sealed') and key in (GOLDEN, BLIND) or event.config.get('commander') and key in (GIFT, REMATCH):
            continue
        if event.config.get('halves') and key in (GOLDEN, GIFT) or event.config.get('league') and key in (SWAP, REMATCH):
            continue
        out.append(key)
    return out


def shown(event):
    """Para a sala: o que pode acontecer, com a explicacao."""
    names = possible(event)
    return [item for item in listed() if item['key'] in names]


def draw(event, seats, rng):
    """O sorteio do comeco. Quem saiu fica guardado em event.fate."""
    chance = event.config.get('chance') or CHANCES[0]
    drawn = [key for key in possible(event) if rng.random() * 100 < chance]
    if chance < 100 and len(drawn) > MOST:
        drawn = rng.sample(drawn, MOST)
    fate = {'drawn': drawn}
    rounds = list(range(1, event.packs + 1))
    if BLIND in drawn:
        fate['blind'] = rng.choice(rounds)
    if GOLDEN in drawn:           # nunca na rodada as cegas: ninguem veria que era ele
        fate['golden'] = {'pack': rng.choice([number for number in rounds if number != fate.get('blind')]), 'origin': rng.randrange(seats)}
    return fate


def drawn(event, key):
    return key in (event.fate or {}).get('drawn', ())


def blind(event, pack_number):
    return (event.fate or {}).get('blind') == pack_number


def golden(event, pack):
    spot = (event.fate or {}).get('golden') or {}
    return spot.get('pack') == pack.pack_number and spot.get('origin') == pack.origin


def gift_open(event):
    """Ainda ha presente para dar? (o deck so fecha depois da troca)"""
    gift = (event.fate or {}).get('gift')
    return bool(gift) and not gift.get('done')


def gift_for(event, position):
    """Token da carta que este lugar recebeu e e obrigado a usar ('' se nao houver)."""
    rows = ((event.fate or {}).get('gift') or {}).get('list') or []
    return next((row['token'] for row in rows if row['to'] == position), '')


def swap_open(event):
    swap = (event.fate or {}).get('swap')
    return bool(swap) and not swap.get('done')


def partner(event, position):
    """Com quem este lugar trocou de deck (None se nao trocou)."""
    swap = (event.fate or {}).get('swap') or {}
    return {swap.get('a'): swap.get('b'), swap.get('b'): swap.get('a')}.get(position) if swap else None


def pick_pair(seats, rng=None):
    """Os dois sorteados: gente com gente. Com uma pessoa so, ela troca com um bot. None se nao ha com quem."""
    rng = rng or random.SystemRandom()
    people = [seat.position for seat in seats if not seat.player.is_bot and not seat.left]
    if len(people) >= 2:
        return rng.sample(people, 2)
    bots = [seat.position for seat in seats if seat.position not in people]
    return [people[0], rng.choice(bots)] if people and bots else None


def decks_for(event, seats):
    """[(jogador, deck)] do torneio: quem foi sorteado na troca joga com o deck do outro."""
    decks = {seat.position: seat.deck for seat in seats}
    out = []
    for seat in seats:
        other = partner(event, seat.position)
        out.append((seat.player, decks[seat.position if other is None else other]))
    return out


def story(event, seats, everything=False):
    """O que aconteceu, em frases. everything: o torneio acabou e nada mais e segredo."""
    fate = event.fate or {}
    names = {seat.position: seat.player.nickname for seat in seats}
    out = []

    def tell(key, text):
        label, _when, icon, _text = SURPRISES[key]
        out.append({'key': key, 'label': label, 'icon': icon, 'text': text})
    spot = fate.get('golden')
    if spot and everything:
        tell(GOLDEN, f"Era o pacote {spot['pack']} de {names.get(spot['origin'], '')}.")
    if fate.get('blind') and (everything or event.status != event.DRAFTING or event.pack_number >= fate['blind']):
        tell(BLIND, f"No pacote {fate['blind']} todos escolheram vendo só cor e custo.")
    if everything and (fate.get('gift') or {}).get('done'):
        tell(GIFT, ' '.join(f"{names.get(row['from'], '')} deu {row.get('name', 'uma carta')} a {names.get(row['to'], '')}." for row in fate['gift']['list']))
    swap = fate.get('swap')
    if swap:
        tell(SWAP, f"{names.get(swap['a'], '')} e {names.get(swap['b'], '')} trocaram de deck: cada um joga o torneio com o deck do outro.")
    if everything and REMATCH in fate.get('drawn', ()):
        tell(REMATCH, 'Valeu para todo confronto entre jogadores que chegou a 1 a 1.')
    return out
