from django.views.generic import ListView, DetailView
from django.views import View
from django.db.models import Q, Count, F
from django.db.models.functions import Lower
from django.http import JsonResponse
from django.shortcuts import render, get_object_or_404
from . import printings
from .models import Card


class CardListView(ListView):
    """View simples de listagem de cards (legado)"""
    model = Card
    template_name = 'cards/card_list.html'
    context_object_name = 'cards'
    paginate_by = 50

    def get_queryset(self):
        queryset = Card.objects.all()

        search = self.request.GET.get('search', '').strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) |
                Q(oracle_text__icontains=search) |
                Q(type_line__icontains=search)
            )

        color = self.request.GET.get('color', '').strip().upper()
        if color:
            queryset = queryset.filter(colors__icontains=color)

        set_code = self.request.GET.get('set', '').strip().lower()
        if set_code:
            queryset = queryset.filter(set_code=set_code)

        rarity = self.request.GET.get('rarity', '').strip().lower()
        if rarity:
            queryset = queryset.filter(rarity=rarity)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['search'] = self.request.GET.get('search', '')
        context['color'] = self.request.GET.get('color', '')
        context['set'] = self.request.GET.get('set', '')
        context['rarity'] = self.request.GET.get('rarity', '')
        context['total_cards'] = Card.objects.count()
        return context


class CardCatalogView(ListView):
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
        'power': F('power'),
        'toughness': F('toughness'),
        'rarity': F('rarity'),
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
            return [first, 'name', 'id']
        field = self.ORDER_FIELDS[order]
        return [field.desc() if direction == 'desc' else field.asc(), *printings.POPULAR]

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
                Q(oracle_text__icontains=search)
            )

        # Filtro de cores - multiplas cores
        colors = self.request.GET.getlist('color')
        filtered = filtered or bool(colors)
        color_mode = self.request.GET.get('color_mode', 'include')  # include, exact, at_most

        if colors:
            if color_mode == 'exact':
                # Exatamente essas cores
                color_str = ','.join(sorted(colors))
                queryset = queryset.filter(color_identity=color_str)
            elif color_mode == 'at_most':
                # No maximo essas cores (pode ser subset)
                for card in queryset:
                    card_colors = set(card.color_identity.split(',')) if card.color_identity else set()
                    allowed = set(colors)
                    if not card_colors.issubset(allowed):
                        queryset = queryset.exclude(id=card.id)
            else:
                # Inclui essas cores (default)
                for c in colors:
                    queryset = queryset.filter(color_identity__icontains=c)

        # Filtro colorless
        if 'C' in colors or self.request.GET.get('colorless'):
            filtered = True
            queryset = queryset.filter(Q(color_identity='') | Q(color_identity__isnull=True))

        # Filtro de tipo
        card_type = self.request.GET.get('type', '').strip()
        if card_type:
            queryset = queryset.filter(type_line__icontains=card_type)

        # Filtro de subtipo
        subtype = self.request.GET.get('subtype', '').strip()
        if subtype:
            queryset = queryset.filter(type_line__icontains=subtype)

        # Filtro de CMC (custo de mana convertido)
        cmc_min = self.request.GET.get('cmc_min', '').strip()
        cmc_max = self.request.GET.get('cmc_max', '').strip()
        if cmc_min:
            queryset = queryset.filter(cmc__gte=float(cmc_min))
        if cmc_max:
            queryset = queryset.filter(cmc__lte=float(cmc_max))

        # Filtro de poder (para criaturas)
        power_min = self.request.GET.get('power_min', '').strip()
        power_max = self.request.GET.get('power_max', '').strip()
        if power_min:
            try:
                queryset = queryset.filter(power__gte=str(int(power_min)))
            except ValueError:
                pass
        if power_max:
            try:
                queryset = queryset.filter(power__lte=str(int(power_max)))
            except ValueError:
                pass

        # Filtro de resistencia (para criaturas)
        tough_min = self.request.GET.get('tough_min', '').strip()
        tough_max = self.request.GET.get('tough_max', '').strip()
        if tough_min:
            try:
                queryset = queryset.filter(toughness__gte=str(int(tough_min)))
            except ValueError:
                pass
        if tough_max:
            try:
                queryset = queryset.filter(toughness__lte=str(int(tough_max)))
            except ValueError:
                pass

        # Busca no texto do oracle (keywords)
        oracle_text = self.request.GET.get('oracle', '').strip()
        if oracle_text:
            queryset = queryset.filter(oracle_text__icontains=oracle_text)

        filtered = filtered or bool(
            card_type or subtype or cmc_min or cmc_max or power_min or power_max
            or tough_min or tough_max or oracle_text
        )

        # Raridade e colecao mudam de impressao para impressao: a carta aparece se
        # alguma impressao dela passa, mostrada por essa impressao
        rarities = [r for r in self.request.GET.getlist('rarity') if r]
        set_code = self.request.GET.get('set', '').strip().lower()

        self.facts = printings.facts()
        return printings.card_list(
            queryset.order_by(*self.get_ordering()),
            set_code=set_code, rarities=rarities, filtered=filtered, known=self.facts,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # O perfil da barra de navegacao vem do context processor de accounts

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
        context['color_mode'] = self.request.GET.get('color_mode', 'include')
        context['selected_type'] = self.request.GET.get('type', '')
        context['selected_subtype'] = self.request.GET.get('subtype', '')
        context['cmc_min'] = self.request.GET.get('cmc_min', '')
        context['cmc_max'] = self.request.GET.get('cmc_max', '')
        context['power_min'] = self.request.GET.get('power_min', '')
        context['power_max'] = self.request.GET.get('power_max', '')
        context['tough_min'] = self.request.GET.get('tough_min', '')
        context['tough_max'] = self.request.GET.get('tough_max', '')
        context['selected_rarities'] = self.request.GET.getlist('rarity')
        context['selected_set'] = self.request.GET.get('set', '')
        context['oracle'] = self.request.GET.get('oracle', '')
        context['order'], context['dir'] = self.get_order()
        context['view_mode'] = self.request.GET.get('view', 'grid')

        # Estatisticas (a contagem do resultado e a do paginador: nao repete a consulta)
        facts = self.facts
        context['total_cards'] = facts['cards']
        context['total_prints'] = facts['prints']
        context['result_count'] = context['paginator'].count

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


class CardDetailView(View):
    """Pagina de detalhes de um card individual"""

    def get(self, request, card_id=None, card_name=None):
        from accounts.views import get_current_player, get_tab_id

        player = get_current_player(request)
        tab_id = get_tab_id(request)

        if card_id:
            card = get_object_or_404(Card, id=card_id)
        elif card_name:
            # Busca por nome (pode ter multiplas versoes)
            card = Card.objects.filter(name__iexact=card_name).first()
            if not card:
                # Tenta busca parcial
                card = Card.objects.filter(name__icontains=card_name).first()
            if not card:
                from django.http import Http404
                raise Http404("Card nao encontrado")
        else:
            from django.http import Http404
            raise Http404("Card nao especificado")

        # Outras versoes do mesmo card (reprints)
        other_versions = Card.objects.filter(name=card.name).exclude(id=card.id).order_by('-set_code')[:10]

        # As cartas relacionadas chegam depois, por CardRelatedView (a pagina abre sem esperar por elas)

        # Decks que usam este card
        from decks.models import DeckCard
        decks_using = DeckCard.objects.filter(card=card, deck__is_archived=False).select_related('deck', 'deck__owner', 'deck__commander')[:10]

        # Verificar legalidade (simplificado - baseado em se o card existe)
        formats_legal = {
            'Commander': True,  # Assumindo que todos sao legais em commander
            'Vintage': True,
            'Legacy': True,
            'Modern': card.set_code.lower() not in ['lea', 'leb', 'arn', 'atq', 'leg', 'drk', 'fem', 'hml'],
            'Standard': False,  # Seria necessario verificar rotacao
        }

        context = {
            'card': card,
            'other_versions': other_versions,
            'decks_using': decks_using,
            'formats_legal': formats_legal,
            'player': player,
            'tab_id': tab_id,
        }

        return render(request, 'cards/card_detail.html', context)


class CardRelatedView(View):
    """Cartas relacionadas a uma carta, em JSON. A pagina da carta busca isto depois de abrir."""

    def get(self, request, card_id):
        card = get_object_or_404(Card.objects.only('id', 'name'), id=card_id)
        try:
            from .related import related
            data = related(card)
        except Exception:  # noqa: BLE001 - a pagina da carta segue inteira sem esta secao
            import logging
            logging.getLogger(__name__).exception('Falha ao montar as cartas relacionadas de %s', card_id)
            return JsonResponse({'state': 'error'}, status=500)
        return JsonResponse(data)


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
            return JsonResponse({'results': [{
                'id': entry['id'], 'name': entry['name'], 'mana_cost': entry['mana_cost'],
                'type_line': entry['type_line'], 'image_small': (entry['image'] or '').replace('/normal/', '/small/'),
                'color_identity': entry['identity'],
            } for entry in commanders.suggest(q)]})

        # Uma linha por nome (as impressoes repetem), comecando pelos nomes que
        # abrem com o texto e, entre eles, pelas cartas mais jogadas
        results, seen = [], set()
        for lookup in ('name__istartswith', 'name__icontains'):
            rows = Card.objects.filter(**{lookup: q}).exclude(name__startswith='A-').order_by(
                F('edhrec_rank').asc(nulls_last=True), 'name', 'is_variant', '-released_at',
            ).values('id', 'name', 'mana_cost', 'type_line', 'image_small')[:400]
            for row in rows:
                faces = row['name'].split(' // ')
                if len(faces) == 2 and faces[0] == faces[1]:
                    row['name'] = faces[0]  # carta reversivel
                if row['name'] in seen:
                    continue
                seen.add(row['name'])
                results.append(row)
                if len(results) >= 15:
                    break
            if len(results) >= 15:
                break
        return JsonResponse({'results': results})


class RandomCardView(View):
    """Retorna um card aleatorio"""

    def get(self, request):
        card = Card.objects.order_by('?').first()
        if card:
            from django.shortcuts import redirect
            return redirect('card_detail', card_id=card.id)
        return JsonResponse({'error': 'Nenhum card encontrado'})


class CardAssistantView(View):
    """Assistente para encontrar cards similares baseado em mecanicas, tipo, cores, etc."""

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

    def extract_mechanics(self, oracle_text):
        """Extrai mecanicas do texto do oracle com seus pesos"""
        import re
        if not oracle_text:
            return {}

        text = oracle_text.lower()
        found_mechanics = {}  # nome -> peso

        for mechanic_name, patterns, weight in self.MECHANIC_KEYWORDS:
            for pattern in patterns:
                if re.search(pattern, text, re.IGNORECASE):
                    found_mechanics[mechanic_name] = weight
                    break

        return found_mechanics

    def extract_keywords(self, oracle_text):
        """Extrai keywords especificas de MTG que nao estao nas mecanicas principais"""
        # Keywords que indicam estrategias/archetypes especificos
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

        if not oracle_text:
            return set()

        text = oracle_text.lower()
        found = set()
        for kw in KEYWORDS:
            if kw in text:
                found.add(kw)
        return found

    def calculate_similarity(self, reference_card, candidate_card, filters):
        """Calcula score de similaridade entre duas cartas"""
        score = 0
        reasons = []

        # 1. Mecanicas do oracle text (peso baseado na especificidade da mecanica)
        ref_mechanics = self.extract_mechanics(reference_card.oracle_text)
        cand_mechanics = self.extract_mechanics(candidate_card.oracle_text)

        # Calcular overlap com pesos
        mechanic_overlap = set(ref_mechanics.keys()) & set(cand_mechanics.keys())
        if mechanic_overlap:
            # Somar os pesos das mecanicas compartilhadas (usar o menor peso entre os dois)
            mechanic_score = sum(min(ref_mechanics[m], cand_mechanics[m]) for m in mechanic_overlap)
            score += min(mechanic_score, 60)  # Cap em 60 pontos

            # Mostrar as mecanicas mais importantes (com maior peso)
            sorted_mechanics = sorted(mechanic_overlap, key=lambda m: ref_mechanics[m], reverse=True)[:3]
            mechanic_names = [m.replace('_', ' ') for m in sorted_mechanics]
            reasons.append(f"Mecanicas: {', '.join(mechanic_names)}")

        # 2. Keywords de MTG (peso baixo - 15 pontos max, ja que mecanicas cobrem muito)
        ref_keywords = self.extract_keywords(reference_card.oracle_text)
        cand_keywords = self.extract_keywords(candidate_card.oracle_text)
        keyword_overlap = ref_keywords & cand_keywords
        if keyword_overlap:
            kw_score = len(keyword_overlap) * 3
            score += min(kw_score, 15)
            if len(reasons) < 2:  # So mostrar se nao tiver muitas mecanicas
                reasons.append(f"Keywords: {', '.join(list(keyword_overlap)[:2])}")

        # 3. Cor identity (peso medio - 15 pontos)
        ref_colors = set(reference_card.color_identity.split(',')) if reference_card.color_identity else set()
        cand_colors = set(candidate_card.color_identity.split(',')) if candidate_card.color_identity else set()
        color_overlap = ref_colors & cand_colors
        if ref_colors and cand_colors:
            if ref_colors == cand_colors:
                score += 15
                reasons.append("Cores identicas")
            elif color_overlap:
                score += len(color_overlap) * 5
                reasons.append(f"Cores em comum: {', '.join(color_overlap)}")

        # 4. Tipo de carta (peso medio - 15 pontos)
        ref_types = set(reference_card.type_line.lower().split()) if reference_card.type_line else set()
        cand_types = set(candidate_card.type_line.lower().split()) if candidate_card.type_line else set()

        # Tipos principais
        main_types = {'creature', 'instant', 'sorcery', 'enchantment', 'artifact', 'planeswalker', 'land'}
        ref_main = ref_types & main_types
        cand_main = cand_types & main_types

        if ref_main == cand_main:
            score += 10
            reasons.append(f"Mesmo tipo: {' '.join(ref_main)}")
        elif ref_main & cand_main:
            score += 5

        # Subtipos
        ref_subtypes = ref_types - main_types - {'legendary', '—', '-'}
        cand_subtypes = cand_types - main_types - {'legendary', '—', '-'}
        subtype_overlap = ref_subtypes & cand_subtypes
        if subtype_overlap:
            score += min(len(subtype_overlap) * 3, 5)
            reasons.append(f"Subtipos: {', '.join(list(subtype_overlap)[:2])}")

        # 5. CMC similar (peso baixo - 5 pontos)
        if abs(reference_card.cmc - candidate_card.cmc) <= 1:
            score += 5
        elif abs(reference_card.cmc - candidate_card.cmc) <= 2:
            score += 2

        # 6. Power/Toughness similar para criaturas (peso baixo - 5 pontos)
        if reference_card.power and candidate_card.power:
            try:
                ref_power = int(reference_card.power) if reference_card.power.isdigit() else 0
                cand_power = int(candidate_card.power) if candidate_card.power.isdigit() else 0
                if abs(ref_power - cand_power) <= 1:
                    score += 3
            except:
                pass

        if reference_card.toughness and candidate_card.toughness:
            try:
                ref_tough = int(reference_card.toughness) if reference_card.toughness.isdigit() else 0
                cand_tough = int(candidate_card.toughness) if candidate_card.toughness.isdigit() else 0
                if abs(ref_tough - cand_tough) <= 1:
                    score += 2
            except:
                pass

        # 7. Texto oracle similar (palavras chave especificas)
        if reference_card.oracle_text and candidate_card.oracle_text:
            ref_words = set(reference_card.oracle_text.lower().split())
            cand_words = set(candidate_card.oracle_text.lower().split())
            # Palavras significativas (excluir comuns)
            ignore = {'the', 'a', 'an', 'to', 'of', 'and', 'or', 'is', 'it', 'if', 'that', 'this', 'you', 'your'}
            ref_words = ref_words - ignore
            cand_words = cand_words - ignore
            overlap = len(ref_words & cand_words)
            if overlap > 5:
                score += min(overlap // 2, 10)

        return score, reasons

    def get(self, request):
        context = self.get_player_context(request)

        # Parametros de busca
        similar_to = request.GET.get('similar_to', '').strip()
        selected_card = None
        similar_cards = []

        # Filtros opcionais
        filters = {
            'colors': request.GET.getlist('color'),
            'type': request.GET.get('type', '').strip(),
            'subtype': request.GET.get('subtype', '').strip(),
            'cmc_min': request.GET.get('cmc_min', ''),
            'cmc_max': request.GET.get('cmc_max', ''),
            'power_min': request.GET.get('power_min', ''),
            'power_max': request.GET.get('power_max', ''),
            'rarity': request.GET.getlist('rarity'),
            'oracle': request.GET.get('oracle', '').strip(),
            'exclude_colors': request.GET.getlist('exclude_color'),
        }

        if similar_to:
            # Buscar o card de referencia
            # Nome exato primeiro; as versoes digitais "A-..." (Alchemy) ficam por ultimo
            selected_card = (
                Card.objects.filter(name__iexact=similar_to).first()
                or Card.objects.filter(name__icontains=similar_to).exclude(name__startswith='A-').first()
                or Card.objects.filter(name__icontains=similar_to).first()
            )

            if selected_card:
                # Buscar cards candidatos (excluindo o proprio e duplicatas por nome)
                # Usar distinct no nome para evitar multiplas versoes da mesma carta
                from django.db.models import Min

                # Pegar apenas um ID por nome de carta (o menor, que geralmente e a versao original)
                unique_card_ids = Card.objects.exclude(
                    name=selected_card.name
                ).values('name').annotate(
                    first_id=Min('id')
                ).values_list('first_id', flat=True)

                queryset = Card.objects.filter(id__in=unique_card_ids)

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

                if filters['power_min']:
                    queryset = queryset.filter(power__gte=filters['power_min'])
                if filters['power_max']:
                    queryset = queryset.filter(power__lte=filters['power_max'])

                if filters['rarity']:
                    queryset = queryset.filter(rarity__in=filters['rarity'])

                if filters['oracle']:
                    queryset = queryset.filter(oracle_text__icontains=filters['oracle'])

                # Limitar para processamento
                candidates = queryset[:3000]

                # Calcular similaridade
                scored_cards = []
                seen_names = set()  # Backup para garantir unicidade

                for card in candidates:
                    # Pular se ja vimos essa carta (backup de seguranca)
                    if card.name in seen_names:
                        continue
                    seen_names.add(card.name)

                    score, reasons = self.calculate_similarity(selected_card, card, filters)
                    if score > 10:  # Threshold minimo para incluir mais cartas
                        scored_cards.append({
                            'card': card,
                            'score': score,
                            'reasons': reasons
                        })

                # Ordenar por score
                scored_cards.sort(key=lambda x: x['score'], reverse=True)
                similar_cards = scored_cards[:48]  # Top 48

        context.update({
            'similar_to': similar_to,
            'selected_card': selected_card,
            'similar_cards': similar_cards,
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

        index = commanders.get_index()
        filters = commanders.parse_filters(request.GET)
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

    def calculate_theme_score(self, card, theme_ids):
        """Calcula pontuacao de relevancia de uma carta para os temas selecionados"""
        import re

        if not theme_ids:
            return 0

        oracle = (card.oracle_text or '').lower()
        type_line = (card.type_line or '').lower()
        name = (card.name or '').lower()
        keywords = (card.keywords or '').lower() if hasattr(card, 'keywords') and card.keywords else ''

        # Texto combinado para busca
        full_text = f"{oracle} {type_line} {name} {keywords}"

        total_score = 0
        themes_matched = []
        matched_patterns_detail = {}

        for theme_id in theme_ids:
            theme_score = 0
            patterns_matched = 0
            high_priority_matched = False

            for theme_name, tid, patterns, desc, cat in self.DECK_THEMES:
                if tid == theme_id:
                    # Verificar padroes negativos primeiro
                    has_negative = False
                    for neg_key, neg_patterns in self.NEGATIVE_PATTERNS.items():
                        if neg_key in theme_id:
                            for neg_pat in neg_patterns:
                                if neg_pat in oracle:
                                    has_negative = True
                                    break

                    if has_negative:
                        continue

                    # Verificar padroes de alta prioridade
                    if theme_id in self.HIGH_PRIORITY_PATTERNS:
                        for hp in self.HIGH_PRIORITY_PATTERNS[theme_id]:
                            hp_lower = hp.lower()
                            if hp_lower in oracle or hp_lower in type_line:
                                theme_score += 8  # Alta prioridade vale muito mais
                                high_priority_matched = True
                                patterns_matched += 1

                    for pattern in patterns:
                        # Limpar pattern - manter texto e simbolos de mana
                        clean_pattern = pattern.replace('.*', ' ').replace('\\+', '+').replace('\\', '')
                        clean_pattern = re.sub(r'[^a-zA-Z0-9\s\'/+-{}]', '', clean_pattern).strip().lower()

                        # Exigir pelo menos 4 chars ou simbolo de mana
                        if len(clean_pattern) < 4 and '{' not in clean_pattern:
                            continue

                        # Usar word boundary para evitar matches parciais em palavras longas
                        # Mas permitir matches em frases compostas
                        pattern_words = clean_pattern.split()

                        # Para patterns de uma palavra, usar match mais estrito
                        if len(pattern_words) == 1 and len(clean_pattern) < 6:
                            # Palavra curta - verificar se e palavra completa
                            word_pattern = r'\b' + re.escape(clean_pattern) + r'\b'
                            if re.search(word_pattern, oracle):
                                theme_score += 3
                                patterns_matched += 1
                            if re.search(word_pattern, type_line):
                                theme_score += 5  # Type line match vale mais
                                patterns_matched += 1
                        else:
                            # Frase ou palavra longa - match normal
                            if clean_pattern in oracle:
                                theme_score += 3
                                patterns_matched += 1
                            if clean_pattern in type_line:
                                theme_score += 5  # Type line match vale mais (tribais)
                                patterns_matched += 1

                        # Bonus para match no nome (carta dedicada ao tema)
                        if clean_pattern in name:
                            theme_score += 4
                            patterns_matched += 1

                    # Verificar categoria tribal - bonus se tipo da criatura bate
                    if cat == 'Tribal':
                        # Extrair tipo da criatura do theme_id
                        creature_type = theme_id.rstrip('s')  # Remove 's' plural
                        type_pattern = r'\b' + re.escape(creature_type) + r'\b'
                        if re.search(type_pattern, type_line, re.IGNORECASE):
                            theme_score += 6  # E uma criatura do tipo tribal!
                            patterns_matched += 1

                    break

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
                matched_patterns_detail[theme_id] = patterns_matched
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
        from django.db.models import Min
        import re

        context = self.get_player_context(request)

        # Filtros
        filters = {
            'search': request.GET.get('q', '').strip(),
            'colors': request.GET.getlist('color'),
            'color_mode': request.GET.get('color_mode', 'at_most'),
            'themes': request.GET.getlist('theme'),
            'card_type': request.GET.get('card_type', ''),
            'cmc_min': request.GET.get('cmc_min', ''),
            'cmc_max': request.GET.get('cmc_max', ''),
            'rarity': request.GET.getlist('rarity'),
            'order': request.GET.get('order', 'relevance'),  # Default para relevancia
            'dir': request.GET.get('dir', 'desc'),
        }

        # Base query - excluir basic lands e tokens
        queryset = Card.objects.exclude(
            type_line__icontains='Basic Land'
        ).exclude(
            type_line__icontains='Token'
        )

        # Deduplicar por nome (pegar versao mais recente)
        unique_ids = queryset.values('name').annotate(
            first_id=Min('id')
        ).values_list('first_id', flat=True)

        queryset = Card.objects.filter(id__in=unique_ids)

        # Filtro por nome/texto
        if filters['search']:
            queryset = queryset.filter(
                Q(name__icontains=filters['search']) |
                Q(oracle_text__icontains=filters['search']) |
                Q(type_line__icontains=filters['search'])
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

        # Obter cartas e calcular scores
        # Limitar busca inicial para performance
        cards_raw = list(queryset[:500])

        # Calcular score de relevancia para cada carta
        scored_cards = []
        for card in cards_raw:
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

            scored_cards.append({
                'card': card,
                'score': score
            })

        # Ordenacao
        if filters['order'] == 'relevance' and filters['themes']:
            # Ordenar por relevancia (score descendente)
            scored_cards.sort(key=lambda x: (-x['score'], x['card'].name))
        elif filters['order'] == 'cmc':
            reverse = filters['dir'] == 'desc'
            scored_cards.sort(key=lambda x: (x['card'].cmc or 0, x['card'].name), reverse=reverse)
        elif filters['order'] == 'name':
            reverse = filters['dir'] == 'desc'
            scored_cards.sort(key=lambda x: x['card'].name, reverse=reverse)
        else:
            # Default: relevancia se tiver temas, senao nome
            if filters['themes']:
                scored_cards.sort(key=lambda x: (-x['score'], x['card'].name))
            else:
                scored_cards.sort(key=lambda x: x['card'].name)

        # Filtrar cartas com score baixo se temas foram selecionados (remover falsos positivos)
        if filters['themes']:
            # Score minimo dinamico baseado no numero de temas selecionados
            # 1 tema = minimo 5, 2 temas = minimo 8, etc.
            min_score = 5 + (len(filters['themes']) - 1) * 3
            scored_cards = [sc for sc in scored_cards if sc['score'] >= min_score]

        # Limitar resultado final
        cards = [sc['card'] for sc in scored_cards[:100]]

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
            'cards': cards,
            'filters': filters,
            'total_found': len(cards),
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
