"""Job « clip » : orchestration des étapes E0 à E9 (CLIP_PIPELINE, §1 à §4).

E0  démarrage : ComfyUI installé avant tout import de torch, état d'une session précédente (phase 2, suite), chanson
    (sortie montée du job chanson, contrôlée, ou lien signé) convertie en WAV PCM 16 bits, sondes ffmpeg et paquets ;
E1  chronologie (timeline.py) ; E2 découpe en créneaux (cuts.py) ; E3 storyboard (storyboard.py) ;
E4  prompts FLUX encodés en lot, fiches de référence ; E5 images clés, contrôles, planche ;   [fin de la phase 1]
E4b prompts Wan encodés en lot ; E6 animation Wan 2.2 : ordonnancement « experts » (un expert par GPU, fichiers
    passés du GPU 0 au GPU 1) ou « independent » (deux serveurs qui font chacun des plans complets) ;
E7  contrôles par plan, régénération, repli ; sauvegarde après chaque plan ;
E8  montage, version sans paroles, affiche (montage.py) ; E9 contrôles finaux (clip_qa.py), planches, result.json.

Phases (params.phase) : absente = tout dans un notebook ; 1 = E0 à E5 ; 2 = la suite, depuis la sortie de la phase 1.
Échéance interne (deadline_s - 20 min, comptée depuis le démarrage de la session), sauvegarde après chaque plan
(clip/etat.json, clip/plans/) et result.json partiel (ok false, partial true, done, todo) ; un notebook de suite
(params.resume) reprend là où la session précédente s'est arrêtée.

Tout ce qui touche au GPU, au réseau et à ComfyUI passe par `Deps` : les essais (tests/test_clip_e2e.py) en donnent
de faux par injection (run(job, deps=...)). La production n'en lit aucun réglage d'essai.
"""
import contextlib
import copy
import gc
import hashlib
import importlib.util
import json
import math
import os
import queue
import random
import re
import shutil
import statistics
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from collections import deque

import numpy as np

from . import clip_qa, comfy, common, cuts, montage, storyboard, timeline, video
from .common import log

FPS = video.FPS_OUT                       # 32 i/s après RIFE x2
INTERP = video.INTERP
MARGIN_S = 1200                           # arrêt interne 20 min avant l'échéance (4.7)
DEFAULT_DEADLINE_S = 41400                # TIMEOUTS.clip du Worker, si deadline_s manque (1.2)
MAX_DEADLINE_S = 43200
MAX_SONG_S = 8 * 60 + 2                   # 8 min + 2 s (2.0)
MAX_IMPORT_BYTES = 32 << 20               # import : 30 Mo au plus côté Worker
MAX_PART_BYTES = 256 << 20                # fichier d'une session précédente lu par le relais signé
PLAN_CAP_S = 7 * 3600                     # plafond de plans uniques calculé pour 7 h (4.5, 4.7)
T_FIXED_S = 1380 + 240                    # démarrage, analyse, storyboard, images clés, remplissage du pipeline
SHOT_RATE_S = {"independent": 410.0,      # rythme estimé du pipeline avec deux T4 (s par plan) : banc M3, 823 s
               "experts": 290.0}          # pour 2 plans en indépendant ; « experts » estimé. Remplacé par
                                          # params.shot_rate_s (rythme appris par le Worker), puis par la mesure
R_SHOT_S = SHOT_RATE_S["independent"]
POST_PER_MIN_S = 190.0                    # montage et contrôles, par minute de chanson
FALLBACK_MAX = 0.20                       # au-delà : « trop de plans ratés » (2.8, point 4)
REUSE_SHARE = 0.40
REUSE_SHARE_LONG = 0.45                   # import long hors budget : part réutilisée relevée (4.6)
MAX_USES, MIN_GAP_S = 3, 20.0             # plafonds de réutilisation (2.3)
SEED_RETRY = 1000
SEED_BACKUP = 2000
SEED_RESET = 3000                         # suite après un échec : plans ratés ou en repli refaits avec d'autres graines
KEY_EST_S = 45.0                          # image clé FLUX.2 klein et son contrôle (M3 : 10 à 20 s, 70 s au premier
                                          # chargement) : seuil de l'échéance en phase 1, à mesurer en M4
SECTION_EST_S = 60.0                      # section du storyboard par Ministral (réparations comprises), à mesurer
PHASE1_FIXED_S = 300.0                    # copie des poids FLUX, démarrage des serveurs, encodage des textes
PREVIEW_W = 640                           # aperçus JPEG des images clés montrés sur le site (phase 1)
STATE = "clip/etat.json"
KEYS_DIR, PLANS_DIR, REFS_DIR = "clip/cles", "clip/plans", "clip/refs"
SCHEDULES = ("independent", "experts")    # « independent » par défaut tant que le banc M3 n'a pas mesuré « experts »
FFMPEG_FILTERS = ("xfade", "ass", "subtitles", "scdet", "freezedetect", "blackdetect", "cas", "hue", "curves",
                  "noise", "minterpolate")
FFMPEG_ENCODERS = ("libx264", "aac")
PART_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}$")   # safeOutputName du Worker
USER_AGENT = "Mozilla/5.0 (compatible)"   # en-tête générique (2.0)
AUDIO_EXT = {"audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a",
             "audio/aac": ".aac", "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav",
             "audio/ogg": ".ogg", "audio/webm": ".webm", "audio/flac": ".flac"}


class ClipError(RuntimeError):
    """Échec définitif du clip, jamais transformé en sortie partielle : kind « fallback » (trop de plans ratés) ou
    « final » (contrôles finaux). Noté dans l'état (clip_error) : une suite refait les plans en repli avec d'autres
    graines, ou monte prudemment."""

    def __init__(self, msg, kind="fallback"):
        super().__init__(msg)
        self.kind = kind


class ServerDown(RuntimeError):
    """Serveur ComfyUI arrêté ou en erreur répétée, déjà redémarré une fois : mis de côté, ses plans vont à l'autre."""


class Stop(Exception):
    """Arrêt propre demandé (ordre du site reçu par progress_url)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------- paramètres, échéance


def normalize_params(params):
    """Paramètres du Worker (1.2) complétés par les valeurs par défaut : le notebook marche sans les clés récentes."""
    p = dict(params or {})
    audio = dict(p.get("audio") or {})
    p["audio"] = audio
    for k in ("title", "songDescription", "lyrics", "caption", "description", "translation", "style", "voice"):
        p[k] = p[k] if isinstance(p.get(k), str) else ""
    source = p.get("source")
    if source not in ("import", "generee"):
        source = "import" if audio.get("kind") == "url" else "generee"
    p["source"] = source
    if source == "import":
        p["mix"] = ""
        if p.get("lyricsSource") != "perso" or not isinstance(p.get("language"), str) or not p.get("language"):
            p["language"] = None  # langue votée par Whisper (transcribe_import), jamais le « fr » mis en dur à l'import
    else:
        p["mix"] = p["mix"] if isinstance(p.get("mix"), str) else ""
        p["language"] = p["language"] if isinstance(p.get("language"), str) and p["language"] else "fr"
    if p.get("karaoke") not in ("auto", "off"):
        mine = bool(p["lyrics"].strip()) and p.get("lyricsSource") == "perso"
        p["karaoke"] = "auto" if source == "generee" or mine else "off"
    try:
        d = float(p.get("deadline_s"))
    except (TypeError, ValueError):
        d = DEFAULT_DEADLINE_S
    p["deadline_s"] = min(d, MAX_DEADLINE_S) if math.isfinite(d) and d > 0 else DEFAULT_DEADLINE_S
    s = p.get("seed")
    if isinstance(s, bool) or not isinstance(s, int) or not 0 <= s <= 2_100_000_000:
        s = random.SystemRandom().randrange(1, 2_000_000_000)  # écrite ensuite dans result.meta.seed
    p["seed"] = s
    p["phase"] = p.get("phase") if p.get("phase") in (1, 2) else None
    p["schedule"] = p.get("schedule") if p.get("schedule") in SCHEDULES else "independent"
    p["format"] = p.get("format") if p.get("format") in ("16:9", "9:16") else "16:9"
    r = p.get("shot_rate_s")  # rythme par plan appris par le Worker (clip:par_plan), facultatif
    ok = isinstance(r, (int, float)) and not isinstance(r, bool) and math.isfinite(r) and 10 <= r <= 3600
    p["shot_rate_s"] = float(r) if ok else None
    return p


class Deadline:
    """Échéance interne : stop_at = t0 + deadline_s - margin_s, t0 = démarrage de la session (pas l'heure du push)."""

    def __init__(self, deadline_s, t0=None, margin_s=MARGIN_S, clock=time.time):
        self.clock = clock
        self.t0 = clock() if t0 is None else float(t0)
        self.stop_at = self.t0 + float(deadline_s) - float(margin_s)

    def left(self):
        """Secondes avant l'arrêt interne."""
        return self.stop_at - self.clock()

    def can_start(self, est_s):
        """Vrai si une tâche de est_s secondes finit avant l'arrêt interne."""
        return self.clock() + max(0.0, float(est_s)) <= self.stop_at


# ---------------------------------------------------------------- E0 : sondes et chanson


def _listed(text, pattern):
    return {m.group(1) for m in (re.match(pattern, line) for line in text.splitlines()) if m and m.group(1) != "="}


def probe_ffmpeg():
    """Sonde ffmpeg (5.10) : filtres comparés sur la colonne du nom (pas un grep sur la ligne entière), encodeurs,
    options de compilation. -> {"ok", "missing", "libass", "libfribidi", "libharfbuzz", "version"}. ok : libx264 et
    aac présents (sans eux, aucun clip possible). libass : compilé avec libass ET filtre ass présent."""
    def ff(*args):
        try:
            r = subprocess.run(["ffmpeg", "-hide_banner", *args], capture_output=True, text=True, timeout=60)
            return (r.stdout or "") + (r.stderr or "")
        except (OSError, subprocess.SubprocessError):
            return ""
    filters = _listed(ff("-filters"), r"^\s[T.][S.][C.]\s+(\S+)\s+\S*->\S*\s")
    encoders = _listed(ff("-encoders"), r"^\s[VAS][F.][S.][X.][B.][D.]\s+(\S+)\s")
    conf = ff("-buildconf")
    version = (ff("-version").splitlines() or [""])[0][:120]
    missing = [f for f in FFMPEG_FILTERS if f not in filters] + [e for e in FFMPEG_ENCODERS if e not in encoders]
    return {"ok": all(e in encoders for e in FFMPEG_ENCODERS), "missing": missing,
            "libass": "--enable-libass" in conf and "ass" in filters,
            "libfribidi": "--enable-libfribidi" in conf, "libharfbuzz": "--enable-libharfbuzz" in conf,
            "version": version}


def decoded_duration(path):
    """Durée de référence D = échantillons décodés / fréquence (5.9), jamais la durée annoncée par l'en-tête."""
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError, OSError):
        pass
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", "48000",
                        "-f", "s16le", "-"], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"audio illisible : {r.stderr.decode(errors='replace')[-300:]}")
    return len(r.stdout) / 2 / 48000.0


def signal_stats(path):
    """Contrôle du signal (mêmes règles que audio_qa.signal_checks, sur le WAV, sans soundfile) : part de silence
    (fenêtres de 50 ms sous -45 dBFS), crête, NaN."""
    y, sr, dur = timeline.load_audio(path)
    win = max(1, int(sr * 0.05))
    n = max(1, len(y) // win)
    fr = y[: n * win].reshape(n, win) if len(y) >= win else y.reshape(1, -1)
    rms_db = 20 * np.log10(np.sqrt((fr.astype(np.float64) ** 2).mean(axis=1)) + 1e-9)
    peak = float(np.abs(y).max()) if len(y) else 0.0
    return {"duration_s": round(dur, 3), "silence_ratio": round(float((rms_db < -45).mean()), 3),
            "peak_dbfs": round(20 * math.log10(peak + 1e-9), 2), "nan": bool(np.isnan(y).any())}


def find_mounted(kernel, root, marker):
    """Dossier de la sortie montée d'un notebook (`<root>/.../<slug>/`) qui contient `marker`. Le nom du dossier doit
    être exactement le slug : « vocalia-v-x » ne prend pas « vocalia-v-x-a »."""
    slug = str(kernel or "").rstrip("/").split("/")[-1]
    if not slug or not root or not os.path.isdir(root):
        return None
    base = root.rstrip(os.sep).count(os.sep)
    for cur, dirs, _ in os.walk(root, followlinks=True):
        if os.path.basename(cur) == slug and os.path.exists(os.path.join(cur, marker)):
            return cur
        if cur.count(os.sep) - base >= 4:
            dirs[:] = []
    return None


def mounted_song_result(p, d=None, root="/kaggle/input"):
    """result.json de la chanson montée, contrôlé (1.2) : type "song", id == songId, ok vrai et outputs.audio ==
    audio.file ; sinon erreur « la chanson montée n'est pas la bonne version ». None pour un import."""
    a = (p or {}).get("audio") or {}
    if a.get("kind") != "kernel":
        return None
    d = d or find_mounted(a.get("kernel"), root, a.get("file") or "result.json")
    bad = "la chanson montée n'est pas la bonne version"
    if not d:
        raise RuntimeError("chanson montée introuvable dans les entrées du notebook")
    try:
        with open(os.path.join(d, "result.json"), encoding="utf-8") as f:
            res = json.load(f)
    except (OSError, ValueError):
        raise RuntimeError(f"{bad} (result.json absent ou illisible)") from None
    if not isinstance(res, dict):
        raise RuntimeError(f"{bad} (result.json invalide)")
    problems = []
    if res.get("type") != "song":
        problems.append("type")
    if str(res.get("id")) != str(p.get("songId")):
        problems.append("identifiant")
    if res.get("ok") is not True:
        problems.append("chanson en échec")
    if (res.get("outputs") or {}).get("audio") != a.get("file"):
        problems.append("fichier audio")
    if problems:
        raise RuntimeError(f"{bad} ({', '.join(problems)})")
    return res


def fetch_audio(p, dst_dir, deps=None):
    """Chanson du clip -> (WAV PCM 16 bits à la fréquence d'origine, fichier d'origine, result.json de la chanson ou
    None). Chanson générée : sortie montée du notebook de la chanson (FLAC du même nom que audio.file préféré, par
    exemple chanson.flac pour chanson.mp3 ; jamais un autre fichier) ; import : lien
    signé téléchargé (120 s, 30 Mo au plus, en-tête générique, lien jamais écrit dans le journal). Conversion
    systématique par ffmpeg : soundfile refuse le M4A/AAC et le WebM (6.7). L'original ne sert plus qu'au montage
    (copie de l'audio s'il est en AAC-LC)."""
    deps = deps or Deps()
    a = p.get("audio") or {}
    os.makedirs(dst_dir, exist_ok=True)
    song = None
    if a.get("kind") == "kernel":
        if not a.get("file"):
            raise RuntimeError("fichier de la chanson non précisé")
        d = find_mounted(a.get("kernel"), deps.input_root, a["file"])
        if d is None:
            raise RuntimeError("chanson montée introuvable dans les entrées du notebook")
        song = mounted_song_result(p, d)
        original = os.path.join(d, a["file"])
        flac = os.path.splitext(original)[0] + ".flac"
        if flac != original and os.path.isfile(flac):
            original = flac
        log(f"Chanson du clip : {os.path.basename(original)} (sortie montée de la chanson)")
    elif a.get("kind") == "url":
        url = a.get("url")
        if not isinstance(url, str) or not url:
            raise RuntimeError("lien de la chanson importée absent")
        ext = os.path.splitext(str(a.get("file") or ""))[1].lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
            ext = AUDIO_EXT.get(a.get("mime"), ".bin")
        original = os.path.join(dst_dir, "chanson_importee" + ext)
        size = deps.download(url, original, MAX_IMPORT_BYTES)
        log(f"Chanson importée téléchargée : {size / 1e6:.1f} Mo")
    else:
        raise RuntimeError(f"source audio inconnue : {a.get('kind')!r}")
    wav = os.path.join(dst_dir, "chanson.wav")
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", original, "-map", "0:a:0", "-c:a",
                        "pcm_s16le", wav], capture_output=True, text=True)
    if r.returncode or not os.path.isfile(wav):
        raise RuntimeError(f"chanson illisible par ffmpeg : {(r.stderr or '').strip()[-300:]}")
    return wav, original, song


def cpu_interpolate(frames, dst, expected=None, workdir=None, scd=False, presorted=False):
    """Repli sans RIFE ni FILM (5.7) : n images à 16 i/s -> exactement 2n - 1 images à 32 i/s avec minterpolate
    (images d'origine aux indices pairs), MP4 comme montage.encode_frames. scd : détection des changements de scène
    (une coupe dans le plan est gardée nette au lieu d'un fondu des deux scènes, 2.8 point 2). presorted : images déjà
    dans l'ordre, numérotation à trous permise (une sur deux d'un plan RIFE : 00001, 00003...). -> probe_video(dst)."""
    files = list(frames) if presorted else montage.frame_files(frames)
    want = 2 * len(files) - 1
    if not files or (expected is not None and want != int(expected)):
        raise RuntimeError(f"{len(files)} images à interpoler pour {expected} attendues")
    tmp = os.path.join(workdir or os.path.dirname(os.path.abspath(dst)), f"mi_{uuid.uuid4().hex[:8]}")
    os.makedirs(tmp)
    try:
        for i, f in enumerate(files):
            os.symlink(os.path.abspath(f), os.path.join(tmp, f"{i:06d}.png"))
        vf = (f"tpad=stop_mode=clone:stop=4,minterpolate=fps={FPS}:mi_mode=mci:scd={'fdiff' if scd else 'none'},"
              f"trim=end_frame={want},"
              f"setpts=N/{FPS}/TB")
        montage._run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-framerate",
                      str(video.FPS), "-start_number", "0", "-i", os.path.join(tmp, "%06d.png"), "-vf", vf,
                      "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
                      "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    info = montage.probe_video(dst)
    if info["frames"] != want:
        raise RuntimeError(f"interpolation CPU : {info['frames']} images au lieu de {want}")
    return info


# ---------------------------------------------------------------- dépendances extérieures


class Deps:
    """Dépendances extérieures du job (production). Les essais en substituent de fausses par héritage."""
    input_root = "/kaggle/input"
    ports = (8188, 8189)
    montage_preset = "slow"
    tracker = "beat_this"          # timeline.rhythm : beat_this, repli librosa
    fallback = "librosa"
    graph_timeout = 3600
    ready_timeout = 600

    def install(self):
        """ComfyUI et ComfyUI-GGUF (avant tout import de torch ou de transformers, 2.0 point 0)."""
        comfy.install()

    def packages(self):
        """Paquets du clip, --no-deps seulement (jamais torch) ; beat_this est installé par timeline au besoin.
        -> {"installed", "missing", "errors"} (sonde de 2.0, point 4)."""
        st = {"installed": [], "missing": [], "errors": []}
        if importlib.util.find_spec("json_repair") is None:
            try:
                common.pip("json-repair==0.64.10", no_deps=True)
                st["installed"].append("json-repair==0.64.10")
            except Exception as e:
                st["errors"].append(f"json-repair : {type(e).__name__}")
        importlib.invalidate_caches()
        st["missing"] = [m for m in ("torchaudio", "soxr", "einops", "fontTools", "json_repair")
                         if importlib.util.find_spec(m) is None]
        return st

    def link_models(self, required, copy=()):
        """Poids des entrées du notebook reliés aux dossiers de ComfyUI ; ceux de `copy` (poids de la phase, RIFE et
        FILM) copiés sur le disque local par gros blocs parallèles (D14 : lecture mmap très lente sur le montage
        gcsfuse de /kaggle/input), sauf VOCALIA_LOCAL_COPY=0. Statistiques de la copie dans self.weights."""
        self.weights = {}
        names = list(copy) if common.copy_allowed(self.input_root) else []
        return comfy.link_models(self.input_root, required=required, copy=names, stats=self.weights)

    def vram_apps(self):
        """Mémoire GPU de chaque processus (nvidia-smi --query-compute-apps) : [{"pid", "mb"}], None si illisible."""
        try:
            out = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=30).stdout
            return [{"pid": int(a), "mb": int(b)} for a, b in (line.split(",") for line in out.strip().splitlines())]
        except Exception:
            return None

    def available(self, name):
        return comfy.available(name)

    def gpus(self):
        try:
            out = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return 0
        return sum(1 for line in out.splitlines() if line.startswith("GPU "))

    def server(self, gpu, port, work):
        return comfy.Server(gpu, port, work)

    def server_flags(self):
        return comfy.SERVER_FLAGS

    def transcriber(self, device):
        from .audio_qa import Transcriber
        return Transcriber(device=device)

    def release(self, obj):
        """Libère un modèle (Whisper) avant le suivant : ses attributs (pipeline) sont effacés, puis le cache CUDA."""
        for k in list(getattr(obj, "__dict__", {})):
            with contextlib.suppress(Exception):
                delattr(obj, k)
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def llm(self):
        """None : storyboard.make charge Ministral lui-même (et le décharge)."""
        return None

    def sampler(self, servers):
        return comfy.GpuSampler(servers)

    def post(self, url, body, timeout=10):
        """POST JSON sur le lien signé d'avancement ; réponse JSON (ou None). Le lien n'est jamais journalisé."""
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"content-type": "application/json", "User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(4096) or b"null")

    def download(self, url, dst, max_bytes, timeout=120):
        """Télécharge `url` dans `dst` (fichier .part puis renommage). Erreurs sans l'URL (lien signé)."""
        tmp = dst + ".part"
        n = 0
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    n += len(b)
                    if n > max_bytes:
                        break
                    f.write(b)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"téléchargement refusé (HTTP {e.code})") from None
        except Exception as e:
            raise RuntimeError(f"téléchargement impossible ({type(e).__name__})") from None
        if n > max_bytes:
            os.remove(tmp)
            raise RuntimeError(f"fichier trop gros (plus de {max_bytes >> 20} Mo)")
        os.replace(tmp, dst)
        return n


# ---------------------------------------------------------------- le job


def ref_name(rid):
    """Nom d'une fiche de référence dans le dossier d'entrée des serveurs."""
    return f"ref_{rid}.png"


def short_qa(q):
    keys = ("pass", "problems", "suspect", "frames", "expected", "motion_ydif", "frozen_s", "black_s",
            "ssim_first_last", "cut_inside")
    return {k: q.get(k) for k in keys if k in q}


class Clip:
    """Une session du job clip. Les écritures d'état passent par self.lock (fils de l'animation)."""

    def __init__(self, job, deps):
        self.job, self.deps = job, deps
        self.p = normalize_params(job.params)
        self.phase = self.p["phase"]
        self.deadline = Deadline(self.p["deadline_s"], t0=getattr(job, "t0", None))
        self.tmp = os.path.join(common.TMP, "clip")
        self.lock = threading.RLock()
        self.session_id = uuid.uuid4().hex[:12]
        self.state = None
        self.servers, self.sampler = [], None
        self.warnings = []
        self.stop_reason = None
        self.probe, self.packages = {}, {}
        self.gpus = 0
        self.wav = self.original = None
        self.D = None
        self.seq = 0
        self.rife, self.film = video.RIFE, False
        self.wan = {}
        self.pending, self.inflight, self.best = deque(), {}, {}
        self.done_times = []
        self.errs = {"hi": 0, "lo": 0, "full": 0}
        self.switch, self.switched = False, False
        self.halt, self.fatal = threading.Event(), []
        self.session = {"anim_s": 0.0, "post_s": 0.0, "shots": 0}
        self.diag = {}             # sondes de E0 (signal, ffmpeg, paquets), recopiées dans chaque meta
        self.keys_done = 0
        self.keys_skipped = 0      # images clés non tentées (échéance de la phase 1)
        self.srv_errs = {}         # erreurs ComfyUI de suite, par GPU
        self.dead, self.revived = set(), set()
        self.anim_t0 = None
        self.stage_times = {}      # durées par étape (meta.shot_times)
        self.safe_montage = False  # suite d'un échec des contrôles finaux : montage prudent
        self._pq, self._pt = None, None
        os.makedirs(self.tmp, exist_ok=True)
        job.result["meta"]["seed"] = self.p["seed"]

    # ---------------------------------------------------------------- petits outils

    def wpath(self, rel):
        return os.path.join(common.WORK, rel)

    def warn(self, msg):
        log("Attention :", msg)
        with self.lock:
            if msg not in self.warnings and len(self.warnings) < 60:
                self.warnings.append(msg)

    def next_seq(self):
        with self.lock:
            self.seq += 1
            return self.seq

    def aux_device(self):
        return "cuda:1" if self.gpus >= 2 else "cuda:0"

    def translation_map(self):
        return montage.translation_map(self.p["lyrics"], self.p["translation"]) if self.p["translation"].strip() else {}

    def title(self):
        """Titre tel que le Worker l'envoie (déjà nettoyé, ou tapé par elle) ; un vieux titre resté nom de fichier
        est nettoyé avec la règle exacte du Worker."""
        t = self.p["title"].strip()
        return storyboard.import_title(t) if self.p["source"] == "import" else t

    def stage_time(self, stage, seconds):
        with self.lock:
            lst = self.stage_times.setdefault(stage, [])
            if len(lst) < 400:
                lst.append(round(float(seconds), 1))

    def live_servers(self):
        return [s for s in self.servers if s.gpu not in self.dead]

    def phase_sampler(self, name):
        return self.sampler.phase(name) if self.sampler is not None else contextlib.nullcontext()

    def progress(self, step, done=None, total=None, rate_s=None, eta_s=None):
        """POST {phase, step, done, total, rate_s, eta_s} sur progress_url (aucun contenu), envoyé par un fil à part
        (file bornée, dans l'ordre) : un Worker lent ne bloque jamais un GPU. {"stop": true} -> arrêt propre au
        prochain point de contrôle."""
        url = self.p.get("progress_url")
        if not isinstance(url, str) or not url:
            return
        body = {"phase": self.phase, "step": step}
        for k, v in (("done", done), ("total", total), ("rate_s", rate_s), ("eta_s", eta_s)):
            if v is not None:
                body[k] = int(v) if k in ("done", "total") else round(float(v), 1)
        with self.lock:
            if self._pq is None:
                self._pq = queue.Queue(maxsize=32)
                self._pt = threading.Thread(target=self._progress_loop, args=(url,), daemon=True)
                self._pt.start()
        try:
            self._pq.put_nowait(body)
        except queue.Full:
            log("Avancement : file pleine, message sauté")

    def _progress_loop(self, url):
        while True:
            body = self._pq.get()
            try:
                if body is None:
                    return
                try:
                    r = self.deps.post(url, body)
                except Exception as e:
                    log(f"Avancement non transmis ({type(e).__name__})")
                    continue
                if isinstance(r, dict) and r.get("stop") is True and self.stop_reason is None:
                    log("Le site demande l'arrêt du clip : arrêt propre")
                    self.stop_reason = "arret"
            finally:
                self._pq.task_done()

    def progress_drain(self, timeout):
        """Attend (au plus `timeout` s) que les messages d'avancement en file soient envoyés : l'ordre d'arrêt du site
        est lu avant de lancer un nouveau plan ou une nouvelle image."""
        t_end = time.time() + timeout
        while self._pq is not None and self._pq.unfinished_tasks and time.time() < t_end:
            time.sleep(0.01)

    def progress_close(self, timeout=15):
        """Fin du job : derniers messages envoyés (au plus `timeout` s), puis fil arrêté."""
        if self._pq is None:
            return
        self.progress_drain(timeout)
        with contextlib.suppress(queue.Full):
            self._pq.put_nowait(None)
        self._pt.join(1)

    def check_stop(self):
        if self.stop_reason == "arret":
            raise Stop("arret")

    # ---------------------------------------------------------------- état (clip/etat.json)

    def new_state(self):
        return {"v": 1, "id": self.p.get("id"), "seed": self.p["seed"], "phase": 0, "rev": 0,
                "song": {"duration_s": round(self.D, 3), "source": self.p["source"]},
                "refs": {}, "keys": {}, "shots": {}, "fallback": [], "degraded": None, "latency": [],
                "max_share": REUSE_SHARE, "sessions": [], "files": []}

    @property
    def sb(self):
        return self.state["storyboard"]

    def shot(self, n):
        return self.sb["shots"][n]

    def rec(self, n):
        return self.state["shots"].setdefault(str(n), {"status": "todo", "tries": []})

    def live(self):
        return [sh for sh in self.sb["shots"] if not sh.get("dropped") and sh.get("segments")]

    def done_ns(self):
        if not self.state or "storyboard" not in self.state:
            return []
        return sorted(int(n) for n, r in self.state["shots"].items() if r.get("status") == "done")

    def todo_ns(self):
        return [sh["n"] for sh in self.live() if self.rec(sh["n"]).get("status") != "done"]

    def key_ok(self, n):
        k = self.state["keys"].get(str(n)) or {}
        return bool(k.get("file")) and os.path.isfile(self.wpath(k["file"]))

    def ref_ok(self, rid):
        r = self.state["refs"].get(rid) or {}
        return bool(r.get("ok") and r.get("file")) and os.path.isfile(self.wpath(r["file"]))

    def carry_files(self):
        """Fichiers qu'une session suivante doit retrouver (phase 2, suite)."""
        st, files = self.state, []
        files += [k.get("file") for k in st["keys"].values()]
        files += [r.get("file") for r in st["refs"].values()]
        files += [k.get("preview") for k in st["keys"].values()]
        files += [r.get("file") for r in st["shots"].values() if r.get("status") == "done"]
        files.append("planche_cles.png")
        return sorted({f for f in files if f and os.path.isfile(self.wpath(f))})

    def session_record(self):
        """Enregistrement de la session en cours (temps total, animation en cours comprise, montage, plans faits) :
        tenu à jour à chaque sauvegarde, pour qu'une session coupée par Kaggle compte quand même dans timings_model."""
        anim = self.session["anim_s"] + (time.time() - self.anim_t0 if self.anim_t0 else 0.0)
        return {"id": self.session_id, "phase": self.phase, "total_s": round(time.time() - getattr(self.job, "t0", self.deadline.t0), 1),
                "anim_s": round(anim, 1), "post_s": round(self.session["post_s"], 1), "shots": self.session["shots"]}

    def save_state(self):
        with self.lock:
            st = self.state
            st["rev"] = int(st.get("rev") or 0) + 1
            st["session"] = self.session_id
            st["sessions"] = [x for x in st.get("sessions") or [] if x.get("id") != self.session_id] + \
                [self.session_record()]
            st["files"] = self.carry_files()
            st["warnings"] = list(self.warnings)
            path = self.wpath(STATE)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".part", "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False)
            os.replace(path + ".part", path)
            if "storyboard" in st:
                storyboard.write_json(st["storyboard"], self.wpath("storyboard.json"))

    def check_index(self):
        if any(sh["n"] != i for i, sh in enumerate(self.sb["shots"])):
            raise RuntimeError("storyboard : plans mal numérotés")
        if any(sg["k"] != i for i, sg in enumerate(self.sb["segments"])):
            raise RuntimeError("storyboard : créneaux mal numérotés")

    # ---------------------------------------------------------------- session précédente (phase 2, suite)

    def relay_url(self, url, rel):
        if not PART_NAME.match(rel) or ".." in rel or "//" in rel:
            raise ValueError(f"nom de fichier refusé : {rel!r}")
        return url + ("&" if "?" in url else "?") + "f=" + urllib.parse.quote(rel, safe="/")

    def relay_json(self, url, rel):
        dst = os.path.join(self.tmp, "relais", uuid.uuid4().hex[:8] + ".json")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        self.deps.download(self.relay_url(url, rel), dst, 16 << 20)
        with open(dst, encoding="utf-8") as f:
            return json.load(f)

    def check_previous(self, st, key):
        if not isinstance(st, dict) or st.get("v") != 1 or "storyboard" not in st:
            raise RuntimeError(f"état de la session précédente illisible ({key})")
        if str(st.get("id")) != str(self.p.get("id")):
            raise RuntimeError(f"la session précédente ({key}) est celle d'un autre clip")

    def load_previous(self):
        """État et fichiers de la session précédente : resume (suite) d'abord, sinon images (phase 2). Sortie montée
        de préférence ; si le lien signé est donné, son etat.json (petit) vérifie que la sortie montée est la
        dernière version, sinon tout passe par le relais (4.7, points 5 à 7)."""
        for key in ("resume", "images"):
            ref = self.p.get(key)
            if not isinstance(ref, dict) or not ref.get("kernel"):
                continue
            url = ref.get("url") if isinstance(ref.get("url"), str) and ref.get("url") else None
            d = find_mounted(ref["kernel"], self.deps.input_root, STATE)
            st, remote = None, None
            if d:
                with open(os.path.join(d, STATE), encoding="utf-8") as f:
                    st = json.load(f)
            if st is not None and url:
                try:
                    remote = self.relay_json(url, STATE)
                except Exception as e:
                    log(f"Relais indisponible ({type(e).__name__}) : sortie montée utilisée")
                if remote and (remote.get("session"), remote.get("rev")) != (st.get("session"), st.get("rev")):
                    self.warn(f"sortie montée ({key}) périmée : fichiers relus par le relais signé")
                    st, d = None, None
            if st is not None:
                self.check_previous(st, key)
                miss = 0
                for rel in st.get("files") or []:
                    src, dst = os.path.join(d, rel), self.wpath(rel)
                    if not (PART_NAME.match(rel) and ".." not in rel and "//" not in rel):
                        continue
                    if not os.path.exists(dst):
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        if os.path.isfile(src):
                            shutil.copyfile(src, dst)
                        elif url:  # absent de la sortie montée : relais signé
                            with contextlib.suppress(Exception):
                                self.deps.download(self.relay_url(url, rel), dst, MAX_PART_BYTES)
                    miss += not os.path.exists(dst)
                log(f"Session précédente ({key}) : sortie montée, {len(st.get('files') or [])} fichiers, "
                    f"{miss} manquant(s)")
                return st
            if url:
                st = remote or self.relay_json(url, STATE)
                self.check_previous(st, key)
                for rel in st.get("files") or []:
                    dst = self.wpath(rel)
                    if not (PART_NAME.match(rel) and ".." not in rel and "//" not in rel):
                        continue
                    if not os.path.exists(dst):
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        self.deps.download(self.relay_url(url, rel), dst, MAX_PART_BYTES)
                log(f"Session précédente ({key}) : relais signé, {len(st.get('files') or [])} fichiers")
                return st
            raise RuntimeError(f"sortie de la session précédente introuvable ({key})")
        return None

    def adopt_previous(self, st):
        """Remet un état chargé en cohérence avec les fichiers présents. Suite d'une session qui a échoué (4.7) :
        plans ratés (essais épuisés) refaits avec d'autres graines (+3000) ; après « trop de plans ratés »
        (clip_error « fallback »), tous les plans en repli sont refaits (reprises annulées, créneaux d'origine rendus,
        graines décalées) ; après un échec des contrôles finaux (« final »), montage prudent (coupes franches, AAC,
        débit -30 %)."""
        self.state = st
        for n, r in st["shots"].items():
            if r.get("status") == "done" and not os.path.isfile(self.wpath(r.get("file") or "")):
                self.warn(f"plan {n} : fichier de la session précédente absent, plan refait")
                r["status"] = "todo"
        for w in st.get("warnings") or []:
            if w not in self.warnings:
                self.warnings.append(w)
        err = st.pop("clip_error", None) or {}
        if "storyboard" not in st:
            return
        redo = {int(n) for n, r in st["shots"].items() if r.get("status") == "failed"}
        # plans repris à l'échéance (tail_reuse), jamais essayés : refaits, sauf après un échec des contrôles finaux
        # (l'animation était finie : la suite ne refait que le montage, la reprise reste)
        tail = {int(n) for n, r in st["shots"].items() if r.get("tail") and r.get("status") == "fallback"}
        if err.get("kind") == "final":
            for n in tail:
                st["shots"][str(n)].pop("tail", None)
        else:
            redo |= tail
        if err.get("kind") == "fallback":
            redo |= {int(n) for n in st.get("fallback") or []}
        for n in sorted(redo):
            r = self.rec(n)
            if r.get("status") == "fallback" and not self.undo_reassign(n):
                continue  # reprise impossible à annuler (créneaux modifiés depuis) : gardée
            if r.get("status") == "done":
                with contextlib.suppress(OSError):
                    os.remove(self.wpath(r.get("file") or ""))
            r["old_tries"] = (r.get("old_tries") or []) + (r.get("tries") or [])
            r.update({"status": "todo", "tries": [], "accepted": False,
                      "seed_shift": int(r.get("seed_shift") or 0) + SEED_RESET})
            r.pop("file", None)
            r.pop("tail", None)
            sh = self.shot(n)
            sh["status"] = "todo"
            st["fallback"] = [x for x in st.get("fallback") or [] if x != n]
        if redo:
            self.warn(f"suite : {len(redo)} plan(s) raté(s) ou repris refaits avec d'autres graines")
        if err.get("kind") == "final" or st.get("safe_montage"):
            # gardé dans l'état : une suite au montage prudent finie en sortie partielle le garde pour la suivante
            self.safe_montage = st["safe_montage"] = True
            self.warn("suite après l'échec des contrôles finaux : montage prudent (coupes franches, débit -30 %)")

    # ---------------------------------------------------------------- E1 à E3

    def analyse(self, song_meta):
        """E1 : chronologie (rythme, sections, vers datés, décision karaoké) ; Whisper seulement s'il sert."""
        p, deps = self.p, self.deps
        self.job.start("analyse_audio")
        self.progress("analyse")
        source = p["source"]
        known_fn = getattr(timeline, "_known", None)
        timing_fn = getattr(timeline, "_song_timing", None)
        known = known_fn(p, source) if known_fn else bool(p["lyrics"].strip())
        reused = bool(timing_fn(song_meta)) if (known and timing_fn) else False
        tr = None
        if (known and not reused) or (not known and source == "import"):
            try:
                tr = deps.transcriber(self.aux_device())
            except Exception as e:
                self.warn(f"Whisper indisponible ({type(e).__name__}) : vers estimés, karaoké coupé")
        try:
            tl, info = timeline.build_timeline(self.wav, p, song_meta=song_meta, tr=tr, device=self.aux_device(),
                                               probe={"libass": bool(self.probe.get("libass"))},
                                               tracker=deps.tracker, fallback=deps.fallback)
        finally:
            if tr is not None:
                deps.release(tr)
                tr = None
        lines = timeline.karaoke_lines(tl, p["lyrics"])
        if lines:
            missing = montage.glyph_coverage(lines, translation=self.translation_map())
            if missing:
                timeline.set_karaoke_off(tl, "glyphes_manquants")
                self.warn(f"karaoké coupé : {len(missing)} caractère(s) absent(s) des polices")
        det = info.get("details") or {}
        keep = ("coverage", "shown_ratio", "loop", "ref_med", "timing_from", "rhythm_reason", "language", "votes",
                "reason", "words", "rate", "agree", "error")
        self.state["timeline"] = tl
        self.state["info"] = {"language": info.get("language"), "mix": info.get("mix") or "",
                              "lyrics_source": info.get("lyrics_source"), "publish": info.get("publish"),
                              "details": {k: det[k] for k in keep if k in det}}
        self.job.stop("analyse_audio")

    def shot_rate(self):
        """Rythme prévu du pipeline (s entre deux plans faits) : rythme appris par le Worker (params.shot_rate_s),
        sinon celui de l'ordonnancement prévu avec deux T4 (SHOT_RATE_S), doublé avec un seul GPU."""
        if self.p.get("shot_rate_s"):
            return float(self.p["shot_rate_s"])
        sched = self.p["schedule"] if self.gpus >= 2 else "independent"
        return SHOT_RATE_S[sched] * (2.0 if self.gpus == 1 else 1.0)

    def shot_budget(self):
        """Plafond de plans uniques (4.5) : 7 h au rythme prévu ; un seul notebook : aussi l'échéance de la session."""
        post = POST_PER_MIN_S * self.D / 60.0
        r = self.shot_rate()
        b = (PLAN_CAP_S - T_FIXED_S - post) / r
        if self.phase is None:
            b = min(b, (self.deadline.left() - 900 - post) / r)
        return max(4, int(b))

    def plan(self):
        """E2 : créneaux et réutilisation (cuts.plan) dans le budget de plans uniques."""
        self.job.start("decoupe")
        tl = self.state["timeline"]
        budget = self.shot_budget()
        res = cuts.plan(tl, budget=budget, max_share=REUSE_SHARE)
        if res["reuse"].get("over_budget") and self.D > 360:
            alt = cuts.plan(tl, budget=budget, max_share=REUSE_SHARE_LONG)
            if len(alt["shots"]) < len(res["shots"]):
                res = alt
                self.state["max_share"] = REUSE_SHARE_LONG
                self.warn("chanson longue : part de créneaux repris relevée à 45 %")
        log("Découpe :", res["reuse"])
        self.state["budget"] = budget
        self.job.stop("decoupe")
        return res

    def make_storyboard(self, plan, song_meta):
        """E3 : storyboard (Ministral, ou le LLM des essais)."""
        p = self.p
        self.job.start("storyboard")
        self.progress("storyboard")
        info = self.state["info"]
        sm = {"caption": p["caption"] or (song_meta or {}).get("caption") or "", "language": info.get("language"),
              "translation": p["translation"], "title": p["title"]}
        pub = info.get("publish") or {}
        if pub.get("lyrics_transcribed"):
            sm["lyrics_transcribed"] = pub["lyrics_transcribed"]
        n_keys = len(plan["shots"])

        def on_section(i, total):
            self.progress("storyboard")
            self.progress_drain(2.0)
            if self.stop_reason == "arret":
                raise storyboard.Stop("arret")
            if self.phase in (None, 1):
                need = (total - i) * SECTION_EST_S + self.keys_estimate(n_keys)
                if self.deadline.left() < need:
                    return "gabarit"
            return None
        try:
            sb = storyboard.make(p, self.state["timeline"], plan["segments"], plan["shots"], song_meta=sm,
                                 seed=self.state["seed"], llm=self.deps.llm(), on_section=on_section)
        except storyboard.Stop:
            raise Stop("arret") from None
        self.diag["vram_after_llm"] = self.deps.vram_apps() if hasattr(self.deps, "vram_apps") else None
        if (sb.get("stats") or {}).get("template_sections"):
            self.warn(f"échéance proche : {sb['stats']['template_sections']} section(s) du storyboard sans LLM")
        self.state["storyboard"] = sb
        self.state["reuse"] = plan["reuse"]
        for sh in sb["shots"]:
            self.state["shots"][str(sh["n"])] = {"status": "todo", "tries": []}
        self.check_index()
        if (sb.get("stats") or {}).get("degraded"):
            self.warn("storyboard de secours (LLM indisponible ou réponse inutilisable)")
        self.save_state()
        self.job.stop("storyboard")

    # ---------------------------------------------------------------- serveurs ComfyUI

    def link_models(self, need_keys, need_anim):
        """Poids de la phase reliés, et copiés sur le disque local (D14) avec RIFE et FILM pour l'animation."""
        req = (list(comfy.WEIGHTS["images"]) if need_keys else []) + \
              (list(comfy.WEIGHTS["animation"]) if need_anim else [])
        extra = [video.RIFE, video.FILM] if need_anim else []
        self.job.start("poids")
        missing = self.deps.link_models(req, copy=req + extra)
        self.job.stop("poids")
        w = getattr(self.deps, "weights", None)
        if w:
            self.diag["weights"] = dict(w)
        if missing:
            raise RuntimeError(f"poids absents des entrées du notebook : {', '.join(missing)}")
        if need_anim:
            self.film = bool(self.deps.available(video.FILM))
            self.rife = video.RIFE if self.deps.available(video.RIFE) else (video.FILM if self.film else None)
            if self.rife is None and "minterpolate" in (self.probe.get("missing") or []):
                raise RuntimeError("aucune interpolation possible (ni RIFE, ni FILM, ni minterpolate)")
            if self.rife != video.RIFE:
                self.warn(f"RIFE absent : interpolation par {'FILM' if self.rife else 'minterpolate (CPU)'}")

    def start_sampler(self):
        """Relevé des ressources dès le début du job (phases nommées : analyse, storyboard, images, animation,
        montage) ; les serveurs ComfyUI y sont ajoutés à leur démarrage."""
        if self.sampler is not None:
            return
        try:
            self.sampler = self.deps.sampler([])
            self.sampler.__enter__()
        except Exception as e:
            log(f"Relevé des ressources indisponible ({type(e).__name__})")
            self.sampler = None

    def stop_sampler(self):
        if self.sampler is None:
            return
        try:
            self.sampler.__exit__(None, None, None)
            if self.state is not None:
                self.state.setdefault("resources", {})[f"session_{self.session_id}"] = self.sampler.report()
        except Exception as e:
            log(f"Relevé des ressources : {type(e).__name__}")
        self.sampler = None

    def start_servers(self):
        if self.servers:
            return
        n = 2 if self.gpus >= 2 else 1
        work = os.path.join(self.tmp, "comfy")
        self.servers = [self.deps.server(g, self.deps.ports[g], work) for g in range(n)]
        for s in self.servers:
            s.start(self.deps.server_flags())
        for s in self.servers:
            log(f"ComfyUI GPU {s.gpu} prêt en {s.wait_ready(self.deps.ready_timeout)} s")
        for rid in list(self.state["refs"]):  # fiches d'une session précédente : dans l'entrée de chaque serveur
            if self.ref_ok(rid):
                comfy.share(self.wpath(self.state["refs"][rid]["file"]), self.servers, ref_name(rid))
        if self.sampler is not None and isinstance(getattr(self.sampler, "servers", None), list):
            self.sampler.servers[:] = self.servers

    def stop_servers(self):
        """Serveurs arrêtés ; leurs journaux (temps par graphe, déchargements) copiés dans clip/journaux/."""
        for s in self.servers:
            try:
                s.stop()
            except Exception as e:
                log(f"Arrêt de ComfyUI (GPU {s.gpu}) : {type(e).__name__}")
            with contextlib.suppress(Exception):
                s.save_log(self.wpath("clip/journaux"))
        if self.sampler is not None and isinstance(getattr(self.sampler, "servers", None), list):
            self.sampler.servers[:] = []
        self.servers = []

    def revive(self, s):
        """Redémarre une fois un serveur arrêté ou en erreur répétée (journal gardé) ; vrai s'il répond à nouveau."""
        with self.lock:
            if s.gpu in self.revived:
                return False
            self.revived.add(s.gpu)
        self.warn(f"ComfyUI (GPU {s.gpu}) redémarré après des erreurs")
        try:
            with contextlib.suppress(Exception):
                s.stop()
            with contextlib.suppress(Exception):
                s.save_log(self.wpath("clip/journaux"))
            s.start(self.deps.server_flags())
            log(f"ComfyUI GPU {s.gpu} de nouveau prêt en {s.wait_ready(self.deps.ready_timeout)} s")
            for rid in list(self.state["refs"]):
                if self.ref_ok(rid):
                    comfy.share(self.wpath(self.state["refs"][rid]["file"]), [s], ref_name(rid))
            with self.lock:
                self.srv_errs[s.gpu] = 0
            return True
        except Exception as e:
            log(f"Redémarrage de ComfyUI (GPU {s.gpu}) impossible : {type(e).__name__}: {str(e)[:200]}")
            return False

    def server_error(self, s, err):
        """Erreur ComfyUI sur le serveur s (2.8, R15) : compte les erreurs de suite du serveur. Serveur arrêté, ou
        trois erreurs de suite : redémarré une fois ("revived"), sinon ServerDown (ses travaux vont à l'autre GPU).
        None : erreur ordinaire, à traiter comme un essai raté."""
        dead = s.proc is not None and s.proc.poll() is not None
        with self.lock:
            c = self.srv_errs[s.gpu] = self.srv_errs.get(s.gpu, 0) + 1
        if not dead and c < 3:
            return None
        if self.revive(s):
            return "revived"
        with self.lock:
            self.dead.add(s.gpu)
        raise ServerDown(f"ComfyUI (GPU {s.gpu}) inutilisable : {str(err)[:300]}")

    def server_ok(self, s):
        with self.lock:
            self.srv_errs[s.gpu] = 0

    def encode_texts(self, server, kind, texts):
        """{clé: texte} -> {clé: nom de conditionnement dans models/embeddings} ; un seul chargement de l'encodeur,
        textes identiques encodés une fois."""
        uniq, alias = {}, {}
        for k, t in texts.items():
            h = "h" + hashlib.sha1(t.encode("utf-8")).hexdigest()[:16]
            uniq[h], alias[k] = t, h
        if not uniq:
            return {}
        prefix = f"tc_{kind}_{self.session_id}_{self.next_seq()}"
        t0 = time.time()
        server.run(video.text_cond_graph(uniq, kind, prefix), timeout=self.deps.graph_timeout)
        names = comfy.take_conds(server, prefix, list(uniq), "embeddings")
        log(f"Textes {kind} encodés : {len(uniq)} en {time.time() - t0:.1f} s")
        return {k: names[h] for k, h in alias.items()}

    def parallel(self, items, fn):
        """Répartit `items` entre les serveurs en service (file commune) : fn(serveur, élément). Arrêt demandé : plus
        rien n'est lancé. Serveur mis de côté (ServerDown) : son élément revient dans la file pour l'autre. Première
        autre erreur relancée ; RuntimeError si plus aucun serveur n'est utilisable."""
        todo, errors = deque(items), []

        def worker(s):
            while True:
                self.progress_drain(0.5)
                with self.lock:
                    if not todo or errors or self.stop_reason or s.gpu in self.dead:
                        return
                    it = todo.popleft()
                try:
                    fn(s, it)
                except ServerDown as e:
                    log(str(e))
                    with self.lock:
                        todo.appendleft(it)
                        self.dead.add(s.gpu)
                    return
                except BaseException as e:  # noqa: BLE001 - relancée dans le fil principal
                    traceback.print_exc()
                    with self.lock:
                        errors.append(e)
                    return
        while todo and not errors and not self.stop_reason:
            live = self.live_servers()
            if not live:
                raise RuntimeError("aucun serveur ComfyUI utilisable")
            ts = [threading.Thread(target=worker, args=(s,), daemon=True) for s in live]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        if errors:
            raise errors[0]

    # ---------------------------------------------------------------- E4, E5 : fiches et images clés

    def flux(self, s, cond, w, h, seed, refs, prefix):
        files = s.run(video.keyframe_graph_c(cond, w, h, seed, refs=refs, prefix=prefix),
                      timeout=self.deps.graph_timeout)
        out = files.get("save") or []
        if not out:
            raise comfy.ComfyError("aucune image produite")
        return out[0]

    def flux_try(self, s, *args):
        """Une image FLUX : chemin du PNG, ou None après une ComfyError ordinaire (essai raté) ; serveur arrêté ou en
        erreur répétée : redémarré une fois, sinon ServerDown."""
        t0 = time.time()
        try:
            png = self.flux(s, *args)
        except comfy.ComfyError as e:
            log(f"Erreur ComfyUI (image, GPU {s.gpu}) : {str(e)[:300]}")
            self.server_error(s, e)
            return None
        self.server_ok(s)
        self.stage_time("image", time.time() - t0)
        return png

    def make_ref(self, s, r, conds):
        """Fiche de référence : contrôle numérique, nouvelle graine (+1000) une fois, sinon fiche abandonnée (les
        plans s'en passent) ; une erreur ComfyUI compte comme un essai raté. Copiée dans l'entrée des deux serveurs."""
        rid = r["id"]
        if self.stop_reason:
            return
        deps_ = list(r.get("refs") or [])
        if any(not self.ref_ok(x) for x in deps_):
            with self.lock:
                self.state["refs"][rid] = {"ok": False, "problems": ["fiche de départ absente"]}
            self.warn(f"fiche {rid} abandonnée (fiche de départ absente)")
            return
        last = None
        for t, seed in enumerate((r["seed"], r["seed"] + SEED_RETRY)):
            png = self.flux_try(s, conds[f"r_{rid}"], r["w"], r["h"], seed, [ref_name(x) for x in deps_],
                                f"refs/{rid}_{self.next_seq()}")
            if png is None:
                continue
            q = clip_qa.check_keyframe(png)
            if last:
                os.remove(last[0])
            last = (png, seed, q)
            if q["pass"]:
                break
        if last is None:
            with self.lock:
                self.state["refs"][rid] = {"ok": False, "problems": ["erreur ComfyUI"]}
            self.warn(f"fiche {rid} abandonnée (erreurs ComfyUI)")
            return
        png, seed, q = last
        rec = {"ok": q["pass"], "seed": seed, "problems": q["problems"]}
        if q["pass"]:
            rel = f"{REFS_DIR}/{rid}.png"
            os.makedirs(os.path.dirname(self.wpath(rel)), exist_ok=True)
            shutil.move(png, self.wpath(rel))
            rec["file"] = rel
            comfy.share(self.wpath(rel), self.servers, ref_name(rid))
        else:
            os.remove(png)
            self.warn(f"fiche {rid} abandonnée : {'; '.join(q['problems'])}")
        with self.lock:
            self.state["refs"][rid] = rec

    def keys_estimate(self, n_keys):
        """Durée prévue des images clés de la phase 1 (deux serveurs), démarrage compris (échéance, R6)."""
        return PHASE1_FIXED_S + KEY_EST_S * n_keys / max(1, min(2, self.gpus or 1))

    def make_key(self, s, sh, conds, total):
        """Image clé : graine du plan, puis +1000, puis prompt de secours (lieu seul) ; contrôle numérique. Une erreur
        ComfyUI compte comme un essai raté ; après trois essais sans image, plan sans image clé (la phase 2 part de
        la plaque du lieu de secours, ou reprend un plan voisin). Échéance proche ou arrêt demandé : pas lancée."""
        n = sh["n"]
        if self.stop_reason:
            return
        if self.deadline.left() < KEY_EST_S:
            with self.lock:
                self.keys_skipped += 1
            return
        w, h = self.sb["key_size"]
        tries = [("main", f"k{n:03d}", sh["seed"], sh.get("refs") or []),
                 ("retry", f"k{n:03d}", sh["seed"] + SEED_RETRY, sh.get("refs") or []),
                 ("backup", f"b{n:03d}", sh["seed"] + SEED_BACKUP, sh["backup"].get("refs") or [])]
        last, errors = None, 0
        for kind, ck, seed, refs in tries:
            png = self.flux_try(s, conds[ck], w, h, seed, [ref_name(x) for x in refs if self.ref_ok(x)],
                                f"keys/k{n:03d}_{self.next_seq()}")
            if png is None:
                errors += 1
                continue
            q = clip_qa.check_keyframe(png)
            if last:
                os.remove(last[0])
            last = (png, seed, kind, q)
            if q["pass"]:
                break
        if last is None:
            self.warn(f"image clé {n} impossible ({errors} erreur(s) ComfyUI)")
            with self.lock:
                self.state["keys"][str(n)] = {"file": None, "failed": True, "problems": ["erreur ComfyUI"]}
                self.save_state()
            return
        png, seed, kind, q = last
        rel = sh["files"]["key"]
        os.makedirs(os.path.dirname(self.wpath(rel)), exist_ok=True)
        shutil.move(png, self.wpath(rel))
        preview = self.make_preview(n, rel)
        if not q["pass"]:
            self.warn(f"image clé {n} gardée malgré les contrôles : {'; '.join(q['problems'])}")
        elif kind == "backup":
            self.warn(f"image clé {n} : prompt de secours")
        with self.lock:
            self.state["keys"][str(n)] = {"file": rel, "seed": seed, "kind": kind, "pass": q["pass"],
                                          "problems": q["problems"], "preview": preview}
            self.keys_done += 1
            done = self.keys_done
            self.save_state()
        self.progress("images", done, total)

    def make_preview(self, n, rel):
        """Aperçu JPEG de l'image clé pour le site (640 px de large au plus, qualité 80, ~60 Ko au lieu de ~1,5 Mo),
        clip/cles/apercu_NNN.jpg ; le PNG reste pour Wan et la planche. None si impossible."""
        dst = f"{KEYS_DIR}/apercu_{n:03d}.jpg"
        try:
            from PIL import Image
            with Image.open(self.wpath(rel)) as im:
                im = im.convert("RGB")
                if im.width > PREVIEW_W:
                    im = im.resize((PREVIEW_W, max(1, round(im.height * PREVIEW_W / im.width))), Image.LANCZOS)
                im.save(self.wpath(dst), "JPEG", quality=80, optimize=True, progressive=True)
            return dst
        except Exception as e:
            log(f"aperçu de l'image clé {n} impossible ({type(e).__name__})")
            return None

    def keys_sheet(self):
        items = [{"path": self.wpath(r["file"]), "label": rid} for rid, r in sorted(self.state["refs"].items())
                 if r.get("file") and os.path.isfile(self.wpath(r["file"]))]
        items += [{"path": self.wpath(self.state["keys"][str(sh["n"])]["file"]), "label": str(sh["n"])}
                  for sh in self.live() if self.key_ok(sh["n"])]
        if not items:
            return None
        try:
            clip_qa.image_sheet(items, self.wpath("planche_cles.png"))
            return "planche_cles.png"
        except Exception as e:
            self.warn(f"planche des images clés impossible ({type(e).__name__})")
            return None

    def renumber_keys(self, shots_todo):
        """Fiche abandonnée en E5 : make_key ne donne à FLUX que les fiches réussies, les suivantes remontent d'un
        rang. Les prompts des plans concernés (image clé, secours) sont recalculés sans elle et réencodés (petit 2e
        lot Qwen), pour que « image N » désigne bien la N-ième image donnée. {} si aucune fiche ne manque ; erreur
        d'encodage : prompts d'origine gardés."""
        sb = self.sb
        bible, style, fmt = sb.get("bible") or {}, sb.get("visual_style"), sb.get("format")
        avail = {r["id"] for r in sb.get("refs") or [] if self.ref_ok(r["id"])}
        texts = {}
        for sh in shots_todo:
            n = sh["n"]
            if any(x not in avail for x in sh.get("refs") or []):
                src = {"n": n, "chars": sh.get("chars") or [], "place": sh.get("place"), "size": sh.get("size"),
                       "image": (sh.get("text") or {}).get("image") or ""}
                texts[f"k{n:03d}"] = storyboard.keyframe_prompt(src, bible, style, fmt, avail)[0]
            if any(x not in avail for x in sh["backup"].get("refs") or []):
                fb = storyboard.fallback_shot({"n": n, "place": sh.get("place")}, bible)
                texts[f"b{n:03d}"] = storyboard.keyframe_prompt(fb, bible, style, fmt, avail)[0]
        if not texts or self.stop_reason:
            return {}
        s = (self.live_servers() or self.servers)[0]
        s.free()  # FLUX déchargé avant Qwen3-4B
        try:
            conds = self.encode_texts(s, "flux2", texts)
        except comfy.ComfyError as e:
            self.warn(f"prompts sans les fiches abandonnées non encodés ({str(e)[:120]})")
            return {}
        finally:
            s.free()
        log(f"Fiche(s) abandonnée(s) : {len(texts)} prompt(s) d'image clé renumérotés")
        return conds

    def make_images(self):
        """E4 + E5 : un seul lot de textes FLUX (fiches, images clés, secours), fiches (corps et lieux, puis visages)
        puis images clés sur les deux serveurs."""
        self.job.start("images_cles")
        self.progress("images")
        sb = self.sb
        refs_todo = [r for r in sb.get("refs") or [] if r["id"] not in self.state["refs"]]
        shots_todo = [sh for sh in self.live() if not self.key_ok(sh["n"])]
        texts = {f"r_{r['id']}": r["prompt"] for r in refs_todo}
        for sh in shots_todo:
            texts[f"k{sh['n']:03d}"] = sh["image_prompt"]
            texts[f"b{sh['n']:03d}"] = sh["backup"]["image_prompt"]
        with self.phase_sampler("images"):
            conds = self.encode_texts(self.servers[0], "flux2", texts) if texts else {}
            self.servers[0].free()  # Qwen3-4B déchargé avant FLUX
            self.keys_done = 0
            for group in ([r for r in refs_todo if r["kind"] != "character_face"],
                          [r for r in refs_todo if r["kind"] == "character_face"]):
                self.parallel(group, lambda s, r: self.make_ref(s, r, conds))
            conds.update(self.renumber_keys(shots_todo))
            self.parallel(shots_todo, lambda s, sh: self.make_key(s, sh, conds, len(shots_todo)))
        if self.keys_skipped:
            self.warn(f"échéance proche : {self.keys_skipped} image(s) clé(s) non faites (plaque du lieu ou plan voisin "
                      "en phase 2)")
        self.keys_sheet()
        self.save_state()
        self.job.stop("images_cles")

    # ---------------------------------------------------------------- E6, E7 : animation

    def start_estimate(self):
        """Durée d'un plan, du début de l'étage 0 au plan contrôlé (x 1,3), plus le montage (4.7, point 2). Sans
        mesure : un plan dure le rythme prévu fois le nombre de serveurs (deux plans en parallèle)."""
        lat = self.state.get("latency") or []
        r = statistics.median(lat[-8:]) if lat else max(1, len(self.live_servers()) or 1) * self.shot_rate()
        return 1.3 * r + self.post_estimate()

    def versions(self):
        """Nombre de versions du clip à monter : deux avec le karaoké (avec et sans paroles), sinon une."""
        tl = (self.state or {}).get("timeline")
        if not tl or not self.probe.get("libass"):
            return 1
        try:
            return 2 if timeline.karaoke_lines(tl, self.p["lyrics"]) else 1
        except Exception:
            return 1

    def post_estimate(self, versions=None):
        """Montage (chaque version est une passe complète) et contrôles : POST_PER_MIN_S par minute et par version."""
        v = self.versions() if versions is None else versions
        return POST_PER_MIN_S * self.D / 60.0 * v + 60.0

    def rate(self):
        """Rythme mesuré du pipeline (s entre deux plans terminés). Écarts pris tous les k plans, divisés par k
        (k = serveurs vivants) : deux serveurs indépendants en phase finissent leurs plans par paires (T, T+57 s,
        T+823 s…), et la médiane des écarts voisins vaudrait 57 s un plan sur deux."""
        k = max(1, len(self.live_servers()))
        t = self.done_times[-(8 + k):]
        if len(t) >= max(3, k + 1):
            return max(1.0, statistics.median((b - a) / k for a, b in zip(t, t[k:])))
        lat = self.state.get("latency") or []
        return max(1.0, statistics.median(lat[-8:]) / max(1, len(self.live_servers()))) if lat else self.shot_rate()

    def anim_order(self, todo):
        """Plans réutilisables (refrain 1) d'abord, puis l'ordre chronologique."""
        segs = self.sb["segments"]

        def first(n):
            return min((segs[k]["f0"] for k in self.shot(n)["segments"]), default=0)
        return sorted(todo, key=lambda n: (not self.shot(n).get("reusable"), first(n), n))

    def plate_ok(self, n):
        """Plaque du lieu de secours du plan disponible (fiche « place » réussie)."""
        place = (self.shot(n).get("backup") or {}).get("place")
        return bool(place) and self.ref_ok(place)

    def start_ok(self, n, backup):
        """Une image de départ existe pour cet essai : image clé du plan, ou plaque du lieu pour le secours."""
        return self.key_ok(n) or (backup and self.plate_ok(n))

    def start_image(self, n, backup):
        """Image de départ de Wan à la taille de la vidéo (Lanczos, 2.6). Plan de secours : plaque du lieu de
        secours si elle existe (pas de FLUX dans la phase 2), sinon l'image clé du plan."""
        sb = self.sb
        place = (self.shot(n).get("backup") or {}).get("place")
        if backup and self.plate_ok(n):
            src, tag = self.wpath(self.state["refs"][place]["file"]), "b"
        elif self.key_ok(n):
            src, tag = self.wpath(self.state["keys"][str(n)]["file"]), ""
        else:
            raise RuntimeError(f"plan {n} : aucune image de départ")
        dst = os.path.join(self.tmp, "depart", f"{n:03d}{tag}.png")
        if not os.path.isfile(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            w, h = sb["video_size"]
            video.prepare_start_image(src, dst, w, h, gray=bool(sb.get("key_gray")))
        return dst

    def wan_seed(self, n):
        """Graine Wan de base du plan : celle du storyboard, décalée une fois pour toutes (state["wan_shift"]) quand
        une phase 2 repart des images clés sans aucun essai avec une autre graine que la phase 1 (« Réessayer » avec
        une nouvelle graine) ; une suite garde le décalage de la session reprise."""
        st = self.state
        if "wan_shift" not in st:
            fresh = not any(r.get("tries") for r in st["shots"].values())
            st["wan_shift"] = int(self.p["seed"]) - int(st["seed"]) if fresh else 0
            if st["wan_shift"]:
                log(f"Nouvelle graine pour l'animation : décalage {st['wan_shift']}")
        return int(self.shot(n)["seed"]) + int(st["wan_shift"]) + int(self.rec(n).get("seed_shift") or 0)

    def first_try(self, n):
        """Premier essai de cette session : graine du plan, ou suite des essais d'une session précédente. Sans image
        clé : directement le plan de secours sur la plaque du lieu. None : plan repris d'un voisin."""
        tries = self.rec(n)["tries"]
        if not tries:
            spec = {"n": n, "mode": "main", "seed": self.wan_seed(n), "rife": self.rife}
        elif any(t["mode"] == "backup" for t in tries):
            spec = {"n": n, "mode": "backup", "seed": self.wan_seed(n) + SEED_BACKUP + SEED_RETRY, "rife": self.rife}
        else:
            spec = self.next_try(n, tries[-1])
        if spec is not None and spec["mode"] != "backup" and not self.key_ok(n) and self.plate_ok(n):
            spec = {"n": n, "mode": "backup", "seed": self.wan_seed(n) + SEED_BACKUP, "rife": self.rife}
        return spec

    def next_try(self, n, last):
        """Après un échec (2.8) : graine + 1000 (une fois) ; deuxième échec -> reprise d'un plan voisin dans les
        plafonds, sinon plan de secours. Les essais « reinterp » (réinterpolation sur CPU d'un plan coupé, sans GPU)
        ne comptent pas. None : plan repris."""
        wan = [t for t in self.rec(n)["tries"] if t.get("mode") != "reinterp"]
        if len(wan) <= 1:
            return {"n": n, "mode": "main", "seed": self.wan_seed(n) + SEED_RETRY, "rife": self.rife}
        if self.reassign(n):
            self.drop_best(n)
            return None
        return {"n": n, "mode": "backup", "seed": self.wan_seed(n) + SEED_BACKUP, "rife": self.rife}

    def make_item(self, spec):
        n = spec["n"]
        sh = self.shot(n)
        backup = spec["mode"] == "backup"
        key_kind = (self.state["keys"].get(str(n)) or {}).get("kind")
        cond = self.wan[f"{'n' if backup or key_kind == 'backup' else 'm'}{n:03d}"]
        self.seq += 1
        return dict(spec, frames_src=int(sh["frames_src"]),
                    camera=(sh["backup"].get("camera") if backup else sh.get("camera")), cond=cond,
                    start=self.start_image(n, backup), tag=f"p{n:03d}_{spec['mode'][0]}{self.seq}", t0=time.time())

    def skip(self, n):
        sh = self.shot(n)
        return bool(sh.get("dropped") or not sh.get("segments")) or \
            self.rec(n).get("status") in ("done", "fallback", "failed")

    def next_item(self):
        """Prochain plan à lancer (fils de l'animation), ou None : plus rien, arrêt demandé, échéance, bascule."""
        self.progress_drain(0.5)  # ordre d'arrêt du site lu avant de lancer un plan
        while True:
            with self.lock:
                if self.halt.is_set() or self.stop_reason or self.switch:
                    return None
                while self.pending and self.skip(self.pending[0]["n"]):
                    self.pending.popleft()
                if self.pending:
                    if not self.deadline.can_start(self.start_estimate()):
                        if self.tail_reuse():
                            continue  # plans restants repris d'un voisin : montage dans cette session
                        self.stop_reason = "echeance"
                        log(f"Échéance interne : arrêt propre ({self.deadline.left() / 60:.0f} min avant l'arrêt)")
                        return None
                    item = self.make_item(self.pending.popleft())
                    self.inflight[item["n"]] = item
                    return item
                if not self.inflight:
                    return None
            time.sleep(0.05)

    def tail_reuse(self):
        """Échéance (4.7) en fin d'animation : les plans en file, pas encore lancés (souvent le plan culminant, que
        maybe_degrade ne convertit jamais, ou la reprise d'un essai raté), reprennent un plan voisin comme dans
        resolve_failed, pour monter le clip dans cette session au lieu d'une sortie partielle. Seulement s'il reste
        le temps du montage et si les plans en repli restent sous FALLBACK_MAX même si les plans en cours y finissent
        tous (sinon ClipError plus tard, alors qu'une sortie partielle se reprend). Vrai si tous sont repris.
        Même ordre que next_try, attempt_failed et resolve_failed : reprise dans la part de la découpe, sinon le
        meilleur essai déjà fait (self.best), sinon reprise relevée, puis sans plafonds. Tout ou rien : si un plan ne
        peut pas être repris, l'état est rendu tel quel (sortie partielle, la suite génère ces plans). Les plans repris
        sont marqués « tail » : si la session finit quand même en sortie partielle, la suite les refait."""
        ns = sorted({it["n"] for it in self.pending if not self.skip(it["n"])})
        total = len(self.live()) + sum(1 for n in self.state["fallback"] if self.shot(n).get("dropped"))
        if not ns or self.deadline.left() < self.post_estimate() or \
                len(set(self.state["fallback"]) | set(ns) | set(self.inflight)) > FALLBACK_MAX * max(1, total):
            return False
        snap = copy.deepcopy(self.state)
        moved, accept = [], []
        for n in ns:
            if self.reassign(n, quiet=True):
                moved.append(n)
            elif self.best_fits(n):
                accept.append(n)
            elif self.reassign(n, max_share=REUSE_SHARE_LONG, quiet=True) or self.reassign(n, caps=False, quiet=True):
                moved.append(n)
            else:
                for k in [k for k in self.state if k not in snap]:
                    del self.state[k]
                self.state.update(snap)  # en place, sans fenêtre où « storyboard » manque
                return False
        for n in moved:
            self.rec(n)["tail"] = True
            self.drop_best(n)
            self.warn(f"échéance : plan {n} pas lancé, créneaux repris d'un plan voisin")
        for n in accept:  # en vol jusqu'à leur shot_done : maybe_degrade (checkpoint) ne les convertit pas
            self.inflight[n] = self.best[n]["item"]
        for n in accept:
            b = self.best.pop(n)
            self.warn(f"échéance : plan {n} gardé avec un soupçon : {'; '.join(b['q'].get('suspect') or [])[:200]}")
            self.shot_done(b["item"], b["path"], b["q"], accepted=True)
        return True

    def requeue(self, item):
        """Remet un plan en tête de file sans compter d'essai (bascule d'ordonnancement)."""
        self.cleanup_item(item)
        with self.lock:
            self.inflight.pop(item["n"], None)
            self.pending.appendleft({k: item[k] for k in ("n", "mode", "seed", "rife")})

    def cleanup_item(self, item):
        for key, dest in (("latent", item.get("latent_srv")), ("pos", "embeddings")):
            if item.get(key) and dest is not None:
                comfy.discard(item.pop(key), dest)

    def put(self, q, item):
        while True:
            try:
                q.put(item, timeout=0.2)
                return True
            except queue.Full:
                if self.halt.is_set():
                    return False

    def get(self, q):
        while True:
            try:
                return q.get(timeout=0.2)
            except queue.Empty:
                if self.halt.is_set():
                    return None

    def threads(self, fns):
        def wrap(fn):
            def go():
                try:
                    fn()
                except BaseException as e:  # noqa: BLE001 - relancée dans le fil principal
                    traceback.print_exc()
                    with self.lock:
                        self.fatal.append(e)
                    self.halt.set()
            return go
        ts = [threading.Thread(target=wrap(f), daemon=True) for f in fns]
        for t in ts:
            t.start()
        for t in ts:
            t.join()

    def remove_input(self, s, name):
        try:
            os.remove(os.path.join(s.inp, name))
        except OSError:
            pass

    def stage_high(self, s0, s1, item):
        """Étage 0 (GPU 0) : encodage de l'image de départ et étapes [0, 2) de l'expert fort ; latent déplacé à la
        racine de l'entrée du GPU 1, conditionnement positif dans models/embeddings."""
        w, h = self.sb["video_size"]
        img = s0.put_image(item["start"], f"{item['tag']}.png")
        prefix = f"hi/{item['tag']}"
        try:
            files = s0.run(video.wan_high_graph(img, item["cond"], w, h, item["frames_src"], item["seed"], prefix),
                           timeout=self.deps.graph_timeout)
        finally:
            self.remove_input(s0, img)
        lat, pos = (files.get("sl") or [None])[0], comfy.find_conds(s0, f"{prefix}/pos")
        if not lat or not pos:
            raise comfy.ComfyError("étage 0 : latent ou conditionnement absent")
        item["latent"], item["latent_srv"] = comfy.take(lat, s1), s1
        item["pos"] = comfy.take(pos[-1], "embeddings")
        return item

    def stage_low(self, s1, item):
        """Étage 1 (GPU 1) : étapes [2, 4) de l'expert faible, décodage tuilé, interpolation x2 -> PNG à 32 i/s."""
        g = video.wan_low_graph(item["latent"], item["pos"], None, item["seed"], f"lo/{item['tag']}",
                                interp=INTERP if item["rife"] else 1, rife=item["rife"] or video.RIFE,
                                tiled=video.TILED_DECODE)
        try:
            files = s1.run(g, timeout=self.deps.graph_timeout)
        finally:
            self.cleanup_item(item)
        return files.get("save") or []

    def stage_full(self, s, item):
        """Plan complet sur un serveur (ordonnancement « independent ») avec le prompt Wan déjà encodé."""
        w, h = self.sb["video_size"]
        img = s.put_image(item["start"], f"{item['tag']}.png")
        g = video.i2v_graph(img, "", w, h, item["frames_src"], item["seed"], prefix=f"full/{item['tag']}",
                            cond_pos=item["cond"], interp=INTERP if item["rife"] else 1,
                            rife=item["rife"] or video.RIFE, tiled=video.TILED_DECODE)
        try:
            files = s.run(g, timeout=self.deps.graph_timeout)
        finally:
            self.remove_input(s, img)
        return files.get("save") or []

    def comfy_failed(self, stage, item, err, server):
        """Erreur ComfyUI (2.8, R15). Serveur arrêté ou trois erreurs de suite sur lui : redémarré une fois (plan
        remis en file sans compter d'essai), sinon mis de côté et ses plans vont à l'autre GPU ("dead" ; erreur du
        job s'il n'en reste aucun). Deux erreurs de suite sur un étage « experts » : bascule sur des serveurs
        indépendants. Sinon : essai raté du plan (graine suivante, reprise d'un voisin, secours, puis plan raté)."""
        self.cleanup_item(item)
        log(f"Erreur ComfyUI ({stage}, plan {item['n']}, GPU {server.gpu}) : {str(err)[:300]}")
        try:
            revived = self.server_error(server, err) == "revived"
        except ServerDown as e:
            log(str(e))
            self.requeue(item)
            if not self.live_servers():
                raise RuntimeError(f"aucun serveur ComfyUI utilisable : {str(err)[:300]}") from None
            return "dead"
        if revived:
            self.requeue(item)
            return None
        with self.lock:
            self.errs[stage] += 1
            count = self.errs[stage]
        if stage in ("hi", "lo") and count >= 2:
            self.switch = True
            self.requeue(item)
            return None
        self.attempt_failed(item, {"pass": False, "problems": [f"erreur ComfyUI : {str(err)[:200]}"],
                                   "suspect": [], "cut_inside": False})
        return None

    def run_experts(self):
        """Pipeline à deux étages : GPU 0 (expert fort) -> fichiers -> GPU 1 (expert faible, décodage, RIFE)."""
        s0, s1 = self.servers[0], self.servers[1]
        q = queue.Queue(maxsize=1)

        def stage0():
            try:
                while True:
                    item = self.next_item()
                    if item is None:
                        break
                    try:
                        t0 = time.time()
                        item = self.stage_high(s0, s1, item)
                        self.stage_time("hi", time.time() - t0)
                        self.errs["hi"] = 0
                        self.server_ok(s0)
                    except comfy.ComfyError as e:
                        if self.comfy_failed("hi", item, e, s0) == "dead":
                            self.switch = True
                            break
                        continue
                    if not self.put(q, item):
                        self.requeue(item)
                        break
            finally:
                self.put(q, None)

        def stage1():
            while True:
                item = self.get(q)
                if item is None:
                    return
                if self.switch or self.halt.is_set():
                    self.requeue(item)
                    continue
                try:
                    t0 = time.time()
                    frames = self.stage_low(s1, item)
                    self.stage_time("lo", time.time() - t0)
                    self.errs["lo"] = 0
                    self.server_ok(s1)
                except comfy.ComfyError as e:
                    if self.comfy_failed("lo", item, e, s1) == "dead":
                        self.switch = True
                    continue
                self.post_shot(item, frames)
        self.threads([stage0, stage1])

    def run_independent(self):
        """Repli (et défaut avant la mesure du banc M3) : chaque serveur fait des plans complets."""
        def worker(s):
            def go():
                while s.gpu not in self.dead:
                    item = self.next_item()
                    if item is None:
                        return
                    try:
                        t0 = time.time()
                        frames = self.stage_full(s, item)
                        self.stage_time("full", time.time() - t0)
                        self.errs["full"] = 0
                        self.server_ok(s)
                    except comfy.ComfyError as e:
                        if self.comfy_failed("full", item, e, s) == "dead":
                            return
                        continue
                    self.post_shot(item, frames)
            return go
        self.threads([worker(s) for s in self.live_servers()])

    def post_shot(self, item, frames):
        """E7 : PNG -> MP4 (5.1), contrôles du plan (2.8) ; plan sauvegardé ou essai suivant. Coupe dans le plan sans
        autre défaut : images d'origine (une sur deux) réinterpolées sur CPU avec détection de scène (essai
        « reinterp », 2.8 point 2 : la coupe reste nette au lieu d'un fondu RIFE des deux scènes), sans regénérer."""
        t0 = time.time()
        expected = (item["frames_src"] - 1) * INTERP + 1
        mp4 = os.path.join(self.tmp, "plans", f"{item['tag']}.mp4")
        os.makedirs(os.path.dirname(mp4), exist_ok=True)
        try:
            if not frames:
                raise RuntimeError("aucune image produite")
            if item["rife"]:
                montage.encode_frames(frames, mp4, fps=FPS, crf=14, preset="veryfast", expected=expected,
                                      workdir=self.tmp)
            else:
                cpu_interpolate(frames, mp4, expected, self.tmp)
            q = clip_qa.check_shot(mp4, expected, fps=FPS, camera=item["camera"], interp=INTERP)
            # Images d'origine dans l'ordre des numéros ComfyUI (une sur deux après RIFE : numérotation à trous)
            src = montage.frame_files(frames)[::INTERP if item["rife"] else 1]
            if not q["pass"] and not q["problems"] and q.get("cut_inside") and \
                    "minterpolate" not in (self.probe.get("missing") or []) and \
                    (len(src) - 1) * INTERP + 1 == expected:
                with self.lock:
                    self.rec(item["n"])["tries"].append(self.try_record(item, q))
                    # l'original (soupçon de coupe seul) reste utilisable : gardé si la réinterpolation échoue
                    self.keep_best(item["n"], item, q, mp4, expected)
                log(f"Plan {item['n']} : coupe dans le plan, réinterpolation sur CPU avec détection de scène")
                # base_mode : mode de l'essai Wan d'origine, pour la décision (un secours coupé reste un secours)
                item = dict(item, mode="reinterp", rife=None, base_mode=item.get("base_mode", item["mode"]))
                mp4 = os.path.join(self.tmp, "plans", f"{item['tag']}_r.mp4")
                cpu_interpolate(src, mp4, expected, self.tmp, scd=True, presorted=True)
                q = clip_qa.check_shot(mp4, expected, fps=FPS, camera=item["camera"], interp=INTERP)
                rest = [x for x in q["suspect"] if not x.startswith("coupe dans le plan")]
                q = dict(q, suspect=rest, cut_kept=bool(q.get("cut_inside")), **{"pass": not q["problems"] and not rest})
        except Exception as e:
            q = {"pass": False, "problems": [f"{type(e).__name__}: {e}"[:200]], "suspect": [], "cut_inside": False}
        finally:
            for f in frames or []:
                try:
                    os.remove(f)
                except OSError:
                    pass
        self.stage_time("post", time.time() - t0)
        if q["pass"]:
            self.shot_done(item, mp4, q)
        else:
            self.attempt_failed(item, q, mp4 if os.path.isfile(mp4) else None)

    def try_record(self, item, q):
        return {"mode": item["mode"], "seed": item["seed"], "rife": item["rife"], "pass": bool(q.get("pass")),
                "problems": list(q.get("problems") or [])[:3], "suspect": list(q.get("suspect") or [])[:3],
                "cut": bool(q.get("cut_inside"))}

    def shot_done(self, item, mp4, q, accepted=False):
        n = item["n"]
        rel = self.shot(n)["files"]["video"]
        os.makedirs(os.path.dirname(self.wpath(rel)), exist_ok=True)
        dst = self.wpath(rel)
        # /tmp et /kaggle/working sont deux disques sur Kaggle (RESULTS.md, M3 v2) : copie puis renommage atomique.
        shutil.copyfile(mp4, dst + ".part")
        os.replace(dst + ".part", dst)
        with contextlib.suppress(OSError):
            os.remove(mp4)
        now = time.time()
        with self.lock:
            rec = self.rec(n)
            if not accepted:
                rec["tries"].append(self.try_record(item, q))
            rec.update({"status": "done", "file": rel, "seed": item["seed"], "mode": item["mode"],
                        "frames": q.get("frames"), "width": q.get("width"), "height": q.get("height"),
                        "fps": q.get("fps"), "qa": short_qa(q), "accepted": accepted})
            sh = self.shot(n)
            sh["status"], sh["qa"] = "done", rec["qa"]
            self.inflight.pop(n, None)
            old = self.best.pop(n, None)  # essai gardé en réserve, inutile une fois le plan fait
            if old and old["path"] != mp4:
                with contextlib.suppress(OSError):
                    os.remove(old["path"])
            self.state["latency"] = (self.state.get("latency") or [])[-30:] + [round(now - item["t0"], 1)]
            self.done_times.append(now)
            self.session["shots"] += 1
            if (item.get("base_mode", item["mode"]) == "backup" or accepted) and n not in self.state["fallback"]:
                self.state["fallback"].append(n)
                self.check_fallback()
        log(f"Plan {n} fait ({item['mode']}, graine {item['seed']}, {q.get('frames')} images)")
        self.checkpoint()

    def drop_best(self, n):
        """Meilleur essai gardé d'un plan repris d'un voisin ou abandonné : fichier effacé."""
        b = self.best.pop(n, None)
        if b:
            with contextlib.suppress(OSError):
                os.remove(b["path"])

    def best_fits(self, n):
        """Le meilleur essai gardé de n a encore la longueur du plan : maybe_degrade (cuts.reuse_more) a pu allonger
        le plan depuis, s'il est devenu la source d'un créneau repris ; un essai trop court ferait échouer le montage."""
        b = self.best.get(n)
        return bool(b) and int(b["item"]["frames_src"]) == int(self.shot(n)["frames_src"])

    def take_best(self, n):
        """Retire et renvoie le meilleur essai de n s'il a la longueur du plan ; sinon l'efface et renvoie None."""
        if self.best_fits(n):
            return self.best.pop(n)
        self.drop_best(n)
        return None

    def keep_best(self, n, item, q, mp4, expected):
        """Garde le meilleur essai raté UTILISABLE : bon nombre d'images et aucun problème de contenu (figé, noir,
        uniforme, sans mouvement, cadence) ; seuls des soupçons (coupe, transformation progressive) sont tolérés.
        Jamais une image fixe ou noire (CLAUDE.md 2.3, 2.8 : le secours passe les mêmes contrôles de mouvement)."""
        if not mp4:
            return
        if n in self.best and int(self.best[n]["item"]["frames_src"]) != int(item["frames_src"]):
            self.drop_best(n)  # essai d'avant un allongement du plan : trop court, jamais comparé
        old = self.best.get(n)
        usable = q.get("frames") == expected and not q.get("problems")
        score = len(q.get("suspect") or [])
        if usable and (old is None or score < old["score"]):
            path = os.path.join(self.tmp, "plans", f"meilleur_{os.path.basename(mp4)}")  # un nom par vidéo
            os.replace(mp4, path)
            if old:
                with contextlib.suppress(OSError):
                    os.remove(old["path"])
            self.best[n] = {"score": score, "path": path, "q": q, "item": item}
        else:
            with contextlib.suppress(OSError):
                os.remove(mp4)

    def attempt_failed(self, item, q, mp4=None):
        n = item["n"]
        expected = (item["frames_src"] - 1) * INTERP + 1
        accept, nxt, failed = None, None, False
        with self.lock:
            rec = self.rec(n)
            rec["tries"].append(self.try_record(item, q))
            self.keep_best(n, item, q, mp4, expected)
            log(f"Plan {n} refusé ({item['mode']}, graine {item['seed']}) : "
                f"{'; '.join((q.get('problems') or []) + (q.get('suspect') or []))[:300]}")
            if item.get("base_mode", item["mode"]) == "backup":  # secours, réinterpolé ou non : dernier essai
                accept = self.take_best(n)
                failed = accept is None
            else:
                nxt = self.next_try(n, rec["tries"][-1])
                if nxt is not None and not self.start_ok(n, nxt["mode"] == "backup"):
                    nxt = None  # essai suivant impossible (pas d'image de départ) : meilleur essai gardé s'il y en a un
                    accept = self.take_best(n)
                    failed = accept is None
                if nxt is not None:
                    self.pending.appendleft(nxt)
            # Accepté ou raté : en vol jusqu'à shot_done / shot_failed (qui l'en retirent sous le verrou), pour que le
            # maybe_degrade d'un autre fil ne le convertisse pas entre-temps (comme tail_reuse).
            if not (accept or failed):
                self.inflight.pop(n, None)
        if accept:
            self.warn(f"plan {n} gardé avec un soupçon : {'; '.join(accept['q'].get('suspect') or [])[:200]}")
            self.shot_done(accept["item"], accept["path"], accept["q"], accepted=True)
        elif failed:
            self.shot_failed(n, "; ".join((q.get("problems") or []) + (q.get("suspect") or []))[:200])
        elif nxt is None:
            self.checkpoint()

    def shot_failed(self, n, why, checkpoint=True):
        """Plan raté (essais épuisés, aucun essai utilisable) : reprise d'un plan voisin avec la part réutilisée
        relevée (REUSE_SHARE_LONG), sinon plan « failed » (compté dans les plans en repli, 20 % au plus), dont les
        créneaux reprennent un plan voisin en fin d'animation (resolve_failed). Jamais une image fixe livrée."""
        with self.lock:
            self.inflight.pop(n, None)
            self.drop_best(n)  # aucun essai utilisable gardé (sinon attempt_failed l'aurait accepté)
            if self.reassign(n, max_share=REUSE_SHARE_LONG):
                pass
            else:
                rec = self.rec(n)
                rec["status"] = "failed"
                self.shot(n)["status"] = "failed"
                if n not in self.state["fallback"]:
                    self.state["fallback"].append(n)
                self.warn(f"plan {n} raté ({why}) : ses créneaux reprendront un plan voisin")
                self.check_fallback()
        if checkpoint:
            self.checkpoint()

    def resolve_failed(self):
        """Fin d'animation : chaque plan raté reprend un plan voisin (part réutilisée relevée, puis sans plafond
        d'utilisations ni d'écart, toujours sans étirement). Plans restants : RuntimeError (sortie partielle, la
        suite les refait avec d'autres graines)."""
        left = []
        for n in [m for m in self.todo_ns() if self.rec(m).get("status") == "failed"]:
            with self.lock:
                ok = self.reassign(n, max_share=REUSE_SHARE_LONG) or self.reassign(n, caps=False)
            if not ok:
                left.append(n)
        if left:
            raise RuntimeError(f"plan(s) {left[:8]} raté(s), aucun plan voisin ne peut les remplacer")
        self.save_state()

    def reassign(self, n, max_share=None, caps=True, quiet=False):
        """Repli 2.8, point 3 : chaque créneau du plan raté reprend un plan déjà fait (même section de préférence),
        variation miroir ou recadrage, fenêtre de fin, dans les plafonds de 2.3 (3 utilisations, 20 s d'écart,
        part réutilisée max_share, par défaut celle de la découpe). caps False : dernier recours, sans plafond
        d'utilisations, d'écart ni de part (jamais d'étirement : le plan repris doit couvrir le créneau). Tout ou
        rien. Les créneaux d'origine sont gardés (rec["moved"]) pour qu'une suite puisse annuler la reprise. Vrai si
        le plan est remplacé."""
        Plan = getattr(cuts, "_Plan", None)
        if Plan is None:
            return False
        done = set(self.done_ns())
        segs, shots = copy.deepcopy(self.sb["segments"]), copy.deepcopy(self.sb["shots"])
        for sh in shots:
            sh["done"] = sh["n"] in done
        pl = Plan(segs, FPS, MAX_USES if caps else 10 ** 6, MIN_GAP_S if caps else 0.0)
        pl.shots = shots
        share = float(max_share if max_share is not None else (self.state.get("max_share") or REUSE_SHARE))
        limit = int(math.floor(share * len(segs) + 1e-9))
        mine = list(shots[n]["segments"])
        moved = [{"k": k, "var": segs[k].get("var"), "window": segs[k].get("window"), "reuse": segs[k].get("reuse")}
                 for k in mine]
        shots[n].update({"segments": [], "dropped": True})
        for k in mine:
            sg = segs[k]
            if caps and sum(bool(x.get("reuse")) for x in segs) + (0 if sg.get("reuse") else 1) > limit:
                return False
            cands = [m for m in sorted(done) if m != n and pl.can_use(m, sg)]
            if not cands:
                return False

            def key(m):
                f0 = min(segs[j]["f0"] for j in shots[m]["segments"])
                return (shots[m].get("section") != sg.get("section"), shots[m].get("label") != sg.get("label"),
                        len(shots[m]["segments"]), abs(f0 - sg["f0"]))
            m = min(cands, key=key)
            pl.reuse(m, sg, pl.free_var(m))
        try:
            cuts.check_links(segs, shots)
        except AssertionError as e:  # garde-fou : jamais un créneau orphelin
            log(f"Plan {n} : reprise refusée ({e})")
            return False
        self.sb["segments"][:] = segs
        self.sb["shots"][:] = shots
        rec = self.rec(n)
        rec["status"] = "fallback"
        rec["moved"] = {"segments": mine, "slots": moved}
        shots[n]["status"] = "fallback"
        if n not in self.state["fallback"]:
            self.state["fallback"].append(n)
        log(f"Plan {n} remplacé par la reprise d'un plan voisin{'' if caps else ' (sans plafonds)'}")
        if not quiet:  # tail_reuse : le plan n'a pas raté, il a son propre avertissement
            self.warn(f"plan {n} raté : créneaux repris d'un plan voisin")
        self.check_fallback()
        return True

    def undo_reassign(self, n):
        """Annule la reprise du plan n (suite d'un échec) : ses créneaux d'origine lui reviennent. Faux si les
        créneaux ont changé depuis (liens incohérents) : rien n'est modifié."""
        mv = self.rec(n).get("moved")
        if not mv:
            return False
        segs, shots = copy.deepcopy(self.sb["segments"]), copy.deepcopy(self.sb["shots"])
        try:
            for slot in mv["slots"]:
                sg = segs[slot["k"]]
                holder = sg["shot"]
                if holder != n:
                    shots[holder]["segments"] = [k for k in shots[holder]["segments"] if k != slot["k"]]
                sg.update({"shot": n, "var": slot["var"], "window": slot["window"], "reuse": slot["reuse"]})
            shots[n].update({"segments": sorted(mv["segments"]), "dropped": False, "status": "todo"})
            cuts.check_links(segs, shots)
        except (AssertionError, KeyError, IndexError, TypeError) as e:
            log(f"Plan {n} : reprise impossible à annuler ({type(e).__name__})")
            return False
        self.sb["segments"][:] = segs
        self.sb["shots"][:] = shots
        self.rec(n).pop("moved", None)
        return True

    def check_fallback(self):
        fb = len(self.state["fallback"])
        total = len(self.live()) + sum(1 for n in self.state["fallback"] if self.shot(n).get("dropped"))
        if fb > FALLBACK_MAX * max(1, total):
            raise ClipError(f"trop de plans ratés ({fb} sur {total})", kind="fallback")

    def maybe_degrade(self):
        """4.6 : si la fin prévue dépasse l'échéance interne, des créneaux tardifs pas encore générés reprennent des
        plans existants (cuts.reuse_more, dans les plafonds)."""
        with self.lock:
            todo = [n for n in self.todo_ns() if n not in self.inflight]
            if not todo:
                return
            rate = self.rate()
            eta = time.time() + len(todo) * rate + self.post_estimate()
            if eta <= self.deadline.stop_at:
                return
            keep = set(self.done_ns()) | set(self.inflight)
            target = max(len(keep), len(self.live()) - math.ceil((eta - self.deadline.stop_at) / rate))
            before = {sh["n"]: sh.get("frames_src") for sh in self.sb["shots"]}
            conv = cuts.reuse_more(self.sb["segments"], self.sb["shots"], target, done=sorted(keep), fps=FPS,
                                   max_uses=MAX_USES, min_gap_s=MIN_GAP_S,
                                   max_share=float(self.state.get("max_share") or REUSE_SHARE))
            done = set(self.done_ns())
            for sh in self.sb["shots"]:
                sh["done"] = sh["n"] in done
                if sh.get("dropped") and self.rec(sh["n"]).get("status") == "todo":
                    self.rec(sh["n"])["status"] = sh["status"] = "dropped"
                    self.drop_best(sh["n"])
                elif sh.get("frames_src") != before.get(sh["n"]):
                    self.drop_best(sh["n"])  # plan allongé (source d'un créneau repris) : meilleur essai trop court
            if conv:
                d = self.state.get("degraded") or {"segments": 0}
                d.update({"segments": d["segments"] + conv, "reason": "echeance"})
                self.state["degraded"] = d
                self.warn(f"échéance : {conv} créneau(x) de plus repris d'autres plans")
                self.save_state()

    def suite_todo(self, kind=None):
        """Plans que la suite refera vraiment (même règle qu'adopt_previous) : à faire, repris à l'échéance (sauf
        échec « final »), et tous les plans en repli après « trop de plans ratés ». Le Worker dimensionne l'échéance
        et le quota de la suite sur ce nombre. Majorant : une reprise impossible à annuler reste gardée."""
        s = set(self.todo_ns())
        if kind != "final":
            s |= {int(n) for n, r in self.state["shots"].items() if r.get("tail") and r.get("status") == "fallback"}
        if kind == "fallback":
            s |= {int(n) for n in self.state.get("fallback") or []}
        return sorted(s)

    def write_partial(self, reason=None, error=None):
        r = self.job.result
        r.update({"ok": False, "partial": True, "done": self.done_ns(), "todo": self.suite_todo()})
        if reason:
            r["stopped"] = reason
        if error:
            r["error"] = error
        r["outputs"] = {"storyboard": "storyboard.json"}
        if os.path.isfile(self.wpath("planche_cles.png")):
            r["outputs"]["keys_sheet"] = "planche_cles.png"
        r["meta"] = self.meta()
        r["qa"] = clip_qa.summarize(duration_s=self.D, warnings=self.warnings)
        self.job.save()

    def checkpoint(self):
        """Après chaque plan (4.7, point 3) : etat.json, result.json partiel, avancement, dégradation."""
        with self.lock:
            self.save_state()
            self.write_partial()
            live, todo = len(self.live()), len(self.todo_ns())
            rate = self.rate()
            eta = todo * rate + self.post_estimate()
        self.progress("animation", live - todo, live, rate, eta)
        self.maybe_degrade()

    def encode_wan(self, todo):
        """E4b : prompts de mouvement (et de secours) encodés par umt5 sur le dernier GPU en service, puis /free
        (serveur mis de côté pendant les images clés : l'autre GPU encode, puis fait seul tous les plans)."""
        texts = {}
        for n in todo:
            sh = self.shot(n)
            texts[f"m{n:03d}"] = sh["motion_prompt"]
            texts[f"n{n:03d}"] = sh["backup"]["motion_prompt"]
        live = self.live_servers()
        if not live:
            raise RuntimeError("aucun serveur ComfyUI utilisable")
        s = live[-1]
        conds = self.encode_texts(s, "wan", texts)
        s.free()
        return conds

    def animation(self):
        """E4b, E6, E7. Vrai si tous les plans sont faits ; faux après un arrêt propre (échéance, ordre du site).
        Plan sans image clé (image ratée en phase 1, échéance, fichier perdu) : secours sur la plaque du lieu, sinon
        reprise d'un plan voisin (R18). Plans ratés : reprise d'un voisin en fin d'animation (resolve_failed)."""
        self.job.start("animation")
        self.progress("animation")
        t0 = self.anim_t0 = time.time()
        try:
            todo = self.todo_ns()
            no_key = [n for n in todo if not self.key_ok(n)]
            if no_key:
                self.warn(f"{len(no_key)} plan(s) sans image clé : plaque du lieu de secours ou plan voisin")
            with self.phase_sampler("animation"):
                self.wan = self.encode_wan(todo)
                self.pending = deque()
                for n in self.anim_order(todo):
                    if self.skip(n):
                        continue
                    spec = self.first_try(n)
                    if spec is not None and self.start_ok(n, spec["mode"] == "backup"):
                        self.pending.append(spec)
                    elif spec is not None:
                        self.shot_failed(n, "image clé absente", checkpoint=False)
                sched = self.p["schedule"] if len(self.live_servers()) >= 2 else "independent"
                if sched == "experts":
                    self.run_experts()
                    if self.switch and not self.fatal:
                        self.switched, self.switch = True, False
                        self.warn("erreurs ComfyUI : bascule sur des serveurs indépendants")
                if not self.fatal and not self.stop_reason and (sched == "independent" or self.switched):
                    self.run_independent()
                if not self.fatal and not self.stop_reason and not self.pending and not self.inflight:
                    self.resolve_failed()
        finally:
            self.session["anim_s"] += time.time() - t0
            self.anim_t0 = None
        self.job.stop("animation")
        if self.fatal:
            raise self.fatal[0]
        return not self.todo_ns()

    # ---------------------------------------------------------------- E8, E9

    def poster(self, w, h, title, lang):
        """Affiche : image clé du premier refrain (sinon du premier créneau), titre si libass est là."""
        segs = sorted(self.sb["segments"], key=lambda g: g["k"])
        order = [g["shot"] for g in segs if g.get("label") == "chorus"] + [g["shot"] for g in segs]
        key = next((self.wpath(self.state["keys"][str(n)]["file"]) for n in order if self.key_ok(n)), None)
        if key is None:
            self.warn("affiche impossible : aucune image clé")
            return None
        dst = self.wpath("affiche.jpg")
        for with_title in ((True, False) if self.probe.get("libass") else (False,)):
            try:
                montage.build_poster(key, title, w, h, None, dst, self.tmp, language=lang, with_title=with_title)
                return "affiche.jpg"
            except Exception as e:
                self.warn(f"affiche {'avec' if with_title else 'sans'} titre impossible ({type(e).__name__})")
        return None

    def montage_and_checks(self):
        """E8 (montage, version sans paroles, affiche, planche) puis E9 (contrôles bloquants). Version principale en
        échec : remux (audio refait, vidéo copiée) si seuls l'audio ou le faststart sont en cause, sinon réencodage
        de cette seule version (AAC, débit -20 %). Version sans paroles : contrôle allégé, retirée si elle échoue.
        Temps trop court pour deux versions : la seule version avec les paroles (R30)."""
        p, sb, st = self.p, self.sb, self.state
        self.job.start("montage")
        self.progress("montage")
        t0 = time.time()
        w, h = montage.output_size(sb["format"], self.D)
        segs = sorted(sb["segments"], key=lambda g: g["k"])
        media = {}
        for sg in segs:
            n = sg["shot"]
            if n not in media:
                rec = self.rec(n)
                if rec.get("status") != "done":
                    raise RuntimeError(f"plan {n} absent pour le créneau {sg['k']}")
                media[n] = {"path": self.wpath(rec["file"]), "frames": rec.get("frames"), "width": rec.get("width"),
                            "height": rec.get("height"), "fps": rec.get("fps")}  # comptes de check_shot (R37)
        entries = montage.windows(segs, media, fps=FPS)
        lang = (st.get("info") or {}).get("language") or "fr"
        tl = st["timeline"]
        ass = None
        lines = timeline.karaoke_lines(tl, p["lyrics"])
        if lines:
            ass = os.path.join(self.tmp, "karaoke.ass")
            montage.build_ass(lines, w, h, ass, language=lang, translation=self.translation_map())
        title = self.title()
        kw = dict(fps=FPS, ass_path=ass, title=title, lossless=self.wav, style_post=sb.get("style_post") or "",
                  probe=self.probe, preset=self.deps.montage_preset, workdir=self.tmp)
        if self.safe_montage:
            kw.update(transition=None, force_aac=True, cap_factor=0.7)
        plain = True
        if ass and self.deadline.left() + MARGIN_S + 900 < self.post_estimate(versions=2):
            plain = False
            self.warn("temps court avant la fin de la session : une seule version du clip (avec les paroles)")
        song = self.original or self.wav
        with self.phase_sampler("montage"):
            mont = montage.make_videos(entries, song, common.WORK, w, h, plain=plain, **kw)
        if ass and plain and not mont.get("video_plain"):
            timeline.set_karaoke_off(tl, "libass_absent")
        poster = self.poster(w, h, title, lang)
        self.session["post_s"] += time.time() - t0
        self.job.stop("montage")

        self.job.start("controles")
        self.progress("controles")
        t0 = time.time()
        total = int(round(self.D * FPS))
        planned = clip_qa.planned_cuts(segs, FPS)

        def check(path, content=True):
            return clip_qa.check_final(path, self.wav, self.D, FPS, total, planned_cuts=planned, W=w, H=h,
                                       content=content)
        final = check(mont["video"])
        if not final["pass"] and clip_qa.remux_fixable(final["issues"]):
            self.warn(f"contrôles finaux : {'; '.join(final['issues'])[:300]} ; audio refait sans réencoder l'image")
            try:
                montage.remux(mont["video"], self.wav, mont["video"], title=title)
                final = check(mont["video"])
            except Exception as e:
                log(f"remux impossible ({type(e).__name__})")
        if not final["pass"]:
            self.warn(f"contrôles finaux : {'; '.join(final['issues'])[:300]} ; réencodage (AAC, débit -20 %)")
            again = dict(kw, force_aac=True, cap_factor=min(0.8, kw.get("cap_factor", 1.0)))
            redo = montage.make_videos(entries, song, common.WORK, w, h, plain=False, **again)
            mont.update({k: redo[k] for k in ("video", "size_bytes", "maxrate_kbps", "audio")})
            mont["timings"] = dict(mont.get("timings") or {}, reencodage=redo.get("timings"))
            final = check(mont["video"])
            if not final["pass"]:
                raise ClipError("contrôles finaux : " + "; ".join(final["issues"])[:1500], kind="final")
        if mont.get("video_plain"):
            fp = check(mont["video_plain"], content=False)
            if not fp["pass"]:
                self.warn(f"version sans paroles retirée : {'; '.join(fp['issues'])[:200]}")
                with contextlib.suppress(OSError):
                    os.remove(mont["video_plain"])
                mont["video_plain"] = None
        sheet = None
        try:
            clip_qa.segments_sheet(mont["video"], segs, self.wpath("planche.png"))
            sheet = "planche.png"
        except Exception as e:
            self.warn(f"planche du clip impossible ({type(e).__name__})")
        self.session["post_s"] += time.time() - t0
        self.job.stop("controles")
        self.finish(mont, final, w, h, poster, sheet)

    def timings_model(self):
        """meta.timings_model (4.5) : sessions du clip additionnées (phase 1, phase 2, suites)."""
        ss = self.state.get("sessions") or []
        anim = sum(s.get("anim_s") or 0 for s in ss)
        total = sum(s.get("total_s") or 0 for s in ss)
        post = self.session["post_s"]
        uniq = cuts.reuse_stats(sorted(self.sb["segments"], key=lambda g: g["k"]), FPS)["shots_unique"]
        return {"fixe_s": round(max(0.0, total - anim - post), 1), "par_plan_s": round(anim / max(1, uniq), 1),
                "plans_uniques": uniq, "post_s": round(post, 1)}

    def close_session(self):
        """Fin de la session : relevé des ressources gardé dans l'état, enregistrement de la session à jour."""
        self.stop_sampler()
        with self.lock:
            self.save_state()

    def shot_times(self):
        """meta.shot_times : durées par étape (image clé, étages Wan, post-traitement) : nombre, médiane, liste."""
        out = {}
        with self.lock:
            for k, v in self.stage_times.items():
                if v:
                    out[k] = {"n": len(v), "median_s": round(statistics.median(v), 1), "list": v[:120]}
        return out

    def output_stats(self):
        """meta.output : nombre et poids des fichiers de la sortie du notebook."""
        n = size = 0
        for root, _, files in os.walk(common.WORK):
            for f in files:
                with contextlib.suppress(OSError):
                    size += os.path.getsize(os.path.join(root, f))
                    n += 1
        return {"files": n, "bytes": size}

    def meta(self):
        st, p = self.state, self.p
        m = {"phase": self.phase, "duration_s": round(self.D, 3), "song_duration_s": round(self.D, 3), "fps": FPS,
             "seed": st["seed"], "schedule": p["schedule"] + ("->independent" if self.switched else ""),
             "source": p["source"]}
        info = st.get("info") or {}
        lang = info.get("language") or p.get("language")
        if p["source"] == "import":
            if info.get("lyrics_source") in (None, "none") and not p["lyrics"].strip():
                lang = None   # import instrumental : aucune parole reconnue, aucune langue (R25)
        else:
            lang = lang or "fr"
        m["language"] = lang
        tl = st.get("timeline")
        if tl:
            k = tl.get("karaoke") or {}
            m["karaoke"] = {"enabled": bool(k.get("enabled")), "reason": k.get("reason") or "",
                            "coverage": k.get("coverage"), "ace_whisper_med": k.get("ace_whisper_med"),
                            "word_level": bool(k.get("word_level"))}
            m["timing"] = tl
        if "storyboard" in st:
            sb = st["storyboard"]
            stats = cuts.reuse_stats(sorted(sb["segments"], key=lambda g: g["k"]), FPS)
            m.update({"format": sb["format"], "visual_style": sb["visual_style"], "segments": stats["segments"],
                      "shots_unique": stats["shots_unique"], "shots_reused": stats["shots_reused"],
                      "shots_fallback": len(st["fallback"]), "reuse": stats,
                      "storyboard_degraded": bool((sb.get("stats") or {}).get("degraded"))})
        if st.get("degraded"):
            m["degraded"] = st["degraded"]
        pub = info.get("publish") or {}
        if p["source"] == "import" and pub.get("lyrics_transcribed"):  # seuils de publication passés (2.1)
            m["lyrics_transcribed"] = pub["lyrics_transcribed"]
            m["lyrics_timing"] = pub.get("lyrics_timing")
        if st.get("resources"):
            m["resources"] = st["resources"]
        if st.get("wan_shift"):
            m["wan_seed_shift"] = st["wan_shift"]
        m.update(self.diag)
        m["shot_times"] = self.shot_times()
        with contextlib.suppress(Exception):
            m["server_flags"] = list(self.deps.server_flags())
        m["output"] = self.output_stats()
        if self.srv_errs or self.dead or self.revived:
            m["servers"] = {"dead": sorted(self.dead), "revived": sorted(self.revived)}
        return m

    def finish_phase1(self):
        """Fin de la phase 1 : outputs.keys = aperçus JPEG des images clés (le PNG si l'aperçu manque), pour que le
        téléphone ne télécharge pas ~1,5 Mo par image (R10). Images manquantes (échéance, erreurs) : avertissement,
        la phase 2 part de la plaque du lieu ou reprend un plan voisin."""
        self.state["phase"] = max(1, int(self.state.get("phase") or 0))
        self.close_session()
        keys = []
        for sh in self.live():
            if self.key_ok(sh["n"]):
                k = self.state["keys"][str(sh["n"])]
                pv = k.get("preview")
                keys.append(pv if pv and os.path.isfile(self.wpath(pv)) else k["file"])
        r = self.job.result
        r["partial"] = False
        r["outputs"] = {"keys": keys, "storyboard": "storyboard.json"}
        if os.path.isfile(self.wpath("planche_cles.png")):
            r["outputs"]["keys_sheet"] = "planche_cles.png"
        r["meta"] = self.meta()
        r["qa"] = clip_qa.summarize(duration_s=self.D, warnings=self.warnings)
        log(f"Phase 1 terminée : {len(keys)} images clés")

    def finish(self, mont, final, w, h, poster, sheet):
        self.state["phase"] = 2
        self.close_session()
        r = self.job.result
        r.update({"partial": False, "done": self.done_ns(), "todo": []})
        r.pop("stopped", None)
        out = {"video": os.path.basename(mont["video"]),
               "video_plain": os.path.basename(mont["video_plain"]) if mont.get("video_plain") else None,
               "poster": poster, "size_bytes": os.path.getsize(mont["video"]), "sheet": sheet,
               "storyboard": "storyboard.json"}
        if os.path.isfile(self.wpath("planche_cles.png")):
            out["keys_sheet"] = "planche_cles.png"
        r["outputs"] = out
        meta = self.meta()
        meta.update({"size": [w, h], "timings_model": self.timings_model(),
                     "montage": {k: mont.get(k) for k in ("audio", "staged", "chunks", "maxrate_kbps", "notes",
                                                          "timings")}})
        r["meta"] = meta
        shots = {n: self.rec(n).get("qa") or {} for n in self.done_ns()}
        r["qa"] = clip_qa.summarize(final, shots=shots, duration_s=self.D, warnings=self.warnings)
        log(f"Clip terminé : {out['video']} ({out['size_bytes'] / 1e6:.1f} Mo)")

    def partial_exit(self, reason, error=None):
        """Sortie partielle (4.7, point 4) : ok false, partial true, sans montage ; la suite reprendra."""
        with self.lock:
            self.close_session()
            self.write_partial(reason, error)
        log(f"Sortie partielle ({reason}) : {len(self.done_ns())} plan(s) faits, {len(self.todo_ns())} à faire")

    def hard_failure(self, err=None):
        """Échec définitif : jamais partiel ; planche des plans faits pour Jonathan. La sorte d'échec est notée dans
        l'état (clip_error) : une suite (« Réessayer ») refait les plans en repli avec d'autres graines, ou monte
        prudemment après un échec des contrôles finaux (adopt_previous)."""
        r = self.job.result
        r["partial"] = False
        if not self.state or "storyboard" not in self.state:
            return
        kind = err.kind if isinstance(err, ClipError) else None
        if kind:
            self.state["clip_error"] = {"kind": kind, "message": str(err)[:300]}
            r["clip_error"] = {"kind": kind}
        # result.todo : ce que la suite refera vraiment, pas seulement todo_ns() (« fallback » : adopt_previous remet
        # en « todo » tous les plans en repli, repris d'un voisin, faits en secours ou gardés avec un soupçon ; plans
        # repris à l'échéance). Le Worker dimensionne l'échéance et le quota de la suite sur ce nombre.
        todo = self.suite_todo(kind)
        with contextlib.suppress(Exception):
            self.close_session()
        items = [{"path": self.wpath(self.rec(n)["file"]), "label": str(n), "at": 1.0} for n in self.done_ns()]
        if items:
            with contextlib.suppress(Exception):
                clip_qa.image_sheet(items, self.wpath("planche_plans.png"))
                r["outputs"]["sheet"] = "planche_plans.png"
        r.update({"done": self.done_ns(), "todo": todo})
        with contextlib.suppress(Exception):
            r["meta"] = self.meta()

    def saved(self):
        """Au moins un plan sauvegardé (toutes sessions) : une erreur donne alors une sortie partielle."""
        return bool(self.state and "storyboard" in self.state and self.done_ns())

    # ---------------------------------------------------------------- déroulé

    def main(self):
        p, deps, job = self.p, self.deps, self.job
        job.start("demarrage")
        self.progress("demarrage")
        deps.install()  # avant tout import de torch (2.0, point 0)
        self.packages = deps.packages()
        with contextlib.suppress(Exception):
            self.packages["versions"] = timeline.package_versions(
                ("torch", "torchaudio", "transformers", "soxr", "einops", "beat-this", "rotary-embedding-torch",
                 "json-repair", "fonttools", "numpy"))
        self.start_sampler()
        self.probe = probe_ffmpeg()
        if not self.probe["ok"]:
            raise RuntimeError(f"ffmpeg incomplet : {', '.join(self.probe['missing'])}")
        if self.probe["missing"]:
            self.warn(f"filtres ffmpeg absents : {', '.join(self.probe['missing'])}")
        self.gpus = deps.gpus()
        if self.gpus < 1:
            raise RuntimeError("aucun GPU visible")
        prev = self.load_previous()
        self.wav, self.original, song = fetch_audio(p, os.path.join(self.tmp, "chanson"), deps)
        self.D = decoded_duration(self.wav)
        if self.D > MAX_SONG_S:
            raise RuntimeError(f"chanson trop longue ({self.D:.1f} s ; 8 min au plus)")
        sig = signal_stats(self.wav)
        if sig["nan"] or sig["peak_dbfs"] < -50 or sig["silence_ratio"] > 0.97:
            raise RuntimeError(f"la chanson semble silencieuse ({sig})")
        if isinstance(p.get("songDurationS"), (int, float)) and abs(p["songDurationS"] - self.D) > 2.0:
            log(f"Durée annoncée {p['songDurationS']} s, durée décodée {self.D:.3f} s : la seconde fait foi")
        if prev is not None:
            if abs(float(prev["song"]["duration_s"]) - self.D) > 0.05:
                raise RuntimeError("la chanson ne correspond pas à celle de la session précédente")
            self.adopt_previous(prev)
        else:
            self.state = self.new_state()
        self.diag = {"signal": sig, "ffmpeg": self.probe, "packages": self.packages}
        job.result["meta"].update({"song_duration_s": round(self.D, 3), **self.diag})
        job.stop("demarrage")
        if self.phase == 2 and int(self.state.get("phase") or 0) < 1:
            raise RuntimeError("état de la phase 1 introuvable")

        if "storyboard" not in self.state:
            song_meta = (song or {}).get("meta") or {}
            with self.phase_sampler("analyse"):
                self.analyse(song_meta)
            self.check_stop()
            plan = self.plan()
            with self.phase_sampler("storyboard"):
                self.make_storyboard(plan, song_meta)
            self.check_stop()
        self.check_index()

        need_keys = self.phase in (None, 1) and any(not self.key_ok(sh["n"]) for sh in self.live())
        need_anim = self.phase in (None, 2) and bool(self.todo_ns())
        if need_keys or need_anim:
            self.link_models(need_keys, need_anim)
            self.start_servers()
        if need_keys:
            self.make_images()
            self.check_stop()
            if self.keys_skipped and not any(self.key_ok(sh["n"]) for sh in self.live()):
                raise RuntimeError("échéance de la session atteinte avant la première image clé")
        if self.phase == 1:
            self.stop_servers()
            self.finish_phase1()
            return
        if need_anim:
            if need_keys:
                for s in self.servers:
                    s.free()  # FLUX déchargé avant Wan
            if not self.animation():
                if not self.saved():
                    raise RuntimeError("arrêt demandé par le site" if self.stop_reason == "arret"
                                       else "échéance atteinte avant le premier plan")
                self.stop_servers()
                self.partial_exit(self.stop_reason or "incomplet")
                return
        self.stop_servers()
        self.montage_and_checks()

    def shutdown(self):
        self.halt.set()
        with contextlib.suppress(Exception):
            self.stop_servers()
        with contextlib.suppress(Exception):
            self.stop_sampler()
        with contextlib.suppress(Exception):
            self.progress_close()


def run(job, deps=None):
    """Point d'entrée (run.py). deps : dépendances extérieures (None = production)."""
    clip = Clip(job, deps or Deps())
    try:
        clip.main()
    except ClipError as e:
        clip.hard_failure(e)
        raise
    except Stop as e:
        if not clip.saved():
            raise RuntimeError("arrêt demandé par le site") from None
        clip.partial_exit(e.reason)
    except Exception as e:
        if not clip.saved():
            raise
        traceback.print_exc()
        clip.partial_exit("erreur", error=f"{type(e).__name__}: {e}"[:2000])
    finally:
        clip.shutdown()
