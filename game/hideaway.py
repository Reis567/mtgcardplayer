"""HIDEAWAY: a carta que um permanente esconde (Mosswort Bridge, Fight Rigging, Watcher for Tomorrow...).

"Hideaway N": ao entrar, quem controla olha as N do topo, exila uma virada para baixo e poe o resto no fundo
em ordem aleatoria. Depois, quando a condicao escrita na carta se cumpre, joga a escondida sem pagar.

O que fica guardado em table_state['hideaway']:
    {'links': {fonte: {'cards': [ids], 'back': bool}}, 'pending': [{'source', 'seat', 'left': [n, ...]}]}
Nada disso vai cru para a tela. A carta escondida sai do servidor sempre como o verso, para todos; quem
controla a fonte recebe a face so quando pede (acao `hideaway_peek`, resposta que vai so para quem pediu).

O bot usa as mesmas funcoes (amounts, hide, hidden_by, release, condition) e escolhe por conta propria.
"""
import random
import re

KEY = 'hideaway'
ACTIONS = ('hideaway_look', 'hideaway_hide', 'hideaway_ask', 'hideaway_skip', 'hideaway_peek', 'hideaway_play')
HIDDEN = 'uma carta virada para baixo'

_REMINDER = re.compile(r'\([^()]*\)')
_KEYWORD = re.compile(r'hideaway(?:\s+(\d+))?$', re.I)
_BACK = re.compile(r'leaves the battlefield, put the exiled card into its owner.s hand', re.I)
_NUMBERS = {word: value for value, word in enumerate(
    'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen '
    'seventeen eighteen nineteen twenty'.split())}
_N = r'(\d+|' + '|'.join(sorted(_NUMBERS, key=len, reverse=True)) + ')'


# ---------------------------------------------------------------- o texto da carta
def amounts(oracle_text):
    """Quantas cartas olhar, uma vez por hideaway: Mosswort Bridge = [4], Evercoat Ursine = [3, 3], sem hideaway = []."""
    found = []
    for line in _REMINDER.sub('', oracle_text or '').splitlines():
        parts = [_KEYWORD.match(part.strip()) for part in line.strip().rstrip('.').split(',')]
        if parts and all(parts):
            found += [int(part.group(1) or 4) for part in parts]   # a primeira versao da regra nao tinha numero: eram 4
    return found


def play_line(oracle_text):
    """A linha da carta que diz quando a escondida pode ser jogada (ou para onde ela vai)."""
    for line in _REMINDER.sub('', oracle_text or '').splitlines():
        if re.search(r'exiled card|cards? exiled with', line, re.I):
            return line.strip()
    return ''


def goes_to_hand(oracle_text):
    """Watcher for Tomorrow: a escondida nao e jogada, vai para a mao do dono quando a fonte sai."""
    return bool(_BACK.search(oracle_text or ''))


def text_of(obj):
    """O texto que vale agora para esta carta do campo ('' se ela esta virada para baixo)."""
    if obj is None or obj.is_face_down:
        return ''
    card = obj.card     # ficha de copia tambem tem a carta (o texto guardado na ficha perde as linhas)
    if card is None:
        return obj.token_abilities or ''
    if obj.is_transformed and card.back_face_name:
        return card.back_face_oracle_text or ''
    return card.oracle_text or ''


def _name(obj):
    from .gente import shown_name
    return 'uma carta virada para baixo' if obj.is_face_down else shown_name(obj)


# ---------------------------------------------------------------- o que fica guardado
def _read(table):
    saved = (table or {}).get(KEY)
    saved = saved if isinstance(saved, dict) else {}
    links = saved.get('links') if isinstance(saved.get('links'), dict) else {}
    pending = saved.get('pending') if isinstance(saved.get('pending'), list) else []
    return ({str(key): {'cards': [str(one) for one in link.get('cards') or ()], 'back': bool(link.get('back'))}
             for key, link in links.items() if isinstance(link, dict)},
            [item for item in pending if isinstance(item, dict) and item.get('left')])


def _fresh(game):
    """O table_state gravado agora (o do objeto `game` pode ter ficado para tras no meio da jogada)."""
    from .models import Game
    return Game.objects.filter(id=game.id).values_list('table_state', flat=True).first() or {}


def _change(game, change):
    """change(links, pending) -> (links, pending, resultado), gravado sobre o estado mais recente da mesa."""
    from realtime.consumers import update_table

    def apply(table):
        links, pending, result = change(*_read(table))
        links = {key: link for key, link in links.items() if link['cards']}
        if links or pending:
            table[KEY] = {'links': links, 'pending': pending}
        else:
            table.pop(KEY, None)
        return result
    return update_table(game.id, apply)


# ---------------------------------------------------------------- esconder, ver, soltar
def hide(game, gp, source_obj, card_obj, rest_objs, rng=None):
    """Exila card_obj virada para baixo, ligada a source_obj, e poe rest_objs no fundo em ordem aleatoria.

    Nao escreve no registro: quem chama diz a frase (note_hidden)."""
    from .models import GameObject
    card_obj.zone = 'exile'
    card_obj.is_face_down = True
    card_obj.is_tapped = card_obj.is_transformed = card_obj.is_revealed = False
    card_obj.controller_id = card_obj.owner_id
    card_obj.save()
    rest = [obj for obj in rest_objs if obj.id != card_obj.id]
    (rng or random).shuffle(rest)
    if rest:
        last = GameObject.objects.filter(game=game, owner_id=rest[0].owner_id, zone='library').exclude(
            id__in=[obj.id for obj in rest]).order_by('-zone_position').values_list('zone_position', flat=True).first()
        for step, obj in enumerate(rest, 1):
            obj.zone_position = (-1 if last is None else last) + step
        GameObject.objects.bulk_update(rest, ['zone_position'])
    key, card_key, back = str(source_obj.id), str(card_obj.id), goes_to_hand(text_of(source_obj))

    def add(links, pending):
        link = links.get(key) or {'cards': [], 'back': back}
        links[key] = {'cards': [one for one in link['cards'] if one != card_key] + [card_key], 'back': link['back'] or back}
        return links, pending, None
    _change(game, add)


def note_hidden(game, gp, source_obj, count):
    """A linha do registro de quem escondeu: diz a fonte, nunca a carta."""
    from .models import GameAction
    GameAction.objects.create(
        game=game, action_type='zone_change', player=gp,
        data={'card': HIDDEN, 'from': 'library', 'to': 'exile', 'hideaway': _name(source_obj)},
        display_text=f"{gp.player.nickname} olhou {count} carta{'' if count == 1 else 's'} do topo e escondeu uma: {_name(source_obj)}"[:250],
        turn_number=game.turn_number, phase=game.current_phase)


def hidden_by(game, source_id):
    """As cartas que esta fonte escondeu e que continuam exiladas, na ordem em que foram escondidas."""
    from .models import GameObject
    link = _read(_fresh(game))[0].get(str(source_id))
    if not link:
        return []
    found = {str(obj.id): obj for obj in GameObject.objects.select_related('card').filter(
        game=game, id__in=link['cards'], zone='exile', is_face_down=True)}
    return [found[key] for key in link['cards'] if key in found]


def release(game, source_id, card_id):
    """A carta deixou de estar ligada a fonte (foi jogada, por exemplo)."""
    def drop(links, pending):
        if str(source_id) in links:
            links[str(source_id)]['cards'] = [one for one in links[str(source_id)]['cards'] if one != str(card_id)]
        return links, pending, None
    _change(game, drop)


# ---------------------------------------------------------------- entrar e sair do campo
def entered(game, obj):
    """A carta entrou no campo de uma pessoa: se tem hideaway, a escolha fica esperando (sobrevive a recarregar)."""
    from engine.bot.seats import is_bot_gp
    counts = amounts(text_of(obj))
    if not counts:
        return
    left(game, obj.id)      # saiu e voltou na mesma jogada: e outro permanente
    if is_bot_gp(obj.controller_id):
        return              # o bot escolhe por conta propria
    _wait(game, obj, counts)


def _wait(game, obj, counts):
    from .models import GamePlayer
    seat = GamePlayer.objects.filter(id=obj.controller_id).values_list('seat_position', flat=True).first()
    key = str(obj.id)

    def add(links, pending):
        return links, [item for item in pending if item.get('source') != key] + [
            {'source': key, 'seat': seat, 'left': list(counts)}], None
    _change(game, add)


def left(game, source_id):
    """A fonte saiu do campo: a escolha pendente cai e o vinculo se perde (Watcher for Tomorrow: vai para a mao)."""
    _drop(game, lambda key: key == str(source_id))


def _drop(game, gone):
    links, pending = _read(_fresh(game))
    if not any(gone(key) for key in links) and not any(gone(item.get('source')) for item in pending):
        return

    def cut(links, pending):
        return ({key: link for key, link in links.items() if not gone(key)},
                [item for item in pending if not gone(item.get('source'))],
                [link for key, link in links.items() if gone(key) and link['back']])
    for link in _change(game, cut) or ():
        _to_hand(game, link['cards'])


def _to_hand(game, ids):
    from .models import GameAction, GameObject
    for obj in GameObject.objects.select_related('owner__player').filter(
            game=game, id__in=ids, zone='exile', is_face_down=True):
        obj.zone, obj.is_face_down, obj.controller_id = 'hand', False, obj.owner_id
        obj.save()
        GameAction.objects.create(
            game=game, action_type='zone_change', player=obj.owner, data={'card': HIDDEN, 'from': 'exile', 'to': 'hand'},
            display_text=f'A carta escondida foi para a mão de {obj.owner.player.nickname}',
            turn_number=game.turn_number, phase=game.current_phase)


def settle(game):
    """Confere os vinculos com a mesa: vale para qualquer caminho por que a fonte ou a carta tenha saido."""
    from .models import GameObject
    links, pending = _read(_fresh(game))
    if not links and not pending:
        return
    sources = set(links) | {str(item.get('source')) for item in pending}
    here = {str(one) for one in GameObject.objects.filter(
        game=game, id__in=sources, zone__in=('battlefield', 'phased')).values_list('id', flat=True)}
    if sources - here:
        _drop(game, lambda key: key not in here)
    ids = [one for key, link in links.items() if key in here for one in link['cards']]
    kept = {str(one) for one in GameObject.objects.filter(
        game=game, id__in=ids, zone='exile', is_face_down=True).values_list('id', flat=True)}
    if set(ids) - kept:
        gone = set(ids) - kept

        def prune(links, pending):
            for link in links.values():
                link['cards'] = [one for one in link['cards'] if one not in gone]
            return links, pending, None
        _change(game, prune)


# ---------------------------------------------------------------- a condicao escrita na carta
def _number(word):
    return int(word) if word.isdigit() else _NUMBERS[word.lower()]


def check(game, gp, source_obj, oracle_text, view=None):
    """(True | False | None, frase curta com a conta). None: a mesa nao tem como conferir, quem joga decide."""
    line = play_line(oracle_text)
    if not line or goes_to_hand(oracle_text):
        return None, ''
    seat = gp.seat_position
    low = line.lower()

    def table():
        nonlocal view
        if view is None:
            from engine.bot.view import read_table
            game.table_state = _fresh(game)
            view = read_table(game)
        return view

    def creatures():
        return [perm for perm in table().field if perm.seat == seat and perm.is_creature]

    found = re.search(rf'if creatures you control have total power {_N} or greater', low)
    if found:
        need, have = _number(found.group(1)), sum(perm.power for perm in creatures())
        return have >= need, f'Poder total das suas criaturas: {have} de {need}'
    found = re.search(rf'if you control a creature with power {_N} or greater', low)
    if found:
        need, have = _number(found.group(1)), max([perm.power for perm in creatures()] or [0])
        return have >= need, f'Maior poder entre as suas criaturas: {have} de {need}'
    found = re.search(rf'if you control {_N} or more creatures with different powers', low)
    if found:
        need, have = _number(found.group(1)), len({perm.power for perm in creatures()})
        return have >= need, f'Criaturas suas com poderes diferentes: {have} de {need}'
    found = re.search(rf'if you control {_N} or more legendary creatures', low)
    if found:
        need = _number(found.group(1))
        have = sum(1 for perm in creatures() if not perm.face_down and 'legendary' in (perm.info.type_line or '').lower())
        return have >= need, f'Suas criaturas lendárias: {have} de {need}'
    found = re.search(rf'if you control {_N} or more creatures', low)
    if found:
        need, have = _number(found.group(1)), len(creatures())
        return have >= need, f'Suas criaturas: {have} de {need}'
    found = re.search(rf'if there are {_N} or more cards in your graveyard', low)
    if found:
        need, have = _number(found.group(1)), _count(game, 'graveyard').get(gp.id, 0)
        return have >= need, f'Cartas no seu cemitério: {have} de {need}'
    found = re.search(rf'if you have {_N} or more cards in hand', low)
    if found:
        need, have = _number(found.group(1)), _count(game, 'hand').get(gp.id, 0)
        return have >= need, f'Cartas na sua mão: {have} de {need}'
    if 'if each player has no cards in hand' in low:
        held = _count(game, 'hand')
        have = sum(held.get(player.id, 0) for player in game.players.all() if player.is_alive)
        return have == 0, 'Ninguém tem cartas na mão' if have == 0 else f'Cartas nas mãos de todos: {have} (precisa ser 0)'
    found = re.search(rf'if a library has {_N} or fewer cards', low)
    if found:
        need, held = _number(found.group(1)), _count(game, 'library')
        have = min([held.get(player.id, 0) for player in game.players.all() if player.is_alive] or [0])
        return have <= need, f'Menor biblioteca da mesa: {have} (precisa ter {need} ou menos)'
    found = re.search(rf'if you attacked with {_N} or more creatures this turn', low)
    if found:
        need, have = _number(found.group(1)), _attacked(game, gp)
        if have >= need:
            return True, f'Você atacou com {have} criaturas neste turno'
        return None, f'Precisa ter atacado com {need} criaturas neste turno'
    return None, ''


def _count(game, zone):
    from django.db.models import Count
    from .models import GameObject
    return {row['owner_id']: row['total'] for row in GameObject.objects.filter(game=game, zone=zone).values(
        'owner_id').annotate(total=Count('id')).order_by()}


def _attacked(game, gp):
    """Com quantas criaturas atacou neste turno, pelo que ficou no registro (0 se ninguem marcou o ataque na mesa)."""
    from .models import GameAction
    best = 0
    for data in GameAction.objects.filter(game=game, player=gp, turn_number=game.turn_number, action_type='attack').values_list('data', flat=True):
        if isinstance(data, dict) and data.get('defender') and not data.get('undone') and isinstance(data.get('attackers'), list):
            best = max(best, len(data['attackers']))
    return best


def condition(game, gp, source_obj, oracle_text):
    """A condicao para jogar a escondida esta cumprida? True, False ou None (a mesa nao sabe conferir)."""
    return check(game, gp, source_obj, oracle_text)[0]


# ---------------------------------------------------------------- o que vai para a tela
def state(game, table, objects, players_by_id):
    """{'hideaway': {'pending': [...], 'sources': {id: {...}}}}: so o que a mesa toda pode saber."""
    links, pending = _read(table)
    if not links and not pending:
        return {'hideaway': None}
    field = {str(obj.id): obj for obj in objects if obj.zone == 'battlefield'}
    exiled = {str(obj.id) for obj in objects if obj.zone == 'exile' and obj.is_face_down}
    view, sources = None, {}
    for key, link in links.items():
        obj, cards = field.get(key), [one for one in link['cards'] if one in exiled]
        if obj is None or not cards:
            continue
        gp = players_by_id.get(obj.controller_id)
        if gp is None:
            continue
        text = text_of(obj)
        if view is None:
            from engine.bot.view import read_table
            view = read_table(game)
        met, why = check(game, gp, obj, text, view)
        sources[key] = {'seat': gp.seat_position, 'cards': cards, 'met': met, 'why': why,
                        'line': play_line(text), 'back': link['back']}
    return {'hideaway': {
        'pending': [{'source': item['source'], 'seat': item.get('seat'), 'count': item['left'][0], 'times': len(item['left']),
                     'name': _name(field[item['source']])} for item in pending if item.get('source') in field],
        'sources': sources,
    }}


# ---------------------------------------------------------------- as acoes da mesa
def _shown(obj):
    card = obj.card
    return {'id': str(obj.id), 'name': card.name, 'type_line': card.type_line or '', 'mana_cost': card.mana_cost or '',
            'oracle_text': card.oracle_text or '', 'image_normal': card.image_normal or '', 'image_small': card.image_small or ''}


def _refuse(error):
    return {'success': False, 'error': error}


def handle(consumer, action, data, game, gp):
    from realtime.consumers import _ID_RE
    from .models import GameAction, GameObject
    key = str(data.get('source') or '')
    source = GameObject.objects.select_related('card').filter(
        game=game, id=key, zone='battlefield').first() if _ID_RE.fullmatch(key) else None
    if source is None:
        return _refuse('Essa carta já saiu do campo.')
    if action in ('hideaway_ask', 'hideaway_peek', 'hideaway_play') and source.controller_id != gp.id:
        return _refuse('Só quem controla essa carta pode fazer isso.')
    pending = _read(_fresh(game))[1]
    waiting = next((item for item in pending if item.get('source') == key and item.get('seat') == gp.seat_position), None)

    if action == 'hideaway_ask':
        # Carta que ja estava no campo (partida comecada antes, efeito resolvido a mao): abre a escolha
        counts = amounts(text_of(source))
        if not counts:
            return _refuse('Essa carta não tem hideaway.')
        if waiting is None:
            _wait(game, source, counts)
        return {'success': True}

    if action == 'hideaway_peek':
        return {'success': True, 'private': True, 'source': key, 'cards': [_shown(obj) for obj in hidden_by(game, key)]}

    if action == 'hideaway_play':
        return _play(consumer, data, game, gp, source)

    if waiting is None:
        return _refuse('Não há escolha esperando nessa carta.')
    if action == 'hideaway_skip':
        _change(game, lambda links, pending: (links, [item for item in pending if item.get('source') != key], None))
        GameAction.objects.create(
            game=game, action_type='manual', player=gp, data={},
            display_text=f'{gp.player.nickname} não escondeu carta com {_name(source)}'[:250],
            turn_number=game.turn_number, phase=game.current_phase)
        return {'success': True}

    count = int(waiting['left'][0])
    top = list(GameObject.objects.select_related('card').filter(
        game=game, owner=gp, zone='library').order_by('zone_position', 'id')[:count])
    if action == 'hideaway_look':
        return {'success': True, 'private': True, 'source': key, 'name': _name(source), 'count': count,
                'times': len(waiting['left']), 'line': play_line(text_of(source)), 'cards': [_shown(obj) for obj in top]}

    # hideaway_hide
    chosen = next((obj for obj in top if str(obj.id) == str(data.get('card_id'))), None)
    if chosen is None:
        return _refuse('O topo da sua biblioteca mudou. Escolha de novo.')
    hide(game, gp, source, chosen, [obj for obj in top if obj is not chosen])

    def used(links, pending):
        for item in pending:
            if item.get('source') == key:
                item['left'] = item['left'][1:]
        return links, [item for item in pending if item['left']], None
    _change(game, used)
    note_hidden(game, gp, source, len(top))
    # As outras foram embaralhadas no fundo: dali para tras nao se desfaz
    return {'success': True, 'barrier': True}


def _play(consumer, data, game, gp, source):
    """Joga a escondida sem pagar, pelo caminho de sempre: permanente entra em campo, magica espera o Resolver."""
    cards = hidden_by(game, source.id)
    obj = next((one for one in cards if str(one.id) == str(data.get('card_id'))), None) or (cards[0] if len(cards) == 1 else None)
    if obj is None:
        return _refuse('Escolha qual carta jogar.' if cards else 'Essa carta não está mais escondida.')
    if obj.controller_id != gp.id:      # a fonte trocou de dono: quem a controla joga a carta
        obj.controller = gp
        obj.save(update_fields=['controller'])
    from .gente import shown_name
    obj.is_face_down = False
    name = shown_name(obj)
    land = 'Land' in (obj.card.type_line or '').split(' // ')[0]
    consumer._said = {'text': f'{gp.player.nickname} jogou {name}, escondida por {_name(source)}'[:250],
                      'data': {'hideaway': _name(source)}, 'kind': 'land' if land else 'cast'}
    try:
        result = consumer._execute_game_action('move_card', {'object_id': str(obj.id), 'zone': 'battlefield'})
    finally:
        consumer._said = None
    if isinstance(result, dict) and result.get('success'):
        release(game, source.id, obj.id)
        return {'success': True, 'played': {'id': str(obj.id), 'name': name}}
    return result
