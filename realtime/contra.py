"""CONTRA: o efeito da carta de quem joga aplicado no que e do bot.

Contra a maquina nao ha a quem pedir: a mesa aplica. O caminho principal continua sendo o lembrete do assistente
(engine/assist/board.py), que le o efeito e pergunta o alvo. Aqui fica o que falta para nenhuma carta terminar sem saida:

    lines_of / hints   as linhas de cada permanente que o menu oferece resolver, com o efeito dito em portugues curto
    guess              o que uma linha faz com carta ou jogador do outro, quando o leitor estrito nao a aceitou inteira
                       (usa os leitores de realtime/pedidos_texto.py: nao ha um segundo leitor)
    contra_options     as cartas e os jogadores bots que servem, com os avisos (ward, indestrutivel...)
    contra_apply       aplica a escolha (uma entrada do desfazer)
    hold / release / turn_over   "ate esta carta sair do campo" e "ate o fim do turno": a mesa desfaz sozinha

So mexe em carta e em assento de bot. Mao e biblioteca do bot nunca vao para a tela: so quantas cartas ha.
As ligacoes moram em Game.table_state['presos']: {id da carta que prende: [{'id', 'how', 'seat', 'turn'}]}.
"""
import logging
import random
import re
from functools import lru_cache

from engine.assist import effects as E
from engine.assist import triggers as T
from engine.assist.board import MANUAL_TITLE
from engine.assist.reader import front_types, lines

from . import pedidos_texto as P

log = logging.getLogger('realtime')

ACTIONS = {'contra_options', 'contra_apply'}
UNDO = {'contra_apply': 'aplicar efeito no bot'}
CARD_OPS = ('exile', 'destroy', 'bounce', 'control', 'tap', 'untap', 'sacrifice', 'damage', 'shrink', 'counter', 'top', 'bottom', 'shuffle', 'goad')
GRAVE_OPS = ('grave', 'raise')      # 'raise': do cemiterio do bot para o meu campo
SEAT_OPS = ('hurt', 'lose', 'discard', 'random', 'mill', 'exile_top', 'edict')
NEEDS_N = ('damage', 'shrink', 'counter') + SEAT_OPS
MAX_TARGETS = 60
KEY = 'presos'
_HEAD = re.compile(r'^(?:[A-Z][^.]{0,40} \u2014 )?(?:When|Whenever|At the beginning|At end)\b')      # com ou sem nome antes ("Nitro-9 \u2014 ")

WHEN = {
    T.ENTERS_SELF: 'ao entrar', T.ENTERS: 'quando outra entra', T.CAST: 'ao conjurar mágica', T.DRAW: 'ao comprar carta',
    T.ATTACKS_SELF: 'ao atacar', T.ATTACKS: 'no ataque', T.ATTACKED: 'quando atacam você', T.ATTACHED_ATTACKS: 'no ataque da criatura',
    T.ATTACHED_DIES: 'quando a criatura morre', T.DIES_SELF: 'ao morrer', T.DIES: 'quando outra morre', T.LEAVES_SELF: 'ao sair do campo',
    T.GRAVE_SELF: 'ao ir para o cemitério', T.GAIN_LIFE: 'ao ganhar vida', T.LOSE_LIFE: 'ao perder vida', T.HIT_SELF: 'dano de combate',
    T.HIT_ATTACHED: 'dano de combate da criatura', T.HIT: 'dano de combate', T.HIT_ME: 'dano em você', T.CAST_SELF: 'ao ser conjurada',
    T.DISCARD: 'no descarte', T.COUNTERS_SELF: 'ao receber marcador', T.COUNTERS: 'ao pôr marcador', T.TAPPED_SELF: 'ao ser virada',
    T.UNTAPPED_SELF: 'ao ser desvirada', T.SACRIFICE: 'no sacrifício', T.LEAVES: 'quando outra sai', T.GRAVE: 'quando outra vai ao cemitério',
    T.CREATED: 'ao criar ficha', T.GRAVE_OUT: 'ao sair carta do cemitério', T.SEARCH: 'na busca', T.LEVELED: 'ao subir de nível',
}
PHASES = {'upkeep': 'na manutenção', 'draw': 'na compra', 'main1': 'na fase principal', 'combat_begin': 'no início do combate',
          'main2': 'na segunda fase principal', 'end': 'na etapa final'}
OP_SAID = {
    'exile': 'exilar', 'destroy': 'destruir', 'bounce': 'devolver para a mão', 'control': 'tomar o controle', 'tap': 'virar', 'untap': 'desvirar',
    'sacrifice': 'fazer sacrificar', 'damage': 'causar dano', 'shrink': 'dar -N/-N', 'counter': 'pôr marcador', 'top': 'pôr no topo da biblioteca',
    'bottom': 'pôr no fundo da biblioteca', 'shuffle': 'embaralhar na biblioteca', 'hurt': 'causar dano ao jogador', 'lose': 'tirar vida',
    'discard': 'fazer descartar', 'random': 'fazer descartar ao acaso', 'mill': 'triturar', 'exile_top': 'exilar do topo da biblioteca',
    'edict': 'fazer sacrificar', 'goad': 'incitar', 'grave': 'exilar do cemitério', 'raise': 'pegar do cemitério',
}


def _c():
    from . import consumers
    return consumers


def _p():
    from . import pedidos
    return pedidos


# ---------------------------------------------------------------- o que a linha faz com o outro
_WHO = r"(?:each opponent|each player|each other player|that player|defending player|target player|target opponent|an opponent|they|its controller|each of (?:your|those) opponents|that opponent)"
_NUM = r"(X|\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|that many|that much|half)"
_SEAT_RULES = (
    ('random', re.compile(_WHO + r' (?:may )?discards? ' + _NUM + r' cards? at random', re.I)),
    ('discard', re.compile(r'(?:' + _WHO + r'|player) (?:may )?discards? ' + _NUM + r'\b', re.I)),
    ('discard', re.compile(r'(?:' + _WHO + r")(?:'s)? discards? (?:their hand|that card)()", re.I)),
    ('mill', re.compile(r'(?:' + _WHO + r') mills? ' + _NUM + r'\b', re.I)),
    ('exile_top', re.compile(r"exiles? (?:the top|cards from the top)(?: " + _NUM + r")? ?(?:cards? )?of (?!your)", re.I)),
    ('lose', re.compile(r'(?:' + _WHO + r') (?:each )?loses? (?:' + _NUM + r' life|' + r'life|their life|half)', re.I)),
    ('hurt', re.compile(r'deals? (?:' + _NUM + r' )?(?:damage )?(?:[^.]{0,60}?)\bto (?:any target|any other target|(?:up to one )?' + _WHO + r')', re.I)),
    ('edict', re.compile(r'(?:' + _WHO + r') sacrifices? ' + _NUM + r'\b', re.I)),
    ('raise', re.compile(r"\b(?:put|return|cast) (?:up to \w+ )?target [^.]*?cards? [^.]*?from (?:a|that player's|defending player's|an opponent's|target opponent's) graveyard(?! to (?:its|your))", re.I)),
    ('grave', re.compile(r"exile (?:up to \w+ )?(?:target |all |each )?[^.]*?(?:from (?:a|that player's|defending player's|target player's|an opponent's|each opponent's|a single)|(?:player|opponent)'s) graveyards?|exile[^.]*from graveyards|exile all graveyards", re.I)),
)
# quando o leitor de alvos nao reconheceu a carta pedida, ao menos a operacao ja vem marcada
_CARD_RULES = (
    ('control', re.compile(r"\b(?:gains? control of|exchange control of)(?! ~)", re.I)),
    ('destroy', re.compile(r'\bdestroys? (?!~)', re.I)),
    ('bounce', re.compile(r"\breturns? [^.]*?(?:to (?:its|their) owners?'?s? hands?)", re.I)),
    ('exile', re.compile(r'\bexiles? (?!~|the top|cards? from the top|it\b|that card|all graveyards)(?![^.,]*(?:graveyard|library|your hand))', re.I)),
    ('sacrifice', re.compile(r'\bplayer chooses [^.]*sacrifices', re.I)),
    ('tap', re.compile(r"(?<!un)\btap (?:up to|target|all|each|any)", re.I)),
    ('shrink', re.compile(r'gets? -(\d+|X)/-(?:\d+|X)', re.I)),
    ('damage', re.compile(r'\bdeals? (?:' + _NUM + r' )?damage[^.]*? to (?:each|up to|target|another|any)[^.]*?(?:creature|planeswalker|permanent)|\bfights? ', re.I)),
    ('counter', re.compile(r'\bputs? ' + _NUM + r' (?:-1/-1|stun) counters?', re.I)),
    ('goad', re.compile(r'\bgoads? (?!~)', re.I)),
)
_EACH_OF = re.compile(r'[^.]*?\b(?:each|all) ((?:other )?[^.]*?\b(?:that player|defending player|your opponents|an opponent|they) controls?)\b', re.I)
_ALL_MINE = re.compile(r'\bgains? control of (?:all|each) ([^.]+)', re.I)
_THEIRS = re.compile(r'\b(?:that player|defending player|that opponent|they)(?: controls?|\b)', re.I)
_TOUCHES = re.compile(r"opponent|that player|defending player|each player|other player|target player|any (?:other )?target|you don't control|\bdestroy|\bexile (?!~|the top|this)|"
                      r"gain control|fight|\btarget (?![^.]{0,70}(?:you control|your graveyard|you own))|goad|\beach (?:other )?creature|\ball (?:other )?[a-z ]*(?:creatures|permanents)", re.I)


def _part(body):
    """O efeito da linha, sem a condicao do gatilho."""
    if not _HEAD.match(body):
        return body
    _, comma, rest = body.partition(', ')
    return rest if comma else body


@lru_cache(maxsize=4096)
def guess(name, type_line, raw):
    """((op, quantidade ou None, marcador, Group ou None, todas de uma vez?), ...) na ordem do texto, sem repetir."""
    row = next(iter(lines(raw or '', name)), None)
    if row is None:
        return ()
    said = re.sub(r'"[^"]*"', '""', _part(row.body))
    found = []
    for aim in P.aims(name, type_line, raw):
        if aim.op in CARD_OPS:
            found.append((0, (aim.op, aim.n, aim.counter, aim.group, False)))
    for sweep in P.sweeps(name, type_line, raw):
        if sweep.op in CARD_OPS and not sweep.pick:
            found.append((1, (sweep.op, sweep.n, sweep.counter, sweep.group, True)))
    every = _ALL_MINE.search(said)
    if every:
        group = P.group_of(every.group(1), many=True)
        found.append((1, ('control', None, '', group, group is not None)))
    have = {item[1][0] for item in found}
    for op, pattern in _CARD_RULES:
        match = pattern.search(said)
        if match and op not in have:
            n = P.amount(match.group(1)) if match.groups() else None
            whole = _EACH_OF.match(said[match.start():]) if op != 'control' else None      # "...to each creature that player controls"
            group = P.group_of(whole.group(1), many=True) if whole else None
            found.append((2 + match.start(), (op, n, '-1/-1' if op == 'counter' and '-1/-1' in match.group(0) else 'stun' if op == 'counter' else '',
                                              group, group is not None)))
    for op, pattern in _SEAT_RULES:
        match = pattern.search(said)
        if match and op not in have and not (op == 'discard' and any(item[1][0] == 'random' for item in found)):
            found.append((2 + match.start(), (op, P.amount(match.group(1)) if match.groups() else None, '', None, False)))
    out, seen = [], set()
    for _, item in sorted(found, key=lambda pair: pair[0]):
        if item[0] not in seen:
            seen.add(item[0])
            out.append(item)
    return tuple(out[:6])


def touches(text):
    """A linha mexe com o outro lado da mesa? (para o lembrete sem efeito lido oferecer o conjunto pronto)"""
    return bool(_TOUCHES.search(_part(re.sub(r'\([^()]*\)', '', text or ''))))


def _short(text, most=64):
    text = text.strip()
    return text if len(text) <= most else text[:most].rsplit(' ', 1)[0].rstrip(',.;') + '...'


def guess_said(found):
    """'exilar, causar dano', ou '' quando nada foi reconhecido."""
    return ' e '.join(OP_SAID[item[0]] + (' (todas)' if item[4] else '') for item in found[:2])


@lru_cache(maxsize=4096)
def lines_of(name, type_line, text):
    """((linha, rotulo, a mesa le o efeito?), ...) do que o menu da carta oferece resolver."""
    if any(kind in ('Instant', 'Sorcery') for kind in front_types(type_line)):
        return ()
    triggers = {}
    for trigger in T.every_trigger(name, type_line, text):
        kept = triggers.get(trigger.line)
        if kept is None or not (kept.effects or kept.modes) and (trigger.effects or trigger.modes):
            triggers[trigger.line] = trigger
    out = []
    for row in lines(text, name):
        trigger = triggers.get(row.index)
        if trigger is None and not row.chapters and not _HEAD.match(row.body):
            continue
        when = ''
        effects = ()
        if trigger is not None:
            when = PHASES.get(trigger.phase, '') if trigger.event == T.PHASE else WHEN.get(trigger.event, '')
            effects = trigger.effects
        elif row.chapters:
            when = 'capítulo ' + ', '.join(['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII'][item] if item < 9 else str(item) for item in row.chapters)
            effects = E.read(row.body, that_player=2)['effects']
        said = ' e '.join(filter(None, (E.describe(effect) for effect in effects)))
        if trigger is not None and trigger.modes:
            said = 'escolher uma opção'
        read = bool(said)
        if not said and touches(row.body):
            said = guess_said(guess(name, type_line, row.raw)) or 'aplicar no bot'
        label = ': '.join(filter(None, (when, said)))
        out.append((row.index, _short(label or 'ver o que faz'), read))
    return tuple(out)


def hints(objects, cards, seat_of, seat_flags, found):
    """Acrescenta em `found` (board.hints) o que o menu oferece contra o bot: 'e' = linhas a resolver, 'g' = aplicar a mao."""
    from engine.assist import board
    if not any(item.get('bot') for item in seat_flags.values()):
        return found
    for obj in objects:
        if obj.zone != 'battlefield' or obj.is_face_down:
            continue
        mine = seat_flags.get(seat_of.get(obj.controller_id)) or {}
        if mine.get('bot') or not mine.get('triggers'):
            continue
        info = board.face(obj, cards.get(obj.card_id) if obj.card_id else None)
        if not (info['text'] or '').strip() or 'Basic' in front_types(info['type_line']):
            continue
        entry = found.setdefault(str(obj.id), {})
        rows = lines_of(info['name'], info['type_line'], info['text'])
        if rows:
            entry['e'] = [[line, label] for line, label, _ in rows]
        entry['g'] = 1
    return found


def mark(rows, seat_flags):
    """Lembrete sem efeito pronto que mexe com o outro: 'vs' diz o que a mesa oferece aplicar no bot."""
    if not any(item.get('bot') for item in seat_flags.values()):
        return rows
    for row in rows:
        if row.get('m') != 'triggers' or row.get('ask') or row.get('ctr') or row.get('fx') or row.get('modes'):
            continue
        by_hand = row.get('title') == MANUAL_TITLE
        if by_hand or touches(row.get('text')):
            row['vs'] = guess_said(guess(row.get('name') or '', '', row.get('text') or '')) or 'escolher o que fazer'
    return rows


# ---------------------------------------------------------------- o que prende e o que volta
def held(table):
    saved = (table or {}).get(KEY)
    return {str(key): [dict(item) for item in items if isinstance(item, dict)] for key, items in saved.items()
            if isinstance(items, list)} if isinstance(saved, dict) else {}


def hold(game, source_id, object_id, how, seat):
    """how: 'exile' (volta ao campo quando a fonte sair), 'control' (devolve quando ela sair) ou 'eot' (devolve no fim do turno)."""
    def change(table):
        saved = held(table)
        saved.setdefault(str(source_id), []).append({'id': str(object_id), 'how': how, 'seat': seat, 'turn': game.turn_number})
        table[KEY] = saved
    _c().update_table(game.id, change)


def _take(game_id, wanted):
    """Tira de `presos` (e devolve) o que wanted(fonte, item) aceitar."""
    def change(table):
        saved, out, kept = held(table), [], {}
        for key, items in saved.items():
            for item in items:
                if wanted(key, item):
                    out.append(item)
                else:
                    kept.setdefault(key, []).append(item)
        if out:
            table[KEY] = kept
        return out
    return _c().update_table(game_id, change) or []


def _give_back(game, items):
    from game.models import GameObject, GamePlayer
    from engine.bot import seats as S
    from engine.bot.seats import is_bot_gp
    names = []
    for item in items:
        obj = GameObject.objects.select_related('card', 'owner__player').filter(id=item['id'], game=game).first()
        if obj is None:
            continue
        name = _c().public_name(obj)
        if item['how'] == 'exile':
            if obj.zone != 'exile':
                continue        # ja saiu do exilio por outro caminho
            to = obj.owner
            move = {'object_id': str(obj.id), 'zone': 'battlefield', 'put': True}
        else:
            to = GamePlayer.objects.select_related('player').filter(game=game, seat_position=item.get('seat')).first()
            if obj.zone != 'battlefield' or to is None or obj.controller_id == to.id or not to.is_alive:
                continue
            move = {'object_id': str(obj.id), 'zone': 'battlefield', 'target_seat': to.seat_position}
        _p().Hands.of(game, to).do('move_card', move, soft=True)
        if is_bot_gp(to.id):
            S.mark_fresh(game.id, to.seat_position, [str(obj.id)])
        names.append('%s (de %s)' % (name, to.player.nickname))
    return names


def release(game, source_id):
    """A permanente saiu do campo: o que ela prendia volta. Chamado por consumers.release_links."""
    items = _take(game.id, lambda key, item: key == str(source_id) and item['how'] != 'eot')
    names = _give_back(game, items)
    if names:
        _say(game, 'Voltou ao campo, porque a carta que prendia saiu: ' + ', '.join(names))


def turn_over(game_id):
    """O turno virou: o que foi tomado "ate o fim do turno" volta para quem controlava."""
    from game.models import Game
    game = Game.objects.filter(id=game_id).first()
    if game is None:
        return
    from engine.bot import limits
    limits.turn_over(game)
    if not held(game.table_state):
        return
    turn = game.turn_number
    names = _give_back(game, _take(game_id, lambda key, item: item['how'] == 'eot' and item.get('turn') != turn))
    if names:
        _say(game, 'Fim do turno, voltou para quem controlava: ' + ', '.join(names))


def _say(game, text):
    from game.models import GameAction
    GameAction.objects.create(game=game, action_type='manual', data={'contra': True}, display_text=text[:250],
                              turn_number=game.turn_number, phase=game.current_phase)


# ---------------------------------------------------------------- a parte do bot
def bot_does(game, holder, read):
    """O bot faz a parte dele (compra, tritura, descarta, sacrifica, exila do topo), na hora. Devolve as cartas exiladas do topo."""
    from engine.assist import board
    from engine.bot.actor import Actor
    from engine.bot.brains import brain_for, perm_value
    from engine.bot.effects import fresh as bot_view
    from game.models import GameObject
    hands = Actor(game.id, holder).consumer._assistentes_run
    out = []
    if read.word == 'draw':
        for _ in range(read.amount):
            if not hands('draw_card', {}).get('success'):
                break
    elif read.word == 'mill':
        hands('mill', {'count': read.amount})
    elif read.word == 'discard':
        view = bot_view(game.id, holder.seat_position)
        for card in brain_for(holder.player.bot_level).discards(view, min(read.amount, len(view.hand))):
            hands('move_card', {'object_id': str(card.id), 'zone': 'graveyard'})
    elif read.word == 'discard_random':
        ids = list(GameObject.objects.filter(game=game, owner=holder, zone='hand').values_list('id', flat=True))
        for ident in random.sample(ids, min(read.amount, len(ids))):
            hands('move_card', {'object_id': str(ident), 'zone': 'graveyard'})
    elif read.word == 'exile_top':
        top = GameObject.objects.filter(game=game, owner=holder, zone='library').order_by('zone_position')
        for ident in list(top.values_list('id', flat=True)[:read.amount]):
            if hands('move_card', {'object_id': str(ident), 'zone': 'exile'}).get('success'):
                out.append(str(ident))
    elif read.word == 'sacrifice':
        for _ in range(read.amount):
            view = bot_view(game.id, holder.seat_position)
            able = {card['id'] for card in board.aim_choices(game, holder, E.own_part(read), limit=None)}
            mine = [perm for perm in view.field if str(perm.id) in able]
            if not mine:
                break
            least = min(mine, key=perm_value)
            hands('move_card', {'object_id': str(least.id), 'zone': 'command' if least.is_commander and not game.is_limited else 'graveyard'})
    return out


def play_reminders(game, seat, source, ids, keep):
    """"Voce pode jogar a carta exilada": um lembrete por carta, que joga do exilio do outro para o meu campo."""
    from engine.assist import board
    from game.models import GameObject
    fresh = []
    info = board.face(source) if source is not None else {'name': 'Efeito', 'image': ''}
    for obj in GameObject.objects.select_related('card', 'owner__player').filter(id__in=ids, game=game, zone='exile'):
        name = _c().public_name(obj)
        fresh.append(board._reminder(
            'triggers', seat, game.turn_number, source.id if source is not None else obj.id, {'name': name, 'image': board.face(obj)['image']},
            'Exilada por %s' % info['name'], 'Você pode jogar esta carta%s. Pague o custo dela antes, se o texto não diz que é de graça.' % (
                ' enquanto o texto deixar' if keep else ' neste turno'), 'play|%s' % obj.id, False,
            fx=[{'kind': E.PLAY_EXILED, 'amount': 1, 'aim': E.THAT_CARD, 'card': str(obj.id), 'said': 'jogar %s' % name}], keep=keep))
    if fresh:
        _c().update_table(game.id, lambda table: board.merge_reminders(table, fresh, game.turn_number))


# ---------------------------------------------------------------- acoes
def handle(consumer, action, data, game, gp):
    from django.db import transaction
    refuse = _p().refuse
    from engine.bot.seats import is_bot_gp
    if not gp.is_alive:
        return refuse('out', 'Você já saiu desta partida.')
    if is_bot_gp(gp.id):
        return refuse('bot', 'Só quem joga usa isto.')
    try:
        with transaction.atomic():
            return HANDLERS[action](consumer, data if isinstance(data, dict) else {}, game, gp)
    except _p().Refused as error:
        return refuse('failed', str(error) or 'Não deu para aplicar.')


def _source(game, gp, data):
    """(carta, linha crua) de onde vem o efeito; a carta pode ja ter saido do campo."""
    from engine.assist import board
    obj = _p().source_of(game, gp, data.get('source_id')) if data.get('source_id') else None
    if obj is None:
        return None, None, ''
    info = board.face(obj)
    if obj.is_face_down:
        return obj, dict(info, name=_c().public_name(obj), text='', type_line=''), ''
    line = _c().to_int(data.get('line'), -1, -1, 500)
    row = next((item for item in lines(info['text'], info['name']) if item.index == line), None)
    return obj, info, row.raw if row is not None else ''


def _bots(game):
    return [gp for gp in game.players.select_related('player').filter(is_alive=True).order_by('seat_position') if gp.player.is_bot]


def options(consumer, data, game, gp):
    """Onde o efeito pode cair: as cartas e os jogadores bots. Nada da mao nem da biblioteca alem da contagem."""
    from engine.assist import board
    from game.models import GameObject
    p = _p()
    obj, info, raw = _source(game, gp, data)
    if obj is None:
        return p.refuse('gone', 'Essa carta não está mais na mesa.')
    found = guess(info['name'], info['type_line'], raw) if raw else ()
    if not raw:
        # aberto sem linha: vale o que a carta inteira sabe fazer
        for row in lines(info['text'], info['name']):
            found += tuple(item for item in guess(info['name'], info['type_line'], row.raw) if item[0] not in {had[0] for had in found})
        found = found[:6]
    # aberto de um lembrete: de quem foi o acontecimento e de quanto ("that player", "that much damage")
    rem = next((item for item in ((game.table_state or {}).get('assist_rem') or {}).get(str(gp.seat_position)) or []
                if isinstance(item, dict) and item.get('id') == data.get('rem')), {})
    bots = _bots(game)
    seats = {item.seat_position for item in bots}
    low = raw.lower() if raw else (info['text'] or '').lower()
    ev = rem.get('ev') if rem.get('ev') in seats and _THEIRS.search(low) else None
    hint = rem.get('amt') if re.search(r'that (?:much|many)', low) else None
    view = p.view_of(game)
    cards = []
    images = {str(item.id): item for item in GameObject.objects.select_related('card').filter(
        game=game, zone='battlefield', controller__in=bots)}
    for perm in view.field:
        real = images.get(str(perm.id))
        if perm.seat not in seats or real is None:
            continue
        shown = board.face(real) if not real.is_face_down else {'name': 'Carta virada para baixo', 'image': ''}
        warn = p.notes_of(perm, 'exile')
        cards.append({'id': str(perm.id), 'seat': perm.seat, 'name': shown['name'], 'image': shown['image'],
                      'land': bool('land' in perm.types and not perm.is_creature), 'creature': bool(perm.is_creature),
                      'warn': '; '.join(warn), 'solid': bool(not perm.face_down and perm.has('indestructible')),
                      'commander': bool(real.is_commander), 'token': bool(real.is_token),
                      'fit': [index for index, item in enumerate(found) if item[0] in CARD_OPS and (item[3] is None or P.fits(item[3], perm, gp.seat_position))
                              and (ev is None or perm.seat == ev)]})
    graves = GameObject.objects.select_related('card').filter(game=game, zone='graveyard', owner__in=bots, is_token=False).order_by('zone_position')
    grave = [{'id': str(item.id), 'seat': next(b.seat_position for b in bots if b.id == item.owner_id), 'name': board.face(item)['name'],
              'image': board.face(item)['image']} for item in graves[:200]]
    count = lambda holder, zone: GameObject.objects.filter(game=game, owner=holder, zone=zone).count()   # noqa: E731
    power = board.power_of(game, obj) if obj.zone == 'battlefield' and 'Creature' in info['type_line'] else None
    if hint is None and re.search(r"equal to (?:its|~'s|this creature's) power", low):
        hint = power
    return {'success': True, 'private': True, 'source_id': str(obj.id), 'line': data.get('line'), 'name': info['name'], 'image': info['image'],
            'text': raw or (info['text'] or ''), 'cards': cards, 'grave': grave, 'ev': ev,
            'seats': [{'seat': b.seat_position, 'life': b.life, 'hand': count(b, 'hand'), 'library': count(b, 'library')} for b in bots],
            'ops': [{'op': op, 'n': n or hint, 'counter': counter, 'all': every} for op, n, counter, _, every in found],
            'what': (re.search(r'sacrifices? [^.]*?(creature|permanent|artifact|enchantment|land|planeswalker)', low) or [None, 'creature'])[1],
            'until': 'exile' if 'until' in low and 'leaves the battlefield' in low else '', 'eot': 'until end of turn' in low,
            'play': 'turn' if re.search(r'you may (?:play|cast)[^.]*this turn|until end of turn, you may (?:play|cast)', low)
                    else 'keep' if re.search(r'you may (?:play|cast)', low) else ''}


def _warnings(op, chosen, view, me, n):
    said = []
    for obj in chosen:
        notes = [note for note in _p().notes_of(view.perm(obj.id), op, None, me, n) if not note.startswith(('sobrevive', 'confira'))]
        if notes:
            said.append('%s %s' % (_c().public_name(obj), ' e '.join(notes)))
    return said


def apply(consumer, data, game, gp):
    from engine.assist import board
    from engine.bot.seats import is_bot_gp
    from game.models import GameObject
    p, c = _p(), _c()
    op = data.get('op')
    if op not in CARD_OPS + SEAT_OPS + GRAVE_OPS:
        return p.refuse('bad', 'Escolha o que fazer.')
    source, info, raw = _source(game, gp, data)
    from_name = info['name'] if info else c.clean_text(data.get('name'), 60) or 'um efeito'
    n = p.number_of(data)
    if op in NEEDS_N and n is None:
        return p.refuse('number', 'Diga a quantidade.')
    me = gp.seat_position
    done = []
    if op in SEAT_OPS:
        seats = data.get('seats') if isinstance(data.get('seats'), list) else []
        holders = [item for item in _bots(game) if item.seat_position in seats]
        if not holders or len(holders) != len(set(map(str, seats))):
            return p.refuse('target', 'Escolha o jogador.')
        word = {'random': 'discard_random', 'edict': 'sacrifice'}.get(op, op)
        exiled = []
        with p.bots_watching(game):
            for holder in holders:
                who = holder.player.nickname
                if op in ('hurt', 'lose'):
                    said = '%s %s' % (who, 'levou %d de dano' % n if op == 'hurt' else 'perdeu %d de vida' % n)
                    p.log_line(game, gp, '%s aplicou %s: %s' % (gp.player.nickname, from_name, said), {'op': op})
                    p.Hands.of(game, gp).do('change_life', {'target_seat': holder.seat_position, 'delta': -n})
                else:
                    said = '%s %s' % (who, {'discard': 'descarta %d', 'random': 'descarta %d ao acaso', 'mill': 'tritura %d',
                                            'exile_top': 'exila %d do topo', 'edict': 'sacrifica %d'}[op] % n)
                    p.log_line(game, gp, '%s aplicou %s: %s' % (gp.player.nickname, from_name, said), {'op': op})
                    what = data.get('what') if data.get('what') in ('creature', 'permanent', 'artifact', 'enchantment', 'land', 'planeswalker') else 'creature'
                    exiled += bot_does(game, holder, E.Effect(E.PEOPLE, n, word=word, aim='target %s you control' % what if op == 'edict' else ''))
                done.append(said)
        if exiled and data.get('play') in ('turn', 'keep'):
            play_reminders(game, me, source, exiled, data['play'] == 'keep')
    else:
        ids = [item for item in data.get('targets') or [] if p.valid(item)] if isinstance(data.get('targets'), list) else []
        ids = list(dict.fromkeys(ids))[:MAX_TARGETS]
        zone = 'graveyard' if op in GRAVE_OPS else 'battlefield'
        found = {str(item.id): item for item in GameObject.objects.select_related('card', 'owner__player', 'controller__player').filter(
            id__in=ids, game=game, zone=zone)}
        chosen = [found[item] for item in ids if item in found]
        if not chosen:
            return p.refuse('target', 'Escolha a carta.')
        if len(chosen) != len(ids):
            return p.refuse('stale', 'Uma das cartas já saiu do lugar. Escolha de novo.')
        if any(not is_bot_gp(item.owner_id if op in GRAVE_OPS else item.controller_id) for item in chosen):
            return p.refuse('not_bot', 'Só dá para aplicar assim em carta de bot. De outra pessoa, peça a ela.')
        until = data.get('until') if data.get('until') in ('leaves', 'eot') else ''
        if until == 'leaves' and op in ('exile', 'control') and (source is None or source.zone != 'battlefield'):
            return p.refuse('source', '%s já saiu do campo: o efeito que dura enquanto ela fica não acontece.' % from_name)
        if op not in GRAVE_OPS and data.get('ok') is not True:
            warned = _warnings(op, chosen, p.view_of(game), me, n)
            if warned:
                return p.refuse('warn', '; '.join(warned[:4]) + '.')
        with p.bots_watching(game):
            if op == 'goad' and any(not getattr(p.view_of(game).perm(str(obj.id)), 'is_creature', False) for obj in chosen):
                return p.refuse('target', 'Só criatura pode ser incitada.')
            if op == 'goad':
                from engine.bot import limits
                limits.goad(game.id, [str(obj.id) for obj in chosen], me, game.turn_number)
                names = ', '.join(c.public_name(obj) for obj in chosen[:6])
                p.log_line(game, gp, '%s aplicou %s: incitou %s. Até o próximo turno de %s, %s de atacar, e outro jogador se puder' % (
                    gp.player.nickname, from_name, names, gp.player.nickname, 'tem' if len(chosen) == 1 else 'têm'), {'op': op})
                done.append('incitou %s' % names)
                chosen = []
            for obj in chosen:
                name = c.public_name(obj)
                if op == 'grave':
                    p.Hands.of(game, gp).do('move_card', {'object_id': str(obj.id), 'zone': 'exile'})
                    done.append('exilou %s do cemitério' % name)
                    continue
                if op == 'raise':
                    p.Hands.of(game, gp).do('move_card', {'object_id': str(obj.id), 'zone': 'battlefield', 'target_seat': me, 'put': True})
                    done.append('pôs %s no seu campo' % name)
                    continue
                obj = p.permanent(game, str(obj.id))
                if obj is None:
                    continue       # saiu do campo por causa de uma das outras
                holder, was = obj.controller, obj.controller.seat_position
                ask = {'op': op, 'n': n, 'counter': c.clean_text(data.get('counter'), 30) or '-1/-1', 'src': {'name': from_name}}
                fragile = obj.is_token or obj.is_commander
                done.append(p.apply_ask(game, holder, obj, ask, gp, command=True, riders=False))
                if op == 'exile' and until == 'leaves' and not fragile:
                    hold(game, source.id, obj.id, 'exile', was)
                elif op == 'control' and until:
                    hold(game, source.id if source is not None else obj.id, obj.id, 'eot' if until == 'eot' else 'control', was)
    rem = data.get('rem')
    if isinstance(rem, str) and re.fullmatch(r'[0-9a-f]{12}', rem):
        c.update_table(game.id, lambda table: board.close_reminder(table, me, rem, False, False))
    return {'success': True, 'done': done[:8], 'name': from_name}


HANDLERS = {'contra_options': options, 'contra_apply': apply}
