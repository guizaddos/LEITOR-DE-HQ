"""Progresso de leitura, preferencias e capas dos quadrinhos recentes."""

import hashlib
import json
import os
import time

from . import paths


def _file(name):
    return os.path.join(paths.STATE_DIR, name)


def _load(name):
    path = _file(name)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    except ValueError:
        pass
    # conteudo invalido: guarda uma copia em vez de sobrescrever em silencio
    try:
        os.replace(path, path + ".corrompido")
    except OSError:
        pass
    return {}


def _save(name, data):
    """Grava num arquivo temporario e troca no final, para que uma queda de
    energia no meio da gravacao nao apague o progresso."""
    path = _file(name)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(paths.STATE_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


# ---------- progresso ----------

def _key(path):
    return os.path.abspath(path)


def _entries():
    return {k: v for k, v in _load("state.json").items() if isinstance(v, dict)}


def get_progress(path):
    """(pagina, posicao dentro da pagina) em que a leitura parou."""
    entry = _entries().get(_key(path), {})
    page, pos = entry.get("page", 0), entry.get("pos", 0.0)
    if not isinstance(page, int) or page < 0:
        page = 0
    if not isinstance(pos, (int, float)):
        pos = 0.0
    return page, float(pos)


def update_entry(path, **fields):
    # rele o arquivo antes de gravar: outra janela do leitor pode ter salvo
    # o progresso de outro quadrinho nesse meio tempo
    entries = _entries()
    entries.setdefault(_key(path), {}).update(fields)
    _save("state.json", entries)


def save_progress(path, page, pos, total):
    update_entry(path, page=page, pos=round(pos, 4), total=total,
                 when=int(time.time()), hidden=False)


def recents():
    """Quadrinhos ja abertos que ainda existem, do mais recente ao mais antigo."""
    items = [
        (path, entry) for path, entry in _entries().items()
        if not entry.get("hidden") and os.path.isfile(path)
    ]
    items.sort(key=lambda it: it[1].get("when", 0), reverse=True)
    return items


# ---------- preferencias ----------

DEFAULTS = {
    "mode": "single",
    "fit": {"single": "page", "double": "page", "continuous": "width"},
    "manga": False,
    "thumbs": False,
    "geometry": None,
    "maximized": False,
}


def load_settings():
    saved = _load("settings.json")
    result = dict(DEFAULTS, fit=dict(DEFAULTS["fit"]))
    if saved.get("mode") in result["fit"]:
        result["mode"] = saved["mode"]
    if isinstance(saved.get("fit"), dict):
        for mode, fit in saved["fit"].items():
            if mode in result["fit"] and fit in ("page", "width"):
                result["fit"][mode] = fit
    for name in ("manga", "thumbs", "maximized"):
        result[name] = bool(saved.get(name, result[name]))
    if isinstance(saved.get("geometry"), str):
        result["geometry"] = saved["geometry"]
    return result


def save_settings(settings):
    _save("settings.json", settings)


# ---------- capas ----------

def cover_path(path):
    name = hashlib.sha1(_key(path).encode("utf-8")).hexdigest() + ".jpg"
    return os.path.join(paths.STATE_DIR, "covers", name)


def save_cover(path, image):
    target = cover_path(path)
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        image.save(target, "JPEG", quality=88)
    except OSError:
        pass
