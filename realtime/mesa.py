"""MESA: o que o jogo de papel tem fora das cartas em campo, e a mesa nao tinha.

    fase          sair de fase e voltar (a carta fica guardada com zone='phased': nenhuma conta da mesa a enxerga)
    turnos        turno extra, turno pulado e etapa pulada
    emblemas      textos que valem para o jogador ate o fim da partida; auras e maldicoes presas a um jogador
    status        masmorra, anel, bencao da cidade e velocidade
    fichas, taxa  corrigir uma ficha ja criada e a taxa do comandante; limite de mao; votacao

O exilio com prazo, as devolucoes automaticas e as revelacoes da biblioteca moram em realtime/exilio.py e entram por aqui.

Tudo fica em Game.table_state['mesa']; os turnos extras continuam em table_state['extra_turns'], que os bots ja usavam.
Aviso e carta escondida sao de um assento so: vao em 'mesa_meu' e state_for_seat entrega a cada um o que e dele.
"""
import logging
import uuid

from . import masmorras as M

log = logging.getLogger('realtime')

KEY = 'mesa'
PHASED = 'phased'
SKIPS = {'turn': 'o turno', 'untap': 'a etapa de desvirar', 'upkeep': 'a manutenção', 'draw': 'a compra', 'main1': 'a primeira fase principal',
         'combat': 'o combate', 'main2': 'a segunda fase principal', 'end': 'a etapa final'}
KEPT_ON_UNDO = ('voto', 'limite', 'fechados')      # escolha de cada um: nao volta com a jogada de outra pessoa
MAX_EMBLEMS = 30
OPTIONS_MAX = 8


def _c():
    from . import consumers
    return consumers


class Refused(Exception):
    pass


def refuse(error, **extra):
    return {'success': False, 'error': error, **extra}


# ---------------------------------------------------------------- o que fica guardado
def _dict(value):
    return value if isinstance(value, dict) else {}


def bucket(table):
    return dict(_dict((table or {}).get(KEY)))


def fresh_table(game):
    from game.models import Game
    return Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}


def change(game_id, apply):
    """apply(mesa) mexe no dicionario da mesa mais recente; devolve o que apply devolver."""
    def inner(table):
        mine = bucket(table)
        out = apply(mine)
        mine = {key: value for key, value in mine.items() if value not in (None, {}, [])}
        if mine:
            table[KEY] = mine
        else:
            table.pop(KEY, None)
        return out
    return _c().update_table(game_id, inner)


def say(game, gp, text, kind='manual', **data):
    from game.models import GameAction
    GameAction.objects.create(game=game, action_type=kind, player=gp, data=data, display_text=text[:250],
                              turn_number=game.turn_number, phase=game.current_phase)


def find(game, ident, *zones):
    from game.models import GameObject
    if not _c()._ID_RE.fullmatch(str(ident or '')):
        return None
    rows = GameObject.objects.select_related('card', 'controller__player', 'owner__player').filter(id=ident, game=game)
    return (rows.filter(zone__in=zones) if zones else rows).first()


def mine_or_refuse(game, gp, ident, *zones, gone='Essa carta não está mais aí.'):
    obj = find(game, ident, *zones)
    if obj is None:
        raise Refused(gone)
    if not _c().can_touch(obj, gp):
        raise Refused(_c().NOT_YOURS['error'])
    return obj


def seat_or_refuse(game, value):
    seat = _c().to_int(value, None, 0, 20)
    gp = game.players.select_related('player').filter(seat_position=seat).first() if seat is not None else None
    if gp is None or not gp.is_alive:
        raise Refused('Escolha um jogador que está na partida.')
    return gp


def notice(game_id, seat, kind, text, card=None):
    """Aviso so para aquele assento, com um botao na tela quando `kind` tem o que fazer."""
    def add(mine):
        everyone = dict(_dict(mine.get('avisos')))
        rows = [row for row in everyone.get(str(seat)) or [] if not (row.get('kind') == kind and row.get('card') == card)]
        everyone[str(seat)] = (rows + [{'id': uuid.uuid4().hex[:12], 'kind': kind, 'text': text[:200], 'card': card}])[-12:]
        mine['avisos'] = everyone
    change(game_id, add)


def drop_notices(game_id, seat, test):
    def cut(mine):
        everyone = dict(_dict(mine.get('avisos')))
        if everyone.get(str(seat)):
            everyone[str(seat)] = [row for row in everyone[str(seat)] if not test(row)]
            mine['avisos'] = {key: rows for key, rows in everyone.items() if rows}
    change(game_id, cut)


# ---------------------------------------------------------------- sair de fase
def _attached(table, ids):
    """Tudo o que esta preso, direta ou indiretamente, as cartas de ids: {preso: em quem}."""
    links, found, todo = _dict(table.get('attach')), {}, list(ids)
    while todo:
        host = todo.pop()
        for child, at in links.items():
            if at == host and child not in found and child not in ids:
                found[child] = host
                todo.append(child)
    return found


def phase_out(game, gp, ids, stay=False):
    from game.models import GameObject
    rows = [mine_or_refuse(game, gp, ident, 'battlefield', gone='Essa carta não está no campo.') for ident in ids]
    chosen = {str(obj.id): obj for obj in rows}
    along = _attached(fresh_table(game), set(chosen))
    out = {key: {'seat': obj.controller.seat_position, 'com': None, 'fica': bool(stay)} for key, obj in chosen.items()}
    for obj in GameObject.objects.select_related('controller').filter(game=game, id__in=list(along), zone='battlefield'):
        out[str(obj.id)] = {'seat': obj.controller.seat_position, 'com': along[str(obj.id)], 'fica': bool(stay)}
    GameObject.objects.filter(game=game, id__in=list(out), zone='battlefield').update(zone=PHASED)

    def apply(mine):
        mine['fase'] = {**_dict(mine.get('fase')), **out}
    change(game.id, apply)
    names = ', '.join(_c().public_name(_as_field(obj)) for obj in rows)
    extra = len(out) - len(rows)
    say(game, gp, f"{gp.player.nickname} tirou de fase: {names}" + (f' (e {extra} {"anexo" if extra == 1 else "anexos"})' if extra else ''))


def _as_field(obj):
    """Para dizer o nome: carta fora de fase virada para baixo continua sem nome."""
    if obj.is_face_down:
        obj.zone = 'battlefield'
    return obj


def phase_in(game, ids, gp=None):
    """As cartas pedidas voltam ao campo com tudo o que saiu junto com elas. Devolve os nomes."""
    from game.models import GameObject
    ids = set(ids)

    def apply(mine):
        away = _dict(mine.get('fase'))
        back = set(ids) & set(away)
        while True:
            more = {key for key, item in away.items() if item.get('com') in back} - back
            if not more:
                break
            back |= more
        mine['fase'] = {key: item for key, item in away.items() if key not in back}
        return back
    back = change(game.id, apply) or set()
    rows = list(GameObject.objects.select_related('card').filter(game=game, id__in=list(back), zone=PHASED))
    GameObject.objects.filter(id__in=[obj.id for obj in rows]).update(zone='battlefield')
    names = [_c().public_name(_as_field(obj)) for obj in rows]
    if names:
        say(game, gp, 'Voltou de fase: ' + ', '.join(names))
    return names


def phase_in_turn(game, seat):
    away = _dict(bucket(fresh_table(game)).get('fase'))
    ids = [key for key, item in away.items() if item.get('seat') == seat and not item.get('com') and not item.get('fica')]
    if ids:
        phase_in(game, ids)


def kept_ids(table):
    """As cartas fora de fase continuam donas dos anexos, anotacoes e ajustes: a limpeza da mesa nao as esquece."""
    return set(_dict(bucket(table).get('fase')))


# ---------------------------------------------------------------- de quem e a vez
def next_active(game, alive):
    """Quem joga agora: turno extra primeiro (o ultimo concedido vem antes), depois a ordem da mesa, pulando quem perde a vez.

    A ordem da mesa segue de quem teve o ultimo turno normal: turno extra no meio nao muda de quem e a vez depois dele."""
    by_seat = {gp.seat_position: gp for gp in alive}
    order = sorted(by_seat)
    skipped = []

    def after(seat):
        return next((one for one in order if one > seat), order[0])

    def apply(table):
        mine = bucket(table)
        waiting = list(table.get('extra_turns') or [])
        base = mine.pop('base', None)
        base = game.active_player_seat if base is None else base
        losing = {key: dict(value) for key, value in _dict(mine.get('pular')).items() if isinstance(value, dict)}
        for _ in range(200):
            extra = False
            if waiting:
                seat = waiting.pop()
                if seat not in by_seat:
                    continue
                extra = True
            else:
                seat = after(base)
                base = seat
            saved = losing.get(str(seat)) or {}
            if saved.get('turn', 0) > 0:
                saved['turn'] -= 1
                skipped.append(seat)
                continue
            break
        steps = [what for what, times in saved.items() if what != 'turn' and times > 0]
        for what in steps:
            saved[what] -= 1
        losing = {key: {what: times for what, times in value.items() if times > 0} for key, value in losing.items()}
        mine['pular'] = {key: value for key, value in losing.items() if value}
        mine['agora'] = {'turno': game.turn_number + 1, 'pula': steps, 'extra': extra} if steps or extra else None
        if extra and base != seat:
            mine['base'] = base
        table[KEY] = {key: value for key, value in mine.items() if value not in (None, {}, [])}
        table['extra_turns'] = waiting
        return seat
    seat = _c().update_table(game.id, apply)
    for lost in skipped:
        say(game, by_seat[lost], f'{by_seat[lost].player.nickname} pulou o turno')
    return by_seat[seat]


def skipped_now(table, turn):
    now = _dict(bucket(table).get('agora'))
    return set(now.get('pula') or ()) if now.get('turno') == turn else set()


def phase_after(game, phases, index):
    """O indice da proxima fase, saltando as que o jogador da vez pula neste turno."""
    lost = skipped_now(fresh_table(game), game.turn_number)
    index += 1
    while index < len(phases) - 1 and (phases[index] in lost or phases[index].startswith('combat') and 'combat' in lost):
        index += 1
    return index


def turn_ends(game):
    """Antes de o turno acabar: o que volta na etapa final volta agora, se a etapa foi pulada na mesa."""
    from . import exilio
    exilio.end_step(game)


def turn_began(game, active, old_seat, old_turn):
    """O turno virou e ninguem desvirou nada ainda. Devolve as etapas que este jogador pula."""
    from . import exilio
    lost = skipped_now(fresh_table(game), game.turn_number)
    try:
        if 'untap' not in lost:
            phase_in_turn(game, active.seat_position)
        exilio.turn_changed(game, active, old_seat, old_turn, upkeep='upkeep' not in lost)
        table = fresh_table(game)
        if _dict(table.get('titles')).get('initiative') == active.seat_position and 'upkeep' not in lost and not _is_bot(active):
            notice(game.id, active.seat_position, 'iniciativa', 'Você tem a iniciativa: na manutenção, avance na Undercity.')
        if lost:
            say(game, active, f'{active.player.nickname} pula neste turno: ' + ', '.join(SKIPS[what] for what in sorted(lost)))
        elif _dict(bucket(table).get('agora')).get('extra'):
            say(game, active, f'Turno extra de {active.player.nickname}')
    except Exception:
        log.exception('mesa: falha no comeco do turno da partida %s', game.id)
    return lost


def _is_bot(gp):
    from engine.bot.seats import is_bot_gp
    return is_bot_gp(gp.id)


# ---------------------------------------------------------------- acoes
def fase_sair(consumer, data, game, gp):
    ids = data.get('object_ids') if isinstance(data.get('object_ids'), list) else [data.get('object_id')]
    ids = list(dict.fromkeys(str(item) for item in ids[:60]))
    phase_out(game, gp, ids, stay=data.get('fica') is True)
    return {'success': True}


def fase_voltar(consumer, data, game, gp):
    obj = mine_or_refuse(game, gp, data.get('object_id'), PHASED, gone='Essa carta não está fora de fase.')
    away = _dict(bucket(game.table_state).get('fase'))
    key = str(obj.id)
    while _dict(away.get(key)).get('com') in away:       # tocou no anexo: volta a carta inteira
        key = away[key]['com']
    phase_in(game, [key], gp)
    return {'success': True}


def turno_extra(consumer, data, game, gp):
    target = seat_or_refuse(game, data.get('seat'))
    seat, less = target.seat_position, data.get('delta') == -1

    def apply(table):
        rows = list(table.get('extra_turns') or [])
        if less:
            if seat not in rows:
                return None
            rows.reverse()
            rows.remove(seat)
            rows.reverse()
        else:
            rows = (rows + [seat])[-10:]
        table['extra_turns'] = rows
        return rows.count(seat)
    left = _c().update_table(game.id, apply)
    if left is None:
        raise Refused('Não há turno extra guardado para tirar.')
    say(game, gp, f'{gp.player.nickname} ' + (f'tirou um turno extra de {target.player.nickname}' if less
                                              else f'deu um turno extra para {target.player.nickname}'))
    return {'success': True, 'left': left}


def turno_pular(consumer, data, game, gp):
    target = seat_or_refuse(game, data.get('seat'))
    what, less = data.get('what'), data.get('delta') == -1
    if what not in SKIPS:
        raise Refused('Escolha o que pular.')

    def apply(mine):
        everyone = {key: dict(value) for key, value in _dict(mine.get('pular')).items()}
        saved = everyone.setdefault(str(target.seat_position), {})
        if less and not saved.get(what):
            return False
        saved[what] = max(0, min(9, saved.get(what, 0) + (-1 if less else 1)))
        everyone[str(target.seat_position)] = {key: times for key, times in saved.items() if times}
        mine['pular'] = {key: value for key, value in everyone.items() if value}
        return True
    if not change(game.id, apply):
        raise Refused('Isso já não estava marcado.')
    say(game, gp, f'{gp.player.nickname} ' + (f'desmarcou: {target.player.nickname} não pula mais {SKIPS[what]}' if less
                                              else f'marcou: {target.player.nickname} pula {SKIPS[what]} na próxima vez'))
    return {'success': True}


def emblema(consumer, data, game, gp):
    clean = _c().clean_text
    if data.get('op') == 'tirar':
        def cut(mine):
            everyone = dict(_dict(mine.get('emblemas')))
            for key, rows in everyone.items():
                for row in rows:
                    if row['id'] == data.get('id') and gp.seat_position in (int(key), row.get('de')):
                        everyone[key] = [one for one in rows if one is not row]
                        mine['emblemas'] = {seat: left for seat, left in everyone.items() if left}
                        return row
            return None
        gone = change(game.id, cut)
        if not gone:
            raise Refused('Esse emblema não está mais aí, ou não é seu.')
        say(game, gp, f"{gp.player.nickname} tirou o emblema {gone['nome']}")
        return {'success': True}
    target = seat_or_refuse(game, data.get('seat', gp.seat_position))
    text, name = clean(data.get('text'), 300), clean(data.get('name'), 60) or 'Emblema'
    if not text:
        raise Refused('Escreva o que o emblema faz.')
    row = {'id': uuid.uuid4().hex[:12], 'nome': name, 'texto': text, 'de': gp.seat_position}

    def add(mine):
        everyone = dict(_dict(mine.get('emblemas')))
        everyone[str(target.seat_position)] = (list(everyone.get(str(target.seat_position)) or []) + [row])[-MAX_EMBLEMS:]
        mine['emblemas'] = everyone
    change(game.id, add)
    say(game, gp, f'{target.player.nickname} tem um emblema ({name}): {text}')
    return {'success': True, 'id': row['id']}


def prender(consumer, data, game, gp):
    """Aura ou maldicao que encanta um jogador, em vez de uma carta."""
    obj = mine_or_refuse(game, gp, data.get('object_id'), 'battlefield', gone='Essa carta não está no campo.')
    key, target = str(obj.id), None if data.get('seat') is None else seat_or_refuse(game, data.get('seat'))

    def apply(table):
        mine = bucket(table)
        held = {one: seat for one, seat in _dict(mine.get('presas')).items() if one != key}
        before = _dict(mine.get('presas')).get(key)
        if target is not None:
            held[key] = target.seat_position
            table['attach'] = {child: host for child, host in _dict(table.get('attach')).items() if child != key}
        mine['presas'] = held
        table[KEY] = {name: value for name, value in mine.items() if value not in (None, {}, [])}
        return before
    before = _c().update_table(game.id, apply)
    if target is None and before is None:
        raise Refused('Essa carta não está presa a um jogador.')
    name = _c().public_name(obj)
    say(game, gp, f'{gp.player.nickname} ' + (f'soltou {name}' if target is None else f'prendeu {name} em {target.player.nickname}'))
    return {'success': True}


def _status(game_id, seat, apply):
    def inner(mine):
        everyone = dict(_dict(mine.get('status')))
        own = dict(_dict(everyone.get(str(seat))))
        out = apply(own)
        own = {key: value for key, value in own.items() if value not in (None, 0, False, {}, [])}
        everyone[str(seat)] = own
        mine['status'] = {key: value for key, value in everyone.items() if value}
        return out
    return change(game_id, inner)


def status_of(table, seat):
    return _dict(_dict(bucket(table).get('status')).get(str(seat)))


def masmorra(consumer, data, game, gp):
    seat, op, nick = gp.seat_position, data.get('op'), gp.player.nickname
    if op == 'lista':
        return {'success': True, 'private': True, 'masmorras': M.menu()}
    now = _dict(status_of(game.table_state, seat).get('masmorra'))
    inside = now.get('key') in M.DUNGEONS
    if op == 'sair':
        if not inside:
            raise Refused('Você não está em uma masmorra.')
        _status(game.id, seat, lambda own: own.pop('masmorra', None))
        say(game, gp, f"{nick} saiu de {M.DUNGEONS[now['key']]['name']} sem completar")
        return {'success': True}
    if op == 'entrar':
        key = data.get('key')
        if key not in M.DUNGEONS:
            raise Refused('Escolha a masmorra.')
        if inside:
            raise Refused('Você já está em uma masmorra: termine ou saia dela antes.')
        room = M.first(key)
    elif op == 'avancar':
        if not inside:
            raise Refused('Entre em uma masmorra antes.')
        key, doors = now['key'], M.doors(now['key'], now['room'])
        room = data.get('room') if len(doors) != 1 else doors[0]
        if room not in doors:
            raise Refused('Essa sala não é uma das próximas.' if doors else 'Você já está na última sala.')
    else:
        raise Refused('Opção desconhecida.')
    info = M.DUNGEONS[key]
    text, doors = info['rooms'][room]
    last = not doors

    def apply(own):
        if last:
            own.pop('masmorra', None)
            own['completas'] = (list(own.get('completas') or []) + [info['name']])[-20:]
        else:
            own['masmorra'] = {'key': key, 'room': room}
    _status(game.id, seat, apply)
    drop_notices(game.id, seat, lambda row: row.get('kind') == 'iniciativa')
    say(game, gp, f"{nick} entrou em {room} ({info['name']}): {text}")
    if last:
        say(game, gp, f"{nick} completou {info['name']}")
    return {'success': True, 'room': room, 'text': text, 'completed': last}


def anel(consumer, data, game, gp):
    """O Anel tenta voce: sobe um nivel (ate 4) e escolhe quem o carrega. Sem criatura, so sobe o nivel."""
    seat, op = gp.seat_position, data.get('op')
    bearer = None
    if data.get('object_id'):
        from engine.bot.view import read_table
        bearer = mine_or_refuse(game, gp, data.get('object_id'), 'battlefield', gone='Essa carta não está no campo.')
        perm = read_table(game).perm(str(bearer.id))
        if bearer.controller_id != gp.id or perm is None or not perm.is_creature:
            raise Refused('Quem carrega o Anel é uma criatura sua.')
    if op == 'zerar':
        _status(game.id, seat, lambda own: own.pop('anel', None))
        say(game, gp, f'{gp.player.nickname} tirou a marca do Anel')
        return {'success': True}
    if op not in ('tentar', 'portador') or op == 'portador' and bearer is None:
        raise Refused('Escolha a criatura que carrega o Anel.')

    def apply(own):
        ring = dict(_dict(own.get('anel')))
        if op == 'tentar':
            ring['nivel'] = min(4, int(ring.get('nivel') or 0) + 1)
        elif not ring.get('nivel'):
            return None
        if bearer is not None:
            ring['portador'] = str(bearer.id)
        own['anel'] = ring
        return ring
    ring = _status(game.id, seat, apply)
    if ring is None:
        raise Refused('O Anel ainda não tentou você.')
    who = f', {_c().public_name(bearer)} carrega' if bearer is not None else ''
    say(game, gp, f"O Anel tentou {gp.player.nickname} (nível {ring['nivel']}{who})" if op == 'tentar'
        else f'{_c().public_name(bearer)} agora carrega o Anel de {gp.player.nickname}')
    return {'success': True, 'level': ring['nivel']}


def bencao(consumer, data, game, gp):
    on = data.get('on') is not False
    _status(game.id, gp.seat_position, lambda own: own.update(bencao=on))
    say(game, gp, f"{gp.player.nickname} {'tem' if on else 'não tem mais'} a bênção da cidade")
    return {'success': True}


def velocidade(consumer, data, game, gp):
    value = _c().to_int(data.get('value'), None, 0, 4)
    if value is None:
        raise Refused('A velocidade vai de 0 a 4.')
    _status(game.id, gp.seat_position, lambda own: own.update(velocidade=value))
    say(game, gp, f'{gp.player.nickname}: velocidade {value}' + (' (máxima)' if value == 4 else ''))
    return {'success': True}


TOKEN_FIELDS = (('name', 'token_name', 100), ('type', 'token_type', 100), ('power', 'token_power', 10), ('toughness', 'token_toughness', 10),
                ('colors', 'token_colors', 50), ('abilities', 'token_abilities', 500))


def ficha_editar(consumer, data, game, gp):
    from game.models import GameObject
    obj = mine_or_refuse(game, gp, data.get('object_id'), 'battlefield', gone='Essa ficha não está no campo.')
    if not obj.is_token:
        raise Refused('Só fichas podem ser editadas assim.')
    if obj.card_id:
        raise Refused('Esta ficha é cópia de uma carta: mude o poder em "Poder e resistência..." ou crie outra ficha.')
    new = {field: _c().clean_text(data.get(name), size) for name, field, size in TOKEN_FIELDS if name in data}
    if 'token_name' in new and not new['token_name']:
        raise Refused('A ficha precisa de um nome.')
    if 'token_type' in new and not new['token_type']:
        raise Refused('Diga o tipo da ficha.')
    rows = [obj]
    if data.get('iguais') is True:
        same = {field: getattr(obj, field) for _, field, _ in TOKEN_FIELDS}
        rows = list(GameObject.objects.filter(game=game, zone='battlefield', is_token=True, card__isnull=True,
                                              controller=obj.controller, **same))
    old, old_row = obj.token_name, _c().row_for(obj)
    for row in rows:
        for field, value in new.items():
            setattr(row, field, value)
        if _c().row_for(row) != old_row:
            row.battlefield_row = _c().row_for(row)
        row.save()
    now = rows[0]
    size = f' {now.token_power}/{now.token_toughness}' if now.token_power and now.token_toughness else ''
    many = '' if len(rows) == 1 else f'{len(rows)} fichas '
    say(game, gp, f'{gp.player.nickname} mudou {many}{old} para {now.token_name}{size}')
    return {'success': True, 'count': len(rows)}


def taxa(consumer, data, game, gp):
    obj = mine_or_refuse(game, gp, data.get('object_id'))
    if not obj.is_commander or obj.owner_id != gp.id and not _is_bot(obj.owner):
        raise Refused('Só dá para corrigir a taxa do seu comandante.')
    old = obj.commander_cast_count
    obj.commander_cast_count = max(0, min(50, old + _c().to_int(data.get('delta'), 0, -50, 50)))
    if obj.commander_cast_count != old:
        obj.save(update_fields=['commander_cast_count'])
        say(game, gp, f'{gp.player.nickname} corrigiu a taxa de {obj.card.name}: {old * 2} -> {obj.commander_cast_count * 2} de mana')
    return {'success': True, 'casts': obj.commander_cast_count}


def limite(consumer, data, game, gp):
    """Quantas cartas cabem na mao no fim do turno: 7, outro numero ou 0 (sem limite)."""
    value = _c().to_int(data.get('value'), 7, 0, 99)

    def apply(mine):
        saved = {key: number for key, number in _dict(mine.get('limite')).items() if key != str(gp.seat_position)}
        if value != 7:
            saved[str(gp.seat_position)] = value
        mine['limite'] = saved
    change(game.id, apply)
    say(game, gp, f'{gp.player.nickname}: ' + ('sem limite de cartas na mão' if value == 0 else f'limite de {value} cartas na mão'))
    return {'success': True}


# ---------------------------------------------------------------- votacao
def voto(consumer, data, game, gp):
    op, seat, nick = data.get('op'), gp.seat_position, gp.player.nickname
    now = _dict(bucket(game.table_state).get('voto'))
    if op == 'abrir':
        if now.get('aberta'):
            raise Refused('Já há uma votação aberta: feche a outra antes.')
        raw = data.get('options') if isinstance(data.get('options'), list) else []
        options = list(dict.fromkeys(filter(None, (_c().clean_text(item, 40) for item in raw[:OPTIONS_MAX]))))
        if len(options) < 2:
            raise Refused('A votação precisa de duas opções diferentes, pelo menos.')
        title = _c().clean_text(data.get('title'), 80) or 'Votação'
        poll = {'id': uuid.uuid4().hex[:12], 'titulo': title, 'opcoes': options, 'secreto': data.get('secreto') is True, 'de': seat,
                'votos': {}, 'aberta': True}
        for other in game.players.select_related('player').filter(is_alive=True):
            if _is_bot(other):
                from engine.bot import ballot
                poll['votos'][str(other.seat_position)] = ballot.choose(game, other.seat_position, options, opener=seat)
        change(game.id, lambda mine: mine.update(voto=poll))
        say(game, gp, f"{nick} abriu uma votação{' secreta' if poll['secreto'] else ''}: {title} ({', '.join(options)})")
        return {'success': True, 'id': poll['id']}
    if not now or now.get('id') != data.get('id'):
        raise Refused('Essa votação não está mais aberta.')
    if op == 'limpar':
        if now.get('aberta') and now.get('de') != seat:
            raise Refused('Só quem abriu a votação pode cancelar.')
        change(game.id, lambda mine: mine.pop('voto', None))
        if now.get('aberta'):
            say(game, gp, f"{nick} cancelou a votação: {now['titulo']}")
        return {'success': True}
    if not now.get('aberta'):
        raise Refused('Essa votação já terminou.')
    if op == 'votar':
        if not gp.is_alive:
            raise Refused('Quem saiu da partida não vota.')
        pick = data.get('option')
        if isinstance(pick, bool) or not isinstance(pick, int) or not 0 <= pick < len(now['opcoes']):
            raise Refused('Escolha uma das opções.')

        def apply(mine):
            poll = dict(_dict(mine.get('voto')))
            poll['votos'] = {**_dict(poll.get('votos')), str(seat): pick}
            mine['voto'] = poll
            return poll
        now = change(game.id, apply)
        alive = {str(other) for other in game.players.filter(is_alive=True).values_list('seat_position', flat=True)}
        if alive <= set(now['votos']):
            _count(game, gp, now)
        return {'success': True}
    if op == 'fechar':
        if now.get('de') != seat:
            raise Refused('Só quem abriu a votação pode fechar.')
        if not now.get('votos'):
            raise Refused('Ninguém votou ainda.')
        _count(game, gp, now)
        return {'success': True}
    raise Refused('Opção desconhecida.')


def _count(game, gp, poll):
    names = {str(other.seat_position): other.player.nickname for other in game.players.select_related('player')}
    tally = [sum(1 for pick in poll['votos'].values() if pick == index) for index in range(len(poll['opcoes']))]
    change(game.id, lambda mine: mine.update(voto={**poll, 'aberta': False}))
    parts = [f"{option} {tally[index]}" + (' (' + ', '.join(names.get(seat, '?') for seat, pick in poll['votos'].items() if pick == index) + ')' if tally[index] else '')
             for index, option in enumerate(poll['opcoes'])]
    say(game, gp, f"Votação {poll['titulo']}: " + '; '.join(parts))


def aviso_fechar(consumer, data, game, gp):
    ident = str(data.get('id') or '')[:12]
    drop_notices(game.id, gp.seat_position, lambda row: row['id'] == ident)
    change(game.id, lambda mine: mine.update(fechados=(list(mine.get('fechados') or []) + [ident])[-40:]))
    return {'success': True}


HANDLERS = {
    'fase_sair': fase_sair, 'fase_voltar': fase_voltar, 'turno_extra': turno_extra, 'turno_pular': turno_pular, 'emblema': emblema,
    'prender_jogador': prender, 'masmorra': masmorra, 'anel': anel, 'bencao': bencao, 'velocidade': velocidade,
    'ficha_editar': ficha_editar, 'taxa_comandante': taxa, 'limite_mao': limite, 'voto': voto, 'aviso_fechar': aviso_fechar,
}
UNDO = {
    'fase_sair': 'tirar de fase', 'fase_voltar': 'voltar de fase', 'turno_extra': 'turno extra', 'turno_pular': 'pular turno ou etapa',
    'emblema': 'emblema', 'prender_jogador': 'prender em um jogador', 'masmorra': 'masmorra', 'anel': 'o Anel', 'bencao': 'bênção da cidade',
    'velocidade': 'velocidade', 'ficha_editar': 'editar ficha', 'taxa_comandante': 'taxa do comandante',
}


WORDS = ('op', 'tipo', 'ate', 'quando', 'como', 'what', 'key', 'room', 'resto')


def handle(consumer, action, data, game, gp):
    from django.db import transaction
    data = dict(data) if isinstance(data, dict) else {}
    for word in WORDS:                  # palavra de opcao: qualquer outra coisa vira opcao desconhecida
        if data.get(word) is not None and not isinstance(data[word], str):
            data[word] = '?'
    if not gp.is_alive and action not in ('aviso_fechar', 'voto'):
        return refuse('Você já saiu desta partida.')
    try:
        with transaction.atomic():
            return HANDLERS[action](consumer, data, game, gp)
    except Refused as error:
        return refuse(str(error))


# ---------------------------------------------------------------- depois de uma jogada de pessoa
def after(game_id, seat, action, data, result):
    """Uma jogada deu certo: o que ela provoca nestas pecas."""
    if not (isinstance(result, dict) and result.get('success')) or seat is None:
        return
    try:
        if action == 'set_title' and isinstance(data, dict) and data.get('title') == 'initiative':
            from game.models import Game, GamePlayer
            game = Game.objects.filter(id=game_id).first()
            owner = _dict((game.table_state or {}).get('titles')).get('initiative')
            gp = GamePlayer.objects.select_related('player').filter(game=game, seat_position=owner).first() if owner is not None else None
            if gp is not None and not _is_bot(gp):
                notice(game_id, owner, 'iniciativa', 'Você tomou a iniciativa: avance na Undercity.')
            everyone = [item.seat_position for item in game.players.all() if item.seat_position != owner]
            for other in everyone:
                drop_notices(game_id, other, lambda row: row.get('kind') == 'iniciativa')
    except Exception:
        log.exception('mesa: falha depois da jogada "%s" na partida %s', action, game_id)


def after_undo(game, current):
    """O voto e o limite de mao de cada um ficam como estao; aviso ja fechado continua fechado."""
    old, now = bucket(game.table_state), bucket(current)
    before = dict(old)
    for name in KEPT_ON_UNDO:
        if name in now:
            old[name] = now[name]
        else:
            old.pop(name, None)
    closed = set(now.get('fechados') or ())
    if closed and old.get('avisos'):
        old['avisos'] = {seat: [row for row in rows if row['id'] not in closed] for seat, rows in old['avisos'].items()}
    if old != before:
        game.table_state = {**(game.table_state or {}), KEY: old}
        game.save(update_fields=['table_state'])


# ---------------------------------------------------------------- o que vai para a tela
def for_seat(state, seat):
    if 'mesa_meu' not in state:
        return state
    return {**state, 'mesa_meu': _dict(state['mesa_meu']).get(str(seat)) or {} if seat is not None else {}}


def state(game, table, players, objects, cards, seat_of, on_field):
    try:
        return _state(game, table, players, objects, cards, seat_of, on_field)
    except Exception:
        log.exception('mesa: falha ao montar o estado da partida %s', game.id)
        return {}


def face_data(obj, card=None):
    card = card or obj.card
    if card is None:
        return {'id': str(obj.id), 'name': obj.token_name or 'Ficha', 'type_line': obj.token_type or '', 'mana_cost': '',
                'oracle_text': obj.token_abilities or '', 'power': obj.token_power, 'toughness': obj.token_toughness, 'image_small': '', 'image_normal': ''}
    back = obj.is_transformed and card.is_double_faced() and card.back_face_name
    return {'id': str(obj.id), 'name': card.back_face_name if back else card.name, 'mana_cost': (card.back_face_mana_cost if back else card.mana_cost) or '',
            'type_line': (card.back_face_type_line if back else card.type_line) or '', 'oracle_text': (card.back_face_oracle_text if back else card.oracle_text) or '',
            'power': card.back_face_power if back else card.power, 'toughness': card.back_face_toughness if back else card.toughness,
            'image_small': (card.back_face_image_small if back else card.image_small) or '',
            'image_normal': (card.back_face_image_normal if back else card.image_normal) or ''}


def _state(game, table, players, objects, cards, seat_of, on_field):
    from . import exilio
    mine, private = bucket(table), {}
    out = {'extra': [seat for seat in reversed(table.get('extra_turns') or [])], 'pular': _dict(mine.get('pular'))}
    now = _dict(mine.get('agora'))
    if now.get('turno') == game.turn_number:
        out['agora'] = now

    # fora de fase: a carta inteira, no lado de quem a controla (virada para baixo, so quem a controla ou e dono)
    away = _dict(mine.get('fase'))
    phased = {}
    for obj in objects:
        if obj.zone != PHASED:
            continue
        seat, owner = seat_of.get(obj.controller_id), seat_of.get(obj.owner_id)
        item = _dict(away.get(str(obj.id)))
        info = face_data(obj, cards.get(obj.card_id) if obj.card_id else None)
        if obj.is_face_down:
            for one in {seat, owner}:
                private.setdefault(str(one), {}).setdefault('faces', {})[str(obj.id)] = info
            info = {'id': str(obj.id), 'name': _c().FACE_DOWN_NAME, 'image_small': _c().CARD_BACK, 'image_normal': _c().CARD_BACK, 'type_line': '', 'is_face_down': True}
        else:
            info['image_small'] = info['image_small'] or _dict(_dict(table.get('token_art')).get(str(obj.id))).get('s', '')
            info['image_normal'] = info['image_normal'] or _dict(_dict(table.get('token_art')).get(str(obj.id))).get('n', '')
        phased.setdefault(str(seat), []).append({**info, 'counters': obj.counters or {}, 'is_tapped': obj.is_tapped, 'owner_seat': owner, 'com': item.get('com'), 'fica': bool(item.get('fica'))})
    if phased:
        out['fase'] = phased

    if mine.get('emblemas'):
        out['emblemas'] = mine['emblemas']
    held = {key: seat for key, seat in _dict(mine.get('presas')).items() if key in on_field}
    if held:
        out['presas'] = held
    status = {}
    for player in players:
        seat = player['seat_position']
        own = _dict(_dict(mine.get('status')).get(str(seat)))
        bot = _dict(_dict(_dict(table.get('bot')).get('seats')).get(str(seat)))
        shown = {key: own[key] for key in ('bencao', 'velocidade', 'completas') if own.get(key)}
        ring = _dict(own.get('anel')) or ({'nivel': bot['ring'].get('level'), 'portador': bot['ring'].get('bearer')} if _dict(bot.get('ring')) else {})
        if ring.get('nivel'):
            shown['anel'] = {'nivel': ring['nivel'], 'portador': ring.get('portador') if ring.get('portador') in on_field else None}
        place = _dict(own.get('masmorra'))
        if not place and _dict(bot.get('dungeon')).get('name'):
            place = {'key': bot['dungeon']['name'], 'room': M.BOT_ROOMS.get(bot['dungeon'].get('room'), bot['dungeon'].get('room'))}
        if place.get('key') in M.DUNGEONS:
            if place.get('room') not in M.DUNGEONS[place['key']]['rooms']:
                place = {**place, 'room': M.first(place['key'])}
            shown['masmorra'] = M.shown(place['key'], place['room'])
        if shown:
            status[str(seat)] = shown
    if status:
        out['status'] = status
    if mine.get('limite'):
        out['limite'] = mine['limite']
    poll = _dict(mine.get('voto'))
    if poll:
        votes = _dict(poll.get('votos'))
        out['voto'] = {**{key: poll[key] for key in ('id', 'titulo', 'opcoes', 'secreto', 'de', 'aberta')}, 'votaram': [int(seat) for seat in votes],
                       'votos': votes if not (poll.get('secreto') and poll.get('aberta')) else {}}
        for seat, pick in votes.items():
            private.setdefault(seat, {})['voto'] = pick
    for seat, rows in _dict(mine.get('avisos')).items():
        if rows:
            private.setdefault(seat, {})['avisos'] = rows
    out.update(exilio.state(game, table, mine, objects, cards, seat_of, on_field, private))
    return {'mesa': out, 'mesa_meu': private}


from . import exilio as X   # noqa: E402

HANDLERS.update(X.HANDLERS)
UNDO.update(X.UNDO)
ACTIONS = frozenset(HANDLERS)
