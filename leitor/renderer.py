"""Prepara as imagens em segundo plano, para a interface nunca congelar.

As threads daqui nao chamam o tkinter: colocam o resultado na fila `events`,
que a interface le de tempos em tempos.
"""

import os
import threading
from collections import OrderedDict

from PIL import Image

from .archive import pick_reduction

TILE = 768  # lado dos blocos em que a pagina e dividida
WORKERS = min(6, max(2, (os.cpu_count() or 4) - 1))
SOURCE_CACHE_BYTES = 200 * 1024 ** 2


class _Source:
    def __init__(self):
        self.lock = threading.Lock()
        self.image = None


class Renderer:
    """Trabalhos possiveis (tuplas):

    ("tile", pagina, largura, altura, coluna, linha) - um bloco da pagina
        desenhada em largura x altura
    ("mini", pagina, largura, altura) - miniatura que cabe em largura x altura
    """

    def __init__(self, events):
        self.events = events
        self._cond = threading.Condition()
        self._archive = None
        self._wanted = []
        self._in_flight = set()
        self._stopped = False
        self._sources = OrderedDict()
        self._sources_lock = threading.Lock()
        for _ in range(WORKERS):
            threading.Thread(target=self._work, daemon=True).start()

    def set_archive(self, archive):
        with self._cond:
            self._archive = archive
            self._wanted = []
            self._in_flight = set()
        with self._sources_lock:
            self._sources.clear()

    def set_wanted(self, jobs):
        """Substitui a lista de pendencias; a ordem e a prioridade. O que saiu
        da lista (pagina que ja passou) nem chega a ser feito."""
        with self._cond:
            self._wanted = [j for j in jobs if j not in self._in_flight]
            if self._wanted:
                self._cond.notify_all()

    def finished(self, archive, job):
        """A interface recebeu o resultado. Retorna False se ele e de um
        arquivo que ja foi trocado."""
        with self._cond:
            if archive is not self._archive:
                return False
            self._in_flight.discard(job)
            return True

    def stop(self):
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    def _work(self):
        while True:
            with self._cond:
                while not self._wanted and not self._stopped:
                    self._cond.wait()
                if self._stopped:
                    return
                job = self._wanted.pop(0)
                self._in_flight.add(job)
                archive = self._archive
            try:
                result = self._tile(archive, *job[1:]) if job[0] == "tile" \
                    else self._mini(archive, *job[1:])
            except Exception as e:  # pagina corrompida: vira aviso na tela
                result = e
            self.events.put(("job", archive, job, result))

    def _mini(self, archive, page, w, h):
        img = archive.decode(page, pick_reduction(archive.size(page), (w, h)))
        img.thumbnail((w, h), Image.LANCZOS)
        return img

    def _tile(self, archive, page, w, h, col, row):
        natural = archive.size(page)
        source = self._source(archive, page, pick_reduction(natural, (w, h)))
        x0, y0 = col * TILE, row * TILE
        x1, y1 = min(w, x0 + TILE), min(h, y0 + TILE)
        sx, sy = source.width / w, source.height / h
        box = (x0 * sx, y0 * sy, min(source.width, x1 * sx), min(source.height, y1 * sy))
        return source.resize((x1 - x0, y1 - y0), Image.LANCZOS, box=box)

    def _source(self, archive, page, reduction):
        """Pagina decodificada; fica guardada porque varios blocos a usam."""
        key = (id(archive), page, reduction)
        with self._sources_lock:
            entry = self._sources.setdefault(key, _Source())
            self._sources.move_to_end(key)
        with entry.lock:
            if entry.image is None:
                entry.image = archive.decode(page, reduction)
            image = entry.image
        with self._sources_lock:
            total = sum(s.image.width * s.image.height * 3
                        for s in self._sources.values() if s.image is not None)
            for old in list(self._sources):
                if total <= SOURCE_CACHE_BYTES:
                    break
                if old != key and self._sources[old].image is not None:
                    img = self._sources.pop(old).image
                    total -= img.width * img.height * 3
        return image
