"""Testes do leitor. Rodar com:  python -m unittest discover tests

Usam arquivos gerados na hora e pastas temporarias: nao tocam no progresso
nem no cache de verdade. As janelas abrem fora da area visivel da tela.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageChops, ImageDraw

from leitor import app as app_module
from leitor import archive as arc
from leitor import paths, state
from leitor.renderer import TILE, Renderer
from leitor.view import build_rows

SEVEN_ZIP = arc.find_tool("7z")
RAR = r"C:\Program Files\WinRAR\Rar.exe"


def page_image(number, size):
    img = Image.new("RGB", size, (40 + number * 23 % 180, 90, 140))
    draw = ImageDraw.Draw(img)
    for y in range(0, size[1], 40):
        draw.line((0, y, size[0], y), fill="white", width=3)
    draw.text((50, 50), str(number), fill="yellow", font_size=200)
    return img


def encode(img, fmt="JPEG"):
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="teste-leitor-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        for target, name, value in (
            (paths, "STATE_DIR", os.path.join(self.dir, "estado")),
            (paths, "_cache_dir", os.path.join(self.dir, "cache")),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def path(self, name):
        return os.path.join(self.dir, name)

    def cbz(self, name="a.cbz", sizes=((1000, 1500),) * 6, extra=()):
        with zipfile.ZipFile(self.path(name), "w") as z:
            for i, size in enumerate(sizes):
                z.writestr(f"p{i + 1}.jpg", encode(page_image(i + 1, size)))
            for entry, data in extra:
                z.writestr(entry, data)
        return self.path(name)

    def packed(self, name, *cmd):
        src = self.path("src")
        os.makedirs(src, exist_ok=True)
        for i in range(3):
            page_image(i + 1, (400, 600)).save(os.path.join(src, f"p{i + 1}.jpg"))
        subprocess.run([*cmd, self.path(name), src], check=True, capture_output=True)
        return self.path(name)


class ArchiveTest(Base):
    def test_natural_order(self):
        names = ["p10.jpg", "p2.jpg", "P1.jpg", "²x.jpg"]
        self.assertEqual(sorted(names, key=arc.natural_key)[:3], ["P1.jpg", "p2.jpg", "p10.jpg"])

    def test_ignores_macos_junk(self):
        comic = arc.open_comic(self.cbz(extra=[("__MACOSX/._p1.jpg", b"x"), ("._p2.jpg", b"x")]))
        self.assertEqual(comic.page_count, 6)
        comic.close()

    def test_palette_image_is_smoothed(self):
        img = Image.new("P", (400, 400))
        img.putpalette([0, 0, 0, 255, 255, 255])
        img.putdata([(x // 2 + y // 2) % 2 for y in range(400) for x in range(400)])
        small = arc.to_rgb(img).resize((170, 170), Image.LANCZOS)
        self.assertGreater(len(small.getcolors(99999)), 10)

    def test_other_color_modes(self):
        for mode in ("L", "1", "LA", "RGBA", "CMYK", "P", "I;16"):
            self.assertEqual(arc.to_rgb(Image.new(mode, (10, 10))).mode, "RGB", mode)

    def test_broken_files(self):
        for name, data in (("a.cbz", b"PK\x03\x04lixo"), ("b.cbr", b"nada"), ("c.pdf", b"%PDF-lixo"),
                           ("d.cbr", b"Rar!\x1a\x07\x00lixo")):
            with open(self.path(name), "wb") as f:
                f.write(data)
            with self.assertRaises(arc.ComicError, msg=name):
                arc.open_comic(self.path(name))
        with self.assertRaises(arc.ComicError):
            arc.open_comic(self.path("inexistente.cbz"))

    def test_pdf(self):
        pages = [page_image(i, (600, 900)) for i in range(3)]
        pages[0].save(self.path("a.pdf"), save_all=True, append_images=pages[1:])
        comic = arc.open_comic(self.path("a.pdf"))
        self.assertEqual(comic.page_count, 3)
        self.assertEqual(comic.size(0), (2200, 3300))
        self.assertEqual(comic.decode(1, 4).size, (550, 825))
        comic.close()

    def check_packed(self, path):
        comic = arc.open_comic(path)
        self.assertEqual((comic.page_count, comic.size(0)), (3, (400, 600)))
        with mock.patch.object(arc, "_run_extractor", side_effect=AssertionError("extraiu de novo")):
            arc.open_comic(path)

    @unittest.skipUnless(SEVEN_ZIP, "precisa do 7-Zip")
    def test_cb7(self):
        self.check_packed(self.packed("a.cb7", SEVEN_ZIP, "a", "-t7z"))

    @unittest.skipUnless(SEVEN_ZIP and os.path.isfile(RAR), "precisa do WinRAR")
    def test_cbr(self):
        self.check_packed(self.packed("a.cbr", RAR, "a", "-ep1"))

    @unittest.skipUnless(SEVEN_ZIP, "precisa do 7-Zip")
    def test_password_leaves_no_trash(self):
        files = [self.packed("a.cb7", SEVEN_ZIP, "a", "-t7z", "-psenha"),
                 self.packed("b.cb7", SEVEN_ZIP, "a", "-t7z", "-psenha", "-mhe=on")]
        if os.path.isfile(RAR):
            files.append(self.packed("c.cbr", RAR, "a", "-psenha"))
        for path in files:
            with self.assertRaisesRegex(arc.ComicError, "senha"):
                arc.open_comic(path)
        self.assertEqual(os.listdir(paths.cache_dir()), [])

    @unittest.skipUnless(SEVEN_ZIP, "precisa do 7-Zip")
    def test_cancel_leaves_no_trash(self):
        path = self.path("grande.cb7")
        src = self.path("big.jpg")
        with open(src, "wb") as f:
            f.write(os.urandom(120 * 2 ** 20))
        subprocess.run([SEVEN_ZIP, "a", "-t7z", "-mx=3", path, src], check=True, capture_output=True)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(arc.Cancelled):
            arc.open_comic(path, cancel=cancel)
        self.assertEqual(os.listdir(paths.cache_dir()), [])

    def test_eviction(self):
        now = time.time()
        for name, age in (("velho", 300), ("novo", 100), ("em_uso", 900)):
            folder = os.path.join(paths.cache_dir(), name)
            os.makedirs(folder)
            with open(os.path.join(folder, "p.jpg"), "wb") as f:
                f.write(b"x" * 1000)
            marker = os.path.join(folder, ".complete")
            open(marker, "w").close()
            os.utime(marker, (now - age, now - age))
        for name, age in (("resto", 9999), ("extraindo", 5)):
            folder = os.path.join(paths.cache_dir(), name)
            os.makedirs(folder)
            os.utime(folder, (now - age, now - age))
        with mock.patch.object(arc, "CACHE_MAX_BYTES", 2000):
            arc.evict_cache([os.path.join(paths.cache_dir(), "em_uso")])
        self.assertEqual(sorted(os.listdir(paths.cache_dir())), ["em_uso", "extraindo", "novo"])


class StateTest(Base):
    def test_reads_old_format(self):
        os.makedirs(paths.STATE_DIR)
        comic = self.cbz()
        with open(os.path.join(paths.STATE_DIR, "state.json"), "w", encoding="utf-8") as f:
            json.dump({comic: {"page": 3}}, f)
        self.assertEqual(state.get_progress(comic), (3, 0.0))
        self.assertEqual([p for p, _ in state.recents()], [comic])

    def test_invalid_file_is_kept_aside(self):
        os.makedirs(paths.STATE_DIR)
        for content in ("[]", '{"a": {"page"'):
            with open(os.path.join(paths.STATE_DIR, "state.json"), "w") as f:
                f.write(content)
            self.assertEqual(state.get_progress("x"), (0, 0.0))
            with open(os.path.join(paths.STATE_DIR, "state.json.corrompido")) as f:
                self.assertEqual(f.read(), content)


class LayoutTest(unittest.TestCase):
    def test_double_rows(self):
        self.assertEqual(build_rows(8, True, lambda i: i == 4), [[0], [1, 2], [3], [4], [5, 6], [7]])
        self.assertEqual(build_rows(3, False, None), [[0], [1], [2]])

    def test_tiles_have_no_seams(self):
        source = page_image(1, (1988, 3056))
        comic = mock.Mock(size=lambda i: source.size, decode=lambda i, r: source)
        renderer = Renderer(None)
        self.addCleanup(renderer.stop)
        w, h = 1301, 2000
        joined = Image.new("RGB", (w, h))
        for row in range(-(-h // TILE)):
            for col in range(-(-w // TILE)):
                joined.paste(renderer._tile(comic, 0, w, h, col, row), (col * TILE, row * TILE))
        whole = source.resize((w, h), Image.LANCZOS)
        worst = max(high for _, high in ImageChops.difference(joined, whole).getextrema())
        self.assertLessEqual(worst, 2)


class AppTest(Base):
    def start(self, path=None, size="900x1000", **settings):
        state.save_settings({**state.load_settings(), **settings})
        self.errors = []
        patcher = mock.patch.object(app_module.messagebox, "showerror",
                                    lambda title, text, **k: self.errors.append(text))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = tk.Tk()
        self.crashes = []
        self.root.report_callback_exception = lambda *e: self.crashes.append(e)
        self.app = app_module.ComicReaderApp(self.root, path)
        self.root.geometry(size + "+4000+0")
        self.addCleanup(self.finish)
        self.wait()
        return self.app

    def finish(self):
        if self.root:
            self.app._on_close()
            self.root = None
        self.assertEqual(self.crashes, [])

    def idle(self):
        a = self.app
        return not (a._opening or a.view.missing_visible or a.view._scroll_job
                    or a.view._resize_job or a.thumbs.missing)

    def wait(self, extra=0.1, timeout=15):
        end = time.time() + timeout
        self.pump(extra)
        while not self.idle():
            self.assertLess(time.time(), end, "demorou demais")
            self.pump(0.02)
        self.pump(extra)

    def pump(self, seconds):
        self.root.after(int(seconds * 1000), self.root.quit)
        self.root.mainloop()

    def test_zoom_is_sharp(self):
        app = self.start(self.cbz(sizes=[(1988, 3056)] * 3))
        app.turn(1)
        self.wait()
        for _ in range(4):
            app.zoom_in()
        self.wait()
        _, page, w, h, col, row = job = app.view._tile_jobs(
            app.view._placements(1, *reversed(app.view._origin()))[0], 0, 900, 900)[0]
        self.assertGreater(h, 2000)
        tile = app.view.tiles[job]
        sharp = page_image(2, (1988, 3056)).resize((w, h), Image.LANCZOS).crop(
            (col * TILE, row * TILE, col * TILE + tile.width, row * TILE + tile.height))
        diff = ImageChops.difference(tile, sharp).convert("L")
        self.assertLess(sum(i * n for i, n in enumerate(diff.histogram())) / (tile.width * tile.height), 4)

    def test_next_never_gets_stuck(self):
        mixed = [(1988, 3056)] * 3 + [(3976, 3056)] * 5 + [(700, 4000)] * 3 + [(800, 400)] * 4
        path = self.cbz(sizes=mixed)
        for mode in ("continuous", "single"):
            app = self.start(path, mode=mode)
            app.view.goto(0)
            seen = [app.view.page]
            for _ in mixed:
                app.turn(1)
                self.pump(0.02)
                seen.append(app.view.page)
            self.assertEqual(seen, [*range(len(mixed)), len(mixed) - 1], mode)
            for page in (12, 4, 1, 9):
                app.page_entry.delete(0, "end")
                app.page_entry.insert(0, str(page))
                app._go_to_entry()
                self.wait()
                self.assertEqual(app.view.page + 1, page, mode)
            self.finish()

    def test_continuous_keeps_place(self):
        app = self.start(self.cbz(sizes=[(1000, 1500)] * 10), mode="continuous")
        app.view.goto(5)
        app.view.scroll_by(300)
        self.wait()
        before = app.view.position()
        self.assertGreater(before, 0.1)
        self.root.geometry("750x700+4000+0")
        self.wait()
        self.assertEqual(app.view.page, 5)
        self.assertAlmostEqual(app.view.position(), before, delta=0.01)
        self.finish()
        app = self.start(self.path("a.cbz"), size="750x700")
        self.assertEqual(app.view.page, 5)
        self.assertAlmostEqual(app.view.position(), before, delta=0.05)

    def test_zoom_keeps_point_under_cursor(self):
        for mode in ("single", "continuous"):
            app = self.start(self.cbz(), mode=mode)
            app.view.goto(2)
            app.zoom_in()
            app.zoom_in()
            self.wait()
            view, at = app.view, (500, 400)

            def under():
                for p, x, y, w, h in view._placements(2, view._origin()[1], view._origin()[0]):
                    return (at[0] - x) / w, (at[1] - y) / h
            a = under()
            view.set_zoom(view.zoom * 1.5, at)
            b = under()
            self.assertAlmostEqual(a[0], b[0], delta=0.01)
            self.assertAlmostEqual(a[1], b[1], delta=0.01)
            self.finish()

    def test_failed_open_keeps_current(self):
        app = self.start(self.cbz())
        app.turn(1)
        with open(self.path("ruim.cbz"), "wb") as f:
            f.write(b"PK\x03\x04lixo")
        app.open_file(self.path("ruim.cbz"))
        self.wait()
        self.assertEqual(len(self.errors), 1)
        self.assertEqual(app.archive.page_count, 6)
        self.assertEqual(app.view.page, 1)
        self.assertTrue(self.root.title().startswith("a.cbz"))

    def test_corrupt_page_does_not_stop_reading(self):
        app = self.start(self.cbz(extra=[("p2b.jpg", b"lixo")]))
        for mode in ("single", "double", "continuous"):
            app.set_mode(mode)
            app.view.goto(0)
            for _ in range(7):
                app.turn(1)
                self.wait(0.03)
            self.assertEqual(app.view.page, 6 if mode != "double" else 5, mode)
        app.set_mode("single")
        app.view.goto(2)
        self.wait()
        self.assertIn(("error", 2), app.view._items)

    def test_double_and_manga(self):
        app = self.start(self.cbz(), mode="double", manga=True)
        app.turn(1)
        self.wait()
        r = app.view.row_of[app.view.page]
        order = [pl[0] for pl in app.view._placements(r, 0, 0)]
        self.assertEqual(order, [2, 1])
        app.turn(-1, physical=True)  # seta para a esquerda avanca no manga
        self.assertEqual(app.view.page, 3)

    def test_wheel_turns_page_at_the_end(self):
        app = self.start(self.cbz(), fit={"single": "width"})
        event = mock.Mock(delta=-120)
        for _ in range(12):
            app._on_wheel(event)
            self.wait(0.12)
            if app.view.page:
                break
        self.assertEqual((app.view.page, app.view.y), (1, 0))
        self.pump(0.3)
        app._on_wheel(mock.Mock(delta=120))
        self.assertEqual(app.view.page, 0)
        self.assertFalse(app.view.can_scroll(1))  # volta pelo fim da pagina

    def test_remembers_window_and_mode(self):
        app = self.start(self.cbz())
        app.set_mode("continuous")
        app.toggle_thumbs()
        self.wait()
        self.finish()
        saved = state.load_settings()
        self.assertEqual((saved["mode"], saved["thumbs"]), ("continuous", True))
        self.assertTrue(saved["geometry"].startswith("900x1000"))

    def test_all_buttons_fit_in_smallest_window(self):
        app = self.start(self.cbz(), size="300x300")
        for mode in ("single", "double", "continuous"):
            app.set_mode(mode)
            self.wait()
            button = app.full_button
            right = button.winfo_rootx() + button.winfo_width() - self.root.winfo_rootx()
            self.assertLessEqual(right, self.root.winfo_width(), mode)
            self.assertGreater(button.winfo_width(), 20, mode)

    def test_fullscreen_round_trip(self):
        app = self.start(self.cbz(), thumbs=True)
        app.turn(1)
        app.toggle_fullscreen()
        self.wait(0.4)
        self.assertEqual(app.view.viewport, (self.root.winfo_width(), self.root.winfo_height()))
        app._on_motion(mock.Mock(y=1))
        self.assertEqual(app.toolbar.winfo_manager(), "place")
        app._on_motion(mock.Mock(y=200))
        self.assertEqual(app.toolbar.winfo_manager(), "")
        app._escape()
        self.wait(0.4)
        self.assertEqual(app.toolbar.winfo_manager(), "pack")
        self.assertTrue(app.thumbs.winfo_ismapped())
        self.assertEqual(app.view.page, 1)

    def test_keyboard(self):
        app = self.start(self.cbz())
        self.root.focus_force()
        app.view.focus_force()
        self.pump(0.2)
        for key, page in (("<Right>", 1), ("<space>", 2), ("<Next>", 3), ("<Left>", 2),
                          ("<Prior>", 1), ("<End>", 5), ("<Home>", 0), ("<Down>", 1)):
            self.root.event_generate(key)
            self.wait(0.03)
            self.assertEqual(app.view.page, page, key)
        app.page_entry.focus_force()
        self.pump(0.1)
        for key in ("<Right>", "<space>", "<m>", "<equal>"):
            app.page_entry.event_generate(key)
        self.pump(0.1)
        self.assertEqual((app.view.page, app.view.zoom, app.settings["manga"]), (1, 1.0, False))
        app._leave_entry()
        self.pump(0.1)
        self.assertEqual(app.page_entry.get(), "2")

    def test_home_lists_recents(self):
        app = self.start(self.cbz())
        app.view.goto(3)
        app.go_home()
        self.wait()
        (path, entry), = app.home.items
        self.assertEqual((entry["page"], entry["total"]), (3, 6))
        self.assertIn(path, app.home.covers)
        app.open_file(path)
        self.wait()
        self.assertEqual(app.view.page, 3)

    def test_high_zoom_uses_little_memory(self):
        app = self.start(self.cbz(sizes=[(2000, 3000)] * 4), mode="continuous", size="1900x1000")
        app.view.set_zoom(5)
        self.wait(0.5)
        self.assertLess(app.view._tiles_bytes, 150 * 2 ** 20)


if __name__ == "__main__":
    unittest.main()
