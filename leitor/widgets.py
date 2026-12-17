"""Componentes visuais. Desenhados a mao porque, no Windows, os classicos do
tkinter ignoram as cores e usam sempre o tema claro."""

import tkinter as tk

BAR = "#262626"
HOVER = "#3a3a3a"
ACTIVE = "#444444"
TEXT = "#e8e8e8"
MUTED = "#9a9a9a"
ACCENT = "#e0a030"
FONT = ("Segoe UI", 10)
ICON_FONT = ("Segoe MDL2 Assets", 12)


class FlatButton(tk.Label):
    """Botao plano. Nao recebe foco, para nao roubar os atalhos de teclado."""

    def __init__(self, parent, text, command, tip=None, icon=False, bg=BAR, fg=TEXT,
                 hover=HOVER, padx=9, pady=7, font=None):
        super().__init__(parent, text=text, bg=bg, fg=fg, padx=padx, pady=pady,
                         font=font or (ICON_FONT if icon else FONT), cursor="hand2")
        self.command = command
        self._bg, self._fg, self._hover = bg, fg, hover
        self.bind("<Enter>", lambda e: self.config(bg=self._hover))
        self.bind("<Leave>", lambda e: self.config(bg=self._bg))
        self.bind("<ButtonRelease-1>", self._on_click)
        if tip:
            Tooltip(self, tip)

    def _on_click(self, event):
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.command()

    def set_active(self, active):
        self.config(fg=ACCENT if active else self._fg)


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self._job = self._window = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress-1>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _event):
        self._hide()
        self._job = self.widget.after(500, self._show)

    def _show(self):
        self._job = None
        self._window = win = tk.Toplevel(self.widget)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        tk.Label(win, text=self.text, bg="#111111", fg=TEXT, font=("Segoe UI", 9),
                 padx=8, pady=4).pack()
        win.update_idletasks()
        x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2 - win.winfo_width() // 2
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        win.geometry(f"+{max(0, x) if self.widget.winfo_rootx() >= 0 else x}+{y}")

    def _hide(self, _event=None):
        if self._job:
            self.widget.after_cancel(self._job)
            self._job = None
        if self._window:
            self._window.destroy()
            self._window = None


class FlatScrollbar(tk.Canvas):
    MIN_THUMB = 28

    def __init__(self, parent, vertical, command, bg="#1e1e1e", thumb="#4a4a4a", thickness=12):
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0,
                         **{"width" if vertical else "height": thickness})
        self.vertical = vertical
        self.command = command  # recebe a fracao do conteudo no inicio da tela
        self._lo, self._hi = 0.0, 1.0
        self._grab = None
        self._thumb = self.create_rectangle(0, 0, 0, 0, fill=thumb, outline="", state="hidden")
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)

    def set(self, lo, hi):
        if (lo, hi) != (self._lo, self._hi):
            self._lo, self._hi = lo, hi
            self._redraw()

    def _length(self):
        return max(1, self.winfo_height() if self.vertical else self.winfo_width())

    def _geometry(self):
        """(inicio, tamanho) da alca. Com muitas paginas ela tem um tamanho
        minimo, e o percurso e ajustado para chegar ate o fim."""
        length = self._length()
        size = min(length, max(self.MIN_THUMB, (self._hi - self._lo) * length))
        travel = 1.0 - (self._hi - self._lo)
        start = (self._lo / travel) * (length - size) if travel > 0 else 0
        return start, size

    def _redraw(self):
        if self._hi - self._lo >= 0.9999:
            self.itemconfig(self._thumb, state="hidden")
            return
        start, size = self._geometry()
        self.itemconfig(self._thumb, state="normal")
        if self.vertical:
            self.coords(self._thumb, 3, start, self.winfo_width() - 3, start + size)
        else:
            self.coords(self._thumb, start, 3, start + size, self.winfo_height() - 3)

    def _on_press(self, event):
        pos = event.y if self.vertical else event.x
        start, size = self._geometry()
        # clicar fora da alca leva direto para aquele ponto
        self._grab = pos - start if start <= pos <= start + size else size / 2
        self._on_drag(event)

    def _on_drag(self, event):
        if self._hi - self._lo >= 0.9999:
            return
        pos = (event.y if self.vertical else event.x) - self._grab
        _, size = self._geometry()
        room = self._length() - size
        frac = min(max(pos / room, 0.0), 1.0) if room > 0 else 0.0
        self.command(frac * (1.0 - (self._hi - self._lo)))


class ProgressBar(tk.Canvas):
    def __init__(self, parent, width, height=6, bg="#3a3a3a"):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0)
        self._size = (width, height)
        self._bar = self.create_rectangle(0, 0, 0, height, fill=ACCENT, outline="")

    def set(self, frac):
        self.coords(self._bar, 0, 0, self._size[0] * min(max(frac, 0), 1), self._size[1])
