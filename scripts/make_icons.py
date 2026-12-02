"""Draw SIGNAL's radar mark as PNG/ICO icons (same geometry as apps/web/components/logo.tsx).

    python scripts/make_icons.py apps/web/public   (then copy favicon.ico into apps/web/app/)
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

BG, LIME = (11, 13, 16, 255), (198, 244, 50, 255)


def mark(size: int, maskable: bool = False) -> Image.Image:
    s = 8  # supersample
    big = size * s
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if maskable:  # full-bleed background; glyph inside the central 80% safe zone
        d.rectangle([0, 0, big, big], fill=BG)
        scale, off = big * 0.72 / 140, big * 0.14
    else:
        d.rounded_rectangle([0, 0, big - 1, big - 1], radius=int(34 / 140 * big), fill=BG)
        scale, off = big / 140, 0.0

    def p(v: float) -> float:
        return off + v * scale

    w = int(11 * scale)
    for r, alpha in (
        (62, 140),
        (34, 255),
    ):  # each arc solid on its own layer, then faded as a whole (no overlap blobs)
        layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        rr = (
            r * scale + w / 2
        )  # Pillow draws the width inward: grow the box so the stroke is centred on radius r
        cx0, cy0 = p(44), p(96)
        ld.arc([cx0 - rr, cy0 - rr, cx0 + rr, cy0 + rr], start=270, end=360, fill=LIME, width=w)
        cap = w / 2  # round caps at both ends, centred on the stroke
        for cx, cy in ((cx0, cy0 - r * scale), (cx0 + r * scale, cy0)):
            ld.ellipse([cx - cap, cy - cap, cx + cap, cy + cap], fill=LIME)
        if alpha < 255:
            layer.putalpha(layer.getchannel("A").point(lambda a, k=alpha: a * k // 255))
        img = Image.alpha_composite(img, layer)
    d = ImageDraw.Draw(img)
    d.ellipse([p(44 - 12), p(96 - 12), p(44 + 12), p(96 + 12)], fill=LIME)
    return img.resize((size, size), Image.LANCZOS)


def main(out: Path) -> None:
    mark(192).save(out / "icon-192.png")
    mark(512).save(out / "icon-512.png")
    mark(512, maskable=True).save(out / "icon-maskable-512.png")
    mark(180).save(out / "apple-touch-icon.png")
    mark(256).save(out / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
