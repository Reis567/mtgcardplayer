import gzip
import json
import requests
import tempfile
import os
from django.core.management.base import BaseCommand
from django.db import reset_queries, transaction
from cards.models import Card


# Campos regravados quando a carta ja existe no banco
UPDATE_FIELDS = [
    'name', 'mana_cost', 'cmc', 'type_line', 'oracle_text', 'colors',
    'color_identity', 'set_code', 'set_name', 'rarity',
    'image_small', 'image_normal', 'image_large',
    'power', 'toughness', 'loyalty', 'layout',
    'back_face_name', 'back_face_mana_cost', 'back_face_type_line',
    'back_face_oracle_text', 'back_face_power', 'back_face_toughness',
    'back_face_loyalty', 'back_face_image_small', 'back_face_image_normal',
    'back_face_image_large',
    'oracle_id', 'released_at', 'edhrec_rank', 'commander_legal', 'keywords',
    'price_usd', 'game_changer', 'digital', 'is_variant',
    'booster', 'collector_number', 'set_type',   # DRAFT
]

VARIANT_FRAME_EFFECTS = {'showcase', 'extendedart', 'etched', 'inverted', 'shatteredglass', 'textless'}
VARIANT_SET_TYPES = {'memorabilia', 'promo', 'box', 'masterpiece', 'from_the_vault', 'spellbook', 'premium_deck', 'minigame'}


def _price(prices):
    for key in ('usd', 'usd_foil', 'usd_etched'):
        value = (prices or {}).get(key)
        if value:
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
    return None


def _is_variant(card_data):
    return bool(
        card_data.get('promo') or card_data.get('full_art') or card_data.get('textless')
        or card_data.get('oversized') or card_data.get('variation')
        or card_data.get('border_color') == 'borderless'
        or card_data.get('set_type') in VARIANT_SET_TYPES
        or VARIANT_FRAME_EFFECTS.intersection(card_data.get('frame_effects') or [])
        or card_data.get('lang', 'en') != 'en'
    )


class Command(BaseCommand):
    help = 'Importa cartas do Scryfall Bulk Data (otimizado para baixa memoria)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--batch-size',
            type=int,
            default=500,
            help='Tamanho do batch para bulk_create (default: 500)'
        )
        parser.add_argument(
            '--clear',
            action='store_true',
            help='Limpa todas as cartas antes de importar'
        )
        parser.add_argument(
            '--file',
            help='Usa um arquivo bulk JSON ja baixado em vez de baixar do Scryfall'
        )
        parser.add_argument(
            '--no-update',
            action='store_true',
            help='So insere cartas novas, sem atualizar as que ja existem'
        )
        parser.add_argument(
            '--keep-missing',
            action='store_true',
            help='Nao remove as cartas que deixaram de existir no Scryfall'
        )

    def handle(self, *args, **options):
        batch_size = options['batch_size']
        self._update_existing = not options['no_update']
        self._pending_updates = []
        self._updated = 0
        self._keep_missing = options['keep_missing']
        self._seen = set()

        if options['clear']:
            self.stdout.write('Limpando cartas existentes...')
            Card.objects.all().delete()

        if options['file']:
            self._import_file(options['file'], batch_size)
            return

        self.stdout.write('Buscando URL do bulk data...')

        headers = {
            'User-Agent': 'MTGCardsApp/1.0',
            'Accept': 'application/json'
        }

        response = requests.get(
            'https://api.scryfall.com/bulk-data',
            headers=headers,
            timeout=60
        )
        response.raise_for_status()
        bulk_data = response.json()

        # O Scryfall publica o bulk como JSON Lines compactado (jsonl_download_uri).
        # download_uri (um unico array JSON) e o formato antigo.
        download_url = None
        for item in bulk_data['data']:
            if item['type'] == 'default_cards':
                download_url = item.get('jsonl_download_uri') or item.get('download_uri')
                break

        if not download_url:
            self.stderr.write(self.style.ERROR('Nao foi possivel encontrar o bulk data'))
            return

        self.stdout.write(f'Baixando bulk data de: {download_url}')
        self.stdout.write('Isso pode demorar alguns minutos...')

        # Baixar para arquivo temporario em vez de carregar tudo na memoria
        with tempfile.NamedTemporaryFile(mode='wb', suffix='.bulk', delete=False) as tmp_file:
            tmp_path = tmp_file.name
            response = requests.get(download_url, headers=headers, stream=True, timeout=120)
            response.raise_for_status()

            downloaded = 0
            for chunk in response.iter_content(chunk_size=65536):
                if chunk:
                    tmp_file.write(chunk)
                    downloaded += len(chunk)

            self.stdout.write(f'Download completo: {downloaded // (1024*1024)} MB')

        try:
            self._import_file(tmp_path, batch_size)
        finally:
            # Limpar arquivo temporario
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
                self.stdout.write('Arquivo temporario removido.')

    def _import_file(self, path, batch_size):
        self.stdout.write('Processando cartas (streaming)...')

        # scryfall_id -> pk, para inserir as novas e atualizar as que ja existem
        self.stdout.write('Carregando IDs existentes...')
        existing_ids = dict(Card.objects.values_list('scryfall_id', 'pk'))
        self.stdout.write(f'IDs existentes carregados: {len(existing_ids)}')

        cards_to_create = []
        processed = 0
        inserted = 0
        skipped = 0

        for card_data in self._iter_cards(path):
            result = self._process_card(card_data, existing_ids)
            processed += 1

            if result == 'skip':
                skipped += 1
            elif result != 'update':
                cards_to_create.append(result)

            if len(cards_to_create) >= batch_size:
                Card.objects.bulk_create(cards_to_create, ignore_conflicts=True)
                inserted += len(cards_to_create)
                cards_to_create = []

            if processed % 10000 == 0:
                self.stdout.write(
                    f'Processadas {processed} cartas, inseridas {inserted}, '
                    f'atualizadas {self._updated}...'
                )

        # Inserir cartas restantes
        if cards_to_create:
            Card.objects.bulk_create(cards_to_create, ignore_conflicts=True)
            inserted += len(cards_to_create)

        self._flush_updates()

        if not self._keep_missing:
            self._remove_missing(existing_ids)

        # Uma impressao por carta e a principal (a que o catalogo mostra). Cartas novas
        # entram sem a marca, e uma principal pode ter sido removida: recalcula tudo.
        # Uma falha aqui nao desfaz o import; o comando pode ser rodado depois.
        try:
            from cards.printings import recompute_primary

            marks = recompute_primary()
            self.stdout.write(
                f'Impressoes principais: {marks["cards"]} cartas '
                f'(marcadas {marks["marked"]}, desmarcadas {marks["cleared"]})'
            )
        except Exception as error:  # noqa: BLE001
            self.stdout.write(self.style.WARNING(
                f'Impressoes principais nao recalculadas ({error}). Rode: manage.py mark_primary_cards'
            ))

        total_in_db = Card.objects.count()
        self.stdout.write(
            self.style.SUCCESS(
                f'Importacao concluida! Processadas: {processed}, '
                f'Inseridas: {inserted}, Atualizadas: {self._updated}, '
                f'Puladas: {skipped}, Total no banco: {total_in_db}'
            )
        )

        # Indices derivados (comandantes e sinergia). Uma falha aqui nao desfaz o import:
        # o site remonta sozinho em segundo plano quando percebe o catalogo novo.
        try:
            from django.core.management import call_command

            call_command('build_card_index', stdout=self.stdout)
        except Exception as error:  # noqa: BLE001
            self.stdout.write(self.style.WARNING(f'Indices nao remontados ({error}). Rode: manage.py build_card_index'))

        # DRAFT: colecoes, anos, tribos e fichas de draft saem do catalogo novo
        try:
            call_command('build_draft_catalog', stdout=self.stdout)
        except Exception as error:  # noqa: BLE001
            self.stdout.write(self.style.WARNING(f'Catalogo do draft nao remontado ({error}). Rode: manage.py build_draft_catalog'))

    @staticmethod
    def _open(path, mode):
        """Abre o arquivo, descompactando se for gzip (detectado pelo conteudo)."""
        with open(path, 'rb') as f:
            is_gzip = f.read(2) == b'\x1f\x8b'
        opener = gzip.open if is_gzip else open
        if 'b' in mode:
            return opener(path, mode)
        return opener(path, mode, encoding='utf-8')

    def _iter_cards(self, path):
        """Gera um dict por carta, sem carregar o arquivo inteiro na memoria.

        Aceita JSON Lines (formato atual do Scryfall) ou um array JSON
        (formato antigo), compactados com gzip ou nao.
        """
        with self._open(path, 'rt') as f:
            first_char = f.read(1)
            while first_char and first_char in ' \n\r\t\ufeff':
                first_char = f.read(1)

        if first_char == '{':
            self.stdout.write('Formato JSON Lines...')
            with self._open(path, 'rt') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        yield json.loads(line)
            return

        try:
            import ijson
        except ImportError:
            ijson = None

        if ijson:
            self.stdout.write('Usando ijson para parsing incremental...')
            with self._open(path, 'rb') as f:
                yield from ijson.items(f, 'item')
            return

        self.stdout.write('ijson nao disponivel, usando metodo alternativo...')
        self.stdout.write('(Para melhor performance, instale: pip install ijson)')

        # Metodo alternativo: separar os objetos do array caractere a caractere
        with self._open(path, 'rt') as f:
            buffer = ''
            depth = 0
            in_string = False
            escape = False

            while True:
                chunk = f.read(65536)  # 64KB por vez
                if not chunk:
                    break

                for char in chunk:
                    if escape:
                        buffer += char
                        escape = False
                        continue

                    if char == '\\' and in_string:
                        buffer += char
                        escape = True
                        continue

                    if char == '"':
                        in_string = not in_string
                        buffer += char
                        continue

                    if in_string:
                        buffer += char
                        continue

                    if char == '{':
                        depth += 1
                        buffer += char
                    elif char == '}':
                        depth -= 1
                        buffer += char
                        if depth == 0 and buffer.strip():
                            # Objeto completo
                            try:
                                yield json.loads(buffer.strip())
                            except json.JSONDecodeError:
                                pass
                            buffer = ''
                    elif depth > 0:
                        buffer += char

    def _flush_updates(self):
        if not self._pending_updates:
            return
        with transaction.atomic():
            Card.objects.bulk_update(self._pending_updates, UPDATE_FIELDS)
        reset_queries()      # com DEBUG ligado o Django guarda o texto de cada consulta: seriam centenas de MB aqui
        self._updated += len(self._pending_updates)
        self._pending_updates = []
        if self._updated % 10000 < 500:
            self.stdout.write(f'Atualizadas {self._updated} cartas existentes...')

    def _remove_missing(self, existing_ids):
        """Remove cartas que o Scryfall deixou de publicar (ex.: as "A-..." do Alchemy).

        Elas ficam sem imagem (a URL antiga passa a dar 404). Cartas usadas em algum
        deck ou partida sao mantidas.
        """
        missing = [pk for scryfall_id, pk in existing_ids.items() if scryfall_id not in self._seen]
        if not missing:
            return

        # Arquivo truncado ou parcial nao pode apagar o catalogo
        if len(self._seen) < 0.9 * len(existing_ids):
            self.stdout.write(self.style.WARNING(
                f'Arquivo com {len(self._seen)} cartas para {len(existing_ids)} no banco: '
                f'parece incompleto, nenhuma carta antiga foi removida.'
            ))
            return

        from decks.models import Deck, DeckCard, ReadyDeck
        from game.models import CommanderDamage, GameObject

        in_use = set()
        for queryset, field in (
            (DeckCard.all_boards, 'card_id'),      # tambem as cartas de sideboard e maybeboard
            (Deck.objects, 'commander_id'),
            (Deck.objects, 'partner_commander_id'),
            (ReadyDeck.objects, 'face_id'),
            (GameObject.objects, 'card_id'),
            (CommanderDamage.objects, 'commander_card_id'),
        ):
            in_use.update(pk for pk in queryset.values_list(field, flat=True).distinct() if pk)

        # DRAFT: cartas ja escolhidas e as que ainda estao dentro de pacote
        from draft.models import DraftPack, DraftPick
        in_use.update(DraftPick.objects.values_list('card_id', flat=True).distinct())
        for cards in DraftPack.objects.exclude(cards=[]).values_list('cards', flat=True):
            in_use.update(pk for _, pk in cards)

        removable = [pk for pk in missing if pk not in in_use]
        kept = len(missing) - len(removable)
        for start in range(0, len(removable), 500):
            Card.objects.filter(pk__in=removable[start:start + 500]).delete()

        self.stdout.write(
            f'Fora do Scryfall: {len(missing)} cartas. Removidas: {len(removable)}, '
            f'mantidas por estarem em deck ou partida: {kept}'
        )

    def _process_card(self, card_data, existing_ids):
        """Processa uma carta e retorna o objeto Card ou None/skip"""
        # Pular tipos indesejados
        if card_data.get('layout') in ['art_series', 'token', 'double_faced_token', 'emblem']:
            return 'skip'

        # Verificar se ja existe
        from uuid import UUID
        try:
            card_uuid = UUID(card_data['id'])
        except (ValueError, KeyError):
            return 'skip'

        self._seen.add(card_uuid)

        existing_pk = existing_ids.get(card_uuid)
        if existing_pk is not None and not self._update_existing:
            return 'skip'

        layout = card_data.get('layout', 'normal')
        card_faces = card_data.get('card_faces', [])

        # Dados da face frontal
        image_uris = card_data.get('image_uris', {})
        front_face = {}
        back_face = {}

        # Para cartas de duas faces, extrair dados de cada face
        if card_faces and len(card_faces) >= 1:
            front_face = card_faces[0]
            # Se nao tem image_uris no nivel raiz, pegar da primeira face
            if not image_uris:
                image_uris = front_face.get('image_uris', {})

        if card_faces and len(card_faces) >= 2:
            back_face = card_faces[1]

        # Dados da face traseira (para DFCs)
        back_face_image_uris = back_face.get('image_uris', {})

        # Para cartas com faces, usar dados da face frontal se nao houver no nivel raiz
        mana_cost = card_data.get('mana_cost', '') or front_face.get('mana_cost', '')
        oracle_text = card_data.get('oracle_text', '') or front_face.get('oracle_text', '')
        type_line = card_data.get('type_line', '') or front_face.get('type_line', '')
        power = card_data.get('power') or front_face.get('power')
        toughness = card_data.get('toughness') or front_face.get('toughness')
        loyalty = card_data.get('loyalty') or front_face.get('loyalty')

        card = Card(
            scryfall_id=card_data['id'],
            name=card_data.get('name', ''),
            mana_cost=mana_cost,
            cmc=card_data.get('cmc', 0),
            type_line=type_line,
            oracle_text=oracle_text,
            colors=','.join(card_data.get('colors', [])),
            color_identity=','.join(card_data.get('color_identity', [])),
            set_code=card_data.get('set', ''),
            set_name=card_data.get('set_name', ''),
            rarity=card_data.get('rarity', 'common'),
            image_small=image_uris.get('small', ''),
            image_normal=image_uris.get('normal', ''),
            image_large=image_uris.get('large', ''),
            power=power,
            toughness=toughness,
            loyalty=loyalty,
            # DFC support
            layout=layout,
            back_face_name=back_face.get('name'),
            back_face_mana_cost=back_face.get('mana_cost'),
            back_face_type_line=back_face.get('type_line'),
            back_face_oracle_text=back_face.get('oracle_text'),
            back_face_power=back_face.get('power'),
            back_face_toughness=back_face.get('toughness'),
            back_face_loyalty=back_face.get('loyalty'),
            back_face_image_small=back_face_image_uris.get('small'),
            back_face_image_normal=back_face_image_uris.get('normal'),
            back_face_image_large=back_face_image_uris.get('large'),
            oracle_id=card_data.get('oracle_id') or front_face.get('oracle_id') or None,
            released_at=card_data.get('released_at') or None,
            edhrec_rank=card_data.get('edhrec_rank') or None,
            commander_legal=(card_data.get('legalities') or {}).get('commander', '')[:12],
            keywords=','.join(card_data.get('keywords') or [])[:500],
            price_usd=_price(card_data.get('prices')),
            game_changer=bool(card_data.get('game_changer')),
            digital=bool(card_data.get('digital')),
            is_variant=_is_variant(card_data),
            # DRAFT
            booster=card_data.get('booster'),
            collector_number=(card_data.get('collector_number') or '')[:12] or None,
            set_type=(card_data.get('set_type') or '')[:20] or None,
        )

        if existing_pk is None:
            return card

        # Carta ja existe: atualiza texto, imagens e demais dados (erratas)
        card.pk = existing_pk
        self._pending_updates.append(card)
        if len(self._pending_updates) >= 500:
            self._flush_updates()
        return 'update'
