"""O que cada carta pede do deck, o que ela entrega e o que a mesa costuma querer evitar.

Tudo sai do texto da carta, uma vez, quando o indice de sinergia e montado (cards.synergy
guarda em index['fit'] = {id: (pede, entrega, evita, vence)}). O construtor usa para:

- nao deixar carta orfa: um senhor de Fadas num deck com duas Fadas, um premio por magica
  instantanea num deck de criaturas;
- respeitar o que o jogador mandou evitar (combos, trava de mesa, turnos extras...);
- contar de que jeitos a lista termina a partida.
"""
import re

# ---------------------------------------------------------------- pede / entrega
KINDS = ('spells', 'artifacts', 'enchantments', 'gear', 'walkers', 'poison', 'vehicles')
BIT = {kind: 1 << n for n, kind in enumerate(KINDS)}
# Quantas cartas daquele tipo a lista precisa ter para a carta que pede valer a vaga.
# Sao limites do app, escolhidos para acusar so o caso claro; nao sao regra do jogo.
ENOUGH = {'spells': 15, 'artifacts': 12, 'enchantments': 12, 'gear': 5, 'walkers': 6, 'poison': 8, 'vehicles': 5}
ENOUGH_TRIBE = 8
KIND_LABELS = {
    'spells': 'mágicas instantâneas e feitiços', 'artifacts': 'artefatos', 'enchantments': 'encantamentos',
    'gear': 'equipamentos e auras', 'walkers': 'planeswalkers', 'poison': 'cartas de veneno', 'vehicles': 'veículos',
}
_NEEDS = {
    'spells': re.compile(
        r'whenever you (cast|copy|cast or copy) (your (first|second) |an? |another )?(instant|sorcery)'
        r'|(instant and sorcery|instant or sorcery|instant and/or sorcery) (spells you cast|cards? in your graveyard)'
        r'|magecraft|for each instant and sorcery|number of instant and sorcery'),
    'artifacts': re.compile(
        r'whenever (you cast an artifact|an(other)? (nontoken )?artifact (you control )?enters|one or more artifacts)|artifacts you control'
        r'|artifact spells you cast|affinity for artifacts|\bmetalcraft\b|for each artifact|number of artifacts|\bimprovise\b'),
    'enchantments': re.compile(
        r'constellation|\beerie\b|cast an enchantment|enchantment spells you cast|enchantments you control'
        r'|for each (other )?enchantment|(artifact and/or|artifact or|artifacts and/or|artifacts and) enchantments? you control|number of enchantments|whenever (an|another) enchantment'),
    'gear': re.compile(
        r'(aura|equipment)( spells?| cards?|s)?( and/or | and | or )?(aura|equipment)?( spells?| cards?|s)? (you control|you cast|attached)'
        r'|whenever you cast an? (aura|equipment)|equip (abilities|costs?)|(aura|equipment)( or (aura|equipment))? card'
        r'|for each (aura|equipment)|creatures? (that are|that\'s) (enchanted|equipped)'),
    'walkers': re.compile(r'(?<!or )(?<!and )planeswalkers you control|loyalty abilit(y|ies) (of|you)|each planeswalker you control|planeswalker spells you cast'),
    'vehicles': re.compile(r'vehicles you control|vehicle (spells?|cards?)|whenever a vehicle|crews? a vehicle'),
}
_POISON = re.compile(r'\binfect\b|\btoxic\b|poison counter')
_POISON_PAYS = re.compile(r'\bcorrupted\b|\bpoisoned\b|has (three|two) or more poison')


# Da infectar ao time inteiro (Triumph of the Hordes): vence sozinha, nao pede um deck de veneno
_ALL_INFECT = re.compile(r'creatures you control [^.\n]*\b(infect|toxic)')


def needs(text, land, artifact, enchantment, equipment, aura, vehicle):
    """Bits do que a carta pede. Terreno nunca pede: ele ja faz mana."""
    if land:
        return 0
    bits = 0
    for kind, pattern in _NEEDS.items():
        if kind == 'gear' and (equipment or aura):
            continue
        if kind == 'vehicles' and vehicle:
            continue
        if pattern.search(text):
            bits |= BIT[kind]
    if (_POISON.search(text) or _POISON_PAYS.search(text)) and not _ALL_INFECT.search(text):
        bits |= BIT['poison']   # um unico jeito de por veneno na mesa nao mata ninguem
    return bits


def gives(text, instant, sorcery, artifact, enchantment, equipment, aura, walker, vehicle):
    """Bits do que a carta conta para as outras."""
    bits = 0
    for kind, yes in (('spells', instant or sorcery), ('artifacts', artifact), ('enchantments', enchantment),
                      ('gear', equipment or aura), ('walkers', walker), ('vehicles', vehicle),
                      ('poison', bool(_POISON.search(text)))):
        if yes:
            bits |= BIT[kind]
    return bits


# ------------------------------------------------------------------------ evitar
AVOID = [
    ('combo', 'Combos infinitos', 'infinity', 'Nenhum combo de duas cartas que vence ou se repete sem fim.'),
    ('stax', 'Trava de mesa', 'lock', 'Nada que impeça os outros de jogar ou cobre a mais deles.'),
    ('mld', 'Destruir terrenos', 'mountains', 'Sem destruição de terrenos em massa.'),
    ('turns', 'Turnos extras', 'hourglass', 'Sem cartas que dão mais um turno.'),
    ('tutors', 'Tutores', 'magnifying-glass', 'Sem busca de qualquer carta no grimório.'),
    ('poison', 'Veneno', 'flask', 'Sem infectar, tóxico ou marcador de veneno.'),
    ('theft', 'Roubar cartas', 'hand-grabbing', 'Sem tomar o controle do que é dos outros.'),
    ('discard', 'Descarte da mão', 'cards', 'Sem fazer os outros descartarem a mão.'),
]
AVOID_BIT = {row[0]: 1 << n for n, row in enumerate(AVOID)}
_AVOID = {
    'stax': re.compile(
        r"(players|opponents|each player|each opponent|your opponents) can't (cast|untap|draw|search|activate|play)"
        r'|(spells|abilities) (your opponents cast|that target|cast by|of [^.\n]{0,20})?[^.\n]{0,20}cost \{\d\} more'
        r"|(creatures|artifacts|lands|permanents) (don't|doesn't) untap|nonbasic lands are mountains"
        r"|enter(s)? tapped[^.\n]{0,30}opponents|(creatures|artifacts|lands|permanents)[^.\n]{0,20} your opponents control enter tapped"
        r'|skip (their|that) (untap|draw) step|(don\'t|doesn\'t) cause abilities to trigger|at the beginning of each (player|opponent)\'s upkeep, that player sacrifices'
        r"|can't cast more than one"),
    'mld': re.compile(
        r'(destroy|exile) all (nonbasic )?lands|(destroy|exile) (all|each) [^.\n]{0,40}\band lands|each player sacrifices (all|\w+) lands'
        r'|all lands are no longer|return all lands'),
    'turns': re.compile(r'takes? (an|two|that many|another) extra turns?'),
    'theft': re.compile(r'gain control of (target|all|each|that|another)|you may (play|cast) [^.\n]{0,50}(they|opponents?) own'),
    'discard': re.compile(r'(target|each) (player|opponent) discards(?![^\n]*\bdraws?\b)'),
    'poison': _POISON,
}


def avoided(text, tutor):
    bits = 0
    for kind, pattern in _AVOID.items():
        if pattern.search(text):
            bits |= AVOID_BIT[kind]
    if tutor:
        bits |= AVOID_BIT['tutors']
    return bits


# ------------------------------------------------------------------------ vencer
WINS = [
    ('alt', 'Vence sem combate', re.compile(
        r'you win the game|repeat (this process|the following process x times)|(target|each|that) (player|opponent)s? loses? the game|(opponents|players) lose the game')),
    ('team', 'Time inteiro mais forte', None),   # vem do traco T_TEAM_PUMP
    ('big', 'Um atacante enorme', re.compile(
        r'(enchanted|equipped) creature (gets|has)[^.\n]{0,60}(\+x/\+x|for each|double strike)|(enchanted|equipped) creature[^.\n]*(for each|infect)')),
    ('combat', 'Combate ou turno extra', re.compile(
        r'additional combat phase|take an extra turn|creatures you control (gain|have) [^.\n]*(double strike|trample|infect)')),
    ('drain', 'Dano ou perda de vida repetidos', re.compile(
        r'(whenever|at the beginning)[^.\n]{0,170}(each opponent loses|(deals?|damage)[^.\n]{0,30} to (each opponent|each player|any target)|target (player|opponent) loses)'
        r'|each opponent loses (x|half|life equal|that much)')),
    ('blast', 'Dano de X que encerra', re.compile(
        r'deals? (x|five times x|twice x|that much) damage (divided|to (any target|each opponent|target player|each of|up to))'
        r'|each opponent loses x life|deals \d\d damage to any target')),
    ('poison', 'Veneno', _POISON),
    ('mill', 'Esvaziar a biblioteca', re.compile(
        r'(each|target) (opponent|player) mills? (x|half|ten|\d{2}|that many)|(opponent|player) mills? [^.\n]*(each|every)')),
]
WIN_BIT = {row[0]: 1 << n for n, row in enumerate(WINS)}
WIN_LABELS = {row[0]: row[1] for row in WINS}


def wins(text, team_pump, cmc):
    bits = 0
    for kind, _, pattern in WINS:
        if pattern is not None and pattern.search(text):
            bits |= WIN_BIT[kind]
    if team_pump and cmc >= 4:
        bits |= WIN_BIT['team']
    return bits


def names(bits, table):
    return [key for key, bit in table.items() if bits & bit]


# ------------------------------------------------------------------- nivel da mesa
# Limites da pagina oficial do formato em 25/12/2026 (magic.wizards.com/en/formats/commander),
# os mesmos da ajuda do site. (game changers, quantos deles de mana rapido permanente)
LEVELS = [
    {'id': 2, 'slug': 'core', 'name': 'Tranquila', 'desc': 'Sem Game Changers. Partidas longas, decks de tema.', 'gc': 0, 'fast': 0},
    {'id': 3, 'slug': 'upgraded', 'name': 'Forte', 'desc': 'Até 3 Game Changers. Deck afinado, sem correria.', 'gc': 3, 'fast': 0},
    {'id': 4, 'slug': 'optimized', 'name': 'Muito forte', 'desc': 'Até 6 Game Changers. Vale quase tudo.', 'gc': 6, 'fast': 3},
    {'id': 5, 'slug': 'cedh', 'name': 'Competitiva', 'desc': 'Sem limite. Feito para vencer cedo.', 'gc': 99, 'fast': 99},
]
LEVEL_BY_ID = {level['id']: level for level in LEVELS}
# Quais Game Changers sao "mana rapido permanente": leitura do app (terreno ou artefato da lista
# que gera mana a mais); a pagina oficial cita a categoria sem listar as cartas.
FAST_MANA = {
    'ancient tomb', 'chrome mox', "gaea's cradle", 'gemstone caverns', 'grim monolith', "lion's eye diamond", 'mana vault',
    "mishra's workshop", 'mox amber', 'mox diamond', 'mox opal', "serra's sanctum",
}
