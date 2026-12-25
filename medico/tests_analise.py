"""A pagina Analise usa a contagem e as metas do Medico."""
from django.urls import reverse

from cards import funcoes

from . import exames
from .tests import DoctorCase


class AnalysisPageTests(DoctorCase):
    """A Analise e o Medico: o mesmo deck, os mesmos numeros e as mesmas metas."""

    def test_the_two_pages_agree(self):
        analysis = self.client.get(reverse('deck_analyzer', args=[self.deck.id]))
        report = self.client.get(reverse('medico_deck', args=[self.deck.id]))
        self.assertEqual((analysis.status_code, report.status_code), (200, 200))
        rows = {row['label']: row for row in analysis.context['exam']['rows']}
        self.assertEqual(rows['Terrenos']['count'], report.context['lista'].land_count)
        for role in ('ramp', 'draw', 'removal', 'wipe', 'protection'):
            exam = exames.exam_role(report.context['lista'], role)
            row = rows[funcoes.NOMES[role]]
            self.assertEqual((row['count'], row['usual'], row['state']), (exam['count'], exam['goal'], exam['state']), role)
            self.assertEqual(len(row['cards']), len(exam['cards']))
            self.assertTrue(all(card['line'] for card in row['cards']))
        self.assertContains(analysis, 'Metas:')
