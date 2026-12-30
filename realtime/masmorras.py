"""MESA: as masmorras, sala por sala (nome, o que faz em portugues, para onde leva). Fonte: o texto das cartas."""

DUNGEONS = {
    'mine': {
        'name': 'Lost Mine of Phandelver', 'said': 'A mais curta: 4 salas até comprar uma carta.',
        'rooms': {
            'Cave Entrance': ('Vidência 1.', ('Goblin Lair', 'Mine Tunnels')),
            'Goblin Lair': ('Crie uma ficha de Goblin vermelha 1/1.', ('Storeroom', 'Dark Pool')),
            'Mine Tunnels': ('Crie um Tesouro.', ('Dark Pool', 'Fungi Cavern')),
            'Storeroom': ('Ponha um marcador +1/+1 numa criatura.', ('Temple of Dumathoin',)),
            'Dark Pool': ('Cada oponente perde 1 de vida e você ganha 1.', ('Temple of Dumathoin',)),
            'Fungi Cavern': ('Uma criatura recebe -4/-0 até o seu próximo turno.', ('Temple of Dumathoin',)),
            'Temple of Dumathoin': ('Compre uma carta.', ()),
        }},
    'mage': {
        'name': 'Dungeon of the Mad Mage', 'said': 'A mais longa: 7 salas, no fim compra três e conjura uma de graça.',
        'rooms': {
            'Yawning Portal': ('Você ganha 1 de vida.', ('Dungeon Level',)),
            'Dungeon Level': ('Vidência 1.', ('Goblin Bazaar', 'Twisted Caverns')),
            'Goblin Bazaar': ('Crie um Tesouro.', ('Lost Level',)),
            'Twisted Caverns': ('Uma criatura não pode atacar até o seu próximo turno.', ('Lost Level',)),
            'Lost Level': ('Vidência 2.', ('Runestone Caverns', "Muiral's Graveyard")),
            'Runestone Caverns': ('Exile as duas cartas do topo. Você pode jogá-las.', ('Deep Mines',)),
            "Muiral's Graveyard": ('Crie duas fichas de Esqueleto pretas 1/1.', ('Deep Mines',)),
            'Deep Mines': ('Vidência 3.', ("Mad Wizard's Lair",)),
            "Mad Wizard's Lair": ('Compre três cartas e revele-as. Pode conjurar uma delas sem pagar.', ()),
        }},
    'tomb': {
        'name': 'Tomb of Annihilation', 'said': 'Cara e rápida: no fim, um 4/4 com toque mortífero.',
        'rooms': {
            'Trapped Entry': ('Cada jogador perde 1 de vida.', ('Veils of Fear', 'Oubliette')),
            'Veils of Fear': ('Cada jogador perde 2 de vida, a menos que descarte uma carta.', ('Sandfall Cell',)),
            'Sandfall Cell': ('Cada jogador perde 2 de vida, a menos que sacrifique uma criatura, um artefato ou um terreno.', ('Cradle of the Death God',)),
            'Oubliette': ('Descarte uma carta e sacrifique uma criatura, um artefato e um terreno.', ('Cradle of the Death God',)),
            'Cradle of the Death God': ('Crie The Atropal, ficha lendária preta 4/4 com toque mortífero.', ()),
        }},
    'undercity': {
        'name': 'Undercity', 'said': 'A da iniciativa: só se entra nela quando a carta ou a iniciativa manda.',
        'rooms': {
            'Secret Entrance': ('Procure um terreno básico, revele, ponha na mão e embaralhe.', ('Forge', 'Lost Well')),
            'Forge': ('Ponha dois marcadores +1/+1 numa criatura.', ('Trap!', 'Arena')),
            'Lost Well': ('Vidência 2.', ('Arena', 'Stash')),
            'Trap!': ('Um jogador perde 5 de vida.', ('Archives',)),
            'Arena': ('Incite uma criatura.', ('Archives', 'Catacombs')),
            'Stash': ('Crie um Tesouro.', ('Catacombs',)),
            'Archives': ('Compre uma carta.', ('Throne of the Dead Three',)),
            'Catacombs': ('Crie uma ficha de Esqueleto preta 4/1 com ameaçar.', ('Throne of the Dead Three',)),
            'Throne of the Dead Three': ('Revele as dez cartas do topo. Ponha uma criatura delas em campo com três marcadores +1/+1. '
                                         'Ela tem resistência a magia até o seu próximo turno. Embaralhe.', ()),
        }},
}
BOT_ROOMS = {'Throne': 'Throne of the Dead Three'}      # o nome curto que o bot guarda (engine/bot/wider.py)


def first(key):
    return next(iter(DUNGEONS[key]['rooms']))


def doors(key, room):
    """As salas para onde se pode ir. Fora da masmorra, a primeira."""
    return DUNGEONS[key]['rooms'][room][1] if room else (first(key),)


def shown(key, room):
    """A masmorra inteira para a tela, com a sala onde o marcador esta."""
    data = DUNGEONS[key]
    return {'key': key, 'name': data['name'], 'room': room, 'next': list(doors(key, room)) if room else [],
            'rooms': [{'name': name, 'text': text, 'to': list(to)} for name, (text, to) in data['rooms'].items()]}


def menu():
    return [{'key': key, 'name': data['name'], 'said': data['said'], 'rooms': len(data['rooms']), 'first': first(key),
             'text': data['rooms'][first(key)][0]} for key, data in DUNGEONS.items()]
