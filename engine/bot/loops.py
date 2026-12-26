"""BOT: fechar os combos conhecidos (a base de combos do app, copia do Commander Spellbook).

Sem isto um deck de combo era pilotado como deck de criaturas: as pecas iam para o ataque e o deck so perdia.

    known(game, gp)     os combos inteiros dentro do deck daquele jogador que o bot sabe executar
    step(turn)          todas as pecas em campo e desviradas, o que o combo pede cumprido: executa
    finisher(turn, ..)  a jogada que poe em campo a ultima peca
    wishes(view)        {nome: quanto vale buscar} para quem procura carta na biblioteca
    pieces(view)        as pecas que ficam em casa: faltando ate uma, nao vao para o ataque

So vale entre bots (laboratorio e mesas so de bots), nos niveis Bom e Hard: numa mesa com gente, perder do nada
para um combo do bot e outra conversa. Na duvida o combo fica de fora: condicao que o bot nao sabe conferir, peca
que nao e permanente ou que comeca fora do campo, resultado sem traducao em jogo.
"""
import re
from functools import lru_cache

LEVELS = ('bom', 'hard')
ENDLESS = 40                # quanto de mana representa "infinita" (o maior X que o bot escolhe e 30)
MOST_DRAWN = 15             # comprar o deck todo so encheria a mao: isto ja acha o que falta
LEFT_IN_LIBRARY = 5

_WIN = frozenset(['Win the game', 'Each opponent loses the game', 'Infinite damage', 'Near-infinite damage', 'Infinite lifeloss', 'Near-infinite lifeloss',
                  'Infinite turns', 'Infinite combat damage'])
_MANA = {'Infinite colorless mana': 'C', 'Near-infinite colorless mana': 'C', 'Infinite colored mana': 'WUBRG', 'Near-infinite colored mana': 'WUBRG',
         'Infinite white mana': 'W', 'Infinite blue mana': 'U', 'Infinite black mana': 'B', 'Infinite red mana': 'R', 'Infinite green mana': 'G'}
_DRAW = frozenset(['Infinite card draw', 'Near-infinite card draw'])
_LIFE = frozenset(['Infinite lifegain', 'Near-infinite lifegain'])
_USEFUL = _WIN | frozenset(_MANA) | _DRAW | _LIFE
_COST = re.compile(r'^(?:\{[^}]+\})*$')

_NOT_SICK = re.compile(r'^(.+?) (?:does not|doesn\'t) have summoning sickness\.?$')
_LIFE_AT = re.compile(r'^Your life total is (?:at least (\d+)|(\d+) or (?:higher|greater|more))\.?$')
_HAND_AT = re.compile(r'^You have (?:a|at least one) card in (?:your )?hand\.?$')
_ONE_MORE = re.compile(r'^You control (?:at least one additional|an additional|another) (nontoken )?creature\.?$')
_COUNTERS = re.compile(r'^(.+?) has (\w+) or more (\S+) counters on it\.?$')


class Loop:
    """Um combo pronto para conferir: nomes das pecas, qual tem de ser comandante, o que pede e o que da."""
    __slots__ = ('names', 'commanders', 'mana', 'needs', 'results', 'key')

    def __init__(self, combo, cards):
        self.key = combo.spell_id
        self.names = frozenset(card.name for card in cards)
        self.commanders = frozenset(card.name for card in cards if card.as_commander)
        self.mana = combo.mana.strip()
        self.needs = tuple(line.strip() for line in combo.needs.split('\n') if line.strip())
        self.results = frozenset(combo.results)


def readable(combo, cards):
    """O bot sabe conferir e executar este combo?"""
    if combo.templates or not _USEFUL & set(combo.results) or not _COST.match(combo.mana.strip()) or '{X}' in combo.mana:
        return False
    if any(card.quantity != 1 for card in cards):
        return False
    for line in combo.needs.split('\n'):
        line = line.strip()
        if line and not any(pattern.match(line) for pattern in (_NOT_SICK, _LIFE_AT, _HAND_AT, _ONE_MORE, _COUNTERS)):
            return False
    # A base nao guarda em que zona cada carta comeca. Primeiro passo conjurando, descartando ou devolvendo: nao e do campo
    first = next((line.strip() for line in combo.steps.splitlines() if line.strip()), '')
    return not re.match(r'^(?:\d+[.)]\s*)?(?:Cast|Discard|Cycle|Put|Return|Play|Reveal|Exile .+ from your (?:hand|graveyard))\b', first)


def whole(oracles):
    """Os combos (com as cartas) que cabem inteiros neste conjunto de oracle_id. Uma ida ao banco."""
    from collections import Counter
    from combos.models import Combo, ComboCard
    hits = Counter(ComboCard.objects.filter(oracle_id__in=list(oracles)).order_by().values_list('combo_id', flat=True))
    likely = [pk for pk, count in hits.items() if count > 1]
    out = []
    for start in range(0, len(likely), 500):
        for combo in Combo.objects.filter(pk__in=likely[start:start + 500]).prefetch_related('cards'):
            if hits[combo.pk] >= combo.size:
                out.append(combo)
    return out


@lru_cache(maxsize=64)
def _known(game_id, player_id):
    from game.models import GameObject
    rows = GameObject.objects.filter(game_id=game_id, owner_id=player_id, is_token=False).exclude(card=None).values_list(
        'card__oracle_id', 'card__name', 'card__type_line').distinct()
    oracles, permanent = set(), set()
    for oracle, name, type_line in rows:
        oracles.add(oracle)
        front = (type_line or '').split(' // ')[0]
        if 'Instant' not in front and 'Sorcery' not in front:
            permanent.add(name)
    if not oracles:
        return ()
    found = []
    for combo in whole(oracles - {None}):
        cards = list(combo.cards.all())
        if all(card.name in permanent for card in cards) and readable(combo, cards):
            found.append(Loop(combo, cards))
    return tuple(found)


def allowed(view):
    """Mesa so de bots, e quem decide e Bom ou Hard."""
    return view.me in view.seats and all(seat.is_bot for seat in view.seats.values()) and (
        view.seats[view.me].level or view.seat_state().get('level')) in LEVELS


def known(view):
    if '_loops' not in view.__dict__:
        view.__dict__['_loops'] = _known(view.game.id, view.seats[view.me].gp.id) if allowed(view) else ()
    return view.__dict__['_loops']


def _on_field(view):
    out = {}
    for perm in view.of(view.me):
        if not perm.face_down and (perm.name not in out or out[perm.name].tapped):
            out[perm.name] = perm
    return out


def _named(field, names, words):
    """A peca de que a condicao fala: pelo nome inteiro ou pelo primeiro nome ("Marvin")."""
    for name in names:
        if name == words or name.split(',')[0] == words or name.split(' ')[0].rstrip(',') == words:
            return field[name]
    return None


def _met(view, loop, field):
    from .cards import number
    for line in loop.needs:
        match = _NOT_SICK.match(line)
        if match:
            perm = _named(field, loop.names, match.group(1))
            if perm is None or perm.fresh and not perm.has('haste') and not getattr(perm, 'quick', False):
                return False
            continue
        match = _LIFE_AT.match(line)
        if match:
            if view.my.life < int(match.group(1) or match.group(2)):
                return False
            continue
        if _HAND_AT.match(line):
            if not view.hand:
                return False
            continue
        match = _ONE_MORE.match(line)
        if match:
            if not any(perm.is_creature and perm.name not in loop.names and not (match.group(1) and perm.is_token) for perm in view.of(view.me)):
                return False
            continue
        match = _COUNTERS.match(line)
        perm = _named(field, loop.names, match.group(1)) if match else None
        least = number(match.group(2)) if match else None
        if perm is None or not least or int(perm.counters.get(match.group(3)) or 0) < least:
            return False
    return True


def ready(view, first_main=True):
    """Os combos com tudo em campo, desvirado e com as condicoes cumpridas."""
    field = _on_field(view)
    out = []
    for loop in known(view):
        if not loop.names <= field.keys():
            continue
        parts = [field[name] for name in loop.names]
        if any(perm.tapped or perm.locked for perm in parts) or any(not field[name].is_commander for name in loop.commanders):
            continue
        if not first_main and any('planeswalker' in perm.info.types for perm in parts):
            continue                # a lealdade deste turno ja pode ter sido usada
        if _met(view, loop, field):
            out.append(loop)
    return out


# ---------------------------------------------------------------- com o que se ganha
def _payable(cost, colors):
    return all(symbol.isdigit() or symbol == 'C' and 'C' in colors or symbol in colors or 'X' == symbol for symbol in re.findall(r'\{([^}]+)\}', cost or ''))


def _only_mana(ability, colors):
    return ability.kind == 'activated' and bool(ability.mana) and _payable(ability.mana, colors) and not (
        ability.tap or ability.sac or ability.exile or ability.remove or ability.costs or ability.life or ability.need) and 'once' not in ability.text.lower()


def _burns(ability):
    return any(effect.kind in ('damage', 'drain', 'hurt') and effect.to in ('', 'any', 'player', 'each_opp', 'opp', 'opponent') and effect.kind != 'hurt'
               for effect in ability.effects)


def kills_with_mana(info, colors, casting=False):
    """Com mana sem fim, esta carta sozinha acaba com a mesa? ({1}: 1 de dano; Walking Ballista)"""
    from .cards import X_MARK
    if casting and not _payable(info.mana_cost, colors):
        return False
    grows = info.etb_counters == X_MARK or any(
        _only_mana(ability, colors) and any(effect.kind == 'counters' and effect.on == 'self' for effect in ability.effects) for ability in info.abilities)
    for ability in info.abilities:
        if not _burns(ability):
            continue
        if _only_mana(ability, colors):
            return True
        if grows and ability.remove and ability.remove[0] == '+1/+1' and not (ability.tap or ability.sac or ability.costs or ability.life) and _payable(ability.mana, colors):
            return True
    return False


def draws_with_mana(info, colors):
    """Com mana sem fim, compra sem fim: a carta se desvira e compra (Staff of Domination)."""
    untaps = any(_only_mana(ability, colors) and any(effect.kind == 'untap' and effect.on == 'self' for effect in ability.effects) for ability in info.abilities)
    return any(any(effect.kind == 'draw' for effect in ability.effects) and not (ability.sac or ability.remove or ability.costs or ability.life or ability.exile)
               and _payable(ability.mana, colors) and (untaps or _only_mana(ability, colors)) for ability in info.abilities)


def way_to_win(view, colors, draws):
    """O nome da carta que transforma a mana sem fim em vitoria (e se foi preciso comprar o deck), ou ''."""
    from .view import library_cards
    field = [perm for perm in view.of(view.me) if not perm.face_down]
    for perm in field:
        if kills_with_mana(perm.info, colors):
            return perm.name
    for card in view.hand:
        if card.info.playable and kills_with_mana(card.info, colors, True):
            return card.name
    if draws:
        for card in library_cards(view):
            if card.info.playable and kills_with_mana(card.info, colors, True):
                return card.name
    return ''


# ---------------------------------------------------------------- execucao
def _rank(loop):
    results = loop.results
    return (bool(results & _WIN), bool(results & _MANA.keys()) and bool(results & _DRAW), bool(results & _MANA.keys()), bool(results & _DRAW), -len(loop.names))


def step(turn, first_main=True):
    """Fecha um combo, se der. True se fez algo."""
    from .mana import pay_cost
    view = turn.view()
    done = set(turn.me.get('loops') or ())
    for loop in sorted(ready(view, first_main), key=_rank, reverse=True):
        if loop.key in done or not loop.results & (_WIN | _DRAW | _MANA.keys()) and view.my.life >= 200:
            continue
        field = _on_field(view)
        parts = [field[name] for name in sorted(loop.names)]
        done.add(loop.key)
        turn.save(loops=sorted(done))
        if loop.mana and not pay_cost(turn.actor, turn.game, loop.mana, parts[0].name, turn.keep_life, exclude=[perm.id for perm in parts]):
            continue
        _apply(turn, view, loop, parts)
        return True
    return False


def _apply(turn, view, loop, parts):
    told = []
    colors = ''.join(sorted({color for name in loop.results & _MANA.keys() for color in _MANA[name]}))
    draws = bool(loop.results & _DRAW)
    if colors and not draws:
        draws = any(draws_with_mana(card.info, colors) for card in [perm for perm in view.of(view.me) if not perm.face_down])
    win = bool(loop.results & _WIN)
    if not win and colors:
        name = way_to_win(view, colors, draws)
        if name:
            win = True
            told.append('mana sem fim%s, e %s acaba com a mesa' % (' e o deck inteiro na mão' if draws and name not in {
                card.name for card in list(view.hand) + view.of(view.me)} else '', name))
    if win:
        for other in view.opponents():
            turn.actor.ok('change_life', {'target_seat': other.seat, 'delta': -max(1, other.life)})
        told = told or ['acaba com a mesa']
    else:
        if loop.results & _LIFE:
            turn.actor.ok('change_life', {'target_seat': turn.seat, 'delta': 200})
            told.append('ganhou 200 de vida')
        if draws:
            count, drawn = min(MOST_DRAWN, view.my.library_count - LEFT_IN_LIBRARY), 0
            for _ in range(max(0, count)):
                result = turn.actor.act('draw_card', {})
                if not (isinstance(result, dict) and result.get('success')):
                    break
                drawn += 1
            told.append('comprou %d cartas' % drawn)
        if colors:
            _fill(turn, colors)
            told.append('mana sem fim neste turno')
    turn.say('%s fechou o combo %s: %s' % (turn.actor.nick, ' + '.join(perm.name for perm in parts), '; '.join(told)), 'manual',
             combo=loop.key, marks=[{'id': perm.id, 'name': perm.name, 'image': perm.image, 'seat': perm.seat} for perm in parts])


def _fill(turn, colors):
    from realtime.consumers import update_table
    seat = str(turn.seat)

    def change(table):
        everyone = dict(table.get('mana') or {})
        mine = dict(everyone.get(seat) or {})
        for color in colors:
            mine[color] = max(ENDLESS, int(mine.get(color) or 0))
        everyone[seat] = mine
        table['mana'] = everyone
    update_table(turn.game.id, change)


# ---------------------------------------------------------------- montar o combo
def finisher(view, plays):
    """A jogada que poe em campo a ultima peca de um combo, ou None."""
    loops = known(view)
    if not loops:
        return None
    field = _on_field(view)
    best = None
    for play in plays:
        if play.kind != 'cast' or play.perm.name in field:
            continue
        for loop in loops:
            if play.perm.name in loop.names and loop.names - field.keys() == {play.perm.name}:
                if best is None or _rank(loop) > best[0]:
                    best = (_rank(loop), play)
    return best[1] if best else None


def wishes(view):
    """{nome da carta: quanto a mais ela vale numa busca}: a que fecha um combo, e a que deixa faltando uma."""
    if '_wishes' in view.__dict__:
        return view.__dict__['_wishes']
    out = {}
    loops = known(view)
    if loops:
        have = set(_on_field(view)) | {card.name for card in view.hand} | {card.name for card in view.command}
        for loop in loops:
            lacks = loop.names - have
            for name in lacks:
                worth = {1: 8.0, 2: 2.5}.get(len(lacks), 0.0)
                out[name] = max(out.get(name, 0.0), worth)
    view.__dict__['_wishes'] = out
    return out


def pieces(view):
    """Os ids das pecas que nao devem ir para o ataque: combo inteiro ou faltando uma so, com o que ja esta na mao."""
    loops = known(view)
    if not loops:
        return frozenset()
    field = _on_field(view)
    have = set(field) | {card.name for card in view.hand}
    return frozenset(field[name].id for loop in loops if len(loop.names - have) <= 1 for name in loop.names & field.keys())
