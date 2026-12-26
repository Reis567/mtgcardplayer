"""BOT: combos conhecidos (loops.py) e as cartas de artefato do deck do Marvin (gadgets.py), com textos reais."""
import uuid
from types import SimpleNamespace

from accounts.models import PlayerProfile
from cards.models import Card
from combos.models import Combo, ComboCard
from game.models import Game, GameObject, GamePlayer

from . import cards as C
from . import loops, triggers
from .effects import Applier, fresh
from .actor import Actor
from .brains import brain_for
from .mana import cast  # noqa: F401  (carrega o Auto-Pay antes dos testes)
from .tests import BotTableBase, make_card

T = {
    'Marvin, Murderous Mimic': ('Legendary Artifact Creature — Toy', '{2}', "Marvin has all activated abilities of creatures you control that don't have the same name as this creature.", 2, 2),
    'Pili-Pala': ('Artifact Creature — Scarecrow', '{2}', 'Flying\n{2}, {Q}: Add one mana of any color. ({Q} is the untap symbol.)', 1, 1),
    'Palladium Myr': ('Artifact Creature — Myr', '{3}', '{T}: Add {C}{C}.', 2, 2),
    'Walking Ballista': ('Artifact Creature — Construct', '{X}{X}', 'This creature enters with X +1/+1 counters on it.\n{4}: Put a +1/+1 counter on this creature.\nRemove a +1/+1 counter from this creature: It deals 1 damage to any target.', 0, 0),
    'Staff of Domination': ('Artifact', '{3}', '{1}: Untap this artifact.\n{5}, {T}: Draw a card.', None, None),
    'Rings of Brighthearth': ('Artifact', '{3}', "Whenever you activate an ability, if it isn't a mana ability, you may pay {2}. If you do, copy that ability. You may choose new targets for the copy.", None, None),
    'Towashi Guide-Bot': ('Artifact Creature — Robot', '{4}', 'When this creature enters, put a +1/+1 counter on target creature you control.\n{4}, {T}: Draw a card. This ability costs {1} less to activate for each modified creature you control. (Equipment, Auras you control, and counters are modifications.)', 3, 3),
    'Drillworks Mole': ('Artifact Creature — Mole', '{1}', '{2}, {T}: Put a +1/+1 counter on this creature and a +1/+1 counter on up to one target commander creature you control.', 1, 1),
    'Thousand-Year Elixir': ('Artifact', '{3}', 'You may activate abilities of creatures you control as though those creatures had haste.\n{1}, {T}: Untap target creature.', None, None),
    "Agatha's Soul Cauldron": ('Legendary Artifact', '{2}', "You may spend mana as though it were mana of any color to activate abilities of creatures you control.\nCreatures you control with +1/+1 counters on them have all activated abilities of all creature cards exiled with Agatha's Soul Cauldron.\n{T}: Exile target card from a graveyard. When a creature card is exiled this way, put a +1/+1 counter on target creature you control.", None, None),
    'Karn, the Great Creator': ('Legendary Planeswalker — Karn', '{4}', "Activated abilities of artifacts your opponents control can't be activated.\n+1: Until your next turn, up to one target noncreature artifact becomes an artifact creature with power and toughness each equal to its mana value.\n−2: You may reveal an artifact card you own from outside the game or choose a face-up artifact card you own in exile. Put that card into your hand.", None, None),
    'Moonsilver Key': ('Artifact', '{2}', '{1}, {T}, Sacrifice this artifact: Search your library for an artifact card with a mana ability or a basic land card, reveal it, put it into your hand, then shuffle.', None, None),
    'Selective Obliteration': ('Sorcery', '{3}{C}{C}', "Each player chooses a color. Then exile each permanent unless it's colorless or it's only the color its controller chose.", None, None),
    "Titan's Presence": ('Instant', '{3}', "As an additional cost to cast this spell, reveal a colorless creature card from your hand.\nExile target creature if its power is less than or equal to the revealed card's power.", None, None),
    "Kozilek's Command": ('Kindred Instant — Eldrazi', '{X}{C}{C}', 'Choose two —\n• Target player creates X 0/1 colorless Eldrazi Spawn creature tokens with "Sacrifice this token: Add {C}."\n• Target player scries X, then draws a card.\n• Exile target creature with mana value X or less.\n• Exile up to X target cards from graveyards.', None, None),
    'Crystalline Crawler': ('Artifact Creature — Construct', '{4}', 'Converge — This creature enters with a +1/+1 counter on it for each color of mana spent to cast it.\nRemove a +1/+1 counter from this creature: Add one mana of any color.\n{T}: Put a +1/+1 counter on this creature.', 1, 1),
    'Aetherflux Reservoir': ('Artifact', '{4}', "Whenever you cast a spell, you gain 1 life for each spell you've cast this turn.\nPay 50 life: This artifact deals 50 damage to any target.", None, None),
    'Everflowing Chalice': ('Artifact', '{0}', "Multikicker {2} (You may pay an additional {2} any number of times as you cast this spell.)\nThis artifact enters with a charge counter on it for each time it was kicked.\n{T}: Add {C} for each charge counter on this artifact.", None, None),
    'Warping Wail': ('Instant', '{1}{C}', 'Choose one —\n• Exile target creature with power or toughness 1 or less.\n• Counter target sorcery spell.\n• Create a 1/1 colorless Eldrazi Scion creature token. It has "Sacrifice this token: Add {C}."', None, None),
    'Heartstone': ('Artifact', '{3}', "Activated abilities of creatures cost {1} less to activate. This effect can't reduce the mana in that cost to less than one mana.", None, None),
}


def real(name):
    type_line, cost, text, power, toughness = T[name]
    known = Card.objects.filter(name=name).first()
    if known:
        return known
    card = make_card(name, type_line, cost, text, *(str(item) if item is not None else None for item in (power, toughness)), identity='')
    card.oracle_id, card.colors = uuid.uuid4(), ''
    card.save()
    return card


def kinds(info):
    return [(ability.cost_text, [effect.kind for effect in ability.effects]) for ability in info.abilities]


class Reading(BotTableBase):
    def info(self, name):
        return C.read_card(real(name))

    def test_nada_fica_por_ler(self):
        for name in ('Marvin, Murderous Mimic', 'Rings of Brighthearth', 'Moonsilver Key', 'Towashi Guide-Bot', 'Drillworks Mole', 'Thousand-Year Elixir',
                     'Aetherflux Reservoir', 'Crystalline Crawler', 'Selective Obliteration', "Titan's Presence", "Kozilek's Command", 'Heartstone'):
            info = self.info(name)
            self.assertEqual((info.playable, triggers.still_unread(info)), (True, []), name)

    def test_o_que_cada_uma_faz(self):
        self.assertEqual(kinds(self.info('Drillworks Mole')), [('{2}, {T}', ['counters', 'mark'])])
        self.assertEqual([effects for _, effects in kinds(self.info('Karn, the Great Creator'))], [['awaken'], ['wish']])
        self.assertEqual(len(self.info("Kozilek's Command").modes), 6)           # duas de quatro
        key = self.info('Moonsilver Key').abilities[0].effects[0]
        self.assertTrue(C.card_matches(key.target, self.info('Palladium Myr')))
        self.assertFalse(C.card_matches(key.target, self.info('Rings of Brighthearth')))
        self.assertTrue(C.card_matches(key.target, C.read_card(make_card('Forest'))))

    def test_warping_wail_tem_o_que_fazer(self):
        info = self.info('Warping Wail')
        self.assertTrue(info.playable and info.modes)

    def test_linha_mesmo_sem_apoio_continua_acusada(self):
        self.assertEqual(len(triggers.still_unread(self.info("Agatha's Soul Cauldron"))), 1)
        self.assertEqual(len(triggers.still_unread(self.info('Karn, the Great Creator'))), 1)


class Table(BotTableBase):
    levels = ('bom', 'bom')

    def setUp(self):
        super().setUp()
        loops._known.cache_clear()
        PlayerProfile.objects.filter(id=self.human.id).update(is_bot=True, bot_level='bom')       # mesa so de bots
        self.me, self.bot, self.other = self.seat(0), self.seat(1), self.seat(2)
        for gp in (self.me, self.bot, self.other):
            self.clear(gp)

    def there(self, name, gp=None, zone='battlefield', **extra):
        gp = gp or self.bot
        return GameObject.objects.create(game=self.game, card=real(name), owner=gp, controller=gp, zone=zone, **extra)

    def combo(self, names, results, **extra):
        made = Combo.objects.create(spell_id=uuid.uuid4().hex, size=len(names), results=results, digest='x', **extra)
        for name in names:
            ComboCard.objects.create(combo=made, oracle_id=Card.objects.filter(name=name).first().oracle_id, name=name)
        loops._known.cache_clear()
        return made

    def play(self):
        self.turn_of(self.bot, 9)
        self.run_bot()

    def lives(self):
        return {gp.seat_position: gp.life for gp in GamePlayer.objects.filter(game=self.game)}


class LoopTests(Table):
    TRIO = ('Marvin, Murderous Mimic', 'Pili-Pala', 'Palladium Myr')

    def trio(self, **extra):
        pieces = [self.there(name) for name in self.TRIO]
        self.combo(self.TRIO, ['Infinite colored mana', 'Infinite colorless mana'], needs='Marvin does not have summoning sickness.', **extra)
        return pieces

    def test_mana_infinita_com_balista_acaba_com_a_mesa(self):
        self.trio()
        self.there('Walking Ballista', zone='hand')
        self.play()
        lives = self.lives()
        self.assertTrue(lives[0] <= 0 and lives[2] <= 0, lives)
        self.assertTrue(any('fechou o combo' in text and 'Walking Ballista acaba com a mesa' in text for text in self.texts()), self.texts())

    def test_sem_saida_a_mana_paga_a_mao(self):
        self.trio()
        gear = self.there('Rings of Brighthearth', zone='hand')
        self.play()
        self.assertEqual(GameObject.objects.get(id=gear.id).zone, 'battlefield')
        self.assertTrue(any('mana sem fim neste turno' in text for text in self.texts()), self.texts())
        self.assertTrue(self.lives()[0] > 0)

    def test_com_gente_na_mesa_nao_comba(self):
        self.trio()
        self.there('Walking Ballista', zone='hand')
        PlayerProfile.objects.filter(id=self.human.id).update(is_bot=False)
        self.play()
        self.assertFalse(any('fechou o combo' in text for text in self.texts()))

    def test_peca_virada_ou_condicao_desconhecida_nao_vale(self):
        pieces = self.trio()
        GameObject.objects.filter(id=pieces[2].id).update(is_tapped=True)
        view = fresh(self.game.id, self.bot.seat_position)
        self.assertEqual((len(loops.known(view)), loops.ready(view)), (1, []))
        Combo.objects.update(needs='You have a way to give Aetherflux Reservoir lifelink.')
        loops._known.cache_clear()
        self.assertEqual(loops.known(fresh(self.game.id, self.bot.seat_position)), ())

    def test_combo_que_comeca_na_mao_fica_de_fora(self):
        self.trio(steps='Cast Pili-Pala by paying {2}.\nRepeat.')
        self.assertEqual(loops.known(fresh(self.game.id, self.bot.seat_position)), ())

    def test_enjoo_de_invocacao(self):
        pieces = self.trio()
        self.turn_of(self.me, 9)               # quem comeca e sorteado: na vez do bot as pecas teriam acabado de chegar
        view = fresh(self.game.id, self.bot.seat_position)
        self.assertEqual(len(loops.ready(view)), 1)
        view.perm(pieces[0].id).fresh = True
        self.assertEqual(loops.ready(view), [])

    def test_a_ultima_peca_passa_na_frente_e_as_outras_ficam_em_casa(self):
        for name in self.TRIO[:2]:
            self.there(name)
        last = self.there('Palladium Myr', zone='hand')
        self.combo(self.TRIO, ['Infinite colorless mana'])
        self.lands(self.bot, 3)
        self.put(self.bot, 'Grizzly Bears')
        view = fresh(self.game.id, self.bot.seat_position)
        self.assertEqual(len(loops.pieces(view)), 2)
        self.play()
        self.assertEqual(GameObject.objects.get(id=last.id).zone, 'battlefield')
        self.assertIsNone(self.state().get('combat'))

    def test_busca_a_peca_que_falta(self):
        from .effects import card_wish
        for name in self.TRIO[:2]:
            self.there(name)
        last = self.there('Palladium Myr', zone='library')
        view = fresh(self.game.id, self.bot.seat_position)
        from .view import library_cards
        card = next(card for card in library_cards(view) if card.id == str(last.id))
        before = card_wish(view, card)
        self.combo(self.TRIO, ['Infinite colorless mana'])
        self.assertEqual(card_wish(fresh(self.game.id, self.bot.seat_position), card), before + 8)

    def test_staff_compra_com_mana_infinita(self):
        self.assertTrue(loops.draws_with_mana(C.read_card(real('Staff of Domination')), 'C'))
        self.assertTrue(loops.kills_with_mana(C.read_card(real('Walking Ballista')), 'C', True))
        self.assertFalse(loops.kills_with_mana(C.read_card(real('Aetherflux Reservoir')), 'C', True))

    def test_laboratorio_leva_os_combos_da_lista(self):
        from laboratorio import lists
        from decks.models import Deck
        for name in self.TRIO:
            real(name)
        self.combo(self.TRIO, ['Infinite colorless mana'])
        lists._whole.cache_clear()
        cards = {card.pk: card for card in (real(name) for name in self.TRIO)}
        deck = Deck(id=uuid.uuid4(), owner=self.human, commander=next(iter(cards.values())))
        from decks.models import DeckCard
        rows = [DeckCard(deck=deck, card=card, quantity=1) for card in cards.values()]
        found = lists.combo_rows(cards, [deck], rows)
        self.assertEqual([(model.__name__, len(items)) for model, items in found], [('Combo', 1), ('ComboCard', 3)])


class GadgetTests(Table):
    def view(self):
        return fresh(self.game.id, self.bot.seat_position)

    def run_effects(self, name, effects, source=''):
        applier = Applier(self.game.id, Actor(self.game.id, self.bot), brain_for('bom'), name)
        applier.self_id = str(source)
        return applier.run(effects)

    def test_desconto_por_criatura_modificada(self):
        robot = self.there('Towashi Guide-Bot', counters={'+1/+1': 1})
        self.there('Pili-Pala', counters={'+1/+1': 1})
        self.assertEqual(self.view().perm(robot.id).info.abilities[0].mana, '{2}')

    def test_heartstone_desconta_mas_deixa_um(self):
        robot = self.there('Drillworks Mole')
        self.there('Heartstone')
        self.assertEqual(self.view().perm(robot.id).info.abilities[0].mana, '{1}')
        self.there('Heartstone')
        self.assertEqual(self.view().perm(robot.id).info.abilities[0].mana, '{1}')

    def test_elixir(self):
        myr = self.there('Drillworks Mole')
        self.assertFalse(self.view().perm(myr.id).quick)
        self.there('Thousand-Year Elixir')
        self.assertTrue(self.view().perm(myr.id).quick)

    def test_caldeirao_da_a_habilidade_e_o_marvin_copia(self):
        pot = self.there("Agatha's Soul Cauldron")
        marvin = self.there('Marvin, Murderous Mimic')
        mole = self.there('Pili-Pala')
        self.there('Drillworks Mole', gp=self.me, zone='graveyard')
        GameObject.objects.filter(id=mole.id).update(counters={'+1/+1': 1})
        done = self.run_effects("Agatha's Soul Cauldron", C.read_card(real("Agatha's Soul Cauldron")).abilities[0].effects, pot.id)
        self.assertIn('exilou Drillworks Mole', '; '.join(done.parts))
        view = self.view()
        self.assertEqual([kind for _, kind in kinds(view.perm(mole.id).info)], [['counters', 'mark']])
        self.assertIn(['counters', 'mark'], [kind for _, kind in kinds(view.perm(marvin.id).info)])

    def test_obliteracao_poupa_o_incolor(self):
        mine = self.there('Marvin, Murderous Mimic')
        green, blue = (GameObject.objects.create(game=self.game, owner=self.me, controller=self.me, zone='battlefield', card=make_card(
            name, 'Creature — Beast', cost, '', size, size)) for name, cost, size in (('Fera', '{3}{G}{G}', '5'), ('Peixe', '{U}', '1')))
        Card.objects.filter(name='Fera').update(colors='G')
        Card.objects.filter(name='Peixe').update(colors='U')
        from realtime import consumers
        consumers._card_cache.clear()
        self.run_effects('Selective Obliteration', C.read_card(real('Selective Obliteration')).effects)
        zones = {obj.card.name: obj.zone for obj in GameObject.objects.filter(id__in=[mine.id, green.id, blue.id])}
        self.assertEqual(zones, {'Marvin, Murderous Mimic': 'battlefield', 'Fera': 'battlefield', 'Peixe': 'exile'})

    def test_titan_exila_ate_o_poder_revelado(self):
        self.there('Palladium Myr', zone='hand')
        small, big = (GameObject.objects.create(game=self.game, owner=self.me, controller=self.me, zone='battlefield', card=make_card(
            name, 'Creature — Beast', '{4}', '', str(power), '4')) for name, power in (('Menor', 2), ('Maior', 7)))
        self.run_effects("Titan's Presence", C.read_card(real("Titan's Presence")).effects)
        self.assertEqual([GameObject.objects.get(id=obj.id).zone for obj in (small, big)], ['exile', 'battlefield'])

    def test_aneis_copiam_a_habilidade(self):
        self.there('Rings of Brighthearth')
        self.there('Staff of Domination')
        self.lands(self.bot, 7)
        before = GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count()
        self.play()
        text = [text for text in self.texts() if 'copiou com Rings of Brighthearth' in text]
        self.assertTrue(text, self.texts())
        self.assertGreaterEqual(before - GameObject.objects.filter(game=self.game, owner=self.bot, zone='library').count(), 2)

    def test_converge_conta_as_cores(self):
        self.there('Crystalline Crawler', zone='hand')
        for name in ('Forest', 'Island', 'Swamp', 'Mountain'):
            GameObject.objects.create(game=self.game, owner=self.bot, controller=self.bot, zone='battlefield',
                                      card=make_card(name, 'Basic Land — ' + name))
        self.play()
        obj = GameObject.objects.get(game=self.game, card__name='Crystalline Crawler')
        self.assertEqual((obj.zone, int((obj.counters or {}).get('+1/+1') or 0) >= 4), ('battlefield', True), obj.counters)

    def test_calice_so_desce_com_marcador(self):
        self.there('Everflowing Chalice', zone='hand')
        self.lands(self.bot, 4)
        self.play()
        obj = GameObject.objects.get(game=self.game, card__name='Everflowing Chalice')
        self.assertEqual((obj.zone, int((obj.counters or {}).get('charge') or 0)), ('battlefield', 2), obj.counters)

    def test_mulligan_de_graca_com_dois_terrenos(self):
        forest = C.read_card(make_card('Forest', 'Basic Land — Forest'))
        def hand(cost, size):
            info = C.read_card(make_card('Custo %d' % size, 'Artifact Creature — Golem', cost, '', '2', '2'))
            return [SimpleNamespace(info=item, name=item.name) for item in [forest] * 2 + [info] * 5]
        heavy, light = hand('{3}', 3), hand('{2}', 2)
        brain = brain_for('bom')
        self.assertTrue(brain.wants_mulligan(heavy, 0, free=True))
        self.assertFalse(brain.wants_mulligan(light, 0, free=True))
