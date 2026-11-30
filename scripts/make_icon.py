"""Draw the app icon: a white "J" on an orange-to-red rounded square, at every Windows icon size.

    python scripts/make_icon.py        -> packaging/jarvis.ico (16, 20, 24, 32, 40, 48, 64, 96, 128, 256 px)
                                           and packaging/jarvis.png (256 px, for the README and the wizard)
Drawn at 1024 px and scaled down, so small sizes stay crisp.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "packaging"
SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
TOP, BOTTOM = (255, 140, 0), (232, 65, 24)  # the tray icon's orange, into red


def draw(size=1024):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gradient = Image.new("RGBA", (size, size))
    pixels = gradient.load()
    for y in range(size):
        t = y / (size - 1)
        colour = tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)) + (255,)
        for x in range(size):
            pixels[x, y] = colour
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.22), fill=255)
    img.paste(gradient, (0, 0), mask)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("segoeuib.ttf", int(size * 0.72))
    except OSError:
        font = ImageFont.truetype("arialbd.ttf", int(size * 0.72))
    box = d.textbbox((0, 0), "J", font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((size - w) / 2 - box[0] - size * 0.02, (size - h) / 2 - box[1]), "J", font=font, fill="white")
    return img


def main():
    OUT.mkdir(exist_ok=True)
    big = draw()
    big.resize((256, 256), Image.LANCZOS).save(OUT / "jarvis.png")
    images = [big.resize((s, s), Image.LANCZOS) for s in SIZES]
    images[-1].save(OUT / "jarvis.ico", sizes=[(s, s) for s in SIZES], append_images=images[:-1])
    print(f"wrote {OUT / 'jarvis.ico'} and {OUT / 'jarvis.png'}")


if __name__ == "__main__":
    main()
