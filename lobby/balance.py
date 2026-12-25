"""NOITE: "mesa equilibrada". Fatos contados das listas escolhidas na sala; nenhuma nota de forca.

O que se conta em cada deck (lista principal com os comandantes):
    gc       cartas que o catalogo marca como Game Changer
    combos   combos conhecidos com todas as pecas no deck (combos/data.py)
    avg      custo medio das cartas que nao sao terreno (sem o comandante, como na lista do deck)
    ramp     cartas de aceleracao, pela regua unica do app (cards/funcoes.py)
O que a instalacao nao tem (combos nao importados, catalogo sem a marca, regua ausente) nao aparece.

"Destoa" e so isto: o deck passa do vizinho mais proximo por FAR ou mais em algum numero. E uma linha
escolhida por nos para chamar a atencao, nao uma medida de quem ganha; a tela mostra a regra.
Saem daqui apenas contagens: nunca o nome de uma carta da lista de outra pessoa (so o do comandante, que a sala ja mostra).
"""
import hashlib
from importlib import import_module

FAR = {'gc': 3, 'combos': 2, 'avg': 0.7, 'ramp': 5}
ORDER = ('gc', 'combos', 'avg', 'ramp')
LABELS = {'gc': 'Game Changers', 'combos': 'Combos completos', 'avg': 'Custo médio', 'ramp': 'Aceleração'}
CLOSE_LOOK = 8          # decks proprios, os mais proximos pelos numeros baratos, que passam pela conta inteira
_kept = {}              # (assinatura da lista) -> fatos
_KEEP = 400


def _measures():
    """Quais contas esta instalacao consegue fazer."""
    from cards.models import Card
    from combos.data import has_combos
    try:
        funcoes = import_module('cards.funcoes')
    except ImportError:
        funcoes = None
    return {'gc': Card.objects.filter(game_changer=True).exists(), 'combos': has_combos(), 'avg': True, 'ramp': funcoes}


def _rows(deck):
    return list(deck.cards.values_list('card_id', 'quantity', 'card__cmc', 'card__type_line', 'card__game_changer').order_by('card_id'))


def light_facts(deck, able, rows=None):
    """Game Changers e custo medio: uma consulta so."""
    rows = _rows(deck) if rows is None else rows
    spells = [(quantity, cmc or 0) for _, quantity, cmc, kind, _ in rows if 'Land' not in (kind or '').split('//')[0]]
    count = sum(quantity for quantity, _ in spells)
    found = {'avg': round(sum(quantity * float(cmc) for quantity, cmc in spells) / count, 1) if count else 0.0}
    if able['gc']:
        leaders = [card for card in (deck.commander, deck.partner_commander) if card]
        found['gc'] = sum(row[1] for row in rows if row[4]) + sum(1 for card in leaders if card.game_changer)
    return found


def facts(deck, able=None):
    """{'gc': 5, 'combos': 1, 'avg': 2.8, 'ramp': 12}, so com o que da para contar."""
    able = able or _measures()
    rows = _rows(deck)
    key = hashlib.md5(repr((deck.commander_id, deck.partner_commander_id, bool(able['ramp']), able['gc'], able['combos'],
                            [row[:2] for row in rows])).encode()).hexdigest()
    if key in _kept:
        return dict(_kept[key])
    found = light_facts(deck, able, rows)
    if able['combos']:
        from combos.data import deck_combos
        found['combos'] = len(deck_combos(deck)[0])
    if able['ramp']:
        cards = [(row.card, row.quantity) for row in deck.cards.select_related('card')]
        found['ramp'] = able['ramp'].contar(cards).get('ramp', 0)
    if len(_kept) >= _KEEP:
        _kept.clear()
    _kept[key] = found
    return dict(found)


# ---------------------------------------------------------------- a frase
def number(key, value):
    return ('%.1f' % value).replace('.', ',') if key == 'avg' else str(value)


def _said(key, value):
    if key == 'gc':
        return '%d Game Changer%s' % (value, '' if value == 1 else 's')
    if key == 'combos':
        return '%d combo%s completo%s' % ((value,) + (('', '') if value == 1 else ('s', 's')))
    if key == 'avg':
        return 'custo médio %s' % number(key, value)
    return '%d carta%s de aceleração' % (value, '' if value == 1 else 's')


def _join(parts):
    return ' e '.join([', '.join(parts[:-1]), parts[-1]]) if len(parts) > 1 else ''.join(parts)


def _gap(key, value, others):
    """De quanto passa do vizinho mais proximo, em FARs. Com dois decks, so o lado mais forte e apontado."""
    low, high = min(others), max(others)
    if low <= value <= high:
        return 0
    if len(others) == 1 and (value > high if key == 'avg' else value < low):
        return 0
    away = round(value - high if value > high else low - value, 2)
    return away / FAR[key] if away >= FAR[key] else 0


def odd_one(rows):
    """(linha que mais destoa, [numeros em que destoa]) ou (None, [])."""
    best, why, most = None, [], 0
    for row in rows:
        others = [other['facts'] for other in rows if other is not row]
        gaps = {key: _gap(key, row['facts'][key], [other[key] for other in others]) for key in ORDER if key in row['facts']}
        far = sorted((key for key in gaps if gaps[key]), key=lambda key: -gaps[key])
        if sum(gaps.values()) > most:
            best, why, most = row, far, sum(gaps.values())
    return best, why


def sentence(rows):
    odd, why = odd_one(rows)
    if odd is None:
        parts = []
        for key in ORDER:
            if key in rows[0]['facts']:
                values = sorted(row['facts'][key] for row in rows)
                span = number(key, values[0]) if values[0] == values[-1] else 'de %s a %s' % (number(key, values[0]), number(key, values[-1]))
                parts.append('%s %s' % (LABELS[key] if key == 'gc' else LABELS[key].lower(), span))
        return 'Nenhum deck destoa: %s.' % _join(parts)
    parts = []
    for key in why[:2]:
        values = sorted(row['facts'][key] for row in rows if row is not odd)
        rest = _join([number(key, value) for value in values])
        parts.append('%s (%s: %s)' % (_said(key, odd['facts'][key]), 'os outros' if len(values) > 1 else 'o outro', rest))
    return 'O deck de %s, %s, destoa: %s.' % (odd['nickname'], odd['commander'], _join(parts))


def rule(keys):
    said = {'gc': '3 Game Changers', 'combos': '2 combos', 'avg': '0,7 no custo médio', 'ramp': '5 cartas de aceleração'}
    return 'Destoa quem se afasta do deck mais próximo por %s, ou mais. São contagens das listas, não uma nota de força.' % (
        ' ou '.join([', '.join([said[key] for key in keys][:-1]), said[keys[-1]]]) if len(keys) > 1 else said[keys[0]])


def _short(deck):
    names = [card.name.split(' // ')[0].split(',')[0] for card in (deck.commander, deck.partner_commander) if card]
    return ' e '.join(names) or 'sem comandante'


def table(lobby):
    """O quadro da sala, ou None com menos de dois decks escolhidos."""
    seats = [seat for seat in lobby.players.select_related('player', 'deck__commander', 'deck__partner_commander')
             .order_by('seat_position', 'joined_at') if seat.deck_id and not seat.deck.is_limited]
    if len(seats) < 2:
        return None
    able = _measures()
    rows = [{'player': str(seat.player_id), 'nickname': seat.player.nickname, 'commander': _short(seat.deck),
             'facts': facts(seat.deck, able)} for seat in seats]
    keys = [key for key in ORDER if key in rows[0]['facts']]
    odd, why = odd_one(rows)
    return {
        'line': sentence(rows), 'odd': odd['player'] if odd else None, 'rule': rule(keys),
        'columns': [LABELS[key] for key in keys],
        'rows': [{'player': row['player'], 'nickname': row['nickname'], 'commander': row['commander'],
                  'cells': [{'text': number(key, row['facts'][key]), 'far': row is odd and key in why} for key in keys]} for row in rows],
    }


# ---------------------------------------------------------------- um deck meu mais perto dos outros
def _distance(found, others):
    """Soma, em FARs, do quanto cada numero fica longe da media dos outros decks."""
    total = 0
    for key, value in found.items():
        values = [other[key] for other in others if key in other]
        if values:
            total += abs(value - sum(values) / len(values)) / FAR[key]
    return total


def nearest(lobby, player):
    """O deck de `player` mais proximo dos escolhidos pelos outros: {'deck', 'line', 'current'}. ValueError com texto se nao der."""
    from decks.models import Deck
    seats = list(lobby.players.select_related('deck__commander', 'deck__partner_commander'))
    mine = next((seat.deck for seat in seats if seat.player_id == player.id), None)
    others = [seat.deck for seat in seats if seat.player_id != player.id and seat.deck_id and not seat.deck.is_limited]
    if not others:
        raise ValueError('Ninguém mais escolheu o deck ainda.')
    own = list(Deck.visible().filter(owner=player, is_valid=True).select_related('commander', 'partner_commander'))
    if not own:
        raise ValueError('Você ainda não tem um deck pronto.')
    able = _measures()
    target = [facts(deck, able) for deck in others]
    if len(own) > CLOSE_LOOK:
        # Combos e aceleracao custam mais: so os mais proximos pelos numeros baratos passam pela conta inteira
        own.sort(key=lambda deck: (_distance(light_facts(deck, able), target), deck.name))
        keep = own[:CLOSE_LOOK]
        own = keep + [deck for deck in own[CLOSE_LOOK:] if mine and deck.id == mine.id]
    ranked = sorted(((_distance(facts(deck, able), target), deck.name, deck) for deck in own), key=lambda row: row[:2])
    away, _, best = ranked[0]
    current = mine is not None and (best.id == mine.id or _distance(facts(mine, able), target) <= away)
    if current:
        best = mine
    found = facts(best, able)
    return {
        'current': current,
        'deck': {'id': str(best.id), 'name': best.name},
        'line': ('O seu deck já é o mais próximo dos outros.' if current else '%s fica mais perto dos outros: %s.' % (
            best.name, _join([_said(key, found[key]) for key in ORDER if key in found]))),
    }
