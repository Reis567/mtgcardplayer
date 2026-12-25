"""ASSISTENTES: efeitos simples que a mesa sabe aplicar depois que o jogador confirma.

So entra aqui o efeito cuja frase INTEIRA diz exatamente o que acontece, sem escolha que a
mesa nao conheca: comprar N, ganhar ou perder N de vida, triturar N, gerar mana para a reserva,
por ou tirar marcador da propria permanente, cada oponente perde N de vida (ou leva N de dano),
criar ficha (as de nome conhecido e as "N/N cor Tipo creature token"), marcador em cada criatura
sua, subir o nivel da Classe, desvirar ou transformar a propria permanente, exilar o topo da
biblioteca, virar o monarca, energia e experiencia. Qualquer outra frase no mesmo efeito
("target player...", "search your library...") e o efeito inteiro fica so anunciado: o jogador
resolve a mao, como sempre.

Tres tipos de efeito nao sao aplicados pelo servidor:
    na tela     vidência e proliferar: a tela abre a janela de sempre (CLIENT_KINDS)
    a mao       descartar: quem escolhe a carta e o jogador; a mesa so lembra (HAND_KINDS)

Sem Django. Usado pelas habilidades ativadas (abilities.py) e pelos gatilhos (triggers.py).
"""
import re
from dataclasses import dataclass, replace

from .reader import NUMBER, number, sentences
from .sources import EFFECTS as MANA_EFFECTS

DRAW = 'draw'
GAIN = 'gain'
LOSE = 'lose'
MILL = 'mill'
MANA = 'mana'
COUNTER = 'counter'      # marcador na propria permanente (amount negativo tira)
SCRY = 'scry'            # so anunciado com atalho: a mesa abre a vidência de sempre
OPP_LOSE = 'opp_lose'    # cada oponente perde N de vida (word='damage': leva N de dano)
TOKEN = 'token'          # cria `amount` fichas descritas em `token`
LEVEL = 'level'          # Classe: passa para o nivel `amount`
PROLIFERATE = 'proliferate'   # a tela abre o proliferar de sempre
UNTAP_SELF = 'untap_self'
TRANSFORM = 'transform'
COUNTER_EACH = 'counter_each'   # marcador em cada criatura (word: 'creature', 'other creature', subtipo)
EXILE_TOP = 'exile_top'  # exila as `amount` cartas do topo da propria biblioteca
DISCARD = 'discard'      # a mao: o jogador escolhe o que descarta
MONARCH = 'monarch'
NAMED = 'named'          # marcador do jogador (word: 'energy' | 'experience')
PLAYER_LOSE = 'player_lose'   # um jogador escolhido perde N de vida (word='damage': leva N de dano)
PLAYER_GAIN = 'player_gain'   # um jogador escolhido ganha N de vida
# Quem pode ser o jogador de PLAYER_LOSE / PLAYER_GAIN (campo `who`):
ANY_PLAYER = 'player'    # "target player": qualquer jogador vivo
OPPONENT = 'opponent'    # "target opponent"
ANY_TARGET = 'any'       # "any target": a mesa aplica quando o alvo e um jogador
THAT_PLAYER = 'that'     # "that player": o jogador do acontecimento que disparou o gatilho
SEARCH = 'search'        # buscar `amount` cartas `word` na biblioteca e por em `dest`; a tela guia a busca
CLIENT_KINDS = (SCRY, PROLIFERATE, SEARCH)
HAND_KINDS = (DISCARD,)

COUNTER_KIND = r'(\+\d/\+\d|-\d/-\d|[a-z]+(?:-[a-z]+)?)'


@dataclass(frozen=True)
class Effect:
    kind: str
    amount: int = 0
    counter: str = ''        # COUNTER: tipo do marcador ('+1/+1', 'charge', 'loyalty'...)
    options: tuple = ()      # MANA: cada jeito de gerar (tuplas de tipos de mana)
    optional: bool = False   # "you may ..."
    word: str = ''           # variante do tipo (ver cada tipo)
    token: tuple = ()        # TOKEN: pares (campo, valor) do pedido de criar ficha
    who: str = ''            # efeito em um jogador escolhido: ANY_PLAYER, OPPONENT, ANY_TARGET, THAT_PLAYER
    dest: str = ''           # SEARCH: para onde vai a carta buscada ('hand', 'battlefield', 'tapped', 'top')
    most: int = -1           # SEARCH: valor de mana maximo da carta buscada (-1 = o texto nao limita)

    def as_dict(self):
        out = {'kind': self.kind, 'amount': self.amount}
        if self.counter:
            out['counter'] = self.counter
        if self.options:
            out['options'] = [list(option) for option in self.options]
        if self.optional:
            out['optional'] = True
        if self.word:
            out['word'] = self.word
        if self.token:
            out['token'] = dict(self.token)
        if self.who:
            out['who'] = self.who
        if self.dest:
            out['dest'] = self.dest
        if self.most >= 0:
            out['most'] = self.most
        return out

    @classmethod
    def from_dict(cls, raw):
        """O contrario de as_dict (os lembretes guardam os efeitos assim). None se nao for um efeito."""
        if not isinstance(raw, dict) or not isinstance(raw.get('kind'), str):
            return None
        try:
            amount = int(raw.get('amount') or 0)
        except (TypeError, ValueError):
            return None
        token = raw.get('token') if isinstance(raw.get('token'), dict) else {}
        options = raw.get('options') if isinstance(raw.get('options'), (list, tuple)) else ()
        return cls(raw['kind'], amount, str(raw.get('counter') or ''),
                   tuple(tuple(option) for option in options if isinstance(option, (list, tuple))),
                   raw.get('optional') is True, str(raw.get('word') or ''),
                   tuple(sorted((str(key), value) for key, value in token.items())), str(raw.get('who') or ''),
                   str(raw.get('dest') or ''), raw['most'] if isinstance(raw.get('most'), int) else -1)


def _n(match, group=1):
    return number(match.group(group))


# ---------------------------------------------------------------- fichas
# Fichas de nome conhecido: (tipo, texto). As mesmas da mesa (KNOWN_TOKENS no game.html).
NAMED_TOKENS = {
    'Treasure': ('Artifact', '{T}, Sacrifice this artifact: Add one mana of any color.'),
    'Food': ('Artifact', '{2}, {T}, Sacrifice this artifact: You gain 3 life.'),
    'Clue': ('Artifact', '{2}, Sacrifice this artifact: Draw a card.'),
    'Blood': ('Artifact', '{1}, {T}, Discard a card, Sacrifice this artifact: Draw a card.'),
    'Map': ('Artifact', '{1}, {T}, Sacrifice this artifact: Target creature you control explores. Activate only as a sorcery.'),
    'Powerstone': ('Artifact', "{T}: Add {C}. This mana can\u2019t be spent to cast a nonartifact spell."),
    'Gold': ('Artifact', 'Sacrifice this artifact: Add one mana of any color.'),
    'Junk': ('Artifact', '{T}, Sacrifice this artifact: Exile the top card of your library. You may play that card this turn. Activate only as a sorcery.'),
    'Lander': ('Artifact', '{2}, {T}, Sacrifice this artifact: Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.'),
}
_COLOR_LETTERS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G', 'colorless': 'C'}
_COLORS = r'colorless|(?:white|blue|black|red|green)(?: and (?:white|blue|black|red|green))*'
_TOKEN_KEYWORD = (r'(?:flying|haste|trample|vigilance|lifelink|deathtouch|reach|menace|defender|first strike|'
                  r'double strike|hexproof|indestructible|flash|prowess)')
_TOKEN_NAMED = re.compile(r'(?i:create) (%s) (tapped )?(%s) tokens?' % (NUMBER, '|'.join(NAMED_TOKENS)))
_TOKEN_CREATURE = re.compile(
    r"(?i:create) (%s) (tapped )?(\d+)/(\d+) (%s) ((?:[A-Z][A-Za-z'-]+ )+?)((?:artifact |enchantment )*)creature tokens?"
    r'(?: with (%s(?:, %s)*(?:,? and %s)?))?' % (NUMBER, _COLORS, _TOKEN_KEYWORD, _TOKEN_KEYWORD, _TOKEN_KEYWORD))


def _token(name, type_line, power='', toughness='', colors='', abilities='', tapped=False, row='creatures'):
    return tuple(sorted({
        'token_name': name, 'token_type': type_line, 'token_power': power, 'token_toughness': toughness,
        'token_colors': colors, 'token_abilities': abilities, 'is_tapped': bool(tapped), 'row': row,
    }.items()))


def _named_token(match):
    name = match.group(3)
    kind, text = NAMED_TOKENS[name]
    return Effect(TOKEN, _n(match), token=_token(name, '%s Token \u2014 %s' % (kind, name), colors='C', abilities=text,
                                                 tapped=match.group(2), row='enchantments'))


def _creature_token(match):
    count, tapped, power, toughness, colors, species, extra, keywords = match.groups()
    species = species.strip()
    letters = ''.join(_COLOR_LETTERS[word] for word in colors.split(' and '))
    kinds = ''.join(word.capitalize() + ' ' for word in extra.split())
    abilities = ''
    if keywords:
        words = [word.strip() for word in re.split(r',? and |, ', keywords) if word.strip()]
        abilities = ', '.join(words)
        abilities = abilities[:1].upper() + abilities[1:]
    return Effect(TOKEN, number(count), token=_token(
        species, '%sCreature Token \u2014 %s' % (kinds, species), power, toughness, letters, abilities, tapped))


def token_label(effect):
    """'2 fichas Treasure', 'ficha Zombie 2/2 (virada)'."""
    token = dict(effect.token)
    size = ' %s/%s' % (token['token_power'], token['token_toughness']) if token.get('token_power') != '' else ''
    many = effect.amount != 1
    tapped = (' (viradas)' if many else ' (virada)') if token.get('is_tapped') else ''
    return '%s %s%s%s' % ('%d fichas' % effect.amount if many else 'ficha', token.get('token_name', ''), size, tapped)


_ENERGY = re.compile(r'you get ((?:\{E\})+)', re.I)
# Busca na biblioteca: so a frase inteira, com o destino dito ("put it onto the battlefield tapped, then shuffle")
_SEARCH_KINDS = {
    'basic land': 'terreno básico', 'land': 'terreno', 'creature': 'criatura', 'artifact': 'artefato',
    'enchantment': 'encantamento', 'planeswalker': 'planeswalker', 'instant': 'mágica instantânea',
    'sorcery': 'feitiço', 'instant or sorcery': 'mágica instantânea ou feitiço',
    'artifact or enchantment': 'artefato ou encantamento',
}
_SEARCH = re.compile(
    r'(?i:search) your library for (an?|up to (?:one|two|three)) '
    r'((?:basic land|land|creature|artifact|enchantment|planeswalker|instant or sorcery|artifact or enchantment|instant|sorcery|'
    r'(?:basic )?[A-Z][a-z]+(?:, [A-Z][a-z]+)*(?:,? or [A-Z][a-z]+)?) )?cards?( with mana value (\d+) or less)?, '
    r'(?:reveal (?:it|them|that card|those cards), )?(?:put (?:it|them|that card|those cards) '
    r'(onto the battlefield tapped|onto the battlefield|into your hand), then shuffle|'
    r'then shuffle and put (?:that card|it) (on top))')
_SEARCH_DEST = {'onto the battlefield tapped': 'tapped', 'onto the battlefield': 'battlefield', 'into your hand': 'hand',
                'on top': 'top'}


def _search(match):
    count = match.group(1)
    amount = number(count.rsplit(' ', 1)[-1]) if count.startswith('up to') else 1
    return Effect(SEARCH, amount, word=(match.group(2) or 'card').strip(), optional=count.startswith('up to'),
                  dest=_SEARCH_DEST[match.group(5) or match.group(6)], most=int(match.group(4)) if match.group(4) else -1)


def search_label(effect):
    """'até 2 cartas de terreno básico', 'uma carta Island ou Swamp'."""
    what = _SEARCH_KINDS.get(effect.word)
    if effect.word == 'card':
        what = ''
    elif what:
        what = ' de ' + what
    else:
        basic = effect.word.startswith('basic ')
        names = (effect.word[6:] if basic else effect.word).replace(', or ', ' ou ').replace(' or ', ' ou ')
        what = (' de terreno básico ' if basic else ' ') + names
    if effect.most >= 0:
        what += ' de valor de mana até %d' % effect.most
    if effect.amount == 1:
        return ('até uma carta%s' if effect.optional else 'uma carta%s') % what
    return 'até %d cartas%s' % (effect.amount, what)


def _patterns(target):
    return (
        (_SEARCH, _search),
        (_TOKEN_NAMED, _named_token),
        (_TOKEN_CREATURE, _creature_token),
        (re.compile(r'investigate', re.I),
         lambda m: Effect(TOKEN, 1, token=_token('Clue', 'Artifact Token \u2014 Clue', colors='C',
                                                 abilities=NAMED_TOKENS['Clue'][1], row='enchantments'))),
        (re.compile(r'~ deals (\d+) damage to each opponent', re.I),
         lambda m: Effect(OPP_LOSE, int(m.group(1)), word='damage')),
        (re.compile(r'each opponent loses (\d+) life', re.I), lambda m: Effect(OPP_LOSE, int(m.group(1)))),
        (re.compile(r'target (player|opponent) loses (\d+) life', re.I),
         lambda m: Effect(PLAYER_LOSE, int(m.group(2)), who=m.group(1).lower())),
        (re.compile(r'~ deals (\d+) damage to target (player|opponent)(?: or planeswalker)?', re.I),
         lambda m: Effect(PLAYER_LOSE, int(m.group(1)), word='damage', who=m.group(2).lower())),
        (re.compile(r'~ deals (\d+) damage to any target', re.I),
         lambda m: Effect(PLAYER_LOSE, int(m.group(1)), word='damage', who=ANY_TARGET)),
        (re.compile(r'target (player|opponent) gains (\d+) life', re.I),
         lambda m: Effect(PLAYER_GAIN, int(m.group(2)), who=m.group(1).lower())),
        (re.compile(r'(?i:put) (%s) %s counters? on each (other )?(creature|[A-Z][a-z]+) you control' % (NUMBER, COUNTER_KIND)),
         lambda m: Effect(COUNTER_EACH, _n(m), counter=m.group(2).lower(),
                          word=('other ' if m.group(3) else '') + m.group(4))),
        (re.compile(r'Level (\d+)'), lambda m: Effect(LEVEL, int(m.group(1)))),
        (re.compile(r'proliferate', re.I), lambda m: Effect(PROLIFERATE, 1)),
        (re.compile(r'untap ~', re.I), lambda m: Effect(UNTAP_SELF, 1)),
        (re.compile(r'transform ~', re.I), lambda m: Effect(TRANSFORM, 1)),
        (re.compile(r'exile the top card of your library', re.I), lambda m: Effect(EXILE_TOP, 1)),
        (re.compile(r'exile the top (%s) cards of your library' % NUMBER, re.I), lambda m: Effect(EXILE_TOP, _n(m))),
        (re.compile(r'discard (%s) cards?' % NUMBER, re.I), lambda m: Effect(DISCARD, _n(m))),
        (re.compile(r'you become the monarch', re.I), lambda m: Effect(MONARCH, 1)),
        (_ENERGY, lambda m: Effect(NAMED, m.group(1).count('{E}'), word='energy')),
        (re.compile(r'you get an experience counter', re.I), lambda m: Effect(NAMED, 1, word='experience')),
        (re.compile(r'(?:you )?draw (%s) cards?' % NUMBER, re.I), lambda m: Effect(DRAW, _n(m))),
        (re.compile(r'(?:you )?gain (\d+) life', re.I), lambda m: Effect(GAIN, int(m.group(1)))),
        (re.compile(r'(?:you )?lose (\d+) life', re.I), lambda m: Effect(LOSE, int(m.group(1)))),
        (re.compile(r'%s deals (\d+) damage to you' % target, re.I), lambda m: Effect(LOSE, int(m.group(1)), word='damage')),
        (re.compile(r'(?:you )?mill (%s) cards?' % NUMBER, re.I), lambda m: Effect(MILL, _n(m))),
        (re.compile(r'(?:you )?scry (\d+)', re.I), lambda m: Effect(SCRY, int(m.group(1)))),
        (re.compile(r'put (%s) %s counters? on %s' % (NUMBER, COUNTER_KIND, target), re.I),
         lambda m: Effect(COUNTER, _n(m), counter=m.group(2).lower())),
        (re.compile(r'remove (%s) %s counters? from %s' % (NUMBER, COUNTER_KIND, target), re.I),
         lambda m: Effect(COUNTER, -_n(m), counter=m.group(2).lower())),
    )


_PATTERNS = _patterns('~')
# "put a +1/+1 counter on it": so quando quem chama garante que "it" e a propria permanente
# (gatilho da propria carta). Em "whenever another creature enters, put a counter on it" nao e.
_PATTERNS_IT = _patterns('(?:~|it)')
# Frases que so dizem QUANDO a habilidade pode ser usada: nao mudam o efeito, viram aviso
TIMING = (
    (re.compile(r'Activate only as a sorcery', re.I), 'só no seu turno, como feitiço'),
    (re.compile(r'Activate only once each turn', re.I), 'só uma vez por turno'),
    (re.compile(r'Activate only during your turn', re.I), 'só no seu turno'),
    (re.compile(r'Activate only during your upkeep', re.I), 'só na sua manutenção'),
    (re.compile(r'Activate only as an instant', re.I), 'a qualquer momento em que você tenha prioridade'),
)
# Frases que poem uma condicao que a mesa nao confere: o efeito continua valendo, com o aviso.
# (Ficam fora de TIMING de proposito: o bot usa TIMING para saber o que pode ignorar.)
CONDITIONS = (
    re.compile(r'Activate only (?:if|when|while|during|after|before) .+', re.I),
)
# Frases que so limitam ou explicam, sem mudar o que a mesa aplica
EXTRA_NOTES = (
    (re.compile(r'This ability triggers only once each turn', re.I), 'só uma vez por turno'),
    (re.compile(r'Do this only once each turn', re.I), 'só uma vez por turno'),
)
# Depois de exilar o topo da biblioteca: a permissao de jogar a carta e so um aviso
_PLAY_EXILED = (
    (re.compile(r'You may play (?:that card|it) this turn', re.I), 'você pode jogar a carta exilada neste turno'),
    (re.compile(r'Until end of turn, you may play that card', re.I), 'você pode jogar a carta exilada neste turno'),
    (re.compile(r'Until the end of your next turn, you may play that card', re.I),
     'você pode jogar a carta exilada até o fim do seu próximo turno'),
    (re.compile(r'You may play that card until the end of your next turn', re.I),
     'você pode jogar a carta exilada até o fim do seu próximo turno'),
)
# "that player": so vale quando quem chama garante que o acontecimento tem um jogador (gatilho de
# "an opponent draws", "a player casts", "each opponent's upkeep")
_THAT_PLAYER = (
    (re.compile(r'that player loses (\d+) life', re.I), lambda m: Effect(PLAYER_LOSE, int(m.group(1)), who=THAT_PLAYER)),
    (re.compile(r'~ deals (\d+) damage to that player', re.I),
     lambda m: Effect(PLAYER_LOSE, int(m.group(1)), word='damage', who=THAT_PLAYER)),
)
_AND = re.compile(r',? and |, then |, ')
_MAY = re.compile(r'^you may ', re.I)
_IF = re.compile(r'^if [^,]+, ', re.I)


def _one(clause, it_is_self=False, that_player=False):
    """Uma oracao -> Effect ou None."""
    clause = clause.strip()
    optional = False
    if _MAY.match(clause):
        optional = True
        clause = _MAY.sub('', clause)
    for pattern, build in (_PATTERNS_IT if it_is_self else _PATTERNS) + (_THAT_PLAYER if that_player else ()):
        match = pattern.fullmatch(clause)
        if match:
            effect = build(match)
            if effect.amount == 0 or effect.amount is None:
                return None
            if optional:
                effect = replace(effect, optional=True)
            return effect
    for key, pattern, build, note in MANA_EFFECTS:
        if note:
            continue   # "ou uma mana da cor escolhida": a mesa nao sabe a cor
        match = pattern.fullmatch(clause[:1].upper() + clause[1:])
        if match:
            produced = tuple(tuple(mana) for mana in build(match, {}) if mana)
            if not produced:
                return None   # "na identidade do comandante": depende da mesa, quem chama resolve
            return Effect(MANA, len(produced[0]), options=produced, optional=optional)
    return None


def _clauses(sentence, it_is_self=False, that_player=False):
    """Uma frase -> lista de Effect, ou None se algum pedaco nao for conhecido."""
    whole = _one(sentence, it_is_self, that_player)
    if whole is not None:
        return [whole]
    parts = [part for part in _AND.split(sentence) if part.strip()]
    if len(parts) < 2 or len(parts) > 3:
        return None
    found = [_one(part, it_is_self, that_player) for part in parts]
    if any(item is None for item in found):
        return None
    return found


def read(text, it_is_self=False, that_player=False):
    """Texto de um efeito -> {'effects': [Effect], 'notes': [avisos de quando usar], 'conditional': bool}.

    'effects' vazio: o texto nao e so de efeitos simples; nada e oferecido para aplicar.
    it_is_self: "it" no texto e a propria permanente (gatilho de "quando esta carta...").
    that_player: "that player" no texto e o jogador do acontecimento que disparou o gatilho.
    """
    effects = []
    notes = []
    conditional = False
    known = True
    for position, sentence in enumerate(sentences(text or '')):
        timing = next((label for pattern, label in TIMING + EXTRA_NOTES if pattern.fullmatch(sentence)), None)
        if timing:
            notes.append(timing)
            continue
        if any(pattern.fullmatch(sentence) for pattern in CONDITIONS):
            conditional = True
            notes.append('condição do texto: \u201c%s\u201d' % sentence)
            continue
        if effects and effects[-1].kind == EXILE_TOP:
            play = next((label for pattern, label in _PLAY_EXILED if pattern.fullmatch(sentence)), None)
            if play:
                notes.append(play)
                continue
        if position == 0 and _IF.match(sentence):
            conditional = True
            sentence = _IF.sub('', sentence)
        found = _clauses(sentence, it_is_self, that_player) if known else None
        if found is None:
            known = False
            continue
        effects.extend(found)
    if not known or not effects or all(effect.kind in HAND_KINDS for effect in effects):
        effects = []
    kinds = [effect.kind for effect in effects]
    if len(set(kinds)) != len(kinds) or kinds.count(MANA) > 1:
        effects = []   # o mesmo tipo duas vezes na mesma habilidade: melhor nao somar por conta propria
    return {'effects': effects, 'notes': notes, 'conditional': conditional and bool(effects)}


def describe(effect):
    """O efeito em portugues, para o botao e para o registro."""
    amount = abs(effect.amount)
    if effect.kind == DRAW:
        return 'comprar %d carta%s' % (amount, '' if amount == 1 else 's')
    if effect.kind == GAIN:
        return 'ganhar %d de vida' % amount
    if effect.kind == LOSE:
        return ('levar %d de dano' if effect.word == 'damage' else 'perder %d de vida') % amount
    if effect.kind == MILL:
        return 'triturar %d carta%s' % (amount, '' if amount == 1 else 's')
    if effect.kind == SCRY:
        return 'vidência %d' % amount
    if effect.kind == SEARCH:
        many = effect.amount != 1
        where = {'hand': 'na mão', 'battlefield': 'no campo', 'top': 'no topo dela, depois de embaralhar',
                 'tapped': 'no campo, viradas' if many else 'no campo, virada'}.get(effect.dest, 'no campo')
        return 'buscar %s na biblioteca e pôr %s' % (search_label(effect), where)
    if effect.kind == MANA:
        if len(effect.options) == 1:
            return 'gerar %s para a reserva' % ''.join('{%s}' % mana for mana in effect.options[0])
        return 'gerar mana para a reserva (você escolhe)'
    if effect.kind == COUNTER:
        name = counter_name(effect.counter)
        many = '' if amount == 1 else 'es'
        if effect.amount > 0:
            return 'pôr %d marcador%s %s nesta permanente' % (amount, many, name)
        return 'tirar %d marcador%s %s desta permanente' % (amount, many, name)
    if effect.kind == OPP_LOSE:
        if effect.word == 'damage':
            return 'causar %d de dano a cada oponente' % amount
        return 'cada oponente perde %d de vida' % amount
    if effect.kind == TOKEN:
        return 'criar %s' % token_label(effect)
    if effect.kind == LEVEL:
        return 'passar para o nível %d' % amount
    if effect.kind == PROLIFERATE:
        return 'proliferar'
    if effect.kind == UNTAP_SELF:
        return 'desvirar esta permanente'
    if effect.kind == TRANSFORM:
        return 'transformar esta permanente'
    if effect.kind == COUNTER_EACH:
        other = effect.word.startswith('other ')
        what = effect.word[6:] if other else effect.word
        if what == 'creature':
            where = 'cada outra criatura que você controla' if other else 'cada criatura que você controla'
        else:
            where = 'cada %s%s que você controla' % ('outro ' if other else '', what)
        return 'pôr %d marcador%s %s em %s' % (amount, '' if amount == 1 else 'es', counter_name(effect.counter), where)
    if effect.kind == EXILE_TOP:
        return 'exilar a carta do topo da sua biblioteca' if amount == 1 else \
            'exilar as %d cartas do topo da sua biblioteca' % amount
    if effect.kind == DISCARD:
        return 'descartar %d carta%s (você escolhe, à mão)' % (amount, '' if amount == 1 else 's')
    if effect.kind == MONARCH:
        return 'virar o monarca'
    if effect.kind in (PLAYER_LOSE, PLAYER_GAIN):
        whom = {ANY_PLAYER: 'um jogador', OPPONENT: 'um oponente', ANY_TARGET: 'um jogador (qualquer alvo)',
                THAT_PLAYER: 'aquele jogador'}.get(effect.who, 'um jogador')
        if effect.kind == PLAYER_GAIN:
            return '%s ganha %d de vida' % (whom, amount)
        if effect.word == 'damage':
            return 'causar %d de dano %s' % (amount, 'àquele jogador' if effect.who == THAT_PLAYER else 'a ' + whom)
        return '%s perde %d de vida' % (whom, amount)
    if effect.kind == NAMED:
        name = {'energy': 'de energia', 'experience': 'de experiência'}.get(effect.word, effect.word)
        return 'ganhar %d marcador%s %s' % (amount, '' if amount == 1 else 'es', name)
    return ''


def player_choices(who, seat, players, event_seat=None):
    """Assentos que podem ser o jogador de um efeito com `who`.

    players: [(assento, vivo)]; seat: quem aplica; event_seat: o jogador do acontecimento (THAT_PLAYER).
    """
    alive = [number for number, is_alive in players if is_alive]
    if who == THAT_PLAYER:
        return [event_seat] if event_seat in alive else []
    if who == OPPONENT:
        return [number for number in alive if number != seat]
    return alive


COUNTER_NAMES = {
    'loyalty': 'de lealdade', 'lore': 'de conhecimento', 'level': 'de nível', 'time': 'de tempo',
    'fade': 'de desvanecimento', 'age': 'de idade', 'charge': 'de carga', 'oil': 'de óleo',
    'quest': 'de missão', 'verse': 'de verso', 'storage': 'de armazenamento', 'defense': 'de defesa',
    'stun': 'de atordoamento', 'shield': 'de escudo', 'depletion': 'de esgotamento',
    'divinity': 'de divindade', 'fate': 'de destino', 'ice': 'de gelo', 'page': 'de página',
    'spore': 'de esporo', 'blood': 'de sangue', 'gold': 'de ouro', 'wish': 'de desejo', 'egg': 'de ovo',
    'brick': 'de tijolo', 'study': 'de estudo', 'bounty': 'de recompensa', 'finality': 'de finalidade',
    'flying': 'de voar', 'trample': 'de atropelar', 'lifelink': 'de vínculo com a vida',
    'deathtouch': 'de toque mortífero', 'hexproof': 'de resistência a magia', 'vigilance': 'de vigilância',
    'indestructible': 'de indestrutível', 'menace': 'de ameaçar', 'reach': 'de alcance',
    'first strike': 'de iniciativa', 'double strike': 'de golpe duplo',
}


def counter_name(kind):
    return COUNTER_NAMES.get(kind, kind)


__all__ = ['Effect', 'read', 'describe', 'counter_name', 'token_label', 'DRAW', 'GAIN', 'LOSE', 'MILL', 'MANA',
           'COUNTER', 'SCRY', 'OPP_LOSE', 'TOKEN', 'LEVEL', 'PROLIFERATE', 'UNTAP_SELF', 'TRANSFORM', 'COUNTER_EACH',
           'EXILE_TOP', 'DISCARD', 'MONARCH', 'NAMED', 'PLAYER_LOSE', 'PLAYER_GAIN', 'ANY_PLAYER', 'OPPONENT', 'ANY_TARGET',
           'THAT_PLAYER', 'player_choices', 'SEARCH', 'search_label', 'CLIENT_KINDS', 'HAND_KINDS', 'NAMED_TOKENS', 'TIMING',
           'CONDITIONS', 'COUNTER_KIND']
