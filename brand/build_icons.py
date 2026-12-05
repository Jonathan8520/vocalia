#!/usr/bin/env python3
"""Génère le logo Vocalia (SVG) et ses déclinaisons PNG/ICO pour le site.
Usage : python3 brand/build_icons.py   (nécessite node + playwright pour le rendu)
Le motif : un « V » dont la branche droite est la hampe d'une croche, la tête de note au creux du V.
"""
import os, subprocess
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND = os.path.join(ROOT, "brand")
ICONS = os.path.join(ROOT, "site", "icons")
PLUM, CORAL, APRI, CREAM = "#2B1838", "#FF6A55", "#FFB547", "#FFF4E6"

GRAD = (f'<linearGradient id="vg" gradientUnits="userSpaceOnUse" x1="96" y1="64" x2="416" y2="448">'
        f'<stop offset="0" stop-color="{APRI}"/><stop offset="1" stop-color="{CORAL}"/></linearGradient>')


def mark(col=PLUM, head=None, shine=True, scale=1.0):
    head = head or col
    t = f"translate(256 256) scale({scale}) translate(-256 -256) translate(-16 -10)"
    s = (f'<g transform="{t}">'
         f'<path d="M150 128 L236 344" stroke="{col}" stroke-width="60" stroke-linecap="round" fill="none"/>'
         f'<path d="M268 350 L340 112 C 372 128 404 152 404 206" stroke="{col}" stroke-width="46" '
         f'stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
         f'<ellipse cx="238" cy="362" rx="70" ry="52" transform="rotate(-24 238 362)" fill="{head}"/>')
    if shine:
        s += f'<ellipse cx="222" cy="350" rx="22" ry="12" transform="rotate(-24 222 350)" fill="{CREAM}" opacity=".35"/>'
    return s + "</g>"


def svg(body, defs=GRAD):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><defs>{defs}</defs>{body}</svg>\n'


FILES = {
    # Icône principale (coins arrondis)
    "logo.svg": svg(f'<rect width="512" height="512" rx="116" fill="url(#vg)"/>' + mark()),
    # Motif seul, pour l'en-tête du site sur fond clair
    "logo-mark.svg": svg(mark(PLUM, CORAL, shine=False), defs=""),
    # Version claire du motif, pour fonds sombres
    "logo-mark-light.svg": svg(mark(CREAM, APRI, shine=False), defs=""),
    # Fond plein bord à bord (maskable / apple-touch) : motif réduit dans la zone sûre
    "logo-full.svg": svg(f'<rect width="512" height="512" fill="url(#vg)"/>' + mark(scale=0.78)),
    # Apple arrondit lui-même les coins : motif un peu plus grand
    "logo-apple.svg": svg(f'<rect width="512" height="512" fill="url(#vg)"/>' + mark(scale=0.9)),
}


def render(src, dst, size, bg=None):
    cmd = ["node", os.path.join(BRAND, "render.cjs"), src, dst, str(size)]
    if bg:
        cmd.append(bg)
    subprocess.run(cmd, check=True)


def main():
    for name, content in FILES.items():
        with open(os.path.join(BRAND, name), "w") as f:
            f.write(content)
    os.makedirs(ICONS, exist_ok=True)
    with open(os.path.join(ICONS, "favicon.svg"), "w") as f:
        f.write(FILES["logo.svg"])
    with open(os.path.join(ICONS, "logo-mark.svg"), "w") as f:
        f.write(FILES["logo-mark.svg"])
    logo, full = os.path.join(BRAND, "logo.svg"), os.path.join(BRAND, "logo-full.svg")
    render(logo, os.path.join(ICONS, "icon-192.png"), 192)
    render(logo, os.path.join(ICONS, "icon-512.png"), 512)
    render(full, os.path.join(ICONS, "maskable-512.png"), 512)
    render(full, os.path.join(ICONS, "maskable-192.png"), 192)
    render(os.path.join(BRAND, "logo-apple.svg"), os.path.join(ICONS, "apple-touch-icon.png"), 180)
    render(logo, os.path.join(ICONS, "favicon-48.png"), 48)
    img = Image.open(os.path.join(ICONS, "favicon-48.png")).convert("RGBA")
    img.save(os.path.join(ROOT, "site", "favicon.ico"), sizes=[(16, 16), (32, 32), (48, 48)])
    os.remove(os.path.join(ICONS, "favicon-48.png"))
    render(logo, os.path.join(ICONS, "favicon-32.png"), 32)
    print("Icônes générées dans", ICONS)


if __name__ == "__main__":
    main()
