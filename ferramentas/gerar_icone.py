"""Desenha o icone do programa e grava icon.ico na raiz do projeto.

Um quadrinho aberto com uma explosao de onomatopeia. Os tamanhos pequenos
usam um desenho mais simples, para continuarem legiveis.
"""

import math
import os

from PIL import Image, ImageDraw

S = 1024  # desenha grande e reduz, para as bordas sairem lisas
AMBER = "#f5a623"
RED = "#e5383b"
BLUE = "#2a9df4"
PAPER = "#fff8e7"
INK = "#14151b"


def burst(cx, cy, outer, inner, points, turn=0.0):
    """Estrela de explosao, como as onomatopeias dos quadrinhos."""
    result = []
    for i in range(points * 2):
        r = outer if i % 2 == 0 else inner
        a = math.pi * i / points + turn
        result.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return result


def outlined(draw, points, fill, width):
    draw.polygon(points, fill=fill)
    draw.line([*points, points[0], points[1]], fill=INK, width=width, joint="curve")


def draw_icon(simple):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    line = 52 if simple else 30
    d.rounded_rectangle((16, 16, S - 16, S - 16), 210, fill=AMBER)
    if not simple:
        # reticula de impressao, so no fundo
        dots = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dots)
        for row, y in enumerate(range(0, S, 52)):
            for x in range(-26 * (row % 2), S + 52, 52):
                r = 4 + 15 * y / S
                dd.ellipse((x - r, y - r, x + r, y + r), fill="#e07b12")
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rounded_rectangle((16, 16, S - 16, S - 16), 210, fill=255)
        img.paste(dots, (0, 0), Image.composite(dots.getchannel("A"), Image.new("L", (S, S), 0), mask))

    # livro aberto: duas paginas em perspectiva
    top, dip, bottom, mid = (210, 310, 750, 850) if simple else (330, 410, 800, 880)
    left = [(110, top), (S / 2, dip), (S / 2, mid), (110, bottom)]
    right = [(S - x, y) for x, y in left]
    outlined(d, left, PAPER, line)
    outlined(d, right, PAPER, line)

    def panel(x0, x1, v0, v1, fill, flip=False):
        """Quadro acompanhando a inclinacao da pagina."""
        def point(x, v):
            t = (x - 110) / (S / 2 - 110)
            y0, y1 = top + (dip - top) * t, bottom + (mid - bottom) * t
            return (S - x if flip else x), y0 + (y1 - y0) * v
        outlined(d, [point(x0, v0), point(x1, v0), point(x1, v1), point(x0, v1)],
                 fill, 18)

    if simple:
        d.polygon([(195, 325), (430, 385), (430, 735), (195, 680)], fill=BLUE)
        d.polygon([(S - 195, 325), (S - 430, 385), (S - 430, 735), (S - 195, 680)], fill=RED)
    else:
        panel(165, 455, 0.10, 0.50, BLUE)
        panel(165, 295, 0.58, 0.90, RED)
        panel(325, 455, 0.58, 0.90, AMBER)
        panel(165, 455, 0.52, 0.90, BLUE, flip=True)
        panel(165, 455, 0.10, 0.44, RED, flip=True)
    d.line((S / 2, dip, S / 2, mid), fill=INK, width=line)

    if not simple:
        outlined(d, burst(700, 290, 250, 158, 11, 0.12), RED, 30)
        outlined(d, burst(700, 290, 176, 112, 11, 0.12), "#ffd93d", 16)
        # ponto de exclamacao
        d.polygon([(670, 200), (736, 200), (720, 318), (686, 318)], fill=INK)
        d.ellipse((675, 338, 731, 394), fill=INK)
    return img


def main():
    detailed, simple = draw_icon(False), draw_icon(True)
    frames = [
        (simple if size <= 32 else detailed).resize((size, size), Image.LANCZOS)
        for size in (256, 128, 64, 48, 32, 24, 16)
    ]
    target = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icon.ico")
    frames[0].save(target, sizes=[f.size for f in frames], append_images=frames[1:])
    return frames


if __name__ == "__main__":
    main()
