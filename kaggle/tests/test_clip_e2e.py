"""Essai complet du job clip (pipeline/clip.py) sur CPU, sans GPU ni réseau : vrai clip.run(job) avec un common.Job,
de fausses dépendances données par injection (run(job, deps=...)) et jamais actives en production.

- Faux ComfyUI : vrai serveur HTTP local avec l'API de ComfyUI utilisée par comfy.Server (/prompt, /history,
  /free, /system_stats, /upload/image), qui contrôle les graphes (fichiers d'entrée, conditionnements, longueur 4n+1)
  et les « exécute » : conditionnements factices, images clés PNG synthétiques, plans en suites de PNG à 16 i/s puis
  32 i/s (interpolation x2), latent JSON entre les deux étages de l'ordonnancement « experts ». Pannes injectables :
  image clé noire, plan figé, erreur d'exécution.
- Faux Whisper (mots datés connus), faux suiveur de temps (grille régulière), faux LLM du storyboard, faux relais
  signé (téléchargements servis depuis des dossiers locaux), faux lien d'avancement (ordre d'arrêt).
- Chansons synthétiques : 30 s générée (MP3 monté, 16:9, karaoké, deux versions) et 75 s importée (M4A AAC-LC par
  lien signé, 9:16, paroles reconnues publiées, paramètres exactement comme clipBaseParams du Worker, serveur tué
  puis redémarré, plan toujours figé jamais livré, dossier de travail sur un autre disque) ; découpage en phases
  (phase 1 avec une image clé impossible et des aperçus JPEG, phase 2 arrêtée par l'échéance, suite arrêtée par le
  site, suite finale qui reprend sans refaire les plans faits). Tailles réduites (SMALL) pour la vitesse.
- Suite d'une session en échec (clip_error) : plans ratés et repris refaits, reprises annulées.
Le MP4 final, l'affiche et result.json doivent passer clip_qa. Exemples fictifs uniquement.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_e2e.py"
(VOCALIA_TEST_VERBOSE=1 pour garder le journal du pipeline)."""
import base64
import contextlib
import copy
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
import uuid
import wave
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import clip, clip_qa, comfy, common, cuts, montage, storyboard, video  # noqa: E402
from pipeline import timeline as T  # noqa: E402

HAS_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
VERBOSE = os.environ.get("VOCALIA_TEST_VERBOSE") == "1"
_patches = []


def _quiet(*a, **k):
    pass


# Tailles réduites pour l'essai (même rapport d'aspect, multiples de 16 pour Wan) : les contrôles, le montage et
# les graphes sont les mêmes qu'en 832x480 -> 1280x720, mais l'essai complet tient en quelques dizaines de secondes.
SMALL = {
    (storyboard, "FORMATS"): {"16:9": {"video": (160, 96), "key": (224, 128), "out": (320, 180)},
                              "9:16": {"video": (96, 160), "key": (128, 224), "out": (180, 320)}},
    (storyboard, "BODY_SIZE"): (96, 144),
    (storyboard, "FACE_SIZE"): (96, 128),
    (montage, "OUT_SIZES"): {"16:9": (320, 180), "9:16": (180, 320)},
    (montage, "WAN_SIZES"): {"16:9": (160, 96), "9:16": (96, 160)},
}


def setUpModule():
    for (mod, name), val in SMALL.items():
        _patches.append(mock.patch.object(mod, name, val))
    if not VERBOSE:
        for name, mod in list(sys.modules.items()):
            if name.startswith("pipeline.") and getattr(mod, "log", None) is common.log and mod is not common:
                _patches.append(mock.patch.object(mod, "log", _quiet))
        _patches.append(mock.patch.object(common, "log", _quiet))
    for p in _patches:
        p.start()


def tearDownModule():
    for p in reversed(_patches):
        p.stop()
    _patches.clear()


# ---------------------------------------------------------------- chansons et paroles fictives

LYRICS_30S = """[Couplet]
Le vent se lève sur le vieux port
Les voiles blanches dansent encore

[Refrain]
Bon voyage petit bateau
Vogue au loin sur les flots bleus

[Couplet]
La mer scintille sous le soleil
Chaque vague est une merveille

[Refrain]
Bon voyage petit bateau
Vogue au loin sur les flots bleus
"""

IMPORT_STANZAS = [
    ["Le phare s'allume sur la colline.", "La brume danse au bord de l'eau.", "Je marche seule sur le sentier.",
     "Le jour se lève doucement."],
    ["Viens danser sur le rivage.", "Viens chanter avec le vent.", "La lumière revient toujours.",
     "Rien ne peut nous séparer."],
    ["Les mouettes tournent dans le ciel.", "Le sable garde nos pas.", "Les bateaux rentrent au port.",
     "Le soir tombe sur la baie."],
    ["Viens danser sur le rivage.", "Viens chanter avec le vent.", "La lumière revient toujours.",
     "Rien ne peut nous séparer."],
]


def sung_words(lyrics, lead=2.0, line_gap=0.35, block_gap=1.2, seed=1):
    """Mots chantés d'une chanson générée, vers après vers : [(mot, début, fin)] et fin du chant."""
    rng = random.Random(seed)
    verses = dict(T._verses(lyrics))
    t, out = lead, []
    for bi, (_, ns) in enumerate(T.lyric_blocks(lyrics)):
        if not ns:
            continue
        if out:
            t += block_gap
        for n in ns:
            for w in verses[n].split():
                d = T.syllables(w) * rng.uniform(0.20, 0.24)
                out.append((w, t, t + d))
                t += d + rng.uniform(0.03, 0.06)
            t += line_gap
    return out, t


def heard(words, seed=2):
    """Ce qu'entend le faux Whisper : mots sans ponctuation, temps légèrement bruités."""
    rng = random.Random(seed)
    return [(w.strip(",.!?"), s + rng.gauss(0, 0.02), e + rng.gauss(0, 0.02)) for w, s, e in words]


def import_words(stanzas, lead=4.0, seed=3):
    """Mots d'une chanson importée (ponctuation comprise, comme Whisper) : 0,8 s entre les vers, 4 s entre les
    strophes."""
    rng = random.Random(seed)
    t, out = lead, []
    for k, st in enumerate(stanzas):
        if k:
            t += 4.0
        for line in st:
            for w in line.split():
                d = T.syllables(w) * rng.uniform(0.22, 0.27)
                out.append((w, t, t + d))
                t += d + 0.05
            t += 0.8
    return out, t


def synth_song(path, dur, bpm, sr=44100, seed=0):
    """Chanson synthétique (WAV stéréo 16 bits) : notes percussives sur chaque temps (à partir de 0,35 s), bruit doux,
    fondu de fin. Jamais silencieuse, intercorrélation nette pour le contrôle du calage audio."""
    rng = np.random.default_rng(seed)
    n = int(round(dur * sr))
    x = 0.02 * rng.standard_normal(n)
    for b in np.arange(0.35, dur, 60.0 / bpm):
        i0 = int(b * sr)
        L = min(int(0.3 * sr), n - i0)
        k = np.arange(L)
        f = 220.0 * 2 ** (int(rng.integers(0, 12)) / 12)
        x[i0:i0 + L] += np.exp(-k / (0.06 * sr)) * (0.30 * np.sin(2 * np.pi * f * k / sr)
                                                    + 0.12 * rng.standard_normal(L))
    x[-int(0.5 * sr):] *= np.linspace(1, 0, int(0.5 * sr))
    st = np.stack([x, 0.9 * x + 0.01 * rng.standard_normal(n)], axis=1)
    pcm = (np.clip(st, -0.98, 0.98) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def beat_grid(bpm, dur, t0=0.35, per_bar=4):
    """Faux beat_this : grille régulière (temps, premiers temps)."""
    beats = np.arange(t0, dur, 60.0 / bpm)
    return lambda y, sr: (beats, beats[::per_bar])


# ---------------------------------------------------------------- faux Whisper, faux LLM

class FakeTr:
    """Faux audio_qa.Transcriber (load, detect_language, words) : mots déjà connus."""

    def __init__(self, words, dur, lang="fr"):
        self.wds, self.dur, self.lang = list(words), dur, lang

    def load(self, path):
        return np.zeros(int(self.dur * 16000), dtype=np.float32)

    def detect_language(self, x):
        return [self.lang] * 3

    def words(self, x, language=None, win=30.0, hop=25.0, batch_size=1):
        dur = len(x) / 16000
        res, o = [], 0.0
        while True:
            e = min(dur, o + win)
            ch = [{"text": " " + w, "timestamp": (s - o, ee - o)} for w, s, ee in self.wds if o <= s and ee <= e]
            res.append((o, e - o, ch))
            if o + win >= dur:
                break
            o += hop
        return res


BIBLE = {
    "logline": "A young woman sails a small wooden boat from a quiet harbour to the open sea on a bright morning.",
    "mood": "light, hopeful, gentle",
    "light": "clear morning sunlight from the right, soft reflections on the water",
    "palette": ["sea blue", "warm white", "coral red"],
    "characters": [
        {"id": "C1", "role": "the sailor",
         "look": "a woman in her thirties, tall and slim, long auburn braid, navy striped sweater, yellow raincoat, "
                 "white canvas shoes, a small silver bracelet"}],
    "places": [
        {"id": "P1", "look": "a small stone harbour with colourful wooden boats, fishing nets and a white lighthouse, "
                             "early morning"},
        {"id": "P2", "look": "the open sea with gentle waves, a distant green island and a few seagulls, bright "
                             "morning"}],
    "motif": "a small boat with a coral red sail",
    "must_show": [{"what": "a small boat leaving the harbour", "ids": ["C1", "P1"]},
                  {"what": "the open sea", "ids": ["P2"]}],
    "arc": {"intro": "the harbour wakes up", "verse": "getting the boat ready", "chorus": "sailing with joy",
            "bridge": "a calm moment at sea", "outro": "the boat far away"},
    "names": [],
}

ACTIONS = [("{C1} unties the rope of the small boat on the stone quay in the morning light",
            "{C1} pulls the rope slowly and smiles"),
           ("{C1} raises the coral red sail of the small wooden boat near the lighthouse",
            "The sail fills gently with the wind"),
           ("{C1} sits at the back of the small boat and holds the tiller with a calm smile",
            "The boat glides slowly over the water"),
           ("{C1} looks at the distant green island from the deck of the small boat",
            "Her braid moves softly in the breeze")]


class FakeLLM:
    """Faux Ministral du storyboard : liste des éléments, bible, plans d'une section, contrôle « personnes réelles »."""

    def __init__(self):
        self.calls = []

    def generate(self, system, user, temperature=0.5, max_new_tokens=900):
        self.calls.append(system[:20])
        if system.startswith("List the concrete"):
            return json.dumps({"items": ["a woman", "a small boat", "a harbour", "the sea"]})
        if system.startswith("Task: decide"):
            return json.dumps({"flagged": []})
        if system.startswith("You are the art director"):
            return json.dumps(BIBLE, ensure_ascii=False)
        if system.startswith("You are the director"):
            base = user.split("\n\nYOUR PREVIOUS ANSWER")[0]
            ns = [int(m) for m in re.findall(r"^(\d+) \| ", base, re.M)]
            shots = []
            for i, n in enumerate(ns):
                img, mot = ACTIONS[n % len(ACTIONS)]
                shots.append({"n": n, "chars": ["C1"], "place": "P1" if n < 3 else "P2",
                              "size": ["wide", "medium", "close", "medium"][i % 4], "camera": "push_in",
                              "role": "story", "image": img, "motion": mot})
            return json.dumps({"shots": shots})
        return ""


# ---------------------------------------------------------------- faux ComfyUI


class World:
    """État partagé des faux serveurs d'une session : pannes à injecter et relevé des graphes exécutés."""

    def __init__(self, black_keys=None, frozen=None, lo_errors=0, full_errors=None, key_errors=None, kill=None):
        self.lock = threading.Lock()
        self.black_keys = dict(black_keys or {})   # n -> images clés noires à rendre d'abord
        self.key_errors = dict(key_errors or {})   # n -> erreurs d'exécution FLUX de l'image clé n
        self.kill = dict(kill or {})               # GPU -> arrêts du serveur pendant un graphe Wan
        self.frozen = dict(frozen or {})           # n -> plans figés à rendre d'abord
        self.lo_errors = lo_errors                 # erreurs d'exécution des premiers graphes « expert faible »
        self.full_errors = dict(full_errors or {})  # n -> erreurs d'exécution du graphe complet
        self.graphs = []                           # (gpu, sorte)
        self.calls = []                            # routes de service appelées (/free, /queue, /interrupt)
        self.keys = {}                             # n -> images clés rendues
        self.shots = {}                            # n -> plans rendus (images produites)
        self.rejected = []

    def take(self, table, n):
        """Vrai (et décompte) s'il reste une panne à injecter pour n."""
        with self.lock:
            if table.get(n, 0) > 0:
                table[n] -= 1
                return True
            return False


class ExecError(Exception):
    def __init__(self, node_type, msg):
        super().__init__(msg)
        self.node_type = node_type


class _Proc:
    """Processus factice : poll() vaut None tant que le serveur tourne (comme Popen)."""

    def __init__(self):
        self.code, self.pid = None, os.getpid()

    def poll(self):
        return self.code


def picture(seed, w, h):
    """Image synthétique douce (gradients et sinusoïdes) : ni noire ni unie, mouvement facile à mesurer."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    a, b = rng.uniform(0, 2 * np.pi, 2)
    fx, fy = rng.uniform(0.8, 1.8, 2)
    v = 0.5 + 0.2 * np.sin(2 * np.pi * fx * x / w + a) + 0.16 * np.cos(2 * np.pi * fy * y / h + b)
    c = rng.uniform(0.45, 1.0, 3)
    img = np.stack([v * c[0], v * c[1] * 0.9 + 0.05, (1.0 - v) * c[2]], axis=-1)
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)


def shot_frames(start, n_src, mult, frozen=False):
    """Plan synthétique : image de départ fixe, deux disques qui la traversent (mouvement mesurable, pas de coupure,
    première et dernière image semblables). (n_src - 1) x mult + 1 images, originales aux indices multiples de mult."""
    h, w = start.shape[:2]
    r = int(0.2 * min(w, h))
    yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
    disc = xx ** 2 + yy ** 2 <= r * r
    blobs = ((0.2 * w, 0.8 * w, 0.35 * h, (250, 235, 120)), (0.8 * w, 0.25 * w, 0.68 * h, (20, 40, 110)))
    total = (n_src - 1) * mult + 1
    for i in range(total):
        t = 0.0 if frozen else i / max(1, total - 1)
        f = start.copy()
        for x0, x1, cy, col in blobs:  # disque dessiné dans sa seule boîte englobante (rapide)
            cx, cy = int(round(x0 + (x1 - x0) * t)), int(round(cy))
            ya, yb, xa, xb = max(0, cy - r), min(h, cy + r + 1), max(0, cx - r), min(w, cx + r + 1)
            m = disc[ya - (cy - r):yb - (cy - r), xa - (cx - r):xb - (cx - r)]
            f[ya:yb, xa:xb][m] = col
        yield f


def _png(arr, path, level=1):
    Image.fromarray(arr).save(path, compress_level=level)


class FakeComfy(comfy.Server):
    """Faux ComfyUI : vrai serveur HTTP sur 127.0.0.1 (port libre), mêmes routes que ComfyUI pour comfy.Server, mêmes
    dossiers (out, in, models/embeddings), graphes contrôlés puis exécutés de façon synchrone."""

    def __init__(self, gpu, port, work, world):
        super().__init__(gpu, port, work)
        self.world = world
        self.httpd = None
        self.history = {}
        self.flags = None

    def start(self, extra=()):
        os.makedirs(self.out, exist_ok=True)
        os.makedirs(self.inp, exist_ok=True)
        self.flags = list(extra)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.proc = _Proc()
        return self

    def stop(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.proc is not None:
            self.proc.code = 0

    # -------------------------------------------------- contrôle et exécution des graphes

    def validate(self, g):
        errs = []
        for nid, node in g.items():
            ct, inp = node.get("class_type"), node.get("inputs") or {}
            for v in inp.values():
                if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0] not in g:
                    errs.append(f"{nid} : lien vers le nœud absent {v[0]}")
            if ct == "ConditioningLoader" and not os.path.isfile(os.path.join(comfy.EMBEDDINGS,
                                                                              inp["conditioning_name"])):
                errs.append(f"{nid} : conditionnement absent {inp['conditioning_name']}")
            if ct == "LoadImage" and not os.path.isfile(os.path.join(self.inp, inp["image"])):
                errs.append(f"{nid} : image absente {inp['image']}")
            if ct == "LoadLatent" and not os.path.isfile(os.path.join(self.inp, inp["latent"])):
                errs.append(f"{nid} : latent absent {inp['latent']}")
            if ct == "WanImageToVideo":
                L = inp["length"]
                if L < 5 or L > video.MAX_FRAMES or (L - 1) % 4 or inp["width"] % 16 or inp["height"] % 16:
                    errs.append(f"{nid} : longueur ou taille refusée ({L}, {inp['width']}x{inp['height']})")
        if errs:
            with self.world.lock:
                self.world.rejected += errs
        return errs

    def execute(self, g):
        types = {n["class_type"] for n in g.values()}
        if "EmptyFlux2LatentImage" in types:
            kind = "flux"
        elif "SaveLatent" in types and "WanImageToVideo" in types:
            kind = "wan_high"
        elif "LoadLatent" in types and "SaveImage" in types:
            kind = "wan_low"
        elif "WanImageToVideo" in types and "SaveImage" in types:
            kind = "wan_full"
        elif "SaveConditioning" in types:
            kind = "text"
        elif types == {"PrimitiveString", "PreviewAny"}:
            kind = "barrier"  # comfy.barrier_graph, après /free
        else:
            kind = "?"
        with self.world.lock:
            self.world.graphs.append((self.gpu, kind))
        outputs = {}
        try:
            if kind.startswith("wan") and self.world.take(self.world.kill, self.gpu):
                self.proc.code = -9  # processus tué (mémoire du système épuisée, par exemple)
                raise ExecError("?", "serveur arrêté (simulé)")
            if kind == "barrier":
                outputs = {"out": {"text": ["ok"]}}
            elif kind == "text":
                self._text(g)
            elif kind == "flux":
                outputs = self._flux(g)
            elif kind == "wan_high":
                outputs = self._wan_high(g)
            elif kind in ("wan_low", "wan_full"):
                outputs = self._wan_frames(g, kind)
            else:
                raise ExecError("?", "graphe inconnu")
        except ExecError as e:
            err = {"node_type": e.node_type, "exception_type": "RuntimeError", "exception_message": str(e)}
            return {"status": {"status_str": "error", "completed": False,
                               "messages": [["execution_start", {}], ["execution_error", err]]}, "outputs": {}}
        return {"status": {"status_str": "success", "completed": True, "messages": []}, "outputs": outputs}

    def _slot(self, prefix, ext):
        """Dossier et numéro suivant du compteur de ComfyUI pour `prefix` (sous-dossier/base)."""
        sub, base = os.path.split(prefix)
        d = os.path.join(self.out, sub)
        os.makedirs(d, exist_ok=True)
        pat = re.compile(re.escape(base) + r"_(\d{5})_\." + ext + "$")
        nums = [int(m.group(1)) for m in (pat.match(f) for f in os.listdir(d)) if m]
        return d, sub, base, max(nums, default=0) + 1

    def _cond(self, prefix, payload):
        d, _, base, k = self._slot(prefix, "safetensors")
        with open(os.path.join(d, f"{base}_{k:05d}_.safetensors"), "w") as f:
            json.dump(payload, f)

    def _text(self, g):
        for node in g.values():
            if node["class_type"] == "SaveConditioning":
                src = g[node["inputs"]["conditioning"][0]]["inputs"]
                self._cond(node["inputs"]["filename_prefix"], {"len": len(src.get("text", ""))})

    def _save_images(self, prefix, frames):
        d, sub, base, k = self._slot(prefix, "png")
        items = []
        for i, f in enumerate(frames):
            name = f"{base}_{k + i:05d}_.png"
            _png(f, os.path.join(d, name), level=0)  # PNG sans compression : l'essai reste rapide
            items.append({"filename": name, "subfolder": sub, "type": "output"})
        return items

    def _flux(self, g):
        lat, noise, save = g["latent"]["inputs"], g["noise"]["inputs"], g["save"]["inputs"]
        w, h, seed = lat["width"], lat["height"], noise["noise_seed"]
        for n_ in g.values():  # références : lues comme le ferait LoadImage
            if n_["class_type"] == "LoadImage":
                with Image.open(os.path.join(self.inp, n_["inputs"]["image"])) as im:
                    im.verify()
        m = re.match(r"keys/k(\d{3})_", save["filename_prefix"])
        n = int(m.group(1)) if m else None
        if n is not None and self.world.take(self.world.key_errors, n):
            raise ExecError("SamplerCustomAdvanced", "Allocation on device (simulé)")
        black = n is not None and self.world.take(self.world.black_keys, n)
        if n is not None:
            with self.world.lock:
                self.world.keys[n] = self.world.keys.get(n, 0) + 1
        img = np.zeros((h, w, 3), np.uint8) if black else picture(seed, w, h)
        return {"save": {"images": self._save_images(save["filename_prefix"], [img])}}

    def _start(self, name, w, h):
        with Image.open(os.path.join(self.inp, name)) as im:
            if im.size != (w, h):
                raise ExecError("WanImageToVideo", f"image de départ {im.size} au lieu de {(w, h)}")
            return np.asarray(im.convert("RGB")).copy()

    def _wan_high(self, g):
        i2v, k1 = g["i2v"]["inputs"], g["k1"]["inputs"]
        w, h = i2v["width"], i2v["height"]
        start = self._start(g["img"]["inputs"]["image"], w, h)
        buf = io.BytesIO()
        Image.fromarray(start).save(buf, format="PNG", compress_level=1)
        data = {"w": w, "h": h, "length": i2v["length"], "seed": k1["noise_seed"],
                "start": base64.b64encode(buf.getvalue()).decode()}
        lat_prefix = g["sl"]["inputs"]["filename_prefix"]
        d, sub, base, k = self._slot(lat_prefix, "latent")
        name = f"{base}_{k:05d}_.latent"
        with open(os.path.join(d, name), "w") as f:
            json.dump(data, f)
        self._cond(g["sp"]["inputs"]["filename_prefix"], {"start": True})
        return {"sl": {"latents": [{"filename": name, "subfolder": sub, "type": "output"}]}}

    def _wan_frames(self, g, kind):
        save = g["save"]["inputs"]["filename_prefix"]
        m = re.search(r"p(\d{3})_", os.path.basename(save))
        n = int(m.group(1)) if m else -1
        if kind == "wan_low":
            with open(os.path.join(self.inp, g["lat"]["inputs"]["latent"])) as f:
                data = json.load(f)
            start = np.asarray(Image.open(io.BytesIO(base64.b64decode(data["start"]))).convert("RGB"))
            length = data["length"]
            with self.world.lock:
                fail = self.world.lo_errors > 0
                self.world.lo_errors -= int(fail)
            if fail:
                raise ExecError("KSamplerAdvanced", "Allocation on device (simulé)")
        else:
            i2v = g["i2v"]["inputs"]
            start = self._start(g["img"]["inputs"]["image"], i2v["width"], i2v["height"])
            length = i2v["length"]
            if self.world.take(self.world.full_errors, n):
                raise ExecError("KSamplerAdvanced", "Allocation on device (simulé)")
        mult = int(g["vfi"]["inputs"]["multiplier"]) if "vfi" in g else 1
        frozen = self.world.take(self.world.frozen, n)
        with self.world.lock:
            self.world.shots[n] = self.world.shots.get(n, 0) + 1
        items = self._save_images(save, shot_frames(start, length, mult, frozen))
        return {"save": {"images": items}}


def _handler(srv):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/queue":  # exécution synchrone : rien en attente
                return self._json(200, {"queue_running": [], "queue_pending": []})
            if self.path == "/system_stats":
                return self._json(200, {"system": {"os": "faux", "comfyui_version": "essai"}, "devices": []})
            m = re.fullmatch(r"/history/([0-9a-f]+)", self.path)
            if m:
                h = srv.history.get(m.group(1))
                return self._json(200, {m.group(1): h} if h else {})
            self._json(404, {"error": "inconnu"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if self.path in ("/free", "/queue", "/interrupt"):
                with srv.world.lock:
                    srv.world.calls.append(self.path)
                return self._json(200, {})
            if self.path == "/upload/image":
                return self._json(200, {"name": "image.png", "subfolder": "", "type": "input"})
            if self.path != "/prompt":
                return self._json(404, {"error": "inconnu"})
            data = json.loads(raw or b"null")
            graph = (data or {}).get("prompt")
            if not isinstance(graph, dict) or not (data or {}).get("client_id"):
                return self._json(400, {"error": {"type": "invalid_prompt", "message": "prompt absent"}})
            errs = srv.validate(graph)
            if errs:
                return self._json(400, {"error": {"type": "prompt_outputs_failed_validation",
                                                  "message": "Prompt outputs failed validation",
                                                  "details": "; ".join(errs)}, "node_errors": {}})
            pid = uuid.uuid4().hex
            srv.history[pid] = srv.execute(graph)
            self._json(200, {"prompt_id": pid, "number": len(srv.history), "node_errors": {}})
    return H


class FakeSampler:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def phase(self, name):
        return contextlib.nullcontext()

    def report(self):
        return {"faux": True}


class FakeDeps(clip.Deps):
    """Dépendances extérieures de l'essai : faux serveurs, faux Whisper, faux LLM, faux relais, faux avancement."""
    montage_preset = "ultrafast"
    fallback = None
    graph_timeout = 120
    ready_timeout = 20

    def __init__(self, root, world, words, dur, bpm=100.0, lang="fr", files=None, relays=None, stop_at_done=None):
        self.input_root = root
        self.world = world
        self.words, self.dur, self.lang = words, dur, lang
        self.tracker = beat_grid(bpm, dur)
        self.files, self.relays = dict(files or {}), dict(relays or {})
        self.stop_at_done = stop_at_done
        self.posts, self.calls, self.downloads, self.made = [], [], [], []
        self.lock = threading.Lock()

    def install(self):
        self.calls.append("install")

    def packages(self):
        return {"installed": [], "missing": [], "errors": []}

    def link_models(self, required, copy=()):
        self.calls.append(("poids", tuple(required), tuple(copy)))
        return []

    def available(self, name):
        return name in (video.RIFE, video.FILM)

    def gpus(self):
        return 2

    def server(self, gpu, port, work):
        s = FakeComfy(gpu, port, work, self.world)
        self.made.append(s)
        return s

    def server_flags(self):
        return list(comfy.SERVER_FLAGS)

    def transcriber(self, device):
        self.calls.append(("whisper", device))
        return FakeTr(self.words, self.dur, self.lang)

    def release(self, obj):
        self.calls.append("libere")

    def llm(self):
        return FakeLLM()

    def sampler(self, servers):
        return FakeSampler()

    def post(self, url, body, timeout=10):
        if not url.startswith("https://worker.invalid/api/progress/"):
            raise AssertionError("lien d'avancement inattendu")
        with self.lock:
            self.posts.append(dict(body))
        stop = self.stop_at_done is not None and body.get("step") == "animation" and \
            (body.get("done") or 0) >= self.stop_at_done
        return {"stop": stop}

    def download(self, url, dst, max_bytes, timeout=120):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if "f" in q:
            rel = q["f"][0]
            if not clip.PART_NAME.match(rel) or ".." in rel or "//" in rel:
                raise RuntimeError("téléchargement refusé (HTTP 400)")
            src = os.path.join(self.relays[q["k"][0]], rel)
            label = rel
        else:
            src, label = self.files.get(url), "audio"
        if not src or not os.path.isfile(src):
            raise RuntimeError("téléchargement refusé (HTTP 404)")
        size = os.path.getsize(src)
        if size > max_bytes:
            raise RuntimeError(f"fichier trop gros (plus de {max_bytes >> 20} Mo)")
        shutil.copyfile(src, dst + ".part")
        os.replace(dst + ".part", dst)
        with self.lock:
            self.downloads.append(label)
        return size


class FakeDeadline(clip.Deadline):
    """Échéance d'essai : les `allow` premiers plans peuvent démarrer, puis plus aucun (arrêt propre « echeance »)."""
    allow = 2

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.started = 0

    def can_start(self, est_s):
        self.started += 1
        return self.started <= self.allow


# ---------------------------------------------------------------- essais rapides (sans pipeline complet)


class UnitTest(unittest.TestCase):
    def test_parametres_par_defaut(self):
        p = clip.normalize_params({"type": "clip", "audio": {"kind": "kernel"}})
        self.assertEqual((p["source"], p["language"], p["mix"], p["karaoke"]), ("generee", "fr", "", "auto"))
        self.assertEqual((p["schedule"], p["phase"], p["format"], p["deadline_s"]),
                         ("independent", None, "16:9", clip.DEFAULT_DEADLINE_S))
        self.assertTrue(isinstance(p["seed"], int) and 0 < p["seed"] < 2_000_000_000)
        q = clip.normalize_params({"audio": {"kind": "url"}, "language": "fr", "mix": "he", "seed": True,
                                   "deadline_s": 99999, "phase": 3, "schedule": "autre", "format": "4:3"})
        self.assertEqual((q["source"], q["language"], q["mix"], q["karaoke"]), ("import", None, "", "off"))
        self.assertEqual((q["deadline_s"], q["phase"], q["schedule"], q["format"]),
                         (clip.MAX_DEADLINE_S, None, "independent", "16:9"))
        self.assertNotEqual(q["seed"], True)
        r = clip.normalize_params({"source": "import", "lyrics": "Un vers", "lyricsSource": "perso", "language": "es",
                                   "seed": 7, "schedule": "experts", "phase": 2, "deadline_s": "nan"})
        self.assertEqual((r["language"], r["karaoke"], r["seed"], r["schedule"], r["phase"], r["deadline_s"]),
                         ("es", "auto", 7, "experts", 2, clip.DEFAULT_DEADLINE_S))

    def test_echeance(self):
        now = [1000.0]
        d = clip.Deadline(3000, t0=900.0, clock=lambda: now[0])
        self.assertEqual(d.stop_at, 900.0 + 3000 - clip.MARGIN_S)  # 2700
        self.assertAlmostEqual(d.left(), 1700.0)
        self.assertTrue(d.can_start(1700))
        self.assertFalse(d.can_start(1700.5))
        now[0] = 2700.0
        self.assertTrue(d.can_start(-5))  # durée négative comptée 0
        self.assertFalse(d.can_start(1))
        self.assertLess(clip.Deadline(600).left(), 0)  # échéance plus courte que la marge : rien ne démarre

    def test_echeance_dernier_plan_repris_d_un_voisin(self):
        """Porte de next_item fermée sur le dernier plan en file (ici la reprise d'un essai raté, que maybe_degrade
        ne voit pas) alors que le montage tient encore : le plan reprend un plan voisin et le clip se monte dans la
        session, au lieu d'une sortie partielle sans clip. Sans le temps du montage, ou au-delà de FALLBACK_MAX
        (plans en cours comptés), arrêt propre « echeance » comme avant."""
        bpm, D = 100.0, 60.0
        beats = [round(0.3 + i * 0.6, 4) for i in range(int((D - 0.3) / 0.6) + 1)]
        plan = [("intro", 0.0), ("verse", 5.1), ("chorus", 24.3), ("verse", 43.5)]
        secs = [{"label": lab, "occurrence": 1 + sum(x[0] == lab for x in plan[:i]), "s": t,
                 "e": plan[i + 1][1] if i + 1 < len(plan) else D, "conf": 1.0, "lines": []}
                for i, (lab, t) in enumerate(plan)]
        tl = {"v": 1, "duration_s": D, "bpm": bpm, "beats_per_bar": 4, "free_tempo": False, "beats": beats,
              "downbeats": beats[::4], "sections": secs, "lines": []}

        def setup(now, fallback=(), inflight=()):
            pl = cuts.plan(tl)
            shots, segs = pl["shots"], pl["segments"]
            for sh in shots:
                sh.update({"seed": 100 + sh["n"], "files": {"video": f"clip/plans/plan_{sh['n']:03d}.mp4"}})
            ns = [sh["n"] for sh in shots if sh["segments"]]
            last = ns[-1]
            st = {"seed": 100, "storyboard": {"segments": segs, "shots": shots}, "shots": {}, "keys": {}, "refs": {},
                  "fallback": list(fallback), "latency": [900.0] * 4, "max_share": clip.REUSE_SHARE}
            for n in ns:
                st["shots"][str(n)] = {"status": "done", "file": shots[n]["files"]["video"], "mode": "main",
                                       "tries": [{"mode": "main", "seed": 100 + n, "pass": True}]}
            for n in (last, *inflight):
                st["shots"][str(n)] = {"status": "todo", "tries": [{"mode": "main", "seed": 100 + n, "pass": False}]}
            c = clip.Clip.__new__(clip.Clip)
            c.lock, c.warnings, c.p, c.state = threading.RLock(), [], {"seed": 100}, st
            c.D, c.probe, c.servers, c.dead = D, {}, [], set()
            c.halt, c.stop_reason, c.switch = threading.Event(), None, False
            c.deadline = clip.Deadline(10200, t0=0.0, clock=lambda: now)  # arrêt interne à 9000 s
            c.inflight, c.best = {n: {"n": n} for n in inflight}, {}
            c.pending = deque([{"n": last, "mode": "main", "seed": 1100 + last, "rife": "rife"}])
            c.progress_drain = lambda t: None
            return c, last

        with mock.patch.object(clip, "log", _quiet):
            for fb in ((), (0, 1)):
                c, last = setup(7700.0, fallback=fb)  # 7700 + 1,3 x 900 + 250 > 9000 : porte fermée ; 1300 s restent
                self.assertFalse(c.deadline.can_start(c.start_estimate()))
                self.assertIsNone(c.next_item())
                self.assertIsNone(c.stop_reason)
                self.assertEqual(c.rec(last)["status"], "fallback")
                self.assertEqual((c.todo_ns(), list(c.pending)), ([], []))
                sb = c.state["storyboard"]
                cuts.check_links(sb["segments"], sb["shots"])
                self.assertTrue(all(c.rec(g["shot"])["status"] == "done" for g in sb["segments"]))  # montage possible
                self.assertTrue(any(w.startswith(f"échéance : plan {last}") for w in c.warnings), c.warnings)

            # 16 plans : 3 en repli au plus (FALLBACK_MAX) ; 200 s < montage ; 4 en repli, plan en cours compté
            for now, fb, infl in ((8800.0, (), ()), (7700.0, (0, 1, 2), ()), (7700.0, (0, 1), (2,))):
                c, last = setup(now, fallback=fb, inflight=infl)
                self.assertIsNone(c.next_item(), (now, fb, infl))
                self.assertEqual(c.stop_reason, "echeance", (now, fb, infl))
                self.assertEqual(c.rec(last)["status"], "todo")
                self.assertEqual([it["n"] for it in c.pending], [last])

    @staticmethod
    def _tail_clip(plan, pending, clock, inflight=()):
        """Clip factice en fin d'animation : tous les plans faits sauf `pending` (en file, jamais essayés) et
        `inflight` ; échéance à 9000 s (Deadline(10200)), horloge clock[0]."""
        D = 60.0
        beats = [round(0.3 + i * 0.6, 4) for i in range(int((D - 0.3) / 0.6) + 1)]
        secs = [{"label": lab, "occurrence": 1 + sum(x[0] == lab for x in plan[:i]), "s": t,
                 "e": plan[i + 1][1] if i + 1 < len(plan) else D, "conf": 1.0, "lines": []}
                for i, (lab, t) in enumerate(plan)]
        pl = cuts.plan({"v": 1, "duration_s": D, "bpm": 100.0, "beats_per_bar": 4, "free_tempo": False,
                        "beats": beats, "downbeats": beats[::4], "sections": secs, "lines": []})
        shots, segs = pl["shots"], pl["segments"]
        for sh in shots:
            sh.update({"seed": 100 + sh["n"], "files": {"video": f"clip/plans/plan_{sh['n']:03d}.mp4"}})
        st = {"v": 1, "seed": 100, "storyboard": {"segments": segs, "shots": shots}, "shots": {}, "keys": {},
              "refs": {}, "fallback": [], "latency": [900.0] * 4, "max_share": clip.REUSE_SHARE}
        for sh in shots:
            if sh["segments"]:
                st["shots"][str(sh["n"])] = {"status": "done", "file": sh["files"]["video"], "mode": "main",
                                             "tries": [{"mode": "main", "seed": 100 + sh["n"], "pass": True}]}
        for n in (*pending, *inflight):
            st["shots"][str(n)] = {"status": "todo", "tries": []}
        c = clip.Clip.__new__(clip.Clip)
        c.lock, c.warnings, c.p, c.state = threading.RLock(), [], {"seed": 100}, st
        c.D, c.probe, c.servers, c.dead = D, {}, [], set()
        c.halt, c.stop_reason, c.switch = threading.Event(), None, False
        c.deadline = clip.Deadline(10200, t0=0.0, clock=lambda: clock[0])
        c.inflight, c.best = {n: {"n": n} for n in inflight}, {}
        c.pending = deque({"n": n, "mode": "main", "seed": 1100 + n, "rife": "rife"} for n in pending)
        c.progress_drain = lambda t: None
        return c

    def test_echeance_tout_ou_rien_et_suite(self):
        """tail_reuse : si un plan en file ne peut être repris d'aucun voisin (aucun plan fait ne couvre ses
        161 images), aucun autre n'est repris non plus (état rendu tel quel, sortie partielle) : la suite génère les
        trois plans. Plans repris à l'échéance (« tail ») d'une session finie quand même en partiel : refaits."""
        bridge = [("intro", 0.0), ("verse", 5.1), ("bridge", 24.3), ("verse", 43.5)]
        with mock.patch.object(clip, "log", _quiet):
            probe = self._tail_clip(bridge, (5, 7, 14), [7700.0])
            self.assertTrue(probe.reassign(5, quiet=True))  # le plan 5 seul pourrait être repris...
            probe = self._tail_clip(bridge, (5, 7, 14), [7700.0])
            self.assertFalse(probe.reassign(7, caps=False, quiet=True))  # ... mais pas le plan 7
            c = self._tail_clip(bridge, (5, 7, 14), [7700.0])
            before = copy.deepcopy(c.state)
            self.assertIsNone(c.next_item())
            self.assertEqual(c.stop_reason, "echeance")
            self.assertEqual(c.state, before)  # tout ou rien : aucune reprise gardée
            self.assertEqual((c.todo_ns(), c.state["fallback"], c.warnings), ([5, 7, 14], [], []))

            c = self._tail_clip(bridge, (5,), [7700.0])
            self.assertIsNone(c.next_item())
            self.assertIsNone(c.stop_reason)
            self.assertEqual((c.rec(5)["status"], c.rec(5).get("tail"), c.state["fallback"]), ("fallback", True, [5]))
            self.assertEqual([w for w in c.warnings if "raté" in w], [])  # pas « plan 5 raté » : jamais essayé
            d = clip.Clip.__new__(clip.Clip)  # session finie en partiel malgré tout : la suite refait le plan 5
            d.warnings, d.lock = [], threading.RLock()
            with mock.patch.object(clip.Clip, "wpath", lambda self, rel: __file__):
                d.adopt_previous(json.loads(json.dumps(c.state)))
            self.assertEqual((d.rec(5)["status"], d.state["fallback"], "tail" in d.rec(5)), ("todo", [], False))
            self.assertIn(5, d.todo_ns())
            cuts.check_links(d.sb["segments"], d.sb["shots"])

    def test_echeance_meilleur_essai_avant_reprise_relevee(self):
        """tail_reuse suit l'ordre de next_try, attempt_failed et resolve_failed : reprise dans la part de la
        découpe, sinon le meilleur essai déjà fait (gardé avec son soupçon), avant toute reprise relevée."""
        chorus = [("intro", 0.0), ("verse", 5.1), ("chorus", 24.3), ("verse", 43.5)]
        clock = [7700.0]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(clip, "log", _quiet), \
                mock.patch.object(clip.Clip, "wpath", lambda self, rel: os.path.join(tmp, "w", rel)):
            c = self._tail_clip(chorus, (), clock)
            last = max(sh["n"] for sh in c.live())
            c.rec(last).update({"status": "todo", "tries": []})
            for k in range(7):  # part réutilisée de la découpe déjà pleine
                c.sb["segments"][k]["reuse"] = True
            c.tmp, c.seq, c.rife = tmp, 7, "rife"
            c.checkpoint, c.start_ok = (lambda: None), (lambda n, backup: True)
            c.done_times, c.session = [], {"shots": 0}
            os.makedirs(os.path.join(tmp, "plans"))
            mp4 = os.path.join(tmp, "plans", "essai.mp4")
            with open(mp4, "wb") as f:
                f.write(b"x")
            fr = int(c.shot(last)["frames_src"]) if c.shot(last).get("frames_src") else 81
            item = {"n": last, "mode": "main", "seed": 100 + last, "rife": "rife", "frames_src": fr, "t0": 0.0,
                    "camera": None, "tag": "p"}
            q = {"pass": False, "problems": [], "suspect": ["transformation progressive"],
                 "frames": (fr - 1) * clip.INTERP + 1}
            c.attempt_failed(item, q, mp4)  # meilleur essai gardé, reprise main+1000 en file
            self.assertIn(last, c.best)
            self.assertEqual([it["n"] for it in c.pending], [last])
            clock[0] = 8200.0  # porte fermée
            self.assertIsNone(c.next_item())
            self.assertIsNone(c.stop_reason)
            r = c.rec(last)
            self.assertEqual((r["status"], r["accepted"], c.shot(last).get("dropped")), ("done", True, None))
            self.assertEqual((c.state["fallback"], c.best), ([last], {}))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "w", r["file"])))

    def test_echeance_acceptes_proteges_de_la_degradation(self):
        """tail_reuse garde les meilleurs essais des plans 7 et 14 ; le shot_done du plan 7 appelle checkpoint, donc
        maybe_degrade : le plan 14, pas encore fait, ne doit pas être converti (supprimé, créneau repris d'un voisin)
        puis marqué fait quand même."""
        layout = [("intro", 0.0), ("verse", 5.1), ("chorus", 24.3), ("verse", 43.5)]
        clock = [0.0]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(clip, "log", _quiet), \
                mock.patch.object(clip.Clip, "wpath", lambda self, rel: os.path.join(tmp, "w", rel)):
            c = self._tail_clip(layout, (7, 14), clock)
            c.tmp, c.seq, c.rife = tmp, 7, "rife"
            c.done_times, c.session = [], {"shots": 0}
            c.save_state, c.checkpoint = (lambda: None), c.maybe_degrade
            os.makedirs(os.path.join(tmp, "plans"))
            for n in (7, 14):
                c.rec(n)["tries"] = [{"mode": "main", "pass": False}]
                path = os.path.join(tmp, "plans", f"meilleur_{n:03d}.mp4")
                open(path, "wb").close()
                fr = int(c.shot(n)["frames_src"])
                item = {"n": n, "mode": "main", "seed": 100 + n, "rife": "rife", "frames_src": fr, "t0": 0.0,
                        "camera": None, "tag": f"p{n}"}
                q = {"pass": False, "problems": [], "suspect": ["transformation progressive"],
                     "frames": (fr - 1) * clip.INTERP + 1}
                c.best[n] = {"score": 1, "path": path, "q": q, "item": item}
            self.assertFalse(self._tail_clip(layout, (7, 14), [0.0]).reassign(14, quiet=True))  # 14 : pas de reprise simple
            clock[0] = c.deadline.stop_at - c.post_estimate() - 200.0  # porte fermée, montage encore possible
            segs14 = list(c.shot(14)["segments"])
            self.assertIsNone(c.next_item())
            self.assertIsNone(c.stop_reason)
            for n in (7, 14):
                r = c.rec(n)
                self.assertEqual((r["status"], r["accepted"], c.shot(n).get("dropped")), ("done", True, None), n)
                self.assertTrue(os.path.isfile(os.path.join(tmp, "w", r["file"])))
            self.assertEqual([c.sb["segments"][k]["shot"] for k in segs14], [14] * len(segs14))
            self.assertEqual((sorted(c.state["fallback"]), c.inflight, c.best), ([7, 14], {}, {}))
            cuts.check_links(c.sb["segments"], c.sb["shots"])

    def test_echeance_todo_de_la_suite(self):
        """result.todo (write_partial, hard_failure) compte les plans repris à l'échéance, que la suite refait ;
        après un échec des contrôles finaux, la suite ne refait que le montage : reprise gardée, pas dans todo."""
        bridge = [("intro", 0.0), ("verse", 5.1), ("bridge", 24.3), ("verse", 43.5)]
        with mock.patch.object(clip, "log", _quiet):
            c = self._tail_clip(bridge, (5,), [7700.0])
            self.assertIsNone(c.next_item())
            self.assertEqual((c.todo_ns(), c.suite_todo(), c.suite_todo("final")), ([], [5], []))
            self.assertEqual(c.suite_todo("fallback"), [5])
            c.state["fallback"].append(9)  # autre plan en repli : refait seulement après « trop de plans ratés »
            self.assertEqual((c.suite_todo(), c.suite_todo("fallback")), ([5], [5, 9]))
            c.state["fallback"].remove(9)
            for kind, todo, status in ((None, [5], "todo"), ("final", [], "fallback")):
                job = mock.Mock(result={"outputs": {}})
                c.job, c.close_session, c.done_ns = job, (lambda: None), (lambda: [])
                c.hard_failure(clip.ClipError("x", kind) if kind else RuntimeError("x"))
                self.assertEqual(job.result["todo"], todo, kind)
                d = clip.Clip.__new__(clip.Clip)
                d.warnings, d.lock = [], threading.RLock()
                with mock.patch.object(clip.Clip, "wpath", lambda self, rel: __file__):
                    d.adopt_previous(json.loads(json.dumps(c.state)))
                self.assertEqual((d.rec(5)["status"], "tail" in d.rec(5)), (status, False), kind)
                self.assertEqual(d.todo_ns(), todo, kind)
                c.state.pop("clip_error", None)

    def _stale_best(self, c, tmp, n, short=4, score=1):
        """Meilleur essai de n fait avant un allongement du plan (frames_src - short)."""
        os.makedirs(os.path.join(tmp, "plans"), exist_ok=True)
        path = os.path.join(tmp, "plans", f"meilleur_{n:03d}.mp4")
        open(path, "wb").close()
        fr = int(c.shot(n)["frames_src"]) - short
        item = {"n": n, "mode": "main", "seed": 100 + n, "rife": "rife", "frames_src": fr, "t0": 0.0,
                "camera": None, "tag": f"p{n}"}
        q = {"pass": False, "problems": [], "suspect": ["transformation progressive"],
             "frames": (fr - 1) * clip.INTERP + 1}
        c.best[n] = {"score": score, "path": path, "q": q, "item": item}
        return path

    def test_meilleur_essai_trop_court_jamais_accepte(self):
        """Plan allongé par maybe_degrade (source d'un créneau repris) après son meilleur essai : l'essai, trop court
        pour ses créneaux, ferait échouer le montage à chaque suite. Effacé par maybe_degrade ; jamais accepté par
        tail_reuse ni attempt_failed ; jamais préféré à un essai neuf de la bonne longueur."""
        chorus = [("intro", 0.0), ("verse", 5.1), ("chorus", 24.3), ("verse", 43.5)]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(clip, "log", _quiet):
            # maybe_degrade : plan allongé -> meilleur essai effacé
            clock = [0.0]
            c = self._tail_clip(chorus, (7,), clock)
            c.tmp, c.save_state, c.done_times = tmp, (lambda: None), []
            path = self._stale_best(c, tmp, 7, short=0)

            def grow(segs, shots, target, **k):
                shots[7]["frames_src"] = int(shots[7]["frames_src"]) + 4
                return 1
            clock[0] = c.deadline.stop_at - c.post_estimate() - 100.0
            with mock.patch.object(clip.time, "time", lambda: clock[0]), \
                    mock.patch.object(clip.cuts, "reuse_more", side_effect=grow):
                c.maybe_degrade()
            self.assertEqual((c.best, os.path.exists(path)), ({}, False))

            # tail_reuse : pas d'acceptation d'un essai trop court (reprise relevée, ou état rendu tel quel)
            c = self._tail_clip(chorus, (), [7700.0])
            last = max(sh["n"] for sh in c.live())
            c.rec(last).update({"status": "todo", "tries": []})
            c.pending.append({"n": last, "mode": "main", "seed": 1, "rife": "rife"})
            for k in range(7):
                c.sb["segments"][k]["reuse"] = True
            self._stale_best(c, tmp, last)
            self.assertFalse(c.best_fits(last))
            c.next_item()
            self.assertNotEqual(c.rec(last).get("accepted"), True)
            self.assertNotEqual(c.rec(last)["status"], "done")

            # attempt_failed (secours raté) : essai trop court effacé, plan raté (reprise d'un voisin ou repli)
            c = self._tail_clip(chorus, (), [0.0])
            c.rec(last).update({"status": "todo", "tries": [{"mode": "main"}, {"mode": "main"}]})
            path = self._stale_best(c, tmp, last)
            fr = int(c.shot(last)["frames_src"])
            item = {"n": last, "mode": "backup", "seed": 2100, "rife": "rife", "frames_src": fr, "t0": 0.0,
                    "camera": None, "tag": "b"}
            c.inflight[last] = item
            with mock.patch.object(c, "shot_failed") as failed, mock.patch.object(c, "shot_done") as done:
                c.attempt_failed(item, {"pass": False, "problems": ["image figée 2.00 s"], "suspect": [],
                                        "frames": (fr - 1) * clip.INTERP + 1})
            done.assert_not_called()
            failed.assert_called_once()
            self.assertEqual((c.best, os.path.exists(path)), ({}, False))

            # keep_best : un essai neuf de la bonne longueur remplace l'ancien, même avec plus de soupçons
            c = self._tail_clip(chorus, (), [0.0])
            c.tmp, c.seq = tmp, 3
            self._stale_best(c, tmp, last, score=0)
            mp4 = os.path.join(tmp, "plans", "p_neuf.mp4")
            open(mp4, "wb").close()
            new = dict(item, mode="main", tag="neuf")
            c.keep_best(last, new, {"problems": [], "suspect": ["a", "b"], "frames": (fr - 1) * clip.INTERP + 1},
                        mp4, (fr - 1) * clip.INTERP + 1)
            self.assertTrue(c.best_fits(last))
            self.assertEqual(c.best[last]["item"]["tag"], "neuf")

    def test_suite_garde_le_montage_prudent(self):
        """Échec des contrôles finaux, puis suite au montage prudent finie en sortie partielle : la suite suivante
        monte encore prudemment (le marqueur reste dans l'état)."""
        with mock.patch.object(clip, "log", _quiet):
            c = self._tail_clip([("intro", 0.0), ("verse", 5.1), ("chorus", 24.3)], (), [0.0])
            st = json.loads(json.dumps(c.state))
            st["clip_error"] = {"kind": "final", "message": "x"}

            def suite(prev):
                d = clip.Clip.__new__(clip.Clip)
                d.warnings, d.lock, d.safe_montage = [], threading.RLock(), False
                with mock.patch.object(clip.Clip, "wpath", lambda self, rel: __file__):
                    d.adopt_previous(json.loads(json.dumps(prev)))
                return d
            b = suite(st)  # suite B : montage prudent
            self.assertTrue(b.safe_montage)
            b.state.pop("clip_error", None)  # B finie en sortie partielle : pas d'échec « final » dans son état
            self.assertTrue(suite(b.state).safe_montage)  # suite C : toujours prudente

    def test_job_ok_suit_partial(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "WORK", tmp):
            for partial, ok in ((True, False), (False, True), (None, True)):
                job = common.Job({"type": "clip", "id": "x"})

                def fn(j, partial=partial):
                    if partial is not None:
                        j.result["partial"] = partial
                job.run(fn)
                self.assertEqual(job.result["ok"], ok)
                with open(os.path.join(tmp, "result.json")) as f:
                    self.assertEqual(json.load(f)["ok"], ok)
            job = common.Job({"type": "clip", "id": "x"})

            def boom(j):
                j.result["partial"] = True
                raise RuntimeError("panne")
            with mock.patch("traceback.print_exc"):
                job.run(boom)
            self.assertFalse(job.result["ok"])
            self.assertIn("panne", job.result["error"])

    def test_sortie_montee_et_resultat_de_la_chanson(self):
        with tempfile.TemporaryDirectory() as root:
            for slug in ("vocalia-c-s1-a", "vocalia-c-s1"):
                os.makedirs(os.path.join(root, "x", slug))
                open(os.path.join(root, "x", slug, "chanson.mp3"), "wb").close()
            d = clip.find_mounted("vocalia-c-s1", root, "chanson.mp3")
            self.assertEqual(os.path.basename(d), "vocalia-c-s1")
            self.assertIsNone(clip.find_mounted("vocalia-c-s2", root, "chanson.mp3"))
            self.assertIsNone(clip.find_mounted("", root, "chanson.mp3"))
            p = {"songId": "s1", "audio": {"kind": "kernel", "kernel": "u/vocalia-c-s1", "file": "chanson.mp3"}}
            with self.assertRaisesRegex(RuntimeError, "pas la bonne version"):
                clip.mounted_song_result(p, root=root)  # result.json absent
            good = {"type": "song", "id": "s1", "ok": True, "outputs": {"audio": "chanson.mp3"}}
            for bad, why in (({"id": "s2"}, "identifiant"), ({"ok": False}, "chanson en échec"),
                             ({"type": "clip"}, "type"), ({"outputs": {"audio": "autre.mp3"}}, "fichier audio")):
                with open(os.path.join(d, "result.json"), "w") as f:
                    json.dump({**good, **bad}, f)
                with self.assertRaisesRegex(RuntimeError, why):
                    clip.mounted_song_result(p, root=root)
            with open(os.path.join(d, "result.json"), "w") as f:
                json.dump(good, f)
            self.assertEqual(clip.mounted_song_result(p, root=root)["id"], "s1")
            self.assertIsNone(clip.mounted_song_result({"audio": {"kind": "url"}}, root=root))

    def test_lien_du_relais(self):
        c = clip.Clip.__new__(clip.Clip)
        url = "https://worker.invalid/api/media/c1/part?k=vocalia-v-c1&v=2&exp=1&sig=s"
        self.assertEqual(c.relay_url(url, "clip/etat.json"), url + "&f=clip/etat.json")
        self.assertEqual(c.relay_url("https://w.invalid/p", "clip/cles/cle_001.png"),
                         "https://w.invalid/p?f=clip/cles/cle_001.png")
        for bad in ("../secret", "clip//x", "/etc/passwd", ".cache", "clip/../x", ""):
            with self.assertRaises(ValueError):
                c.relay_url(url, bad)

    def test_graine_wan_decalee_pour_une_phase_2_neuve(self):
        c = clip.Clip.__new__(clip.Clip)
        c.p = {"seed": 500}
        c.state = {"seed": 100, "shots": {"3": {"status": "todo", "tries": []}},
                   "storyboard": {"shots": [{"n": i, "seed": 100 + i} for i in range(4)]}}
        self.assertEqual(c.wan_seed(3), 503)  # phase 2 neuve, nouvelle graine du Worker
        self.assertEqual(c.state["wan_shift"], 400)
        c.p = {"seed": 100}
        self.assertEqual(c.wan_seed(3), 503)  # décalage gardé par les suites
        c.state = {"seed": 100, "shots": {"3": {"status": "todo", "tries": [{"mode": "main", "seed": 103}]}},
                   "storyboard": {"shots": [{"n": i, "seed": 100 + i} for i in range(4)]}}
        c.p = {"seed": 500}
        self.assertEqual(c.wan_seed(3), 103)  # essais déjà faits : graines inchangées

    def test_rythme_mesure_serveurs_en_phase(self):
        """rate() : deux serveurs indépendants en phase finissent leurs plans par paires (banc M3 : 823 s par plan,
        57 s d'écart) ; le rythme reste d'environ 411 s par plan quel que soit le nombre de plans faits (jamais 57 s,
        sinon maybe_degrade ne voit pas l'échéance). Pipeline régulier (« experts ») et un seul GPU : inchangés."""
        c = clip.Clip.__new__(clip.Clip)
        c.servers, c.dead = [mock.Mock(gpu=0), mock.Mock(gpu=1)], set()
        c.p, c.gpus, c.state, c.done_times = {"schedule": "independent"}, 2, {"latency": []}, []
        for k in range(1, 8):
            for t in (k * 823.0 - 57.0, k * 823.0):
                c.done_times.append(t)
                c.state["latency"].append(823.0)
                self.assertAlmostEqual(c.rate(), 411.5, delta=1.0, msg=f"{len(c.done_times)} plans faits")
        c.done_times = []
        for i in range(12):  # pipeline régulier : un plan toutes les 400 s
            c.done_times.append(i * 400.0)
            if i >= 3:
                self.assertAlmostEqual(c.rate(), 400.0, msg=f"{i + 1} plans faits")
        c.dead = {1}  # un seul serveur : écarts voisins, comme avant
        c.done_times = [0.0, 800.0, 1600.0]
        self.assertAlmostEqual(c.rate(), 800.0)

    def test_textes_wan_sur_un_serveur_en_service(self):
        """GPU 1 mis de côté pendant les images clés (ServerDown, self.dead) : les prompts de mouvement sont encodés
        sur le GPU 0, qui fera seul tous les plans, et non sur le serveur mort (ComfyError, job en échec) ; plus aucun
        serveur en service : erreur claire."""
        class Srv:
            def __init__(self, gpu):
                self.gpu, self.freed = gpu, 0

            def free(self):
                self.freed += 1

        c = clip.Clip.__new__(clip.Clip)
        c.servers, c.dead = [Srv(0), Srv(1)], set()
        c.state = {"storyboard": {"shots": [{"n": i, "motion_prompt": f"m{i}", "backup": {"motion_prompt": f"b{i}"}}
                                            for i in range(2)]}}
        used = []

        def encode(s, kind, texts):
            used.append((s.gpu, kind))
            return {k: f"c_{k}" for k in texts}
        with mock.patch.object(c, "encode_texts", side_effect=encode):
            self.assertEqual(c.encode_wan([0, 1]), {"m000": "c_m000", "n000": "c_n000", "m001": "c_m001",
                                                    "n001": "c_n001"})
            self.assertEqual(used, [(1, "wan")])  # deux serveurs en service : le dernier, comme avant
            c.dead.add(1)
            c.encode_wan([1])
            self.assertEqual(used[-1], (0, "wan"))
            self.assertEqual([s.freed for s in c.servers], [1, 1])
            c.dead.add(0)
            with self.assertRaisesRegex(RuntimeError, "aucun serveur ComfyUI utilisable"):
                c.encode_wan([1])
        self.assertEqual(len(used), 2)

    def test_suite_apres_echec_refait_rates_et_repris(self):
        """Suite d'une session en échec (R4) : plans ratés refaits avec d'autres graines (+3000) ; après « trop de
        plans ratés » (clip_error « fallback »), plans repris d'un voisin rendus à leurs créneaux d'origine et plans
        de secours refaits ; après un échec des contrôles finaux (« final »), montage prudent, reprises gardées."""
        bpm, D = 100.0, 60.0
        beats = [round(0.3 + i * 0.6, 4) for i in range(int((D - 0.3) / 0.6) + 1)]
        plan = [("intro", 0.0), ("verse", 5.1), ("chorus", 24.3), ("verse", 43.5)]
        secs, occ = [], {}
        for i, (lab, t) in enumerate(plan):
            occ[lab] = occ.get(lab, 0) + 1
            secs.append({"label": lab, "occurrence": occ[lab], "s": t, "e": plan[i + 1][1] if i + 1 < len(plan)
                         else D, "conf": 1.0, "lines": []})
        tl = {"v": 1, "duration_s": D, "bpm": bpm, "beats_per_bar": 4, "free_tempo": False, "beats": beats,
              "downbeats": beats[::4], "sections": secs, "lines": []}

        def setup(work, kind):
            pl = cuts.plan(tl)
            shots, segs = pl["shots"], pl["segments"]
            for sh in shots:
                sh.update({"seed": 100 + sh["n"], "files": {"video": f"clip/plans/plan_{sh['n']:03d}.mp4"}})
            st = {"seed": 100, "storyboard": {"segments": segs, "shots": shots}, "shots": {}, "fallback": [],
                  "keys": {}, "refs": {}, "warnings": [], "clip_error": {"kind": kind, "message": "essai"}}
            os.makedirs(os.path.join(work, "clip", "plans"), exist_ok=True)
            for sh in shots:
                rel = sh["files"]["video"]
                open(os.path.join(work, rel), "wb").close()
                st["shots"][str(sh["n"])] = {"status": "done", "file": rel, "mode": "main",
                                             "tries": [{"mode": "main", "seed": sh["seed"], "pass": True}]}
            c = clip.Clip.__new__(clip.Clip)
            c.lock, c.warnings, c.safe_montage, c.p, c.state = threading.RLock(), [], False, {"seed": 100}, st
            ns = [sh["n"] for sh in shots if sh["segments"]]
            a, b, cc = ns[1], ns[-2], ns[-1]
            st["shots"][str(a)].update({"status": "failed", "tries": [{"mode": "backup", "seed": 1, "pass": False}]})
            st["shots"][str(a)].pop("file")
            os.remove(os.path.join(work, shots[a]["files"]["video"]))
            before = {k: (g["shot"], g.get("var"), g.get("window"), g.get("reuse")) for k, g in enumerate(segs)}
            b_segs = list(shots[b]["segments"])
            self.assertTrue(c.reassign(b))  # plan b repris d'un voisin
            self.assertNotEqual({k: segs[k]["shot"] for k in b_segs}, {k: b for k in b_segs})
            st["shots"][str(cc)]["mode"] = "backup"  # plan cc fait en secours
            st["fallback"] += [cc, a]
            return c, st, a, b, cc, before, b_segs

        with tempfile.TemporaryDirectory() as work, mock.patch.object(common, "WORK", work):
            c, st, a, b, cc, before, b_segs = setup(work, "fallback")
            c.adopt_previous(st)
            sb = st["storyboard"]
            self.assertNotIn("clip_error", st)
            self.assertEqual(st["fallback"], [])
            for n in (a, b, cc):
                r = st["shots"][str(n)]
                self.assertEqual((r["status"], r["tries"], r["seed_shift"]), ("todo", [], clip.SEED_RESET), n)
                self.assertNotIn("file", r)
                self.assertEqual(sb["shots"][n]["status"], "todo")
            self.assertEqual(st["shots"][str(a)]["old_tries"][0]["mode"], "backup")
            self.assertFalse(os.path.exists(os.path.join(work, sb["shots"][cc]["files"]["video"])))
            self.assertEqual(sb["shots"][b]["segments"], sorted(b_segs))  # créneaux d'origine rendus
            self.assertFalse(sb["shots"][b]["dropped"])
            self.assertNotIn("moved", st["shots"][str(b)])
            self.assertEqual({k: (g["shot"], g.get("var"), g.get("window"), g.get("reuse"))
                              for k, g in enumerate(sb["segments"])}, before)
            cuts.check_links(sb["segments"], sb["shots"])
            self.assertEqual(c.wan_seed(a), 100 + a + clip.SEED_RESET)
            self.assertFalse(c.safe_montage)
            self.assertTrue(any(w.startswith("suite : 3 plan(s)") for w in c.warnings), c.warnings)

        with tempfile.TemporaryDirectory() as work, mock.patch.object(common, "WORK", work):
            c, st, a, b, cc, before, b_segs = setup(work, "final")
            c.adopt_previous(st)
            self.assertTrue(c.safe_montage)
            self.assertEqual(st["shots"][str(a)]["status"], "todo")  # plan raté : toujours refait
            self.assertEqual(st["shots"][str(b)]["status"], "fallback")  # reprise gardée
            self.assertEqual(st["shots"][str(cc)]["status"], "done")
            self.assertEqual(st["fallback"], [b, cc])

        # result.todo de l'échec (hard_failure) : les plans que la suite refera vraiment, c'est-à-dire todo_ns() après
        # adopt_previous. « fallback » : aussi les plans repris d'un voisin (hors de live()) et faits en secours (déjà
        # dans done), sinon le Worker dimensionne la suite sur le seul plan raté ; « final » : todo_ns() seul.
        for kind, want in (("fallback", lambda a, b, cc: sorted([a, b, cc])), ("final", lambda a, b, cc: [a])):
            with tempfile.TemporaryDirectory() as work, mock.patch.object(common, "WORK", work):
                c, st, a, b, cc, before, b_segs = setup(work, kind)
                st.pop("clip_error")
                c.job = common.Job({"type": "clip", "id": "x"})
                self.assertEqual(c.todo_ns(), [a], kind)
                with mock.patch.object(c, "close_session"), mock.patch.object(c, "meta", return_value={}):
                    c.hard_failure(clip.ClipError("essai", kind=kind))
                r = c.job.result
                self.assertEqual(r["clip_error"], {"kind": kind})
                self.assertEqual(st["clip_error"]["kind"], kind)
                self.assertEqual(r["todo"], want(a, b, cc), kind)
                self.assertIn(cc, r["done"])
                c.adopt_previous(st)  # la suite
                self.assertEqual(c.todo_ns(), r["todo"], kind)

    @unittest.skipUnless(HAS_FF, "ffmpeg absent")
    def test_sonde_ffmpeg(self):
        pr = clip.probe_ffmpeg()
        self.assertTrue(pr["ok"], pr)
        self.assertEqual(set(pr), {"ok", "missing", "libass", "libfribidi", "libharfbuzz", "version"})
        self.assertIsInstance(pr["libass"], bool)
        self.assertTrue(pr["version"].startswith("ffmpeg"))

    @unittest.skipUnless(HAS_FF, "ffmpeg absent")
    def test_interpolation_cpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            start = picture(5, 160, 96)
            paths = []
            for i, f in enumerate(shot_frames(start, 9, 1)):
                p = os.path.join(tmp, f"p001_m1_{i + 1:05d}_.png")
                _png(f, p)
                paths.append(p)
            info = clip.cpu_interpolate(paths, os.path.join(tmp, "plan.mp4"), expected=17, workdir=tmp)
            self.assertEqual((info["frames"], info["fps"]), (17, 32.0))
            with self.assertRaises(RuntimeError):
                clip.cpu_interpolate(paths, os.path.join(tmp, "x.mp4"), expected=18, workdir=tmp)

    @unittest.skipUnless(HAS_FF, "ffmpeg absent")
    def test_reinterpolation_plan_coupe(self):
        """Plan RIFE dont le seul défaut est une coupe nette : images d'origine (une sur deux, noms ComfyUI réels
        <préfixe>_00001_.png, _00003_ ... : numérotation à trous) réinterpolées sur CPU avec détection de scène, plan
        livré avec la coupe gardée, sans nouvel essai Wan."""
        with tempfile.TemporaryDirectory() as tmp:
            a = picture(5, 160, 96)
            b = np.ascontiguousarray(255 - picture(77, 160, 96)[..., ::-1])  # autre scène, très différente
            seq = list(shot_frames(a, 21, 2)) + list(shot_frames(b, 21, 2))[1:]  # 41 images d'origine, 81 après x2
            paths = []
            for i, f in enumerate(seq):
                p = os.path.join(tmp, f"p003_m5_{i + 1:05d}_.png")
                _png(f, p)
                paths.append(p)
            random.Random(3).shuffle(paths)  # ordre de la liste quelconque : seuls les numéros comptent
            c = clip.Clip.__new__(clip.Clip)
            c.tmp, c.probe, c.lock, c.stage_times, c.best, c.seq = tmp, {"missing": []}, threading.RLock(), {}, {}, 0
            c.state = {"shots": {}}
            done, failed = [], []
            c.shot_done = lambda it, mp4, q, accepted=False: done.append((it, q, os.path.isfile(mp4)))
            c.attempt_failed = lambda it, q, mp4=None: failed.append(q)
            item = {"n": 3, "tag": "p003_m5", "frames_src": 41, "rife": video.RIFE, "camera": "push_in",
                    "mode": "main", "seed": 7}
            c.post_shot(item, paths)
            self.assertEqual(failed, [])
            self.assertEqual(len(done), 1)
            it, q, exists = done[0]
            self.assertEqual((it["mode"], it["rife"], exists), ("reinterp", None, True))
            self.assertEqual((q["pass"], q["cut_kept"], q["frames"], q["problems"], q["suspect"]),
                             (True, True, 81, [], []))
            tries = c.state["shots"]["3"]["tries"]
            self.assertEqual([(t["mode"], t["cut"], t["pass"]) for t in tries], [("main", True, False)])
            self.assertFalse(any(os.path.exists(p) for p in paths))  # PNG du plan supprimés


# ---------------------------------------------------------------- essais complets


@unittest.skipUnless(HAS_FF, "ffmpeg absent")
class EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="vocalia_clip_e2e_")
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        cls.input = os.path.join(cls.root, "input")
        os.makedirs(cls.input)
        # Chanson générée de 30 s, sortie montée du notebook de la chanson (MP3 + result.json).
        song = os.path.join(cls.input, "vocalia-c-s1")
        os.makedirs(song)
        wav = synth_song(os.path.join(cls.root, "s1.wav"), 30.0, 100, seed=11)
        ffmpeg("-i", wav, "-c:a", "libmp3lame", "-b:a", "192k", os.path.join(song, "chanson.mp3"))
        with open(os.path.join(song, "result.json"), "w") as f:
            json.dump({"type": "song", "id": "s1", "ok": True, "outputs": {"audio": "chanson.mp3"},
                       "meta": {"bpm": 100, "duration_s": 30.0, "caption": "French pop, acoustic guitar, light"}}, f)
        # Chanson importée de 75 s (M4A AAC-LC), servie par le faux lien signé.
        wav2 = synth_song(os.path.join(cls.root, "imp.wav"), 75.0, 100, seed=12)
        cls.m4a = os.path.join(cls.root, "importee.m4a")
        ffmpeg("-i", wav2, "-c:a", "aac", "-b:a", "160k", cls.m4a)
        cls.words30, end30 = sung_words(LYRICS_30S)
        assert end30 < 29.0, end30
        cls.words75, end75 = import_words(IMPORT_STANZAS)
        assert end75 < 73.0, end75

    # -------------------------------------------------- outils

    @contextlib.contextmanager
    def session(self, name, work_root=None):
        """Dossiers d'une session Kaggle : /kaggle/working, /tmp/vocalia et ComfyUI propres à la session. work_root :
        dossier de travail sur un autre système de fichiers que /tmp (deux disques sur Kaggle : pas de os.replace
        ni de os.rename entre les deux)."""
        if work_root:
            work = tempfile.mkdtemp(prefix=f"vocalia_{name}_", dir=work_root)
            self.addCleanup(shutil.rmtree, work, True)
        else:
            work = os.path.join(self.root, name, "working")
            os.makedirs(work)
        tmp = os.path.join(self.root, name, "tmp")
        os.makedirs(tmp)
        croot = os.path.join(tmp, "ComfyUI")
        with mock.patch.object(common, "WORK", work), mock.patch.object(common, "TMP", tmp), \
                mock.patch.object(comfy, "ROOT", croot), \
                mock.patch.object(comfy, "EMBEDDINGS", os.path.join(croot, "models", "embeddings")):
            yield work

    def run_job(self, params, deps, deadline=None):
        job = common.Job(params)
        ctx = mock.patch.object(clip, "Deadline", deadline) if deadline else contextlib.nullcontext()
        quiet = contextlib.nullcontext() if VERBOSE else mock.patch("traceback.print_exc")
        with ctx, quiet:
            job.run(lambda j: clip.run(j, deps))
        with open(os.path.join(common.WORK, "result.json"), encoding="utf-8") as f:
            disk = json.load(f)
        self.assertEqual(disk["ok"], job.result["ok"])
        return job.result

    def params30(self, **kw):
        p = {"type": "clip", "id": "c1", "songId": "s1", "title": "Bon voyage",
             "songDescription": "Une chanson douce pour souhaiter bon voyage à une amie qui part en bateau.",
             "lyrics": LYRICS_30S, "caption": "French pop, acoustic guitar, light", "description": "",
             "visualStyle": "aquarelle", "format": "16:9", "language": "fr", "style": "pop", "voice": "femme",
             "seed": 4242, "songDurationS": 30.0, "deadline_s": 41400,
             "audio": {"kind": "kernel", "kernel": "exemple/vocalia-c-s1", "version": 1, "file": "chanson.mp3"},
             "progress_url": "https://worker.invalid/api/progress/c1?exp=1&sig=s"}
        p.update(kw)
        return p

    def check_contract(self, res, work, D, karaoke, fmt, recheck=True):
        """result.json du clip terminé (1.3) ; contrôles finaux refaits sur clip.mp4 si recheck (la version sans
        paroles n'est gardée par le pipeline que si elle passe les mêmes contrôles)."""
        self.assertTrue(res["ok"], res.get("error"))
        self.assertIsNone(res["error"])
        self.assertIs(res["partial"], False)
        self.assertEqual(res["todo"], [])
        out, meta, qa = res["outputs"], res["meta"], res["qa"]
        self.assertEqual(out["video"], "clip.mp4")
        self.assertEqual(out["video_plain"], "clip_sans_paroles.mp4" if karaoke else None)
        self.assertEqual(out["poster"], "affiche.jpg")
        self.assertEqual(out["size_bytes"], os.path.getsize(os.path.join(work, "clip.mp4")))
        for k in ("video", "video_plain", "poster", "sheet", "storyboard", "keys_sheet"):
            if out.get(k):
                self.assertTrue(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", out[k]), out[k])
                self.assertTrue(os.path.isfile(os.path.join(work, out[k])), out[k])
        self.assertAlmostEqual(meta["duration_s"], D, delta=0.05)
        self.assertAlmostEqual(meta["song_duration_s"], D, delta=0.05)
        self.assertEqual((meta["fps"], meta["format"]), (32, fmt))
        self.assertEqual(meta["karaoke"]["enabled"], karaoke, meta["karaoke"])
        tm = meta["timings_model"]
        self.assertTrue(set(tm) >= {"fixe_s", "par_plan_s", "post_s"} and tm["par_plan_s"] > 0, tm)
        self.assertTrue(qa["verdict"]["pass"], qa["verdict"])
        self.assertAlmostEqual(qa["signal"]["duration_s"], D, delta=0.05)
        W, H = meta["size"]
        self.assertEqual((W, H), montage.OUT_SIZES[fmt])  # 1280x720 ou 720x1280 hors essai
        with open(os.path.join(work, "storyboard.json"), encoding="utf-8") as f:
            sb = json.load(f)
        segs = sorted(sb["segments"], key=lambda g: g["k"])
        self.assertTrue(qa["final"]["pass"], qa["final"].get("issues"))
        self.assertEqual(int(qa["final"]["video"]["nb_read_frames"]), int(round(D * 32)))
        if recheck:
            wav = os.path.join(common.TMP, "clip", "chanson", "chanson.wav")
            fin = clip_qa.check_final(os.path.join(work, out["video"]), wav, D, 32, int(round(D * 32)),
                                      planned_cuts=clip_qa.planned_cuts(segs), W=W, H=H)
            self.assertTrue(fin["pass"], fin["issues"])
        else:
            info = montage.probe_video(os.path.join(work, out["video"]), count=False)
            self.assertEqual((info["width"], info["height"]), (W, H))
        with Image.open(os.path.join(work, out["poster"])) as im:
            self.assertEqual(im.size, (W, H))
        with open(os.path.join(work, clip.STATE), encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual(st["phase"], 2)
        return st, sb

    def check_posts(self, posts, phase):
        self.assertTrue(posts)
        for b in posts:
            self.assertLessEqual(set(b), {"phase", "step", "done", "total", "rate_s", "eta_s"}, b)
            self.assertEqual(b["phase"], phase)
            self.assertIn(b["step"], ("demarrage", "analyse", "storyboard", "images", "animation", "montage",
                                      "controles"))
        return [b["step"] for b in posts]

    def no_frames_left(self):
        left = [f for r, _, fs in os.walk(os.path.join(common.TMP, "clip", "comfy")) for f in fs
                if f.endswith(".png") and not f.startswith("ref_")]
        self.assertEqual(left, [])

    # -------------------------------------------------- chanson générée, un seul notebook

    def test_chanson_generee_30s_experts_karaoke(self):
        world = World(black_keys={1: 1}, frozen={2: 1}, lo_errors=2)
        deps = FakeDeps(self.input, world, heard(self.words30), 30.0)
        with self.session("gen30") as work:
            res = self.run_job(self.params30(schedule="experts"), deps)
            st, sb = self.check_contract(res, work, 30.0, karaoke=True, fmt="16:9")
            meta = res["meta"]
            self.assertEqual(meta["karaoke"]["reason"], "")
            self.assertNotIn("lyrics_transcribed", meta)
            self.assertEqual((meta["seed"], meta["source"], meta["language"]), (4242, "generee", "fr"))
            # deux erreurs ComfyUI de suite sur l'expert faible : bascule sur deux serveurs indépendants
            self.assertEqual(meta["schedule"], "experts->independent")
            warn = " | ".join(res["qa"]["verdict"]["warnings"])
            self.assertIn("bascule", warn)
            kinds = {(g, k) for g, k in world.graphs}
            self.assertTrue({(0, "wan_high"), (1, "wan_low"), (0, "wan_full"), (1, "wan_full")} <= kinds, kinds)
            self.assertEqual(world.rejected, [])
            # image clé 1 noire au premier essai : graine + 1000
            self.assertEqual(world.keys[1], 2)
            self.assertEqual(st["keys"]["1"]["seed"], sb["shots"][1]["seed"] + clip.SEED_RETRY)
            self.assertEqual(st["keys"]["1"]["kind"], "retry")
            # plan 2 figé au premier rendu : refusé puis refait
            tries = st["shots"]["2"]["tries"]
            self.assertTrue(any(not t["pass"] and any("figée" in p or "mouvement" in p for p in t["problems"])
                                for t in tries), tries)
            self.assertEqual(st["shots"]["2"]["status"], "done")
            self.assertEqual(meta["shots_fallback"], len(st["fallback"]))
            self.assertLessEqual(len(st["fallback"]), clip.FALLBACK_MAX * len(sb["shots"]))
            for n, r in st["shots"].items():
                self.assertIn(r["status"], ("done", "fallback", "dropped"), (n, r))
            self.assertEqual(sorted(res["done"]), sorted(int(n) for n, r in st["shots"].items()
                                                         if r["status"] == "done"))
            self.assertFalse(sb["stats"]["degraded"])
            steps = self.check_posts(deps.posts, None)
            for s in ("demarrage", "analyse", "storyboard", "images", "animation", "montage", "controles"):
                self.assertIn(s, steps)
            self.assertIn(("whisper", "cuda:1"), deps.calls)
            self.assertIn("libere", deps.calls)
            self.assertEqual(deps.calls[0], "install")
            self.assertEqual(deps.downloads, [])
            self.no_frames_left()
            self.assertTrue(all(s.httpd is None for s in deps.made))  # serveurs arrêtés

    # -------------------------------------------------- import de 75 s, 9:16

    @contextlib.contextmanager
    def after_storyboard(self, fn):
        """Pannes posées une fois la découpe connue : fn(plans vivants) juste avant le premier graphe ComfyUI (les
        numéros de plans ne sont connus qu'après le storyboard)."""
        orig, seen = FakeComfy.execute, []

        def execute(srv, g):
            if not seen:
                with open(os.path.join(common.WORK, "storyboard.json"), encoding="utf-8") as f:
                    seen.append([sh["n"] for sh in json.load(f)["shots"] if sh.get("segments")])
                fn(seen[0])
            return orig(srv, g)
        with mock.patch.object(FakeComfy, "execute", execute):
            yield seen

    def test_import_75s_vertical_paroles_reconnues(self):
        """Paramètres exactement comme clipBaseParams du Worker pour un import (titre déjà nettoyé, style
        « dessin-anime », langue et mélange null, karaoké « off », audio par chemin + lien signé). Pannes : une erreur
        ComfyUI, le serveur du GPU 1 tué pendant son premier plan (redémarré, plan relancé), le dernier plan figé à
        chaque rendu et aucune reprise possible dans les plafonds (plan « raté », repris sans plafonds à la fin,
        jamais livré figé). Dossier de travail sur un autre système de fichiers que /tmp quand c'est possible."""
        world = World(kill={1: 1})
        url = "https://worker.invalid/api/media/s2/audio?exp=1&sig=s"
        deps = FakeDeps(self.input, world, self.words75, 75.0, files={url: self.m4a})
        p = {"type": "clip", "contract": 2, "id": "c2", "songId": "s2", "title": "Le phare du matin",
             "songDescription": "", "lyrics": "", "caption": "", "description": "", "visualStyle": "dessin-anime",
             "format": "9:16", "duration": "standard", "songDurationS": 75.0, "language": None, "mix": None,
             "style": "", "voice": "", "source": "import", "lyricsSource": None, "translation": "",
             "lyricsTiming": None, "karaoke": "off", "seed": 777,
             "audio": {"kind": "url", "path": "/api/media/s2/audio", "mime": "audio/mp4", "file": "importee.m4a",
                       "url": url},
             "progress_url": "https://worker.invalid/api/progress/c2?exp=1&sig=s"}
        shm = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
        last = []

        def faults(live):
            last.append(max(live))
            with world.lock:
                world.full_errors[live[1]] = 1
                world.frozen[last[0]] = 99

        orig_reassign = clip.Clip.reassign

        def reassign(c, n, max_share=None, caps=True):  # aucune reprise du dernier plan dans les plafonds
            if last and n == last[0] and caps:
                return False
            return orig_reassign(c, n, max_share=max_share, caps=caps)

        with self.session("imp75", work_root=shm) as work, self.after_storyboard(faults), \
                mock.patch.object(clip.Clip, "reassign", reassign):
            res = self.run_job(p, deps)
            st, sb = self.check_contract(res, work, 75.0, karaoke=False, fmt="9:16")
            meta, n = res["meta"], last[0]
            warn = " | ".join(res["qa"]["verdict"]["warnings"])
            self.assertEqual(deps.downloads, ["audio"])
            self.assertEqual((meta["source"], meta["language"], meta["schedule"]), ("import", "fr", "independent"))
            self.assertEqual(meta["visual_style"], "dessin-anime")
            self.assertEqual(sb["visual_style"], "dessin-anime")
            self.assertIn(meta["karaoke"]["reason"], ("desactive", "import_sans_paroles"))
            self.assertTrue(meta["lyrics_transcribed"].startswith("Le phare s'allume"), meta["lyrics_transcribed"])
            self.assertTrue(meta["lyrics_timing"]["lines"])
            self.assertEqual(meta["montage"]["audio"], "copy")  # AAC-LC de l'import recopié
            tags = json.loads(subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format_tags=title", "-of", "json",
                 os.path.join(work, "clip.mp4")], capture_output=True, text=True, check=True).stdout)
            self.assertEqual(tags["format"]["tags"]["title"], "Le phare du matin")
            # serveur du GPU 1 tué : redémarré une fois, son plan relancé, aucun essai perdu
            self.assertEqual(meta["servers"], {"dead": [], "revived": [1]})
            self.assertIn("redémarré", warn)
            self.assertTrue({(0, "wan_full"), (1, "wan_full")} <= set(world.graphs))
            self.assertNotIn("wan_high", {k for _, k in world.graphs})
            # dernier plan toujours figé : principal, graine + 1000, secours, puis repris d'un voisin sans plafonds
            rec = st["shots"][str(n)]
            self.assertEqual(rec["status"], "fallback")
            self.assertEqual([t["mode"] for t in rec["tries"]], ["main", "main", "backup"])
            self.assertTrue(all(not t["pass"] for t in rec["tries"]))
            self.assertEqual(st["fallback"], [n])
            self.assertEqual(meta["shots_fallback"], 1)
            self.assertNotIn(n, res["done"])
            self.assertNotIn(f"plan {n} gardé", warn)
            self.assertIn(f"plan {n} raté", warn)
            self.assertTrue(sb["shots"][n]["dropped"] and not sb["shots"][n]["segments"])
            self.assertTrue(all(g["shot"] != n for g in sb["segments"]))
            self.assertEqual(world.rejected, [])
            self.check_posts(deps.posts, None)
            self.no_frames_left()
            if shm:
                self.assertNotEqual(os.stat(work).st_dev, os.stat(common.TMP).st_dev)

    # -------------------------------------------------- phases : 1, puis 2 (échéance), suite (arrêt), suite finale

    def test_phases_echeance_arret_et_reprise(self):
        mk = lambda world, **kw: FakeDeps(self.input, world, heard(self.words30), 30.0, **kw)  # noqa: E731
        relay = "https://worker.invalid/api/media/c3/part?k={k}&v=1&exp=9999999999&sig=s"
        base = self.params30(id="c3", schedule="independent", karaoke="off")

        # Phase 1 : analyse, storyboard, images clés, sans animation. Image clé du dernier plan impossible (trois
        # erreurs ComfyUI de suite : serveur redémarré une fois) : la phase 2 part de la plaque du lieu de secours.
        w1 = World()
        d1 = mk(w1)
        last = []

        def faults(live):
            last.append(max(live))
            w1.key_errors[last[0]] = 3
        with self.session("p1") as work1, self.after_storyboard(faults) as seen:
            r1 = self.run_job({**base, "phase": 1}, d1)
        self.assertTrue(r1["ok"], r1.get("error"))
        self.assertIs(r1["partial"], False)
        self.assertEqual(r1["meta"]["phase"], 1)
        self.assertEqual(self.check_posts(d1.posts, 1)[-1], "images")
        self.assertTrue(r1["outputs"]["keys"] and r1["outputs"]["storyboard"] == "storyboard.json")
        self.assertEqual(len(r1["outputs"]["keys"]), len(seen[0]) - 1)
        for k in r1["outputs"]["keys"]:  # aperçus JPEG pour le site (R10), 640 px de large au plus
            self.assertRegex(k, r"^clip/cles/apercu_\d{3}\.jpg$")
            with Image.open(os.path.join(work1, k)) as im:
                self.assertEqual(im.format, "JPEG")
                self.assertLessEqual(im.width, clip.PREVIEW_W)
        with open(os.path.join(work1, clip.STATE), encoding="utf-8") as f:
            st1 = json.load(f)
        self.assertEqual((st1["keys"][str(last[0])]["file"], st1["keys"][str(last[0])]["failed"]), (None, True))
        self.assertEqual(w1.keys.get(last[0]), None)  # trois erreurs, aucune image
        self.assertEqual(len(r1["meta"]["servers"]["revived"]), 1)
        self.assertIn(f"image clé {last[0]} impossible", " | ".join(r1["qa"]["verdict"]["warnings"]))
        self.assertFalse({k for _, k in w1.graphs} & {"wan_high", "wan_low", "wan_full"})
        self.assertFalse(os.path.exists(os.path.join(work1, "clip.mp4")))
        shutil.copytree(work1, os.path.join(self.input, "vocalia-v-c3"))  # sortie montée de la phase 1
        images = {"kernel": "exemple/vocalia-v-c3", "version": 1, "url": relay.format(k="vocalia-v-c3")}

        # Phase 2 : l'échéance interne n'autorise que 2 plans -> sortie partielle propre.
        w2 = World()
        d2 = mk(w2, relays={"vocalia-v-c3": work1})
        with self.session("p2") as work2:
            r2 = self.run_job({**base, "phase": 2, "images": images}, d2, deadline=FakeDeadline)
        self.assertIs(r2["ok"], False)
        self.assertIs(r2["partial"], True)
        self.assertIsNone(r2["error"])
        self.assertEqual(r2["stopped"], "echeance")
        self.assertEqual(len(r2["done"]), 2)
        self.assertTrue(r2["todo"])
        self.assertFalse(set(r2["done"]) & set(r2["todo"]))
        self.assertNotIn("flux", {k for _, k in w2.graphs})  # pas de FLUX en phase 2
        self.assertEqual(d2.downloads, ["clip/etat.json"])  # sortie montée à jour : relais non utilisé
        self.check_posts(d2.posts, 2)
        with open(os.path.join(work2, clip.STATE), encoding="utf-8") as f:
            st2 = json.load(f)
        self.assertEqual(sorted(int(n) for n, r in st2["shots"].items() if r["status"] == "done"), sorted(r2["done"]))
        live = sorted(r2["done"] + r2["todo"])
        mounted = os.path.join(self.input, "vocalia-v-c3-a")
        shutil.copytree(work2, mounted)
        gone = next(st2["keys"][str(n)]["file"] for n in r2["todo"] if st2["keys"][str(n)].get("file"))
        os.remove(os.path.join(mounted, gone))  # fichier absent du montage

        # Suite 1 : le site demande l'arrêt après le 3e plan fait.
        w3 = World()
        d3 = mk(w3, relays={"vocalia-v-c3": work1, "vocalia-v-c3-a": work2}, stop_at_done=3)
        resume = {"kernel": "exemple/vocalia-v-c3-a", "version": 1, "url": relay.format(k="vocalia-v-c3-a")}
        with self.session("r1") as work3:
            r3 = self.run_job({**base, "phase": 2, "images": images, "resume": resume}, d3)
        self.assertEqual((r3["ok"], r3["partial"], r3["stopped"]), (False, True, "arret"))
        self.assertEqual(d3.downloads, ["clip/etat.json", gone])
        self.assertGreaterEqual(len(r3["done"]), 3)
        self.assertTrue(set(r2["done"]) <= set(r3["done"]))
        self.assertFalse(set(w3.shots) & set(r2["done"]))  # plans déjà faits jamais refaits
        self.assertEqual(sorted(r3["done"] + r3["todo"]), live)

        # Suite finale : sortie montée périmée (révision plus ancienne) -> tout relu par le relais signé.
        stale = os.path.join(self.input, "vocalia-v-c3-r1")
        shutil.copytree(work3, stale)
        with open(os.path.join(stale, clip.STATE), encoding="utf-8") as f:
            st3 = json.load(f)
        st3["rev"] -= 1
        with open(os.path.join(stale, clip.STATE), "w", encoding="utf-8") as f:
            json.dump(st3, f)
        w4 = World()
        d4 = mk(w4, relays={"vocalia-v-c3": work1, "vocalia-v-c3-a": work2, "vocalia-v-c3-r1": work3})
        resume = {"kernel": "exemple/vocalia-v-c3-r1", "version": 1, "url": relay.format(k="vocalia-v-c3-r1")}
        with self.session("r2") as work4:
            r4 = self.run_job({**base, "phase": 2, "images": images, "resume": resume}, d4)
            st4, _ = self.check_contract(r4, work4, 30.0, karaoke=False, fmt="16:9", recheck=False)
            self.assertIn("périmée", " | ".join(r4["qa"]["verdict"]["warnings"]))
            self.assertGreater(len(d4.downloads), 3)  # état et fichiers par le relais
            self.assertFalse(set(w4.shots) & set(r3["done"]))
            self.assertEqual(sorted(r4["done"]), live)
            self.assertEqual(len(st4["sessions"]), 4)
            self.assertEqual(st4["wan_shift"], 0)
            self.assertTrue(r4["meta"]["signal"]["duration_s"] and r4["meta"]["ffmpeg"]["ok"])
            self.assertEqual(r4["meta"]["karaoke"]["reason"], "desactive")
            rec = st4["shots"][str(last[0])]  # plan sans image clé : animé depuis la plaque du lieu
            self.assertEqual((rec["status"], rec["mode"]), ("done", "backup"))
            self.assertIn(last[0], st4["fallback"])
            self.no_frames_left()


if __name__ == "__main__":
    unittest.main()
