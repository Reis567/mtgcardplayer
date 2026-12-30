"""BOT: protocolo de combate entre a mesa manual e o bot.

A mesa nao tem motor de regras; o combate com o bot e o unico ponto em que ela faz conta:

  bot ataca humano   o bot declara (as cartas ficam com o selo de ataque), a partida guarda o
                     ataque em table_state['bot']['combat'] e o humano responde com a acao
                     `bot_block` (bloqueadores por atacante, ou nenhum);
  humano ataca bot   o humano declara com a acao `bot_attack`; o bot escolhe os bloqueios
                     conforme o nivel, na hora;
  bot ataca bot      resolvido na hora.

Em todos, a conta e a de combat.py e o resultado e aplicado pelas acoes da mesa: vida,
dano de comandante, criaturas do bot que morrem (ele mesmo move). As criaturas do HUMANO
que morreriam nao sao movidas: o resultado avisa e a tela oferece mover.

O humano pode ajustar poder e resistencia de qualquer criatura do combate antes de resolver
(efeitos que a mesa nao conhece) e forcar um bloqueio que as palavras-chave nao deixariam.
"""
import uuid

from . import instant, motors, prints
from . import seats as S
from .actor import Actor
from .brains import brain_for, creature_value, prize_of
from .cards import KEYWORD_NAMES
from .combat import block_problem, can_block, resolve
from .effects import remove_perm
from .view import bot_state, read_table

SHOWN_KEYWORDS = ('flying', 'reach', 'first strike', 'double strike', 'deathtouch', 'trample', 'lifelink',
                  'vigilance', 'haste', 'menace', 'defender', 'indestructible', 'unblockable', 'cant_block') + prints.WORDS


PT_NOTES = {
    ('power',): 'poder depende do texto: ajuste no lápis',
    ('toughness',): 'resistência depende do texto: ajuste no lápis',
    ('power', 'toughness'): 'poder e resistência dependem do texto: ajuste no lápis',
}


def pt_note(unit):
    """Aviso da linha quando o poder ou a resistencia da criatura vem do texto e a mesa nao sabe calcular."""
    if unit.unknown and unit.note:
        return unit.note     # BONUS
    return PT_NOTES.get(tuple(stat for stat in ('power', 'toughness') if stat in unit.unknown), '')


def describe(unit, perm=None):
    """Uma criatura como o servidor a ve (e o formato que a tela recebe em units, attackers e rows)."""
    shown = [word for word in SHOWN_KEYWORDS if word in unit.keywords]
    return {
        'id': unit.id, 'name': unit.name, 'power': unit.power, 'toughness': unit.toughness,
        # P/R que o texto define e a mesa nao sabe: os numeros acima sao palpite e a criatura nao morre
        # por dano na conta automatica, ate o humano por o valor no lapis
        'pt_unknown': [stat for stat in ('power', 'toughness') if stat in unit.unknown], 'pt_note': pt_note(unit),
        'keywords': [KEYWORD_NAMES[word] for word in shown], 'kw': shown,
        'image': unit.image, 'is_commander': unit.is_commander, 'is_token': unit.is_token, 'seat': unit.seat,
        'tapped': unit.tapped, 'can_attack': unit.can_attack, 'can_block': unit.can_block,
        # bot-tela: por que nao pode atacar agora ('' = pode); idle = nem criatura e (deus sem devocao, veiculo parado)
        'why': perm.why_not if perm else '', 'idle': bool(perm and perm.idle),
        **({'aim': unit.aim} if unit.aim else {}),     # DUELO: ataca um planeswalker ou uma batalha
    }


def all_units(game):
    """(criaturas, paradas), por id: vao no estado da mesa para os paineis de combate.

    As paradas sao as que ainda nao sao criatura (deus sem devocao, veiculo sem tripulacao): nao atacam nem
    bloqueiam, e a tela diz por que."""
    view = read_table(game)
    return ({perm.id: describe(unit_of(perm), perm) for perm in view.field if perm.is_creature},
            {perm.id: describe(unit_of(perm), perm) for perm in view.field if perm.idle})


def short_list(names, limit):
    rest = len(names) - limit
    return ', '.join(names[:limit]) + (' e mais %d' % rest if rest > 0 else '')


def clean_pt(raw):
    """Ajustes de poder/resistencia mandados pela tela: {id: [poder, resistencia]}."""
    found = {}
    if not isinstance(raw, dict):
        return found
    for key, value in list(raw.items())[:80]:
        if not isinstance(key, str) or not isinstance(value, (list, tuple)) or len(value) != 2:
            continue
        try:
            power, toughness = int(value[0]), int(value[1])
        except (TypeError, ValueError):
            continue
        found[key] = (max(0, min(999, power)), max(-99, min(999, toughness)))
    return found


def unit_of(perm, overrides=None):
    unit = perm.unit(creature_value(perm))
    changed = (overrides or {}).get(perm.id)
    if changed and unit.unknown:
        # O humano pos o numero no lapis: vale o dele, e a criatura volta para a conta normal
        unit.power, unit.toughness = changed
        unit.unknown = frozenset()
        unit.value = creature_value_of(unit)
        unit.adjusted = True
    elif changed and (changed[0], changed[1]) != (unit.power, unit.toughness):
        unit.power, unit.toughness = changed
        unit.value = creature_value_of(unit)
        unit.adjusted = True
    return unit


# ---------------------------------------------------------------- DUELO: planeswalker e batalha como alvo
def target_kind(perm):
    """'loyalty' (planeswalker), 'defense' (batalha) ou '' (nao se ataca)."""
    if perm is None or perm.face_down:
        return ''
    return 'loyalty' if 'planeswalker' in perm.types else 'defense' if 'battle' in perm.types else ''


def aim_at(view, units, wanted, attacker_seat, defender_seat):
    """Poe em cada atacante o planeswalker ou a batalha que ele ataca, se ainda vale: o planeswalker e de quem
    defende; a batalha pode ser de qualquer um (quem defende e o protetor dela)."""
    for unit in units:
        perm = view.perm(wanted.get(unit.id)) if isinstance(wanted.get(unit.id), str) else None
        kind = target_kind(perm)
        unit.aim = perm.id if kind == 'defense' or kind and perm.seat == defender_seat and attacker_seat != defender_seat else ''
        unit.prize = prize_of(perm) if unit.aim else None      # o bot que defende sabe o que esta em jogo


def aim_all(game, units, aims, attacker_seat, defender_seat):
    """Os alvos que o bot escolheu, na mesa de agora (um gatilho de ataque pode ter tirado algum do campo)."""
    if aims:
        view = read_table(type(game).objects.get(id=game.id))
        aim_at(view, units, aims, attacker_seat, defender_seat)
        for unit in units:
            unit.aim = unit.aim or aims.get(unit.id, '')      # sem alvo em campo o golpe se perde: nao vai para o jogador
    return units


def aim_shown(view, unit):
    """O alvo no formato que a tela le: {'aim': {'id', 'name', 'kind'}}."""
    perm = view.perm(unit.aim) if unit.aim else None
    return {'aim': {'id': perm.id, 'name': perm.name, 'kind': target_kind(perm)}} if perm else {}


def struck(view, outcome):
    """O que o combate faz em cada planeswalker ou batalha: [{id, name, image, kind, seat, amount, before, left}].

    `before` None: a carta nao tem marcador de defesa na mesa, e quem controla ajusta a mao."""
    rows = []
    for perm_id, amount in outcome.struck.items():
        perm = view.perm(perm_id)
        kind = target_kind(perm)
        if not kind:
            continue
        before = perm.loyalty if kind == 'loyalty' else perm.counters.get('defense')
        before = int(before) if str(before if before is not None else '').isdigit() else None
        rows.append({'id': perm.id, 'name': perm.name, 'image': perm.image, 'kind': kind, 'seat': perm.seat, 'amount': amount,
                     'before': before, 'left': None if before is None else max(0, before - amount), 'is_commander': perm.is_commander})
    return rows


def win_battle(game_id, row, inner=False):
    """A batalha do bot foi derrotada: exila e conjura o outro lado sem pagar. Devolve a frase para o registro."""
    from game.models import Game, GameObject
    from .actor import actor_for_seat
    owner = actor_for_seat(Game.objects.get(id=game_id), row['seat'])
    owner.ok('move_card', {'object_id': row['id'], 'zone': 'exile'}, inner=inner)
    card = GameObject.objects.select_related('card').get(id=row['id']).card
    if not card or not card.is_double_faced() or not card.back_face_name or set((card.back_face_type_line or '').split()) & {'Instant', 'Sorcery'}:
        return '%s foi derrotada e exilada (o outro lado o bot não conjura)' % row['name']
    owner.ok('move_card', {'object_id': row['id'], 'zone': 'battlefield'}, inner=inner)
    owner.ok('flip_card', {'object_id': row['id']}, inner=inner)
    S.mark_fresh(game_id, row['seat'], [row['id']])
    return '%s foi derrotada e voltou do outro lado' % row['name']


def strike(game_id, rows):
    """Tira a lealdade ou a defesa. Devolve a frase para o registro."""
    from game.models import GameObject
    said = []
    for row in rows:
        word = 'lealdade' if row['kind'] == 'loyalty' else 'defesa'
        if row['before'] is None:
            said.append('%s levou %d de dano (%s sem marcador: ajuste à mão)' % (row['name'], row['amount'], word))
            continue
        obj = GameObject.objects.filter(id=row['id'], game_id=game_id, zone='battlefield').first()
        if obj is not None:
            obj.counters = {**(obj.counters or {}), row['kind']: row['left']}
            obj.save(update_fields=['counters'])
        said.append('%s: %s %d -> %d' % (row['name'], word, row['before'], row['left']))
    return said


def creature_value_of(unit):
    from .brains import stats_value
    return stats_value(unit.power, unit.toughness, unit.keywords, commander=unit.is_commander, token=unit.is_token)


def legal(assign, attackers, blockers=()):
    """Tira do bloqueio o que as palavras-chave nao deixam (seguranca para o bloqueio dos bots) e poe o que elas obrigam."""
    by_id = {unit.id: unit for unit in attackers}
    assign = prints.lured(assign, attackers, blockers, lambda attacker, unit: can_block(unit, attacker))
    good = {}
    for attacker_id, group in assign.items():
        attacker = by_id.get(attacker_id)
        if attacker is not None and attacker.marks:
            group = group[:prints.limits_of(attacker)[1]]
        if attacker is None or not group or block_problem(attacker, group):
            continue
        good[attacker_id] = group
    return good


# ---------------------------------------------------------------- a conta, sem mexer na mesa
def summarize(view, attacker_seat, defender_seat, attackers, assign, outcome):
    """O combate em numeros (o mesmo formato vai para `last` e para a previa)."""
    seats = view.seats
    defender = seats[defender_seat]
    units = {unit.id: unit for unit in attackers}
    for group in assign.values():
        for blocker in group:
            units[blocker.id] = blocker
    rows = []
    for attacker in attackers:
        group = assign.get(attacker.id) or []
        rows.append({
            **describe(attacker), 'blockers': [describe(blocker) for blocker in group],
            'to_player': outcome.unblocked.get(attacker.id, 0), 'to_aim': outcome.aimed.get(attacker.id, 0), 'died': attacker.id in outcome.dead,
            'blockers_died': [blocker.id for blocker in group if blocker.id in outcome.dead],
            # Bloqueio que a regra nao aceita (um so contra ameacar, sem voar contra voar): a conta desta
            # linha so vale se o humano confirmar assim mesmo
            'warning': (block_problem(attacker, group) or '') if group else '',
        })
    taken = defender.commander_damage
    # Por que este combate mata o defensor: vida a zero, ou 21 de um mesmo comandante (veneno o combate
    # do bot nao poe; 'poison' fica reservado)
    lethal_by, lethal_commander = '', None
    if outcome.player_damage >= defender.life:
        lethal_by = 'life'
    for commander_id, amount in outcome.commander_damage.items():
        total = int(taken.get(commander_id, 0)) + amount
        if total >= 21 and (lethal_commander is None or total > lethal_commander['total']):
            lethal_commander = {'id': commander_id, 'name': units[commander_id].name, 'total': total}
    if lethal_commander is not None and not lethal_by:
        lethal_by = 'commander'
    lethal = bool(lethal_by)
    return {
        'attacker_seat': attacker_seat, 'defender_seat': defender_seat,
        'attacker_name': seats[attacker_seat].nickname, 'defender_name': defender.nickname,
        'rows': rows, 'player_damage': outcome.player_damage,
        'commander_damage': sum(outcome.commander_damage.values()),
        'life_before': defender.life, 'life_after': defender.life - outcome.player_damage,
        'lifelink': {str(seat): amount for seat, amount in outcome.lifelink.items() if amount > 0},
        'dead': [{'id': unit_id, 'name': units[unit_id].name, 'seat': units[unit_id].seat,
                  'by': outcome.killed_by.get(unit_id, '')} for unit_id in outcome.dead if unit_id in units],
        'lethal': bool(lethal), 'lethal_by': lethal_by, 'lethal_commander': lethal_commander, 'struck': struck(view, outcome),
    }


# ---------------------------------------------------------------- aplicar o resultado
class Flags:
    """O que o humano fez fora da conta normal num combate: mexeu em poder/resistencia (`adjusted`, e o
    valor de verdade do objeto) ou confirmou um bloqueio que a regra nao aceita (`forced`: os motivos)."""

    def __init__(self, adjusted=False, forced=()):
        self.adjusted = bool(adjusted)
        self.forced = tuple(forced)

    def __bool__(self):
        return self.adjusted


def commander_loss(game_id, seat):
    """(nome do comandante, dano) se o assento ja recebeu 21 ou mais de um mesmo comandante; senao None."""
    from game.models import Game, GameObject
    game = Game.objects.get(id=game_id)
    taken = ((game.table_state or {}).get('cmd_damage') or {}).get(str(seat)) or {}
    worst = max(taken.items(), key=lambda item: int(item[1] or 0), default=None)
    if worst is None or int(worst[1] or 0) < 21:
        return None
    commander = GameObject.objects.filter(id=worst[0], game=game).select_related('card').first()
    name = commander.card.name if commander is not None and commander.card is not None else 'um comandante'
    return name, int(worst[1])


def commander_would_kill(outcome, taken):
    """Este golpe fecha 21 de dano de um mesmo comandante?"""
    return any(int((taken or {}).get(key, 0) or 0) + amount >= 21 for key, amount in outcome.commander_damage.items())


RULE_LOSS = {
    'commander': 'recebeu 21 de dano de um comandante',
    'poison': 'chegou a 10 marcadores de veneno',
    'library': 'não tem mais cartas na biblioteca',
}


def rule_out(actor, game_id, seat, nickname, kind, inner=True, commander=''):
    """Um jogador perdeu pela regra (21 de dano de um comandante, 10 de veneno, comprar sem biblioteca).

    Bot ou humano, o caminho e um so: a mesma linha no registro ("Fulano ... e perdeu", com `rule_loss` e
    `loser` nos dados, que o resumo da partida le como motivo da eliminacao) e a saida pelo mesmo ponto da
    vida a zero (fora da partida, fim de jogo se so sobrou um). Ninguem "concede". Com `inner` isso nao
    ganha entrada propria no desfazer nem limpa a pilha: o desfazer do humano volta o golpe que levou ali.
    Devolve False se o jogador ja estava fora."""
    from game.models import GamePlayer
    if not GamePlayer.objects.filter(game_id=game_id, seat_position=seat, is_alive=True).exists():
        return False
    data = {'bot': True, 'seat': actor.seat, 'loser': seat, 'rule_loss': kind}
    if commander:
        data['commander'] = commander
    actor.say('%s %s e perdeu' % (nickname, RULE_LOSS[kind]), 'manual', data, inner=inner)
    actor.ok('bot_tap', {'object_ids': [], 'lose': seat}, inner=inner)
    return True


def settle(game_id, mover, attacker_seat, defender_seat, attackers, assign, inner=False, adjusted=False):
    """CEREBRO: o combate (`_settle`, abaixo) e, em seguida, os gatilhos das permanentes dos bots que ele
    dispara: dano de combate a um jogador, dano recebido, criatura que morreu, vida ganha."""
    from . import triggers
    watch = triggers.open_watch(game_id)
    try:
        summary = _settle(game_id, mover, attacker_seat, defender_seat, attackers, assign, inner=inner, adjusted=adjusted)
        triggers.combat(game_id, attacker_seat, defender_seat, attackers, resolve(attackers, assign), inner=inner)
        return summary
    finally:
        triggers.close_watch(watch)


def _settle(game_id, mover, attacker_seat, defender_seat, attackers, assign, inner=False, adjusted=False):
    """Faz a conta e aplica na mesa. `mover` e o Actor de um bot (pode mexer em qualquer carta).

    Devolve o resumo do combate (o mesmo que fica em table_state['bot']['last'])."""
    forced = tuple(getattr(adjusted, 'forced', ()))
    from game.models import Game
    game = Game.objects.get(id=game_id)
    view = read_table(game)
    outcome = resolve(attackers, assign)
    seats = view.seats
    defender = seats[defender_seat]
    attacker_name = seats[attacker_seat].nickname

    life_before = defender.life - outcome.drained
    rest = outcome.player_damage
    for commander_id, amount in outcome.commander_damage.items():
        mover.ok('commander_damage', {'target_seat': defender_seat, 'commander_id': commander_id, 'delta': amount}, inner=inner)
        rest -= amount
    if rest > 0:
        mover.ok('change_life', {'target_seat': defender_seat, 'delta': -rest}, inner=inner)
    if outcome.drained:
        mover.ok('change_life', {'target_seat': defender_seat, 'delta': -outcome.drained}, inner=inner)
    if outcome.poison:
        mover.ok('poison', {'target_seat': defender_seat, 'delta': outcome.poison}, inner=inner)
    for perm_id, amount in outcome.shrunk.items():
        if perm_id not in outcome.dead and view.perm(perm_id) is not None:
            for _ in range(min(20, amount)):
                mover.ok('add_counter', {'object_id': perm_id, 'counter_type': '-1/-1'}, inner=inner)
    for seat, amount in outcome.lifelink.items():
        if amount > 0 and seat in seats and seats[seat].alive:
            from .effects import change_life
            change_life(mover, seat, amount, inner)

    hits = struck(view, outcome)      # DUELO: o ataque era num planeswalker ou numa batalha
    hit_text = strike(game_id, hits)
    units = {unit.id: unit for unit in attackers}
    for group in assign.values():
        for blocker in group:
            units[blocker.id] = blocker
    dead_bot, dead_human, kept = [], [], set()
    for unit_id in outcome.dead:
        unit = units[unit_id]
        perm = view.perm(unit_id)
        if perm is None:
            continue
        entry = {'id': unit.id, 'name': unit.name, 'image': unit.image, 'seat': unit.seat,
                 'by': outcome.killed_by.get(unit_id, ''), 'is_commander': unit.is_commander}
        if seats[unit.seat].is_bot:
            zone = remove_perm(mover, perm, 'damage', inner=inner)
            entry['zone'] = zone
            if zone == 'battlefield':          # regenerou, ou a armadura morreu no lugar
                kept.add(unit_id)
                continue
            dead_bot.append(entry)
        else:
            dead_human.append(entry)

    for row in hits:
        if row['left'] != 0:
            continue
        if row['kind'] == 'loyalty' and seats[row['seat']].is_bot:
            dead_bot.append({**row, 'by': '', 'zone': remove_perm(mover, view.perm(row['id']), 'damage', inner=inner)})
        elif row['kind'] == 'loyalty':           # o dono move, como faz com as criaturas dele
            dead_human.append({**row, 'by': '', 'why': 'ficou sem lealdade'})
        elif row['kind'] == 'defense' and seats[row['seat']].is_bot:
            hit_text.append(win_battle(game_id, row, inner))
    summary = summarize(view, attacker_seat, defender_seat, attackers, assign, outcome)
    rows = summary['rows']
    summary['dead'] = [entry for entry in summary['dead'] if entry['id'] not in kept]
    summary.update(id='r' + uuid.uuid4().hex[:10], turn=game.turn_number, dead_bot=dead_bot, dead_human=dead_human,
                   adjusted=bool(adjusted), forced=bool(forced))
    # Regra do Commander, igual para todo mundo: 21 de dano de um mesmo comandante e derrota. Bot ou
    # humano, o defensor sai aqui, dentro do proprio combate: o desfazer de quem atacou ou bloqueou devolve.
    lost = None
    if defender.alive and outcome.commander_damage:
        lost = commander_loss(game_id, defender_seat)
    summary['commander_loss'] = bool(lost)

    # ---- registro, em portugues claro
    parts = ['%s bloqueada por %s' % (row['name'], ' e '.join(blocker['name'] for blocker in row['blockers']))
             for row in rows if row['blockers']]
    free = [row['name'] for row in rows if not row['blockers']]
    if free:
        parts.append('sem bloqueio: ' + short_list(free, 6))
    detail = '; '.join(parts[:7]) or 'nenhum atacante sobrou'
    text = 'Combate: %s atacou %s. %s.' % (attacker_name, defender.nickname, detail[:1].upper() + detail[1:])
    if outcome.player_damage:
        text += ' %s levou %d de dano (%d -> %d)' % (defender.nickname, outcome.player_damage, life_before,
                                                      life_before - outcome.player_damage)
        if summary['commander_damage']:
            text += ', %d de comandante' % summary['commander_damage']
        text += '.'
    else:
        text += ' Nenhum dano em %s.' % defender.nickname if not outcome.poison else ''
    if hit_text:
        text += ' %s.' % '; '.join(hit_text)
    if outcome.poison:
        text += ' %s recebeu %d de veneno.' % (defender.nickname, outcome.poison)
    if outcome.drained:
        text += ' %s perdeu %d de vida.' % (defender.nickname, outcome.drained)
    dead_names = [entry['name'] for entry in dead_bot] + ['%s (de %s, não movida)' % (entry['name'], seats[entry['seat']].nickname)
                                                            for entry in dead_human]
    if dead_names:
        text += ' Morrem: %s.' % short_list(dead_names, 8)
    if adjusted:
        text += ' (poder/resistência ajustados à mão)'
    unsure = ['%s: %s' % (unit.name, pt_note(unit)) for unit in units.values() if unit.unknown]
    if unsure:
        text += ' (%s)' % '; '.join(unsure[:4])
    if forced:
        text += ' (bloqueio confirmado fora da regra: %s)' % '; '.join(forced[:3])
    mover.say(text, 'damage', {'bot': True, 'seat': mover.seat, 'combat': summary['id'],
                               'marks': [{'id': row['id'], 'name': row['name'], 'image': row['image'], 'seat': row['seat']}
                                         for row in rows][:6]}, inner=inner)
    human_involved = not seats[attacker_seat].is_bot or not defender.is_bot

    def store(state):
        state.pop('combat', None)
        if human_involved:
            state['last'] = summary
    S.change(game_id, store)
    if lost:
        rule_out(mover, game_id, defender_seat, defender.nickname, 'commander', inner=inner, commander=lost[0])
    return summary


# ---------------------------------------------------------------- bot ataca
def bot_attacks(turn, view, target, attackers):
    """O bot da vez declara o ataque. Contra bot, resolve na hora; contra humano, espera os bloqueios."""
    actor = turn.actor
    aims = {perm.id: turn.brain.aims[perm.id] for perm in attackers if turn.brain.aims.get(perm.id)}
    for goal in dict.fromkeys([''] + list(aims.values())):       # quem ataca o jogador primeiro; depois cada planeswalker ou batalha
        ids = [perm.id for perm in attackers if aims.get(perm.id, '') == goal]
        if ids:
            actor.ok('declare_attack', {'object_ids': ids, 'target_seat': target.seat, **({'target_object': goal} if goal else {})})
    mine = [goal for goal in set(aims.values()) if (view.perm(goal) or target).seat == turn.seat]
    if mine:                 # a batalha minha: quem a protege nao muda mais
        turn.save(guards={**(turn.me.get('guards') or {}), **{goal: target.seat for goal in mine}})
    tapping = [perm.id for perm in attackers if not perm.has('vigilance')]
    if tapping:
        actor.ok('bot_tap', {'object_ids': tapping, 'tapped': True})
    from . import triggers
    attackers = triggers.attack(turn, target.seat, attackers)     # CEREBRO: "whenever ~ attacks" antes da conta
    turn.save(fought=sorted(set(turn.me.get('fought') or ()) | {perm.id for perm in attackers}))      # repeats: "creatures that attacked this turn"
    units = aim_all(turn.game, [unit_of(perm) for perm in attackers], aims, turn.seat, target.seat)
    if target.is_bot:
        # O defensor pode responder ao ataque antes de bloquear (Bom e Hard)
        removed = instant.answer_attack(turn.game.id, target.seat, units)
        units = [unit for unit in units if unit.id not in removed]
        defender_view = read_table(type(view.game).objects.get(id=view.game.id), me=target.seat)
        blockers = [unit_of(perm) for perm in defender_view.creatures(target.seat) if perm.can_block]
        brain = brain_for(target.level, turn.rng)
        assign = legal(brain.choose_blocks(units, blockers, target.life, target.commander_damage), units, blockers)
        motors.ninjutsu(turn.game.id, turn.seat, units, assign, turn.brain)
        triggers.clash(turn.game.id, units, assign)
        instant.combat_trick(turn.game.id, turn.seat, units, assign, True, target.life, target.commander_damage)
        instant.combat_trick(turn.game.id, target.seat, units, assign, False, target.life, target.commander_damage)
        settle(turn.game.id, actor, turn.seat, target.seat, units, assign)
        turn.save(stage='main2')
        return 'acted'
    combat = {
        'id': 'c' + uuid.uuid4().hex[:10], 'turn': view.turn, 'attacker_seat': turn.seat,
        'attacker_name': actor.nick, 'defender_seat': target.seat,
        'attackers': [{**describe(unit), **aim_shown(view, unit)} for unit in units],
    }
    S.change(turn.game.id, lambda state: state.update(combat=combat))
    turn.save(stage='blocks')
    return 'wait'


# ---------------------------------------------------------------- acoes do humano
def refuse(error, code='combat'):
    return {'success': False, 'private': True, 'code': code, 'error': error}


def read_blocks(game, game_player, data, combat=None, seat=None):
    """Le o pedido de bloqueio. Devolve (recusa, None) ou (None, (combate, view, atacantes, bloqueios, ajustado))."""
    # DUELO: no ataque entre pessoas o combate ja vem pronto e conferido (game/duelo.py)
    if combat is None:
        combat, seat = bot_state(game.table_state).get('combat'), game_player.seat_position
    if not isinstance(combat, dict) or combat.get('id') != data.get('combat_id') or combat.get('defender_seat') != seat \
            or combat.get('turn') != game.turn_number:
        return refuse('Esse ataque já foi resolvido.', 'gone'), None
    view = read_table(game)
    overrides = clean_pt(data.get('pt'))
    attackers = []
    for item in combat.get('attackers') or []:
        perm = view.perm(item.get('id'))
        if perm is not None and perm.seat == combat['attacker_seat']:
            unit = unit_of(perm, overrides)
            aim = item.get('aim')
            if aim:           # o alvo saiu do campo: o atacante nao passa a atacar o jogador
                unit.aim = str(aim.get('id') if isinstance(aim, dict) else aim)
            attackers.append(unit)
    raw = data.get('blocks') if isinstance(data.get('blocks'), dict) else {}
    by_id = {unit.id: unit for unit in attackers}
    used, assign = set(), {}
    forced = []
    for attacker_id, blocker_ids in list(raw.items())[:60]:
        attacker = by_id.get(str(attacker_id))
        if attacker is None or not isinstance(blocker_ids, list):
            continue
        group = []
        for blocker_id in blocker_ids[:20]:
            perm = view.perm(blocker_id) if isinstance(blocker_id, str) else None
            if perm is None or perm.seat != seat or not perm.is_creature:
                return refuse('Só dá para bloquear com criaturas que você controla no campo.', 'illegal'), None
            if perm.id in used:
                return refuse('%s não pode bloquear dois atacantes.' % perm.name, 'illegal'), None
            used.add(perm.id)
            group.append(unit_of(perm, overrides))
        if not group:
            continue
        problem = block_problem(attacker, group)
        if problem:
            if data.get('force') is not True:
                return refuse(problem + '.', 'illegal'), None
            forced.append(problem)
        assign[attacker.id] = group
    adjusted = any(getattr(unit, 'adjusted', False) for unit in list(by_id.values()) + [b for g in assign.values() for b in g])
    return None, (combat, view, attackers, assign, Flags(adjusted, tuple(forced)))


def human_blocks(consumer, game, game_player, data):
    """Acao `bot_block`: o humano responde ao ataque do bot."""
    refused, found = read_blocks(game, game_player, data)
    if refused:
        return refused
    from . import triggers
    combat, view, attackers, assign, adjusted = found
    seat = game_player.seat_position
    attacker_gp = game.players.select_related('player').filter(seat_position=combat['attacker_seat']).first()
    if attacker_gp is None:
        S.change(game.id, lambda saved: saved.pop('combat', None))
        return refuse('Esse ataque já foi resolvido.', 'gone')
    mover = Actor(game.id, attacker_gp)
    # Com os bloqueios na mesa, o bot atacante pode usar um truque de combate (Bom e Hard)
    me = view.seats[seat]
    level = bot_state(game.table_state)['seats'].get(str(combat['attacker_seat']), {}).get('level') or attacker_gp.player.bot_level or 'medio'
    if motors.ninjutsu(game.id, combat['attacker_seat'], attackers, assign, brain_for(level), inner=True):
        view = read_table(type(game).objects.get(id=game.id))
    triggers.clash(game.id, attackers, assign, inner=True)
    instant.combat_trick(game.id, combat['attacker_seat'], attackers, assign, True, me.life, me.commander_damage, inner=True)
    summary = settle(game.id, mover, combat['attacker_seat'], seat, attackers, assign, inner=True, adjusted=adjusted)
    return {'success': True, 'combat': summary['id']}


def read_attack(game, game_player, data):
    """Le o pedido de ataque do humano. Devolve (recusa, None) ou (None, (view, alvo, cartas, unidades, ajustes))."""
    seat = game_player.seat_position
    if game.active_player_seat != seat:
        return refuse('Você só declara ataque no seu turno.', 'turn'), None
    view = read_table(game)
    try:
        target_seat = int(data.get('target_seat'))
    except (TypeError, ValueError):
        return refuse('Escolha o bot que vai ser atacado.', 'target'), None
    target = view.seats.get(target_seat)
    if target is None or not target.is_bot or not target.alive:
        return refuse('Escolha um bot que ainda está na partida.', 'target'), None
    overrides = clean_pt(data.get('pt'))
    ids = [item for item in (data.get('attackers') if isinstance(data.get('attackers'), list) else [])[:60]
           if isinstance(item, str)]
    ids = list(dict.fromkeys(ids))
    perms = [view.perm(item) for item in ids]
    if not ids or any(perm is None or perm.seat != seat or not (perm.is_creature or perm.idle) for perm in perms):
        return refuse('Escolha criaturas suas que estão no campo.', 'illegal'), None
    # bot-tela: quem ainda nao e criatura so ataca com "atacar mesmo assim" (tripulei a mao, um efeito mudou a carta).
    # O enjoo de invocacao quem avisa e a tela: aqui o ataque de quem joga vale.
    asleep = next((perm for perm in perms if perm.idle), None)
    if asleep is not None and data.get('force') is not True:
        return refuse('%s: %s.' % (asleep.name, asleep.idle), 'illegal'), None
    units = [unit_of(perm, overrides) for perm in perms]
    aim_at(view, units, data['at'] if isinstance(data.get('at'), dict) else {}, seat, target_seat)     # DUELO
    return None, (view, target, perms, units, overrides)


def preview(game, game_player, data):
    """Acao `bot_preview`: a conta do combate sem mexer em nada.

    Com combat_id: o bloqueio que o humano esta montando contra o ataque do bot.
    Com target_seat: o ataque que o humano esta montando, SEM bloqueio (o bot nao mostra o que fara)."""
    if data.get('combat_id'):
        refused, found = read_blocks(game, game_player, data)
        if refused:
            if refused.get('code') == 'illegal':
                return {'success': True, 'private': True, 'preview': {'rows': [], 'problem': refused['error']}}
            return refused
        combat, view, attackers, assign, adjusted = found
        outcome = resolve(attackers, assign)
        summary = summarize(view, combat['attacker_seat'], game_player.seat_position, attackers, assign, outcome)
        return {'success': True, 'private': True, 'preview': {**summary, 'problem': '', 'adjusted': bool(adjusted),
                                                              'forced': bool(adjusted.forced)}}
    refused, found = read_attack(game, game_player, data)
    if refused:
        return refused
    view, target, perms, units, overrides = found
    outcome = resolve(units, {})
    summary = summarize(view, game_player.seat_position, target.seat, units, {}, outcome)
    from .limits import notices
    return {'success': True, 'private': True, 'preview': {**summary, 'problem': '',
                                                          'notices': notices(view, game_player.seat_position, target.seat, perms)}}


def bury(consumer, game, game_player, data):
    """Acao `bot_bury`: o humano move de uma vez as criaturas dele que morreram no combate.

    Cemiterio para as cartas, zona de comando para o comandante; fichas deixam de existir."""
    from game.models import GameObject
    ids = [item for item in (data.get('object_ids') if isinstance(data.get('object_ids'), list) else [])[:60]
           if isinstance(item, str)]
    objects = list(GameObject.objects.filter(game=game, id__in=ids, zone='battlefield', controller=game_player))
    if not objects:
        return refuse('Essas cartas já saíram do campo.', 'gone')
    moved = 0
    for obj in objects:
        zone = 'command' if obj.is_commander else 'graveyard'
        result = consumer._execute_game_action('move_card', {'object_id': str(obj.id), 'zone': zone})
        moved += 1 if isinstance(result, dict) and result.get('success') else 0
    return {'success': True, 'moved': moved}


def human_attacks(consumer, game, game_player, data):
    """Acao `bot_attack`: o humano declara atacantes contra um bot e o bot bloqueia conforme o nivel."""
    from game.models import GameObject
    seat = game_player.seat_position
    refused, found = read_attack(game, game_player, data)
    if refused:
        return refused
    view, target, perms, units, overrides = found
    target_seat = target.seat
    ids = [perm.id for perm in perms]
    # Marca o ataque na mesa (selo nas cartas, fase de combate) e vira quem nao tem vigilancia
    declared = consumer._execute_game_action('declare_attack', {'object_ids': ids, 'target_seat': target_seat})
    if not (isinstance(declared, dict) and declared.get('success')):
        return refuse((declared or {}).get('error') or 'Não foi possível declarar o ataque.', 'illegal')
    tapping = [perm.id for perm in perms if not perm.has('vigilance') and not perm.tapped]
    if tapping:
        GameObject.objects.filter(game=game, id__in=tapping, zone='battlefield').update(is_tapped=True)
    # O bot atacado pode responder antes de bloquear (Bom e Hard): o atacante removido sai da conta
    removed = instant.answer_attack(game.id, target_seat, units, inner=True)
    units = [unit for unit in units if unit.id not in removed]
    defender_view = read_table(type(game).objects.get(id=game.id), me=target_seat)
    blockers = [unit_of(perm, overrides) for perm in defender_view.creatures(target_seat) if perm.can_block]
    brain = brain_for(target.level)
    dummy = bot_state(game.table_state)['seats'].get(str(target_seat), {}).get('dummy')     # TREINO: o boneco nao bloqueia
    assign = {} if dummy else legal(brain.choose_blocks(units, blockers, target.life, target.commander_damage), units, blockers)
    from . import triggers
    triggers.clash(game.id, units, assign, inner=True)
    instant.combat_trick(game.id, target_seat, units, assign, False, target.life, target.commander_damage, inner=True)
    mover = Actor(game.id, target.gp)
    adjusted = any(getattr(unit, 'adjusted', False) for unit in units + blockers)
    summary = settle(game.id, mover, seat, target_seat, units, assign, inner=True, adjusted=adjusted)
    return {'success': True, 'combat': summary['id']}
