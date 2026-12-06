"""Paroles synchronisées (pipeline/lyricsync.py) sans GPU : chansons simulées (vrais horodatages connus) et
transcriptions Whisper simulées (mots perdus ou faux, refrains ratés, hallucinations, boucles, mots collés).
Lancer : cd kaggle && python3 -m unittest discover -s tests"""
import json
import os
import random
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import lyricsync as ls  # noqa: E402
from pipeline.pronounce import to_singing  # noqa: E402

FR = """[Couplet 1]
Quand la nuit tombe sur la ville endormie
Je pense à toi, à nos rires d'autrefois
Les étoiles dansent au-dessus de nos vies
Et ta voix douce me ramène chez moi

[Refrain]
Joyeux anniversaire, maman chérie
Toutes les bougies brillent pour toi ce soir
Joyeux anniversaire, ma plus belle amie
Tu es la lumière de notre histoire

[Couplet 2]
Les années passent comme des feuilles au vent
Mais ton sourire reste le même au fond
On chante ensemble comme quand j'étais enfant
Et dans nos cœurs résonne ta chanson

[Refrain]
Joyeux anniversaire, maman chérie
Toutes les bougies brillent pour toi ce soir
Joyeux anniversaire, ma plus belle amie
Tu es la lumière de notre histoire

[Pont]
Oh oh oh, oh oh oh
Merci pour tout, merci pour l'amour

[Refrain]
Joyeux anniversaire, maman chérie
Toutes les bougies brillent pour toi ce soir
Joyeux anniversaire, ma plus belle amie
Tu es la lumière de notre histoire
(x2)
"""
REFRAINS = (range(4, 8), range(12, 16), range(18, 22))

HANOUKA = """[Couplet]
Les bougies s'allument une à une ce soir
'Hanouka revient avec tant d'espoir
Le sévivon tourne au milieu des enfants
Nès gadol haya cham, chantent les grands

[Refrain]
'Hag 'Hanouka saméa'h, la lumière est là
Huit petites flammes dans la hanoukia
'Hag 'Hanouka saméa'h, chante avec moi
Lé'haïm, lé'haïm, la fête est là
"""

HE = """[בית]
אִמָּא שֶׁלִּי, אַתְּ הָאוֹר בַּבַּיִת
כָּל בֹּקֶר אַתְּ מְחַיֶּכֶת אֵלַי
גַּם כְּשֶׁקָּשֶׁה, אַתְּ אוֹמֶרֶת גַּם זוֹ לְטוֹבָה
וְהַלֵּב שֶׁלִּי מִתְמַלֵּא אַהֲבָה

[פזמון]
תּוֹדָה, אִמָּא, עַל הַכֹּל
תּוֹדָה עַל כָּל יוֹם וְכָל לַיְלָה
תּוֹדָה, אִמָּא, עַל הַכֹּל
אַתְּ הַשִּׁיר הֲכִי יָפֶה
"""

# Chanson française avec quelques mots en alphabet hébreu (mélange) : Whisper (français) les écrit en latin.
MIX = """[Couplet]
Ce soir on se retrouve tous autour de la table
On lève nos verres et on chante לחיים
Les enfants rient fort, la soirée est belle
Et maman nous dit מזל טוב avec un sourire

[Refrain]
Mazal tov, mazal tov, pour toute la famille
On danse ensemble jusqu'au bout de la nuit
"""

OTHER_SONG = """Sur le pont d'Avignon on y danse on y danse
Il était un petit navire qui n'avait jamais navigué
Au clair de la lune mon ami Pierrot prête-moi ta plume pour écrire un mot
Frère Jacques dormez-vous sonnez les matines ding dang dong
Une souris verte qui courait dans l'herbe je l'attrape par la queue
"""


def sing(lyrics, seed=0, intro=8.0, word=(0.3, 0.55), line_gap=(0.3, 1.0), section_gap=(4.0, 8.0)):
    """Chanson simulée : mots des vers (découpés sur les espaces) avec leurs vrais horodatages, vrai début et vraie
    fin de chaque vers, durée."""
    rnd = random.Random(seed)
    t, n, prev_tag = intro, -1, False
    words, truth = [], {}
    for raw in lyrics.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if ls.TAG_LINE.match(line):
            prev_tag = True
            continue
        n += 1
        t += rnd.uniform(*section_gap) if prev_tag and n else rnd.uniform(*line_gap)
        prev_tag = False
        start = t
        toks = line.replace("-", " ").split()
        for k, tok in enumerate(toks):
            d = rnd.uniform(*word) * (2.5 if k == len(toks) - 1 else 1)  # dernière syllabe tenue
            words.append({"text": " " + tok, "timestamp": (round(t, 2), round(t + d, 2)), "n": n})
            t += d + rnd.uniform(0.0, 0.08)
        truth[n] = (start, t)
    return words, truth, t + 10


def perform(sections, seed=0, intro=8.0, word=(0.3, 0.55), line_gap=(0.3, 1.0), section_gap=(4.0, 8.0)):
    """Chanson simulée chantée selon un plan de sections (listes de vers), qui peut s'écarter des paroles (refrain
    chanté une fois de plus...). Renvoie les mots, les occurrences chantées [(texte, début, fin)] et la durée."""
    rnd = random.Random(seed)
    t, k, words, occ = intro, 0, [], []
    for si, sec in enumerate(sections):
        for li, line in enumerate(sec):
            t += rnd.uniform(*section_gap) if (li == 0 and si) else rnd.uniform(*line_gap)
            start = t
            toks = line.replace("-", " ").split()
            for j, tok in enumerate(toks):
                d = rnd.uniform(*word) * (2.5 if j == len(toks) - 1 else 1)
                words.append({"text": " " + tok, "timestamp": (round(t, 2), round(t + d, 2)), "n": k})
                t += d + rnd.uniform(0.0, 0.08)
            occ.append((line, start, t))
            k += 1
    return words, occ, t + 10


def sections_of(lyrics):
    secs = []
    for line in lyrics.split("\n"):
        if ls.TAG_LINE.match(line):
            secs.append([])
        elif line.strip():
            if not secs:
                secs.append([])
            secs[-1].append(line.strip())
    return secs


def whisperize(words, seed=0, drop=0.0, subst=0.0, jitter=0.08, skip_lines=(), extra=(), loop_at=None,
               replace=None, contiguous=False, first_word_pull=False):
    """Transcription imparfaite : mots perdus, mots faux, vers entiers ratés, ajouts, boucle de répétition,
    mots collés comme le DTW de Whisper. Renvoie [(mot, début, fin)] comme transcribe_words."""
    rnd = random.Random(seed + 1)
    out = []
    fakes = ["mais", "toujours", "encore", "comme", "plus", "rien", "temps", "jamais"]
    for w in words:
        if w["n"] in skip_lines or rnd.random() < drop:
            continue
        text = w["text"]
        for a, b in (replace or {}).items():
            text = text.replace(a, b)
        if rnd.random() < subst:
            core = text.strip(" ,.!?")
            if len(core) > 4 and rnd.random() < 0.6:  # faute proche (une lettre)
                i = rnd.randrange(1, len(core) - 1)
                text = " " + core[:i] + rnd.choice("aeiouéè") + core[i + 1:]
            else:
                text = " " + rnd.choice(fakes)
        s, e = w["timestamp"]
        j = rnd.uniform(-jitter, jitter)
        out.append([text, round(s + j, 2), round(e + j, 2)])
    if first_word_pull:  # premier mot après une pause : Whisper le fait commencer juste après le mot d'avant
        for k in range(1, len(out)):
            if out[k][1] - out[k - 1][2] > 3:
                out[k][1] = round(out[k - 1][2] + 0.2, 2)
    if loop_at is not None:  # boucle de répétition de Whisper
        seg = out[loop_at:loop_at + 4]
        t = seg[-1][2]
        rep = []
        for _ in range(6):
            for w in seg:
                rep.append([w[0], t, t + 0.3])
                t += 0.3
        out = out[:loop_at + 4] + rep + out[loop_at + 4:]
    if contiguous:  # pas de trou entre les mots : la pause va à l'un des deux voisins
        for k in range(len(out) - 1):
            if out[k + 1][1] > out[k][2]:
                if out[k + 1][1] - out[k][2] > 0.5 and rnd.random() < 0.5:
                    out[k + 1][1] = out[k][2]
                else:
                    out[k][2] = out[k + 1][1]
    for at, text in extra:
        out.append([text, at, at + 0.4])
    out.sort(key=lambda c: c[1])
    return [tuple(w) for w in out]


def worker_accepts(timing, lyrics, duration=None):
    """Mêmes règles que sanitizeTiming (worker/src/engine.js) : rien ne doit y être rejeté."""
    if timing is None:
        return True
    assert set(timing) == {"v", "lines", "confidence"}, timing.keys()
    assert timing["v"] == 1 and timing["lines"]
    assert 0.6 <= timing["confidence"] <= 1 and round(timing["confidence"], 2) == timing["confidence"]
    count = len(ls.verses(lyrics))
    last_n, last_t = -1, float("-inf")
    for x in timing["lines"]:
        assert set(x) == {"n", "t", "e"}, x
        assert isinstance(x["n"], int) and 0 <= x["n"] < count, x
        assert 0 <= x["t"] < x["e"], x
        assert x["n"] > last_n and x["t"] >= last_t, x
        assert round(x["t"], 2) == x["t"] and round(x["e"], 2) == x["e"], x
        if duration:
            assert x["t"] < duration + 1, x
        last_n, last_t = x["n"], x["t"]
    return True


class TestVerses(unittest.TestCase):
    def test_contract(self):
        lyr = "[Intro]\n\nBonjour\r\n  [Refrain 2]  \n   \nLa vie [belle]\r(x2)\n[]\n"
        self.assertEqual(ls.verses(lyr), [(0, "Bonjour"), (1, "La vie [belle]"), (2, "(x2)"), (3, "[]")])
        self.assertEqual(ls.sung_lines(lyr), ["Bonjour", "La vie [belle]", "(x2)", "[]"])
        self.assertEqual(ls.verses(""), [])
        self.assertEqual(ls.verses(None), [])

    def test_javascript_whitespace(self):
        # Lignes « vides » pour le JavaScript (trim) : espaces insécables, U+2028, U+FEFF... ; \x0b et \x1c ne
        # coupent pas la ligne (contrairement à splitlines()).
        for sp in (" ", " ", " ", " ", " ", " ", " ", " ", "　",
                   "﻿", "\t", "\x0b", "\x0c"):
            self.assertEqual(ls.verses(f"A\n{sp}\n{sp}[Refrain]{sp}\nB"), [(0, "A"), (1, "B")], repr(sp))
        self.assertEqual(ls.verses("A\x1cB\nC\x0bD"), [(0, "A\x1cB"), (1, "C\x0bD")])
        self.assertEqual(ls.verses("A​B\n​"), [(0, "A​B"), (1, "​")])  # U+200B n'est pas un espace

    def test_same_as_worker(self):
        """Parité avec lyricVerses du Worker (Node), si Node est installé."""
        node = shutil.which("node")
        engine = os.path.join(os.path.dirname(__file__), "..", "..", "worker", "src", "engine.js")
        if not node or not os.path.exists(engine):
            self.skipTest("Node ou le Worker absent")
        cases = [FR, HANOUKA, HE, MIX, "[Intro]\n\nBonjour\r\n  [Refrain 2]  \n   \nLa vie [belle]\r(x2)\n[]\n",
                 "A\n \n \n﻿[Pont]﻿\nB\x1cC\nD\x0bE\n​\n[ ]\n[a]b\n  [x]\t"]
        script = ("import {lyricVerses} from " + json.dumps(os.path.abspath(engine)) + ";"
                  "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{"
                  "console.log(JSON.stringify(JSON.parse(s).map(l=>lyricVerses(l).map(v=>v.trim()))))});")
        try:
            r = subprocess.run([node, "--input-type=module", "-e", script], input=json.dumps(cases), text=True,
                               capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.skipTest(f"Node inutilisable : {e}")
        if r.returncode:
            self.skipTest("import du Worker impossible : " + r.stderr[:200])
        self.assertEqual(json.loads(r.stdout), [ls.sung_lines(c) for c in cases])

    def test_sections(self):
        self.assertEqual(ls.section_of("A\n[Refrain]\nB\nC\n\n[Pont]\nD"), {0: 0, 1: 1, 2: 1, 3: 2})


class TestAlign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words, cls.truth, cls.dur = sing(FR, seed=1)

    def check(self, lyrics, truth, timing, max_err, min_dated, dur=None):
        self.assertIsNotNone(timing)
        worker_accepts(timing, lyrics, dur)
        errs = {x["n"]: abs(x["t"] - truth[x["n"]][0]) for x in timing["lines"]}
        self.assertGreaterEqual(len(errs), min_dated)
        self.assertLessEqual(max(errs.values()), max_err, errs)
        return errs

    def align(self, lyrics=FR, words=None, dur=None, **kw):
        return ls.align_lyrics(lyrics, words, duration=dur or self.dur, **kw)

    def test_perfect(self):
        timing, det = self.align(words=whisperize(self.words, seed=3))
        self.assertGreaterEqual(timing["confidence"], 0.95)
        self.check(FR, self.truth, timing, 0.2, 22, self.dur)  # 23 vers dont « (x2) », jamais chanté
        self.assertNotIn(22, [x["n"] for x in timing["lines"]])
        self.assertEqual(det["singable"], 22)
        self.assertEqual(ls.align(FR, whisperize(self.words, seed=3), self.dur), timing)

    def test_missing_and_wrong_words(self):
        timing, _ = self.align(words=whisperize(self.words, seed=3, drop=0.30, subst=0.15))
        self.check(FR, self.truth, timing, 0.6, 18, self.dur)

    def test_repeated_refrain_missed(self):
        # Un refrain entier raté : les autres refrains (mêmes paroles) ne doivent pas être pris pour lui.
        for k, missed in enumerate(REFRAINS):
            timing, _ = self.align(words=whisperize(self.words, seed=3, drop=0.1, skip_lines=missed))
            errs = self.check(FR, self.truth, timing, 1.0, 16, self.dur)
            for other in REFRAINS:
                if other is not missed:
                    for n in other:
                        self.assertLess(errs.get(n, 0), 0.4, (k, n))

    def test_whisper_artefacts(self):
        cases = {
            "hallucinations": dict(extra=[(1.0, " Sous-titres réalisés par la communauté d'Amara.org"),
                                          (self.dur - 3, " Merci d'avoir regardé cette vidéo !")]),
            "boucle": dict(loop_at=20),
            "premier mot tiré": dict(first_word_pull=True),
            "mots collés": dict(contiguous=True),
        }
        for name, kw in cases.items():
            with self.subTest(name):
                timing, _ = self.align(words=whisperize(self.words, seed=3, drop=0.1, **kw))
                self.check(FR, self.truth, timing, 0.8, 20, self.dur)

    def test_hanouka_display_and_sung(self):
        words, truth, dur = sing(HANOUKA, seed=2)
        heard = {"'Hanouka": "Anouka", "'Hag": "Ag", "saméa'h": "saméa", "hanoukia": "anoukia", "Lé'haïm": "Les aïmes",
                 "Nès": "Nesse", "haya": "aïa", "sévivon": "sevivon"}
        timing, _ = ls.align_lyrics(HANOUKA, whisperize(words, seed=4, drop=0.15, replace=heard), duration=dur)
        self.check(HANOUKA, truth, timing, 0.5, 8, dur)
        # ACE-Step a chanté la graphie de la couche de prononciation : Whisper l'écrit comme il l'entend.
        sung = to_singing(HANOUKA, "fr", "he")
        self.assertNotEqual(sung, HANOUKA)
        heard_r = {"'Hanouka": "Ranouka", "'Hag": "Rag", "saméa'h": "saméar", "hanoukia": "ranoukia",
                   "Lé'haïm": "Léraïm"}
        hw = whisperize(words, seed=4, drop=0.15, replace=heard_r)
        with_sung, _ = ls.align_lyrics(HANOUKA, hw, duration=dur, sung=sung)
        self.check(HANOUKA, truth, with_sung, 0.35, 8, dur)
        without, _ = ls.align_lyrics(HANOUKA, hw, duration=dur, min_conf=0)
        self.assertGreaterEqual(with_sung["confidence"], without["confidence"])

    def test_hebrew(self):
        words, truth, dur = sing(HE, seed=5)
        plene = {"אִמָּא": "אימא", "שֶׁלִּי": "שלי", "בֹּקֶר": "בוקר", "לְטוֹבָה": "לטובה", "תּוֹדָה": "תודה", "הַכֹּל": "הכול"}
        hw = []
        for w, s, e in whisperize(words, seed=6, drop=0.2, subst=0.1, replace=plene):
            hw.append(("".join(x for x in w if not ("֑" <= x <= "ׇ" and x != "־")), s, e))  # sans niqqud
        timing, _ = ls.align_lyrics(HE, hw, duration=dur, language="he")
        self.check(HE, truth, timing, 0.5, 7, dur)

    def test_mix_hebrew_script_heard_in_latin(self):
        words, truth, dur = sing(MIX, seed=11)
        heard = {"לחיים": "Lehaim", "מזל": "Mazel", "טוב": "tov"}
        timing, _ = ls.align_lyrics(MIX, whisperize(words, seed=12, drop=0.1, replace=heard), duration=dur)
        errs = self.check(MIX, truth, timing, 0.5, 5, dur)
        self.assertIn(1, errs)  # le vers « ... on chante לחיים »
        self.assertIn(3, errs)

    def test_extra_refrain_sung(self):
        """Le chanteur ajoute un refrain que les paroles n'ont pas : aucun vers daté sur le mauvais passage (un mot
        court identique chanté ailleurs, « les », ne fixe pas le début d'un vers). Erreur de 1,5 s au plus."""
        he3 = HE + "\n[בית 2]\nהַיְּלָדִים גְּדֵלִים וְהַזְּמַן עוֹבֵר\nאֲבָל אַתְּ תָּמִיד כָּאן אִתָּנוּ\n" \
            "בַּחַגִּים וּבַשַּׁבָּתוֹת שֶׁלָּנוּ\nאַתְּ הַלֵּב שֶׁל הַמִּשְׁפָּחָה\n\n[פזמון]\n" + HE.split("[פזמון]\n")[1]
        c1, r, c2, _, p, _ = sections_of(FR)
        v1, hr, v2, _ = sections_of(he3)
        plans = [("fr", FR, [c1, r, r, c2, r, p, r]), ("fr", FR, [r, c1, r, c2, r, p, r]),
                 ("he", he3, [v1, hr, hr, v2, hr]), ("he", he3, [v1, hr, v2, hr, hr, hr])]
        for lang, lyrics, plan in plans:
            for seed in range(4):
                with self.subTest(lang=lang, plan=len(plan), seed=seed):
                    words, occ, dur = perform(plan, seed=seed)
                    timing, det = ls.align_lyrics(lyrics, whisperize(words, seed=seed, drop=0.15, subst=0.1),
                                                  duration=dur, language=lang)
                    if timing is None:
                        continue  # paroles fixes : jamais de décalage
                    worker_accepts(timing, lyrics, dur)
                    vs = dict(ls.verses(lyrics))
                    for x in timing["lines"]:
                        starts = [a for text, a, _ in occ if text == vs[x["n"]]]
                        self.assertLessEqual(min(abs(x["t"] - a) for a in starts), 1.5, (x, vs[x["n"]]))

    def test_low_confidence_is_none(self):
        cases = {
            "presque inaudible": whisperize(self.words, seed=8, drop=0.8, subst=0.3),
            "moitié perdue, quart faux": whisperize(self.words, seed=3, drop=0.5, subst=0.25),
            "autre chanson": whisperize(sing(OTHER_SONG * 3, seed=7)[0], seed=7),
            "horodatages effondrés": [(w, self.dur - 1, self.dur - 1) for w, _, _ in whisperize(self.words, seed=3)],
            "trois mots": whisperize(self.words, seed=3)[:3],
            "rien": [],
        }
        for name, hw in cases.items():
            with self.subTest(name):
                timing, det = self.align(words=hw)
                self.assertIsNone(timing, det)
        self.assertIsNone(ls.align("", whisperize(self.words, seed=3), self.dur))
        self.assertIsNone(ls.align("[Refrain]\n(x2)\n", whisperize(self.words, seed=3), self.dur))

    def test_thresholds(self):
        hw = whisperize(self.words, seed=3, drop=0.30, subst=0.15)
        timing, det = self.align(words=hw)
        self.assertIsNone(self.align(words=hw, min_conf=det["confidence"] + 0.01)[0])
        self.assertIsNone(self.align(words=hw, min_cover=det["cover"] + 0.01)[0])
        self.assertGreaterEqual(det["cover"], 0.6)
        self.assertEqual(timing["confidence"], round(det["confidence"], 2))

    def test_word_formats(self):
        hw = whisperize(self.words, seed=3)
        as_dicts = [{"text": w, "s": s, "e": e} for w, s, e in hw]
        as_chunks = [{"text": w, "timestamp": (s, e)} for w, s, e in hw]
        ref = ls.align(FR, hw, self.dur)
        self.assertEqual(ls.align(FR, as_dicts, self.dur), ref)
        self.assertEqual(ls.align(FR, as_chunks, self.dur), ref)

    def test_word_sim(self):
        self.assertEqual(ls.word_sim("anniversaire", "anniversaire"), 1.0)
        self.assertGreater(ls.word_sim("anniversaire", "aniversaire"), 0.8)
        self.assertLess(ls.word_sim("anniversaire", "toujours"), 0.6)
        self.assertGreaterEqual(ls.word_sim("תודה", "תודא", hebrew=True), 0.6)


class TestWindows(unittest.TestCase):
    def test_merge_windows_no_duplicates(self):
        words, _, dur = sing(FR, seed=1)
        wins, off = [], 0.0
        while True:
            length = min(30.0, dur - off)
            chunks = [{"text": w["text"], "timestamp": (round(w["timestamp"][0] - off, 2),
                                                        round(w["timestamp"][1] - off, 2))}
                      for w in words if w["timestamp"][0] >= off - 0.01 and w["timestamp"][1] <= off + length + 0.01]
            wins.append((off, length, chunks))
            if off + length >= dur:
                break
            off += 25.0
        self.assertGreater(len(wins), 3)
        merged = ls.merge_windows(wins, overlap=5.0)
        self.assertEqual([w.strip() for w, _, _ in merged], [w["text"].strip() for w in words])
        for (w, s, e), ref in zip(merged, words):
            self.assertAlmostEqual(s, ref["timestamp"][0], places=1)

    def test_transcribe_words_uses_transcriber(self):
        class FakeTranscriber:
            def __init__(self):
                self.calls = []

            def load(self, path):
                return [0.0] * (16000 * 40)

            def words(self, x, language=None, win=30.0, hop=25.0, batch_size=1):
                self.calls.append((language, win, hop, batch_size))
                return [(0.0, 30.0, [{"text": " Bonjour", "timestamp": (1.0, 1.5)},
                                     {"text": " maman", "timestamp": (27.0, 27.5)}]),
                        (25.0, 15.0, [{"text": " maman", "timestamp": (2.0, 2.5)},
                                      {"text": " chérie", "timestamp": (5.0, 5.6)}])]

        tr = FakeTranscriber()
        out = ls.transcribe_words(tr, "chanson.wav", "fr", batch_size=2)
        self.assertEqual([w.strip() for w, _, _ in out], ["Bonjour", "maman", "chérie"])
        self.assertEqual(out[-1][1:], (30.0, 30.6))
        self.assertEqual(tr.calls, [("fr", 30.0, 25.0, 2)])


class TestLocateWords(unittest.TestCase):
    def test_display_and_sung_spellings(self):
        words, truth, dur = sing(HANOUKA, seed=2)
        sung = to_singing(HANOUKA, "fr", "he")
        heard = {"'Hanouka": "Ranouka", "'Hag": "Rag", "saméa'h": "saméar"}
        hw = whisperize(words, seed=4, replace=heard)
        loc = ls.locate_words(ls.sung_lines(HANOUKA), ls.sung_lines(sung), hw, dur, "fr")
        self.assertEqual(sorted(loc), list(range(8)))
        self.assertEqual([w for w, _, _ in loc[1]], ls.sung_lines(HANOUKA)[1].split())
        w, s, e = loc[1][0]  # « 'Hanouka » chanté « Ranouka »
        self.assertEqual(w, "'Hanouka")
        self.assertIsNotNone(s)
        self.assertLess(abs(s - truth[1][0]), 0.2)
        self.assertTrue(all(s is not None for _, s, _ in loc[4]))  # « 'Hag 'Hanouka saméa'h, la lumière est là »


class TestImport(unittest.TestCase):
    """Chanson importée (paroles inconnues) : vers reconstruits à partir de la transcription."""

    def transcript(self, seed=9, punct=0.7):
        rnd = random.Random(seed)
        words, truth, dur = sing(FR, seed=seed)
        ends = {}
        for w in words:
            ends[w["n"]] = w["timestamp"][0]
        end_starts = set(ends.values())
        out, cap, true_ends = [], False, set()
        for k, (w, s, e) in enumerate(whisperize(words, seed=seed, drop=0.05, contiguous=True)):
            txt = w.strip().rstrip(",")
            if cap:
                txt = txt[:1].upper() + txt[1:]
            cap = False
            if min(abs(x - s) for x in end_starts) < 0.09:
                true_ends.add(k)
                if rnd.random() < punct:
                    cap = rnd.random() < 0.4
                    txt += "." if cap else ","
            out.append({"text": " " + txt, "timestamp": (s, e)})
        out.insert(0, {"text": " [Musique]", "timestamp": (0.5, 3.0)})
        return ls.merge_windows([(0.0, dur + 1, out)]), {k + 1 for k in true_ends}, truth, dur

    def test_lines_and_timing(self):
        for punct in (0.9, 0.4, 0.0):
            with self.subTest(punct=punct):
                raw, true_ends, truth, dur = self.transcript(punct=punct)
                text, timing = ls.lines_from_transcript(raw, duration=dur)
                self.assertNotIn("Musique", text)
                vs = ls.verses(text)
                self.assertIsNotNone(timing)
                worker_accepts(timing, text, dur)
                self.assertEqual([x["n"] for x in timing["lines"]], list(range(len(vs))))
                self.assertIn("\n\n", text)  # strophes séparées par les longues pauses
                self.assertTrue(abs(len(vs) - len(truth)) <= 3, (len(vs), len(truth)))
                # coupures de vers placées sur de vraies fins de vers (mots comptés dans la transcription)
                pos, k = set(), 0
                for _, line in vs:
                    k += len(line.split())
                    pos.add(k)
                self.assertGreaterEqual(len(pos & true_ends) / len(pos), 0.85)

    def test_zero_length_word_alone(self):
        """Un mot de durée nulle seul sur son vers (« Oh! ») : t < e quand même, sinon le Worker et le site
        refuseraient tout l'horodatage de la chanson importée."""
        raw = [(" Le soleil se lève sur la mer", 2.0, 4.6), (" Et les enfants courent sur la plage.", 5.0, 8.2),
               (" Oh!", 12.2, 12.2),
               (" Le vent souffle doucement ce soir", 16.2, 19.0), (" Et la nuit tombe sur nos maisons.", 19.3, 22.4)]
        raw = [(w, s + k * (e - s) / len(t.split()), s + (k + 1) * (e - s) / len(t.split()))
               for t, s, e in raw for k, w in enumerate(t.split())]
        text, timing = ls.lines_from_transcript(raw, duration=30)
        self.assertIsNotNone(timing)
        worker_accepts(timing, text, 30)
        self.assertTrue(any(x["e"] - x["t"] <= 0.02 for x in timing["lines"]), timing)
        node = shutil.which("node")
        engine = os.path.join(os.path.dirname(__file__), "..", "..", "worker", "src", "engine.js")
        if not node or not os.path.exists(engine):
            return
        script = ("import {sanitizeTiming} from " + json.dumps(os.path.abspath(engine)) + ";"
                  "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const [t,l]=JSON.parse(s);"
                  "console.log(JSON.stringify(sanitizeTiming(t,l,30)))});")
        r = subprocess.run([node, "--input-type=module", "-e", script], input=json.dumps([timing, text]), text=True,
                           capture_output=True, timeout=60)
        if r.returncode:
            self.skipTest("import du Worker impossible : " + r.stderr[:200])
        self.assertEqual(json.loads(r.stdout), timing)

    def test_low_confidence_and_limits(self):
        raw, _, _, dur = self.transcript()
        text, timing = ls.lines_from_transcript(raw, duration=dur, confidence=0.3)
        self.assertTrue(text)
        self.assertIsNone(timing)
        self.assertEqual(ls.lines_from_transcript([], duration=10), ("", None))
        long_raw = [(f" mot{k % 50}", k * 0.4, k * 0.4 + 0.3) for k in range(3000)]
        text, timing = ls.lines_from_transcript(long_raw, duration=1300)
        self.assertLessEqual(len(text), ls.MAX_CHARS)
        if timing:
            self.assertLess(timing["lines"][-1]["n"], len(ls.verses(text)))


class TestSongWiring(unittest.TestCase):
    """song.sync_lyrics ne fait jamais échouer la chanson."""

    def test_errors_give_none(self):
        try:
            from pipeline import song
        except ImportError as e:  # numpy absent
            self.skipTest(str(e))

        class Broken:
            def load(self, path):
                raise RuntimeError("audio illisible")

        timing, det = song.sync_lyrics(Broken(), "x.wav", FR, "fr")
        self.assertIsNone(timing)
        self.assertIn("RuntimeError", det["error"])
        self.assertIn("seconds", det)

    def test_sync_with_fake_whisper(self):
        try:
            from pipeline import song
        except ImportError as e:
            self.skipTest(str(e))
        words, truth, dur = sing(HANOUKA, seed=2)
        heard = {"'Hanouka": "Ranouka", "'Hag": "Rag", "saméa'h": "saméar", "Lé'haïm": "Léraïm"}
        hw = whisperize(words, seed=4, drop=0.1, replace=heard)

        class Fake:
            def load(self, path):
                return [0.0] * int(dur * 16000)

            def words(self, x, language=None, win=30.0, hop=25.0, batch_size=1):
                return [(0.0, dur, [{"text": w, "timestamp": (s, e)} for w, s, e in hw])]

        timing, det = song.sync_lyrics(Fake(), "x.wav", HANOUKA, "fr", sung=to_singing(HANOUKA, "fr", "he"))
        self.assertIsNotNone(timing, det)
        worker_accepts(timing, HANOUKA, dur)
        self.assertGreaterEqual(len(timing["lines"]), 7)


if __name__ == "__main__":
    unittest.main()
