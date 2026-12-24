"""Validador de decks Commander/EDH"""

import re
from typing import List, Dict, Tuple, Optional, Callable
from dataclasses import dataclass


BASIC_LANDS = {
    'Plains', 'Island', 'Swamp', 'Mountain', 'Forest',
    'Snow-Covered Plains', 'Snow-Covered Island',
    'Snow-Covered Swamp', 'Snow-Covered Mountain', 'Snow-Covered Forest',
    'Wastes'
}

# So valem quando a carta chega sem o texto de regras (a regra de verdade vem do texto: copy_limit)
RELENTLESS_CARDS = {
    'Relentless Rats',
    'Rat Colony',
    'Shadowborn Apostle',
    'Persistent Petitioners',
    "Dragon's Approach",
}

_BASIC_NAMES = {name.lower() for name in BASIC_LANDS}
_RELENTLESS_NAMES = {name.lower() for name in RELENTLESS_CARDS}
_NUMBER_WORDS = {
    'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
    'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'thirteen': 13, 'twenty': 20,
}
_ANY_NUMBER = re.compile(r'a deck can have any number of cards named')
_UP_TO = re.compile(r'a deck can have up to (\w+) cards named')


@dataclass
class ValidationError:
    code: str
    message: str
    card_name: Optional[str] = None


@dataclass
class ValidationResult:
    is_valid: bool
    errors: List[ValidationError]
    warnings: List[str]
    commander_name: Optional[str] = None
    partner_name: Optional[str] = None
    color_identity: str = ""
    card_count: int = 0


def parse_decklist(raw_text: str) -> Tuple[List[Tuple[int, str]], List[str]]:
    """
    Parseia texto do deck.
    Retorna: (lista de (quantidade, nome), linhas ignoradas)
    """
    cards = []
    ignored = []

    for line in raw_text.strip().split('\n'):
        line = line.strip()
        if not line or line.startswith('#') or line.startswith('//'):
            continue

        # Formatos suportados:
        # "1 Lightning Bolt"
        # "1x Lightning Bolt"
        # "Lightning Bolt"

        parts = line.split(' ', 1)
        if len(parts) == 1:
            cards.append((1, parts[0]))
        else:
            qty_str = parts[0].rstrip('x')
            try:
                qty = int(qty_str)
                cards.append((qty, parts[1].strip()))
            except ValueError:
                # Nao eh numero, assume nome completo
                cards.append((1, line))

    return cards, ignored


def _types(card: dict) -> str:
    """Linha de tipo da face da frente, em minusculas"""
    return (card.get('type_line') or '').split(' // ')[0].lower()


def _rules_text(card: dict) -> str:
    """Texto de regras em minusculas, sem o texto de lembrete entre parenteses"""
    return re.sub(r'\([^)]*\)', '', (card.get('oracle_text') or '').lower())


def is_basic_land(card: dict) -> bool:
    """Terreno basico pelo tipo (inclui os nevados e Wastes) ou, sem o tipo, pelo nome"""
    main = _types(card).partition('\u2014')[0].strip()
    if main:
        return 'basic' in main and 'land' in main
    return _front_name(card) in _BASIC_NAMES


def copy_limit(card: dict) -> Optional[int]:
    """
    Quantas copias da carta um deck pode ter. None = quantas quiser.
    Vem do texto da carta: "A deck can have any number of cards named ..." ou
    "A deck can have up to seven cards named ...". Sem nada disso, uma so.
    """
    if is_basic_land(card):
        return None
    text = (card.get('oracle_text') or '').lower()
    if _ANY_NUMBER.search(text):
        return None
    limited = _UP_TO.search(text)
    if limited:
        word = limited.group(1)
        return int(word) if word.isdigit() else _NUMBER_WORDS.get(word, 1)
    if not text and _front_name(card) in _RELENTLESS_NAMES:
        return None
    return 1


def card_key(card: dict) -> str:
    """Identifica a carta, seja qual for a impressao ou o jeito de escrever o nome"""
    oracle_id = card.get('oracle_id')
    return str(oracle_id) if oracle_id else _front_name(card)


def is_background(card: dict) -> bool:
    types = _types(card)
    return 'legendary' in types and 'background' in types.partition('\u2014')[2]


def is_the_doctor(card: dict) -> bool:
    """Time Lord Doctor lendario, sem outro tipo de criatura (regra 702.124m)"""
    types = _types(card)
    main, _, subtypes = types.partition('\u2014')
    return 'legendary' in main and 'creature' in main and sorted(subtypes.split()) == ['doctor', 'lord', 'time']


def is_valid_commander(card: dict) -> bool:
    """Verifica se carta pode ser comandante"""
    type_line = _types(card)
    oracle_text = (card.get('oracle_text') or '').lower()

    # Legendary Creature
    if 'legendary' in type_line and 'creature' in type_line:
        return True

    # Veiculo ou nave lendaria com poder e resistencia (regra de 2025)
    if 'legendary' in type_line and ('vehicle' in type_line or 'spacecraft' in type_line) \
            and card.get('power') not in (None, ''):
        return True

    # Planeswalker com "can be your commander"
    if 'can be your commander' in oracle_text:
        return True

    return False


def _front_name(card: dict) -> str:
    return (card.get('name') or '').split(' // ')[0].strip().lower()


def pairing(card: dict) -> dict:
    """
    Habilidades que deixam a carta dividir o comando com outra.
    Uma carta pode ter mais de uma (Amy Pond: Partner with + Doctor's companion).
    """
    text = _rules_text(card)
    groups = set()
    for match in re.finditer(r'(?m)^\s*partner\s*[\u2014\u2013-]\s*([^\n]+?)\s*$', text):
        groups.add(re.sub(r'\s+', ' ', match.group(1)))
    if re.search(r'(?m)^\s*friends forever\s*$', text):
        groups.add('friends forever')
    return {
        'partner': bool(re.search(r'(?m)^\s*partner\s*$', text)),
        'groups': groups,
        'with': {re.sub(r'\s+', ' ', m.group(1)).strip()
                 for m in re.finditer(r'(?m)^\s*partner with ([^\n]+?)\s*$', text)},
        'background': bool(re.search(r'(?m)^\s*choose a background\s*$', text)),
        'companion': bool(re.search(r"(?m)^\s*doctor['\u2019]s companion\s*$", text)),
        'is_background': is_background(card),
        'is_doctor': is_the_doctor(card),
    }


def can_pair(first: dict, second: dict) -> bool:
    """Diz se duas cartas podem comandar o mesmo deck"""
    a, b = pairing(first), pairing(second)
    if _front_name(first) == _front_name(second):
        return False
    if a['partner'] and b['partner']:
        return True
    if a['groups'] & b['groups']:
        return True
    if _front_name(second) in a['with'] and _front_name(first) in b['with']:
        return True
    if (a['background'] and b['is_background']) or (b['background'] and a['is_background']):
        return True
    if (a['companion'] and b['is_doctor']) or (b['companion'] and a['is_doctor']):
        return True
    return False


def pair_needs(card: dict) -> List[str]:
    """Com quem a carta pode dividir o comando, em frases curtas"""
    info = pairing(card)
    needs = []
    if info['partner']:
        needs.append('outro comandante com Partner')
    for group in sorted(info['groups']):
        needs.append('outro comandante com Partner\u2014%s' % group.capitalize())
    for name in sorted(info['with']):
        needs.append(name.title())
    if info['background']:
        needs.append('um Background')
    if info['companion']:
        needs.append('um Doctor (Time Lord Doctor)')
    if info['is_background']:
        needs.append('um comandante com Choose a Background')
    if info['is_doctor']:
        needs.append("uma carta com Doctor's companion")
    return needs


def pair_error(first: dict, second: dict) -> Optional[str]:
    """Explica por que as duas cartas nao podem comandar juntas (None se podem)"""
    if can_pair(first, second):
        return None
    parts = []
    for card in (first, second):
        name = (card.get('name') or '').split(' // ')[0]
        needs = pair_needs(card)
        if needs:
            parts.append('%s aceita como par %s.' % (name, ' ou '.join(needs)))
        else:
            parts.append('%s n\u00e3o tem habilidade de dupla (Partner, Background, Doctor\'s companion).' % name)
    return ' '.join(parts)


def has_partner(card: dict) -> bool:
    """Verifica se carta tem Partner (generico)"""
    return pairing(card)['partner']


def _identity(card: Optional[dict]) -> set:
    """Cores da identidade, venha ela como 'W,U' (carta) ou 'WU' (deck)"""
    return {c for c in ((card or {}).get('color_identity') or '').upper() if c in 'WUBRG'}


def calculate_color_identity(commander: dict, partner: Optional[dict] = None) -> str:
    """Calcula identidade de cor combinada"""
    colors = _identity(commander) | _identity(partner)
    return ''.join(c for c in 'WUBRG' if c in colors)


def legality_error(card: dict, name: str) -> Optional[ValidationError]:
    """Carta banida ou que nao vale no formato (commander_legal vem do Scryfall)"""
    status = card.get('commander_legal')
    if status == 'banned':
        return ValidationError('BANNED_CARD', f'"{name}" est\u00e1 banida no Commander.', name)
    if status == 'not_legal':
        return ValidationError('NOT_LEGAL_CARD', f'"{name}" n\u00e3o vale no Commander.', name)
    return None


COLOR_WORDS = {'W': 'branco', 'U': 'azul', 'B': 'preto', 'R': 'vermelho', 'G': 'verde'}


def color_words(colors) -> str:
    """'branco e azul' para {'W', 'U'}; 'incolor' para nada"""
    names = [COLOR_WORDS[c] for c in 'WUBRG' if c in colors]
    if not names:
        return 'incolor'
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' e ' + names[-1]


def validate_commander_deck(
    decklist: List[Tuple[int, str]],
    commander_name: str,
    card_lookup: Callable[[str], Optional[dict]],
    partner_name: Optional[str] = None
) -> ValidationResult:
    """
    Valida um deck Commander.

    Args:
        decklist: Lista de (quantidade, nome_carta)
        commander_name: Nome do comandante
        card_lookup: Funcao que recebe nome e retorna dict com dados da carta ou None
        partner_name: Nome do partner commander (opcional)

    Returns:
        ValidationResult com resultado da validacao
    """
    errors = []
    warnings = []

    # 1. Validar comandante
    commander = card_lookup(commander_name)
    if not commander:
        errors.append(ValidationError(
            'COMMANDER_NOT_FOUND',
            f'N\u00e3o encontrei o comandante "{commander_name}" no cat\u00e1logo.',
            commander_name
        ))
        return ValidationResult(False, errors, warnings)

    partner = card_lookup(partner_name) if partner_name else None
    paired = bool(partner) and can_pair(commander, partner)

    # Um Background so comanda ao lado de quem tem Choose a Background
    if not is_valid_commander(commander) and not (paired and is_background(commander)):
        errors.append(ValidationError(
            'INVALID_COMMANDER',
            f'"{commander_name}" n\u00e3o pode ser comandante: precisa ser uma criatura lend\u00e1ria '
            'ou dizer "can be your commander".',
            commander_name
        ))

    # 2. Validar partner se existir
    if partner_name:
        if not partner:
            errors.append(ValidationError(
                'PARTNER_NOT_FOUND',
                f'N\u00e3o encontrei o segundo comandante "{partner_name}" no cat\u00e1logo.',
                partner_name
            ))
        elif not paired:
            errors.append(ValidationError(
                'INVALID_PARTNER',
                'Esses dois n\u00e3o podem comandar juntos. ' + pair_error(commander, partner)
            ))
        elif not is_valid_commander(partner) and not is_background(partner):
            errors.append(ValidationError(
                'INVALID_PARTNER_COMMANDER',
                f'"{partner_name}" n\u00e3o pode ser comandante.',
                partner_name
            ))

    # Comandante banido ou fora do formato
    for card in (commander, partner):
        problem = legality_error(card, card.get('name') or '') if card else None
        if problem:
            errors.append(problem)

    # 3. Calcular identidade de cor
    color_identity = calculate_color_identity(commander, partner)
    color_identity_set = set(color_identity)
    commander_keys = {card_key(card) for card in (commander, partner) if card}

    # 4. Validar cada carta
    # chave da carta -> [nome para mostrar, copias, limite de copias]
    card_counts: Dict[str, list] = {}
    total_cards = 0
    cards_not_found = []

    for qty, name in decklist:
        card = card_lookup(name)
        if not card:
            cards_not_found.append(name)
            continue

        # Pular se for o comandante (comum incluir na lista)
        if card_key(card) in commander_keys:
            shown = card.get('name') or name
            warnings.append(f'"{shown}" \u00e9 comandante e tamb\u00e9m estava na lista principal: contei uma vez s\u00f3.')
            continue

        shown = card.get('name') or name
        total_cards += qty
        # A mesma carta pode vir escrita de dois jeitos ("forest" e "Forest") ou em duas impressoes
        entry = card_counts.setdefault(card_key(card) or name.lower(), [shown, 0, copy_limit(card)])
        entry[1] += qty
        if entry[1] > qty:
            continue    # ja conferida na primeira vez que apareceu

        problem = legality_error(card, shown)
        if problem:
            errors.append(problem)

        # Validar identidade de cor
        outside = _identity(card) - color_identity_set
        if outside:
            errors.append(ValidationError(
                'COLOR_IDENTITY_VIOLATION',
                f'"{shown}" tem {color_words(outside)}, fora da identidade de cor do comandante '
                f'({color_words(color_identity_set)}).',
                shown
            ))

    # Adicionar erros de cartas nao encontradas
    if cards_not_found:
        for name in cards_not_found[:5]:  # Limitar a 5
            errors.append(ValidationError(
                'CARD_NOT_FOUND',
                f'N\u00e3o encontrei a carta "{name}" no cat\u00e1logo.',
                name
            ))
        if len(cards_not_found) > 5:
            errors.append(ValidationError(
                'CARDS_NOT_FOUND',
                f'E mais {len(cards_not_found) - 5} cartas que n\u00e3o encontrei.'
            ))

    # 5. Adicionar comandante(s) na contagem
    total_cards += 1
    if partner:
        total_cards += 1

    # 6. Validar total de 100 cartas
    if total_cards != 100:
        gap = 100 - total_cards
        detail = (f'Falta{"m" if gap != 1 else ""} {gap}' if gap > 0 else f'Sobra{"m" if gap != -1 else ""} {-gap}')
        errors.append(ValidationError(
            'INVALID_CARD_COUNT',
            f'O deck tem {total_cards} carta{"s" if total_cards != 1 else ""} contando o comandante. '
            f'{detail} para fechar em 100.'
        ))

    # 7. Copia unica, menos terrenos basicos e cartas que dizem outra coisa no proprio texto
    for name, count, limit in card_counts.values():
        if limit is None or count <= limit:
            continue
        if limit == 1:
            message = (f'"{name}" aparece {count} vezes. No Commander s\u00f3 vale 1 c\u00f3pia de cada carta '
                       '(menos terrenos b\u00e1sicos).')
        else:
            message = f'"{name}" aparece {count} vezes. O texto da carta permite at\u00e9 {limit} c\u00f3pias.'
        errors.append(ValidationError('SINGLETON_VIOLATION', message, name))

    return ValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        commander_name=commander_name,
        partner_name=partner_name,
        color_identity=color_identity,
        card_count=total_cards
    )
