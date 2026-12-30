"""FACIL: as jogadas de toda hora com menos toques.

    mana_virar {n, cores}   vira os terrenos que pagam `n` de mana, com as cores pedidas dentro desse total. O motor e o do
                            Auto-Pay (engine/assist): deixa em pe o que mais faz falta para o resto da mao.
    state                   {'facil': {'terrenos': {assento: quantos jogou da mao neste turno}}}, para o aviso ao passar o turno
"""
from collections import Counter

ACTIONS = ('mana_virar',)
UNDO = {'mana_virar': 'virar terrenos'}
MOST = 20
WORDS = {'W': 'branca', 'U': 'azul', 'B': 'preta', 'R': 'vermelha', 'G': 'verde', 'C': 'incolor'}


def state(game):
    from game.models import GameAction
    rows = GameAction.objects.filter(game=game, turn_number=game.turn_number, action_type='zone_change',
                                     display_text__contains=' jogou o terreno ').exclude(player=None)
    return {'facil': {'terrenos': dict(Counter(rows.values_list('player__seat_position', flat=True)))}}


def _no(text):
    return {'success': False, 'error': text}


def handle(consumer, action, data, game, gp):
    from django.db import transaction
    from engine.assist.costs import COLORS, Face
    from engine.assist.plan import build_preview, clean_pool, pool_text
    from engine.assist.table import gather
    from game.models import GameAction
    from .consumers import AutopayAbort, _as_dict, autopay_apply_taps, to_int, update_table
    data = data if isinstance(data, dict) else {}
    amount = to_int(data.get('n'), 0, 0, MOST)
    raw = data.get('cores') if isinstance(data.get('cores'), str) else ''
    colors = [one for one in raw[:MOST] if one in COLORS]
    amount = max(amount, len(colors))
    if not amount:
        return _no('Escolha quanta mana você precisa.')
    cost = ''.join('{%s}' % one for one in colors) + ('{%d}' % (amount - len(colors)) if amount > len(colors) else '')
    spell = {'object_id': '', 'name': 'Pagamento', 'image': '', 'faces': [Face(0, 'Pagamento', cost, 'Ability')],
             'colors': [()], 'notes': [[]], 'tax': 0}
    found = gather(game, gp)
    sources = [one for one in found['sources'] if one.kind == 'land' and one.zone == 'battlefield']
    preview = build_preview(spell, {}, {}, sources, life=found['life'], identity=found['identity'],
                            blockers=found['blockers'], no_life=found['no_life'], needs=found['needs'])
    plan = preview.get('plan')
    if preview.get('manual'):
        return _no('Uma carta na mesa muda a mana dos terrenos. Vire à mão desta vez.')
    if not plan or not plan['payable'] or plan['lethal']:
        asked = '%d de mana' % amount + (' com %s' % ' e '.join(dict.fromkeys(WORDS[one] for one in colors)) if colors else '')
        return _no('Seus terrenos em pé não fazem %s.' % asked)

    def step(name, payload):
        result = consumer._execute_game_action(name, payload)
        if not (isinstance(result, dict) and result.get('success')):
            raise AutopayAbort(name)
        return result

    seat, left = str(gp.seat_position), clean_pool(plan['pool_after'])
    try:
        with transaction.atomic():
            autopay_apply_taps(step, plan, gp.seat_position)
            if any(left.values()):      # terreno que faz duas: a que sobrou fica na reserva
                def keep(table):
                    everyone = dict(_as_dict(table.get('mana')))
                    now = clean_pool(everyone.get(seat))
                    everyone[seat] = {kind: now[kind] + left[kind] for kind in now}
                    table['mana'] = everyone
                update_table(game.id, keep)
            names = Counter(tap['name'] for tap in plan['taps'])
            listed = ', '.join(name if many == 1 else '%d %s' % (many, name) for name, many in names.items())
            text = f"{gp.player.nickname} virou {listed} para pagar {amount}"
            if any(left.values()):
                text += f" (sobrou {pool_text(left)} na reserva)"
            GameAction.objects.create(game=game, action_type='manual', player=gp, data={'mana_virar': amount}, display_text=text[:250],
                                      turn_number=game.turn_number, phase=game.current_phase)
    except AutopayAbort:
        return _no('Não deu para virar os terrenos. Nada mudou.')
    return {'success': True, 'virou': listed, 'n': amount}
