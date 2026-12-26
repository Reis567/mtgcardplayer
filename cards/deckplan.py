"""Construtor de deck guiado pelo uso real no Commander.

O plano escolhido pelo jogador (tema da fonte, cards.deckthemes) e o nivel da mesa mudam os numeros: a
lista segue os decks daquele tema e daquele nivel, com os decks do comandante em geral pesando so
quando ha poucos (ver Plan._blend). Quem monta a lista e cards.deckbuild.

Para um comandante (ou uma dupla), a lista pronta e as sugestoes saem das cartas
que as pessoas de fato jogam com ele (cards.usage), na ordem em que sao usadas:

1. `usage`     a pagina do proprio comandante na fonte: "em 71% dos decks de Atraxa";
2. `neighbors` sem pagina propria (comandante novo): a media dos comandantes ja
               guardados que tem as mesmas cores e o estilo mais parecido, mais as
               cartas que o texto dele pede;
3. `local`     sem dado nenhum (sem rede e sem nada guardado): a heuristica de
               estilos de cards.synergy, com a popularidade geral da carta pesando
               bem mais do que antes (carta obscura que so casa pelo texto sai).

Em todos os casos valem identidade de cor, uma copia de cada carta, as cotas de
cada funcao (ramp, compra, remocao, limpeza, protecao) e uma base de mana
proporcional as cores.
"""
import math
import time

from . import commanders, deckfit, deckthemes, played, portugues, typo, usage
from . import synergy as S
from .commander_archetypes import BY_ID
from .models import Card, CardUsage

# Minimo de cartas de cada funcao na lista pronta. O que os decks do comandante
# usam costuma passar disso sozinho; o piso so garante que nenhuma lista saia sem
# resposta ou sem compra.
ROLE_FLOORS = {'ramp': 11, 'draw': 10, 'removal': 8, 'wipe': 2, 'protection': 3}
# Com dados de uso de bastante deck, o piso desce ate aqui quando os decks do
# comandante jogam menos do que o piso daquela funcao (goblins nao usam limpeza,
# cEDH nao usa 9 pedras): a vaga fica para o que eles jogam de verdade.
# Compra e resposta quase nao descem: sao o que faz o deck funcionar igual em toda partida, e a media dos
# decks mostra o que cada um joga, nao o que falta neles.
ROLE_FLOORS_SOFT = {'ramp': 8, 'draw': 9, 'removal': 7, 'wipe': 1, 'protection': 0}
FLOOR_TRUST_DECKS = 100
ROLE_CEILINGS = {'wipe': 6}
# As pedras de mana sao as cartas mais usadas de quase todo comandante, e escolher so
# pelo uso enche a lista delas: com dado solido, a rampa para em 2 acima do que um deck
# medio do comandante tem (nunca abaixo de 12)
RAMP_OVER_USUAL = 2
RAMP_CEILING_MIN = 12
# Nem o comandante que vive de mana leva mais do que isto: rampa demais e deck que monta a base e nao vence
RAMP_CEILING_MAX = 16
# Cartas de custo 6 ou mais: acima disto a mao trava no comeco (os dragoes e anjos mais usados sao os caros)
TOP_END = 6
TOP_END_MAX = 7
# Medido em 216 mesas pareadas contra decks de loja (24 comandantes), com LANDS_MORE: 88 vitorias contra 75.
# ...e abaixo disto o deck monta a mesa e nao tem o que a decida (menos em mesa de nivel 4 ou mais, que fecha com combo)
TOP_END_MIN = 7
# Jogadas de custo 2 ou menos: abaixo disto os primeiros turnos passam em branco
EARLY_MIN = 18
# A unica limpeza que o piso poe num deck cujas listas nao usam nenhuma tem de ser
# das que todo mundo joga naquelas cores (Cyclonic Rift, Blasphemous Act, Toxic
# Deluge, Farewell): posicao de uso ate aqui. Sem uma dessas, fica sem.
WIPE_STAPLE_RANK = 400
# Na prateleira de limpezas das sugestoes cabe mais, mas so limpeza que se ve em mesa
# (ate Wrath of God e Vanquish the Horde); All Is Dust e as de tribo so aparecem com
# numero de uso, quando os decks do comandante jogam
WIPE_SHELF_RANK = 900
# Carta que quase todo deck do comandante usa nao espera vaga de cota
SURE_USE = 0.6
# Uma carta so e forcada para dentro por cota se ao menos esta parte dos decks do
# comandante a usa; abaixo disso ela nao e "o que os decks dele jogam"
FLOOR_MIN_USE = 0.10
LANDS_DEFAULT = 36
# A lista segue a media de terrenos dos decks do comandante dentro desta faixa.
# Com muitos decks por tras a faixa abre: os decks enxutos de verdade tem menos de 33.
LANDS_RANGE = (33, 40)
LANDS_RANGE_TRUSTED = (30, 42)
LANDS_TRUST_DECKS = 1000
# Terrenos alem da media dos decks do comandante, sem passar de LANDS_GOOD por causa disso
LANDS_MORE = 2
LANDS_GOOD = 37
# Terreno que quase ninguem usa com aquele comandante nao entra so para completar
LAND_MIN_USE = 0.05
# Folga por custo sobre a curva media dos decks do comandante. Aperta nos custos
# altos: as cartas mais usadas de um comandante costumam ser as caras (os dragoes
# do deck de dragao), e sem isso a lista sai mais pesada que os decks de verdade.
CURVE_SLACK = {0: 3, 1: 3, 2: 3, 3: 2, 4: 2, 5: 1, 6: 1, 7: 1}
# Quanto a sinergia (uso acima do normal) empurra uma carta na secao de sinergia
GAIN_WEIGHT = 0.6
# Uma pagina mais especifica (tema, nivel + tema) vale como PRIOR_DECKS decks da pagina de cima
PRIOR_DECKS = 40
# Carta que nao aparece na pagina mais especifica: la ela e rara, e vale esta parte do uso de cima
ABSENT = 0.4
SHOW_DECKS = 40         # decks que uma pagina precisa ter para ser o numero mostrado na tela
LIFT_WEIGHT = 0.6       # quanto pesa ser mais jogada neste plano do que nos outros decks do comandante
LEVEL_AVOID = {2: ('combo', 'mld', 'turns'), 3: ('combo', 'mld')}   # sugestao do app por nivel; o jogador desliga
NEIGHBORS = 8
NEIGHBOR_MIN = 3
NEIGHBOR_CARD_MIN = 0.12
NEIGHBOR_CORE = 20      # vagas para as cartas que o texto do comandante pede
NEIGHBOR_CACHE_SECONDS = 15 * 60
# Carta do deck que "puxa" outra: quanto mais do que o normal elas andam juntas
COMBO_MIN_LIFT = 1.8
COMBO_MIN_SHARE = 0.08
COMBO_FETCH = 5         # paginas de carta pedidas em segundo plano por vez
WAIT_COMMANDER = 3.5    # segundos que o construtor espera pela fonte

ROLE_BITS = {role: S._role_bits(role) for role in S.ROLE_ORDER}
NOTHING = (0, 0, 0, 0)     # carta sem entrada em index['fit'] (cards.deckfit)
MANA_STYLE_LABELS = {BY_ID[theme]['name'] for theme in ('ramp', 'colorless', 'multicolor') if theme in BY_ID}
ALL_ROLE_BITS = 0
for _bits in ROLE_BITS.values():
    ALL_ROLE_BITS |= _bits
TYPE_BITS = [('creature', S.F_CREATURE), ('planeswalker', S.F_PLANESWALKER), ('instant', S.F_INSTANT),
             ('sorcery', S.F_SORCERY), ('artifact', S.F_ARTIFACT), ('enchantment', S.F_ENCHANTMENT)]


class StrictScorer(S.Scorer):
    """Scorer local em que a popularidade manda mais, e que conhece a dupla de comandantes."""

    def __init__(self, index, commander, active, budget=None, allow_game_changers=True, skip=(), ban=(), avoid=0):
        super().__init__(index, commander, active, budget, allow_game_changers)
        self.skip = {name.lower() for name in skip}
        self.ban = set(ban)
        self.avoid = avoid
        self.fit = index.get('fit') or {}

    def allowed(self, record):
        if record[S.R_ID] in self.ban or not super().allowed(record):
            return False
        if self.avoid and self.fit.get(record[S.R_ID], NOTHING)[2] & self.avoid:
            return False
        return played.front(record[S.R_NAME]).lower() not in self.skip

    @staticmethod
    def synergy_score(strength, pop):
        return strength * (0.05 + 0.95 * pop ** 0.9)

    @staticmethod
    def role_score(record, strength, pop, role):
        # Limpeza de mesa e escolhida pelo uso no formato: o estilo do comandante nao
        # torna uma limpeza melhor (era assim que Steel Hellkite passava na frente)
        if role == 'wipe':
            return pop
        return S.Scorer.role_score(record, strength, pop, role)


def merge_entries(first, second):
    """Um "comandante" so para pontuar a dupla: cores, estilos e tribos dos dois."""
    if not second:
        return first
    scores = dict(first['scores'])
    for theme, points in second['scores'].items():
        scores[theme] = max(scores.get(theme, 0), points)
    colors = frozenset(first['colors']) | frozenset(second['colors'])
    merged = dict(first)
    merged.update(
        identity=''.join(c for c in 'WUBRG' if c in colors), colors=colors,
        color_name=commanders.identity_name(colors), scores=scores,
        tribes=sorted(set(first['tribes']) | set(second['tribes'])),
        text=(first.get('text') or '') + '\n' + (second.get('text') or ''),
        cmc=max(first.get('cmc') or 0, second.get('cmc') or 0),
    )
    return merged


class Plan:
    """Tudo o que o construtor precisa para um comandante (ou dupla) e as opcoes do jogador."""

    def __init__(self, index, entry, partner=None, themes=None, budget=None, allow_gc=True, theme='', wait=0.0,
                 level=0, ban=(), avoid=None, total=None):
        self.index = index
        self.entry = entry
        self.partner = partner
        self.merged = merge_entries(entry, partner)
        self.size = 98 if partner else 99
        names = [entry['name']] + ([partner['name']] if partner else [])
        self.names = names
        self.short = ' + '.join(played.front(name).split(',')[0] for name in names)
        self.skip = {played.front(name).lower() for name in names}
        self.level = deckfit.LEVEL_BY_ID.get(level)
        self.total = total      # orcamento da lista inteira, em dolares
        self.avoid = set(LEVEL_AVOID.get(level, ()) if avoid is None else avoid) & set(deckfit.AVOID_BIT)
        style = deckthemes.describe(theme) if theme else None
        if style and style['tribe']:
            self.merged = dict(self.merged, tribes=[style['tribe']])
        if themes is None:
            themes = [item['id'] for item in S.commander_themes(self.merged) if item['on']]
        if style and style['style']:
            # O plano escolhido manda no que conta como sinergia; do texto dele ficam os dois mais fortes
            themes = [style['style']] + [item for item in themes if item != style['style'] and item != 'tribal'][:2]
        bits = sum(deckfit.AVOID_BIT[kind] for kind in self.avoid if kind != 'combo')
        self.scorer = StrictScorer(index, self.merged, themes, budget, allow_gc and not (self.level and not self.level['gc']),
                                   skip=self.skip, ban=ban, avoid=bits)
        self.mask = self.scorer.mask
        self.theme = theme or ''
        self.asked = self.theme
        self.shown_name = ''
        self.score = {}
        self.lift = {}
        self.neighbors = []
        self.pending = False
        self.source = 'local'
        self.data = None
        self.themes = []
        self.decks = 0
        self._load(wait)

    # ------------------------------------------------------------ dados
    def _load(self, wait):
        until = time.monotonic() + wait

        def left():
            return max(until - time.monotonic(), 0.0)

        pages = [(name, '') for name in self.names]
        slug = self.level['slug'] if self.level else ''
        narrow = [part for part in (self.theme, slug + '/' + self.theme if slug and self.theme else slug) if part]
        base = usage.commander(pages, wait=0.0 if narrow and len(pages) == 1 else left())
        if len(pages) == 1:
            # Pede tudo de uma vez: a fila busca uma por uma enquanto a gente espera pela primeira
            for part in narrow:
                usage.commander(pages, theme=part)
        if narrow and not base and base.pending:
            base = usage.commander(pages, wait=left())
        self.pending = base.pending
        chain = []
        if base:
            chain.append(('', base.data))
            for part in narrow:
                page = usage.commander(pages, theme=part, wait=left())
                self.pending = self.pending or page.pending
                if page:
                    chain.append((part, page.data))
            if self.theme and not any(part == self.theme for part, _ in chain):
                self.theme = ''
            self.themes = [{'slug': item, 'name': name, 'decks': count}
                           for item, name, count in base.data.get('themes') or []]
            self.decks = base.data.get('decks') or 0
            self._blend(chain)
            return
        self.shown_decks = 0
        if self.theme and not base.pending:
            # Comandante sem pagina: os decks desse tema nas mesmas cores, com qualquer comandante
            page = usage.tag(self.theme, deckthemes.color_slug(self.merged['identity']), wait=left())
            self.pending = self.pending or page.pending
            if page:
                self.data = dict(page.data, types={}, curve={})
                self.source = 'tag'
                self.shown_decks = max((row[3] for row in page.data.get('cards') or []), default=0)
                return
        self.theme = ''
        data, names = neighbor_data(self.merged, self.index, self.skip)
        if data:
            self.data = data
            self.source = 'neighbors'
            self.neighbors = names

    def _blend(self, chain):
        """Junta as paginas do comandante, da mais geral para a mais especifica.

        O numero que aparece na tela e sempre o de uma pagina so (a mais especifica com SHOW_DECKS decks);
        a ordem das cartas usa a media: cada pagina puxada para a de cima quando tem poucos decks.
        """
        self.source = 'usage'
        solid = [pair for pair in chain if (pair[1].get('decks') or 0) >= SHOW_DECKS]
        self.shown_name, shown = solid[-1] if solid else chain[-1] if len(chain) == 1 else chain[-2]
        self.data = shown
        self.shown_decks = shown.get('decks') or 0
        if len(chain) == 1:
            return
        first = None
        estimate, first_guess, rare = {}, {}, {}
        for _, data in chain:
            decks = data.get('decks') or 0
            here, least = deckthemes.shares(data)
            if first is None:
                estimate, first, rare = dict(here), here, least
                continue
            weight = decks / (decks + PRIOR_DECKS)
            tags = {row[0]: row[1] for row in data.get('cards') or []}
            for name in here:
                if name not in estimate:
                    estimate[name] = first_guess[name] = rare.get(tags[name], 0.0)
            for name in set(estimate) | set(here):
                above = estimate.get(name, 0.0)
                estimate[name] = weight * here.get(name, above * ABSENT) + (1 - weight) * above
        for name, use in estimate.items():
            record = played.find(self.index, name)
            if record is None:
                continue
            lift = use - first.get(name, first_guess.get(name, 0.0))
            self.lift[record[S.R_ID]] = (use, first.get(name))   # None: fora das mais usadas do comandante
            self.score[record[S.R_ID]] = use + LIFT_WEIGHT * max(-0.3, min(lift, 0.4))
        # Cartas das outras paginas que a mostrada nao traz: entram no fim, com o numero da pagina delas
        self.others = [(name, data) for name, data in chain if data is not shown]

    def plan_name(self):
        return deckthemes.describe(self.theme)['name'] if self.theme else ''

    # ----------------------------------------------------------- motivos
    def use_label(self, percent):
        if self.source == 'neighbors':
            return '%d%% dos decks parecidos' % percent
        if self.source == 'tag':
            return '%d%% dos decks do tema' % percent
        return '%d%% dos decks' % percent

    def use_title(self, percent, decks):
        if self.source == 'neighbors':
            return 'Em %d%% dos decks de comandantes parecidos (%s)' % (percent, ', '.join(self.neighbors[:4]))
        if self.source == 'tag':
            return 'Em %d%% dos decks de %s nas mesmas cores, com qualquer comandante' % (percent, self.plan_name())
        total = played.thousands(self.shown_decks) if self.shown_decks else ''
        return 'Em %d%% dos %s decks de %s%s' % (percent, total, self.short, self.which()) if total \
            else 'Em %d%% dos decks de %s%s' % (percent, self.short, self.which())

    def which(self):
        """De quais decks e o numero mostrado: ' com o plano Fadas, na mesa Forte'."""
        parts = []
        if self.theme and self.shown_name.split('/')[-1] == self.theme:
            parts.append(' com o plano ' + self.plan_name())
        if self.level and self.shown_name.split('/')[0] == self.level['slug']:
            parts.append(' na mesa ' + self.level['name'])
        return ','.join(parts)

    def summary(self):
        """O que o navegador mostra sobre a origem das sugestoes."""
        if self.source == 'usage':
            text = 'Sugestões pelas cartas mais usadas nos %s decks de %s%s.' % (
                played.thousands(self.shown_decks), self.short, self.which())
            if self.pending and (self.asked or self.level):
                text += ' Ainda buscando os decks desse plano e desse nível.'
            elif self.asked and not self.theme:
                text += ' Não há decks o bastante do plano escolhido.'
        elif self.source == 'tag':
            text = ('Ainda não há decks de %s na fonte. A base são os decks de %s nas mesmas cores, com qualquer comandante, '
                    'mais o que o texto dele pede.' % (self.short, self.plan_name()))
        elif self.source == 'neighbors':
            text = ('Ainda não há dados de uso de %s. A base vem dos comandantes mais parecidos nas mesmas cores '
                    '(%s) e o tema vem do texto dele.' % (self.short, ', '.join(self.neighbors[:4])))
        elif self.pending:
            text = 'Buscando os dados de uso de %s. Por enquanto as sugestões vêm do texto dele.' % self.short
        else:
            text = ('Sem dados de uso de %s agora. As sugestões vêm do texto dele e das cartas mais usadas '
                    'no Commander nas cores do deck.' % self.short)
        return {
            'source': self.source, 'pending': self.pending, 'text': text, 'decks': self.shown_decks,
            'usual': self.usual_roles(), 'floors': self.floors(), 'lands': self.lands(),
            'theme': self.theme, 'themes': self.themes[:12], 'neighbors': self.neighbors[:6],
            'level': self.level['id'] if self.level else 0, 'avoid': sorted(self.avoid),
            'credit': usage.credit() if self.source in ('usage', 'neighbors', 'tag') else None,
        }

    def usual_roles(self):
        """Quantas cartas de cada funcao um deck medio deste comandante tem ({} sem dado solido).

        Serve para a tela comparar o deck com o que se joga de verdade com o comandante,
        em vez de um limite fixo: {'ramp': 15, 'draw': 9, 'removal': 6, 'wipe': 1, 'protection': 4}.
        """
        spells, spell_total = self._spells()
        return {role: int(round(amount)) for role, amount in expected_roles(self, spells, spell_total).items()}

    def floors(self):
        """O minimo de cada funcao que a lista pronta deste comandante garante: {'ramp': 9, 'draw': 8, ...}."""
        spells, spell_total = self._spells()
        return role_floors(self, spells, spell_total)

    def lands(self):
        """Quantos terrenos a lista pronta leva: a media dos decks do comandante e mais LANDS_MORE, dentro da faixa aceita."""
        types = (self.data or {}).get('types') or {}
        total = types.get('land') or LANDS_DEFAULT
        if (self.merged.get('cmc') or 0) >= 6 and not types.get('land'):
            total += 1
        low, high = lands_range(self)
        return max(low, min(total if self.fast_table() or not types.get('land') else max(total, min(total + LANDS_MORE, LANDS_GOOD)), high))

    def fast_table(self):
        """Mesa de nivel 4 ou mais: listas enxutas, que vencem por combo."""
        return bool(self.level and self.level['id'] >= 4)

    def _spells(self):
        spells = [{'record': record, 'use': use, 'tag': tag} for record, use, _, _, tag in self.pool()
                  if not record[S.R_FLAGS] & S.F_LAND]
        return spells, self.size - self.lands()

    # ------------------------------------------------------------- cartas
    def pool(self):
        """Cartas com dado de uso, permitidas pelas opcoes: [(registro, uso, sinergia, decks, etiqueta)]."""
        if not self.data:
            return []
        if getattr(self, '_pool', None) is None:
            cards = played.commander_cards(self.index, self.data, self.mask, self.skip)
            if self.score:
                have = {item[0][S.R_ID] for item in cards}
                for _, data in reversed(self.others):
                    for item in played.commander_cards(self.index, data, self.mask, self.skip):
                        if item[0][S.R_ID] not in have:
                            have.add(item[0][S.R_ID])
                            use = self.lift.get(item[0][S.R_ID], (0.0, 0.0))[0]
                            cards.append((item[0], use, item[2], 0, item[4]))
                cards.sort(key=lambda item: (-self.score.get(item[0][S.R_ID], item[1]), item[0][S.R_NAME]))
            self._pool = [item for item in cards if self.scorer.allowed(item[0])]
        return self._pool

    def rank_of(self, record, use=None):
        """Nota da carta para a ordem de escolha: uso no plano, mais o quanto ela e mais jogada nele."""
        value = self.score.get(record[S.R_ID])
        if value is not None:
            return value
        return use if use is not None else 0.05 * S.popularity(record[S.R_RANK])

    def roles_of(self, record, tag=''):
        """Funcoes da carta, so pelo texto dela (cards.funcoes, gravado no indice): o mesmo numero do Medico."""
        roles = [role for role in S.ROLE_ORDER if record[S.R_ROLES] & ROLE_BITS[role]]
        return roles


# --------------------------------------------------------------- vizinhos

_neighbor_cache = {}


def _style_weight(mine, other):
    """Quanto dois comandantes pedem o mesmo tipo de deck (0 a ~1.5), pelos estilos e tribos."""
    a = {theme: points for theme, points in mine['scores'].items() if theme not in S.SOFT_THEMES}
    b = {theme: points for theme, points in other['scores'].items() if theme not in S.SOFT_THEMES}
    dot = sum(a[theme] * b[theme] for theme in a if theme in b)
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    weight = 0.1 + (dot / norm if norm else 0.0)
    mine_tribes, other_tribes = set(mine.get('tribes') or ()), set(other.get('tribes') or ())
    if mine_tribes & other_tribes:
        weight += 0.5
    elif mine_tribes or other_tribes:
        weight *= 0.6  # um lidera uma tribo e o outro nao: as cartas de tribo nao servem
    return weight


def neighbor_data(entry, index, skip=()):
    """Uso medio dos comandantes guardados mais parecidos (mesmas cores): (dados, nomes) ou (None, [])."""
    key = (entry['name'], entry['identity'], tuple(sorted(entry['scores'].items())))
    hit = _neighbor_cache.get(key)
    now = time.time()
    if hit and now - hit[0] < NEIGHBOR_CACHE_SECONDS:
        return hit[1], hit[2]

    by_name = commanders.get_index()['by_name']
    rows = CardUsage.objects.filter(kind=CardUsage.COMMANDER, status=CardUsage.OK).exclude(
        key__contains='/').values_list('id', 'name')
    found = []
    for row_id, name in rows:
        other = by_name.get((name or '').lower())
        if other is None or other['identity'] != entry['identity']:
            continue
        if played.front(other['name']).lower() in skip:
            continue
        found.append((_style_weight(entry, other), other['name'], row_id))
    found.sort(key=lambda item: (-item[0], item[1]))
    found = found[:NEIGHBORS]
    result = (None, [])
    if len(found) >= NEIGHBOR_MIN:
        payloads = dict(CardUsage.objects.filter(id__in=[row_id for _, _, row_id in found]).values_list('id', 'payload'))
        total = sum(weight for weight, _, _ in found)
        shares, tags = {}, {}
        types, curve = {}, {}
        for weight, _, row_id in found:
            data = payloads.get(row_id) or {}
            for name, tag, decks, potential, _ in data.get('cards') or []:
                shares[name] = shares.get(name, 0.0) + weight * played.share(decks, potential)
                tags.setdefault(name, tag)
            for kind, amount in (data.get('types') or {}).items():
                types[kind] = types.get(kind, 0.0) + weight * amount
            for cost, amount in (data.get('curve') or {}).items():
                curve[cost] = curve.get(cost, 0.0) + weight * amount
        cards = [[name, tags[name], int(round(value / total * 1000)), 1000, None]
                 for name, value in shares.items() if value / total >= NEIGHBOR_CARD_MIN]
        if cards:
            result = ({
                'v': usage.PAYLOAD_VERSION, 'name': entry['name'], 'decks': 0, 'rank': None,
                'types': {kind: int(round(amount / total)) for kind, amount in types.items()},
                'curve': {cost: int(round(amount / total)) for cost, amount in curve.items()},
                'themes': [], 'similar': [], 'cards': cards,
            }, [played.front(name) for _, name, _ in found])
    if len(_neighbor_cache) > 200:
        _neighbor_cache.clear()
    _neighbor_cache[key] = (now, result[0], result[1])
    return result


# ----------------------------------------------------------------- pecas

def _item(plan, record, use=None, gain=None, decks=0, tag='', quantity=1, extra_why=()):
    """Uma carta escolhida, com os motivos: dicionario que `present` transforma em resposta."""
    strength, why = plan.scorer.synergy(record)
    return {
        'record': record, 'strength': strength, 'why': why, 'qty': quantity,
        'use': use, 'gain': gain, 'decks': decks, 'tag': tag, 'extra': list(extra_why),
    }


def _local_item(plan, ranked_item, quantity=1):
    record, strength, why = ranked_item[0], ranked_item[1], ranked_item[2]
    return {'record': record, 'strength': strength, 'why': why, 'qty': quantity,
            'use': None, 'gain': None, 'decks': 0, 'tag': '', 'extra': []}


def present(plan, items):
    """Itens -> dicionarios para o navegador (o formato de synergy.card_payload, com o uso)."""
    ids = [item['record'][S.R_ID] for item in items]
    rows = {row['id']: row for row in Card.objects.filter(id__in=ids).values(
        'id', 'mana_cost', 'type_line', 'image_normal')}
    cards = []
    for item in items:
        record = item['record']
        row = rows.get(record[S.R_ID])
        if not row:
            continue
        payload = S.card_payload(record, row, item['strength'], item['why'])
        roles = plan.roles_of(record, item.get('tag') or '')
        if 'ramp' in roles and 'ramp' not in payload['roles']:
            payload['roles'] = payload['roles'] + ['ramp']
            if S.ROLE_LABELS['ramp'] not in payload['why']:
                payload['why'] = (payload['why'] + [S.ROLE_LABELS['ramp']])[:4]
        # O estilo "Ramp" do comandante casa com tudo que fala de mana: num terreno comum
        # ou numa carta que nao acelera, a etiqueta so confunde
        if record[S.R_FLAGS] & S.F_LAND:
            payload['why'] = [label for label in payload['why'] if label not in MANA_STYLE_LABELS]
        elif 'ramp' not in roles:
            payload['why'] = [label for label in payload['why'] if label != S.ROLE_LABELS['ramp']]
        used = []
        if item['use'] is not None and not item['decks'] and plan.lift:
            # A pagina do plano nem traz a carta: o numero e o dos decks do comandante em geral
            before = plan.lift.get(record[S.R_ID], (0, None))[1]
            if before:
                used.append('%d%% de todos os decks' % played.percent(before))
        elif item['use'] is not None:
            percent = played.percent(item['use'])
            payload['use'] = percent
            payload['useTitle'] = plan.use_title(percent, item['decks'])
            used.append(plan.use_label(percent))
            if item['gain'] is not None:
                gain = int(round(item['gain'] * 100))
                payload['gain'] = gain
                if gain >= 5:
                    used.append('+%d%% sinergia' % gain)
            payload['why'] = [label for label in payload['why'] if label != 'Muito usada']
        payload['used'] = used + item['extra']
        payload['qty'] = item['qty']
        for key in ('reason', 'lock'):
            if item.get(key):
                payload[key] = item[key]
        cards.append(payload)
    return cards


# ------------------------------------------------------------ lista pronta

def _curve_caps(data, spell_total):
    """Teto de cartas por custo, pela curva media dos decks do comandante."""
    curve = data.get('curve') or {}
    if not curve:
        return dict(S.CURVE_CAPS)
    caps = {}
    for cost, amount in curve.items():
        try:
            slot = min(int(cost), 7)
        except ValueError:
            continue
        caps[slot] = caps.get(slot, 0) + amount
    scale = spell_total / max(sum(caps.values()), 1)
    return {slot: int(round(caps.get(slot, 0) * scale)) + CURVE_SLACK[slot] for slot in range(8)}


def _type_caps(data):
    """Teto por tipo de carta, pela composicao media dos decks do comandante."""
    types = data.get('types') or {}
    caps = {}
    for name, bit in TYPE_BITS:
        if name in types:
            caps[bit] = types[name] + max(3, int(round(types[name] * 0.3)))
    return caps


def _kind_bit(record):
    flags = record[S.R_FLAGS]
    for _, bit in TYPE_BITS:
        if flags & bit:
            return bit
    return 0


def _land_fits(plan, record):
    """Terreno que busca tipos basicos so serve se algum deles e das cores do deck."""
    named = record[S.R_TYPES]
    return not named or any(color in plan.merged['identity'] for color in named)


def lands_range(plan):
    """Faixa de terrenos aceita para a lista deste comandante."""
    if plan.source == 'usage' and plan.shown_decks >= LANDS_TRUST_DECKS:
        return LANDS_RANGE_TRUSTED
    return LANDS_RANGE


def role_fill(plan, role, staples_only=False):
    """Cartas de uma funcao para completar cota ou secao quando os dados de uso acabam.

    Limpeza de mesa vai pela mais usada no formato dentro das cores (ver
    StrictScorer.role_score). Com `staples_only`, so as que todo mundo joga.
    """
    found = S.ranked(plan.scorer, role)
    if role == 'wipe':
        limit = WIPE_STAPLE_RANK if staples_only else WIPE_SHELF_RANK
        found = [item for item in found if item[0][S.R_RANK] and item[0][S.R_RANK] <= limit]
        if plan.data:
            # Com dado de uso, limpeza de tribo so vale se os decks do comandante a jogam (ai ela tem numero)
            traits = plan.index.get('traits') or {}
            found = [item for item in found if not traits.get(item[0][S.R_ID], 0) & S.T_TRIBAL_WIPE]
    return found


def role_floors(plan, spells, spell_total):
    """Piso de cada funcao para esta lista.

    Com a pagina do proprio comandante e decks o bastante, o piso acompanha o que
    esses decks jogam: a soma do uso das cartas de uma funcao e quantas cartas
    daquela funcao um deck medio tem. A pagina so traz as mais usadas, entao a soma
    e esticada ate o tamanho do deck (no maximo 1,5x).
    """
    from . import metas      # metas le o plano: importar no topo daria volta
    floors = dict(ROLE_FLOORS)
    expected = expected_roles(plan, spells, spell_total)
    if not expected:
        return floors
    for role, default in ROLE_FLOORS.items():
        amount = expected[role]
        # Limpeza e protecao: a segunda so entra por piso se um deck medio tem duas inteiras
        amount = int(amount) if role in ('wipe', 'protection') else int(round(amount))
        # Nunca abaixo do minimo do Medico (cards.metas): a lista recem-montada nao pode nascer com aviso
        floors[role] = max(ROLE_FLOORS_SOFT[role], min(default, amount), metas.minimo(int(round(expected[role]))))
    if floors.get('wipe') and expected['wipe'] < 1 and not _wipe_at_hand(plan, spells):
        # Os decks do comandante nao jogam limpeza e nas cores dele nao ha uma das que
        # todo mundo joga (verde puro): a lista sai sem, e o piso diz isso
        floors['wipe'] = 0
    return floors


def _wipe_at_hand(plan, spells):
    """Ha limpeza que a lista pronta aceitaria: uma que os decks do comandante jogam ou uma das de sempre nas cores."""
    for item in spells:
        if item['use'] >= FLOOR_MIN_USE and 'wipe' in plan.roles_of(item['record'], item['tag']):
            return True
    if getattr(plan, '_wipe_staple', None) is None:
        plan._wipe_staple = bool(role_fill(plan, 'wipe', staples_only=True))
    return plan._wipe_staple


def expected_roles(plan, spells, spell_total):
    """Quantas cartas de cada funcao um deck medio do comandante tem: {funcao: numero}, ou {} sem dado solido."""
    if not trusted(plan):
        return {}
    listed = sum(item['use'] for item in spells)
    if listed <= 0:
        return {}
    stretch = max(1.0, min(spell_total / listed, 1.5))
    expected = {role: 0.0 for role in S.ROLE_ORDER}
    for item in spells:
        for role in plan.roles_of(item['record'], item['tag']):
            expected[role] += item['use']
    return {role: amount * stretch for role, amount in expected.items()}


def trusted(plan):
    """Ha decks o bastante do proprio comandante para os numeros mandarem nas cotas."""
    return plan.source == 'usage' and plan.shown_decks >= FLOOR_TRUST_DECKS


def autobuild(plan):
    """Lista pronta: [item] somando `plan.size` cartas (99, ou 98 com dois comandantes)."""
    from .deckbuild import build
    return build(plan).all


# -------------------------------------------------------------- sugestoes

def _combos(plan, have_ids):
    """Cartas que andam junto com as que ja estao no deck.

    Devolve {id do registro: (bonus, motivo)} e pede, em segundo plano, as paginas
    das cartas do deck que ainda nao estao guardadas (as mais "da casa" primeiro).
    """
    if not have_ids:
        return {}, {}
    rows = list(Card.objects.filter(id__in=list(have_ids)[:150]).values('id', 'name', 'layout', 'type_line'))
    gains = {played.front(record[S.R_NAME]).lower(): gain for record, _, gain, _, _ in plan.pool()}
    rows = [row for row in rows if 'Basic' not in (row['type_line'] or '')]
    rows.sort(key=lambda row: -gains.get(played.front(row['name']).lower(), 0.0))
    deck_names = {played.front(row['name']).lower() for row in rows}

    bonus, strangers = {}, {}
    asked = 0
    for row in rows:
        key = usage.slug(row['name'], row['layout'])
        page = usage.cached(usage.CARD, key)
        if not page:
            if asked < COMBO_FETCH and page.status == 'none':
                usage.card(row['name'], row['layout'], wait=0)
                asked += 1
            continue
        source = played.front(row['name'])
        for name, tag, decks, potential, lift in page.data.get('cards') or []:
            share = played.share(decks, potential)
            if not lift or lift < COMBO_MIN_LIFT or share < COMBO_MIN_SHARE or decks < 50:
                continue
            record = played.find(plan.index, name)
            if record is None or played.front(record[S.R_NAME]).lower() in deck_names:
                continue
            if record[S.R_FLAGS] & S.F_LAND or not plan.scorer.allowed(record):
                continue
            value = min(lift, 8.0) / 8.0 * min(share / 0.3, 1.0)
            if value > bonus.get(record[S.R_ID], (0, ''))[0]:
                bonus[record[S.R_ID]] = (value, 'combina com %s que você já tem' % source)
                strangers[record[S.R_ID]] = record
    return bonus, strangers


def suggestions(plan, have_ids=()):
    """Sugestoes por secao, na ordem em que as cartas sao usadas com o comandante."""
    pool = plan.pool()
    in_pool = {record[S.R_ID] for record, *_ in pool}
    bonus, strangers = _combos(plan, have_ids)
    sections = []
    for category in S.CATEGORIES:
        cid = category['id']
        chosen = []
        for record, use, gain, decks, tag in pool:
            flags = record[S.R_FLAGS]
            roles = plan.roles_of(record, tag)
            if cid == 'land':
                if not flags & S.F_LAND or flags & S.F_BASIC or not _land_fits(plan, record):
                    continue
                value = use
            elif flags & S.F_LAND:
                continue
            elif cid == 'synergy':
                if roles:
                    continue
                value = plan.rank_of(record, use) + GAIN_WEIGHT * max(gain, 0.0)
            else:
                if cid not in roles:
                    continue
                value = plan.rank_of(record, use)
            extra = []
            boost = bonus.get(record[S.R_ID])
            if boost:
                value += 0.25 * boost[0]
                extra.append(boost[1])
            chosen.append((value, _item(plan, record, use, gain, decks, tag, extra_why=extra)))
        if cid != 'land':
            # Carta fora da pagina do comandante, mas que anda junto com o que ja esta no deck
            for record_id, record in strangers.items():
                if record_id in in_pool:
                    continue
                roles = plan.roles_of(record)
                if (cid == 'synergy' and roles) or (cid != 'synergy' and cid not in roles):
                    continue
                boost = bonus[record_id]
                chosen.append((0.25 * boost[0], _item(plan, record, extra_why=[boost[1]])))
        chosen.sort(key=lambda pair: (-pair[0], pair[1]['record'][S.R_NAME]))
        items = [item for _, item in chosen]

        size = S.SECTION_SIZES[cid]
        known = len(items)
        if len(items) < size:
            have = {item['record'][S.R_ID] for item in items}
            local = role_fill(plan, cid)
            if cid == 'synergy' and len(local) < size:
                local = local + [entry for entry in S.goodstuff(plan.scorer)
                                 if not entry[0][S.R_ROLES] & ALL_ROLE_BITS]
            for ranked_item in local:
                if len(items) >= size:
                    break
                if ranked_item[0][S.R_ID] in have:
                    continue
                have.add(ranked_item[0][S.R_ID])
                items.append(_local_item(plan, ranked_item))
        sections.append({
            'id': cid, 'name': category['name'], 'icon': category['icon'], 'target': category['target'],
            'desc': category['desc'], 'total': len(items), 'known': min(known, size),
            'cards': present(plan, items[:size]),
        })
    return sections


def search(plan, query, limit=12):
    """Busca por nome dentro das cores do deck, com o numero de uso de quem tem."""
    found = S.search_cards(plan.scorer, query, limit)
    # PORTUGUES: as cartas com esse nome em portugues entram junto; o nome exato, na frente
    close = {name: place for place, name in portugues.names_en(query)}
    if close:
        have = {card['name'] for card in found}
        extra = [item for item in plan.scorer.pool() if item[0][S.R_NAME] in close and item[0][S.R_NAME] not in have]
        extra.sort(key=lambda item: (close[item[0][S.R_NAME]], -item[3]))
        typed = query.strip().lower()
        found += S.present(extra[:limit])
        found.sort(key=lambda card: 0 if card['name'].lower() == typed or close.get(card['name']) == 0
                   else 2 if card['name'] not in have and close[card['name']] > 1 else 1)
        found = found[:limit]
    if not found:       # "Voce quis dizer": so cartas que cabem no deck
        names = {item[0][S.R_NAME]: item for item in plan.scorer.pool()}
        found = S.present([names[name] for name in typo.closest(query, 6, names)])
        for card in found:
            card['maybe'] = True
    for card in found:
        card['pt'] = portugues.name_by_english(card['name'])
    by_id = {record[S.R_ID]: (record, use, gain, decks, tag) for record, use, gain, decks, tag in plan.pool()}
    for card in found:
        hit = by_id.get(card['id'])
        card['used'] = []
        if hit:
            percent = played.percent(hit[1])
            card['use'] = percent
            card['useTitle'] = plan.use_title(percent, hit[3])
            card['used'] = [plan.use_label(percent)]
    return found
