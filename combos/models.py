"""PAGINAS: combos conhecidos de Commander.

Copia enxuta do arquivo publico do Commander Spellbook (comando import_combos). As cartas
sao ligadas pelo oracle_id, e nao por chave estrangeira: o import de cartas pode apagar e
recriar impressoes sem mexer aqui.
"""
from django.db import models


class Combo(models.Model):
    spell_id = models.CharField(max_length=120, unique=True)      # id do combo na fonte, usado no link
    identity = models.CharField(max_length=5, blank=True)         # "WUB"; vazio = incolor
    popularity = models.PositiveIntegerField(default=0, db_index=True)   # decks com o combo, segundo a fonte
    size = models.PositiveSmallIntegerField()                     # quantas cartas com nome
    templates = models.JSONField(default=list, blank=True)        # pecas sem nome: "Permanent Castable for {C}"
    results = models.JSONField(default=list, blank=True)
    mana = models.CharField(max_length=200, blank=True)
    needs = models.TextField(blank=True)
    steps = models.TextField(blank=True)
    digest = models.CharField(max_length=40)                      # muda quando a fonte muda o combo

    class Meta:
        ordering = ['-popularity', 'id']

    @property
    def source_url(self):
        return 'https://commanderspellbook.com/combo/%s/' % self.spell_id


class ComboCard(models.Model):
    combo = models.ForeignKey(Combo, on_delete=models.CASCADE, related_name='cards')
    oracle_id = models.UUIDField(db_index=True)
    name = models.CharField(max_length=255)
    quantity = models.PositiveSmallIntegerField(default=1)
    as_commander = models.BooleanField(default=False)             # so funciona se for o comandante

    class Meta:
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['combo', 'oracle_id'], name='combo_card_once')]
