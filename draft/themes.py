"""DRAFT: os temas do draft "Por tema". Cada um e um filtro sobre as fichas (DraftCard) e a carta delas.

Nada e guardado: o filtro corre uma vez, quando os pacotes sao abertos.
"""
from django.db.models import Q


def _type(*names):
    found = Q()
    for name in names:
        found |= Q(card__type_line__contains=name)
    return found


def _text(*words):
    found = Q()
    for word in words:
        found |= Q(card__oracle_text__icontains=word)
    return found


# chave: (nome, como e, icone, filtro)
THEMES = {
    'legends': ('Lendas', 'Personagens lendários em todo pacote.', 'crown', Q(role='creature') & _type('Legendary')),
    'famous': ('Queridinhas do Commander', 'As cartas mais usadas nos decks de Commander.', 'star', Q(card__edhrec_rank__lte=4000)),
    'giants': ('Pesos pesados', 'Criaturas grandes e caras. Os jogos demoram a explodir, e explodem.', 'mountains', Q(role='creature', cmc__gte=5)),
    'small': ('Exército miúdo', 'Criaturas de custo 1 e 2. Jogos rápidos.', 'users-three', Q(role='creature', cmc__lte=2)),
    'flying': ('Guerra no ar', 'Criaturas que voam por toda parte.', 'bird', Q(card__keywords__contains='Flying')),
    'spells': ('Feitiçaria', 'Instantâneas, feitiços e quem vive deles.', 'lightning', _type('Instant', 'Sorcery') | _text('instant or sorcery', 'noncreature spell')),
    'artifacts': ('Oficina', 'Artefatos e as cartas que os usam.', 'gear', _type('Artifact') | _text('artifact')),
    'enchantments': ('Encantos e maldições', 'Encantamentos e quem ganha com eles.', 'sparkle', _type('Enchantment') | _text('enchantment')),
    'graveyard': ('Cemitério', 'Voltar cartas, gastar o cemitério, morrer bem.', 'skull', _text('graveyard')),
    'tokens': ('Fichas em massa', 'Cartas que criam fichas.', 'copy', _text('creature token')),
    'counters': ('Crescer sem parar', 'Marcadores +1/+1 e quem os multiplica.', 'plus-circle', _text('+1/+1 counter')),
    'life': ('Ganhar vida', 'Ganho de vida e vínculo com a vida.', 'heart', _text('you gain', 'gains life', 'lifelink')),
    'gold': ('Multicoloridas', 'Cartas de duas cores ou mais.', 'palette', Q(colors__regex=r'^..')),
}


def listed():
    return [{'key': key, 'label': label, 'hint': hint, 'icon': icon} for key, (label, hint, icon, _) in THEMES.items()]


def query(key):
    return THEMES[key][3]


def label(key):
    return THEMES[key][0]
