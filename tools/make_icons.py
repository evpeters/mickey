"""Make the Mickey home screen icons from static/icons/source.png.

Run:  ./.venv/bin/python tools/make_icons.py
Needs Pillow (development only, not in requirements.txt).
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "static" / "icons"
SOURCE = OUT / "source.png"
# Standard icons use the full square art. The maskable icon leaves a margin so
# the hand and ticket stay inside the safe circle on Android launchers.
TARGETS = (32, 180, 192, 512)
MASKABLE_SIZE = 512
MASKABLE_ART = 410


def maskable(source: Image.Image) -> Image.Image:
    """Shrink the art onto a soft red background for the safe circle."""
    bg = source.resize((MASKABLE_SIZE, MASKABLE_SIZE), Image.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(46))

    art = source.resize((MASKABLE_ART, MASKABLE_ART), Image.LANCZOS)
    offset = (MASKABLE_SIZE - MASKABLE_ART) // 2

    # Feather the art edges into the background so no square seam shows.
    feather = Image.new("L", (MASKABLE_SIZE, MASKABLE_SIZE), 0)
    draw = ImageDraw.Draw(feather)
    inset = 14
    draw.rectangle(
        (offset + inset, offset + inset, offset + MASKABLE_ART - inset, offset + MASKABLE_ART - inset),
        fill=255,
    )
    feather = feather.filter(ImageFilter.GaussianBlur(10)).crop(
        (offset, offset, offset + MASKABLE_ART, offset + MASKABLE_ART)
    )
    bg.paste(art, (offset, offset), feather)
    return bg


def main() -> None:
    if not SOURCE.exists():
        raise SystemExit(f"missing {SOURCE}")
    OUT.mkdir(parents=True, exist_ok=True)
    source = Image.open(SOURCE).convert("RGB")
    if source.width != source.height:
        edge = min(source.size)
        left = (source.width - edge) // 2
        top = (source.height - edge) // 2
        source = source.crop((left, top, left + edge, top + edge))

    for size in TARGETS:
        icon = source.resize((size, size), Image.LANCZOS)
        icon.save(OUT / f"icon-{size}.png")

    maskable(source).save(OUT / "icon-maskable-512.png")
    print("wrote", ", ".join(sorted(p.name for p in OUT.glob("icon-*.png"))))


if __name__ == "__main__":
    main()
