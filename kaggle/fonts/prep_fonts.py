"""Fabrique les polices statiques du montage (karaoké et affiche, rendues par libass) à partir des polices variables
sous licence OFL 1.1. libass prend l'instance par défaut d'une police variable : on fige donc le poids voulu et on
donne à chaque police un nom de famille propre (aucune des trois licences ne déclare de nom réservé).

Sources :
- VocaliaTexte.ttf  <- site/fonts/atkinson-next-var.woff2 (Atkinson Hyperlegible Next, OFL 1.1), wght 700
- VocaliaTitre.ttf  <- site/fonts/fraunces-var.woff2 (Fraunces, OFL 1.1), wght 700, opsz 72
- VocaliaHebreu.ttf <- NotoSansHebrew[wdth,wght].ttf (google/fonts, ofl/notosanshebrew, OFL 1.1), wght 700, wdth 100

Usage : python3 prep_fonts.py <racine du dépôt> <NotoSansHebrew[wdth,wght].ttf> <dossier de sortie>
Sortie reproductible (horodatage de la police source conservé)."""
import sys

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer


def make_static(src, dst, axes, family):
    f = TTFont(src, recalcTimestamp=False)
    f.flavor = None  # woff2 -> TTF
    if "fvar" in f:
        f = instancer.instantiateVariableFont(f, axes)
    name = f["name"]
    version = (name.getDebugName(5) or "").replace("Version ", "").split(";")[0] or "1.0"
    for rec in list(name.names):
        if rec.nameID in (16, 17, 21, 22, 25):
            name.removeNames(nameID=rec.nameID)
    ps = family.replace(" ", "")
    for nid, value in ((1, family), (2, "Regular"), (3, f"{version};{ps}"), (4, family), (6, ps)):
        name.setName(value, nid, 3, 1, 0x409)
        name.setName(value, nid, 1, 0, 0)
    f["OS/2"].fsSelection = (f["OS/2"].fsSelection & ~0b1100001) | 0b1000000  # REGULAR, ni gras ni italique
    f["head"].macStyle = 0
    f.save(dst)
    print(dst, len(f.getBestCmap()), "caractères")


if __name__ == "__main__":
    repo, hebrew, out = sys.argv[1:4]
    make_static(f"{repo}/site/fonts/atkinson-next-var.woff2", f"{out}/VocaliaTexte.ttf", {"wght": 700}, "Vocalia Texte")
    make_static(f"{repo}/site/fonts/fraunces-var.woff2", f"{out}/VocaliaTitre.ttf", {"wght": 700, "opsz": 72},
                "Vocalia Titre")
    make_static(hebrew, f"{out}/VocaliaHebreu.ttf", {"wght": 700, "wdth": 100}, "Vocalia Hebreu")
