"""ASSISTENTES: efeitos simples que a mesa sabe aplicar depois que o jogador confirma.

So entra aqui o efeito cuja frase INTEIRA diz exatamente o que acontece, sem alvo e sem
escolha que a mesa nao conheca: comprar N, ganhar ou perder N de vida, triturar N, gerar mana
para a reserva, por ou tirar marcador da propria permanente. Qualquer outra frase no mesmo
efeito ("then discard a card", "target player...") e o efeito inteiro fica so anunciado: o
jogador resolve a mao, como sempre.

Sem Django. Usado pelas habilidades ativadas (abilities.py) e pelos gatilhos (triggers.py).
"""
import re
from dataclasses import dataclass

from .reader import NUMBER, number, sentences
from .sources import EFFECTS as MANA_EFFECTS

DRAW = 'draw'
GAIN = 'gain'
LOSE = 'lose'
MILL = 'mill'
MANA = 'mana'
COUNTER = 'counter'      # marcador na propria permanente (amount negativo tira)
SCRY = 'scry'            # so anunciado com atalho: a mesa abre a vidência de sempre

COUNTER_KIND = r'(\+\d/\+\d|-\d/-\d|[a-z]+(?:-[a-z]+)?)'


@dataclass(frozen=True)
class Effect:
    kind: str
    amount: int = 0
    counter: str = ''        # COUNTER: tipo do marcador ('+1/+1', 'charge', 'loyalty'...)
    options: tuple = ()      # MANA: cada jeito de gerar (tuplas de tipos de mana)
    optional: bool = False   # "you may ..."

    def as_dict(self):
        out = {'kind': self.kind, 'amount': self.amount}
        if self.counter:
            out['counter'] = self.counter
        if self.options:
            out['options'] = [list(option) for option in self.options]
        if self.optional:
            out['optional'] = True
        return out


def _n(match, group=1):
    return number(match.group(group))


def _patterns(target):
    return (
        (re.compile(r'(?:you )?draw (%s) cards?' % NUMBER, re.I), lambda m: Effect(DRAW, _n(m))),
        (re.compile(r'(?:you )?gain (\d+) life', re.I), lambda m: Effect(GAIN, int(m.group(1)))),
        (re.compile(r'(?:you )?lose (\d+) life', re.I), lambda m: Effect(LOSE, int(m.group(1)))),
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
_AND = re.compile(r',? and |, then |, ')
_MAY = re.compile(r'^you may ', re.I)
_IF = re.compile(r'^if [^,]+, ', re.I)


def _one(clause, it_is_self=False):
    """Uma oracao -> Effect ou None."""
    clause = clause.strip()
    optional = False
    if _MAY.match(clause):
        optional = True
        clause = _MAY.sub('', clause)
    for pattern, build in (_PATTERNS_IT if it_is_self else _PATTERNS):
        match = pattern.fullmatch(clause)
        if match:
            effect = build(match)
            if effect.amount == 0 or effect.amount is None:
                return None
            if optional:
                effect = Effect(effect.kind, effect.amount, effect.counter, effect.options, True)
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


def _clauses(sentence, it_is_self=False):
    """Uma frase -> lista de Effect, ou None se algum pedaco nao for conhecido."""
    whole = _one(sentence, it_is_self)
    if whole is not None:
        return [whole]
    parts = [part for part in _AND.split(sentence) if part.strip()]
    if len(parts) < 2 or len(parts) > 3:
        return None
    found = [_one(part, it_is_self) for part in parts]
    if any(item is None for item in found):
        return None
    return found


def read(text, it_is_self=False):
    """Texto de um efeito -> {'effects': [Effect], 'notes': [avisos de quando usar], 'conditional': bool}.

    'effects' vazio: o texto nao e so de efeitos simples; nada e oferecido para aplicar.
    it_is_self: "it" no texto e a propria permanente (gatilho de "quando esta carta...").
    """
    effects = []
    notes = []
    conditional = False
    known = True
    for position, sentence in enumerate(sentences(text or '')):
        timing = next((label for pattern, label in TIMING if pattern.fullmatch(sentence)), None)
        if timing:
            notes.append(timing)
            continue
        if position == 0 and _IF.match(sentence):
            conditional = True
            sentence = _IF.sub('', sentence)
        found = _clauses(sentence, it_is_self) if known else None
        if found is None:
            known = False
            continue
        effects.extend(found)
    if not known or not effects:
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
        return 'perder %d de vida' % amount
    if effect.kind == MILL:
        return 'triturar %d carta%s' % (amount, '' if amount == 1 else 's')
    if effect.kind == SCRY:
        return 'vidência %d' % amount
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
    return ''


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


__all__ = ['Effect', 'read', 'describe', 'counter_name', 'DRAW', 'GAIN', 'LOSE', 'MILL', 'MANA', 'COUNTER',
           'SCRY', 'TIMING', 'COUNTER_KIND']
