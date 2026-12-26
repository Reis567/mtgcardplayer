"""Mesa entre pessoas: o que cada um jogou, em frase de gente, e o que a tela mostra aos outros.

A partida contra a maquina ja avisava as jogadas dos bots (carta grande por instantes, resumo quando a vez
volta, painel "Jogadas"). Aqui a mesa de pessoas ganha o mesmo, no mesmo formato, para a mesma tela
(static/js/bot.js) desenhar: `state` devolve em `gente` as chaves `feed`, `combat` e `last` que ela ja le.

As linhas do registro que sao jogada levam em GameAction.data a chave `play`:
    {'k': 'cast' | 'land' | 'put' | 'left' | 'down' | 'attack' | 'activate' | 'token' | 'resolve' | 'combat',
     'id', 'card', 'image', 'marks': [{'id', 'name', 'image', 'seat'}]}
Carta escondida (mao, biblioteca) e virada para baixo nunca entram ali com nome, imagem ou id.
"""
from django.db.models import Q

FROM = {'hand': 'da mão', 'battlefield': 'do campo', 'graveyard': 'do cemitério', 'exile': 'do exílio',
        'library': 'da biblioteca', 'command': 'da zona de comando', 'stack': 'da pilha'}
TO = {'hand': 'a mão', 'battlefield': 'o campo', 'graveyard': 'o cemitério', 'exile': 'o exílio',
      'library': 'a biblioteca', 'command': 'a zona de comando', 'stack': 'a pilha'}
FEED_SIZE = 40       # o mesmo da partida contra a maquina: a tela guarda o que ja viu
MARKS_MAX = 8


def has_bots(table):
    bot = (table or {}).get('bot')
    return bool(isinstance(bot, dict) and bot.get('seats'))


def shown_name(obj):
    """O nome que se diz em voz alta: a face que entrou em jogo, sem a outra metade."""
    if obj.is_token and not obj.card_id:
        return obj.token_name
    card = obj.card
    if card is None:
        return 'Unknown'
    if obj.is_transformed and card.back_face_name and card.is_double_faced():
        return card.back_face_name
    if card.layout == 'split':
        return card.name
    return card.name.split(' // ')[0]


def image_of(obj):
    card = obj.card
    if card is None or obj.is_face_down:
        return ''
    if obj.is_transformed and card.is_double_faced():
        return card.back_face_image_small or ''
    return card.image_small or ''


def _is(card, word):
    return card is not None and word in (card.type_line or '').split(' // ')[0]


def told_move(nick, obj, old_zone, new_zone, to_nick='', face_down=False, was_face_down=False, drew=False, put=False):
    """(frase, tipo da jogada ou '') de uma carta que mudou de zona. So diz o nome do que a mesa toda ve."""
    if face_down:
        origin = 'do topo da biblioteca' if old_zone == 'library' else FROM.get(old_zone, '')
        return f'{nick} colocou no campo uma carta virada para baixo {origin}'.rstrip(), 'down'
    if old_zone == 'library' and new_zone == 'hand':
        # Do topo e compra; escolhida na biblioteca (tutor), a mesa so sabe que uma carta foi para a mao
        return (f'{nick} comprou uma carta', '') if drew else (f'{nick} pôs na mão uma carta da biblioteca', '')
    if old_zone == 'hand' and new_zone == 'library':
        return f'{nick} devolveu uma carta da mão para a biblioteca', ''
    if was_face_down and new_zone == 'battlefield':
        return (f'{nick} passou uma carta virada para baixo para o campo de {to_nick}' if to_nick
                else f'{nick} moveu uma carta virada para baixo no campo'), ''
    name = shown_name(obj)
    if was_face_down:
        return f'{nick} moveu {name} (estava virada para baixo) {FROM[old_zone]} para {TO.get(new_zone, new_zone)}', 'left'
    if new_zone == 'battlefield':
        if old_zone == 'battlefield':
            return (f'{nick} passou {name} para o campo de {to_nick}' if to_nick else f'{nick} moveu {name} no campo'), 'put' if to_nick else ''
        where = f' no campo de {to_nick}' if to_nick else ' em campo'
        origin = '' if old_zone == 'hand' else f', {FROM.get(old_zone, "")}'
        if _is(obj.card, 'Land'):
            if old_zone == 'hand' and not to_nick and not put:
                return f'{nick} jogou o terreno {name}', 'land'
            return f'{nick} pôs{where} o terreno {name}{origin}', 'land'
        if put or to_nick:
            return f'{nick} pôs {name}{where}{origin}', 'put'
        if old_zone == 'command':
            return f'{nick} conjurou {"o comandante " if obj.is_commander else ""}{name}', 'cast'
        if old_zone == 'hand':
            return f'{nick} conjurou {name}', 'cast'
        if _is(obj.card, 'Instant') or _is(obj.card, 'Sorcery'):
            return f'{nick} conjurou {name} {FROM.get(old_zone, "")}'.rstrip(), 'cast'
        return f'{nick} pôs {name}{where}{origin}', 'put'
    if old_zone == 'hand' and new_zone == 'graveyard':
        return f'{nick} descartou {name}', 'left'
    left = 'left' if old_zone == 'battlefield' else ''
    return f'{nick} moveu {name} {FROM.get(old_zone, "")} para {TO.get(new_zone, new_zone)}', left


def play(kind, obj=None, marks=None):
    """A chave `play` de uma linha do registro ({} quando nao e jogada)."""
    if not kind:
        return {}
    if kind == 'down' or obj is None:
        return {'play': {'k': kind, **({'marks': marks} if marks else {})}}
    return {'play': {'k': kind, 'id': str(obj.id), 'card': shown_name(obj), 'image': image_of(obj),
                     **({'marks': marks} if marks else {})}}


def mark_of(obj, seat):
    """Uma carta citada por uma jogada (alvo, atacante), como a mesa toda a ve."""
    if obj.is_face_down and obj.zone in ('battlefield', 'exile'):
        return {'id': str(obj.id), 'name': 'carta virada para baixo', 'image': '', 'seat': seat}
    return {'id': str(obj.id), 'name': shown_name(obj), 'image': image_of(obj), 'seat': seat}


def undone():
    """As linhas que o desfazer tira da lista de jogadas: as dos bots e as das pessoas."""
    return Q(data__bot=True) | Q(data__has_key='play')


def note_targets(game_id, seat, arrows):
    """Seta saindo de uma carta que acabou de ser jogada: o alvo entra na jogada. True se alguma mudou."""
    from .models import Game, GameAction, GameObject, GamePlayer
    from realtime.consumers import _ID_RE
    wanted = {}
    for arrow in arrows:
        source = str(arrow.get('sourceCardId') or '')
        if _ID_RE.fullmatch(source) and arrow.get('targetType') in ('card', 'player'):
            wanted.setdefault(source, []).append(arrow)
    if not wanted:
        return False
    game = Game.objects.filter(id=game_id).first()
    if game is None or has_bots(game.table_state):
        return False
    rows = GameAction.objects.filter(game=game, turn_number=game.turn_number, player__seat_position=seat,
                                     data__play__id__in=list(wanted)).order_by('-timestamp')
    changed, seen = False, set()
    for row in rows:
        source = row.data['play']['id']
        if source in seen or row.data['play'].get('k') not in ('cast', 'put', 'activate') or row.data.get('undone'):
            continue
        seen.add(source)
        marks = list(row.data['play'].get('marks') or [])
        for arrow in wanted[source]:
            mark = None
            if arrow['targetType'] == 'player':
                target = GamePlayer.objects.select_related('player').filter(
                    game=game, seat_position=arrow.get('targetSeat') if arrow.get('targetSeat') is not None else arrow.get('targetId')).first()
                if target is not None:
                    mark = {'id': 'p%d' % target.seat_position, 'name': target.player.nickname, 'image': '',
                            'seat': target.seat_position, 'player': True}
            elif _ID_RE.fullmatch(str(arrow.get('targetId') or '')):
                obj = GameObject.objects.select_related('card', 'controller').filter(
                    game=game, id=arrow['targetId']).exclude(zone__in=('hand', 'library')).first()
                if obj is not None:
                    mark = mark_of(obj, obj.controller.seat_position)
            if mark and len(marks) < MARKS_MAX and all(one['id'] != mark['id'] for one in marks):
                marks.append(mark)
        if marks != (row.data['play'].get('marks') or []):
            row.data = {**row.data, 'play': {**row.data['play'], 'marks': marks}}
            row.save(update_fields=['data'])
            changed = True
    return changed


def state(game, table, players):
    """{'gente': {...}} na mesa de pessoas; {'gente': None} na partida contra a maquina (la quem avisa e o bot)."""
    if has_bots(table):
        return {'gente': None}
    from .models import GameAction
    since = game.turn_number - len(players) - 1
    rows = GameAction.objects.filter(
        game=game, turn_number__gte=since, data__has_key='play').select_related('player').order_by('-timestamp')[:FEED_SIZE * 2]
    feed = []
    for row in rows:
        if row.data.get('undone'):
            continue
        shown = row.data['play'] if isinstance(row.data.get('play'), dict) else {}
        feed.append({
            'id': str(row.id), 'text': row.display_text, 'turn': row.turn_number,
            'seat': row.data.get('attacker', row.player.seat_position if row.player_id else None), 'kind': shown.get('k') or '',
            'card': shown.get('card') or '', 'card_id': shown.get('id') or '', 'image': shown.get('image') or '',
            'marks': shown.get('marks') or [], 'combat': row.data.get('combat') or '',
        })
        if len(feed) >= FEED_SIZE:
            break
    from . import duelo
    return {'gente': {'feed': feed, 'started': True, **duelo.state(game, table, players)}}
