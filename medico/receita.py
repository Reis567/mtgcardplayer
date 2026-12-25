"""MEDICO: a receita. Carta que sai por carta que entra, com o motivo.

Regras da casa:
- a troca e da mesma funcao (cards.similar decide se as duas disputam a mesma vaga), dentro da
  identidade de cor e so com carta legal. Mudar a funcao de uma vaga so acontece no grupo "ajuste",
  quando um exame mostrou falta, e a troca diz isso;
- a que entra e comprovadamente mais jogada com o comandante (dados de uso); sem esses dados,
  so se troca carta que quase ninguem usa por carta muito usada da mesma funcao;
- carta que tem motivo para estar ali nao sai: peca de combo completo, carta que os decks do
  comandante jogam, carta forte do formato, carta nova demais para ter dados, carta do tema;
- partida jogada pesa, mas nao decide sozinha, e resposta parada na mao nao e defeito.
"""
from datetime import timedelta

from django.utils import timezone

from cards import funcoes, played, similar
from cards.deckplan import MANA_STYLE_LABELS
from cards import synergy as S
from cards.models import Card
from decks.builder import land_colors
from decks.service import legal_status
from engine.assist.sources import read_card

from .exames import BAD, WARN, lands_goal, plural, role_goal
from .lista import mana_made, named, only_mana, tapped, wins_of

LIMIT = 10                  # trocas da mesma funcao mostradas
ADJUST_LIMIT = 6            # ajustes de quantidade
LAND_LIMIT = 3
ADD_LIMIT = 14              # cartas sugeridas por vez a um deck incompleto
MIN_GAIN = 26               # quanto a que entra precisa valer a mais que a que sai
KEEP_USE = 0.15             # uso com o comandante que ja justifica a carta
IN_USE = 0.18               # uso minimo da carta que entra
SOLID_RANK = 2500           # carta boa do formato: so abre vaga de outra funcao se nao houver outra
STAPLE_RANK = 1000          # carta entre as mais usadas do formato nao sai por falta de dado
NEW_DAYS = 200              # carta mais nova que isso ainda nao aparece direito nos dados
THEME_SHARE = 0.45          # parte do deck que vem de uma colecao so
BUDGETS = (2, 5, 10, 20, 50)
BUDGET_DEFAULT = 20

ROLE_WORDS = {'ramp': 'aceleração', 'draw': 'compra', 'removal': 'remoção', 'wipe': 'limpa-mesa',
              'protection': 'proteção'}


def money(value):
    return None if value is None else 'US$ ' + f'{value:,.2f}'.replace(',', ' ').replace('.', ',').replace(' ', '.')


class Option:
    """Uma carta de fora do deck que pode entrar."""

    def __init__(self, lista, record, use, gain, roles):
        self.record, self.use, self.gain = record, use, gain
        self.id = record[S.R_ID]
        self.short = played.front(record[S.R_NAME])
        self.cmc = record[S.R_CMC]
        self.flags = record[S.R_FLAGS]
        self.land = bool(self.flags & S.F_LAND)
        self.price = record[S.R_PRICE]
        self.strength, self.why = lista.plan.scorer.synergy(record)
        self.roles = roles
        self.makes = ''
        self.profile = lista.profile(record)
        # Entre duas parecidas, a mais barata
        self.value = worth(use, self.strength, record[S.R_RANK]) - min(12, 0.6 * (self.price or 0))
        self.themed = False


def worth(use, strength, rank):
    """Quanto a carta vale para este comandante, de 0 a perto de 130."""
    pop = S.popularity(rank)
    if use is None:                                 # sem pagina do comandante: popularidade e texto
        return 62 * pop + 26 * min(strength, 1.2)
    return 100 * use + 14 * min(strength, 1.2) + 16 * pop


class Receita:
    def __init__(self, lista, facts=None, check=None, combos=(), budget=BUDGET_DEFAULT, exams=(), only_theme=False):
        self.lista, self.budget, self.only_theme = lista, budget, only_theme
        self.facts = facts or {}                    # {nome: evidencia das partidas} (partidas.diagnose)
        self.check = check
        self.combo_keys = {str(key) for key in combos}
        self.exams = {exam['id']: exam for exam in exams}
        self.plan = lista.plan
        self.known = bool(self.plan and self.plan.source == 'usage')
        self.lands_out = 0                          # terrenos sobrando que a receita ja tirou
        self.gone, self.taken = set(), set()        # cartas que ja sairam / ja entraram na receita
        self.theme = self._theme()

    # ---------------------------------------------------------------- preparo
    def _theme(self):
        """Colecao que domina o deck ({'codes', 'name', 'count', 'total'}), ou None.

        Quem monta um deck so com cartas de Avatar nao quer a mesma troca de quem monta pelo uso.
        """
        spells = [item for item in self.lista.spells if item.card.oracle_id]
        if len(spells) < 30:
            return None
        rows = Card.objects.filter(oracle_id__in=[item.card.oracle_id for item in spells], digital=False).order_by().values_list(
            'oracle_id', 'set_code', 'set_name').distinct()
        sets, names, prints = {}, {}, {}
        for oracle, code, name in rows:
            sets.setdefault(code, set()).add(oracle)
            prints.setdefault(oracle, set()).add(code)
            names[code] = name
        # So conta carta que nasceu na colecao: reimpressao da lista de sempre nao faz tema
        native = {code: {oracle for oracle in found if len(prints[oracle]) <= 2} for code, found in sets.items()}
        if not native:
            return None
        code = max(native, key=lambda key: (len(native[key]), key))
        count = len(native[code])
        if count < THEME_SHARE * len(spells):
            return None
        return {'code': code, 'name': names[code], 'count': count, 'total': len(spells), 'oracles': native[code]}

    def options(self):
        """Cartas de fora do deck, ja filtradas: cor, legalidade, preco e uso minimo."""
        if getattr(self, '_options', None) is not None:
            return self._options
        lista, found = self.lista, []
        if self.plan is None:
            self._options = []
            return []
        if self.plan.data:
            source = [(record, use, gain, roles) for record, use, gain, _tag, roles in lista.pool()]
        else:
            source = []
            for role in ('synergy', 'ramp', 'draw', 'removal', 'wipe', 'protection', 'land'):
                source += [(item[0], None, None, ()) for item in S.ranked(self.plan.scorer, role)[:40]
                           if item[0][S.R_RANK] and item[0][S.R_RANK] <= 2500]
        seen = set()
        for record, use, gain, roles in source:
            flags = record[S.R_FLAGS]
            if flags & S.F_BASIC or record[S.R_ID] in seen:
                continue
            seen.add(record[S.R_ID])
            low = 0.08 if flags & S.F_LAND else IN_USE if self.plan.shown_decks >= 100 else 0.3
            if use is not None and use < low:
                continue
            if played.front(record[S.R_NAME]).lower() in lista.names:
                continue
            if self.budget and (record[S.R_PRICE] is None or record[S.R_PRICE] > self.budget):
                continue
            found.append(Option(lista, record, use, gain, roles))
        # A legalidade de hoje, na carta e nao na impressao (o indice pode ser de antes de um banimento)
        cards = Card.objects.in_bulk([option.id for option in found])
        status = legal_status(cards.values())
        kept = []
        for option in found:
            option.card = cards.get(option.id)
            if option.card is None or status.get(option.id) in ('banned', 'not_legal'):
                continue
            option.roles = [] if option.land else named(funcoes.funcoes(option.card))
            if 'ramp' in option.roles:
                option.makes = mana_made(read_card(option.card.name, option.card.type_line or '', option.card.oracle_text or '',
                                                   {'identity': lista.identity}), lista.identity)
            kept.append(option)
        if self.theme:
            themed = set(Card.objects.filter(
                oracle_id__in=[option.card.oracle_id for option in kept if option.card.oracle_id],
                set_name__startswith=self.theme['name']).values_list('oracle_id', flat=True))
            for option in kept:
                option.themed = option.card.oracle_id in themed
                option.value += 25 if option.themed else 0
            if self.only_theme:
                kept = [option for option in kept if option.themed]
        self._options = kept
        return kept

    def item_value(self, item):
        """O que a carta do deck vale: dados de uso, texto, popularidade e o que as partidas mostraram."""
        rank = item.record[S.R_RANK] if item.record is not None else None
        value = worth(item.use if self.plan and self.plan.data else None, item.strength, rank)
        if self.theme and item.card.oracle_id in self.theme['oracles']:
            value += 25
        fact = self.facts.get(item.name)
        # Uma partida so nao condena carta nenhuma: a evidencia comeca a pesar com duas
        if fact and not self.is_reply(item):
            if fact['stuck'] and fact['seen'] >= 2:
                value -= min(14, 5 + 6 * fact['stuck']) * fact['stuck'] / fact['seen']
            elif fact['table'] and fact['games'] >= 2:
                value += 4 * fact['table'] / fact['games']
        return value

    @staticmethod
    def is_reply(item):
        """Resposta que se guarda na mao de proposito: instantanea, anulacao, protecao."""
        return 'Instant' in item.type_line or bool({'removal', 'wipe', 'protection'} & set(item.roles))

    def kept(self, item):
        """Por que a carta fica (texto), ou '' se ela pode sair."""
        if item.key in self.combo_keys:
            return 'peça de combo completo'
        if item.record is None:
            return 'sem dados'
        if item.back_land:
            return 'também é terreno'
        if item.use is not None and item.use >= KEEP_USE:
            return 'os decks do comandante jogam'
        if (item.gain or 0) >= 0.12:
            return 'rende mais com este comandante'
        rank = item.record[S.R_RANK]
        if rank and rank <= STAPLE_RANK or item.card.game_changer:
            return 'carta forte do formato'
        if len(item.text) and any(leader.name.split(' // ')[0].split(',')[0].lower() in (item.card.oracle_text or '').lower()
                                  for leader in self.lista.leaders):
            return 'cita o comandante'
        if self.known and item.strength >= 1.0:
            return 'muito ligada ao comandante'
        first = self.lista.released().get(item.card.oracle_id)
        if first and first > timezone.localdate() - timedelta(days=NEW_DAYS):
            return 'carta nova'
        return ''

    @staticmethod
    def solid(item):
        rank = item.record[S.R_RANK] if item.record is not None else None
        return bool(rank) and rank <= SOLID_RANK

    @staticmethod
    def is_walker(type_line):
        return 'Planeswalker' in (type_line or '')

    def walkers(self):
        """O deck e de planeswalkers? Entao um deles so sai para outro entrar."""
        return sum(self.is_walker(item.type_line) for item in self.lista.spells) >= 8

    def cuts(self):
        """Cartas que podem sair, a menos util primeiro."""
        if getattr(self, '_cuts', None) is None:
            rows = [(self.item_value(item), item) for item in self.lista.spells if not self.kept(item)]
            rows.sort(key=lambda row: (row[0], row[1].short))
            self._cuts = rows
        return self._cuts

    # ---------------------------------------------------------------- textos
    def usage_words(self, option):
        if option.use is None:
            return 'é das mais usadas do formato nessa função'
        percent = played.percent(option.use)
        if self.known:
            return f'está em {percent}% dos decks de {self.lista.short}'
        return f'está em {percent}% dos decks de comandantes parecidos'

    def out_words(self, item):
        """O que pesa contra a carta que sai."""
        fact = self.facts.get(item.name)
        if fact and fact['stuck'] and fact['seen'] >= 2 and not self.is_reply(item):
            return f'terminou presa na mão em {fact["stuck"]} de {plural(fact["seen"], "partida em que apareceu", "partidas em que apareceu")}'
        if item.use is None or not self.known:
            return 'é pouco usada no formato'
        if item.use <= 0:
            return 'não aparece entre as mais usadas'
        return f'está em {played.percent(item.use)}%'

    def _function(self, item, option):
        shared = self.lista.profile(item.record)['functions'] & option.profile['functions'] if item.record is not None else set()
        for name in ('rock', 'dork', 'landramp', 'ritual', 'ramp', 'wipe', 'counter', 'removal', 'removal-body',
                     'protection', 'draw-engine', 'draw-spell', 'tutor', 'recursion', 'anthem'):
            if name in shared:
                return similar.FUNCTION_LABELS[name]
        for role in item.roles:
            if role in option.roles:
                return ROLE_WORDS[role].capitalize()
        common = [label for label in item.why if label in option.why and label not in MANA_STYLE_LABELS]
        if common:
            return common[0]
        if item.record is not None and item.record[S.R_FLAGS] & option.flags & S.F_CREATURE \
                and item.cmc >= 5 and option.cmc >= 5 and not self.solid(item):
            return 'Criatura grande'
        return ''

    def cost_words(self, item, option):
        gap = option.cmc - item.cmc
        if gap == 0:
            return f'pelo mesmo custo ({option.cmc})'
        return f'com custo {option.cmc} em vez de {item.cmc}'

    def swap(self, item, option, label, reason, kind='troca', gain=0):
        if not item.basic:
            self.gone.add(item.key)
        self.taken.add(option.id)
        return {'kind': kind, 'out': item, 'in': option, 'card': option.card, 'label': label, 'reason': reason,
                'price': money(option.price), 'price_value': option.price or 0, 'strong': gain >= 45, 'qty': 1,
                'token': f'{item.card.id}-{option.id}'}

    # ---------------------------------------------------------------- trocas da mesma funcao
    def fits(self, item, option):
        """Afinidade entre a que sai e a que entra (0: nao disputam a mesma vaga)."""
        if item.record is None or option.land:
            return 0.0
        mine = self.lista.profile(item.record)
        same = bool(set(item.roles) & set(option.roles))
        if set(item.roles) and not same or not item.roles and option.roles:
            return 0.0
        points, _why = similar._score(mine, option.profile)
        if points < 4.0:
            return 0.0
        # A troca nao pode pesar a curva nem mudar o corpo do deck
        if option.cmc > item.cmc + 1 and not (item.cmc >= 5 and option.cmc <= item.cmc + 2):
            return 0.0
        if option.cmc < item.cmc - 3 and wins_of(item):
            return 0.0
        creature = bool(option.flags & S.F_CREATURE)
        if ('Creature' in item.type_line) != creature:
            if not same:
                return 0.0
            points -= 1.5
        if self.is_walker(item.type_line) and not self.is_walker(option.card.type_line) and self.walkers():
            return 0.0
        # Num deck de uma cor, trocar uma pedra por outra do mesmo custo nao muda nada
        if len(self.lista.identity) < 2 and 'ramp' in item.roles and option.cmc >= item.cmc \
                and 'Artifact' in item.type_line and option.flags & S.F_ARTIFACT:
            return 0.0
        # Pedra que faz as cores do deck nao sai por uma que faz menos cores
        if 'ramp' in item.roles and len(option.makes) < min(len(item.makes), 2):
            return 0.0
        # Quem sai conversa com o comandante: quem entra tambem tem que conversar
        if item.strength >= 0.42 and option.strength < item.strength - 0.3 and (option.gain or 0) < 0.1:
            return 0.0
        return max(points, 0.0)

    def same_function(self):
        options = [option for option in self.options() if not option.land and option.id not in self.taken]
        pairs = []
        for low, item in self.cuts()[:30]:
            if item.key in self.gone:
                continue
            for option in options:
                gain = option.value - low
                if gain < MIN_GAIN or self.known and (option.use or 0) - (item.use or 0) < 0.12:
                    continue
                fit = self.fits(item, option)
                # So entra troca cuja vaga tem nome: "as duas sao criaturas" nao e motivo
                if fit and self._function(item, option):
                    pairs.append((gain + 4 * min(fit, 9), gain, item, option))
        pairs.sort(key=lambda row: (-row[0], row[2].short, row[3].short))
        found = []
        for _score, gain, item, option in pairs:
            if len(found) >= LIMIT:
                break
            if item.key in self.gone or option.id in self.taken:
                continue
            label = self._function(item, option)
            use = self.usage_words(option)
            reason = f'{option.short} {use}, {self.cost_words(item, option)}; {item.short} {self.out_words(item)}.'
            found.append(self.swap(item, option, label, reason, gain=gain))
        return found

    # ---------------------------------------------------------------- ajustes de quantidade
    def _spare(self, avoid=()):
        """A carta menos util que nao faz falta em funcao nenhuma."""
        short = {role for role in ROLE_WORDS if self.exams.get(role, {}).get('state') in (BAD, WARN)}
        walkers = self.walkers()
        rows = [item for _value, item in self.cuts()]
        for item in [item for item in rows if not self.solid(item)] + [item for item in rows if self.solid(item)]:
            if item.key in self.gone or set(item.roles) & (short | set(avoid)) or wins_of(item):
                continue
            if walkers and self.is_walker(item.type_line):
                continue
            if any(self.lista.role_count(role) <= role_goal(self.lista, role)[0] for role in item.roles if role in ROLE_WORDS):
                continue
            return item
        return None

    def _spare_land(self):
        """Terreno sobrando: basico da cor mais bem servida, se o deck passa do alvo."""
        lista = self.lista
        over = lista.land_count - self.lands_out - (lands_goal(lista) + 2)
        basics = [item for item in lista.lands if item.basic and item.qty >= 3]
        if over <= 0 or not basics:
            return None
        pips = lista.pips()
        total = sum(pips.values()) or 1

        def slack(item):
            color = item.colors[:1]
            sources = sum(land.qty for land in lista.lands if color and color in land.colors)
            return sources / max(lista.land_count, 1) - (pips[color] / total if color else 0), item.short
        self.lands_out += 1
        return max(basics, key=slack)

    def adjustments(self):
        """O que falta em quantidade: terrenos primeiro, depois as funcoes em falta."""
        found = []
        lista = self.lista
        if lista.count < lista.size - 2 or not self.plan:
            return found
        mana = self.exams.get('mana', {})
        goal = lands_goal(lista)
        lack = goal - 1 - int(lista.land_count + lista.back_lands * 0.5)
        if mana.get('state') in (BAD, WARN) and lack > 0:
            for option in self.land_options()[:min(lack, 3)]:
                item = self._spare()
                if item is None:
                    break
                found.append(self.swap(item, option, 'Mais um terreno',
                                       f'O deck tem {lista.land_count} terrenos e o alvo é perto de {goal}; '
                                       f'{item.short} {self.out_words(item)} e abre a vaga.', 'ajuste', 40))
        order = [role for state in (BAD, WARN) for role in ('ramp', 'draw', 'removal', 'wipe', 'protection')
                 if self.exams.get(role, {}).get('state') == state]
        for role in order:
            exam = self.exams[role]
            goal, count = exam['goal'], exam['count']
            for _turn in range(min(max(goal - count, 0), 1 if role == 'wipe' else 2)):
                if len(found) >= ADJUST_LIMIT:
                    return found
                options = [option for option in self.options() if role in option.roles and not option.land
                           and option.id not in self.taken]
                if not options:
                    break
                land = self._spare_land()
                item = land or self._spare(avoid=(role,))
                if item is None:
                    break
                option = max(options, key=lambda option: (option.value, option.short))
                found.append(self.swap(item, option, f'Mais {ROLE_WORDS[role]}',
                                       f'O deck tem {count} de {ROLE_WORDS[role]} e o normal é perto de {goal}: {option.short} '
                                       f'{self.usage_words(option)}, e ' + (
                                           f'há {lista.land_count} terrenos para um alvo de {lands_goal(lista)}.' if land
                                           else f'{item.short} {self.out_words(item)}.'), 'ajuste', 40))
        # Ainda sobra terreno: a vaga vai para a carta mais jogada com o comandante
        while len(found) < ADJUST_LIMIT:
            options = [option for option in self.options() if not option.land and option.id not in self.taken]
            land = self._spare_land() if options else None
            if land is None:
                break
            option = max(options, key=lambda option: (option.value, option.short))
            found.append(self.swap(land, option, 'Terreno sobrando',
                                   f'Há {lista.land_count} terrenos para um alvo de {lands_goal(lista)}; '
                                   f'{option.short} {self.usage_words(option)}.', 'ajuste', 40))
        return found

    # ---------------------------------------------------------------- terrenos
    def land_options(self):
        """Terrenos de fora que fazem duas cores ou mais do deck, os mais usados primeiro."""
        rows = []
        for option in self.options():
            if not option.land or option.id in self.taken:
                continue
            option.colors = land_colors(option.card.type_line, option.card.oracle_text, self.lista.identity)
            option.tapped = tapped(option.card)
            wanted = min(2, len(self.lista.identity))
            if len(option.colors) < wanted or option.tapped == 'sempre':
                continue
            rows.append(option)
        rows.sort(key=lambda option: (-len(option.colors) if len(self.lista.identity) > 3 else 0, -option.value, option.short))
        return rows

    def lands(self):
        """Terreno que entra virado (ou faz uma cor so) por um que entra desvirado e faz as mesmas cores."""
        found = []
        if len(self.lista.identity) < 2 or not self.plan:
            return found
        weak = []
        for item in self.lista.lands:
            if item.basic or item.key in self.gone or item.tapped != 'sempre' or item.record is None:
                continue
            # Terreno que faz mais do que mana (cemiterio, busca, reciclar) nao e so "terreno lento"
            if (item.use or 0) >= 0.4 or (item.gain or 0) >= 0.1 or not only_mana(item.card):
                continue
            weak.append((item.use or 0, item.short, item))
        weak.sort(key=lambda row: row[:2])
        for _use, _name, item in weak:
            if len(found) >= LAND_LIMIT:
                break
            option = next((option for option in self.land_options()
                           if set(item.colors) <= set(option.colors) and (option.use or 0) >= (item.use or 0) + 0.1), None)
            if option is None:
                continue
            how = 'entra desvirado' if not option.tapped else 'quase sempre entra desvirado'
            found.append(self.swap(item, option, 'Terreno', f'{option.short} faz as mesmas cores e {how}; '
                                   f'{item.short} entra sempre virado.', 'terreno', 30))
        return found

    # ---------------------------------------------------------------- fora das regras, faltando, sobrando
    def illegal(self):
        """Carta banida ou fora da cor: sai, por uma da mesma funcao quando ha."""
        found = []
        if self.check is None:
            return found
        marks = {name: labels for name, labels in self.check.marks.items()
                 if set(labels) & {'Banida', 'Não vale no Commander', 'Fora da cor'}}
        for item in self.lista.items:
            labels = marks.get(item.name)
            if not labels:
                continue
            option = None
            if not item.land:
                rows = [(self.fits(item, option), option) for option in self.options() if option.id not in self.taken]
                rows = [row for row in rows if row[0]]
                option = max(rows, key=lambda row: (row[0] * 4 + row[1].value, row[1].short))[1] if rows else None
            why = 'está banida no Commander' if 'Banida' in labels else 'não vale no Commander' \
                if 'Não vale no Commander' in labels else 'está fora da identidade de cor'
            if option:
                found.append(self.swap(item, option, 'Fora das regras',
                                       f'{item.short} {why}; {option.short} cobre a mesma função.', 'regra', 99))
            else:
                self.gone.add(item.key)
                found.append({'kind': 'regra', 'out': item, 'in': None, 'card': None, 'label': 'Fora das regras',
                              'reason': f'{item.short} {why}.', 'price': None, 'price_value': 0, 'strong': True,
                              'qty': item.qty, 'token': f'{item.card.id}-0'})
        return found

    def additions(self):
        """Deck incompleto: o que falta, na proporcao de um deck do comandante."""
        lista, found = self.lista, []
        missing = lista.size - lista.count
        if missing <= 0 or not self.plan:
            return found
        lands_lack = min(max(lands_goal(lista) - lista.land_count, 0), missing)
        spells_lack = missing - lands_lack
        options = [option for option in self.options() if not option.land and option.id not in self.taken]
        counts = {role: lista.role_count(role) for role in ROLE_WORDS}
        while spells_lack > 0 and options and len(found) < ADD_LIMIT:
            def score(option):
                lack = [role for role in option.roles if role in counts and counts[role] < role_goal(lista, role)[0] * 0.8]
                full = [role for role in option.roles if role in counts and counts[role] >= role_goal(lista, role)[0] + 1]
                return option.value + (25 if lack else 0) - (30 if full else 0), option.short
            option = max(options, key=score)
            options.remove(option)
            role = next((role for role in option.roles if role in counts), None)
            why = f'{option.short} {self.usage_words(option)}'
            if role:
                why += f'; o deck tem {counts[role]} de {ROLE_WORDS[role]}'
                counts[role] += 1
            found.append(self.addition(option.card, 1, option.price,
                                       ROLE_WORDS[role].capitalize() if role else 'Sinergia', why + '.'))
            self.taken.add(option.id)
            spells_lack -= 1
        if lands_lack:
            for option in self.land_options()[:min(3, lands_lack)]:
                self.taken.add(option.id)
                lands_lack -= 1
                found.append(self.addition(option.card, 1, option.price, 'Terreno',
                                           f'{option.short} {self.usage_words(option)}.'))
            pips = lista.pips()
            split = S.split_basics(lista.identity, {c: pips[c] or 1 for c in lista.identity}, lands_lack)
            for name, amount in split.items():
                record = lista.index['basics'].get(name)
                card = Card.objects.filter(id=record[S.R_ID]).first() if record else None
                if card and amount:
                    found.append(self.addition(card, amount, None, 'Terreno básico',
                                               f'Para chegar perto de {lands_goal(lista)} terrenos.'))
        return found

    @staticmethod
    def addition(card, quantity, price, label, reason):
        return {'kind': 'entra', 'out': None, 'in': card, 'card': card, 'label': label, 'reason': reason,
                'price': money(price), 'price_value': price or 0, 'strong': False, 'qty': quantity, 'token': f'0-{card.id}'}

    def surplus(self):
        """Carta sobrando: as menos uteis, ate voltar a 100."""
        extra, found = self.lista.count - self.lista.size, []
        for _value, item in self.cuts():
            if extra <= 0 or len(found) >= ADD_LIMIT:
                break
            if item.key in self.gone:
                continue
            self.gone.add(item.key)
            extra -= item.qty
            found.append({'kind': 'sai', 'out': item, 'in': None, 'card': None, 'label': 'Sobrando',
                          'reason': f'O deck passa de 100 cartas, e {item.short} {self.out_words(item)}.', 'price': None,
                          'price_value': 0, 'strong': False, 'qty': item.qty, 'token': f'{item.card.id}-0'})
        return found

    # ---------------------------------------------------------------- tudo
    def write(self):
        """A receita pronta: grupos na ordem de tratar."""
        groups = []

        def group(key, title, text, rows):
            if rows:
                groups.append({'id': key, 'title': title, 'text': text, 'rows': rows})
        group('regra', 'Primeiro, as regras', 'O deck não vai para a mesa com estas cartas.', self.illegal())
        incomplete = self.lista.count < self.lista.size - 5
        group('entra', 'Para completar o deck', f'Faltam {self.lista.size - self.lista.count} cartas. '
              'Conforme você acrescenta, a lista se refaz.', self.additions())
        group('sai', 'O que cortar', f'Sobram {self.lista.count - self.lista.size} cartas.', self.surplus())
        if not incomplete:
            group('ajuste', 'Ajuste de quantidade',
                  'Aqui a vaga muda de função, porque um exame mostrou falta.', self.adjustments())
            group('troca', 'Trocas da mesma função', 'A que entra faz o mesmo trabalho, melhor para este comandante.',
                  self.same_function())
            group('terreno', 'Terrenos', 'Mesmas cores, sem perder o turno.', self.lands())
        rows = [row for item in groups for row in item['rows']]
        total = sum(row['price_value'] * row['qty'] for row in rows)
        return {'groups': groups, 'count': len(rows), 'total': money(total) if total else None,
                'theme': self.theme and {key: self.theme[key] for key in ('name', 'count', 'total')}}



