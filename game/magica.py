"""Magica resolvendo: instantanea e feitico que esperam no campo o toque de quem jogou.

A mesa e manual e nao tem pilha: quem conjura solta a carta no campo e a mostra a todos. Antes ela
ficava la ate alguem lembrar de mandar embora. Agora a mesa a marca como "resolvendo" e quem jogou tem
um botao (acao `resolve_spell`) que a manda para o lugar que o texto da carta diz.

Nada sai do campo sozinho: `destination` so sugere. O jogador pode escolher outro destino, ou "stay"
(a carta fica e deixa de ser marcada: virou permanente por um efeito, foi posta ali de proposito...).

Guardado em Game.table_state['magias'] = {id: {'from': zona de onde veio, 'stay': True}}, que volta com o
desfazer. Para reagir a uma magica resolvida no servidor, use o retorno de `resolve` (ver o fim do arquivo).
"""
import re

ZONES = ('graveyard', 'exile', 'hand', 'library', 'command', 'stay')
KEPT = 80
NAMES = {
    'graveyard': 'foi para o cemitério', 'exile': 'foi para o exílio', 'hand': 'voltou para a mão',
    'library': 'foi embaralhada na biblioteca', 'command': 'voltou para a zona de comando',
}
_SPELL = re.compile(r'\b(instant|sorcery)\b', re.I)
_NOTES = re.compile(r'\([^)]*\)')
_SENTENCE = re.compile(r'(?<=[.!?"”])\s+|\n+')
_CONDITION = re.compile(r'^(if|when|whenever|you may|at the beginning|as long as|as an additional|otherwise)\b|[^.]*\{[^}]*\}[^.]*:', re.I)
_SELF = '(?:SELF|this spell|this card)'
_EXILE = re.compile(r'\bexile %s(?! from\b)' % _SELF, re.I)
_SHUFFLE = re.compile(r'\bshuffle (?:%s|it) into (?:its owner|your)' % _SELF, re.I)
_ALWAYS_SHUFFLE = re.compile(r'\bif SELF would be put into a graveyard\b.*\bshuffle\b', re.I)
_HAND = re.compile(r'\breturn %s to its owner.s hand' % _SELF, re.I)
# Conjurada do cemiterio, vai para o exilio; com estas outras formas, volta ao cemiterio
_FROM_GRAVE_EXILE = re.compile(r'\b(flashback|jump-start|aftermath|harmonize)\b', re.I)
_FROM_GRAVE_STAYS = re.compile(r'\b(retrace|escape|mayhem)\b|cast (?:this card|SELF) from your graveyard', re.I)


def _names(card):
    found = {card.name, card.back_face_name or ''} | set((card.name or '').split(' // '))
    return sorted((name for name in found if name), key=len, reverse=True)


def _clean(card, text):
    text = str(text or '')
    for name in _names(card):
        text = text.replace(name, 'SELF')
    return text


def face_of(card, transformed):
    """(tipo, texto) da face que esta para cima."""
    if transformed and card.back_face_name and card.is_double_faced():
        return card.back_face_type_line or '', _clean(card, card.back_face_oracle_text)
    return (card.type_line or '').split(' // ')[0], _clean(card, card.oracle_text)


def is_spell(obj, card):
    """Instantanea ou feitico, na face que esta para cima (carta virada para baixo nunca e identificada)."""
    if card is None or obj.is_face_down:
        return False
    return bool(_SPELL.search(face_of(card, obj.is_transformed)[0]))


def side_of(card):
    """A magica que a criatura traz na outra metade: 'adventure' (vai para o exilio), 'omen' (embaralha) ou ''."""
    kind = (card.back_face_type_line or '') if card is not None and card.layout == 'adventure' else ''
    return 'adventure' if 'Adventure' in kind else 'omen' if 'Omen' in kind else ''


def destination(card, transformed=False, origin='', is_token=False, is_commander=False):
    """(destino sugerido, por que). O porque so vem quando nao e o cemiterio de sempre."""
    if is_token:
        return 'gone', 'cópia deixa de existir'
    text = face_of(card, transformed)[1]
    plain = _NOTES.sub('', text)
    if is_commander:
        return 'command', 'é o seu comandante'
    if _ALWAYS_SHUFFLE.search(plain):
        return 'library', 'o texto manda embaralhar'
    for sentence in _SENTENCE.split(plain):
        sentence = sentence.strip(' "“”')
        if not sentence or _CONDITION.match(sentence):
            continue
        if _EXILE.search(sentence):
            return 'exile', 'o texto manda exilar'
        if _SHUFFLE.search(sentence):
            return 'library', 'o texto manda embaralhar'
        if _HAND.search(sentence):
            return 'hand', 'o texto manda voltar para a mão'
    if origin == 'graveyard':
        # Cartas de duas metades: Aftermath mora na outra
        whole = plain + '\n' + (_NOTES.sub('', _clean(card, card.back_face_oracle_text)) if card.layout == 'split' else '')
        if _FROM_GRAVE_EXILE.search(whole):
            return 'exile', 'foi conjurada do cemitério'
        if not _FROM_GRAVE_STAYS.search(whole):
            return 'exile', 'foi conjurada do cemitério por um efeito'
    if origin == 'hand' and re.search(r'^rebound\b', plain, re.I | re.M):
        return 'exile', 'rebound: conjure de novo na sua próxima manutenção'
    return 'graveyard', ''


def choices(card, to, is_token=False, is_commander=False):
    """Os destinos que o menu oferece, com o sugerido na frente."""
    if is_token:
        return ['gone', 'stay']
    found = [to, 'graveyard', 'exile', 'hand', 'library'] + (['command'] if is_commander else []) + ['stay']
    return list(dict.fromkeys(found))


def saved_of(table, object_id):
    kept = (table or {}).get('magias')
    entry = kept.get(str(object_id)) if isinstance(kept, dict) else None
    return entry if isinstance(entry, dict) else {}


def note_entry(game, obj, old_zone):
    """A carta entrou no campo: guarda de onde veio, que decide para onde vai ao resolver."""
    card = obj.card
    if card is None or old_zone == 'battlefield' or not _SPELL.search(card.type_line or ''):
        return
    _change(game.id, obj.id, {'from': old_zone})


def _change(game_id, object_id, entry):
    from realtime.consumers import update_table

    def change(table):
        kept = dict(table.get('magias')) if isinstance(table.get('magias'), dict) else {}
        kept.pop(str(object_id), None)
        if entry:
            kept[str(object_id)] = entry
        table['magias'] = dict(list(kept.items())[-KEPT:])
    update_table(game_id, change)


def state(table, objects, cards, seat_of, bot_seats=()):
    """O que vai para a tela: {'resolving': {id: {to, why, can, seat}}, ...}. So o que todos ja veem na mesa."""
    found = {}
    for obj in objects:
        if obj.zone != 'battlefield' or not obj.card_id:
            continue
        card = cards.get(obj.card_id)
        if not is_spell(obj, card) or seat_of.get(obj.controller_id) in bot_seats:
            continue
        saved = saved_of(table, obj.id)
        if saved.get('stay'):
            continue
        to, why = destination(card, obj.is_transformed, saved.get('from') or '', obj.is_token, obj.is_commander)
        found[str(obj.id)] = {'to': to, 'why': why, 'can': choices(card, to, obj.is_token, obj.is_commander),
                              'seat': seat_of.get(obj.controller_id)}
    return {'resolving': found}


def resolve(consumer, data, game, game_player):
    """Acao `resolve_spell` {object_id, zone?}: quem jogou diz que a magica resolveu.

    Sem `zone`, vai para o destino sugerido. Devolve {'success', 'resolved': {id, name, to, seat}}: e o
    ponto de encaixe para o que depende de "a magica resolveu" (pedidos aos outros jogadores)."""
    from game.models import GameAction, GameObject
    from realtime.consumers import NOT_YOURS, can_touch
    object_id = data.get('object_id')
    try:
        obj = GameObject.objects.select_related('card').filter(id=object_id, game=game, zone='battlefield').first()
    except Exception:
        obj = None
    if obj is None:
        return {'success': False, 'error': 'Essa carta já saiu do campo.'}
    if not can_touch(obj, game_player):
        return NOT_YOURS
    side = side_of(obj.card) if obj.card_id and not obj.is_face_down else ''
    spell = is_spell(obj, obj.card)
    if not spell and not side:
        return {'success': False, 'error': 'Essa carta não é instantânea nem feitiço.'}
    nick = game_player.player.nickname
    if spell:
        name = (obj.card.back_face_name if obj.is_transformed else '') or obj.card.name
        to = destination(obj.card, obj.is_transformed, saved_of(game.table_state, obj.id).get('from') or '',
                         obj.is_token, obj.is_commander)[0]
        wanted = data.get('zone')
        if wanted in ZONES and not (obj.is_token and wanted != 'stay') and (wanted != 'command' or obj.is_commander):
            to = wanted
    else:
        name = obj.card.back_face_name or obj.card.name
        to = 'gone' if obj.is_token else 'exile' if side == 'adventure' else 'library'
    done = {'id': str(obj.id), 'name': name, 'to': to, 'seat': game_player.seat_position}

    if to == 'stay':
        _change(game.id, obj.id, {**saved_of(game.table_state, obj.id), 'stay': True})
        GameAction.objects.create(
            game=game, action_type='manual', player=game_player, data={'card': name, 'resolve': 'stay'},
            display_text=f'{nick} deixou {name} no campo', turn_number=game.turn_number, phase=game.current_phase)
        return {'success': True, 'resolved': done}

    text = f"{nick} resolveu {name}: {'a cópia deixou de existir' if to == 'gone' else NAMES[to]}"
    consumer._said = {'text': text, 'data': {'resolve': True}}
    try:
        if to == 'library':
            result = consumer._execute_game_action('shuffle_into', {'object_id': str(obj.id)})
        else:
            result = consumer._execute_game_action(
                'move_card', {'object_id': str(obj.id), 'zone': 'graveyard' if to == 'gone' else to})
    finally:
        consumer._said = None
    if not (isinstance(result, dict) and result.get('success')):
        return result
    _change(game.id, obj.id, None)
    # A biblioteca foi embaralhada: dali para tras nao se desfaz, como em qualquer embaralhar
    return {'success': True, 'resolved': done, **({'barrier': True} if to == 'library' else {})}
