"""Chronologie du clip (pipeline/timeline.py) sans GPU ni modèle : faux Whisper, grilles de temps factices,
chansons synthétiques de 30 s, 3 min et 8 min, import sans paroles, hébreu, expression mélangée, tempo lent et rapide,
durée qui n'est pas un multiple d'un temps. Les essais librosa (repli du rythme, nouveauté spectrale) sont sautés si
librosa manque.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import importlib.util
import json
import os
import random
import sys
import tempfile
import unittest
import wave
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import cuts as C  # noqa: E402
from pipeline import timeline as T  # noqa: E402

HAS_LIBROSA = importlib.util.find_spec("librosa") is not None and importlib.util.find_spec("scipy") is not None
_quiet = mock.patch.object(T, "log", lambda *a, **k: None)


def setUpModule():
    _quiet.start()


def tearDownModule():
    _quiet.stop()

# Paroles fictives (exemples inventés, rien de personnel).
REFRAIN = """Joyeux anniversaire, Lucie chérie
Toutes les bougies brillent pour toi ce soir
Gam zou lé-tova, ma plus belle amie
Tu es la lumière de notre histoire"""

FR_3MIN = f"""[Intro]

[Couplet 1]
Quand la nuit tombe sur la ville endormie
Je pense à toi, à nos rires d'autrefois
Les étoiles dansent au-dessus de nos vies
Et ta voix douce me ramène chez moi

[Refrain]
{REFRAIN}

[Couplet 2]
Les années passent comme des feuilles au vent
Mais ton sourire reste le même au fond
On chante ensemble comme quand j'étais enfant
Et dans nos cœurs résonne ta chanson

[Refrain]
{REFRAIN}

[Pont]
On lève nos verres sous les guirlandes
Le monde entier peut bien attendre
Ce soir la fête est pour toi seule
Et nos mains se tiennent comme avant

[Refrain]
{REFRAIN}

[Outro]
Merci pour tout
"""
# blocs : 0 Intro (vide), 1 Couplet 1, 2 Refrain, 3 Couplet 2, 4 Refrain, 5 Pont, 6 Refrain, 7 Outro
GAPS_3MIN = {1: 9.0, 2: 2.5, 3: 2.5, 4: 2.5, 5: 12.0, 6: 2.5, 7: 3.0}

FR_30S = """[Couplet]
Le soleil se lève sur le jardin
Les oiseaux chantent pour toi ce matin

[Refrain]
Bon voyage, petit bateau
Vogue au loin sur les flots
"""

HE = """[בית]
שמש עולה מעל ההרים הירוקים
אנחנו שרים יחד בבוקר חדש
הלב שלי מלא באור ובשמחה
כל יום הוא מתנה קטנה ויפה

[פזמון]
יום הולדת שמח לך חברה יקרה
נרים כוסות ונשיר עד הלילה
אור גדול בתוך הבית שלנו
תמיד נהיה כאן ביחד איתך

[בית]
הרוח נושבת בין העצים
והים שקט מול החלון שלנו
אנחנו זוכרים את כל הימים
שבהם צחקנו בלי סוף ובלי דאגה

[פזמון]
יום הולדת שמח לך חברה יקרה
נרים כוסות ונשיר עד הלילה
אור גדול בתוך הבית שלנו
תמיד נהיה כאן ביחד איתך
"""

# Chanson importée sans paroles connues : ce que « chante » le faux Whisper, strophes séparées par de longues pauses.
IMPORT_STANZAS = [
    ["Sur la route du matin.", "Je marche seul vers la mer.", "Le vent me parle de toi.",
     "Et la lumière revient."],
    ["Danse avec moi sous la pluie.", "Chante avec moi toute la nuit.", "Le monde tourne pour nous deux.",
     "Rien ne peut nous arrêter."],
    ["Les vagues dessinent ton nom.", "Sur le sable du rivage blanc.", "Je garde au cœur ta chanson.",
     "Comme un trésor depuis longtemps."],
    ["Danse avec moi sous la pluie.", "Chante avec moi toute la nuit.", "Le monde tourne pour nous deux.",
     "Rien ne peut nous arrêter."],
]


def write_wav(path, dur, sr=8000, channels=1, seed=0):
    rng = np.random.default_rng(seed)
    x = (0.01 * rng.standard_normal((int(dur * sr), channels))).astype(np.float32)
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return path


def sing(lyrics, gaps, seed=1, total=None, tail=8.0):
    """Vérité terrain d'une chanson chantée vers après vers : ([(n, [(mot, début, fin)])], durée)."""
    rng = random.Random(seed)
    verses = dict(T._verses(lyrics))
    t, out = 0.0, []
    for bi, (_, ns) in enumerate(T.lyric_blocks(lyrics)):
        if not ns:
            continue
        t += gaps.get(bi, 1.0)
        for n in ns:
            ws = []
            for w in verses[n].split():
                d = T.syllables(w) * rng.uniform(0.24, 0.34)
                ws.append((w, t, t + d))
                t += d + rng.uniform(0.02, 0.08)
            out.append((n, ws))
            t += rng.uniform(0.4, 0.9)
    return out, (max(total, t + 1.0) if total else t + tail)


def heard(truth, seed=2, drop=0.08, merge=None):
    """Ce qu'entend le faux Whisper : mots sans ponctuation, 8 % de mots perdus, temps bruités. merge : {mots du
    vers recollés : forme entendue} (expression d'une autre langue entendue autrement)."""
    rng = random.Random(seed)
    out = []
    for _, ws in truth:
        k = 0
        while k < len(ws):
            hit = None
            for key, forms in (merge or {}).items():
                parts = key.split()
                if [w for w, _, _ in ws[k:k + len(parts)]] == parts:
                    hit = (len(parts), forms)
            if hit:
                n, forms = hit
                s0, e1 = ws[k][1], ws[k + n - 1][2]
                step = (e1 - s0) / len(forms)
                out += [(f, s0 + i * step, s0 + (i + 1) * step) for i, f in enumerate(forms)]
                k += n
                continue
            w, s, e = ws[k]
            k += 1
            if rng.random() < drop:
                continue
            out.append((w.strip(",.!?"), s + rng.gauss(0, 0.04), e + rng.gauss(0, 0.04)))
    return out


class FakeTr:
    """Faux audio_qa.Transcriber : mêmes méthodes (load, detect_language, words), mots déjà connus."""

    def __init__(self, words, dur, lang="fr", votes=None):
        self.wds, self.dur, self.lang = list(words), dur, lang
        self.votes = votes if votes is not None else [lang] * 3
        self.calls = 0

    def load(self, path):
        self.calls += 1
        return np.zeros(int(self.dur * 16000), dtype=np.float32)

    def detect_language(self, x):
        return list(self.votes)

    def words(self, x, language=None, win=30.0, hop=25.0, batch_size=1):
        self.calls += 1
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


def grid(bpm, dur, t0=0.3, per_bar=4):
    beats = np.arange(t0, dur, 60.0 / bpm)
    return beats, beats[::per_bar]


def tracker(bpm, dur, t0=0.3, per_bar=4):
    b, d = grid(bpm, dur, t0, per_bar)
    return lambda y, sr: (b, d)


def on_grid(t, beats, tol=0.011):
    return any(abs(t - b) <= tol for b in beats)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vocalia-tl-")
        self.addCleanup(self.tmp.cleanup)

    def wav(self, dur, name="a.wav", **kw):
        return write_wav(os.path.join(self.tmp.name, name), dur, **kw)

    def check_common(self, tl):
        T.check_timeline(tl)
        self.assertLess(len(json.dumps(tl)), 15000)
        D = tl["duration_s"]
        self.assertEqual(tl["sections"][-1]["e"], round(D, 3))
        for s in tl["sections"]:
            self.assertIn(s["label"], T.LABELS)
            self.assertGreater(s["e"], s["s"])
        seen = {}
        for s in tl["sections"]:  # occurrences numérotées par libellé, sans trou
            self.assertLessEqual(s["occurrence"], seen.get(s["label"], 0) + 1)
            seen[s["label"]] = max(seen.get(s["label"], 0), s["occurrence"])
        out = C.plan(tl)  # la découpe accepte toujours la chronologie
        self.assertEqual(out["segments"][-1]["f1"], int(round(D * C.FPS_OUT)))
        return out


# ---------------------------------------------------------------- rythme


class RhythmTest(unittest.TestCase):
    def test_beat_stats(self):
        b, d = grid(120, 20.0)
        st = T.beat_stats(b, d)
        self.assertEqual((st["bpm"], st["beats_per_bar"]), (120.0, 4))
        self.assertLess(st["cv"], 0.01)
        self.assertEqual(T.beat_stats([1.0])["bpm"], None)
        b3, d3 = grid(90, 20.0, per_bar=3)
        self.assertEqual(T.beat_stats(b3, d3)["beats_per_bar"], 3)

    def test_rhythm_check(self):
        b, d = grid(100, 30.0)
        st = T.beat_stats(b, d)
        self.assertEqual(T.rhythm_check(st), (True, ""))
        for ace in (100, 50, 200, 103.5):
            self.assertTrue(T.rhythm_check(st, ace)[0], ace)
        self.assertEqual(T.rhythm_check(st, 120), (False, "tempo_ace"))
        self.assertEqual(T.rhythm_check(T.beat_stats(b[:5], d[:2])), (False, "peu_de_temps"))
        rng = np.random.default_rng(0)
        irr = np.cumsum(0.6 * (1 + 0.5 * rng.uniform(-1, 1, 60)))
        self.assertEqual(T.rhythm_check(T.beat_stats(irr, irr[::4])), (False, "irregulier"))
        b5, d5 = grid(100, 30.0, per_bar=5)
        self.assertEqual(T.rhythm_check(T.beat_stats(b5, d5)), (False, "mesure_inconnue"))
        self.assertTrue(T.rhythm_check(st, "n/a")[0])  # BPM illisible : ignoré

    def test_beat_this_garde_lent_et_rapide(self):
        y = np.zeros(8000 * 60, dtype=np.float32)
        for bpm in (60, 180):
            r = T.rhythm(y, 8000, ace_bpm=bpm, tracker=tracker(bpm, 60.0), fallback=None)
            self.assertEqual((r["source"], r["bpm"], r["beats_per_bar"], r["free"]),
                             ("beat_this", float(bpm), 4, False))
        r = T.rhythm(y, 8000, ace_bpm=90, tracker=tracker(180, 60.0), fallback=None)  # double du BPM d'ACE-Step
        self.assertEqual(r["source"], "beat_this")

    def test_repli_et_aucun(self):
        y = np.zeros(8000 * 30, dtype=np.float32)
        b, d = grid(100, 30.0)
        calls = []

        def fb(yy, sr, bpm, meter):
            calls.append((bpm, meter))
            return b, d
        r = T.rhythm(y, 8000, ace_bpm=100, tracker=tracker(120, 30.0), fallback=fb)
        self.assertEqual((r["source"], r["bpm"]), ("librosa", 100.0))
        self.assertIn("beat_this:tempo_ace", r["reason"])
        self.assertEqual(calls, [(100.0, 4)])

        def boom(yy, sr):
            raise RuntimeError("cuda")
        r = T.rhythm(y, 8000, ace_bpm=100, tracker=boom, fallback=fb, beats_per_bar=3)
        self.assertEqual(r["source"], "librosa")
        self.assertIn("beat_this:RuntimeError", r["reason"])
        self.assertEqual(calls[-1], (100.0, 3))
        r = T.rhythm(y, 8000, ace_bpm=100, tracker=None, fallback=lambda *a: (b[:3], d[:1]))
        self.assertEqual((r["source"], r["beats"], r["bpm"]), ("aucun", [], 100.0))
        self.assertIn("librosa:peu_de_temps", r["reason"])

    def test_tempo_libre_seulement_sans_bpm_de_reference(self):
        rng = np.random.default_rng(1)
        irr = np.cumsum(0.6 * (1 + 0.5 * rng.uniform(-1, 1, 80)))
        y = np.zeros(8000 * 60, dtype=np.float32)
        r = T.rhythm(y, 8000, ace_bpm=None, tracker=lambda yy, sr: (irr, irr[::4]), fallback=None)
        self.assertEqual((r["source"], r["free"], r["reason"]), ("beat_this", True, "tempo_libre"))
        r = T.rhythm(y, 8000, ace_bpm=100, tracker=lambda yy, sr: (irr, irr[::4]), fallback=None)
        self.assertEqual(r["source"], "aucun")  # chanson générée : jamais de tempo libre

    def test_downbeat_phase(self):
        s = np.ones(32)
        s[2::4] = 5.0
        self.assertEqual(T.downbeat_phase(s, 4), 2)
        self.assertEqual(T.downbeat_phase([], 4), 0)

    def test_versions_fixees(self):
        import torch
        with mock.patch.object(torch, "__version__", "2.11.0+cu130"):
            self.assertEqual(T._torchaudio_spec(), ("torchaudio==2.11.0", "https://download.pytorch.org/whl/cu130"))
            self.assertEqual(T._torchaudio_spec(exact=False)[0], "torchaudio==2.11.*")
        with mock.patch.object(torch, "__version__", "2.10.1"):
            self.assertEqual(T._torchaudio_spec(), ("torchaudio==2.10.1", None))
        self.assertTrue(all("==" in v for v in T.BEAT_THIS_DEPS.values()))

    def test_beat_this_sans_poids_ni_installation(self):
        saved = dict(T._BEAT_THIS)
        T._BEAT_THIS.clear()
        try:
            with mock.patch.object(T, "pip", side_effect=AssertionError("pas d'installation")):
                st = T.ensure_beat_this(install=False)
            self.assertEqual(set(st), {"ok", "installed", "missing", "error", "versions"})
            self.assertIn("torch", st["versions"])
            self.assertEqual(st["installed"], [])
            self.assertEqual(st["ok"], not st["missing"] and not st["error"])
            with mock.patch.dict(os.environ, {"VOCALIA_BEAT_THIS": ""}), \
                    mock.patch.object(T, "find_input_dir", return_value=None):
                self.assertIsNone(T.beat_this_checkpoint())
                self.assertIsNone(T.beat_this_tracker("cpu"))
                y = np.zeros(8000 * 30, dtype=np.float32)
                b, d = grid(100, 30.0)
                r = T.rhythm(y, 8000, ace_bpm=100, tracker="beat_this", fallback=lambda *a: (b, d))
                self.assertEqual(r["source"], "librosa")
        finally:
            T._BEAT_THIS.clear()
            T._BEAT_THIS.update(saved)


@unittest.skipUnless(HAS_LIBROSA, "librosa absent")
class LibrosaTest(unittest.TestCase):
    @staticmethod
    def clicks(dur, bpm, sr=22050, t0=0.35, seed=0):
        rng = np.random.default_rng(seed)
        n = int(dur * sr)
        x = 0.02 * rng.standard_normal(n).astype(np.float32)
        beat, k, t = 60.0 / bpm, 0, t0
        L = int(0.04 * sr)
        env = np.exp(-np.arange(L) / (0.01 * sr))
        while t < dur - 0.05:
            i = int(t * sr)
            f, amp = (60, 0.9) if k % 4 == 0 else (1500, 0.4)
            seg = amp * np.sin(2 * np.pi * f * np.arange(L) / sr) * env
            x[i:i + L] += seg[:max(0, min(L, n - i))]
            k += 1
            t += beat
        return x, sr

    def test_repli_librosa_tempo_et_premiers_temps(self):
        y, sr = self.clicks(30.3, 100)
        r = T.rhythm(y, sr, ace_bpm=100, tracker=None, fallback="librosa")
        self.assertEqual(r["source"], "librosa")
        self.assertAlmostEqual(r["bpm"], 100, delta=2.5)
        true_down = 0.35 + 2.4 * np.arange(12)
        hits = sum(np.min(np.abs(true_down - d)) < 0.08 for d in r["downbeats"])
        self.assertGreaterEqual(hits / len(r["downbeats"]), 0.8)

    def test_nouveaute_deux_timbres(self):
        sr, parts = 22050, []
        for k in range(4):
            yy, _ = self.clicks(24.0, 120, seed=k)
            tt = np.arange(len(yy)) / sr
            tone = 0.2 * np.sin(2 * np.pi * (220 if k % 2 == 0 else 330) * tt)
            if k % 2:
                tone = tone + 0.15 * np.sin(2 * np.pi * 1760 * tt)
            parts.append(yy + tone.astype(np.float32))
        y = np.concatenate(parts)
        beats = np.arange(0.35, len(y) / sr, 0.5)
        b = T.novelty_boundaries(y, sr, beats)
        self.assertTrue(b)
        for t in b:
            self.assertLess(min(abs(t - x) for x in (24.0, 48.0, 72.0)), 2.0, b)
        self.assertEqual(T.novelty_boundaries(y[:sr * 10], sr, beats[:20]), [])  # trop court


class NoveltyLogicTest(unittest.TestCase):
    def test_foote_et_pics(self):
        n = 96
        S = np.zeros((n, n))
        S[:48, :48] = 1.0
        S[48:, 48:] = 1.0
        nov = T.foote_novelty(S, half=8)
        self.assertEqual(int(np.argmax(nov)), 48)
        self.assertAlmostEqual(float(nov.max()), 1.0, places=6)
        peaks = T.pick_peaks(nov, radius=8, min_value=0.3, min_gap=32)
        self.assertIn(48, peaks)  # les bords (bourrage à zéro) sont écartés par novelty_boundaries
        self.assertEqual([i for i in peaks if 4 <= i < n - 4], [48])
        nov2 = np.zeros(100)
        nov2[[10, 20, 60]] = [0.5, 0.9, 0.2]
        self.assertEqual(T.pick_peaks(nov2, radius=3, min_value=0.3, min_gap=32), [20])
        self.assertEqual(T.pick_peaks(nov2, radius=3, min_value=0.1, min_gap=5), [10, 20, 60])


# ---------------------------------------------------------------- mots, import, refrains


class WordsTest(unittest.TestCase):
    def test_syllabes(self):
        self.assertIn(T.syllables("anniversaire"), (4, 5))  # estimation : e muet compté ou non
        self.assertEqual(T.syllables("chanson"), 2)
        self.assertEqual(T.syllables("toi"), 1)
        self.assertEqual(T.syllables("שמחה"), 2)
        self.assertEqual(T.syllables("123"), 1)

    def test_boucle_d_hallucination(self):
        loop = [("merci d'avoir regardé", 0, 1)] * 6
        self.assertTrue(T.has_loop(loop))
        self.assertTrue(T.has_loop([("on y va", 0, 1)] * 5))           # trigramme du document
        self.assertFalse(T.has_loop([("on y va", 0, 1)] * 3))
        self.assertFalse(T.has_loop(loop, lyrics="\n".join(["Merci d'avoir regardé"] * 6)))  # répétition écrite
        self.assertFalse(T.has_loop([("la la la", 0, 1)] * 6))  # un seul mot répété : pas un trigramme
        self.assertFalse(T.has_loop([("un deux trois quatre cinq six", 0, 1)]))

    def test_mots_non_ancres(self):
        wbl = {0: [{"w": "Joyeux", "s": 1.0, "e": 1.5, "anchor": True},
                   {"w": "anniversaire", "s": None, "e": None, "anchor": False},
                   {"w": "Lucie", "s": 3.0, "e": 3.5, "anchor": True},
                   {"w": "chérie", "s": None, "e": None, "anchor": False}],
               1: [{"w": "rien", "s": None, "e": None, "anchor": False}]}
        T.fill_unanchored(wbl)
        a = wbl[0][1]
        self.assertEqual((a["s"], a["e"], a["interp"], a["run"]), (1.5, 3.0, True, 1))
        self.assertTrue(wbl[0][3]["est"])
        self.assertAlmostEqual(wbl[0][3]["s"], 3.5)
        self.assertGreater(wbl[0][3]["e"], 3.5)
        self.assertIsNone(wbl[1][0]["s"])  # vers sans ancre : inchangé

    def test_filtre_de_publication(self):
        lyr = " ".join(["mot"] * 50)
        ok = {"lyrics": lyr, "language": "fr", "votes": ["fr", "fr", "he"],
              "timing": {"v": 1, "lines": [{"n": 0, "t": 0.0, "e": 25.0}], "confidence": 0.8}}
        self.assertEqual(T.publish_filter(ok)[:2], (True, ""))
        cases = [({"lyrics": "trois mots seulement"}, "peu_de_mots"),
                 ({"timing": {**ok["timing"], "confidence": 0.5}}, "confiance"),
                 ({"timing": {**ok["timing"], "lines": [{"n": 0, "t": 0.0, "e": 5.0}]}}, "debit"),
                 ({"timing": {**ok["timing"], "lines": [{"n": 0, "t": 0.0, "e": 100.0}]}}, "debit"),
                 ({"language": "ar"}, "langue"),
                 ({"votes": ["fr", "he", "en"]}, "langues_melangees")]
        for change, why in cases:
            self.assertEqual(T.publish_filter({**ok, **change})[1], why, change)

    def test_refrains_d_une_transcription(self):
        texts = ["a b c", "d e f", "r s t", "u v w", "g h i", "j k l", "r s t", "u v w", "m n o"]
        self.assertEqual(T.chorus_blocks(texts), [("verse", [0, 1]), ("chorus", [2, 3]), ("verse", [4, 5]),
                                                  ("chorus", [6, 7]), ("verse", [8])])
        self.assertEqual(T.chorus_blocks(["a b", "c d", "e f"]), [("verse", [0, 1, 2])])

    def test_libelles(self):
        for tag, lab in (("Couplet 2", "verse"), ("Refrain", "chorus"), ("Chorus - doux", "chorus"),
                         ("Pont", "bridge"), ("פזמון", "chorus"), ("בית", "verse"), ("Outro", "outro"),
                         ("Solo", "instrumental"), ("Inconnu", "verse")):
            self.assertEqual(T.tag_label(tag), lab, tag)


# ---------------------------------------------------------------- sections et karaoké (logique pure)


class SectionsTest(unittest.TestCase):
    LYR = "[Couplet]\nun\ndeux\n[Refrain]\ntrois\nquatre\n[Couplet]\ncinq\nsix\n"

    def test_sections_depuis_les_paroles(self):
        b, d = grid(100, 60.0)
        timing = [{"n": 0, "s": 5.1, "e": 8.0}, {"n": 1, "s": 8.5, "e": 11.0}, {"n": 2, "s": 12.0, "e": 15.0},
                  {"n": 3, "s": 15.5, "e": 18.0}, {"n": 4, "s": 30.0, "e": 33.0}, {"n": 5, "s": 33.5, "e": 36.0}]
        secs = T.sections_from_lyrics(self.LYR, timing, b, d, duration=60.0, beats_per_bar=4, bpm=100)
        self.assertEqual([s["label"] for s in secs], ["intro", "verse", "chorus", "instrumental", "verse", "outro"])
        self.assertEqual([s["occurrence"] for s in secs], [1, 1, 1, 1, 2, 1])
        self.assertEqual(secs[1]["lines"], [0, 1])
        for s, first in ((secs[1], 5.1), (secs[2], 12.0), (secs[4], 30.0)):
            self.assertTrue(on_grid(s["s"], b), s)
            self.assertTrue(first - 0.6 - 1e-6 <= s["s"] <= first + 0.15 + 1e-6, s)  # anacrouse bornée
        self.assertTrue(on_grid(secs[3]["s"], d))  # instrumental : premier temps après le dernier mot
        self.assertEqual((secs[0]["s"], secs[-1]["e"]), (0.0, 60.0))

    def test_vers_non_dates_et_repli_proportionnel(self):
        secs = T.sections_from_lyrics(self.LYR, [{"n": 0, "s": 1.0, "e": 3.0}, {"n": 5, "s": 20.0, "e": 22.0}],
                                      duration=30.0)
        self.assertEqual([s["label"] for s in secs][:3], ["verse", "chorus", "verse"])
        secs = T.sections_from_lyrics(self.LYR, None, duration=30.0)
        self.assertEqual([(s["label"], s["s"]) for s in secs], [("verse", 0.0), ("chorus", 10.0), ("verse", 20.0)])

    def test_sections_depuis_la_nouveaute(self):
        b, d = grid(120, 100.0)
        secs = T.sections_from_novelty([20.1, 52.0, 80.2], 100.0, b, d, 4, 120)
        self.assertEqual([s["label"] for s in secs], ["intro", "verse", "verse", "outro"])
        self.assertEqual([s["occurrence"] for s in secs], [1, 1, 2, 1])
        self.assertTrue(all(on_grid(s["s"], d) for s in secs[1:]))
        self.assertEqual(T.sections_from_novelty([], 50.0), [
            {"label": "verse", "occurrence": 1, "s": 0.0, "e": 50.0, "conf": 0.0, "lines": []}])


class KaraokeTest(unittest.TestCase):
    LINES = [{"n": 0, "s": 1.0, "e": 2.0, "ok": True, "sweep": True, "words": []}]
    GOOD = {"known": True, "source": "generee", "coverage": 0.8, "shown_ratio": 0.9, "loop": False}

    def decide(self, det=None, p=None, probe=None, lines=None):
        return T.karaoke_decision({**self.GOOD, **(det or {})}, self.LINES if lines is None else lines, p or {},
                                  probe)

    def test_tous_les_cas(self):
        k = self.decide()
        self.assertEqual((k["enabled"], k["word_level"], k["reason"]), (True, True, ""))
        cases = [({}, {"karaoke": "off"}, None, None, "desactive"),
                 ({"known": False, "source": "import"}, None, None, None, "import_sans_paroles"),
                 ({"known": False}, None, None, None, "pas_de_paroles"),
                 ({}, None, None, [], "alignement_impossible"),   # paroles connues, vers non placés
                 ({}, None, {"libass": False}, None, "libass_absent"),
                 ({}, None, {"libass": True, "glyphs_missing": ["א"]}, None, "glyphes_manquants"),
                 ({"loop": True}, None, None, None, "boucle_whisper"),
                 ({"coverage": 0.59}, None, None, None, "couverture_faible"),
                 ({"shown_ratio": 0.7}, None, None, None, "vers_affichables_insuffisants"),
                 ({"ace_whisper_med": 0.6}, None, None, None, "accord_ace_whisper"),
                 ({"ace_whisper_med": 0.2, "ace_whisper_p90": 1.2}, None, None, None, "accord_ace_whisper"),
                 ({"ref_med": 0.8}, None, None, None, "ecart_vers_worker")]
        for det, p, probe, lines, why in cases:
            k = self.decide(det, p, probe, lines)
            self.assertEqual((k["enabled"], k["word_level"], k["reason"]), (False, False, why), why)
        k = self.decide(lines=[dict(self.LINES[0], sweep=False)])
        self.assertEqual((k["enabled"], k["word_level"]), (True, False))  # vers seulement, sans balayage

    def test_coupure_apres_coup(self):
        tl = {"karaoke": {"enabled": True, "word_level": True, "reason": ""}, "lines": self.LINES}
        T.set_karaoke_off(tl, "glyphes_manquants")
        self.assertEqual(tl["karaoke"]["reason"], "glyphes_manquants")
        self.assertEqual(T.karaoke_lines(tl, "un deux"), [])


# ---------------------------------------------------------------- chronologie complète


class BuildTimelineTest(Base):
    def song(self, lyrics, gaps, bpm=100.0, lang="fr", total=None, merge=None, seed=1, **p):
        truth, D = sing(lyrics, gaps, seed=seed, total=total)
        tr = FakeTr(heard(truth, seed=seed + 1, merge=merge), D, lang)
        path = self.wav(D)
        params = {"type": "clip", "lyrics": lyrics, "language": lang, "audio": {"kind": "kernel"}, **p}
        return truth, D, tr, path, params

    def test_chanson_de_trois_minutes(self):
        truth, D, tr, path, p = self.song(FR_3MIN, GAPS_3MIN, mix="he", total=180.0,
                                          merge={"Gam zou lé-tova,": ["gamzou", "letova"]})
        self.assertEqual(D, 180.0)
        b, d = grid(100, D)
        tl, info = T.build_timeline(path, p, {"bpm": 100}, tr, tracker=tracker(100, D), fallback=None,
                                    probe={"libass": True})
        out = self.check_common(tl)
        self.assertEqual(tl["src"], {"lines": "whisper", "beats": "beat_this"})
        self.assertEqual((tl["bpm"], tl["beats_per_bar"], tl["free_tempo"]), (100.0, 4, False))
        self.assertEqual([s["label"] for s in tl["sections"]],
                         ["intro", "verse", "chorus", "verse", "chorus", "instrumental", "bridge", "chorus", "outro"])
        self.assertEqual([s["occurrence"] for s in tl["sections"] if s["label"] == "chorus"], [1, 2, 3])
        first = {n: ws[0][1] for n, ws in truth}
        for s in tl["sections"][1:]:
            self.assertTrue(on_grid(s["s"], b), s)
            if s["lines"]:
                self.assertLessEqual(s["s"], first[s["lines"][0]] + 0.15 + 1e-6)
        # vers datés à moins de 0,3 s du vrai début
        self.assertGreaterEqual(len(tl["lines"]), 0.9 * len(truth))
        for ln in tl["lines"]:
            self.assertLess(abs(ln["s"] - first[ln["n"]]), 0.3, ln)
        k = tl["karaoke"]
        self.assertEqual((k["enabled"], k["word_level"], k["reason"]), (True, True, ""))
        self.assertGreaterEqual(k["coverage"], 0.8)
        # expression hébraïque entendue « gamzou letova » : appariée d'un bloc dans les 3 refrains
        gz = [n for n, t in T._verses(FR_3MIN) if t.startswith("Gam zou")]
        self.assertEqual(len(gz), 3)
        lines = {ln["n"]: ln for ln in tl["lines"]}
        truth_d = dict(truth)
        for n in gz:
            self.assertIn(n, lines)
            ws = lines[n]["words"]
            self.assertTrue(all(w.get("block") for w in ws[:3]), ws[:3])
            self.assertTrue(lines[n]["ok"])
            # temps du bloc entendu (début raccourci par clean_words après une pause, comme le fait Whisper)
            self.assertLess(abs(ws[0]["s"] - truth_d[n][0][1]), 0.4)
            self.assertLess(abs(ws[2]["e"] - truth_d[n][2][2]), 0.4)
        self.assertEqual(info["lyrics_source"], "known")
        self.assertEqual((info["language"], info["mix"]), ("fr", "he"))
        self.assertIsNone(info["publish"])
        kl = T.karaoke_lines(tl, FR_3MIN)
        self.assertTrue(kl and all(x["words"] for x in kl))
        self.assertEqual(kl[0]["words"][0]["w"], "Quand")
        # découpe : chaque vers tombe dans au moins un créneau, refrains repris
        seg_lines = {n for sg in out["segments"] for n in sg["lines"]}
        self.assertTrue({ln["n"] for ln in tl["lines"]} <= seg_lines)
        self.assertGreater(out["reuse"]["shots_reused"], 0)

    def test_chanson_de_trente_secondes(self):
        truth, D, tr, path, p = self.song(FR_30S, {0: 2.5, 1: 1.5}, total=30.0)
        self.assertAlmostEqual(D, 30.0, delta=3.0)
        tl, info = T.build_timeline(path, p, {"bpm": 120}, tr, tracker=tracker(120, D), fallback=None)
        self.check_common(tl)
        labels = [s["label"] for s in tl["sections"]]
        self.assertIn("verse", labels)
        self.assertIn("chorus", labels)
        self.assertEqual(len(tl["lines"]), 4)
        self.assertTrue(tl["karaoke"]["enabled"])

    def test_hebreu(self):
        truth, D, tr, path, p = self.song(HE, {0: 4.0, 1: 2.0, 2: 6.0, 3: 2.0}, bpm=90, lang="he")
        tl, info = T.build_timeline(path, p, {"bpm": 90}, tr, tracker=tracker(90, D), fallback=None,
                                    probe={"libass": True})
        self.check_common(tl)
        self.assertEqual([s["label"] for s in tl["sections"] if s["lines"]], ["verse", "chorus", "verse", "chorus"])
        self.assertEqual(info["language"], "he")
        first = {n: ws[0][1] for n, ws in truth}
        self.assertGreaterEqual(len(tl["lines"]), 14)
        for ln in tl["lines"]:
            self.assertLess(abs(ln["s"] - first[ln["n"]]), 0.4, ln)
        self.assertTrue(tl["karaoke"]["enabled"], tl["karaoke"])
        # glyphes hébreux absents de la police : karaoké coupé, vers datés conservés
        tl2, _ = T.build_timeline(path, p, {"bpm": 90}, tr, tracker=tracker(90, D), fallback=None,
                                  probe={"libass": True, "glyphs_missing": ["ש"]})
        self.assertEqual(tl2["karaoke"]["reason"], "glyphes_manquants")
        self.assertEqual(len(tl2["lines"]), len(tl["lines"]))

    def test_duree_non_multiple_d_un_temps(self):
        truth, D, tr, path, p = self.song(FR_30S, {0: 3.0, 1: 2.0}, total=61.37)
        self.assertAlmostEqual(D, 61.37, places=2)
        tl, _ = T.build_timeline(path, p, {"bpm": 97}, tr, tracker=tracker(97, D, t0=0.41), fallback=None)
        self.assertAlmostEqual(tl["duration_s"], 61.37, places=2)
        self.assertNotAlmostEqual((tl["duration_s"] - 0.41) / (60 / 97) % 1, 0.0, places=2)
        out = self.check_common(tl)
        self.assertEqual(out["segments"][-1]["f1"], round(tl["duration_s"] * C.FPS_OUT))

    def test_ecart_avec_les_vers_du_worker(self):
        truth, D, tr, path, p = self.song(FR_30S, {0: 2.0, 1: 1.5}, total=40.0)
        ref = {"v": 1, "confidence": 0.9,
               "lines": [{"n": n, "t": round(ws[0][1] + 0.8, 2), "e": round(ws[-1][2] + 0.8, 2)} for n, ws in truth]}
        tl, info = T.build_timeline(path, {**p, "lyricsTiming": ref}, {"bpm": 100}, tr, tracker=tracker(100, D),
                                    fallback=None)
        self.assertGreater(info["details"]["ref_med"], 0.5)
        self.assertEqual(tl["karaoke"]["reason"], "ecart_vers_worker")
        ok = {**ref, "lines": [dict(x, t=x["t"] - 0.8, e=x["e"] - 0.8) for x in ref["lines"]]}
        tl, info = T.build_timeline(path, {**p, "lyricsTiming": ok}, {"bpm": 100}, tr, tracker=tracker(100, D),
                                    fallback=None)
        self.assertLess(info["details"]["ref_med"], 0.2)
        self.assertTrue(tl["karaoke"]["enabled"])

    def test_desaccord_avec_le_lrc_d_ace_step(self):
        truth, D, tr, path, p = self.song(FR_30S, {0: 2.0, 1: 1.5}, total=40.0)
        ace = {"v": 1, "src": {"lines": "ace"},
               "lines": [{"n": n, "t": round(ws[0][1] + 0.9, 2), "e": round(ws[-1][2], 2)} for n, ws in truth]}
        tl, info = T.build_timeline(path, p, {"bpm": 100, "timing": ace}, tr, tracker=tracker(100, D), fallback=None)
        self.assertEqual(tl["src"]["lines"], "ace+whisper")
        self.assertEqual(tl["karaoke"]["reason"], "accord_ace_whisper")

    def test_sans_whisper_vers_estimes(self):
        truth, D, tr, path, p = self.song(FR_3MIN, GAPS_3MIN)
        tl, info = T.build_timeline(path, p, {"bpm": 100}, None, tracker=tracker(100, D), fallback=None)
        self.check_common(tl)
        self.assertEqual((tl["src"]["lines"], tl["lines"]), ("estime", []))
        self.assertEqual(tl["karaoke"]["reason"], "alignement_impossible")   # paroles connues : message du site
        self.assertIn("chorus", [s["label"] for s in tl["sections"]])

    def test_chanson_generee_sans_paroles(self):
        D = 45.0
        tr = FakeTr([], D)
        tl, info = T.build_timeline(self.wav(D), {"lyrics": "", "audio": {"kind": "kernel"}}, {"bpm": 100}, tr,
                                    tracker=tracker(100, D), fallback=None)
        self.check_common(tl)
        self.assertEqual(tr.calls, 0)  # instrumentale : Whisper n'est pas lancé
        self.assertEqual((tl["karaoke"]["reason"], info["lyrics_source"]), ("pas_de_paroles", "none"))

    def test_rythme_absent_decoupe_reguliere(self):
        truth, D, tr, path, p = self.song(FR_30S, {0: 2.0, 1: 1.5}, total=40.0)
        tl, _ = T.build_timeline(path, p, {"bpm": 100}, tr, tracker=None, fallback=None)
        self.assertEqual((tl["src"]["beats"], tl["beats"], tl["bpm"]), ("aucun", [], 100.0))
        self.check_common(tl)


class ImportTest(Base):
    def import_song(self, stanzas, seed=3, lead=6.0, tail=10.0):
        """Mots chantés d'une chanson importée : 0,8 s entre les vers, 4 s entre les strophes."""
        rng = random.Random(seed)
        t, words = lead, []
        for k, st in enumerate(stanzas):
            if k:
                t += 4.0
            for line in st:
                for w in line.split():
                    d = T.syllables(w) * rng.uniform(0.26, 0.32)
                    words.append((w, t, t + d))
                    t += d + 0.05
                t += 0.8
        return words, t + tail

    def params(self, **kw):
        return {"type": "clip", "source": "import", "audio": {"kind": "url"}, **kw}

    def test_import_transcrit_publie_avec_refrain(self):
        words, D = self.import_song(IMPORT_STANZAS)
        tr = FakeTr(words, D, "fr")
        b, d = grid(110, D)
        with mock.patch.object(T, "novelty_boundaries", return_value=[]):
            tl, info = T.build_timeline(self.wav(D), self.params(), None, tr, tracker=tracker(110, D),
                                        fallback=None)
        self.check_common(tl)
        self.assertEqual(info["lyrics_source"], "transcribed")
        pub = info["publish"]
        self.assertTrue(pub and pub["lyrics_transcribed"] and pub["lyrics_timing"]["confidence"] >= 0.6)
        self.assertEqual(tl["src"]["lines"], "transcription")
        self.assertEqual(len(tl["lines"]), len(pub["lyrics_timing"]["lines"]))
        self.assertTrue(all(ln["ok"] and not ln["sweep"] for ln in tl["lines"]))
        labels = [s["label"] for s in tl["sections"]]
        self.assertEqual([s["occurrence"] for s in tl["sections"] if s["label"] == "chorus"], [1, 2], labels)
        self.assertEqual(tl["karaoke"]["reason"], "import_sans_paroles")  # pas de karaoké sur une transcription
        self.assertEqual(info["language"], "fr")
        self.assertTrue(info["text"].startswith("Sur la route"))
        # 2e clip du même import : paroles « reconnues » renvoyées par le Worker, sans lyricsSource
        for extra in ({}, {"lyricsSource": "reconnues"}):
            with mock.patch.object(T, "novelty_boundaries", return_value=[]):
                tl2, info2 = T.build_timeline(self.wav(D, "b.wav"), self.params(lyrics=pub["lyrics_transcribed"],
                                                                                 **extra),
                                              None, tr, tracker=tracker(110, D), fallback=None)
            self.assertEqual(info2["lyrics_source"], "transcribed")
            self.assertEqual(tl2["karaoke"]["reason"], "import_sans_paroles")
            self.assertEqual([ln["n"] for ln in tl2["lines"]], [ln["n"] for ln in tl["lines"]])

    def test_import_non_publie_sections_sans_vers(self):
        words, D = self.import_song(IMPORT_STANZAS)
        tr = FakeTr(words, D, "fr", votes=["fr", "he", "en"])  # langue incertaine : rien de publié
        with mock.patch.object(T, "novelty_boundaries", return_value=[]):
            tl, info = T.build_timeline(self.wav(D), self.params(), None, tr, tracker=tracker(110, D),
                                        fallback=None)
        self.check_common(tl)
        self.assertIsNone(info["publish"])
        self.assertEqual(tl["lines"], [])
        self.assertTrue(all(s["lines"] == [] for s in tl["sections"]))
        self.assertIn(info["details"]["reason"], ("confiance", "langues_melangees"))

    def test_import_avec_paroles_de_la_personne(self):
        truth, D = sing(FR_30S, {0: 3.0, 1: 2.0}, total=35.0)
        tr = FakeTr(heard(truth), D, "fr")
        p = self.params(lyrics=FR_30S, lyricsSource="perso", language="fr")
        tl, info = T.build_timeline(self.wav(D), p, {"bpm": 140}, tr, tracker=tracker(100, D), fallback=None)
        self.check_common(tl)
        self.assertEqual(info["lyrics_source"], "known")
        self.assertEqual(tl["src"]["beats"], "beat_this")  # BPM d'ACE-Step ignoré pour un import
        self.assertTrue(tl["karaoke"]["enabled"], tl["karaoke"])
        self.assertEqual(len(tl["lines"]), 4)
        # sans langue choisie : vote de Whisper
        p2 = self.params(lyrics=FR_30S, lyricsSource="perso")
        tl2, info2 = T.build_timeline(self.wav(D, "b.wav"), p2, None, tr, tracker=tracker(100, D), fallback=None)
        self.assertEqual(info2["language"], "fr")

    def test_import_de_huit_minutes_sans_paroles(self):
        D = 480.0
        tr = FakeTr([], D, "fr")
        bnd = [24.4, 56.3, 88.9, 121.3, 153.8, 186.3, 218.9, 251.4, 283.9, 316.4, 348.9, 381.5, 414.0, 446.5]
        with mock.patch.object(T, "novelty_boundaries", return_value=bnd):
            tl, info = T.build_timeline(self.wav(D, sr=4000), self.params(), None, tr, tracker=tracker(118, D),
                                        fallback=None)
        self.check_common(tl)
        labels = [s["label"] for s in tl["sections"]]
        self.assertEqual((labels[0], labels[-1], len(labels)), ("intro", "outro", len(bnd) + 1))
        self.assertEqual(set(labels[1:-1]), {"verse"})
        self.assertEqual(tl["lines"], [])
        self.assertEqual((info["lyrics_source"], info["publish"]), ("none", None))
        self.assertEqual(tl["karaoke"]["reason"], "import_sans_paroles")
        self.assertEqual(info["details"]["reason"], "peu_de_mots")
        out = C.plan(tl, budget=57)
        st = out["reuse"]
        self.assertLessEqual(st["uses_max"], 3)
        self.assertLessEqual(st["share"], 0.40)
        self.assertTrue(st["over_budget"])
        # sans Whisper : sections de la nouveauté seule
        with mock.patch.object(T, "novelty_boundaries", return_value=bnd):
            tl3, info3 = T.build_timeline(self.wav(D, "b.wav", sr=4000), self.params(), None, None,
                                          tracker=tracker(118, D), fallback=None)
        self.assertEqual([s["s"] for s in tl3["sections"]], [s["s"] for s in tl["sections"]])


class AudioTest(Base):
    def test_wav_stereo_et_duree_decodee(self):
        path = self.wav(2.5, sr=8000, channels=2)
        y, sr, D = T.load_audio(path)
        self.assertEqual((sr, y.ndim, y.dtype), (8000, 1, np.float32))
        self.assertAlmostEqual(D, 2.5, places=3)

    def test_fichier_illisible(self):
        path = os.path.join(self.tmp.name, "x.wav")
        with open(path, "wb") as f:
            f.write(b"pas un wav")
        with self.assertRaises(Exception):
            T.load_audio(path)


if __name__ == "__main__":
    unittest.main()
