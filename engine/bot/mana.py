"""BOT: a mana do bot. Tudo vem do motor do Auto-Pay (engine/assist): as fontes sao as que ele
reconhece no campo, o custo e lido por ele e o plano de pagamento e o dele.

Para decidir, o bot pergunta "da para pagar esta carta com o que tenho?" (Wallet.payable).
Para pagar de verdade, usa as acoes da mesa `autopay_preview` e `autopay_confirm`, as mesmas
da tela do jogador: o servidor recalcula, confere e aplica tudo de uma vez.

O que o Auto-Pay deixa para o jogador ativar a mao (terreno de filtro, "{1}, {T}: uma mana de
qualquer cor", cor ou tipo escolhido ao entrar) o bot ativa sozinho ANTES de pagar: vira
o terreno (e a fonte que paga a ativacao), poe a mana na reserva dele e so entao chama o
Auto-Pay, que gasta a reserva. Isso so entra na conta quando o plano normal nao paga a carta.
"""
import re
import uuid
from dataclasses import dataclass, replace

from engine.assist import costs as C
from engine.assist import sources as SRC
from engine.assist import table as T
from engine.assist.plan import build_preview

PLAN_NODES = 1200      # busca do plano ao decidir (ao pagar vale o limite normal do Auto-Pay)
EXTRA_TRIES = 18       # quantos planos com mana "preparada" o bot testa por carta
EXTRA_DEPTH = 2        # quantas ativacoes preparadas por carta


@dataclass(frozen=True)
class Extra:
    """Uma habilidade de mana que so o bot ativa (ver cards.ExtraMana), numa permanente desvirada dele."""
    id: str
    name: str
    cost: str            # '' | '{1}' | '{W/B}'
    outputs: tuple       # combinacoes de mana que pode gerar
    counted: bool        # a mesma carta tambem e fonte para o Auto-Pay (nao soma duas vezes)
    only: str = ''       # tipo de criatura: esta mana so paga magica de criatura desse tipo (Cavern of Souls)


def _option_colors(options):
    return {color for option in options for color in option.mana if color in C.COLORS}


def chosen_colors(game, seat):
    """{id da permanente: cor} que o bot escolheu quando ela entrou."""
    from .view import bot_state
    mine = (bot_state(game.table_state).get('seats') or {}).get(str(seat)) or {}
    return dict(mine.get('chosen') or {})


def extra_sources(game, game_player, found):
    """As Extra do assento agora (so terrenos e artefatos que nao sao criatura, desvirados)."""
    from game.models import GameObject
    from .view import info_of
    if found['blockers']:
        return []
    known = {source.id: source for source in found['sources']}
    extras = []
    chosen = None
    for obj in GameObject.objects.filter(game=game, controller=game_player, zone='battlefield',
                                         is_tapped=False).select_related('card').order_by('id'):
        if obj.is_face_down:
            continue
        info = info_of(obj, obj.card)
        if not info.extra_mana or info.is_creature:
            continue
        source = known.get(str(obj.id))
        if source is not None and source.blocked:
            continue
        for ability in info.extra_mana:
            if ability.kind in ('opponents', 'mine'):
                continue          # Exotic Orchard e Reflecting Pool: o Auto-Pay ja le e paga com elas
            if source is not None and not source.auto and ability.kind != 'chosen':
                continue          # so a cor escolhida: o Auto-Pay a deixa de fora por nao saber a cor, e o bot anotou qual e
            if ability.kind == 'fixed':
                outputs = ability.outputs
            elif ability.kind == 'any':
                outputs = tuple((color,) for color in C.COLORS)
            elif ability.kind == 'identity':
                outputs = tuple((color,) for color in C.COLORS if color in found['identity'])
            elif ability.kind == 'chosen':
                if chosen is None:
                    chosen = chosen_colors(game, game_player.seat_position)
                color = chosen.get(str(obj.id))
                outputs = ((color,),) if color in C.COLORS else ()
            elif ability.kind == 'tribe':
                if chosen is None:
                    chosen = chosen_colors(game, game_player.seat_position)
                tribe = chosen.get(str(obj.id)) or ''
                if tribe and tribe not in C.COLORS:
                    extras.append(Extra(str(obj.id), info.name, ability.cost, tuple((color,) for color in C.COLORS),
                                        source is not None and source.auto, only=tribe))
                continue
            else:
                outputs = ()
            if outputs:
                extras.append(Extra(str(obj.id), info.name, ability.cost, tuple(outputs), source is not None and source.auto))
    return extras


def spell_is_tribe(spell, tribe):
    """A face da frente e uma magica de criatura do tipo `tribe`? (changeling fica de fora: so a linha de tipo conta)"""
    faces = spell.get('faces') or []
    head, _, tail = (faces[0].type_line if faces else '').partition('—')
    return 'Creature' in head.split() and tribe in tail.split()


def spell_colors(spell):
    """Cores que aparecem no custo da face da frente."""
    faces = spell.get('faces') or []
    text = faces[0].mana_cost if faces else ''
    return set(re.findall(r'[WUBRG]', text or ''))


# O texto da propria carta pode baixar o custo dela
CHEAPER = re.compile(r'^(?:This spell costs \{[^}]+\} less to cast|Affinity for |Undaunted)', re.M)


class Wallet:
    """As fontes de mana de um assento agora, lidas uma vez."""

    def __init__(self, game, game_player, found=None, used=frozenset(), extras=None):
        self.game = game
        self.gp = game_player
        self.found = found if found is not None else T.gather(game, game_player, None)
        self.used = frozenset(used)
        self._extras = extras
        self._once = None

    def spend(self, ids):
        rest = Wallet(self.game, self.gp, self.found, self.used | frozenset(ids), self._extras)
        rest._once = self._once
        return rest

    @property
    def once(self):
        """Fichas e artefatos que so existem para virar mana (Treasure, Gold, Lotus Petal), desvirados e livres. Uma vez cada."""
        if self._once is None:
            self._once = []
            if self.found.get('unrecognized'):           # a conta comum, que so vira, deixa estas de fora e anota o nome
                known = {source.id for source in self.found['sources'] if source.options}
                for source in T.gather(self.game, self.gp, None, steps=True)['sources']:
                    options = [option for option in source.options if option.after == 'sacrifice' and not option.explicit and not option.cost]
                    if source.id not in known and source.auto and not source.tapped and not source.blocked and options:
                        self._once.append(replace(source, options=options))
        return [source for source in self._once if source.id not in self.used]

    @property
    def extras(self):
        if self._extras is None:
            self._extras = extra_sources(self.game, self.gp, self.found)
        return [extra for extra in self._extras if extra.id not in self.used]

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
        best = {}
        for extra in self.extras:
            gain = max(len(output) for output in extra.outputs) - (1 if extra.cost else 0) - (1 if extra.counted else 0)
            best[extra.id] = max(best.get(extra.id, 0), gain)
        return total + sum(best.values()) + sum(max(len(option.mana) for option in source.options) for source in self.once)

    def preview_spell(self, spell, pool=None, used=None, x=0, extras=None, once=False):
        found = self.found
        sources = self.sources() if used is None else [
            replace(source, tapped=True) if source.id in used else source for source in found['sources']]
        if once:
            mine = [source for source in self.once if source.id not in (used or ())]
            ids = {source.id for source in mine}
            sources = [source for source in sources if source.id not in ids] + mine
        return build_preview(spell, {'x': int(x or 0), 'extras': dict(extras or {})}, found['pool'] if pool is None else pool, sources, rules=found['rules'],
                             life=found['life'], identity=found['identity'], blockers=found['blockers'],
                             no_life=found['no_life'], node_limit=PLAN_NODES, steps=once)

    def payable(self, obj, keep_life=1, x=0, extras=None):
        """Plano de pagamento da carta (da mao ou da zona de comando), ou None se nao da para pagar.

        Quando o plano normal nao paga e ha mana que so o bot ativa, o plano volta com `bot_prep`:
        as ativacoes a fazer antes de chamar o Auto-Pay. x: o valor escolhido para o X do custo.
        """
        spell = T.spell_of(obj, self.gp)
        if spell is None:
            return None
        if obj.card_id and CHEAPER.search(obj.card.oracle_text or '') and obj.zone in T.CAST_ZONES:
            # o que ha na mesa baixa o custo: so a leitura completa sabe quanto
            spell = T.gather(self.game, self.gp, obj)['spell'] or spell
        preview = self._good(self.preview_spell(spell, x=x, extras=extras), keep_life)
        if preview is None and self.extras and not x and not extras:
            preview = self.with_extras(spell, keep_life)
        if preview is None and self.once:          # so com o que se sacrifica: o Auto-Pay da mesa tambem so usa quando o resto nao paga
            preview = self._good(self.preview_spell(spell, x=x, extras=extras, once=True), keep_life)
        return preview

    # ---- mana preparada pelo bot
    def _payers(self, extra, used, need):
        """Jeitos de pagar a ativacao: [()] se e so virar; senao ate duas fontes de uma mana so."""
        if not extra.cost:
            return [()]
        wanted = None if extra.cost == '{1}' else set(re.findall(r'[WUBRG]', extra.cost))
        seen, found = set(), []
        for source in self.found['sources']:
            if source.tapped or source.blocked or not source.auto or source.id in used or source.id == extra.id:
                continue
            if any(len(option.mana) != 1 for option in source.options):
                continue        # fonte de duas manas: a sobra complicaria a conta
            clean = [option for option in source.options if not option.life_loss and not option.spend
                     and (wanted is None or option.mana[0] in wanted)]
            if not clean:
                continue
            colors = _option_colors(source.options)
            key = tuple(sorted(colors)) or ('C',)
            if key in seen:
                continue
            seen.add(key)
            found.append((len(colors & need), len(colors), source.id))
        found.sort()
        return [(source_id,) for _, _, source_id in found[:2]]

    def _outputs(self, extra, need):
        ranked = sorted(extra.outputs, key=lambda output: (-len(set(output) & need), -len(output)))
        if need:
            useful = [output for output in ranked if set(output) & need]
            ranked = useful or ranked[:1]
        return ranked[:2]

    def with_extras(self, spell, keep_life):
        need = spell_colors(spell)
        extras = self.extras
        budget = EXTRA_TRIES
        frontier = [(dict(self.found['pool']), self.used, ())]
        for _ in range(EXTRA_DEPTH):
            following = []
            for pool, used, steps in frontier:
                for extra in extras:
                    if extra.id in used:
                        continue
                    if extra.only and not spell_is_tribe(spell, extra.only):
                        continue
                    for payers in self._payers(extra, used, need):
                        for output in self._outputs(extra, need):
                            if budget <= 0:
                                return None
                            budget -= 1
                            pool_now = dict(pool)
                            for mana in output:
                                pool_now[mana] = pool_now.get(mana, 0) + 1
                            used_now = used | {extra.id} | set(payers)
                            steps_now = steps + ({'id': extra.id, 'name': extra.name, 'payers': list(payers),
                                                  'mana': list(output)},)
                            preview = self._good(self.preview_spell(spell, pool_now, used_now), keep_life)
                            if preview is not None:
                                preview = dict(preview)
                                preview['bot_prep'] = list(steps_now)
                                return preview
                            following.append((pool_now, used_now, steps_now))
            frontier = following[:6]
        return None

    def payable_cost(self, cost_text, name='Habilidade', type_line='Artifact', keep_life=1, once=False):
        """Plano para um custo de mana solto (equipar). once: vale gastar Tesouro nisto (habilidade e equipar: nao vale)."""
        faces = C.spell_faces(name, cost_text, type_line)
        spell = {'object_id': '', 'name': name, 'image': '', 'faces': faces, 'colors': [[]], 'notes': [[]], 'tax': 0}
        preview = self._good(self.preview_spell(spell), keep_life)
        if preview is None and once and self.once:
            preview = self._good(self.preview_spell(spell, once=True), keep_life)
        return preview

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
    taps = [tap['id'] for tap in preview['plan']['taps']]
    for step in preview.get('bot_prep') or ():
        taps.append(step['id'])
        taps.extend(step['payers'])
    return tuple(taps)


def add_to_pool(game_id, seat, mana):
    """Poe mana na reserva do assento (a mana que o bot gerou a mao)."""
    from realtime.consumers import update_table
    seat_key = str(seat)

    def change_pool(table):
        everyone = dict(table.get('mana') or {})
        mine = dict(everyone.get(seat_key) or {})
        for symbol in mana:
            mine[symbol] = int(mine.get(symbol) or 0) + 1
        everyone[seat_key] = mine
        table['mana'] = everyone
    update_table(game_id, change_pool)


def empty_pool(game_id, seat):
    """A reserva do bot esvazia no fim do turno dele (mana preparada que sobrou se perde)."""
    from realtime.consumers import update_table
    seat_key = str(seat)

    def change_pool(table):
        everyone = dict(table.get('mana') or {})
        mine = everyone.get(seat_key)
        if isinstance(mine, dict) and any(mine.values()):
            everyone[seat_key] = {symbol: 0 for symbol in mine}
            table['mana'] = everyone
            return True
        return False
    return update_table(game_id, change_pool)


def prepare(actor, steps, inner=False):
    """Ativa as habilidades de mana que so o bot usa: vira as cartas e poe a mana na reserva dele."""
    names = []
    for step in steps or ():
        actor.ok('bot_tap', {'object_ids': [step['id']] + list(step['payers']), 'tapped': True}, inner=inner)
        add_to_pool(actor.game_id, actor.seat, step['mana'])
        names.append(step['name'])
    return names


def colors_spent(plan):
    """Quantas cores diferentes de mana este pagamento gastou (Converge)."""
    return len({symbol for tap in plan['taps'] for symbol in str(tap.get('mana') or '') if symbol in 'WUBRG'})


def cast(actor, object_id, keep_life=1, prep=None, x=0, inner=False, extras=None):
    """Paga e joga a carta pelas acoes do Auto-Pay. Devolve o resumo do pagamento ou None se nao deu.

    prep: ativacoes do plano (`bot_prep`) a fazer antes; a mana delas vai para a reserva e o Auto-Pay a gasta.
    x: o valor do X do custo. extras: custo alternativo escolhido ({'flashback': 1}). inner: dentro de uma acao que ja esta em curso (resposta a um ataque).
    """
    act = actor.inner if inner else actor.act
    prepared = prepare(actor, prep, inner)
    asked = {'object_id': str(object_id)}
    if x:
        asked['x'] = int(x)
    if extras:
        asked['extras'] = dict(extras)
    result = act('autopay_preview', asked)
    if not (isinstance(result, dict) and result.get('success')):
        return None
    preview = result['preview']
    plan = preview.get('plan')
    if preview.get('manual') or not plan or not plan['payable'] or plan['lethal'] or preview.get('invalid_sources'):
        return None
    if plan['life_loss'] and plan['life_after'] < keep_life:
        return None
    done = act('autopay_confirm', {
        'object_id': str(object_id), 'rev': preview['rev'], 'sig': preview['sig'],
        'key': 'bot-' + uuid.uuid4().hex[:20], **preview['request'],
    })
    if not (isinstance(done, dict) and done.get('success')):
        return None
    return {'cost': plan['mana_used'], 'taps': prepared + [tap['name'] for tap in plan['taps']], 'colors': colors_spent(plan), 'face': preview['face']}


def pay_cost(actor, game, cost_text, name, keep_life=1, exclude=(), inner=False, once=False):
    """Paga um custo de mana solto (equipar, ativar) virando as fontes do plano. True se pagou.

    exclude: fontes que nao podem entrar no plano (a permanente que vai virar como parte do custo)."""
    from realtime.consumers import update_table
    wallet = Wallet(game, actor.gp, used=frozenset(str(item) for item in exclude))
    preview = wallet.payable_cost(cost_text, name, keep_life=keep_life, once=once)
    if preview is None:
        return False
    plan = preview['plan']
    ids = [tap['id'] for tap in plan['taps'] if tap.get('after') != 'sacrifice']
    if ids:
        actor.ok('bot_tap', {'object_ids': ids, 'tapped': True}, inner=inner)
    for tap in plan['taps']:
        if tap.get('after') == 'sacrifice':
            from . import triggers
            triggers.sacrificed(game.id, tap['id'])
            actor.ok('move_card', {'object_id': tap['id'], 'zone': 'graveyard'}, inner=inner)
    if plan['life_loss']:
        actor.ok('change_life', {'target_seat': actor.seat, 'delta': -plan['life_loss']}, inner=inner)
    pool_after = plan['pool_after']
    seat_key = str(actor.seat)

    def change_pool(table):
        everyone = dict(table.get('mana') or {})
        everyone[seat_key] = pool_after
        table['mana'] = everyone
    update_table(game.id, change_pool)
    return True
