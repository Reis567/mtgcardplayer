"""AUTOPAY: le a partida do banco e entrega os dados prontos para plan.build_preview.

E o unico arquivo do Auto-Pay que conhece os modelos do Django. Nao grava nada: quem
aplica o pagamento e o consumer, pelas mesmas acoes que o jogador usaria a mao.
"""
import hashlib
import json
import re
from dataclasses import asdict

from . import costs as C
from .plan import CostRule, TableSource, alt_cost_lines, clean_pool, read_cost_rules, unread_cost_lines
from .sources import BASIC_TYPES, Option, dedupe, is_land_type, land_subtypes, read_card

CAST_ZONES = ('hand', 'command')
COMMANDER_TAX = 2
SICK_WARN = 'entrou há pouco: confira o enjoo de invocação antes de usar'
TOKEN_WARN = 'ficha de criatura: confira o enjoo de invocação antes de usar'
TRIGGER_WARN = 'virar esta fonte dispara um efeito que a mesa não resolve: resolva à mão'


def _letters(text):
    return tuple(color for color in C.COLORS if color in (text or '').upper())


def object_face(obj):
    """Nome, linha de tipo, texto e imagem da face que esta para cima no campo."""
    card = obj.card
    if obj.is_token and card is None:
        return obj.token_name or 'Ficha', obj.token_type or '', obj.token_abilities or '', ''
    if card is None:
        return 'Carta', '', '', ''
    if obj.is_transformed and card.is_double_faced() and card.back_face_name:
        return (card.back_face_name, card.back_face_type_line or '', card.back_face_oracle_text or '',
                card.back_face_image_small or '')
    name = card.name.split(' // ')[0] if card.is_double_faced() else card.name
    return name, (card.type_line or '').split(' // ')[0], card.oracle_text or '', card.image_small or ''


def commander_identity(game_player):
    """Identidade de cor do comandante (e do parceiro) do deck desta partida."""
    deck = game_player.deck
    found = []
    for card in (deck.commander, deck.partner_commander):
        if card is not None:
            for color in _letters(card.color_identity):
                if color not in found:
                    found.append(color)
    return tuple(color for color in C.COLORS if color in found)


def _recent_arrivals(game, game_player, seated):
    """Nomes do que entrou no campo desde o comeco do ultimo turno deste jogador.

    A mesa nao guarda em que turno cada carta entrou; o registro guarda. Na propria vez a
    janela e o turno atual; fora dela, uma volta inteira da mesa (de proposito larga demais:
    na duvida a criatura nao entra sozinha no pagamento). Devolve (nomes, incerto).
    """
    from game.models import GameAction
    start = game.turn_number
    if game.active_player_seat != game_player.seat_position:
        start = game.turn_number - max(1, seated - 1)
    names = set()
    uncertain = False
    actions = GameAction.objects.filter(
        game=game, turn_number__gte=start, action_type__in=('zone_change', 'create_token', 'manual')
    ).values_list('action_type', 'data')
    for action_type, data in actions:
        data = data if isinstance(data, dict) else {}
        if action_type == 'zone_change':
            if data.get('to') != 'battlefield':
                continue
            if data.get('from') == 'battlefield' and data.get('target_seat') is None:
                continue
            name = str(data.get('card') or '')
            if 'virada para baixo' in name:
                uncertain = True
            names.add(name.split(' // ')[0])
        elif action_type == 'create_token':
            names.add(str(data.get('token_name') or '').split(' // ')[0])
        elif 'face_down' in data or 'undo' in data:
            # carta que mostrou a face ou jogada desfeita: o registro ja nao conta a historia toda
            uncertain = True
    return names, uncertain


def gather(game, game_player, obj=None):
    """Tudo o que a previa precisa, lido do banco agora.

    Devolve dict com: spell (ou None), pool, life, sources, rules, warnings, unrecognized,
    identity e rev (impressao digital desses dados: se mudar, a previa ficou velha).
    """
    from game.models import GameObject
    seat = game_player.seat_position
    table = game.table_state or {}
    pool = clean_pool((table.get('mana') or {}).get(str(seat)))
    identity = commander_identity(game_player)
    field = list(GameObject.objects.filter(game=game, zone='battlefield').select_related('card').order_by('id'))
    seated = game.players.count()

    faces = {}
    first = {}
    for item in field:
        if item.is_face_down:
            continue   # virada para baixo: 2/2 sem texto
        faces[item.id] = object_face(item)
        name, type_line, text, _ = faces[item.id]
        first[item.id] = read_card(name, type_line, text, {})

    # ---- efeitos que valem para outras permanentes, e regras de custo
    lantern = False
    extra_land_colors = []
    nonbasic_mountains = False
    warnings = []
    cost_warnings = []
    alt_costs = []
    rules = []
    for item in field:
        if item.id not in first:
            continue
        mine = item.controller_id == game_player.id
        name, _, text, _ = faces[item.id]
        for kind, value in first[item.id].grants:
            if kind == 'lands_any_color':
                lantern = lantern or mine
            elif kind == 'all_lands_type':
                if BASIC_TYPES[value] not in extra_land_colors:
                    extra_land_colors.append(BASIC_TYPES[value])
            elif kind == 'nonbasic_mountains':
                nonbasic_mountains = True
            elif kind == 'unknown_effect' and name not in warnings:
                warnings.append(name)
        rules.extend(read_cost_rules(name, text, mine))
        if unread_cost_lines(text) and name not in cost_warnings:
            cost_warnings.append(name)
        if alt_cost_lines(text, mine) and name not in alt_costs:
            alt_costs.append(name)
    if nonbasic_mountains and (lantern or extra_land_colors):
        warnings.append('efeitos de terreno combinados')

    my_field = [item for item in field if item.controller_id == game_player.id and item.id in first]
    my_lands = [item for item in my_field if is_land_type(faces[item.id][1])]
    land_types = set()
    for item in my_lands:
        type_line = faces[item.id][1]
        if nonbasic_mountains and 'Basic' not in type_line:
            land_types.add('Mountain')
        else:
            land_types.update(land_subtypes(type_line))
    for word, color in BASIC_TYPES.items():
        if color in extra_land_colors and my_lands:
            land_types.add(word)
    ctx = {'identity': identity, 'lands': len(my_lands), 'land_types': tuple(sorted(land_types))}

    arrivals = None
    sources = []
    unrecognized = []
    partial = []
    for item in my_field:
        name, type_line, text, image = faces[item.id]
        found = read_card(name, type_line, text, ctx)
        options = list(found.options)
        notes = list(found.notes)
        unknown = list(found.unknown)
        is_land = is_land_type(type_line)
        if is_land:
            if nonbasic_mountains and 'Basic' not in type_line:
                options = [Option(mana=('R',), pattern='terrenos_nao_basicos_montanhas')]
                notes = ['terreno não básico: é uma Montanha enquanto o efeito estiver no campo']
                unknown = []
            else:
                for color in extra_land_colors:
                    options.append(Option(mana=(color,), pattern='todo_terreno_e_basico'))
                if lantern:
                    options.extend(Option(mana=(color,), pattern='terrenos_qualquer_cor') for color in C.COLORS)
        options = dedupe(options)
        if not options:
            # Nao e fonte, ou a habilidade de mana dela nao foi reconhecida (fica para o jogador)
            if unknown and name not in unrecognized:
                unrecognized.append(name)
            continue
        if unknown and name not in partial:
            # E fonte, mas tem outra habilidade de mana que nao foi lida (terreno de filtro, Nykthos)
            partial.append(name)
        front = re.split(r'\u2014| - ', type_line)[0]
        if 'Creature' in front:
            kind = 'creature'
        elif is_land:
            kind = 'land'
        elif 'Artifact' in front:
            kind = 'artifact'
        else:
            kind = 'other'
        auto, warn = True, ''
        if found.trigger:
            auto, warn = False, TRIGGER_WARN
        elif kind == 'creature':
            keywords = (item.card.keywords or '') if item.card is not None and not item.is_transformed else ''
            if item.is_token:
                auto, warn = False, TOKEN_WARN
            elif 'Haste' not in [word.strip() for word in keywords.split(',')]:
                if arrivals is None:
                    arrivals = _recent_arrivals(game, game_player, seated)
                card_names = {name}
                if item.card is not None:
                    card_names.update(part for part in item.card.name.split(' // '))
                if arrivals[1] or card_names & arrivals[0]:
                    auto, warn = False, SICK_WARN
        sources.append(TableSource(
            id=str(item.id), name=name, options=options, image=image, kind=kind, tapped=item.is_tapped,
            notes=notes, auto=auto, warn=warn, partial=bool(unknown),
        ))
    kind_order = {'land': 0, 'artifact': 1, 'other': 2, 'creature': 3}
    sources.sort(key=lambda source: (kind_order[source.kind], source.name, source.id))

    spell = spell_of(obj, game_player) if obj is not None else None
    payload = {
        'spell': None if spell is None else {
            'id': spell['object_id'], 'zone': obj.zone, 'tax': spell['tax'],
            'faces': [(f.name, f.mana_cost, f.type_line) for f in spell['faces']], 'colors': spell['colors'],
        },
        'pool': pool, 'life': game_player.life,
        'sources': [asdict(source) for source in sources],
        'rules': [asdict(rule) for rule in rules],
        # Os avisos tambem: se entra uma Trinisphere entre a previa e a confirmacao, a previa ficou velha
        'notices': [warnings, cost_warnings, alt_costs, unrecognized],
    }
    rev = hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode('utf-8')).hexdigest()[:16]
    return {
        'spell': spell, 'pool': pool, 'life': game_player.life, 'sources': sources, 'rules': rules,
        'warnings': warnings, 'cost_warnings': cost_warnings, 'unrecognized': unrecognized,
        'partial': partial, 'alt_costs': alt_costs, 'identity': identity, 'rev': rev,
    }


def spell_of(obj, game_player):
    """A carta que o jogador quer conjurar, no formato de plan.build_preview (None se nao for dele)."""
    card = obj.card
    if card is None or obj.is_token:
        return None
    if obj.zone not in CAST_ZONES or game_player.id not in (obj.owner_id, obj.controller_id):
        return None
    faces = C.spell_faces(card.name, card.mana_cost, card.type_line, card.layout or 'normal',
                          card.back_face_name or '', card.back_face_mana_cost or '', card.back_face_type_line or '')
    colors = [list(_letters(card.colors))] + [list(face.cost.colors) for face in faces[1:]]
    texts = [card.oracle_text or ''] + [card.back_face_oracle_text or '' for _ in faces[1:]]
    tax = COMMANDER_TAX * int(obj.commander_cast_count or 0) if obj.is_commander and obj.zone == 'command' else 0
    return {
        'object_id': str(obj.id),
        'name': card.name,
        'image': card.image_normal or card.image_small or '',
        'faces': faces,
        'colors': colors,
        'notes': [C.cost_notes(text) for text in texts],
        'tax': tax,
        'zone': obj.zone,
    }


__all__ = ['gather', 'spell_of', 'commander_identity', 'object_face', 'CAST_ZONES', 'CostRule']
