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
from itertools import combinations_with_replacement

from .aims import aim_label, read_aim
from .reader import NUMBER, number, sentences
from .sources import EFFECTS as MANA_EFFECTS

DRAW = 'draw'
GAIN = 'gain'
LOSE = 'lose'
MILL = 'mill'
MANA = 'mana'
MOST_OPTIONS = 40      # quantos jeitos de gerar mana um efeito pode oferecer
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
# Efeitos em uma carta escolhida (campo `aim`: o texto do alvo, lido por aims.read_aim)
DESTROY = 'destroy'
EXILE = 'exile'          # word='until': volta quando a permanente que exilou sair do campo
BOUNCE = 'bounce'        # volta para a mao do dono
TAP = 'tap_it'
UNTAP = 'untap_it'
COUNTER_ON = 'counter_on'   # marcador no alvo
HIT = 'hit_it'           # `amount` de dano na carta escolhida
RECUR = 'recur'          # do cemiterio para `dest`
BLINK = 'blink'          # exila e devolve na hora
SAC_SELF = 'sac_self'    # sacrifica a propria permanente
PUMP = 'pump'            # ate o fim do turno: `size` ("+2/+0") e palavras (`words`). word: 'self', 'host' (a criatura
                         # encantada ou equipada), 'all' (todas as que casam com `aim`) ou '' (a escolhida)
COPY = 'copy'            # `amount` fichas de copia: word='self' (esta permanente) ou a carta escolhida
THAT_CARD = 'that card'  # `aim` de quem ja esta decidido: a carta do acontecimento ("whenever a creature enters, put a counter on it")
PUT = 'put'              # carta da propria mao para o campo (`dest`: 'battlefield' ou 'tapped')
SACRIFICE = 'sacrifice'  # sacrifica a permanente escolhida
ATTACH = 'attach'        # anexa a propria permanente a carta escolhida
SURVEIL = 'surveil'      # a tela abre a janela: topo ou cemiterio
PLAYER_COUNTER = 'player_counter'    # marcador em jogador: `word` 'poison' ou 'rad'; `who` escolhido ou `dest` ('each', 'each_opp')
PEOPLE = 'people'        # cada jogador (`dest`: 'each', 'each_opp' ou 'me') ou o escolhido (`who`) faz `word`: 'draw', 'mill',
                         # 'discard', 'discard_random', 'sacrifice' (uma permanente `aim`, a escolha dele), 'exile_grave' ou
                         # 'exile_top' (`words`: 'play' = eu posso jogar neste turno; 'keep' = por mais tempo)
CONTROL = 'control'      # toma o controle da escolhida: word 'eot' (ate o fim do turno), 'while' (enquanto esta permanente ficar) ou ''
PLAY_EXILED = 'play_exiled'    # jogar a carta exilada do outro (a mesa cria depois de exilar; ver PEOPLE 'exile_top')
SAME = 'that target'     # `aim` de quem segue o alvo do efeito de antes: "gain control of target creature. Untap that creature"
THIS_IN_GRAVE = 'this card from your graveyard'    # `aim` da propria carta que acabou de ir para o cemiterio
FIXED = (THAT_CARD, THIS_IN_GRAVE, SAME)                # alvos que o jogador nao escolhe
AIMED = (CONTROL, PUT, SACRIFICE, ATTACH, COPY, DESTROY, EXILE, BOUNCE, TAP, UNTAP, COUNTER_ON, HIT, RECUR, BLINK, PUMP)
ANY_CARD = 'target creature, planeswalker, or battle'   # a parte de "any target" que e carta
CLIENT_KINDS = (SCRY, SURVEIL, PROLIFERATE, SEARCH)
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
    aim: str = ''            # texto do alvo que e uma carta ("target creature you control")
    size: str = ''           # PUMP: "+2/+0"
    words: tuple = ()        # PUMP: palavras-chave ganhas, em ingles; COPY: 'haste', 'nonlegendary'
    linked: bool = False     # "If you do, ...": so vale se o efeito de antes foi feito
    per: str = ''            # `amount` vale para cada um destes, contados pela mesa na hora (ver read_per)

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
        if self.aim:
            out['aim'] = self.aim
        if self.size:
            out['size'] = self.size
        if self.words:
            out['words'] = list(self.words)
        if self.per:
            out['per'] = self.per
        if self.linked:
            out['linked'] = True
        return out

    @property
    def picks(self):
        """O jogador escolhe uma carta para este efeito? ("creatures you control get..." vale para todas)"""
        return bool(self.aim) and self.word != 'all' and self.aim not in FIXED and self.kind != PEOPLE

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
                   str(raw.get('dest') or ''), raw['most'] if isinstance(raw.get('most'), int) else -1,
                   str(raw.get('aim') or ''), str(raw.get('size') or ''),
                   tuple(str(word) for word in raw.get('words') or () if isinstance(raw.get('words'), (list, tuple))),
                   raw.get('linked') is True, str(raw.get('per') or ''))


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
                  r'double strike|hexproof|indestructible|flash|prowess|changeling|decayed|islandwalk|toxic \d+)')
_TOKEN_TEXT = r'"([^"]+)"'
_TOKEN_NAMED = re.compile(r'(?i:(?:you )?create) (%s) (tapped )?(%s) tokens?' % (NUMBER, '|'.join(NAMED_TOKENS)))
_TOKEN_CREATURE = re.compile(
    r"(?i:(?:you )?create) (%s) (tapped )?(\d+)/(\d+) (%s) ((?:[A-Z][A-Za-z'-]+ )+?)((?:artifact |enchantment )*)creature tokens?"
    r"(?: named ([A-Z][A-Za-z' ~-]+?))?"
    r'(?: with (?:(%s(?:, %s)*(?:,? and %s)?)(?: and %s)?|%s))?' % (
        NUMBER, _COLORS, _TOKEN_KEYWORD, _TOKEN_KEYWORD, _TOKEN_KEYWORD, _TOKEN_TEXT, _TOKEN_TEXT))
_TOKEN_HAS = re.compile(r'(?:It has|They have) %s' % _TOKEN_TEXT)
_EMBLEM = re.compile(r'you get an emblem with %s' % _TOKEN_TEXT, re.I)


def _token_text(text):
    """O texto entre aspas, com a ficha no lugar do ~ ('~ can't block.' -> 'This token can't block.')."""
    text = re.sub(r'^~|(?<=[.] )~', 'This token', (text or '').strip())
    return text.replace('~', 'this token')


def _emblem(match):
    return Effect(TOKEN, 1, word='emblem', token=_token('Emblema', 'Emblem', colors='C', abilities=match.group(1), row='enchantments'))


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
    count, tapped, power, toughness, colors, species, extra, named, keywords, said, only = match.groups()
    species = species.strip()
    letters = ''.join(_COLOR_LETTERS[word] for word in colors.split(' and '))
    kinds = ''.join(word.capitalize() + ' ' for word in extra.split())
    abilities = ''
    if keywords:
        words = [word.strip() for word in re.split(r',? and |, ', keywords) if word.strip()]
        abilities = ', '.join(words)
        abilities = abilities[:1].upper() + abilities[1:]
    if said or only:
        abilities = '\n'.join(part for part in (abilities, _token_text(said or only)) if part)
    return Effect(TOKEN, number(count), token=_token(
        (named or species), '%sCreature Token \u2014 %s' % (kinds, species), power, toughness, letters, abilities, tapped))


def token_label(effect):
    """'2 fichas Treasure', 'ficha Zombie 2/2 (virada)'."""
    token = dict(effect.token)
    if effect.word == 'emblem':
        return 'o emblema \u201c%s\u201d' % token.get('token_abilities', '')
    size = ' %s/%s' % (token['token_power'], token['token_toughness']) if token.get('token_power') != '' else ''
    many = effect.amount != 1
    tapped = (' (viradas)' if many else ' (virada)') if token.get('is_tapped') else ''
    return '%s %s%s%s' % ('%d fichas' % effect.amount if many else 'ficha', token.get('token_name', ''), size, tapped)


_ENERGY = re.compile(r'(?:you )?get ((?:\{E\})+)', re.I)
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


_AT = r'((?:up to one )?(?:another |other )?target [^.;:"]+?)'


def _aimed(kind, group=1, amount=1, **extra):
    """Monta o efeito em uma carta; None (texto) se o alvo nao for de um tipo que a mesa sabe conferir."""
    def build(match):
        words = match.group(group)
        aim = read_aim(words, that=True)      # "that player controls": _one confere se quem chama sabe quem e
        if aim is None or (aim.zone == 'graveyard') != (kind == RECUR or extra.get('word') == 'grave'):
            return None
        made = {name: value(match) if callable(value) else value for name, value in extra.items()}
        return Effect(kind, amount(match) if callable(amount) else amount, aim=words[:1].lower() + words[1:], **made)
    return build


def _hit(match):
    made = _aimed(HIT, group=2, amount=int(match.group(1)))(match)
    # dano so em criatura ou planeswalker (um "permanent" qualquer nao leva dano)
    if made is None or not all({'creature', 'planeswalker', 'battle'} & set(item) for item in read_aim(made.aim, that=True).items):
        return None
    return made


# ---------------------------------------------------------------- ate o fim do turno
KEYWORDS = {
    'flying': 'voar', 'trample': 'atropelar', 'haste': 'ímpeto', 'vigilance': 'vigilância', 'lifelink': 'vínculo com a vida',
    'deathtouch': 'toque mortífero', 'first strike': 'iniciativa', 'double strike': 'golpe duplo', 'reach': 'alcance',
    'menace': 'ameaçar', 'hexproof': 'resistência a magia', 'indestructible': 'indestrutível', 'shroud': 'manto',
    'defender': 'defensor', 'fear': 'medo', 'intimidate': 'intimidar', 'infect': 'infectar', 'wither': 'definhar',
    'skulk': 'esgueirar-se', 'prowess': 'destreza', 'flash': 'lampejo', 'islandwalk': 'travessia de ilhas',
    'swampwalk': 'travessia de pântanos', 'forestwalk': 'travessia de florestas',
    'unblockable': 'não pode ser bloqueada', 'creature': 'é criatura', 'saddled': 'está selada', 'regenerate': 'regenera',
}
_WORD = '(?:%s)' % '|'.join(word for word in KEYWORDS if word not in ('unblockable', 'creature', 'saddled', 'regenerate'))
_WORDS = r'%s(?:, %s)*(?:,? and %s)?' % (_WORD, _WORD, _WORD)
_SIZE = r'[+\u2212-]\d+/[+\u2212-]\d+'
_GETS = (r'(?:gets? (?P<size>%s)(?: and gains? (?P<words>%s))?|gains? (?P<words2>%s)(?: and gets? (?P<size2>%s))?) until end of turn'
         % (_SIZE, _WORDS, _WORDS, _SIZE))
_MANY = (r'(?P<head>all |each |other |each other |all other )?(?P<what>(?:nontoken |legendary |tapped |untapped |attacking )?[A-Za-z]+(?: (?:creatures?|tokens?))?)'
         r'(?P<side> you control| your opponents control)?')
_PLURALS = {'Elves': 'Elf', 'Wolves': 'Wolf', 'Dwarves': 'Dwarf', 'Werewolves': 'Werewolf', 'Mice': 'Mouse'}


def _gains(match):
    raw = match.group('words') or match.group('words2') or ''
    words = tuple(word.strip().lower() for word in re.split(r',? and |, ', raw) if word.strip())
    return (match.group('size') or match.group('size2') or '').replace('\u2212', '-'), words


def _pump(who):
    def build(match):
        size, words = _gains(match) if 'size' in match.groupdict() else ('', ('unblockable',))
        if who != 'aim':
            return Effect(PUMP, 1, word=who, size=size, words=words)
        aim = read_aim(match.group('aim'))
        if aim is None or aim.zone != 'battlefield':
            return None
        text = match.group('aim')
        return Effect(PUMP, 1, aim=text[:1].lower() + text[1:], size=size, words=words)
    return build


_PLAIN = ('creature', 'nontoken', 'legendary', 'tapped', 'untapped', 'attacking', 'permanent', 'artifact')


def many_aim(head, what, side):
    """'other', 'Elves', ' you control' -> 'another target Elf you control' (o mesmo leitor de alvos), ou None."""
    head, side = (head or '').strip().lower(), side or ''
    parts = what.split(' ')
    if not side and head not in ('all', 'each', 'each other', 'all other'):
        return None                     # "creatures" sem dizer de quem nem "each": nao adivinhar
    parts = [_PLURALS.get(word, word[:-1] if word.endswith('s') and len(word) > 3 else word) for word in parts]
    if parts[-1].lower() == 'token':
        parts = ['token'] + [word for word in parts[:-1]]
    # maiuscula so por estar no comeco da frase
    parts = [word.lower() if word.lower() in _PLAIN else word for word in parts]
    text = '%starget %s%s' % ('another ' if 'other' in head else '', ' '.join(parts), side)
    return text if read_aim(text) is not None else None


def _pump_many(match):
    aim = many_aim(match.group('head'), match.group('what'), match.group('side'))
    if aim is None:
        return None
    size, words = _gains(match)
    return Effect(PUMP, 1, word='all', aim=aim, size=size, words=words)


# "Create a token that's a copy of target creature you control, except it has haste"
_COPY_BUT = (r"(?:, except (?:it|the token|the tokens|they) ((?:isn't|aren't) legendary(?: and (?:has|have) haste)?|(?:has|have) haste|"
             r"(?:isn't|aren't) legendary, and (?:has|have) haste))?")
_COPY = re.compile(r"(?:you )?create (%s) tokens? (?:that's a copy|that are copies) of %s%s" % (NUMBER, _AT, _COPY_BUT), re.I)


def _copy_words(said):
    said = said or ''
    return (('nonlegendary',) if 'legendary' in said else ()) + (('haste',) if 'haste' in said else ())


def _copy(match):
    made = _aimed(COPY, group=2, amount=_n)(match)
    if made is None or read_aim(made.aim, that=True).zone != 'battlefield':
        return None      # a mesa so copia o que esta no campo
    return replace(made, words=_copy_words(match.group(3)))


_CHOSEN = r'(an?|another) ((?:non[a-z]+,? |nontoken |[a-z]+ )*?(?:creature|artifact|enchantment|land|planeswalker|permanent)(?: or (?:creature|artifact|enchantment|land|planeswalker))?|[A-Z][a-z]+)'


def _own(kind, **extra):
    """"Sacrifice a land", "return another permanent you control to its owner's hand": escolha entre as proprias."""
    def build(match):
        aim = '%starget %s you control' % ('another ' if match.group(1).lower() == 'another' else '', match.group(2))
        return Effect(kind, 1, aim=aim, **extra) if read_aim(aim) is not None else None
    return build


def _put(match):
    aim = 'target %scard in your hand' % (match.group(1) or '')
    if read_aim(aim) is None:
        return None
    return Effect(PUT, 1, aim=aim, dest='tapped' if match.group(2) else 'battlefield')


def _untap_all(match):
    aim = many_aim(match.group('head'), match.group('what'), match.group('side'))
    return None if aim is None else Effect(UNTAP, 1, word='all', aim=aim)


def _back(match):
    if match.group(1).endswith('hand'):
        return Effect(RECUR, 1, aim=THIS_IN_GRAVE, dest='hand')
    said = match.group(1)
    return Effect(RECUR, 1, aim=THIS_IN_GRAVE, dest='tapped' if ' tapped' in said else 'battlefield',
                  words=('transformed',) if 'transformed' in said else ())


# "Return it to its owner's hand" quando a propria carta acabou de ir para o cemiterio
_THIS_GONE = (
    (re.compile(r"return (?:it|~|this card) to (its owner's hand|your hand|the battlefield(?: tapped)?(?: and transformed)?(?: under (?:its owner's|your) control)?)",
                re.I), _back),
)
_RECUR_DEST = {'to your hand': 'hand', 'to the battlefield': 'battlefield', 'to the battlefield tapped': 'tapped',
               'on top of your library': 'top', 'on the bottom of your library': 'bottom'}


def _recur(match):
    made = _aimed(RECUR, dest=_RECUR_DEST[match.group(2).lower()])(match)
    # so do proprio cemiterio: carta de outro jogador nao entra no meu campo por aqui
    return made if made is not None and read_aim(made.aim).side == 'mine' else None


_SUBJECT = r'(each player|each opponent|each other player|target player|target opponent)'
_GROUPS = {'each player': {'dest': 'each'}, 'each opponent': {'dest': 'each_opp'}, 'each other player': {'dest': 'each_opp'},
           'target player': {'who': ANY_PLAYER}, 'target opponent': {'who': OPPONENT},
           'that player': {'who': THAT_PLAYER}, 'they': {'who': THAT_PLAYER}, 'defending player': {'who': THAT_PLAYER}}
_DOES = r'(draws?|mills?|discards?) (?:(an additional card)|(%s) (?:additional )?cards?)' % NUMBER
_GIVES = r'sacrifices? (%s) ((?:nontoken )?(?:creature|artifact|enchantment|land|planeswalker|permanent)(?: or planeswalker)?)s? of their choice' % NUMBER


def _people(match):
    return Effect(PEOPLE, 1 if match.group(3) else number(match.group(4)), word=match.group(2).lower().rstrip('s'),
                  **_GROUPS[match.group(1).lower()])


def _people_give(match):
    aim = 'target %s you control' % match.group(3)
    if read_aim(aim) is None:
        return None
    return Effect(PEOPLE, number(match.group(2)), word='sacrifice', aim=aim,
                  **_GROUPS[match.group(1).lower()])


def _counter_each(match):
    """"Put a +1/+1 counter on each artifact creature you control", "double the number of ... on each creature"."""
    side = 'you control' if match.group('side') == 'you control' else 'an opponent controls'
    aim = '%starget %s %s' % ('another ' if match.group('other') else '', match.group('what'), side)
    if read_aim(aim) is None:
        return None
    double = 'n' not in match.re.groupindex
    return Effect(COUNTER_EACH, 1 if double else number(match.group('n')), counter=match.group('kind').lower(), word='all', aim=aim,
                  dest='double' if double else '')


def _counter_chosen(match):
    """"Put a +1/+1 counter on a creature you control": escolha entre as proprias, sem "target"."""
    aim = '%starget %s you control' % ('another ' if match.group(3).lower() == 'another' else '', match.group(4))
    return Effect(COUNTER_ON, _n(match), counter=match.group(2).lower(), aim=aim) if read_aim(aim) is not None else None


def _player_counter(match):
    return Effect(PLAYER_COUNTER, number(match.group(2)), word=match.group(3).lower(), **_GROUPS[match.group(1).lower()])


def _patterns(target):
    return (
        (re.compile(r'destroy %s' % _AT, re.I), _aimed(DESTROY)),
        (re.compile(r"exile %s,? then return (?:it|that card) to the battlefield under (?:its owner's|your) control" % _AT, re.I),
         lambda m: next((made for made in (_aimed(BLINK)(m),) if made and read_aim(made.aim).side == 'mine'), None)),
        (re.compile(r'exile %s until ~ leaves the battlefield' % _AT, re.I), _aimed(EXILE, word='until')),
        (re.compile(r"exile ((?:up to one )?(?:another |other )?target [^.;:\"]*?cards? (?:with [^.;:]+ )?from (?:a|your|an opponent's) graveyard)", re.I),
         _aimed(EXILE, word='grave')),
        (re.compile(r'exile %s' % _AT, re.I), _aimed(EXILE)),
        (re.compile(r"return %s to its owner's hand" % _AT, re.I), _aimed(BOUNCE)),
        (re.compile(r'return %s (to your hand|to the battlefield tapped|to the battlefield)' % _AT, re.I), _recur),
        (re.compile(r'put %s (on top of your library|on the bottom of your library)' % _AT, re.I), _recur),
        (re.compile(r'tap %s' % _AT, re.I), _aimed(TAP)),
        (re.compile(r'untap %s' % _AT, re.I), _aimed(UNTAP)),
        (re.compile(r'put (%s) %s counters? on %s' % (NUMBER, COUNTER_KIND, _AT), re.I),
         _aimed(COUNTER_ON, group=3, amount=_n, counter=lambda m: m.group(2).lower())),
        (re.compile(r'%s deals (\d+) damage to %s' % (target, _AT), re.I), _hit),
        (_SEARCH, _search),
        (re.compile(r'%s %s' % (target, _GETS), re.I), _pump('self')),
        (re.compile(r"%s can't be blocked this turn" % target, re.I), _pump('self')),
        (re.compile(r'regenerate %s' % target, re.I), lambda m: Effect(PUMP, 1, word='self', words=('regenerate',))),
        (re.compile(r'(?:enchanted|equipped) creature %s' % _GETS, re.I), _pump('host')),
        (re.compile(r"(?:enchanted|equipped) creature can't be blocked this turn", re.I), _pump('host')),
        (re.compile(r'(?P<aim>%s) %s' % (_AT[1:-1], _GETS), re.I), _pump('aim')),
        (re.compile(r"(?P<aim>%s) can't be blocked this turn" % _AT[1:-1], re.I), _pump('aim')),
        (re.compile(r'regenerate (?P<aim>%s)' % _AT[1:-1], re.I),
         lambda m: next((replace(made, words=('regenerate',)) for made in (_pump('aim')(m),) if made), None)),
        (re.compile(r'%s %s' % (_MANY, _GETS), re.I), _pump_many),
        (_TOKEN_NAMED, _named_token),
        (_EMBLEM, _emblem),
        (_COPY, _copy),
        (re.compile(r"return %s you control to its owner's hand" % _CHOSEN, re.I), _own(BOUNCE)),
        (re.compile(r'sacrifice %s' % _CHOSEN), _own(SACRIFICE)),
        (re.compile(r'Sacrifice %s' % _CHOSEN), _own(SACRIFICE)),
        (re.compile(r'put an? ([A-Za-z]+(?: or [A-Za-z]+)? )?card from your hand onto the battlefield( tapped)?', re.I), _put),
        (re.compile(r'attach %s to %s' % (target, _AT), re.I), _aimed(ATTACH)),
        (re.compile(r'untap %s' % _MANY, re.I), _untap_all),
        (re.compile(r'(un)?tap (?:enchanted|equipped) (?:creature|permanent|artifact|land)', re.I),
         lambda m: Effect(UNTAP if m.group(1) else TAP, 1, word='host')),
        # Helm of the Host, Followed Footsteps
        (re.compile(r"create a token that's a copy of (?:enchanted|equipped) creature(, except the token isn't legendary)?", re.I),
         lambda m: Effect(COPY, 1, word='host', words=('nonlegendary',) if m.group(1) else ())),
        (re.compile(r'put (%s) %s counters? on (?:enchanted|equipped) (?:creature|permanent)' % (NUMBER, COUNTER_KIND), re.I),
         lambda m: Effect(COUNTER_ON, _n(m), counter=m.group(2).lower(), word='host')),
        (re.compile(r'%s %s' % (_SUBJECT, _DOES), re.I), _people),
        (re.compile(r'%s %s' % (_SUBJECT, _GIVES), re.I), _people_give),
        (re.compile(r"exile (target player|target opponent|each opponent)'s graveyard", re.I),
         lambda m: Effect(PEOPLE, 1, word='exile_grave', **_GROUPS[m.group(1).lower()])),
        (re.compile(r'exile all graveyards', re.I), lambda m: Effect(PEOPLE, 1, word='exile_grave', dest='each')),
        (re.compile(r'surveil (\d+)', re.I), lambda m: Effect(SURVEIL, int(m.group(1)))),
        (re.compile(r'adapt (\d+)', re.I), lambda m: Effect(COUNTER, int(m.group(1)), counter='+1/+1', word='adapt')),
        (re.compile(r"(?:you )?create (%s) tokens? (?:that's a copy|that are copies) of %s%s" % (NUMBER, target, _COPY_BUT), re.I),
         lambda m: Effect(COPY, _n(m), word='self', words=_copy_words(m.group(2)))),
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
        (re.compile(r'%s deals (\d+) damage to any target' % target, re.I),
         lambda m: Effect(PLAYER_LOSE, int(m.group(1)), word='damage', who=ANY_TARGET, aim=ANY_CARD)),
        (re.compile(r'target (player|opponent) gains (\d+) life', re.I),
         lambda m: Effect(PLAYER_GAIN, int(m.group(2)), who=m.group(1).lower())),
        (re.compile(r'(?i:put) (%s) %s counters? on each (other )?(creature|[A-Z][a-z]+) you control' % (NUMBER, COUNTER_KIND)),
         lambda m: Effect(COUNTER_EACH, _n(m), counter=m.group(2).lower(),
                          word=('other ' if m.group(3) else '') + m.group(4))),
        (re.compile(r"(?i:put) (?P<n>%s) (?P<kind>%s) counters? on each (?P<other>other )?(?P<what>[A-Za-z -]+?) (?P<side>you control|you don't control|your opponents control|an opponent controls)"
                    % (NUMBER, COUNTER_KIND)), _counter_each),
        (re.compile(r'(?i:double) the number of (?P<kind>%s) counters on each (?P<other>other )?(?P<what>[A-Za-z -]+?) (?P<side>you control)' % COUNTER_KIND), _counter_each),
        (re.compile(r'put (%s) %s counters? on %s you control' % (NUMBER, COUNTER_KIND, _CHOSEN)), _counter_chosen),
        (re.compile(r'(target player|target opponent|each opponent|each player) gets? (%s) (poison|rad) counters?' % NUMBER, re.I), _player_counter),
        (re.compile(r'Level (\d+)'), lambda m: Effect(LEVEL, int(m.group(1)))),
        (re.compile(r'proliferate', re.I), lambda m: Effect(PROLIFERATE, 1)),
        (re.compile(r'sacrifice %s' % target, re.I), lambda m: Effect(SAC_SELF, 1)),
        (re.compile(r'untap ~', re.I), lambda m: Effect(UNTAP_SELF, 1)),
        (re.compile(r'transform ~', re.I), lambda m: Effect(TRANSFORM, 1)),
        (re.compile(r'exile the top card of your library', re.I), lambda m: Effect(EXILE_TOP, 1)),
        (re.compile(r'exile the top (%s) cards of your library' % NUMBER, re.I), lambda m: Effect(EXILE_TOP, _n(m))),
        (re.compile(r'discard (%s) cards?' % NUMBER, re.I), lambda m: Effect(DISCARD, _n(m))),
        (re.compile(r'you become the monarch', re.I), lambda m: Effect(MONARCH, 1)),
        (_ENERGY, lambda m: Effect(NAMED, m.group(1).count('{E}'), word='energy')),
        (re.compile(r'you get (%s) (experience|rad) counters?' % NUMBER, re.I), lambda m: Effect(NAMED, _n(m), word=m.group(2).lower())),
        (re.compile(r'%s deals (\d+) damage to each opponent' % target, re.I), lambda m: Effect(OPP_LOSE, int(m.group(1)), word='damage')),
        (re.compile(r'untap %s' % target, re.I), lambda m: Effect(UNTAP_SELF, 1)),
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


_THAT = r'(?:it|that creature|that permanent|that artifact|that land|that token)'
# "it" / "that creature" quando o gatilho e de OUTRA carta e ela e uma so ("whenever another creature enters")
_THAT_CARD = (
    (re.compile(r'put (%s) %s counters? on %s' % (NUMBER, COUNTER_KIND, _THAT), re.I),
     lambda m: Effect(COUNTER_ON, _n(m), counter=m.group(2).lower(), aim=THAT_CARD)),
    (re.compile(r'%s %s' % (_THAT, _GETS), re.I),
     lambda m: Effect(PUMP, 1, aim=THAT_CARD, size=_gains(m)[0], words=_gains(m)[1])),
    (re.compile(r"%s can't be blocked this turn" % _THAT, re.I), lambda m: Effect(PUMP, 1, aim=THAT_CARD, words=('unblockable',))),
    (re.compile(r'untap %s' % _THAT, re.I), lambda m: Effect(UNTAP, 1, aim=THAT_CARD)),
    (re.compile(r'attach ~ to %s' % _THAT, re.I), lambda m: Effect(ATTACH, 1, aim=THAT_CARD)),
    (re.compile(r'tap %s' % _THAT, re.I), lambda m: Effect(TAP, 1, aim=THAT_CARD)),
    (re.compile(r"(?:you )?create (%s) tokens? (?:that's a copy|that are copies) of %s%s" % (NUMBER, _THAT, _COPY_BUT), re.I),
     lambda m: Effect(COPY, _n(m), aim=THAT_CARD, words=_copy_words(m.group(2)))),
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
    (re.compile(r'(that player|they) %s' % _DOES, re.I), _people),
    (re.compile(r'(that player|they) %s' % _GIVES, re.I), _people_give),
    (re.compile(r'(that player|they) gets? (%s) (poison|rad) counters?' % NUMBER, re.I), _player_counter),
    (re.compile(r'(?:that player|they) loses? (\d+) life', re.I), lambda m: Effect(PLAYER_LOSE, int(m.group(1)), who=THAT_PLAYER)),
    (re.compile(r'~ deals (\d+) damage to that player', re.I),
     lambda m: Effect(PLAYER_LOSE, int(m.group(1)), word='damage', who=THAT_PLAYER)),
)
# So nos gatilhos de quem joga (triggers.every_trigger): as abilidades ativadas e os bots nao usam estas
_LIBRARY_OF = r"(that player's|their|target player's|target opponent's|each opponent's|each player's)"
_LIBRARY_GROUPS = {"that player's": {'who': THAT_PLAYER}, 'their': {'who': THAT_PLAYER}, "target player's": {'who': ANY_PLAYER},
                   "target opponent's": {'who': OPPONENT}, "each opponent's": {'dest': 'each_opp'}, "each player's": {'dest': 'each'}}


def _control(match):
    made = _aimed(CONTROL)(match)
    if made is None or read_aim(made.aim, that=True).side == 'mine':
        return None
    until = match.group(2) or ''
    return replace(made, word='eot' if 'end of turn' in until else 'while' if until else '')


def _top_of(match):
    group = _LIBRARY_GROUPS[match.group(2).lower()]
    return Effect(PEOPLE, number(match.group(1)) if match.group(1) else 1, word='exile_top', **group)


def _hurt(match):
    amount, who = int(match.group(1)), match.group(2).lower()
    if who == 'each opponent':
        return Effect(OPP_LOSE, amount, word='damage')
    return Effect(PLAYER_LOSE, amount, word='damage', who={'target player': ANY_PLAYER, 'that player': THAT_PLAYER, 'them': THAT_PLAYER}.get(who, OPPONENT))


_WIDE = (
    (re.compile(r'gain control of %s( until end of turn| for as long as (?:you control ~|~ remains on the battlefield))?' % _AT, re.I), _control),
    (re.compile(r'exile the top (?:(%s) )?cards? of %s library(?: face up)?' % (NUMBER, _LIBRARY_OF), re.I), _top_of),
    (re.compile(r"exile ((?:up to one )?(?:another |other )?target [^.;:\"]*?cards? from that player's graveyard)", re.I), _aimed(EXILE, word='grave')),
    (re.compile(r'(target player|target opponent|each opponent|each player) discards (%s) cards? at random' % NUMBER, re.I),
     lambda m: Effect(PEOPLE, number(m.group(2)), word='discard_random', **_GROUPS[m.group(1).lower()])),
    (re.compile(r'(?:~|it) deals (\d+) damage to (that player|target player|target opponent|an opponent|each opponent|them)(?: or planeswalker)?', re.I), _hurt),
)
_WIDE_THAT = (
    (re.compile(r'(that player|they) discards? (%s) cards? at random' % NUMBER, re.I),
     lambda m: Effect(PEOPLE, number(m.group(2)), word='discard_random', who=THAT_PLAYER)),
    (re.compile(r'(?:that player|they) loses? half their life, rounded (up|down)', re.I),
     lambda m: Effect(PLAYER_LOSE, 1, word='half_' + m.group(1).lower(), who=THAT_PLAYER)),
)
_PLAY_THEIRS = re.compile(r"(until [^,]+, )?you may (?:play|cast) (?:it|that card|the exiled cards?|those cards|cards exiled this way|that spell|an? [^.]*?exiled this way)([^.]*)", re.I)
# "Gain control of target creature until end of turn. Untap that creature. It gains haste until end of turn."
_WIDE_SAME = tuple((pattern, lambda m, build=build: replace(build(m), aim=SAME)) for pattern, build in _THAT_CARD
                   if not pattern.pattern.startswith(('attach', '(?:you )?create')))
_POWER = r"(?:its|~'s) power"
_WIDE_EQUAL = re.compile(r'(.*\b)(damage|life|cards) equal to %s( to .+| and .+|, then .+)?' % _POWER, re.S | re.I)
_WIDE_X = re.compile(r'(.*(?<![{A-Za-z])X(?![}A-Za-z]).*?),? where X is %s' % _POWER, re.S)
_WIDE_MUCH = re.compile(r'\bthat (?:much (life|damage)|many (cards|(?:\+1/\+1|-1/-1|[a-z]+) counters|(?:tapped )?[A-Z][a-z]+ tokens))\b')
_AND = re.compile(r',? and |, then |, ')
_MAY = re.compile(r'^you may ', re.I)
_THEN = re.compile(r'^Then (?=[a-z~])')
_IF = re.compile(r'^if [^,]+, ', re.I)


_COPY_NOTES = (
    (re.compile(r'(?:Sacrifice|Exile) (?:it|that token|the token|them) at the beginning of the next end step', re.I),
     'no fim do turno, com você: tirar a ficha do campo, como o texto manda'),
    (re.compile(r'(?:It|That token|The token) gains haste(?: until end of turn)?', re.I), 'a ficha tem ímpeto'),
)
_COPY_WORDS = {'haste': 'a ficha tem ímpeto', 'nonlegendary': 'a ficha não é lendária'}


# "You may pay {2}. If you do, draw a card": a mesa nao paga; o efeito vira condicional, com o que fazer antes
_FIRST = re.compile(r'You may ((?:pay|discard|sacrifice|exile|tap) [^.]+)', re.I)
_IF_YOU_DO = re.compile(r'(?:If|When) you do, ', re.I)
# "You may draw a card unless that player pays {1}": o jogador diz se foi pago
# "That player may pay {2}. If the player doesn't, you create a Treasure token": o mesmo, em duas frases
_MAY_PAY = re.compile(r"^(?:That player|They) may pay ((?:\{[^{}]+\})+)\. If (?:the player doesn't|that player doesn't|they don't), ([^.]+)\.", re.I)
_UNLESS = re.compile(r'(.+) unless ((?:that player|they|any player|an opponent|its controller) pays? (?:\{[^{}]+\})+)', re.I)
_COSTS = {'a card': 'descartar uma carta', 'a creature': 'sacrificar uma criatura', 'another creature': 'sacrificar outra criatura',
          'a land': 'sacrificar um terreno'}


def _first_label(said):
    """'pay {2}' -> 'pagar {2}'; o que nao tem traducao certa fica como esta na carta."""
    verb, _, rest = said.partition(' ')
    if verb.lower() == 'pay' and re.fullmatch(r'(?:\{[^{}]+\})+', rest):
        return 'pagar ' + rest
    if verb.lower() in ('discard', 'sacrifice') and rest in _COSTS and (verb.lower() == 'discard') == (rest == 'a card'):
        return _COSTS[rest]
    return '\u201c%s\u201d' % said


# ---------------------------------------------------------------- mana que a carta nao diz qual e
# O leitor do Auto-Pay (sources.EFFECTS) so aceita o que entra no calculo dele. Aqui o jogador esta ativando a
# mao e aponta a mana: word='pick' marca a que a mesa NUNCA escolhe por ele.
_MANA_SYM = r'\{[WUBRGC]\}'
_ANY = tuple((color,) for color in 'WUBRG')
_CHECK_COLOR = 'a mesa não confere a cor: veja no texto quais valem'


def _times(options, amount):
    return tuple(option * amount for option in options)


def _mixes(colors, amount):
    """Todas as misturas de `amount` manas destas cores, sem repetir a ordem."""
    return tuple(combinations_with_replacement(colors, amount))


def _mana_groups(text):
    return tuple(tuple(re.findall(r'[WUBRGC]', group)) for group in re.findall(r'(?:%s)+' % _MANA_SYM, text))


_MANA_MORE = (
    (re.compile(r'Add (%s) mana of (?:the chosen|any one|any) color' % NUMBER), lambda m: _times(_ANY, _n(m))),
    (re.compile(r'Add one mana of any color (?:among|that) [^.]+'), lambda m: _ANY),
    (re.compile(r'Add one mana of any type that [^.]+ could produce'), lambda m: _ANY + (('C',),)),
    (re.compile(r'Add ((?:%s)+(?:, (?:%s)+)*,? or (?:%s)+)' % ((_MANA_SYM,) * 3)), lambda m: _mana_groups(m.group(1))),
    (re.compile(r'Add (%s) (%s)' % (NUMBER, _MANA_SYM)), lambda m: ((m.group(2)[1],) * _n(m),)),
    (re.compile(r'Add two mana in any combination of colors'), lambda m: _mixes('WUBRG', 2)),
    (re.compile(r'Add (two|three) mana in any combination of (%s(?:, %s)*,? and/or %s)' % ((_MANA_SYM,) * 3)),
     lambda m: _mixes(re.findall(r'[WUBRGC]', m.group(2)), _n(m))),
)
# Frases depois de "Add ...": o que a mana pode pagar. A reserva da mesa nao separa mana por uso: vira aviso
_MANA_TAIL = (
    re.compile(r"Spend this mana only [^.]+", re.I),
    re.compile(r"This mana can't be spent [^.]+", re.I),
    re.compile(r"(?:When|If) (?:that|any of that) mana is spent [^.]+", re.I),
    re.compile(r"If you spend this mana [^.]+", re.I),
)
_CHOOSE_COLOR = re.compile(r'^Choose a color\. Add one mana of that color', re.I)
_MANA_KEEPS = re.compile(r"Until end of turn, you don't lose this mana as steps and phases end", re.I)


def _mana(clause):
    for pattern, options in _MANA_MORE:
        match = pattern.fullmatch(clause)
        if match:
            found = options(match)
            return Effect(MANA, len(found[0]), options=found, word='pick' if len(found) > 1 else '') if found else None
    return None


def _one(clause, it='', that_player=False):
    """Uma oracao -> Effect ou None. it: quem e "it" ('self', 'card' = a carta do acontecimento, 'same' = o alvo do efeito
    de antes, '' = nao se sabe). that_player: 1 (ou True) = "that player" e conhecido; +2 = os formatos de _WIDE tambem."""
    known, wide = that_player & 1, that_player & 2
    clause = clause.strip()
    optional = False
    if _MAY.match(clause):
        optional = True
        clause = _MAY.sub('', clause)
    for pattern, build in (_PATTERNS_IT if it == 'self' else _PATTERNS) + (_THAT_CARD if it == 'card' else ()) \
            + (_THIS_GONE if it == 'gone' else ()) + (_THAT_PLAYER if known else ()) \
            + ((_WIDE + (_WIDE_THAT if known else ()) + (_WIDE_SAME if it == 'same' else ())) if wide else ()):
        match = pattern.fullmatch(clause)
        if match:
            effect = build(match)
            if effect is None:
                continue    # o alvo nao e de um tipo que esta frase aceita
            if ("that player" in effect.aim or effect.who == THAT_PLAYER) and not known or 'that player' in effect.aim and not wide:
                continue    # aquele quem? so quando o acontecimento tem um jogador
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
    made = _mana(clause[:1].upper() + clause[1:])
    return replace(made, optional=True) if made is not None and optional else made


_ON_SELF = (COUNTER, UNTAP_SELF, TRANSFORM, LEVEL)


def _it_after(effects, it):
    """Quem e "it" depois destes efeitos. Um alvo, uma ficha ou uma carta buscada tomam o lugar; a frase que
    acabou de falar da propria permanente ("put a counter on ~ and it...") a poe no lugar."""
    for effect in effects:
        if effect.aim == THAT_CARD:
            it = 'card'
        elif effect.kind == ATTACH and it == 'self':
            it = ''       # "it gains haste" depois de anexar: a criatura ou o equipamento?
        elif effect.aim == SAME or effect.picks:
            it = 'same'
        elif effect.aim or effect.who or effect.word == 'host' or effect.kind in (TOKEN, COPY, SEARCH, EXILE_TOP):
            it = ''
        elif effect.kind in _ON_SELF or effect.word == 'self':
            it = 'self'
    return it


# ---------------------------------------------------------------- contas da mesa
_PER_FIELD = re.compile(r'(other )?([A-Za-z -]+?) (you control|on the battlefield)')
_PER_GRAVE = re.compile(r'(?:(creature|land|artifact|enchantment|instant|sorcery|permanent) )?cards? in your graveyard')
_PER_COUNTER = re.compile(r'%s counters? on ~' % COUNTER_KIND)


def _wide_scale(sentence, it, event_amount):
    """('power' ou 'event', [o texto com 1, o texto com 2]) dos formatos que so os gatilhos de quem joga leem."""
    match = _WIDE_EQUAL.fullmatch(sentence)
    if match and (it == 'self' or "~'s power" in sentence):
        return 'power', ['%s%s %s%s' % (match.group(1), value, match.group(2), match.group(3) or '') for value in ('1', '2')]
    match = _WIDE_X.fullmatch(sentence)
    if match and (it == 'self' or "~'s power" in sentence):
        return 'power', [re.sub(r'(?<![{A-Za-z])X(?![}A-Za-z])', value, match.group(1)) for value in ('1', '2')]
    if event_amount and _WIDE_MUCH.search(sentence):
        return 'event', [_WIDE_MUCH.sub(lambda m: '%s %s' % (value, m.group(1) or m.group(2)), sentence) for value in ('1', '2')]
    return None


def read_per(text, many=False):
    """"creature you control" -> 'field:target creature you control'; None se a mesa nao sabe contar.

    many: veio de "the number of ..." (plural). Poder, devocao, dano causado e o que "ja aconteceu neste
    turno" ficam de fora: a mesa nao tem certeza do numero."""
    text = (text or '').strip()
    if re.fullmatch(r'cards? in your hand', text):
        return 'hand'
    match = _PER_GRAVE.fullmatch(text)
    if match:
        return 'grave:' + (match.group(1) or '')
    match = _PER_COUNTER.fullmatch(text)
    if match:
        return 'counter:' + match.group(1).lower()
    match = _PER_FIELD.fullmatch(text)
    if match:
        what = match.group(2)
        if what in ('token', 'tokens'):
            what = 'token permanent'
        elif many:
            words = what.split(' ')
            words[-1] = _PLURALS.get(words[-1], words[-1][:-1] if words[-1].endswith('s') else words[-1])
            what = ' '.join(words)
        aim = '%starget %s%s' % ('another ' if match.group(1) else '', what, ' you control' if match.group(3) == 'you control' else '')
        return 'field:' + aim if read_aim(aim) is not None else None
    return None


def per_label(per):
    """'para cada criatura que você controla'."""
    kind, _, what = per.partition(':')
    if kind == 'hand':
        return 'para cada carta na sua mão'
    if kind == 'grave':
        said = _SEARCH_KINDS.get(what, {'permanent': 'permanente'}.get(what, ''))
        return 'para cada carta%s no seu cemitério' % (' de ' + said if said else '')
    if kind == 'power':
        return 'para cada ponto de poder desta carta'
    if kind == 'had':
        return 'para cada marcador %s que ela tinha' % counter_name(what)
    if kind == 'counter':
        return 'para cada marcador %s nesta permanente' % counter_name(what)
    if kind == 'field':
        return 'para cada ' + aim_label(what) + ('' if 'you control' in what else ' no campo')
    return 'para cada ponto de vida ou marcador do gatilho'


# o que "para cada" sabe multiplicar
_SCALES = (PLAYER_COUNTER, MANA, DRAW, GAIN, LOSE, MILL, OPP_LOSE, PLAYER_LOSE, PLAYER_GAIN, TOKEN, COUNTER, COUNTER_ON, COUNTER_EACH, HIT, PUMP, EXILE_TOP, PEOPLE)
_WHERE_X = re.compile(r'(.*(?<![{A-Za-z])X(?![}A-Za-z]).*?),? where X is the number of (.+)', re.S)
_FOR_EACH = re.compile(r'(.+?) for each (.+)', re.S)
_EQUAL = re.compile(r'(.*\b)(?:(cards)|life|(damage)) equal to the number of ([^,]+?)((?: to | and |, then ).+)?', re.S)
_DOUBLE = re.compile(r'double the number of %s counters on (~|it)' % COUNTER_KIND, re.I)
_THAT_MUCH = re.compile(r'\bthat (?:much (life)|many (cards|(?:\+1/\+1|-1/-1|[a-z]+) counters))\b')


def _scaled(sentence, it, that_player, event_amount):
    """Frase com quantidade contada na mesa -> lista de Effect com `per`, ou None."""
    match = _DOUBLE.fullmatch(sentence)
    if match:
        counter = match.group(1).lower()
        return [Effect(COUNTER, 1, counter=counter, per='counter:' + counter)] if match.group(2) == '~' or it == 'self' else None
    match = _WHERE_X.fullmatch(sentence)
    more = _wide_scale(sentence, it, event_amount) if that_player & 2 else None
    if more:
        per, texts = more
    elif match:
        per = read_per(match.group(2), many=True)
        texts = [re.sub(r'(?<![{A-Za-z])X(?![}A-Za-z])', value, match.group(1)) for value in ('1', '2')]
    elif event_amount and _THAT_MUCH.search(sentence):
        per = 'event'
        texts = [_THAT_MUCH.sub(lambda m: '%s %s' % (value, m.group(1) or m.group(2)), sentence) for value in ('1', '2')]
    elif _EQUAL.fullmatch(sentence):
        match = _EQUAL.fullmatch(sentence)
        per = read_per(match.group(4), many=True)
        noun = 'cards' if match.group(2) else 'damage' if match.group(3) else 'life'
        texts = ['%s%s %s%s' % (match.group(1), value, noun, match.group(5) or '') for value in ('1', '2')]
    elif _FOR_EACH.fullmatch(sentence):
        match = _FOR_EACH.fullmatch(sentence)
        # "Put a counter on ~, then draw a card for each...": a conta e so da ultima parte
        head, then, last = match.group(1).rpartition(', then ')
        before = _clauses(head, it, that_player) if then else []
        made = _one(last, _it_after(before or [], it), that_player)
        what = re.sub(r' on it$', ' on ~', match.group(2)) if _it_after((before or []) + [made] if made else [], it) == 'self' \
            else match.group(2)
        per = read_per(what)
        if before is None or made is None or per is None or made.kind not in _SCALES or made.word == 'emblem':
            return None
        return before + [replace(made, per=per)]
    else:
        return None
    if per is None:
        return None
    one, two = (_clauses(text, it, that_player) for text in texts)
    if not one or not two or len(one) != len(two) or one == two:
        return None
    out = []
    for single, double in zip(one, two):
        if single == double:
            out.append(single)
        elif single.kind == double.kind == MANA and double.options == _times(single.options, 2):
            out.append(replace(single, per=per))
        elif single.kind in _SCALES and (replace(double, amount=1) == single or single.kind == PUMP and single.size):
            out.append(replace(single, per=per))      # so a quantidade muda com X
        else:
            return None
    return out


_THOSE_GET = re.compile(r'(?:Those creatures|They) %s' % _GETS, re.I)


def _each_aim(effect):
    """O `aim` de "cada ...": o do efeito, ou o que as palavras simples de COUNTER_EACH dizem."""
    if effect.aim:
        return effect.aim
    other = effect.word.startswith('other ')
    aim = '%starget %s you control' % ('another ' if other else '', effect.word[6:] if other else effect.word)
    return aim if read_aim(aim) is not None else ''


_UNTIL_FIRST = re.compile(r'Until end of turn, ([^"]+)', re.I)


def _clauses(sentence, it='', that_player=False, event_amount=False, deep=0):
    """Uma frase -> lista de Effect, ou None se algum pedaco nao for conhecido."""
    first = _UNTIL_FIRST.fullmatch(sentence)
    if first:
        sentence = first.group(1) + ' until end of turn'
    whole = _one(sentence, it, that_player)
    if whole is not None:
        return [whole]
    scaled = _scaled(sentence, it, that_player, event_amount)
    if scaled is not None:
        return scaled
    # "search your library for a basic Swamp, Mountain, or Forest card, ..., then shuffle and you gain 1 life":
    # os dois lados do "and" inteiros, para a virgula de dentro de um deles nao atrapalhar
    for cut in re.finditer(r',? and ', sentence):
        left = _one(sentence[:cut.start()], it, that_player)
        right = left and _one(sentence[cut.end():], _it_after([left], it), that_player)
        if right:
            return [left, right]
    # "create a 1/1 black and green Insect creature token, then mill a card": o "and" de dentro nao separa
    for cut in re.finditer(r', then |,? and |, ', sentence):
        left = _one(sentence[:cut.start()], it, that_player)
        rest = left and sentence[cut.end():]
        if rest:
            then = _it_after([left], it)
            right = (cut.group() == ', then ' and _scaled(rest, then, that_player, event_amount)) or (
                _clauses(rest, then, that_player, event_amount, deep=deep + 1) if deep < 2 and ' for each ' not in rest else None)
            if right:
                return [left] + right
    parts = [part for part in _AND.split(sentence) if part.strip()]
    if len(parts) < 2 or len(parts) > 3:
        return None
    found = []
    for part in parts:
        item = _one(part, _it_after(found, it), that_player)
        if item is None:
            return None
        found.append(item)
    return found


def read(text, it_is_self=False, that_player=False, it_is_card=False, event_amount=False, just_gone=False):
    """Texto de um efeito -> {'effects': [Effect], 'notes': [avisos de quando usar], 'conditional': bool}.

    'effects' vazio: o texto nao e so de efeitos simples; nada e oferecido para aplicar.
    it_is_self: "it" no texto e a propria permanente (gatilho de "quando esta carta...").
    that_player: "that player" no texto e o jogador do acontecimento que disparou o gatilho.
    it_is_card: "it" (ou "that creature") e a carta do acontecimento, uma so.
    just_gone: a propria carta acabou de ir do campo para o cemiterio ("return it to its owner's hand").
    event_amount: o acontecimento tem quantidade ("you gain that much life").
    """
    it = 'self' if it_is_self else 'card' if it_is_card else 'gone' if just_gone else ''
    effects = []
    notes = []
    conditional = False
    known = True
    first = ''        # custo opcional da frase anterior, a espera do "If you do"
    # "Choose a color. Add one mana of that color...": as duas frases sao uma escolha so
    text = _CHOOSE_COLOR.sub('Add one mana of the chosen color', text or '')
    text = _MAY_PAY.sub(r'\2 unless that player pays \1.', text)
    asked = 0         # condicoes que nao sao "unless that player pays"
    unpaid = False
    for position, sentence in enumerate(sentences(text)):
        linked = False
        timing = next((label for pattern, label in TIMING + EXTRA_NOTES if pattern.fullmatch(sentence)), None)
        if timing:
            notes.append(timing)
            continue
        if any(pattern.fullmatch(sentence) for pattern in CONDITIONS):
            conditional = True
            asked += 1
            notes.append('condição do texto: \u201c%s\u201d' % sentence)
            continue
        if effects and effects[-1].kind == EXILE_TOP:
            play = next((label for pattern, label in _PLAY_EXILED if pattern.fullmatch(sentence)), None)
            if play:
                notes.append(play)
                continue
        if that_player & 2 and effects and effects[-1].word == 'exile_top':
            play = _PLAY_THEIRS.fullmatch(sentence)
            if play:
                short = (play.group(1) or '').lower() == 'until end of turn, ' or 'this turn' in play.group(2)
                effects[-1] = replace(effects[-1], words=('play' if short else 'keep',))
                notes.append('você pode jogar a carta exilada' + (' neste turno' if short else '')
                             + (', sem pagar o custo' if 'without paying' in sentence else ''))
                continue
            if re.match(r'(?:Mana of any type|You may spend mana)', sentence, re.I):
                notes.append('vale mana de qualquer cor para ela')
                continue
        if effects and effects[-1].kind == TOKEN and _TOKEN_HAS.fullmatch(sentence):
            token = dict(effects[-1].token)
            more = _token_text(_TOKEN_HAS.fullmatch(sentence).group(1))
            token['token_abilities'] = '\n'.join(part for part in (token['token_abilities'], more) if part)
            effects[-1] = replace(effects[-1], token=tuple(sorted(token.items())))
            continue
        if effects and effects[-1].kind in (PUMP, COUNTER_EACH) and (effects[-1].kind == COUNTER_EACH or effects[-1].word == 'all'):
            # "Untap those creatures", "Those creatures gain vigilance until end of turn": as mesmas de antes
            same = _each_aim(effects[-1])
            gets = _THOSE_GET.fullmatch(sentence)
            if same and re.fullmatch(r'Untap (?:those creatures|them)', sentence):
                effects.append(Effect(UNTAP, 1, word='all', aim=same))
                continue
            if same and gets and set(_gains(gets)[1]) <= set(KEYWORDS):
                effects.append(Effect(PUMP, 1, word='all', aim=same, size=_gains(gets)[0], words=_gains(gets)[1]))
                continue
        if effects and effects[-1].kind == MANA:
            if _MANA_KEEPS.fullmatch(sentence):
                notes.append('a mana fica na reserva até o fim do turno')
                continue
            if any(pattern.fullmatch(sentence) for pattern in _MANA_TAIL):
                notes.append('a mesa não separa esta mana na reserva: \u201c%s\u201d' % sentence)
                continue
        if effects and effects[-1].kind == COPY:
            after = next((label for pattern, label in _COPY_NOTES if pattern.fullmatch(sentence)), None)
            if after:
                notes.append(after)
                continue
        if first or _IF_YOU_DO.match(sentence):
            if not _IF_YOU_DO.match(sentence) or not (first or effects):
                known = False
                continue
            linked = not first
            sentence = _IF_YOU_DO.sub('', sentence)
            if first:
                conditional = True
                asked += 1
                notes.append('antes, com você: %s' % first)
            first = ''
            sentence = sentence[:1].upper() + sentence[1:]
        elif _FIRST.fullmatch(sentence) and _clauses(sentence, it, that_player) is None:
            first = _first_label(_FIRST.fullmatch(sentence).group(1))
            continue
        unless = _UNLESS.fullmatch(sentence)
        if unless:
            conditional = unpaid = True
            notes.append('só se não for pago: \u201cunless %s\u201d' % unless.group(2))
            sentence = unless.group(1)
        if effects and _THEN.match(sentence):
            sentence = _THEN.sub('', sentence)
            sentence = sentence[:1].upper() + sentence[1:]
        if position == 0 and _IF.match(sentence):
            conditional = True
            asked += 1
            sentence = _IF.sub('', sentence)
        found = _clauses(sentence, _it_after(effects, it), that_player, event_amount) if known else None
        if found is None:
            known = False
            continue
        effects.extend([replace(effect, linked=True) for effect in found] if linked else found)
        if any(effect.kind == MANA and re.search(r'of any (?:color|type) (?:among|that)', sentence) for effect in found):
            notes.append(_CHECK_COLOR)
        notes.extend(_COPY_WORDS[word] for effect in found if effect.kind == COPY for word in effect.words)
    if first:
        known = False
    if not known or not effects or all(effect.kind in HAND_KINDS for effect in effects):
        effects = []
    kinds = [effect.kind for effect in effects]
    if len(set(kinds)) != len(kinds) or kinds.count(MANA) > 1:
        effects = []   # o mesmo tipo duas vezes na mesma habilidade: melhor nao somar por conta propria
    return {'effects': effects, 'notes': notes, 'conditional': conditional and bool(effects),
            'unpaid': unpaid and not asked and bool(effects)}


_RECUR_TO = {'hand': 'voltar %s para a mão', 'battlefield': 'pôr %s no campo', 'tapped': 'pôr %s no campo, virada',
             'top': 'pôr %s no topo da biblioteca', 'bottom': 'pôr %s no fundo da biblioteca'}
_VERBS = {
    PUT: lambda effect: 'pôr %s no campo' + (', virada' if effect.dest == 'tapped' else ''),
    SACRIFICE: lambda effect: 'sacrificar %s',
    ATTACH: lambda effect: 'anexar esta permanente a %s',
    COPY: lambda effect: 'criar uma ficha que é cópia de %s' if effect.amount == 1 else 'criar ' + str(effect.amount) + ' fichas que são cópias de %s',
    DESTROY: lambda effect: 'destruir %s',
    EXILE: lambda effect: 'exilar %s até esta permanente sair do campo' if effect.word == 'until' else 'exilar %s',
    BOUNCE: lambda effect: 'devolver %s para a mão do dono',
    TAP: lambda effect: 'virar %s',
    UNTAP: lambda effect: 'desvirar %s',
    COUNTER_ON: lambda effect: 'pôr %d marcador%s %s em %%s' % (
        effect.amount, '' if effect.amount == 1 else 'es', counter_name(effect.counter)),
    PUMP: lambda effect: '%%s %s até o fim do turno' % gain_text(effect),
    HIT: lambda effect: 'causar %d de dano em %%s' % effect.amount,
    RECUR: lambda effect: _RECUR_TO.get(effect.dest, 'voltar %s'),
    BLINK: lambda effect: 'exilar e devolver %s ao campo',
    CONTROL: lambda effect: 'tomar o controle de %s' + {'eot': ' até o fim do turno', 'while': ' enquanto esta carta ficar no campo'}.get(effect.word, ''),
    PLAY_EXILED: lambda effect: 'jogar %s, que está no exílio',
}


def gain_text(effect):
    """'recebe +2/+0 e ganha atropelar', 'não pode ser bloqueada'."""
    words = [KEYWORDS.get(word, word) for word in effect.words if word not in _STATES]
    said = ['recebe %s%s' % (effect.size, ' ' + per_label(effect.per) if effect.per else '')] if effect.size else []
    if words:
        said.append('ganha ' + ', '.join(words[:-1]) + (' e ' if len(words) > 1 else '') + words[-1])
    said += [KEYWORDS[word] for word in effect.words if word in _STATES]
    return ' e '.join(said)


_STATES = ('unblockable', 'creature', 'saddled', 'regenerate')


def _pump_where(effect):
    if effect.word == 'self':
        return 'esta permanente'
    if effect.word == 'host':
        return 'a criatura encantada ou equipada'
    return 'cada ' + aim_label(effect.aim)


def describe_on(effect, name):
    """O efeito com a carta ja escolhida: 'destruir Sol Ring'."""
    if effect.per and effect.kind != PUMP:
        return '%s %s' % (describe_on(replace(effect, per=''), name), per_label(effect.per))
    if effect.kind == PLAYER_LOSE:
        return 'causar %d de dano em %s' % (effect.amount, name)
    return (_VERBS[effect.kind](effect) % name) if effect.kind in _VERBS else describe(effect)


_MODE = re.compile(r'^\u2022 ?(.+)$')
_EITHER_TOKEN = re.compile(r'Create (an? [A-Z][a-z]+) token or (an? [A-Z][a-z]+) token')
_CHOOSE_ONE = re.compile(r'(?:You may )?choose one \u2014', re.I)


def read_modes(effect_text, following, **how):
    """"Choose one \u2014" e as linhas "\u2022 ..." de baixo -> [(texto do modo, read(...))]; () se nao for escolha de um so."""
    either = _EITHER_TOKEN.fullmatch((effect_text or '').strip().rstrip('.'))
    if either:
        out = [('Create %s token.' % one, read('Create %s token.' % one, **how)) for one in either.groups()]
        return tuple(out) if all(got['effects'] for _, got in out) else ()
    if not _CHOOSE_ONE.fullmatch((effect_text or '').strip()):
        return ()
    out = []
    for text in following:
        match = _MODE.match(text)
        if not match:
            break
        said = match.group(1)
        named = re.match(r'^[A-Z][^.{}"\u2014]{1,40} \u2014 (.+)$', said)     # modo com nome ("Sell Contraband \u2014 ...")
        out.append((said, read(named.group(1) if named else said, **how)))
    return tuple(out) if len(out) > 1 else ()


def with_x(text, x):
    """O texto do efeito com o X pago no lugar; None se o texto diz por conta propria quanto vale X."""
    if re.search(r'\bwhere X is\b', text or '') or '"' in (text or ''):
        return None
    text = re.sub(r" X can't be 0\.", '', text or '')
    return re.sub(r'(?<![{A-Za-z])X(?![}A-Za-z])', str(int(x)), text)


def _glue(text):
    for loose, right in ((' em o alvo', ' no alvo'), (' de o alvo', ' do alvo'), (' em essa', ' nessa'), (' em a ', ' na '), (' a o alvo', ' ao alvo'), (' a essa', ' a essa'), (' de essa', ' dessa'),
                         (' de esta', ' desta')):
        text = text.replace(loose, right)
    return text


_PEOPLE_DO = {'draw': 'compra', 'mill': 'tritura', 'discard': 'descarta', 'discard_random': 'descarta ao acaso', 'exile_top': 'exila do topo da biblioteca'}


def _people_label(effect):
    whom = {'each': 'cada jogador', 'each_opp': 'cada oponente', 'me': 'você'}.get(effect.dest) or \
        {ANY_PLAYER: 'um jogador', OPPONENT: 'um oponente', THAT_PLAYER: 'aquele jogador'}.get(effect.who, 'um jogador')
    if effect.word == 'exile_grave':
        return 'exilar todos os cemitérios' if effect.dest == 'each' else 'exilar o cemitério de ' + whom
    if effect.word == 'sacrifice':
        what = aim_label(effect.aim.replace(' you control', ''))
        if effect.amount != 1:
            what = re.sub(r'^\w+', lambda m: m.group(0) + 's', what)
        return '%s sacrifica %d %s, à escolha dele' % (whom, effect.amount, what)
    return '%s %s %d carta%s' % (whom, _PEOPLE_DO[effect.word], effect.amount, '' if effect.amount == 1 else 's')


def own_part(effect):
    """O que UM dos jogadores faz num efeito PEOPLE, do ponto de vista dele: o efeito que vai no pedido."""
    if effect.word == 'draw':
        return Effect(DRAW, effect.amount)
    if effect.word == 'mill':
        return Effect(MILL, effect.amount)
    if effect.word in ('discard', 'discard_random'):
        return Effect(DISCARD, effect.amount)
    if effect.word == 'exile_top':
        return Effect(EXILE_TOP, effect.amount)
    if effect.word == 'sacrifice':
        return Effect(SACRIFICE, 1, aim=effect.aim)
    return Effect(PEOPLE, 1, word=effect.word, dest='me')


def describe(effect):
    """O efeito em portugues, para o botao e para o registro."""
    if effect.per and effect.kind != PUMP:
        return '%s %s' % (describe(replace(effect, per='')), per_label(effect.per))
    if effect.aim in (THAT_CARD, SAME):
        return _glue(describe_on(effect, 'essa carta'))
    amount = abs(effect.amount)
    if effect.aim == THIS_IN_GRAVE:
        return describe_on(effect, 'esta carta') + (', transformada' if 'transformed' in effect.words else '')
    if effect.word == 'host' and effect.kind != PUMP:
        return _glue(describe_on(effect, 'a criatura encantada ou equipada'))
    if effect.kind == UNTAP and effect.word == 'all':
        return 'desvirar cada ' + aim_label(effect.aim)
    if effect.kind == PEOPLE:
        return _people_label(effect)
    if effect.word == 'adapt':
        return 'pôr %d marcador%s +1/+1 nesta permanente, se ela não tiver nenhum' % (amount, '' if amount == 1 else 'es')
    if effect.kind == SURVEIL:
        return 'surveil %d (topo ou cemitério)' % amount
    if effect.kind == COPY and effect.word == 'self':
        return _glue(describe_on(effect, 'esta permanente'))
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
    if effect.kind == SAC_SELF:
        return 'sacrificar esta permanente'
    if effect.kind == UNTAP_SELF:
        return 'desvirar esta permanente'
    if effect.kind == TRANSFORM:
        return 'transformar esta permanente'
    if effect.kind == COUNTER_EACH and effect.aim:
        name = counter_name(effect.counter)
        if effect.dest == 'double':
            return 'dobrar os marcadores %s de cada %s' % (name, aim_label(effect.aim))
        return 'pôr %d marcador%s %s em cada %s' % (amount, '' if amount == 1 else 'es', name, aim_label(effect.aim))
    if effect.kind == PLAYER_COUNTER:
        whom = {'each': 'cada jogador', 'each_opp': 'cada oponente'}.get(effect.dest) or {
            ANY_PLAYER: 'um jogador', OPPONENT: 'um oponente', THAT_PLAYER: 'aquele jogador'}.get(effect.who, 'um jogador')
        return '%s recebe %d marcador%s de %s' % (whom, amount, '' if amount == 1 else 'es', _PLAYER_COUNTERS[effect.word])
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
    if effect.kind == PUMP and effect.word:
        return _VERBS[PUMP](effect) % _pump_where(effect)
    if effect.kind in AIMED:
        return _glue(_VERBS[effect.kind](effect) % ('o alvo (%s)' % aim_label(effect.aim)))
    if effect.kind in (PLAYER_LOSE, PLAYER_GAIN):
        whom = {ANY_PLAYER: 'um jogador', OPPONENT: 'um oponente', ANY_TARGET: 'qualquer alvo',
                THAT_PLAYER: 'aquele jogador'}.get(effect.who, 'um jogador')
        if effect.kind == PLAYER_GAIN:
            return '%s ganha %d de vida' % (whom, amount)
        if effect.word.startswith('half_'):
            return '%s perde metade da vida (arredondada para %s)' % (whom, 'cima' if effect.word == 'half_up' else 'baixo')
        if effect.word == 'damage':
            return 'causar %d de dano %s' % (amount, 'àquele jogador' if effect.who == THAT_PLAYER else 'a ' + whom)
        return '%s perde %d de vida' % (whom, amount)
    if effect.kind == NAMED:
        name = {'energy': 'de energia', 'experience': 'de experiência', 'rad': 'de radiação'}.get(effect.word, effect.word)
        return 'ganhar %d marcador%s %s' % (amount, '' if amount == 1 else 'es', name)
    return ''


_PLAYER_COUNTERS = {'poison': 'veneno', 'rad': 'radiação'}


def needs_field(effect):
    """O efeito mexe na propria permanente (ou conta algo nela): so vale com ela no campo."""
    return effect.kind in _ON_SELF + (SAC_SELF,) or effect.word in ('self', 'host', 'adapt') or effect.kind == ATTACH \
        or effect.per.startswith('counter:')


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


__all__ = ['replace', 'PLAYER_COUNTER', 'MOST_OPTIONS', 'PEOPLE', 'own_part', 'PUT', 'SACRIFICE', 'ATTACH', 'SURVEIL', 'THIS_IN_GRAVE', 'FIXED', 'COPY', 'THAT_CARD', 'needs_field', 'per_label', 'read_per', 'SAC_SELF', 'read_modes', 'with_x', 'PUMP', 'KEYWORDS', 'gain_text', 'many_aim', 'DESTROY', 'EXILE', 'BOUNCE', 'TAP', 'UNTAP', 'COUNTER_ON', 'HIT', 'RECUR', 'BLINK', 'AIMED', 'describe_on',
           'Effect', 'read', 'describe', 'counter_name', 'token_label', 'DRAW', 'GAIN', 'LOSE', 'MILL', 'MANA',
           'COUNTER', 'SCRY', 'OPP_LOSE', 'TOKEN', 'LEVEL', 'PROLIFERATE', 'UNTAP_SELF', 'TRANSFORM', 'COUNTER_EACH',
           'EXILE_TOP', 'DISCARD', 'MONARCH', 'NAMED', 'PLAYER_LOSE', 'PLAYER_GAIN', 'ANY_PLAYER', 'OPPONENT', 'ANY_TARGET',
           'THAT_PLAYER', 'player_choices', 'SEARCH', 'search_label', 'CLIENT_KINDS', 'HAND_KINDS', 'NAMED_TOKENS', 'TIMING',
           'CONDITIONS', 'COUNTER_KIND']
