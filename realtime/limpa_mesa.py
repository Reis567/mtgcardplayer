"""PEDIDOS, limpa-mesa: cada jogador recebe as proprias permanentes atingidas ja marcadas, ajusta e confirma.

Quem resolve a magica abre a limpeza (`wipe_start`). A mesa le o texto e marca, para cada assento, o que
sai; ninguem perde nada sem confirmar as suas (`wipe_confirm`). Texto que o app nao entende: quem resolve
diz o que sai. Jogador ausente nao trava: a limpeza dele espera, e quem abriu pode encerrar o que falta.

    wipes  [{id, by, src, op, n, counter, say, loose, turn, seats: {assento: {items, pick, keep, done, took}}}]
    items  [{id, op, n, on, note, p}]   so permanentes do campo, que a mesa inteira ja ve
"""
import logging

from . import pedidos as A
from . import pedidos_texto as P

log = logging.getLogger('realtime')

ACTIONS = {'wipe_options', 'wipe_start', 'wipe_confirm', 'wipe_end'}
UNDO = {'wipe_start': 'limpar a mesa', 'wipe_confirm': 'confirmar a limpeza da mesa'}
WIPES_KEPT = 4
KINDS = ('creature', 'artifact', 'enchantment', 'planeswalker', 'land', 'nonland', 'permanent')
WHO = ('each', 'opp', 'others')
OPS = ('destroy', 'exile', 'bounce', 'sacrifice', 'damage', 'shrink', 'counter', 'shuffle', 'bottom', 'tap')
SAFE = ('', 'indestrutível', 'não é criatura agora')      # so isto no campo: nada a confirmar
LETHAL = ('damage', 'shrink', 'counter')
KIND_WORDS = {'creature': ('criatura', 'criaturas'), 'artifact': ('artefato', 'artefatos'),
              'enchantment': ('encantamento', 'encantamentos'), 'planeswalker': ('planeswalker', 'planeswalkers'),
              'land': ('terreno', 'terrenos'), 'battle': ('batalha', 'batalhas')}
OP_WORDS = {'destroy': 'destruir', 'exile': 'exilar', 'bounce': 'devolver para a mão', 'sacrifice': 'sacrificar',
            'shuffle': 'embaralhar na biblioteca', 'bottom': 'pôr no fundo da biblioteca', 'tap': 'virar'}
COLORS = {'W': 'brancas', 'U': 'azuis', 'B': 'pretas', 'R': 'vermelhas', 'G': 'verdes'}


# ---------------------------------------------------------------- em portugues
def group_words(group):
    """'criaturas com poder 3 ou mais', 'permanentes que não são terreno'."""
    flt = group.flt
    if flt.types:
        names = [KIND_WORDS.get(kind, (kind, kind))[1] for kind in flt.types]
        said = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' e ' + names[-1]
    else:
        said = 'permanentes'
    bits = []
    if flt.subtypes:
        bits.append('do tipo ' + ' ou '.join(flt.subtypes))
    if group.not_kinds:
        bits.append('que não são ' + ' nem '.join(group.not_kinds))
    barred = [KIND_WORDS.get(kind, ('ficha' if kind == 'token' else kind,))[0] for kind in flt.exclude]
    if barred:
        bits.append('que não são ' + ' nem '.join(barred))
    if group.grounded:
        bits.append('sem voar')
    if flt.flying:
        bits.append('com voar')
    if flt.combat:
        bits.append('em combate')
    if flt.tapped is not None:
        bits.append('viradas' if flt.tapped else 'desviradas')
    if flt.legendary is not None:
        bits.append('lendárias' if flt.legendary else 'não lendárias')
    if flt.colors:
        bits.append(' ou '.join(COLORS[color] for color in flt.colors))
    if flt.not_colors:
        bits.append('que não são ' + ' nem '.join(COLORS[color] for color in flt.not_colors))
    for value, name, more in ((flt.power_min, 'poder', 'ou mais'), (flt.power_max, 'poder', 'ou menos'),
                              (flt.toughness_max, 'resistência', 'ou menos'), (flt.mv_max, 'valor de mana', 'ou menos'),
                              (flt.mv_min, 'valor de mana', 'ou mais')):
        if value is not None:
            bits.append('com %s %d %s' % (name, value, more))
    return ' '.join([('outras ' if group.others else '') + said] + bits)


def sweep_words(sweep, n=None):
    what = group_words(sweep.group)
    n = sweep.n if n is None else n
    shown = 'X' if n is None else str(n)
    if sweep.keep:
        return keep_words(sweep, what)
    if sweep.op == 'damage':
        said = '%s de dano em todas as %s' % (shown, what) if what.startswith('criaturas') else '%s de dano: %s' % (shown, what)
    elif sweep.op == 'shrink':
        said = '-%s/-%s: %s' % (shown, shown, what)
    elif sweep.op == 'counter':
        said = '%s marcador %s: %s' % (shown, sweep.counter, what)
    elif sweep.pick:
        said = 'cada um sacrifica %s: %s' % (shown, what)
    else:
        said = '%s: %s' % (OP_WORDS[sweep.op], what)
    return said[:1].upper() + said[1:] + {'opp': ' dos oponentes', 'one': ' de um jogador'}.get(sweep.who, '')


def keep_words(sweep, what):
    """'Cada um fica com criaturas somando até 4 de poder e sacrifica as outras'."""
    kind, value = sweep.keep
    if kind == 'power':
        kept = '%s somando até %d de poder' % (what, value)
    elif kind == 'n':
        kept = '%d (%s)' % (value, what)
    else:
        names = [('uma ' if name in ('creature', 'battle') else 'um ') + KIND_WORDS[name][0] for name in value]
        kept = ', '.join(names[:-1]) + ' e ' + names[-1] if len(names) > 1 else names[0]
    return '%s fica com %s e %s o resto' % ('Cada um' if sweep.who == 'each' else 'Cada oponente', kept,
                                           'sacrifica' if sweep.op == 'sacrifice' else 'destrói')


# ---------------------------------------------------------------- quem e atingido
def kept_best(perms, keep):
    """Ids do que mais vale guardar dentro do limite da carta. O bot segue; a pessoa recebe como sugestao."""
    from engine.bot.brains import perm_value
    kind, value = keep
    ranked = sorted(perms, key=lambda perm: (-perm_value(perm), perm.id))
    if kind == 'n':
        return {perm.id for perm in ranked[:value]}
    if kind == 'kinds':
        kept = set()
        for name in value:
            kept.update(perm.id for perm in [perm for perm in ranked if name in perm.types][:1])
        return kept
    # poder somado: a melhor soma de valor que cabe. Poder 0 (ou negativo) cabe sempre
    best = {0: (0.0, ())}
    for perm in ranked:
        cost = max(0, perm.power or 0)
        for used, (worth, ids) in list(best.items()):
            total, now = used + cost, worth + max(0.01, perm_value(perm))
            if total <= value and now > best.get(total, (-1.0, ()))[0]:
                best[total] = (now, ids + (perm.id,))
    return set(max(best.values(), key=lambda item: item[0])[1])


def loses(game, perm, op, n, counter=''):
    """(sai do campo?, aviso) desta permanente, pela conta da mesa. Na duvida, o dono decide."""
    if perm.face_down:
        return True, ''
    if op == 'destroy' and perm.has('indestructible'):
        return False, 'indestrutível'
    if op not in LETHAL:
        return True, ''
    if not perm.is_creature:
        if op == 'damage' and 'planeswalker' in perm.types:
            return perm.loyalty <= n, '' if perm.loyalty <= n else 'fica com %d' % (perm.loyalty - n)
        return False, 'não é criatura agora'
    if 'toughness' in perm.unknown:
        return False, 'confira a resistência'
    if op == 'damage':
        if A.would_die(game, perm, op, n):
            return True, ''
        return False, 'indestrutível' if perm.has('indestructible') else 'sobrevive (%d/%d)' % (perm.power, perm.toughness)
    size = P.re.fullmatch(r'-(\d)/-(\d)', counter or '-1/-1')
    down = n * int(size.group(2)) if op == 'counter' and size else n
    if op == 'counter' and not size:
        return False, ''
    if A.would_die(game, perm, 'shrink', down):
        return True, ''
    return False, 'fica %d/%d' % (perm.power - down, perm.toughness - down)


def hit(game, view, sweep, me, source_id='', n=None, seat=None):
    """{assento: [item]} de um jeito de limpar. `seat`: so este jogador (River's Rebuke)."""
    out = {}
    n = sweep.n if n is None else n
    for perm in view.field:
        if perm.types & {'instant', 'sorcery'} or not view.seats[perm.seat].alive:
            continue
        if sweep.who in ('opp', 'others') and perm.seat == me or seat is not None and perm.seat != seat:
            continue
        if sweep.group.others and perm.id == source_id:
            continue
        if not P.fits(sweep.group, perm, me):
            continue
        gone, note = (False, '') if sweep.pick else loses(game, perm, sweep.op, n or 0, sweep.counter)
        if sweep.group.flt.combat:
            gone, note = False, 'só se estiver em combate'
        out.setdefault(perm.seat, []).append({'id': perm.id, 'op': sweep.op, 'n': n or 0, 'on': gone, 'note': note,
                                              **({'counter': sweep.counter} if sweep.counter else {}),
                                              **({'p': perm.power or 0} if sweep.keep and sweep.keep[0] == 'power' else {})})
    if sweep.keep:
        for items in out.values():
            kept = kept_best([view.perm(item['id']) for item in items], sweep.keep)
            for item in items:
                item['on'] = item['on'] and item['id'] not in kept
    return out


def custom(data, me):
    """O que quem resolve escolheu na mao, quando o texto nao deu para ler."""
    from engine.bot.cards import Filter
    said = data.get('custom')
    if not isinstance(said, dict):
        return None
    op = said.get('op')
    kinds = [kind for kind in said.get('kinds') or [] if kind in KINDS] if isinstance(said.get('kinds'), list) else []
    if op not in OPS or not kinds:
        return None
    who = said.get('who') if said.get('who') in WHO else 'each'
    if 'permanent' in kinds:
        flt = Filter()
    elif 'nonland' in kinds:
        flt = Filter(exclude=('land',))
    else:
        flt = Filter(types=tuple(dict.fromkeys(kinds)))
    counter = _clean(said.get('counter'), 30) or '-1/-1' if op == 'counter' else ''
    return P.Sweep(op, P.Group(flt), n=A.number_of(said), who=who, counter=counter)


def _clean(value, most):
    return A._c().clean_text(value, most)


# ---------------------------------------------------------------- acoes
def handle(consumer, action, data, game, gp):
    from django.db import transaction
    data = data if isinstance(data, dict) else {}
    if not gp.is_alive and action != 'wipe_confirm':
        return A.refuse('out', 'Você já saiu desta partida.')
    try:
        with transaction.atomic():
            return HANDLERS[action](consumer, data, game, gp)
    except A.Refused as error:
        return A.refuse('failed', str(error) or 'Não deu para aplicar.')


def _source(game, gp, data):
    """(carta, recusa): a carta que limpa e publica e de quem abre; sem carta tambem vale ("por um efeito")."""
    if not data.get('source_id'):
        return None, None
    obj = A.source_of(game, gp, data.get('source_id'))
    return obj, None if obj is not None else A.refuse('source', 'Essa carta não está mais na mesa.')


def wipe_options(consumer, data, game, gp):
    source, wrong = _source(game, gp, data)
    if wrong:
        return wrong
    me, x = gp.seat_position, A.number_of(data, 'x')
    view = A.view_of(game)
    modes = []
    for index, sweep in enumerate(A.sweeps_of(source, x)):
        n = x if sweep.needs_x and x else sweep.n
        found = hit(game, view, sweep, me, str(source.id), n)
        modes.append({'i': index, 'op': sweep.op, 'say': sweep_words(sweep, n), 'x': sweep.needs_x, 'modal': sweep.modal,
                      'loose': sweep.group.loose, 'who': sweep.who, 'pick': sweep.pick,
                      'counts': {str(seat): sum(1 for item in items if item['on'] or sweep.pick) for seat, items in found.items()},
                      'riders': [item['say'] for item in A.riders_for([r for r in sweep.riders if r[0] == 'note'], None)]})
    return {'success': True, 'private': True, 'source_id': str(source.id) if source else None, 'x': x, 'modes': modes}


def wipe_start(consumer, data, game, gp):
    source, wrong = _source(game, gp, data)
    if wrong:
        return wrong
    me, x = gp.seat_position, A.number_of(data, 'x')
    chosen = []
    if data.get('custom'):
        made = custom(data, me)
        if made is None:
            return A.refuse('bad', 'Diga o que sai do campo.')
        if made.op in LETHAL and not made.n:
            return A.refuse('number', 'Diga o número.')
        chosen = [made]
    else:
        read = A.sweeps_of(source, x)
        picks = data.get('picks') if isinstance(data.get('picks'), list) else []
        picks = sorted({pick for pick in picks if isinstance(pick, int) and not isinstance(pick, bool) and 0 <= pick < len(read)})
        chosen = [read[pick] for pick in picks]
        if not chosen:
            return A.refuse('bad', 'Escolha o que acontece.')
        if any(sweep.needs_x and not x for sweep in chosen):
            return A.refuse('number', 'Diga o valor de X.')
    only = data.get('seat')
    only = only if isinstance(only, int) and not isinstance(only, bool) else None
    if any(sweep.who == 'one' for sweep in chosen) and only is None:
        return A.refuse('seat', 'Escolha o jogador.')
    pending = [wipe for wipe in A.rows(game.table_state, 'wipes') if waiting_seats(wipe)]
    if len(pending) >= WIPES_KEPT:
        return A.refuse('many', 'Há limpezas demais em aberto na mesa.')
    source_id = str(source.id) if source else ''
    if source_id and any((wipe.get('src') or {}).get('id') == source_id for wipe in pending):
        return A.refuse('same', 'Essa limpeza já está na mesa. Falta confirmar.')
    view = A.view_of(game)
    seats = {}
    for sweep in chosen:
        n = x if sweep.needs_x else sweep.n
        for seat, items in hit(game, view, sweep, me, source_id, n, only if sweep.who == 'one' else None).items():
            mine = seats.setdefault(seat, {'items': [], 'done': False})
            have = {item['id']: item for item in mine['items']}
            for item in items:
                old = have.get(item['id'])
                if old is None:
                    mine['items'].append(item)
                elif item['on'] and not old['on']:
                    old.update(item)
            if sweep.pick:
                mine['pick'] = min(n or 1, len(items))
            if sweep.keep:
                mine['keep'] = [sweep.keep[0], sweep.keep[1]]
    # quem so tem carta que sobrevive sem marca nenhuma nao precisa responder
    seats = {seat: mine for seat, mine in seats.items()
             if mine.get('pick') or any(item['on'] or item['note'] not in SAFE for item in mine['items'])}
    if not seats:
        return A.refuse('none', 'Nada no campo é atingido.')
    say = '; '.join(sweep_words(sweep, x if sweep.needs_x else sweep.n) for sweep in chosen)
    wipe = {'id': A.new_id(), 'by': me, 'src': A.shown_source(source), 'op': chosen[0].op, 'say': say,
            'loose': any(sweep.group.loose for sweep in chosen), 'turn': game.turn_number,
            'seats': {str(seat): mine for seat, mine in sorted(seats.items())}}
    A.log_line(game, gp, '%s vai limpar a mesa com %s: %s' % (gp.player.nickname, wipe['src']['name'], say[:1].lower() + say[1:]),
               {'wipe': wipe['id']})

    def save(mine):
        kept = [item for item in mine.get('wipes') or [] if isinstance(item, dict) and waiting_seats(item)]
        mine['wipes'] = (kept + [wipe])[-WIPES_KEPT:]
    A.change(game.id, save)
    barrier = bots_confirm(game, wipe)
    result = {'success': True, 'wipe': wipe['id'], 'seats': sorted(seats)}
    if barrier:
        result['barrier'] = True
    return result


def waiting_seats(wipe):
    seats = wipe.get('seats') if isinstance(wipe.get('seats'), dict) else {}
    return [] if wipe.get('ended') else [int(seat) for seat, mine in seats.items() if not mine.get('done')]


def bots_confirm(game, wipe):
    """Os bots confirmam na hora o que a conta diz; no "sacrifique N", entregam o que vale menos para eles."""
    from engine.bot.brains import perm_value
    from engine.bot.seats import is_bot_gp
    from game.models import GamePlayer
    barrier = False
    bots = [other for other in GamePlayer.objects.select_related('player').filter(game=game).order_by('seat_position')
            if str(other.seat_position) in wipe['seats'] and is_bot_gp(other.id)]
    if not bots:
        return False
    with A.bots_watching(game):
        for other in bots:
            mine = wipe['seats'][str(other.seat_position)]
            if mine.get('pick'):
                view = A.view_of(game)
                perms = [perm for perm in (view.perm(item['id']) for item in mine['items']) if perm is not None]
                perms.sort(key=lambda perm: (perm_value(perm), perm.id))
                ids = [perm.id for perm in perms[:mine['pick']]]
            else:
                ids = [item['id'] for item in mine['items'] if item['on']]
            command = mine['items'] and all(item['op'] != 'bounce' for item in mine['items'])
            barrier = take(game, other, wipe, ids, bool(command)) or barrier
    return barrier


def find(game, data):
    ident = data.get('id')
    if not isinstance(ident, str) or not A._SHORT.fullmatch(ident):
        return None
    return next((wipe for wipe in A.rows(game.table_state, 'wipes') if wipe.get('id') == ident), None)


def wipe_confirm(consumer, data, game, gp):
    wipe = find(game, data)
    seat = str(gp.seat_position)
    if wipe is None or wipe.get('ended') or seat not in (wipe.get('seats') or {}):
        return A.refuse('gone', 'Essa limpeza não está mais na mesa.')
    if wipe['seats'][seat].get('done'):
        return A.refuse('done', 'Você já confirmou as suas.')
    ids = data.get('ids')
    if not isinstance(ids, list) or len(ids) > 400:
        return A.refuse('bad', 'Marque o que sai.')
    ids = list(dict.fromkeys(item for item in ids if A.valid(item)))
    with A.bots_watching(game):
        barrier = take(game, gp, wipe, ids, data.get('command') is not False)
    result = {'success': True, 'wipe': wipe['id'], 'took': len(ids)}
    if barrier:
        result['barrier'] = True
    return result


def take(game, gp, wipe, ids, command):
    """Aplica nas permanentes DESTE assento. Devolve se alguma biblioteca foi embaralhada."""
    from game.models import GameObject
    mine = wipe['seats'][str(gp.seat_position)]
    items = {item['id']: item for item in mine['items']}
    found = {str(obj.id): obj for obj in GameObject.objects.select_related('card', 'owner__player', 'controller__player').filter(
        game=game, id__in=set(ids) | set(items), zone='battlefield', controller=gp)}
    hands = A.Hands.of(game, gp)
    first = mine['items'][0] if mine['items'] else {'op': wipe['op'], 'n': 0}
    names, barrier = [], False
    # quem sobrevive leva a marca do turno (ou o marcador) antes de as outras sairem
    for ident, item in items.items():
        obj = found.get(ident)
        if obj is None or ident in ids or not item.get('n') or item['note'] in ('não é criatura agora', 'só se estiver em combate'):
            continue
        if item['op'] == 'damage' and 'planeswalker' in A.read_face(obj)[1].lower():
            left = int((obj.counters or {}).get('loyalty') or 0) - item['n']
            if left > 0:
                GameObject.objects.filter(id=obj.id).update(counters=dict(obj.counters, loyalty=left))
        elif item['op'] in ('damage', 'shrink'):
            hands.mark(obj, **{item['op']: item['n']})
        elif item['op'] == 'counter':
            hands.counters(obj, item.get('counter') or '-1/-1', item['n'])
    for ident in ids:
        obj = found.get(ident)
        if obj is None:
            continue                 # saiu do campo (ou trocou de dono) antes da confirmacao
        op = (items.get(ident) or first)['op']
        name = A._c().public_name(obj)
        if op == 'tap':
            if not obj.is_tapped:
                hands.do('tap_card', {'object_id': ident})
            names.append(name)
            continue
        op = 'destroy' if op in LETHAL else op
        hands.take(obj, op, command=command and op != 'bounce',
                   say='%s perdeu %s (%s)' % (gp.player.nickname, name, wipe['src']['name']))
        barrier = barrier or op == 'shuffle' and not obj.is_token
        names.append(name)

    def done(bucket):
        for item in bucket.get('wipes') or []:
            if item.get('id') == wipe['id']:
                item['seats'][str(gp.seat_position)].update(done=True, took=len(names))
    A.change(game.id, done)
    shown = ', '.join(names[:4]) + (' e mais %d' % (len(names) - 4) if len(names) > 4 else '')
    A.log_line(game, gp, '%s: %s %s' % (wipe['src']['name'], gp.player.nickname,
                                       ('virou ' if wipe['op'] == 'tap' else 'perdeu ') + shown if names else 'não perdeu nada'),
               {'wipe': wipe['id']})
    return barrier


def wipe_end(consumer, data, game, gp):
    """Quem abriu encerra o que falta (alguem ausente ou combinado em voz alta). Nada mais sai do campo."""
    wipe = find(game, data)
    if wipe is None or wipe.get('ended') or not waiting_seats(wipe):
        return A.refuse('gone', 'Essa limpeza não está mais na mesa.')
    if wipe['by'] != gp.seat_position and not A._c().seat_away_seconds(game.id, wipe['by']):
        return A.refuse('not_yours', 'Só quem abriu a limpeza encerra.')

    def end(bucket):
        for item in bucket.get('wipes') or []:
            if item.get('id') == wipe['id']:
                item['ended'] = True
        A.close_id(bucket, wipe['id'])
    A.change(game.id, end)
    A.log_line(game, gp, '%s encerrou a limpeza de %s' % (gp.player.nickname, wipe['src']['name']))
    return {'success': True}


HANDLERS = {'wipe_options': wipe_options, 'wipe_start': wipe_start, 'wipe_confirm': wipe_confirm, 'wipe_end': wipe_end}


def shown(game, table, by_id, seat_of, alive):
    """As limpezas em aberto, so com o que continua no campo de cada um."""
    out = []
    for wipe in A.rows(table, 'wipes'):
        if not waiting_seats(wipe):
            continue
        seats = {}
        for seat, mine in wipe['seats'].items():
            if int(seat) not in alive:
                continue
            items = [item for item in mine['items'] if item['id'] in by_id and str(seat_of.get(by_id[item['id']].controller_id)) == seat]
            row = {'done': bool(mine.get('done')) or not items, 'took': mine.get('took') or 0}
            if not row['done']:
                row['items'] = items
                if mine.get('pick'):
                    row['pick'] = min(mine['pick'], len(items))
                if mine.get('keep'):
                    row['keep'] = mine['keep']
            seats[seat] = row
        if any(not row['done'] for row in seats.values()):
            out.append({**{key: value for key, value in wipe.items() if key != 'seats'}, 'seats': seats})
    return out


def after_undo(old, current, closed):
    """Limpeza ja encerrada continua encerrada depois de um desfazer."""
    for wipe in old.get('wipes') or []:
        if isinstance(wipe, dict) and wipe.get('id') in closed:
            wipe['ended'] = True
