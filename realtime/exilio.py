"""EXILIO: carta exilada que se pode jogar (com prazo e marcadores de tempo), o que volta sozinho e o topo da biblioteca.

    marcas    table_state['mesa']['marcas'] = {id: {'seat', 'tipo', 'ate', 'turno', 'gratis', 've': [assentos]}}
              tipo: 'jogar' (pode jogar esta), 'suspensa' (marcador `time`, desce na manutencao), 'guardada' (virada para
              baixo, a partir de outro turno: foretell) e 'tramada' (a vista, de graca, a partir de outro turno: plot)
              ate: 'turno', 'proximo' (fim do proximo turno de quem pode jogar) ou 'sempre'
    voltas    "ate a carta sair do campo" e "ate o fim do turno" usam contra.hold (table_state['presos']), o mesmo do jogo
              contra a maquina; o que volta na etapa final fica em table_state['mesa']['voltas']
    revelado  as cartas do topo que a mesa toda esta vendo, ate o dono dizer para onde vao. Elas continuam na biblioteca:
              se a janela fechar no meio, nenhuma carta se perde

Carta exilada virada para baixo sai do servidor como o verso, para todos; a face vai em 'mesa_meu' de quem pode ve-la.
"""
import logging
import random
import re

from . import contra
from .mesa import KEY, Refused, _dict, bucket, change, face_data, find, fresh_table, mine_or_refuse, notice, say, seat_or_refuse, drop_notices

log = logging.getLogger('realtime')

KINDS = {'jogar': 'jogar', 'suspensa': 'suspensa', 'guardada': 'guardada', 'tramada': 'tramada'}
UNTIL = {'turno': 'neste turno', 'proximo': 'até o fim do próximo turno', 'sempre': 'enquanto estiver exilada'}
TIME = 'time'
TYPES = {'creature': ('Creature', 'uma criatura'), 'land': ('Land', 'um terreno'), 'artifact': ('Artifact', 'um artefato'),
         'enchantment': ('Enchantment', 'um encantamento'), 'instant': ('Instant', 'uma mágica instantânea'), 'sorcery': ('Sorcery', 'um feitiço'),
         'planeswalker': ('Planeswalker', 'um planeswalker')}
DESTS = ('hand', 'battlefield', 'graveyard', 'exile', 'exile_play', 'top', 'bottom', 'random')


def _c():
    from . import consumers
    return consumers


def _name(obj):
    from game.gente import shown_name
    return shown_name(obj)


def _run(consumer, action, data, text=None, kind=None):
    """A jogada de sempre, com a frase do registro trocada. Uma recusa cancela tudo."""
    consumer._said = {'text': text[:250], **({'kind': kind} if kind else {})} if text else None
    try:
        result = consumer._assistentes_run(action, data)
    finally:
        consumer._said = None
    if not (isinstance(result, dict) and result.get('success')):
        raise Refused((result or {}).get('error') if isinstance(result, dict) else 'Não deu para fazer isso.')
    return result


# ---------------------------------------------------------------- marcar no exilio
def _mark(game, obj, mark):
    def apply(mine):
        mine['marcas'] = {**_dict(mine.get('marcas')), str(obj.id): mark}
    change(game.id, apply)


def _unmark(game, ident):
    def apply(mine):
        mine['marcas'] = {key: value for key, value in _dict(mine.get('marcas')).items() if key != str(ident)}
    change(game.id, apply)


def _hide_in_exile(game, obj):
    """Exila virada para baixo, sem dizer qual e."""
    if obj.is_token:
        raise Refused('Ficha exilada deixa de existir.')
    if obj.zone == 'battlefield':
        raise Refused('Do campo a carta vai à vista: exile primeiro.')
    last = obj.owner.owned_objects.filter(zone='exile').order_by('-zone_position').values_list('zone_position', flat=True).first()
    obj.zone, obj.is_face_down, obj.controller_id = 'exile', True, obj.owner_id
    obj.zone_position = (-1 if last is None else last) + 1
    obj.is_tapped = obj.is_transformed = obj.is_revealed = False
    obj.save()


def exilio_marcar(consumer, data, game, gp):
    """Exila (se ainda nao esta) e diz quem pode jogar, ate quando, com quantos marcadores de tempo."""
    kind, until = data.get('tipo'), data.get('ate')
    if kind not in KINDS:
        raise Refused('Escolha o que fazer com a carta.')
    obj = mine_or_refuse(game, gp, data.get('object_id'), 'hand', 'battlefield', 'graveyard', 'exile', 'command')
    if obj.is_token:
        raise Refused('Ficha exilada deixa de existir.')
    who = seat_or_refuse(game, data.get('seat')) if data.get('seat') is not None else gp
    hidden = kind == 'guardada' or data.get('escondida') is True
    was, nick = obj.zone, gp.player.nickname
    if hidden:
        if was == 'exile':
            obj.is_face_down = True
            obj.save(update_fields=['is_face_down'])
        else:
            _hide_in_exile(game, obj)
    elif was != 'exile':
        _run(consumer, 'move_card', {'object_id': str(obj.id), 'zone': 'exile'}, f'{nick} exilou {_name(obj)}')
        obj.refresh_from_db()
    name = 'uma carta virada para baixo' if obj.is_face_down else _name(obj)
    times = _c().to_int(data.get('tempo'), 0, 0, 99)
    if kind == 'suspensa' or times:
        if kind == 'suspensa' and not times:
            raise Refused('Diga quantos marcadores de tempo.')
        counters = {key: value for key, value in (obj.counters or {}).items() if key != TIME}
        obj.counters = {**counters, TIME: times}
        obj.save(update_fields=['counters'])
    if kind != 'jogar' or until not in UNTIL:
        until = 'sempre'
    sees = {who.seat_position} | ({gp.seat_position} if kind == 'guardada' or data.get('eu_vejo') is True else set())
    _mark(game, obj, {'seat': who.seat_position, 'tipo': kind, 'ate': until, 'turno': game.turn_number,
                      'gratis': kind in ('suspensa', 'tramada') or data.get('gratis') is True,
                      've': sorted(sees) if obj.is_face_down else []})
    said = {'suspensa': f"{nick} suspendeu {name} com {times} {'marcador' if times == 1 else 'marcadores'} de tempo",
            'guardada': f'{nick} guardou no exílio uma carta virada para baixo',
            'tramada': f'{nick} deixou {name} pronta no exílio, para jogar de graça em outro turno',
            'jogar': f'{who.player.nickname} pode jogar {name}, do exílio, {UNTIL[until]}'}[kind]
    say(game, gp, said, kind='zone_change' if was != 'exile' else 'manual')
    return {'success': True}


def exilio_desmarcar(consumer, data, game, gp):
    obj = mine_or_refuse(game, gp, data.get('object_id'), 'exile', gone='Essa carta saiu do exílio.')
    if data.get('mostrar') is True and obj.is_face_down:
        obj.is_face_down = False
        obj.save(update_fields=['is_face_down'])
        say(game, gp, f'{gp.player.nickname} mostrou a carta exilada: {_name(obj)}')
        if data.get('manter') is True:
            return {'success': True}
    if str(obj.id) not in _dict(bucket(game.table_state).get('marcas')) and not data.get('mostrar'):
        raise Refused('Essa carta não está marcada.')
    if obj.is_face_down:
        raise Refused('Mostre a carta para a mesa antes de tirar a marca: virada para baixo, ninguém saberia qual é.')
    _unmark(game, obj.id)
    if not data.get('mostrar'):
        say(game, gp, f'{gp.player.nickname} tirou a marca de {_name(obj)}')
    return {'success': True}


def exilio_tempo(consumer, data, game, gp):
    obj = mine_or_refuse(game, gp, data.get('object_id'), 'exile', gone='Essa carta saiu do exílio.')
    old = _c().to_int((obj.counters or {}).get(TIME), 0, 0, 99)
    new = max(0, min(99, old + (-1 if data.get('delta') == -1 else 1)))
    if new != old:
        obj.counters = {**(obj.counters or {}), TIME: new}
        obj.save(update_fields=['counters'])
        say(game, gp, f'{_c().public_name(obj)}: marcadores de tempo {old} -> {new}', kind='counter_change')
        _ready(game, obj, new)
    return {'success': True, 'tempo': new}


def _ready(game, obj, left):
    mark = _dict(bucket(fresh_table(game)).get('marcas')).get(str(obj.id))
    if left == 0 and mark and mark.get('tipo') == 'suspensa':
        notice(game.id, mark['seat'], 'pronta', f'{_c().public_name(obj)} ficou sem marcadores de tempo: jogue agora, sem pagar.', str(obj.id))


def waits(mark, obj, turn):
    """Por que ainda nao da para jogar ('' quando da)."""
    if mark.get('tipo') == 'suspensa' and _c().to_int((obj.counters or {}).get(TIME), 0, 0, 99) > 0:
        return 'Ainda tem marcadores de tempo.'
    if mark.get('tipo') in ('guardada', 'tramada') and mark.get('turno') == turn:
        return 'Só a partir de outro turno.'
    return ''


def exilio_jogar(consumer, data, game, gp):
    obj = find(game, data.get('object_id'), 'exile')
    mark = _dict(bucket(game.table_state).get('marcas')).get(str(obj.id)) if obj else None
    if obj is None or not mark:
        raise Refused('Essa carta não está mais marcada para jogar.')
    if mark.get('seat') != gp.seat_position:
        raise Refused('Essa carta está marcada para outra pessoa jogar.')
    wait = waits(mark, obj, game.turn_number)
    if wait and data.get('mesmo_assim') is not True:
        return {'success': False, 'error': wait, 'code': 'cedo'}
    obj.is_face_down = False
    play_it(consumer, game, gp, obj, 'do exílio' + (', sem pagar o custo' if mark.get('gratis') else ''))
    _unmark(game, obj.id)
    drop_notices(game.id, gp.seat_position, lambda row: row.get('card') == str(obj.id))
    return {'success': True}


def play_it(consumer, game, gp, obj, whence):
    """Joga a carta de outra zona pelo caminho de sempre: permanente entra, magica espera o Resolver, bot pode reagir."""
    if obj.controller_id != gp.id or obj.zone == 'exile':
        obj.controller = gp
        obj.save(update_fields=['controller', 'is_face_down'])
    if (obj.counters or {}).get(TIME) == 0:
        obj.counters = {key: value for key, value in obj.counters.items() if key != TIME}
        obj.save(update_fields=['counters'])
    land = 'Land' in ((obj.card.type_line if obj.card else '') or '').split(' // ')[0]
    move = {'object_id': str(obj.id), 'zone': 'battlefield'}
    held = _c().bot_before_action(consumer, 'move_card', {**move, 'cast': True})     # daqui e conjurar: um bot pode anular
    try:
        result = _run(consumer, 'move_card', move, f'{gp.player.nickname} jogou {_name(obj)} {whence}', 'land' if land else 'cast')
        _c().bot_after_action(held, result)
    finally:
        _c().bot_close_action(held)


def turn_changed(game, active, old_seat, old_turn, upkeep=True):
    """Virou o turno: marca vencida sai (a carta fica no exilio) e a suspensa de quem joga perde um marcador."""
    from game.models import GameObject
    marks = _dict(bucket(fresh_table(game)).get('marcas'))
    if not marks:
        return
    here = {str(obj.id): obj for obj in GameObject.objects.select_related('card', 'owner__player').filter(game=game, id__in=list(marks), zone='exile')}
    over = [key for key, mark in marks.items() if key in here and (
        mark.get('ate') == 'turno' or mark.get('ate') == 'proximo' and mark.get('seat') == old_seat and old_turn > (mark.get('turno') or 0))]
    gone = {key for key in marks if key not in here} | set(over)

    def apply(mine):
        # virada para baixo, quem podia ver continua vendo: so o direito de jogar acaba
        mine['marcas'] = {key: value if key not in gone else {**value, 'tipo': 'vencida', 'ate': 'sempre'} for key, value in _dict(mine.get('marcas')).items()
                          if key not in gone or key in here and here[key].is_face_down}
    if gone:
        change(game.id, apply)
    names = [_c().public_name(here[key]) for key in over]
    if names:
        say(game, None, 'Acabou o prazo para jogar do exílio: ' + ', '.join(names))
    for key, mark in marks.items():
        if not upkeep or key not in here or mark.get('tipo') != 'suspensa' or mark.get('seat') != active.seat_position:
            continue
        obj = here[key]
        old = _c().to_int((obj.counters or {}).get(TIME), 0, 0, 99)
        if not old:
            continue
        obj.counters = {**obj.counters, TIME: old - 1}
        obj.save(update_fields=['counters'])
        left = old - 1
        say(game, active, f'{_name(obj)} perdeu um marcador de tempo ' + (f"({'falta' if left == 1 else 'faltam'} {left})" if left else '(era o último)'), kind='counter_change')
        _ready(game, obj, left)


# ---------------------------------------------------------------- o que volta sozinho
def _backs(mine):
    return [item for item in mine.get('voltas') or [] if isinstance(item, dict)]


def _link_end(game, obj):
    def apply(mine):
        mine['voltas'] = [item for item in _backs(mine) if item.get('id') != str(obj.id)] + [
            {'id': str(obj.id), 'turno': game.turn_number, 'tarde': game.current_phase in ('end', 'cleanup')}]     # a etapa final ja comecou: e a do outro turno
    change(game.id, apply)


def _unlink(game, ident):
    """Uma carta so tem uma volta marcada: a nova substitui a antiga. Devolve se havia."""
    key = str(ident)

    def apply(mine):
        old = _backs(mine)
        mine['voltas'] = [item for item in old if item.get('id') != key]
        return len(old) != len(mine['voltas'])
    had = change(game.id, apply)
    return bool(contra._take(game.id, lambda source, item: item.get('id') == key)) or had


def _source(game, data, obj):
    source = find(game, data.get('source_id'), 'battlefield')
    if source is None:
        raise Refused('Escolha a carta do campo que segura esta.')
    if source.id == obj.id:
        raise Refused('Escolha outra carta: ela não pode segurar a si mesma.')
    return source


def volta_campo(consumer, data, game, gp):
    """Exila (se ainda esta no campo) e marca quando volta: 'ja', 'fim' (proxima etapa final) ou 'fonte' (quando outra carta sair)."""
    when = data.get('quando')
    if when not in ('ja', 'fim', 'fonte'):
        raise Refused('Escolha quando a carta volta.')
    obj = mine_or_refuse(game, gp, data.get('object_id'), 'battlefield', 'exile', gone='Essa carta não está mais no campo nem no exílio.')
    if obj.is_token:
        raise Refused('Ficha exilada deixa de existir: ela não volta.')
    source = _source(game, data, obj) if when == 'fonte' else None
    nick, name = gp.player.nickname, _c().public_name(obj)
    said = {'ja': 'e ela volta já', 'fim': 'até a próxima etapa final', 'fonte': f'até {_c().public_name(source)} sair do campo' if source else ''}[when]
    if obj.zone == 'battlefield':
        _run(consumer, 'move_card', {'object_id': str(obj.id), 'zone': 'exile'}, f'{nick} exilou {name} {said}')
        obj.refresh_from_db()
        if obj.counters:
            obj.counters = {}      # volta como carta nova
            obj.save(update_fields=['counters'])
    else:
        _unlink(game, obj.id)
        if when != 'ja':
            say(game, gp, f'{name} fica no exílio {said}')
    if obj.is_face_down:
        obj.is_face_down = False
        obj.save(update_fields=['is_face_down'])
    if when == 'ja':
        _return(game, [str(obj.id)])
    elif when == 'fim':
        _link_end(game, obj)
    else:
        contra.hold(game, source.id, obj.id, 'exile', obj.owner.seat_position)
    return {'success': True}


def volta_dono(consumer, data, game, gp):
    """Empresta a carta (seat) ou so marca a devolucao da que ja esta aqui: no fim do turno ou quando outra carta sair."""
    when = data.get('quando')
    if when not in ('fim', 'fonte'):
        raise Refused('Escolha até quando.')
    obj = mine_or_refuse(game, gp, data.get('object_id'), 'battlefield', gone='Essa carta não está no campo.')
    source = _source(game, data, obj) if when == 'fonte' else None
    until = 'até o fim do turno' if when == 'fim' else f'até {_c().public_name(source)} sair do campo'
    name = _c().public_name(obj)
    if data.get('seat') is not None:
        target = seat_or_refuse(game, data.get('seat'))
        home = obj.controller
        if target.id == home.id:
            raise Refused(f'{target.player.nickname} já controla essa carta.')
        _unlink(game, obj.id)
        _run(consumer, 'move_card', {'object_id': str(obj.id), 'zone': 'battlefield', 'target_seat': target.seat_position},
             f'{gp.player.nickname} passou {name} para {target.player.nickname} {until}')
    else:
        home = obj.owner
        if obj.controller_id == home.id:
            raise Refused('Essa carta já está com quem é dono dela.')
        _unlink(game, obj.id)
        say(game, gp, f'{name} volta para {home.player.nickname}: {until}')
    contra.hold(game, source.id if source else obj.id, obj.id, 'control' if source else 'eot', home.seat_position)
    return {'success': True}


def volta_cancelar(consumer, data, game, gp):
    obj = mine_or_refuse(game, gp, data.get('object_id'))
    if not _unlink(game, obj.id):
        raise Refused('Essa carta não tem volta marcada.')
    say(game, gp, f'{gp.player.nickname} cancelou a volta de {_c().public_name(obj)}')
    return {'success': True}


def _return(game, ids):
    from game.models import GameObject
    from .pedidos import Hands
    names = []
    for obj in GameObject.objects.select_related('card', 'owner__player').filter(game=game, id__in=ids, zone='exile'):
        name = _name(obj)
        done = Hands.of(game, obj.owner).do('move_card', {'object_id': str(obj.id), 'zone': 'battlefield', 'put': True},
                                            say=f'{name} voltou do exílio para o campo de {obj.owner.player.nickname}', soft=True)
        if done:
            names.append(name)
            from engine.bot import seats as S
            if S.is_bot_gp(obj.owner_id):
                S.mark_fresh(game.id, obj.owner.seat_position, [str(obj.id)])
    return names


def end_step(game):
    """Etapa final: o que foi exilado "ate a proxima etapa final" volta agora."""
    def apply(mine):
        rows = _backs(mine)
        mine['voltas'] = [item for item in rows if item.get('tarde') and item.get('turno') == game.turn_number]
        return [item['id'] for item in rows if item not in mine['voltas']]
    try:
        if _backs(bucket(fresh_table(game))):
            _return(game, change(game.id, apply) or [])
    except Exception:
        log.exception('mesa: falha ao devolver as cartas da partida %s', game.id)


_UNTIL_GONE = re.compile(r'\buntil [^.]*? leaves the battlefield|for as long as [^.]*? remains (?:on the battlefield|tapped)|for as long as you control', re.I)
_NEXT_END = re.compile(r'return [^.]*? to the battlefield [^.]*?at the beginning of the next end step', re.I)
_EOT = re.compile(r'gains? control of [^.]*? until end of turn', re.I)


def after_ask(game, ask, object_id, home):
    """PEDIDOS: a carta foi exilada ou tomada a pedido. Se o texto de quem pediu diz ate quando, a volta ja fica marcada."""
    try:
        source, obj = find(game, _dict(ask.get('src')).get('id')), find(game, object_id)
        if source is None or obj is None or obj.is_token or source.id == obj.id:
            return
        from engine.assist import board
        text = board.face(source)['text'] or ''
        there = source.zone == 'battlefield' and not re.search(r'\b(?:Instant|Sorcery)\b', board.face(source)['type_line'] or '')
        if ask.get('op') == 'exile' and obj.zone == 'exile':
            if _NEXT_END.search(text):
                _link_end(game, obj)
                said = 'até a próxima etapa final'
            elif there and _UNTIL_GONE.search(text):
                contra.hold(game, source.id, obj.id, 'exile', obj.owner.seat_position)
                said = f'até {_c().public_name(source)} sair do campo'
            else:
                return
        elif ask.get('op') == 'control' and obj.zone == 'battlefield':
            if _EOT.search(text):
                contra.hold(game, source.id, obj.id, 'eot', home.seat_position)
                said = 'até o fim do turno'
            elif there and _UNTIL_GONE.search(text):
                contra.hold(game, source.id, obj.id, 'control', home.seat_position)
                said = f'até {_c().public_name(source)} sair do campo'
            else:
                return
        else:
            return
        say(game, None, f'{_c().public_name(obj)}: {said}. A mesa devolve sozinha')
    except Exception:
        log.exception('mesa: falha ao marcar a volta na partida %s', game.id)


# ---------------------------------------------------------------- o topo da biblioteca
def _library(game, gp):
    from game.models import GameObject
    return GameObject.objects.select_related('card').filter(game=game, owner=gp, zone='library').order_by('zone_position', 'id')


def _top(game, gp, count):
    top = list(_library(game, gp)[:count])
    if not top:
        raise Refused('Sua biblioteca está vazia.')
    return top


def _several(count):
    return 'uma carta' if count == 1 else f'{count} cartas'


def topo_exilar(consumer, data, game, gp):
    top = _top(game, gp, _c().to_int(data.get('count'), 1, 1, 30))
    hidden, until, nick = data.get('escondida') is True, data.get('ate'), gp.player.nickname
    names = [_name(obj) for obj in top]
    if hidden:
        for obj in top:
            _hide_in_exile(game, obj)
        say(game, gp, f"{nick} exilou {_several(len(top))} do topo, {'virada' if len(top) == 1 else 'viradas'} para baixo", kind='zone_change', **{'from': 'library', 'to': 'exile'})
    else:
        for obj, name in zip(top, names):
            _run(consumer, 'move_card', {'object_id': str(obj.id), 'zone': 'exile'}, f'{nick} exilou {name} do topo da biblioteca')
    if until in UNTIL or hidden:
        for obj in top:
            _mark(game, obj, {'seat': gp.seat_position, 'tipo': 'jogar' if until in UNTIL else 'vencida', 'ate': until if until in UNTIL else 'sempre',
                              'turno': game.turn_number, 'gratis': data.get('gratis') is True, 've': [gp.seat_position] if hidden and data.get('eu_vejo') is not False else []})
        if until in UNTIL:
            say(game, gp, f"{nick} pode {'jogá-la' if len(top) == 1 else 'jogá-las'} {UNTIL[until]}")
    return {'success': True, 'count': len(top)}


def _show(game, gp, top, title, found=(), how='topo'):
    change(game.id, lambda mine: mine.update(revelado={'seat': gp.seat_position, 'ids': [str(obj.id) for obj in top], 'titulo': title,
                                                       'achou': [str(obj.id) for obj in found], 'como': how}))


def topo_revelar(consumer, data, game, gp):
    top = _top(game, gp, _c().to_int(data.get('count'), 1, 1, 60))
    _show(game, gp, top, f'{gp.player.nickname} revelou {_several(len(top))} do topo')
    names = ', '.join(_name(obj) for obj in top[:8]) + ('...' if len(top) > 8 else '')
    say(game, gp, f'{gp.player.nickname} revelou {_several(len(top))} do topo: {names}')
    return {'success': True, 'count': len(top)}


def topo_ate(consumer, data, game, gp):
    """Cascata (terreno nao conta, valor de mana menor), descobrir N (menor ou igual) ou ate achar um tipo."""
    how = data.get('como')
    value = _c().to_int(data.get('valor'), None, 0, 99)
    if how in ('cascata', 'descobrir'):
        if value is None:
            raise Refused('Diga o valor de mana.')

        def fits(card, kinds):
            return 'Land' not in kinds and (float(card.cmc or 0) < value if how == 'cascata' else float(card.cmc or 0) <= value)
        goal = f'cascata {value}' if how == 'cascata' else f'descobrir {value}'
    elif how == 'tipo' and (data.get('tipo') in TYPES or data.get('tipo') == 'nonland'):
        word, said = TYPES.get(data.get('tipo'), ('', 'uma carta que não é terreno'))

        def fits(card, kinds):
            return word in kinds if word else 'Land' not in kinds
        goal = f'até achar {said}'
    else:
        raise Refused('Escolha até quando revelar.')
    top, found = [], None
    for obj in _library(game, gp):
        top.append(obj)
        card = obj.card
        if card is not None and fits(card, (card.type_line or '').split(' // ')[0].split(' \u2014 ')[0].split()):
            found = obj
            break
    if not top:
        raise Refused('Sua biblioteca está vazia.')
    nick = gp.player.nickname
    title = f'{nick}: {goal}'
    _show(game, gp, top, title, [found] if found else [], how)
    say(game, gp, f'{title}. Revelou {_several(len(top))}' + (f' e achou {_name(found)}' if found else ' e não achou'))
    return {'success': True, 'count': len(top), 'achou': str(found.id) if found else None}


def revealed(game, mine):
    """(quem revelou, cartas, dados) enquanto elas ainda sao o topo da biblioteca; senao None (embaralhou, comprou...)."""
    data = _dict(mine.get('revelado'))
    if not data.get('ids'):
        return None
    gp = game.players.select_related('player').filter(seat_position=data.get('seat')).first()
    if gp is None:
        return None
    top = list(_library(game, gp)[:len(data['ids'])])
    if [str(obj.id) for obj in top] != data['ids']:
        return None
    return gp, top, data


def revelado_fim(consumer, data, game, gp):
    """Cada carta vai para onde o dono escolheu. `destinos` = {id: destino}; as outras seguem `resto`."""
    now = revealed(game, bucket(game.table_state))
    if now is None or now[0].id != gp.id:
        change(game.id, lambda mine: mine.pop('revelado', None))
        raise Refused('O topo da biblioteca mudou: revele de novo.')
    _, top, _ = now
    chosen, rest = _dict(data.get('destinos')), data.get('resto')
    order = [str(item) for item in data.get('ordem')] if isinstance(data.get('ordem'), list) else []
    if order:
        top.sort(key=lambda obj: order.index(str(obj.id)) if str(obj.id) in order else len(order))
    goes = {str(obj.id): chosen.get(str(obj.id), rest) for obj in top}
    if any(not isinstance(dest, str) or dest not in DESTS for dest in goes.values()):
        raise Refused('Diga para onde vai cada carta.')
    change(game.id, lambda mine: mine.pop('revelado', None))
    nick = gp.player.nickname
    # primeiro o que fica na biblioteca (posicao), depois o que sai dela
    for dest in ('top', 'bottom', 'random'):
        rows = [obj for obj in top if goes[str(obj.id)] == dest]
        if not rows:
            continue
        if dest == 'random':
            random.shuffle(rows)
        _place(game, gp, rows, under=dest != 'top')
        say(game, gp, f'{nick} pôs {_several(len(rows))} ' + {'top': 'de volta no topo', 'bottom': 'no fundo da biblioteca',
                                                              'random': 'no fundo da biblioteca, em ordem aleatória'}[dest])
    for obj in top:
        dest = goes[str(obj.id)]
        key, name = str(obj.id), _name(obj)
        if dest == 'battlefield':
            free = data.get('conjurar') is True
            if free:
                play_it(consumer, game, gp, obj, 'da biblioteca, sem pagar o custo')
            else:
                _run(consumer, 'move_card', {'object_id': key, 'zone': 'battlefield', 'put': True}, f'{nick} pôs {name} em campo, da biblioteca', 'put')
        elif dest == 'hand':
            _run(consumer, 'move_card', {'object_id': key, 'zone': 'hand'}, f'{nick} pôs {name} na mão')
        elif dest == 'graveyard':
            _run(consumer, 'move_card', {'object_id': key, 'zone': 'graveyard'}, f'{nick} pôs {name} no cemitério, do topo da biblioteca')
        elif dest in ('exile', 'exile_play'):
            _run(consumer, 'move_card', {'object_id': key, 'zone': 'exile'}, f'{nick} exilou {name} do topo da biblioteca')
            if dest == 'exile_play':
                _mark(game, obj, {'seat': gp.seat_position, 'tipo': 'jogar', 'ate': 'turno', 'turno': game.turn_number, 'gratis': False, 've': []})
    return {'success': True}


def _place(game, gp, rows, under):
    from game.models import GameObject
    ids = {obj.id for obj in rows}
    others = [obj for obj in _library(game, gp) if obj.id not in ids]
    if under:
        last = max([obj.zone_position for obj in others] or [-1])
        for step, obj in enumerate(rows, 1):
            obj.zone_position = last + step
        GameObject.objects.bulk_update(rows, ['zone_position'])
        return
    everything = rows + others
    for position, obj in enumerate(everything):
        obj.zone_position = position
    GameObject.objects.bulk_update(everything, ['zone_position'], batch_size=200)


HANDLERS = {'exilio_marcar': exilio_marcar, 'exilio_desmarcar': exilio_desmarcar, 'exilio_tempo': exilio_tempo, 'exilio_jogar': exilio_jogar,
            'volta_campo': volta_campo, 'volta_dono': volta_dono, 'volta_cancelar': volta_cancelar, 'topo_exilar': topo_exilar,
            'topo_revelar': topo_revelar, 'topo_ate': topo_ate, 'revelado_fim': revelado_fim}
UNDO = {'exilio_marcar': 'marcar no exílio', 'exilio_desmarcar': 'tirar a marca do exílio', 'exilio_tempo': 'marcador de tempo',
        'exilio_jogar': 'jogar do exílio', 'volta_campo': 'exilar e voltar', 'volta_dono': 'devolução marcada', 'volta_cancelar': 'cancelar a volta',
        'topo_exilar': 'exilar do topo', 'topo_revelar': 'revelar o topo', 'topo_ate': 'revelar até achar', 'revelado_fim': 'guardar as cartas reveladas'}


# ---------------------------------------------------------------- o que vai para a tela
def state(game, table, mine, objects, cards, seat_of, on_field, private):
    out = {}
    exiled = {str(obj.id): obj for obj in objects if obj.zone == 'exile'}
    marks = {}
    for key, mark in _dict(mine.get('marcas')).items():
        obj = exiled.get(key)
        if obj is None:
            continue
        owner = seat_of.get(obj.owner_id)
        if obj.is_face_down:
            info = face_data(obj, cards.get(obj.card_id))
            for seat in mark.get('ve') or ():
                private.setdefault(str(seat), {}).setdefault('faces', {})[key] = info
        if mark.get('tipo') != 'vencida':
            marks[key] = {'seat': mark.get('seat'), 'tipo': mark.get('tipo'), 'ate': mark.get('ate'), 'gratis': bool(mark.get('gratis')),
                          'dono': owner, 'tempo': _c().to_int((obj.counters or {}).get(TIME), 0, 0, 99), 'espera': waits(mark, obj, game.turn_number)}
    if marks:
        out['marcas'] = marks
    backs = {item['id']: {'quando': 'fim'} for item in _backs(mine) if item['id'] in exiled}
    names = {str(obj.id): obj for obj in objects if obj.zone in ('battlefield', 'phased')}
    for source, items in contra.held(table).items():
        for item in items:
            here = item['id'] in exiled if item.get('how') == 'exile' else item['id'] in on_field
            if here:
                holder = names.get(source)
                if holder is not None:
                    holder.card = holder.card if holder.card_id is None else cards.get(holder.card_id)
                backs[item['id']] = {'quando': 'fim' if item['how'] == 'eot' else 'fonte', 'dono': item.get('seat') if item['how'] != 'exile' else None,
                                     'fonte': source if holder is not None and item['how'] != 'eot' else None,
                                     'nome': _c().public_name(holder) if holder is not None and item['how'] != 'eot' else ''}
    if backs:
        out['voltas'] = backs
    now = revealed(game, mine)
    if now is not None:
        gp, top, data = now
        out['revelado'] = {'seat': gp.seat_position, 'titulo': data.get('titulo') or '', 'como': data.get('como') or '', 'achou': data.get('achou') or [],
                           'cartas': [face_data(obj) for obj in top]}
    return out
