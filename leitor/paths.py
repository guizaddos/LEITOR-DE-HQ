"""Onde o programa guarda e procura as coisas."""

import os
import sys
import tempfile

# quando empacotado com PyInstaller (--onefile), __file__ aponta para a pasta
# temporaria de extracao, entao a pasta "real" do app vem de sys.executable.
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# recursos empacotados (como o icone) ficam em sys._MEIPASS quando frozen
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
ICON_PATH = os.path.join(RESOURCE_DIR, "icon.ico")

STATE_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "CBRReader")


def _is_writable(directory):
    try:
        os.makedirs(directory, exist_ok=True)
        with tempfile.TemporaryFile(dir=directory):
            return True
    except OSError:
        return False


_cache_dir = None


def cache_dir():
    """Pasta do cache: ao lado do programa ou, se ali nao der para gravar
    (ex.: Arquivos de Programas), na pasta de dados do usuario."""
    global _cache_dir
    if _cache_dir is None:
        base = APP_DIR
        # rodando direto de dist/: usa o cache do projeto em vez de duplicar
        parent = os.path.dirname(APP_DIR)
        if (os.path.basename(APP_DIR).lower() == "dist"
                and os.path.isfile(os.path.join(parent, "cbr_reader.py"))):
            base = parent
        preferred = os.path.join(base, "cache")
        if _is_writable(preferred):
            _cache_dir = preferred
        else:
            local = os.environ.get("LOCALAPPDATA", STATE_DIR)
            _cache_dir = os.path.join(local, "CBRReader", "cache")
    return _cache_dir
