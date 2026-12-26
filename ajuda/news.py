"""PAGINAS: Ajuda > Novidades. O que mudou no app, em linguagem de jogador.

Como acrescentar a cada publicacao: ponha a linha em NEWS, no dia em que a mudanca subiu
(o dia mais novo fica em cima). Um dia que ja existe recebe so a linha nova.

    ('AAAA-MM-DD', 'Titulo do dia', (
        (NOVO | MELHOR | CORRIGIDO, 'Frase curta: o que da para fazer agora.', '/endereco/' ou ''),
    )),

So entra o que o jogador percebe. Vale escrever [[Rotulo]] e ((Tecla)), como no guia; os
enderecos sao conferidos por ajuda/tests_novidades.py.
"""
from datetime import date

NOVO, MELHOR, CORRIGIDO = 'Novo', 'Melhorou', 'Corrigido'

NEWS = (
    ('2026-12-26', 'Hideaway na mesa', (
        (NOVO, 'Hideaway: ao entrar em campo, a carta mostra só a você as do topo para esconder uma. No menu dela dá para ver e jogar a escondida, com a condição já conferida.', ''),
    )),
    ('2026-12-25', 'Draft com torneio, menu Ajuda e páginas novas', (
        (NOVO, 'Criar cartas: invente uma carta, ou mude o custo e o texto de uma que existe, e teste na mesa de treino.', '/treino/cartas/'),
        (NOVO, 'Em que turno isso sai: escolha até quatro cartas do deck, um combo por exemplo, e veja quando elas costumam se juntar, contando os tutores.', '/laboratorio/em-que-turno/'),
        (NOVO, 'Versões do deck: cada edição guarda a lista de antes. Volte a qualquer uma ou ponha a antiga e a nova para jogar.', '/decks/'),
        (NOVO, 'Laboratório: ponha o seu deck contra os Commander de loja e veja em que nível ele está.', '/laboratorio/novo/prova/'),
        (NOVO, 'Mesa de treino: jogue contra um boneco que não reage ou contra um bot, comece da situação que quiser e volte a qualquer turno.', '/treino/'),
        (NOVO, 'Draft de Commander: escolham as cartas e o comandante, montem 60 e joguem todos na mesma mesa, com 40 de vida.', '/draft/'),
        (NOVO, 'Draft para dois: três pilhas abertas na mesa. Leve uma inteira ou deixe crescer para o outro.', '/draft/'),
        (NOVO, 'Decks prontos: 179 Commander de loja com a lista oficial. Abra uma mesa com um deles, jogue contra bots ou copie para os seus decks.', '/decks/prontos/'),
        (NOVO, 'Na sala e na partida contra bots, a aba [[De loja]] traz os decks prontos: ninguém fica de fora por não ter deck.', '/lobby/'),
        (NOVO, 'Duelo com os decks dos Campeonatos Mundiais de 1997 a 2004: um contra um, 20 de vida, contra um bot ou um amigo.', '/torneios/campeoes/'),
        (NOVO, 'Surpresas opcionais no draft: troca de deck entre dois jogadores, pacote dourado, carta às cegas, presente de grego e revanche trocada.', '/draft/'),
        (MELHOR, 'Início mais simples: o que está em aberto, o que você quer jogar e o que está acontecendo agora. Encerrar e apagar ficam nos três pontos da partida.', '/lobby/'),
        (MELHOR, 'Criar um draft agora são quatro passos, e o resumo ao lado mostra o que está valendo.', '/draft/'),
        (NOVO, 'Draft por tema (lendas, voadores, artefatos, cemitério e mais nove), por cores e Caos, com uma coleção sorteada em cada pacote.', '/draft/'),
        (NOVO, 'Escolha de que época são as cartas do draft, quais raridades saem e se quer [[Só cartas fortes]].', '/draft/'),
        (NOVO, 'Escolha dupla, selado espelho, selado de 5 a 8 pacotes e torneio de todos contra todos.', '/draft/'),
        (NOVO, 'Filtros por raridade, tipo, supertipo, custo, tribo e habilidade enquanto você escolhe as cartas e monta o deck do draft.', '/draft/'),
        (MELHOR, 'Menu do topo mais curto: Mesas, Eventos, Decks, Cartas, Grupo e Ajuda.', ''),
        (NOVO, 'Draft: abram pacotes juntos, montem o deck na hora e joguem um torneio entre vocês. Lugar vazio pode virar bot.', '/draft/'),
        (NOVO, 'Drafts por coleção, por ano de lançamento, tribal, geral, só de comuns ou com as cartas dos decks do grupo.', '/ajuda/#draft'),
        (NOVO, 'Selado: cada um abre seis pacotes só seus e monta o deck. Bom para duas pessoas e para quem nunca fez draft.', '/draft/'),
        (NOVO, 'No draft dá para pausar, sair e voltar, chamar quem está demorando e pedir uma dica.', '/draft/'),
        (MELHOR, 'Sala do draft nova: mude lugares, nível dos bots, tempo e tamanho do confronto sem criar outro draft.', '/draft/'),
        (NOVO, 'Draft ou selado [[Só teste]]: não entra no histórico e some um dia depois. Draft só contra bots também dá para apagar.', '/draft/'),
        (NOVO, 'Na montagem do deck, marque as suas cores e veja só o que dá para jogar com elas. Também filtra por tipo e por nome.', '/draft/'),
        (NOVO, 'Montar ficou guiado: combinações de cores da sua pilha, terrenos automáticos, conferência do deck e [[Completar com as melhores]], que mantém as suas cartas.', '/draft/'),
        (NOVO, 'Meus decks de draft: guarde a lista, copie e jogue um amistoso contra um bot com ela.', '/draft/decks/'),
        (NOVO, 'De novo: abra outro draft igual e chame o mesmo grupo com um botão.', '/draft/'),
        (NOVO, 'Cartas em português: busque Raio e ache Lightning Bolt, em qualquer campo. Na mesa, toque em EN/PT para ler o texto traduzido. Nem toda carta saiu em português.', '/cards/'),
        (MELHOR, 'Os bots entendem muito mais cartas: veículos, equipamentos, monarca, exploração e mágicas com vários modos. E guardam a carta quando não há alvo bom.', ''),
        (MELHOR, 'Os bots não gastam mais mágica de bônus sem atacar e baixam o terreno da cor que falta.', ''),
        (NOVO, 'Cartas maiores na mesa quando sobra espaço. Clique no nome de um jogador para ver o campo dele em tamanho grande.', ''),
        (NOVO, 'A carta que o outro joga aparece na sua tela, com o alvo.', ''),
        (NOVO, 'Atacado por outra pessoa, você escolhe os bloqueios e confirma o resultado no painel.', ''),
        (NOVO, 'No fim da partida, jogue de novo com a turma em um toque.', ''),
        (NOVO, 'Remoção na carta do outro: solte a sua carta em cima do alvo. O dono recebe o pedido e aplica com um toque.', ''),
        (NOVO, 'Limpa-mesa: ao resolver, cada jogador recebe as próprias cartas já marcadas, ajusta e confirma.', ''),
        (CORRIGIDO, 'Destined Confrontation, Cataclysm e outras cartas em que cada um guarda algumas e sacrifica o resto agora limpam a mesa. O bot sacrifica as dele na hora.', ''),
        (NOVO, 'Rhystic Study, Smothering Tithe e parecidas perguntam se você paga. Se não pagar, o dono já compra ou ganha o Tesouro.', ''),
        (NOVO, 'Combinar uma noite: marque dia e hora, mande o link e cada um diz se vai e já deixa o deck. Na hora, um toque abre a sala.', '/noite/'),
        (NOVO, 'Na sala, uma frase conta em que os decks se afastam, e um botão acha um deck seu mais perto dos outros.', '/lobby/'),
        (NOVO, 'O Médico do deck ganhou exames com a conta aberta, partidas simuladas e trocas que dá para testar juntas antes de aplicar.', '/medico/'),
        (MELHOR, 'A Análise e o Médico agora contam as cartas do mesmo jeito e mostram por que cada carta entrou na conta.', ''),
        (NOVO, 'Construtor novo: ele pergunta o plano do deck, o nível da mesa e quanto gastar. Toque numa carta para ver por que ela entrou, trave as que gostou e refaça só uma parte.', '/decks/builder/'),
        (NOVO, 'Abra uma pasta inteira no construtor: as cartas dela entram primeiro.', '/pastas/'),
        (NOVO, 'Laboratório de decks completo: teste trocas, combinações, duplas, quantidade de terrenos e todos contra todos, e veja em segundos como o deck anda sozinho.', '/laboratorio/'),
        (NOVO, 'Na mesa, instantânea e feitiço ficam marcados como resolvendo. Quem jogou toca em [[Resolver]] e a carta vai para o lugar certo.', ''),
        (CORRIGIDO, 'O resumo do combate não prende mais as teclas nem cobre a sua mão quando a vez volta.', ''),
        (MELHOR, 'Draft: se a internet cair na hora da escolha, ela vai sozinha quando a rede voltar.', '/draft/'),
        (NOVO, 'Jogar agora, no início: um toque e você já está na mesa contra um bot.', '/lobby/'),
        (MELHOR, 'Errou a digitação? A busca pergunta o que você quis dizer.', '/cards/'),
        (NOVO, 'Minhas pastas: toque na pastinha de qualquer carta para guardar. Segure para escolher a pasta. Depois leve as cartas para um deck.', '/pastas/'),
        (NOVO, 'Rever depois: na mesa, marque a carta que não funcionou e reencontre na página do deck. Só você vê.', ''),
        (NOVO, 'Torneios: rodadas, confrontos e classificação ao vivo. No fim, ficam guardados as escolhas e o deck de cada um.', '/torneios/'),
        (NOVO, 'Guia do app: atalhos, gestos no celular, assistentes, partida contra a máquina e replay, com busca.', '/ajuda/'),
        (NOVO, 'Regras rápidas: o Commander em uma tela, 87 palavras-chave explicadas, cartas banidas e Game Changers.', '/ajuda/regras/'),
        (NOVO, 'Teste de mão: compre mãos iniciais de qualquer deck do grupo, faça mulligan e veja as chances de cada mão.', '/decks/teste-de-mao/'),
        (NOVO, 'Coleções: as cartas de cada coleção, da mais usada no Commander para a menos usada, e só as novas se você quiser.', '/cards/colecoes/'),
        (NOVO, 'Combos: os mais jogados do Commander, os que o seu deck já tem e os que ficam completos com mais uma carta.', '/combos/'),
        (NOVO, 'Médico do deck: examina a lista, lê as partidas que o deck já jogou e receita trocas, com o motivo de cada uma. Você troca uma a uma, com desfazer.', '/medico/'),
        (NOVO, 'Laboratório de decks: o seu deck joga dezenas de partidas sozinho contra os do grupo, com os bots no comando, e a página mostra o que dá para concluir.', '/laboratorio/'),
        (NOVO, 'Apagar partida, no início: some com uma partida em andamento sem guardar no histórico.', '/lobby/'),
        (MELHOR, 'Contra os bots, cada jogada aparece grande, com o alvo ao lado, e o turno deles termina com um resumo.', '/ajuda/#contra-a-maquina'),
        (MELHOR, '[[Montar para mim]] compara as duplas de cores e explica o deck que fez.', '/draft/'),
        (MELHOR, 'Histórico do draft: veja o pacote inteiro em cada escolha. E o torneio mostra a vida e o turno das outras mesas.', '/torneios/'),
        (CORRIGIDO, 'O painel de ataque só oferece quem pode atacar e guarda a sua escolha.', ''),
        (CORRIGIDO, 'Quando o bot ataca de novo, os bloqueios abrem mesmo com o resumo do combate anterior na tela.', ''),
        (CORRIGIDO, 'O comando do draft não troca mais de mãos sozinho, e quem saiu não segura mais o torneio.', ''),
        (CORRIGIDO, 'No celular, [[Mais...]] no painel da carta volta a abrir o menu.', ''),
    )),
    ('2026-12-24', 'Partida contra a máquina, assistentes e replay', (
        (NOVO, 'Partida contra a máquina, com quatro níveis de bot. Ela não conta para o histórico nem para os números.', '/lobby/'),
        (NOVO, 'Assistente de Jogo: Auto-Pay para pagar mana, habilidades, lembretes de gatilho e marcadores. Cada um liga e desliga nas configurações da mesa.', '/ajuda/#assistentes'),
        (NOVO, 'Replay: reveja a partida jogada a jogada, com a vida de cada um, linha do tempo e gráfico.', '/ajuda/#replay'),
        (NOVO, 'Partida de teste: jogue sem mexer no histórico. E o resumo de uma partida normal ganhou Tirar do histórico.', '/ajuda/#teste-e-historico'),
        (NOVO, 'Assistir: quem não está sentado acompanha a mesa, sem ver nada privado.', '/ajuda/#assistir'),
        (NOVO, 'Mulligan pela mesa: o primeiro é grátis com três ou mais jogadores, e você escolhe o que vai para o fundo.', ''),
        (NOVO, 'Aviso de sua vez, compra automática do turno e os botões Respondo e Sem resposta.', ''),
        (NOVO, 'Desfazer a última jogada. Vale mesmo se o servidor reiniciar no meio da partida.', '/ajuda/#desfazer'),
        (NOVO, 'Fichas pelo texto da carta e busca de fichas oficiais com imagem.', ''),
        (NOVO, 'Marcadores de jogador com nome: energia, experiência, radiação e outros.', ''),
        (NOVO, 'Dia e noite, anexar uma carta a outra e anotação na carta.', ''),
        (NOVO, 'Editar o deck sem importar de novo, escolher a arte de cada carta, sideboard e lista de talvez.', '/decks/'),
        (NOVO, 'Importar listas do Moxfield, Archidekt, Arena, MTGO e Liga Magic, com a lista do que não foi encontrado.', '/decks/'),
        (NOVO, 'Página do grupo: ranking, comandantes, cores e recordes da mesa.', '/grupo/'),
        (NOVO, 'Senha opcional no perfil, de 4 a 8 números, pedida uma vez por aparelho.', '/perfis/editar/'),
        (MELHOR, 'Mesa no celular: um jogador por vez, arrastar com o dedo, toque duplo e toque longo.', '/ajuda/#celular'),
        (MELHOR, 'A mão com muitas cartas vira um leque, sem carta fora da tela.', ''),
        (MELHOR, 'Construtor, cartas relacionadas e cartas parecidas usam o que se joga de verdade com cada comandante.', '/decks/builder/'),
        (MELHOR, 'Catálogo com uma linha por carta, as mais usadas primeiro, e um modo lista feito para ler.', '/cards/'),
        (MELHOR, 'Visual escuro em todas as telas e a marca New XMagé.', ''),
        (MELHOR, 'Aviso para a mesa aos 21 de dano de comandante ou 10 de veneno.', ''),
        (CORRIGIDO, 'Queda de conexão: a mesa reconecta sozinha e não repete a jogada.', ''),
        (CORRIGIDO, 'Quem desiste ou sai na própria vez não faz mais o turno pular um jogador.', ''),
        (CORRIGIDO, 'Carta sem imagem aparece com outra impressão ou em texto, no lugar de um buraco.', ''),
    )),
    ('2026-12-23', 'Perfis, resumo da partida e construtor', (
        (NOVO, 'Perfis com foto no lugar do apelido, com números, decks, adversários e histórico.', ''),
        (NOVO, 'Resumo da partida: jogadores, números e o registro completo.', ''),
        (NOVO, 'Encerrar uma partida pelo início ou pelo perfil.', '/lobby/'),
        (NOVO, 'Reações com carinha e voz na mesa.', ''),
        (NOVO, 'Dano de comandante, veneno, monarca, iniciativa e carta virada para baixo.', ''),
        (NOVO, 'Construtor de deck com três formas de montar.', '/decks/builder/'),
        (MELHOR, 'Busca de comandantes por estilo e por tribo.', '/cards/commanders/'),
        (MELHOR, 'Página da carta com as cartas que combinam com ela.', '/cards/'),
        (CORRIGIDO, 'A mão de cada um ficou privada de verdade: os outros só veem quantas cartas você tem.', ''),
        (CORRIGIDO, 'Queda de conexão na sala de espera não tira mais o jogador nem apaga a mesa.', ''),
    )),
)

ICONS = {NOVO: 'sparkle', MELHOR: 'trend-up', CORRIGIDO: 'check-circle'}


def build_news():
    return [{
        'date': date.fromisoformat(day), 'title': title,
        'rows': [{'kind': kind, 'icon': ICONS[kind], 'text': text, 'url': url} for kind, text, url in rows],
    } for day, title, rows in NEWS]
