from django.test import SimpleTestCase

from .validators import copy_limit, is_basic_land, validate_commander_deck


def card(name, type_line='Creature', text='', identity='', **extra):
    return dict(name=name, type_line=type_line, oracle_text=text, color_identity=identity, **extra)


COMMANDER = card('Chefe Verde', 'Legendary Creature \u2014 Elf', identity='G')
CATALOG = [
    COMMANDER,
    card('Forest', 'Basic Land \u2014 Forest', identity='G'),
    card('Snow-Covered Forest', 'Basic Snow Land \u2014 Forest', identity='G'),
    card('Wastes', 'Basic Land'),
    card('Sol Ring', 'Artifact'),
    card('Llanowar Elves', 'Creature \u2014 Elf Druid', identity='G'),
    card('Lightning Bolt', 'Instant', identity='R'),
    card('Hare Apparent', 'Creature \u2014 Rabbit Noble',
         'When this creature enters, create a number of 1/1 white Rabbit creature tokens.\n'
         'A deck can have any number of cards named Hare Apparent.'),
    card('Seven Dwarves', 'Creature \u2014 Dwarf',
         'Seven Dwarves gets +1/+1 for each other creature named Seven Dwarves you control.\n'
         'A deck can have up to seven cards named Seven Dwarves.'),
    card('Nazg\u00fbl', 'Creature \u2014 Wraith Knight',
         'Deathtouch\nA deck can have up to nine cards named Nazg\u00fbl.'),
    card('Basic Impostor', 'Basic Creature \u2014 Shapeshifter'),
]
BY_NAME = {entry['name'].lower(): entry for entry in CATALOG}


def lookup(name):
    return BY_NAME.get(name.lower())


def check(cards, commander='Chefe Verde', partner=None):
    return validate_commander_deck(cards, commander, lookup, partner)


def codes(result):
    return [error.code for error in result.errors]


def filled(cards):
    """Completa com Forest ate fechar 99 cartas."""
    total = sum(quantity for quantity, _name in cards)
    return cards + [(99 - total, 'Forest')]


class CopyLimitTests(SimpleTestCase):
    def test_terrenos_basicos_pelo_tipo(self):
        for name in ('Forest', 'Snow-Covered Forest', 'Wastes'):
            self.assertTrue(is_basic_land(lookup(name)), name)
            self.assertIsNone(copy_limit(lookup(name)), name)
        # "Basic" sem ser terreno nao ganha a excecao
        self.assertFalse(is_basic_land(lookup('Basic Impostor')))
        self.assertEqual(copy_limit(lookup('Basic Impostor')), 1)

    def test_limite_vem_do_texto_da_carta(self):
        self.assertIsNone(copy_limit(lookup('Hare Apparent')))
        self.assertEqual(copy_limit(lookup('Seven Dwarves')), 7)
        self.assertEqual(copy_limit(lookup('Nazg\u00fbl')), 9)
        self.assertEqual(copy_limit(lookup('Sol Ring')), 1)

    def test_sem_texto_vale_a_lista_de_nomes(self):
        self.assertIsNone(copy_limit({'name': 'Relentless Rats'}))
        self.assertIsNone(copy_limit({'name': 'snow-covered island'}))
        self.assertEqual(copy_limit({'name': 'Sol Ring'}), 1)


class SingletonTests(SimpleTestCase):
    def test_deck_certo(self):
        result = check(filled([(1, 'Sol Ring'), (1, 'Llanowar Elves')]))
        self.assertTrue(result.is_valid, result.errors)
        self.assertEqual((result.card_count, result.color_identity), (100, 'G'))

    def test_terreno_basico_em_minusculas(self):
        result = check([(1, 'sol ring'), (30, 'forest'), (30, 'FOREST'), (38, 'snow-covered forest')])
        self.assertTrue(result.is_valid, result.errors)

    def test_mesma_carta_escrita_de_dois_jeitos_conta_junto(self):
        result = check(filled([(1, 'Sol Ring'), (1, 'sol ring')]))
        self.assertEqual(codes(result), ['SINGLETON_VIOLATION'])
        self.assertEqual(result.errors[0].card_name, 'Sol Ring')
        self.assertIn('aparece 2 vezes', result.errors[0].message)

    def test_cartas_sem_limite_e_com_limite_proprio(self):
        self.assertTrue(check(filled([(20, 'Hare Apparent'), (7, 'Seven Dwarves'), (9, 'Nazg\u00fbl')])).is_valid)
        result = check(filled([(8, 'Seven Dwarves'), (10, 'Nazg\u00fbl')]))
        self.assertEqual(codes(result), ['SINGLETON_VIOLATION', 'SINGLETON_VIOLATION'])
        self.assertIn('at\u00e9 7 c\u00f3pias', result.errors[0].message)
        self.assertIn('at\u00e9 9 c\u00f3pias', result.errors[1].message)

    def test_mesma_carta_em_duas_impressoes(self):
        first = card('Sol Ring', 'Artifact', oracle_id='abc')
        second = card('Sol Ring // Sol Ring', 'Artifact', oracle_id='abc')
        prints = {'sol ring': first, 'sol ring // sol ring': second, 'chefe verde': COMMANDER, 'forest': lookup('Forest')}
        result = validate_commander_deck(
            [(1, 'Sol Ring'), (1, 'Sol Ring // Sol Ring'), (97, 'Forest')], 'Chefe Verde', lambda name: prints.get(name.lower()))
        self.assertEqual(codes(result), ['SINGLETON_VIOLATION'])

    def test_comandante_repetido_na_lista_conta_uma_vez(self):
        result = check(filled([(1, 'chefe verde'), (1, 'Sol Ring')]) + [(1, 'Forest')])
        self.assertTrue(result.is_valid, result.errors)
        self.assertEqual(len(result.warnings), 1)

    def test_contagem_e_identidade_de_cor(self):
        result = check([(1, 'Lightning Bolt'), (90, 'Forest')])
        self.assertEqual(codes(result), ['COLOR_IDENTITY_VIOLATION', 'INVALID_CARD_COUNT'])
        self.assertIn('tem vermelho, fora da identidade de cor do comandante (verde)', result.errors[0].message)
        self.assertIn('O deck tem 92 cartas contando o comandante. Faltam 8', result.errors[1].message)
        over = check([(101, 'Forest')])
        self.assertIn('Sobram 2', over.errors[0].message)

    def test_carta_desconhecida(self):
        result = check(filled([(1, 'Carta Inventada')]))
        self.assertEqual(codes(result), ['CARD_NOT_FOUND', 'INVALID_CARD_COUNT'])


class LegalityTests(SimpleTestCase):
    def catalog(self, **status):
        cards = {key: dict(value) for key, value in BY_NAME.items()}
        for name, value in status.items():
            cards[name.replace('_', ' ')]['commander_legal'] = value
        return lambda name: cards.get(name.lower())

    def test_carta_banida_e_carta_fora_do_formato(self):
        lookup_ = self.catalog(sol_ring='banned', llanowar_elves='not_legal', forest='legal')
        result = validate_commander_deck(filled([(1, 'Sol Ring'), (1, 'Llanowar Elves')]), 'Chefe Verde', lookup_)
        self.assertFalse(result.is_valid)
        self.assertEqual(codes(result), ['BANNED_CARD', 'NOT_LEGAL_CARD'])
        self.assertEqual(result.errors[0].message, '"Sol Ring" est\u00e1 banida no Commander.')
        self.assertEqual(result.errors[1].card_name, 'Llanowar Elves')

    def test_comandante_banido(self):
        result = validate_commander_deck(filled([]), 'Chefe Verde', self.catalog(chefe_verde='banned'))
        self.assertEqual(codes(result), ['BANNED_CARD'])
        self.assertIn('Chefe Verde', result.errors[0].message)

    def test_sem_informacao_de_legalidade_nao_acusa(self):
        self.assertTrue(validate_commander_deck(filled([(1, 'Sol Ring')]), 'Chefe Verde', self.catalog(sol_ring='')).is_valid)
