"""PAGINAS: consultas e textos dos combos."""
import re
import time
from collections import Counter

from django.db.models import Count, Q

from cards import portugues, printings

from .models import Combo, ComboCard

SOURCE_NAME, SOURCE_URL = 'Commander Spellbook', 'https://commanderspellbook.com'
LIMIT = 60                    # combos mostrados por lista na pagina do deck

_has = {'at': 0, 'value': False}


def has_combos():
    """Ha combos importados? Guardado por um minuto: o menu pergunta em toda pagina."""
    now = time.time()
    if not _has['at'] or now - _has['at'] > 60:
        _has.update(at=now, value=Combo.objects.exists())
    return _has['value']


def forget():
    _has.update(at=0, value=False)


# ---------------------------------------------------------------- textos

# "Infinite X" -> X em portugues, com {} no lugar de infinito/infinita. O que nao esta aqui aparece em ingles, como na fonte.
THINGS = {
    'colored mana': 'Mana colorido {}', 'colorless mana': 'Mana incolor {}', 'white mana': 'Mana branco {}', 'blue mana': 'Mana azul {}',
    'black mana': 'Mana preto {}', 'red mana': 'Mana vermelho {}', 'green mana': 'Mana verde {}',
    'creature tokens': 'Fichas de criatura {}s', 'creature tokens with haste': 'Fichas de criatura com ímpeto {}s',
    'tapped creature tokens': 'Fichas de criatura viradas {}s', 'artifact tokens': 'Fichas de artefato {}s',
    'Treasure tokens': 'Tesouros {}s', 'tapped Treasure tokens': 'Tesouros virados {}s', 'Clue tokens': 'Pistas {}s', 'Food tokens': 'Comidas {}s',
    'Blood tokens': 'Fichas de Sangue {}s', 'lifegain': 'Ganho de vida {}', 'lifegain triggers': 'Gatilhos de ganho de vida {}s',
    'lifeloss': 'Perda de vida {}', 'card draw': 'Compra de cartas {}', 'damage': 'Dano {}', 'damage to one opponent': 'Dano {} em um oponente', 'damage to all players': 'Dano {} em todos os jogadores',
    'combat damage': 'Dano de combate {}', 'combat phases': 'Fases de combate {}s', 'turns': 'Turnos {}s', 'mill': 'Triturar {} (oponentes)',
    'self-mill': 'Triturar a própria biblioteca, {}', 'storm count': 'Contagem de storm {}', 'proliferate': 'Proliferar {}', 'surveil': 'Vigiar {}',
    'scry 1': 'Vidência 1 {}', 'looting': 'Comprar e descartar, {}', 'landfall triggers': 'Gatilhos de aterragem {}s',
    'death triggers': 'Gatilhos de morte {}s', 'magecraft triggers': 'Gatilhos de magifício {}s', 'blinking': 'Exilar e devolver, {}',
    'creature ETB': 'Entradas de criatura {}s', 'creature LTB': 'Saídas de criatura {}s', 'creature sacrifice triggers': 'Sacrifícios de criatura {}s',
    'artifact ETB': 'Entradas de artefato {}s', 'artifact LTB': 'Saídas de artefato {}s', 'artifact sacrifice triggers': 'Sacrifícios de artefato {}s',
    'draw triggers': 'Gatilhos de compra {}s', 'untap of creatures': 'Desvirar criaturas, {}', 'rummaging': 'Descartar e comprar, {}',
    'lifeloss for target opponent': 'Perda de vida {} para um oponente', 'lifeloss for all players': 'Perda de vida {} para todos os jogadores',
    'combat damage to one opponent': 'Dano de combate {} em um oponente', 'copies of creatures you control': 'Cópias {}s das suas criaturas',
    'commander casts': 'Conjurar o comandante, {}', '+1/+1 counters on a creature': 'Marcadores +1/+1 {}s em uma criatura',
    '+1/+1 counters on creatures you control': 'Marcadores +1/+1 {}s nas suas criaturas',
    'untap of lands you control': 'Desvirar os seus terrenos, {}', 'untap of creatures you control': 'Desvirar as suas criaturas, {}',
    'untap of permanents you control': 'Desvirar as suas permanentes, {}',
    'mana creatures you control can produce': 'Mana {} das cores que as suas criaturas geram',
    'mana lands you control can produce': 'Mana {} das cores que os seus terrenos geram',
    'mana artifacts you control can produce': 'Mana {} das cores que os seus artefatos geram',
    'mana permanents you control can produce': 'Mana {} das cores que as suas permanentes geram',
}
FEMININE = ('Fichas', 'Pistas', 'Comidas', 'Perda', 'Compra', 'Fases', 'Contagem', 'Vidência', 'Entradas', 'Saídas', 'Cópias')
PHRASES = {
    'Win the game': 'Vence a partida', 'Each opponent loses the game': 'Todos os oponentes perdem', 'Target opponent loses the game': 'Um oponente perde',
    'Win the game at the beginning of your next upkeep': 'Vence na sua próxima manutenção', 'Draw the game': 'Empata a partida',
    'Prevent all damage that would be dealt to you': 'Previne todo o dano em você', 'Mass Land Denial': 'Negação de terrenos em massa',
    'Destroy all creatures opponents control': 'Destrói todas as criaturas dos oponentes',
    'Exile your library': 'Exila a própria biblioteca', 'Lock': 'Trava os oponentes',
    'Near-infinitely large creature until end of turn': 'Criatura quase infinitamente grande até o fim do turno',
    'Infinitely large creature until end of turn': 'Criatura infinitamente grande até o fim do turno', 'Infinitely large creature': 'Criatura infinitamente grande',
    'Infinitely large creatures you control until end of turn': 'Suas criaturas infinitamente grandes até o fim do turno',
}
_INFINITE = re.compile(r'^(Near-infinite|Infinite) (.+)$')


def result_text(name):
    """"Infinite creature tokens" -> "Fichas de criatura infinitas"; o que nao conhece volta igual."""
    if name in PHRASES:
        return PHRASES[name]
    match = _INFINITE.match(name)
    thing = match and THINGS.get(match.group(2))
    if not thing:
        return name
    word = 'infinita' if thing.startswith(FEMININE) else 'infinito'
    if ', {}' in thing or thing.startswith(('Triturar', 'Proliferar', 'Vigiar')):
        word = 'sem parar'
    return thing.format(word if match.group(1) == 'Infinite' else 'quase ' + word)


# ---------------------------------------------------------------- consultas

def dress(combos):
    """Prepara a lista para a tela: cartas na ordem da fonte, com a imagem e o endereco da impressao principal."""
    combos = list(combos)
    rows = {}
    for card in ComboCard.objects.filter(combo__in=[combo.id for combo in combos]):
        rows.setdefault(card.combo_id, []).append(card)
    oracles = {card.oracle_id for cards in rows.values() for card in cards}
    prints = {card.oracle_id: card for card in
              printings.primaries().filter(oracle_id__in=oracles).only('id', 'oracle_id', 'image_small', 'image_normal')}
    for combo in combos:
        combo.pieces = rows.get(combo.id, [])
        for piece in combo.pieces:
            piece.card = prints.get(piece.oracle_id)
        combo.result_list = [result_text(name) for name in combo.results]
        combo.step_list = [line.strip() for line in combo.steps.splitlines() if line.strip()]
        combo.need_list = [line.strip() for line in combo.needs.splitlines() if line.strip()]
    return combos


def deck_cards(deck):
    """({oracle_id: quantidade} da lista principal com os comandantes, {oracle_id dos comandantes})."""
    have = Counter()
    for oracle, quantity in deck.cards.values_list('card__oracle_id', 'quantity'):
        if oracle:
            have[oracle] += quantity
    commanders = {card.oracle_id for card in (deck.commander, deck.partner_commander) if card and card.oracle_id}
    for oracle in commanders:
        have[oracle] = max(have[oracle], 1)
    return have, commanders


def deck_combos(deck):
    """(completos, falta uma carta), os mais jogados primeiro.

    Completo: todas as cartas com nome estao no deck, na quantidade pedida, e a que precisa ser
    comandante e o comandante. Falta uma: so uma nao esta, e o combo cabe nas cores do deck.
    """
    have, commanders = deck_cards(deck)
    if not have:
        return [], []
    hits = (ComboCard.objects.filter(oracle_id__in=list(have)).order_by().values('combo_id', 'combo__size', 'combo__identity')
            .annotate(found=Count('id')))
    identity = set(''.join(card.color_identity or '' for card in (deck.commander, deck.partner_commander) if card).replace(',', ''))
    near = [row['combo_id'] for row in hits if row['found'] >= row['combo__size'] - 1 and set(row['combo__identity']) <= identity]
    lacking = {}
    for start in range(0, len(near), 500):
        for card in ComboCard.objects.filter(combo_id__in=near[start:start + 500]):
            state = lacking.setdefault(card.combo_id, [])
            if have[card.oracle_id] < card.quantity or (card.as_commander and card.oracle_id not in commanders):
                state.append(card)
    whole = [pk for pk, cards in lacking.items() if not cards]
    # Trocar o comandante, ou pedir mais copias da mesma carta, nao e "falta uma carta"
    single = {pk: cards[0] for pk, cards in lacking.items()
              if len(cards) == 1 and not cards[0].as_commander and cards[0].quantity == 1}
    return whole, single


def pick(ids, limit=LIMIT):
    """Os `limit` mais jogados entre esses ids, prontos para a tela."""
    order = []
    ids = list(ids)
    for start in range(0, len(ids), 500):
        order.extend(Combo.objects.filter(id__in=ids[start:start + 500]).values_list('popularity', 'id'))
    order = [pk for _, pk in sorted(order, key=lambda row: (-row[0], row[1]))[:limit]]
    found = Combo.objects.in_bulk(order)
    return dress(found[pk] for pk in order)


def search(text='', colors='', size=''):
    """Combos com todas as cartas procuradas (separadas por +), nas cores e no tamanho pedidos."""
    combos = Combo.objects.all()
    for name in [part.strip() for part in text.split('+') if part.strip()][:4]:
        combos = combos.filter(id__in=ComboCard.objects.filter(
            Q(name__icontains=name) | portugues.name_q(name)).values('combo_id'))
    colors = [c for c in 'WUBRG' if c in colors]
    if colors:
        for other in 'WUBRG':
            if other not in colors:
                combos = combos.exclude(identity__contains=other)
    if size in ('2', '3'):
        combos = combos.filter(size=int(size))
    elif size == '4':
        combos = combos.filter(size__gte=4)
    return combos


def count_with(oracle_id):
    return ComboCard.objects.filter(oracle_id=oracle_id).count() if oracle_id and has_combos() else 0
