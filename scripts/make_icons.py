"""Render the JARVIS app icon (same design as jarvis/ui/logo.svg) to PNG + Windows .ico.

    .venv\\Scripts\\python scripts\\make_icons.py
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "jarvis" / "ui" / "icons"
S = 2048  # supersampled canvas; downscaled for clean anti-aliasing


def radial(size, cx, cy, r, stops):
    """RGBA radial gradient; stops = [(t, (r,g,b,a)), ...]."""
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    t = np.clip(np.hypot(x - cx, y - cy) / r, 0, 1)
    ts = np.array([s[0] for s in stops], np.float32)
    cols = np.array([s[1] for s in stops], np.float32)
    out = np.stack([np.interp(t, ts, cols[:, c]) for c in range(4)], -1)
    return Image.fromarray(out.astype(np.uint8), "RGBA")


def ring_layer(alpha, front_only=False, satellite=False):
    k = S / 1024
    lay = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    rx, ry, w = 390 * k, 112 * k, int(13 * k)
    c = S / 2
    d.ellipse((c - rx, c - ry, c + rx, c + ry), outline=(255, 255, 255, alpha), width=w)
    if front_only:  # keep the half that passes in front of the sphere, feathered so the ends blend
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rectangle((0, c + 6 * k, S, S), fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(28 * k))
        a = np.array(lay.getchannel("A")).astype(np.float32) * (np.array(mask).astype(np.float32) / 255)
        lay.putalpha(Image.fromarray(a.astype(np.uint8)))
    if satellite:
        sx, sy, sr = c + 300 * k, c + 71.5 * k, 22 * k
        d = ImageDraw.Draw(lay)
        d.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(255, 255, 255, 255))
    return lay.rotate(22, resample=Image.BICUBIC, center=(c, c))  # PIL rotates counter-clockwise = SVG rotate(-22)


def render() -> Image.Image:
    k = S / 1024
    # tile: vertical gradient inside an Apple-style rounded square
    grad = np.linspace([42, 42, 46], [5, 5, 6], S, dtype=np.float32)[:, None, :].repeat(S, 1)
    tile = Image.fromarray(grad.astype(np.uint8), "RGB").convert("RGBA")
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(230 * k), fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(tile, (0, 0), mask)
    ImageDraw.Draw(img).rounded_rectangle((3, 3, S - 4, S - 4), radius=int(229 * k), outline=(255, 255, 255, 20), width=int(3 * k))
    # soft glow, back half of the orbit, sphere, front half + satellite
    img.alpha_composite(radial(S, S / 2, S / 2, 400 * k, [(0, (255, 255, 255, 56)), (1, (255, 255, 255, 0))]))
    img.alpha_composite(ring_layer(72))
    c, r = S / 2, 250 * k
    sphere = radial(S, c - 0.12 * 2 * r * 1.0 + 0.0, c - 0.36 * r, 1.5 * r,
                    [(0, (255, 255, 255, 255)), (0.22, (228, 230, 234, 255)), (0.58, (141, 144, 151, 255)),
                     (0.9, (43, 44, 48, 255)), (1, (24, 24, 27, 255))])
    smask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(smask).ellipse((c - r, c - r, c + r, c + r), fill=255)
    sph = Image.new("RGBA", (S, S), (0, 0, 0, 0)); sph.paste(sphere, (0, 0), smask)
    img.alpha_composite(sph)
    # rim light: a soft crescent of reflected light along the lower-right edge, like polished metal
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(rim).ellipse((c - r + 6 * k, c - r + 6 * k, c + r - 6 * k, c + r - 6 * k), outline=(255, 255, 255, 150), width=int(10 * k))
    rim = rim.filter(ImageFilter.GaussianBlur(7 * k))
    side = radial(S, c + 0.55 * r, c + 0.75 * r, 1.25 * r, [(0, (255, 255, 255, 255)), (1, (255, 255, 255, 0))])
    rim.putalpha(Image.fromarray((np.array(rim.getchannel("A")).astype(np.float32) * np.array(side.getchannel("A")) / 255
                                  * np.array(smask) / 255).astype(np.uint8)))
    img.alpha_composite(rim)
    img.alpha_composite(ring_layer(230, front_only=True, satellite=True))
    final = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    final.paste(img, (0, 0), mask)  # keep everything inside the tile
    return final


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    big = render()
    for px in (1024, 512, 256, 192, 128, 64, 32):
        big.resize((px, px), Image.LANCZOS).save(OUT / f"icon-{px}.png")
    big.resize((256, 256), Image.LANCZOS).save(
        OUT / "jarvis.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
