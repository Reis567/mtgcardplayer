"""AUTOPAY: textos Oracle das cartas usadas nos testes, copiados do banco de cartas (Scryfall).

Gerado por consulta ao banco; nao editar a mao: um texto errado aqui esconde um padrao errado.
"""

REAL = {'Ancient Tomb': {'colors': '',
                  'keywords': '',
                  'layout': 'normal',
                  'mana_cost': '',
                  'power': '',
                  'text': '{T}: Add {C}{C}. This land deals 2 damage to you.',
                  'type_line': 'Land'},
 'Arcane Signet': {'colors': '',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '{2}',
                   'power': '',
                   'text': "{T}: Add one mana of any color in your commander's color identity.",
                   'type_line': 'Artifact'},
 'Archangel of Wrath': {'colors': 'W',
                        'keywords': 'Kicker,Flying,Lifelink',
                        'layout': 'normal',
                        'mana_cost': '{2}{W}{W}',
                        'power': '3',
                        'text': 'Kicker {B} and/or {R} (You may pay an additional {B} and/or {R} as you cast '
                                'this spell.)\n'
                                'Flying, lifelink\n'
                                'When this creature enters, if it was kicked, it deals 2 damage to any '
                                'target.\n'
                                'When this creature enters, if it was kicked twice, it deals 2 damage to any '
                                'target.',
                        'type_line': 'Creature — Angel'},
 "Ashnod's Altar": {'colors': '',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '{3}',
                    'power': '',
                    'text': 'Sacrifice a creature: Add {C}{C}.',
                    'type_line': 'Artifact'},
 'Astral Cornucopia': {'colors': '',
                       'keywords': '',
                       'layout': 'normal',
                       'mana_cost': '{X}{X}{X}',
                       'power': '',
                       'text': 'This artifact enters with X charge counters on it.\n'
                               '{T}: Choose a color. Add one mana of that color for each charge counter on '
                               'this artifact.',
                       'type_line': 'Artifact'},
 'Badgermole Cub': {'colors': 'G',
                    'keywords': 'Earthbend',
                    'layout': 'normal',
                    'mana_cost': '{1}{G}',
                    'power': '2',
                    'text': 'When this creature enters, earthbend 1. (Target land you control becomes a 0/0 '
                            "creature with haste that's still a land. Put a +1/+1 counter on it. When it "
                            'dies or is exiled, return it to the battlefield tapped.)\n'
                            'Whenever you tap a creature for mana, add an additional {G}.',
                    'type_line': 'Creature — Badger Mole'},
 'Birds of Paradise': {'colors': 'G',
                       'keywords': 'Flying',
                       'layout': 'normal',
                       'mana_cost': '{G}',
                       'power': '0',
                       'text': 'Flying\n{T}: Add one mana of any color.',
                       'type_line': 'Creature — Bird'},
 'Blasphemous Act': {'colors': 'R',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{8}{R}',
                     'power': '',
                     'text': 'This spell costs {1} less to cast for each creature on the battlefield.\n'
                             'Blasphemous Act deals 13 damage to each creature.',
                     'type_line': 'Sorcery'},
 'Blazemire Verge': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '',
                     'power': '',
                     'text': '{T}: Add {B}.\n'
                             '{T}: Add {R}. Activate only if you control a Swamp or a Mountain.',
                     'type_line': 'Land'},
 'Blood Moon': {'colors': 'R',
                'keywords': '',
                'layout': 'normal',
                'mana_cost': '{2}{R}',
                'power': '',
                'text': 'Nonbasic lands are Mountains.',
                'type_line': 'Enchantment'},
 'Blood Pet': {'colors': 'B',
               'keywords': '',
               'layout': 'normal',
               'mana_cost': '{B}',
               'power': '1',
               'text': 'Sacrifice this creature: Add {B}.',
               'type_line': 'Creature — Thrull'},
 'Bloom Tender': {'colors': 'G',
                  'keywords': 'Vivid',
                  'layout': 'normal',
                  'mana_cost': '{1}{G}',
                  'power': '1',
                  'text': 'Vivid — {T}: For each color among permanents you control, add one mana of that '
                          'color.',
                  'type_line': 'Creature — Elf Druid'},
 'Boseiju, Who Shelters All': {'colors': '',
                               'keywords': '',
                               'layout': 'normal',
                               'mana_cost': '',
                               'power': '',
                               'text': 'Boseiju enters tapped.\n'
                                       '{T}, Pay 2 life: Add {C}. If that mana is spent on an instant or '
                                       "sorcery spell, that spell can't be countered.",
                               'type_line': 'Legendary Land'},
 'Cabal Coffers': {'colors': '',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '',
                   'power': '',
                   'text': '{2}, {T}: Add {B} for each Swamp you control.',
                   'type_line': 'Land'},
 'Cabal Stronghold': {'colors': '',
                      'keywords': '',
                      'layout': 'normal',
                      'mana_cost': '',
                      'power': '',
                      'text': '{T}: Add {C}.\n{3}, {T}: Add {B} for each basic Swamp you control.',
                      'type_line': 'Land'},
 'Caged Sun': {'colors': '',
               'keywords': '',
               'layout': 'normal',
               'mana_cost': '{6}',
               'power': '',
               'text': 'As this artifact enters, choose a color.\n'
                       'Creatures you control of the chosen color get +1/+1.\n'
                       "Whenever a land's ability causes you to add one or more mana of the chosen color, "
                       'add an additional one mana of that color.',
               'type_line': 'Artifact'},
 'Carnelian Orb of Dragonkind': {'colors': 'R',
                                 'keywords': '',
                                 'layout': 'normal',
                                 'mana_cost': '{2}{R}',
                                 'power': '',
                                 'text': '{T}: Add {R}. If that mana is spent on a Dragon creature spell, it '
                                         'gains haste until end of turn.',
                                 'type_line': 'Artifact'},
 'Castle Garenbrig': {'colors': '',
                      'keywords': '',
                      'layout': 'normal',
                      'mana_cost': '',
                      'power': '',
                      'text': 'This land enters tapped unless you control a Forest.\n'
                              '{T}: Add {G}.\n'
                              '{2}{G}{G}, {T}: Add six {G}. Spend this mana only to cast creature spells or '
                              'activate abilities of creatures.',
                      'type_line': 'Land'},
 'Cavern of Souls': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '',
                     'power': '',
                     'text': 'As this land enters, choose a creature type.\n'
                             '{T}: Add {C}.\n'
                             '{T}: Add one mana of any color. Spend this mana only to cast a creature spell '
                             "of the chosen type, and that spell can't be countered.",
                     'type_line': 'Land'},
 'Chord of Calling': {'colors': 'G',
                      'keywords': 'Convoke',
                      'layout': 'normal',
                      'mana_cost': '{X}{G}{G}{G}',
                      'power': '',
                      'text': 'Convoke (Your creatures can help cast this spell. Each creature you tap while '
                              "casting this spell pays for {1} or one mana of that creature's color.)\n"
                              'Search your library for a creature card with mana value X or less, put it '
                              'onto the battlefield, then shuffle.',
                      'type_line': 'Instant'},
 'Chromatic Lantern': {'colors': '',
                       'keywords': '',
                       'layout': 'normal',
                       'mana_cost': '{3}',
                       'power': '',
                       'text': 'Lands you control have "{T}: Add one mana of any color."\n'
                               '{T}: Add one mana of any color.',
                       'type_line': 'Artifact'},
 'Chromatic Star': {'colors': '',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '{1}',
                    'power': '',
                    'text': '{1}, {T}, Sacrifice this artifact: Add one mana of any color.\n'
                            'When this artifact is put into a graveyard from the battlefield, draw a card.',
                    'type_line': 'Artifact'},
 'Chrome Mox': {'colors': '',
                'keywords': 'Imprint',
                'layout': 'normal',
                'mana_cost': '{0}',
                'power': '',
                'text': 'Imprint — When this artifact enters, you may exile a nonartifact, nonland card from '
                        'your hand.\n'
                        "{T}: Add one mana of any of the exiled card's colors.",
                'type_line': 'Artifact'},
 'Circle of Dreams Druid': {'colors': 'G',
                            'keywords': '',
                            'layout': 'normal',
                            'mana_cost': '{G}{G}{G}',
                            'power': '2',
                            'text': '{T}: Add {G} for each creature you control.',
                            'type_line': 'Creature — Elf Druid'},
 'City of Brass': {'colors': '',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '',
                   'power': '',
                   'text': 'Whenever this land becomes tapped, it deals 1 damage to you.\n'
                           '{T}: Add one mana of any color.',
                   'type_line': 'Land'},
 'Clever Concealment': {'colors': 'W',
                        'keywords': 'Convoke',
                        'layout': 'normal',
                        'mana_cost': '{2}{W}{W}',
                        'power': '',
                        'text': 'Convoke (Your creatures can help cast this spell. Each creature you tap '
                                "while casting this spell pays for {1} or one mana of that creature's "
                                'color.)\n'
                                'Any number of target nonland permanents you control phase out. (Treat them '
                                "and anything attached to them as though they don't exist until your next "
                                'turn.)',
                        'type_line': 'Instant'},
 'Codsworth, Handy Helper': {'colors': 'W',
                             'keywords': '',
                             'layout': 'normal',
                             'mana_cost': '{2}{W}',
                             'power': '2',
                             'text': 'Commanders you control have ward {2}.\n'
                                     '{T}: Add {W}{W}. Spend this mana only to cast Aura and/or Equipment '
                                     'spells.\n'
                                     '{T}: Attach target Aura or Equipment you control to target creature '
                                     'you control. Activate only as a sorcery.',
                             'type_line': 'Legendary Artifact Creature — Robot'},
 'Coldsteel Heart': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{2}',
                     'power': '',
                     'text': 'This artifact enters tapped.\n'
                             'As this artifact enters, choose a color.\n'
                             '{T}: Add one mana of the chosen color.',
                     'type_line': 'Snow Artifact'},
 'Command Tower': {'colors': '',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '',
                   'power': '',
                   'text': "{T}: Add one mana of any color in your commander's color identity.",
                   'type_line': 'Land'},
 'Coveted Prize': {'colors': 'B',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '{4}{B}',
                   'power': '',
                   'text': 'This spell costs {1} less to cast for each creature in your party. (Your party '
                           'consists of up to one each of Cleric, Rogue, Warrior, and Wizard.)\n'
                           'Search your library for a card, put it into your hand, then shuffle. If you have '
                           'a full party, you may cast a spell with mana value 4 or less from your hand '
                           'without paying its mana cost.',
                   'type_line': 'Sorcery'},
 'Crypt Ghast': {'colors': 'B',
                 'keywords': 'Extort',
                 'layout': 'normal',
                 'mana_cost': '{3}{B}',
                 'power': '2',
                 'text': 'Extort (Whenever you cast a spell, you may pay {W/B}. If you do, each opponent '
                         'loses 1 life and you gain that much life.)\n'
                         'Whenever you tap a Swamp for mana, add an additional {B}.',
                 'type_line': 'Creature — Spirit'},
 'Cryptolith Rite': {'colors': 'G',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{1}{G}',
                     'power': '',
                     'text': 'Creatures you control have "{T}: Add one mana of any color."',
                     'type_line': 'Enchantment'},
 'Crystal Vein': {'colors': '',
                  'keywords': '',
                  'layout': 'normal',
                  'mana_cost': '',
                  'power': '',
                  'text': '{T}: Add {C}.\n{T}, Sacrifice this land: Add {C}{C}.',
                  'type_line': 'Land'},
 "Curtains' Call": {'colors': 'B',
                    'keywords': 'Undaunted',
                    'layout': 'normal',
                    'mana_cost': '{5}{B}',
                    'power': '',
                    'text': 'Undaunted (This spell costs {1} less to cast for each opponent.)\n'
                            'Destroy two target creatures.',
                    'type_line': 'Instant'},
 'Cyclonic Rift': {'colors': 'U',
                   'keywords': 'Overload',
                   'layout': 'normal',
                   'mana_cost': '{1}{U}',
                   'power': '',
                   'text': "Return target nonland permanent you don't control to its owner's hand.\n"
                           'Overload {6}{U} (You may cast this spell for its overload cost. If you do, '
                           'change "target" in its text to "each.")',
                   'type_line': 'Instant'},
 'Darkwater Catacombs': {'colors': '',
                         'keywords': '',
                         'layout': 'normal',
                         'mana_cost': '',
                         'power': '',
                         'text': '{1}, {T}: Add {U}{B}.',
                         'type_line': 'Land'},
 "Dawn's Reflection": {'colors': 'G',
                       'keywords': 'Enchant',
                       'layout': 'normal',
                       'mana_cost': '{3}{G}',
                       'power': '',
                       'text': 'Enchant land\n'
                               'Whenever enchanted land is tapped for mana, its controller adds an '
                               'additional two mana in any combination of colors.',
                       'type_line': 'Enchantment — Aura'},
 'Delighted Halfling': {'colors': 'G',
                        'keywords': '',
                        'layout': 'normal',
                        'mana_cost': '{G}',
                        'power': '1',
                        'text': '{T}: Add {C}.\n'
                                '{T}: Add one mana of any color. Spend this mana only to cast a legendary '
                                "spell, and that spell can't be countered.",
                        'type_line': 'Creature — Halfling Citizen'},
 'Dictate of Karametra': {'colors': 'G',
                          'keywords': 'Flash',
                          'layout': 'normal',
                          'mana_cost': '{3}{G}{G}',
                          'power': '',
                          'text': 'Flash\n'
                                  'Whenever a player taps a land for mana, that player adds one mana of any '
                                  'type that land produced.',
                          'type_line': 'Enchantment'},
 'Dimir Signet': {'colors': '',
                  'keywords': '',
                  'layout': 'normal',
                  'mana_cost': '{2}',
                  'power': '',
                  'text': '{1}, {T}: Add {U}{B}.',
                  'type_line': 'Artifact'},
 'Drag to the Underworld': {'colors': 'B',
                            'keywords': '',
                            'layout': 'normal',
                            'mana_cost': '{2}{B}{B}',
                            'power': '',
                            'text': 'This spell costs {X} less to cast, where X is your devotion to black. '
                                    '(Each {B} in the mana costs of permanents you control counts toward '
                                    'your devotion to black.)\n'
                                    'Destroy target creature.',
                            'type_line': 'Instant'},
 'Dread Return': {'colors': 'B',
                  'keywords': 'Flashback',
                  'layout': 'normal',
                  'mana_cost': '{2}{B}{B}',
                  'power': '',
                  'text': 'Return target creature card from your graveyard to the battlefield.\n'
                          'Flashback—Sacrifice three creatures. (You may cast this card from your graveyard '
                          'for its flashback cost. Then exile it.)',
                  'type_line': 'Sorcery'},
 'Eldrazi Temple': {'colors': '',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '',
                    'power': '',
                    'text': '{T}: Add {C}.\n'
                            '{T}: Add {C}{C}. Spend this mana only to cast colorless Eldrazi spells or '
                            'activate abilities of colorless Eldrazi.',
                    'type_line': 'Land'},
 'Elvish Archdruid': {'colors': 'G',
                      'keywords': '',
                      'layout': 'normal',
                      'mana_cost': '{1}{G}{G}',
                      'power': '2',
                      'text': 'Other Elf creatures you control get +1/+1.\n'
                              '{T}: Add {G} for each Elf you control.',
                      'type_line': 'Creature — Elf Druid'},
 'Elvish Spirit Guide': {'colors': 'G',
                         'keywords': '',
                         'layout': 'normal',
                         'mana_cost': '{2}{G}',
                         'power': '2',
                         'text': 'Exile this card from your hand: Add {G}.',
                         'type_line': 'Creature — Elf Spirit'},
 'Everflowing Chalice': {'colors': '',
                         'keywords': 'Multikicker',
                         'layout': 'normal',
                         'mana_cost': '{0}',
                         'power': '',
                         'text': 'Multikicker {2} (You may pay an additional {2} any number of times as you '
                                 'cast this spell.)\n'
                                 'This artifact enters with a charge counter on it for each time it was '
                                 'kicked.\n'
                                 '{T}: Add {C} for each charge counter on this artifact.',
                         'type_line': 'Artifact'},
 'Exotic Orchard': {'colors': '',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '',
                    'power': '',
                    'text': '{T}: Add one mana of any color that a land an opponent controls could produce.',
                    'type_line': 'Land'},
 'Faithless Looting': {'colors': 'R',
                       'keywords': 'Flashback',
                       'layout': 'normal',
                       'mana_cost': '{R}',
                       'power': '',
                       'text': 'Draw two cards, then discard two cards.\n'
                               'Flashback {2}{R} (You may cast this card from your graveyard for its '
                               'flashback cost. Then exile it.)',
                       'type_line': 'Sorcery'},
 'Fanatic of Rhonas': {'colors': 'G',
                       'keywords': 'Ferocious,Eternalize',
                       'layout': 'normal',
                       'mana_cost': '{1}{G}',
                       'power': '1',
                       'text': '{T}: Add {G}.\n'
                               'Ferocious — {T}: Add {G}{G}{G}{G}. Activate only if you control a creature '
                               'with power 4 or greater.\n'
                               'Eternalize {2}{G}{G} ({2}{G}{G}, Exile this card from your graveyard: Create '
                               "a token that's a copy of it, except it's a 4/4 black Zombie Snake Druid with "
                               'no mana cost. Eternalize only as a sorcery.)',
                       'type_line': 'Creature — Snake Druid'},
 'Fellwar Stone': {'colors': '',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '{2}',
                   'power': '',
                   'text': '{T}: Add one mana of any color that a land an opponent controls could produce.',
                   'type_line': 'Artifact'},
 'Fertile Ground': {'colors': 'G',
                    'keywords': 'Enchant',
                    'layout': 'normal',
                    'mana_cost': '{1}{G}',
                    'power': '',
                    'text': 'Enchant land\n'
                            'Whenever enchanted land is tapped for mana, its controller adds an additional '
                            'one mana of any color.',
                    'type_line': 'Enchantment — Aura'},
 'Fetid Heath': {'colors': '',
                 'keywords': '',
                 'layout': 'normal',
                 'mana_cost': '',
                 'power': '',
                 'text': '{T}: Add {C}.\n{W/B}, {T}: Add {W}{W}, {W}{B}, or {B}{B}.',
                 'type_line': 'Land'},
 'Fierce Guardianship': {'colors': 'U',
                         'keywords': '',
                         'layout': 'normal',
                         'mana_cost': '{2}{U}',
                         'power': '',
                         'text': 'If you control a commander, you may cast this spell without paying its '
                                 'mana cost.\n'
                                 'Counter target noncreature spell.',
                         'type_line': 'Instant'},
 'Fireball': {'colors': 'R',
              'keywords': '',
              'layout': 'normal',
              'mana_cost': '{X}{R}',
              'power': '',
              'text': 'This spell costs {1} more to cast for each target beyond the first.\n'
                      'Fireball deals X damage divided evenly, rounded down, among any number of targets.',
              'type_line': 'Sorcery'},
 'Force of Will': {'colors': 'U',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '{3}{U}{U}',
                   'power': '',
                   'text': 'You may pay 1 life and exile a blue card from your hand rather than pay this '
                           "spell's mana cost.\n"
                           'Counter target spell.',
                   'type_line': 'Instant'},
 "Gaea's Cradle": {'colors': '',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '',
                   'power': '',
                   'text': '{T}: Add {G} for each creature you control.',
                   'type_line': 'Legendary Land'},
 'Gemstone Caverns': {'colors': '',
                      'keywords': '',
                      'layout': 'normal',
                      'mana_cost': '',
                      'power': '',
                      'text': "If this card is in your opening hand and you're not the starting player, you "
                              'may begin the game with Gemstone Caverns on the battlefield with a luck '
                              'counter on it. If you do, exile a card from your hand.\n'
                              '{T}: Add {C}. If Gemstone Caverns has a luck counter on it, instead add one '
                              'mana of any color.',
                      'type_line': 'Legendary Land'},
 'Ghalta, Primal Hunger': {'colors': 'G',
                           'keywords': 'Trample',
                           'layout': 'normal',
                           'mana_cost': '{10}{G}{G}',
                           'power': '12',
                           'text': 'This spell costs {X} less to cast, where X is the total power of '
                                   'creatures you control.\n'
                                   'Trample (This creature can deal excess combat damage to the player or '
                                   "planeswalker it's attacking.)",
                           'type_line': 'Legendary Creature — Elder Dinosaur'},
 'Giada, Font of Hope': {'colors': 'W',
                         'keywords': 'Flying,Vigilance',
                         'layout': 'normal',
                         'mana_cost': '{1}{W}',
                         'power': '2',
                         'text': 'Flying, vigilance\n'
                                 'Each other Angel you control enters with an additional +1/+1 counter on it '
                                 'for each Angel you already control.\n'
                                 '{T}: Add {W}. Spend this mana only to cast an Angel spell.',
                         'type_line': 'Legendary Creature — Angel'},
 'Gloomlake Verge': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '',
                     'power': '',
                     'text': '{T}: Add {U}.\n'
                             '{T}: Add {B}. Activate only if you control an Island or a Swamp.',
                     'type_line': 'Land'},
 'Great Hall of the Citadel': {'colors': '',
                               'keywords': '',
                               'layout': 'normal',
                               'mana_cost': '',
                               'power': '',
                               'text': '{T}: Add {C}.\n'
                                       '{1}, {T}: Add two mana in any combination of colors. Spend this mana '
                                       'only to cast legendary spells.',
                               'type_line': 'Land'},
 'Grizzly Bears': {'colors': 'G',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '{1}{G}',
                   'power': '2',
                   'text': '',
                   'type_line': 'Creature — Bear'},
 'Gwenna, Eyes of Gaea': {'colors': 'G',
                          'keywords': '',
                          'layout': 'normal',
                          'mana_cost': '{2}{G}',
                          'power': '2',
                          'text': '{T}: Add two mana in any combination of colors. Spend this mana only to '
                                  'cast creature spells or activate abilities of creature sources.\n'
                                  'Whenever you cast a creature spell with power 5 or greater, put a +1/+1 '
                                  'counter on Gwenna and untap it.',
                          'type_line': 'Legendary Creature — Elf Druid Scout'},
 'Gyre Sage': {'colors': 'G',
               'keywords': 'Evolve',
               'layout': 'normal',
               'mana_cost': '{1}{G}',
               'power': '1',
               'text': 'Evolve (Whenever a creature you control enters, if that creature has greater power '
                       'or toughness than this creature, put a +1/+1 counter on this creature.)\n'
                       '{T}: Add {G} for each +1/+1 counter on this creature.',
               'type_line': 'Creature — Elf Druid'},
 'Haven of the Spirit Dragon': {'colors': '',
                                'keywords': '',
                                'layout': 'normal',
                                'mana_cost': '',
                                'power': '',
                                'text': '{T}: Add {C}.\n'
                                        '{T}: Add one mana of any color. Spend this mana only to cast a '
                                        'Dragon creature spell.\n'
                                        '{2}, {T}, Sacrifice this land: Return target Dragon creature card '
                                        'or Ugin planeswalker card from your graveyard to your hand.',
                                'type_line': 'Land'},
 'Heraldic Banner': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{3}',
                     'power': '',
                     'text': 'As this artifact enters, choose a color.\n'
                             'Creatures you control of the chosen color get +1/+0.\n'
                             '{T}: Add one mana of the chosen color.',
                     'type_line': 'Artifact'},
 'Horizon of Progress': {'colors': '',
                         'keywords': '',
                         'layout': 'normal',
                         'mana_cost': '',
                         'power': '',
                         'text': '{T}, Pay 1 life: Add one mana of any type that a land you control could '
                                 'produce.\n'
                                 '{3}, {T}: You may put a land card from your hand onto the battlefield '
                                 'tapped.\n'
                                 '{1}, {T}, Sacrifice this land: Draw a card.',
                         'type_line': 'Land'},
 'Howlsquad Heavy': {'colors': 'R',
                     'keywords': 'Max speed,Start your engines!',
                     'layout': 'normal',
                     'mana_cost': '{2}{R}',
                     'power': '2',
                     'text': 'Start your engines!\n'
                             'Other Goblins you control have haste.\n'
                             'At the beginning of combat on your turn, create a 1/1 red Goblin creature '
                             'token. That token attacks this combat if able.\n'
                             'Max speed — {T}: Add {R} for each Goblin you control.',
                     'type_line': 'Creature — Goblin Mercenary'},
 'Kami of Whispered Hopes': {'colors': 'G',
                             'keywords': '',
                             'layout': 'normal',
                             'mana_cost': '{2}{G}',
                             'power': '1',
                             'text': 'If one or more +1/+1 counters would be put on a permanent you control, '
                                     'that many plus one +1/+1 counters are put on that permanent instead.\n'
                                     "{T}: Add X mana of any one color, where X is this creature's power.",
                             'type_line': 'Creature — Spirit'},
 'Karametra, God of Harvests': {'colors': 'G,W',
                                'keywords': 'Indestructible',
                                'layout': 'normal',
                                'mana_cost': '{3}{G}{W}',
                                'power': '6',
                                'text': 'Indestructible\n'
                                        'As long as your devotion to green and white is less than seven, '
                                        "Karametra isn't a creature.\n"
                                        'Whenever you cast a creature spell, you may search your library for '
                                        'a Forest or Plains card, put it onto the battlefield tapped, then '
                                        'shuffle.',
                                'type_line': 'Legendary Enchantment Creature — God'},
 'Kinnan, Bonder Prodigy': {'colors': 'G,U',
                            'keywords': '',
                            'layout': 'normal',
                            'mana_cost': '{G}{U}',
                            'power': '2',
                            'text': 'Whenever you tap a nonland permanent for mana, add one mana of any type '
                                    'that permanent produced.\n'
                                    '{5}{G}{U}: Look at the top five cards of your library. You may put a '
                                    'non-Human creature card from among them onto the battlefield. Put the '
                                    'rest on the bottom of your library in a random order.',
                            'type_line': 'Legendary Creature — Human Druid'},
 "Lion's Eye Diamond": {'colors': '',
                        'keywords': '',
                        'layout': 'normal',
                        'mana_cost': '{0}',
                        'power': '',
                        'text': 'Discard your hand, Sacrifice this artifact: Add three mana of any one '
                                'color. Activate only as an instant.',
                        'type_line': 'Artifact'},
 'Llanowar Elves': {'colors': 'G',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '{G}',
                    'power': '1',
                    'text': '{T}: Add {G}.',
                    'type_line': 'Creature — Elf Druid'},
 'Lotus Petal': {'colors': '',
                 'keywords': '',
                 'layout': 'normal',
                 'mana_cost': '{0}',
                 'power': '',
                 'text': '{T}, Sacrifice this artifact: Add one mana of any color.',
                 'type_line': 'Artifact'},
 'Lunarch Veteran // Luminous Phantom': {'back_cost': '',
                                         'back_name': 'Luminous Phantom',
                                         'back_text': 'Flying\n'
                                                      'Whenever another creature you control leaves the '
                                                      'battlefield, you gain 1 life.\n'
                                                      'If Luminous Phantom would be put into a graveyard '
                                                      'from anywhere, exile it instead.',
                                         'back_type': 'Creature — Spirit Cleric',
                                         'colors': '',
                                         'keywords': 'Flying,Transform,Disturb',
                                         'layout': 'transform',
                                         'mana_cost': '{W}',
                                         'power': '1',
                                         'text': 'Whenever another creature you control enters, you gain 1 '
                                                 'life.\n'
                                                 'Disturb {1}{W} (You may cast this card from your graveyard '
                                                 'transformed for its disturb cost.)',
                                         'type_line': 'Creature — Human Cleric // Creature — Spirit Cleric'},
 'Mana Reflection': {'colors': 'G',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{4}{G}{G}',
                     'power': '',
                     'text': 'If you tap a permanent for mana, it produces twice as much of that mana '
                             'instead.',
                     'type_line': 'Enchantment'},
 'Marwyn, the Nurturer': {'colors': 'G',
                          'keywords': '',
                          'layout': 'normal',
                          'mana_cost': '{2}{G}',
                          'power': '1',
                          'text': 'Whenever another Elf you control enters, put a +1/+1 counter on Marwyn.\n'
                                  "{T}: Add an amount of {G} equal to Marwyn's power.",
                          'type_line': 'Legendary Creature — Elf Druid'},
 'Master of Dark Rites': {'colors': 'B',
                          'keywords': '',
                          'layout': 'normal',
                          'mana_cost': '{B}',
                          'power': '1',
                          'text': '{T}, Sacrifice another creature: Add {B}{B}{B}. Spend this mana only to '
                                  'cast Vampire, Cleric, and/or Demon spells.',
                          'type_line': 'Creature — Vampire Cleric'},
 "Mirari's Wake": {'colors': 'G,W',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '{3}{G}{W}',
                   'power': '',
                   'text': 'Creatures you control get +1/+1.\n'
                           'Whenever you tap a land for mana, add one mana of any type that land produced.',
                   'type_line': 'Enchantment'},
 'Mirrex': {'colors': '',
            'keywords': '',
            'layout': 'normal',
            'mana_cost': '',
            'power': '',
            'text': '{T}: Add {C}.\n'
                    '{T}: Add one mana of any color. Activate only if this land entered this turn.\n'
                    '{3}, {T}: Create a 1/1 colorless Phyrexian Mite artifact creature token with toxic 1 '
                    'and "This token can\'t block." (Players dealt combat damage by it also get a poison '
                    'counter.)',
            'type_line': 'Land — Sphere'},
 'Mox Jasper': {'colors': '',
                'keywords': '',
                'layout': 'normal',
                'mana_cost': '{0}',
                'power': '',
                'text': '{T}: Add one mana of any color. Activate only if you control a Dragon.',
                'type_line': 'Legendary Artifact'},
 'Mox Opal': {'colors': '',
              'keywords': 'Metalcraft',
              'layout': 'normal',
              'mana_cost': '{0}',
              'power': '',
              'text': 'Metalcraft — {T}: Add one mana of any color. Activate only if you control three or '
                      'more artifacts.',
              'type_line': 'Legendary Artifact'},
 'Mulldrifter': {'colors': 'U',
                 'keywords': 'Flying,Evoke',
                 'layout': 'normal',
                 'mana_cost': '{4}{U}',
                 'power': '2',
                 'text': 'Flying\n'
                         'When this creature enters, draw two cards.\n'
                         "Evoke {2}{U} (You may cast this spell for its evoke cost. If you do, it's "
                         'sacrificed when it enters.)',
                 'type_line': 'Creature — Elemental'},
 'Muraganda Raceway': {'colors': '',
                       'keywords': 'Max speed,Start your engines!',
                       'layout': 'normal',
                       'mana_cost': '',
                       'power': '',
                       'text': 'Start your engines! (If you have no speed, it starts at 1. It increases once '
                               'on each of your turns when an opponent loses life. Max speed is 4.)\n'
                               '{T}: Add {C}.\n'
                               'Max speed — {T}: Add {C}{C}.',
                       'type_line': 'Land'},
 'Mystic Gate': {'colors': '',
                 'keywords': '',
                 'layout': 'normal',
                 'mana_cost': '',
                 'power': '',
                 'text': '{T}: Add {C}.\n{W/U}, {T}: Add {W}{W}, {W}{U}, or {U}{U}.',
                 'type_line': 'Land'},
 'Nykthos, Shrine to Nyx': {'colors': '',
                            'keywords': '',
                            'layout': 'normal',
                            'mana_cost': '',
                            'power': '',
                            'text': '{T}: Add {C}.\n'
                                    '{2}, {T}: Choose a color. Add an amount of mana of that color equal to '
                                    'your devotion to that color. (Your devotion to a color is the number of '
                                    'mana symbols of that color in the mana costs of permanents you '
                                    'control.)',
                            'type_line': 'Legendary Land'},
 'Nyx Lotus': {'colors': '',
               'keywords': '',
               'layout': 'normal',
               'mana_cost': '{4}',
               'power': '',
               'text': 'Nyx Lotus enters tapped.\n'
                       '{T}: Choose a color. Add an amount of mana of that color equal to your devotion to '
                       'that color. (Your devotion to a color is the number of mana symbols of that color in '
                       'the mana costs of permanents you control.)',
               'type_line': 'Legendary Artifact'},
 'Nyxbloom Ancient': {'colors': 'G',
                      'keywords': 'Trample',
                      'layout': 'normal',
                      'mana_cost': '{4}{G}{G}{G}',
                      'power': '5',
                      'text': 'Trample\n'
                              'If you tap a permanent for mana, it produces three times as much of that mana '
                              'instead.',
                      'type_line': 'Enchantment Creature — Elemental'},
 'Opal Palace': {'colors': '',
                 'keywords': '',
                 'layout': 'normal',
                 'mana_cost': '',
                 'power': '',
                 'text': '{T}: Add {C}.\n'
                         "{1}, {T}: Add one mana of any color in your commander's color identity. If you "
                         'spend this mana to cast your commander, it enters with a number of additional '
                         "+1/+1 counters on it equal to the number of times it's been cast from the command "
                         'zone this game.',
                 'type_line': 'Land'},
 'Ornithopter': {'colors': '',
                 'keywords': 'Flying',
                 'layout': 'normal',
                 'mana_cost': '{0}',
                 'power': '0',
                 'text': 'Flying',
                 'type_line': 'Artifact Creature — Thopter'},
 'Overgrown Battlement': {'colors': 'G',
                          'keywords': 'Defender',
                          'layout': 'normal',
                          'mana_cost': '{1}{G}',
                          'power': '0',
                          'text': 'Defender\n{T}: Add {G} for each creature you control with defender.',
                          'type_line': 'Creature — Wall'},
 'Overgrowth': {'colors': 'G',
                'keywords': 'Enchant',
                'layout': 'normal',
                'mana_cost': '{2}{G}',
                'power': '',
                'text': 'Enchant land\n'
                        'Whenever enchanted land is tapped for mana, its controller adds an additional '
                        '{G}{G}.',
                'type_line': 'Enchantment — Aura'},
 'Phyrexian Altar': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{3}',
                     'power': '',
                     'text': 'Sacrifice a creature: Add one mana of any color.',
                     'type_line': 'Artifact'},
 'Priest of Titania': {'colors': 'G',
                       'keywords': '',
                       'layout': 'normal',
                       'mana_cost': '{1}{G}',
                       'power': '1',
                       'text': '{T}: Add {G} for each Elf on the battlefield.',
                       'type_line': 'Creature — Elf Druid'},
 'Prismatic Lens': {'colors': '',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '{2}',
                    'power': '',
                    'text': '{T}: Add {C}.\n{1}, {T}: Add one mana of any color.',
                    'type_line': 'Artifact'},
 'Pristine Talisman': {'colors': '',
                       'keywords': '',
                       'layout': 'normal',
                       'mana_cost': '{3}',
                       'power': '',
                       'text': '{T}: Add {C}. You gain 1 life.',
                       'type_line': 'Artifact'},
 "Pyromancer's Goggles": {'colors': '',
                          'keywords': '',
                          'layout': 'normal',
                          'mana_cost': '{5}',
                          'power': '',
                          'text': '{T}: Add {R}. When that mana is spent to cast a red instant or sorcery '
                                  'spell, copy that spell and you may choose new targets for the copy.',
                          'type_line': 'Legendary Artifact'},
 'Quasiduplicate': {'colors': 'U',
                    'keywords': 'Jump,Jump-start',
                    'layout': 'normal',
                    'mana_cost': '{1}{U}{U}',
                    'power': '',
                    'text': "Create a token that's a copy of target creature you control.\n"
                            'Jump-start (You may cast this card from your graveyard by discarding a card in '
                            'addition to paying its other costs. Then exile this card.)',
                    'type_line': 'Sorcery'},
 'Raise the Alarm': {'colors': 'W',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{1}{W}',
                     'power': '',
                     'text': 'Create two 1/1 white Soldier creature tokens.',
                     'type_line': 'Instant'},
 'Rakdos Signet': {'colors': '',
                   'keywords': '',
                   'layout': 'normal',
                   'mana_cost': '{2}',
                   'power': '',
                   'text': '{1}, {T}: Add {B}{R}.',
                   'type_line': 'Artifact'},
 'Reflecting Pool': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '',
                     'power': '',
                     'text': '{T}: Add one mana of any type that a land you control could produce.',
                     'type_line': 'Land'},
 'Relic of Sauron': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{4}',
                     'power': '',
                     'text': '{T}: Add two mana in any combination of {U}, {B}, and/or {R}.\n'
                             '{3}, {T}: Draw two cards, then discard a card.',
                     'type_line': 'Artifact'},
 "Rishkar's Expertise": {'colors': 'G',
                         'keywords': '',
                         'layout': 'normal',
                         'mana_cost': '{4}{G}{G}',
                         'power': '',
                         'text': 'Draw cards equal to the greatest power among creatures you control.\n'
                                 'You may cast a spell with mana value 5 or less from your hand without '
                                 'paying its mana cost.',
                         'type_line': 'Sorcery'},
 'Rugged Prairie': {'colors': '',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '',
                    'power': '',
                    'text': '{T}: Add {C}.\n{R/W}, {T}: Add {R}{R}, {R}{W}, or {W}{W}.',
                    'type_line': 'Land'},
 'Sanctum Weaver': {'colors': 'G',
                    'keywords': '',
                    'layout': 'normal',
                    'mana_cost': '{1}{G}',
                    'power': '0',
                    'text': '{T}: Add X mana of any one color, where X is the number of enchantments you '
                            'control.',
                    'type_line': 'Enchantment Creature — Dryad'},
 'Selvala, Heart of the Wilds': {'colors': 'G',
                                 'keywords': '',
                                 'layout': 'normal',
                                 'mana_cost': '{1}{G}{G}',
                                 'power': '2',
                                 'text': 'Whenever another creature enters, its controller may draw a card '
                                         "if its power is greater than each other creature's power.\n"
                                         '{G}, {T}: Add X mana in any combination of colors, where X is the '
                                         'greatest power among creatures you control.',
                                 'type_line': 'Legendary Creature — Elf Scout'},
 'Shrine of the Forsaken Gods': {'colors': '',
                                 'keywords': '',
                                 'layout': 'normal',
                                 'mana_cost': '',
                                 'power': '',
                                 'text': '{T}: Add {C}.\n'
                                         '{T}: Add {C}{C}. Spend this mana only to cast colorless spells. '
                                         'Activate only if you control seven or more lands.',
                                 'type_line': 'Land'},
 'Simian Spirit Guide': {'colors': 'R',
                         'keywords': '',
                         'layout': 'normal',
                         'mana_cost': '{2}{R}',
                         'power': '2',
                         'text': 'Exile this card from your hand: Add {R}.',
                         'type_line': 'Creature — Ape Spirit'},
 'Skycloud Expanse': {'colors': '',
                      'keywords': '',
                      'layout': 'normal',
                      'mana_cost': '',
                      'power': '',
                      'text': '{1}, {T}: Add {W}{U}.',
                      'type_line': 'Land'},
 'Snuff Out': {'colors': 'B',
               'keywords': '',
               'layout': 'normal',
               'mana_cost': '{3}{B}',
               'power': '',
               'text': "If you control a Swamp, you may pay 4 life rather than pay this spell's mana cost.\n"
                       "Destroy target nonblack creature. It can't be regenerated.",
               'type_line': 'Instant'},
 'Sol Ring': {'colors': '',
              'keywords': '',
              'layout': 'normal',
              'mana_cost': '{1}',
              'power': '',
              'text': '{T}: Add {C}{C}.',
              'type_line': 'Artifact'},
 'Solemn Simulacrum': {'colors': '',
                       'keywords': '',
                       'layout': 'normal',
                       'mana_cost': '{4}',
                       'power': '2',
                       'text': 'When this creature enters, you may search your library for a basic land '
                               'card, put that card onto the battlefield tapped, then shuffle.\n'
                               'When this creature dies, you may draw a card.',
                       'type_line': 'Artifact Creature — Golem'},
 'Spire of Industry': {'colors': '',
                       'keywords': '',
                       'layout': 'normal',
                       'mana_cost': '',
                       'power': '',
                       'text': '{T}: Add {C}.\n'
                               '{T}, Pay 1 life: Add one mana of any color. Activate only if you control an '
                               'artifact.',
                       'type_line': 'Land'},
 'Springheart Nantuko': {'colors': 'G',
                         'keywords': 'Bestow,Landfall',
                         'layout': 'normal',
                         'mana_cost': '{1}{G}',
                         'power': '1',
                         'text': 'Bestow {1}{G}\n'
                                 'Enchanted creature gets +1/+1.\n'
                                 'Landfall — Whenever a land you control enters, you may pay {1}{G} if this '
                                 'permanent is attached to a creature you control. If you do, create a token '
                                 "that's a copy of that creature. If you didn't create a token this way, "
                                 'create a 1/1 green Insect creature token.',
                         'type_line': 'Enchantment Creature — Insect Monk'},
 'Springleaf Drum': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{1}',
                     'power': '',
                     'text': '{T}, Tap an untapped creature you control: Add one mana of any color.',
                     'type_line': 'Artifact'},
 'Steel Seraph': {'colors': '',
                  'keywords': 'Prototype,Flying,Vigilance',
                  'layout': 'prototype',
                  'mana_cost': '{6}',
                  'power': '5',
                  'text': 'Prototype {1}{W}{W} — 3/3 (You may cast this spell with different mana cost, '
                          'color, and size. It keeps its abilities and types.)\n'
                          'Flying\n'
                          'At the beginning of combat on your turn, target creature you control gains your '
                          'choice of flying, vigilance, or lifelink until end of turn.',
                  'type_line': 'Artifact Creature — Angel'},
 'Stoke the Flames': {'colors': 'R',
                      'keywords': 'Convoke',
                      'layout': 'normal',
                      'mana_cost': '{2}{R}{R}',
                      'power': '',
                      'text': 'Convoke (Your creatures can help cast this spell. Each creature you tap while '
                              "casting this spell pays for {1} or one mana of that creature's color.)\n"
                              'Stoke the Flames deals 4 damage to any target.',
                      'type_line': 'Instant'},
 'Tablet of Discovery': {'colors': 'R',
                         'keywords': 'Mill',
                         'layout': 'normal',
                         'mana_cost': '{2}{R}',
                         'power': '',
                         'text': 'When this artifact enters, mill a card. You may play that card this turn. '
                                 '(To mill a card, put the top card of your library into your graveyard.)\n'
                                 '{T}: Add {R}.\n'
                                 '{T}: Add {R}{R}. Spend this mana only to cast instant and sorcery spells.',
                         'type_line': 'Artifact'},
 'Talon Gates of Madara': {'colors': '',
                           'keywords': '',
                           'layout': 'normal',
                           'mana_cost': '',
                           'power': '',
                           'text': 'When this land enters, up to one target creature phases out.\n'
                                   '{T}: Add {C}.\n'
                                   '{1}, {T}: Add one mana of any color.\n'
                                   '{4}: Put this card from your hand onto the battlefield.',
                           'type_line': 'Land — Gate'},
 'Tear Asunder': {'colors': 'G',
                  'keywords': 'Kicker',
                  'layout': 'normal',
                  'mana_cost': '{1}{G}',
                  'power': '',
                  'text': 'Kicker {1}{B} (You may pay an additional {1}{B} as you cast this spell.)\n'
                          'Exile target artifact or enchantment. If this spell was kicked, exile target '
                          'nonland permanent instead.',
                  'type_line': 'Instant'},
 'Temple of the False God': {'colors': '',
                             'keywords': '',
                             'layout': 'normal',
                             'mana_cost': '',
                             'power': '',
                             'text': '{T}: Add {C}{C}. Activate only if you control five or more lands.',
                             'type_line': 'Land'},
 'The Great Henge': {'colors': 'G',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{7}{G}{G}',
                     'power': '',
                     'text': 'This spell costs {X} less to cast, where X is the greatest power among '
                             'creatures you control.\n'
                             '{T}: Add {G}{G}. You gain 2 life.\n'
                             'Whenever a nontoken creature you control enters, put a +1/+1 counter on it and '
                             'draw a card.',
                     'type_line': 'Legendary Artifact'},
 'The Magic Mirror': {'colors': 'U',
                      'keywords': '',
                      'layout': 'normal',
                      'mana_cost': '{6}{U}{U}{U}',
                      'power': '',
                      'text': 'This spell costs {1} less to cast for each instant and sorcery card in your '
                              'graveyard.\n'
                              'You have no maximum hand size.\n'
                              'At the beginning of your upkeep, put a knowledge counter on The Magic Mirror, '
                              'then draw a card for each knowledge counter on The Magic Mirror.',
                      'type_line': 'Legendary Artifact'},
 'Thoughtcast': {'colors': 'U',
                 'keywords': 'Affinity',
                 'layout': 'normal',
                 'mana_cost': '{4}{U}',
                 'power': '',
                 'text': 'Affinity for artifacts (This spell costs {1} less to cast for each artifact you '
                         'control.)\n'
                         'Draw two cards.',
                 'type_line': 'Sorcery'},
 'Thran Dynamo': {'colors': '',
                  'keywords': '',
                  'layout': 'normal',
                  'mana_cost': '{4}',
                  'power': '',
                  'text': '{T}: Add {C}{C}{C}.',
                  'type_line': 'Artifact'},
 'Three Steps Ahead': {'colors': 'U',
                       'keywords': 'Spree',
                       'layout': 'normal',
                       'mana_cost': '{U}',
                       'power': '',
                       'text': 'Spree (Choose one or more additional costs.)\n'
                               '+ {1}{U} — Counter target spell.\n'
                               "+ {3} — Create a token that's a copy of target artifact or creature you "
                               'control.\n'
                               '+ {2} — Draw two cards, then discard a card.',
                       'type_line': 'Instant'},
 'Throne of Eldraine': {'colors': '',
                        'keywords': '',
                        'layout': 'normal',
                        'mana_cost': '{5}',
                        'power': '',
                        'text': 'As Throne of Eldraine enters, choose a color.\n'
                                '{T}: Add four mana of the chosen color. Spend this mana only to cast '
                                'monocolored spells of that color.\n'
                                '{3}, {T}: Draw two cards. Spend only mana of the chosen color to activate '
                                'this ability.',
                        'type_line': 'Legendary Artifact'},
 'Tinder Wall': {'colors': 'G',
                 'keywords': 'Defender',
                 'layout': 'normal',
                 'mana_cost': '{G}',
                 'power': '0',
                 'text': "Defender (This creature can't attack.)\n"
                         'Sacrifice this creature: Add {R}{R}.\n'
                         "{R}, Sacrifice this creature: It deals 2 damage to target creature it's blocking.",
                 'type_line': 'Creature — Plant Wall'},
 'Treasonous Ogre': {'colors': 'R',
                     'keywords': 'Dethrone',
                     'layout': 'normal',
                     'mana_cost': '{3}{R}',
                     'power': '2',
                     'text': 'Dethrone (Whenever this creature attacks the player with the most life or tied '
                             'for most life, put a +1/+1 counter on it.)\n'
                             'Pay 3 life: Add {R}.',
                     'type_line': 'Creature — Ogre Shaman'},
 'Treasure Cruise': {'colors': 'U',
                     'keywords': 'Delve',
                     'layout': 'normal',
                     'mana_cost': '{7}{U}',
                     'power': '',
                     'text': 'Delve (Each card you exile from your graveyard while casting this spell pays '
                             'for {1}.)\n'
                             'Draw three cards.',
                     'type_line': 'Sorcery'},
 'Uncharted Haven': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '',
                     'power': '',
                     'text': 'This land enters tapped. As it enters, choose a color.\n'
                             '{T}: Add one mana of the chosen color.',
                     'type_line': 'Land'},
 'Urborg, Tomb of Yawgmoth': {'colors': '',
                              'keywords': '',
                              'layout': 'normal',
                              'mana_cost': '',
                              'power': '',
                              'text': 'Each land is a Swamp in addition to its other land types.',
                              'type_line': 'Legendary Land'},
 "Uro, Titan of Nature's Wrath": {'colors': 'G,U',
                                  'keywords': 'Escape',
                                  'layout': 'normal',
                                  'mana_cost': '{1}{G}{U}',
                                  'power': '6',
                                  'text': 'When Uro enters, sacrifice it unless it escaped.\n'
                                          'Whenever Uro enters or attacks, you gain 3 life and draw a card, '
                                          'then you may put a land card from your hand onto the '
                                          'battlefield.\n'
                                          'Escape—{G}{G}{U}{U}, Exile five other cards from your graveyard. '
                                          '(You may cast this card from your graveyard for its escape cost.)',
                                  'type_line': 'Legendary Creature — Elder Giant'},
 "Urza's Mine": {'colors': '',
                 'keywords': '',
                 'layout': 'normal',
                 'mana_cost': '',
                 'power': '',
                 'text': "{T}: Add {C}. If you control an Urza's Power-Plant and an Urza's Tower, add {C}{C} "
                         'instead.',
                 'type_line': "Land — Urza's Mine"},
 "Urza's Power Plant": {'colors': '',
                        'keywords': '',
                        'layout': 'normal',
                        'mana_cost': '',
                        'power': '',
                        'text': "{T}: Add {C}. If you control an Urza's Mine and an Urza's Tower, add {C}{C} "
                                'instead.',
                        'type_line': "Land — Urza's Power-Plant"},
 "Urza's Tower": {'colors': '',
                  'keywords': '',
                  'layout': 'normal',
                  'mana_cost': '',
                  'power': '',
                  'text': "{T}: Add {C}. If you control an Urza's Mine and an Urza's Power-Plant, add "
                          '{C}{C}{C} instead.',
                  'type_line': "Land — Urza's Tower"},
 'Utopia Sprawl': {'colors': 'G',
                   'keywords': 'Enchant',
                   'layout': 'normal',
                   'mana_cost': '{G}',
                   'power': '',
                   'text': 'Enchant Forest\n'
                           'As this Aura enters, choose a color.\n'
                           'Whenever enchanted Forest is tapped for mana, its controller adds an additional '
                           'one mana of the chosen color.',
                   'type_line': 'Enchantment — Aura'},
 'Voldaren Estate': {'colors': '',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '',
                     'power': '',
                     'text': '{T}: Add {C}.\n'
                             '{T}, Pay 1 life: Add one mana of any color. Spend this mana only to cast a '
                             'Vampire spell.\n'
                             '{5}, {T}: Create a Blood token. This ability costs {1} less to activate for '
                             'each Vampire you control. (It\'s an artifact with "{1}, {T}, Discard a card, '
                             'Sacrifice this token: Draw a card.")',
                     'type_line': 'Land'},
 'Vorinclex, Voice of Hunger': {'colors': 'G',
                                'keywords': 'Trample',
                                'layout': 'normal',
                                'mana_cost': '{6}{G}{G}',
                                'power': '7',
                                'text': 'Trample\n'
                                        'Whenever you tap a land for mana, add one mana of any type that '
                                        'land produced.\n'
                                        "Whenever an opponent taps a land for mana, that land doesn't untap "
                                        "during its controller's next untap step.",
                                'type_line': 'Legendary Creature — Phyrexian Praetor'},
 'Whir of Invention': {'colors': 'U',
                       'keywords': 'Improvise',
                       'layout': 'normal',
                       'mana_cost': '{X}{U}{U}{U}',
                       'power': '',
                       'text': 'Improvise (Your artifacts can help cast this spell. Each artifact you tap '
                               "after you're done activating mana abilities pays for {1}.)\n"
                               'Search your library for an artifact card with mana value X or less, put it '
                               'onto the battlefield, then shuffle.',
                       'type_line': 'Instant'},
 'Wild Growth': {'colors': 'G',
                 'keywords': 'Enchant',
                 'layout': 'normal',
                 'mana_cost': '{G}',
                 'power': '',
                 'text': 'Enchant land\n'
                         'Whenever enchanted land is tapped for mana, its controller adds an additional {G}.',
                 'type_line': 'Enchantment — Aura'},
 "Wizard's Retort": {'colors': 'U',
                     'keywords': '',
                     'layout': 'normal',
                     'mana_cost': '{1}{U}{U}',
                     'power': '',
                     'text': 'This spell costs {1} less to cast if you control a Wizard.\n'
                             'Counter target spell.',
                     'type_line': 'Instant'},
 'Zendikar Resurgent': {'colors': 'G',
                        'keywords': '',
                        'layout': 'normal',
                        'mana_cost': '{5}{G}{G}',
                        'power': '',
                        'text': 'Whenever you tap a land for mana, add one mana of any type that land '
                                'produced. (The types of mana are white, blue, black, red, green, and '
                                'colorless.)\n'
                                'Whenever you cast a creature spell, draw a card.',
                        'type_line': 'Enchantment'}}
