"""Faixa lateral com as miniaturas das paginas."""

import tkinter as tk

from PIL import ImageTk

from .widgets import ACCENT, MUTED, TEXT, FlatScrollbar

BG = "#202020"
THUMB = (112, 164)
CELL = 194
WIDTH = 146
MAX_CACHED = 400


class ThumbStrip(tk.Frame):
    def __init__(self, parent, on_pick, request_jobs):
        super().__init__(parent, bg=BG)
        self.on_pick = on_pick
        self.request_jobs = request_jobs
        self.count = 0
        self.current = 0
        self.y = 0
        self.images = {}  # pagina -> PhotoImage, ou None se corrompida
        self.missing = []
        self.canvas = tk.Canvas(self, width=WIDTH, bg=BG, highlightthickness=0, bd=0,
                                cursor="hand2")
        self.bar = FlatScrollbar(self, True, self._scroll_to, bg=BG, thickness=10)
        self.bar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", lambda e: self.reveal())
        self.canvas.bind("<ButtonRelease-1>", self._on_click)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

    def set_archive(self, archive):
        self.count = archive.page_count if archive else 0
        self.images.clear()
        self.missing = []
        self.current = 0
        self.y = 0
        self.canvas.delete("all")

    def set_current(self, page):
        if page != self.current:
            self.current = page
            self.reveal()

    def reveal(self):
        """Rola o minimo necessario para a pagina atual aparecer."""
        h = self.canvas.winfo_height()
        top = self.current * CELL
        if top < self.y:
            self.y = top
        elif top + CELL > self.y + h:
            self.y = top + CELL - h
        self.draw()

    def _scroll_to(self, frac):
        self.y = frac * self.count * CELL
        self.draw()

    def _on_wheel(self, event):
        self.y -= event.delta / 120 * CELL * 0.75
        self.draw()

    def _on_click(self, event):
        page = int((event.y + self.y) // CELL)
        if 0 <= page < self.count:
            self.on_pick(page)

    def arrived(self, job, result):
        page = job[1]
        self.images[page] = None if isinstance(result, Exception) else ImageTk.PhotoImage(result)
        if len(self.images) > MAX_CACHED:
            far = max(self.images, key=lambda p: abs(p * CELL - self.y))
            del self.images[far]
        self.draw()

    def draw(self):
        if not self.winfo_ismapped() or not self.count:
            self.missing = []
            return
        h = self.canvas.winfo_height()
        total = self.count * CELL
        self.y = max(0, min(self.y, total - h))
        first = int(self.y // CELL)
        last = min(self.count - 1, int((self.y + h) // CELL))
        self.canvas.delete("all")
        for page in range(first, last + 1):
            top = page * CELL - self.y
            cx, cy = WIDTH / 2, top + 6 + THUMB[1] / 2
            image = self.images.get(page)
            w, ih = (image.width(), image.height()) if image else THUMB
            box = (cx - w / 2, cy - ih / 2, cx + w / 2, cy + ih / 2)
            if image:
                self.canvas.create_image(cx, cy, image=image)
            else:
                self.canvas.create_rectangle(*box, fill="#2c2c2c", outline="")
            active = page == self.current
            if active:
                self.canvas.create_rectangle(box[0] - 2, box[1] - 2, box[2] + 1, box[3] + 1,
                                             outline=ACCENT, width=3)
            self.canvas.create_text(cx, top + CELL - 11, text=str(page + 1),
                                    fill=TEXT if active else MUTED, font=("Segoe UI", 9))
        self.bar.set(self.y / total, min(1.0, (self.y + h) / total))
        self.missing = [("mini", p, *THUMB) for p in range(first, last + 1)
                        if p not in self.images]
        self.request_jobs()
