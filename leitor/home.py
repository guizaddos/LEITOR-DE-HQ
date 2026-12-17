"""Tela inicial, com os quadrinhos recentes."""

import os
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image, ImageTk

from . import state
from .widgets import ACCENT, MUTED, TEXT, FlatButton, FlatScrollbar

BG = "#1e1e1e"
COVER = (150, 225)
CARD = (178, 312)
MARGIN = 28
HEADER = 96


def fit_text(text, font, width, lines):
    """Quebra o texto em ate `lines` linhas, com reticencias se nao couber."""
    result = []
    while text and len(result) < lines:
        cut = len(text)
        while cut > 1 and font.measure(text[:cut]) > width:
            cut -= 1
        if cut < len(text):
            if len(result) == lines - 1:
                while cut > 1 and font.measure(text[:cut].rstrip() + "…") > width:
                    cut -= 1
                result.append(text[:cut].rstrip() + "…")
                break
            space = text.rfind(" ", 1, cut + 1)
            cut = space if space > 0 else cut
        result.append(text[:cut].strip())
        text = text[cut:].strip()
    return "\n".join(result)


class Home(tk.Frame):
    def __init__(self, parent, on_open, on_choose):
        super().__init__(parent, bg=BG)
        self.on_open = on_open
        self.items = []
        self.covers = {}
        self.y = 0
        self._hover = None
        self._title_font = tkfont.Font(family="Segoe UI", size=10)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.bar = FlatScrollbar(self, True, self._scroll_to)
        self.bar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.button = FlatButton(self.canvas, "Abrir quadrinho…", on_choose, bg=ACCENT,
                                 fg="#1a1a1a", hover="#f0b548", padx=16, pady=8,
                                 font=("Segoe UI Semibold", 10))
        self.menu = tk.Menu(self, tearoff=False)
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))
        self.canvas.bind("<ButtonRelease-1>", self._on_click)
        self.canvas.bind("<Button-3>", self._on_menu)

    def reload(self):
        self.items = state.recents()
        self.covers = {}
        for path, _ in self.items:
            self.load_cover(path)
        self.draw()

    def load_cover(self, path):
        try:
            with Image.open(state.cover_path(path)) as img:
                img = img.convert("RGB")
        except OSError:
            return
        img.thumbnail(COVER, Image.LANCZOS)
        self.covers[path] = ImageTk.PhotoImage(img)

    def without_cover(self):
        return [path for path, _ in self.items if path not in self.covers]

    def _columns(self):
        return max(1, (self.canvas.winfo_width() - 2 * MARGIN) // CARD[0])

    def _height(self):
        rows = -(-len(self.items) // self._columns())
        return HEADER + rows * CARD[1] + MARGIN

    def _scroll_to(self, frac):
        self.y = frac * self._height()
        self.draw()

    def _on_wheel(self, event):
        self.y -= event.delta / 120 * 100
        self.draw()

    def _at(self, event):
        x, y = event.x - MARGIN, event.y + self.y - HEADER
        col, row = int(x // CARD[0]), int(y // CARD[1])
        index = row * self._columns() + col
        if x >= 0 and y >= 0 and col < self._columns() and index < len(self.items):
            return index
        return None

    def _set_hover(self, index):
        if index != self._hover:
            self._hover = index
            self.canvas.config(cursor="hand2" if index is not None else "")
            self.draw()

    def _on_motion(self, event):
        self._set_hover(self._at(event))

    def _on_click(self, event):
        index = self._at(event)
        if index is not None:
            self.on_open(self.items[index][0])

    def _on_menu(self, event):
        index = self._at(event)
        if index is None:
            return
        path = self.items[index][0]
        self.menu.delete(0, tk.END)
        self.menu.add_command(label="Abrir", command=lambda: self.on_open(path))
        self.menu.add_command(label="Tirar dos recentes", command=lambda: self._remove(path))
        self.menu.tk_popup(event.x_root, event.y_root)

    def _remove(self, path):
        # so esconde da lista: o progresso continua guardado
        state.update_entry(path, hidden=True)
        self.reload()

    def draw(self):
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        total = self._height()
        self.y = max(0, min(self.y, total - h))
        if not self.items:
            c.create_text(w / 2, h / 2 - 50, text="Leitor de HQ", fill=TEXT,
                          font=("Segoe UI Semibold", 22))
            c.create_text(w / 2, h / 2 - 10, text="Abre arquivos CBR, CBZ, CB7 e PDF",
                          fill=MUTED, font=("Segoe UI", 11))
            c.create_window(w / 2, h / 2 + 40, window=self.button)
            self.bar.set(0.0, 1.0)
            return
        top = -self.y
        c.create_text(MARGIN + 14, top + 46, text="Continuar lendo", fill=TEXT, anchor=tk.W,
                      font=("Segoe UI Semibold", 18))
        c.create_window(w - MARGIN, top + 46, window=self.button, anchor=tk.E)
        cols = self._columns()
        for i, (path, entry) in enumerate(self.items):
            x = MARGIN + (i % cols) * CARD[0]
            y = HEADER + (i // cols) * CARD[1] - self.y
            if y > h or y + CARD[1] < 0:
                continue
            if i == self._hover:
                c.create_rectangle(x, y, x + CARD[0] - 6, y + CARD[1] - 8, fill="#2c2c2c", outline="")
            self._draw_card(path, entry, x + (CARD[0] - 6) / 2, y + 10)
        self.bar.set(self.y / total, min(1.0, (self.y + h) / total))

    def _draw_card(self, path, entry, cx, y):
        c = self.canvas
        left, right = cx - COVER[0] / 2, cx + COVER[0] / 2
        cover = self.covers.get(path)
        name = os.path.splitext(os.path.basename(path))[0].replace("_", " ")
        if cover:
            c.create_image(cx, y + COVER[1] / 2, image=cover)
        else:
            c.create_rectangle(left, y, right, y + COVER[1], fill="#333333", outline="")
            c.create_text(cx, y + COVER[1] / 2, text=os.path.splitext(path)[1][1:].upper(),
                          fill=MUTED, font=("Segoe UI Semibold", 16))
        page, count = entry.get("page", 0) + 1, entry.get("total")
        bottom = y + COVER[1]
        if count:
            c.create_rectangle(left, bottom + 4, right, bottom + 7, fill="#3a3a3a", outline="")
            c.create_rectangle(left, bottom + 4, left + COVER[0] * min(1, page / count),
                               bottom + 7, fill=ACCENT, outline="")
        c.create_text(left, bottom + 12, text=fit_text(name, self._title_font, COVER[0], 2),
                      fill=TEXT, anchor=tk.NW, font=self._title_font)
        c.create_text(left, bottom + 50, anchor=tk.NW, fill=MUTED, font=("Segoe UI", 9),
                      text=f"Página {page} de {count}" if count else f"Página {page}")
