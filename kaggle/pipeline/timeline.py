r"""Analyse audio du clip (étape E1) : rythme, vers et mots datés, sections, décision karaoké -> chronologie.

Chronologie (gardée dans clip/etat.json et dans result.meta.timing ; 5 à 15 Ko, sans le texte des paroles : un vers
est désigné par son n° n du contrat lyricVerses, voir lyricsync.py) :
    {"v": 1, "src": {"lines": "ace+whisper|whisper|ace|transcription|estime|aucun", "beats": "beat_this|librosa|aucun"},
     "duration_s": 180.0, "bpm": 96.0, "beats_per_bar": 4, "cv": 0.03, "free_tempo": false,
     "beats": [0.42, ...], "downbeats": [0.42, ...],
     "sections": [{"label": "chorus", "occurrence": 1, "s": 41.2, "e": 63.0, "conf": 0.86, "lines": [8, 9, 10, 11]}],
     "lines": [{"n": 0, "s": 12.34, "e": 15.9, "conf": 0.9, "ok": true, "sweep": true,
                "words": [{"i": 0, "s": 12.34, "e": 12.6, "anchor": true}]}],
     "karaoke": {"enabled": true, "word_level": true, "coverage": 0.81, "shown_ratio": 0.9, "ace_whisper_med": null,
                 "reason": ""}}
- sections : couvrent [0, durée] sans trou ; libellés intro, verse, chorus, bridge, outro, instrumental ; occurrence
  comptée par libellé (un bloc de paroles coupé par un passage instrumental garde son occurrence).
- lines : vers datés. ok = vers affichable (au moins 50 % des syllabes retrouvées et 3 ancres) : le site (« toucher
  un vers ») et le karaoké n'utilisent que ceux-là. sweep = surlignage mot par mot (\kf) permis. words[i] = i-ème
  mot du vers découpé sur les espaces ; anchor = mot entendu par Whisper ; block = expression d'une autre langue
  retrouvée d'un seul tenant ; interp = temps interpolé entre deux ancres ; est = temps estimé (bord de vers).
- Pour une chanson importée, les n renvoient aux paroles reconnues publiées (meta.lyrics_transcribed) ; si elles ne
  sont pas publiées, lines est vide et les sections n'ont pas de n° de vers.

Dépendances : numpy (toujours) ; librosa (repli du rythme et nouveauté spectrale) et beat_this (rythme, GPU) sont
importés à la demande. Toute la logique (statistiques de rythme, sections, mots non ancrés, filtre de publication,
décision karaoké) se teste sans modèle. Whisper, l'alignement et la transcription d'un import passent par lyricsync
(adaptateur _ls : si une fonction manque, l'étape est sautée avec un repli, jamais d'exception)."""
import difflib
import importlib
import importlib.util
import math
import os
import re
import statistics
import time
import unicodedata
from collections import Counter

import numpy as np

from .common import find_input_dir, log, pip

LABELS = ("intro", "verse", "chorus", "bridge", "outro", "instrumental")
WORKER_LANGUAGES = ("fr", "en", "es", "it", "de", "pt", "he")  # LANGUAGES du Worker (repli si langs change)

# ---------------------------------------------------------------- adaptateurs (modules d'un autre chantier)


def _ls(name):
    """Fonction `name` de lyricsync, ou None (module absent ou renommé : l'étape concernée passe à son repli)."""
    try:
        mod = importlib.import_module(".lyricsync", __package__)
    except Exception as e:  # pragma: no cover - dépend du dépôt
        log("lyricsync indisponible :", repr(e)[:200])
        return None
    fn = getattr(mod, name, None)
    if fn is None:
        log(f"lyricsync.{name} introuvable : repli")
    return fn


def _attr(module, name, default=None):
    try:
        return getattr(importlib.import_module(f".{module}", __package__), name, default)
    except Exception:  # pragma: no cover
        return default


def _verses(lyrics):
    """Vers du contrat [(n, texte)] (lyricsync.verses, sinon même règle simplifiée)."""
    fn = _ls("verses")
    if fn:
        return fn(lyrics)
    out = []
    for line in re.sub(r"\r\n?", "\n", lyrics or "").split("\n"):
        t = line.strip()
        if t and not re.match(r"^\s*\[[^\]]+\]\s*$", line):
            out.append((len(out), t))
    return out


REPEAT_MARK = re.compile(r"^\W*(x\s*\d+|\d+\s*x|bis)\W*$", re.I)

# ---------------------------------------------------------------- audio


def load_audio(path):
    """WAV PCM 16 bits (sortie de fetch_audio) -> (mono float32, fréquence, durée décodée en s). Autre format :
    soundfile. La durée est celle des échantillons décodés, jamais celle de l'en-tête."""
    try:
        import wave
        with wave.open(path, "rb") as w:
            ch, width, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
        if width != 2:
            raise ValueError("WAV non PCM 16 bits")
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        x = x.reshape(-1, ch).mean(axis=1) if ch > 1 else x
    except Exception as e:  # wave.Error, fichier non WAV ou non PCM 16 bits
        try:
            import soundfile as sf
        except ImportError:
            raise RuntimeError(f"audio illisible ({e})") from e
        a, sr = sf.read(path, always_2d=True)
        x = a.mean(axis=1).astype(np.float32)
    x = np.ascontiguousarray(x, dtype=np.float32)
    return x, int(sr), len(x) / float(sr)


def _resample(y, sr, target):
    if sr == target:
        return y
    import librosa
    return librosa.resample(y, orig_sr=sr, target_sr=target)


# ---------------------------------------------------------------- rythme

BEAT_THIS_PKGS = ("beat-this==1.1.0", "rotary-embedding-torch==0.9.2")
BEAT_THIS_DEPS = {"soxr": "soxr==1.2.0", "einops": "einops==0.8.2"}   # versions essayées sur CPU (venv du 2026-12-06)
BEAT_THIS_DIR = "beat-this"           # dossier du cache vocalia-poids-clip-outils
BEAT_THIS_CKPT = "final0.ckpt"        # 81 058 141 o, SHA1 e1506282faf66ca10e8ab50ee26bd542b7b9ff0a
_BEAT_THIS = {}


def _valid_bpm(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if 30.0 <= v <= 300.0 else None


def beat_stats(beats, downbeats=()):
    """{"n", "bpm", "cv", "beats_per_bar"} d'une grille : tempo = 60 / intervalle médian ; cv = écart-type / moyenne des
    intervalles ; temps par mesure = mode des écarts (en temps) entre premiers temps de mesure."""
    b = np.sort(np.asarray(beats, dtype=float)) if len(beats) else np.zeros(0)
    st = {"n": int(len(b)), "bpm": None, "cv": None, "beats_per_bar": None}
    if len(b) < 2:
        return st
    ibi = np.diff(b)
    ibi = ibi[ibi > 1e-3]
    if not len(ibi):
        return st
    st["bpm"] = round(float(60.0 / np.median(ibi)), 2)
    st["cv"] = round(float(ibi.std() / ibi.mean()), 3)
    idx = []
    for d in sorted(float(x) for x in downbeats):
        j = int(np.argmin(np.abs(b - d)))
        if abs(b[j] - d) <= 0.1 and (not idx or j > idx[-1]):
            idx.append(j)
    gaps = [b2 - b1 for b1, b2 in zip(idx, idx[1:])]
    if gaps:
        st["beats_per_bar"] = Counter(gaps).most_common(1)[0][0]
    return st


def rhythm_check(st, ace_bpm=None):
    """(ok, raison) : au moins 8 temps, cv <= 0,15, 2, 3, 4 ou 6 temps par mesure, et tempo à 4 % près du BPM
    d'ACE-Step (ou de sa moitié, ou de son double) quand il est connu."""
    if st["n"] < 8 or not st["bpm"]:
        return False, "peu_de_temps"
    if st["cv"] > 0.15:
        return False, "irregulier"
    if st["beats_per_bar"] not in (2, 3, 4, 6):
        return False, "mesure_inconnue"
    ace = _valid_bpm(ace_bpm)
    if ace and not any(abs(st["bpm"] / (ace * k) - 1) <= 0.04 for k in (0.5, 1, 2)):
        return False, "tempo_ace"
    return True, ""


def downbeat_phase(strength, per_bar=4):
    """Phase des premiers temps : la position p (0..per_bar-1) dont les temps p, p + per_bar... ont la plus forte
    attaque grave en moyenne (grosse caisse, basse)."""
    s = np.asarray(strength, dtype=float)
    if not len(s) or per_bar <= 1:
        return 0
    means = [s[p::per_bar].mean() if len(s[p::per_bar]) else -1.0 for p in range(per_bar)]
    return int(np.argmax(means))


def beat_this_checkpoint():
    """Chemin de final0.ckpt (cache Kaggle, ou VOCALIA_BEAT_THIS pour un essai local), sinon None. Jamais de
    téléchargement ici : beat_this retomberait sinon sur le Nextcloud de JKU (déjà cassé une fois)."""
    env = os.environ.get("VOCALIA_BEAT_THIS")
    if env and os.path.isfile(env):
        return env
    d = find_input_dir(BEAT_THIS_DIR)
    for name in (BEAT_THIS_CKPT, "beat_this-final0.ckpt"):
        if d and os.path.isfile(os.path.join(d, name)):
            return os.path.join(d, name)
    return None


def _torchaudio_spec(exact=True):
    """('torchaudio==2.11.0', index ou None) d'après la version de torch déjà installée (jamais de torch) : même
    version exacte que torch (ABI des extensions), ou 'torchaudio==2.11.*' (exact=False) en repli si elle n'existe
    pas (torchaudio a parfois publié un correctif seul, ex. 2.0.2 pour torch 2.0.1)."""
    import torch
    ver = torch.__version__
    base = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", ver.split("+")[0]).groups()
    spec = (f"torchaudio=={base[0]}.{base[1]}.{base[2] or 0}" if exact else f"torchaudio=={base[0]}.{base[1]}.*")
    m = re.search(r"\+(cu\d+|cpu)", ver)
    return spec, (f"https://download.pytorch.org/whl/{m.group(1)}" if m else None)


def package_versions(names=("torch", "torchaudio", "soxr", "einops", "rotary-embedding-torch", "beat-this")):
    """{paquet: version installée} (importlib.metadata) ; paquet absent : None."""
    from importlib import metadata
    out = {}
    for n in names:
        try:
            out[n] = metadata.version(n)
        except Exception:
            out[n] = None
    return out


def ensure_beat_this(install=True):
    """Prépare beat_this sans jamais toucher à torch : sonde torchaudio, soxr, einops ; installe ce qui manque avec
    --no-deps seulement (beat_this déclare torch>=2 et torchaudio), en versions fixées. Résultat mis en cache :
    {"ok": bool, "installed": [...], "missing": [...], "error": str, "versions": {paquet: version installée}}.
    Jamais d'exception."""
    if _BEAT_THIS:
        return _BEAT_THIS
    st = {"ok": False, "installed": [], "missing": [], "error": "", "versions": {}}
    try:
        def missing():
            return [m for m in ("torchaudio", "soxr", "einops", "rotary_embedding_torch", "beat_this")
                    if importlib.util.find_spec(m) is None]
        miss = missing()
        if install and "torchaudio" in miss:
            spec, index = _torchaudio_spec()
            try:
                pip(*(["--index-url", index] if index else []), spec, no_deps=True)
            except RuntimeError as e:
                log(f"{spec} introuvable ({str(e)[-160:]}) : repli sur la même version mineure")
                spec, index = _torchaudio_spec(exact=False)
                pip(*(["--index-url", index] if index else []), spec, no_deps=True)
            st["installed"].append(spec)
        if install and ("beat_this" in miss or "rotary_embedding_torch" in miss):
            pip(*BEAT_THIS_PKGS, no_deps=True)
            st["installed"] += list(BEAT_THIS_PKGS)
        if install and ("soxr" in miss or "einops" in miss):
            specs = [BEAT_THIS_DEPS[m] for m in ("soxr", "einops") if m in miss]
            pip(*specs, no_deps=True)
            st["installed"] += specs
        importlib.invalidate_caches()
        st["missing"] = missing()
        if not st["missing"]:
            importlib.import_module("beat_this.inference")
            st["ok"] = True
    except Exception as e:
        st["error"] = f"{type(e).__name__}: {e}"[:300]
    st["versions"] = package_versions()
    _BEAT_THIS.update(st)  # une seule tentative d'installation par job
    log("beat_this :", st)
    return st


def beat_this_tracker(device="cuda:1", checkpoint=None):
    """Fonction (signal, fréquence) -> (temps, premiers temps) en s, avec beat_this final0 sans DBN (donc sans
    madmom), ou None si le paquet ou les poids manquent. Le modèle est chargé au premier appel puis libéré."""
    ck = checkpoint or beat_this_checkpoint()
    if not ck:
        log("beat_this : poids final0 absents du cache, repli librosa")
        return None
    if not ensure_beat_this()["ok"]:
        return None

    def track(y, sr):
        import torch
        from beat_this.inference import Audio2Beats
        dev = device if str(device).startswith("cuda") and torch.cuda.is_available() else "cpu"
        model = Audio2Beats(checkpoint_path=ck, device=dev, float16=dev.startswith("cuda"), dbn=False)
        try:
            beats, downs = model(np.asarray(y, dtype=np.float32), sr)
        finally:
            del model
            if dev.startswith("cuda"):
                torch.cuda.empty_cache()
        return np.asarray(beats, dtype=float), np.asarray(downs, dtype=float)
    return track


def _low_onsets_at(y22, beats, sr=22050, hop=512, fmax=200.0):
    """Attaque grave (flux spectral positif sous 200 Hz) au voisinage de chaque temps."""
    import librosa
    S = np.abs(librosa.stft(y22, n_fft=2048, hop_length=hop))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    low = np.log1p(S[freqs < fmax])
    del S
    flux = np.r_[0.0, np.maximum(0.0, np.diff(low, axis=1)).sum(axis=0)]
    fr = np.clip(np.round(np.asarray(beats) * sr / hop).astype(int), 0, len(flux) - 1)
    return np.array([flux[max(0, f - 2):f + 3].max() for f in fr])


def librosa_rhythm(y, sr, bpm=None, beats_per_bar=4):
    """Repli : librosa beat_track (tempo imposé si le BPM d'ACE-Step est connu, tightness 400), premiers temps par la
    phase d'attaque grave la plus forte. -> (temps, premiers temps)."""
    import librosa
    y22 = _resample(y, sr, 22050)
    oenv = librosa.onset.onset_strength(y=y22, sr=22050)
    kw = {"bpm": float(bpm), "tightness": 400} if bpm else {}
    _, bt = librosa.beat.beat_track(onset_envelope=oenv, sr=22050, units="time", **kw)
    bt = np.asarray(bt, dtype=float)
    if len(bt) < 2:
        return bt, bt[:0]
    phase = downbeat_phase(_low_onsets_at(y22, bt), beats_per_bar)
    return bt, bt[phase::beats_per_bar]


def rhythm(y, sr, ace_bpm=None, device="cuda:1", tracker="beat_this", fallback="librosa", beats_per_bar=None):
    """Grille rythmique : {bpm, beats, downbeats, beats_per_bar, cv, source, free, reason}.
    1. beat_this final0 (tracker="beat_this" ; un appelable (y, sr) -> (temps, premiers temps) pour les essais ;
       None pour le sauter), gardé si rhythm_check passe ;
    2. sans BPM de référence (import) et tempo irrégulier (cv > 0,15) : tempo libre, on garde les temps de beat_this
       comme attaques (la découpe coupera sur les attaques et les débuts de vers, pas sur la grille) ;
    3. sinon repli librosa (fallback="librosa", un appelable (y, sr, bpm, temps par mesure), ou None) ;
    4. rien d'utilisable : source « aucun », découpe régulière."""
    ace = _valid_bpm(ace_bpm)
    meter = beats_per_bar if beats_per_bar in (2, 3, 4, 6) else 4
    reasons = []

    def result(beats, downs, source, free=False):
        st = beat_stats(beats, downs)
        per_bar = st["beats_per_bar"] if st["beats_per_bar"] in (2, 3, 4, 6) else meter
        return {"bpm": st["bpm"], "beats": [round(float(b), 3) for b in np.sort(beats)],
                "downbeats": [round(float(d), 3) for d in np.sort(downs)], "beats_per_bar": per_bar,
                "cv": st["cv"], "source": source, "free": free, "reason": ";".join(reasons)}

    trk = beat_this_tracker(device) if tracker == "beat_this" else tracker
    if trk is not None:
        try:
            t0 = time.time()
            beats, downs = trk(y, sr)
            st = beat_stats(beats, downs)
            ok, why = rhythm_check(st, ace)
            log(f"beat_this : {st} en {time.time() - t0:.1f} s ; {'gardé' if ok else why}")
            if ok:
                return result(beats, downs, "beat_this")
            if why == "irregulier" and ace is None and st["n"] >= 8:
                reasons.append("tempo_libre")
                return result(beats, downs, "beat_this", free=True)
            reasons.append(f"beat_this:{why}")
        except Exception as e:
            reasons.append(f"beat_this:{type(e).__name__}")
            log("beat_this en échec :", repr(e)[:300])
    fb = librosa_rhythm if fallback == "librosa" else fallback
    if fb is not None:
        try:
            beats, downs = fb(y, sr, ace, meter)
            st = beat_stats(beats, downs)
            if st["n"] >= 8 and st["bpm"]:
                free = ace is None and st["cv"] > 0.15
                if free:
                    reasons.append("tempo_libre")
                return result(beats, downs, "librosa", free=free)
            reasons.append("librosa:peu_de_temps")
        except Exception as e:
            reasons.append(f"librosa:{type(e).__name__}")
            log("librosa en échec :", repr(e)[:300])
    return {"bpm": ace, "beats": [], "downbeats": [], "beats_per_bar": meter, "cv": None, "source": "aucun",
            "free": False, "reason": ";".join(reasons)}


# ---------------------------------------------------------------- nouveauté spectrale (Foote)


def foote_novelty(S, half=16):
    """Nouveauté de Foote : noyau en damier gaussien de 2 x half temps glissé sur la diagonale de la matrice
    d'autosimilarité S ; normalisée à [0, 1]."""
    S = np.asarray(S, dtype=float)
    n = len(S)
    if n < 2:
        return np.zeros(n)
    sign = np.r_[np.ones(half), -np.ones(half)]
    g = np.exp(-0.5 * ((np.arange(2 * half) - (2 * half - 1) / 2) / (half / 2)) ** 2)
    K = np.outer(sign, sign) * np.outer(g, g)
    Sp = np.pad(S, half, mode="constant")
    nov = np.array([np.sum(Sp[i:i + 2 * half, i:i + 2 * half] * K) for i in range(n)])
    nov = np.maximum(nov, 0.0)
    return nov / (nov.max() + 1e-9)


def pick_peaks(nov, radius=8, min_value=0.3, min_gap=32):
    """Indices des maxima locaux (à ± radius) d'au moins min_value, espacés d'au moins min_gap (les plus forts
    d'abord). Pas de librosa.util.peak_pick avec moyennes glissantes : il a raté la frontière principale [M]."""
    nov = np.asarray(nov, dtype=float)
    cands = [i for i in range(len(nov)) if nov[i] >= min_value
             and nov[i] >= nov[max(0, i - radius):i + radius + 1].max()]
    keep = []
    for i in sorted(cands, key=lambda i: -nov[i]):
        if all(abs(i - j) >= min_gap for j in keep):
            keep.append(i)
    return sorted(keep)


def novelty_boundaries(y, sr, beats, kernel_beats=16, beats_per_bar=4):
    """Frontières de sections (en s) d'après l'audio seul : descripteurs [chroma_cqt ; mfcc13] synchronisés sur les
    temps, matrice de récurrence (affinité, width 3, symétrique), path_enhance(15), nouveauté de Foote (2 x 16 temps),
    maxima à ± 8 temps, nouveauté >= 0,3, espacés d'au moins 8 mesures. [] si trop court ou sans librosa."""
    if len(beats) < 2 * kernel_beats + 8:
        return []
    try:
        import librosa
        import scipy.ndimage
    except ImportError:
        return []
    y22 = _resample(y, sr, 22050)
    bf = np.unique(librosa.time_to_frames(np.asarray(beats, dtype=float), sr=22050, hop_length=512))
    chroma = librosa.feature.chroma_cqt(y=y22, sr=22050)
    mfcc = librosa.feature.mfcc(y=y22, sr=22050, n_mfcc=13)
    bf = bf[bf < chroma.shape[1]]
    F = np.vstack([librosa.util.normalize(librosa.util.sync(chroma, bf, aggregate=np.median), axis=0),
                   librosa.util.normalize(librosa.util.sync(mfcc, bf), axis=0)])
    F = scipy.ndimage.median_filter(F, size=(1, 3))
    R = librosa.segment.recurrence_matrix(F, width=3, mode="affinity", sym=True)
    R = librosa.segment.path_enhance(R, 15)
    nov = foote_novelty(R + np.eye(len(R)), kernel_beats)
    starts = librosa.frames_to_time(librosa.util.fix_frames(bf, x_min=0), sr=22050, hop_length=512)
    peaks = pick_peaks(nov, radius=8, min_value=0.3, min_gap=8 * max(1, beats_per_bar))
    dur = len(y) / sr
    edge = kernel_beats // 2  # le bourrage à zéro du noyau crée un faux pic aux bords
    return [round(float(starts[i]), 3) for i in peaks
            if edge <= i < min(len(starts), len(nov) - edge) and 1.0 < starts[i] < dur - 1.0]


# ---------------------------------------------------------------- mots et syllabes

_VOWELS = re.compile(r"[aeiouyàâäéèêëîïôöùûüœæáíóúãõòì]+")
_HE_AR = re.compile(r"[א-תء-ي]")


def syllables(word):
    """Nombre de syllabes approché (au moins 1) : groupes de voyelles en écriture latine ; hébreu ou arabe sans
    voyelles écrites : une syllabe pour deux lettres."""
    w = (word or "").lower()
    he = len(_HE_AR.findall(w))
    if he:
        return max(1, math.ceil(he / 2))
    w = unicodedata.normalize("NFC", w)
    return max(1, len(_VOWELS.findall(w)))


def _norm_tokens(text):
    """Mots normalisés comme ceux de Whisper (lyricsync.normalize : minuscules, sans accents ni niqqud)."""
    fn = _ls("normalize")
    if fn:
        return [w["w"] for w in fn([(text, 0.0, 0.0)])]
    t = unicodedata.normalize("NFD", (text or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return [w for w in re.split(r"[^\w]+", t) if w]


def has_loop(words, lyrics="", reps=4):
    """Boucle d'hallucination de Whisper : une même suite de 2 à 8 mots (au moins 2 mots différents ; le trigramme du
    document en est un cas) répétée `reps` fois de suite ou plus, et au moins 3 fois de plus que dans les paroles (une
    répétition écrite n'est pas une boucle). Même fenêtre que lyricsync._drop_indices ; les vocalises d'un seul mot
    (« oh oh oh ») ne comptent pas."""
    seq = []
    for w in words or ():
        text = w[0] if isinstance(w, (list, tuple)) else (w.get("text") or w.get("w") or "")
        seq += _norm_tokens(str(text))

    def runs(s):
        best = {}
        for n in range(2, 9):
            i = 0
            while i + n <= len(s):
                gram = tuple(s[i:i + n])
                k = 1
                while tuple(s[i + k * n:i + (k + 1) * n]) == gram:
                    k += 1
                if len(set(gram)) >= 2 and k > 1:
                    best[gram] = max(best.get(gram, 0), k)
                i += n * k if k > 1 else 1
        return best

    heard = runs(seq)
    written = runs(_norm_tokens(re.sub(r"\[[^\]]*\]", " ", lyrics or "")))
    return any(k >= reps and k > written.get(gram, 0) + 2 for gram, k in heard.items())


def fill_unanchored(words_by_line, syllables_fn=syllables, rate=None):
    """Complète en place les temps des mots non datés de chaque vers ({n: [{"w", "s", "e", "anchor"[, "block"]}]}).
    Entre deux mots datés du même vers : temps interpolés au prorata des syllabes (interp=True, run = longueur de la
    suite de mots non datés, une expression appariée en bloc comptant pour un mot). Avant le premier ou après le
    dernier mot daté : estimés au débit syllabique de la chanson (est=True). Vers sans aucun mot daté : inchangé."""
    if rate is None:
        d = [(w["e"] - w["s"]) / syllables_fn(w["w"]) for ws in words_by_line.values() for w in ws
             if w.get("anchor") and w.get("s") is not None and w["e"] > w["s"]]
        rate = min(0.6, max(0.18, statistics.median(d))) if d else 0.35
    for ws in words_by_line.values():
        timed = [k for k, w in enumerate(ws) if w.get("s") is not None]
        if not timed:
            continue
        for a, b in zip(timed, timed[1:]):
            gap = list(range(a + 1, b))
            if not gap:
                continue
            units = len({ws[k].get("block_id", ("w", k)) for k in gap})
            syl = [syllables_fn(ws[k]["w"]) for k in gap]
            t0, t1 = ws[a]["e"], max(ws[a]["e"], ws[b]["s"])
            acc = 0
            for k, s in zip(gap, syl):
                ws[k]["s"] = round(t0 + (t1 - t0) * acc / sum(syl), 3)
                acc += s
                ws[k]["e"] = round(t0 + (t1 - t0) * acc / sum(syl), 3)
                ws[k]["interp"] = True
                ws[k]["run"] = units
        first, last = timed[0], timed[-1]
        t = ws[first]["s"]
        for k in range(first - 1, -1, -1):
            d = rate * syllables_fn(ws[k]["w"])
            ws[k].update({"s": round(max(0.0, t - d), 3), "e": round(t, 3), "est": True})
            t = ws[k]["s"]
        t = ws[last]["e"]
        for k in range(last + 1, len(ws)):
            d = rate * syllables_fn(ws[k]["w"])
            ws[k].update({"s": round(t, 3), "e": round(t + d, 3), "est": True})
            t += d


# ---------------------------------------------------------------- paroles connues


def _same_split(display, sung):
    """Graphie chantée vers par vers ramenée au découpage du vers affiché (un mot affiché = un mot chanté, sans
    espace), pour que lyricsync.locate_words s'en serve même quand la couche de prononciation change le découpage
    (« lé'haïm » -> « lé raïme »). None si les vers ne correspondent pas."""
    if not sung or len(sung) != len(display):
        return None
    out = []
    for dv, sv in zip(display, sung):
        dw, sw = dv.split(), sv.split()
        if len(dw) == len(sw) or not dw:
            out.append(sv if len(dw) == len(sw) else dv)
            continue
        alt = list(dw)
        sm = difflib.SequenceMatcher(a=[w.lower() for w in dw], b=[w.lower() for w in sw], autojunk=False)
        for tag, a0, a1, b0, b1 in sm.get_opcodes():
            if tag == "equal":
                continue
            if tag == "replace" and a1 - a0 == b1 - b0:
                alt[a0:a1] = sw[b0:b1]
            elif tag in ("replace", "insert") and a1 > a0:
                alt[a0] = "".join(sw[b0:b1])  # bloc chanté recollé sur le premier mot affiché
        out.append(" ".join(alt))
    return out


def expression_spans(lyrics, language="fr", mix="", phrases=()):
    """Expressions d'une autre langue (lexique, phrases imposées, autre écriture) : {n: [(i0, i1, formes)]} en
    indices de mots du vers découpé sur les espaces. Repli : {} si langs change d'interface."""
    fn = _attr("langs", "expressions_in")
    if fn is None:
        return {}
    text = re.sub(r"\r\n?", "\n", lyrics or "")
    try:
        found = fn(text, language, mix, phrases or ())
    except Exception as e:
        log("expressions_in en échec :", repr(e)[:200])
        return {}
    raw_to_n, n = {}, 0
    for i, line in enumerate(text.split("\n")):
        if line.strip() and not re.match(r"^\s*\[[^\]]+\]\s*$", line):
            raw_to_n[i] = n
            n += 1
    lines = text.split("\n")
    out = {}
    for e in found:
        n = raw_to_n.get(e.get("line"))
        if n is None or not e.get("text"):
            continue
        line = lines[e["line"]]
        pos = line.find(e["text"])
        if pos < 0:
            continue
        i0 = len(line[:pos].split())
        i1 = i0 + max(1, len(e["text"].split()))
        out.setdefault(n, []).append((i0, i1, tuple(e.get("forms") or (e["text"],))))
    return out


def _match_blocks(words_by_line, spans, hyp, language="fr"):
    """Expressions appariées comme un bloc : une expression dont un mot est une ancre, ou dont une forme (lettres
    recollées) ressemble à un mot ou à deux mots consécutifs de Whisper entre les ancres voisines, compte comme
    retrouvée ; ses mots reçoivent block=True (et les temps du bloc entendu s'il n'avait aucune ancre)."""
    word_sim = _ls("word_sim")
    order = sorted(words_by_line)

    def bound(n, i0, i1):
        """Fenêtre de recherche : fin du dernier mot daté avant l'expression, début du premier après (vers voisins
        compris : l'alignement est monotone). None = bord de la chanson."""
        lo = hi = None
        for m in order:
            for i, w in enumerate(words_by_line[m]):
                if w.get("s") is None:
                    continue
                if m < n or (m == n and i < i0):
                    lo = w["e"]
                elif (m > n or (m == n and i >= i1)) and hi is None:
                    hi = w["s"]
        return lo, hi

    for n, sps in spans.items():
        ws = words_by_line.get(n)
        if not ws:
            continue
        for b, (i0, i1, forms) in enumerate(sps):
            i1 = min(i1, len(ws))
            if i0 >= i1:
                continue
            span = ws[i0:i1]
            found = any(w.get("anchor") for w in span)
            if not found and word_sim and hyp:
                lo, hi = bound(n, i0, i1)
                written = " ".join(w["w"] for w in span)
                keys = {"".join(_norm_tokens(f)) for f in forms} | {"".join(_norm_tokens(written))}
                keys.discard("")
                best = None
                for j in range(len(hyp)):
                    if (lo is not None and hyp[j]["s"] < lo - 0.3) or (hi is not None and hyp[j]["e"] > hi + 0.3):
                        continue
                    for k in (j, j + 1):
                        if k >= len(hyp):
                            continue
                        heard = "".join(h["w"] for h in hyp[j:k + 1])
                        sim = max(word_sim(key, heard, language == "he") for key in keys)
                        if sim >= 0.6 and (best is None or sim > best[0]):
                            best = (sim, hyp[j]["s"], hyp[k]["e"])
                if best:
                    found = True
                    syl = [syllables(w["w"]) for w in span]
                    t0, t1, acc = best[1], best[2], 0
                    for w, s in zip(span, syl):
                        w["s"] = round(t0 + (t1 - t0) * acc / sum(syl), 3)
                        acc += s
                        w["e"] = round(t0 + (t1 - t0) * acc / sum(syl), 3)
            if found:
                for w in span:
                    w["block"] = True
                    w["block_id"] = (n, b)


def _hyp(words):
    """Mots Whisper normalisés et nettoyés (lyricsync) : [{"w", "s", "e"}]."""
    norm, clean = _ls("normalize"), _ls("clean_words")
    if not (norm and clean):
        return []
    return clean(norm(words))


def _timing_lines(timing):
    """lyrics_timing du contrat ({"lines": [{n, t, e}]}) ou liste de vers datés -> {n: (t, e)}."""
    if not timing:
        return {}
    lines = timing.get("lines") if isinstance(timing, dict) else timing
    out = {}
    for x in lines or ():
        try:
            n = int(x["n"])
            t = float(x["t"] if "t" in x else x["s"])
            e = float(x["e"])
        except (KeyError, TypeError, ValueError):
            continue
        if e >= t >= 0:
            out[n] = (t, e)
    return out


def known_lyrics_timing(p, tr, x16k, duration, language="fr", mix=""):
    """Paroles connues (chanson générée, ou import dont la mère a donné les paroles) :
    (lyrics_timing du contrat ou None, mots datés par vers {n: [mot...]}, détails).
    Whisper (transcribe_words) puis lyricsync.align_lyrics (vers) et lyricsync.locate_words (mots), avec la graphie
    chantée de pronounce.to_singing ; expressions d'une autre langue appariées en bloc ; mots non ancrés interpolés.
    p["lyricsTiming"] (vers déjà datés par le job chanson, transmis par le Worker) sert de référence : écart médian
    des débuts de vers (details["ref_med"]) ; il remplace l'alignement si celui-ci échoue."""
    lyrics = re.sub(r"\r\n?", "\n", p.get("lyrics") or "")
    det = {}
    to_singing = _attr("pronounce", "to_singing")
    phrases = [x for x in (p.get("phrases") or []) if isinstance(x, str)]
    sung = None
    if to_singing:
        try:
            sung = to_singing(lyrics, language, mix, phrases=phrases)
        except Exception as e:
            log("to_singing en échec :", repr(e)[:200])
    transcribe, align, locate = _ls("transcribe_words"), _ls("align_lyrics"), _ls("locate_words")
    words = transcribe(tr, x16k, language) if transcribe else []
    det["heard_raw"] = len(words)
    timing = None
    if align and words:
        timing, d = align(lyrics, words, duration=duration, language=language, sung=sung)
        det.update(d)
    ref = p.get("lyricsTiming") if isinstance(p.get("lyricsTiming"), dict) else None
    ref_lines, new_lines = _timing_lines(ref), _timing_lines(timing)
    common = sorted(set(ref_lines) & set(new_lines))
    if len(common) >= 3:
        det["ref_med"] = round(statistics.median(abs(ref_lines[n][0] - new_lines[n][0]) for n in common), 3)
    if timing is None and ref_lines:
        timing = {"v": 1, "lines": [{"n": n, "t": t, "e": e} for n, (t, e) in sorted(ref_lines.items())],
                  "confidence": ref.get("confidence")}
        det["timing_from"] = "worker"
    display = [t for _, t in _verses(lyrics)]
    sung_v = [t for _, t in _verses(sung)] if sung and sung != lyrics else None
    wbl = {}
    if locate and words:
        raw = locate(display, _same_split(display, sung_v), words, duration, language)
        for n, ws in raw.items():
            wbl[int(n)] = [{"w": w, "s": s, "e": e, "anchor": s is not None} for w, s, e in ws]
    _match_blocks(wbl, expression_spans(lyrics, language, mix, phrases), _hyp(words) if words else [], language)
    fill_unanchored(wbl)
    det["loop"] = has_loop(words, lyrics)
    return timing, wbl, det


def line_entries(lyrics, timing, words_by_line):
    """Vers de la chronologie et statistiques du karaoké.
    -> (lines, {"coverage", "shown_ratio", "singable", "shown", "dated"}). Un vers est affichable (ok) si au moins
    50 % de ses syllabes sont retrouvées (ancres et expressions en bloc) et s'il a au moins min(3, mots) ancres (une
    expression en bloc compte pour une) ; balayage (sweep) si de plus sa confiance est >= 0,85 et que tous ses mots
    sont des ancres, des expressions en bloc ou des mots interpolés entre deux ancres proches (2 mots au plus)."""
    tl = _timing_lines(timing)
    lines, syl_all, syl_ok, singable, shown = [], 0, 0, 0, 0
    for n, text in _verses(lyrics):
        if REPEAT_MARK.match(text) or not _norm_tokens(text):
            continue
        singable += 1
        ws = [dict(w) for w in words_by_line.get(n, [])]
        if not ws:
            ws = [{"w": w, "s": None, "e": None, "anchor": False} for w in text.split()]
        syl = [syllables(w["w"]) for w in ws]
        matched = sum(s for w, s in zip(ws, syl) if w.get("anchor") or w.get("block"))
        syl_all += sum(syl)
        syl_ok += matched
        span = tl.get(n)
        timed = [w for w in ws if w.get("s") is not None]
        if span is None and not timed:
            continue
        s = span[0] if span else min(w["s"] for w in timed)
        e = span[1] if span else max(w["e"] for w in timed)
        if not timed:  # vers daté sans aucun mot : mots répartis au prorata des syllabes
            acc = 0
            for w, k in zip(ws, syl):
                w["s"] = s + (e - s) * acc / sum(syl)
                acc += k
                w["e"] = s + (e - s) * acc / sum(syl)
                w["est"] = True
        prev = s
        for w in ws:  # bornés au vers, dans l'ordre
            w["s"] = min(max(prev if w["s"] is None else w["s"], prev, s), e)
            w["e"] = w["s"] if w["e"] is None else w["e"]
            w["e"] = min(max(w["e"], w["s"]), e)
            prev = w["s"]
        conf = matched / sum(syl) if sum(syl) else 0.0
        blocks = {w["block_id"] for w in ws if w.get("block") and not w.get("anchor") and "block_id" in w}
        anchors = sum(bool(w.get("anchor")) for w in ws) + len(blocks)
        ok = conf >= 0.5 and anchors >= min(3, len(ws))
        sweep = ok and conf >= 0.85 and all(
            w.get("anchor") or w.get("block") or (w.get("interp") and w.get("run", 9) <= 2) for w in ws)
        shown += ok
        out_w = []
        for i, w in enumerate(ws):
            x = {"i": i, "s": round(w["s"], 2), "e": round(w["e"], 2), "anchor": bool(w.get("anchor"))}
            for flag in ("block", "interp", "est"):
                if w.get(flag) and not (flag == "interp" and w.get("anchor")):
                    x[flag] = True
            out_w.append(x)
        lines.append({"n": n, "s": round(s, 2), "e": round(max(e, s), 2), "conf": round(conf, 2), "ok": ok,
                      "sweep": sweep, "words": out_w})
    stats = {"coverage": round(syl_ok / syl_all, 3) if syl_all else 0.0,
             "shown_ratio": round(shown / singable, 3) if singable else 0.0,
             "singable": singable, "shown": shown, "dated": len(lines)}
    return lines, stats


# ---------------------------------------------------------------- chanson importée


def publish_filter(imp, duration=None, languages=None):
    """Paroles reconnues publiables (le Worker recopie sans contrôle meta.lyrics_transcribed sur la chanson) :
    confiance >= 0,6, au moins 40 mots, débit de 0,8 à 5 mots/s sur les passages chantés, langue du Worker, votes de
    langue non partagés (au moins 2/3 d'accord). -> (publier, raison, {"words", "rate", "agree"})."""
    langs_ok = languages or _attr("langs", "LANGUAGES", WORKER_LANGUAGES)
    lyrics, timing = imp.get("lyrics") or "", imp.get("timing")
    nw = len([w for w in re.split(r"\s+", lyrics) if re.search(r"\w", w)])
    spans = _timing_lines(timing)
    sung_s = sum(e - t for t, e in spans.values())
    rate = nw / sung_s if sung_s > 0 else 0.0
    votes = [v for v in imp.get("votes") or [] if v]
    agree = (Counter(votes).most_common(1)[0][1] / len(votes)) if votes else 0.0
    stats = {"words": nw, "rate": round(rate, 2), "agree": round(agree, 2)}
    if nw < 40:
        return False, "peu_de_mots", stats
    if not timing or (timing.get("confidence") or 0) < 0.6:
        return False, "confiance", stats
    if not 0.8 <= rate <= 5.0:
        return False, "debit", stats
    if imp.get("language") not in langs_ok:
        return False, "langue", stats
    if votes and agree * 3 < 2 - 1e-9:  # moins de 2/3 des votes d'accord
        return False, "langues_melangees", stats
    return True, "", stats


def import_timing(path_wav, tr, duration=None):
    """Chanson importée sans paroles connues : lyricsync.transcribe_import (langue votée, mots, vers reconstruits,
    lyrics_timing) + filtre de publication. Toujours le WAV de fetch_audio, jamais le fichier importé.
    -> {"language", "votes", "text", "lyrics", "timing", "publish", "reason", "words", "rate", "agree"}."""
    fn = _ls("transcribe_import")
    if fn is None:
        imp = {"language": None, "votes": [], "text": "", "lyrics": "", "timing": None}
    else:
        imp = dict(fn(path_wav, tr))
    pub, why, stats = publish_filter(imp, duration)
    imp.update({"publish": pub, "reason": why, **stats})
    log("Paroles reconnues :", {k: imp.get(k) for k in ("language", "votes", "publish", "reason", "words", "rate")})
    return imp


def chorus_blocks(texts, min_sim=0.7, min_len=2):
    """Refrains d'une transcription : bloc d'au moins `min_len` vers consécutifs dont chaque vers a un jumeau
    (ratio difflib des mots repliés >= min_sim) au même décalage, donc répété au moins 2 fois. -> [(libellé,
    [indices])] en blocs consécutifs (chorus ou verse)."""
    toks = [_norm_tokens(t) for t in texts]
    n = len(toks)
    cache = {}

    def sim(i, j):
        if (i, j) not in cache:
            a, b = toks[i], toks[j]
            cache[i, j] = difflib.SequenceMatcher(a=a, b=b, autojunk=False).ratio() if a and b else 0.0
        return cache[i, j]

    chorus = [False] * n
    for d in range(min_len, n):
        i = 0
        while i + d < n:
            run = 0
            while i + run + d < n and run < d and sim(i + run, i + run + d) >= min_sim:
                run += 1
            if run >= min_len:
                for k in range(run):
                    chorus[i + k] = chorus[i + d + k] = True
                i += run
            else:
                i += 1
    blocks = []
    for i, c in enumerate(chorus):
        lab = "chorus" if c else "verse"
        if blocks and blocks[-1][0] == lab:
            blocks[-1][1].append(i)
        else:
            blocks.append((lab, [i]))
    return blocks


# ---------------------------------------------------------------- sections

_TAG = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_TAG_LABEL = {
    "verse": "verse", "couplet": "verse", "pre-chorus": "verse", "prechorus": "verse", "pre-refrain": "verse",
    "prerefrain": "verse", "chorus": "chorus", "refrain": "chorus", "hook": "chorus", "bridge": "bridge",
    "pont": "bridge", "intro": "intro", "introduction": "intro", "outro": "outro", "fin": "outro", "final": "outro",
    "conclusion": "outro", "instrumental": "instrumental", "interlude": "instrumental", "solo": "instrumental",
    "break": "instrumental",
    "בית": "verse", "פזמון": "chorus", "גשר": "bridge", "מעבר": "bridge", "פתיחה": "intro", "סיום": "outro",
}


def tag_label(tag):
    """[Verse 2], [Refrain], [פזמון], [Chorus - doux] -> libellé normalisé (verse par défaut)."""
    base = (tag or "").partition(" - ")[0]
    base = re.sub(r"\s*\d+\s*$", "", base).strip()
    t = unicodedata.normalize("NFD", base)
    key = "".join(c for c in t if unicodedata.category(c) != "Mn").lower().replace(" ", "-")
    if key in _TAG_LABEL:
        return _TAG_LABEL[key]
    en = (_attr("lyricsmetrics", "TAG_FR_EN", {}) or {}).get(key)
    return _TAG_LABEL.get((en or "").lower(), "verse")


def lyric_blocks(lyrics):
    """Blocs de paroles balisés : [(libellé, [n...])] dans l'ordre, blocs vides compris (vers sans balise devant :
    bloc « verse »)."""
    blocks, n = [], 0
    for line in re.sub(r"\r\n?", "\n", lyrics or "").split("\n"):
        m = _TAG.match(line)
        if m:
            blocks.append((tag_label(m.group(1)), []))
        elif line.strip():
            if not blocks:
                blocks.append(("verse", []))
            blocks[-1][1].append(n)
            n += 1
    return blocks


def _grid(beats, downbeats, beats_per_bar, bpm):
    b = np.asarray(sorted(beats), dtype=float)
    d = np.asarray(sorted(downbeats), dtype=float)
    beat_s = 60.0 / bpm if bpm else (float(np.median(np.diff(b))) if len(b) > 1 else None)
    return b, d, beat_s, (beats_per_bar or 4)


def snap_start(t, beats, downbeats, beat_s, late=0.15):
    """Début de section calé sur la grille : le premier temps de mesure le plus proche du premier mot t, pris entre
    un temps avant t et `late` s après (anacrouse : le chant peut commencer jusqu'à 0,15 s avant la coupe, jamais
    plus) ; sinon le temps le plus proche dans la même fenêtre ; sinon le temps le plus proche ; sinon t."""
    for grid in (downbeats, beats):
        if len(grid) and beat_s:
            ok = grid[(grid >= t - beat_s - 1e-6) & (grid <= t + late + 1e-6)]
            if len(ok):
                return float(ok[int(np.argmin(np.abs(ok - t)))])
    if len(beats):
        return float(beats[int(np.argmin(np.abs(beats - t)))])
    return float(t)


def snap_nearest(t, beats, downbeats):
    """Frontière de nouveauté (sans voix, précise à une mesure près) : premier temps de mesure le plus proche, sinon
    le temps le plus proche, sinon t."""
    for grid in (downbeats, beats):
        if len(grid):
            return float(grid[int(np.argmin(np.abs(np.asarray(grid) - t)))])
    return float(t)


def snap_after(t, beats, downbeats, beat_s, per_bar=4):
    """Début d'un passage instrumental après le dernier mot t : premier temps de mesure qui suit (à une mesure au
    plus), sinon le temps suivant, sinon t."""
    if len(downbeats) and beat_s:
        nxt = downbeats[downbeats >= t - 0.1]
        if len(nxt) and nxt[0] - t <= per_bar * beat_s + 1e-6:
            return float(nxt[0])
    if len(beats):
        nxt = beats[beats >= t - 0.05]
        if len(nxt):
            return float(nxt[0])
    return float(t)


def _fill_units(units, duration):
    """Vers non datés : placés entre les vers datés voisins (parts égales), ou au débit moyen aux bords."""
    dated = [u for u in units if u.get("t") is not None]
    if not dated:
        return False
    med = statistics.median([u["e"] - u["t"] for u in dated if u["e"] > u["t"]] or [3.0])
    k = 0
    while k < len(units):
        if units[k].get("t") is not None:
            k += 1
            continue
        j = k
        while j < len(units) and units[j].get("t") is None:
            j += 1
        lo = units[k - 1]["e"] if k > 0 else None
        hi = units[j]["t"] if j < len(units) else None
        cnt = j - k
        if lo is None:
            lo = max(0.0, hi - cnt * med)
        if hi is None:
            hi = min(duration, lo + cnt * med)
        step = max(0.0, hi - lo) / cnt
        for q in range(cnt):
            units[k + q].update({"t": lo + q * step, "e": lo + (q + 1) * step, "conf": 0.0})
        k = j
    return True


def _build_sections(units, duration, beats=(), downbeats=(), beats_per_bar=4, bpm=None, boundaries=()):
    """units : vers datés dans l'ordre [{"n" (ou None), "block", "label", "t", "e", "conf"}] -> sections du format
    2.2. Section nouvelle à chaque bloc ; plus de 2 mesures sans mot entre deux vers -> instrumental ; intro si le
    premier vers commence après 2 s ; outro après le dernier vers ; débuts calés sur les premiers temps de mesure,
    rapprochés d'une frontière de nouveauté à ± 2 s s'il y en a (import)."""
    b, d, beat_s, per_bar = _grid(beats, downbeats, beats_per_bar, bpm)
    gap_min = 2 * per_bar * beat_s if beat_s else 4.0
    bnd = np.asarray(sorted(boundaries), dtype=float)

    def start_of(t):
        if len(bnd):
            j = int(np.argmin(np.abs(bnd - t)))
            if abs(bnd[j] - t) <= 2.0:
                t = float(bnd[j])
        return snap_start(t, b, d, beat_s)

    raw = []
    prev = None
    for u in units:
        new = prev is None or u["block"] != prev["block"]
        if prev is not None and u["t"] - prev["e"] > gap_min:
            raw.append({"label": "instrumental", "block": ("instr", len(raw)),
                        "s": snap_after(prev["e"], b, d, beat_s, per_bar), "lines": [], "confs": []})
            new = True
        if new:
            raw.append({"label": u["label"], "block": u["block"], "s": start_of(u["t"]), "lines": [], "confs": []})
        if u.get("n") is not None:
            raw[-1]["lines"].append(u["n"])
        raw[-1]["confs"].append(u.get("conf") or 0.0)
        prev = u
    if not raw:
        return [{"label": "verse", "occurrence": 1, "s": 0.0, "e": round(duration, 3), "conf": 0.0, "lines": []}]
    first_t = units[0]["t"]
    if raw[0]["label"] != "intro" and first_t > 2.0 and raw[0]["s"] > 2.0:
        raw.insert(0, {"label": "intro", "block": ("intro",), "s": 0.0, "lines": [], "confs": []})
    raw[0]["s"] = 0.0
    last_e = units[-1]["e"]
    if raw[-1]["label"] != "outro" and duration - last_e > 2.0:
        s = snap_after(last_e, b, d, beat_s, per_bar)
        if duration - s > 1.0:
            raw.append({"label": "outro", "block": ("outro",), "s": s, "lines": [], "confs": []})
    secs = []
    for r in raw:  # débuts strictement croissants : une section écrasée par le calage rejoint la précédente
        if secs and r["s"] <= secs[-1]["s"] + 0.5:
            secs[-1]["lines"] += r["lines"]
            secs[-1]["confs"] += r["confs"]
            continue
        if r["s"] >= duration - 0.5:
            if secs:
                secs[-1]["lines"] += r["lines"]
            continue
        secs.append(dict(r))
    out, seen, last_block = [], Counter(), {}
    for i, r in enumerate(secs):
        e = secs[i + 1]["s"] if i + 1 < len(secs) else duration
        lab = r["label"] if r["label"] in LABELS else "verse"
        if last_block.get(lab) != r["block"]:
            seen[lab] += 1
            last_block[lab] = r["block"]
        conf = sum(r["confs"]) / len(r["confs"]) if r["confs"] else 0.0
        out.append({"label": lab, "occurrence": seen[lab], "s": round(r["s"], 3), "e": round(e, 3),
                    "conf": round(conf, 2), "lines": r["lines"]})
    return out


def sections_from_lyrics(lyrics, timing, beats=(), downbeats=(), duration=None, beats_per_bar=None, bpm=None,
                         confs=None):
    """Paroles balisées + vers datés (lyrics_timing du contrat, ou vers de la chronologie {n, s, e}) -> sections.
    Vers non datés placés entre leurs voisins ; aucun vers daté : sections réparties au prorata du nombre de vers."""
    tl = _timing_lines(timing)
    confs = confs or {}
    units = []
    for bi, (lab, ns) in enumerate(lyric_blocks(lyrics)):
        for n in ns:
            span = tl.get(n)
            units.append({"n": n, "block": bi, "label": lab, "t": span[0] if span else None,
                          "e": span[1] if span else None, "conf": confs.get(n, 1.0 if span else 0.0)})
    dur = float(duration or max([u["e"] or 0 for u in units] + [0.0]))
    if not units:
        return [{"label": "verse", "occurrence": 1, "s": 0.0, "e": round(dur, 3), "conf": 0.0, "lines": []}]
    if not _fill_units(units, dur):  # dernier repli : au prorata du nombre de vers
        step = dur / len(units)
        for k, u in enumerate(units):
            u.update({"t": k * step, "e": (k + 1) * step, "conf": 0.0})
        return _build_sections(units, dur, beats, downbeats, beats_per_bar, bpm, boundaries=())
    return _build_sections(units, dur, beats, downbeats, beats_per_bar, bpm)


def label_import_sections(lines, boundaries=(), beats=(), downbeats=(), duration=None, beats_per_bar=None, bpm=None,
                          with_lines=True):
    """Chanson importée : vers reconnus [{"n", "t", "e", "text"}] -> sections. Refrains = blocs de vers répétés
    (chorus_blocks), le reste en couplets ; plus de 2 mesures sans mot -> instrumental ; débuts rapprochés du pic de
    nouveauté à ± 2 s puis calés sur les premiers temps. with_lines=False : sections sans n° de vers (paroles non
    publiées)."""
    lines = sorted(lines, key=lambda x: x["t"])
    dur = float(duration or (lines[-1]["e"] if lines else 0.0))
    if not lines:
        return sections_from_novelty(boundaries, dur, beats, downbeats, beats_per_bar, bpm)
    blocks = chorus_blocks([x.get("text", "") for x in lines])
    units = []
    for bi, (lab, idx) in enumerate(blocks):
        for i in idx:
            x = lines[i]
            units.append({"n": x["n"] if with_lines else None, "block": bi, "label": lab, "t": float(x["t"]),
                          "e": float(x["e"]), "conf": float(x.get("conf", 1.0))})
    return _build_sections(units, dur, beats, downbeats, beats_per_bar, bpm, boundaries=boundaries)


def sections_from_novelty(boundaries, duration, beats=(), downbeats=(), beats_per_bar=None, bpm=None):
    """Sans paroles datées : sections entre les frontières de nouveauté (intro, couplets, outro), calées sur les
    premiers temps ; une seule section si rien n'est détecté."""
    b, d, _, _ = _grid(beats, downbeats, beats_per_bar, bpm)
    cuts = []
    for t in sorted(boundaries):
        s = snap_nearest(float(t), b, d)
        if 2.5 <= s <= duration - 2.5 and (not cuts or s - cuts[-1] >= 2.5):
            cuts.append(s)
    starts = [0.0] + cuts
    out = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else duration
        if len(starts) >= 3 and i == 0:
            lab = "intro"
        elif len(starts) >= 3 and i == len(starts) - 1:
            lab = "outro"
        else:
            lab = "verse"
        out.append({"label": lab, "occurrence": sum(o["label"] == lab for o in out) + 1, "s": round(s, 3),
                    "e": round(e, 3), "conf": 0.0, "lines": []})
    return out


# ---------------------------------------------------------------- karaoké


def karaoke_decision(details, timing, p, probe=None):
    """Décision karaoké pour tout le clip (seuils provisoires du banc synthétique, à recaler sur du vrai chant).
    details : {"known", "coverage", "shown_ratio", "loop", "ace_whisper_med", "ace_whisper_p90", "ref_med"} ;
    timing : vers de la chronologie ; p : paramètres du job (karaoke "auto"/"off") ; probe : sonde ffmpeg
    ({"libass": bool, "glyphs_missing": [...]}), None = inconnue. -> {enabled, word_level, coverage, shown_ratio,
    ace_whisper_med, reason}. Raison vide si actif ; sinon un code (le site affiche un message doux)."""
    p = p or {}
    det = details or {}
    lines = timing.get("lines") if isinstance(timing, dict) else (timing or [])
    reason = ""
    if (p.get("karaoke") or "auto") == "off":
        reason = "desactive"
    elif not det.get("known"):
        reason = "import_sans_paroles" if det.get("source") == "import" else "pas_de_paroles"
    elif not lines:
        reason = "alignement_impossible"   # paroles connues mais pas placées (Whisper absent ou en échec)
    elif probe is not None and probe.get("libass") is False:
        reason = "libass_absent"
    elif probe is not None and probe.get("glyphs_missing"):
        reason = "glyphes_manquants"
    elif det.get("loop"):
        reason = "boucle_whisper"
    elif (det.get("coverage") or 0) < 0.60:
        reason = "couverture_faible"
    elif (det.get("shown_ratio") or 0) < 0.75:
        reason = "vers_affichables_insuffisants"
    elif (det.get("ace_whisper_med") or 0) > 0.5 or (det.get("ace_whisper_p90") or 0) > 1.0:
        reason = "accord_ace_whisper"
    elif (det.get("ref_med") or 0) > 0.5:
        reason = "ecart_vers_worker"
    enabled = not reason
    return {"enabled": enabled, "word_level": bool(enabled and any(x.get("sweep") for x in lines)),
            "coverage": det.get("coverage"), "shown_ratio": det.get("shown_ratio"),
            "ace_whisper_med": det.get("ace_whisper_med"), "reason": reason}


def set_karaoke_off(timeline, reason):
    """Coupe le karaoké après coup (glyphes manquants, sonde ffmpeg, contrôle du montage)."""
    k = timeline.setdefault("karaoke", {})
    k.update({"enabled": False, "word_level": False, "reason": reason})
    return timeline


def karaoke_lines(timeline, lyrics):
    """Vers affichables pour l'ASS du montage : [{"n", "sweep", "words": [{"w", "s", "e"}]}] (mots du vers découpé sur
    les espaces, temps de la chronologie). Vide si le karaoké est coupé."""
    if not (timeline.get("karaoke") or {}).get("enabled"):
        return []
    texts = dict(_verses(lyrics))
    out = []
    for ln in timeline.get("lines") or []:
        if not ln.get("ok") or ln["n"] not in texts:
            continue
        toks = texts[ln["n"]].split()
        ws = [{"w": toks[w["i"]], "s": w["s"], "e": w["e"]} for w in ln.get("words") or [] if w["i"] < len(toks)]
        if ws:
            out.append({"n": ln["n"], "sweep": bool(ln.get("sweep")), "words": ws})
    return out


# ---------------------------------------------------------------- chronologie complète


def _source(p):
    src = p.get("source")
    if src in ("import", "generee"):
        return src
    return "import" if ((p.get("audio") or {}).get("kind") == "url") else "generee"


def _known(p, source):
    """Paroles connues : chanson générée (sauf paroles « reconnues »), ou import dont la mère a donné les paroles
    (lyricsSource "perso"). Un import avec des paroles sans lyricsSource est traité comme une transcription (au
    deuxième clip d'un import, ce sont les paroles reconnues au premier)."""
    if not any(not REPEAT_MARK.match(t) for _, t in _verses(p.get("lyrics") or "")):
        return False
    ls = p.get("lyricsSource")
    if ls == "reconnues":
        return False
    if source == "import":
        return ls == "perso"
    return True


def _song_timing(song_meta):
    """meta.timing du job chanson (format 2.2) s'il porte des mots datés, sinon None (cascade, point 1)."""
    t = (song_meta or {}).get("timing")
    if isinstance(t, dict) and t.get("v") == 1 and any(ln.get("words") for ln in t.get("lines") or []):
        return t
    return None


def _ace_vs_whisper(song_meta, lines):
    """Accord entre le LRC natif d'ACE-Step (meta.timing de la chanson, src.lines « ace ») et les vers Whisper :
    (médiane, p90) des écarts de début de vers, ou (None, None)."""
    t = (song_meta or {}).get("timing")
    if not isinstance(t, dict) or "ace" not in str((t.get("src") or {}).get("lines", "")):
        return None, None
    ace = _timing_lines(t.get("lines"))
    diffs = sorted(abs(ace[ln["n"]][0] - ln["s"]) for ln in lines if ln["n"] in ace)
    if len(diffs) < 3:
        return None, None
    return round(statistics.median(diffs), 3), round(diffs[min(len(diffs) - 1, int(0.9 * len(diffs)))], 3)


def build_timeline(audio_path, p, song_meta=None, tr=None, device="cuda:1", probe=None, tracker="beat_this",
                   fallback="librosa"):
    """Étape E1 complète. audio_path : WAV PCM 16 bits de fetch_audio ; p : paramètres du job clip ; song_meta :
    meta du result.json de la chanson montée (bpm, timing...) ; tr : audio_qa.Transcriber déjà chargé (None : pas de
    Whisper, vers estimés). Ordre GPU : beat_this (petit, libéré) puis Whisper ; tr reste à libérer par l'appelant.
    -> (chronologie du format 2.2, infos pour clip.py : {"language", "mix", "lyrics_source" (known|transcribed|none),
    "text" (transcription publiée, pour le storyboard), "publish" ({"lyrics_transcribed", "lyrics_timing"} ou None),
    "details", "timings"})."""
    p, song_meta = p or {}, song_meta or {}
    T = {}
    t0 = time.time()
    y, sr, D = load_audio(audio_path)
    T["chargement"] = round(time.time() - t0, 1)
    source = _source(p)
    known = _known(p, source)
    meter = song_meta.get("timesignature") or song_meta.get("beats_per_bar")
    try:
        meter = int(str(meter).split("/")[0]) if meter else None
    except ValueError:
        meter = None

    t0 = time.time()
    rh = rhythm(y, sr, ace_bpm=song_meta.get("bpm") if source != "import" else None, device=device,
                tracker=tracker, fallback=fallback, beats_per_bar=meter)
    T["rythme"] = round(time.time() - t0, 1)
    grid = dict(beats=rh["beats"], downbeats=rh["downbeats"], beats_per_bar=rh["beats_per_bar"], bpm=rh["bpm"])

    langs_mod = importlib.import_module(".langs", __package__)
    lyrics = re.sub(r"\r\n?", "\n", p.get("lyrics") or "")
    info = {"language": None, "mix": "", "lyrics_source": "none", "text": "", "publish": None, "details": {},
            "timings": T}
    det = {"known": known, "source": source}
    lines, sections, src_lines = [], [], "aucun"

    if known:
        language = langs_mod.language_of(p) if (source != "import" or p.get("language")) else None
        mix = langs_mod.mix_of(p) if source != "import" else ""
        t0 = time.time()
        reused = _song_timing(song_meta)
        if reused:
            lines = [ln for ln in reused["lines"] if isinstance(ln, dict)]
            st = (reused.get("karaoke") or {})
            det.update({"coverage": st.get("coverage"), "shown_ratio": st.get("shown_ratio"),
                        "timing_from": "chanson"})
            src_lines = (reused.get("src") or {}).get("lines") or "whisper"
        elif tr is not None:
            try:
                x16 = tr.load(audio_path)
                if language is None:  # import avec paroles données, sans langue choisie : vote de Whisper
                    vote = _attr("audio_qa", "vote_language")
                    language = (vote(tr.detect_language(x16)) if vote else None) or "fr"
                timing, wbl, d = known_lyrics_timing(p, tr, x16, D, language, mix)
                det.update(d)
                lines, stats = line_entries(lyrics, timing, wbl)
                det.update(stats)
                src_lines = "whisper" if lines else "estime"
            except Exception as e:  # l'analyse ne fait jamais échouer le clip : vers estimés, karaoké coupé
                log("Paroles datées impossibles :", repr(e)[:300])
                det["error"] = f"{type(e).__name__}: {e}"[:300]
                lines, src_lines = [], "estime"
        else:
            src_lines = "estime"
        language = language or "fr"
        med, p90 = _ace_vs_whisper(song_meta, lines)
        if med is not None:
            det.update({"ace_whisper_med": med, "ace_whisper_p90": p90})
            src_lines = "ace+whisper"
        T["paroles"] = round(time.time() - t0, 1)
        confs = {ln["n"]: ln.get("conf", 0.0) for ln in lines}
        sections = sections_from_lyrics(lyrics, [{"n": ln["n"], "s": ln["s"], "e": ln["e"]} for ln in lines],
                                        duration=D, confs=confs, **grid)
        info.update({"language": language, "mix": mix, "lyrics_source": "known"})
    else:
        t0 = time.time()
        imp = None
        if tr is not None and source == "import":  # chanson générée sans paroles : instrumentale, rien à écouter
            try:
                imp = import_timing(audio_path, tr, D)
            except Exception as e:
                log("Transcription impossible :", repr(e)[:300])
                det["error"] = f"{type(e).__name__}: {e}"[:300]
        T["transcription"] = round(time.time() - t0, 1)
        t0 = time.time()
        try:
            bnd = novelty_boundaries(y, sr, rh["beats"], beats_per_bar=rh["beats_per_bar"]) if rh["beats"] else []
        except Exception as e:
            log("Nouveauté spectrale impossible :", repr(e)[:300])
            bnd = []
        T["nouveaute"] = round(time.time() - t0, 1)
        det["boundaries"] = bnd
        if imp:
            det.update({k: imp.get(k) for k in ("language", "votes", "publish", "reason", "words", "rate", "agree")})
            tl = _timing_lines(imp.get("timing"))
            texts = dict(_verses(imp.get("lyrics") or ""))
            same = imp.get("lyrics", "").split() == lyrics.split()  # paroles « reconnues » déjà sur la chanson
            pub = bool(imp.get("publish"))
            if tl:
                rec = [{"n": n, "t": t, "e": e, "text": texts.get(n, "")} for n, (t, e) in sorted(tl.items())]
                sections = label_import_sections(rec, bnd, duration=D, with_lines=pub or same, **grid)
                src_lines = "transcription"
            if pub or (same and tl):
                conf = (imp.get("timing") or {}).get("confidence") or 0.0
                lines = [{"n": n, "s": round(t, 2), "e": round(e, 2), "conf": round(conf, 2), "ok": True,
                          "sweep": False, "words": []} for n, (t, e) in sorted(tl.items())]
            if pub:
                info["publish"] = {"lyrics_transcribed": imp["lyrics"], "lyrics_timing": imp["timing"]}
                info["text"] = imp.get("text") or ""
                info["lyrics_source"] = "transcribed"
            language = imp.get("language") if imp.get("language") in WORKER_LANGUAGES else None
            info["language"] = language
        if not sections:
            sections = sections_from_novelty(bnd, D, **grid)
        T["sections"] = round(time.time() - t0, 1)

    karaoke = karaoke_decision(det, lines, p, probe)
    timeline = {
        "v": 1, "src": {"lines": src_lines, "beats": rh["source"]}, "duration_s": round(D, 3),
        "bpm": rh["bpm"], "beats_per_bar": rh["beats_per_bar"], "cv": rh["cv"], "free_tempo": bool(rh["free"]),
        "beats": [round(b, 2) for b in rh["beats"]], "downbeats": [round(b, 2) for b in rh["downbeats"]],
        "sections": sections, "lines": lines, "karaoke": karaoke,
    }
    check_timeline(timeline)
    det["rhythm_reason"] = rh["reason"]
    info["details"] = {k: v for k, v in det.items() if k != "boundaries"} | {"boundaries": det.get("boundaries", [])}
    log("Chronologie :", {"src": timeline["src"], "bpm": timeline["bpm"], "sections": len(sections),
                          "lines": len(lines), "karaoke": karaoke, "timings": T})
    return timeline, info


def check_timeline(tl):
    """Contrôles de E1 (exception si la chronologie est incohérente) : sections couvrant [0, durée] sans trou ni
    chevauchement, vers datés dans l'ordre, temps croissants."""
    D = tl["duration_s"]
    secs = tl["sections"]
    if not secs or abs(secs[0]["s"]) > 1e-6 or abs(secs[-1]["e"] - D) > 1e-3:
        raise ValueError("sections : [0, durée] non couvert")
    for a, b in zip(secs, secs[1:]):
        if abs(a["e"] - b["s"]) > 1e-6 or b["s"] <= a["s"]:
            raise ValueError(f"sections : trou ou chevauchement à {a['e']} s")
    ns = [ln["n"] for ln in tl["lines"]]
    if ns != sorted(set(ns)):
        raise ValueError("vers datés hors d'ordre")
    if any(b2 < b1 for b1, b2 in zip(tl["beats"], tl["beats"][1:])):
        raise ValueError("temps non croissants")
    return True
