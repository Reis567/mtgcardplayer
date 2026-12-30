"""AUTOPAY: Assistente de Jogo.

Camada OPCIONAL de ajuda por cima da mesa manual. Cada modulo e ligado ou desligado por
jogador (fica no perfil, vale em qualquer aparelho) e nunca age sem o jogador confirmar.

Modulos:
    autopay     Auto-Pay, o assistente de pagamento de mana (implementado)
    abilities   assistente de habilidades ativadas (ASSISTENTES)
    triggers    lembretes de gatilhos (ASSISTENTES)
    counters    assistente de marcadores e proliferar (ASSISTENTES)

Para acrescentar um modulo: uma entrada em MODULES com available=True e o codigo dele num
arquivo deste pacote. A preferencia do jogador ja e guardada e enviada pela chave do modulo.

Arquivos do Auto-Pay (todos sem Django, menos table.py):
    costs.py    custo de mana, simbolo por simbolo, faces e avisos de custo
    sources.py  fontes de mana reconhecidas por padroes estritos do texto Oracle
    solver.py   busca da melhor combinacao de pagamento
    plan.py     monta a previa (custo final, plano, alternativas) a partir dos tres acima
    table.py    le a partida do banco e entrega os dados prontos para plan.py

Arquivos dos outros tres modulos (ASSISTENTES; todos sem Django, menos board.py):
    reader.py     linhas do texto Oracle, ja limpas (lembretes fora, nome da carta trocado por ~)
    effects.py    efeitos simples que a mesa sabe aplicar (comprar, vida, triturar, mana, marcador)
    abilities.py  habilidades ativadas: custo em partes, efeito, previa
    triggers.py   gatilhos e os acontecimentos da mesa que os disparam
    counters.py   marcadores que o texto determina e o que prolifera
    board.py      le a partida do banco: o que cada carta oferece e os lembretes de cada jogada
"""

MODULES = (
    {
        'key': 'autopay',
        'name': 'Auto-Pay',
        'title': 'Assistente de pagamento',
        'description': 'Ao jogar uma carta, sugere quais fontes virar para pagar o custo de mana. '
                       'Nada acontece antes de você confirmar. Já vem ligado; desligado, a carta vai direto para o campo; '
                       'o menu da carta continua com “Jogar (Auto-Pay)” para uma jogada só.',
        'available': True,
    },
    {
        'key': 'abilities',
        'name': 'Habilidades',
        'title': 'Assistente de habilidades',
        'description': 'O menu das suas cartas no campo lista as habilidades ativadas (custo: efeito, lealdade, '
                       'equipar). Você confere a prévia e confirma: a mesa paga o custo de uma vez e avisa o efeito. '
                       'Alvo e escolhas do efeito continuam com você.',
        'covers': 'Paga sozinho: mana (motor do Auto-Pay), virar ou desvirar, vida, sacrificar ou exilar a própria '
                  'carta, marcadores dela e lealdade. Pode aplicar: comprar, vida, triturar, mana para a reserva e '
                  'marcador na própria carta.',
        'limits': 'Não escolhe alvo nem resolve o efeito por você. Custo com outra carta (sacrificar uma criatura, '
                  'descartar) fica descrito e você marca que pagou. Habilidade de mana simples continua no clique.',
        'available': True,
    },
    {
        'key': 'triggers',
        'name': 'Gatilhos',
        'title': 'Assistente de gatilhos',
        'description': 'Lembra, só para você, os gatilhos das suas permanentes na hora em que disparam. '
                       'Nunca aplica nada sozinho: você marca Feito, Ignorar ou, em efeito simples, Aplicar. '
                       'Contra bots já vem ligado e vê também o dano de combate.',
        'covers': 'Começo de manutenção, compra, combate e etapa final; entrar no campo; magia conjurada; carta '
                  'comprada; ataque; morte e saída do campo; ganho de vida. Vale para jogadas de qualquer jogador.',
        'limits': 'Entre pessoas, não vê dano. Não vê alvo, bloqueio, virar ou desvirar, descarte nem magia conjurada que vai direto para o '
                  'cemitério. Condições do texto (“se você controla...”) não são conferidas: o lembrete avisa.',
        'available': True,
    },
    {
        'key': 'counters',
        'name': 'Marcadores',
        'title': 'Assistente de marcadores',
        'description': 'Sugere os marcadores que o texto da carta determina, com um clique para confirmar, '
                       'e ajuda a proliferar. Os marcadores à mão continuam como sempre.',
        'covers': 'Entra com N marcadores (e o X pago no Auto-Pay), lealdade inicial, capítulos de Saga, marcadores '
                  'de manutenção (Vanishing, Fading, manutenção cumulativa), subir de nível e proliferar.',
        'limits': 'Não soma efeitos de outras cartas (Doubling Season, Hardened Scales). Quantidade que depende da '
                  'mesa (“para cada...”) você digita. Os marcadores à mão continuam como sempre.',
        'available': True,
    },
)

MODULE_KEYS = tuple(module['key'] for module in MODULES)
AVAILABLE_KEYS = tuple(module['key'] for module in MODULES if module['available'])


# Contra a maquina a mesa resolve o efeito da carta de quem joga no que e do bot: estes vem ligados, e quem
# desligou por conta propria (False gravado) continua desligado. Entre pessoas nada muda.
WITH_BOTS = ('abilities', 'triggers')
# Este ja vem ligado em qualquer mesa: so desliga quem escolheu desligar
ALWAYS = ('autopay',)


def clean_assist(raw, with_bots=False):
    """O que vale da preferencia gravada: so modulos conhecidos, so verdadeiro ou falso."""
    raw = raw if isinstance(raw, dict) else {}
    return {key: raw.get(key) is True or (key in ALWAYS or bool(with_bots) and key in WITH_BOTS) and raw.get(key) is not False for key in MODULE_KEYS}


def is_enabled(raw, key, with_bots=False):
    """Modulo ligado para este jogador? Modulo que ainda nao existe nunca esta ligado."""
    return key in AVAILABLE_KEYS and clean_assist(raw, with_bots)[key]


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
