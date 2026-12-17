"""Janela principal: barra de ferramentas, atalhos e abertura de arquivos."""

import ctypes
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

from . import archive as arc
from . import paths, state
from .home import Home
from .renderer import Renderer
from .thumbs import ThumbStrip
from .view import BG, ZOOM_STEP, PageView
from .widgets import BAR, MUTED, TEXT, FlatButton, FlatScrollbar, ProgressBar

APP_NAME = "Leitor de HQ"
MODES = (("single", "Página única"), ("double", "Página dupla"), ("continuous", "Contínuo"))
FITS = (("page", "Página inteira"), ("width", "Largura"))
WHEEL_STEP = 130
ARROW_STEP = 160


class ComicReaderApp:
    def __init__(self, root, initial_file=None):
        self.root = root
        self.settings = state.load_settings()
        self.events = queue.SimpleQueue()
        self.renderer = Renderer(self.events)

        self.archive = None
        self.current_file = None
        self.fullscreen = False
        self._opening = None  # {"path", "cancel", "thread"} enquanto abre
        self._overlay_job = None
        self._save_job = None
        self._saved = None
        self._covers_thread = None
        self._normal_geometry = None
        self._last_wheel = 0.0
        self._wheel_sum = 0.0

        self._setup_window()
        self._build_ui()
        self._bind_keys()
        self._show_home()
        self._poll()
        if initial_file:
            self.open_file(initial_file)

    # ---------- janela ----------

    def _setup_window(self):
        root = self.root
        root.title(APP_NAME)
        root.configure(bg=BG)
        root.minsize(640, 420)
        try:
            root.iconbitmap(paths.ICON_PATH)
        except tk.TclError:
            pass
        root.geometry(self._initial_geometry())
        if self.settings["maximized"]:
            root.state("zoomed")
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.bind("<Configure>", self._on_root_configure)
        root.update_idletasks()
        if os.name == "nt":
            # barra de titulo escura, combinando com o resto
            try:
                hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
                value = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), 4)
            except (AttributeError, OSError):
                pass

    def _initial_geometry(self):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        saved = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", self.settings["geometry"] or "")
        if saved:
            w, h, x, y = map(int, saved.groups())
            left, top, width, height = 0, 0, sw, sh
            if os.name == "nt":  # area somada de todos os monitores
                left, top, width, height = map(
                    ctypes.windll.user32.GetSystemMetrics, (76, 77, 78, 79))
            # so reaproveita se a barra de titulo ainda cair dentro da tela
            # (o segundo monitor pode ter sido desligado)
            if left - 20 <= x < left + width - 150 and top - 10 <= y < top + height - 100:
                return f"{w}x{h}+{x}+{y}"
        w, h = min(960, sw - 40), min(1150, sh - 90)
        return f"{w}x{h}+{(sw - w) // 2}+5"

    def _on_root_configure(self, event):
        if event.widget is self.root and not self.fullscreen and self.root.state() == "normal":
            self._normal_geometry = self.root.geometry()

    # ---------- interface ----------

    def _build_ui(self):
        self.toolbar = tk.Frame(self.root, bg=BAR)
        self.toolbar.pack(side=tk.TOP, fill=tk.X)
        self._build_toolbar(self.toolbar)

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.home = Home(self.body, self.open_file, self.choose_file)

        self.reader = tk.Frame(self.body, bg=BG)
        self.thumbs = ThumbStrip(self.reader, self._pick_page, self._request_jobs)
        self.view = PageView(self.reader, self.renderer, self.events, self.settings,
                             self._on_view_change, self._request_jobs)
        vbar = FlatScrollbar(self.reader, True, lambda f: self.view.scroll_to_fraction("y", f))
        hbar = FlatScrollbar(self.reader, False, lambda f: self.view.scroll_to_fraction("x", f))
        self.view.on_scroll_x, self.view.on_scroll_y = hbar.set, vbar.set
        self.reader.rowconfigure(0, weight=1)
        self.reader.columnconfigure(1, weight=1)
        self.scrollbars = (vbar, hbar)
        self.view.grid(row=0, column=1, sticky="nsew")
        vbar.grid(row=0, column=2, sticky="ns")
        hbar.grid(row=1, column=1, sticky="ew")

        self.view.bind("<MouseWheel>", self._on_wheel)
        self.view.bind("<Control-MouseWheel>", self._on_ctrl_wheel)
        self.view.bind("<Shift-MouseWheel>", self._on_shift_wheel)
        self.view.bind("<Motion>", self._on_motion)

        self.overlay = tk.Frame(self.root, bg=BAR, highlightbackground="#444444",
                                highlightthickness=1, padx=28, pady=20)
        self.overlay_text = tk.Label(self.overlay, bg=BAR, fg=TEXT, font=("Segoe UI", 11),
                                     wraplength=340, justify=tk.CENTER)
        self.overlay_text.pack()
        self.overlay_bar = ProgressBar(self.overlay, 340)
        self.overlay_bar.pack(pady=14)
        FlatButton(self.overlay, "Cancelar", self.cancel_opening, bg="#3a3a3a",
                   hover="#4a4a4a").pack()

        self._sync_toolbar()
    def _build_toolbar(self, bar):
        left = tk.Frame(bar, bg=BAR)
        left.pack(side=tk.LEFT, padx=4, pady=3)
        FlatButton(left, "", self.go_home, "Início", icon=True).pack(side=tk.LEFT)
        FlatButton(left, "", self.choose_file, "Abrir arquivo (Ctrl+O)",
                   icon=True).pack(side=tk.LEFT)

        # tudo daqui para baixo so aparece com um quadrinho aberto
        self.thumbs_button = FlatButton(left, "", self.toggle_thumbs,
                                        "Miniaturas (T)", icon=True)
        self.thumbs_button.pack(side=tk.LEFT)
        self.controls = tk.Frame(bar, bg=BAR)

        nav = tk.Frame(self.controls, bg=BAR)
        nav.pack(side=tk.LEFT, expand=True)
        FlatButton(nav, "", lambda: self.turn(-1, physical=True), "Página à esquerda (←)",
                   icon=True).pack(side=tk.LEFT)
        self.page_entry = tk.Entry(nav, width=5, justify=tk.CENTER, bg="#1a1a1a", fg=TEXT,
                                   insertbackground=TEXT, relief=tk.FLAT, font=("Segoe UI", 10),
                                   highlightthickness=1, highlightbackground="#444444",
                                   highlightcolor="#e0a030")
        self.page_entry.pack(side=tk.LEFT, padx=(4, 0), ipady=3)
        self.page_entry.bind("<Return>", self._go_to_entry)
        self.page_entry.bind("<Escape>", lambda e: self._leave_entry())
        self.page_entry.bind("<FocusIn>", lambda e: self.page_entry.select_range(0, tk.END))
        self.page_entry.bind("<FocusOut>", lambda e: self._update_page_number())
        self.total_label = tk.Label(nav, bg=BAR, fg=MUTED, font=("Segoe UI", 10))
        self.total_label.pack(side=tk.LEFT, padx=6)
        FlatButton(nav, "", lambda: self.turn(1, physical=True), "Página à direita (→)",
                   icon=True).pack(side=tk.LEFT)

        right = tk.Frame(self.controls, bg=BAR)
        right.pack(side=tk.RIGHT, padx=4)
        FlatButton(right, "", self.zoom_out, "Diminuir (-)", icon=True).pack(side=tk.LEFT)
        self.zoom_button = FlatButton(right, "100%", self.zoom_reset, "Voltar a 100% (Ctrl+0)",
                                      padx=2)
        self.zoom_button.config(width=5)
        self.zoom_button.pack(side=tk.LEFT)
        FlatButton(right, "", self.zoom_in, "Aumentar (+)", icon=True).pack(side=tk.LEFT)

        self.mode_var = tk.StringVar()
        self.fit_var = tk.StringVar()
        self.mode_button = self._menu_button(
            right, MODES, self.mode_var, self.set_mode, "Modo de leitura (Ctrl+M)")
        self.fit_button = self._menu_button(
            right, FITS, self.fit_var, self.set_fit, "Ajuste à janela (L)")
        self.manga_button = FlatButton(right, "Mangá", self.toggle_manga,
                                       "Ler da direita para a esquerda (M)")
        self.manga_button.pack(side=tk.LEFT)
        self.full_button = FlatButton(right, "", self.toggle_fullscreen,
                                      "Tela cheia (F11)", icon=True)
        self.full_button.pack(side=tk.LEFT)

    def _menu_button(self, parent, options, var, command, tip):
        menu = tk.Menu(parent, tearoff=False)
        for value, label in options:
            menu.add_radiobutton(label=label, value=value, variable=var,
                                 command=lambda: command(var.get()))
        button = FlatButton(parent, "", lambda: menu.tk_popup(
            button.winfo_rootx(), button.winfo_rooty() + button.winfo_height()), tip)
        button.pack(side=tk.LEFT)
        return button

    def _sync_toolbar(self):
        mode = self.settings["mode"]
        fit = self.settings["fit"][mode]
        self.mode_var.set(mode)
        self.fit_var.set(fit)
        self.mode_button.config(text=dict(MODES)[mode] + " ▾")
        self.fit_button.config(text=dict(FITS)[fit] + " ▾")
        self.manga_button.set_active(self.settings["manga"])
        self.thumbs_button.set_active(self.settings["thumbs"])
        self.full_button.config(text="" if self.fullscreen else "")

    def _show_home(self):
        self.root.title(APP_NAME)
        self.reader.pack_forget()
        self.controls.pack_forget()
        self.thumbs_button.pack_forget()
        self.home.pack(fill=tk.BOTH, expand=True)
        self.home.reload()
        self._make_missing_covers()

    def _show_reader(self):
        self.home.pack_forget()
        self.thumbs_button.pack(side=tk.LEFT)
        self.controls.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.reader.pack(fill=tk.BOTH, expand=True)
        self._sync_thumbs()
        self.root.update_idletasks()
        # a janela nao encolhe a ponto de esconder botoes da barra
        self.root.minsize(max(self.root.minsize()[0], self.toolbar.winfo_reqwidth()), 420)
        self.root.update_idletasks()  # a primeira pagina ja sai no tamanho certo
        self.view.focus_set()

    # ---------- atalhos ----------

    def _bind_keys(self):
        def bind(sequence, action):
            def handler(_event):
                # digitando o numero da pagina: as teclas sao do campo
                if self.root.focus_get() is self.page_entry:
                    return None
                action()
                return "break"
            self.root.bind(sequence, handler)

        def both(letter, action, prefix=""):
            bind(f"<{prefix}{letter}>", action)
            bind(f"<{prefix}{letter.upper()}>", action)

        bind("<Left>", lambda: self.turn(-1, physical=True))
        bind("<Right>", lambda: self.turn(1, physical=True))
        bind("<Prior>", lambda: self.turn(-1))
        bind("<Next>", lambda: self.turn(1))
        bind("<Up>", lambda: self._arrow(-1))
        bind("<Down>", lambda: self._arrow(1))
        bind("<space>", lambda: self._advance(1))
        bind("<Shift-space>", lambda: self._advance(-1))
        bind("<Home>", lambda: self.view.goto(0))
        bind("<End>", lambda: self.view.goto(10 ** 9))
        for key in ("<plus>", "<KP_Add>", "<equal>"):
            bind(key, self.zoom_in)
        for key in ("<minus>", "<KP_Subtract>"):
            bind(key, self.zoom_out)
        bind("<Control-Key-0>", self.zoom_reset)
        both("o", self.choose_file, "Control-")
        both("m", self.cycle_mode, "Control-")
        both("m", self.toggle_manga)
        both("t", self.toggle_thumbs)
        both("l", self.toggle_fit)
        bind("<F11>", self.toggle_fullscreen)
        bind("<Escape>", self._escape)

    def _escape(self):
        if self._opening:
            self.cancel_opening()
        elif self.fullscreen:
            self.toggle_fullscreen()

    def turn(self, delta, physical=False):
        """Vira a pagina. physical: delta e o lado (esquerda/direita), que no
        modo manga corre ao contrario da leitura."""
        if physical and self.settings["manga"]:
            delta = -delta
        self.view.step(delta)

    def _arrow(self, direction):
        if self.view.can_scroll(direction):
            self.view.scroll_by(direction * ARROW_STEP)
        elif self.settings["mode"] != "continuous":
            self.view.step(direction, at_end=direction < 0)

    def _advance(self, direction):
        """Espaco: desce uma tela e, no fim da pagina, vai para a proxima."""
        if self.view.can_scroll(direction):
            self.view.scroll_by(direction * self.view.viewport[1] * 0.88)
        elif self.settings["mode"] != "continuous":
            self.view.step(direction, at_end=direction < 0)

    def _on_wheel(self, event):
        direction = -1 if event.delta > 0 else 1
        now = time.monotonic()
        if self.view.can_scroll(direction):
            self._last_wheel = now
            self._wheel_sum = 0.0
            self.view.scroll_by(-event.delta / 120 * WHEEL_STEP)
            return
        if self.settings["mode"] == "continuous" or now - self._last_wheel < 0.2:
            return  # o embalo da rolagem nao deve virar a pagina sozinho
        self._wheel_sum += -event.delta / 120  # touchpad manda fracoes
        if abs(self._wheel_sum) >= 1:
            self._wheel_sum = 0.0
            self._last_wheel = now - 0.1
            self.view.step(direction, at_end=direction < 0)

    def _on_ctrl_wheel(self, event):
        factor = ZOOM_STEP if event.delta > 0 else 1 / ZOOM_STEP
        self.view.set_zoom(self.view.zoom * factor, at=(event.x, event.y))

    def _on_shift_wheel(self, event):
        w, _ = self.view.content
        self.view.scroll_to_fraction("x", (self.view.x - event.delta / 120 * WHEEL_STEP) / w)

    def _pick_page(self, page):
        self.view.goto(page)

    def _go_to_entry(self, _event=None):
        try:
            page = int(self.page_entry.get())
        except ValueError:
            page = None
        self._leave_entry()
        if page is not None:
            self.view.goto(page - 1)

    def _leave_entry(self):
        self.view.focus_set()
        return "break"

    # ---------- opcoes ----------

    def zoom_in(self):
        self.view.set_zoom(self.view.zoom * ZOOM_STEP)

    def zoom_out(self):
        self.view.set_zoom(self.view.zoom / ZOOM_STEP)

    def zoom_reset(self):
        self.view.set_zoom(1.0)

    def set_mode(self, mode):
        self.settings["mode"] = mode
        self._sync_toolbar()
        self.view.relayout(new_mode=True)

    def cycle_mode(self):
        names = [m for m, _ in MODES]
        self.set_mode(names[(names.index(self.settings["mode"]) + 1) % len(names)])

    def set_fit(self, fit):
        self.settings["fit"][self.settings["mode"]] = fit
        self._sync_toolbar()
        self.view.relayout()

    def toggle_fit(self):
        current = self.settings["fit"][self.settings["mode"]]
        self.set_fit("width" if current == "page" else "page")

    def toggle_manga(self):
        self.settings["manga"] = not self.settings["manga"]
        self._sync_toolbar()
        self.view.refresh(hold=True)

    def toggle_thumbs(self):
        if not self.archive:
            return
        self.settings["thumbs"] = not self.settings["thumbs"]
        self._sync_toolbar()
        self._sync_thumbs()

    def _sync_thumbs(self):
        if self.settings["thumbs"] and not self.fullscreen:
            self.thumbs.grid(row=0, column=0, rowspan=2, sticky="ns")
        else:
            self.thumbs.grid_remove()
            self.thumbs.missing = []

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)
        self._show_toolbar(not self.fullscreen)
        for bar in self.scrollbars:
            bar.grid_remove() if self.fullscreen else bar.grid()
        self._sync_toolbar()
        self._sync_thumbs()

    def _show_toolbar(self, docked):
        self.toolbar.place_forget()
        if docked:
            self.toolbar.pack(side=tk.TOP, fill=tk.X, before=self.body)
        else:
            self.toolbar.pack_forget()

    def _on_motion(self, event):
        """Em tela cheia, a barra aparece ao encostar o mouse no topo."""
        if not self.fullscreen:
            return
        shown = self.toolbar.winfo_manager() == "place"
        if event.y <= 3 and not shown:
            self.toolbar.place(x=0, y=0, relwidth=1)
            self.toolbar.lift()
        elif event.y > 60 and shown:
            self.toolbar.place_forget()

    # ---------- abrir arquivo ----------

    def choose_file(self):
        folder = os.path.dirname(self.current_file) if self.current_file else None
        path = filedialog.askopenfilename(
            parent=self.root, title="Escolha um quadrinho", initialdir=folder,
            filetypes=[("Quadrinhos", arc.COMIC_PATTERNS), ("Todos os arquivos", "*.*")],
        )
        if path:
            self.open_file(path)

    def open_file(self, path):
        """Abre em segundo plano. O quadrinho atual so e fechado quando o novo
        abrir de verdade: se der erro, a leitura continua onde estava."""
        if self._opening:
            return
        path = os.path.abspath(path)
        self._flush_progress()
        cancel = threading.Event()
        keep = [self.archive.directory] if isinstance(self.archive, arc.FolderComic) else []
        saved_page, saved_pos = state.get_progress(path)

        def progress(frac):
            self.events.put(("progress", cancel, frac))

        def worker():
            archive = error = None
            try:
                archive = arc.open_comic(path, progress, cancel, keep)
                if not os.path.exists(state.cover_path(path)):
                    try:
                        state.save_cover(path, arc.make_cover(archive))
                    except Exception:
                        pass  # sem capa na tela inicial; nao impede a leitura
            except Exception as e:
                error = e
            self.events.put(("opened", cancel, path, archive, error, saved_page, saved_pos))

        thread = threading.Thread(target=worker, daemon=True)
        self._opening = {"path": path, "cancel": cancel, "thread": thread}
        self.root.config(cursor="watch")
        self._overlay_job = self.root.after(250, self._show_overlay)
        thread.start()

    def _show_overlay(self):
        self._overlay_job = None
        self.overlay_text.config(text=f"Abrindo {os.path.basename(self._opening['path'])}…")
        self.overlay_bar.set(0)
        self.overlay.place(relx=0.5, rely=0.45, anchor=tk.CENTER)
        self.overlay.lift()

    def cancel_opening(self):
        if self._opening:
            self._opening["cancel"].set()

    def _opened(self, cancel, path, archive, error, page, pos):
        if not self._opening or self._opening["cancel"] is not cancel:
            return
        self._opening = None
        self.root.config(cursor="")
        if self._overlay_job:
            self.root.after_cancel(self._overlay_job)
            self._overlay_job = None
        self.overlay.place_forget()

        if cancel.is_set():
            if archive:
                archive.close()
            return
        if error is not None:
            messagebox.showerror("Não foi possível abrir",
                                 f"{os.path.basename(path)}\n\n{error}", parent=self.root)
            return

        self._flush_progress()
        old, self.archive, self.current_file = self.archive, archive, path
        self._saved = None
        self.renderer.set_archive(archive)
        if old:
            old.close()
        self.root.title(f"{os.path.basename(path)} - {APP_NAME}")
        self.total_label.config(text=f"de {archive.page_count}")
        self.thumbs.set_archive(archive)
        self._show_reader()
        self.view.set_archive(archive, page, pos)
        self.thumbs.reveal()

    def go_home(self):
        if self.archive:
            self._flush_progress()
            self.view.set_archive(None)
            self.thumbs.set_archive(None)
            self.renderer.set_archive(None)
            self.archive.close()
            self.archive = None
            self.current_file = None
            self._show_home()

    def _make_missing_covers(self):
        """Capas de quadrinhos abertos em versoes anteriores do programa."""
        pending = self.home.without_cover()
        if not pending or (self._covers_thread and self._covers_thread.is_alive()):
            return

        def worker():
            for path in pending:
                try:
                    if arc.detect_format(path) in ("rar", "7z") and not arc.is_cached(path):
                        continue  # extrair tudo so pela capa nao compensa
                    archive = arc.open_comic(path)
                    try:
                        state.save_cover(path, arc.make_cover(archive))
                    finally:
                        archive.close()
                    self.events.put(("cover", path))
                except Exception:
                    continue

        self._covers_thread = threading.Thread(target=worker, daemon=True)
        self._covers_thread.start()

    # ---------- segundo plano ----------

    def _request_jobs(self):
        ahead = [j for j in self.view.missing_ahead]
        self.renderer.set_wanted(self.view.missing_visible + self.thumbs.missing + ahead)

    def _poll(self):
        """Recebe o que as threads produziram (so a thread principal pode mexer
        no tkinter)."""
        deadline = time.monotonic() + 0.02
        try:
            while time.monotonic() < deadline:
                event = self.events.get_nowait()
                self._handle(*event)
        except queue.Empty:
            pass
        finally:
            self._poll_job = self.root.after(12, self._poll)

    def _handle(self, kind, *data):
        if kind == "job":
            archive, job, result = data
            if self.renderer.finished(archive, job) and self.archive is archive:
                (self.view.tile_arrived if job[0] == "tile" else self.thumbs.arrived)(job, result)
        elif kind == "sizes":
            self.view.sizes_arrived(*data)
        elif kind == "progress":
            cancel, frac = data
            if self._opening and self._opening["cancel"] is cancel:
                self.overlay_bar.set(frac)
        elif kind == "opened":
            self._opened(*data)
        elif kind == "cover":
            self.home.load_cover(*data)
            if not self.archive:
                self.home.draw()

    # ---------- progresso ----------

    def _on_view_change(self):
        self.zoom_button.config(text=f"{round(self.view.zoom * 100)}%")
        self._update_page_number()
        self.thumbs.set_current(self.view.page)
        if self._save_job is None:
            self._save_job = self.root.after(700, self._save_progress)

    def _update_page_number(self):
        if not self.archive or self.root.focus_get() is self.page_entry:
            return
        text = str(self.view.page + 1)
        if self.page_entry.get() != text:
            self.page_entry.delete(0, tk.END)
            self.page_entry.insert(0, text)

    def _save_progress(self):
        self._save_job = None
        if not self.archive:
            return
        continuous = self.settings["mode"] == "continuous"
        page, pos = self.view.page, self.view.position() if continuous else 0.0
        current = (self.current_file, page, round(pos, 4))
        if current != self._saved:
            self._saved = current
            state.save_progress(self.current_file, page, pos, self.archive.page_count)

    def _flush_progress(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_progress()

    def _on_close(self):
        self._flush_progress()
        if not self.fullscreen:
            self.settings["maximized"] = self.root.state() == "zoomed"
        self.settings["geometry"] = self._normal_geometry
        state.save_settings(self.settings)
        self.root.after_cancel(self._poll_job)
        self.renderer.stop()
        if self._opening:
            # espera o extrator parar e a pasta incompleta ser apagada
            self._opening["cancel"].set()
            self.root.withdraw()
            self._opening["thread"].join(10)
        if self.archive:
            self.archive.close()
        self.root.destroy()


def main():
    if os.name == "nt":
        try:  # sem isto o Windows amplia a janela borrada em telas com escala
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    threading.Thread(target=arc.cleanup_stale_temp_extracts, daemon=True).start()
    root = tk.Tk()
    ComicReaderApp(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.mainloop()
