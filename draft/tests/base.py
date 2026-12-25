"""Catalogo pequeno e inventado para os testes do draft."""
import datetime
import uuid

from accounts.models import PlayerProfile
from cards.models import Card
from draft import catalog, ratings, service

COLOR_NAMES = {'W': 'Plains', 'U': 'Island', 'B': 'Swamp', 'R': 'Mountain', 'G': 'Forest'}
TRIBES = {'W': 'Soldier', 'U': 'Merfolk', 'B': 'Zombie', 'R': 'Goblin', 'G': 'Elf'}


def card(name, code='tst', rarity='common', color='R', cmc=2, kind=None, text='', day=None, **extra):
    fields = {
        'scryfall_id': uuid.uuid4(), 'oracle_id': extra.pop('oracle_id', None) or uuid.uuid5(uuid.NAMESPACE_DNS, name), 'name': name,
        'mana_cost': extra.pop('mana_cost', '{%d}{%s}' % (cmc - 1, color) if color else '{%d}' % cmc), 'cmc': cmc,
        'type_line': kind or f'Creature \u2014 Human {TRIBES.get(color, "Golem")}', 'oracle_text': text, 'colors': color, 'color_identity': color,
        'set_code': code, 'set_name': {'tst': 'Colecao de Teste', 'old': 'Colecao Antiga'}.get(code, code.upper()), 'rarity': rarity,
        'power': str(cmc), 'toughness': str(cmc), 'released_at': day or datetime.date(2015, 5, 1), 'commander_legal': 'legal',
        'is_primary': True, 'image_normal': f'https://img.test/normal/{uuid.uuid4()}.jpg', 'edhrec_rank': 5000,
    }
    fields.update(extra)
    if 'Creature' not in fields['type_line']:
        fields['power'] = fields['toughness'] = None
    return Card(**fields)


def make_set(code, day, mythics=True):
    """12 comuns, 8 incomuns, 7 raras e 2 miticas por cor: tamanho de colecao de verdade."""
    made = []
    for color in 'WUBRG':
        for number in range(12):
            cmc = 1 + number % 6
            if number in (3, 9):
                made.append(card(f'{code} {color} golpe {number}', code, 'common', color, 2 + number % 3, 'Instant', 'Destroy target creature.', day))
            elif number == 7:
                made.append(card(f'{code} {color} truque', code, 'common', color, 1, 'Instant', 'Target creature gets +3/+3 until end of turn.', day))
            else:
                made.append(card(f'{code} {color} comum {number}', code, 'common', color, cmc, day=day))
        for number in range(8):
            made.append(card(f'{code} {color} incomum {number}', code, 'uncommon', color, 1 + number % 5, text='Flying', keywords='Flying', day=day))
        for number in range(7):
            made.append(card(f'{code} {color} rara {number}', code, 'rare', color, 2 + number % 5, text='Flying\nHaste', keywords='Flying,Haste', day=day))
        for number in range(2 if mythics else 0):
            made.append(card(f'{code} {color} mitica {number}', code, 'mythic', color, 4, text='Trample', keywords='Trample', day=day))
    for number in range(5):
        made.append(card(f'{code} artefato {number}', code, 'uncommon', '', 2, 'Artifact Creature \u2014 Golem', day=day))
    made.append(card(f'{code} terreno duplo', code, 'uncommon', '', 0, 'Land', '{T}: Add {R} or {G}.', day, mana_cost=''))
    return made


def make_catalog():
    """Duas colecoes que dao draft e tudo o que nao pode aparecer num pacote."""
    day = datetime.date(2015, 5, 1)
    made = make_set('tst', day) + make_set('old', datetime.date(1998, 3, 2), mythics=False)
    for color, name in COLOR_NAMES.items():
        made.append(card(name, 'tst', 'common', '', 0, f'Basic Land \u2014 {name}', f'({{T}}: Add {{{color}}}.)', day, mana_cost='', color_identity=color))
    made += [
        card('Vira Lobo', 'tst', 'rare', 'G', 3, 'Creature \u2014 Werewolf', day=day, layout='transform', back_face_name='Lobo Virado',
             back_face_image_normal='https://img.test/normal/verso.jpg', back_face_type_line='Creature \u2014 Werewolf'),
        card('Digital', 'tst', 'common', 'R', 2, day=day, digital=True, is_primary=False),
        card('Contract from Below', 'old', 'rare', 'B', 1, 'Sorcery', 'ante', datetime.date(1998, 3, 2), commander_legal='banned'),
        card('Fusao Pronta', 'tst', 'rare', '', 7, 'Creature \u2014 Eldrazi', day=day, mana_cost='', layout='meld'),
        card('Moldura Especial', 'tst', 'rare', 'R', 3, day=day, is_variant=True, is_primary=False),
        card('Carta de Piada', 'joke', 'common', 'R', 2, day=day, commander_legal='not_legal'),
    ]
    future = make_set('fut2', datetime.date.today() + datetime.timedelta(days=60))
    special = make_set('cmdx', day)
    for item in special:
        item.set_name = 'Teste Commander'
    Card.objects.bulk_create(made + future + special)
    ratings.forget()
    catalog.build()


def player(name, **extra):
    return PlayerProfile.objects.create(nickname=name, **extra)


def table(names=('Ana', 'Beto'), seats=8, start=True, **extra):
    """(evento, [perfis]) com a mesa ja comecada."""
    people = [player(name) for name in names]
    options = {'kind': 'set', 'config': {'sets': ['tst']}, 'seats': seats, 'pick_seconds': 60}
    options.update(extra)
    event = service.create_event(people[0], **options)
    for person in people[1:]:
        service.join(event, person)
    if start:
        service.start(event, people[0])
    event.refresh_from_db()
    return event, people


def everything(event):
    """Todas as cartas do evento agora: {id: quantas}, em pacotes e em pilhas."""
    from collections import Counter

    from draft.models import DraftPack, DraftPick
    cards = Counter(pk for pack in DraftPack.objects.filter(event=event) for _, pk in pack.cards)
    cards.update(DraftPick.objects.filter(seat__event=event).values_list('card_id', flat=True))
    return cards
