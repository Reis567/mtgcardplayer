"""LABORATORIO: o processo que executa o trabalho pesado (Laboratorio de decks, bots do torneio).

    manage.py trabalhador            fica de pe, esperando trabalho (e assim que o systemd roda)
    manage.py trabalhador --once     esvazia a fila e sai

Um so por banco. Para com Ctrl+C ou SIGTERM: a parte em curso volta para a fila.
Instalacao no servidor: deploy/newxmage-trabalhador.service

Medido em 25/12 (maquina de desenvolvimento, ocupada; meio nucleo no servidor no minimo dobra os tempos):
  memoria          64 MB parado, 107 MB no maximo em 51 partidas seguidas
  jogo de draft    medio 4 a 9 s, bom 16 a 31 s, hard 30 a 42 s
  Commander        1x1 no bom 17 s em media (ate 38), mesa de quatro no medio 27 s (ate 57)
  torneio chegando com o Laboratorio jogando: comeca quando a partida em curso acaba (17 s na medida)
"""
import gc
import logging
import os
import signal
import subprocess
import sys

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils.module_loading import autodiscover_modules

from laboratorio.worker import Worker, single_instance


class Command(BaseCommand):
    help = 'Executa a fila de trabalho pesado, um de cada vez, em prioridade baixa.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='esvazia a fila e sai')
        parser.add_argument('--nice', type=int, default=15, help='prioridade do processo (0 a 19)')
        parser.add_argument('--max-rss', type=int, default=300, help='reinicia ao passar destes MB (0 = sem limite)')
        parser.add_argument('--here', action='store_true', help='nao reinicia o processo para fixar a ordem dos conjuntos')
        parser.add_argument('--rest', type=float, default=0.2, help='descanso entre duas partes, em segundos')

    def handle(self, *args, **options):
        # Python embaralha a ordem dos conjuntos de texto a cada processo, e o bot percorre alguns deles: com a ordem
        # fixa, a mesma semente da a mesma partida hoje e amanha (a comparacao do Laboratorio depende disso)
        if os.environ.get('PYTHONHASHSEED') != '0' and not options['here']:
            os.environ['PYTHONHASHSEED'] = '0'
            again = [sys.executable] + sys.argv
            if sys.platform == 'win32':
                sys.exit(subprocess.call(again))
            os.execv(sys.executable, again)          # o mesmo processo (e o mesmo numero) para o systemd
        logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
        lock = single_instance(settings.DATABASES['default']['NAME'])
        if lock is None:
            self.stderr.write('Já existe um trabalhador de pé para este banco.')
            sys.exit(3)
        if hasattr(os, 'nice') and options['nice']:
            try:
                os.nice(max(0, options['nice'] - os.nice(0)))
            except OSError:
                pass
        autodiscover_modules('trabalhos')
        worker = Worker(max_rss=options['max_rss'], rest=options['rest'])

        def stop(*_):
            worker.stopping = True
        for name in ('SIGTERM', 'SIGINT', 'SIGBREAK'):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), stop)
        from laboratorio.worker import patient
        patient(worker.start, tries=40)      # logo apos uma publicacao a migracao pode estar rodando
        worker.watch()
        gc.collect()
        gc.freeze()                         # o codigo carregado nao precisa ser revisitado a cada faxina de memoria
        gc.set_threshold(20000, 20, 20)
        self.stdout.write('Trabalhador de pé (processo %d).' % os.getpid())
        code = worker.loop(once=options['once'])
        lock.close()
        if code:
            sys.exit(code)
