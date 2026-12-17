"""Area de leitura: posicao, zoom, rolagem e desenho das paginas.

As paginas sao organizadas em fileiras (uma pagina, ou duas no modo duplo).
Nos modos de pagina so a fileira atual fica na tela; no continuo, todas ficam
empilhadas. O desenho e feito em blocos, so da parte visivel, na resolucao
certa para o zoom atual.
"""

import bisect
import threading
import tkinter as tk
from collections import OrderedDict

from PIL import ImageTk

from .renderer import TILE

BG = "#1e1e1e"
PLACEHOLDER = "#2a2a2a"

MIN_ZOOM = 0.2
MAX_ZOOM = 5.0
ZOOM_STEP = 1.25
TILE_CACHE_BYTES = 256 * 1024 ** 2
READ_LINE = 0.33  # no continuo, a pagina atual e a que cruza 1/3 da tela
DEFAULT_SIZE = (2, 3)


def build_rows(count, double, is_wide):
    """Agrupa as paginas em fileiras. No modo duplo a capa fica sozinha e as
    paginas largas (que ja sao duplas no scan) tambem."""
    if not double:
        return [[i] for i in range(count)]
    rows = [[0]] if count else []
    i = 1
    while i < count:
        if not is_wide(i) and i + 1 < count and not is_wide(i + 1):
            rows.append([i, i + 1])
            i += 2
        else:
            rows.append([i])
            i += 1
    return rows


class PageView(tk.Canvas):
    def __init__(self, parent, renderer, events, settings, on_change, request_jobs):
        super().__init__(parent, bg=BG, highlightthickness=0, bd=0)
        self.renderer = renderer
        self.events = events
        self.settings = settings
        self.on_change = on_change        # pagina, zoom ou rolagem mudou
        self.request_jobs = request_jobs  # ha imagens novas para pedir
        self.on_scroll_x = self.on_scroll_y = lambda lo, hi: None

        self.archive = None
        self.page = 0
        self.zoom = 1.0
        self.x = self.y = 0.0
        self.sizes = []
        self.rows = []
        self.row_of = []
        self.dims = []   # (largura, altura) de cada fileira na tela
        self.tops = []
        self.content = (1, 1)

        self.tiles = OrderedDict()  # trabalho -> imagem pronta ou excecao
        self._tiles_bytes = 0
        self._needed = set()
        self.missing_visible = []
        self.missing_ahead = []
        self._photos = {}
        self._items = {}
        self._hold = False
        self._target_y = None
        self._scroll_job = None
        self._resize_job = None
        self._drag = None

        self.bind("<Configure>", self._on_configure)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    # ---------- arquivo ----------

    def set_archive(self, archive, page=0, pos=0.0):
        self._stop_scroll()
        self._clear()
        self.archive = archive
        self.zoom = 1.0
        self.x = self.y = 0.0
        if archive is None:
            self.sizes = []
            self._needed = set()
            self.missing_visible = []
            self.missing_ahead = []
            return
        self.sizes = [None] * archive.page_count
        self.page = page if 0 <= page < archive.page_count else 0
        self._load_sizes([0, self.page])
        self._make_rows()
        self._layout()
        self._place(self.page, pos if self.mode == "continuous" else 0.0)
        self.refresh(hold=True)
        threading.Thread(target=self._scan_sizes, args=(archive,), daemon=True).start()

    def _clear(self):
        self.delete("all")
        self.tiles.clear()
        self._tiles_bytes = 0
        self._photos.clear()
        self._items.clear()
        self._hold = False

    def _scan_sizes(self, archive):
        """Le o tamanho de todas as paginas (thread de fundo)."""
        batch = {}
        for i in range(archive.page_count):
            if archive.closed:
                return
            try:
                batch[i] = archive.size(i)
            except Exception:
                batch[i] = None  # corrompida: o erro aparece ao mostra-la
            if len(batch) >= 200:
                self.events.put(("sizes", archive, batch))
                batch = {}
        self.events.put(("sizes", archive, batch))

    def sizes_arrived(self, archive, batch):
        if archive is not self.archive:
            return
        changed = False
        for i, size in batch.items():
            if size is not None and self.sizes[i] is None:
                self.sizes[i] = size
                changed = True
        if changed and self.mode != "single":
            self.relayout()

    def _load_sizes(self, pages):
        """Garante o tamanho das paginas que vao aparecer agora."""
        changed = False
        for i in pages:
            if 0 <= i < len(self.sizes) and self.sizes[i] is None:
                try:
                    self.sizes[i] = self.archive.size(i)
                except Exception:
                    self.sizes[i] = self._size(0)
                changed = True
        return changed

    def _size(self, i):
        return self.sizes[i] or self.sizes[0] or DEFAULT_SIZE

    # ---------- organizacao ----------

    @property
    def mode(self):
        return self.settings["mode"]

    @property
    def fit(self):
        return self.settings["fit"][self.mode]

    @property
    def viewport(self):
        return max(self.winfo_width(), 50), max(self.winfo_height(), 50)

    def _make_rows(self):
        def is_wide(i):
            w, h = self._size(i)
            return w > h
        self.rows = build_rows(len(self.sizes), self.mode == "double", is_wide)
        self.row_of = [0] * len(self.sizes)
        for r, pages in enumerate(self.rows):
            for p in pages:
                self.row_of[p] = r

    def _row_dims(self, r):
        cw, ch = self.viewport
        aspect = sum(w / h for w, h in map(self._size, self.rows[r]))
        height = cw / aspect
        if self.fit == "page":
            height = min(height, ch)
        height = max(1, round(height * self.zoom))
        return sum(self._page_width(p, height) for p in self.rows[r]), height

    def _page_width(self, p, height):
        w, h = self._size(p)
        return max(1, round(height * w / h))

    def _layout(self):
        if self.mode == "continuous":
            self.dims = [self._row_dims(r) for r in range(len(self.rows))]
            self.tops = []
            y = 0
            for _, h in self.dims:
                self.tops.append(y)
                y += h
            self.content = (max(w for w, _ in self.dims), y)
        else:
            self.content = self._row_dims(self.row_of[self.page])

    def _row_box(self, r):
        """(topo, largura, altura) da fileira dentro do conteudo."""
        if self.mode == "continuous":
            return (self.tops[r], *self.dims[r])
        return (0, *self.content)

    def _limits(self):
        cw, ch = self.viewport
        return max(0, self.content[0] - cw), max(0, self.content[1] - ch)

    def _clamp(self):
        mx, my = self._limits()
        self.x = min(max(self.x, 0.0), mx)
        self.y = min(max(self.y, 0.0), my)

    def _origin(self):
        """Canto do conteudo na tela (centralizado quando sobra espaco)."""
        cw, ch = self.viewport
        w, h = self.content
        ox = (cw - w) / 2 if w <= cw else -self.x
        oy = (ch - h) / 2 if h <= ch else -self.y
        return round(ox), round(oy)

    def _place(self, page, frac):
        """Posiciona o topo da tela na fracao frac da altura da pagina."""
        top, _, h = self._row_box(self.row_of[page])
        self.y = top + frac * h
        self._clamp()

    def position(self):
        """Fracao da pagina atual que ja passou do topo da tela."""
        if not self.archive:
            return 0.0
        top, _, h = self._row_box(self.row_of[self.page])
        return (self.y - top) / h

    def relayout(self, new_mode=False):
        """Refaz as medidas (janela, ajuste, modo) sem perder o lugar."""
        if not self.archive:
            return
        self._stop_scroll()
        frac = 0.0 if new_mode else self.position()
        mx, _ = self._limits()
        fx = self.x / mx if mx else 0.5
        self._make_rows()
        self._layout()
        self._place(self.page, frac)
        self.x = fx * self._limits()[0]
        self.refresh(hold=True)

    def _on_configure(self, _event):
        # o evento se repete dezenas de vezes ao arrastar a borda da janela
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(60, self._resized)

    def _resized(self):
        self._resize_job = None
        self.relayout()

    # ---------- navegacao ----------

    def goto(self, page, at_end=False):
        if not self.archive:
            return
        self._stop_scroll()
        self.page = min(max(page, 0), len(self.sizes) - 1)
        if self._load_sizes(range(self.page - 1, self.page + 3)) and self.mode != "single":
            self._make_rows()
        self._layout()
        self.page = self.rows[self.row_of[self.page]][0]
        self._place(self.page, 1.0 if at_end else 0.0)
        self.x = self._limits()[0] / 2
        self.refresh(hold=True)

    def step(self, delta, at_end=False):
        """Avanca ou volta uma fileira. Retorna False se nao havia mais."""
        if not self.archive:
            return False
        r = self.row_of[self.page] + delta
        if not 0 <= r < len(self.rows):
            return False
        self.goto(self.rows[r][0], at_end)
        return True

    def can_scroll(self, direction):
        if not self.archive:
            return False
        y = self.y if self._target_y is None else self._target_y
        return y > 0.5 if direction < 0 else y < self._limits()[1] - 0.5

    def scroll_by(self, dy):
        """Rola com uma animacao curta."""
        if not self.archive:
            return
        start = self.y if self._target_y is None else self._target_y
        self._target_y = min(max(start + dy, 0.0), self._limits()[1])
        if self._scroll_job is None:
            self._animate()

    def _animate(self):
        self._scroll_job = None
        if self._target_y is None:
            return
        left = self._target_y - self.y
        if abs(left) < 1:
            self.y = self._target_y
            self._target_y = None
        else:
            self.y += left * 0.3
            self._scroll_job = self.after(12, self._animate)
        self._scrolled()

    def _stop_scroll(self):
        self._target_y = None
        if self._scroll_job:
            self.after_cancel(self._scroll_job)
            self._scroll_job = None

    def scroll_to_fraction(self, axis, frac):
        if not self.archive:
            return
        self._stop_scroll()
        if axis == "x":
            self.x = frac * self.content[0]
        else:
            self.y = frac * self.content[1]
        self._scrolled()

    def _scrolled(self):
        self._hold = False  # rolagem responde na hora, mesmo com blocos faltando
        self._clamp()
        if self.mode == "continuous":
            self._update_page()
        self.refresh()

    def _update_page(self):
        _, my = self._limits()
        if self.y >= my - 1:
            row = len(self.rows) - 1
        elif self.y <= 1:
            row = 0
        else:
            line = self.y + self.viewport[1] * READ_LINE
            row = max(0, bisect.bisect_right(self.tops, line) - 1)
        self.page = self.rows[row][0]

    def set_zoom(self, zoom, at=None):
        """Muda o zoom mantendo parado o ponto da tela em at (ou o centro)."""
        if not self.archive:
            return
        zoom = min(max(zoom, MIN_ZOOM), MAX_ZOOM)
        if abs(zoom - 1) < 0.01:
            zoom = 1.0
        if zoom == self.zoom:
            return
        self._stop_scroll()
        cw, ch = self.viewport
        sx, sy = at or (cw / 2, ch / 2)
        ox, oy = self._origin()
        if self.mode == "continuous":
            r = max(0, bisect.bisect_right(self.tops, sy - oy) - 1)
        else:
            r = self.row_of[self.page]
        top, w, h = self._row_box(r)
        fx = (sx - ox - self.content[0] / 2) / w  # distancia ao centro da coluna
        fy = (sy - oy - top) / h
        self.zoom = zoom
        self._layout()
        top, w, h = self._row_box(r)
        self.x = self.content[0] / 2 + fx * w - sx
        self.y = top + fy * h - sy
        self._clamp()
        self.refresh(hold=True)

    # ---------- mouse ----------

    def _on_press(self, event):
        self.focus_set()
        self._stop_scroll()
        self._drag = (event.x, event.y, self.x, self.y)

    def _on_drag(self, event):
        if not self._drag or not self.archive:
            return
        x, y, x0, y0 = self._drag
        self.config(cursor="fleur")
        self.x, self.y = x0 + x - event.x, y0 + y - event.y
        self._scrolled()

    def _on_release(self, _event):
        self._drag = None
        self.config(cursor="")

    # ---------- desenho ----------

    def _placements(self, r, oy, ox):
        """(pagina, x, y, largura, altura) de cada pagina da fileira, na tela."""
        top, w, h = self._row_box(r)
        x = ox + (self.content[0] - w) // 2
        pages = self.rows[r]
        if self.settings["manga"]:
            pages = pages[::-1]
        result = []
        for p in pages:
            pw = self._page_width(p, h)
            result.append((p, x, oy + top, pw, h))
            x += pw
        return result

    def _visible_rows(self, y0, y1):
        if self.mode != "continuous":
            return [self.row_of[self.page]]
        first = max(0, bisect.bisect_right(self.tops, y0) - 1)
        last = max(first, bisect.bisect_left(self.tops, y1) - 1)
        return range(first, last + 1)

    @staticmethod
    def _tile_jobs(placement, y0, y1, cw):
        """Blocos da pagina que aparecem entre as alturas y0 e y1 da tela."""
        p, px, py, w, h = placement
        left, right = max(0, -px), min(w, cw - px)
        top, bottom = max(0, y0 - py), min(h, y1 - py)
        if left >= right or top >= bottom:
            return []
        return [
            ("tile", p, w, h, col, row)
            for row in range(int(top) // TILE, (int(bottom) - 1) // TILE + 1)
            for col in range(int(left) // TILE, (int(right) - 1) // TILE + 1)
        ]

    def _jobs_ahead(self, ox, oy):
        """O que preparar com antecedencia para a proxima acao ser imediata."""
        cw, ch = self.viewport
        jobs = []
        if self.mode == "continuous":
            for r in self._visible_rows(-oy - ch, -oy + 2.5 * ch):
                for pl in self._placements(r, oy, ox):
                    jobs += self._tile_jobs(pl, -ch, 2.5 * ch, cw)
            return jobs
        here, content, y = self.page, self.content, self.y
        x = self.x
        r = self.row_of[here]
        for other in (r + 1, r - 1, r + 2, r + 3):
            if 0 <= other < len(self.rows):
                # simula estar na outra fileira para saber o que ela vai pedir
                self.page = self.rows[other][0]
                self.content = self._row_dims(other)
                self.y = 0.0
                self.x = self._limits()[0] / 2
                nox, noy = self._origin()
                for pl in self._placements(other, noy, nox):
                    jobs += self._tile_jobs(pl, 0, ch, cw)
        self.page, self.content, self.x, self.y = here, content, x, y
        return jobs

    def refresh(self, hold=False):
        """Atualiza a tela. Com hold, mantem a imagem anterior ate a nova ficar
        pronta, para virar pagina ou dar zoom sem piscar."""
        if not self.archive:
            return
        self._clamp()
        cw, ch = self.viewport
        for _ in range(4):
            ox, oy = self._origin()
            rows = self._visible_rows(-oy, -oy + ch)
            if not self._load_sizes([p for r in rows for p in self.rows[r]]):
                break
            frac = self.position()
            self._layout()
            self._place(self.page, frac)

        placements = [pl for r in rows for pl in self._placements(r, oy, ox)]
        visible = [j for pl in placements for j in self._tile_jobs(pl, 0, ch, cw)]
        ahead = self._jobs_ahead(ox, oy)
        self._needed = set(visible) | set(ahead)
        self.missing_visible = [j for j in visible if j not in self.tiles]
        self.missing_ahead = [j for j in dict.fromkeys(ahead) if j not in self.tiles
                              and j not in self.missing_visible]
        self.request_jobs()

        self._hold = self._hold or hold
        if not (self._hold and self.missing_visible):
            self._hold = False
            self._draw(placements, visible)

        w, h = self.content
        self.on_scroll_x(self.x / w, min(1.0, (self.x + cw) / w))
        self.on_scroll_y(self.y / h, min(1.0, (self.y + ch) / h))
        self.on_change()

    def tile_arrived(self, job, result):
        self._store(job, result)
        if job in self.missing_visible:
            self.refresh()
        elif job in self.missing_ahead:
            self.missing_ahead.remove(job)

    def _store(self, job, result):
        def weight(value):
            return 0 if isinstance(value, Exception) else value.width * value.height * 3
        old = self.tiles.pop(job, None)
        if old is not None:
            self._tiles_bytes -= weight(old)
        self.tiles[job] = result
        self._tiles_bytes += weight(result)
        if self._tiles_bytes > TILE_CACHE_BYTES:
            for key in list(self.tiles):
                if key not in self._needed:
                    self._tiles_bytes -= weight(self.tiles.pop(key))
                    if self._tiles_bytes <= TILE_CACHE_BYTES:
                        break

    def _draw(self, placements, visible):
        wanted = {}
        for p, px, py, w, h in placements:
            jobs = [j for j in visible if j[1] == p]
            error = next((self.tiles[j] for j in jobs
                          if isinstance(self.tiles.get(j), Exception)), None)
            if error is not None:
                wanted[("error", p)] = (px, py, w, h)
                continue
            if any(j not in self.tiles for j in jobs):
                wanted[("wait", p)] = (px, py, w, h)
            for j in jobs:
                if j in self.tiles:
                    wanted[j] = (px + j[4] * TILE, py + j[5] * TILE)
                    self.tiles.move_to_end(j)

        for key in [k for k in self._items if k not in wanted]:
            for item in self._items.pop(key):
                self.delete(item)
            self._photos.pop(key, None)

        for key, place in wanted.items():
            items = self._items.get(key)
            if key[0] == "tile":
                if items:
                    self.coords(items[0], *place)
                else:
                    photo = self._photos[key] = ImageTk.PhotoImage(self.tiles[key])
                    self._items[key] = (self.create_image(*place, image=photo, anchor=tk.NW),)
                continue
            x, y, w, h = place
            if not items:
                text = (f"Não foi possível ler a página {key[1] + 1}.\nEla está corrompida no arquivo."
                        if key[0] == "error" else str(key[1] + 1))
                items = self._items[key] = (
                    self.create_rectangle(0, 0, 0, 0, fill=PLACEHOLDER, outline=""),
                    self.create_text(0, 0, text=text, fill="#8a8a8a", justify=tk.CENTER,
                                     font=("Segoe UI", 14)),
                )
                for item in reversed(items):
                    self.tag_lower(item)
            self.coords(items[0], x, y, x + w, y + h)
            self.coords(items[1], x + w / 2, y + h / 2)
