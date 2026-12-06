r"""Contrôles automatiques du clip (étapes E7 et E9) et planches de vignettes : ffmpeg et numpy, aucun modèle.

- check_shot (E7, 2.8) : chaque plan encodé, avec les seuils finaux (seul moment où l'on peut encore le refaire) :
  nombre d'images EXACTEMENT égal à l'attendu ; images noires <= 0,3 s ; images figées <= 1,0 s et mouvement (YDIF
  moyen >= 0,4) mesurés sur les images d'origine (indices pairs : les images RIFE ne comptent pas) ; coupe dans le
  plan (scdet >= 15 hors des bords) ; transformation progressive (SSIM de la luminance entre la première et la
  dernière image d'origine < 0,15, hors orbite et panoramique) ; image uniforme. problems = plan rejeté ; suspect =
  plan à refaire avec une nouvelle graine (cut_inside : interpoler avec FILM ou minterpolate, ou refaire).
- check_keyframe (2.5, 2.6) : image clé ou fiche non noire ni unie (moyenne de luminance 0,06 à 0,94, écart-type
  > 0,04).
- check_final (E9, 2.10, port de qa_final.check) : bloquants (issues) = durées D ± 0,2 s, nombre d'images
  round(D x 32), cadence, h264 yuv420p à la bonne taille, faststart, taille <= 64 Mo, départs audio/vidéo, décalage
  audio par intercorrélation avec la chanson (<= une demi-image) ; avertissements (warnings) = coupes hors de l'image
  prévue (pic scdet à ± 2 images, >= 3, pour 90 % des coupes), coupes parasites (>= 15), noir hors fondu final,
  images figées. Après ~3 h de GPU, le contenu ne fait plus échouer le clip.
- summarize : bloc qa de result.json ({verdict: {pass, issues, warnings}, signal: {duration_s}, final, shots}).
- contact_sheet / segments_sheet / image_sheet : planches PNG pour Jonathan (planche.png, planche_cles.png, planche
  des plans) ; elles restent dans la sortie Kaggle privée."""
import json
import math
import os
import re
import struct
import subprocess

import numpy as np

from .common import log
from .montage import FONTS_DIR, FPS_OUT, _run, fesc, probe_video

SHOT_LIMITS = {"black_s": 0.3, "frozen_s": 1.0, "motion": 0.4, "cut_score": 15.0, "edge_frames": 4, "ssim": 0.15,
               "luma_mean": (0.06, 0.94), "luma_std": 0.04}
FREE_CAMERA = ("orbit", "pan")   # mouvements de caméra qui changent légitimement toute l'image
SHEET_BG = "0x2B1838"            # prune de la charte

# ---------------------------------------------------------------- lecture des journaux ffmpeg

_META_HDR = re.compile(r"\[Parsed_metadata_\d+ @ [^\]]+\] frame:(\d+)\s+pts:\S+\s+pts_time:(\S+)")
_META_KV = re.compile(r"\[Parsed_metadata_\d+ @ [^\]]+\] (lavfi\.[\w.]+)=(\S+)")
_BLACK = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")
_FREEZE = re.compile(r"lavfi\.freezedetect\.freeze_(start|duration|end):\s*([\d.]+)")


def _ffmpeg_log(path, vf):
    """Décode `path` à travers `vf` (sans sortie) et renvoie le journal (stderr)."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", path, "-an", "-vf", vf, "-f", "null",
                        "-"], text=True, capture_output=True, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg (contrôles) a échoué : {r.stderr[-1500:]}")
    return r.stderr


def parse_metadata(log_text):
    """Lignes de metadata=mode=print -> [{"frame", "t", clé: valeur}] dans l'ordre."""
    frames, cur = [], None
    for line in log_text.splitlines():
        m = _META_HDR.search(line)
        if m:
            cur = {"frame": int(m.group(1)), "t": float(m.group(2))}
            frames.append(cur)
            continue
        m = _META_KV.search(line)
        if m and cur is not None:
            try:
                cur[m.group(1)] = float(m.group(2))
            except ValueError:
                cur[m.group(1)] = m.group(2)
    return frames


def parse_events(log_text, end_time):
    """Passages noirs [(début, fin)] et figés [(début, durée)] des journaux de blackdetect et freezedetect. Un figé
    qui dure jusqu'à la fin n'a pas de durée dans le journal : elle va jusqu'à end_time."""
    blacks = [(float(a), float(b)) for a, b in _BLACK.findall(log_text)]
    freezes, start = [], None
    for kind, val in _FREEZE.findall(log_text):
        if kind == "start":
            start = float(val)
        elif kind == "duration" and start is not None:
            freezes.append((start, float(val)))
            start = None
    if start is not None:
        freezes.append((start, max(0.0, end_time - start)))
    return blacks, freezes


def gray_frames(path, indices, width=208):
    """Images `indices` de la vidéo, en niveaux de gris [0, 1], réduites à `width` de large (moyenne par zones).
    -> tableau (len(indices), h, w)."""
    idx = sorted(set(int(i) for i in indices))
    info = probe_video(path, count=False)
    w = max(16, min(width, info["width"])) // 2 * 2
    h = max(2, round(info["height"] * w / info["width"] / 2) * 2)
    sel = "+".join(f"eq(n\\,{i})" for i in idx)
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-vf",
                        f"select='{sel}',scale={w}:{h}:flags=area,format=gray", "-fps_mode", "passthrough",
                        "-f", "rawvideo", "-"], capture_output=True, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg (images) a échoué : {p.stderr.decode(errors='replace')[-800:]}")
    a = np.frombuffer(p.stdout, dtype=np.uint8)
    n = a.size // (w * h)
    return a[: n * w * h].reshape(n, h, w).astype(np.float32) / 255.0


def gray_image(path, width=256):
    """Image fixe (PNG, JPEG) en niveaux de gris [0, 1]."""
    return gray_frames(path, [0], width)[0]


def _box(x, r):
    """Moyenne locale sur une fenêtre (2r+1)^2 (sommes cumulées), bords compris."""
    p = np.pad(x, r, mode="edge").astype(np.float64)
    c = p.cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    k = 2 * r + 1
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def ssim(a, b, r=3):
    """SSIM de deux images de luminance [0, 1] de même taille (fenêtre carrée 7x7)."""
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    ma, mb = _box(a, r), _box(b, r)
    va, vb = _box(a * a, r) - ma * ma, _box(b * b, r) - mb * mb
    cov = _box(a * b, r) - ma * mb
    s = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
    return float(np.mean(s))


def luma_stats(img):
    return {"mean": round(float(np.mean(img)), 4), "std": round(float(np.std(img)), 4)}


def _uniform(st, lim):
    lo, hi = lim["luma_mean"]
    return not (lo <= st["mean"] <= hi) or st["std"] <= lim["luma_std"]


# ---------------------------------------------------------------- E7 : contrôle d'un plan


def check_shot(path, expected_frames, fps=FPS_OUT, camera=None, limits=None, interp=2):
    """Contrôles de contenu d'un plan encodé (2.8). expected_frames = (frames_src - 1) x 2 + 1 ; camera = mouvement
    prévu du storyboard (orbit, pan_left, push_in...). Les mesures de mouvement, de figé, de noir et de coupe portent
    sur les images d'origine (une sur `interp`).
    -> {"pass", "problems", "suspect", "cut_inside", "frames", "expected", "width", "height", "fps", "duration_s",
        "black_s", "frozen_s", "motion_ydif", "cuts", "ssim_first_last", "luma"}."""
    lim = dict(SHOT_LIMITS, **(limits or {}))
    info = probe_video(path)
    problems, suspect = [], []
    if info["frames"] != int(expected_frames):
        problems.append(f"{info['frames']} images au lieu de {expected_frames}")
    if abs(info["fps"] - fps) > 0.01:
        problems.append(f"cadence {info['fps']} au lieu de {fps}")
    keep = f"select='not(mod(n\\,{interp}))'," if interp > 1 else ""
    vf = (f"{keep}scdet=threshold=10,blackdetect=d=0.2:pix_th=0.08,freezedetect=n=-55dB:d=0.75,signalstats,"
          "metadata=mode=print")
    text = _ffmpeg_log(path, vf)
    frames = parse_metadata(text)
    end = (frames[-1]["t"] + interp / fps) if frames else info["duration_s"]
    blacks, freezes = parse_events(text, end)
    black_s = round(sum(e - s for s, e in blacks), 3)
    frozen_s = round(sum(d for _, d in freezes), 3)
    ydif = [f.get("lavfi.signalstats.YDIF", 0.0) for f in frames[1:]]
    motion = round(float(np.mean(ydif)), 3) if ydif else 0.0
    n_orig = len(frames)
    cuts = [round(f["t"], 3) for i, f in enumerate(frames)
            if lim["edge_frames"] <= i < n_orig - lim["edge_frames"] and f.get("lavfi.scd.score", 0.0) >= lim["cut_score"]]
    if black_s > lim["black_s"]:
        problems.append(f"{black_s:.2f} s d'images noires")
    if frozen_s > lim["frozen_s"]:
        problems.append(f"image figée {frozen_s:.2f} s")
    if motion < lim["motion"]:
        problems.append(f"presque aucun mouvement (YDIF moyen {motion})")
    last = (info["frames"] - 1) // interp * interp
    sim, lum = None, None
    if info["frames"] > 0:
        g = gray_frames(path, [0, last // 2 // interp * interp, last])
        if len(g) >= 2:
            sim = round(ssim(g[0], g[-1]), 4)
            stats = [luma_stats(x) for x in g]
            lum = stats[len(stats) // 2]
            if sum(_uniform(s, lim) for s in stats) >= 2:
                problems.append(f"image uniforme (luminance moyenne {lum['mean']}, écart-type {lum['std']})")
    if cuts:
        suspect.append(f"coupe dans le plan à {', '.join(f'{t:.2f}' for t in cuts[:3])} s")
    free = bool(camera) and str(camera).startswith(FREE_CAMERA)
    if sim is not None and sim < lim["ssim"] and not free and not cuts:
        suspect.append(f"transformation progressive (SSIM première/dernière image {sim})")
    return {"pass": not problems and not suspect, "problems": problems, "suspect": suspect, "cut_inside": bool(cuts),
            "frames": info["frames"], "expected": int(expected_frames), "width": info["width"],
            "height": info["height"], "fps": info["fps"], "duration_s": info["duration_s"], "black_s": black_s,
            "frozen_s": frozen_s, "motion_ydif": motion, "cuts": cuts, "ssim_first_last": sim, "luma": lum}


def check_keyframe(path, limits=None):
    """Image clé ou fiche de référence (2.5) : ni noire ni unie. -> {"pass", "problems", "mean", "std"}."""
    lim = dict(SHOT_LIMITS, **(limits or {}))
    st = luma_stats(gray_image(path))
    problems = []
    lo, hi = lim["luma_mean"]
    if not lo <= st["mean"] <= hi:
        problems.append(f"luminance moyenne {st['mean']} hors de [{lo}, {hi}]")
    if st["std"] <= lim["luma_std"]:
        problems.append(f"image presque unie (écart-type {st['std']})")
    return {"pass": not problems, "problems": problems, **st}


# ---------------------------------------------------------------- E9 : contrôle du clip final


def ffprobe(path, count=True):
    """Flux et format d'un MP4 ; count : images comptées en décodant (nb_read_frames), sinon lues dans l'en-tête
    (nb_frames, sans décodage)."""
    out = _run(["ffprobe", "-v", "error", *(["-count_frames"] if count else []), "-show_entries",
                "stream=index,codec_type,codec_name,profile,level,pix_fmt,width,height,avg_frame_rate,r_frame_rate,"
                "nb_read_frames,nb_frames,duration,start_time,sample_rate,channels,bit_rate,color_space,"
                "color_primaries,color_transfer:format=duration,size,bit_rate", "-of", "json", path], "ffprobe")
    return json.loads(out)


def top_atoms(path):
    """Ordre des boîtes MP4 de premier niveau (faststart : moov avant mdat)."""
    order = []
    with open(path, "rb") as f:
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            size, typ = struct.unpack(">I4s", h)
            order.append(typ.decode("latin1"))
            if size == 1:
                size = struct.unpack(">Q", f.read(8))[0]
                f.seek(size - 16, 1)
            elif size == 0:
                break
            else:
                f.seek(size - 8, 1)
    return order


def pcm(path, sr=8000, seconds=None, start=0.0):
    args = ["ffmpeg", "-nostdin", "-v", "error"]
    if start:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(sr)]
    if seconds:
        args += ["-t", str(seconds)]
    p = subprocess.run(args + ["-f", "f32le", "-"], check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return np.frombuffer(p.stdout, dtype="<f4")


def av_offset_ms(out_mp4, song, sr=8000, seconds=30, start=0.0):
    """Décalage (ms) de l'audio du clip par rapport à la chanson d'origine, par intercorrélation FFT, et netteté du
    pic (corrélation normalisée, 1 = identique). (None, 0) si l'extrait est presque silencieux."""
    a, b = pcm(song, sr, seconds, start), pcm(out_mp4, sr, seconds, start)
    n = min(len(a), len(b))
    if n < sr:
        return None, 0.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    ea, eb = float(np.sqrt(np.sum(a * a))), float(np.sqrt(np.sum(b * b)))
    if ea < 1e-3 or eb < 1e-3:
        return None, 0.0
    m = 1 << int(np.ceil(np.log2(2 * n)))
    c = np.fft.irfft(np.fft.rfft(b, m) * np.conj(np.fft.rfft(a, m)), m)
    lags = np.concatenate([c[-(n - 1):], c[:n]])
    i = int(np.argmax(lags))
    return 1000.0 * (i - (n - 1)) / sr, round(float(lags[i]) / (ea * eb), 4)


def _loudest_start(song, seconds=30, sr=8000):
    """Début (s) de l'extrait de `seconds` le plus énergique parmi 0, 30, 60 s (intro calme : corrélation floue)."""
    best, at = -1.0, 0.0
    for start in (0.0, 30.0, 60.0):
        x = pcm(song, 2000, seconds, start)
        if len(x) < 2000:
            break
        e = float(np.mean(x * x))
        if e > best * 4:   # on ne quitte le début que pour un extrait nettement plus fort
            best, at = e, start
    return at


def detect(path):
    """Coupes (score scdet par image), passages noirs et figés du clip final, en un seul décodage."""
    text = _ffmpeg_log(path, "scdet=threshold=10,blackdetect=d=0.1:pix_th=0.10,freezedetect=n=-55dB:d=0.75,"
                             "metadata=mode=print:key=lavfi.scd.score")
    frames = parse_metadata(text)
    scores = {f["frame"]: f.get("lavfi.scd.score", 0.0) for f in frames}
    end = frames[-1]["t"] if frames else 0.0
    blacks, freezes = parse_events(text, end)
    return scores, blacks, freezes


def planned_cuts(segs, fps=FPS_OUT):
    """Instants (s) des coupes franches prévues : début de chaque créneau qui n'est pas relié au précédent par un
    fondu (même image de sortie f0 que dans le montage)."""
    return [segs[k]["f0"] / fps for k in range(1, len(segs))
            if not (segs[k].get("xin") and segs[k - 1].get("xout"))]


def check_final(out_mp4, song, song_duration, fps, total_frames, planned_cuts=(), fade_out_s=0.8, max_mb=64.0,
                tol_s=0.2, W=None, H=None, content=True):
    """Contrôles techniques du clip final (2.10). song : chanson d'origine (WAV de fetch_audio) pour le décalage.
    content False (version sans paroles, mêmes plans et même graphe que la version contrôlée en entier) : contrôle
    allégé, sans décodage complet (images lues dans l'en-tête, ni décalage audio, ni détection des coupes, noirs et
    figés).
    -> {"pass", "issues" (bloquants), "warnings", "video", "audio", "size_mb", "atoms", "av_offset_ms", "av_peak",
        "cuts_planned", "cuts_detected_on_plan", "cuts_stray", "black", "freezes", "light"}."""
    info = ffprobe(out_mp4, count=content)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    issues, warnings = [], []
    if v is None or a is None:
        return {"pass": False, "issues": ["flux vidéo ou audio absent"], "warnings": []}
    vdur, adur = float(v.get("duration") or 0), float(a.get("duration") or 0)
    if abs(vdur - song_duration) > tol_s:
        issues.append(f"durée vidéo {vdur:.3f} s au lieu de {song_duration:.3f} s")
    if abs(adur - song_duration) > tol_s:
        issues.append(f"durée audio {adur:.3f} s au lieu de {song_duration:.3f} s")
    nb = v.get("nb_read_frames") if content else v.get("nb_frames")
    if int(nb or 0) != total_frames:
        issues.append(f"{nb} images au lieu de {total_frames}")
    num, _, den = v["avg_frame_rate"].partition("/")
    rate = float(num) / float(den or 1) if float(den or 1) else 0.0
    if abs(rate - fps) > 0.01:
        issues.append(f"cadence moyenne {rate:.3f} au lieu de {fps}")
    if v["codec_name"] != "h264" or v["pix_fmt"] != "yuv420p":
        issues.append(f"format {v['codec_name']}/{v['pix_fmt']}")
    if W and (v["width"], v["height"]) != (W, H):
        issues.append(f"taille {v['width']}x{v['height']} au lieu de {W}x{H}")
    atoms = top_atoms(out_mp4)
    if "moov" not in atoms or "mdat" not in atoms or atoms.index("moov") > atoms.index("mdat"):
        issues.append(f"pas de faststart ({atoms})")
    size_mb = int(info["format"]["size"]) / 1e6
    if size_mb > max_mb:
        issues.append(f"{size_mb:.1f} Mo > {max_mb} Mo (limite WhatsApp)")
    start_gap = abs(float(v.get("start_time") or 0) - float(a.get("start_time") or 0))
    if start_gap > 1 / fps:
        issues.append(f"départs audio/vidéo décalés de {start_gap * 1000:.0f} ms")
    off, peak = (av_offset_ms(out_mp4, song, start=_loudest_start(song)) if content else (None, None))
    if off is None and content:
        warnings.append("audio trop silencieux pour mesurer le décalage")
    elif off is not None and abs(off) > 1000 / fps / 2:
        issues.append(f"audio décalé de {off:.0f} ms par rapport à la chanson")
    scores, blacks, freezes = detect(out_mp4) if content else ({}, [], [])
    pf = [int(round(c * fps)) for c in planned_cuts]
    hit = [f for f in pf if scores.get(f, 0) >= 3 and scores.get(f, 0) == max(scores.get(g, 0) for g in range(f - 2, f + 3))]
    stray = [round(f / fps, 3) for f, sc in sorted(scores.items()) if sc >= 15 and all(abs(f - g) > 1 for g in pf)]
    if pf and content and len(hit) < 0.9 * len(pf):
        warnings.append(f"coupes au bon moment : {len(hit)}/{len(pf)}")
    if stray:
        warnings.append(f"coupes non prévues à {stray[:5]} s")
    end_zone = song_duration - fade_out_s - 0.1
    black = [(s, e) for s, e in blacks if s < end_zone]
    if sum(min(e, end_zone) - s for s, e in black) > 0.3:
        warnings.append(f"images noires : {black[:5]}")
    long_freeze = [(s, d) for s, d in freezes if d > 1.5 and s < end_zone]
    if long_freeze:
        warnings.append(f"images figées : {long_freeze[:5]}")
    elif freezes:
        warnings.append(f"plans presque immobiles : {freezes[:5]}")
    return {
        "pass": not issues, "issues": issues, "warnings": warnings,
        "video": {k: v.get(k) for k in ("codec_name", "profile", "level", "pix_fmt", "width", "height", "avg_frame_rate",
                                         "nb_read_frames", "duration", "start_time", "color_space", "color_primaries",
                                         "color_transfer", "bit_rate")},
        "audio": {k: a.get(k) for k in ("codec_name", "profile", "sample_rate", "channels", "duration", "start_time",
                                         "bit_rate")},
        "size_mb": round(size_mb, 2), "atoms": atoms, "av_offset_ms": None if off is None else round(off, 2),
        "av_peak": peak, "cuts_planned": len(pf), "cuts_detected_on_plan": len(hit), "cuts_stray": stray[:20],
        "black": blacks[:20], "freezes": freezes[:20], "light": not content,
    }


REMUX_FIXABLE = ("pas de faststart", "durée audio", "départs audio/vidéo", "audio décalé")


def remux_fixable(issues):
    """Vrai si tous les problèmes bloquants se corrigent sans réencoder l'image (audio refait, faststart)."""
    return bool(issues) and all(str(i).startswith(REMUX_FIXABLE) for i in issues)


def summarize(final=None, shots=None, duration_s=None, issues=(), warnings=()):
    """Bloc qa de result.json (lu par summarizeQa du Worker) : {"verdict": {"pass", "issues", "warnings"},
    "signal": {"duration_s"}, "final", "shots"}. shots : {n: check_shot(...)} (résumé par plan)."""
    iss = list(issues) + list((final or {}).get("issues") or [])
    warn = list(warnings) + list((final or {}).get("warnings") or [])
    keys = ("pass", "problems", "suspect", "frames", "motion_ydif", "frozen_s", "black_s", "ssim_first_last")
    short = {str(n): {k: q.get(k) for k in keys if k in q} for n, q in (shots or {}).items()}
    if duration_s is None and final:
        duration_s = float((final.get("video") or {}).get("duration") or 0) or None
    return {"verdict": {"pass": not iss, "issues": iss, "warnings": warn}, "signal": {"duration_s": duration_s},
            "final": final or {}, "shots": short}


# ---------------------------------------------------------------- planches de vignettes


def _label_filter(text_expr, size, fonts_dir=None):
    font = os.path.join(fonts_dir or FONTS_DIR, "VocaliaTexte.ttf")
    return (f"drawtext=fontfile={fesc(font)}:text={text_expr}:fontsize={size}:fontcolor=white:box=1:"
            f"boxcolor=black@0.55:boxborderw={max(2, size // 4)}:x={max(3, size // 3)}:y={max(3, size // 3)}")


def _clean_label(s):
    return re.sub(r"[^A-Za-z0-9_ .+-]", "", str(s))[:24] or "-"


def contact_sheet(video, frames, dst, cols=6, width=320, labels=True):
    """Planche des images `frames` (indices) d'une vidéo, `cols` colonnes, vignettes de `width` px de large,
    numérotées dans l'ordre (0, 1, 2...). Un seul décodage."""
    idx = sorted(set(int(f) for f in frames))
    if not idx:
        raise ValueError("aucune image pour la planche")
    rows = math.ceil(len(idx) / cols)
    sel = "+".join(f"eq(n\\,{i})" for i in idx)
    base = f"select='{sel}',scale={width}:-2:flags=area,setsar=1"
    tile = f"tile={min(cols, len(idx))}x{rows}:padding=4:margin=4:color={SHEET_BG}"
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    for lab in ((True, False) if labels else (False,)):
        vf = base + ("," + _label_filter("'%{n}'", max(10, width // 14)) if lab else "") + "," + tile
        try:
            _run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", video, "-vf", vf,
                  "-fps_mode", "passthrough", "-frames:v", "1", "-update", "1", dst])
            return dst
        except RuntimeError as e:  # drawtext absent : planche sans numéros
            if not lab:
                raise
            log("planche sans numéros :", str(e)[-200:])
    return dst


def segments_sheet(video, segs, dst, cols=6, width=320):
    """planche.png : une vignette au milieu de chaque créneau du clip final (numéro = créneau k)."""
    return contact_sheet(video, [(s["f0"] + s["f1"]) // 2 for s in segs], dst, cols, width)


def image_sheet(items, dst, cols=6, cell=(320, 180), labels=True):
    """Planche d'images de tailles différentes (images clés, fiches, plans) : items = chemins, ou
    {"path", "label", "at" (s, pour une vidéo)} ; chaque vignette est ajustée dans `cell` sur fond prune."""
    items = [{"path": x} if isinstance(x, str) else dict(x) for x in items]
    if not items:
        raise ValueError("aucune image pour la planche")
    cw, ch = cell
    rows = math.ceil(len(items) / cols)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    for lab in ((True, False) if labels else (False,)):
        args, chains = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"], []
        for i, it in enumerate(items):
            if it.get("at"):
                args += ["-ss", f"{float(it['at']):.3f}"]
            args += ["-i", it["path"]]
            f = ["trim=end_frame=1,setpts=N", f"scale={cw}:{ch}:force_original_aspect_ratio=decrease:flags=area",
                 f"pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2:color={SHEET_BG}", "setsar=1", "format=rgb24"]
            if lab:
                text = _clean_label(it.get("label", os.path.splitext(os.path.basename(it["path"]))[0]))
                f.append(_label_filter(f"'{text}'", max(10, cw // 16)))
            chains.append(f"[{i}:v]{','.join(f)}[c{i}]")
        chains.append("".join(f"[c{i}]" for i in range(len(items))) + f"concat=n={len(items)}:v=1:a=0,"
                      f"tile={min(cols, len(items))}x{rows}:padding=4:margin=4:color={SHEET_BG}[out]")
        try:
            _run(args + ["-filter_complex", ";".join(chains), "-map", "[out]", "-fps_mode", "passthrough",
                         "-frames:v", "1", "-update", "1", dst])
            return dst
        except RuntimeError as e:
            if not lab:
                raise
            log("planche sans étiquettes :", str(e)[-200:])
    return dst
