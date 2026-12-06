r"""Montage du clip (étape E8) et encodage des plans : ffmpeg seul, aucun GPU, aucun modèle.

Port du prototype testé (document de conception, 2.9 et 5), avec la définition de sortie, l'agrandissement, les
styles déterministes, la traduction et le montage par morceaux.

- encode_frames : images PNG d'un plan (RIFE, 32 i/s) -> MP4 intermédiaire par le démultiplexeur image2, nombre
  d'images contrôlé à l'égalité stricte (le démultiplexeur concat de video.encode donne 162 images au lieu de 161 à
  32 i/s, 5.1 et 6.7).
- windows : fenêtre de chaque créneau dans son plan (début : images [0, besoin) ; fin : [n - besoin, n)), avec le
  nombre d'images n MESURÉ sur le MP4 du plan ; jamais d'étirement, de ralenti ni d'image figée.
- build_graph : une seule commande ffmpeg : trim, variation fixe (miroir, recadrage, jamais animée), recadrage au vrai
  16:9 ou 9:16 et mise à l'échelle Lanczos (BT.601 -> BT.709), concat des créneaux d'une section, xfade de 0,5 s aux
  changements de section, puis chaîne finale : style déterministe (noir et blanc, rétro), CAS 0,4 sur la luma, fondu
  de sortie, karaoké ASS incrusté par libass (polices de kaggle/fonts), format yuv420p. Le graphe travaille en
  yuv444p (WORK_PIX_FMT) jusqu'à la fin : xfade n'accepte pas yuv420p dans ffmpeg 6.1, qui insérait sinon des
  conversions 420 -> 444 -> 420 automatiques (chrominance adoucie) dans les seules sections avec un fondu.
- build_ass : karaoké (\kf mot par mot ; \k pour une ligne en hébreu ou en arabe ; style Hebreu en Encoding -1 avec
  la marque de direction U+200F ou U+200E en tête), vers trop longs coupés, traduction française au-dessus du vers.
- make_videos : clip.mp4 (avec paroles) et clip_sans_paroles.mp4 (mêmes plans, sans ASS) ; H.264 High yuv420p,
  CRF 20 plafonné pour rester sous 60 Mo, faststart ; audio d'origine copié s'il est en AAC-LC, sinon AAC 192 k une
  seule fois depuis le fichier sans perte ; au-delà de MAX_INPUTS créneaux, morceaux intermédiaires sans perte.
- build_poster : affiche JPEG (image clé, bande prune floue, titre, signature VOCALIA).

Entrées : créneaux de cuts.py / storyboard.json (3.4) : {"k", "f0", "f1", "xin", "xout", "need", "shot", "var",
"window", ...} en images de sortie à 32 i/s ; vers du karaoké de timeline.karaoke_lines :
[{"n", "sweep", "words": [{"w", "s", "e"}]}]."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata

from .common import log

FPS_OUT = 32
FONTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts")
FONT_FILES = {"Texte": "VocaliaTexte.ttf", "Titre": "VocaliaTitre.ttf", "Hebreu": "VocaliaHebreu.ttf"}
FAMILIES = {"Texte": "Vocalia Texte", "Titre": "Vocalia Titre", "Hebreu": "Vocalia Hebreu"}
APRICOT, CREAM, PLUM = "#FFB547", "#FFF6EC", "#2B1838"   # charte : chanté, à chanter, contour

OUT_SIZES = {"16:9": (1280, 720), "9:16": (720, 1280)}   # sortie par défaut (agrandissement Lanczos + CAS)
WAN_SIZES = {"16:9": (832, 480), "9:16": (480, 832)}     # définition native des plans
NATIVE_BELOW_KBPS = 1500     # plafond de débit 720p plus bas (import long, ~5 min et plus) : sortie native
BUDGET_MB = 60.0             # WhatsApp : 64 Mo au plus pour une vidéo ; marge pour le conteneur
AUDIO_KBPS = 192
FADE_OUT_S = 0.8
XFADE = "fade"
SHARPEN = 0.4                # CAS sur la luma ; au-delà de 0,5 : halos
MAX_INPUTS = 64              # au-delà, montage par morceaux (graphe : ~20 Mo par entrée 832x480, 650 Mo mesurés pour 32)
STYLE_POST = {"cinema": "hue=s=0", "retro": "curves=preset=vintage,noise=c0s=7:c0f=t"}
UNSHARP = "unsharp=5:5:0.5:5:5:0"   # si le filtre cas manque
WORK_PIX_FMT = "yuv444p"    # format interne du graphe et des morceaux sans perte (xfade : pas de yuv420p en 6.1)

try:  # variations de cuts.py (même chantier) ; copie locale si le module change
    from .cuts import VARIATIONS as _CUT_VARIATIONS
except Exception:  # pragma: no cover
    _CUT_VARIATIONS = None
VARIATIONS = dict(_CUT_VARIATIONS or {
    "original": {},
    "miroir": {"hflip": True},
    "recadrage": {"zoom": 0.86, "ax": 0.5, "ay": 0.35},
    "miroir+recadrage": {"hflip": True, "zoom": 0.86, "ax": 0.5, "ay": 0.6},
})

HEBREW = re.compile(r"[֐-׿יִ-ﭏ]")
ARABIC = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
RLM, LRM = "‏", "‎"
BIDI_MARKS = {RLM, LRM}
_BIDI_CONTROLS = re.compile(r"[‎‏‪-‮⁦-⁩؜]")
_ZERO_WIDTH = re.compile(r"[​﻿­]")
_NARROW_SPACES = re.compile(r"[      ]")

# ---------------------------------------------------------------- outils


def _run(args, what="ffmpeg"):
    """Lance une commande (liste d'arguments, sans shell) ; erreur avec la fin de stderr si elle échoue."""
    r = subprocess.run(args, text=True, capture_output=True, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(f"{what} a échoué ({r.returncode}) : {(r.stderr or r.stdout or '')[-2500:]}")
    return (r.stdout or "") + (r.stderr or "")


def probe_json(path, *entries):
    return json.loads(_run(["ffprobe", "-v", "error", *entries, "-of", "json", path], "ffprobe"))


def _rate(s):
    num, _, den = str(s or "0/1").partition("/")
    try:
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe_video(path, count=True):
    """{"path", "frames", "width", "height", "fps", "duration_s", "codec", "pix_fmt"} ; frames compté en décodant."""
    entries = ["-select_streams", "v:0", "-show_entries",
               "stream=codec_name,pix_fmt,width,height,r_frame_rate,avg_frame_rate,nb_read_frames,nb_frames,duration"
               ":format=duration"]
    d = probe_json(path, *(["-count_frames"] if count else []), *entries)
    s = d["streams"][0]
    frames = s.get("nb_read_frames") if count else s.get("nb_frames")
    dur = s.get("duration") or d.get("format", {}).get("duration") or 0
    return {"path": path, "frames": int(frames or 0), "width": int(s["width"]), "height": int(s["height"]),
            "fps": round(_rate(s.get("avg_frame_rate")) or _rate(s.get("r_frame_rate")), 3),
            "duration_s": round(float(dur), 4), "codec": s.get("codec_name"), "pix_fmt": s.get("pix_fmt")}


def probe_audio(path):
    """{"codec", "profile", "kbps", "sample_rate", "channels"} du premier flux audio, ou None."""
    d = probe_json(path, "-select_streams", "a:0", "-show_entries",
                   "stream=codec_name,profile,bit_rate,sample_rate,channels:format=bit_rate")
    if not d.get("streams"):
        return None
    s = d["streams"][0]
    br = s.get("bit_rate") or d.get("format", {}).get("bit_rate")
    return {"codec": s.get("codec_name"), "profile": s.get("profile"), "kbps": round(int(br) / 1000) if br else None,
            "sample_rate": int(s.get("sample_rate") or 0), "channels": int(s.get("channels") or 0)}


def audio_duration_exact(path):
    """Durée de l'audio décodé (échantillons / fréquence), sans se fier à l'en-tête (MP3 : 75,0498 s annoncées pour
    75,000 s décodées, 5.9)."""
    sr = int(probe_json(path, "-select_streams", "a:0", "-show_entries", "stream=sample_rate")["streams"][0]["sample_rate"])
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1", "-f", "s16le", "-"],
                       check=True, capture_output=True)
    return len(p.stdout) / 2 / sr


def fesc(value):
    """Valeur d'option dans un graphe de filtres ffmpeg : échappement à deux niveaux (option : \\ ' : ; puis graphe :
    \\ ' [ ] , ;)."""
    s = re.sub(r"([\\':])", r"\\\1", str(value))
    return re.sub(r"([\\'\[\],;])", r"\\\1", s)


# ---------------------------------------------------------------- plans : PNG -> MP4 (5.1)

COMFY_PNG = re.compile(r"^(?P<prefix>.*)_(?P<num>\d{5,})_\.png$")


def frame_files(frames):
    """Images d'un plan, dans l'ordre. `frames` : liste de chemins (sortie de comfy.Server.run, noms ComfyUI
    <préfixe>_00001_.png ...) ou chemin de préfixe « dossier/préfixe ». Erreur si plusieurs préfixes sont mêlés ou si
    la numérotation a un trou (deux tentatives sous un même préfixe, image manquante)."""
    if isinstance(frames, str):
        folder, prefix = os.path.split(frames)
        found = []
        for name in os.listdir(folder or "."):
            m = COMFY_PNG.match(name)
            if m and m.group("prefix") == prefix:
                found.append(os.path.join(folder, name))
        frames = found
    named, other = [], []
    for p in frames:
        m = COMFY_PNG.match(os.path.basename(p))
        (named if m else other).append((m.group("prefix"), int(m.group("num")), p) if m else p)
    if named and other:
        raise ValueError("images de plan aux noms mêlés (ComfyUI et autres)")
    if not named:
        return sorted(other)
    if len({x[0] for x in named}) > 1:
        raise ValueError(f"images de plusieurs préfixes : {sorted({x[0] for x in named})[:4]}")
    named.sort(key=lambda x: x[1])
    nums = [x[1] for x in named]
    if nums != list(range(nums[0], nums[0] + len(nums))):
        raise ValueError(f"numérotation des images incomplète ({nums[0]} à {nums[-1]}, {len(nums)} images)")
    return [x[2] for x in named]


def encode_frames(frames, dst, fps=FPS_OUT, crf=14, preset="veryfast", expected=None, workdir=None):
    """PNG d'un plan -> MP4 H.264 yuv420p (conversion BT.601 par défaut, non marquée : le montage la convertit en
    BT.709), faststart, par le démultiplexeur image2 (-framerate). Contrôle strict : autant d'images dans le MP4 que de
    PNG, et `expected` s'il est donné (161 pour 81 images Wan interpolées x2). -> probe_video(dst)."""
    files = frame_files(frames)
    if not files:
        raise ValueError("aucune image à encoder")
    if expected is not None and len(files) != int(expected):
        raise RuntimeError(f"{len(files)} images PNG au lieu de {expected}")
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="seq_", dir=workdir or os.path.dirname(os.path.abspath(dst)))
    try:
        for i, p in enumerate(files):  # liens numérotés : ordre et nombre garantis, quel que soit le nom d'origine
            os.symlink(os.path.abspath(p), os.path.join(tmp, f"{i:06d}.png"))
        _run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(fps),
              "-start_number", "0", "-i", os.path.join(tmp, "%06d.png"), "-c:v", "libx264", "-preset", preset,
              "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    info = probe_video(dst)
    if info["frames"] != len(files):
        raise RuntimeError(f"{dst} : {info['frames']} images encodées au lieu de {len(files)}")
    return info


# ---------------------------------------------------------------- créneaux -> fenêtres des plans


def _media(item):
    if isinstance(item, str):
        return probe_video(item)
    m = dict(item)
    if not all(m.get(k) for k in ("frames", "width", "height")):
        m.update({k: v for k, v in probe_video(m["path"]).items() if not m.get(k)})
    return m


def windows(segs, media, fps=FPS_OUT):
    """Créneaux -> entrées du montage (copies des créneaux avec "path", "src0", "src1", "iw", "ih").
    media : {n° de plan: chemin du MP4 ou {"path", "frames", "width", "height"[, "fps"]}} (clés int ou str, ou
    liste indexée par n°) ; frames = nombre d'images MESURÉ par ffprobe. Fenêtre « debut » : images [0, besoin) ;
    « fin » : [n - besoin, n). Erreur si un créneau demande plus d'images que son plan ou si le plan n'est pas à
    `fps` images par seconde (jamais d'étirement ni de ralenti)."""
    cache, out = {}, []
    for sg in segs:
        n = sg["shot"]
        if n not in cache:
            item = media[n] if isinstance(media, (list, tuple)) else media.get(n, media.get(str(n)))
            if item is None:
                raise KeyError(f"plan {n} absent des médias")
            cache[n] = _media(item)
        m = cache[n]
        need = sg["f1"] - sg["f0"] + sg.get("xin", 0) + sg.get("xout", 0)
        if sg.get("need") is not None and sg["need"] != need:
            raise ValueError(f"créneau {sg.get('k')} : besoin {sg['need']} incohérent ({need} attendu)")
        if m.get("fps") and abs(float(m["fps"]) - fps) > 0.01:
            raise ValueError(f"plan {n} à {m['fps']} i/s au lieu de {fps} (interpoler d'abord)")
        if need > m["frames"]:
            raise ValueError(f"créneau {sg.get('k')} : {need} images > plan {n} de {m['frames']} images "
                             "(jamais d'étirement)")
        src0 = m["frames"] - need if sg.get("window") == "fin" else 0
        e = dict(sg)
        e.update({"path": m["path"], "src0": src0, "src1": src0 + need, "iw": m["width"], "ih": m["height"],
                  "need": need})
        out.append(e)
    return out


def hard_cut_windows(entries):
    """Sans xfade (filtre absent) : coupes franches au milieu de chaque fondu prévu ; le créneau sortant perd sa
    rallonge de fin, le créneau entrant sa rallonge de début. Le nombre total d'images ne change pas."""
    out = []
    for e in entries:
        x = dict(e)
        xin, xout = x.get("xin", 0), x.get("xout", 0)
        x["src0"], x["src1"] = x["src0"] + xin, x["src1"] - xout
        x["xin"] = x["xout"] = 0
        out.append(x)
    return out


# ---------------------------------------------------------------- graphe de filtres


def _variation(var):
    if isinstance(var, dict):
        return var
    if var in VARIATIONS:
        return VARIATIONS[var]
    raise ValueError(f"variation inconnue : {var!r}")


def crop_scale(var, iw, ih, W, H, in_matrix="bt601"):
    """Variation fixe (jamais animée), recadrage au rapport de sortie (832x480 -> 832:468:0:6 pour du 16:9 vrai),
    mise à l'échelle Lanczos et passage de la matrice BT.601 (plans encodés par encode_frames, non marqués) à BT.709
    (sortie marquée). var : nom (« original », « miroir », « recadrage », « miroir+recadrage ») ou dictionnaire
    {hflip, zoom, ax, ay}."""
    v = _variation(var)
    A = W / H
    z = v.get("zoom", 1.0)
    cw = min(iw, ih * A) * z
    ch = cw / A
    cw, ch = int(cw) // 2 * 2, int(ch) // 2 * 2
    cx = int((iw - cw) * v.get("ax", 0.5)) // 2 * 2
    cy = int((ih - ch) * v.get("ay", 0.5)) // 2 * 2
    f = []
    if v.get("hflip"):
        f.append("hflip")
    if (cw, ch) != (iw, ih):
        f.append(f"crop={cw}:{ch}:{cx}:{cy}")
    f.append(f"scale={W}:{H}:flags=lanczos:in_color_matrix={in_matrix}:out_color_matrix=bt709:in_range=tv:out_range=tv")
    return f


def groups_of(entries):
    """Groupes de créneaux reliés par des coupes franches ; un xfade relie deux groupes. Erreur si un fondu n'a
    qu'un côté (rallonge de fin sans rallonge de début égale)."""
    groups, cur = [], [0]
    for k in range(1, len(entries)):
        xin, xout = entries[k].get("xin", 0), entries[k - 1].get("xout", 0)
        if xin or xout:
            if xin != xout:
                raise ValueError(f"fondu incohérent entre les créneaux {k - 1} et {k} ({xout} / {xin} images)")
            groups.append(cur)
            cur = [k]
        else:
            cur.append(k)
    groups.append(cur)
    return groups


def style_filter(visual_style):
    """Post-traitement déterministe du style visuel (5.5) : noir et blanc exact, ou courbe vintage et grain."""
    return STYLE_POST.get(visual_style or "", "")


def post_chain(total_frames, fps, style_post="", sharpen=SHARPEN, fade_out_s=FADE_OUT_S, ass_path=None,
               fonts_dir=None, sharpen_filter="cas"):
    """Chaîne finale : style, accentuation de la luma (avant le karaoké : on n'accentue pas les lettres), fondu de
    sortie, ASS, yuv420p."""
    f = [style_post.strip(" ,")] if style_post and style_post.strip(" ,") else []
    if sharpen:
        f.append(f"cas=strength={sharpen}:planes=1" if sharpen_filter == "cas" else UNSHARP)
    if fade_out_s and total_frames:
        f.append(f"fade=t=out:st={total_frames / fps - fade_out_s:.6f}:d={fade_out_s:.6f}")
    if ass_path:
        opt = f"ass=filename={fesc(ass_path)}:shaping=complex"
        if fonts_dir:
            opt += f":fontsdir={fesc(fonts_dir)}"
        f.append(opt)
    f.append("format=yuv420p")
    return f


def build_graph(segs, fps, W, H, shot_dims=None, ass_path=None, fonts_dir=None, fade_out_s=FADE_OUT_S,
                total_frames=None, transition=XFADE, in_matrix="bt601", style_post="", sharpen=SHARPEN, post=True,
                sharpen_filter="cas"):
    """Graphe complet, une entrée -i par créneau. segs : entrées de windows() ({"path", "src0", "src1", "var",
    "xin", "xout"} ; "iw"/"ih" ou shot_dims {chemin: (l, h)}). transition None : coupes franches seulement.
    post False : sans chaîne finale (morceau intermédiaire). -> (inputs, graphe, étiquette de sortie, nombre
    d'images). Offset du fondu k : (L_acc - 2h) / fps, puis L_acc += L_groupe - 2h ; le total retombe exactement sur
    round(D x fps) (vérifié si total_frames est donné)."""
    if not transition:
        segs = hard_cut_windows(segs)
    inputs, chains = [], []
    for k, sg in enumerate(segs):
        inputs.append(sg["path"])
        iw, ih = shot_dims[sg["path"]] if shot_dims else (sg["iw"], sg["ih"])
        f = [f"trim=start_frame={sg['src0']}:end_frame={sg['src1']}", f"settb=1/{fps}", "setpts=N"]
        f += crop_scale(sg.get("var", "original"), iw, ih, W, H, in_matrix)
        f += ["setsar=1", f"format={WORK_PIX_FMT}"]
        chains.append(f"[{k}:v]{','.join(f)}[s{k}]")
    groups = groups_of(segs)
    glen = []
    for gi, g in enumerate(groups):  # concat même pour un seul créneau : base de temps commune pour xfade
        chains.append("".join(f"[s{k}]" for k in g) + f"concat=n={len(g)}:v=1:a=0[g{gi}]")
        glen.append(sum(segs[k]["src1"] - segs[k]["src0"] for k in g))
    acc, acc_len = "g0", glen[0]
    for gi in range(1, len(groups)):
        d = 2 * segs[groups[gi][0]]["xin"]
        chains.append(f"[{acc}][g{gi}]xfade=transition={transition}:duration={d / fps:.6f}:"
                      f"offset={(acc_len - d) / fps:.6f}[x{gi}]")
        acc, acc_len = f"x{gi}", acc_len + glen[gi] - d
    if total_frames is not None and acc_len != total_frames:
        raise ValueError(f"montage de {acc_len} images au lieu de {total_frames}")
    if post:
        tail = post_chain(total_frames or acc_len, fps, style_post, sharpen, fade_out_s, ass_path, fonts_dir,
                          sharpen_filter)
    else:
        tail = [f"format={WORK_PIX_FMT}"]
    chains.append(f"[{acc}]{','.join(tail)}[vout]")
    return inputs, ";\n".join(chains), "vout", acc_len


# ---------------------------------------------------------------- texte : polices, mesure, karaoké ASS


def display_text(s):
    """Texte tel qu'il est rendu : NFC, espaces fines -> insécable, apostrophe modificative -> ’, sans caractères
    invisibles ni marques de direction (le montage met les siennes)."""
    s = unicodedata.normalize("NFC", str(s or ""))
    s = _NARROW_SPACES.sub(" ", s)
    s = s.replace("ʼ", "’").replace("‐", "-").replace("‑", "-")
    s = _BIDI_CONTROLS.sub("", _ZERO_WIDTH.sub("", s))
    return re.sub(r"[ \t\r\n]+", " ", s).strip()


def ass_color(hexrgb, alpha=0):
    r, g, b = (int(hexrgb[i:i + 2], 16) for i in (1, 3, 5))
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def ass_bgr(hexrgb):
    """Couleur d'une balise \\1c : &HBBVVRR&."""
    r, g, b = (hexrgb[i:i + 2] for i in (1, 3, 5))
    return f"&H{b}{g}{r}&".upper()


def ass_escape(s):
    return s.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def font_files(fonts_dir=None):
    """{"Texte", "Titre", "Hebreu"} -> chemin du TTF."""
    d = fonts_dir or FONTS_DIR
    return {k: os.path.join(d, f) for k, f in FONT_FILES.items()}


_FONTS = {}


def _font(path):
    """(cmap, largeurs d'avance, unités par pixel de taille, hauteur de ligne en taille) d'une police, ou None sans
    fontTools. Échelle de libass (ass_face_set_size, comme VSFilter) : une police de taille fs est mise à l'échelle
    pour que usWinAscent + usWinDescent (table OS/2) fassent fs pixels, pas l'em : 1 unité = fs / (usWinAscent +
    usWinDescent) pixel (hhea ascent - descent sans table OS/2). Hauteur de ligne : hhea ascent - descent à la même
    échelle. Mesuré sur un rendu libass (ffmpeg 6.1, les trois polices, tailles 54 et 80) : 0,5 à 0,9 % de trop,
    contre 37 à 48 % avec unitsPerEm (test_largeur_comme_libass)."""
    if path not in _FONTS:
        try:
            from fontTools.ttLib import TTFont
            with TTFont(path, lazy=True) as f:
                hhea = f["hhea"]
                os2 = f["OS/2"] if "OS/2" in f else None
                hh = hhea.ascent - hhea.descent
                win = (os2.usWinAscent + os2.usWinDescent) if os2 is not None else 0
                div = win if win > 0 else (hh or f["head"].unitsPerEm)
                _FONTS[path] = (dict(f.getBestCmap()), dict(f["hmtx"].metrics), div, hh / div)
        except Exception as e:  # fontTools absent : mesure approchée
            log("police illisible :", path, repr(e)[:120])
            _FONTS[path] = None
    return _FONTS[path]


def text_width(text, fs, path):
    """Largeur d'un texte (px) rendu par libass à la taille fs : somme des avances (sans crénage), à l'échelle de
    libass (voir _font). Sans fontTools : 0,40 x fs par caractère (mesuré : 0,33 en latin, 0,38 en hébreu ; un peu
    plus large exprès, pour couper une ligne trop tôt plutôt que de la laisser déborder)."""
    f = _font(path)
    if f is None:
        return 0.40 * fs * len(text)
    cmap, hmtx, div, _ = f
    adv = 0
    for c in text:
        g = cmap.get(ord(c))
        adv += hmtx[g][0] if g in hmtx else div * 0.40
    return adv * fs / div


def _lines_needed(words, fs, path, avail):
    """Nombre de lignes à l'écran (retour à la ligne glouton sur les espaces, comme libass en WrapStyle 0)."""
    sp = text_width(" ", fs, path)
    n, cur = 1, 0.0
    for w in words:
        wd = text_width(w, fs, path)
        if cur and cur + sp + wd > avail:
            n, cur = n + 1, wd
        else:
            cur = cur + sp + wd if cur else wd
    return n


def _split_balanced(widths, m):
    """Coupe une suite de mots (largeurs) en m morceaux au plus, de largeurs voisines : coupe avant le mot dont le
    milieu dépasse j/m de la largeur totale. -> [[indices]]."""
    total, cuts, acc = sum(widths), [], 0.0
    for i, wd in enumerate(widths):
        if len(cuts) < m - 1 and i > (cuts[-1] if cuts else 0) and acc + wd / 2 >= total * (len(cuts) + 1) / m:
            cuts.append(i)
        acc += wd
    bounds = [0] + cuts + [len(widths)]
    return [list(range(a, b)) for a, b in zip(bounds, bounds[1:]) if b > a]


def renderable(text, cmap):
    """Texte que la police (cmap) sait afficher : un caractère absent est remplacé par sa forme NFKC si elle est
    couverte (ligatures ﬁ ﬂ, lettres pleine chasse, exposants...), sinon retiré s'il n'est pas une lettre (emoji,
    sélecteur de variante, symbole, ponctuation rare, signe de cantillation) ; une lettre absente reste (glyph_coverage
    la signale et le karaoké est coupé). Espaces doublés par un retrait fusionnés. cmap None (fontTools absent) :
    texte inchangé."""
    if cmap is None or not text:
        return text
    out = []
    for c in text:
        if c.isspace() or c in BIDI_MARKS or ord(c) in cmap:
            out.append(c)
            continue
        k = unicodedata.normalize("NFKC", c)
        if k != c and k and all(x.isspace() or ord(x) in cmap for x in k):
            out.append(k)
        elif unicodedata.category(c).startswith("L"):
            out.append(c)
    return re.sub(r"\s+(?=\s)", "", "".join(out)).strip()


def _cmap(path):
    f = _font(path)
    return f[0] if f else None


def glyph_coverage(lines, font_paths=None, translation=None):
    """Lettres des paroles absentes des polices (libass retomberait sur une police du système, ou un carré vide) :
    style Hebreu pour une ligne qui contient de l'hébreu, Texte sinon ; traduction en Texte. Le reste (emoji, symbole,
    ligature) est remplacé ou retiré du texte affiché par renderable, comme dans build_ass. Une liste non vide coupe le
    karaoké. fontTools absent : liste vide (contrôle impossible, journalisé)."""
    paths = font_paths or font_files()
    cmaps = {}
    for key in ("Texte", "Hebreu"):
        cmaps[key] = _cmap(paths[key])
        if cmaps[key] is None:
            return []
    missing = set()
    texts = [(" ".join(display_text(w["w"]) for w in ln.get("words", [])), None) for ln in lines]
    texts += [(display_text(t), "Texte") for t in (translation or {}).values()]
    for text, key in texts:
        key = key or ("Hebreu" if HEBREW.search(text) else "Texte")
        text = renderable(text, cmaps[key])
        missing |= {c for c in text if not c.isspace() and c not in BIDI_MARKS and ord(c) not in cmaps[key]}
    return sorted(missing)


def _verses(lyrics):
    """Vers du contrat lyricVerses [(n, texte)] : lyricsync.verses, sinon la même règle simplifiée."""
    try:
        from .lyricsync import verses
        return verses(lyrics or "")
    except Exception:  # pragma: no cover - module d'un autre chantier absent ou renommé
        out = []
        for line in re.sub(r"\r\n?", "\n", lyrics or "").split("\n"):
            t = line.strip()
            if t and not re.match(r"^\s*\[[^\]]+\]\s*$", line):
                out.append((len(out), t))
        return out


def translation_map(lyrics, translation):
    """Traduction vers par vers {n: texte} (écrite « avec les mêmes balises ») ; vide si le nombre de vers diffère."""
    a, b = _verses(lyrics), _verses(translation)
    if not a or len(a) != len(b):
        return {}
    return {n: t for (n, _), (_, t) in zip(a, b)}


def ass_header(W, H, styles):
    return ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
            "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "", "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding", *styles, "",
            "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]


def ass_time(t):
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def build_ass(lines, W, H, path, lead=0.6, tail=0.5, sweep=True, language="fr", translation=None, max_rows=2,
              fonts_dir=None):
    r"""Karaoké ASS (libass) à la définition de sortie W x H.
    lines : [{"n", "sweep", "words": [{"w", "s", "e"}]}] (timeline.karaoke_lines ; temps absolus en s).
    - Taille : 16:9 = 7,5 % de la hauteur, marge basse 6 % ; 9:16 = 8,5 % de la largeur, marge basse 20 % (au-dessus
      de la barre de réponse des statuts). Contour 9 %, ombre 4,5 % de la taille. Chanté abricot, à chanter crème,
      contour prune.
    - Un événement par vers : apparition `lead` s avant le premier mot, disparition `tail` s après le dernier, sans
      chevauchement, \fad(120,150) ; balises depuis les temps absolus arrondis au centième : {\k avance}{\kf durée}mot.
    - Vers sans balayage (sweep False) : texte entier en crème, sans \k. Ligne avec de l'hébreu ou de l'arabe : \k
      (libass remplirait un \kf de gauche à droite), style Hebreu (Encoding -1) précédé de U+200F si la chanson est
      en hébreu (language == "he"), de U+200E sinon.
    - Vers de plus de `max_rows` lignes à l'écran : coupé en événements successifs de largeurs voisines.
    - translation {n: texte} : seconde ligne (style Traduction, 60 % de la taille, crème) au-dessus du vers.
    -> {"events", "verses", "parts", "translations", "fontsize", "margin_v"}."""
    paths = font_files(fonts_dir)
    vertical = H > W
    fs = round((W * 0.085) if vertical else (H * 0.075))
    mv = round(H * (0.20 if vertical else 0.06))
    ml = round(W * 0.06)
    fs_tr = round(fs * 0.6)
    sung, unsung, edge, shadow = ass_color(APRICOT), ass_color(CREAM), ass_color(PLUM), ass_color(PLUM, 0x60)

    def style(name, font, size, enc, primary=sung, margin_v=mv):
        o, s = max(1, round(size * 0.09)), max(1, round(size * 0.045))
        return (f"Style: {name},{font},{size},{primary},{unsung},{edge},{shadow},0,0,0,0,100,100,0,0,1,{o},{s},"
                f"2,{ml},{ml},{margin_v},{enc}")

    styles = [style("Texte", FAMILIES["Texte"], fs, 1), style("Hebreu", FAMILIES["Hebreu"], fs, -1),
              style("Traduction", FAMILIES["Texte"], fs_tr, 1, primary=unsung)]
    avail = W - 2 * ml
    # vers -> morceaux (mots non vides, dans l'ordre du temps)
    parts = []
    cmaps = {k: _cmap(paths[k]) for k in ("Texte", "Hebreu")}
    for ln in sorted((x for x in lines if x.get("words")), key=lambda x: min(w["s"] for w in x["words"])):
        ws = [dict(w, w=display_text(w["w"])) for w in ln["words"]]
        key = "Hebreu" if HEBREW.search(" ".join(w["w"] for w in ws)) else "Texte"
        ws = [dict(w, w=renderable(w["w"], cmaps[key])) for w in ws]   # emoji, symboles : retirés (glyph_coverage)
        ws = [w for w in ws if w["w"]]
        if not ws:
            continue
        words = [w["w"] for w in ws]
        widths = [text_width(x, fs, paths[key]) for x in words]
        m, split = 1, [list(range(len(ws)))]
        while m < len(ws) and any(_lines_needed([words[i] for i in p], fs, paths[key], avail) > max_rows
                                  for p in split):
            m += 1
            split = _split_balanced(widths, m)
        for j, idx in enumerate(split):
            pw = [ws[i] for i in idx]
            parts.append({"n": ln.get("n"), "j": j, "last": j == len(split) - 1, "words": pw,
                          "sweep": bool(ln.get("sweep", True)) and sweep, "style": key,
                          "rows": _lines_needed([w["w"] for w in pw], fs, paths[key], avail)})
    events, spans = [], {}
    for i, p in enumerate(parts):
        ws = p["words"]
        prev_end = events[-1][1] if events else 0.0
        nxt = parts[i + 1]["words"][0]["s"] if i + 1 < len(parts) else None
        st = max(prev_end + 0.02, ws[0]["s"] - (lead if p["j"] == 0 else 0.0), 0.0)
        en = ws[-1]["e"] + (tail if p["last"] else 0.0)
        if nxt is not None:
            en = min(en, nxt - 0.05)
        en = max(en, ws[-1]["e"], st + 0.1)
        text = " ".join(w["w"] for w in ws)
        rtl = bool(HEBREW.search(text) or ARABIC.search(text))
        mark = (RLM if language == "he" else LRM) if p["style"] == "Hebreu" else ""
        if not p["sweep"]:
            body = f"{{\\fad(120,150)\\1c{ass_bgr(CREAM)}}}" + ass_escape(text)
        else:
            kf = "k" if rtl else "kf"
            out, cur = ["{\\fad(120,150)}"], round(st * 100)
            for j, w in enumerate(ws):
                s, e = round(w["s"] * 100), round(w["e"] * 100)
                if s > cur:
                    out.append(f"{{\\k{s - cur}}}")
                out.append(f"{{\\{kf}{max(1, e - max(s, cur))}}}{ass_escape(w['w'])}")
                cur = max(e, s + 1, cur + 1)
                if j + 1 < len(ws):
                    out.append(" ")
            body = "".join(out)
        events.append((st, en, p["style"], mark + body))
        if p["n"] is not None:
            sp = spans.setdefault(p["n"], [st, en, 0])
            sp[0], sp[1], sp[2] = min(sp[0], st), max(sp[1], en), max(sp[2], p["rows"])
    body = [f"Dialogue: 0,{ass_time(st)},{ass_time(en)},{sty},,0,0,0,,{txt}" for st, en, sty, txt in events]
    n_tr = 0
    line_h = (_font(paths["Texte"]) or (None, None, None, 0.92))[3] * fs
    for n, (st, en, rows) in sorted(spans.items(), key=lambda x: x[1][0]):
        t = renderable(display_text((translation or {}).get(n, (translation or {}).get(str(n), ""))), cmaps["Texte"])
        if not t:
            continue
        margin = round(mv + rows * line_h + fs * 0.15)
        body.append(f"Dialogue: 1,{ass_time(st)},{ass_time(en)},Traduction,,0,0,{margin},,"
                    f"{{\\fad(120,150)}}{ass_escape(t)}")
        n_tr += 1
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(ass_header(W, H, styles) + body) + "\n")
    return {"events": len(events), "verses": sum(p["j"] == 0 for p in parts), "parts": len(parts),
            "translations": n_tr, "fontsize": fs, "margin_v": mv}


# ---------------------------------------------------------------- encodage


def video_bitrate_cap(duration_s, W, H, budget_mb=BUDGET_MB, audio_kbps=AUDIO_KBPS):
    """Plafond de débit vidéo (kb/s) : min(3500 en 720p sinon 1800, budget x 8000 / D x 0,97 - audio)
    (3 min en 720p -> 2 394 ; import de 8 min -> 778)."""
    by_size = budget_mb * 8000 / max(duration_s, 1.0) * 0.97 - audio_kbps
    by_res = 3500 if max(W, H) >= 1280 else 1800
    return int(max(500, min(by_res, by_size)))


def output_size(fmt, duration_s, budget_mb=BUDGET_MB, audio_kbps=AUDIO_KBPS):
    """(W, H) de sortie : 1280x720 ou 720x1280 ; définition native des plans (832x480, 480x832) quand le plafond de
    débit en 720p tomberait sous 1 500 kb/s (import long)."""
    W, H = OUT_SIZES[fmt]
    if budget_mb * 8000 / max(duration_s, 1.0) * 0.97 - audio_kbps < NATIVE_BELOW_KBPS:
        return WAN_SIZES[fmt]
    return W, H


def audio_plan(song, lossless=None, force_aac=False):
    """Audio du clip : le fichier d'origine `song` copié s'il est en AAC-LC (au plus 2 canaux) ; sinon AAC 192 kb/s
    stéréo, encodé une seule fois depuis `lossless` (WAV ou FLAC sans perte) s'il est donné. Aucun filtre audio.
    -> {"path", "args", "kbps", "copy"}."""
    a = probe_audio(song)
    if a is None:
        raise ValueError(f"pas d'audio dans {song}")
    if not force_aac and a["codec"] == "aac" and a["profile"] == "LC" and 0 < a["channels"] <= 2:
        return {"path": song, "args": ["-c:a", "copy"], "kbps": a["kbps"] or AUDIO_KBPS, "copy": True}
    return {"path": lossless or song, "args": ["-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k", "-ac", "2"],
            "kbps": AUDIO_KBPS, "copy": False}


def audio_args(song):
    """Arguments audio pour `song` (signature du prototype) : copie si AAC-LC, sinon AAC 192 k."""
    return audio_plan(song)["args"]


def encode(inputs, graph, vlabel, song, dst, fps, W, H, duration_s, title=None, preset="slow", crf=20,
           threads_per_input=2, audio=None, budget_mb=BUDGET_MB, cap_factor=1.0):
    """Commande finale (5.4) : H.264 High yuv420p, CRF plafonné (-maxrate/-bufsize), GOP de 2 s, BT.709 marqué,
    horodatages du graphe gardés (-fps_mode passthrough), audio selon audio_plan, métadonnées d'entrée retirées,
    titre, faststart. Pas de -shortest : la vidéo a exactement la durée de la chanson."""
    audio = audio or audio_plan(song)
    vmax = int(video_bitrate_cap(duration_s, W, H, budget_mb, audio["kbps"]) * cap_factor)
    args = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y"]
    for p in inputs:
        args += ["-threads", str(threads_per_input), "-i", p]
    args += ["-i", audio["path"], "-filter_complex", graph, "-map", f"[{vlabel}]", "-map", f"{len(inputs)}:a:0",
             "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-maxrate", f"{vmax}k", "-bufsize", f"{2 * vmax}k",
             "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", str(2 * fps), "-fps_mode", "passthrough",
             "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
             *audio["args"], "-map_metadata", "-1", "-map_chapters", "-1",
             "-metadata", f"title={title or ''}", "-movflags", "+faststart", dst]
    t0 = time.time()
    _run(args)
    return {"path": dst, "maxrate_kbps": vmax, "size_bytes": os.path.getsize(dst), "audio": "copy" if audio["copy"]
            else "aac", "encode_s": round(time.time() - t0, 1)}


def remux(src, song, dst, title=None, lossless=None):
    """Réparation sans réencoder l'image (contrôles finaux en échec sur l'audio ou le faststart seulement) : vidéo
    copiée (-c:v copy), audio refait en AAC depuis la chanson (sans perte si `lossless`), faststart. -> dst."""
    audio = audio_plan(song, lossless, force_aac=True)
    tmp = dst + ".part.mp4"
    _run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y", "-i", src, "-i", audio["path"],
          "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *audio["args"], "-map_metadata", "-1", "-map_chapters",
          "-1", "-metadata", f"title={title or ''}", "-movflags", "+faststart", tmp])
    os.replace(tmp, dst)
    return dst


def plan_chunks(entries, max_inputs=MAX_INPUTS):
    """Morceaux de créneaux consécutifs (au plus max_inputs), coupés seulement sur une coupe franche (jamais au
    milieu d'un fondu). -> [[indices]]."""
    n = len(entries)
    hard = [k in (0, n) or not (entries[k].get("xin") or entries[k - 1].get("xout")) for k in range(n + 1)]
    out, start = [], 0
    while start < n:
        end = min(n, start + max(1, max_inputs))
        if end < n:
            back = next((e for e in range(end, start, -1) if hard[e]), None)
            end = back if back else next((e for e in range(end, n) if hard[e]), n)
        out.append(list(range(start, end)))
        start = end
    return out


def encode_chunks(entries, fps, W, H, workdir, max_inputs=MAX_INPUTS, transition=XFADE, in_matrix="bt601",
                  threads_per_input=2):
    """Morceaux intermédiaires sans perte (H.264 qp 0 en yuv444p, déjà à la définition de sortie, sans chaîne finale).
    -> [{"path", "frames", "encode_s"}]."""
    if not transition:
        entries, transition = hard_cut_windows(entries), XFADE
    out = []
    for i, idx in enumerate(plan_chunks(entries, max_inputs)):
        part = [entries[k] for k in idx]
        inputs, graph, lab, n = build_graph(part, fps, W, H, None, transition=transition, in_matrix=in_matrix,
                                            post=False)
        dst = os.path.join(workdir, f"morceau_{i:03d}.mp4")
        args = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y"]
        for p in inputs:
            args += ["-threads", str(threads_per_input), "-i", p]
        args += ["-filter_complex", graph, "-map", f"[{lab}]", "-an", "-c:v", "libx264", "-qp", "0", "-preset",
                 "ultrafast", "-pix_fmt", WORK_PIX_FMT, "-fps_mode", "passthrough", dst]
        t0 = time.time()
        _run(args)
        got = probe_video(dst)["frames"]
        if got != n:
            raise RuntimeError(f"morceau {i} : {got} images au lieu de {n}")
        out.append({"path": dst, "frames": n, "encode_s": round(time.time() - t0, 1)})
    return out


def chunk_graph(n_chunks, fps, tail):
    """Graphe de la passe finale sur les morceaux : concat puis chaîne finale."""
    chains = [f"[{i}:v]settb=1/{fps},setpts=N[c{i}]" for i in range(n_chunks)]
    chains.append("".join(f"[c{i}]" for i in range(n_chunks)) + f"concat=n={n_chunks}:v=1:a=0[acc]")
    chains.append(f"[acc]{','.join(tail)}[vout]")
    return ";\n".join(chains)


def _degrade(probe, ass_path, style_post, sharpen, transition):
    """Ajuste les options aux filtres présents (sonde ffmpeg de clip.py : {"missing": [...], "libass": bool})."""
    notes = []
    if not probe:
        return ass_path, style_post, "cas", transition, notes
    missing = set(probe.get("missing") or [])
    if ass_path and (probe.get("libass") is False or "ass" in missing):
        ass_path = None
        notes.append("sans libass : pas de karaoké")
    if style_post and any(f.split("=")[0] in missing for f in style_post.split(",")):
        style_post = ""
        notes.append("filtre de style absent : style retiré")
    sharpen_filter = "cas"
    if sharpen and "cas" in missing:
        sharpen_filter = "unsharp"
        notes.append("cas absent : unsharp")
    if transition and "xfade" in missing:
        transition = None
        notes.append("xfade absent : coupes franches")
    return ass_path, style_post, sharpen_filter, transition, notes


def make_videos(entries, song, out_dir, W, H, fps=FPS_OUT, ass_path=None, title=None, lossless=None,
                style_post="", sharpen=SHARPEN, fade_out_s=FADE_OUT_S, transition=XFADE, preset="slow", crf=20,
                budget_mb=BUDGET_MB, cap_factor=1.0, force_aac=False, max_inputs=MAX_INPUTS, staged=None,
                probe=None, fonts_dir=None, workdir=None, names=("clip.mp4", "clip_sans_paroles.mp4"),
                in_matrix="bt601", threads_per_input=2, plain=True):
    """Montage complet. entries : sortie de windows() ; song : fichier audio d'origine (copié s'il est en AAC-LC) ;
    lossless : WAV ou FLAC pour l'encodage AAC ; ass_path : karaoké (None = une seule version).
    Avec karaoké : out_dir/names[0] avec paroles et out_dir/names[1] sans paroles (mêmes plans, même graphe sans
    ASS) ; plain False : la seule version principale (temps court, ou réencodage de la seule version en échec). staged (None = automatique : plus de max_inputs créneaux) : morceaux intermédiaires sans perte faits une
    seule fois, puis une passe finale par version.
    -> {"video", "video_plain", "frames", "size_bytes", "size_plain_bytes", "maxrate_kbps", "audio", "staged",
        "chunks", "notes", "timings"}."""
    total = sum(e["f1"] - e["f0"] for e in entries)
    fonts_dir = fonts_dir or FONTS_DIR
    ass_path, style_post, sharpen_filter, transition, notes = _degrade(probe, ass_path, style_post, sharpen,
                                                                       transition)
    if ass_path and not os.path.isdir(fonts_dir):
        raise FileNotFoundError(f"polices introuvables : {fonts_dir}")
    os.makedirs(out_dir, exist_ok=True)
    audio = audio_plan(song, lossless, force_aac)
    duration = total / fps
    staged = len(entries) > max_inputs if staged is None else staged
    versions = [(names[0], ass_path)] + ([(names[1], None)] if ass_path and plain else [])
    res = {"frames": total, "audio": "copy" if audio["copy"] else "aac", "staged": bool(staged), "chunks": 0,
           "notes": notes, "timings": {}, "video_plain": None, "size_plain_bytes": None}
    tmp = None
    try:
        if staged:
            tmp = tempfile.mkdtemp(prefix="montage_", dir=workdir or out_dir)
            t0 = time.time()
            chunks = encode_chunks(entries, fps, W, H, tmp, max_inputs, transition, in_matrix, threads_per_input)
            res["timings"]["morceaux"] = round(time.time() - t0, 1)
            res["chunks"] = len(chunks)
            if sum(c["frames"] for c in chunks) != total:
                raise RuntimeError("morceaux : nombre d'images incorrect")
        for i, (name, ass) in enumerate(versions):
            dst = os.path.join(out_dir, name)
            tail = post_chain(total, fps, style_post, sharpen, fade_out_s, ass, fonts_dir if ass else None,
                              sharpen_filter)
            if staged:
                inputs, graph = [c["path"] for c in chunks], chunk_graph(len(chunks), fps, tail)
            else:
                inputs, graph, _, _ = build_graph(entries, fps, W, H, None, ass, fonts_dir if ass else None,
                                                  fade_out_s, total, transition, in_matrix, style_post, sharpen,
                                                  sharpen_filter=sharpen_filter)
            enc = encode(inputs, graph, "vout", song, dst, fps, W, H, duration, title, preset, crf,
                         threads_per_input, audio, budget_mb, cap_factor)
            key = "video" if i == 0 else "video_plain"
            res[key] = dst
            res["size_bytes" if i == 0 else "size_plain_bytes"] = enc["size_bytes"]
            res["maxrate_kbps"] = enc["maxrate_kbps"]
            res["timings"]["avec_paroles" if ass else ("sans_paroles" if i else "clip")] = enc["encode_s"]
            log(f"montage {name} : {enc['size_bytes'] / 1e6:.1f} Mo en {enc['encode_s']} s")
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    return res


# ---------------------------------------------------------------- affiche (5.6)


def _title_style(title, language, paths):
    """Style du titre : Hebreu (Encoding -1, marque de direction) s'il contient de l'hébreu, ou si Vocalia Titre n'a
    pas tous ses caractères mais Vocalia Hebreu oui (latin étendu) ; Titre sinon."""
    if HEBREW.search(title):
        return "Hebreu", RLM if language == "he" else LRM
    t, h = _font(paths["Titre"]), _font(paths["Hebreu"])
    chars = {ord(c) for c in title if not c.isspace()}
    if t and h and not chars <= set(t[0]) and chars <= set(h[0]):
        return "Hebreu", LRM
    return "Titre", ""


def poster_title(title, limit=90):
    """Titre de l'affiche : au plus `limit` caractères, coupé à la dernière espace (ou, sans espace, avant une lettre
    de base : jamais entre une lettre et ses signes combinants, niqqud compris) et terminé par « … »."""
    title = display_text(title)
    if len(title) <= limit:
        return title
    cut = title[:limit]
    sp = cut.rfind(" ")
    if sp >= limit // 3:
        cut = cut[:sp]
    else:
        i = limit
        while i > 0 and unicodedata.combining(title[i]):
            i -= 1
        cut = title[:i]
    return cut.rstrip(" ,;:.-–—'’") + "…"


def build_poster(key_png, title, W, H, fonts_dir, dst, workdir, language="fr", with_title=True):
    """Affiche JPEG (q 3, ~125 Ko en 1280x720) : image clé recadrée au format (Lanczos), bande prune floue en bas
    (dessin vectoriel ASS), titre en Vocalia Titre (Vocalia Hebreu en Encoding -1 pour un titre en hébreu),
    signature VOCALIA en abricot. with_title False (libass absent) : image clé seule."""
    fonts_dir = fonts_dir or FONTS_DIR
    vf = f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1"
    title = poster_title(title)
    if with_title:
        fs = round(min(W, H) * (0.10 if H > W else 0.085))
        paths = font_files(fonts_dir)
        key, mark = _title_style(title, language, paths)
        title = renderable(title, _cmap(paths[key]))   # emoji, symboles absents de la police : retirés
        ass = os.path.join(workdir, "affiche.ass")
        grad_h = round(H * 0.42)
        cream, plum, plum80 = ass_color(CREAM), ass_color(PLUM), ass_color(PLUM, 0x80)
        common = f"0,0,0,0,100,100,0,0,1,{max(1, fs // 24)},0,2,{round(W * .07)},{round(W * .07)},{round(H * .09)}"
        styles = [f"Style: Titre,{FAMILIES['Titre']},{fs},{cream},{cream},{plum},{plum80},{common},1",
                  f"Style: Hebreu,{FAMILIES['Hebreu']},{fs},{cream},{cream},{plum},{plum80},{common},-1",
                  f"Style: Marque,{FAMILIES['Texte']},{round(fs * .38)},{ass_color(APRICOT)},{ass_color(APRICOT)},"
                  f"{plum},{plum80},0,0,0,0,100,100,2,0,1,{max(1, fs // 30)},0,2,0,0,{round(H * .045)},1",
                  f"Style: Fond,{FAMILIES['Texte']},10,{ass_color(PLUM, 0x20)},{plum},{plum},{plum},"
                  "0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1"]
        head = [x for x in ass_header(W, H, styles) if not x.startswith("YCbCr")]
        events = [
            f"Dialogue: 0,0:00:00.00,0:00:10.00,Fond,,0,0,0,,{{\\pos(0,{H - grad_h})\\blur{round(H * .05)}"
            f"\\1a&H38&\\p1}}m 0 {round(grad_h * .35)} l {W} {round(grad_h * .35)} {W} {grad_h + 40} 0 {grad_h + 40}"
            "{\\p0}",
            f"Dialogue: 1,0:00:00.00,0:00:10.00,{key},,0,0,0,,{mark}{ass_escape(title)}" if title else "",
            "Dialogue: 1,0:00:00.00,0:00:10.00,Marque,,0,0,0,,VOCALIA",
        ]
        with open(ass, "w", encoding="utf-8") as f:
            f.write("\n".join(head + [e for e in events if e]) + "\n")
        vf += f",ass=filename={fesc(ass)}:fontsdir={fesc(fonts_dir)}:shaping=complex"
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    _run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", key_png, "-vf", vf,
          "-frames:v", "1", "-q:v", "3", "-update", "1", dst])
    return dst
