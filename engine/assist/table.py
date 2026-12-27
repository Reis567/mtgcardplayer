"""AUTOPAY: le a partida do banco e entrega os dados prontos para plan.build_preview.

E o unico arquivo do Auto-Pay que conhece os modelos do Django. Nao grava nada: quem
aplica o pagamento e o consumer, pelas mesmas acoes que o jogador usaria a mao.
"""
import hashlib
import json
import re
import itertools
from dataclasses import asdict, replace

from . import costs as C
from .plan import CostRule, TableSource, alt_cost_lines, clean_pool, read_cost_rules, unread_cost_lines
from .sources import (BASIC_TYPES, Option, count_on_table, dedupe, is_land_type, land_subtypes, read_card, read_hand_card)

CAST_ZONES = ('hand', 'command')     # do cemiterio so com um custo que permita (Flashback, Escape...): ver spell_of
COMMANDER_TAX = 2
SICK_WARN = 'entrou há pouco: confira o enjoo de invocação antes de usar'
TOKEN_WARN = 'ficha de criatura: confira o enjoo de invocação antes de usar'
TRIGGER_WARN = 'virar esta fonte dispara um efeito que a mesa não resolve: resolva à mão'
TARGET_WARN = '%s está no campo e pode estar nesta permanente: só use se não estiver'
_TYPE_NAMES = {'Plains': 'Planície', 'Island': 'Ilha', 'Swamp': 'Pântano', 'Mountain': 'Montanha', 'Forest': 'Floresta'}
_KIND_NAMES = {'artifact': 'artefatos', 'creature': 'criaturas'}
_ALL_BASICS = tuple(BASIC_TYPES)
OPTIONS_MAX = 40          # opcoes de uma fonte depois de somar a mana a mais (acima disso a mesa so avisa)
_SYMBOL = re.compile(r'\{([^{}]+)\}')
_TOKEN_TAP = re.compile(r'^Tap, ', re.M)   # a ficha pronta da mesa escreve "Tap," no lugar de {T}


def chosen_colors(table):
    """{id da permanente: cor} que os jogadores informaram (mana "da cor escolhida")."""
    saved = (table or {}).get('mana_colors')
    if not isinstance(saved, dict):
        return {}
    return {str(key): value for key, value in saved.items() if value in C.COLORS}


_IDLE_REASONS = (
    ('terreno_oponente', 'nenhum terreno de oponente gera uma cor agora'),
    ('terreno_meu', 'nenhum outro terreno seu gera mana'),
    ('controla_um_de_dois', 'falta um dos terrenos que ela pede'),
    ('controla_n', 'falta o que ela pede para ser ativada'),
    ('devocao', 'sua devoção é zero'),
)


def _idle_reason(patterns):
    """Por que uma fonte lida (das que olham a mesa) nao gera nada agora; '' se nao for o caso."""
    for key, reason in _IDLE_REASONS:
        if any(key in pattern.split('+') or pattern.split('+')[0].startswith(key) for pattern in patterns):
            return reason
    return ''


def _field_entry(item, face, mine, attached):
    """O que as contagens ("para cada criatura sua") precisam saber de uma permanente a vista."""
    name, type_line, text, _ = face
    parts = re.split(r'\u2014| - ', type_line or '', maxsplit=1)
    types = frozenset(parts[0].split())
    tail = parts[1].strip() if len(parts) > 1 else ''
    card = item.card
    keywords = (card.keywords or '') if card is not None and not item.is_transformed else ''
    # Deus de Theros sem devocao e aura de concessao presa em outra carta nao sao criaturas
    creature = 'Creature' in types and "isn't a creature" not in text and not attached
    return {'mine': mine, 'types': types, 'subtypes': frozenset(tail.split()), 'creature': creature,
            'legendary': 'Legendary' in types, 'land_name': tail if 'Land' in types else '',
            'changeling': 'Changeling' in keywords or 'Changeling' in text.split('\n')[0]}


def _devotion(objects):
    """Devocao a cada cor: simbolos de mana coloridos nos custos das permanentes dadas."""
    total = {color: 0 for color in C.COLORS}
    for item in objects:
        card = item.card
        if card is None or item.is_face_down:
            continue
        if item.is_transformed and card.is_double_faced():
            cost = card.back_face_mana_cost or ''
        else:
            cost = (card.mana_cost or '').split(' // ')[0]
        for inner in _SYMBOL.findall(cost):
            for color in C.COLORS:
                if color in inner.upper().split('/'):
                    total[color] += 1
    return total


def _power(item):
    """Poder que a mesa enxerga: o impresso mais os marcadores +1/+1 e -1/-1. None se nao for um numero."""
    if item.is_token and item.card is None:
        printed = item.token_power
    elif item.card is not None and not item.is_transformed:
        printed = item.card.power
    else:
        return None
    try:
        base = int(printed)
    except (TypeError, ValueError):
        return None
    counters = item.counters or {}

    def number(key):
        try:
            return int(counters.get(key) or 0)
        except (TypeError, ValueError):
            return 0
    return base + number('+1/+1') - number('-1/-1')


def _with_bonus(options, extras, multiplier):
    """As opcoes de uma fonte com a mana a mais somada. None se passarem de OPTIONS_MAX.

    extras: lista de bonus, cada um ('same',) uma mana de um tipo que a opcao gerou, ('fixed', mana)
    ou ('any', quantidade). O dobrador vale para a mana da propria habilidade; os gatilhos somam depois.
    So vale para a opcao que VIRA a permanente.
    """
    out = []
    for option in options:
        if option.no_tap or not option.mana:
            out.append(option)
            continue
        base = tuple(option.mana) * multiplier
        unit = tuple(option.unit) * multiplier
        adds = [()]
        for extra in extras:
            if extra[0] == 'same':
                choices = [(mana,) for mana in dict.fromkeys(option.mana)]
            elif extra[0] == 'fixed':
                choices = [tuple(extra[1])]
            else:
                choices = [tuple(combo) for combo in itertools.combinations_with_replacement(C.COLORS, extra[1])]
            adds = list(dict.fromkeys(tuple(sorted(done + choice)) for done in adds for choice in choices))
            if len(adds) > OPTIONS_MAX:
                return None
        for add in adds:
            out.append(replace(option, mana=base + add, unit=unit))
        if len(out) > OPTIONS_MAX:
            return None
    return out


def _letters(text):
    return tuple(color for color in C.COLORS if color in (text or '').upper())


def _face_colors(card):
    """Cores da frente da carta. Em carta de duas faces o banco nao tem a cor de cada face: vale a do custo."""
    found = _letters(card.colors)
    if not found and card.back_face_name:
        found = C.parse_cost((card.mana_cost or '').split(' // ')[0]).colors
    return list(found)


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


_RICH = 'Treasures you control have "{T}, Sacrifice this artifact: Add two mana of any one color."'


def gather(game, game_player, obj=None, amounts=None, steps=False, paid=None):
    """Tudo o que a previa precisa, lido do banco agora.

    amounts: {id da fonte: quantidade} que o jogador informou no lugar da contagem da mesa.
    steps: quem chama sabe executar o que vai alem de virar (o mesmo `steps` de build_preview). Sem isso
    a ficha que se sacrifica, a carta da mao e a fonte que da vida nem aparecem: quem so vira a fonte
    ganharia a mana sem pagar o resto.
    paid: quem chama entende fonte com custo de ativacao em mana (Signet, terreno de filtro): olha `option.cost`
    ou deixa a conta inteira com build_preview. Sem dizer nada, vale o mesmo que `steps`. O bot, que tem a
    lista propria dele (ExtraMana), tomaria a pedra de {1} por uma fonte de graca.
    Devolve dict com: spell (ou None), pool, life, sources, rules, warnings, unrecognized,
    identity e rev (impressao digital desses dados: se mudar, a previa ficou velha).
    """
    from game.models import GameObject
    paid = steps if paid is None else paid
    seat = game_player.seat_position
    table = game.table_state or {}
    pool = clean_pool((table.get('mana') or {}).get(str(seat)))
    identity = commander_identity(game_player)
    field = list(GameObject.objects.filter(game=game, zone='battlefield').select_related('card').order_by('id'))
    seated = game.players.count()
    amounts = amounts if isinstance(amounts, dict) else {}
    chosen = chosen_colors(table)
    links = table.get('attach') if isinstance(table.get('attach'), dict) else {}   # {anexo: onde esta}

    faces = {}
    first = {}
    rich = {item.controller_id for item in field if not item.is_face_down and item.card is not None and _RICH in (item.card.oracle_text or '') and 'Level 2' not in item.card.oracle_text}
    for item in field:
        if item.is_face_down:
            continue   # virada para baixo: 2/2 sem texto
        faces[item.id] = object_face(item)
        name, type_line, text, _ = faces[item.id]
        if item.is_token and item.card is None:
            text = _TOKEN_TAP.sub('{T}, ', text)
            if name == 'Treasure' and item.controller_id in rich:      # Goldspan Dragon: cada Tesouro da duas manas
                text = text.replace('one mana of any color', 'two mana of any one color')
            faces[item.id] = (name, type_line, text, faces[item.id][3])
        first[item.id] = read_card(name, type_line, text, {})

    # ---- efeitos que valem para outras permanentes, e regras de custo
    lantern = False
    lantern_of = set()   # jogadores cujos terrenos geram qualquer cor (para a mana "que um terreno do oponente geraria")
    extra_land_colors = []
    extra_of = {}        # jogador -> cores a mais dos terrenos DELE (Prismatic Omen de um oponente)
    nonbasic = {}        # tipo basico que os terrenos nao basicos viraram -> carta que manda
    land_changers = []   # cartas que dao outro tipo aos terrenos (para o caso de se misturarem)
    no_activate = {}     # 'artifact' / 'creature' -> carta que impede ativar
    no_life_mana = ''    # carta que impede pagar vida em habilidade de mana
    no_life = ''         # carta que impede pagar vida para conjurar (mana phyrexiana)
    maybe_hit = {}       # 'land' / 'creature' / 'artifact' / 'other' -> aura (ou carta de nome escolhido) que pode estar ali
    warnings = []
    blockers = []        # efeito que muda a mana da mesa e que o Auto-Pay nao calcula: sem plano
    cost_warnings = []
    alt_costs = []
    rules = []
    # Mana a mais ao virar (so o que vale para as MINHAS permanentes)
    multiplier = 1
    same_land = []       # cartas que dao uma mana a mais do tipo que o terreno gerou
    same_nonland = []
    basic_bonus = []     # (tipo basico, mana, carta)
    creature_bonus = []  # (mana, carta)
    aura_bonus = {}      # id da permanente encantada -> [(bonus, carta)]
    creatures_any = ''   # carta que da "{T}: Add one mana of any color" as minhas criaturas
    boosters = []        # nomes das cartas cujo bonus entrou na conta (para a previa dizer)
    for item in field:
        if item.id not in first:
            continue
        mine = item.controller_id == game_player.id
        name, _, text, _ = faces[item.id]
        for kind, value in first[item.id].grants:
            if kind == 'lands_any_color':
                lantern = lantern or mine
                lantern_of.add(item.controller_id)
            elif kind in ('all_lands_type', 'my_lands_type'):
                if kind == 'all_lands_type':
                    for player_id in {other.controller_id for other in field}:
                        extra_of.setdefault(player_id, set()).add(BASIC_TYPES[value])
                else:
                    extra_of.setdefault(item.controller_id, set()).add(BASIC_TYPES[value])
                if kind == 'my_lands_type' and not mine:
                    continue
                land_changers.append(name)
                if BASIC_TYPES[value] not in extra_land_colors:
                    extra_land_colors.append(BASIC_TYPES[value])
            elif kind == 'nonbasic_type':
                nonbasic.setdefault(value, name)
            elif kind == 'no_activate':
                kinds, scope = value
                if scope == 'all' or not mine:
                    for word in kinds:
                        no_activate.setdefault(word, name)
            elif kind == 'no_pay_life':
                no_life = no_life or name
                if value == 'all':
                    no_life_mana = no_life_mana or name
            elif kind == 'blocking_effect':
                applies = value == 'all' or (value == 'you' and mine) or (value == 'opponents' and not mine)
                if applies and name not in blockers:
                    blockers.append(name)
            elif kind == 'target_effect':
                # Aura que tira habilidades ou troca o tipo, carta com nome escolhido: a mesa nao guarda em
                # que permanente ela esta. Pode ser numa fonte minha, seja de quem for a aura.
                kinds, scope = value
                if scope == 'all' or (scope == 'you' and mine) or (scope == 'opponents' and not mine):
                    for word in kinds:
                        maybe_hit.setdefault(word, name)
            elif kind == 'unknown_effect' and name not in warnings:
                warnings.append(name)
            elif kind == 'bonus_same':
                what, scope = value
                if mine or scope == 'all':
                    (same_land if what == 'land' else same_nonland).append(name)
            elif kind == 'bonus_basic' and mine:
                basic_bonus.append((value[0], value[1], name))
            elif kind == 'bonus_creature' and mine:
                creature_bonus.append((value, name))
            elif kind == 'multiply' and mine:
                multiplier *= value
                boosters.append(name)
            elif kind == 'creatures_any_color' and mine:
                creatures_any = creatures_any or name
            elif kind == 'aura_bonus':
                # A mesa guarda em que permanente a aura esta (anexar). Sem isso, ou sem a cor escolhida, so aviso
                host = links.get(str(item.id))
                bonus = value[1]
                if bonus[0] == 'chosen':
                    color = chosen.get(str(item.id))
                    bonus = ('fixed', (color,)) if color else None
                if host and bonus:
                    aura_bonus.setdefault(host, []).append((bonus, name))
                elif name not in warnings:
                    warnings.append(name)
        rules.extend(read_cost_rules(name, text, mine))
        if unread_cost_lines(text) and name not in cost_warnings:
            cost_warnings.append(name)
        if alt_cost_lines(text, mine) and name not in alt_costs:
            alt_costs.append(name)
    nonbasic_type = next(iter(nonbasic), None)
    if nonbasic and (len(nonbasic) > 1 or land_changers):
        # Blood Moon com Harbinger of the Seas, ou com Urborg / Yavimaya: o resultado depende da ordem em
        # que entraram, que a mesa nao guarda. Sem plano. (Com a Chromatic Lantern nao ha duvida: o
        # terreno vira Montanha e depois ganha a habilidade da lanterna.)
        for name in list(nonbasic.values()) + land_changers:
            if name not in blockers:
                blockers.append(name)
    warnings = [name for name in warnings if name not in blockers]

    my_field = [item for item in field if item.controller_id == game_player.id and item.id in first]
    my_lands = [item for item in my_field if is_land_type(faces[item.id][1])]

    def basics_of(item, colors_too=()):
        """Tipos basicos de um terreno, ja com o que a mesa muda (Blood Moon, Urborg, Prismatic Omen)."""
        type_line = faces[item.id][1]
        if nonbasic_type and 'Basic' not in type_line:
            return {nonbasic_type}
        found = set(land_subtypes(type_line))
        found.update(word for word, color in BASIC_TYPES.items() if color in colors_too)
        return found

    land_types = set()
    basic_counts = {word: 0 for word in BASIC_TYPES}
    basic_only = {word: 0 for word in BASIC_TYPES}
    for item in my_lands:
        mine_types = basics_of(item, extra_land_colors)
        land_types.update(mine_types)
        for word in mine_types:
            basic_counts[word] += 1
            if 'Basic' in faces[item.id][1]:
                basic_only[word] += 1

    # ---- o que as fontes que dependem da mesa precisam
    attached = set(links)     # o que esta anexado a outra carta (aura de concessao, equipamento reconfigurado)
    entries = []
    for item in field:
        mine = item.controller_id == game_player.id
        if item.is_face_down:
            entries.append({'mine': mine, 'types': frozenset(['Creature']), 'subtypes': frozenset(), 'creature': True,
                            'legendary': False, 'land_name': '', 'changeling': False})
        else:
            entries.append(_field_entry(item, faces[item.id], mine, str(item.id) in attached))
    opp_colors = _opponent_land_colors(game, game_player, field, faces, nonbasic_type, lantern_of, extra_of)
    ctx = {'identity': identity, 'lands': len(my_lands), 'land_types': tuple(sorted(land_types)), 'table': True,
           'field': entries, 'basic_counts': basic_counts, 'basic_only': basic_only,
           'opp_land_colors': tuple(color for color in C.COLORS if color in opp_colors),
           'my_land_types': (), 'devotion': _devotion(my_field)}

    def me_of(item):
        return {'counters': dict(item.counters or {}), 'chosen': chosen.get(str(item.id), ''),
                'power': _power(item), 'amount': amounts.get(str(item.id))}

    # Mana que os MEUS terrenos poderiam gerar (Reflecting Pool): toda habilidade conta, possa ou nao
    # ser ativada agora. Lida antes, sem ela mesma: duas Reflecting Pool nao se ajudam.
    wide = dict(ctx, lands=99, land_types=_ALL_BASICS)
    could = set()
    for item in my_lands:
        name, type_line, text, _ = faces[item.id]
        if nonbasic_type and 'Basic' not in type_line:
            could.add(BASIC_TYPES[nonbasic_type])
        else:
            for option in read_card(name, type_line, text, dict(wide, me=me_of(item))).options:
                could.update(option.mana)
            could.update(extra_land_colors)
        if lantern:
            could.update(C.COLORS)
    ctx['my_land_types'] = tuple(mana for mana in C.TYPES if mana in could)

    arrivals = None
    sources = []
    unrecognized = []
    partial = []
    held = []            # cartas por causa das quais uma fonte minha ficou fora da sugestao
    ask_color = []       # fontes "da cor escolhida" que a mesa ainda nao sabe qual e
    for item in my_field:
        name, type_line, text, image = faces[item.id]
        found = read_card(name, type_line, text, dict(ctx, me=me_of(item)))
        options = list(found.options)
        notes = list(found.notes)
        unknown = list(found.unknown)
        is_land = is_land_type(type_line)
        overwritten = is_land and bool(nonbasic_type) and 'Basic' not in type_line
        front = re.split(r'\u2014| - ', type_line)[0]
        is_creature = 'Creature' in front
        if is_land:
            if overwritten:
                # Perdeu o texto: so gera a cor do tipo novo, sem dano e sem gatilho (Ancient Tomb vira Ilha)
                options = [Option(mana=(BASIC_TYPES[nonbasic_type],), pattern='terrenos_nao_basicos_viram_tipo')]
                notes = ['terreno não básico: é uma %s enquanto %s estiver no campo'
                         % (_TYPE_NAMES[nonbasic_type], nonbasic[nonbasic_type])]
                unknown = []
                if lantern:
                    options.extend(Option(mana=(color,), pattern='terrenos_qualquer_cor') for color in C.COLORS)
            else:
                for color in extra_land_colors:
                    options.append(Option(mana=(color,), pattern='todo_terreno_e_basico'))
                if lantern:
                    options.extend(Option(mana=(color,), pattern='terrenos_qualquer_cor') for color in C.COLORS)
        elif is_creature and creatures_any and "isn't a creature" not in text and str(item.id) not in attached:
            options.extend(Option(mana=(color,), pattern='criaturas_qualquer_cor') for color in C.COLORS)
        if (found.tap_damage or found.tap_penalty) and not overwritten:
            # A mana que OUTRA carta deu (Chromatic Lantern, Urborg) tambem vira esta: a City of Brass machuca igual
            own = len(found.options)
            options[own:] = [replace(option, damage=option.damage + found.tap_damage,
                                     penalty=option.penalty + found.tap_penalty) for option in options[own:]]
        needs_color = found.needs_color and not overwritten
        # Ficha ou artefato que so existe para virar mana (Treasure, Gold, Lotus Petal): entra sozinha
        # quando o resto nao paga. Criatura, terreno ou carta com outro texto: so se o jogador escolher.
        lines = [line for line in text.split('\n') if line.strip()]
        if options and all(option.after == 'sacrifice' for option in options) and len(lines) == 1 \
                and 'Artifact' in front and not is_creature and not is_land:
            options = [replace(option, explicit=False) for option in options]
        # ---- mana a mais ao virar esta permanente
        if options:
            extras = []
            used = []
            if is_land:
                for booster in same_land:
                    extras.append(('same',))
                    used.append(booster)
                mine_types = basics_of(item, extra_land_colors)
                for word, mana, booster in basic_bonus:
                    if word in mine_types:
                        extras.append(('fixed', mana))
                        used.append(booster)
            else:
                for booster in same_nonland:
                    extras.append(('same',))
                    used.append(booster)
                if is_creature:
                    for mana, booster in creature_bonus:
                        extras.append(('fixed', mana))
                        used.append(booster)
            for bonus, booster in aura_bonus.get(str(item.id), ()):
                extras.append(bonus)
                used.append(booster)
            if extras or multiplier > 1:
                boosted = _with_bonus(options, extras, multiplier)
                if boosted is None:
                    for booster in used:
                        if booster not in warnings:
                            warnings.append(booster)     # opcoes demais: fica o aviso de sempre
                else:
                    options = boosted
                    for booster in used:
                        if booster not in boosters:
                            boosters.append(booster)
                    if used:
                        notes.append('mana a mais: %s' % ', '.join(dict.fromkeys(used)))
        options = dedupe(options)
        if options and not (steps and paid):
            only_tap = [option for option in options if (steps or not (option.after or option.no_tap or option.gain))
                        and (paid or not option.cost)]
            if len(only_tap) < len(options):
                unknown = unknown or ['pede mais do que virar']
            options = only_tap
        if not options:
            if needs_color:
                # A mesa precisa saber a cor: a fonte aparece na previa pedindo a escolha
                ask_color.append(name)
                sources.append(TableSource(
                    id=str(item.id), name=name, options=[], image=image, tapped=item.is_tapped, auto=False,
                    kind='land' if is_land else ('artifact' if 'Artifact' in front else 'other'), needs_color=True))
                continue
            # Nao e fonte, ou a habilidade de mana dela nao foi reconhecida (fica para o jogador)
            if unknown and name not in unrecognized:
                unrecognized.append(name)
            idle = _idle_reason(found.patterns)
            if idle and not unknown:
                # Fonte lida que nao gera nada com a mesa de agora: aparece na lista, com o motivo
                sources.append(TableSource(
                    id=str(item.id), name=name, options=[], image=image, tapped=item.is_tapped, auto=False,
                    kind='land' if is_land else ('creature' if is_creature else ('artifact' if 'Artifact' in front else 'other')),
                    blocked=idle))
            continue
        if unknown and name not in partial:
            # E fonte, mas tem outra habilidade de mana que nao foi lida (terreno de filtro, Nykthos)
            partial.append(name)
        blocked = ''
        for word in ('artifact', 'creature'):
            if word in no_activate and word.capitalize() in front:
                blocked = '%s no campo: habilidades de %s não podem ser ativadas' % (no_activate[word], _KIND_NAMES[word])
                break
        if not blocked and no_life_mana and any(option.life for option in options):
            free = [option for option in options if not option.life]
            if free:
                options = free
            else:
                blocked = '%s no campo: ninguém pode pagar vida' % no_life_mana
        if is_creature:
            kind = 'creature'
        elif is_land:
            kind = 'land'
        elif 'Artifact' in front:
            kind = 'artifact'
        else:
            kind = 'other'
        auto, warn = True, ''
        hit = maybe_hit.get(kind)
        if hit == name and sum(1 for other in field if faces.get(other.id, ('',))[0] == name) == 1:
            hit = None       # a propria carta do efeito, sozinha na mesa com esse nome
        needs_tap = any(not option.no_tap for option in options)
        if blocked:
            auto = False
        elif hit:
            auto, warn = False, TARGET_WARN % hit
            if not item.is_tapped and hit not in held:
                held.append(hit)
        elif found.trigger and not overwritten:
            auto, warn = False, TRIGGER_WARN
        elif kind == 'creature' and needs_tap:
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
        if item.is_tapped and not needs_tap:
            tapped = False       # sacrificar sem virar (Gold, Blood Pet): virada tambem serve
        else:
            tapped = item.is_tapped
            if tapped:
                options = [option for option in options if not option.no_tap] or options
        sources.append(TableSource(
            id=str(item.id), name=name, options=options, image=image, kind=kind, tapped=tapped,
            notes=notes, auto=auto, warn=warn, partial=bool(unknown), blocked=blocked,
            needs_color=needs_color, chosen=chosen.get(str(item.id), ''), amount=amounts.get(str(item.id)),
        ))
    # ---- mana que sai da mao (Simian Spirit Guide): so por escolha do jogador
    hand = GameObject.objects.filter(game=game, zone='hand', owner=game_player, controller=game_player,
                                     is_token=False).select_related('card').order_by('zone_position', 'id')
    needs = {color: 0 for color in C.COLORS}     # cores que o resto da mao pede (so quem joga ve a previa)
    for item in (hand if steps else ()):
        card = item.card
        if card is not None and (obj is None or item.id != obj.id):
            for symbol in C.parse_cost((card.mana_cost or '').split(' // ')[0]).symbols:
                if symbol.kind == C.COLOR:
                    needs[symbol.colors[0]] += 1
        if card is None or (obj is not None and item.id == obj.id) or ' from your hand: Add ' not in (card.oracle_text or ''):
            continue
        options = read_hand_card(card.oracle_text)
        if options:
            sources.append(TableSource(
                id=str(item.id), name=card.name.split(' // ')[0], options=options, image=card.image_small or '',
                kind='hand', auto=False, zone='hand'))
    kind_order = {'land': 0, 'artifact': 1, 'other': 2, 'creature': 3, 'hand': 4}
    sources.sort(key=lambda source: (kind_order[source.kind], source.name, source.id))

    spell = spell_of(obj, game_player) if obj is not None else None
    if spell is not None:
        _complete_spell(spell, obj, game, game_player, field, faces, ctx, attached)
        if steps and spell['helpers']:
            _add_helpers(sources, spell['helpers'], field, faces, game_player, attached)
            sources.sort(key=lambda source: (kind_order[source.kind], source.name, source.id))
    payload = {
        'spell': None if spell is None else {
            'id': spell['object_id'], 'zone': obj.zone, 'tax': spell['tax'],
            'faces': [(f.name, f.mana_cost, f.type_line) for f in spell['faces']], 'colors': spell['colors'],
            'reducers': spell['reducers'], 'delve': spell['delve'], 'has_commander': spell['has_commander'],
        },
        'pool': pool, 'life': game_player.life,
        'sources': [asdict(source) for source in sources],
        'rules': [asdict(rule) for rule in rules],
        # Os avisos tambem: se entra uma Trinisphere entre a previa e a confirmacao, a previa ficou velha
        'notices': [warnings, cost_warnings, alt_costs, unrecognized, blockers, no_life, held],
    }
    rev = hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode('utf-8')).hexdigest()[:16]
    return {
        'spell': spell, 'pool': pool, 'life': game_player.life, 'sources': sources, 'rules': rules,
        'warnings': warnings, 'cost_warnings': cost_warnings, 'unrecognized': unrecognized,
        'partial': partial, 'alt_costs': alt_costs, 'identity': identity, 'rev': rev,
        'blockers': blockers, 'no_life': no_life, 'held': held,
        'no_activate': no_activate,   # ASSISTENTES: o assistente de habilidades tambem respeita o Null Rod
        'boosters': boosters, 'ask_color': ask_color, 'needs': needs,
    }


def _opponent_land_colors(game, game_player, field, faces, nonbasic_type, lantern_of, extra_of):
    """Cores que os terrenos dos oponentes poderiam gerar (Exotic Orchard, Fellwar Stone).

    Conta toda habilidade de mana do terreno, possa ou nao ser ativada agora. O que a mesa nao le
    fica de fora: a lista pode ser menor do que a verdade, nunca maior.
    """
    theirs = [item for item in field if item.controller_id != game_player.id and item.id in faces
              and is_land_type(faces[item.id][1])]
    if not theirs:
        return set()
    identities = {}
    for player in game.players.select_related('deck__commander', 'deck__partner_commander'):
        try:
            identities[player.id] = commander_identity(player)
        except Exception:
            identities[player.id] = ()
    colors = set()
    for item in theirs:
        name, type_line, text, _ = faces[item.id]
        if nonbasic_type and 'Basic' not in type_line:
            colors.add(BASIC_TYPES[nonbasic_type])
        else:
            found = read_card(name, type_line, text, {'identity': identities.get(item.controller_id, ()), 'lands': 99,
                                                      'land_types': _ALL_BASICS})
            for option in found.options:
                colors.update(mana for mana in option.mana if mana in C.COLORS)
            colors.update(extra_of.get(item.controller_id, ()))
        if item.controller_id in lantern_of:
            colors.update(C.COLORS)
    return colors


_PLURALS = {'Elves': 'Elf', 'Allies': 'Ally', 'Equipment': 'Equipment', 'Plains': 'Plains'}
_COST_LESS = re.compile(r'^This spell costs \{(\d+|X)\} less to cast(?: for each (?P<each>[^.]+)|, where X is (?P<x>[^.]+)'
                        r'| if you control an? (?P<own>[A-Z][a-z]+))\.$')
_GRAVE_TYPES = {'creature': ('Creature',), 'land': ('Land',), 'artifact': ('Artifact',), 'enchantment': ('Enchantment',),
                'instant and sorcery': ('Instant', 'Sorcery')}
_COLOR_NAMES = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G'}


def _reduction(what, game, game_player, field, faces, ctx, grave, attached):
    """Quantas vezes a carta custa menos: (quantidade, de onde veio) ou None se a frase nao for conhecida."""
    entries = ctx['field']
    if what in ('creature on the battlefield', 'creature your opponents control'):
        amount = sum(1 for item in entries if item['creature'] and (what.endswith('battlefield') or not item['mine']))
        where = 'no campo' if what.endswith('battlefield') else 'dos oponentes'
        return amount, '%d criatura%s %s' % (amount, '' if amount == 1 else 's', where)
    match = re.fullmatch(r'(creature|land|artifact|enchantment|instant and sorcery) card in your graveyard', what)
    if match:
        kinds = _GRAVE_TYPES[match.group(1)]
        amount = sum(1 for type_line in grave if any(kind in re.split(r'\u2014| - ', type_line)[0] for kind in kinds))
        return amount, '%d carta%s do seu cemitério' % (amount, '' if amount == 1 else 's')
    if what == 'the greatest number of artifacts an opponent controls':
        piles = {}
        for item in field:
            if item.controller_id != game_player.id and not item.is_face_down and 'Artifact' in (faces[item.id][1] or ''):
                piles[item.controller_id] = piles.get(item.controller_id, 0) + 1
        amount = max(piles.values(), default=0)
        return amount, 'artefatos do oponente que mais tem: %d' % amount
    match = re.fullmatch(r'your devotion to (white|blue|black|red|green)', what)
    if match:
        amount = ctx['devotion'][_COLOR_NAMES[match.group(1)]]
        return amount, 'sua devoção: %d' % amount
    if what in ('the greatest power among creatures you control', 'the total power of creatures you control'):
        powers = []
        for item in field:
            if item.controller_id != game_player.id:
                continue
            if item.is_face_down:
                powers.append(2)
            elif _field_entry(item, faces[item.id], True, str(item.id) in attached)['creature']:
                powers.append(max(0, _power(item) or 0))
        amount = (max(powers) if powers else 0) if 'greatest' in what else sum(powers)
        return amount, '%s %d, só o impresso e os marcadores' % ('maior poder' if 'greatest' in what else 'poder total', amount)
    return count_on_table(what, ctx)


def cost_reducers(text, count):
    """O quanto a propria carta custa a menos pelo que ha na mesa: ([{'name', 'amount'}], palavras calculadas).

    count(frase) devolve (quantidade, explicacao) ou None. A frase que nao e conhecida continua como aviso.
    """
    found, known, unread = [], set(), False
    for raw in (text or '').split('\n'):
        line = re.sub(r'\s*\([^()]*\)', '', raw).strip()
        amount = None
        match = re.fullmatch(r'Affinity for ([A-Za-z]+)', line)
        if match:
            word = match.group(1)
            if word[0].isupper():
                word = _PLURALS.get(word) or (word[:-1] if word.endswith('s') else '')
            counted = count(word + ' you control') if word else None
            if counted is not None:
                known.add('Affinity')
                amount, name = counted[0], 'Affinity: %s' % counted[1]
        elif line == 'Undaunted':
            amount, name = count('opponents')
            known.add('Undaunted')
            name = 'Undaunted: %s' % name
        else:
            match = _COST_LESS.match(line)
            if match:
                if match.group('own'):
                    counted = count(match.group('own') + ' you control')
                    counted = counted and (1 if counted[0] else 0, counted[1])
                else:
                    each = match.group('each')
                    counted = count(each or match.group('x')) if (match.group(1) == 'X') == (each is None) else None
                if counted is not None:
                    known.add('self')
                    amount = counted[0] * (1 if match.group(1) == 'X' else int(match.group(1)))
                    name = 'Texto da carta: %s' % counted[1]
                else:
                    unread = True
            elif line.startswith('This spell costs'):
                unread = True
        if amount:
            found.append({'name': name, 'amount': amount})
    if unread:
        known.discard('self')
    return found, known


def _complete_spell(spell, obj, game, game_player, field, faces, ctx, attached):
    """O que o custo da carta depende da mesa: redutores, cemiterio (Delve), comandante, Convoke e Improvise."""
    from game.models import GameObject
    texts = spell['texts']
    grave = None
    if any('graveyard' in text or 'Delve' in text for text in texts):
        grave = [(card_type or '').split(' // ')[0] for card_type in GameObject.objects.filter(
            game=game, zone='graveyard', owner=game_player, is_token=False).exclude(id=obj.id).values_list('card__type_line', flat=True)]
    rivals = game.players.exclude(id=game_player.id).filter(life__gt=0).count() if any('Undaunted' in text for text in texts) else 0

    def count(what):
        if what == 'opponents':
            return rivals, '%d oponente%s' % (rivals, '' if rivals == 1 else 's')
        return _reduction(what, game, game_player, field, faces, ctx, grave or (), attached)

    lines = [re.sub(r'\s*\([^()]*\)', '', raw).strip() for raw in texts[0].split('\n')]
    helpers = {word.lower() for word in ('Convoke', 'Improvise') if word in lines}
    delve = 'Delve' in lines
    reducers = []
    notes = []
    for index, text in enumerate(texts):
        found, known = cost_reducers(text, count)
        reducers.append(found)
        skip = {option.keyword for option in spell['options'][index]} | known
        if index == 0:
            skip |= {word.capitalize() for word in helpers} | ({'Delve'} if delve else set())
        notes.append(C.cost_notes(text, skip=tuple(skip)))
    spell.update(reducers=reducers, notes=notes, helpers=helpers, delve=len(grave or ()) if delve else 0,
                 has_commander=any(item.is_commander and item.controller_id == game_player.id and not item.is_face_down
                                   for item in field))


def _creature_colors(item):
    if item.is_face_down:
        return ()
    card = item.card
    if card is None:
        return _letters(item.token_colors)      # a ficha guarda as letras: 'WG'
    if item.is_transformed and card.is_double_faced():
        return tuple(C.parse_cost(card.back_face_mana_cost or '').colors) or tuple(_face_colors(card))
    return tuple(_face_colors(card))


def _add_helpers(sources, helpers, field, faces, game_player, attached):
    """Convoke e Improvise: cada criatura (ou artefato) desvirada minha paga {1} (ou a cor dela).

    Entra como mais uma opcao da permanente, para ela nao ser virada duas vezes no mesmo plano. O
    enjoo de invocacao nao impede: se a mana da criatura estava em duvida, so a ajuda entra sozinha.
    """
    known = {source.id: source for source in sources if source.zone == 'battlefield'}
    for item in field:
        if item.controller_id != game_player.id or item.is_tapped:
            continue
        name, type_line, _, image = faces.get(item.id) or ('Carta virada para baixo', 'Creature', '', '')
        front = re.split(r'\u2014| - ', type_line)[0]
        creature = item.is_face_down or _field_entry(item, faces[item.id], True, str(item.id) in attached)['creature']
        options = []
        if 'convoke' in helpers and creature:
            options = [Option(mana=(color,), spend='spell', pattern='convocar', penalty=1)
                       for color in _creature_colors(item) or ('C',)]
        elif 'improvise' in helpers and 'Artifact' in front:
            options = [Option(mana=('C',), spend='spell', pattern='improvisar', penalty=1)]
        if not options:
            continue
        source = known.get(str(item.id))
        if source is None:
            sources.append(TableSource(id=str(item.id), name=name, options=options, image=image,
                                       kind='creature' if creature else 'artifact'))
            continue
        if source.blocked or not source.options:
            # a mana dela nao pode ser usada agora, mas virar para ajudar pode
            source.options, source.blocked, source.auto, source.warn = options, '', True, ''
            continue
        if source.warn:
            source.notes = list(source.notes) + ['para usar a mana dela: %s' % source.warn]
            source.options = [replace(option, explicit=True) for option in source.options] + options
            source.auto, source.warn = True, ''
            continue
        ready = {option.mana for option in source.options
                 if not (option.cost or option.after or option.life_loss or option.spend or option.explicit or option.penalty)}
        generic = any(ready)
        source.options = list(source.options) + [option for option in options if option.mana not in ready
                                                 and not (option.mana == ('C',) and generic)]


def spell_of(obj, game_player):
    """A carta que o jogador quer conjurar, no formato de plan.build_preview (None se nao for dele)."""
    card = obj.card
    if card is None or obj.is_token:
        return None
    if obj.zone == 'graveyard':
        if obj.owner_id != game_player.id or not any(
                option.zone == 'graveyard' for option in C.cost_options(card.oracle_text, card.mana_cost)):
            return None
    elif obj.zone not in CAST_ZONES or game_player.id not in (obj.owner_id, obj.controller_id):
        return None
    faces = C.spell_faces(card.name, card.mana_cost, card.type_line, card.layout or 'normal',
                          card.back_face_name or '', card.back_face_mana_cost or '', card.back_face_type_line or '',
                          card.back_face_oracle_text or '')
    colors = [_face_colors(card)] + [list(face.cost.colors) for face in faces[1:]]
    texts = [card.oracle_text or ''] + [card.back_face_oracle_text or '' for _ in faces[1:]]
    tax = COMMANDER_TAX * int(obj.commander_cast_count or 0) if obj.is_commander and obj.zone == 'command' else 0
    options = [C.cost_options(text, face.mana_cost) for text, face in zip(texts, faces)]
    front_type = faces[0].type_line
    alt_faces = {'bestow': ('Enchantment \u2014 Aura', colors[0])}
    for option in options[0]:
        if option.key == 'prototype':
            alt_faces['prototype'] = (front_type, list(C.parse_cost(option.cost).colors))
        elif option.key == 'disturb':
            # a cor do verso vem do indicador de cor, que o banco nao guarda: vale a da frente
            alt_faces['disturb'] = (card.back_face_type_line or front_type, colors[0])
    return {
        'object_id': str(obj.id),
        'name': card.name,
        'image': card.image_normal or card.image_small or '',
        'faces': faces,
        'colors': colors,
        'notes': [C.cost_notes(text, skip=tuple(option.keyword for option in found)) for text, found in zip(texts, options)],
        'texts': texts,
        'options': options,
        'alt_faces': alt_faces,
        'tax': tax,
        'zone': obj.zone,
    }


__all__ = ['gather', 'spell_of', 'commander_identity', 'object_face', 'chosen_colors', 'CAST_ZONES', 'CostRule']
