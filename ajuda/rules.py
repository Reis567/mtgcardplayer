"""PAGINAS: o conteudo de Ajuda > Regras rapidas (/ajuda/regras/).

De onde vem cada coisa:

    regras e palavras-chave   Magic Comprehensive Rules de 6 de novembro de 2026 (o numero da
                              regra esta em cada linha, para conferir). Texto proprio, resumido.
    nomes em portugues        os impressos nas cartas brasileiras; '' quando nao ha carta
                              impressa em portugues com a palavra.
    faixas (brackets)         pagina do formato em magic.wizards.com, lida em 25/12/2026.
    exemplos, banidas e       o catalogo de cartas do proprio app (Scryfall, na ultima importacao):
    Game Changers             nada de lista escrita a mao aqui.
"""
import re
import threading
import time

from django.urls import reverse

from cards import printings
from cards.models import Card

from .guide import block, bullets, terms

RULES_DATE = '6 de novembro de 2026'

# (grupo, [(palavra como vem no catalogo, nome em portugues, regra, explicacao)])
KEYWORDS = (
    ('Combate', (
        ('Flying', 'Voar', '702.9', 'Só pode ser bloqueada por criaturas com voar ou alcance.'),
        ('Reach', 'Alcance', '702.17', 'Pode bloquear criaturas com voar.'),
        ('Menace', 'Ameaçar', '702.111', 'Só pode ser bloqueada por duas ou mais criaturas.'),
        ('Trample', 'Atropelar', '702.19', 'Depois de dar dano letal a todas as criaturas que a bloqueiam, o que sobrar pode ir para o jogador (ou planeswalker, ou batalha) atacado.'),
        ('First strike', 'Iniciativa', '702.7', 'Causa o dano de combate antes das criaturas sem iniciativa nem golpe duplo.'),
        ('Double strike', 'Golpe duplo', '702.4', 'Causa dano de combate duas vezes: junto com a iniciativa e de novo no dano normal.'),
        ('Deathtouch', 'Toque mortífero', '702.2', 'Qualquer dano que ela cause a uma criatura basta para destruí-la.'),
        ('Lifelink', 'Vínculo com a vida', '702.15', 'Você ganha vida igual ao dano que ela causa. Vale para qualquer dano, não só o de combate.'),
        ('Vigilance', 'Vigilância', '702.20', 'Atacar não faz ela virar.'),
        ('Haste', 'Ímpeto', '702.10', 'Pode atacar e usar habilidades com o símbolo de virar no turno em que chega ao seu controle.'),
        ('Defender', 'Defensor', '702.3', 'Não pode atacar.'),
        ('Exalted', 'Exaltado', '702.83', 'Quando uma criatura sua ataca sozinha, ela recebe +1/+1 até o final do turno. Cada exaltado na sua mesa soma.'),
        ('Battle cry', 'Grito de guerra', '702.91', 'Quando ela ataca, cada outra criatura atacante recebe +1/+0 até o final do turno.'),
        ('Melee', 'Embate', '702.121', 'Quando ela ataca, recebe +1/+1 até o final do turno para cada oponente que você atacou com criaturas neste combate.'),
        ('Myriad', 'Miríade', '702.116', 'Quando ela ataca, você pode criar, para cada outro oponente, uma cópia dela já virada e atacando esse oponente. As cópias são exiladas no fim do combate.'),
        ('Annihilator', 'Aniquilador', '702.86', 'Quando ela ataca, o jogador defensor sacrifica aquele número de permanentes.'),
        ('Prowess', 'Destreza', '702.108', 'Cada vez que você conjura uma mágica que não é de criatura, ela recebe +1/+1 até o final do turno.'),
        ('Ninjutsu', 'Ninjutsu', '702.49', 'Pague o custo e devolva para a mão um atacante seu que não foi bloqueado: esta carta entra da sua mão virada e atacando o mesmo alvo.'),
        ('Landwalk', 'Travessia', '702.14', 'Não pode ser bloqueada enquanto o jogador defensor controlar um terreno do tipo citado.'),
        ('Fear', 'Amedrontar', '702.36', 'Só pode ser bloqueada por criaturas pretas ou artefato.'),
        ('Shadow', 'Sombra', '702.28', 'Só pode bloquear e ser bloqueada por criaturas com sombra.'),
    )),
    ('Proteção', (
        ('Hexproof', 'Resistência a magia', '702.11', 'Não pode ser alvo de mágicas nem de habilidades dos oponentes. Efeito que não usa alvo continua valendo.'),
        ('Shroud', 'Manto', '702.18', 'Não pode ser alvo de nada, nem das suas próprias mágicas e habilidades.'),
        ('Ward', 'Salvaguarda', '702.21', 'Quando vira alvo de um oponente, a mágica ou habilidade é anulada, a menos que ele pague o custo indicado.'),
        ('Indestructible', 'Indestrutível', '702.12', 'Não é destruída por dano nem por efeitos que dizem “destrua”. Ainda pode ser exilada, sacrificada, devolvida para a mão ou morrer com resistência 0.'),
        ('Protection', 'Proteção contra', '702.16', 'Em relação à qualidade citada (uma cor, por exemplo): o dano dela é prevenido, e não pode ser encantada, equipada, bloqueada nem ser alvo.'),
        ('Umbra armor', 'Armadura de totem', '702.89', 'Se a permanente encantada seria destruída, em vez disso o dano dela é removido e a Aura é destruída.'),
        ('Regenerate', 'Regenerar', '701.19', 'Na próxima vez que seria destruída neste turno, em vez disso ela é virada, perde o dano marcado e sai do combate.'),
        ('Phasing', '', '702.26', 'Sai de fase e volta no começo do turno do controlador. Fora de fase, é tratada como se não existisse.'),
    )),
    ('Conjurar e pagar', (
        ('Flash', 'Lampejo', '702.8', 'Pode ser conjurada sempre que você poderia conjurar uma mágica instantânea.'),
        ('Kicker', 'Reforçar', '702.33', 'Um custo adicional opcional, pago ao conjurar. Quem paga ganha o efeito extra.'),
        ('Overload', 'Sobrecarga', '702.96', 'Pague este custo no lugar do normal e troque “alvo” por “cada” no texto. Sem alvo, resistência a magia não protege.'),
        ('Cascade', 'Cascata', '702.85', 'Ao conjurar, exile do topo até sair uma carta que não é terreno e tem valor de mana menor. Você pode conjurá-la de graça; o resto vai para o fundo.'),
        ('Discover', 'Descobrir', '701.57', 'Exile do topo até sair uma carta que não é terreno com valor de mana até o número. Conjure de graça ou ponha na mão; o resto vai para o fundo.'),
        ('Convoke', 'Convocar', '702.51', 'Suas criaturas ajudam a pagar: cada uma que você vira vale {1} ou um mana de uma cor dela.'),
        ('Improvise', 'Improvisar', '702.126', 'Seus artefatos ajudam a pagar: cada um que você vira vale {1}.'),
        ('Delve', 'Esquadrinhar', '702.66', 'Cada carta que você exila do seu cemitério paga {1}.'),
        ('Affinity', 'Afinidade', '702.41', 'Custa {1} a menos para cada permanente do tipo citado que você controla.'),
        ('Storm', 'Rajada', '702.40', 'Ao conjurar, copie a mágica uma vez para cada mágica conjurada antes dela neste turno, por qualquer jogador.'),
        ('Rebound', 'Rebote', '702.88', 'Conjurada da mão, ela é exilada ao resolver, e você pode conjurá-la de graça na sua próxima manutenção.'),
        ('Buyback', 'Recuperar', '702.27', 'Custo adicional opcional: pago, a mágica volta para a sua mão ao resolver.'),
        ('Split second', 'Fração de segundo', '702.61', 'Enquanto ela está na pilha, ninguém conjura mágicas nem ativa habilidades, menos as de mana.'),
        ('Suspend', 'Suspender', '702.62', 'Pague o custo e exile a carta com marcadores de tempo. Um sai a cada manutenção sua; sem o último, você a conjura de graça.'),
        ('Foretell', 'Profetizar', '702.143', 'No seu turno, pague {2} e exile a carta da mão virada para baixo. A partir do turno seguinte, conjure pelo custo de profetizar.'),
        ('Plot', 'Tramar', '702.170', 'Na sua fase principal, pague o custo e exile a carta da mão. Num turno seu mais adiante, conjure de graça, como um feitiço.'),
        ('Evoke', 'Evocar', '702.74', 'Custo alternativo: a criatura entra e é sacrificada, mas o efeito de entrada acontece.'),
        ('Morph', 'Metamorfose', '702.37', 'Pode ser conjurada virada para baixo por {3}, como uma 2/2 sem texto. Pague o custo de metamorfose para virá-la para cima.'),
        ('Warp', '', '702.185', 'Conjure da mão por este custo: no fim do turno a permanente é exilada, e você pode conjurá-la do exílio num turno seguinte.'),
    )),
    ('Do cemitério', (
        ('Flashback', 'Recapitular', '702.34', 'Pode ser conjurada do cemitério pelo custo indicado. Depois é exilada.'),
        ('Escape', 'Escapatória', '702.138', 'Pode ser conjurada do cemitério pelo custo indicado, que inclui exilar outras cartas de lá.'),
        ('Unearth', 'Desenterrar', '702.84', 'Pague para devolvê-la do cemitério ao campo com ímpeto. No fim do turno, ou se sair do campo, é exilada.'),
        ('Encore', 'Bis', '702.141', 'Pague e exile a carta do cemitério: crie, para cada oponente, uma cópia que o ataca neste turno. As cópias são sacrificadas no fim do turno.'),
        ('Dredge', 'Escavação', '702.52', 'No lugar de comprar uma carta, você pode triturar aquele número e devolver esta do cemitério para a mão.'),
        ('Retrace', 'Retraçar', '702.81', 'Pode ser conjurada do cemitério descartando também uma carta de terreno.'),
        ('Undying', 'Imortal', '702.93', 'Quando morre sem marcador +1/+1, volta ao campo com um marcador +1/+1.'),
        ('Persist', 'Persistir', '702.79', 'Quando morre sem marcador -1/-1, volta ao campo com um marcador -1/-1.'),
        ('Madness', 'Loucura', '702.35', 'Quando você a descarta, pode conjurá-la na hora pelo custo indicado.'),
    )),
    ('O que a carta manda fazer', (
        ('Scry', 'Vidência', '701.22', 'Olhe aquele número de cartas do topo. Ponha quantas quiser no fundo e o resto de volta no topo, na ordem que quiser.'),
        ('Surveil', 'Vigiar', '701.25', 'Como a vidência, mas as que você não quer vão para o cemitério.'),
        ('Mill', 'Triturar', '701.17', 'Ponha aquele número de cartas do topo da biblioteca no cemitério.'),
        ('Fight', 'Lutar', '701.14', 'As duas criaturas causam dano uma à outra igual ao próprio poder. Não é dano de combate.'),
        ('Goad', 'Atiçar', '701.15', 'Até o seu próximo turno, a criatura ataca em todo combate se puder, e ataca outro jogador que não você se puder.'),
        ('Proliferate', 'Proliferar', '701.34', 'Escolha permanentes e jogadores que já têm marcador: cada um recebe mais um de cada tipo que já tem.'),
        ('Investigate', 'Investigar', '701.16', 'Crie uma Pista: artefato com “{2}, sacrifique: compre uma carta”.'),
        ('Treasure', 'Tesouro', '111.10a', 'Artefato com “{T}, sacrifique: adicione um mana de qualquer cor”.'),
        ('Food', 'Comida', '111.10b', 'Artefato com “{2}, {T}, sacrifique: você ganha 3 pontos de vida”.'),
        ('Explore', 'Explorar', '701.44', 'Revele o topo. Terreno vai para a mão; senão, a criatura ganha um marcador +1/+1 e você decide se a carta fica no topo ou vai para o cemitério.'),
        ('Connive', 'Acobertar', '701.50', 'Compre uma carta e descarte uma. Se descartou uma que não é terreno, a criatura ganha um marcador +1/+1.'),
        ('Amass', 'Arregimentar', '701.47', 'Ponha aquele número de marcadores +1/+1 num Exército seu; se não tiver um, crie antes uma ficha 0/0.'),
        ('Populate', 'Povoar', '701.36', 'Crie uma cópia de uma ficha de criatura que você controla.'),
        ('Manifest', 'Manifestar', '701.40', 'Ponha a carta no campo virada para baixo, como uma 2/2. Se for criatura, pague o custo de mana dela para virá-la para cima.'),
        ('Venture into the dungeon', 'Aventurar-se na masmorra', '701.49', 'Entre na primeira sala de uma masmorra ou avance para a próxima. Cada sala tem um efeito.'),
    )),
    ('Nas permanentes', (
        ('Equip', 'Equipar', '702.6', 'Pague para anexar o Equipamento a uma criatura sua. Só na sua fase principal, com a pilha vazia.'),
        ('Enchant', 'Encantar', '702.5', 'Diz em que a Aura pode ser anexada.'),
        ('Crew', 'Tripular', '702.122', 'Vire criaturas suas com poder total igual ou maior que o número: o Veículo vira criatura até o final do turno.'),
        ('Cycling', 'Reciclar', '702.29', 'Pague o custo e descarte a carta da mão: compre uma carta.'),
        ('Landfall', 'Aterragem', '207.2c', 'O efeito acontece sempre que um terreno entra no campo sob o seu controle.'),
        ('Extort', 'Extorquir', '702.101', 'Cada vez que você conjura uma mágica, pode pagar {W/B}: cada oponente perde 1 de vida e você ganha o total perdido.'),
        ('Toxic', 'Tóxico', '702.164', 'Dano de combate a um jogador dá também aquele número de marcadores de veneno.'),
        ('Infect', 'Infectar', '702.90', 'O dano em criaturas vira marcadores -1/-1; em jogadores vira veneno, no lugar da perda de vida.'),
        ('Changeling', 'Morfoloide', '702.73', 'É de todos os tipos de criatura, em qualquer zona.'),
        ('Devoid', 'Desprovido', '702.114', 'A carta não tem cor. A identidade de cor continua contando os símbolos de mana dela.'),
        ('Bestow', 'Agraciar', '702.103', 'Pode ser conjurada como Aura por este custo. Se a criatura encantada sair, ela fica no campo como criatura.'),
        ('Cumulative upkeep', 'Manutenção cumulativa', '702.24', 'A cada manutenção sua, ponha um marcador de idade e pague o custo uma vez para cada um. Se não pagar, sacrifique.'),
        ('Echo', 'Eco', '702.30', 'Na sua primeira manutenção com ela, pague o custo de eco ou sacrifique.'),
        ('Adapt', 'Adaptar', '701.46', 'Se ela não tem marcador +1/+1, ponha aquele número deles.'),
        ('Monstrosity', 'Monstruosidade', '701.37', 'Se ainda não é monstruosa, recebe aquele número de marcadores +1/+1 e se torna monstruosa.'),
    )),
    ('Do Commander', (
        ('Partner', 'Parceiro', '702.124', 'Dois comandantes com parceiro podem liderar o mesmo deck. A identidade de cor é a soma das duas.'),
        ('Partner with', 'Parceiro de', '702.124', 'Só forma dupla com a carta citada. Quando uma entra, um jogador pode buscar a outra na própria biblioteca.'),
        ('Choose a background', 'Escolha um Antecedente', '702.124', 'O segundo comandante pode ser um encantamento do tipo Antecedente (Background).'),
        ('Eminence', 'Eminência', '207.2c', 'O efeito vale com o comandante no campo ou ainda na zona de comando.'),
    )),
)

COUNTERS = (
    ('+1/+1 e -1/-1', 'Mudam o poder e a resistência enquanto estão na criatura. Um de cada na mesma permanente se cancelam, aos pares (704.5q).'),
    ('Lealdade', 'A “vida” do planeswalker. Ativar uma habilidade dele muda o número; dano tira. Com 0, vai para o cemitério (704.5i).'),
    ('Veneno', 'Fica no jogador. Com 10 ou mais, ele perde (704.5c). Ganhar vida não tira veneno.'),
    ('Conhecimento', 'Conta os capítulos da Saga: um ao entrar e mais um a cada turno seu. Depois do último capítulo ela é sacrificada (704.5s).'),
    ('Atordoamento (stun)', 'Quando a permanente iria desvirar, em vez disso tire um destes marcadores (122.1d).'),
    ('Escudo (shield)', 'Se um efeito iria destruí-la, ou se ela iria sofrer dano, em vez disso tire um destes marcadores (122.1c).'),
    ('Finalidade (finality)', 'Se a permanente iria do campo para o cemitério, é exilada (122.1h).'),
    ('Palavra-chave', 'Marcador de voar, atropelar, iniciativa e outros: a criatura tem aquela habilidade enquanto o marcador estiver nela (122.1b).'),
    ('Carga, tempo, idade e outros', 'Só fazem o que a própria carta diz.'),
    ('Energia e experiência', 'Ficam no jogador e não somem no fim do turno. As cartas dizem como gastar ou contar.'),
)


def fixed_sections():
    return [
        {
            'id': 'commander', 'icon': 'crown', 'title': 'Commander em um minuto',
            'intro': 'As regras que mudam em relação ao Magic comum. O número entre parênteses é o da regra oficial.',
            'blocks': [
                block('Números para lembrar', terms(
                    ('40 de vida', 'É com quanto cada um começa (903.7).'),
                    ('21 de dano de comandante', 'Quem sofre 21 ou mais de dano de combate do mesmo comandante, somando a partida inteira, perde. '
                                                 'Cada comandante conta separado, e só vale dano de combate (903.10a).'),
                    ('10 de veneno', 'Quem tem 10 ou mais marcadores de veneno perde (704.5c).'),
                    ('+2 por vez', 'A taxa do comandante: cada conjuração anterior dele da zona de comando, nesta partida, soma {2} ao custo (903.8). '
                                     'Só conta conjurar da zona de comando; da mão, não.'),
                    ('100 cartas', 'Contando o comandante, ou os dois, numa dupla (903.5a).'),
                )),
                block('Comandante', bullets(
                    'Fica virado para cima na zona de comando desde o começo, e pode ser conjurado dali (903.6 e 903.8).',
                    'Foi para o cemitério ou para o exílio: ele chega lá (e “quando morrer” funciona), e então o dono pode levá-lo para a zona de comando (903.9a).',
                    'Iria para a mão ou para a biblioteca: o dono pode mandá-lo direto para a zona de comando (903.9b).',
                    'Pode ser comandante uma criatura lendária, um Veículo lendário, uma Espaçonave lendária com poder e resistência, ou uma carta que diga que pode (903.3).',
                )),
            ],
        },
        {
            'id': 'deck', 'icon': 'stack', 'title': 'Montar o deck',
            'intro': 'O que pode e o que não pode entrar nas 100 cartas.',
            'blocks': [
                block('Regras do deck', bullets(
                    'Uma cópia de cada carta, menos terrenos básicos e cartas que dizem que você pode ter mais (903.5b).',
                    'Toda carta tem de caber na identidade de cor do comandante (903.5c).',
                    'Não há sideboard (903.5f).',
                )),
                block('Identidade de cor', bullets(
                    'São as cores de todos os símbolos de mana da carta: no custo e no texto, e também na indicação de cor (903.4).',
                    'Símbolo híbrido conta as duas cores.',
                    'Texto de lembrete, entre parênteses, não conta (903.4c). O verso das cartas de duas faces conta (903.4d).',
                    'Terreno com tipo básico só entra se todas as cores de mana que ele gera estiverem na identidade (903.5d).',
                )),
            ],
        },
        {
            'id': 'comeco-e-fim', 'icon': 'hand', 'title': 'Mulligan e fim de jogo',
            'intro': 'Como a partida começa e como um jogador sai dela.',
            'blocks': [
                block('Mulligan', bullets(
                    'Cada um compra 7. Quem não gostou embaralha tudo de volta e compra 7 de novo, quantas vezes quiser (103.5).',
                    'Ao ficar com a mão, põe no fundo da biblioteca uma carta para cada mulligan que fez.',
                    'Com três ou mais jogadores, o primeiro mulligan é grátis: não conta para as cartas do fundo (103.5c).',
                )),
                block('Um jogador perde quando', bullets(
                    'Fica com 0 de vida ou menos (704.5a).',
                    'Tem de comprar uma carta e a biblioteca está vazia (704.5b). Ficar com a biblioteca vazia, sozinho, não perde.',
                    'Tem 10 ou mais marcadores de veneno (704.5c).',
                    'Sofreu 21 ou mais de dano de combate do mesmo comandante (903.10a).',
                    'Um efeito diz que ele perde, ou ele desiste (104.3).',
                )),
                block('Regra das lendárias', bullets(
                    'Se você controla duas permanentes lendárias com o mesmo nome, escolhe uma e a outra vai para o cemitério (704.5j). '
                    'Outro jogador pode ter a dele.',
                )),
            ],
        },
    ]


def counters_section():
    return {
        'id': 'marcadores', 'icon': 'circles-three', 'title': 'Marcadores',
        'intro': 'Os que mais aparecem e o que cada um faz pela regra.',
        'blocks': [block('Marcadores comuns', terms(*COUNTERS))],
    }


# ---------------------------------------------------------------- do catalogo

EXAMPLES = 3
SCAN = 9000              # cartas mais usadas olhadas atras de exemplo
KEEP_SECONDS = 6 * 60 * 60
_catalog = {}
_lock = threading.Lock()


def card_row(pk, name):
    return {'name': name, 'url': reverse('card_detail', args=[pk])}


def read_catalog():
    """Exemplos por palavra-chave (as cartas legais mais usadas que a tem), banidas e Game Changers."""
    wanted = {word.lower(): word for _, words in KEYWORDS for word, *_ in words}
    examples = {word: [] for word in wanted.values()}
    primary = printings.primaries().filter(digital=False)
    found = primary.filter(commander_legal='legal', edhrec_rank__isnull=False).exclude(keywords='')
    for pk, name, words in found.order_by(*printings.POPULAR).values_list('id', 'name', 'keywords')[:SCAN]:
        for word in {part.strip().lower() for part in words.split(',')}:
            rows = examples.get(wanted.get(word))
            if rows is not None and len(rows) < EXAMPLES and name not in [row['name'] for row in rows]:
                rows.append(card_row(pk, name))

    banned, conspiracies = [], 0
    for pk, name, type_line in primary.filter(commander_legal='banned').order_by('name').values_list('id', 'name', 'type_line'):
        if re.search(r'\bConspiracy\b', type_line):
            conspiracies += 1
        else:
            banned.append(card_row(pk, name))
    changers = [card_row(pk, name) for pk, name in
                primary.filter(game_changer=True).order_by('name').values_list('id', 'name')]
    return {'examples': examples, 'banned': banned, 'conspiracies': conspiracies, 'changers': changers}


def catalog():
    """O mesmo, guardado na memoria: a leitura leva segundos. Vale ate o total de cartas mudar ou por KEEP_SECONDS
    (uma importacao pode trocar banidas sem criar carta nenhuma)."""
    facts = printings.facts()
    key = (facts['prints'], facts['marked'])
    with _lock:
        if _catalog.get('key') == key and time.time() - _catalog['at'] < KEEP_SECONDS:
            return _catalog['data']
    data = read_catalog()
    with _lock:
        _catalog.update(key=key, at=time.time(), data=data)
    return data


def glossary_section(data):
    blocks = []
    for title, words in KEYWORDS:
        rows = [{'word': word, 'name': name, 'rule': rule, 'text': text, 'cards': data['examples'].get(word, [])}
                for word, name, rule, text in words]
        blocks.append(block(title, {'kind': 'words', 'rows': rows}))
    return {
        'id': 'palavras', 'icon': 'book-open', 'title': 'Palavras-chave',
        'intro': 'O nome em inglês, como está nas cartas do app, com o nome das cartas impressas em português e as cartas mais '
                 'usadas no Commander que têm a palavra.',
        'blocks': blocks,
    }


def list_sections(data):
    """Banidas e Game Changers: so existem na pagina quando o catalogo tem o dado."""
    sections = []
    if data['banned']:
        note = 'Lista do Scryfall, na última importação do catálogo. Além destas, '
        note += ('as %d cartas do tipo Conspiracy são banidas, e Lutri, the Spellchaser não pode ser companheiro.' % data['conspiracies'] if data['conspiracies']
                 else 'confira a página oficial antes de um torneio.')
        sections.append({
            'id': 'banidas', 'icon': 'prohibit', 'title': 'Cartas banidas',
            'intro': 'Não podem entrar num deck de Commander, nem como comandante. O app marca a carta banida na página dela e no deck.',
            'blocks': [block('%d cartas' % len(data['banned']), {'kind': 'cards', 'rows': data['banned']}, note=note)],
        })
    if data['changers']:
        sections.append({
            'id': 'game-changers', 'icon': 'star', 'title': 'Game Changers e faixas de força',
            'intro': 'Game Changers são cartas liberadas, mas que mudam o jogo sozinhas. As faixas (brackets) são opcionais: servem para a mesa '
                     'combinar a força dos decks antes de começar.',
            'blocks': [
                block('As cinco faixas', terms(
                    ('1 · Exhibition', 'Nenhum Game Changer.'),
                    ('2 · Battlecruiser', 'Nenhum Game Changer.'),
                    ('3 · Clash', 'Até 3 Game Changers, nenhum deles de mana rápido permanente.'),
                    ('4 · High-Power', 'Até 6 Game Changers, no máximo 3 deles de mana rápido permanente.'),
                    ('5 · Unlimited', 'Sem limite.'),
                ), note='Limites da página oficial do formato em 25/12/2026. Ela também fala de turnos extras, combos de duas cartas e destruição '
                        'de terrenos em massa. Sol Ring não é Game Changer.'),
                block('%d cartas' % len(data['changers']), {'kind': 'cards', 'rows': data['changers']},
                      note='Lista do Scryfall, na última importação do catálogo.'),
            ],
        })
    return sections


def build_rules():
    data = catalog()
    return [*fixed_sections(), glossary_section(data), counters_section(), *list_sections(data)]
