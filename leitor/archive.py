"""Acesso as paginas de um quadrinho, seja qual for o formato do arquivo.

- ZIP (.cbz): lido direto
- RAR (.cbr) e 7z (.cb7): extraidos uma vez para o cache (7-Zip ou UnRAR)
- PDF: paginas desenhadas pelo pypdfium2
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile

from PIL import Image

from . import paths

IMAGE_EXTS = (".jpg", ".jpeg", ".jfif", ".png", ".gif", ".bmp", ".webp", ".avif",
              ".tif", ".tiff")
COMIC_PATTERNS = "*.cbr *.cbz *.cb7 *.pdf *.rar *.zip *.7z"

CACHE_MAX_BYTES = 10 * 1024 ** 3  # 10 GB: limite do cache de arquivos extraidos
STALE_PARTIAL_SECONDS = 3600
PDF_LONG_SIDE = 3300  # resolucao maxima (lado maior) das paginas de PDF


class ComicError(Exception):
    """Problema ao abrir, com mensagem pronta para mostrar ao usuario."""


class Cancelled(Exception):
    """O usuario cancelou a abertura."""


def natural_key(s):
    # re.split com grupo alterna texto, numero, texto, numero...
    return [int(t) if i % 2 else t.lower() for i, t in enumerate(re.split(r"(\d+)", s))]


def is_page(name):
    """Ignora o que nao e pagina, inclusive os arquivos ocultos que o macOS
    coloca nos ZIPs (__MACOSX/._pagina.jpg) e que nao sao imagens."""
    parts = name.replace("\\", "/").split("/")
    if "__MACOSX" in parts or parts[-1].startswith("."):
        return False
    return parts[-1].lower().endswith(IMAGE_EXTS)


def detect_format(filepath):
    """Formato real pela assinatura: muitos .cbr por ai sao ZIP renomeado."""
    with open(filepath, "rb") as f:
        header = f.read(1024)
    if header.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if header.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if header.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if b"%PDF-" in header:
        return "pdf"
    return None


def to_rgb(img):
    """Converte para RGB. Necessario antes de redimensionar: em imagens de
    paleta (PNG/GIF de 256 cores) o Pillow nao suaviza e a pagina fica serrilhada."""
    if img.mode == "RGB" and "transparency" not in img.info:
        return img
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        page = Image.new("RGB", rgba.size, "white")
        page.paste(rgba, mask=rgba.getchannel("A"))
        return page
    if img.mode.startswith("I"):  # tons de cinza de 16 bits
        img = img.convert("I").point(lambda v: v * (1 / 256)).convert("L")
    return img.convert("RGB")


# ---------- paginas ----------

class ComicArchive:
    """Base: lista de imagens. Pode ser usada por varias threads ao mesmo tempo."""

    names = ()
    closed = False

    @property
    def page_count(self):
        return len(self.names)

    def _open_image(self, index):
        raise NotImplementedError

    def size(self, index):
        """(largura, altura) lendo so o cabecalho da imagem."""
        with self._open_image(index) as img:
            return img.size

    def decode(self, index, reduction=1):
        """Pagina em RGB. reduction (1, 2, 4 ou 8) deixa o JPEG ser decodificado
        ja em tamanho reduzido, bem mais rapido do que inteiro."""
        with self._open_image(index) as img:
            if reduction > 1:
                w, h = img.size
                img.draft("RGB", (max(1, w // reduction), max(1, h // reduction)))
            img.load()
            return to_rgb(img)

    def close(self):
        self.closed = True


class ZipComic(ComicArchive):
    def __init__(self, filepath):
        try:
            self._zip = zipfile.ZipFile(filepath, "r")
        except zipfile.BadZipFile:
            raise ComicError("O arquivo está corrompido ou incompleto.") from None
        infos = [i for i in self._zip.infolist() if not i.is_dir() and is_page(i.filename)]
        if any(i.flag_bits & 0x1 for i in infos):
            self._zip.close()
            raise ComicError("O arquivo é protegido por senha.")
        self.names = sorted((i.filename for i in infos), key=natural_key)

    def _open_image(self, index):
        return Image.open(io.BytesIO(self._zip.read(self.names[index])))

    def size(self, index):
        with self._zip.open(self.names[index]) as f, Image.open(f) as img:
            return img.size

    def close(self):
        super().close()
        self._zip.close()


class FolderComic(ComicArchive):
    """Arquivo ja extraido numa pasta do cache."""

    def __init__(self, directory):
        self.directory = directory
        self.names = list_pages(directory)

    def _open_image(self, index):
        return Image.open(os.path.join(self.directory, self.names[index]))


class PdfComic(ComicArchive):
    def __init__(self, filepath):
        try:
            import pypdfium2
        except ImportError:
            raise ComicError(
                "Para abrir PDF falta a biblioteca pypdfium2.\n"
                "Rode: pip install -r requirements.txt"
            ) from None
        self._lock = threading.Lock()  # o PDFium nao aceita uso simultaneo
        try:
            self._pdf = pypdfium2.PdfDocument(filepath)
        except pypdfium2.PdfiumError as e:
            if "password" in str(e).lower():
                raise ComicError("O PDF é protegido por senha.") from None
            raise ComicError("O PDF está corrompido ou não pôde ser lido.") from None
        self.names = [f"Página {i + 1}" for i in range(len(self._pdf))]

    def _points(self, index):
        if self.closed:
            raise ComicError("Arquivo fechado.")
        return self._pdf.get_page_size(index)

    def size(self, index):
        with self._lock:
            w, h = self._points(index)
        scale = PDF_LONG_SIDE / max(w, h, 1)
        return max(1, round(w * scale)), max(1, round(h * scale))

    def decode(self, index, reduction=1):
        with self._lock:
            w, h = self._points(index)
            page = self._pdf[index]
            try:
                bitmap = page.render(scale=PDF_LONG_SIDE / max(w, h, 1) / reduction)
                img = bitmap.to_pil().convert("RGB").copy()
                bitmap.close()
                return img
            finally:
                page.close()

    def close(self):
        with self._lock:
            super().close()
            self._pdf.close()


def list_pages(directory):
    found = []
    for dirpath, _, filenames in os.walk(directory):
        rel = os.path.relpath(dirpath, directory)
        prefix = "" if rel == "." else rel.replace(os.sep, "/") + "/"
        found.extend(prefix + name for name in filenames if is_page(prefix + name))
    return sorted(found, key=natural_key)


# ---------- extracao (RAR e 7z) ----------

TOOL_DIRS = [
    os.path.join(os.environ.get(var, default), name)
    for name in ("7-Zip", "WinRAR")
    for var, default in (("ProgramFiles", r"C:\Program Files"),
                         ("ProgramFiles(x86)", r"C:\Program Files (x86)"))
]


def find_tool(fmt):
    """Procura o 7-Zip (abre RAR e 7z) ou, so para RAR, o UnRAR/WinRAR; no
    PATH e nos locais comuns de instalacao."""
    names = ["7z", "7za"] if fmt == "7z" else ["7z", "unrar", "rar"]
    for name in names:
        path = shutil.which(name)
        if path:
            return path
        for directory in TOOL_DIRS:
            candidate = os.path.join(directory, name + ".exe")
            if os.path.isfile(candidate):
                return candidate
    return None


def _cache_entry(filepath):
    """Pasta do cache deste arquivo, baseada em caminho + tamanho + data (se o
    arquivo mudar, o cache antigo e ignorado)."""
    st = os.stat(filepath)
    raw = f"{os.path.abspath(filepath)}|{st.st_size}|{int(st.st_mtime)}"
    return os.path.join(paths.cache_dir(), hashlib.sha1(raw.encode("utf-8")).hexdigest())


def is_cached(filepath):
    return os.path.isfile(os.path.join(_cache_entry(filepath), ".complete"))


def _dir_size(path):
    total = 0
    for dirpath, _, filenames in os.walk(path):
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return total


def evict_cache(keep):
    """Apaga restos de extracoes interrompidas e, se o cache passar do limite,
    as entradas usadas ha mais tempo. Nunca mexe nas pastas em keep."""
    root = paths.cache_dir()
    keep = {os.path.normcase(os.path.abspath(k)) for k in keep}
    entries = []
    total = 0
    for name in os.listdir(root):
        full = os.path.join(root, name)
        if not os.path.isdir(full):
            continue
        size = _dir_size(full)
        if os.path.normcase(os.path.abspath(full)) in keep:
            total += size
            continue
        try:
            last_used = os.path.getmtime(os.path.join(full, ".complete"))
        except OSError:
            # sem marcador = incompleta; as recentes podem ser de outra janela
            if time.time() - os.path.getmtime(full) > STALE_PARTIAL_SECONDS:
                shutil.rmtree(full, ignore_errors=True)
            continue
        total += size
        entries.append((last_used, size, full))
    for _, size, full in sorted(entries):
        if total <= CACHE_MAX_BYTES:
            break
        shutil.rmtree(full, ignore_errors=True)
        total -= size


def _run_extractor(tool, filepath, dest, progress, cancel):
    """Extrai tudo numa unica chamada: em RAR solido, ler pagina a pagina
    reprocessaria o arquivo desde o inicio a cada leitura."""
    if os.path.basename(tool).lower().startswith("7z"):
        # -p com senha vazia: arquivo protegido da erro em vez de ficar
        # esperando alguem digitar a senha
        cmd = [tool, "x", filepath, f"-o{dest}", "-y", "-bd", "-bb0", "-p"]
        ok_codes = (0, 1)  # 1 = concluido com avisos
    else:
        cmd = [tool, "x", "-y", "-idq", "-p-", filepath, dest + os.sep]
        ok_codes = (0, 1)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    expected = max(1, os.path.getsize(filepath))

    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, creationflags=flags)
        while True:
            try:
                code = proc.wait(0.25)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.wait()
                raise Cancelled()
            if progress is not None:
                # imagens quase nao comprimem: o tamanho ja extraido sobre o do
                # arquivo e uma boa medida do andamento
                progress(min(0.99, _dir_size(dest) / expected))
        log.seek(0)
        output = log.read().decode("utf-8", "replace")

    if code not in ok_codes:
        low = output.lower()
        if "password" in low or "encrypted" in low:
            raise ComicError("O arquivo é protegido por senha.")
        lines = [ln.strip() for ln in output.splitlines() if "error" in ln.lower()]
        detail = "\n".join(lines[:3]) or f"Código {code}"
        raise ComicError("Não foi possível extrair o arquivo. Ele pode estar "
                         f"corrompido ou incompleto.\n\n{detail}")


def _extract(filepath, fmt, progress, cancel, keep):
    entry = _cache_entry(filepath)
    marker = os.path.join(entry, ".complete")
    if os.path.isfile(marker) and list_pages(entry):
        try:
            os.utime(marker, None)  # usado agora (evict_cache apaga os mais antigos)
        except OSError:
            pass
        return entry

    tool = find_tool(fmt)
    if tool is None:
        raise ComicError(
            "Para abrir este arquivo é preciso ter o 7-Zip instalado.\n"
            "Baixe em https://www.7-zip.org/ e tente de novo."
        )
    root = paths.cache_dir()
    os.makedirs(root, exist_ok=True)
    needed = os.path.getsize(filepath) * 1.05
    if shutil.disk_usage(root).free < needed:
        raise ComicError(
            "Não há espaço em disco para extrair este arquivo.\n"
            f"São necessários cerca de {needed / 1024 ** 2:.0f} MB em {root}"
        )

    # extrai numa pasta provisoria e so renomeia no fim, para nunca deixar um
    # cache pela metade com cara de pronto
    partial = tempfile.mkdtemp(prefix="parcial-", dir=root)
    try:
        _run_extractor(tool, filepath, partial, progress, cancel)
        if not list_pages(partial):
            raise ComicError("Nenhuma imagem encontrada dentro do arquivo.")
        open(os.path.join(partial, ".complete"), "w").close()
        shutil.rmtree(entry, ignore_errors=True)
        for attempt in range(20):
            try:
                os.rename(partial, entry)
                break
            except OSError:
                # antivirus ainda examinando os arquivos recem-criados
                if attempt == 19:
                    raise
                time.sleep(0.25)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    evict_cache(keep=[entry, *keep])
    return entry


def open_comic(filepath, progress=None, cancel=None, keep=()):
    """Abre qualquer formato suportado. progress recebe de 0 a 1 durante a
    extracao; cancel e um threading.Event; keep sao pastas do cache em uso."""
    if not os.path.isfile(filepath):
        raise ComicError(f"Arquivo não encontrado:\n{filepath}")
    fmt = detect_format(filepath)
    if fmt is None:
        raise ComicError("Este arquivo não é um quadrinho em formato conhecido "
                         "(CBR, CBZ, CB7 ou PDF), ou está corrompido.")
    if fmt == "zip":
        archive = ZipComic(filepath)
    elif fmt == "pdf":
        archive = PdfComic(filepath)
    else:
        archive = FolderComic(_extract(filepath, fmt, progress, cancel, keep))
    if not archive.page_count:
        archive.close()
        raise ComicError("Nenhuma imagem encontrada dentro do arquivo.")
    return archive


def make_cover(archive, size=(280, 420)):
    w, h = archive.size(0)
    cover = archive.decode(0, pick_reduction((w, h), size))
    cover.thumbnail(size, Image.LANCZOS)
    return cover


def pick_reduction(natural, wanted):
    """Maior reducao que ainda deixa a imagem com pelo menos o tamanho pedido."""
    for reduction in (8, 4, 2):
        if natural[0] // reduction >= wanted[0] and natural[1] // reduction >= wanted[1]:
            return reduction
    return 1


def cleanup_stale_temp_extracts():
    """Remove pastas temporarias deixadas por versoes antigas do programa."""
    tmp = tempfile.gettempdir()
    try:
        for name in os.listdir(tmp):
            if name.startswith("cbrreader_"):
                shutil.rmtree(os.path.join(tmp, name), ignore_errors=True)
    except OSError:
        pass
