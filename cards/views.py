import re

from django.views.generic import ListView, DetailView
from django.views import View
from django.db.models import Case, Count, F, FloatField, IntegerField, Q, When
from django.db.models.functions import Cast, Lower
from django.http import Http404, JsonResponse
from django.shortcuts import render, get_object_or_404
from django.urls import reverse
from . import portugues, printings, sets, typo
from .models import Card


# So algarismos comuns, com sinal e casas opcionais: nada de 'inf', 'nan', '1e999' ou '²'
PLAIN_NUMBER = re.compile(r'[+-]?(?:[0-9]{1,12}(?:\.[0-9]{0,6})?|\.[0-9]{1,6})')


def clean_number(value, limit=1000000):
    """Numero vindo da URL, ou None se nao serve: texto, vazio ou um valor absurdo.
    Quem chama ignora o filtro em vez de devolver erro."""
    text = str(value).strip() if value is not None else ''
    if not PLAIN_NUMBER.fullmatch(text):
        return None
    number = float(text)
    if abs(number) > limit:
        return None
    return int(number) if number == int(number) else number


def number_text(value):
    """O numero limpo de volta para o campo do formulario ('' se era invalido)."""
    number = clean_number(value)
    return '' if number is None else str(number)


RARITIES = [key for key, _ in Card.RARITY_CHOICES]


def clean_commander_params(params):
    """Os parametros da busca de comandantes sem os numeros invalidos.

    O leitor de filtros de cards.commanders faz conta com eles ('inf' e '²' derrubavam
    a pagina); a limpeza fica aqui porque mexer naquele arquivo obriga a remontar o
    indice de comandantes no deploy.
    """
    params = params.copy()
    for name in ('cmc_min', 'cmc_max', 'pmin', 'pmax', 'tmin', 'tmax', 'power_min', 'power_max',
                 'tough_min', 'tough_max', 'price'):
        if name in params and clean_number(params.get(name), limit=100000) is None:
            del params[name]
    for name in ('mv', 'nc'):
        if name in params:
            params.setlist(name, [v for v in params.getlist(name) if v.isascii() and v.isdigit() and len(v) <= 3])
    return params


class ForgivingPagesMixin:
    """Numero de pagina invalido na URL nao e erro: lixo abre a primeira pagina e um
    numero alem do fim abre a ultima."""

    def paginate_queryset(self, queryset, page_size):
        paginator = self.get_paginator(
            queryset, page_size, orphans=self.get_paginate_orphans(),
            allow_empty_first_page=self.get_allow_empty())
        asked = str(self.kwargs.get(self.page_kwarg) or self.request.GET.get(self.page_kwarg) or 1).strip()
        if asked == 'last':
            number = paginator.num_pages
        elif asked.isascii() and asked.isdigit() and len(asked) <= 9:
            number = min(max(int(asked), 1), paginator.num_pages)
        elif asked.isascii() and asked.isdigit():
            number = paginator.num_pages
        else:
            number = 1
        page = paginator.page(number)
        return paginator, page, page.object_list, page.has_other_pages()


def numeric(field):
    """Poder e resistencia sao texto no banco ('10', '*', '1+*'): comparados assim, '9'
    fica acima de '10'. Aqui viram numero; '*' vale 0, como no Scryfall, e quem nao tem
    o campo (nao e criatura) fica de fora de qualquer comparacao."""
    return Cast(field, FloatField())


# Da mais comum para a mais rara, na escala do Scryfall (em ordem alfabetica, mitica
# vinha antes de rara)
RARITY_SCALE = Case(
    When(rarity='common', then=0), When(rarity='uncommon', then=1), When(rarity='rare', then=2),
    When(rarity='special', then=3), When(rarity='mythic', then=4), When(rarity='bonus', then=5),
    default=6, output_field=IntegerField(),
)

COLOR_CODES = 'WUBRG'


def color_filter(colors, mode, colorless=False):
    """Q do filtro de identidade de cor, ou None se nao ha cor valida.

    include (padrao): a carta tem todas as cores marcadas; exact: exatamente essas;
    at_most: nenhuma cor fora das marcadas (o que cabe num deck dessas cores).
    "Incolor" (C) soma as cartas sem identidade ao resultado; sozinho, mostra so elas.
    Tudo vira condicao no banco: nada de percorrer as cartas em Python.
    """
    chosen = [c for c in COLOR_CODES if c in colors]
    no_color = Q(color_identity='') | Q(color_identity__isnull=True)
    if not chosen:
        return no_color if colorless or 'C' in colors else None
    if mode == 'exact':
        match = Q(color_identity=','.join(sorted(chosen)))
    elif mode == 'at_most':
        match = Q()
        for other in COLOR_CODES:
            if other not in chosen:
                match &= ~Q(color_identity__contains=other)
        return match  # ja inclui as incolores
    else:
        match = Q()
        for color in chosen:
            match &= Q(color_identity__contains=color)
    if colorless or 'C' in colors:
        match |= no_color
    return match


class CardListView(ForgivingPagesMixin, ListView):
    """View simples de listagem de cards (legado)"""
    model = Card
    template_name = 'cards/card_list.html'
    context_object_name = 'cards'
    paginate_by = 50

    def get_queryset(self):
        # Uma impressao por carta, mais usadas primeiro (como o catalogo)
        queryset = Card.objects.all()

        search = self.request.GET.get('search', '').strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) |
                Q(oracle_text__icontains=search) |
                Q(type_line__icontains=search) |
                portugues.name_q(search) | portugues.text_q(search)
            )

        color = self.request.GET.get('color', '').strip().upper()
        if color:
            # A cor da carta sempre esta na identidade, e a identidade esta no indice:
            # conferi-la antes poupa ler a linha das cartas de outras cores
            queryset = queryset.filter(color_identity__icontains=color, colors__icontains=color)

        # Colecao e raridade valem por impressao (ver printings.card_list)
        set_code = self.request.GET.get('set', '').strip().lower()
        rarity = self.request.GET.get('rarity', '').strip().lower()

        self.facts = printings.facts()
        return printings.card_list(
            queryset.order_by(*([portugues.closeness(search)] if search else []), *printings.POPULAR), set_code=set_code,
            rarities=[rarity] if rarity in RARITIES else [],
            filtered=bool(search or color), known=self.facts,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['search'] = self.request.GET.get('search', '')
        context['color'] = self.request.GET.get('color', '')
        context['set'] = self.request.GET.get('set', '')
        context['rarity'] = self.request.GET.get('rarity', '')
        context['total_cards'] = self.facts['cards']
        portugues.dress(context['cards'])
        if not context['paginator'].count:
            context['maybe'] = typo.links(self.request, 'search')
        return context


class CardCatalogView(ForgivingPagesMixin, ListView):
    """Catalogo completo de cards com filtros avancados"""
    model = Card
    template_name = 'cards/card_catalog.html'
    context_object_name = 'cards'
    paginate_by = 48  # Multiplo de 6 para grid

    # Ordens do catalogo. A padrao e "mais usadas" (printings.POPULAR), que tambem
    # desempata as outras.
    ORDER_FIELDS = {
        'name': Lower('name'),
        'cmc': F('cmc'),
        'power': numeric('power'),
        'toughness': numeric('toughness'),
        'rarity': RARITY_SCALE,
        'set': F('set_code'),
    }
    DEFAULT_ORDER = 'popular'

    def get_order(self):
        order = self.request.GET.get('order', '')
        if order not in self.ORDER_FIELDS:
            order = self.DEFAULT_ORDER
        return order, 'desc' if self.request.GET.get('dir') == 'desc' else 'asc'

    def get_ordering(self):
        order, direction = self.get_order()
        if order == 'popular':
            rank = F('edhrec_rank')
            first = rank.desc(nulls_last=True) if direction == 'desc' else rank.asc(nulls_last=True)
            # Com busca, a carta que se chama assim vem antes das que so citam o termo
            search = self.request.GET.get('q', '').strip()
            return [*([portugues.closeness(search)] if search else []), first, 'name', 'id']
        field = self.ORDER_FIELDS[order]
        # Quem nao tem o campo (poder de uma magica) vai para o fim nas duas direcoes
        first = field.desc(nulls_last=True) if direction == 'desc' else field.asc(nulls_last=True)
        return [first, *printings.POPULAR]

    def get_queryset(self):
        # Uma impressao por carta (cards.printings). `queryset` leva so os filtros que
        # valem para a carta inteira; colecao e raridade vao a parte, la embaixo.
        queryset = Card.objects.all()
        filtered = False

        # Busca por nome/texto
        search = self.request.GET.get('q', '').strip()
        if search:
            filtered = True
            queryset = queryset.filter(
                Q(name__icontains=search) |
                Q(oracle_text__icontains=search) |
                portugues.name_q(search) | portugues.text_q(search)
            )

        # Filtro de cores - multiplas cores (include, exact, at_most)
        colors = self.request.GET.getlist('color')
        color_match = color_filter(
            colors, self.request.GET.get('color_mode', 'include'), bool(self.request.GET.get('colorless')))
        if color_match is not None:
            filtered = True
            queryset = queryset.filter(color_match)

        # Filtro de tipo
        card_type = self.request.GET.get('type', '').strip()
        if card_type:
            queryset = queryset.filter(type_line__icontains=card_type)

        # Filtro de subtipo
        subtype = self.request.GET.get('subtype', '').strip()
        if subtype:
            queryset = queryset.filter(type_line__icontains=subtype)

        # Filtro de CMC (custo de mana convertido)
        # Valor que nao e numero (ou e absurdo) e ignorado, em vez de derrubar a pagina
        cmc_min = clean_number(self.request.GET.get('cmc_min'))
        cmc_max = clean_number(self.request.GET.get('cmc_max'))
        if cmc_min is not None:
            queryset = queryset.filter(cmc__gte=cmc_min)
        if cmc_max is not None:
            queryset = queryset.filter(cmc__lte=cmc_max)

        # Filtro de poder e de resistencia (para criaturas), comparados como numero
        power_min = clean_number(self.request.GET.get('power_min'))
        power_max = clean_number(self.request.GET.get('power_max'))
        tough_min = clean_number(self.request.GET.get('tough_min'))
        tough_max = clean_number(self.request.GET.get('tough_max'))
        queryset = queryset.annotate(_power=numeric('power'), _toughness=numeric('toughness'))
        for value, lookup in ((power_min, '_power__gte'), (power_max, '_power__lte'),
                              (tough_min, '_toughness__gte'), (tough_max, '_toughness__lte')):
            if value is not None:
                queryset = queryset.filter(**{lookup: value})

        # Busca no texto do oracle (keywords)
        oracle_text = self.request.GET.get('oracle', '').strip()
        if oracle_text:
            queryset = queryset.filter(Q(oracle_text__icontains=oracle_text) | portugues.text_q(oracle_text))

        filtered = filtered or bool(card_type or subtype or oracle_text) or any(
            value is not None for value in (cmc_min, cmc_max, power_min, power_max, tough_min, tough_max)
        )

        # Raridade e colecao mudam de impressao para impressao: a carta aparece se
        # alguma impressao dela passa, mostrada por essa impressao
        rarities = [r for r in self.request.GET.getlist('rarity') if r in RARITIES]
        set_code = self.request.GET.get('set', '').strip().lower()

        self.facts = printings.facts()
        return printings.card_list(
            queryset.order_by(*self.get_ordering()),
            set_code=set_code, rarities=rarities, filtered=filtered, known=self.facts,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # O perfil da barra de navegacao vem do context processor de accounts

        portugues.dress(context['cards'])

        # Parametros atuais para manter nos links de paginacao
        context['current_params'] = self.request.GET.copy()
        if 'page' in context['current_params']:
            del context['current_params']['page']

        # Valores atuais dos filtros
        context['q'] = self.request.GET.get('q', '')
        # Vai para o template com |safe dentro de <script>: aceitar so codigos de cor
        context['selected_colors'] = [
            c for c in self.request.GET.getlist('color') if c in ('W', 'U', 'B', 'R', 'G', 'C')
        ]
        color_mode = self.request.GET.get('color_mode')
        context['color_mode'] = color_mode if color_mode in ('exact', 'at_most') else 'include'
        context['selected_type'] = self.request.GET.get('type', '')
        context['selected_subtype'] = self.request.GET.get('subtype', '')
        # Os numericos voltam ao formulario ja limpos: um valor invalido some, nao vira etiqueta
        for name in ('cmc_min', 'cmc_max', 'power_min', 'power_max', 'tough_min', 'tough_max'):
            context[name] = number_text(self.request.GET.get(name))
        context['selected_rarities'] = [r for r in self.request.GET.getlist('rarity') if r in RARITIES]
        context['selected_set'] = self.request.GET.get('set', '')
        context['oracle'] = self.request.GET.get('oracle', '')
        context['order'], context['dir'] = self.get_order()
        context['view_mode'] = self.request.GET.get('view', 'grid')

        # Estatisticas (a contagem do resultado e a do paginador: nao repete a consulta)
        facts = self.facts
        context['total_cards'] = facts['cards']
        context['total_prints'] = facts['prints']
        context['result_count'] = context['paginator'].count
        if not context['result_count']:
            context['maybe'] = typo.links(self.request, 'q')

        # Todas as colecoes, para o seletor
        context['available_sets'] = facts['sets']

        # Tipos de carta comuns
        context['card_types'] = [
            'Creature', 'Instant', 'Sorcery', 'Enchantment',
            'Artifact', 'Planeswalker', 'Land', 'Legendary'
        ]

        # Subtipos comuns
        context['subtypes'] = [
            'Human', 'Elf', 'Goblin', 'Dragon', 'Zombie', 'Angel', 'Demon',
            'Wizard', 'Warrior', 'Knight', 'Equipment', 'Aura', 'Vehicle'
        ]

        return context


# ---- PAGINAS: colecoes ----

class SetListView(View):
    """Cartas por colecao, da mais recente para a mais antiga, em grupos (cards.sets.KINDS)."""

    def get(self, request):
        found = sets.all_sets()
        kinds = [{'key': key, 'label': label, 'count': sum(row['kind'] == key for row in found)} for key, label in sets.KINDS]
        kind = request.GET.get('grupo', '')
        if kind not in dict(sets.KINDS):
            kind = sets.MAIN
        q = request.GET.get('q', '').strip()[:80]
        if q:
            # A busca olha todos os grupos: quem procura um nome nao sabe em qual ele esta
            words = q.lower().split()
            shown = [row for row in found if all(word in f"{row['name']} {row['code']}".lower() for word in words)]
        else:
            shown = [row for row in found if row['kind'] == kind]
        years = []
        for row in shown:
            year = row['date'].year if row['date'] else None
            if not years or years[-1]['year'] != year:
                years.append({'year': year, 'sets': []})
            years[-1]['sets'].append(row)
        return render(request, 'cards/set_list.html', {
            'years': years, 'kinds': [row for row in kinds if row['count']], 'kind': kind, 'q': q, 'shown': len(shown)})


class SetDetailView(ForgivingPagesMixin, ListView):
    """As cartas de uma colecao, as mais usadas no Commander primeiro."""
    template_name = 'cards/set_detail.html'
    context_object_name = 'cards'
    paginate_by = 48
    ORDERS = {
        'uso': ('Mais usadas no Commander', ()),
        'nome': ('Nome', (Lower('name').asc(),)),
        'mana': ('Valor de mana', (F('cmc').asc(),)),
        'raridade': ('Raridade', (RARITY_SCALE.desc(),)),
    }

    def get_queryset(self):
        code = self.kwargs['code'].strip().lower()
        self.set = sets.find_set(code)
        if not self.set:
            raise Http404('Colecao nao encontrada')
        self.order = self.request.GET.get('ordem', '')
        if self.order not in self.ORDERS:
            self.order = 'uso'
        self.new_only = self.request.GET.get('novas') == '1' and self.set['new'] > 0
        return sets.cards_of(code, (*self.ORDERS[self.order][1], *printings.POPULAR), self.new_only)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        same = [row for row in sets.all_sets() if row['kind'] == self.set['kind']]
        at = same.index(self.set) if self.set in same else 0
        params = self.request.GET.copy()
        params.pop('page', None)
        context.update({
            'set': self.set, 'order': self.order, 'orders': [(key, label) for key, (label, _) in self.ORDERS.items()],
            'new_only': self.new_only, 'current_params': params, 'kind_label': dict(sets.KINDS)[self.set['kind']],
            'newer': same[at - 1] if at > 0 else None, 'older': same[at + 1] if at + 1 < len(same) else None,
        })
        return context


def commander_status(prints):
    """Situacao da carta no Commander pelo que o Scryfall diz das impressoes dela:
    'banned', 'legal', 'not_legal' ou '' quando o banco nao tem a informacao. A mesma
    regra da busca de comandantes: banida em alguma impressao e banida."""
    values = {row.commander_legal for row in prints if row.commander_legal}
    for status in ('banned', 'legal'):
        if status in values:
            return status
    return 'not_legal' if values else ''


class CardDetailView(View):
    """Pagina de detalhes de um card individual"""

    PRINTS_SHOWN = 24
    PRINT_FIELDS = ('id', 'name', 'set_code', 'set_name', 'released_at', 'image_small', 'image_normal',
                    'digital', 'commander_legal', 'game_changer')

    def get(self, request, card_id=None, card_name=None):
        # O perfil da barra de navegacao vem do context processor de accounts

        if card_id:
            card = get_object_or_404(Card, id=card_id)
        elif card_name:
            # Pelo nome, abre a impressao principal da carta (ou a mais usada que case)
            card = printings.find_by_name(card_name)
            if not card:
                from django.http import Http404
                raise Http404("Card nao encontrado")
        else:
            from django.http import Http404
            raise Http404("Card nao especificado")

        # Todas as impressoes da carta (so os campos que a pagina usa: um terreno basico
        # tem quase mil), da mais recente para a mais antiga
        prints = list(printings.prints_of(card).only(*self.PRINT_FIELDS))

        # As outras impressoes: as mais recentes na pagina e todas com ?prints=all.
        # Cada uma abre a propria pagina, com a arte dela em tamanho grande.
        others = [row for row in prints if row.id != card.id]
        show_all_prints = request.GET.get('prints') == 'all'
        other_versions = others if show_all_prints else others[:self.PRINTS_SHOWN]
        # Link, imagem e legenda prontos: com ?prints=all sao centenas de blocos, e
        # montar isso no template custava mais que a consulta
        before, after = reverse('card_detail', args=[987654321]).split('987654321')
        for row in other_versions:
            year = row.released_at.year if row.released_at else None
            row.page_url = f'{before}{row.id}{after}'
            row.image = row.image_normal or row.image_small
            row.label = f'{row.set_name} ({year})' if year else row.set_name
            row.meta = ' · '.join(filter(None, [row.set_code.upper(), str(year or ''), 'digital' if row.digital else '']))

        # As cartas relacionadas chegam depois, por CardRelatedView (a pagina abre sem esperar por elas)

        # Decks que usam esta carta, em qualquer impressao (a pagina aberta pelo nome
        # mostra a principal, e o deck pode ter outra), um deck por vez
        from decks.models import Deck, DeckCard
        if card.oracle_id:
            same_card = Q(card__oracle_id=card.oracle_id)
        else:
            same_card = Q(card__name=card.name, card__oracle_id__isnull=True)
        decks_using, seen = [], set()
        rows = DeckCard.objects.filter(same_card, deck__in=Deck.visible()).select_related(
            'deck', 'deck__owner', 'deck__commander').order_by('-deck__updated_at', 'deck_id', 'id')
        for row in rows[:400]:
            if row.deck_id not in seen:
                seen.add(row.deck_id)
                decks_using.append(row)
                if len(decks_using) == 10:
                    break

        # Legalidade: so a do Commander, que e a unica que o import guarda (vem do
        # Scryfall). Os outros formatos eram um chute e sairam da pagina.
        context = {
            'card': card,
            'texts': portugues.texts_for([card])[card.id],
            'name_pt': portugues.name_pt(card),
            'other_versions': other_versions,
            'other_versions_total': len(others),
            'other_versions_hidden': len(others) - len(other_versions),
            'show_all_prints': show_all_prints and len(others) > self.PRINTS_SHOWN,
            'decks_using': decks_using,
            'commander_status': commander_status(prints),
            'game_changer': any(row.game_changer for row in prints),
        }

        return render(request, 'cards/card_detail.html', context)


class CardRelatedView(View):
    """Cartas relacionadas a uma carta, em JSON. A pagina da carta busca isto depois de abrir."""

    def get(self, request, card_id):
        card = get_object_or_404(Card, id=card_id)
        try:
            from .related import related
            data = related(card)
        except Exception:  # noqa: BLE001 - a pagina da carta segue inteira sem esta secao
            import logging
            logging.getLogger(__name__).exception('Falha ao montar as cartas relacionadas de %s', card_id)
            return JsonResponse({'state': 'error'}, status=500)
        return JsonResponse(data)


class CardTextView(View):
    """Texto das cartas nas duas linguas, para a mesa e a folha da carta.

    ?ids= lista separada por virgula: id da carta ou id da impressao no Scryfall (o que
    esta no endereco da imagem). So devolve dados publicos do catalogo.
    """
    LIMIT = 60

    def get(self, request):
        from uuid import UUID

        numbers, prints = {}, {}
        for key in request.GET.get('ids', '').split(',')[:self.LIMIT]:
            key = key.strip()
            if key.isascii() and key.isdigit() and len(key) < 12:
                numbers[int(key)] = key
            else:
                try:
                    prints[UUID(key)] = key
                except ValueError:
                    continue
        found = {}
        if numbers or prints:
            cards = list(Card.objects.filter(Q(id__in=list(numbers)) | Q(scryfall_id__in=list(prints))).only(*portugues.TEXT_FIELDS))
            texts = portugues.texts_for(cards)
            for card in cards:
                for key in (numbers.get(card.id), prints.get(card.scryfall_id)):
                    if key:
                        found[key] = texts[card.id]
        response = JsonResponse({'cards': found})
        response['Cache-Control'] = 'private, max-age=3600'
        return response


class TokenWordView(View):
    """?q=duende: o nome em ingles da ficha, para a busca de ficha oficial da mesa.
    Com &perto=1, a ficha de nome parecido ('tesoro' -> treasure)."""

    def get(self, request):
        term = request.GET.get('q', '')[:40]
        return JsonResponse({'word': portugues.token_near(term) if request.GET.get('perto') else portugues.token_name(term)})


class CardAutocompleteView(View):
    """API de autocomplete para busca de cards.

    ?commander=1 limita a comandantes e tolera erro de digitacao.
    """

    def get(self, request):
        q = request.GET.get('q', '').strip()
        if len(q) < 2:
            return JsonResponse({'results': []})

        if request.GET.get('commander'):
            from . import commanders
            found = commanders.suggest_why(q)
            maybe = bool(found) and found[0][1] == 'Nome parecido'
            return JsonResponse({'results': [{
                'id': entry['id'], 'name': entry['name'], 'mana_cost': entry['mana_cost'],
                'type_line': entry['type_line'], 'image_small': (entry['image'] or '').replace('/normal/', '/small/'),
                'color_identity': entry['identity'], 'name_pt': commanders.name_pt(entry), 'note': note,
                **({'maybe': True} if maybe else {}),
            } for entry, note in found]})

        # Uma linha por carta (so as impressoes principais): o nome exato, os nomes que abrem
        # com o texto e os que o contem, em ingles ou em portugues; dentro de cada grupo, as
        # cartas mais jogadas. Os nomes saem do indice das principais e do indice em
        # portugues; as linhas completas, so das escolhidas.
        limit = 15
        marked = printings.has_marks()
        every = (Card.objects.filter(is_primary=True) if marked else Card.objects.all()).exclude(
            name__startswith='A-').order_by(*printings.POPULAR)
        pool = every.values_list('id', 'name', 'edhrec_rank', 'oracle_id')
        lowered = q.lower()
        found = {}                                      # nome: (grupo, posto, nome, id)

        def offer(place, card_id, name, rank):
            faces = name.split(' // ')
            if len(faces) == 2 and faces[0] == faces[1]:
                name = faces[0]  # carta reversivel
            item = (place, rank or 10 ** 9, name, card_id)
            if name not in found or item < found[name]:
                found[name] = item

        for lookup in ('name__istartswith', 'name__icontains'):
            for card_id, name, rank, _oracle in pool.filter(**{lookup: q})[:40 if marked else 400]:
                low = name.lower()
                offer(0 if lowered in (low, low.split(' // ')[0]) else 1 if low.startswith(lowered) else 2,
                      card_id, name, rank)
            if len(found) >= limit:
                break
        translated, counts = {}, {}
        for place, row in portugues.names().search(q):
            counts[place] = counts.get(place, 0) + 1
            if counts[place] <= limit:
                translated[row[1]] = min(place, 2)
        if translated:
            for card_id, name, rank, oracle_id in pool.filter(oracle_id__in=list(translated)):
                offer(translated[oracle_id], card_id, name, rank)

        # Nada com esse nome: as cartas de nome parecido, marcadas para a tela dizer "Voce quis dizer"
        maybe = not found and typo.closest(q, 5)
        if maybe:
            for card_id, name, rank, _oracle in pool.filter(
                    Q(name__in=maybe) | Q(name__in=[f'{name} // {name}' for name in maybe])):
                short = name if name in maybe else name.split(' // ')[0]
                offer(maybe.index(short), card_id, name, rank)

        chosen = sorted(found.values())[:limit]
        rows = Card.objects.in_bulk([item[3] for item in chosen])
        portugues.dress(rows.values())
        results = [{
            'id': card_id, 'name': name, 'name_pt': rows[card_id].name_pt, 'mana_cost': rows[card_id].mana_cost,
            'type_line': rows[card_id].type_line, 'image_small': rows[card_id].image_small, **({'maybe': True} if maybe else {}),
        } for _place, _rank, name, card_id in chosen if card_id in rows]
        return JsonResponse({'results': results})


class RandomCardView(View):
    """Retorna um card aleatorio"""

    def get(self, request):
        # Uma carta ao acaso, e nao uma impressao: senao as cartas com mais
        # reimpressoes saem mais vezes
        import random
        from django.shortcuts import redirect

        known = printings.facts()
        pool = Card.objects.filter(is_primary=True) if known['marked'] else Card.objects.all()
        pool = pool.order_by(*printings.POPULAR).values_list('id', flat=True)
        if known['cards']:
            position = random.randrange(known['cards'])
            # O total fica na memoria por um tempo: se a posicao ja nao existe, vale a primeira
            picked = list(pool[position:position + 1]) or list(pool[:1])
            if picked:
                return redirect('card_detail', card_id=picked[0])
        return JsonResponse({'error': 'Nenhum card encontrado'})


class CardAssistantView(View):
    """Cartas parecidas: as que cumprem o mesmo papel e disputam a mesma vaga (cards.similar).

    Enquanto o indice de sinergia nao esta pronto, ou para carta que fica fora dele
    (banida, so digital), vale a comparacao antiga de texto, tipo e cores que esta aqui.
    """

    # Keywords mecanicos para matching (nome, patterns, peso)
    # Peso maior = mecanica mais especifica/importante
    MECHANIC_KEYWORDS = [
        # ===== CRIATURAS MODIFICADAS (tema especifico) =====
        ('modified_creatures', ['modified creature', 'modified permanent', 'each modified', 'modified you control'], 15),
        ('equipment_synergy', ['equipped creature', 'equip cost', 'whenever .* becomes equipped', 'equipment you control', 'equip \\{', 'attach', 'equipped with'], 12),
        ('aura_synergy', ['enchanted creature', 'enchant creature', 'whenever .* becomes enchanted', 'auras you control', 'aura spell', 'enchanted permanent'], 12),
        ('counter_plus', ['\\+1/\\+1 counter', 'put .* counter', 'with .* counter', 'enters .* counter', 'additional .* counter'], 10),
        ('counter_minus', ['-1/-1 counter', 'remove .* counter'], 8),
        ('counter_other', ['loyalty counter', 'charge counter', 'time counter', 'verse counter', 'lore counter'], 7),

        # ===== TRIGGERS DE ZONA =====
        ('etb', ['enters the battlefield', 'enters play', 'when .* enters', 'whenever .* enters'], 8),
        ('etb_tapped', ['enters .* tapped'], 5),
        ('ltb', ['leaves the battlefield', 'whenever .* leaves'], 7),
        ('death_trigger', ['when .* dies', 'whenever .* dies', 'whenever another .* dies', 'if .* would die'], 9),
        ('graveyard_trigger', ['whenever .* put into .* graveyard', 'card is put into your graveyard'], 8),
        ('cast_trigger', ['whenever you cast', 'when you cast', 'whenever .* casts'], 7),
        ('spell_trigger', ['whenever .* spell', 'instant or sorcery'], 6),

        # ===== RECURSAO/GRAVEYARD =====
        ('self_recursion', ['return .* from your graveyard to the battlefield', 'return this card from your graveyard', 'return .* from your graveyard to your hand'], 12),
        ('creature_recursion', ['return .* creature .* from .* graveyard', 'creature card from your graveyard', 'return target creature card'], 10),
        ('reanimator', ['put .* from .* graveyard .* onto the battlefield', 'reanimate'], 11),
        ('graveyard_matters', ['cards in your graveyard', 'for each card in your graveyard', 'graveyard have', 'exile .* from .* graveyard'], 8),
        ('escape_recursion', ['escape', 'from your graveyard'], 7),
        ('flashback', ['flashback', 'cast .* from your graveyard'], 8),
        ('unearth', ['unearth'], 7),

        # ===== COMBATE =====
        ('attack_trigger', ['whenever .* attacks', 'when .* attacks', 'attacking creature', 'attacks alone', 'attack each', 'must attack'], 8),
        ('combat_damage', ['deals combat damage', 'combat damage to a player', 'combat damage to an opponent'], 9),
        ('block_trigger', ['whenever .* blocks', 'when .* blocks', 'blocking creature', 'can block', "can't block"], 7),
        ('combat_phase', ['beginning of combat', 'end of combat', 'declare attackers', 'declare blockers'], 6),
        ('extra_combat', ['additional combat', 'extra combat phase'], 10),
        ('goad', ['goad', 'goaded'], 8),
        ('battalion', ['battalion', 'attacks with .* other'], 7),
        ('exalted', ['exalted', 'attacks alone'], 7),
        ('double_strike', ['double strike'], 8),
        ('first_strike', ['first strike'], 5),
        ('vigilance', ['vigilance'], 4),
        ('haste', ['haste'], 5),

        # ===== EVASAO =====
        ('flying', ['flying', 'has flying'], 5),
        ('trample', ['trample'], 5),
        ('menace', ['menace'], 5),
        ('unblockable', ["can't be blocked", 'unblockable', 'is unblockable'], 7),
        ('skulk', ['skulk'], 5),
        ('shadow', ['shadow'], 6),
        ('fear_intimidate', ['fear', 'intimidate', "can't be blocked except"], 6),
        ('reach', ['reach'], 4),

        # ===== DRAW/CARD ADVANTAGE =====
        ('draw', ['draw a card', 'draw cards', 'draws a card', 'draw two', 'draw three'], 7),
        ('draw_trigger', ['whenever you draw', 'when you draw', 'draw .* additional'], 9),
        ('looting', ['draw .* then discard', 'discard .* then draw'], 8),
        ('rummaging', ['discard .* draw'], 7),
        ('impulse_draw', ['exile .* top .* you may play', 'exile .* top .* you may cast', 'play .* from exile'], 9),
        ('card_selection', ['scry', 'look at the top', 'surveil', 'explore'], 6),
        ('tutor', ['search your library for', 'search your library .* put .* hand'], 9),
        ('tutor_top', ['search .* library .* put .* top'], 8),
        ('wheel', ['each player .* draws', 'each player discards .* hand', 'wheel'], 10),

        # ===== RAMP/MANA =====
        ('land_ramp', ['search .* library .* land', 'land .* onto the battlefield', 'put .* land .* onto'], 8),
        ('mana_dork', ['add .* mana', 'tap: add', '{t}: add'], 6),
        ('mana_rock', ['mana of any', 'any color', 'add one mana'], 5),
        ('treasure', ['treasure token', 'create .* treasure', 'treasures you control'], 7),
        ('cost_reduction', ['cost .* less', 'costs .* less', 'reduce .* cost', 'without paying'], 8),
        ('extra_land', ['play .* additional land', 'put .* land .* from your hand'], 8),
        ('landfall', ['landfall', 'whenever a land enters', 'land enters the battlefield'], 9),

        # ===== REMOVAL =====
        ('destroy', ['destroy target', 'destroy all', 'destroys'], 6),
        ('exile_removal', ['exile target', 'exile all', 'exiles'], 7),
        ('damage_removal', ['deals .* damage to', 'deal .* damage', 'damage to each'], 6),
        ('bounce', ['return .* to .* owner', "return .* to .* hand", 'bounce'], 6),
        ('tuck', ['put .* on the bottom', 'shuffle .* into'], 7),
        ('board_wipe', ['destroy all creature', 'exile all creature', 'all creatures get -', '-X/-X until'], 10),
        ('spot_removal', ['destroy target creature', 'exile target creature', 'target creature gets -'], 7),
        ('artifact_removal', ['destroy .* artifact', 'exile .* artifact'], 6),
        ('enchantment_removal', ['destroy .* enchantment', 'exile .* enchantment'], 6),
        ('planeswalker_removal', ['destroy .* planeswalker', 'damage to .* planeswalker'], 6),
        ('fight', ['fight', 'fights'], 6),
        ('deathtouch', ['deathtouch'], 6),

        # ===== COUNTERSPELLS/CONTROL =====
        ('counterspell', ['counter target spell', 'counter that spell', 'counter target .* spell'], 9),
        ('counter_creature', ['counter target creature'], 8),
        ('counter_noncreature', ['counter target noncreature'], 8),
        ('tax', ['pay .* more', 'costs .* more', 'unless .* pays'], 7),
        ('stax', ["can't .* more than", "opponents can't", "each player can't", 'players can.t'], 9),
        ('control_steal', ['gain control', 'exchange control', 'gains control', 'take control'], 9),
        ('copy', ['copy', 'copies', 'create a copy', 'becomes a copy', 'clone'], 8),
        ('redirect', ['change .* target', 'new target'], 6),

        # ===== PROTECTION =====
        ('hexproof', ['hexproof'], 7),
        ('shroud', ['shroud'], 6),
        ('indestructible', ['indestructible', 'gains indestructible'], 8),
        ('protection', ['protection from', 'has protection'], 7),
        ('ward', ['ward'], 6),
        ('regenerate', ['regenerate'], 5),
        ('totem_armor', ['totem armor'], 7),
        ('phase_out', ['phase out', 'phases out'], 6),

        # ===== TOKENS =====
        ('token_creation', ['create .* token', 'creates .* token', 'put .* token', 'tokens onto'], 8),
        ('token_copy', ['copy of .* creature', 'token .* copy'], 9),
        ('token_anthem', ['tokens you control', 'each token'], 7),
        ('populate', ['populate'], 8),
        ('treasure_tokens', ['treasure', 'create .* treasure'], 7),
        ('food_tokens', ['food', 'create .* food'], 6),
        ('clue_tokens', ['clue', 'investigate', 'create .* clue'], 6),

        # ===== LIFE/LIFEGAIN =====
        ('lifegain', ['gain .* life', 'gains .* life', 'you gain life'], 6),
        ('lifegain_trigger', ['whenever you gain life', 'when you gain life'], 9),
        ('lifelink', ['lifelink'], 6),
        ('life_payment', ['pay .* life', 'lose .* life'], 6),
        ('drain', ['lose .* life and you gain', 'loses .* life .* you gain', 'each opponent loses'], 8),
        ('extort', ['extort'], 7),

        # ===== SACRIFICE =====
        ('sacrifice_cost', ['sacrifice a', 'sacrifices a', 'as an additional cost.*sacrifice', ', sacrifice'], 8),
        ('sacrifice_trigger', ['whenever you sacrifice', 'whenever .* is sacrificed', 'whenever .* sacrifices'], 10),
        ('sacrifice_outlet', ['sacrifice another', 'you may sacrifice'], 8),
        ('aristocrats', ['whenever .* creature .* dies', 'whenever another creature', 'blood artist', 'drain'], 9),
        ('treasure_sac', ['sacrifice .* treasure', 'sacrifice a treasure'], 6),

        # ===== DISCARD =====
        ('discard', ['discard a card', 'discards a card', 'discard .* hand', 'discard .* cards'], 6),
        ('discard_trigger', ['whenever you discard', 'when you discard', 'whenever .* discards'], 8),
        ('madness', ['madness'], 9),
        ('opponent_discard', ['target player discards', 'opponent discards', 'each opponent discards'], 8),
        ('hand_attack', ['discard .* at random', "target opponent's hand", 'look at .* hand'], 7),

        # ===== MILL =====
        ('mill', ['mill', 'put .* cards .* into .* graveyard', 'cards from the top .* into'], 8),
        ('self_mill', ['mill yourself', 'your own .* graveyard'], 7),
        ('opponent_mill', ['target player mills', 'opponent mills', 'each opponent mills'], 7),

        # ===== PUMP/STATS =====
        ('power_boost', ['gets \\+', 'get \\+', '\\+1/\\+1', '\\+X/\\+X', '\\+2/\\+2'], 5),
        ('anthem', ['creatures you control get', 'other creatures you control', 'creatures you control have'], 9),
        ('lord', ['other .* get', 'other .* you control get'], 9),
        ('power_matters', ['power .* or greater', 'power .* or more', 'with power', 'total power'], 7),
        ('toughness_matters', ['toughness .* or greater', 'with toughness', 'total toughness'], 6),
        ('base_stats', ['base power and toughness'], 6),

        # ===== FLICKER/BLINK =====
        ('flicker', ['exile .* return .* to the battlefield', 'exile .* then return', 'flicker'], 9),
        ('blink', ['blink', 'exile .* return .* at', 'exile .* return .* next'], 9),
        ('etb_abuse', ['enters the battlefield .* again', 'reenter'], 8),

        # ===== SPELLSLINGER =====
        ('spellslinger', ['instant or sorcery', 'noncreature spell', 'whenever you cast .* instant', 'whenever you cast .* sorcery'], 9),
        ('prowess', ['prowess', 'whenever you cast a noncreature'], 8),
        ('magecraft', ['magecraft', 'whenever you cast or copy'], 9),
        ('storm', ['storm'], 10),
        ('spell_copy', ['copy .* instant', 'copy .* sorcery', 'copy that spell'], 9),

        # ===== TRIBAL =====
        ('tribal_lord', ['other .* you control', 'each .* you control'], 8),
        ('tribal_cost', ['.* spells .* cost .* less', '.* you cast cost'], 7),
        ('changeling', ['changeling', 'is every creature type'], 8),
        ('party', ['party', 'cleric.*rogue.*warrior.*wizard'], 8),

        # ===== COMMANDER SPECIFIC =====
        ('commander_matters', ['commander', 'command zone', 'commander tax', 'from the command zone'], 10),
        ('partner', ['partner'], 8),
        ('experience', ['experience counter'], 9),
        ('background', ['background'], 7),

        # ===== MISC THEMES =====
        ('proliferate', ['proliferate'], 10),
        ('untap', ['untap', 'untaps', 'doesn\'t untap'], 6),
        ('tap_ability', ['\\{t\\}:', 'tap .* creature', 'tap target'], 5),
        ('convoke', ['convoke'], 7),
        ('affinity', ['affinity'], 8),
        ('improvise', ['improvise'], 7),
        ('cascade', ['cascade'], 10),
        ('suspend', ['suspend'], 8),
        ('morph', ['morph', 'face down', 'face up', 'megamorph', 'manifest'], 8),
        ('mutate', ['mutate'], 9),
        ('transform', ['transform', 'transformed'], 7),
        ('meld', ['meld'], 8),
        ('energy', ['energy', '{e}'], 9),
        ('historic', ['historic', 'legendary .* artifact .* saga'], 7),
        ('saga', ['saga', 'lore counter'], 7),
        ('vehicles', ['vehicle', 'crew'], 8),
        ('planeswalker_synergy', ['planeswalker', 'loyalty', 'activate .* loyalty'], 7),
        ('ninjutsu', ['ninjutsu'], 9),
        ('cipher', ['cipher'], 7),
        ('overload', ['overload'], 7),
        ('kicker', ['kicker', 'kicked'], 6),
        ('flashback', ['flashback'], 8),
        ('buyback', ['buyback'], 7),
        ('retrace', ['retrace'], 7),
        ('jump_start', ['jump-start'], 7),
        ('foretell', ['foretell'], 7),
        ('adventure', ['adventure'], 8),
        ('companion', ['companion'], 8),
    ]

    def get_player_context(self, request):
        """Helper para obter jogador atual da sessao/tab"""
        from accounts.views import get_current_player, get_tab_id
        return {
            'player': get_current_player(request),
            'tab_id': get_tab_id(request)
        }

    # Quantas candidatas sao pontuadas: as mais usadas que passam nos filtros
    CANDIDATE_LIMIT = 4000

    # Keywords que indicam estrategias/archetypes especificos (fora das mecanicas principais)
    KEYWORDS = [
        # Habilidades de evasao/combate secundarias
        'haste', 'vigilance', 'reach', 'deathtouch', 'first strike', 'double strike',
        'flash', 'defender', 'prowess', 'skulk',
        # Mechanics de set especificas que indicam sinergias
        'landfall', 'cascade', 'storm', 'modular', 'persist', 'undying',
        'evolve', 'exploit', 'fabricate', 'convoke', 'annihilator', 'infect',
        'extort', 'heroic', 'constellation', 'ferocious', 'raid', 'enrage',
        'explore', 'ascend', 'surveil', 'afterlife', 'adapt', 'mutate',
        'escape', 'foretell', 'ward', 'training', 'connive', 'alliance',
        'toxic', 'incubate', 'backup', 'bargain', 'offspring',
    ]
    MAIN_TYPES = {'creature', 'instant', 'sorcery', 'enchantment', 'artifact', 'planeswalker', 'land'}
    IGNORED_WORDS = {'the', 'a', 'an', 'to', 'of', 'and', 'or', 'is', 'it', 'if', 'that', 'this', 'you', 'your'}

    _compiled_mechanics = None

    @classmethod
    def compiled_mechanics(cls):
        """MECHANIC_KEYWORDS pronto para uso, montado uma vez so: os padroes que sao texto
        puro (a maioria) viram busca simples; so os que sao expressao regular compilam."""
        if cls._compiled_mechanics is None:
            import re
            special = set('.^$*+?{}[]\\|()')
            compiled = []
            for name, patterns, weight in cls.MECHANIC_KEYWORDS:
                plain = [pattern.lower() for pattern in patterns if not special & set(pattern)]
                regex = [re.compile(pattern, re.IGNORECASE) for pattern in patterns if special & set(pattern)]
                compiled.append((name, plain, regex, weight))
            cls._compiled_mechanics = compiled
        return cls._compiled_mechanics

    def extract_mechanics(self, oracle_text, only=None, lowered=False):
        """Extrai mecanicas do texto do oracle com seus pesos.

        `only` limita a procura a essas mecanicas: para comparar com uma carta de
        referencia so interessam as que ela tem.
        """
        if not oracle_text:
            return {}

        text = oracle_text if lowered else oracle_text.lower()
        found_mechanics = {}  # nome -> peso

        for mechanic_name, plain, regex, weight in self.compiled_mechanics():
            if only is not None and mechanic_name not in only:
                continue
            if any(pattern in text for pattern in plain) or any(pattern.search(text) for pattern in regex):
                found_mechanics[mechanic_name] = weight

        return found_mechanics

    def extract_keywords(self, oracle_text, only=None, lowered=False):
        """Extrai keywords especificas de MTG que nao estao nas mecanicas principais"""
        if not oracle_text:
            return set()

        text = oracle_text if lowered else oracle_text.lower()
        return {kw for kw in (self.KEYWORDS if only is None else only) if kw in text}

    def profile(self, card):
        """O que a pontuacao olha numa carta. A de referencia e avaliada uma vez so."""
        types = set(card.type_line.lower().split()) if card.type_line else set()
        return {
            'mechanics': self.extract_mechanics(card.oracle_text),
            'keywords': self.extract_keywords(card.oracle_text),
            'colors': set(card.color_identity.split(',')) if card.color_identity else set(),
            'main_types': types & self.MAIN_TYPES,
            'subtypes': types - self.MAIN_TYPES - {'legendary', '—', '-'},
            'words': set(card.oracle_text.lower().split()) - self.IGNORED_WORDS if card.oracle_text else set(),
        }

    def calculate_similarity(self, reference_card, candidate_card, filters, reference=None):
        """Calcula score de similaridade entre duas cartas"""
        score = 0
        reasons = []
        if reference is None:
            reference = self.profile(reference_card)

        # O texto da candidata em minusculas, uma vez so para todas as comparacoes
        cand_text = (candidate_card.oracle_text or '').lower()

        # 1. Mecanicas do oracle text (peso baseado na especificidade da mecanica)
        ref_mechanics = reference['mechanics']
        cand_mechanics = self.extract_mechanics(cand_text, only=ref_mechanics, lowered=True) if ref_mechanics else {}

        # Calcular overlap com pesos
        mechanic_overlap = set(ref_mechanics.keys()) & set(cand_mechanics.keys())
        if mechanic_overlap:
            # Somar os pesos das mecanicas compartilhadas (usar o menor peso entre os dois)
            mechanic_score = sum(min(ref_mechanics[m], cand_mechanics[m]) for m in mechanic_overlap)
            score += min(mechanic_score, 60)  # Cap em 60 pontos

            # Mostrar as mecanicas mais importantes (com maior peso)
            sorted_mechanics = sorted(mechanic_overlap, key=lambda m: (-ref_mechanics[m], m))[:3]
            mechanic_names = [m.replace('_', ' ') for m in sorted_mechanics]
            reasons.append(f"Mecanicas: {', '.join(mechanic_names)}")

        # 2. Keywords de MTG (peso baixo - 15 pontos max, ja que mecanicas cobrem muito)
        keyword_overlap = self.extract_keywords(cand_text, only=reference['keywords'], lowered=True)
        if keyword_overlap:
            kw_score = len(keyword_overlap) * 3
            score += min(kw_score, 15)
            if len(reasons) < 2:  # So mostrar se nao tiver muitas mecanicas
                reasons.append(f"Keywords: {', '.join(sorted(keyword_overlap)[:2])}")

        # 3. Cor identity (peso medio - 15 pontos)
        ref_colors = reference['colors']
        cand_colors = set(candidate_card.color_identity.split(',')) if candidate_card.color_identity else set()
        color_overlap = ref_colors & cand_colors
        if ref_colors and cand_colors:
            if ref_colors == cand_colors:
                score += 15
                reasons.append("Cores identicas")
            elif color_overlap:
                score += len(color_overlap) * 5
                reasons.append(f"Cores em comum: {', '.join(sorted(color_overlap))}")

        # 4. Tipo de carta (peso medio - 15 pontos)
        cand_types = set(candidate_card.type_line.lower().split()) if candidate_card.type_line else set()

        # Tipos principais
        ref_main = reference['main_types']
        cand_main = cand_types & self.MAIN_TYPES

        if ref_main == cand_main:
            score += 10
            reasons.append(f"Mesmo tipo: {' '.join(sorted(ref_main))}")
        elif ref_main & cand_main:
            score += 5

        # Subtipos
        cand_subtypes = cand_types - self.MAIN_TYPES - {'legendary', '—', '-'}
        subtype_overlap = reference['subtypes'] & cand_subtypes
        if subtype_overlap:
            score += min(len(subtype_overlap) * 3, 5)
            reasons.append(f"Subtipos: {', '.join(sorted(subtype_overlap)[:2])}")

        # 5. CMC similar (peso baixo - 5 pontos)
        if abs(reference_card.cmc - candidate_card.cmc) <= 1:
            score += 5
        elif abs(reference_card.cmc - candidate_card.cmc) <= 2:
            score += 2

        # 6. Power/Toughness similar para criaturas (peso baixo - 5 pontos)
        if reference_card.power and candidate_card.power:
            ref_power = int(reference_card.power) if reference_card.power.isdigit() else 0
            cand_power = int(candidate_card.power) if candidate_card.power.isdigit() else 0
            if abs(ref_power - cand_power) <= 1:
                score += 3

        if reference_card.toughness and candidate_card.toughness:
            ref_tough = int(reference_card.toughness) if reference_card.toughness.isdigit() else 0
            cand_tough = int(candidate_card.toughness) if candidate_card.toughness.isdigit() else 0
            if abs(ref_tough - cand_tough) <= 1:
                score += 2

        # 7. Texto oracle similar (palavras chave especificas)
        if reference['words'] and cand_text:
            overlap = len(reference['words'].intersection(cand_text.split()))
            if overlap > 5:
                score += min(overlap // 2, 10)

        return score, reasons

    def by_role(self, card, queryset, wait):
        """Parecidas pelo papel no deck, ou None se so a comparacao antiga da conta desta carta.

        queryset: as cartas que passam nos filtros da tela (None = sem filtro).
        """
        from . import similar
        from . import synergy as S
        allowed = None
        if queryset is not None:
            names = set(queryset.values_list('name', flat=True))
            allowed = lambda record: record[S.R_NAME] in names  # noqa: E731
        try:
            found = similar.for_card(card, wait=wait, allowed=allowed)
        except Exception:  # noqa: BLE001 - a busca antiga segue funcionando
            import logging
            logging.getLogger(__name__).exception('Falha nas cartas parecidas de %s', card.id)
            return None
        if found is None or found['state'] == 'unknown':
            return None
        rows = Card.objects.in_bulk([item['record'][S.R_ID] for item in found['items']])
        cards = []
        for item in found['items']:
            row = rows.get(item['record'][S.R_ID])
            if row is None:
                continue
            cards.append({
                'card': row, 'score': item['percent'], 'reasons': item['reasons'], 'tier': item['tier'],
                'pick': item['pick'], 'rank': item['record'][S.R_RANK] or None,
            })
        found['cards'] = cards
        found['same'] = sum(1 for item in cards if item['tier'] == 'same')
        return found

    def get(self, request):
        context = self.get_player_context(request)

        # Parametros de busca
        similar_to = request.GET.get('similar_to', '').strip()
        selected_card = None
        similar_cards = []
        by_role = None

        # Filtros opcionais
        filters = {
            'colors': request.GET.getlist('color'),
            'type': request.GET.get('type', '').strip(),
            'subtype': request.GET.get('subtype', '').strip(),
            # Numero invalido na URL fica vazio e o filtro e ignorado
            'cmc_min': number_text(request.GET.get('cmc_min')),
            'cmc_max': number_text(request.GET.get('cmc_max')),
            'power_min': number_text(request.GET.get('power_min')),
            'power_max': number_text(request.GET.get('power_max')),
            'rarity': [r for r in request.GET.getlist('rarity') if r in RARITIES],
            'oracle': request.GET.get('oracle', '').strip(),
            'exclude_colors': request.GET.getlist('exclude_color'),
        }

        if similar_to:
            # A carta de referencia, pela impressao principal (nome exato primeiro)
            selected_card = printings.find_by_name(similar_to)

            if selected_card:
                # Candidatas: as outras cartas, uma impressao de cada
                queryset = Card.objects.exclude(name=selected_card.name)
                if selected_card.oracle_id:
                    queryset = queryset.exclude(oracle_id=selected_card.oracle_id)

                # Aplicar filtros opcionais
                if filters['colors']:
                    for c in filters['colors']:
                        queryset = queryset.filter(color_identity__icontains=c)

                if filters['exclude_colors']:
                    for c in filters['exclude_colors']:
                        queryset = queryset.exclude(color_identity__icontains=c)

                if filters['type']:
                    queryset = queryset.filter(type_line__icontains=filters['type'])

                if filters['subtype']:
                    queryset = queryset.filter(type_line__icontains=filters['subtype'])

                if filters['cmc_min']:
                    queryset = queryset.filter(cmc__gte=float(filters['cmc_min']))
                if filters['cmc_max']:
                    queryset = queryset.filter(cmc__lte=float(filters['cmc_max']))

                # Poder comparado como numero (como texto, '9' ficava acima de '10')
                queryset = queryset.annotate(_power=numeric('power'))
                for value, lookup in ((filters['power_min'], '_power__gte'), (filters['power_max'], '_power__lte')):
                    if value:
                        queryset = queryset.filter(**{lookup: float(value)})

                if filters['rarity']:
                    queryset = queryset.filter(rarity__in=filters['rarity'])

                if filters['oracle']:
                    queryset = queryset.filter(
                        Q(oracle_text__icontains=filters['oracle']) | portugues.text_q(filters['oracle']))

                # Primeiro pelo papel no deck e pelo uso real; a pagina nao espera a fonte de fora
                # (se ela ainda nao respondeu, a propria tela pede os resultados de novo em seguida)
                filtered = any(filters[key] for key in filters)
                by_role = self.by_role(selected_card, queryset if filtered else None,
                                       0.0 if request.GET.get('fresh') != '1' else 2.5)
                if by_role is not None:
                    similar_cards = by_role['cards']
                else:
                    # Pontua as mais usadas entre as que passaram nos filtros (antes eram as
                    # 3000 primeiras do alfabeto)
                    candidates = printings.most_used(queryset, self.CANDIDATE_LIMIT)
                    reference = self.profile(selected_card)

                    scored_cards = []
                    for position, card in enumerate(candidates):
                        score, reasons = self.calculate_similarity(selected_card, card, filters, reference)
                        if score > 10:  # Threshold minimo para incluir mais cartas
                            scored_cards.append((-score, position, card.id, reasons))

                    # Da mais parecida para a menos; no empate, a mais usada
                    scored_cards.sort()
                    top = scored_cards[:48]
                    rows = Card.objects.in_bulk([card_id for _, _, card_id, _ in top])
                    similar_cards = [
                        {'card': rows[card_id], 'score': -negative, 'reasons': reasons}
                        for negative, _, card_id, reasons in top if card_id in rows
                    ]

        portugues.dress([item['card'] for item in similar_cards])
        context.update({
            'similar_to': similar_to,
            'maybe': typo.links(request, 'similar_to') if similar_to and not selected_card else [],
            'selected_card': selected_card,
            'similar_cards': similar_cards,
            'by_role': by_role,
            'filters': filters,
            'card_types': [
                'Creature', 'Instant', 'Sorcery', 'Enchantment',
                'Artifact', 'Planeswalker', 'Land', 'Legendary'
            ],
            'subtypes': [
                'Human', 'Elf', 'Goblin', 'Dragon', 'Zombie', 'Angel', 'Demon',
                'Wizard', 'Warrior', 'Knight', 'Equipment', 'Aura', 'Vehicle'
            ],
        })

        return render(request, 'cards/card_assistant.html', context)


class CommanderIdeasView(View):
    """Busca de comandantes: cores, estilos de jogo e filtros, com resposta ao vivo."""

    def get(self, request):
        import random
        from django.http import JsonResponse
        from django.shortcuts import redirect
        from django.template.loader import render_to_string
        from accounts.views import get_current_player
        from . import commanders
        from .commander_archetypes import ARCHETYPES, GROUPS, POPULAR

        if not commanders.ready():
            # Primeira montagem do indice: dizer isso e melhor que mostrar "0 comandantes"
            if request.GET.get('partial'):
                return JsonResponse({'building': True})
            return render(request, 'cards/preparando.html', {'active_page': 'commanders', 'player': get_current_player(request)})
        index = commanders.get_index()
        filters = commanders.parse_filters(clean_commander_params(request.GET))
        results, facets = commanders.search(filters)

        if request.GET.get('random') and results:
            return redirect('card_detail', card_id=random.choice(results)['id'])

        try:
            page = max(int(request.GET.get('page', 1)), 1)
        except ValueError:
            page = 1
        start = (page - 1) * commanders.PAGE_SIZE
        chunk = results[start:start + commanders.PAGE_SIZE]
        has_more = start + len(chunk) < len(results)

        # Com tribo, a lista vem em camadas: cada uma abre com um cabecalho proprio,
        # inclusive quando a camada comeca no meio de um "mostrar mais"
        tribe_key = filters.get('tribe_key', '')
        with_heads = bool(tribe_key) and filters['tribe_mode'] in ('both', 'all')
        previous = commanders.tribe_section(results[start - 1], tribe_key) if with_heads and 0 < start <= len(results) else None
        items = []
        for entry in chunk:
            item = commanders.present(entry, filters['archetypes'], tribe_key)
            if with_heads and item['section'] != previous:
                previous = item['section']
                item['head'] = commanders.section_head(previous, tribe_key, filters['tribe_counts'][previous], index)
            items.append(item)
        tiles = {'commanders': items, 'offset': start}
        tribe_info = commanders.tribe_summary(filters, index)

        if request.GET.get('partial'):
            return JsonResponse({
                'html': render_to_string('cards/includes/commander_tiles.html', tiles, request),
                'total': len(results),
                'has_more': has_more,
                'page': page,
                'facets': facets,
                'active': commanders.active_filters(filters),
                'fuzzy': filters['fuzzy'],
                'tribe': tribe_info,
            })

        selected = set(filters['archetypes'])
        by_key = index['tribe_by_key']
        classic = {key: position for position, key in enumerate(commanders.CLASSIC_TRIBES)}
        forms_by_key = {}
        for form, key in index['tribe_forms'].items():
            forms_by_key.setdefault(key, set()).add(form)
        context = {
            'player': get_current_player(request),
            'filters': filters,
            'total_found': len(results),
            'has_more': has_more,
            'active': commanders.active_filters(filters),
            'groups': GROUPS,
            'archetypes': [{
                'id': a['id'], 'name': a['name'], 'icon': a['icon'], 'desc': a['desc'],
                'group': a['group'], 'popular': a['id'] in POPULAR,
                'count': facets.get(a['id'], 0), 'on': a['id'] in selected,
            } for a in ARCHETYPES],
            'tribe_info': tribe_info,
            'classic_tribes': [dict(by_key[key], first=position < commanders.CLASSIC_FIRST)
                               for position, key in enumerate(k for k in commanders.CLASSIC_TRIBES if k in by_key)],
            # Todas as tribos para o autocompletar: nome, plural, contagens e as formas de digitar
            'tribes_data': [{
                'k': t['key'], 'e': t['name'], 'p': t['label'], 'pl': t['plural'], 'n': t['total'], 'l': t['lords'],
                's': ' '.join(sorted(forms_by_key.get(t['key'], ()))), 'c': classic.get(t['key'], -1),
            } for t in index['tribes']],
            'keywords': commanders.KEYWORDS,
            'partner_options': commanders.PARTNER_OPTIONS,
            'kind_options': commanders.KIND_OPTIONS,
            'popularity_options': commanders.POPULARITY_OPTIONS,
            'era_options': commanders.ERA_OPTIONS,
            'sort_options': commanders.SORT_OPTIONS,
            'rarity_options': [('uncommon', 'Incomum'), ('rare', 'Rara'), ('mythic', 'Mítica')],
            'count_options': [(0, 'Incolor'), (1, 'Mono'), (2, '2 cores'), (3, '3 cores'), (4, '4 cores'), (5, '5 cores')],
            'mana_options': [(1, '1'), (2, '2'), (3, '3'), (4, '4'), (5, '5'), (6, '6'), (7, '7+')],
            'price_options': [('1', 'Até US$ 1'), ('5', 'Até US$ 5'), ('10', 'Até US$ 10'), ('25', 'Até US$ 25')],
            'price_value': '%g' % filters['price_max'] if filters['price_max'] is not None else '',
            'has_rank': index['has_rank'],
            'has_price': index['has_price'],
            'has_dates': index['has_dates'],
            'has_legal': index['has_legal'],
            'more_open': bool(
                filters['keywords'] or filters['partner'] or filters['kinds']
                or filters['rarity'] or filters['text'] or filters['game_changer'] or filters['show_all']
                or any(filters[k] is not None for k in ('power_min', 'power_max', 'tough_min', 'tough_max'))
            ),
        }
        context.update(tiles)
        return render(request, 'cards/commander_ideas.html', context)


class ArchetypeFinderView(View):
    """Pagina para buscar cartas por arquetipo/tema para montar decks"""

    # Temas/Arquetipos com patterns de busca
    # (nome_exibicao, id, patterns[], descricao, categoria)
    # IMPORTANTE: patterns devem ter pelo menos 4 caracteres para evitar falsos positivos
    DECK_THEMES = [
        # === Contadores ===
        ('Energy', 'energy', [
            'energy counter', 'energy counters', 'energy you have', 'spend energy',
            'you get {e}', 'pay {e}{e}', 'an energy counter'
        ], 'Marcadores de energia', 'Contadores'),

        ('+1/+1 Counters', 'plus_counters', [
            '+1/+1 counter', 'put a +1/+1', 'with +1/+1 counters', 'modify',
            'evolve', 'adapt', 'proliferate', 'bolster', 'support', 'reinforce',
            'outlast', 'mentor', 'counters on it', 'counter on each'
        ], 'Marcadores +1/+1', 'Contadores'),

        ('-1/-1 Counters', 'minus_counters', [
            '-1/-1 counter', 'put a -1/-1', 'wither', 'persist', 'undying'
        ], 'Marcadores -1/-1', 'Contadores'),

        ('Poison/Toxic', 'poison', [
            'poison counter', 'toxic', 'infect', 'corrupted', 'proliferate'
        ], 'Veneno e toxico', 'Contadores'),

        ('Charge Counters', 'charge', [
            'charge counter', 'storage counter', 'verse counter'
        ], 'Marcadores de carga', 'Contadores'),

        ('Oil Counters', 'oil', [
            'oil counter', 'compleated'
        ], 'Marcadores de oleo (Phyrexia)', 'Contadores'),

        ('Experience', 'experience', [
            'experience counter', 'experience counters you have'
        ], 'Marcadores de experiencia', 'Contadores'),

        # === Tribais - Humanoides ===
        ('Humans', 'humans', [
            'human', 'humans you control', 'each human', 'nonhuman'
        ], 'Humanos', 'Tribal'),

        ('Soldiers', 'soldiers', [
            'soldier', 'soldiers you control', 'soldier token'
        ], 'Soldados', 'Tribal'),

        ('Warriors', 'warriors', [
            'warrior', 'warriors you control', 'warrior token'
        ], 'Guerreiros', 'Tribal'),

        ('Knights', 'knights', [
            'knight', 'knights you control', 'knight token'
        ], 'Cavaleiros', 'Tribal'),

        ('Clerics', 'clerics', [
            'cleric', 'clerics you control'
        ], 'Clerigos', 'Tribal'),

        ('Rogues', 'rogues', [
            'rogue', 'rogues you control'
        ], 'Ladinos', 'Tribal'),

        ('Wizards', 'wizards', [
            'wizard', 'wizards you control'
        ], 'Magos', 'Tribal'),

        ('Shamans', 'shamans', [
            'shaman', 'shamans you control'
        ], 'Xamas', 'Tribal'),

        ('Pirates', 'pirates', [
            'pirate', 'pirates you control', 'pirate token'
        ], 'Piratas', 'Tribal'),

        ('Ninjas', 'ninjas', [
            'ninja', 'ninjas you control', 'ninjutsu'
        ], 'Ninjas', 'Tribal'),

        ('Samurai', 'samurai', [
            'samurai', 'samurai you control'
        ], 'Samurais', 'Tribal'),

        ('Assassins', 'assassins', [
            'assassin', 'assassins you control'
        ], 'Assassinos', 'Tribal'),

        ('Monks', 'monks', [
            'monk', 'monks you control'
        ], 'Monges', 'Tribal'),

        ('Druids', 'druids', [
            'druid', 'druids you control'
        ], 'Druidas', 'Tribal'),

        ('Artificers', 'artificers', [
            'artificer', 'artificers you control'
        ], 'Artificers', 'Tribal'),

        # === Tribais - Elfos/Fadas ===
        ('Elves', 'elves', [
            'elf', 'elves you control', 'elf token', 'elf creature'
        ], 'Elfos', 'Tribal'),

        ('Faeries', 'faeries', [
            'faerie', 'faeries you control', 'faerie token'
        ], 'Fadas', 'Tribal'),

        # === Tribais - Monstros Pequenos ===
        ('Goblins', 'goblins', [
            'goblin', 'goblins you control', 'goblin token'
        ], 'Goblins', 'Tribal'),

        ('Kobolds', 'kobolds', [
            'kobold', 'kobolds you control'
        ], 'Kobolds', 'Tribal'),

        ('Rats', 'rats', [
            'rat', 'rats you control', 'rat token'
        ], 'Ratos', 'Tribal'),

        ('Squirrels', 'squirrels', [
            'squirrel', 'squirrels you control', 'squirrel token'
        ], 'Esquilos', 'Tribal'),

        # === Tribais - Mortos-Vivos ===
        ('Zombies', 'zombies', [
            'zombie', 'zombies you control', 'zombie token', 'decayed'
        ], 'Zumbis', 'Tribal'),

        ('Vampires', 'vampires', [
            'vampire', 'vampires you control', 'blood token'
        ], 'Vampiros', 'Tribal'),

        ('Skeletons', 'skeletons', [
            'skeleton', 'skeletons you control'
        ], 'Esqueletos', 'Tribal'),

        ('Spirits', 'spirits', [
            'spirit', 'spirits you control', 'spirit token', 'soulshift'
        ], 'Espiritos', 'Tribal'),

        ('Horrors', 'horrors', [
            'horror', 'horrors you control'
        ], 'Horrores', 'Tribal'),

        # === Tribais - Bestas/Criaturas ===
        ('Beasts', 'beasts', [
            'beast', 'beasts you control', 'beast token'
        ], 'Bestas', 'Tribal'),

        ('Cats', 'cats', [
            'cat', 'cats you control', 'cat token'
        ], 'Gatos', 'Tribal'),

        ('Dogs', 'dogs', [
            'dog', 'dogs you control', 'dog token', 'hound'
        ], 'Cachorros', 'Tribal'),

        ('Wolves', 'wolves', [
            'wolf', 'wolves you control', 'wolf token', 'werewolf'
        ], 'Lobos', 'Tribal'),

        ('Bears', 'bears', [
            'bear', 'bears you control', 'bear token'
        ], 'Ursos', 'Tribal'),

        ('Birds', 'birds', [
            'bird', 'birds you control', 'bird token', 'flying creature'
        ], 'Passaros', 'Tribal'),

        ('Snakes', 'snakes', [
            'snake', 'snakes you control', 'snake token'
        ], 'Serpentes', 'Tribal'),

        ('Spiders', 'spiders', [
            'spider', 'spiders you control', 'reach'
        ], 'Aranhas', 'Tribal'),

        ('Insects', 'insects', [
            'insect', 'insects you control', 'insect token'
        ], 'Insetos', 'Tribal'),

        # === Tribais - Aquaticos ===
        ('Merfolk', 'merfolk', [
            'merfolk', 'merfolk you control', 'islandwalk'
        ], 'Tritoes', 'Tribal'),

        ('Fish', 'fish', [
            'fish', 'fishes you control', 'kraken', 'leviathan', 'octopus', 'serpent'
        ], 'Peixes e criaturas marinhas', 'Tribal'),

        ('Crabs', 'crabs', [
            'crab', 'crabs you control'
        ], 'Caranguejos', 'Tribal'),

        # === Tribais - Grandes Criaturas ===
        ('Dragons', 'dragons', [
            'dragon', 'dragons you control', 'dragon token'
        ], 'Dragoes', 'Tribal'),

        ('Angels', 'angels', [
            'angel', 'angels you control', 'angel token'
        ], 'Anjos', 'Tribal'),

        ('Demons', 'demons', [
            'demon', 'demons you control', 'demon token'
        ], 'Demonios', 'Tribal'),

        ('Giants', 'giants', [
            'giant', 'giants you control'
        ], 'Gigantes', 'Tribal'),

        ('Hydras', 'hydras', [
            'hydra', 'hydras you control', 'x +1/+1 counters'
        ], 'Hidras', 'Tribal'),

        ('Wurms', 'wurms', [
            'wurm', 'wurms you control', 'wurm token'
        ], 'Vermes gigantes', 'Tribal'),

        # === Tribais - Dinossauros/Prehistoricos ===
        ('Dinosaurs', 'dinosaurs', [
            'dinosaur', 'dinosaurs you control', 'enrage'
        ], 'Dinossauros', 'Tribal'),

        # === Tribais - Elementais ===
        ('Elementals', 'elementals', [
            'elemental', 'elementals you control', 'elemental token', 'evoke'
        ], 'Elementais', 'Tribal'),

        ('Phoenixes', 'phoenixes', [
            'phoenix', 'phoenixes you control', 'return .* from .* graveyard'
        ], 'Fenix', 'Tribal'),

        # === Tribais - Arvores/Plantas ===
        ('Treefolk', 'treefolk', [
            'treefolk', 'treefolk you control'
        ], 'Homens-arvore', 'Tribal'),

        ('Plants', 'plants', [
            'plant', 'plants you control', 'saproling'
        ], 'Plantas e Saprolings', 'Tribal'),

        ('Fungus', 'fungus', [
            'fungus', 'fungi you control', 'saproling', 'spore counter'
        ], 'Fungos', 'Tribal'),

        # === Tribais - Construtos ===
        ('Golems', 'golems', [
            'golem', 'golems you control'
        ], 'Golems', 'Tribal'),

        ('Constructs', 'constructs', [
            'construct', 'constructs you control', 'artifact creature'
        ], 'Construtos', 'Tribal'),

        ('Thopters', 'thopters', [
            'thopter', 'thopters you control', 'thopter token'
        ], 'Thopters', 'Tribal'),

        ('Myrs', 'myrs', [
            'myr', 'myrs you control', 'myr token'
        ], 'Myrs', 'Tribal'),

        # === Tribais - Especiais ===
        ('Slivers', 'slivers', [
            'sliver', 'slivers you control', 'all slivers'
        ], 'Fractius', 'Tribal'),

        ('Eldrazi', 'eldrazi', [
            'eldrazi', 'colorless creature', 'annihilator', 'spawn', 'scion'
        ], 'Eldrazi', 'Tribal'),

        ('Phyrexians', 'phyrexians', [
            'phyrexian', 'compleated', 'toxic', 'corrupted', 'oil counter'
        ], 'Phyrexianos', 'Tribal'),

        ('Changelings', 'changelings', [
            'changeling', 'all creature types', 'is every creature type'
        ], 'Metamorfos (todas tribos)', 'Tribal'),

        ('Allies', 'allies', [
            'ally', 'allies you control', 'rally'
        ], 'Aliados', 'Tribal'),

        ('Party', 'party', [
            'full party', 'cleric, rogue, warrior, and wizard', 'party has'
        ], 'Party (Clerico, Ladino, Guerreiro, Mago)', 'Tribal'),

        # === Artefatos ===
        ('Equipment', 'equipment', [
            'equipment', 'equip', 'equipped creature', 'attach', 'living weapon',
            'reconfigure', 'for mirrodin'
        ], 'Equipamentos', 'Artefatos'),

        ('Artifact Creatures', 'artifact_creatures', [
            'artifact creature', 'artifacts you control', 'metalcraft', 'affinity',
            'improvise', 'modular', 'fabricate'
        ], 'Criaturas artefato', 'Artefatos'),

        ('Vehicles', 'vehicles', [
            'vehicle', 'crew', 'vehicles you control'
        ], 'Veiculos', 'Artefatos'),

        ('Treasures', 'treasures', [
            'treasure', 'treasure token', 'create a treasure'
        ], 'Tesouros', 'Artefatos'),

        ('Clues', 'clues', [
            'clue', 'clue token', 'investigate'
        ], 'Pistas', 'Artefatos'),

        ('Food', 'food', [
            'food', 'food token', 'create a food'
        ], 'Comida', 'Artefatos'),

        ('Blood Tokens', 'blood_tokens', [
            'blood token', 'create a blood'
        ], 'Tokens de sangue', 'Artefatos'),

        ('Powerstones', 'powerstones', [
            'powerstone', 'powerstone token'
        ], 'Pedras de poder', 'Artefatos'),

        ('Maps', 'maps', [
            'map token', 'create a map'
        ], 'Mapas', 'Artefatos'),

        # === Encantamentos ===
        ('Enchantress', 'enchantress', [
            'enchantment', 'constellation', 'whenever an enchantment',
            'enchantments you control'
        ], 'Sinergias com encantamentos', 'Encantamentos'),

        ('Auras', 'auras', [
            'aura', 'enchant creature', 'enchanted creature', 'bestow', 'totem armor'
        ], 'Auras', 'Encantamentos'),

        ('Sagas', 'sagas', [
            'saga', 'lore counter', 'chapter'
        ], 'Sagas', 'Encantamentos'),

        ('Curses', 'curses', [
            'curse', 'enchant player', 'cursed player'
        ], 'Maldicoes', 'Encantamentos'),

        ('Shrines', 'shrines', [
            'shrine', 'shrines you control'
        ], 'Santuarios', 'Encantamentos'),

        ('Rooms', 'rooms', [
            'room', 'unlock', 'door'
        ], 'Salas (Duskmourn)', 'Encantamentos'),

        # === Tokens/Aggro ===
        ('Token Generation', 'tokens', [
            'create a', 'creature token', 'populate', 'tokens you control'
        ], 'Geracao de tokens', 'Tokens'),

        ('Going Wide', 'go_wide', [
            'creatures you control get', 'for each creature you control',
            'creatures you control have', 'anthem'
        ], 'Muitas criaturas (Go Wide)', 'Tokens'),

        ('Convoke', 'convoke', [
            'convoke', 'tap an untapped creature'
        ], 'Convoke', 'Tokens'),

        # === Cemiterio ===
        ('Reanimator', 'reanimator', [
            'return .* from .* graveyard', 'graveyard to the battlefield',
            'reanimate', 'unearth', 'embalm', 'eternalize'
        ], 'Reanimar criaturas', 'Cemiterio'),

        ('Self-Mill', 'selfmill', [
            'mill', 'cards into your graveyard', 'dredge', 'surveil'
        ], 'Encher o cemiterio', 'Cemiterio'),

        ('Flashback', 'flashback', [
            'flashback', 'escape', 'retrace', 'aftermath', 'jumpstart',
            'cast .* from .* graveyard'
        ], 'Lancar do cemiterio', 'Cemiterio'),

        ('Delve', 'delve', [
            'delve', 'exile .* from your graveyard'
        ], 'Delve', 'Cemiterio'),

        # === Combate ===
        ('Extra Combat', 'extra_combat', [
            'additional combat', 'extra combat phase', 'untap all creatures'
        ], 'Fases de combate extras', 'Combate'),

        ('Double Strike', 'double_strike', [
            'double strike', 'first strike'
        ], 'Golpe duplo/primeiro', 'Combate'),

        ('Evasion', 'evasion', [
            'flying', 'trample', 'menace', 'fear', 'intimidate', 'shadow',
            "can't be blocked", 'unblockable'
        ], 'Evasao', 'Combate'),

        ('Voltron', 'voltron', [
            'equipped creature', 'enchanted creature gets', 'commander damage',
            'hexproof', 'indestructible', 'protection from'
        ], 'Voltron (1 criatura grande)', 'Combate'),

        ('Attack Triggers', 'attack_triggers', [
            'whenever .* attacks', 'attacking creature', 'attack each combat',
            'attack with', 'myriad', 'battle cry'
        ], 'Triggers de ataque', 'Combate'),

        # === Mana/Ramp ===
        ('Mana Ramp', 'ramp', [
            'search your library for .* land', 'put .* land .* onto the battlefield',
            'add one mana of any', 'land onto the battlefield'
        ], 'Acelerar mana', 'Mana'),

        ('Mana Dorks', 'mana_dorks', [
            '{t}: add', 'add one mana', 'tap .* add'
        ], 'Criaturas que dao mana', 'Mana'),

        ('Lands Matter', 'lands_matter', [
            'landfall', 'whenever a land enters', 'lands you control',
            'play an additional land', 'land creature'
        ], 'Sinergias com terrenos', 'Mana'),

        ('Land Destruction', 'land_destruction', [
            'destroy target land', 'sacrifice a land', 'land an opponent controls'
        ], 'Destruir terrenos', 'Mana'),

        # === Magicas ===
        ('Spellslinger', 'spellslinger', [
            'instant or sorcery', 'whenever you cast .* instant', 'magecraft',
            'prowess', 'storm'
        ], 'Magicas (Spellslinger)', 'Magicas'),

        ('Cantrips', 'cantrips', [
            'draw a card', 'scry', 'look at the top'
        ], 'Cantrips', 'Magicas'),

        ('Counterspells', 'counterspells', [
            'counter target spell', 'counter target'
        ], 'Anular magicas', 'Magicas'),

        ('Burn', 'burn', [
            'deals .* damage to any target', 'deals .* damage to each',
            'damage to target creature or player'
        ], 'Burn (dano direto)', 'Magicas'),

        ('Copy Spells', 'copy_spells', [
            'copy target', 'copy that spell', 'cast a copy'
        ], 'Copiar magicas', 'Magicas'),

        # === Vida ===
        ('Lifegain', 'lifegain', [
            'gain .* life', 'whenever you gain life', 'lifelink'
        ], 'Ganho de vida', 'Vida'),

        ('Life Drain', 'drain', [
            'each opponent loses', 'lose life and you gain', 'extort'
        ], 'Drenar vida', 'Vida'),

        ('Life Matters', 'life_matters', [
            'life total', 'pay .* life', 'your life total is'
        ], 'Usar vida como recurso', 'Vida'),

        # === Sacrificio ===
        ('Sacrifice', 'sacrifice', [
            'sacrifice a creature', 'whenever .* dies', 'when .* dies'
        ], 'Sacrificar criaturas', 'Sacrificio'),

        ('Aristocrats', 'aristocrats', [
            'whenever a creature you control dies', 'each opponent loses 1 life',
            'blood artist'
        ], 'Aristocrats', 'Sacrificio'),

        ('Treasure Sac', 'treasure_sac', [
            'sacrifice a treasure', 'sacrifice an artifact'
        ], 'Sacrificar artefatos', 'Sacrificio'),

        # === Compra/Descarte ===
        ('Draw Matters', 'draw_matters', [
            'whenever you draw', 'draw a card', 'no maximum hand size',
            'for each card you\'ve drawn'
        ], 'Sinergias de compra', 'Compra'),

        ('Discard Matters', 'discard_matters', [
            'discard', 'madness', 'whenever you discard', 'hellbent'
        ], 'Sinergias de descarte', 'Compra'),

        ('Wheels', 'wheels', [
            'each player discards', 'draw seven', 'wheel'
        ], 'Rodas (Wheel)', 'Compra'),

        ('Looting', 'looting', [
            'draw .* then discard', 'discard .* then draw', 'cycling', 'rummage'
        ], 'Looting/Rummaging', 'Compra'),

        # === Controle ===
        ('Removal', 'removal', [
            'destroy target', 'exile target', 'destroy all creatures'
        ], 'Remocao', 'Controle'),

        ('Theft', 'theft', [
            'gain control of target', 'control of target', 'exchange control'
        ], 'Roubar permanentes', 'Controle'),

        ('Blink', 'blink', [
            'exile .* return .* to the battlefield', 'flicker',
            'enters the battlefield'
        ], 'Piscar criaturas', 'Controle'),

        ('Stax', 'stax', [
            "can't .* more than", "opponents can't", 'costs .* more',
            'each player can only'
        ], 'Stax (restringir oponentes)', 'Controle'),

        ('Pillowfort', 'pillowfort', [
            "can't attack you", "can't be attacked", 'propaganda',
            'ghostly prison'
        ], 'Pillowfort (protecao)', 'Controle'),

        # === Especiais ===
        ('Planeswalkers', 'planeswalkers', [
            'planeswalker', 'loyalty', 'planeswalkers you control'
        ], 'Planeswalkers', 'Especiais'),

        ('Copy/Clone', 'copy', [
            'copy of', 'clone', 'becomes a copy', "that's a copy"
        ], 'Copiar criaturas', 'Especiais'),

        ('Transform', 'transform', [
            'transform', 'daybound', 'nightbound', 'disturb'
        ], 'Transformar', 'Especiais'),

        ('Cascade', 'cascade', [
            'cascade', 'discover', 'cast .* without paying'
        ], 'Cascade/Discover', 'Especiais'),

        ('Extra Turns', 'extra_turns', [
            'extra turn', 'additional turn', 'take an extra turn'
        ], 'Turnos extras', 'Especiais'),

        ('Topdeck Matters', 'topdeck', [
            'top of your library', 'look at the top', 'miracle', 'hideaway'
        ], 'Topo do deck', 'Especiais'),

        ('X Spells', 'x_spells', [
            'where x is', 'pay x', 'x damage', 'x +1/+1 counters'
        ], 'Magicas com X', 'Especiais'),

        ('Modal', 'modal', [
            'choose one', 'choose two', 'choose any number', 'entwine'
        ], 'Magicas modais', 'Especiais'),

        ('Monarch', 'monarch', [
            'monarch', 'become the monarch', 'you are the monarch'
        ], 'Monarca', 'Especiais'),

        ('Initiative', 'initiative', [
            'initiative', 'take the initiative', 'undercity'
        ], 'Iniciativa/Undercity', 'Especiais'),

        ('Dungeons', 'dungeons', [
            'venture into', 'dungeon', 'completed a dungeon'
        ], 'Dungeons', 'Especiais'),
    ]

    # Categorias para organizacao
    CATEGORIES = [
        ('Contadores', 'Temas com marcadores'),
        ('Tribal', 'Sinergias tribais'),
        ('Artefatos', 'Equipamentos, veiculos e tokens'),
        ('Encantamentos', 'Auras, sagas e encantress'),
        ('Tokens', 'Geracao e sinergias com tokens'),
        ('Cemiterio', 'Usar o cemiterio como recurso'),
        ('Combate', 'Estrategias de combate'),
        ('Mana', 'Aceleracao e sinergias de terreno'),
        ('Magicas', 'Spellslinger e instantes/feiticos'),
        ('Vida', 'Ganho e dreno de vida'),
        ('Sacrificio', 'Aristocrats e morte'),
        ('Compra', 'Compra e descarte de cartas'),
        ('Planeswalkers', 'Superfriends'),
        ('Controle', 'Remocao e controle do jogo'),
        ('Especiais', 'Mecanicas especiais'),
    ]

    def get_player_context(self, request):
        """Helper para obter jogador atual da sessao/tab"""
        from accounts.views import get_current_player, get_tab_id
        return {
            'player': get_current_player(request),
            'tab_id': get_tab_id(request)
        }

    def get_color_identity_display(self, color_identity):
        """Retorna nome legivel da identidade de cor"""
        if not color_identity:
            return 'Incolor'

        colors = color_identity.split(',')
        color_names = {
            'W': 'Branco', 'U': 'Azul', 'B': 'Preto',
            'R': 'Vermelho', 'G': 'Verde'
        }

        combos = {
            frozenset(['W', 'U']): 'Azorius',
            frozenset(['U', 'B']): 'Dimir',
            frozenset(['B', 'R']): 'Rakdos',
            frozenset(['R', 'G']): 'Gruul',
            frozenset(['G', 'W']): 'Selesnya',
            frozenset(['W', 'B']): 'Orzhov',
            frozenset(['U', 'R']): 'Izzet',
            frozenset(['B', 'G']): 'Golgari',
            frozenset(['R', 'W']): 'Boros',
            frozenset(['G', 'U']): 'Simic',
            frozenset(['W', 'U', 'B']): 'Esper',
            frozenset(['U', 'B', 'R']): 'Grixis',
            frozenset(['B', 'R', 'G']): 'Jund',
            frozenset(['R', 'G', 'W']): 'Naya',
            frozenset(['G', 'W', 'U']): 'Bant',
            frozenset(['W', 'B', 'G']): 'Abzan',
            frozenset(['U', 'R', 'W']): 'Jeskai',
            frozenset(['B', 'G', 'U']): 'Sultai',
            frozenset(['R', 'W', 'B']): 'Mardu',
            frozenset(['G', 'U', 'R']): 'Temur',
            frozenset(['W', 'U', 'B', 'R', 'G']): '5 Cores',
        }

        color_set = frozenset(colors)
        if color_set in combos:
            return combos[color_set]

        return ', '.join(color_names.get(c, c) for c in colors)

    # Padroes de alta prioridade que indicam forte relevancia para o tema
    HIGH_PRIORITY_PATTERNS = {
        # Contadores
        'energy': ['energy counter', '{e}', 'energy you have', 'pay {e}'],
        'plus_counters': ['+1/+1 counter', 'proliferate', 'modular', 'evolve', 'adapt'],
        'minus_counters': ['-1/-1 counter', 'wither', 'persist'],
        'poison': ['poison counter', 'toxic', 'infect', 'corrupted'],
        'charge': ['charge counter', 'storage counter'],
        'oil': ['oil counter', 'compleated'],
        'experience': ['experience counter'],

        # Tipos de carta
        'artifacts': ['artifact creature', 'artifacts you control', 'artifact enters', 'noncreature artifact'],
        'equipment': ['equipped creature', 'equip {', 'attach', 'equipment you control'],
        'enchantments': ['enchantments you control', 'enchantment creature', 'constellation', 'aura'],
        'vehicles': ['vehicle', 'crew', 'crewed'],
        'planeswalkers': ['planeswalker', 'loyalty counter', 'loyalty ability'],

        # Zones e recursos
        'tokens': ['create a token', 'token creature', 'populate', 'tokens you control'],
        'graveyard': ['from your graveyard', 'graveyard to the battlefield', 'mill', 'flashback', 'unearth'],
        'sacrifice': ['sacrifice a creature', 'whenever you sacrifice', 'when this creature dies', 'death trigger'],
        'lifegain': ['whenever you gain life', 'lifelink', 'you gain life equal', 'pay life'],
        'discard': ['discard a card', 'whenever you discard', 'madness', 'hellbent'],
        'draw': ['draw a card', 'whenever you draw', 'draw two', 'cards in hand'],
        'landfall': ['landfall', 'land enters', 'whenever a land'],
        'ramp': ['search your library for a land', 'add {', 'mana of any color'],

        # Estrategias
        'spellslinger': ['instant or sorcery', 'magecraft', 'storm', 'prowess', 'cast from exile'],
        'blink': ['exile, then return', 'flicker', 'enters the battlefield', 'etb'],
        'reanimator': ['return target creature', 'graveyard to the battlefield', 'reanimate'],
        'voltron': ['equipped creature', 'enchanted creature', 'aura', 'commander damage'],
        'aristocrats': ['whenever a creature dies', 'sacrifice a creature', 'blood artist'],
        'control': ['counter target', 'destroy target', 'exile target'],
        'aggro': ['haste', 'first strike', 'double strike', 'trample'],

        # Tribais populares (alta prioridade para nomes no type_line)
        'elves': ['elf', 'elves you control', 'elf creature'],
        'goblins': ['goblin', 'goblins you control', 'goblin creature'],
        'zombies': ['zombie', 'zombies you control', 'zombie creature'],
        'vampires': ['vampire', 'vampires you control', 'blood token'],
        'dragons': ['dragon', 'dragons you control', 'dragon creature'],
        'angels': ['angel', 'angels you control', 'angel creature'],
        'demons': ['demon', 'demons you control', 'demon creature'],
        'merfolk': ['merfolk', 'merfolk you control', 'islandwalk'],
        'pirates': ['pirate', 'pirates you control', 'treasure token'],
        'dinosaurs': ['dinosaur', 'dinosaurs you control', 'enrage'],
        'slivers': ['sliver', 'slivers you control', 'all slivers'],
        'humans': ['human', 'humans you control', 'human creature'],
        'wizards': ['wizard', 'wizards you control', 'wizard creature'],
        'soldiers': ['soldier', 'soldiers you control', 'soldier token'],
        'spirits': ['spirit', 'spirits you control', 'soulshift'],
    }

    # Palavras que indicam que NAO e relevante (falsos positivos)
    NEGATIVE_PATTERNS = {
        'energy': ['synergy', 'synergies'],  # "synergy" contem "nergy"
        'counter': ['counterattack', 'counterspell', 'counter target spell'],  # para themes de +1/+1
        'elf': ['shelf', 'self', 'itself', 'yourself', 'himself', 'herself'],  # evitar matches falsos
        'rat': ['rate', 'rated', 'rating', 'pirate'],  # pirate contem "rat"
        'cat': ['locate', 'dedicated', 'replicate', 'syndicate'],  # evitar matches falsos
        'ant': ['giant', 'instant', 'enchant', 'want', 'plant'],  # para insect tribal
    }

    # Sinergias entre temas (bonus quando multiplos temas combinam bem)
    THEME_SYNERGIES = {
        # Contadores
        ('plus_counters', 'poison'): 5,  # proliferate combina
        ('plus_counters', 'charge'): 4,
        ('plus_counters', 'oil'): 4,
        ('plus_counters', 'experience'): 4,

        # Artefatos
        ('artifacts', 'equipment'): 5,
        ('artifacts', 'vehicles'): 5,
        ('artifacts', 'tokens'): 4,  # thopters, servos
        ('equipment', 'voltron'): 6,

        # Criaturas e morte
        ('tokens', 'sacrifice'): 6,
        ('tokens', 'aristocrats'): 6,
        ('graveyard', 'sacrifice'): 5,
        ('graveyard', 'zombies'): 5,
        ('graveyard', 'reanimator'): 6,
        ('sacrifice', 'aristocrats'): 6,

        # Vida
        ('lifegain', 'vampires'): 5,
        ('lifegain', 'angels'): 4,

        # Spells
        ('spellslinger', 'wizards'): 5,
        ('spellslinger', 'draw'): 4,
        ('spellslinger', 'control'): 4,

        # Tribais especificos
        ('energy', 'artifacts'): 4,
        ('plus_counters', 'elves'): 4,
        ('tokens', 'elves'): 4,
        ('tokens', 'goblins'): 4,
        ('pirates', 'tokens'): 4,  # treasures
        ('dinosaurs', 'plus_counters'): 4,  # enrage + counters
        ('zombies', 'tokens'): 4,
        ('spirits', 'blink'): 5,

        # Lands
        ('landfall', 'ramp'): 5,
        ('landfall', 'tokens'): 4,
    }

    RESULT_LIMIT = 100
    # Quantas candidatas sao pontuadas: as mais usadas que passam nos filtros
    CANDIDATE_LIMIT = 3000

    _theme_plans = {}

    @classmethod
    def theme_plan(cls, theme_id):
        """O que conferir numa carta para um tema, preparado uma vez (limpar os padroes
        a cada carta era o que mais pesava na pontuacao)."""
        plan = cls._theme_plans.get(theme_id)
        if plan is not None:
            return plan
        import re

        plan = {
            'negatives': [pattern for key, patterns in cls.NEGATIVE_PATTERNS.items() if key in theme_id
                          for pattern in patterns],
            'high': [pattern.lower() for pattern in cls.HIGH_PRIORITY_PATTERNS.get(theme_id, [])],
            'patterns': [],   # (texto limpo, regex de palavra inteira ou None)
            'tribal': None,
            'found': False,
        }
        for theme_name, tid, patterns, desc, cat in cls.DECK_THEMES:
            if tid != theme_id:
                continue
            plan['found'] = True
            for pattern in patterns:
                # Limpar pattern - manter texto e simbolos de mana
                clean_pattern = pattern.replace('.*', ' ').replace('\\+', '+').replace('\\', '')
                clean_pattern = re.sub(r'[^a-zA-Z0-9\s\'/+-{}]', '', clean_pattern).strip().lower()

                # Exigir pelo menos 4 chars ou simbolo de mana
                if len(clean_pattern) < 4 and '{' not in clean_pattern:
                    continue

                # Palavra curta sozinha: so vale como palavra inteira, para evitar
                # pedacos de palavras longas. Frases e palavras longas casam direto.
                whole_word = None
                if len(clean_pattern.split()) == 1 and len(clean_pattern) < 6:
                    whole_word = re.compile(r'\b' + re.escape(clean_pattern) + r'\b')
                plan['patterns'].append((clean_pattern, whole_word))
            if cat == 'Tribal':
                # Tipo da criatura a partir do theme_id (sem o 's' do plural)
                plan['tribal'] = re.compile(r'\b' + re.escape(theme_id.rstrip('s')) + r'\b', re.IGNORECASE)
            break
        cls._theme_plans[theme_id] = plan
        return plan

    def calculate_theme_score(self, card, theme_ids):
        """Calcula pontuacao de relevancia de uma carta para os temas selecionados"""
        if not theme_ids:
            return 0

        oracle = (card.oracle_text or '').lower()
        type_line = (card.type_line or '').lower()
        name = (card.name or '').lower()

        total_score = 0
        themes_matched = []

        for theme_id in theme_ids:
            theme_score = 0
            patterns_matched = 0
            high_priority_matched = False
            plan = self.theme_plan(theme_id)

            # Padroes negativos anulam o tema para esta carta
            if plan['found'] and not any(pattern in oracle for pattern in plan['negatives']):
                # Padroes de alta prioridade valem muito mais
                for pattern in plan['high']:
                    if pattern in oracle or pattern in type_line:
                        theme_score += 8
                        high_priority_matched = True
                        patterns_matched += 1

                for clean_pattern, whole_word in plan['patterns']:
                    if whole_word is not None:
                        in_oracle = whole_word.search(oracle)
                        in_type = whole_word.search(type_line)
                    else:
                        in_oracle = clean_pattern in oracle
                        in_type = clean_pattern in type_line
                    if in_oracle:
                        theme_score += 3
                        patterns_matched += 1
                    if in_type:
                        theme_score += 5  # Type line match vale mais (tribais)
                        patterns_matched += 1

                    # Bonus para match no nome (carta dedicada ao tema)
                    if clean_pattern in name:
                        theme_score += 4
                        patterns_matched += 1

                # Categoria tribal: bonus se a carta e uma criatura do tipo
                if plan['tribal'] is not None and plan['tribal'].search(type_line):
                    theme_score += 6
                    patterns_matched += 1

            # Bonus por ter multiplos patterns matched do mesmo tema
            if patterns_matched >= 3:
                theme_score += patterns_matched * 3
            elif patterns_matched >= 2:
                theme_score += patterns_matched * 2

            # Bonus grande se deu match em padrao de alta prioridade
            if high_priority_matched:
                theme_score += 5

            if theme_score > 0:
                themes_matched.append(theme_id)
                total_score += theme_score

        # Bonus para cartas que combinam multiplos temas
        if len(themes_matched) > 1:
            total_score += len(themes_matched) * 10

            # Verificar sinergias especificas entre temas
            for (t1, t2), bonus in self.THEME_SYNERGIES.items():
                if t1 in themes_matched and t2 in themes_matched:
                    total_score += bonus

        # Bonus por tipo de carta relevante
        card_type_bonus = 0
        if 'creature' in type_line:
            # Criaturas sao geralmente mais relevantes para tribais
            if any(tid in themes_matched for tid in ['humans', 'elves', 'goblins', 'zombies',
                   'vampires', 'soldiers', 'warriors', 'wizards', 'dragons', 'angels',
                   'demons', 'pirates', 'dinosaurs', 'merfolk', 'spirits']):
                card_type_bonus += 3
        if 'artifact' in type_line:
            if any(tid in themes_matched for tid in ['artifacts', 'equipment', 'vehicles', 'energy']):
                card_type_bonus += 3
        if 'enchantment' in type_line:
            if any(tid in themes_matched for tid in ['enchantments', 'auras']):
                card_type_bonus += 3
        if 'instant' in type_line or 'sorcery' in type_line:
            if 'spellslinger' in themes_matched:
                card_type_bonus += 3

        total_score += card_type_bonus

        return total_score

    def get_theme_patterns(self, theme_id):
        """Retorna patterns de um tema"""
        for name, tid, patterns, desc, cat in self.DECK_THEMES:
            if tid == theme_id:
                return patterns
        return []

    def get(self, request):
        import re

        context = self.get_player_context(request)

        # Filtros
        filters = {
            'search': request.GET.get('q', '').strip(),
            'colors': request.GET.getlist('color'),
            'color_mode': request.GET.get('color_mode', 'at_most'),
            'themes': request.GET.getlist('theme'),
            'card_type': request.GET.get('card_type', ''),
            # Numero invalido na URL fica vazio e o filtro e ignorado
            'cmc_min': number_text(request.GET.get('cmc_min')),
            'cmc_max': number_text(request.GET.get('cmc_max')),
            'rarity': [r for r in request.GET.getlist('rarity') if r in RARITIES],
            'order': request.GET.get('order', 'relevance'),  # Default para relevancia
            'dir': request.GET.get('dir', 'desc'),
        }

        # Base query - excluir basic lands e tokens. Uma impressao por carta: a
        # principal entra mais abaixo, em printings.most_used
        queryset = Card.objects.exclude(
            type_line__icontains='Basic Land'
        ).exclude(
            type_line__icontains='Token'
        )

        # Filtro por nome/texto
        if filters['search']:
            queryset = queryset.filter(
                Q(name__icontains=filters['search']) |
                Q(oracle_text__icontains=filters['search']) |
                Q(type_line__icontains=filters['search']) |
                portugues.name_q(filters['search']) | portugues.text_q(filters['search'])
            )

        # Filtro de cores (para commander identity)
        if filters['colors']:
            color_list = [c for c in filters['colors'] if c != 'C']

            if 'C' in filters['colors']:
                # Colorless - sem identidade de cor
                queryset = queryset.filter(
                    Q(color_identity='') | Q(color_identity__isnull=True)
                )
            elif filters['color_mode'] == 'exact':
                color_str = ','.join(sorted(color_list))
                queryset = queryset.filter(color_identity=color_str)
            elif filters['color_mode'] == 'at_most':
                # Exclui cores nao selecionadas - para caber na identidade do comandante
                all_colors = {'W', 'U', 'B', 'R', 'G'}
                excluded = all_colors - set(color_list)
                for c in excluded:
                    queryset = queryset.exclude(color_identity__icontains=c)
            else:
                # Inclui essas cores
                for c in color_list:
                    queryset = queryset.filter(color_identity__icontains=c)

        # Filtro por tipo de carta
        if filters['card_type']:
            queryset = queryset.filter(type_line__icontains=filters['card_type'])

        # CMC
        if filters['cmc_min']:
            queryset = queryset.filter(cmc__gte=float(filters['cmc_min']))
        if filters['cmc_max']:
            queryset = queryset.filter(cmc__lte=float(filters['cmc_max']))

        # Raridade
        if filters['rarity']:
            queryset = queryset.filter(rarity__in=filters['rarity'])

        # Filtro por temas/arquetipos - busca precisa
        if filters['themes']:
            # Lista de todas as tribos para buscar em type_line
            tribal_themes = [
                'humans', 'soldiers', 'warriors', 'knights', 'clerics', 'rogues', 'wizards',
                'shamans', 'pirates', 'ninjas', 'samurai', 'assassins', 'monks', 'druids',
                'artificers', 'elves', 'faeries', 'goblins', 'kobolds', 'rats', 'squirrels',
                'zombies', 'vampires', 'skeletons', 'spirits', 'horrors', 'beasts', 'cats',
                'dogs', 'wolves', 'bears', 'birds', 'snakes', 'spiders', 'insects', 'merfolk',
                'fish', 'crabs', 'dragons', 'angels', 'demons', 'giants', 'hydras', 'wurms',
                'dinosaurs', 'elementals', 'phoenixes', 'treefolk', 'plants', 'fungus',
                'golems', 'constructs', 'thopters', 'myrs', 'slivers', 'eldrazi', 'phyrexians',
                'changelings', 'allies'
            ]

            # Mapeamento de singular para tema tribal
            tribal_singular = {
                'humans': 'human', 'soldiers': 'soldier', 'warriors': 'warrior',
                'knights': 'knight', 'clerics': 'cleric', 'rogues': 'rogue',
                'wizards': 'wizard', 'shamans': 'shaman', 'pirates': 'pirate',
                'ninjas': 'ninja', 'assassins': 'assassin', 'monks': 'monk',
                'druids': 'druid', 'artificers': 'artificer', 'elves': 'elf',
                'faeries': 'faerie', 'goblins': 'goblin', 'kobolds': 'kobold',
                'rats': 'rat', 'squirrels': 'squirrel', 'zombies': 'zombie',
                'vampires': 'vampire', 'skeletons': 'skeleton', 'spirits': 'spirit',
                'horrors': 'horror', 'beasts': 'beast', 'cats': 'cat', 'dogs': 'dog',
                'wolves': 'wolf', 'bears': 'bear', 'birds': 'bird', 'snakes': 'snake',
                'spiders': 'spider', 'insects': 'insect', 'merfolk': 'merfolk',
                'dragons': 'dragon', 'angels': 'angel', 'demons': 'demon',
                'giants': 'giant', 'hydras': 'hydra', 'wurms': 'wurm',
                'dinosaurs': 'dinosaur', 'elementals': 'elemental', 'phoenixes': 'phoenix',
                'treefolk': 'treefolk', 'plants': 'plant', 'fungus': 'fungus',
                'golems': 'golem', 'constructs': 'construct', 'thopters': 'thopter',
                'myrs': 'myr', 'slivers': 'sliver', 'eldrazi': 'eldrazi',
                'phyrexians': 'phyrexian', 'changelings': 'changeling', 'allies': 'ally',
            }

            # Construir query para cada tema
            theme_q = Q()

            for theme_id in filters['themes']:
                patterns = self.get_theme_patterns(theme_id)
                theme_specific_q = Q()

                # Para tribais, adicionar busca no type_line pelo tipo singular
                if theme_id in tribal_themes:
                    singular = tribal_singular.get(theme_id, theme_id.rstrip('s'))
                    theme_specific_q |= Q(type_line__icontains=singular)

                # Adicionar padroes de alta prioridade primeiro
                if theme_id in self.HIGH_PRIORITY_PATTERNS:
                    for hp in self.HIGH_PRIORITY_PATTERNS[theme_id]:
                        hp_clean = hp.replace('.*', ' ').replace('\\+', '+').replace('\\', '')
                        hp_clean = re.sub(r'[^a-zA-Z0-9\s\'/+-{}]', '', hp_clean).strip()
                        if hp_clean and (len(hp_clean) >= 3 or '{' in hp_clean):
                            theme_specific_q |= Q(oracle_text__icontains=hp_clean)
                            if theme_id in tribal_themes:
                                theme_specific_q |= Q(type_line__icontains=hp_clean)

                for pattern in patterns:
                    # Limpar pattern para busca SQL - manter texto util e simbolos de mana {X}
                    simple = pattern.replace('.*', ' ').replace('\\+', '+').replace('\\', '')
                    # Preservar {E}, {W}, {U}, etc - sao simbolos de mana importantes
                    simple = re.sub(r'[^a-zA-Z0-9\s\'/+-{}]', '', simple).strip()

                    # Exigir pelo menos 4 caracteres para evitar falsos positivos
                    # Ou se for um simbolo de mana especifico como {E}
                    if simple and (len(simple) >= 4 or '{' in simple):
                        # Buscar no oracle_text
                        theme_specific_q |= Q(oracle_text__icontains=simple)

                        # Para tribais, buscar tambem no type_line
                        if theme_id in tribal_themes:
                            theme_specific_q |= Q(type_line__icontains=simple)

                if theme_specific_q:
                    theme_q |= theme_specific_q

            if theme_q:
                queryset = queryset.filter(theme_q)

        reverse = filters['dir'] == 'desc'
        if not filters['themes']:
            # Sem tema nao ha o que pontuar: o banco ordena e corta. "Mais relevantes"
            # aqui sao as mais usadas (antes eram as primeiras do alfabeto).
            if filters['order'] == 'cmc':
                ordering = [F('cmc').desc() if reverse else F('cmc').asc(), *printings.POPULAR]
            elif filters['order'] == 'name':
                ordering = [Lower('name').desc() if reverse else Lower('name').asc(), 'id']
            else:
                ordering = list(printings.POPULAR)
            ids = printings.primaries(queryset).order_by(*ordering).values_list('id', flat=True)[:self.RESULT_LIMIT]
            cards = printings.fetch(ids)
        else:
            # Com tema: pontua as mais usadas entre as que passaram nos filtros (antes
            # eram as 500 primeiras do alfabeto)
            scored_cards = []
            for position, card in enumerate(printings.most_used(queryset, self.CANDIDATE_LIMIT)):
                score = self.calculate_theme_score(card, filters['themes'])

                # Bonus por ter oracle text relevante (cartas com mais texto geralmente sao mais sinergicas)
                if card.oracle_text:
                    text_len = len(card.oracle_text)
                    if text_len > 100:
                        score += 2  # Texto longo = mais efeitos
                    elif text_len > 50:
                        score += 1

                # Penalidade para vanilla creatures (sem habilidades)
                if card.oracle_text is None or len(card.oracle_text.strip()) == 0:
                    if 'creature' in (card.type_line or '').lower():
                        score -= 3  # Vanilla creature sem sinergia

                scored_cards.append({'card': card, 'score': score, 'position': position})

            # Remover falsos positivos: score minimo dinamico pelo numero de temas
            # 1 tema = minimo 5, 2 temas = minimo 8, etc.
            min_score = 5 + (len(filters['themes']) - 1) * 3
            scored_cards = [sc for sc in scored_cards if sc['score'] >= min_score]

            # Ordenacao (no empate, a mais usada primeiro)
            if filters['order'] == 'cmc':
                scored_cards.sort(key=lambda x: (x['card'].cmc or 0, x['card'].name.lower()), reverse=reverse)
            elif filters['order'] == 'name':
                scored_cards.sort(key=lambda x: x['card'].name.lower(), reverse=reverse)
            else:
                scored_cards.sort(key=lambda x: (-x['score'], x['position']))

            # Limitar resultado final e so entao buscar as linhas completas
            cards = printings.fetch(sc['card'].id for sc in scored_cards[:self.RESULT_LIMIT])

        # Organizar temas por categoria
        themes_by_category = {}
        for name, tid, patterns, desc, cat in self.DECK_THEMES:
            if cat not in themes_by_category:
                themes_by_category[cat] = []
            themes_by_category[cat].append({
                'name': name,
                'id': tid,
                'description': desc,
                'selected': tid in filters['themes'],
            })

        context.update({
            'cards': portugues.dress(cards),
            'filters': filters,
            'total_found': len(cards),
            'maybe': [] if cards else typo.links(request, 'q'),
            'themes_by_category': themes_by_category,
            'categories': self.CATEGORIES,
            'card_types': [
                ('', 'Todos'),
                ('Creature', 'Criaturas'),
                ('Instant', 'Instantaneas'),
                ('Sorcery', 'Feiticos'),
                ('Artifact', 'Artefatos'),
                ('Enchantment', 'Encantamentos'),
                ('Planeswalker', 'Planeswalkers'),
                ('Land', 'Terrenos'),
            ],
        })

        return render(request, 'cards/archetype_finder.html', context)
