"""
Leitor de HQ em Python (CBR, CBZ, CB7 e PDF).

Uso:
    python cbr_reader.py [caminho_do_arquivo]
"""

import sys

try:
    import PIL  # noqa: F401
except ImportError:
    print("A biblioteca Pillow nao esta instalada. Rode: pip install -r requirements.txt")
    sys.exit(1)

from leitor.app import main

if __name__ == "__main__":
    main()
