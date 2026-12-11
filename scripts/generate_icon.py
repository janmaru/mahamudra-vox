"""Genera app_icon.ico, l'icona di Vox.exe: un microfono bianco su un cerchio blu.

Serve Pillow (extra `build`: `pip install -e ".[build]"`). Dalla radice del progetto:

    .\\.venv\\Scripts\\python.exe scripts\\generate_icon.py
    .\\.venv\\Scripts\\python.exe scripts\\generate_icon.py --preview anteprima.png
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = ROOT / "app_icon.ico"
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]

TOP = (59, 130, 246)       # blu chiaro, in alto
BOTTOM = (30, 58, 138)     # blu scuro, in basso
WHITE = (255, 255, 255, 255)


def build_master(size: int = 1024) -> Image.Image:
    """Disegna a `size` px (le misure sono su una griglia di 1024) e restituisce l'immagine RGBA."""
    k = size / 1024

    def box(*coords: float) -> tuple[float, ...]:
        return tuple(c * k for c in coords)

    # Sfondo: cerchio con un gradiente verticale, fuori dal cerchio trasparente.
    gradient = Image.new("RGBA", (size, size))
    pixels = ImageDraw.Draw(gradient)
    for y in range(size):
        t = y / (size - 1)
        color = tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)) + (255,)
        pixels.line([(0, y), (size, y)], fill=color)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    image.paste(gradient, (0, 0), mask)

    d = ImageDraw.Draw(image)
    # Capsula del microfono.
    d.rounded_rectangle(box(396, 190, 628, 560), radius=116 * k, fill=WHITE)
    # Staffa a U attorno alla capsula (la metà bassa di un cerchio, centro (512, 540), raggio 200).
    d.arc(box(312, 340, 712, 740), start=0, end=180, fill=WHITE, width=round(40 * k))
    # Gambo e base.
    d.rectangle(box(492, 730, 532, 830), fill=WHITE)
    d.rounded_rectangle(box(384, 810, 640, 856), radius=23 * k, fill=WHITE)
    return image


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--preview", type=Path, default=None, help="salva anche un PNG 512x512 di anteprima")
    args = parser.parse_args()

    # Si disegna grande e si riduce: i bordi restano morbidi anche a 16 px.
    master = build_master(1024)
    master.save(OUTPUT_PATH, format="ICO", sizes=[(s, s) for s in ICO_SIZES])
    print(f"Icona scritta in {OUTPUT_PATH}")
    if args.preview:
        master.resize((512, 512), Image.LANCZOS).save(args.preview)
        print(f"Anteprima scritta in {args.preview}")


if __name__ == "__main__":
    main()
