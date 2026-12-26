"""Monta a lista pronta a partir do plano (cards.deckplan) e explica cada escolha.

Em ordem: cartas travadas pelo jogador; as mais jogadas no plano, guardando vaga para as funcoes; o que
falta de cada funcao; revisao (carta sem apoio sai, formas de vencer entram, combo indesejado se desfaz,
orcamento total); terrenos especiais e basicos pela chance de ter a cor na hora.

O que o jogador travou nunca sai, nem para respeitar orcamento, nivel ou o que ele mandou evitar: a
revisao so avisa.
"""
from django.db.models import Count

from . import deckfit, deckmana, deckplan, played
from . import synergy as S
from .models import Card

SURE_USE = 0.75         # a carta que faz o deck ser aquele deck nao sai por equilibrio
SURE_SCORE = 0.6        # carta que quase todo deck do plano joga nao sai por falta de apoio
WIN_FLOOR = 6            # menos que isso e a lista monta a mesa, mas nao fecha a partida
MAX_SWAPS = 24
# Terrenos que so dao incolor e terrenos que sempre entram virados, por numero de cores (escolha do app)
COLORLESS_MAX = {0: 99, 1: 7, 2: 4, 3: 3, 4: 2, 5: 2}
TAPPED_MAX = {0: 4, 1: 2, 2: 4, 3: 5, 4: 5, 5: 5}
ROLE_WORD = {'ramp': 'rampa', 'draw': 'compra', 'removal': 'remoção', 'wipe': 'limpeza de mesa', 'protection': 'proteção'}


def build(plan, keep=(), fresh=(), part=''):
    """`keep`: [(id, quantidade)] que ficam. `fresh`: ids que o jogador quer ver trocados (so voltam se nao
    houver outra). `part`: a parte que esta sendo refeita ('draw', 'land'...), ou ''."""
    return Builder(plan, keep, fresh, part).run()


class Builder:
    def __init__(self, plan, keep=(), fresh=(), part=''):
        self.plan = plan
        self.fit = plan.index.get('fit') or {}
        self.keep = {int(card_id): max(int(amount), 1) for card_id, amount in keep}
        self.fresh = set(fresh)
        self.part = part
        self.items = []
        self.lands = []
        self.barred = set()
        self.picked = {}
        self.curve, self.kinds = {}, {}
        self.roles = {role: 0 for role in S.ROLE_ORDER}
        self.gc = self.fast = 0
        self.notes = []
        self.by_id = None

    # ---------------------------------------------------------- contagem
    def _count(self, item, sign):
        record = item['record']
        slot, kind = min(record[S.R_CMC], 7), deckplan._kind_bit(record)
        self.curve[slot] = self.curve.get(slot, 0) + sign
        self.kinds[kind] = self.kinds.get(kind, 0) + sign
        for role in self.roles_of(item):
            self.roles[role] += sign
        self._count_gc(record, sign)

    def _count_gc(self, record, sign):
        if record[S.R_FLAGS] & S.F_GAME_CHANGER:
            self.gc += sign
            if played.front(record[S.R_NAME]).lower() in deckfit.FAST_MANA:
                self.fast += sign

    def roles_of(self, item):
        return self.plan.roles_of(item['record'], item.get('tag') or '')

    def score(self, item):
        return self.plan.rank_of(item['record'], item['use']) + (0.12 * min(item['strength'], 1.2) if self.plan.source != 'usage' else 0)

    def gc_fits(self, record):
        level = self.plan.level
        if not level or not record[S.R_FLAGS] & S.F_GAME_CHANGER:
            return True
        if self.gc >= level['gc']:
            return False
        return self.fast < level['fast'] or played.front(record[S.R_NAME]).lower() not in deckfit.FAST_MANA

    # ------------------------------------------------------------- apoio
    def support(self):
        """(quantas cartas de cada tipo a lista tem, quantas criaturas de cada tribo, quantas de todas)."""
        kinds = {kind: 0 for kind in deckfit.KINDS}
        tribes, wild = {}, 0
        for item in self.items:
            record = item['record']
            gives = self.fit.get(record[S.R_ID], deckplan.NOTHING)[1]
            for kind, bit in deckfit.BIT.items():
                if gives & bit:
                    kinds[kind] += 1
            if record[S.R_FLAGS] & S.F_CHANGELING:
                wild += 1
            elif record[S.R_FLAGS] & S.F_CREATURE:
                for tribe in record[S.R_TYPES]:
                    tribes[tribe] = tribes.get(tribe, 0) + 1
        return kinds, tribes, wild

    def lacking(self, record, support):
        """O que a carta pede e a lista quase nao tem: [texto]. Vazio quando algum dos pedidos e atendido."""
        kinds, tribes, wild = support
        asked = deckfit.names(self.fit.get(record[S.R_ID], deckplan.NOTHING)[0], deckfit.BIT)
        # Remocao que cita um tipo ("vira um Alce") nao pede a tribo
        named = [] if record[S.R_FLAGS] & S.F_LAND or record[S.R_ROLES] & (S.ROLE_REMOVAL | S.ROLE_WIPE) else list(record[S.R_MENTIONS])
        if not asked and not named:
            return []
        if any(kinds[kind] >= deckfit.ENOUGH[kind] for kind in asked):
            return []
        if any(tribes.get(tribe, 0) + wild >= deckfit.ENOUGH_TRIBE for tribe in named):
            return []
        from .commanders import tribe_names
        return ['%d de %s' % (kinds[kind], deckfit.KIND_LABELS[kind]) for kind in asked] + \
               ['%d %s' % (tribes.get(tribe, 0) + wild, tribe_names(tribe)[1]) for tribe in named[:3]]

    # ------------------------------------------------------------ entrar e sair
    def take(self, item, force=False, lock=False):
        record = item['record']
        if record[S.R_ID] in self.picked:
            return False
        if not lock:
            if record[S.R_ID] in self.barred or not self.gc_fits(record):
                return False
            if not force:
                slot, kind = min(record[S.R_CMC], 7), deckplan._kind_bit(record)
                if self.curve.get(slot, 0) >= self.curve_caps.get(slot, 99):
                    return False
                if record[S.R_CMC] >= deckplan.TOP_END and self.top_end() >= deckplan.TOP_END_MAX:
                    return False
                if kind in self.type_caps and self.kinds.get(kind, 0) >= self.type_caps[kind]:
                    return False
                if any(role in self.ceilings and self.roles[role] >= self.ceilings[role] for role in self.roles_of(item)):
                    return False
        self.picked[record[S.R_ID]] = item
        self.items.append(item)
        self._count(item, 1)
        return True

    def drop(self, item, bar=True):
        self.items.remove(item)
        del self.picked[item['record'][S.R_ID]]
        if bar:
            self.barred.add(item['record'][S.R_ID])
        self._count(item, -1)

    def top_end(self):
        return sum(1 for item in self.items if item['record'][S.R_CMC] >= deckplan.TOP_END)

    def owed(self, role):
        return max(self.floors.get(role, 0) - self.roles.get(role, 0), 0)

    def candidates(self, role='', local=True):
        """O que ainda pode entrar, na ordem: o que se joga no plano, depois o que serve pelas cores e pelo texto."""
        late = []
        for item in self.pool:
            if item['record'][S.R_ID] in self.picked or item['record'][S.R_ID] in self.barred:
                continue
            if role and (role not in self.roles_of(item) or item['use'] < deckplan.FLOOR_MIN_USE):
                continue
            if item['record'][S.R_ID] in self.fresh:
                late.append(item)
            else:
                yield item
        if local:
            plan = self.plan
            if role:
                found = deckplan.role_fill(plan, role, staples_only=deckplan.trusted(plan))
            else:
                found = S.ranked(plan.scorer, 'synergy')[:120] + S.goodstuff(plan.scorer)[:400] if plan.source != 'usage' \
                    else S.goodstuff(plan.scorer)[:400]
            for ranked in found:
                record = ranked[0]
                if record[S.R_ID] in self.picked or record[S.R_ID] in self.barred or record[S.R_FLAGS] & S.F_LAND:
                    continue
                item = deckplan._local_item(plan, ranked)
                if record[S.R_ID] in self.fresh:
                    late.append(item)
                else:
                    yield item
        yield from late

    def fill(self, limit=None, price=None):
        """Completa as vagas: primeiro a funcao que falta, depois o plano, sem carta orfa."""
        while len(self.items) < self.spell_total and (limit is None or limit > 0):
            support = self.support()
            role = max(S.ROLE_ORDER, key=self.owed)
            tries = [(role, False), ('', False)] if self.owed(role) else [('', False)]
            if self.part in ROLE_WORD and not self.owed(role):
                tries.insert(0, (self.part, False))
            for wanted, force in tries + [('', True)]:
                found = None
                for item in self.candidates(wanted):
                    value = item['record'][S.R_PRICE]
                    if price is not None and value is not None and value > price:
                        continue
                    if self.lacking(item['record'], support) or not force and self.adrift(item):
                        continue
                    if self.take(item, force=force or bool(wanted)):
                        found = item
                        break
                if found:
                    break
            else:
                return
            if limit is not None:
                limit -= 1

    # -------------------------------------------------------------- montagem
    def locked(self):
        """Registros das cartas travadas; carta fora do indice (banida, por exemplo) nao entra."""
        if not self.keep:
            return []
        records = {record[S.R_ID]: record for record in self.plan.index['cards'] if record[S.R_ID] in self.keep}
        missing = [card_id for card_id in self.keep if card_id not in records]
        if missing:
            # Outra impressao da mesma carta: acha pelo nome
            names = dict(Card.objects.filter(id__in=missing).values_list('id', 'name'))
            found = S.lookup(self.plan.index, names.values()) if names else {}
            for card_id, name in names.items():
                record = found.get(name.lower()) or found.get(name.split(' // ')[0].lower())
                if record:
                    records[card_id] = record
        rows = []
        for card_id, amount in self.keep.items():
            record = records.get(card_id)
            if record is None or record[S.R_MASK] & ~self.plan.mask:
                continue
            if played.front(record[S.R_NAME]).lower() in self.plan.skip:
                continue
            rows.append((record, amount if record[S.R_FLAGS] & S.F_BASIC else 1))
        return rows

    def run(self):
        plan = self.plan
        hits = {row[0][S.R_ID]: row for row in plan.pool()}
        locked_lands = []
        locked_spells = []
        for record, amount in self.locked():
            row = hits.get(record[S.R_ID])
            item = deckplan._item(plan, *row) if row else deckplan._item(plan, record)
            item.update(qty=amount, lock=True)
            (locked_lands if record[S.R_FLAGS] & S.F_LAND else locked_spells).append(item)
        lands_kept = sum(item['qty'] for item in locked_lands)

        self.land_total = plan.lands()
        if self.part and self.part != 'land':
            self.land_total = lands_kept              # refaz so magicas: os terrenos sao os que estao la
        elif self.part == 'land':
            self.land_total = plan.size - len(locked_spells)
        self.land_total = max(min(max(self.land_total, lands_kept), plan.size - len(locked_spells)), 0)
        self.spell_total = plan.size - self.land_total

        data = plan.data or {}
        self.curve_caps = deckplan._curve_caps(data, self.spell_total)
        self.type_caps = deckplan._type_caps(data)
        self.pool = [deckplan._item(plan, *row) for row in plan.pool() if not row[0][S.R_FLAGS] & S.F_LAND]
        self.floors = deckplan.role_floors(plan, self.pool, self.spell_total)
        self.ceilings = dict(deckplan.ROLE_CEILINGS)
        usual = deckplan.expected_roles(plan, self.pool, self.spell_total)
        if usual:
            self.ceilings['ramp'] = max(deckplan.RAMP_CEILING_MIN, min(int(round(usual['ramp'])) + deckplan.RAMP_OVER_USUAL, deckplan.RAMP_CEILING_MAX))

        for item in locked_spells:
            self.take(item, lock=True)
        if len(self.items) < self.spell_total:
            self.first_pass()
        self.review()
        self.lands = locked_lands
        self.pick_lands()
        self.explain()
        return self

    def first_pass(self):
        plan = self.plan
        if self.part:
            if self.part in ROLE_WORD and self.fresh:
                gone = sum(1 for item in self.pool if item['record'][S.R_ID] in self.fresh and self.part in self.roles_of(item))
                self.floors[self.part] = max(self.floors.get(self.part, 0), min(self.roles[self.part] + gone, 14))
            self.fill()
            return
        if plan.source in ('local', 'neighbors', 'tag'):
            picks = S.ranked(plan.scorer, 'synergy')
            room = deckplan.NEIGHBOR_CORE if plan.source == 'neighbors' else 10
            if plan.source == 'local':
                picks = [pick for pick in S.autobuild(plan.scorer, plan.entry.get('mana_cost') or '')]
                room = 99
            taken = 0
            for ranked in picks:
                if taken >= room or len(self.items) >= self.spell_total:
                    break
                if ranked[0][S.R_RANK] and not ranked[0][S.R_FLAGS] & S.F_LAND:
                    taken += self.take(deckplan._local_item(plan, ranked), force=plan.source == 'local')
        # As mais jogadas, guardando vaga para as funcoes que ainda faltam
        waiting = []
        for item in self.pool:
            free = self.spell_total - len(self.items)
            if free <= 0:
                break
            if item['record'][S.R_ID] in self.fresh:
                continue
            serves = item['use'] >= deckplan.FLOOR_MIN_USE and any(self.owed(role) for role in self.roles_of(item))
            if free <= sum(self.owed(role) for role in self.floors) and not serves and item['use'] < deckplan.SURE_USE:
                waiting.append(item)
            elif not self.take(item):
                waiting.append(item)
        # O que falta de cada funcao: as do plano, depois as mais jogadas do formato
        for role in S.ROLE_ORDER:
            for item in self.candidates(role):
                if not self.owed(role) or len(self.items) >= self.spell_total:
                    break
                self.take(item, force=True)
        for force in (False, True):
            for item in waiting:
                if len(self.items) >= self.spell_total:
                    break
                self.take(item, force=force)
        self.fill()

    # -------------------------------------------------------------- revisao
    def review(self):
        self.drop_orphans()
        self.ensure_wins()
        self.balance()
        self.ensure_top()
        self.break_combos()
        self.fit_total()

    def loose(self):
        """As que podem sair, da menos importante para a mais: nunca as travadas."""
        return sorted((item for item in self.items if not item.get('lock')), key=self.score)

    def adrift(self, item):
        """Carta boa em qualquer deck, mas que aqui nao faz nada: sem funcao, fora do plano, sem vencer, e que os
        decks do comandante nao jogam mais do que os outros."""
        return (self.plan.source == 'usage' and item['use'] is not None and item['strength'] < 0.15 and (item['gain'] or 0) < 0.15
                and not self.roles_of(item) and not self.wins(item['record']))

    def drop_orphans(self):
        if self.part:
            return
        for _ in range(MAX_SWAPS):
            support = self.support()
            orphan = next((item for item in self.loose() if self.score(item) < SURE_SCORE
                           and (self.adrift(item) or self.lacking(item['record'], support))), None)
            if orphan is None:
                return
            self.drop(orphan)
            self.fill(limit=1)

    def wins(self, record):
        return deckfit.names(self.fit.get(record[S.R_ID], deckplan.NOTHING)[3], deckfit.WIN_BIT)

    def ensure_wins(self):
        if self.part:
            return
        missing = WIN_FLOOR - sum(1 for item in self.items if self.wins(item['record']))
        if missing <= 0:
            return
        support = self.support()
        for item in self.candidates():
            if missing <= 0:
                break
            if item['use'] is not None and item['use'] < 0.05 or not self.wins(item['record']) or self.lacking(item['record'], support):
                continue
            # Sai a menos importante que nao faz falta em nenhuma funcao
            out = next((old for old in self.loose() if not self.wins(old['record'])
                        and all(self.roles[role] > self.floors.get(role, 0) for role in self.roles_of(old))), None)
            if out is None or not self.gc_fits(item['record']):
                continue
            self.drop(out, bar=False)
            self.take(item, force=True)
            missing -= 1

    def spare(self, item):
        """Pode sair sem deixar funcao abaixo do piso nem tirar uma das formas de vencer que o deck precisa."""
        if self.wins(item['record']) and sum(1 for other in self.items if self.wins(other['record'])) <= WIN_FLOOR:
            return False
        return all(self.roles[role] > self.floors.get(role, 0) for role in self.roles_of(item))

    def balance(self):
        """O mesmo deck em toda partida: tira o excesso de carta cara e garante jogada nos primeiros turnos."""
        if self.part:
            return
        for wrong, fits in (
            (lambda: self.top_end() > deckplan.TOP_END_MAX, lambda cost: cost >= deckplan.TOP_END),
            (lambda: sum(1 for item in self.items if item['record'][S.R_CMC] <= 2) < deckplan.EARLY_MIN, lambda cost: cost >= 4),
        ):
            for _ in range(MAX_SWAPS):
                if not wrong():
                    break
                out = next((item for item in self.loose() if fits(item['record'][S.R_CMC]) and self.score(item) < SURE_USE
                            and self.spare(item)), None)
                if out is None:
                    break
                roles, support = self.roles_of(out), self.support()
                new = next((item for role in roles + [''] for item in self.candidates(role)
                            if item['record'][S.R_CMC] <= (2 if fits(4) else 4) and not self.lacking(item['record'], support)
                            and (item['use'] or 0) >= 0.05 and self.gc_fits(item['record'])
                            and not any(role in self.ceilings and self.roles[role] >= self.ceilings[role] for role in self.roles_of(item))), None)
                if new is None:
                    break
                self.drop(out)
                self.take(new, force=True)

    def ensure_top(self):
        """Cartas de custo alto que decidem: criatura grande ou forma de vencer, das que os decks do comandante jogam."""
        if self.part or self.plan.fast_table():
            return
        for _ in range(MAX_SWAPS):
            if self.top_end() >= deckplan.TOP_END_MIN:
                return
            support = self.support()
            new = next((item for item in self.candidates() if item['record'][S.R_CMC] >= deckplan.TOP_END and (item['use'] or 0) >= 0.05
                        and (item['record'][S.R_FLAGS] & S.F_CREATURE or self.wins(item['record']))
                        and not self.lacking(item['record'], support) and self.gc_fits(item['record'])), None)
            out = next((item for item in self.loose() if item['record'][S.R_CMC] <= 4 and self.score(item) < SURE_USE
                        and not self.wins(item['record']) and self.spare(item)), None)
            if new is None or out is None:
                return
            self.drop(out)
            self.take(new, force=True)

    def break_combos(self):
        if 'combo' not in self.plan.avoid:
            return
        for _ in range(4):
            found = combos(self.plan, [item['record'][S.R_ID] for item in self.items], size=2)
            again = False
            for combo in found:
                pieces = [self.picked[card_id] for card_id in combo['ids'] if card_id in self.picked]
                loose = [item for item in pieces if not item.get('lock')]
                if len(pieces) < len(combo['ids']) or not loose:
                    continue
                self.drop(min(loose, key=self.score))
                again = True
            if not again:
                return
            self.fill()

    def cost(self):
        return sum(item['record'][S.R_PRICE] or 0 for item in self.items + self.lands if not item['record'][S.R_FLAGS] & S.F_BASIC)

    def fit_total(self):
        """Orcamento total: troca o mais caro por carta da mesma funcao que cabe, ate a conta fechar."""
        total = self.plan.total
        if not total:
            return
        room = total * 0.75     # o resto e para os terrenos
        for _ in range(80):
            cost = self.cost()
            if cost <= room:
                return
            loose = [item for item in self.items if not item.get('lock') and (item['record'][S.R_PRICE] or 0) > 0.5]
            if not loose:
                return
            out = max(loose, key=lambda item: item['record'][S.R_PRICE] / (0.15 + self.score(item)))
            limit = max(min(out['record'][S.R_PRICE] * 0.5, room / max(self.spell_total, 1)), 0.25)
            role = next(iter(self.roles_of(out)), '')
            self.drop(out)
            support = self.support()
            new = None
            for wanted, force in ([(role, False), (role, True)] if role else []) + [('', False)]:
                for item in self.candidates(wanted):
                    price = item['record'][S.R_PRICE]
                    if price is None or price > limit or self.lacking(item['record'], support):
                        continue
                    if self.take(item, force=force):
                        new = item
                        break
                if new:
                    break
            if not new:
                self.fill(limit=1, price=limit)

    # --------------------------------------------------------------- terrenos
    def pick_lands(self):
        plan = self.plan
        colors = plan.merged['identity']
        room = self.land_total - sum(item['qty'] for item in self.lands)
        if room <= 0:
            return
        types = (plan.data or {}).get('types') or {}
        wanted = types.get('nonbasic')
        if wanted is None:
            wanted = S.NONBASIC_LANDS.get(len(colors), 16)
        have = {item['record'][S.R_ID] for item in self.lands}
        special = sum(1 for item in self.lands if not item['record'][S.R_FLAGS] & S.F_BASIC)
        if not colors and 'Wastes' not in plan.index['basics']:
            wanted = self.land_total
        wanted = max(0, min(wanted - special, room - len(colors)))

        found = [deckplan._item(plan, *row) for row in plan.pool()
                 if row[0][S.R_FLAGS] & S.F_LAND and not row[0][S.R_FLAGS] & S.F_BASIC
                 and row[1] >= deckplan.LAND_MIN_USE and deckplan._land_fits(plan, row[0])]
        seen = {item['record'][S.R_ID] for item in found} | have
        spare = [deckplan._local_item(plan, ranked) for ranked in S.ranked(plan.scorer, 'land')[:80] if ranked[0][S.R_ID] not in seen]
        texts = {row['id']: row for row in Card.objects.filter(
            id__in=[item['record'][S.R_ID] for item in found + spare + self.lands]).values(
                'id', 'type_line', 'oracle_text', 'back_face_oracle_text')}

        def look(item):
            row = texts.get(item['record'][S.R_ID]) or {}
            item['src'] = deckmana.land_colors(row.get('type_line'), row.get('oracle_text'), colors, row.get('back_face_oracle_text'))
            item['tapped'] = deckmana.always_tapped(row.get('oracle_text'))

        for item in found + spare + self.lands:
            look(item)
        size = max(len(colors), 1)
        fast = bool(plan.level and plan.level['id'] >= 4)

        def worth(item):
            value = plan.rank_of(item['record'], item['use'])
            value += 0.3 * len(item['src']) / size if size > 1 else 0
            return value - (0.25 if fast else 0.12) * item['tapped']

        found.sort(key=lambda item: -worth(item))
        limits = {'plain': COLORLESS_MAX[len(colors)], 'tapped': 1 if fast else TAPPED_MAX[len(colors)]}
        used = {'plain': sum(1 for item in self.lands if not item['src']), 'tapped': sum(1 for item in self.lands if item['tapped'])}
        budget = plan.total - self.cost() if plan.total else None
        chosen = []
        for item in [item for item in found + spare if item['record'][S.R_ID] not in self.fresh] + \
                [item for item in found if item['record'][S.R_ID] in self.fresh]:
            if len(chosen) >= wanted:
                break
            price = item['record'][S.R_PRICE] or 0
            if item['record'][S.R_ID] in have or not self.gc_fits(item['record']):
                continue
            if budget is not None and price > max(budget / max(wanted - len(chosen), 1), 0.1) * 1.5:
                continue
            if not item['src'] and used['plain'] >= limits['plain'] or item['tapped'] and used['tapped'] >= limits['tapped']:
                continue
            if len(colors) > 1 and item['use'] is None and len(item['src']) < 2:
                continue
            used['plain'] += not item['src']
            used['tapped'] += item['tapped']
            if budget is not None:
                budget -= price
            self._count_gc(item['record'], 1)
            have.add(item['record'][S.R_ID])
            chosen.append(item)
        self.lands = self.lands + chosen
        self.lands += self.basics(room - len(chosen))

    def spell_rows(self):
        plan = self.plan
        rows = list(Card.objects.filter(id__in=list(self.picked)).values_list('mana_cost', 'cmc'))
        needs = [(cost, cmc or 0, 1.0) for cost, cmc in rows]
        for entry in (plan.entry, plan.partner):
            if entry:
                needs.append((entry.get('mana_cost') or '', entry.get('cmc') or 0, 4.0))   # o comandante tem de sair
        return needs

    def basics(self, amount):
        plan = self.plan
        colors = plan.merged['identity']
        if amount <= 0:
            return []
        if not colors:
            counts = {'': amount}
        else:
            rows = self.spell_rows()
            wants = {}
            for cost, _, weight in rows:
                for color, many in deckmana.loose_pips(cost).items():
                    wants[color] = wants.get(color, 0) + many * weight
            sources = {color: sum(item['qty'] for item in self.lands if color in item.get('src', '')) for color in colors}
            counts = deckmana.split(deckmana.spell_needs(rows), colors, self.land_total, sources, amount, wants)
        locked = {item['record'][S.R_NAME]: item for item in self.lands if item['record'][S.R_FLAGS] & S.F_BASIC}
        items = []
        for color, many in counts.items():
            name = S.BASIC_BY_COLOR[color] if color else 'Wastes'
            record = plan.index['basics'].get(name)
            if not record or not many:
                continue
            if name in locked:
                locked[name]['qty'] += many
                continue
            items.append({'record': record, 'strength': 0.0, 'why': [], 'qty': many, 'use': None, 'gain': None, 'decks': 0,
                          'tag': 'basic', 'extra': [], 'src': color, 'tapped': False})
        return items

    # ------------------------------------------------------------- explicacao
    def explain(self):
        """Uma frase por carta: por que ela entrou."""
        plan = self.plan
        support = self.support()
        label = plan.plan_name()
        for item in self.items:
            record = item['record']
            parts = []
            if item.get('lock'):
                parts.append('Você mandou ficar.')
            known = record[S.R_ID] in plan.lift
            use, before = plan.lift.get(record[S.R_ID], (None, None))
            if item['use'] is not None and item['decks']:
                percent = played.percent(item['use'])
                if label and known and before is None:
                    parts.append('Do plano %s: em %d%% desses decks, e fora das mais usadas nos outros.' % (label, percent))
                elif label and known and use - before >= 0.08:
                    parts.append('Do plano %s: em %d%% desses decks, contra %d%% de todos os de %s.' % (
                        label, percent, played.percent(before), plan.short))
                else:
                    parts.append('Em %d%% %s.' % (percent, 'desses decks' if plan.source == 'usage' else 'dos decks parecidos'
                                                 if plan.source == 'neighbors' else 'dos decks desse tema'))
            elif item['use'] is not None and before:
                parts.append('Em %d%% de todos os decks de %s.' % (played.percent(before), plan.short))
            elif item['why'] and item['strength'] >= S.SYNERGY_MIN:
                parts.append('Combina com o texto dele: %s.' % ', '.join(item['why'][:2]).lower())
            elif record[S.R_RANK]:
                parts.append('Muito usada no Commander nessas cores.')
            jobs = [ROLE_WORD[role] for role in self.roles_of(item)]
            if jobs:
                parts.append('Faz %s.' % ' e '.join(jobs))
            wins = self.wins(record)
            if wins:
                parts.append('Ajuda a vencer: %s.' % deckfit.WIN_LABELS[wins[0]][0].lower() + deckfit.WIN_LABELS[wins[0]][1:])
            lacking = self.lacking(record, support)
            if lacking:
                parts.append('Pouco apoio: a lista tem %s.' % ' e '.join(lacking))
            item['reason'] = ' '.join(parts)
        for item in self.lands:
            if item['record'][S.R_FLAGS] & S.F_BASIC:
                item['reason'] = 'Quantidade calculada pela chance de ter a cor na hora de cada mágica.'
                continue
            src = item.get('src') or ''
            text = 'Dá as %d cores do deck.' % len(src) if len(src) > 2 and len(src) == len(plan.merged['identity']) else \
                'Dá %s.' % ' e '.join(COLOR_WORD[color] for color in src) if src else 'Só dá incolor; entra pelo efeito.'
            if item['use'] is not None and item['decks']:
                text += ' Em %d%% desses decks.' % played.percent(item['use'])
            if item.get('tapped'):
                text += ' Entra virado.'
            item['reason'] = ('Você mandou ficar. ' if item.get('lock') else '') + text

    @property
    def all(self):
        return self.items + self.lands


COLOR_WORD = {'W': 'branco', 'U': 'azul', 'B': 'preto', 'R': 'vermelho', 'G': 'verde'}


# --------------------------------------------------------------------- combos
def combos(plan, record_ids, size=None, limit=12):
    """Combos completos na lista (com os comandantes): [{ids, names, results, url, size}], os mais jogados antes.

    So os que nao pedem nada alem das cartas com nome quando `size` e dado (o "combo de duas cartas").
    """
    from combos.models import Combo, ComboCard

    commanders = [entry['id'] for entry in (plan.entry, plan.partner) if entry]
    rows = Card.objects.filter(id__in=list(record_ids) + commanders).exclude(oracle_id=None).values_list('id', 'oracle_id')
    by_oracle = {oracle: card_id for card_id, oracle in rows}
    leaders = {oracle for oracle, card_id in by_oracle.items() if card_id in commanders}
    if not by_oracle:
        return []
    hits = ComboCard.objects.filter(oracle_id__in=list(by_oracle), quantity=1)
    if size:
        hits = hits.filter(combo__size__lte=size)
    hits = hits.order_by().values('combo_id', 'combo__size').annotate(found=Count('id'))
    whole = [row['combo_id'] for row in hits if row['found'] == row['combo__size']]
    pieces = {}
    for start in range(0, len(whole), 500):
        for row in ComboCard.objects.filter(combo_id__in=whole[start:start + 500]).order_by('id').values_list(
                'combo_id', 'oracle_id', 'name', 'as_commander'):
            pieces.setdefault(row[0], []).append(row)
    good = [key for key, cards in pieces.items() if all(not card[3] or card[1] in leaders for card in cards)]
    found = []
    for start in range(0, len(good), 500):
        for combo in Combo.objects.filter(id__in=good[start:start + 500]).only('id', 'spell_id', 'size', 'templates', 'results', 'popularity'):
            if size and combo.templates:
                continue
            cards = pieces[combo.id]
            found.append({'ids': [by_oracle[card[1]] for card in cards], 'names': [card[2] for card in cards], 'size': combo.size,
                          'results': combo.results[:3], 'url': '/combos/?q=' + '+'.join(card[2] for card in cards),
                          'popularity': combo.popularity, 'more': bool(combo.templates)})
    found.sort(key=lambda combo: (-combo['popularity'], combo['names']))
    return found[:limit] if limit else found


# --------------------------------------------------------------- raio-x da lista
def checkup(plan, cards):
    """Raio-X de uma lista qualquer [(id do registro, quantidade)] para a tela: cores, vitorias, combos e apoio."""
    builder = Builder(plan, keep=cards)
    hits = {row[0][S.R_ID]: row for row in plan.pool()}
    lands = []
    builder.curve_caps, builder.type_caps, builder.ceilings, builder.floors = {}, {}, {}, {}
    for record, amount in builder.locked():
        item = deckplan._item(plan, *hits[record[S.R_ID]]) if record[S.R_ID] in hits else deckplan._item(plan, record)
        item['qty'] = amount
        if record[S.R_FLAGS] & S.F_LAND:
            lands.append(item)
        else:
            builder.take(item, lock=True)
    builder.lands = lands
    for item in lands:
        builder._count_gc(item['record'], 1)
    return report(builder)


def report(builder):
    """O que a tela mostra do lado da lista. Numeros calculados desta lista, nao da media dos decks."""
    from combos.data import result_text

    plan = builder.plan
    colors = plan.merged['identity']
    rows = {row['id']: row for row in Card.objects.filter(id__in=[item['record'][S.R_ID] for item in builder.lands]).values(
        'id', 'type_line', 'oracle_text', 'back_face_oracle_text')}
    sources = {color: 0 for color in colors}
    total = tapped = plain = 0
    for item in builder.lands:
        row = rows.get(item['record'][S.R_ID]) or {}
        src = deckmana.land_colors(row.get('type_line'), row.get('oracle_text'), colors, row.get('back_face_oracle_text'))
        total += item['qty']
        plain += 0 if src else item['qty']
        tapped += item['qty'] if deckmana.always_tapped(row.get('oracle_text')) else 0
        for color in src:
            sources[color] += item['qty']
    needs = deckmana.spell_needs(builder.spell_rows())
    spells = [item['record'] for item in builder.items]
    average = sum(record[S.R_CMC] for record in spells) / len(spells) if spells else 0
    cheap = sum(1 for item in builder.items if item['record'][S.R_CMC] <= 2 and {'ramp', 'draw'} & set(builder.roles_of(item)))
    support = builder.support()
    wins = {}
    for record in spells:
        for kind in builder.wins(record)[:1]:
            wins.setdefault(kind, []).append({'id': record[S.R_ID], 'name': record[S.R_NAME]})
    orphans = []
    for item in builder.items:
        record = item['record']
        # A que quase todos os decks dele jogam vale por outro motivo: o motor a mantem, a tela nao reclama dela
        lacking = [] if builder.score(item) >= SURE_SCORE else builder.lacking(record, support)
        if lacking:
            orphans.append({'id': record[S.R_ID], 'name': record[S.R_NAME], 'text': 'a lista tem ' + ' e '.join(lacking)})
    against = []
    for record in spells:
        bits = builder.fit.get(record[S.R_ID], deckplan.NOTHING)[2]
        kinds = [kind for kind in deckfit.names(bits, deckfit.AVOID_BIT) if kind in plan.avoid]
        if kinds:
            against.append({'id': record[S.R_ID], 'name': record[S.R_NAME], 'kind': kinds[0]})
    found = combos(plan, list(builder.picked) + [item['record'][S.R_ID] for item in builder.lands], limit=0)
    everything = builder.items + builder.lands
    return {
        'mana': {'lands': total, 'tapped': tapped, 'plain': plain, 'colors': deckmana.report(needs, colors, total, sources) if total else [],
                 'reference': round(deckmana.reference_lands(average, cheap, plan.size)) if len(spells) >= 50 else None},
        'wins': [{'kind': kind, 'name': deckfit.WIN_LABELS[kind], 'cards': wins[kind]} for kind in deckfit.WIN_LABELS if kind in wins],
        'combos': [dict(combo, results=[result_text(name) for name in combo['results']]) for combo in found[:6]],
        'comboTotal': len(found),
        'orphans': orphans[:12],
        'against': against[:12],
        'gc': {'have': builder.gc, 'fast': builder.fast, 'limit': plan.level['gc'] if plan.level else None,
               'fastLimit': plan.level['fast'] if plan.level else None,
               'names': [item['record'][S.R_NAME] for item in everything if item['record'][S.R_FLAGS] & S.F_GAME_CHANGER]},
        'cost': round(builder.cost(), 2),
        'unpriced': sum(1 for item in everything if item['record'][S.R_PRICE] is None and not item['record'][S.R_FLAGS] & S.F_BASIC),
    }


# --------------------------------------------------------------- alternativas
def alternatives(plan, card_id, have, limit=9):
    """Cartas para por no lugar de uma da lista: mesma funcao (ou mesmo tipo de peca do plano) e custo perto."""
    index = plan.index
    old = next((record for record in index['cards'] if record[S.R_ID] == card_id), None)
    if old is None:
        name = Card.objects.filter(id=card_id).values_list('name', flat=True).first()
        old = S.lookup(index, [name]).get(name.lower()) if name else None
    if old is None:
        return []
    builder = Builder(plan, keep=[(item, 1) for item in have])
    builder.curve_caps, builder.type_caps, builder.ceilings, builder.floors = {}, {}, {}, {}
    names = {played.front(old[S.R_NAME]).lower()}
    spent = 0.0
    for record, _ in builder.locked():
        spent += 0 if record[S.R_FLAGS] & S.F_BASIC else record[S.R_PRICE] or 0
        names.add(played.front(record[S.R_NAME]).lower())
        if not record[S.R_FLAGS] & S.F_LAND and record[S.R_ID] != old[S.R_ID]:
            builder.take(deckplan._item(plan, record), lock=True)
        elif record[S.R_FLAGS] & S.F_LAND and record[S.R_ID] != old[S.R_ID]:
            builder._count_gc(record, 1)
    # Com gasto total marcado, a troca cabe no que sobra dele mais o preco da carta que sai
    room = max(plan.total - spent + (old[S.R_PRICE] or 0), 1.0) if plan.total else None
    support = builder.support()
    land = old[S.R_FLAGS] & S.F_LAND
    roles = set(plan.roles_of(old))
    kind = deckplan._kind_bit(old)
    rows = [(plan.rank_of(row[0], row[1]), deckplan._item(plan, *row)) for row in plan.pool()]
    seen = {item['record'][S.R_ID] for _, item in rows}
    wanted = 'land' if land else next((role for role in S.ROLE_ORDER if role in roles), 'synergy')
    local = deckplan.role_fill(plan, wanted)[:60]
    rows += [(0.08 * S.popularity(ranked[0][S.R_RANK]) + 0.05 * min(ranked[1], 1.2), deckplan._local_item(plan, ranked))
             for ranked in local if ranked[0][S.R_ID] not in seen]
    found = []
    for score, item in rows:
        record = item['record']
        if bool(record[S.R_FLAGS] & S.F_LAND) != bool(land) or record[S.R_FLAGS] & S.F_BASIC:
            continue
        if played.front(record[S.R_NAME]).lower() in names or not builder.gc_fits(record) or builder.lacking(record, support):
            continue
        if land and not deckplan._land_fits(plan, record) or room is not None and (record[S.R_PRICE] or 0) > room:
            continue
        mine = set(plan.roles_of(record, item['tag']))
        if roles and not roles & mine or not land and not roles and mine and score < 0.3:
            continue
        near = abs(record[S.R_CMC] - old[S.R_CMC])
        value = score - (0.06 * max(near - 1, 0) if not land else 0) + (0.05 if deckplan._kind_bit(record) == kind and not roles else 0)
        found.append((value, item))
    found.sort(key=lambda pair: (-pair[0], pair[1]['record'][S.R_NAME]))
    return [item for _, item in found[:limit]]
