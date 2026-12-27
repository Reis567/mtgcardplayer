"""BOT: regras impressas de combate e de sobrevivencia (prints.py), com textos reais de cartas."""
from django.test import SimpleTestCase

from . import cards as C
from . import prints
from .combat import Unit, block_problem, can_block, resolve


def unit(name, text='', power=2, toughness=2, colors='', kind='Creature — Elf', home=(), seat=0):
    info = C.read(name, kind, text, '', 2, str(power), str(toughness), colors)
    assert not info.unread, (name, info.unread)
    return Unit(id=name, name=name, power=power, toughness=toughness, keywords=info.keywords, seat=seat, marks=prints.marks_of(info.keywords), colors=colors,
                sorts=frozenset(info.types) | frozenset(info.subtypes), home=frozenset(home), value=power + toughness)


class PassTests(SimpleTestCase):
    def passes(self, attacker, blocker):
        self.assertEqual(can_block(blocker, attacker), not block_problem(attacker, [blocker]))
        return not can_block(blocker, attacker)

    def test_quem_passa_por_quem(self):
        bear, black, metal, big = unit('Urso', colors='G'), unit('Rato', colors='B'), unit('Golem', kind='Artifact Creature — Golem'), unit('Grande', power=4, colors='G')
        for text, who in (('Fear', (bear, big)), ('Horsemanship', (bear, black, metal, big)), ('Skulk', (big,)), ('Shadow', (bear, black, metal, big)),
                          ("Lebre can't be blocked by creatures with power 3 or greater.", (big,)), ("Lebre can't be blocked by creatures with power 2 or less.", (bear, black, metal)),
                          ("Lebre can't be blocked except by artifact creatures and/or black creatures.", (bear, big)), ("Lebre can't be blocked by black creatures.", (black,)),
                          ('Protection from green', (bear, big)), ("Creatures with power less than Lebre's power can't block it.", ()),
                          ("Lebre can't be blocked except by creatures with flying or reach.", (bear, black, metal, big))):
            hare = unit('Lebre', text, colors='G')
            self.assertEqual([other.name for other in (bear, black, metal, big) if self.passes(hare, other)], [other.name for other in who], text)
        self.assertEqual([self.passes(unit('Lebre', 'Intimidate', colors='G'), other) for other in (bear, black, metal)], [False, True, False])

    def test_travessia_depende_do_terreno_do_defensor(self):
        fish = unit('Peixe', 'Islandwalk')
        self.assertTrue(self.passes(fish, unit('Urso', home=('Island',))))
        self.assertFalse(self.passes(fish, unit('Urso', home=('Forest',))))
        self.assertTrue(self.passes(unit('Fera', 'Flying, forestwalk'), unit('Urso', 'Reach', home=('Forest',))))

    def test_quantos_bloqueiam(self):
        two = [unit('A'), unit('B')]
        self.assertTrue(block_problem(unit('Hidra', "Hidra can't be blocked by more than one creature."), two))
        self.assertTrue(block_problem(unit('Troll', "Troll can't be blocked except by three or more creatures."), two))
        self.assertFalse(block_problem(unit('Troll', "Troll can't be blocked except by two or more creatures."), two))

    def test_bloqueio_obrigatorio(self):
        lure, other = unit('Isca', 'All creatures able to block Isca do so.'), unit('Outro')
        blockers = [unit('A'), unit('B', kind='Creature — Bird')]
        got = prints.lured({'Outro': [blockers[0]]}, [lure, other], blockers, lambda attacker, item: can_block(item, attacker))
        self.assertEqual({key: sorted(item.name for item in group) for key, group in got.items()}, {'Isca': ['A', 'B']})


class SumTests(SimpleTestCase):
    def fight(self, attacker, *group):
        return resolve([attacker], {attacker.id: list(group)} if group else {})

    def test_infectar_da_veneno_e_encolhe(self):
        out = self.fight(unit('Tick', 'Infect'))
        self.assertEqual((out.player_damage, out.poison), (0, 2))
        out = self.fight(unit('Tick', 'Infect'), unit('Muro', power=0, toughness=5))
        self.assertEqual((out.shrunk, out.dead), ({'Muro': 2}, set()))
        out = self.fight(unit('Tick', 'Wither'), unit('Deus', 'Indestructible', power=0, toughness=2))
        self.assertEqual(out.dead, {'Deus'})

    def test_bushido_flanquear_e_furia(self):
        self.assertEqual(self.fight(unit('Samurai', 'Bushido 1'), unit('Urso')).dead, {'Urso'})
        self.assertEqual(self.fight(unit('Lanceiro', 'Flanking'), unit('Urso')).dead, {'Urso'})
        out = self.fight(unit('Craw', 'Rampage 2', 3, 3), unit('A'), unit('B'))
        self.assertEqual(out.dead, {'A', 'B'})
        self.assertEqual(self.fight(unit('Craw', 'Whenever Craw becomes blocked, it gets +1/+1 until end of turn for each creature blocking it.', 1, 1), unit('A', power=1), unit('B', power=1)).dead, {'A'})

    def test_basilisco_protecao_e_aflicao(self):
        self.assertEqual(self.fight(unit('Basilisco', 'Whenever Basilisco blocks or becomes blocked by a non-Wall creature, destroy that creature at end of combat.', 1, 9),
                                    unit('Gigante', power=5, toughness=8)).dead, {'Gigante'})
        self.assertEqual(self.fight(unit('Lobo', '', 4, 4, colors='R'), unit('Clerigo', 'Protection from red', 1, 1)).dead, set())
        self.assertEqual(self.fight(unit('Corvo', 'Afflict 2'), unit('Urso', power=0)).drained, 2)
        self.assertEqual(self.fight(unit('Tornado', "You may have Tornado assign its combat damage as though it weren't blocked.", 6, 6), unit('Urso')).player_damage, 6)
