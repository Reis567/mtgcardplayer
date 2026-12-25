"""DRAFT: nomes de tribos em portugues e como achar uma tribo no texto de uma carta."""
import re

LABELS = {
    'Ally': 'Aliados', 'Angel': 'Anjos', 'Advisor': 'Conselheiros', 'Ape': 'Macacos', 'Archer': 'Arqueiros', 'Artificer': 'Artífices',
    'Assassin': 'Assassinos', 'Avatar': 'Avatares', 'Barbarian': 'Bárbaros', 'Bard': 'Bardos', 'Bat': 'Morcegos', 'Bear': 'Ursos',
    'Beast': 'Bestas', 'Berserker': 'Berserkers', 'Bird': 'Aves', 'Boar': 'Javalis', 'Cat': 'Felinos', 'Centaur': 'Centauros',
    'Citizen': 'Cidadãos', 'Cleric': 'Clérigos', 'Construct': 'Constructos', 'Crab': 'Caranguejos', 'Demon': 'Demônios',
    'Detective': 'Detetives', 'Devil': 'Diabos', 'Dinosaur': 'Dinossauros', 'Djinn': 'Djinns', 'Dog': 'Cães', 'Dragon': 'Dragões',
    'Drake': 'Dragonetes', 'Drone': 'Zangões', 'Druid': 'Druidas', 'Dryad': 'Dríades', 'Dwarf': 'Anões', 'Elder': 'Anciões',
    'Eldrazi': 'Eldrazi', 'Elemental': 'Elementais', 'Elephant': 'Elefantes', 'Elf': 'Elfos', 'Elk': 'Alces', 'Faerie': 'Fadas',
    'Fish': 'Peixes', 'Fox': 'Raposas', 'Frog': 'Sapos', 'Fungus': 'Fungos', 'Giant': 'Gigantes', 'Goblin': 'Goblins', 'God': 'Deuses',
    'Golem': 'Golens', 'Griffin': 'Grifos', 'Halfling': 'Hobbits e pequeninos', 'Hero': 'Heróis', 'Horror': 'Horrores', 'Horse': 'Cavalos',
    'Human': 'Humanos', 'Hydra': 'Hidras', 'Illusion': 'Ilusões', 'Insect': 'Insetos', 'Kavu': 'Kavus', 'Kithkin': 'Kithkin',
    'Knight': 'Cavaleiros', 'Kor': 'Kor', 'Lizard': 'Lagartos', 'Mercenary': 'Mercenários', 'Merfolk': 'Tritões', 'Minotaur': 'Minotauros',
    'Monk': 'Monges', 'Mutant': 'Mutantes', 'Myr': 'Myr', 'Nightmare': 'Pesadelos', 'Ninja': 'Ninjas', 'Noble': 'Nobres',
    'Officer': 'Oficiais', 'Ogre': 'Ogros', 'Ooze': 'Limos', 'Orc': 'Orcs', 'Peasant': 'Camponeses', 'Phyrexian': 'Phyrexianos',
    'Pilot': 'Pilotos', 'Pirate': 'Piratas', 'Plant': 'Plantas', 'Ranger': 'Patrulheiros', 'Rat': 'Ratos', 'Rebel': 'Rebeldes',
    'Rhino': 'Rinocerontes', 'Robot': 'Robôs', 'Rogue': 'Ladinos', 'Samurai': 'Samurais', 'Scarecrow': 'Espantalhos',
    'Scientist': 'Cientistas', 'Scout': 'Batedores', 'Serpent': 'Serpentes marinhas', 'Shaman': 'Xamãs', 'Shapeshifter': 'Metamorfos',
    'Skeleton': 'Esqueletos', 'Sliver': 'Fractius', 'Snake': 'Serpentes', 'Soldier': 'Soldados', 'Sorcerer': 'Feiticeiros',
    'Spellshaper': 'Moldamágicas', 'Sphinx': 'Esfinges', 'Spider': 'Aranhas', 'Spirit': 'Espíritos', 'Squirrel': 'Esquilos',
    'Treefolk': 'Entes', 'Troll': 'Trolls', 'Turtle': 'Tartarugas', 'Vampire': 'Vampiros', 'Vedalken': 'Vedalkeanos', 'Villain': 'Vilões',
    'Wall': 'Barreiras', 'Warlock': 'Bruxos', 'Warrior': 'Guerreiros', 'Werewolf': 'Lobisomens', 'Wizard': 'Magos', 'Wolf': 'Lobos',
    'Wurm': 'Vermes gigantes', 'Zombie': 'Zumbis',
}
_PLURALS = {'Elf': 'Elves', 'Dwarf': 'Dwarves', 'Wolf': 'Wolves', 'Werewolf': 'Werewolves', 'Mercenary': 'Mercenaries', 'Ally': 'Allies',
            'Fungus': 'Fungi', 'Pegasus': 'Pegasi', 'Sphinx': 'Sphinxes', 'Octopus': 'Octopuses'}
# Creature types que sao palavra comum demais no texto, ou que nao dao draft
SKIP = {'Wall', 'Elder', 'Plant', 'Citizen', 'Hero', 'Villain', 'Officer', 'Drone', 'Mutant', 'Doctor'}


def label(tribe):
    return LABELS.get(tribe, tribe)


def pattern(tribes):
    """Expressao que acha qualquer destas tribos num texto, no singular ou no plural."""
    words = {}
    for tribe in tribes:
        for word in (tribe, tribe + 's', _PLURALS.get(tribe)):
            if word:
                words[word] = tribe
    expression = re.compile(r'\b(%s)\b' % '|'.join(sorted(map(re.escape, words), key=len, reverse=True)))
    return expression, words


_AGAINST = re.compile(r'\bnon-?[A-Z]\w+|protection from [^.,\n]*|other than [A-Z]\w+')


def mentioned(text, name, expression, words):
    """Tribos de que o texto da carta fala a favor (nao conta "nao Humano", protecao contra, nem o proprio nome)."""
    text = _AGAINST.sub('', (text or '').replace(name.split(' // ')[0], '~').replace(name.split(',')[0], '~'))
    return sorted({words[match] for match in expression.findall(text)})
