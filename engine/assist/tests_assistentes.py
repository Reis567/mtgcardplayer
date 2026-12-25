"""ASSISTENTES: testes da leitura das cartas (habilidades ativadas, gatilhos, marcadores).

Os textos sao os do banco de cartas (Oracle em ingles), copiados como estao. Cada bloco tem os
casos que TEM de ser reconhecidos e os que NAO podem ser: o que o texto nao deixa interpretar
com seguranca fica de fora, e isso tambem e testado.

As acoes da mesa (confirmar, recusar, desfazer, lembrete privado) estao em
realtime/tests_assistentes.py.
"""
from django.test import SimpleTestCase

from . import abilities as A
from . import aims as AIM
from . import counters as K
from . import effects as E
from . import triggers as T
from .plan import TableSource
from .reader import nickname
from .sources import read_card

# nome -> (linha de tipo, texto, lealdade)
CARDS = {
    # ----- rodada 4: escolha de um modo, X e "se voce fizer"
    "Umezawa's Jitte": ('Legendary Artifact \u2014 Equipment', "Whenever equipped creature deals combat damage, put two charge counters on Umezawa's Jitte.\nRemove a charge counter from Umezawa's Jitte: Choose one \u2014\n\u2022 Equipped creature gets +2/+2 until end of turn.\n\u2022 Target creature gets -1/-1 until end of turn.\n\u2022 You gain 2 life.\nEquip {2}", ''),
    'Charming Prince': ('Creature \u2014 Human Noble', 'When this creature enters, choose one \u2014\n\u2022 Scry 2.\n\u2022 You gain 3 life.\n\u2022 Exile another target creature you own. Return it to the battlefield under your control at the beginning of the next end step.', ''),
    'Riveteers Overlook': ('Land', 'When this land enters, sacrifice it. When you do, search your library for a basic Swamp, Mountain, or Forest card, put it onto the battlefield tapped, then shuffle and you gain 1 life.', ''),
    'Kessig Wolf Run': ('Land', '{T}: Add {C}.\n{X}{R}{G}, {T}: Target creature gets +X/+0 and gains trample until end of turn.', ''),
    'Mentor of the Meek': ('Creature \u2014 Human Soldier', 'Whenever another creature you control with power 2 or less enters, you may pay {1}. If you do, draw a card.', ''),
    # ----- rodada 4: ate o fim do turno
    "Slayers' Stronghold": ('Land', '{T}: Add {C}.\n{R}{W}, {T}: Target creature gets +2/+0 and gains vigilance and haste until end of turn.', ''),
    'Elvish Warmaster': ('Creature \u2014 Elf Warrior', 'Whenever one or more other Elves you control enter, create a 1/1 green Elf Warrior creature token. This ability triggers only once each turn.\n{5}{G}{G}: Elves you control get +2/+2 and gain deathtouch until end of turn.', ''),
    'Massacre Wurm': ('Creature \u2014 Phyrexian Wurm', 'When this creature enters, creatures your opponents control get -2/-2 until end of turn.\nWhenever a creature an opponent controls dies, that player loses 2 life.', ''),
    # ----- rodada 4: efeito em uma carta escolhida (texto Oracle do banco)
    'Reclamation Sage': ('Creature \u2014 Elf Shaman', 'When this creature enters, you may destroy target artifact or enchantment.', ''),
    'Eternal Witness': ('Creature \u2014 Human Shaman', 'When this creature enters, you may return target card from your graveyard to your hand.', ''),
    'Banishing Light': ('Enchantment', 'When this enchantment enters, exile target nonland permanent an opponent controls until this enchantment leaves the battlefield.', ''),
    'Restoration Angel': ('Creature \u2014 Angel', 'Flash\nFlying\nWhen this creature enters, you may exile target non-Angel creature you control, then return that card to the battlefield under your control.', ''),
    'Voltaic Key': ('Artifact', '{1}, {T}: Untap target artifact.', ''),
    'Royal Assassin': ('Creature \u2014 Human Assassin', '{T}: Destroy target tapped creature.', ''),
    'Aether Spellbomb': ('Artifact', "{U}, Sacrifice this artifact: Return target creature to its owner's hand.\n{1}, Sacrifice this artifact: Draw a card.", ''),
    'Academy Ruins': ('Legendary Land', '{T}: Add {C}.\n{1}{U}, {T}: Put target artifact card from your graveyard on top of your library.', ''),
    'Contagion Clasp': ('Artifact', 'When this artifact enters, put a -1/-1 counter on target creature.\n{4}, {T}: Proliferate. (Choose any number of permanents and/or players, then give each another counter of each kind already there.)', ''),
    "Hazel's Brewmaster": ('Creature \u2014 Squirrel Warlock', 'Menace\nWhenever this creature enters or attacks, exile up to one target card from a graveyard and create a Food token.\nFoods you control have all activated abilities of all creature cards exiled with this creature.', ''),
    'Darksteel Colossus': ('Artifact Creature \u2014 Golem', 'Trample\nIndestructible\nIf Darksteel Colossus would be put into a graveyard from anywhere, reveal Darksteel Colossus and shuffle it into its owner\'s library instead.', ''),
    # ----- rodada 4: efeitos novos (texto Oracle do banco)
    'Impact Tremors': ('Enchantment', 'Whenever a creature you control enters, this enchantment deals 1 damage to each opponent.', ''),
    'Zulaport Cutthroat': ('Creature \u2014 Human Rogue Ally', 'Whenever this creature or another creature you control dies, each opponent loses 1 life and you gain 1 life.', ''),
    "Cathars' Crusade": ('Enchantment', 'Whenever a creature you control enters, put a +1/+1 counter on each creature you control.', ''),
    'Sai, Master Thopterist': ('Legendary Creature \u2014 Human Artificer', 'Whenever you cast an artifact spell, create a 1/1 colorless Thopter artifact creature token with flying.\n{1}{U}, Sacrifice two artifacts: Draw a card.', ''),
    'Basalt Monolith': ('Artifact', "This artifact doesn't untap during your untap step.\n{T}: Add {C}{C}{C}.\n{3}: Untap this artifact.", ''),
    "Karn's Bastion": ('Land', '{T}: Add {C}.\n{4}, {T}: Proliferate. (Choose any number of permanents and/or players, then give each another counter of each kind already there.)', ''),
    'Court of Grace': ('Enchantment', "When this enchantment enters, you become the monarch.\nAt the beginning of your upkeep, create a 1/1 white Spirit creature token with flying. If you're the monarch, create a 4/4 white Angel creature token with flying instead.", ''),
    "Innkeeper's Talent": ('Enchantment \u2014 Class', '(Gain the next level as a sorcery to add its ability.)\nAt the beginning of combat on your turn, put a +1/+1 counter on target creature you control.\n{G}: Level 2\nPermanents you control with counters on them have ward {1}.\n{3}{G}: Level 3\nIf you would put one or more counters on a permanent or player, put twice that many of each of those kinds of counters on that permanent or player instead.', ''),
    'Idol of Oblivion': ('Artifact', '{T}: Draw a card. Activate only if you created a token this turn.\n{8}, {T}, Sacrifice this artifact: Create a 10/10 colorless Eldrazi creature token.', ''),
    'The Locust God': ('Legendary Creature \u2014 God', "Flying\nWhenever you draw a card, create a 1/1 blue and red Insect creature token with flying and haste.\n{2}{U}{R}: Draw a card, then discard a card.\nWhen The Locust God dies, return it to its owner's hand at the beginning of the next end step.", ''),
    'Professional Face-Breaker': ('Creature \u2014 Human Warrior', 'Menace\nWhenever one or more creatures you control deal combat damage to a player, create a Treasure token.\nSacrifice a Treasure: Exile the top card of your library. You may play that card this turn.', ''),
    'Gilded Goose': ('Creature \u2014 Bird', 'Flying\nWhen this creature enters, create a Food token. (It\'s an artifact with "{2}, {T}, Sacrifice this token: You gain 3 life.")\n{1}{G}, {T}: Create a Food token.\n{T}, Sacrifice a Food: Add one mana of any color.', ''),
    'Jayemdae Tome': ('Artifact \u2014 Book', '{4}, {T}: Draw a card.', ''),
    'Sol Ring': ('Artifact', '{T}: Add {C}{C}.', ''),
    'Mind Stone': ('Artifact', '{T}: Add {C}.\n{1}, {T}, Sacrifice this artifact: Draw a card.', ''),
    "Commander's Sphere": ('Artifact', "{T}: Add one mana of any color in your commander's color identity.\n"
                                       'Sacrifice this artifact: Draw a card.', ''),
    'Greater Good': ('Enchantment', "Sacrifice a creature: Draw cards equal to the sacrificed creature's power, "
                                    'then discard three cards.', ''),
    'Walking Ballista': ('Artifact Creature \u2014 Construct',
                         'This creature enters with X +1/+1 counters on it.\n{4}: Put a +1/+1 counter on this creature.\n'
                         'Remove a +1/+1 counter from this creature: It deals 1 damage to any target.', ''),
    'Jace Beleren': ('Legendary Planeswalker \u2014 Jace',
                     '+2: Each player draws a card.\n\u22121: Target player draws a card.\n'
                     '\u221210: Target player mills twenty cards.', '3'),
    'Ob Nixilis Reignited': ('Legendary Planeswalker \u2014 Nixilis',
                             '+1: You draw a card and you lose 1 life.\n\u22123: Destroy target creature.\n'
                             '\u22128: Target opponent gets an emblem with "Whenever a player draws a card, you lose 2 life."',
                             '5'),
    'Ugin, the Spirit Dragon': ('Legendary Planeswalker \u2014 Ugin',
                                "+2: Ugin deals 3 damage to any target.\n\u2212X: Exile each permanent with mana value X "
                                "or less that's one or more colors.\n\u221210: You gain 7 life, draw seven cards, then put "
                                'up to seven permanent cards from your hand onto the battlefield.', '7'),
    'Chandra, Torch of Defiance': ('Legendary Planeswalker \u2014 Chandra',
                                   "+1: Exile the top card of your library. You may cast that card. If you don't, "
                                   'Chandra deals 2 damage to each opponent.\n+1: Add {R}{R}.\n'
                                   '\u22123: Chandra deals 4 damage to target creature.\n\u22127: You get an emblem with '
                                   '"Whenever you cast a spell, this emblem deals 5 damage to any target."', '4'),
    'Skullclamp': ('Artifact \u2014 Equipment', 'Equipped creature gets +1/-1.\nWhenever equipped creature dies, '
                                                'draw two cards.\nEquip {1}', ''),
    'Lightning Greaves': ('Artifact \u2014 Equipment', "Equipped creature has haste and shroud. (It can't be the "
                                                       'target of spells or abilities.)\nEquip {0}', ''),
    'Reassembling Skeleton': ('Creature \u2014 Skeleton Warrior',
                              '{1}{B}: Return this card from your graveyard to the battlefield tapped.', ''),
    'Underworld Connections': ('Enchantment \u2014 Aura', 'Enchant land\nEnchanted land has "{T}, Pay 1 life: Draw a card."', ''),
    "Urza's Saga": ("Enchantment Land \u2014 Urza's Saga",
                    '(As this Saga enters and after your draw step, add a lore counter. Sacrifice after III.)\n'
                    'I \u2014 This Saga gains "{T}: Add {C}."\n'
                    'II \u2014 This Saga gains "{2}, {T}: Create a 0/0 colorless Construct artifact creature token with '
                    "'This token gets +1/+1 for each artifact you control.'\"\n"
                    'III \u2014 Search your library for an artifact card with mana cost {0} or {1}, put it onto the '
                    'battlefield, then shuffle.', ''),
    'Deathrite Shaman': ('Creature \u2014 Elf Shaman',
                         '{T}: Exile target land card from a graveyard. Add one mana of any color. (Activate only as an '
                         'instant.)\n{B}, {T}: Exile target instant or sorcery card from a graveyard. Each opponent loses '
                         '2 life.\n{G}, {T}: Exile target creature card from a graveyard. You gain 2 life.', ''),
    'Crystal Ball': ('Artifact', '{1}, {T}: Scry 2. (Look at the top two cards of your library, then put any number of '
                                 'them on the bottom and the rest on top in any order.)', ''),
    'Staff of Domination': ('Artifact', '{1}: Untap this artifact.\n{2}, {T}: You gain 1 life.\n{3}, {T}: Untap target '
                                        'creature.\n{4}, {T}: Tap target creature.\n{5}, {T}: Draw a card.', ''),
    'Greed': ('Enchantment', '{B}, Pay 2 life: Draw a card.', ''),
    'Triskelion': ('Artifact Creature \u2014 Construct',
                   'This creature enters with three +1/+1 counters on it.\n'
                   'Remove a +1/+1 counter from this creature: It deals 1 damage to any target.', ''),
    'Hangarback Walker': ('Artifact Creature \u2014 Construct',
                          'This creature enters with X +1/+1 counters on it.\nWhen this creature dies, create a 1/1 '
                          'colorless Thopter artifact creature token with flying for each +1/+1 counter on this '
                          'creature.\n{1}, {T}: Put a +1/+1 counter on this creature.', ''),
    'Kjeldoran Outpost': ('Land', "If this land would enter, sacrifice a Plains instead. If you do, put this land onto "
                                  "the battlefield. If you don't, put it into its owner's graveyard.\n{T}: Add {W}.\n"
                                  '{1}{W}, {T}: Create a 1/1 white Soldier creature token.', ''),
    # ---- gatilhos
    'Phyrexian Arena': ('Enchantment', 'At the beginning of your upkeep, you draw a card and lose 1 life.', ''),
    'Rhystic Study': ('Enchantment', 'Whenever an opponent casts a spell, you may draw a card unless that player pays {1}.', ''),
    'Smothering Tithe': ('Enchantment', "Whenever an opponent draws a card, that player may pay {2}. If the player "
                                        "doesn't, you create a Treasure token. (It's an artifact with \"{T}, Sacrifice "
                                        'this token: Add one mana of any color.")', ''),
    'Mana Crypt': ('Artifact', 'At the beginning of your upkeep, flip a coin. If you lose the flip, this artifact '
                               'deals 3 damage to you.\n{T}: Add {C}{C}.', ''),
    'Sylvan Library': ('Enchantment', 'At the beginning of your draw step, you may draw two additional cards. If you do, '
                                      'choose two cards in your hand drawn this turn. For each of those cards, pay 4 '
                                      'life or put the card on top of your library.', ''),
    'Soul Warden': ('Creature \u2014 Human Cleric', 'Whenever another creature enters, you gain 1 life.', ''),
    'Blood Artist': ('Creature \u2014 Vampire', 'Whenever this creature or another creature dies, target player loses 1 '
                                                'life and you gain 1 life.', ''),
    'Elvish Visionary': ('Creature \u2014 Elf Shaman', 'When this creature enters, draw a card.', ''),
    'Kazandu Mammoth': ('Creature \u2014 Elephant', 'Landfall \u2014 Whenever a land you control enters, this creature '
                                                    'gets +2/+2 until end of turn.', ''),
    'Courser of Kruphix': ('Enchantment Creature \u2014 Centaur',
                           'Play with the top card of your library revealed.\nYou may play lands from the top of your '
                           'library.\nLandfall \u2014 Whenever a land you control enters, you gain 1 life.', ''),
    'Guardian Project': ('Enchantment', "Whenever a nontoken creature you control enters, if it doesn't have the same "
                                        'name as another creature you control or a creature card in your graveyard, '
                                        'draw a card.', ''),
    'Beast Whisperer': ('Creature \u2014 Elf Druid', 'Whenever you cast a creature spell, draw a card.', ''),
    'Sword of Fire and Ice': ('Artifact \u2014 Equipment',
                              'Equipped creature gets +2/+2 and has protection from red and from blue.\nWhenever equipped '
                              'creature deals combat damage to a player, this Equipment deals 2 damage to any target and '
                              'you draw a card.\nEquip {2}', ''),
    'Hellrider': ('Creature \u2014 Devil', "Haste\nWhenever a creature you control attacks, this creature deals 1 damage "
                                           "to the player or planeswalker it's attacking.", ''),
    'Dreadhorde Arcanist': ('Creature \u2014 Zombie Wizard',
                            'Trample\nWhenever this creature attacks, you may cast target instant or sorcery card with '
                            "mana value less than or equal to this creature's power from your graveyard without paying "
                            'its mana cost. If that spell would be put into your graveyard, exile it instead.', ''),
    'Chasm Skulker': ('Creature \u2014 Squid Horror',
                      'Whenever you draw a card, put a +1/+1 counter on this creature.\nWhen this creature dies, create X '
                      '1/1 blue Squid creature tokens with islandwalk, where X is the number of +1/+1 counters on this '
                      "creature. (They can't be blocked as long as defending player controls an Island.)", ''),
    "Ajani's Pridemate": ('Creature \u2014 Cat Soldier', 'Whenever you gain life, put a +1/+1 counter on this creature.', ''),
    'Luminarch Ascension': ('Enchantment',
                            "At the beginning of each opponent's end step, if you didn't lose life this turn, you may put "
                            'a quest counter on this enchantment. (Damage causes loss of life.)\n{1}{W}: Create a 4/4 '
                            'white Angel creature token with flying. Activate only if this enchantment has four or more '
                            'quest counters on it.', ''),
    'Ichor Wellspring': ('Artifact', 'When this artifact enters or is put into a graveyard from the battlefield, draw a card.', ''),
    'Fblthp, the Lost': ('Legendary Creature \u2014 Homunculus',
                         'When Fblthp enters, draw a card. If it entered from your library or was cast from your library, '
                         "draw two cards instead.\nWhen Fblthp becomes the target of a spell, shuffle Fblthp into its "
                         "owner's library.", ''),
    'Aetherflux Reservoir': ('Artifact', "Whenever you cast a spell, you gain 1 life for each spell you've cast this "
                                         'turn.\nPay 50 life: This artifact deals 50 damage to any target.', ''),
    'Underworld Dreams': ('Enchantment', 'Whenever an opponent draws a card, this enchantment deals 1 damage to that '
                                         'player.', ''),
    'Sorin Markov': ('Legendary Planeswalker \u2014 Sorin',
                     '+2: Sorin Markov deals 2 damage to any target and you gain 2 life.\n'
                     "\u22123: Target opponent's life total becomes 10.\n"
                     "\u22127: You control target player during that player's next turn.", '4'),
    'Scroll Thief': ('Creature \u2014 Merfolk Rogue', 'Whenever this creature deals combat damage to a player, draw a card.', ''),
    'Thieving Magpie': ('Creature \u2014 Bird', 'Flying\nWhenever this creature deals damage to an opponent, draw a card.', ''),
    'Toski, Bearer of Secrets': ('Legendary Creature \u2014 Squirrel',
                                 "This spell can't be countered.\nIndestructible\nToski attacks each combat if able.\n"
                                 'Whenever a creature you control deals combat damage to a player, draw a card.', ''),
    'Coastal Piracy': ('Enchantment', 'Whenever a creature you control deals combat damage to an opponent, you may draw a card.', ''),
    'Curiosity': ('Enchantment \u2014 Aura', 'Enchant creature\nWhenever enchanted creature deals damage to an opponent, '
                                             'you may draw a card.', ''),
    'Edric, Spymaster of Trest': ('Legendary Creature \u2014 Elf Rogue', 'Whenever a creature deals combat damage to one of '
                                  'your opponents, its controller may draw a card.', ''),
    'Kozilek, Butcher of Truth': ('Legendary Creature \u2014 Eldrazi',
                                  'When you cast this spell, draw four cards.\nAnnihilator 4 (Whenever this creature attacks, '
                                  'defending player sacrifices four permanents of their choice.)\nWhen Kozilek is put into a '
                                  'graveyard from anywhere, its owner shuffles their graveyard into their library.', ''),
    'Lotho, Corrupt Shirriff': ('Legendary Creature \u2014 Halfling Rogue',
                                'Whenever a player casts their second spell each turn, you lose 1 life and create a Treasure '
                                'token. (It\'s an artifact with "{T}, Sacrifice this token: Add one mana of any color.")', ''),
    'Faerie Mastermind': ('Creature \u2014 Faerie Rogue', 'Flash\nFlying\nWhenever an opponent draws their second card each '
                                                          'turn, you draw a card.\n{3}{U}: Each player draws a card.', ''),
    'Exquisite Blood': ('Enchantment', 'Whenever an opponent loses life, you gain that much life.', ''),
    'Waste Not': ('Enchantment', 'Whenever an opponent discards a creature card, create a 2/2 black Zombie creature token.\n'
                                 'Whenever an opponent discards a land card, add {B}{B}.\n'
                                 'Whenever an opponent discards a noncreature, nonland card, draw a card.', ''),
    'Megrim': ('Enchantment', 'Whenever an opponent discards a card, this enchantment deals 2 damage to that player.', ''),
    'Mystic Sanctuary': ('Land \u2014 Island', '({T}: Add {U}.)\nThis land enters tapped unless you control three or more '
                                               'other Islands.\nWhen this land enters untapped, you may put target instant or '
                                               'sorcery card from your graveyard on top of your library.', ''),
    'Fathom Mage': ('Creature \u2014 Human Wizard',
                    'Evolve (Whenever a creature you control enters, if that creature has greater power or toughness than '
                    'this creature, put a +1/+1 counter on this creature.)\n'
                    'Whenever a +1/+1 counter is put on this creature, you may draw a card.', ''),
    'Evolution Witness': ('Creature \u2014 Elf Shaman Mutant',
                          '{1}{G}: Adapt 2. (If this creature has no +1/+1 counters on it, put two +1/+1 counters on it.)\n'
                          'Whenever one or more +1/+1 counters are put on this creature, return target permanent card from '
                          'your graveyard to your hand.', ''),
    'City of Brass': ('Land', 'Whenever this land becomes tapped, it deals 1 damage to you.\n{T}: Add one mana of any color.', ''),
    'Korvold, Fae-Cursed King': ('Legendary Creature \u2014 Dragon Noble',
                                 'Flying\nWhenever Korvold enters or attacks, sacrifice another permanent.\n'
                                 'Whenever you sacrifice a permanent, put a +1/+1 counter on Korvold and draw a card.', ''),
    'Evolving Wilds': ('Land', '{T}, Sacrifice this land: Search your library for a basic land card, put it onto the '
                               'battlefield tapped, then shuffle.', ''),
    'Polluted Delta': ('Land', '{T}, Pay 1 life, Sacrifice this land: Search your library for an Island or Swamp card, put it '
                               'onto the battlefield, then shuffle.', ''),
    'Burnished Hart': ('Artifact Creature \u2014 Elk', '{3}, Sacrifice this creature: Search your library for up to two basic '
                                                       'land cards, put them onto the battlefield tapped, then shuffle.', ''),
    'Solemn Simulacrum': ('Artifact Creature \u2014 Golem',
                          'When this creature enters, you may search your library for a basic land card, put that card onto '
                          'the battlefield tapped, then shuffle.\nWhen this creature dies, you may draw a card.', ''),
    'Necropotence': ('Enchantment', 'Skip your draw step.\nWhenever you discard a card, exile that card from your '
                                    'graveyard.\nPay 1 life: Exile the top card of your library face down. Put that card '
                                    'into your hand at the beginning of your next end step.', ''),
    'Verdant Force': ('Creature \u2014 Elemental', 'At the beginning of each upkeep, create a 1/1 green Saproling creature token.', ''),
    'Managorger Hydra': ('Creature \u2014 Hydra', 'Trample\nWhenever a player casts a spell, put a +1/+1 counter on this creature.', ''),
    'Lumengrid Sentinel': ('Creature \u2014 Human Wizard', 'Flying\nWhenever an artifact you control enters, you may tap target permanent.', ''),
    'Mystic Remora': ('Enchantment', 'Cumulative upkeep {1} (At the beginning of your upkeep, put an age counter on this '
                                     'permanent, then sacrifice it unless you pay its upkeep cost for each age counter on '
                                     'it.)\nWhenever an opponent casts a noncreature spell, you may draw a card unless '
                                     'that player pays {4}.', ''),
    "Atraxa, Praetors' Voice": ('Legendary Creature \u2014 Phyrexian Angel Horror',
                                'Flying, vigilance, deathtouch, lifelink\nAt the beginning of your end step, proliferate. '
                                '(Choose any number of permanents and/or players, then give each another counter of each '
                                'kind already there.)', ''),
    # ---- marcadores
    'History of Benalia': ('Enchantment \u2014 Saga',
                           '(As this Saga enters and after your draw step, add a lore counter. Sacrifice after III.)\n'
                           'I, II \u2014 Create a 2/2 white Knight creature token with vigilance.\n'
                           'III \u2014 Knights you control get +2/+1 until end of turn.', ''),
    'Tangle Wire': ('Artifact', "Fading 4 (This artifact enters with four fade counters on it. At the beginning of your "
                                "upkeep, remove a fade counter from it. If you can't, sacrifice it.)\nAt the beginning of "
                                "each player's upkeep, that player taps an untapped artifact, creature, or land they "
                                'control for each fade counter on this artifact.', ''),
    'Everflowing Chalice': ('Artifact', 'Multikicker {2} (You may pay an additional {2} any number of times as you cast '
                                        'this spell.)\nThis artifact enters with a charge counter on it for each time it '
                                        'was kicked.\n{T}: Add {C} for each charge counter on this artifact.', ''),
    'Arcbound Ravager': ('Artifact Creature \u2014 Beast',
                         'Sacrifice an artifact: Put a +1/+1 counter on this creature.\nModular 1 (This creature enters '
                         'with a +1/+1 counter on it. When it dies, you may put its +1/+1 counters on target artifact '
                         'creature.)', ''),
    'Joraga Treespeaker': ('Creature \u2014 Elf Druid',
                           'Level up {1}{G} ({1}{G}: Put a level counter on this. Level up only as a sorcery.)\n'
                           'LEVEL 1-4\n1/2\n{T}: Add {G}{G}.\nLEVEL 5+\n1/4\nElves you control have "{T}: Add {G}{G}."', ''),
    'The Great Henge': ('Legendary Artifact',
        'This spell costs {X} less to cast, where X is the greatest power among creatures you control.\n{T}: Add {G}{G}. You gain 2 life.\nWhenever a nontoken creature you control enters, put a +1/+1 counter on it and draw a card.', ''),
    'Krenko, Mob Boss': ('Legendary Creature \u2014 Goblin Warrior',
        '{T}: Create X 1/1 red Goblin creature tokens, where X is the number of Goblins you control.', ''),
    'Sanguine Bond': ('Enchantment',
        'Whenever you gain life, target opponent loses that much life.', ''),
    'The One Ring': ('Legendary Artifact',
        'Indestructible\nWhen The One Ring enters, if you cast it, you gain protection from everything until your next turn.\nAt the beginning of your upkeep, you lose 1 life for each burden counter on The One Ring.\n{T}: Put a burden counter on The One Ring, then draw a card for each burden counter on The One Ring.', ''),
    'Surrak and Goreclaw': ('Legendary Creature \u2014 Human Bear',
        'Trample\nOther creatures you control have trample.\nWhenever another nontoken creature you control enters, put a +1/+1 counter on it. It gains haste until end of turn.', ''),
    'Kiki-Jiki, Mirror Breaker': ('Legendary Creature \u2014 Goblin Shaman',
        "Haste\n{T}: Create a token that's a copy of target nonlegendary creature you control, except it has haste. Sacrifice it at the beginning of the next end step.", ''),
    'Miirym, Sentinel Wyrm': ('Legendary Creature \u2014 Dragon Spirit',
        "Flying, ward {2}\nWhenever another nontoken Dragon you control enters, create a token that's a copy of it, except the token isn't legendary.", ''),
    'Glaring Fleshraker': ('Creature \u2014 Eldrazi Drone',
        'Whenever you cast a colorless spell, create a 0/1 colorless Eldrazi Spawn creature token with "Sacrifice this token: Add {C}."\nWhenever another colorless creature you control enters, this creature deals 1 damage to each opponent.', ''),
    "Elspeth, Sun's Champion": ('Legendary Planeswalker \u2014 Elspeth',
        '+1: Create three 1/1 white Soldier creature tokens.\n\u22123: Destroy all creatures with power 4 or greater.\n\u22127: You get an emblem with "Creatures you control get +2/+2 and have flying."', '4'),
    'Mossborn Hydra': ('Creature \u2014 Elemental Hydra',
        "Trample (This creature can deal excess combat damage to the player or planeswalker it's attacking.)\nThis creature enters with a +1/+1 counter on it.\nLandfall \u2014 Whenever a land you control enters, double the number of +1/+1 counters on this creature.", ''),
    'Castle Locthwain': ('Land',
        'This land enters tapped unless you control a Swamp.\n{T}: Add {B}.\n{1}{B}{B}, {T}: Draw a card, then you lose life equal to the number of cards in your hand.', ''),
    'Craterhoof Behemoth': ('Creature \u2014 Beast',
        'Haste\nWhen this creature enters, creatures you control gain trample and get +X/+X until end of turn, where X is the number of creatures you control.', ''),
    'Grist, the Hunger Tide': ('Legendary Planeswalker \u2014 Grist',
        "As long as Grist isn't on the battlefield, it's a 1/1 Insect creature in addition to its other types.\n+1: Create a 1/1 black and green Insect creature token, then mill a card. If an Insect card was milled this way, put a loyalty counter on Grist and repeat this process.\n\u22122: You may sacrifice a creature. When you do, destroy target creature or planeswalker.\n\u22125: Each opponent loses life equal to the number of creature cards in your graveyard.", '3'),
    'Simic Growth Chamber': ('Land',
        "This land enters tapped.\nWhen this land enters, return a land you control to its owner's hand.\n{T}: Add {G}{U}.", ''),
    'Undercity Sewers': ('Land \u2014 Island Swamp',
        '({T}: Add {U} or {B}.)\nThis land enters tapped.\nWhen this land enters, surveil 1. (Look at the top card of your library. You may put it into your graveyard.)', ''),
    'Arboreal Grazer': ('Creature \u2014 Sloth Beast',
        'Reach\nWhen this creature enters, you may put a land card from your hand onto the battlefield tapped.', ''),
    'Embercleave': ('Legendary Artifact \u2014 Equipment',
        'Flash\nThis spell costs {1} less to cast for each attacking creature you control.\nWhen Embercleave enters, attach it to target creature you control.\nEquipped creature gets +1/+1 and has double strike and trample.\nEquip {3}', ''),
    'Rancor': ('Enchantment \u2014 Aura',
        "Enchant creature\nEnchanted creature gets +2/+0 and has trample.\nWhen this Aura is put into a graveyard from the battlefield, return it to its owner's hand.", ''),
    'Wilderness Reclamation': ('Enchantment',
        'At the beginning of your end step, untap all lands you control.', ''),
    'Jeskai Ascendancy': ('Enchantment',
        'Whenever you cast a noncreature spell, creatures you control get +1/+1 until end of turn. Untap those creatures.\nWhenever you cast a noncreature spell, you may draw a card. If you do, discard a card.', ''),
    'Wilhelt, the Rotcleaver': ('Legendary Creature \u2014 Zombie Warrior',
        "Whenever another Zombie you control dies, if it didn't have decayed, create a 2/2 black Zombie creature token with decayed. (It can't block. When it attacks, sacrifice it at end of combat.)\nAt the beginning of your end step, you may sacrifice a Zombie. If you do, draw a card.", ''),
    'Incubation Druid': ('Creature \u2014 Elf Druid',
        '{T}: Add one mana of any type that a land you control could produce. If this creature has a +1/+1 counter on it, add three mana of that type instead.\n{3}{G}{G}: Adapt 3. (If this creature has no +1/+1 counters on it, put three +1/+1 counters on it.)', ''),
    'Freed from the Real': ('Enchantment \u2014 Aura',
        'Enchant creature\n{U}: Tap enchanted creature.\n{U}: Untap enchanted creature.', ''),
    'Ojer Taq, Deepest Foundation': ('Legendary Creature \u2014 God // Land',
        "Vigilance\nIf one or more creature tokens would be created under your control, three times that many of those tokens are created instead.\nWhen Ojer Taq dies, return it to the battlefield tapped and transformed under its owner's control.", ''),
    'Springbloom Druid': ('Creature \u2014 Elf Druid',
        'When this creature enters, you may sacrifice a land. If you do, search your library for up to two basic land cards, put them onto the battlefield tapped, then shuffle.', ''),
    "Hero's Blade": ('Artifact \u2014 Equipment',
        'Equipped creature gets +3/+2.\nWhenever a legendary creature you control enters, you may attach this Equipment to it.\nEquip {4} ({4}: Attach to target creature you control. Equip only as a sorcery.)', ''),
    'Temur Sabertooth': ('Creature \u2014 Cat',
        "{1}{G}: You may return another creature you control to its owner's hand. If you do, this creature gains indestructible until end of turn.", ''),
    'Bojuka Bog': ('Land',
        "This land enters tapped.\nWhen this land enters, exile target player's graveyard.\n{T}: Add {B}.", ''),
    'Temple Bell': ('Artifact',
        '{T}: Each player draws a card.', ''),
    'Grave Pact': ('Enchantment',
        'Whenever a creature you control dies, each other player sacrifices a creature of their choice.', ''),
    'Fleshbag Marauder': ('Creature \u2014 Zombie Warrior',
        'When this creature enters, each player sacrifices a creature of their choice.', ''),
    'Hedron Crab': ('Creature \u2014 Crab',
        'Landfall \u2014 Whenever a land you control enters, target player mills three cards. (They put the top three cards of their library into their graveyard.)', ''),
    'Mindcrank': ('Artifact',
        'Whenever an opponent loses life, that player mills that many cards. (Damage causes loss of life.)', ''),
    'Burglar Rat': ('Creature \u2014 Rat',
        'When this creature enters, each opponent discards a card.', ''),
    'Howling Mine': ('Artifact',
        "At the beginning of each player's draw step, if this artifact is untapped, that player draws an additional card.", ''),
    'Liliana, Dreadhorde General': ('Legendary Planeswalker \u2014 Liliana',
        'Whenever a creature you control dies, draw a card.\n+1: Create a 2/2 black Zombie creature token.\n\u22124: Each player sacrifices two creatures of their choice.\n\u22129: Each opponent chooses a permanent they control of each permanent type and sacrifices the rest.', '6'),
    "Gaea's Cradle": ('Legendary Land',
        '{T}: Add {G} for each creature you control.', ''),
    'Priest of Titania': ('Creature \u2014 Elf Druid',
        '{T}: Add {G} for each Elf on the battlefield.', ''),
    'Mystic Gate': ('Land',
        '{T}: Add {C}.\n{W/U}, {T}: Add {W}{W}, {W}{U}, or {U}{U}.', ''),
    'Coldsteel Heart': ('Snow Artifact',
        'This artifact enters tapped.\nAs this artifact enters, choose a color.\n{T}: Add one mana of the chosen color.', ''),
    'Cavern of Souls': ('Land',
        "As this land enters, choose a creature type.\n{T}: Add {C}.\n{T}: Add one mana of any color. Spend this mana only to cast a creature spell of the chosen type, and that spell can't be countered.", ''),
    'Relic of Sauron': ('Artifact',
        '{T}: Add two mana in any combination of {U}, {B}, and/or {R}.\n{3}, {T}: Draw two cards, then discard a card.', ''),
    'Sanctum Weaver': ('Enchantment Creature \u2014 Dryad',
        '{T}: Add X mana of any one color, where X is the number of enchantments you control.', ''),
    'Mox Amber': ('Legendary Artifact',
        '{T}: Add one mana of any color among legendary creatures and planeswalkers you control.', ''),
    'Black Market': ('Enchantment',
        'Whenever a creature dies, put a charge counter on this enchantment.\nAt the beginning of your first main phase, add {B} for each charge counter on this enchantment.', ''),
    'Selvala, Heart of the Wilds': ('Legendary Creature \u2014 Elf Scout',
        "Whenever another creature enters, its controller may draw a card if its power is greater than each other creature's power.\n{G}, {T}: Add X mana in any combination of colors, where X is the greatest power among creatures you control.", ''),
    'Astral Cornucopia': ('Artifact',
        'This artifact enters with X charge counters on it.\n{T}: Choose a color. Add one mana of that color for each charge counter on this artifact.', ''),
    'Castle Garenbrig': ('Land',
        'This land enters tapped unless you control a Forest.\n{T}: Add {G}.\n{2}{G}{G}, {T}: Add six {G}. Spend this mana only to cast creature spells or activate abilities of creatures.', ''),
    'Lotus Cobra': ('Creature \u2014 Snake',
        'Landfall \u2014 Whenever a land you control enters, add one mana of any color.', ''),
    'Hardened Scales': ('Enchantment',
        'If one or more +1/+1 counters would be put on a creature you control, that many plus one +1/+1 counters are put on it instead.', ''),
    'Doubling Season': ('Enchantment',
        'If an effect would create one or more tokens under your control, it creates twice that many of those tokens instead.\nIf an effect would put one or more counters on a permanent you control, it puts twice that many of those counters on that permanent instead.', ''),
    'Vorinclex, Monstrous Raider': ('Legendary Creature \u2014 Phyrexian Praetor',
        'Trample, haste\nIf you would put one or more counters on a permanent or player, put twice that many of each of those kinds of counters on that permanent or player instead.\nIf an opponent would put one or more counters on a permanent or player, they put half that many of each of those kinds of counters on that permanent or player instead, rounded down.', ''),
    'Winding Constrictor': ('Creature \u2014 Snake',
        'If one or more counters would be put on an artifact or creature you control, that many plus one of each of those kinds of counters are put on that permanent instead.\nIf you would get one or more counters, you get that many plus one of each of those kinds of counters instead.', ''),
    'Primal Vigor': ('Enchantment',
        'If one or more tokens would be created, twice that many of those tokens are created instead.\nIf one or more +1/+1 counters would be put on a creature, twice that many +1/+1 counters are put on that creature instead.', ''),
    'Steel Overseer': ('Artifact Creature \u2014 Construct',
        '{T}: Put a +1/+1 counter on each artifact creature you control.', ''),
    'Kalonian Hydra': ('Creature \u2014 Hydra',
        'Trample\nThis creature enters with four +1/+1 counters on it.\nWhenever this creature attacks, double the number of +1/+1 counters on each creature you control.', ''),
    'Fynn, the Fangbearer': ('Legendary Creature \u2014 Human Warrior',
        'Deathtouch (Any amount of damage this deals to a creature is enough to destroy it.)\nWhenever a creature you control with deathtouch deals combat damage to a player, that player gets two poison counters. (A player with ten or more poison counters loses the game.)', ''),
    'Assemble the Legion': ('Enchantment',
        'At the beginning of your upkeep, put a muster counter on this enchantment. Then create a 1/1 red and white Soldier creature token with haste for each muster counter on this enchantment.', ''),
    'Arixmethes, Slumbering Isle': ('Legendary Creature \u2014 Kraken',
        "Arixmethes enters tapped with five slumber counters on it.\nAs long as Arixmethes has a slumber counter on it, it's a land. (It's not a creature.)\nWhenever you cast a spell, you may remove a slumber counter from Arixmethes.\n{T}: Add {G}{U}.", ''),
    'Toxrill, the Corrosive': ('Legendary Creature \u2014 Slug Horror',
        "At the beginning of each end step, put a slime counter on each creature you don't control.\nCreatures you don't control get -1/-1 for each slime counter on them.\nWhenever a creature you don't control with a slime counter on it dies, create a 1/1 black Slug creature token.\n{U}{B}, Sacrifice a Slug: Draw a card.", ''),
    "Lae'zel, Vlaakith's Champion": ('Legendary Creature \u2014 Gith Warrior',
        'If you would put one or more counters on a creature or planeswalker you control or on yourself, put that many plus one of each of those kinds of counters on that permanent or player instead.\nChoose a Background (You can have a Background as a second commander.)', ''),
    'Archfiend of Ifnir': ('Creature \u2014 Demon',
        'Flying\nWhenever you cycle or discard another card, put a -1/-1 counter on each creature your opponents control.\nCycling {2} ({2}, Discard this card: Draw a card.)', ''),
    'Gruul Signet': ('Artifact',
        '{1}, {T}: Add {R}{G}.', ''),
    'Fire-Lit Thicket': ('Land',
        '{T}: Add {C}.\n{R/G}, {T}: Add {R}{R}, {R}{G}, or {G}{G}.', ''),
    'Loran of the Third Path': ('Legendary Creature \u2014 Human Artificer',
        'Vigilance\nWhen Loran enters, destroy up to one target artifact or enchantment.\n{T}: You and target opponent each draw a card.', ''),
    'Orcish Bowmasters': ('Creature \u2014 Orc Archer',
        'Flash\nWhen this creature enters and whenever an opponent draws a card except the first one they draw in each of their draw steps, this creature deals 1 damage to any target. Then amass Orcs 1.', ''),
    'Mirkwood Bats': ('Creature \u2014 Bat',
        'Flying\nWhenever you create or sacrifice a token, each opponent loses 1 life.', ''),
    'Teval, the Balanced Scale': ('Legendary Creature \u2014 Spirit Dragon',
        'Flying\nWhenever Teval attacks, mill three cards. Then you may return a land card from your graveyard to the battlefield tapped.\nWhenever one or more cards leave your graveyard, create a 2/2 black Zombie Druid creature token.', ''),
    "Nadier's Nightblade": ('Creature \u2014 Elf Warrior',
        'Whenever a token you control leaves the battlefield, each opponent loses 1 life and you gain 1 life.', ''),
    'Disciple of the Vault': ('Creature \u2014 Human Cleric',
        'Whenever an artifact is put into a graveyard from the battlefield, you may have target opponent lose 1 life.', ''),
    'Marionette Apprentice': ('Creature \u2014 Human Artificer',
        'Fabricate 1 (When this creature enters, put a +1/+1 counter on it or create a 1/1 colorless Servo artifact creature token.)\nWhenever another creature or artifact you control is put into a graveyard from the battlefield, each opponent loses 1 life.', ''),
    'Titania, Protector of Argoth': ('Legendary Creature \u2014 Elemental',
        'When Titania enters, return target land card from your graveyard to the battlefield.\nWhenever a land you control is put into a graveyard from the battlefield, create a 5/3 green Elemental creature token.', ''),
    'Esper Sentinel': ('Artifact Creature \u2014 Human Soldier',
        "Whenever an opponent casts their first noncreature spell each turn, draw a card unless that player pays {X}, where X is this creature's power.", ''),
    'Zenith Chronicler': ('Artifact Creature \u2014 Phyrexian Construct',
        'Whenever a player casts their first multicolored spell each turn, each other player draws a card.', ''),
    'Trouble in Pairs': ('Enchantment',
        'If an opponent would begin an extra turn, that player skips that turn instead.\nWhenever an opponent attacks you with two or more creatures, draws their second card each turn, or casts their second spell each turn, you draw a card.', ''),
    "Kaya's Ghostform": ('Enchantment \u2014 Aura',
        'Enchant creature or planeswalker you control\nWhen enchanted permanent dies or is put into exile, return that card to the battlefield under your control.', ''),
    'Terrasymbiosis': ('Enchantment',
        'Whenever you put one or more +1/+1 counters on a creature you control, you may draw that many cards. Do this only once each turn.', ''),
    'Simic Ascendancy': ('Enchantment',
        '{1}{G}{U}: Put a +1/+1 counter on target creature you control.\nWhenever one or more +1/+1 counters are put on a creature you control, put that many growth counters on this enchantment.\nAt the beginning of your upkeep, if this enchantment has twenty or more growth counters on it, you win the game.', ''),
    'Burgeoning': ('Enchantment',
        'Whenever an opponent plays a land, you may put a land card from your hand onto the battlefield.', ''),
    'Archivist of Oghma': ('Creature \u2014 Halfling Cleric',
        'Flash\nWhenever an opponent searches their library, you gain 1 life and draw a card.', ''),
    'Up the Beanstalk': ('Enchantment',
        'When this enchantment enters and whenever you cast a spell with mana value 5 or greater, draw a card.', ''),
    'Tome of Legends': ('Artifact \u2014 Book',
        'This artifact enters with a page counter on it.\nWhenever your commander enters or attacks, put a page counter on this artifact.\n{1}, {T}, Remove a page counter from this artifact: Draw a card.', ''),
    'Wizard Class': ('Enchantment \u2014 Class',
        '(Gain the next level as a sorcery to add its ability.)\nYou have no maximum hand size.\n{2}{U}: Level 2\nWhen this Class becomes level 2, draw two cards.\n{4}{U}: Level 3\nWhenever you draw a card, put a +1/+1 counter on target creature you control.', ''),
    'Party Dude': ('Enchantment \u2014 Class',
        '(Gain the next level as a sorcery to add its ability.)\nWhen this Class enters, each player creates a Food token.\n{1}{G}: Level 2\nWhenever an artifact an opponent controls is put into a graveyard from the battlefield, draw a card.\n{4}{G}: Level 3\nWhenever one or more of your opponents are attacked, up to one target attacking creature gets +X/+X until end of turn, where X is the number of cards in your hand.', ''),
    "Vanquisher's Banner": ('Artifact',
        'As this artifact enters, choose a creature type.\nCreatures you control of the chosen type get +1/+1.\nWhenever you cast a creature spell of the chosen type, draw a card.', ''),
    'Bred for the Hunt': ('Enchantment',
        'Whenever a creature you control with a +1/+1 counter on it deals combat damage to a player, you may draw a card.', ''),
    'Scrap Trawler': ('Artifact Creature \u2014 Construct',
        'Whenever this creature dies or another artifact you control is put into a graveyard from the battlefield, return to your hand target artifact card in your graveyard with lesser mana value.', ''),
    'Angel of Mercy': ('Creature \u2014 Angel',
        'Flying\nWhen this creature enters, you gain 3 life.', ''),
    'Witch-king of Angmar': ('Legendary Creature \u2014 Wraith Noble',
        'Flying\nWhenever one or more creatures deal combat damage to you, each opponent sacrifices a creature of their choice that dealt combat damage to you this turn. The Ring tempts you.\nDiscard a card: Witch-king of Angmar gains indestructible until end of turn. Tap him.', ''),
    'Luminous Broodmoth': ('Creature \u2014 Insect',
        "Flying\nWhenever a creature you control without flying dies, return it to the battlefield under its owner's control with a flying counter on it.", ''),
    'Carpet of Flowers': ('Enchantment',
        "At the beginning of each of your main phases, if you haven't added mana with this ability this turn, you may add X mana of any one color, where X is the number of Islands target opponent controls.", ''),
    'Horizon Explorer': ('Creature \u2014 Insect Scout',
        'Lands you control enter untapped.\nWhenever you attack a player, create a Lander token. (It\'s an artifact with "{2}, {T}, Sacrifice this token: Search your library for a basic land card, put it onto the battlefield tapped, then shuffle.")', ''),
    'Parallel Lives': ('Enchantment',
        'If an effect would create one or more tokens under your control, it creates twice that many of those tokens instead.', ''),
    'Mondrak, Glory Dominus': ('Legendary Creature \u2014 Phyrexian Horror',
        'If one or more tokens would be created under your control, twice that many of those tokens are created instead.\n{1}{W/P}{W/P}, Sacrifice two other artifacts and/or creatures: Put an indestructible counter on Mondrak. ({W/P} can be paid with either {W} or 2 life.)', ''),
    'Chatterfang, Squirrel General': ('Legendary Creature \u2014 Squirrel Warrior',
        "Forestwalk (This creature can't be blocked as long as defending player controls a Forest.)\nIf one or more tokens would be created under your control, those tokens plus that many 1/1 green Squirrel creature tokens are created instead.\n{B}, Sacrifice X Squirrels: Target creature gets +X/-X until end of turn.", ''),
    'Academy Manufactor': ('Artifact Creature \u2014 Assembly-Worker',
        'If you would create a Clue, Food, or Treasure token, instead create one of each.', ''),
    'Molten Echoes': ('Enchantment',
        "As this enchantment enters, choose a creature type.\nWhenever a nontoken creature you control of the chosen type enters, create a token that's a copy of that creature. That token gains haste. Exile it at the beginning of the next end step.", ''),
    'Regisaur Alpha': ('Creature \u2014 Dinosaur',
        'Other Dinosaurs you control have haste.\nWhen this creature enters, create a 3/3 green Dinosaur creature token with trample.', ''),
    'Ivy Lane Denizen': ('Creature \u2014 Elf Warrior',
        'Whenever another green creature you control enters, put a +1/+1 counter on target creature.', ''),
    'Midnight Reaper': ('Creature \u2014 Zombie Knight',
        'Whenever a nontoken creature you control dies, this creature deals 1 damage to you and you draw a card.', ''),
    'Amulet of Vigor': ('Artifact',
        'Whenever a permanent you control enters tapped, untap it.', ''),
    'Anim Pakal, Thousandth Moon': ('Legendary Creature \u2014 Human Soldier',
        'Whenever you attack with one or more non-Gnome creatures, put a +1/+1 counter on Anim Pakal, then create X 1/1 colorless Gnome artifact creature tokens that are tapped and attacking, where X is the number of +1/+1 counters on Anim Pakal.', ''),
    'Nalfeshnee': ('Creature \u2014 Beast Demon',
        'Flying\nWhenever you cast a spell from exile, copy it. You may choose new targets for the copy. If it\'s a permanent spell, the copy gains haste and "At the beginning of the end step, sacrifice this permanent." (A copy of a permanent spell becomes a token.)', ''),
    'City of Traitors': ('Land',
        'When you play another land, sacrifice this land.\n{T}: Add {C}{C}.', ''),
    'Kambal, Profiteering Mayor': ('Legendary Creature \u2014 Human Advisor',
        "Whenever one or more tokens your opponents control enter, for each of them, create a tapped token that's a copy of it. This ability triggers only once each turn.\nWhenever one or more tokens you control enter, each opponent loses 1 life and you gain 1 life.", ''),
    'Helm of the Host': ('Legendary Artifact \u2014 Equipment',
        "At the beginning of combat on your turn, create a token that's a copy of equipped creature, except the token isn't legendary. That token gains haste.\nEquip {5}", ''),
    "Tarrian's Soulcleaver": ('Legendary Artifact \u2014 Equipment',
        'Equipped creature has vigilance.\nWhenever another artifact or creature is put into a graveyard from the battlefield, put a +1/+1 counter on equipped creature.\nEquip {2}', ''),
}


def abilities(name):
    type_line, text, _ = CARDS[name]
    return A.listed(A.read_abilities(name, type_line, text))


def triggers(name):
    type_line, text, _ = CARDS[name]
    return T.read_triggers(name, type_line, text)


def suggestions(name):
    type_line, text, loyalty = CARDS[name]
    return K.read_counters(name, type_line, text, loyalty)


def kinds(ability):
    return [part.kind for part in ability.parts]


def effects(found):
    return [(effect.kind, effect.amount) for effect in found.effects]


def island(index, tapped=False):
    found = read_card('Island', 'Basic Land \u2014 Island', '({T}: Add {U}.)', {})
    return TableSource(id='island-%d' % index, name='Island', options=list(found.options), kind='land', tapped=tapped)


class AbilityReadingTests(SimpleTestCase):
    def test_custo_e_efeito_simples(self):
        (tome,) = abilities('Jayemdae Tome')
        self.assertEqual(kinds(tome), [A.MANA, A.TAP])
        self.assertEqual(tome.mana_cost, '{4}')
        self.assertEqual(effects(tome), [(E.DRAW, 1)])
        self.assertEqual(tome.manual, ())

    def test_habilidade_de_mana_simples_fica_no_clique_de_sempre(self):
        self.assertEqual(abilities('Sol Ring'), [])
        (stone,) = abilities('Mind Stone')     # so a segunda linha entra no menu
        self.assertEqual(kinds(stone), [A.MANA, A.TAP, A.SAC_SELF])
        self.assertEqual(effects(stone), [(E.DRAW, 1)])
        (sphere,) = abilities("Commander's Sphere")
        self.assertEqual(kinds(sphere), [A.SAC_SELF])

    def test_custo_com_outra_permanente_fica_para_o_jogador(self):
        (good,) = abilities('Greater Good')
        self.assertEqual(kinds(good), [A.MANUAL])
        self.assertEqual(good.manual, ('Sacrifice a creature',))
        self.assertEqual(good.effects, ())      # "equal to the sacrificed creature's power": nao e numero fixo
        ravager = abilities('Arcbound Ravager')[0]
        self.assertEqual(ravager.manual, ('Sacrifice an artifact',))
        self.assertEqual(effects(ravager), [(E.COUNTER, 1)])

    def test_marcador_como_custo_e_como_efeito(self):
        grow, shoot = abilities('Walking Ballista')
        self.assertEqual(effects(grow), [(E.COUNTER, 1)])
        self.assertEqual(grow.effects[0].counter, '+1/+1')
        self.assertEqual(kinds(shoot), [A.REMOVE_COUNTER])
        self.assertEqual((shoot.parts[0].amount, shoot.parts[0].counter), (1, '+1/+1'))
        self.assertEqual([(effect.kind, effect.who) for effect in shoot.effects], [(E.PLAYER_LOSE, E.ANY_TARGET)])   # "it" e a Ballista

    def test_lealdade(self):
        plus, minus, last = abilities('Jace Beleren')
        self.assertEqual([item.parts[0].amount for item in (plus, minus, last)], [2, -1, -10])
        self.assertTrue(all(item.kind == A.LOYALTY_ABILITY for item in (plus, minus, last)))
        self.assertEqual([(effect.kind, effect.word, effect.dest) for effect in plus.effects], [(E.PEOPLE, 'draw', 'each')])
        draw = abilities('Ob Nixilis Reignited')[0]
        self.assertEqual(effects(draw), [(E.DRAW, 1), (E.LOSE, 1)])
        ugin = abilities('Ugin, the Spirit Dragon')
        self.assertTrue(ugin[1].parts[0].variable and ugin[1].has_x)
        self.assertEqual(ugin[2].effects, ())   # ganha vida, compra E poe cartas no campo: nada e aplicado pela metade
        mana = abilities('Chandra, Torch of Defiance')[1]
        self.assertEqual([(effect.kind, effect.options) for effect in mana.effects], [(E.MANA, (('R', 'R'),))])

    def test_equipar(self):
        (equip,) = abilities('Skullclamp')
        self.assertEqual((equip.kind, equip.word, equip.after, equip.mana_cost), (A.KEYWORD, 'Equip', 'attach', '{1}'))
        (greaves,) = abilities('Lightning Greaves')
        self.assertEqual(greaves.mana_cost, '{0}')

    def test_fora_do_campo_entre_aspas_e_capitulo_nao_entram(self):
        self.assertEqual(abilities('Reassembling Skeleton'), [])      # so vale no cemiterio
        self.assertEqual(abilities('Underworld Connections'), [])     # a habilidade e do terreno encantado
        self.assertEqual(abilities("Urza's Saga"), [])                # capitulos sao gatilhos
        self.assertEqual(abilities('Rhystic Study'), [])
        self.assertEqual(abilities('Sword of Fire and Ice')[0].word, 'Equip')
        self.assertEqual(len(abilities('Sword of Fire and Ice')), 1)

    def test_efeito_com_alvo_e_lido_com_o_alvo_do_texto(self):
        first, second, third = abilities('Deathrite Shaman')
        self.assertEqual([(effect.kind, effect.aim) for effect in first.effects],
                         [(E.EXILE, 'target land card from a graveyard'), (E.MANA, '')])
        self.assertEqual([effect.kind for effect in second.effects], [E.EXILE, E.OPP_LOSE])
        self.assertEqual([effect.kind for effect in third.effects], [E.EXILE, E.GAIN])
        ball = abilities('Crystal Ball')[0]
        self.assertEqual(effects(ball), [(E.SCRY, 2)])
        staff = abilities('Staff of Domination')
        self.assertEqual([effects(item) for item in staff], [[(E.UNTAP_SELF, 1)], [(E.GAIN, 1)], [(E.UNTAP, 1)], [(E.TAP, 1)], [(E.DRAW, 1)]])
        self.assertEqual(kinds(staff[0]), [A.MANA])

    def test_nivel_de_criatura(self):
        found = abilities('Joraga Treespeaker')
        self.assertEqual([item.word for item in found], ['Level up'])
        self.assertEqual(effects(found[0]), [(E.COUNTER, 1)])
        every = A.read_abilities('Joraga Treespeaker', *CARDS['Joraga Treespeaker'][:2])
        gated = [item for item in every if item.gate]
        self.assertTrue(gated and gated[0].simple_mana)   # {T}: Add {G}{G} so do nivel 1 ao 4, e e mana simples

    def test_linhas_que_nao_sao_custo(self):
        self.assertIsNone(A.read_cost('Landfall \u2014 Whenever a land you control enters'))
        self.assertIsNone(A.read_cost('{T}, {T}'))
        self.assertIsNone(A.read_cost('I'))
        self.assertEqual([part.kind for part in A.read_cost('{2}, {T}, Sacrifice ~')], [A.MANA, A.TAP, A.SAC_SELF])
        self.assertEqual([part.kind for part in A.read_cost('Discard a card, Pay 2 life')], [A.MANUAL, A.LIFE])


class AbilityPreviewTests(SimpleTestCase):
    def perm(self, name, **extra):
        out = {'id': 'perm-1', 'name': name, 'image': '', 'tapped': False, 'counters': {}, 'loyalty': CARDS[name][2]}
        out.update(extra)
        return out

    def test_previa_paga_mana_pelo_motor_do_autopay(self):
        (tome,) = abilities('Jayemdae Tome')
        lands = [island(index) for index in range(5)]
        preview = A.build_preview(tome, self.perm('Jayemdae Tome'), {}, {}, lands)
        self.assertTrue(preview['payable'])
        self.assertEqual(len(preview['mana']['plan']['taps']), 4)
        self.assertEqual([step['kind'] for step in preview['steps']], [A.TAP])
        self.assertEqual(preview['effects'][0]['text'], 'comprar 1 carta')
        self.assertEqual(preview['request']['apply'], [0])          # sugestao: aplicar o efeito simples
        again = A.build_preview(tome, self.perm('Jayemdae Tome'), {'apply': []}, {}, lands)
        self.assertEqual(again['request']['apply'], [])             # o jogador desmarcou: a mesa so anuncia
        self.assertNotEqual(again['sig'], preview['sig'])           # a confirmacao vale para a previa mostrada

    def test_sem_mana_ou_ja_virada_nao_e_pagavel(self):
        (tome,) = abilities('Jayemdae Tome')
        short = A.build_preview(tome, self.perm('Jayemdae Tome'), {}, {}, [island(0), island(1)])
        self.assertFalse(short['payable'])
        tapped = A.build_preview(tome, self.perm('Jayemdae Tome', tapped=True), {}, {}, [island(i) for i in range(4)])
        self.assertFalse(tapped['payable'])
        self.assertIn('já está virada', tapped['problems'][0])

    def test_a_propria_permanente_nao_paga_a_mana_de_um_custo_que_a_vira(self):
        (stone,) = abilities('Mind Stone')
        found = read_card('Mind Stone', 'Artifact', CARDS['Mind Stone'][1], {})
        itself = TableSource(id='perm-1', name='Mind Stone', options=list(found.options), kind='artifact')
        preview = A.build_preview(stone, self.perm('Mind Stone'), {}, {}, [itself])
        self.assertFalse(preview['payable'])
        preview = A.build_preview(stone, self.perm('Mind Stone'), {}, {}, [itself, island(0)])
        self.assertTrue(preview['payable'])
        self.assertEqual([tap['id'] for tap in preview['mana']['plan']['taps']], ['island-0'])

    def test_custo_zero(self):
        (greaves,) = abilities('Lightning Greaves')
        preview = A.build_preview(greaves, self.perm('Lightning Greaves'), {}, {}, [])
        self.assertTrue(preview['payable'], preview)

    def test_lealdade_sem_marcador_parte_da_impressa(self):
        nixilis = abilities('Ob Nixilis Reignited')
        preview = A.build_preview(nixilis[0], self.perm('Ob Nixilis Reignited'), {}, {}, [])
        self.assertEqual((preview['steps'][0]['from'], preview['steps'][0]['to']), (5, 6))
        self.assertTrue(preview['payable'])
        low = A.build_preview(nixilis[2], self.perm('Ob Nixilis Reignited', counters={'loyalty': 3}), {}, {}, [])
        self.assertFalse(low['payable'])
        self.assertIn('Lealdade insuficiente', low['problems'][0])

    def test_lealdade_x(self):
        ugin = abilities('Ugin, the Spirit Dragon')[1]
        preview = A.build_preview(ugin, self.perm('Ugin, the Spirit Dragon', counters={'loyalty': 7}), {'x': 4}, {}, [])
        self.assertEqual(preview['steps'][0]['to'], 3)
        self.assertTrue(preview['x_needed'])

    def test_pagar_vida_e_aviso_de_morte(self):
        (greed,) = abilities('Greed')
        swamp = TableSource(id='swamp', name='Swamp', kind='land',
                            options=list(read_card('Swamp', 'Basic Land \u2014 Swamp', '({T}: Add {B}.)', {}).options))
        preview = A.build_preview(greed, self.perm('Greed'), {}, {}, [swamp], life=2)
        self.assertTrue(preview['payable'])
        self.assertTrue(preview['lethal'])
        self.assertEqual(preview['life_after'], 0)
        blocked = A.build_preview(greed, self.perm('Greed'), {}, {}, [swamp], life=20, no_life='Yasharn, Implacable Earth')
        self.assertFalse(blocked['payable'])

    def test_marcador_que_falta(self):
        shoot = abilities('Walking Ballista')[1]
        none = A.build_preview(shoot, self.perm('Walking Ballista'), {}, {}, [])
        self.assertFalse(none['payable'])
        some = A.build_preview(shoot, self.perm('Walking Ballista', counters={'+1/+1': 2}), {}, {}, [])
        self.assertTrue(some['payable'])
        self.assertEqual(some['steps'][0]['have'], 2)

    def test_custo_manual_e_efeito_bloqueado(self):
        (good,) = abilities('Greater Good')
        preview = A.build_preview(good, self.perm('Greater Good'), {}, {}, [])
        self.assertEqual(preview['manual'], ['Sacrifice a creature'])
        self.assertTrue(preview['payable'])     # quem confere o "paguei a mao" e o servidor, na confirmacao
        (tome,) = abilities('Jayemdae Tome')
        rod = A.build_preview(tome, self.perm('Jayemdae Tome'), {}, {}, [island(i) for i in range(4)],
                              blocked='Null Rod no campo: habilidades de artefatos não podem ser ativadas.')
        self.assertFalse(rod['payable'])


class EffectReadingTests(SimpleTestCase):
    def read(self, text, **extra):
        return [(effect.kind, effect.amount) for effect in E.read(text, **extra)['effects']]

    def test_efeitos_simples(self):
        self.assertEqual(self.read('Draw two cards.'), [(E.DRAW, 2)])
        self.assertEqual(self.read('You gain 3 life.'), [(E.GAIN, 3)])
        self.assertEqual(self.read('You draw a card and you lose 1 life.'), [(E.DRAW, 1), (E.LOSE, 1)])
        self.assertEqual(self.read('Put a charge counter on ~.'), [(E.COUNTER, 1)])
        self.assertEqual(self.read('Mill three cards.'), [(E.MILL, 3)])
        self.assertEqual(self.read('Draw a card. Activate only as a sorcery.'), [(E.DRAW, 1)])
        self.assertEqual(E.read('Draw a card. Activate only as a sorcery.')['notes'], ['só no seu turno, como feitiço'])

    def test_o_que_nao_e_so_efeito_simples_nao_e_lido(self):
        for text in (
            'Draw a card. If it entered from your library, draw two cards instead.',
            'Put a +1/+1 counter on target attacking creature.',     # a mesa nao sabe quem ataca
            'Destroy target creature with flying.',
            'Destroy target spell.',
            'Destroy target creature. Its controller loses 2 life.',
            'Exile target creature you control. Return it to the battlefield at the beginning of the next end step.',
            'Return target creature card from an opponent\u2019s graveyard to the battlefield.',
            'Exile target creature an opponent controls, then return it to the battlefield under its owner\'s control.',
            'Tap target untapped artifact or creature.',             # o adjetivo vale para os dois?
            '~ deals 2 damage to target permanent.',
            'Draw a card. You gain 1 life. Draw a card.',       # duas compras: nao somar por conta propria
            'You may pay {2}. If you do, copy that spell.',
            'You may pay {2}.',
            'Draw a card unless that player discards a card.',
            'Create a Food token or a Treasure token.',
            'Create X 1/1 white Soldier creature tokens.',
            'Create a Treasure token and exile the top card of that player\u2019s library.',
            'Discard a card.',                                   # so a parte que e a mao: nada a aplicar
            'That player loses 1 life.',                         # sem o acontecimento, "aquele" nao e ninguem
            'Target player loses X life.',
        ):
            self.assertEqual(self.read(text), [], text)

    def test_efeito_em_uma_carta_escolhida(self):
        def one(text, **how):
            (effect,) = E.read(text, **how)['effects']
            return effect
        kill = one('Destroy target artifact or enchantment.')
        self.assertEqual((kill.kind, kill.aim), (E.DESTROY, 'target artifact or enchantment'))
        self.assertEqual(E.describe(kill), 'destruir o alvo (artefato ou encantamento)')
        self.assertEqual(E.describe_on(kill, 'Sol Ring'), 'destruir Sol Ring')
        self.assertEqual(E.Effect.from_dict(kill.as_dict()), kill)
        light = one('Exile target nonland permanent an opponent controls until ~ leaves the battlefield.')
        self.assertEqual((light.kind, light.word), (E.EXILE, 'until'))
        self.assertEqual(one('Return target creature to its owner\'s hand.').kind, E.BOUNCE)
        back = one('You may return target permanent card with mana value 3 or less from your graveyard to the battlefield.')
        self.assertEqual((back.kind, back.dest, back.optional), (E.RECUR, 'battlefield', True))
        self.assertEqual(one('Put target artifact card from your graveyard on top of your library.').dest, 'top')
        self.assertEqual(one('Exile another target creature you control, then return it to the battlefield under its owner\'s control.').kind, E.BLINK)
        counter = one('Put a -1/-1 counter on target creature.')
        self.assertEqual((counter.kind, counter.counter, counter.amount), (E.COUNTER_ON, '-1/-1', 1))
        hurt = one('It deals 3 damage to target creature or planeswalker an opponent controls.', it_is_self=True)
        self.assertEqual((hurt.kind, hurt.amount), (E.HIT, 3))
        self.assertEqual(E.read('It deals 3 damage to target creature.')['effects'], [])      # "it" nao e a carta
        # depois de um alvo (ou de uma ficha), "it" nao e mais a propria carta
        self.assertEqual(E.read('Tap target creature. Put a stun counter on it.', it_is_self=True)['effects'], [])
        self.assertEqual(E.read('Create a Food token and put a +1/+1 counter on it.', it_is_self=True)['effects'], [])
        bolt = one('~ deals 1 damage to any target.')
        self.assertEqual((bolt.kind, bolt.who, bolt.aim), (E.PLAYER_LOSE, E.ANY_TARGET, 'target creature, planeswalker, or battle'))

    def test_escolha_de_um_modo(self):
        jitte = abilities("Umezawa's Jitte")
        self.assertEqual([item.effect_text for item in jitte][:3], [
            'Equipped creature gets +2/+2 until end of turn.', 'Target creature gets -1/-1 until end of turn.', 'You gain 2 life.'])
        self.assertEqual([[effect.kind for effect in item.effects] for item in jitte], [[E.PUMP], [E.PUMP], [E.GAIN], []])
        self.assertEqual(len({item.index for item in jitte}), 4)
        self.assertEqual(len({item.cost_text for item in jitte[:3]}), 1)
        type_line, text, _ = CARDS["Umezawa's Jitte"]
        self.assertEqual([item.effect_text for item in A.read_abilities("Umezawa's Jitte", type_line, text)][0], 'Choose one \u2014')
        (prince,) = T.read_triggers('Charming Prince', *CARDS['Charming Prince'][:2])
        self.assertEqual([[effect.kind for effect in read['effects']] for _, read in prince.modes], [[E.SCRY], [E.GAIN], []])
        self.assertEqual(E.read_modes('Choose two \u2014', ['\u2022 Draw a card.', '\u2022 You gain 3 life.']), ())
        food = E.read_modes('Create a Food token or a Treasure token.', [])
        self.assertEqual([dict(read['effects'][0].token)['token_name'] for _, read in food], ['Food', 'Treasure'])

    def test_x_pago_entra_no_texto(self):
        (run,) = abilities('Kessig Wolf Run')
        self.assertEqual((run.effects, run.for_x(0).effects), ((), ()))
        (pump,) = run.for_x(3).effects
        self.assertEqual((pump.size, pump.words), ('+3/+0', ('trample',)))
        self.assertIsNone(E.with_x('Draw X cards, where X is the number of creatures you control.', 2))
        self.assertEqual(E.with_x('Create X Treasure tokens. Pay {X}.', 2), 'Create 2 Treasure tokens. Pay {X}.')

    def test_se_voce_fizer_e_a_nao_ser_que_paguem(self):
        (mentor,) = T.read_triggers('Mentor of the Meek', *CARDS['Mentor of the Meek'][:2])
        self.assertEqual(([effect.kind for effect in mentor.effects], mentor.conditional), ([E.DRAW], True))
        self.assertIn('antes, com você: pagar {1}', mentor.notes)
        (overlook,) = T.read_triggers('Riveteers Overlook', *CARDS['Riveteers Overlook'][:2])
        self.assertEqual([effect.kind for effect in overlook.effects], [E.SAC_SELF, E.SEARCH, E.GAIN])
        self.assertFalse(overlook.conditional)
        loot = E.read('You may draw two cards. If you do, discard a card.')
        self.assertEqual([effect.kind for effect in loot['effects']], [E.DRAW, E.DISCARD])
        study = E.read('You may draw a card unless that player pays {1}.')
        self.assertTrue(study['conditional'])

    def test_ate_o_fim_do_turno(self):
        def one(text, **how):
            (effect,) = E.read(text, **how)['effects']
            return effect.word, effect.aim, effect.size, effect.words
        self.assertEqual(one('~ gets +1/+0 until end of turn.'), ('self', '', '+1/+0', ()))
        self.assertEqual(one('Until end of turn, ~ gets +2/+2 and gains lifelink.'), ('self', '', '+2/+2', ('lifelink',)))
        self.assertEqual(one("It can't be blocked this turn.", it_is_self=True), ('self', '', '', ('unblockable',)))
        self.assertEqual(one('Equipped creature gains first strike until end of turn.'), ('host', '', '', ('first strike',)))
        self.assertEqual(one('Target creature gets +2/+0 and gains vigilance and haste until end of turn.'),
                         ('', 'target creature', '+2/+0', ('vigilance', 'haste')))
        self.assertEqual(one('Elves you control get +2/+2 and gain deathtouch until end of turn.'),
                         ('all', 'target Elf you control', '+2/+2', ('deathtouch',)))
        self.assertEqual(one('Other creatures you control get +2/+2 and gain vigilance and trample until end of turn.')[:2],
                         ('all', 'another target creature you control'))
        self.assertEqual(one('Creature tokens you control gain indestructible until end of turn.')[1], 'target token creature you control')
        self.assertEqual(one('Creatures your opponents control get -2/-2 until end of turn.')[1:3], ('target creature your opponents control', '-2/-2'))
        for text in ('Creatures get +1/+1 until end of turn.',                      # de quem?
                     'Attacking creatures you control get +1/+0 until end of turn.',   # a mesa nao sabe quem ataca
                     '~ gets +X/+0 until end of turn.',
                     'Target creature gains protection from the color of your choice until end of turn.',
                     'Target creature gets +1/+1.',
                     "Target creature can't be blocked this turn except by Walls."):
            self.assertEqual(E.read(text)['effects'], [], text)

    def test_quem_pode_ser_o_alvo(self):
        def ok(text, type_line, **facts):
            aim = AIM.read_aim(text)
            self.assertIsNotNone(aim, text)
            return AIM.fits(aim, AIM.make_facts(type_line, **facts))
        self.assertTrue(ok('target nonartifact, nonblack creature', 'Creature \u2014 Bear', colors='G'))
        self.assertFalse(ok('target nonartifact, nonblack creature', 'Artifact Creature \u2014 Golem'))
        self.assertFalse(ok('target nonartifact, nonblack creature', 'Creature \u2014 Zombie', colors='B'))
        self.assertFalse(ok('target nonbasic land', 'Basic Land \u2014 Island'))
        self.assertTrue(ok('target Forest', 'Land \u2014 Forest Plains'))
        self.assertFalse(ok('target tapped creature', 'Creature \u2014 Bear'))
        self.assertTrue(ok('target tapped creature', 'Creature \u2014 Bear', tapped=True))
        self.assertFalse(ok('target creature an opponent controls', 'Creature \u2014 Bear', mine=True))
        self.assertFalse(ok('target nontoken creature', 'Creature Token \u2014 Bear', token=True))
        self.assertTrue(ok('target Angel or Human creature card from your graveyard', 'Creature \u2014 Human Shaman'))
        self.assertFalse(ok('target permanent card from your graveyard', 'Instant'))
        self.assertTrue(ok('target historic card from your graveyard', 'Enchantment \u2014 Saga'))
        low = 'target creature card with mana value 3 or less from your graveyard'
        self.assertEqual([ok(low, 'Creature', mana_value=value) for value in (3, 4)], [True, False])
        self.assertTrue(ok('target creature with power 2 or less', 'Creature', power=None))     # poder *: fica, com aviso

    def test_efeitos_da_rodada_4_sem_alvo(self):
        def read(text):
            return [(effect.kind, effect.amount, effect.word) for effect in E.read(text)['effects']]
        self.assertEqual(read('~ deals 1 damage to each opponent.'), [(E.OPP_LOSE, 1, 'damage')])            # Impact Tremors
        self.assertEqual(read('Each opponent loses 1 life and you gain 1 life.'), [(E.OPP_LOSE, 1, ''), (E.GAIN, 1, '')])   # Zulaport Cutthroat
        self.assertEqual(read('Put a +1/+1 counter on each creature you control.'), [(E.COUNTER_EACH, 1, 'creature')])     # Cathars' Crusade
        self.assertEqual(read('Put a +1/+1 counter on each other Vampire you control.'), [(E.COUNTER_EACH, 1, 'other Vampire')])
        self.assertEqual(read('Level 2'), [(E.LEVEL, 2, '')])
        self.assertEqual(read('Proliferate.'), [(E.PROLIFERATE, 1, '')])
        self.assertEqual(read('Untap ~.'), [(E.UNTAP_SELF, 1, '')])
        self.assertEqual(read('Transform ~.'), [(E.TRANSFORM, 1, '')])
        self.assertEqual(read('You become the monarch.'), [(E.MONARCH, 1, '')])
        self.assertEqual(read('You get {E}{E}.'), [(E.NAMED, 2, 'energy')])
        self.assertEqual(read('Draw a card, then discard a card.'), [(E.DRAW, 1, ''), (E.DISCARD, 1, '')])               # The Locust God
        found = E.read('Exile the top card of your library. You may play that card this turn.')                      # Professional Face-Breaker
        self.assertEqual([(effect.kind, effect.amount) for effect in found['effects']], [(E.EXILE_TOP, 1)])
        self.assertEqual(found['notes'], ['você pode jogar a carta exilada neste turno'])
        found = E.read('Draw a card. Activate only if you created a token this turn.')                              # Idol of Oblivion
        self.assertEqual(([effect.kind for effect in found['effects']], found['conditional']), ([E.DRAW], True))
        found = E.read('Draw a card. This ability triggers only once each turn.')                                   # Morbid Opportunist
        self.assertEqual(([effect.kind for effect in found['effects']], found['conditional'], found['notes']),
                         ([E.DRAW], False, ['só uma vez por turno']))

    def test_efeito_em_um_jogador_escolhido(self):
        def read(text, **extra):
            return [(effect.kind, effect.amount, effect.who, effect.word) for effect in E.read(text, **extra)['effects']]
        self.assertEqual(read('Target opponent loses 2 life and you gain 2 life.'),
                         [(E.PLAYER_LOSE, 2, E.OPPONENT, ''), (E.GAIN, 2, '', '')])
        self.assertEqual(read('~ deals 50 damage to any target.'), [(E.PLAYER_LOSE, 50, E.ANY_TARGET, 'damage')])
        self.assertEqual(read('~ deals 1 damage to target player or planeswalker.'),
                         [(E.PLAYER_LOSE, 1, E.ANY_PLAYER, 'damage')])
        self.assertEqual(read('Target player gains 3 life.'), [(E.PLAYER_GAIN, 3, E.ANY_PLAYER, '')])
        # "that player" so vale quando o gatilho fala de um jogador
        self.assertEqual(read('~ deals 1 damage to that player.'), [])
        self.assertEqual(read('~ deals 1 damage to that player.', that_player=True),
                         [(E.PLAYER_LOSE, 1, E.THAT_PLAYER, 'damage')])
        reservoir = [item for item in abilities('Aetherflux Reservoir') if not item.simple_mana][0]
        self.assertEqual([(effect.kind, effect.amount, effect.who) for effect in reservoir.effects],
                         [(E.PLAYER_LOSE, 50, E.ANY_TARGET)])
        dreams = triggers('Underworld Dreams')[0]
        self.assertEqual((dreams.event, dreams.scope), (T.DRAW, T.OPPONENTS))
        self.assertEqual([(effect.kind, effect.amount, effect.who) for effect in dreams.effects],
                         [(E.PLAYER_LOSE, 1, E.THAT_PLAYER)])
        # quem pode ser: vivos; oponente tira quem aplica; "aquele" e so o do acontecimento
        players = [(0, True), (1, True), (2, False), (3, True)]
        self.assertEqual(E.player_choices(E.ANY_PLAYER, 0, players), [0, 1, 3])
        self.assertEqual(E.player_choices(E.ANY_TARGET, 0, players), [0, 1, 3])
        self.assertEqual(E.player_choices(E.OPPONENT, 0, players), [1, 3])
        self.assertEqual(E.player_choices(E.THAT_PLAYER, 0, players, 3), [3])
        self.assertEqual(E.player_choices(E.THAT_PLAYER, 0, players, 2), [])       # ja saiu da partida
        self.assertEqual(E.player_choices(E.THAT_PLAYER, 0, players, None), [])

    def test_busca_na_biblioteca_com_destino(self):
        def read(text):
            return [(effect.kind, effect.amount, effect.word, effect.dest, effect.optional) for effect in E.read(text)['effects']]
        wilds = [item for item in abilities('Evolving Wilds') if not item.simple_mana][0]
        self.assertEqual([(effect.kind, effect.amount, effect.word, effect.dest) for effect in wilds.effects],
                         [(E.SEARCH, 1, 'basic land', 'tapped')])
        self.assertEqual(E.describe(wilds.effects[0]), 'buscar uma carta de terreno básico na biblioteca e pôr no campo, virada')
        delta = [item for item in abilities('Polluted Delta') if not item.simple_mana][0]
        self.assertEqual([(effect.word, effect.dest) for effect in delta.effects], [('Island or Swamp', 'battlefield')])
        self.assertEqual(E.describe(delta.effects[0]), 'buscar uma carta Island ou Swamp na biblioteca e pôr no campo')
        hart = [item for item in abilities('Burnished Hart') if not item.simple_mana][0]
        self.assertEqual([(effect.amount, effect.word, effect.dest, effect.optional) for effect in hart.effects],
                         [(2, 'basic land', 'tapped', True)])
        self.assertEqual(E.describe(hart.effects[0]), 'buscar até 2 cartas de terreno básico na biblioteca e pôr no campo, viradas')
        simulacrum = [item for item in triggers('Solemn Simulacrum') if item.event == T.ENTERS_SELF][0]
        self.assertEqual([(effect.kind, effect.word, effect.dest, effect.optional) for effect in simulacrum.effects],
                         [(E.SEARCH, 'basic land', 'tapped', True)])
        self.assertEqual(read('Search your library for a basic land card, reveal it, put it into your hand, then shuffle.'),
                         [(E.SEARCH, 1, 'basic land', 'hand', False)])
        self.assertEqual(read('Search your library for a Forest card, put that card onto the battlefield, then shuffle.'),
                         [(E.SEARCH, 1, 'Forest', 'battlefield', False)])
        self.assertEqual(read('Search your library for a card, put that card into your hand, then shuffle.'),     # Tamiyo's Journal
                         [(E.SEARCH, 1, 'card', 'hand', False)])
        self.assertEqual(read('Search your library for an enchantment card, reveal it, then shuffle and put that card on top.'),
                         [(E.SEARCH, 1, 'enchantment', 'top', False)])                                            # Sterling Grove
        self.assertEqual(read('Search your library for a basic Swamp, Forest, or Island card, put it onto the battlefield tapped, '
                              'then shuffle.'), [(E.SEARCH, 1, 'basic Swamp, Forest, or Island', 'tapped', False)])
        (mage,) = E.read('Search your library for an artifact card with mana value 1 or less, reveal it, put it into your hand, '
                         'then shuffle.')['effects']
        self.assertEqual((mage.word, mage.most, mage.as_dict()['most']), ('artifact', 1, 1))
        self.assertEqual(E.Effect.from_dict(mage.as_dict()), mage)
        self.assertEqual(E.describe(mage), 'buscar uma carta de artefato de valor de mana até 1 na biblioteca e pôr na mão')
        # a busca e da tela: o servidor nao aplica, e o que nao diz o destino inteiro fica com o jogador
        self.assertIn(E.SEARCH, E.CLIENT_KINDS)
        for text in (
            'Search your library for a basic land card and put it onto the battlefield tapped.',
            'Search your library for up to two basic land cards that share a land type, put them onto the battlefield tapped, then shuffle.',
            'Search your library for a creature card with mana value X or less, put it onto the battlefield, then shuffle.',
            'Search your library for a creature card with power 2 or less, reveal it, put it into your hand, then shuffle.',
            "Search target opponent's library for a creature card, put it onto the battlefield, then shuffle.",
        ):
            self.assertNotIn(E.SEARCH, [effect.kind for effect in E.read(text)['effects']], text)

    def test_fichas_lidas_pelo_servidor(self):
        def token(text):
            (effect,) = E.read(text)['effects']
            return effect.amount, dict(effect.token)
        amount, made = token('Create a Treasure token.')                                                             # Storm-Kiln Artist
        self.assertEqual((amount, made['token_name'], made['token_type'], made['row'], made['is_tapped']),
                         (1, 'Treasure', 'Artifact Token \u2014 Treasure', 'enchantments', False))
        self.assertIn('Add one mana of any color', made['token_abilities'])
        amount, made = token('Create two tapped Treasure tokens.')
        self.assertEqual((amount, made['is_tapped']), (2, True))
        amount, made = token('Create a 2/2 black Zombie creature token.')                                            # Liliana, Dreadhorde General
        self.assertEqual((amount, made['token_name'], made['token_type'], made['token_power'], made['token_toughness'],
                          made['token_colors'], made['row']), (1, 'Zombie', 'Creature Token \u2014 Zombie', '2', '2', 'B', 'creatures'))
        amount, made = token('Create a 1/1 colorless Thopter artifact creature token with flying.')                  # Sai, Master Thopterist
        self.assertEqual((made['token_type'], made['token_colors'], made['token_abilities']),
                         ('Artifact Creature Token \u2014 Thopter', 'C', 'Flying'))
        amount, made = token('Create a 4/4 red and green Dragon Elemental creature token with flying, trample, and haste.')
        self.assertEqual((made['token_name'], made['token_colors'], made['token_abilities']),
                         ('Dragon Elemental', 'RG', 'Flying, trample, haste'))
        amount, made = token('Investigate.')
        self.assertEqual(made['token_name'], 'Clue')
        effect = E.read('Create three 1/1 white Soldier creature tokens.')['effects'][0]
        self.assertEqual(E.describe(effect), 'criar 3 fichas Soldier 1/1')
        self.assertEqual(E.Effect.from_dict(effect.as_dict()), effect)        # vai e volta do lembrete guardado

    def test_it_so_e_a_propria_carta_quando_quem_chama_garante(self):
        self.assertEqual(self.read('Put a +1/+1 counter on it.'), [])
        self.assertEqual(self.read('Put a +1/+1 counter on it.', it_is_self=True), [(E.COUNTER, 1)])

    def test_condicao_e_opcional(self):
        found = E.read('If you control an artifact, draw a card.')
        self.assertTrue(found['conditional'])
        self.assertEqual(len(found['effects']), 1)
        self.assertTrue(E.read('You may draw a card.')['effects'][0].optional)

    # ---- contas da mesa, copia, emblema e "it" = a carta do acontecimento
    def test_quantidade_contada_na_mesa(self):
        (army,) = abilities('Krenko, Mob Boss')
        (goblins,) = army.effects
        self.assertEqual((goblins.kind, goblins.amount, goblins.per), (E.TOKEN, 1, 'field:target Goblin you control'))
        self.assertEqual(E.describe(goblins), 'criar ficha Goblin 1/1 para cada Goblin que você controla')
        (hydra,) = [item for item in triggers('Mossborn Hydra') if item.event == T.ENTERS]
        self.assertEqual([(item.kind, item.per) for item in hydra.effects], [(E.COUNTER, 'counter:+1/+1')])
        (hoof,) = triggers('Craterhoof Behemoth')
        self.assertEqual([(item.kind, item.size, item.per) for item in hoof.effects],
                         [(E.PUMP, '+1/+1', 'field:target creature you control')])
        castle = [item for item in abilities('Castle Locthwain') if 'Draw' in item.effect_text][0]
        self.assertEqual([(item.kind, item.per) for item in castle.effects], [(E.DRAW, ''), (E.LOSE, 'hand')])
        ring = abilities('The One Ring')[0]
        self.assertEqual([(item.kind, item.per) for item in ring.effects], [(E.COUNTER, ''), (E.DRAW, 'counter:burden')])
        grist = [item for item in abilities('Grist, the Hunger Tide') if 'graveyard' in item.effect_text][0]
        self.assertEqual([(item.kind, item.per) for item in grist.effects], [(E.OPP_LOSE, 'grave:creature')])

    def test_quantidade_do_acontecimento(self):
        self.assertEqual([(item.kind, item.per) for item in triggers('Exquisite Blood')[0].effects], [(E.GAIN, 'event')])
        self.assertEqual([(item.kind, item.per) for item in triggers('Sanguine Bond')[0].effects], [(E.PLAYER_LOSE, 'event')])
        # fora de um acontecimento com quantidade, "that much" nao diz nada
        self.assertEqual(E.read('You gain that much life.')['effects'], [])

    def test_o_que_a_mesa_nao_sabe_contar_continua_texto(self):
        for text in ("Draw cards equal to ~'s power.", 'Create X 1/1 red Goblin creature tokens, where X is your devotion to red.',
                     'Create a Treasure token for each creature that died this turn.', 'Draw a card for each basic land type among lands you control.',
                     'You gain 1 life for each attacking creature you control.', 'Create X Treasure tokens.',
                     'Each opponent loses 1 life and you gain 1 life for each creature you control.'):
            self.assertEqual(E.read(text)['effects'], [], text)

    def test_contador_da_propria_carta_que_ja_saiu_do_campo(self):
        (dies,) = [item for item in triggers('Hangarback Walker') if item.event == T.DIES_SELF]
        (thopters,) = dies.effects          # quantos ela tinha ao morrer: o lembrete guarda
        self.assertEqual((thopters.kind, thopters.per), (E.TOKEN, 'had:+1/+1'))

    def test_it_e_a_carta_do_acontecimento(self):
        henge = triggers('The Great Henge')[0]
        self.assertEqual([(item.kind, item.aim) for item in henge.effects], [(E.COUNTER_ON, E.THAT_CARD), (E.DRAW, '')])
        bear = triggers('Surrak and Goreclaw')[0]
        self.assertEqual([(item.kind, item.aim) for item in bear.effects], [(E.COUNTER_ON, E.THAT_CARD), (E.PUMP, E.THAT_CARD)])
        # "one or more": sao varias, "it" nao diz qual
        many = T.read_triggers('Teste', 'Enchantment', 'Whenever one or more creatures you control enter, put a +1/+1 counter on it.')
        self.assertEqual([item.effects for item in many], [()])
        # a frase acabou de falar da propria permanente: "it" e ela
        own = T.read_triggers('Teste', 'Creature', 'Whenever an artifact you control enters, put a +1/+1 counter on this creature. '
                                                   "It can't be blocked this turn.")
        self.assertEqual([(item.kind, item.aim, item.word) for item in own[0].effects], [(E.COUNTER, '', ''), (E.PUMP, '', 'self')])

    def test_copia_e_emblema(self):
        kiki = abilities('Kiki-Jiki, Mirror Breaker')[0]
        self.assertEqual([(item.kind, item.aim, item.words) for item in kiki.effects],
                         [(E.COPY, 'target nonlegendary creature you control', ('haste',))])
        self.assertEqual(len(kiki.notes), 2)
        miirym = triggers('Miirym, Sentinel Wyrm')[0]
        self.assertEqual([(item.kind, item.aim) for item in miirym.effects], [(E.COPY, E.THAT_CARD)])
        emblem = abilities("Elspeth, Sun's Champion")[-1].effects[0]
        self.assertEqual(dict(emblem.token)['token_type'], 'Emblem')
        self.assertEqual(dict(emblem.token)['token_abilities'], 'Creatures you control get +2/+2 and have flying.')
        # copia com outra mudanca ("except it's a 4/4 black Zombie"): a mesa nao faria igual
        self.assertEqual(E.read("Create a token that's a copy of target creature you control, except it's 1/1.")['effects'], [])

    def test_ficha_com_texto(self):
        (spawn,) = triggers('Glaring Fleshraker')[0].effects
        token = dict(spawn.token)
        self.assertEqual((token['token_name'], token['token_power'], token['token_toughness'], token['token_abilities']),
                         ('Eldrazi Spawn', '0', '1', 'Sacrifice this token: Add {C}.'))
        got = E.read('Create a 0/1 colorless Eldrazi Spawn creature token. It has "Sacrifice ~: Add {C}."')['effects']
        self.assertEqual(dict(got[0].token)['token_abilities'], 'Sacrifice this token: Add {C}.')

    # ---- cartas proprias: escolher para devolver, sacrificar, por no campo, anexar; surveil; "if you do"
    def test_efeitos_nas_proprias_cartas(self):
        def one(name):
            return [(item.kind, item.aim, item.dest) for item in triggers(name)[0].effects]
        self.assertEqual(one('Simic Growth Chamber'), [(E.BOUNCE, 'target land you control', '')])
        self.assertEqual(one('Undercity Sewers'), [(E.SURVEIL, '', '')])
        self.assertEqual(one('Arboreal Grazer'), [(E.PUT, 'target land card in your hand', 'tapped')])
        self.assertEqual(one('Embercleave'), [(E.ATTACH, 'target creature you control', '')])
        self.assertEqual(one("Hero's Blade"), [(E.ATTACH, E.THAT_CARD, '')])
        self.assertEqual(one('Rancor'), [(E.RECUR, E.THIS_IN_GRAVE, 'hand')])
        self.assertEqual(one('Wilderness Reclamation'), [(E.UNTAP, 'target land you control', '')])
        self.assertEqual(one('Korvold, Fae-Cursed King'), [(E.SACRIFICE, 'another target permanent you control', '')])
        ascend = [item for item in triggers('Jeskai Ascendancy') if item.effects][0]
        self.assertEqual([(item.kind, item.word) for item in ascend.effects], [(E.PUMP, 'all'), (E.UNTAP, 'all')])
        (druid,) = abilities('Incubation Druid')[-1].effects
        self.assertEqual((druid.kind, druid.amount, druid.word), (E.COUNTER, 3, 'adapt'))
        self.assertEqual([(item.kind, item.word) for item in abilities('Freed from the Real')[0].effects], [(E.TAP, 'host')])
        taq = [item for item in triggers('Ojer Taq, Deepest Foundation') if item.event == T.DIES_SELF][0]
        self.assertEqual([(item.dest, item.words) for item in taq.effects], [('tapped', ('transformed',))])
        # "return it" so vale quando a carta acabou de ir para o cemiterio; mais tarde, e com o jogador
        self.assertEqual(E.read("Return it to its owner's hand.", it_is_self=True)['effects'], [])
        self.assertEqual(E.read("Return it to its owner's hand at the beginning of the next end step.", just_gone=True)['effects'], [])

    def test_se_fizer_depende_do_efeito_de_antes(self):
        wilhelt = [item for item in triggers('Wilhelt, the Rotcleaver') if item.event == T.PHASE][0]
        self.assertEqual([(item.kind, item.optional, item.linked) for item in wilhelt.effects],
                         [(E.SACRIFICE, True, False), (E.DRAW, False, True)])
        druid = triggers('Springbloom Druid')[0]
        self.assertEqual([(item.kind, item.linked) for item in druid.effects], [(E.SACRIFICE, False), (E.SEARCH, True)])
        self.assertEqual(E.Effect.from_dict(wilhelt.effects[1].as_dict()), wilhelt.effects[1])

    def test_so_a_propria_mao_e_alvo(self):
        from .aims import read_aim
        self.assertEqual(read_aim('target land card in your hand').zone, 'hand')
        self.assertIsNone(read_aim("target land card in an opponent's hand"))

    def test_cada_jogador_faz_a_sua_parte(self):
        def one(effect):
            return effect.word, effect.amount, effect.dest or effect.who
        self.assertEqual(one(triggers('Bojuka Bog')[0].effects[0]), ('exile_grave', 1, 'player'))
        self.assertEqual(one(abilities('Temple Bell')[0].effects[0]), ('draw', 1, 'each'))
        self.assertEqual(one(triggers('Grave Pact')[0].effects[0]), ('sacrifice', 1, 'each_opp'))
        self.assertEqual(one(triggers('Hedron Crab')[0].effects[0]), ('mill', 3, 'player'))
        self.assertEqual(one(triggers('Burglar Rat')[0].effects[0]), ('discard', 1, 'each_opp'))
        self.assertEqual(one(triggers('Howling Mine')[0].effects[0]), ('draw', 1, 'that'))
        (crank,) = triggers('Mindcrank')[0].effects
        self.assertEqual((one(crank), crank.per), (('mill', 1, 'that'), 'event'))
        self.assertFalse(triggers('Grave Pact')[0].effects[0].picks)       # quem escolhe e o outro jogador
        for text in ('Each opponent sacrifices a nontoken creature or planeswalker of their choice.',   # o adjetivo vale para os dois?
                     'Each player discards their hand, then draws seven cards.', 'They draw a card.',
                     'Target player draws X cards.'):
            self.assertEqual(self.read(text), [], text)

    # ---- mana que a carta nao diz qual e: o jogador aponta, a mesa nunca escolhe
    def test_mana_que_o_jogador_escolhe(self):
        def one(name, index=0):
            found = abilities(name)[index]
            self.assertEqual([item.kind for item in found.effects], [E.MANA], name)
            return found.effects[0], found.notes
        gate = one('Mystic Gate', -1)[0]
        self.assertEqual((gate.options, gate.word), ((('W', 'W'), ('W', 'U'), ('U', 'U')), 'pick'))
        self.assertEqual(one('Relic of Sauron')[0].options,
                         (('U', 'U'), ('U', 'B'), ('U', 'R'), ('B', 'B'), ('B', 'R'), ('R', 'R')))
        self.assertEqual((len(one('Coldsteel Heart')[0].options), one('Coldsteel Heart')[0].word), (5, 'pick'))
        amber, notes = one('Mox Amber')
        self.assertEqual((amber.word, len(notes)), ('pick', 1))
        self.assertIn('a mesa n\u00e3o confere a cor', notes[0])
        cavern, notes = one('Cavern of Souls', -1)
        self.assertEqual(len(cavern.options), 5)
        self.assertIn('Spend this mana only', notes[0])
        self.assertEqual(one('Castle Garenbrig', -1)[0].options, (('G',) * 6,))
        self.assertEqual(len(E.read('Add two mana in any combination of colors.')['effects'][0].options), 15)

    def test_mana_contada_na_mesa(self):
        def one(found):
            (item,) = found.effects
            return item.kind, item.per, len(item.options)
        self.assertEqual(one(abilities("Gaea's Cradle")[0]), (E.MANA, 'field:target creature you control', 1))
        self.assertEqual(one(abilities('Priest of Titania')[0]), (E.MANA, 'field:target Elf', 1))
        self.assertEqual(one(abilities('Sanctum Weaver')[0]), (E.MANA, 'field:target enchantment you control', 5))
        self.assertEqual(one(abilities('Astral Cornucopia')[0]), (E.MANA, 'counter:charge', 5))
        self.assertEqual(one([item for item in triggers('Black Market') if item.effects and item.effects[0].kind == E.MANA][0]),
                         (E.MANA, 'counter:charge', 1))
        # poder e "em vez disso": a mesa nao calcula
        self.assertEqual(abilities('Selvala, Heart of the Wilds')[0].effects, ())
        for text in ('Add {C}. If ~ has a luck counter on it, instead add one mana of any color.',
                     'Add an amount of {G} equal to ~\'s power.', 'Add five mana in any combination of colors.'):
            self.assertEqual(self.read(text), [], text)


    # ---- marcadores em muitas, em jogador, e o que vem depois
    def test_marcador_em_cada_e_em_jogador(self):
        def one(effect):
            return effect.kind, effect.aim, effect.dest
        self.assertEqual(one(abilities('Steel Overseer')[0].effects[0]), (E.COUNTER_EACH, 'target artifact creature you control', ''))
        self.assertEqual(one(triggers('Kalonian Hydra')[0].effects[0]), (E.COUNTER_EACH, 'target creature you control', 'double'))
        self.assertEqual(one(triggers('Toxrill, the Corrosive')[0].effects[0]), (E.COUNTER_EACH, 'target creature an opponent controls', ''))
        legion = triggers('Assemble the Legion')[0].effects
        self.assertEqual([(item.kind, item.per) for item in legion], [(E.COUNTER, ''), (E.TOKEN, 'counter:muster')])
        got = E.read('That player gets two poison counters.', that_player=True)['effects']
        self.assertEqual([(item.kind, item.amount, item.word, item.who) for item in got], [(E.PLAYER_COUNTER, 2, 'poison', 'that')])
        got = E.read('Put a +1/+1 counter on each creature you control. Those creatures gain vigilance until end of turn.')['effects']
        self.assertEqual([(item.kind, item.aim, item.words) for item in got],
                         [(E.COUNTER_EACH, '', ()), (E.PUMP, 'target creature you control', ('vigilance',))])
        # "for each" depois de "and": vale para os dois lados? continua texto
        self.assertEqual(self.read('Each opponent loses 1 life and you gain 1 life for each creature you control.'), [])


class TriggerReadingTests(SimpleTestCase):
    def one(self, name, index=0):
        found = triggers(name)
        self.assertTrue(found, name)
        return found[index]

    def test_etapas(self):
        arena = self.one('Phyrexian Arena')
        self.assertEqual((arena.event, arena.phase, arena.scope), (T.PHASE, 'upkeep', T.YOU))
        self.assertEqual(effects(arena), [(E.DRAW, 1), (E.LOSE, 1)])
        crypt = self.one('Mana Crypt')
        self.assertEqual((crypt.phase, crypt.effects), ('upkeep', ()))     # moeda: so lembrete
        library = self.one('Sylvan Library')
        self.assertEqual((library.phase, library.scope, library.effects), ('draw', T.YOU, ()))
        force = self.one('Verdant Force')
        self.assertEqual((force.phase, force.scope), ('upkeep', T.EACH))
        ascension = self.one('Luminarch Ascension')
        self.assertEqual((ascension.phase, ascension.scope), ('end', T.OPPONENTS))
        self.assertTrue(ascension.conditional)
        self.assertEqual(effects(ascension), [(E.COUNTER, 1)])
        self.assertTrue(ascension.counters_only)
        atraxa = self.one("Atraxa, Praetors' Voice")
        self.assertEqual((atraxa.phase, atraxa.scope), ('end', T.YOU))

    def test_dos_oponentes(self):
        study = self.one('Rhystic Study')
        self.assertEqual((study.event, study.scope, study.conditional), (T.CAST, T.OPPONENTS, True))
        self.assertEqual([effect.kind for effect in study.effects], [E.DRAW])       # "unless": o jogador diz se foi pago
        tithe = self.one('Smothering Tithe')
        self.assertEqual((tithe.event, tithe.scope), (T.DRAW, T.OPPONENTS))
        self.assertEqual((effects(tithe), tithe.conditional, tithe.unpaid), ([(E.TOKEN, 1)], True, True))
        self.assertTrue(self.one('Rhystic Study').unpaid)
        self.assertFalse(self.one("Vanquisher's Banner").unpaid)
        remora = self.one('Mystic Remora')
        self.assertEqual((remora.event, remora.scope), (T.CAST, T.OPPONENTS))
        thing = T.describe_thing('Creature \u2014 Elf')
        opponent = {'kind': 'cast', 'seat': 1, 'thing': thing}
        me = {'id': 'x', 'seat': 0, 'host': None}
        self.assertTrue(T.match(study, opponent, me))
        self.assertFalse(T.match(study, dict(opponent, seat=0), me))       # a minha propria magica nao
        self.assertFalse(T.match(remora, opponent, me))                    # criatura: Remora nao dispara
        self.assertTrue(T.match(remora, dict(opponent, thing=T.describe_thing('Sorcery')), me))
        self.assertTrue(T.match(tithe, {'kind': 'draw', 'seat': 1}, me))
        self.assertFalse(T.match(tithe, {'kind': 'draw', 'seat': 0}, me))

    def test_entrar_no_campo(self):
        visionary = self.one('Elvish Visionary')
        self.assertEqual((visionary.event, effects(visionary)), (T.ENTERS_SELF, [(E.DRAW, 1)]))
        warden = self.one('Soul Warden')
        self.assertEqual((warden.event, warden.scope, warden.filter.another), (T.ENTERS, T.EACH, True))
        me = {'id': 'warden', 'seat': 0, 'host': None}
        creature = T.describe_thing('Creature \u2014 Bear')
        self.assertTrue(T.match(warden, {'kind': 'enters', 'seat': 1, 'id': 'bear', 'thing': creature}, me))
        self.assertFalse(T.match(warden, {'kind': 'enters', 'seat': 0, 'id': 'warden', 'thing': creature}, me))
        self.assertFalse(T.match(warden, {'kind': 'enters', 'seat': 0, 'id': 'rock', 'thing': T.describe_thing('Artifact')}, me))
        mammoth = self.one('Kazandu Mammoth')
        self.assertEqual((mammoth.event, mammoth.scope, mammoth.word), (T.ENTERS, T.YOU, 'Landfall'))
        land = T.describe_thing('Basic Land \u2014 Forest')
        self.assertTrue(T.match(mammoth, {'kind': 'enters', 'seat': 0, 'id': 'f', 'thing': land}, me))
        self.assertFalse(T.match(mammoth, {'kind': 'enters', 'seat': 1, 'id': 'f', 'thing': land}, me))
        courser = self.one('Courser of Kruphix')
        self.assertEqual(effects(courser), [(E.GAIN, 1)])
        project = self.one('Guardian Project')
        self.assertTrue(project.conditional)
        self.assertFalse(T.match(project, {'kind': 'enters', 'seat': 0, 'id': 't', 'thing': T.describe_thing('Creature', is_token=True)}, me))
        self.assertTrue(T.match(project, {'kind': 'enters', 'seat': 0, 'id': 't', 'thing': creature}, me))
        sentinel = self.one('Lumengrid Sentinel')
        self.assertTrue(T.match(sentinel, {'kind': 'enters', 'seat': 0, 'id': 'a', 'thing': T.describe_thing('Artifact Creature \u2014 Golem')}, me))

    def test_entra_ou_vai_para_o_cemiterio(self):
        found = triggers('Ichor Wellspring')
        self.assertEqual(sorted(item.event for item in found), sorted([T.ENTERS_SELF, T.GRAVE_SELF]))
        grave = next(item for item in found if item.event == T.GRAVE_SELF)
        me = {'id': 'well', 'seat': 0, 'host': None}
        self.assertTrue(T.match(grave, {'kind': 'leaves', 'seat': 0, 'id': 'well', 'to': 'graveyard'}, me))
        self.assertFalse(T.match(grave, {'kind': 'leaves', 'seat': 0, 'id': 'well', 'to': 'exile'}, me))

    def test_conjurar_e_comprar(self):
        whisperer = self.one('Beast Whisperer')
        self.assertEqual((whisperer.event, whisperer.scope, effects(whisperer)), (T.CAST, T.YOU, [(E.DRAW, 1)]))
        me = {'id': 'w', 'seat': 0, 'host': None}
        self.assertTrue(T.match(whisperer, {'kind': 'cast', 'seat': 0, 'thing': T.describe_thing('Creature \u2014 Elf')}, me))
        self.assertFalse(T.match(whisperer, {'kind': 'cast', 'seat': 0, 'thing': T.describe_thing('Instant')}, me))
        hydra = self.one('Managorger Hydra')
        self.assertEqual((hydra.event, hydra.scope, effects(hydra)), (T.CAST, T.EACH, [(E.COUNTER, 1)]))
        skulker = self.one('Chasm Skulker')
        self.assertEqual((skulker.event, skulker.scope), (T.DRAW, T.YOU))
        self.assertTrue(skulker.counters_only)
        reservoir = self.one('Aetherflux Reservoir')
        self.assertEqual((reservoir.event, reservoir.effects), (T.CAST, ()))   # "for each spell": quantidade a mesa nao sabe

    def test_ataque_morte_e_vida(self):
        rider = self.one('Hellrider')
        self.assertEqual((rider.event, rider.scope), (T.ATTACKS, T.YOU))
        arcanist = self.one('Dreadhorde Arcanist')
        self.assertEqual(arcanist.event, T.ATTACKS_SELF)
        artist = triggers('Blood Artist')
        self.assertEqual(sorted(item.event for item in artist), sorted([T.DIES_SELF, T.DIES]))
        # "target player loses 1 life and you gain 1 life": o jogador e escolhido na hora de aplicar
        for item in artist:
            self.assertEqual([(effect.kind, effect.amount, effect.who) for effect in item.effects],
                             [(E.PLAYER_LOSE, 1, E.ANY_PLAYER), (E.GAIN, 1, '')])
        clamp = self.one('Skullclamp')
        self.assertEqual((clamp.event, effects(clamp)), (T.ATTACHED_DIES, [(E.DRAW, 2)]))
        me = {'id': 'clamp', 'seat': 0, 'host': 'bear'}
        self.assertTrue(T.match(clamp, {'kind': 'dies', 'seat': 0, 'id': 'bear'}, me))
        self.assertFalse(T.match(clamp, {'kind': 'dies', 'seat': 0, 'id': 'other'}, me))
        self.assertFalse(T.match(clamp, {'kind': 'dies', 'seat': 0, 'id': 'bear'}, dict(me, host=None)))
        mate = self.one("Ajani's Pridemate")
        self.assertEqual((mate.event, effects(mate)), (T.GAIN_LIFE, [(E.COUNTER, 1)]))

    def test_o_que_a_mesa_nao_ve_nao_vira_lembrete(self):
        self.assertEqual([item.event for item in triggers('Necropotence')], [T.DISCARD])
        self.assertEqual(triggers('Necropotence')[0].effects, ())      # "exile that card": com o jogador
        fblthp = triggers('Fblthp, the Lost')
        self.assertEqual([item.event for item in fblthp], [T.ENTERS_SELF])                 # "becomes the target": nao
        self.assertEqual(fblthp[0].effects, ())      # "draw two cards instead": a mesa nao escolhe entre um e dois
        self.assertEqual(triggers("Urza's Saga"), ())                                      # capitulo e do modulo de marcadores
        self.assertEqual(triggers('Underworld Connections'), ())
        for text in (
            'Whenever this creature deals combat damage to a creature, draw a card.',
            'Whenever this creature is dealt damage, draw a card.',
            'Whenever this creature becomes blocked, it gets +2/+2 until end of turn.',
            'Whenever a creature you control becomes tapped, you gain 1 life.',
            'When this creature is turned face up, draw a card.',
            'Whenever you tap a land for mana, add {G}.',
            'Whenever a source you control deals noncombat damage to an opponent, draw a card.',
        ):
            self.assertEqual(T.read_triggers('Teste', 'Creature \u2014 Bear', text), (), text)

    def test_dano_de_combate_a_um_jogador(self):
        thief = self.one('Scroll Thief')
        self.assertEqual((thief.event, effects(thief)), (T.HIT_SELF, [(E.DRAW, 1)]))
        self.assertEqual(self.one('Thieving Magpie').event, T.HIT_SELF)
        me = {'id': 'thief', 'seat': 0, 'host': None}
        hit = {'kind': 'hit', 'seat': 0, 'id': 'thief', 'defender': 1, 'thing': T.describe_thing('Creature \u2014 Merfolk')}
        self.assertTrue(T.match(thief, hit, me))
        self.assertFalse(T.match(thief, dict(hit, id='other'), me))
        self.assertFalse(T.match(thief, dict(hit, kind='attacks'), me))     # atacar nao e causar dano
        sword = self.one('Sword of Fire and Ice')
        self.assertEqual(sword.event, T.HIT_ATTACHED)
        self.assertEqual([(effect.kind, effect.who) for effect in sword.effects], [(E.PLAYER_LOSE, E.ANY_TARGET), (E.DRAW, '')])
        self.assertTrue(T.match(sword, hit, {'id': 'sword', 'seat': 0, 'host': 'thief'}))
        self.assertFalse(T.match(sword, hit, {'id': 'sword', 'seat': 0, 'host': None}))
        self.assertEqual(self.one('Curiosity').event, T.HIT_ATTACHED)
        toski = self.one('Toski, Bearer of Secrets')
        self.assertEqual((toski.event, toski.scope, toski.once, effects(toski)), (T.HIT, T.YOU, False, [(E.DRAW, 1)]))
        self.assertTrue(T.match(toski, hit, {'id': 'toski', 'seat': 0, 'host': None}))
        self.assertFalse(T.match(toski, dict(hit, seat=1), {'id': 'toski', 'seat': 0, 'host': None}))   # criatura de outro
        self.assertEqual(self.one('Coastal Piracy').event, T.HIT)
        breaker = [item for item in triggers('Professional Face-Breaker') if item.event == T.HIT][0]
        self.assertTrue(breaker.once)
        edric = self.one('Edric, Spymaster of Trest')
        self.assertEqual((edric.event, edric.scope, edric.versus), (T.HIT, T.EACH, T.OPPONENTS))
        mine = {'id': 'edric', 'seat': 0, 'host': None}
        self.assertTrue(T.match(edric, dict(hit, seat=2, defender=1), mine))       # outro jogador bate em um oponente meu
        self.assertFalse(T.match(edric, dict(hit, seat=2, defender=0), mine))      # bateram em mim

    def test_gatilhos_novos_que_a_mesa_passou_a_ver(self):
        kozilek = triggers('Kozilek, Butcher of Truth')
        self.assertEqual([(item.event, effects(item)) for item in kozilek], [(T.CAST_SELF, [(E.DRAW, 4)])])
        me = {'id': 'koz', 'seat': 0, 'host': None}
        self.assertTrue(T.match(kozilek[0], {'kind': 'cast', 'seat': 0, 'id': 'koz'}, me))
        self.assertFalse(T.match(kozilek[0], {'kind': 'cast', 'seat': 0, 'id': 'other'}, me))
        # a permanente sendo conjurada nao ve a si mesma ("Whenever you cast a creature spell")
        whisperer = self.one('Beast Whisperer')
        creature = T.describe_thing('Creature \u2014 Elf')
        self.assertFalse(T.match(whisperer, {'kind': 'cast', 'seat': 0, 'id': 'bw', 'thing': creature}, {'id': 'bw', 'seat': 0}))
        self.assertTrue(T.match(whisperer, {'kind': 'cast', 'seat': 0, 'id': 'x', 'thing': creature}, {'id': 'bw', 'seat': 0}))
        lotho = self.one('Lotho, Corrupt Shirriff')
        self.assertEqual((lotho.event, lotho.scope, lotho.nth), (T.CAST, T.EACH, 2))
        self.assertEqual([(effect.kind, effect.amount) for effect in lotho.effects], [(E.LOSE, 1), (E.TOKEN, 1)])
        cast = {'kind': 'cast', 'seat': 1, 'id': 'x', 'thing': creature}
        perm = {'id': 'lotho', 'seat': 0, 'host': None}
        self.assertFalse(T.match(lotho, cast, perm))                                 # sem a conta da mesa, nada
        self.assertFalse(T.match(lotho, dict(cast, first=1, last=1), perm))
        self.assertTrue(T.match(lotho, dict(cast, first=2, last=2), perm))
        self.assertFalse(T.match(lotho, dict(cast, first=3, last=3), perm))
        mastermind = self.one('Faerie Mastermind')
        self.assertEqual((mastermind.event, mastermind.scope, mastermind.nth, effects(mastermind)),
                         (T.DRAW, T.OPPONENTS, 2, [(E.DRAW, 1)]))
        draw = {'kind': 'draw', 'seat': 1}
        self.assertTrue(T.match(mastermind, dict(draw, first=1, last=3), {'id': 'fm', 'seat': 0}))   # comprou tres de uma vez
        self.assertFalse(T.match(mastermind, dict(draw, first=3, last=3), {'id': 'fm', 'seat': 0}))
        self.assertFalse(T.match(mastermind, dict(draw, seat=0, first=2, last=2), {'id': 'fm', 'seat': 0}))
        blood = self.one('Exquisite Blood')
        self.assertEqual((blood.event, blood.scope, blood.effects[0].per), (T.LOSE_LIFE, T.OPPONENTS, 'event'))
        waste = triggers('Waste Not')
        self.assertEqual([(item.event, item.scope, item.filter.alternatives) for item in waste],
                         [(T.DISCARD, T.OPPONENTS, (('creature',),)), (T.DISCARD, T.OPPONENTS, (('land',),)),
                          (T.DISCARD, T.OPPONENTS, (('noncreature', 'nonland'),))])
        land = {'kind': 'discard', 'seat': 1, 'thing': T.describe_thing('Land')}
        self.assertEqual([T.match(item, land, {'id': 'w', 'seat': 0}) for item in waste], [False, True, False])
        spell = dict(land, thing=T.describe_thing('Instant'))
        self.assertEqual([T.match(item, spell, {'id': 'w', 'seat': 0}) for item in waste], [False, False, True])
        megrim = self.one('Megrim')
        self.assertEqual([(effect.kind, effect.amount, effect.who) for effect in megrim.effects],
                         [(E.PLAYER_LOSE, 2, E.THAT_PLAYER)])
        sanctuary = self.one('Mystic Sanctuary')
        self.assertEqual((sanctuary.event, sanctuary.check, sanctuary.notes), (T.ENTERS_SELF, True, ('só se entrou desvirada',)))
        mage = self.one('Fathom Mage')
        self.assertEqual((mage.event, mage.counter, mage.once, effects(mage)), (T.COUNTERS_SELF, '+1/+1', False, [(E.DRAW, 1)]))
        witness = self.one('Evolution Witness')
        self.assertEqual((witness.event, witness.once), (T.COUNTERS_SELF, True))
        put = {'kind': 'counter', 'seat': 0, 'id': 'mage', 'counter': '+1/+1', 'by': 0}
        self.assertTrue(T.match(mage, put, {'id': 'mage', 'seat': 0}))
        self.assertFalse(T.match(mage, dict(put, counter='stun'), {'id': 'mage', 'seat': 0}))
        self.assertFalse(T.match(mage, dict(put, id='other'), {'id': 'mage', 'seat': 0}))
        city = self.one('City of Brass')
        self.assertEqual((city.event, [(effect.kind, effect.amount) for effect in city.effects]), (T.TAPPED_SELF, [(E.LOSE, 1)]))
        korvold = [item for item in triggers('Korvold, Fae-Cursed King') if item.event == T.SACRIFICE][0]
        self.assertEqual((korvold.scope, korvold.check, korvold.notes), (T.YOU, True, ('só se foi sacrifício',)))
        self.assertEqual([(effect.kind, effect.amount) for effect in korvold.effects], [(E.COUNTER, 1), (E.DRAW, 1)])
        gone = {'kind': 'leaves', 'seat': 0, 'id': 'x', 'to': 'graveyard', 'by': 0, 'thing': T.describe_thing('Artifact \u2014 Treasure')}
        self.assertTrue(T.match(korvold, gone, {'id': 'k', 'seat': 0}))
        self.assertFalse(T.match(korvold, dict(gone, by=1), {'id': 'k', 'seat': 0}))        # outro jogador tirou: nao foi sacrificio
        self.assertFalse(T.match(korvold, dict(gone, to='exile'), {'id': 'k', 'seat': 0}))
        self.assertFalse(T.match(korvold, dict(gone, seat=1, by=1), {'id': 'k', 'seat': 0}))

    def test_gatilho_que_so_vale_fora_do_campo_nao_vira_lembrete(self):
        # ASSIST-1: "this card" e a carta no cemiterio, no exilio ou suspensa; no campo o gatilho nao existe
        for name, type_line, text in (
            ('Bloodghast', 'Creature \u2014 Vampire Spirit',
             "Bloodghast can't block.\nBloodghast has haste as long as an opponent has 10 or less life.\n"
             'Landfall \u2014 Whenever a land you control enters, you may return this card from your graveyard to the battlefield.'),
            ('Vengevine', 'Creature \u2014 Elemental',
             "Haste\nWhenever you cast a spell, if it's the second creature spell you cast this turn, "
             'you may return this card from your graveyard to the battlefield.'),
            ('Squee, Goblin Nabob', 'Legendary Creature \u2014 Goblin',
             'At the beginning of your upkeep, you may return this card from your graveyard to your hand.'),
            ('Arclight Phoenix', 'Creature \u2014 Phoenix',
             "Flying, haste\nAt the beginning of combat on your turn, if you've cast three or more instant and "
             'sorcery spells this turn, return this card from your graveyard to the battlefield.'),
            ('Deep-Sea Kraken', 'Creature \u2014 Kraken',
             "This creature can't be blocked.\nSuspend 9\u2014{2}{U}\n"
             'Whenever an opponent casts a spell, if this card is suspended, remove a time counter from it.'),
            ('Nether Traitor', 'Creature \u2014 Spirit',
             'Haste\nShadow\nWhenever another creature is put into your graveyard from the battlefield, '
             'you may pay {B}. If you do, return this card from your graveyard to the battlefield.'),
            # texto antigo, com o nome no lugar de "this card"
            ('Bloodghast', 'Creature \u2014 Vampire Spirit',
             'Landfall \u2014 Whenever a land enters the battlefield under your control, you may return Bloodghast '
             'from your graveyard to the battlefield.'),
        ):
            self.assertEqual(T.read_triggers(name, type_line, text), (), name)
        # magica instantanea ou feitico nao fica no campo
        self.assertEqual(T.read_triggers(
            'Reach of Branches', 'Kindred Instant \u2014 Treefolk',
            'Create a 2/5 green Treefolk Shaman creature token.\n'
            'Whenever a Forest you control enters, you may return this card from your graveyard to your hand.'), ())
        self.assertEqual(T.read_triggers('Teste', 'Sorcery', 'When this spell enters, draw a card.'), ())

    def test_gatilho_de_sair_do_campo_pode_falar_da_carta(self):
        # o acontecimento e no campo; "this card" e so para onde a carta vai depois
        destiny = T.read_triggers(
            'Angelic Destiny', 'Enchantment \u2014 Aura',
            'Enchant creature\nEnchanted creature gets +4/+4, has flying and first strike, and is an Angel in addition '
            "to its other types.\nWhen enchanted creature dies, return this card to its owner's hand.")
        self.assertEqual([item.event for item in destiny], [T.ATTACHED_DIES])
        giant = T.read_triggers('Cyclopean Giant', 'Creature \u2014 Zombie Giant',
                                'When this creature dies, target land becomes a Swamp. Exile this card.')
        self.assertEqual([item.event for item in giant], [T.DIES_SELF])
        # "also triggers if this card is in exile": vale no campo tambem
        both = T.read_triggers(
            'Teste', 'Creature \u2014 Frog',
            'Whenever you cast a noncreature spell, put a +1/+1 counter on this creature. '
            'This ability also triggers if this card is in exile.')
        self.assertEqual([item.event for item in both], [T.CAST])
        # e o de sempre continua: terreno meu que entra com a carta no campo
        self.assertEqual([item.event for item in T.read_triggers(
            'Lotus Cobra', 'Creature \u2014 Snake',
            'Landfall \u2014 Whenever a land you control enters, add one mana of any color.')], [T.ENTERS])


class MoreTriggerReadingTests(SimpleTestCase):
    """Gatilhos que a rodada 4 ganhou: cemiterio, ficha criada, primeira magica, dois num so, apelido, Classe."""

    def events(self, name):
        return [item.event for item in triggers(name)]

    def test_apelido_da_carta(self):
        (loran,) = triggers('Loran of the Third Path')
        self.assertEqual((loran.event, effects(loran)), (T.ENTERS_SELF, [(E.DESTROY, 1)]))
        self.assertEqual(nickname('Angel of Mercy', CARDS['Angel of Mercy'][1]), '')       # Angel e tipo, nao apelido
        self.assertEqual(nickname('Loran of the Third Path', 'When this creature enters, draw a card.'), '')

    def test_vai_para_o_cemiterio_e_sai_do_campo(self):
        self.assertEqual(self.events('Disciple of the Vault'), [T.GRAVE])
        self.assertEqual(self.events('Scrap Trawler'), [T.DIES_SELF, T.GRAVE])
        self.assertEqual(self.events("Nadier's Nightblade"), [T.LEAVES])
        (blade,) = triggers("Nadier's Nightblade")
        me = {'id': 'blade', 'seat': 0, 'host': None}
        token = {'kind': 'leaves', 'to': 'exile', 'seat': 0, 'id': 't', 'thing': T.describe_thing('Creature \u2014 Soldier', is_token=True)}
        self.assertTrue(T.match(blade, token, me))
        self.assertFalse(T.match(blade, dict(token, seat=1), me))
        self.assertFalse(T.match(blade, dict(token, thing=T.describe_thing('Creature \u2014 Soldier')), me))
        (vault,) = triggers('Disciple of the Vault')
        gone = {'kind': 'leaves', 'to': 'graveyard', 'seat': 1, 'id': 'x', 'thing': T.describe_thing('Artifact')}
        self.assertTrue(T.match(vault, gone, me))
        self.assertFalse(T.match(vault, dict(gone, to='exile'), me))

    def test_dois_gatilhos_na_mesma_frase(self):
        self.assertEqual(self.events('Orcish Bowmasters'), [T.ENTERS_SELF, T.DRAW])
        enters, draw = triggers('Orcish Bowmasters')
        self.assertEqual((draw.scope, draw.beyond, enters.effect_text), (T.OPPONENTS, True, draw.effect_text))
        me = {'id': 'orc', 'seat': 0, 'host': None}
        drew = {'kind': 'draw', 'seat': 1, 'count': 1}
        self.assertTrue(T.match(draw, drew, me))
        self.assertFalse(T.match(draw, dict(drew, usual=True), me))
        self.assertEqual(self.events('Up the Beanstalk'), [T.ENTERS_SELF, T.CAST])
        trouble = [item for item in triggers('Trouble in Pairs')]
        self.assertEqual([(item.event, item.scope, item.nth, effects(item)) for item in trouble], [
            (T.ATTACKED, T.YOU, 0, [(E.DRAW, 1)]), (T.DRAW, T.OPPONENTS, 2, [(E.DRAW, 1)]), (T.CAST, T.OPPONENTS, 2, [(E.DRAW, 1)])])

    def test_cada_outro_jogador_e_em_relacao_a_quem_conjurou(self):
        (zenith,) = triggers('Zenith Chronicler')
        self.assertEqual((zenith.event, zenith.first, zenith.scope, zenith.effects), (T.CAST, True, T.EACH, ()))

    def test_comandante_tipo_escolhido_e_etapas(self):
        for item in triggers('Tome of Legends')[:2]:
            self.assertTrue(item.filter.allows(T.describe_thing('Creature', commander=True)))
            self.assertFalse(item.filter.allows(T.describe_thing('Creature')))
        self.assertTrue(triggers("Vanquisher's Banner")[0].check)
        self.assertEqual([item.phase for item in triggers('Carpet of Flowers')], ['main1', 'main2'])

    def test_dano_com_o_que_a_mesa_nao_ve(self):
        (jitte,) = triggers("Umezawa's Jitte")
        self.assertEqual((jitte.event, effects(jitte)), (T.HIT_ATTACHED, [(E.COUNTER, 2)]))
        self.assertIn('isso a mesa não vê', jitte.notes[-1])
        self.assertTrue(triggers('Fynn, the Fangbearer')[0].check)                # "with deathtouch": o jogador confere
        self.assertEqual(self.events('Witch-king of Angmar')[0], T.HIT_ME)
        self.assertIn('exilada', triggers("Kaya's Ghostform")[0].notes[-1])

    def test_menos_um_tipo_do_exilio_e_outro_terreno(self):
        (pakal,) = triggers('Anim Pakal, Thousandth Moon')
        self.assertEqual((pakal.event, pakal.once), (T.ATTACKS, True))
        self.assertTrue(pakal.filter.allows(T.describe_thing('Creature \u2014 Human Soldier')))
        self.assertFalse(pakal.filter.allows(T.describe_thing('Artifact Creature \u2014 Gnome')))
        me = {'id': 'x', 'seat': 0, 'host': None}
        (fish,) = triggers('Nalfeshnee')
        cast = {'kind': 'cast', 'seat': 0, 'id': 'y', 'from': 'exile', 'thing': T.describe_thing('Sorcery')}
        self.assertTrue(T.match(fish, cast, me))
        self.assertFalse(T.match(fish, dict(cast, **{'from': 'hand'}), me))
        (city,) = triggers('City of Traitors')
        land = {'kind': 'enters', 'seat': 0, 'id': 'y', 'from': 'hand', 'thing': T.describe_thing('Land')}
        self.assertTrue(T.match(city, land, me))
        self.assertFalse(T.match(city, dict(land, id='x'), me))              # ela mesma entrando
        self.assertFalse(T.match(city, dict(land, **{'from': ''}), me))      # posta no campo, nao jogada
        self.assertEqual([(item.event, item.scope) for item in triggers('Kambal, Profiteering Mayor')],
                         [(T.ENTERS, T.OPPONENTS), (T.ENTERS, T.YOU)])

    def test_gatilho_de_nivel_de_classe_fica_fora_de_read_triggers(self):
        self.assertEqual([item for item in triggers('Wizard Class')], [])
        raw = CARDS['Wizard Class']
        every = T.every_trigger('Wizard Class', raw[0], raw[1])
        self.assertEqual([(item.event, item.level, item.nth, effects(item)) for item in every],
                         [(T.LEVELED, 2, 2, [(E.DRAW, 2)]), (T.DRAW, 3, 0, [(E.COUNTER_ON, 1)])])


class CounterReadingTests(SimpleTestCase):
    def test_entra_com_marcadores(self):
        (three,) = [item for item in suggestions('Triskelion') if item.when == K.ENTERS]
        self.assertEqual((three.counter, three.amount, three.ask), ('+1/+1', 3, False))
        (ballista,) = [item for item in suggestions('Walking Ballista') if item.when == K.ENTERS]
        self.assertEqual((ballista.counter, ballista.amount, ballista.ask), ('+1/+1', 0, True))    # X: a tela pergunta
        (chalice,) = suggestions('Everflowing Chalice')
        self.assertEqual((chalice.counter, chalice.ask), ('charge', True))                         # "for each time it was kicked"
        (modular,) = suggestions('Arcbound Ravager')
        self.assertEqual((modular.counter, modular.amount), ('+1/+1', 1))

    def test_lealdade_inicial(self):
        (jace,) = suggestions('Jace Beleren')
        self.assertEqual((jace.counter, jace.amount, jace.when), ('loyalty', 3, K.ENTERS))
        unknown = K.read_counters('Teste', 'Legendary Planeswalker \u2014 Teste', '+1: Draw a card.', 'X')
        self.assertTrue(unknown[0].ask)

    def test_saga(self):
        first, later = suggestions('History of Benalia')
        self.assertEqual((first.when, first.counter, first.amount, first.saga), (K.ENTERS, 'lore', 1, True))
        self.assertEqual((later.when, later.counter, later.amount), (K.MAIN, 'lore', 1))
        chapters = K.saga_chapters('History of Benalia', *CARDS['History of Benalia'][:2])
        self.assertEqual(sorted(chapters), [1, 2, 3])
        self.assertIn('Knight creature token', chapters[2])
        self.assertIn('+2/+1', chapters[3])

    def test_manutencao(self):
        wire = suggestions('Tangle Wire')
        self.assertEqual([(item.when, item.counter, item.amount) for item in wire],
                         [(K.ENTERS, 'fade', 4), (K.UPKEEP, 'fade', -1)])
        (remora,) = suggestions('Mystic Remora')
        self.assertEqual((remora.when, remora.counter, remora.amount), (K.UPKEEP, 'age', 1))

    def test_nivel(self):
        (level,) = suggestions('Joraga Treespeaker')
        self.assertEqual((level.when, level.counter, level.amount), (K.ANYTIME, 'level', 1))

    def test_o_que_nao_e_sugerido(self):
        self.assertEqual(suggestions('Sol Ring'), ())
        self.assertEqual(suggestions('Hangarback Walker')[0].ask, True)
        for text in (
            'This creature enters with your choice of a +1/+1 counter or a flying counter on it.',
            'This creature enters with twice X +1/+1 counters on it.',
            'Each other creature you control enters with an additional +1/+1 counter on it.',
            'Put a +1/+1 counter on target creature.',
        ):
            self.assertEqual(K.read_counters('Teste', 'Creature \u2014 Bear', text, ''), (), text)
        self.assertEqual(len(K.unread_enters('Teste', 'Creature \u2014 Bear',
                                             'This creature enters with twice X +1/+1 counters on it.')), 1)

    def test_proliferar_nao_conta_etiqueta_colorida(self):
        self.assertEqual(K.proliferate_kinds({'+1/+1': 2, 'marker-red': 1, 'charge': 0, 'loyalty': 4}), ['+1/+1', 'loyalty'])
        self.assertEqual(K.proliferate_kinds({}), [])
        self.assertEqual(K.proliferate_kinds(None), [])

    def test_efeitos_que_mudam_a_quantidade(self):
        def boosts(name):
            type_line, text, _ = CARDS[name]
            return [(item.how, item.counter, item.aim, item.by, item.players) for item in K.read_boosts(name, type_line, text)]
        self.assertEqual(boosts('Hardened Scales'), [('plus', '+1/+1', 'target creature you control', '', '')])
        self.assertEqual(boosts('Doubling Season'), [('twice', '', 'target permanent you control', '', '')])
        self.assertEqual(boosts('Primal Vigor'), [('twice', '+1/+1', 'target creature', '', '')])
        self.assertEqual(boosts('Vorinclex, Monstrous Raider'),
                         [('twice', '', 'target permanent', 'you', 'any'), ('half', '', 'target permanent', 'opponent', 'any')])
        self.assertEqual(boosts('Winding Constrictor'),
                         [('plus', '', 'target artifact or creature you control', '', ''), ('plus', '', '', '', 'me')])
        self.assertEqual(boosts("Lae'zel, Vlaakith's Champion"), [('plus', '', 'target creature or planeswalker you control', 'you', 'me')])
        self.assertEqual(boosts('Sol Ring'), [])

    def test_a_ordem_dos_efeitos(self):
        self.assertEqual(K.boosted(1, ['plus', 'twice']), 4)              # soma antes de dobrar
        self.assertEqual(K.boosted(1, ['twice', 'plus'], bad=True), 3)    # -1/-1: dobra antes
        self.assertEqual(K.boosted(3, ['half']), 1)
        self.assertIsNone(K.boosted(3, ['half', 'twice']))                # quem escolhe e o jogador

    def test_entra_virada_com_marcadores(self):
        (slumber,) = [item for item in suggestions('Arixmethes, Slumbering Isle') if item.when == K.ENTERS]
        self.assertEqual((slumber.counter, slumber.amount), ('slumber', 5))

    def test_quantidade_de_fichas(self):
        def boosts(name):
            return [(item.times, item.who, item.kinds) for item in K.read_token_boosts(name, CARDS[name][0], CARDS[name][1])]
        self.assertEqual(boosts('Parallel Lives'), [(2, 'you', ())])
        self.assertEqual(boosts('Mondrak, Glory Dominus'), [(2, 'you', ())])
        self.assertEqual(boosts('Doubling Season'), [(2, 'you', ())])
        self.assertEqual(boosts('Primal Vigor'), [(2, 'any', ())])
        self.assertEqual(boosts('Ojer Taq, Deepest Foundation'), [(3, 'you', ('creature',))])
        self.assertEqual(boosts('Chatterfang, Squirrel General'), [(0, 'you', ())])                    # ficha a mais: so avisa
        self.assertEqual(boosts('Academy Manufactor'), [(0, 'you', ('clue', 'food', 'treasure'))])
        self.assertEqual(boosts('Regisaur Alpha'), [])
