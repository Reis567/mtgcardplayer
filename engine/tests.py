from django.test import SimpleTestCase

from .validators import copy_limit, is_basic_land, parse_decklist, read_decklist, validate_commander_deck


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


def lines(text):
    return [(line.quantity, line.name, line.section) for line in read_decklist(text).lines]


class ReadDecklistTests(SimpleTestCase):
    def test_formato_simples(self):
        self.assertEqual(lines('1 Sol Ring\n1x Arcane Signet\n30 Forest\nCommand Tower\n'), [
            (1, 'Sol Ring', 'main'), (1, 'Arcane Signet', 'main'), (30, 'Forest', 'main'), (1, 'Command Tower', 'main')])

    def test_moxfield_com_edicao_numero_e_foil(self):
        parsed = read_decklist('1 Sol Ring (CMM) 410 *F*\n1 Arcane Signet (ELD) 331\n1 Jeweled Lotus (CMR) 319 *E*\n1 Forest (MH3) 310p')
        ring, signet, lotus, forest = parsed.lines
        self.assertEqual((ring.name, ring.set_code, ring.number, ring.foil), ('Sol Ring', 'cmm', '410', True))
        self.assertEqual((signet.name, signet.set_code, signet.number, signet.foil), ('Arcane Signet', 'eld', '331', False))
        self.assertEqual((lotus.name, lotus.foil), ('Jeweled Lotus', True))
        self.assertEqual((forest.name, forest.set_code, forest.number), ('Forest', 'mh3', '310p'))

    def test_arena_com_secoes(self):
        text = ('About\nName Elfos da Ana\n\nCommander\n1 Ezuri, Renegade Leader (CMM) 281\n\n'
                'Deck\n1 Sol Ring (CMM) 410\n97 Forest (MH3) 310\n\nSideboard\n1 Naturalize\n\nCompanion\n1 Jegantha, the Wellspring\n')
        parsed = read_decklist(text)
        self.assertEqual(parsed.name, 'Elfos da Ana')
        self.assertEqual(lines(text), [
            (1, 'Ezuri, Renegade Leader', 'commander'), (1, 'Sol Ring', 'main'), (97, 'Forest', 'main'),
            (1, 'Naturalize', 'sideboard'), (1, 'Jegantha, the Wellspring', 'companion')])
        self.assertEqual(parsed.ignored, [])

    def test_titulos_com_dois_pontos_contagem_e_comentario(self):
        text = 'COMMANDER:\n1 Chefe\nDeck (98)\n1 Sol Ring\n// Sideboard\n1 Naturalize\n# Maybeboard\n1 Mana Crypt\nMainboard\n1 Forest'
        self.assertEqual(lines(text), [
            (1, 'Chefe', 'commander'), (1, 'Sol Ring', 'main'), (1, 'Naturalize', 'sideboard'),
            (1, 'Mana Crypt', 'maybeboard'), (1, 'Forest', 'main')])

    def test_archidekt_com_categorias(self):
        text = ('1x Sol Ring (c21) 263 [Ramp]\n'
                '1x Tymna the Weaver (c16) 48 *F* [Commander{top}] ^Have,#37d67a^\n'
                "1x Kodama's Reach (c21) 199 [Maybeboard{noDeck}{noPrice},Ramp]\n"
                '1x Naturalize (m19) 190 [Sideboard{noDeck}]\n')
        parsed = read_decklist(text)
        self.assertEqual(lines(text), [
            (1, 'Sol Ring', 'main'), (1, 'Tymna the Weaver', 'commander'),
            (1, "Kodama's Reach", 'maybeboard'), (1, 'Naturalize', 'sideboard')])
        self.assertEqual(parsed.lines[0].tags, ('Ramp',))
        self.assertEqual((parsed.lines[1].set_code, parsed.lines[1].foil), ('c16', True))

    def test_archidekt_com_titulos_de_categoria(self):
        text = 'Commander\n1x Chefe\n\nRamp\n1x Sol Ring\n1x Cultivate\n\nMaybeboard\n1x Mana Crypt\n\nLands\n30x Forest\n'
        parsed = read_decklist(text)
        self.assertEqual(lines(text), [
            (1, 'Chefe', 'commander'), (1, 'Sol Ring', 'main'), (1, 'Cultivate', 'main'),
            (1, 'Mana Crypt', 'maybeboard'), (30, 'Forest', 'main')])
        self.assertEqual(parsed.ignored, ['Ramp', 'Lands'])

    def test_liga_magic_e_mtgo(self):
        text = '1 Sol Ring [CMM]\n4 Forest [M10]\nSB: 1 Naturalize\n\nSIDEBOARD:\n1 Krosan Grip\n'
        parsed = read_decklist(text)
        self.assertEqual(lines(text), [
            (1, 'Sol Ring', 'main'), (4, 'Forest', 'main'), (1, 'Naturalize', 'sideboard'), (1, 'Krosan Grip', 'sideboard')])
        self.assertEqual([line.set_code for line in parsed.lines[:2]], ['cmm', 'm10'])

    def test_comandante_marcado_no_fim_da_linha(self):
        self.assertEqual(lines('1 Thrasios, Triton Hero # !Commander\n1 Sol Ring # ramp'), [
            (1, 'Thrasios, Triton Hero', 'commander'), (1, 'Sol Ring', 'main')])

    def test_duas_faces_e_nomes_com_acento(self):
        text = '1 Delver of Secrets // Insectile Aberration (MID) 47\n1 Fire /// Ice\n1 Lim-D\u00fbl\'s Vault\n1 Nazg\u00fbl (LTR) 100\n'
        self.assertEqual([name for _qty, name, _section in lines(text)], [
            'Delver of Secrets // Insectile Aberration', 'Fire /// Ice', "Lim-D\u00fbl's Vault", 'Nazg\u00fbl'])

    def test_parenteses_que_fazem_parte_do_nome(self):
        plain, with_set = read_decklist('1 Hazmat Suit (Used)\n1 Hazmat Suit (Used) (UST) 57').lines
        self.assertEqual((plain.name, plain.alt_name), ('Hazmat Suit', 'Hazmat Suit (Used)'))
        self.assertEqual((with_set.name, with_set.set_code, with_set.number), ('Hazmat Suit (Used)', 'ust', '57'))

    def test_o_que_nao_e_carta(self):
        parsed = read_decklist('\ufeff// lista da Ana\n# 2026\n\n0 Sol Ring\n1 Forest\n   \n1996 World Champion\n')
        self.assertEqual([(line.quantity, line.name, line.counted) for line in parsed.lines],
                         [(1, 'Forest', True), (1, '1996 World Champion', False)])
        self.assertEqual(parsed.ignored, ['0 Sol Ring'])

    def test_numero_da_linha_e_texto_original(self):
        line = read_decklist('Deck\n\n1x Sol Rng (cmm) 410 [Ramp]').lines[0]
        self.assertEqual((line.line, line.raw, line.name), (3, '1x Sol Rng (cmm) 410 [Ramp]', 'Sol Rng'))

    def test_parse_decklist_deixa_sideboard_de_fora(self):
        cards, ignored = parse_decklist('Commander\n1 Chefe\n\nDeck\n2 Forest\n\nSideboard\n1 Naturalize')
        self.assertEqual(cards, [(1, 'Chefe'), (2, 'Forest')])
        self.assertEqual(ignored, [])


class PrintCodeTests(SimpleTestCase):
    def test_codigo_da_arte_no_texto_exportado(self):
        line = read_decklist('1 Sol Ring (SLD) ^arte:1A2b3c4d^').lines[0]
        self.assertEqual((line.name, line.set_code, line.print_code), ('Sol Ring', 'sld', '1a2b3c4d'))
        line = read_decklist('2 Fire // Ice ^arte:deadbeef^').lines[0]
        self.assertEqual((line.quantity, line.name, line.set_code, line.print_code), (2, 'Fire // Ice', '', 'deadbeef'))

    def test_etiqueta_de_outro_site_nao_vira_codigo(self):
        line = read_decklist('1x Sol Ring (c21) 263 [Ramp] ^Have,#37d67a^').lines[0]
        self.assertEqual((line.name, line.set_code, line.number, line.print_code), ('Sol Ring', 'c21', '263', ''))
