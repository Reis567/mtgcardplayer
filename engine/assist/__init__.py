"""AUTOPAY: Assistente de Jogo.

Camada OPCIONAL de ajuda por cima da mesa manual. Cada modulo e ligado ou desligado por
jogador (fica no perfil, vale em qualquer aparelho) e nunca age sem o jogador confirmar.

Modulos:
    autopay     Auto-Pay, o assistente de pagamento de mana (implementado)
    abilities   assistente de habilidades (so declarado)
    triggers    assistente de gatilhos (so declarado)
    counters    assistente de marcadores (so declarado)

Para acrescentar um modulo: uma entrada em MODULES com available=True e o codigo dele num
arquivo deste pacote. A preferencia do jogador ja e guardada e enviada pela chave do modulo.

Arquivos do Auto-Pay (todos sem Django, menos table.py):
    costs.py    custo de mana, simbolo por simbolo, faces e avisos de custo
    sources.py  fontes de mana reconhecidas por padroes estritos do texto Oracle
    solver.py   busca da melhor combinacao de pagamento
    plan.py     monta a previa (custo final, plano, alternativas) a partir dos tres acima
    table.py    le a partida do banco e entrega os dados prontos para plan.py
"""

MODULES = (
    {
        'key': 'autopay',
        'name': 'Auto-Pay',
        'title': 'Assistente de pagamento',
        'description': 'Ao jogar uma carta, sugere quais fontes virar para pagar o custo de mana. '
                       'Nada acontece antes de você confirmar. Desligado, a carta vai direto para o campo; '
                       'o menu da carta continua com “Jogar (Auto-Pay)” para uma jogada só.',
        'available': True,
    },
    {
        'key': 'abilities',
        'name': 'Habilidades',
        'title': 'Assistente de habilidades',
        'description': 'Ajuda a pagar e registrar habilidades ativadas.',
        'available': False,
    },
    {
        'key': 'triggers',
        'name': 'Gatilhos',
        'title': 'Assistente de gatilhos',
        'description': 'Lembra os gatilhos das suas permanentes na hora certa.',
        'available': False,
    },
    {
        'key': 'counters',
        'name': 'Marcadores',
        'title': 'Assistente de marcadores',
        'description': 'Sugere os marcadores que uma carta pede ao entrar ou ao ser ativada.',
        'available': False,
    },
)

MODULE_KEYS = tuple(module['key'] for module in MODULES)
AVAILABLE_KEYS = tuple(module['key'] for module in MODULES if module['available'])


def clean_assist(raw):
    """O que vale da preferencia gravada: so modulos conhecidos, so verdadeiro ou falso."""
    raw = raw if isinstance(raw, dict) else {}
    return {key: raw.get(key) is True for key in MODULE_KEYS}


def is_enabled(raw, key):
    """Modulo ligado para este jogador? Modulo que ainda nao existe nunca esta ligado."""
    return key in AVAILABLE_KEYS and clean_assist(raw)[key]


def set_module(raw, key, value):
    """Devolve a preferencia com o modulo ligado ou desligado (None se o modulo nao pode ser ligado)."""
    if key not in AVAILABLE_KEYS:
        return None
    saved = {k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if k in MODULE_KEYS}
    saved[key] = bool(value)
    return saved


def public_modules():
    """Lista de modulos para a tela (o que existe e o que vem depois)."""
    return [dict(module) for module in MODULES]
