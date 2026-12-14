"""Draw the Mickey home screen icons as PNG files.

Run:  ./.venv/bin/python tools/make_icons.py
Needs Pillow (development only, not in requirements.txt).
"""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "static" / "icons"
RED = (230, 34, 42, 255)
YELLOW = (255, 199, 44, 255)
SUPERSAMPLE = 4


def draw_mark(size: int, inset: float) -> Image.Image:
    """Yellow head and ears on red, drawn at 4x then shrunk for smooth edges."""
    big = size * SUPERSAMPLE
    image = Image.new("RGBA", (big, big), RED)
    draw = ImageDraw.Draw(image)

    # Mark box, scaled from the 64x64 artwork in index.html.
    box = big * (1 - inset)
    left = (big - box) / 2
    unit = box / 64
    cx = left + 32 * unit
    eye = left + 39 * unit
    ear = left + 21 * unit

    def circle(x: float, y: float, radius: float) -> None:
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=YELLOW)

    circle(cx, eye, 14 * unit)
    circle(left + 14 * unit, ear, 8.5 * unit)
    circle(left + 50 * unit, ear, 8.5 * unit)
    return image.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    targets = [(180, 0.18), (192, 0.18), (512, 0.18)]
    for size, inset in targets:
        draw_mark(size, inset).convert("RGB").save(OUT / f"icon-{size}.png")
    # Maskable icons keep the mark inside the safe circle.
    draw_mark(512, 0.34).convert("RGB").save(OUT / "icon-maskable-512.png")
    print("wrote", ", ".join(sorted(p.name for p in OUT.iterdir())))


if __name__ == "__main__":
    main()
