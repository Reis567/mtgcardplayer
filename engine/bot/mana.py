"""BOT: a mana do bot. Tudo vem do motor do Auto-Pay (engine/assist): as fontes sao as que ele
reconhece no campo, o custo e lido por ele e o plano de pagamento e o dele.

Para decidir, o bot pergunta "da para pagar esta carta com o que tenho?" (Wallet.payable).
Para pagar de verdade, usa as acoes da mesa `autopay_preview` e `autopay_confirm`, as mesmas
da tela do jogador: o servidor recalcula, confere e aplica tudo de uma vez.
"""
import uuid
from dataclasses import replace

from engine.assist import costs as C
from engine.assist import table as T
from engine.assist.plan import build_preview

PLAN_NODES = 1200      # busca do plano ao decidir (ao pagar vale o limite normal do Auto-Pay)


class Wallet:
    """As fontes de mana de um assento agora, lidas uma vez."""

    def __init__(self, game, game_player, found=None, used=frozenset()):
        self.game = game
        self.gp = game_player
        self.found = found if found is not None else T.gather(game, game_player, None)
        self.used = frozenset(used)

    def spend(self, ids):
        return Wallet(self.game, self.gp, self.found, self.used | frozenset(ids))

    def sources(self):
        if not self.used:
            return self.found['sources']
        return [replace(source, tapped=True) if source.id in self.used else source for source in self.found['sources']]

    @property
    def capacity(self):
        """Quanta mana da para gerar agora (reserva + a maior opcao de cada fonte livre e segura)."""
        total = sum(self.found['pool'].values())
        for source in self.found['sources']:
            if source.tapped or source.blocked or not source.auto or source.id in self.used or not source.options:
                continue
            total += max(len(option.mana) for option in source.options)
        return total

    def preview_spell(self, spell):
        found = self.found
        return build_preview(spell, {}, found['pool'], self.sources(), rules=found['rules'], life=found['life'],
                             identity=found['identity'], blockers=found['blockers'], no_life=found['no_life'],
                             node_limit=PLAN_NODES)

    def payable(self, obj, keep_life=1):
        """Plano de pagamento da carta (da mao ou da zona de comando), ou None se nao da para pagar."""
        spell = T.spell_of(obj, self.gp)
        if spell is None:
            return None
        return self._good(self.preview_spell(spell), keep_life)

    def payable_cost(self, cost_text, name='Habilidade', type_line='Artifact', keep_life=1):
        """Plano para um custo de mana solto (equipar)."""
        faces = C.spell_faces(name, cost_text, type_line)
        spell = {'object_id': '', 'name': name, 'image': '', 'faces': faces, 'colors': [[]], 'notes': [[]], 'tax': 0}
        return self._good(self.preview_spell(spell), keep_life)

    def _good(self, preview, keep_life):
        plan = preview.get('plan')
        if preview.get('manual') or not plan or not plan['payable'] or plan['lethal']:
            return None
        if plan['life_loss'] and self.found['life'] - plan['life_loss'] < keep_life:
            return None
        return preview


def plan_cost(preview):
    plan = preview['plan']
    return sum(len(tap['mana']) for tap in plan['taps']) + sum(plan['pool_used'].values())


def plan_taps(preview):
    return tuple(tap['id'] for tap in preview['plan']['taps'])


def cast(actor, object_id, keep_life=1):
    """Paga e joga a carta pelas acoes do Auto-Pay. Devolve o resumo do pagamento ou None se nao deu."""
    result = actor.act('autopay_preview', {'object_id': str(object_id)})
    if not (isinstance(result, dict) and result.get('success')):
        return None
    preview = result['preview']
    plan = preview.get('plan')
    if preview.get('manual') or not plan or not plan['payable'] or plan['lethal'] or preview.get('invalid_sources'):
        return None
    if plan['life_loss'] and plan['life_after'] < keep_life:
        return None
    done = actor.act('autopay_confirm', {
        'object_id': str(object_id), 'rev': preview['rev'], 'sig': preview['sig'],
        'key': 'bot-' + uuid.uuid4().hex[:20], **preview['request'],
    })
    if not (isinstance(done, dict) and done.get('success')):
        return None
    return {'cost': plan['mana_used'], 'taps': [tap['name'] for tap in plan['taps']], 'face': preview['face']}


def pay_cost(actor, game, cost_text, name, keep_life=1):
    """Paga um custo de mana solto (equipar) virando as fontes do plano. True se pagou."""
    from realtime.consumers import update_table
    wallet = Wallet(game, actor.gp)
    preview = wallet.payable_cost(cost_text, name, keep_life=keep_life)
    if preview is None:
        return False
    plan = preview['plan']
    ids = [tap['id'] for tap in plan['taps']]
    if ids:
        actor.ok('bot_tap', {'object_ids': ids, 'tapped': True})
    if plan['life_loss']:
        actor.ok('change_life', {'target_seat': actor.seat, 'delta': -plan['life_loss']})
    pool_after = plan['pool_after']
    seat_key = str(actor.seat)

    def change_pool(table):
        everyone = dict(table.get('mana') or {})
        everyone[seat_key] = pool_after
        table['mana'] = everyone
    update_table(game.id, change_pool)
    return True
