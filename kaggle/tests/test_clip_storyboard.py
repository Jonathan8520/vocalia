"""Storyboard du clip (pipeline/storyboard.py) sans GPU : faux LLM qui renvoie du JSON valide, du JSON cassé ou
fautif (réparé), puis rien du tout (secours) ; 16:9 et 9:16, chaque style visuel, chanson importée sans paroles,
chanson en hébreu avec traduction. Exemples fictifs uniquement.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_storyboard.py\""""
import json
import os
import random
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import storyboard as sb  # noqa: E402

FPS = 32

# ---------------------------------------------------------------- chanson et découpe simulées (format de cuts.py)

STANDARD = [("intro", 0, 8), ("verse", 8, 35), ("chorus", 35, 53), ("verse", 53, 80), ("chorus", 80, 98),
            ("bridge", 98, 116), ("chorus", 116, 134), ("outro", 134, 144)]


def make_cuts(sections=STANDARD, seg_s=4.5, climax=True, n_lines=None):
    """Segments et plans uniques au format 3.4 : refrains 2 et suivants repris du refrain 1 (miroir, recadrage),
    un plan neuf « climax » dans le dernier refrain."""
    segs, shots, occ, first_chorus = [], [], {}, []
    k = n = 0
    line = 0
    last_chorus = max(i for i, s in enumerate(sections) if s[0] == "chorus") if any(
        s[0] == "chorus" for s in sections) else -1
    for si, (label, a, b) in enumerate(sections):
        occ[label] = occ.get(label, 0) + 1
        f0, f1 = round(a * FPS), round(b * FPS)
        cnt = max(1, round((b - a) / seg_s))
        cuts = [f0 + round((f1 - f0) * q / cnt) for q in range(cnt + 1)]
        for q in range(cnt):
            lines = []
            if label in ("verse", "chorus", "bridge") and (n_lines is None or line < n_lines):
                lines = [line]
                line += 1
            seg = {"k": k, "f0": cuts[q], "f1": cuts[q + 1], "xin": 0, "xout": 0, "section": si, "label": label,
                   "occurrence": occ[label], "lines": lines}
            if label == "chorus" and occ[label] > 1:
                if climax and si == last_chorus and q == cnt - 1:
                    shots.append({"n": n, "segments": [k], "frames_src": 81, "reusable": False, "climax": True})
                    seg.update(shot=n, var="original", window="debut")
                    n += 1
                else:
                    src = first_chorus[q % len(first_chorus)]
                    seg.update(shot=src, var="miroir" if occ[label] == 2 else "recadrage", window="fin")
                    shots[src]["segments"].append(k)
            else:
                shots.append({"n": n, "segments": [k], "frames_src": 81 if label == "chorus" else 73,
                              "reusable": label == "chorus"})
                seg.update(shot=n, var="original", window="debut")
                if label == "chorus":
                    first_chorus.append(n)
                n += 1
            segs.append(seg)
            k += 1
    dur = sections[-1][2]
    tl = {"v": 1, "duration_s": float(dur), "bpm": 96.0, "beats_per_bar": 4,
          "src": {"lines": "whisper", "beats": "beat_this"},
          "sections": [{"label": l, "s": float(a), "e": float(b), "conf": 0.9} for l, a, b in sections],
          "lines": []}
    return tl, segs, shots


FR_LYRICS = "\n".join(
    ["[Verse 1]"] + [f"Dans le jardin de Jeanne on rit au soleil {i}" for i in range(6)] + [""] +
    ["[Chorus]"] + ["Joyeux anniversaire, ma Mamie chérie", "Les bougies dansent pour toi ce soir",
                    "Gam zou lé-tova, c'est la vie", "Tu es la lumière de notre histoire"] + [""] +
    ["[Verse 2]"] + [f"Léa te tient la main sur la plage {i}" for i in range(6)] + [""] +
    ["[Bridge]"] + ["Le vent se lève sur la mer", "Et nous chantons tous ensemble", "Le temps s'arrête un instant",
                    "Ton sourire nous rassemble"])

HE_LYRICS = "\n".join(["[Verse 1]", "שמש עולה על הים", "אמא שלי צוחקת", "[Chorus]", "יום הולדת שמח לך",
                       "כל הלב שלי איתך"])
HE_TRANSLATION = "\n".join(["[Verse 1]", "Le soleil se lève sur la mer", "Ma maman rit", "[Chorus]",
                            "Joyeux anniversaire à toi", "Tout mon cœur est avec toi"])


def params(**kw):
    p = {"type": "clip", "id": "test01", "songId": "s1", "title": "Soixante-dix bougies",
         "songDescription": "Pour les 70 ans de Mamie Jeanne, qui adore son jardin et la mer en Bretagne.",
         "lyrics": FR_LYRICS, "caption": "French variété, warm pop arrangement, piano", "description": "",
         "visualStyle": "aquarelle", "format": "16:9", "duration": "standard", "songDurationS": 144.0,
         "audio": {"kind": "kernel", "kernel": "vocalia-c-s1", "version": 1, "file": "chanson.mp3"},
         "language": "fr", "mix": "he", "style": "variete", "voice": "femme", "seed": 8000}
    p.update(kw)
    return p


# ---------------------------------------------------------------- faux LLM

GOOD_BIBLE = {
    "logline": "A grandmother and her granddaughter spend one summer day together, from the garden to the seaside.",
    "mood": "tender, joyful, nostalgic",
    "light": "soft late-afternoon sunlight from the left, long gentle shadows",
    "palette": ["mustard yellow", "sea blue", "rose pink"],
    "characters": [
        {"id": "C1", "role": "the grandmother",
         "look": "a woman in her seventies, slim, short silver bob, round glasses, mustard cardigan over a white "
                 "blouse, navy skirt, brown loafers"},
        {"id": "C2", "role": "the little girl",
         "look": "a girl of about six, curly brown hair, red and white striped T-shirt, blue shorts, yellow rubber "
                 "boots, a small straw hat"}],
    "places": [
        {"id": "P1", "look": "a cottage garden with climbing roses, a white wooden bench and an old apple tree, "
                             "late afternoon"},
        {"id": "P2", "look": "a wide sandy beach with granite rocks, a red and white lighthouse far away, calm sea "
                             "at sunset"}],
    "motif": "a red kite",
    "must_show": [{"what": "grandmother and granddaughter in a flower garden", "ids": ["C1", "C2", "P1"]},
                  {"what": "a beach at sunset", "ids": ["P2"]}],
    "arc": {"intro": "the garden wakes up", "verse": "small shared moments", "chorus": "joy and hugs",
            "bridge": "a walk to the sea", "outro": "sunset on the beach"},
    "names": ["Jeanne", "Léa", "Lea"],
}

ACTIONS = [("{C1} waters the roses near the white bench while {C2} watches her", "{C1} tilts the watering can and "
            "smiles at {C2}"),
           ("{C2} hands a small daisy to {C1} beside the apple tree", "{C1} takes the flower and laughs softly"),
           ("{C1} and {C2} sit together on the white bench in the warm light", "{C2} leans her head on the "
            "shoulder of {C1}"),
           ("{C1} holds the string of a red kite with {C2} on the sand", "The kite sways gently in the wind above "
            "them"),
           ("{C2} picks up a smooth shell near the rocks while {C1} looks on", "{C2} turns the shell in her hands "
            "and smiles")]


def section_answer(user, bible=GOOD_BIBLE):
    """Plans valides pour les numéros demandés dans le message (« SHOTS TO WRITE »)."""
    ns = [int(m) for m in re.findall(r"^(\d+) \| ", user, re.M)]
    ids = re.search(r"^IDS: characters (.*?); places (.*)$", user, re.M)  # identifiants de la bible retenue
    cids = re.findall(r"C\d", ids.group(1)) if ids else [c["id"] for c in bible["characters"]]
    pids = re.findall(r"P\d", ids.group(2)) if ids else [p["id"] for p in bible["places"]]
    shots = []
    for i, n in enumerate(ns):
        img, mot = ACTIONS[n % len(ACTIONS)]
        place = pids[0] if n < 6 else pids[(n // 3) % len(pids)]
        if not cids:
            img, mot = "A wide view of the quiet place with the flowers in the soft light", \
                       "The leaves sway gently in the breeze"
        shots.append({"n": n, "chars": cids[:2], "place": place,
                      "size": ["wide", "medium", "close", "medium"][i % 4], "camera": "push_in", "role": "story",
                      "image": img, "motion": mot})
    return {"shots": shots}


class FakeLLM:
    """Faux Ministral. mode : « valid », « broken » (JSON cassé ou fautif au premier essai, valide à la réparation),
    « empty » (rien du tout), « raise » (exception), « names » (prénoms au premier essai)."""

    def __init__(self, mode="valid", bible=None, flag=None, items=None):
        self.mode, self.bible = mode, bible or GOOD_BIBLE
        self.flag, self.items = flag or (lambda lines: []), items
        self.calls = []

    @staticmethod
    def kind(system, user):
        if system.startswith("You are the art director"):
            return "bible"
        if system.startswith("You are the director"):
            return "section"
        if system.startswith("List the concrete"):
            return "items"
        if system.startswith("Task: decide"):
            return "realness"
        return "?"

    def generate(self, system, user, temperature=0.5, max_new_tokens=900):
        kind = self.kind(system, user)
        repair = "YOUR PREVIOUS ANSWER" in user
        self.calls.append((kind, repair, temperature, max_new_tokens, user))
        if self.mode == "raise":
            raise RuntimeError("CUDA out of memory (simulé)")
        if self.mode == "empty":
            return ""
        if kind == "items":
            return json.dumps({"items": self.items if self.items is not None else ["a grandmother", "a garden",
                                                                                    "the sea"]})
        if kind == "realness":
            lines = re.findall(r"^\d+\. (.*)$", user, re.M)
            return json.dumps({"flagged": self.flag(lines)})
        if kind == "bible":
            text = json.dumps(self.bible, ensure_ascii=False)
            if self.mode == "broken" and not repair:
                return "Voici la bible :\n```json\n" + text[:-1] + ",\n```"  # bloc de code, virgule, accolade
            if self.mode == "names" and not repair:
                b = json.loads(text)
                b["characters"][0]["look"] = "Jeanne, " + b["characters"][0]["look"]
                return json.dumps(b, ensure_ascii=False)
            return text
        if kind == "section":
            base_user = user.split("\n\nYOUR PREVIOUS ANSWER")[0]
            ans = section_answer(base_user, self.bible)
            if self.mode == "broken" and not repair:
                ans["shots"][0]["image"] = "Mamie arrose les roses dans le jardin avec la petite fille"
                return json.dumps(ans, ensure_ascii=False)[:-3]  # tronqué
            if self.mode == "names" and not repair:
                ans["shots"][0]["image"] = "Jeanne waters the roses near the bench while {C2} watches her"
            return json.dumps(ans, ensure_ascii=False)
        return ""


def build(llm, **kw):
    tl, segs, shots = make_cuts()
    p = params(**kw)
    return sb.build(llm, p, tl, segs, shots, seed=8000), (tl, segs, shots, p)


ALL_TEXT_KEYS = ("image_prompt", "motion_prompt")


def all_prompts(story):
    out = [r["prompt"] for r in story["refs"]]
    for s in story["shots"]:
        out += [s["image_prompt"], s["motion_prompt"], s["backup"]["image_prompt"], s["backup"]["motion_prompt"]]
    return out


class TestStructure(unittest.TestCase):
    def check_story(self, story, segs, shots, fmt):
        self.assertEqual(story["version"], 1)
        self.assertEqual(story["format"], fmt)
        self.assertEqual(story["fps_out"], 32)
        self.assertEqual([s["n"] for s in story["shots"]], [s["n"] for s in shots])
        self.assertEqual(len(story["segments"]), len(segs))
        ref_ids = [r["id"] for r in story["refs"]]
        self.assertEqual(len(ref_ids), len(set(ref_ids)))
        self.assertLessEqual(len(ref_ids), 9)
        for r in story["refs"]:
            for dep in r["refs"]:  # le corps est produit avant le visage
                self.assertLess(ref_ids.index(dep), ref_ids.index(r["id"]))
        st = sb.STYLES[story["visual_style"]]
        for s in story["shots"]:
            self.assertLessEqual(len(s["refs"]), 3)
            for r in s["refs"] + s["backup"]["refs"]:
                self.assertIn(r, ref_ids)
            self.assertTrue(s["image_prompt"].startswith(st["LEAD"]))
            self.assertIn("Style: " + st["TAG"], s["image_prompt"])
            self.assertIn(sb.COMPOSITION[fmt], s["image_prompt"])
            self.assertTrue(s["motion_prompt"].startswith(st["WAN"]))
            self.assertLess(len(s["motion_prompt"].split()), 60)
            self.assertEqual(s["seed"], story["seed"] + s["n"])
            self.assertEqual(s["files"]["key"], f"clip/cles/cle_{s['n']:03d}.png")
            self.assertEqual(s["status"], "todo")
            self.assertIn(s["size"], sb.SIZES)
            self.assertIn(s["camera"], sb.CAMERAS)
            self.assertIn(s["role"], sb.ROLES)
            self.assertNotIn("{C", s["image_prompt"] + s["motion_prompt"])
            self.assertNotIn("None", s["image_prompt"] + s["motion_prompt"])
        for text in all_prompts(story):
            self.assertIsNone(sb.SINGING.search(text), text)
        json.dumps(story, ensure_ascii=False)

    def test_valid_16_9(self):
        llm = FakeLLM("valid")
        story, (tl, segs, shots, p) = build(llm, format="16:9")
        self.check_story(story, segs, shots, "16:9")
        st = story["stats"]
        self.assertEqual(st["fallback_shots"], 0)
        self.assertEqual(st["repairs"], 0)
        self.assertFalse(st["degraded"])
        # 1 appel par section unique : intro, couplet 1, refrain 1, couplet 2, pont, refrain 3 (climax), outro.
        sections = [c for c in llm.calls if c[0] == "section"]
        self.assertEqual(len(sections), 7)
        self.assertEqual(st["sections_written"], 7)
        self.assertEqual([c[0] for c in llm.calls][:2], ["items", "bible"])
        self.assertEqual(llm.calls[-1][0], "realness")
        # températures et plafonds de 3.3
        bible_call = next(c for c in llm.calls if c[0] == "bible")
        self.assertEqual((bible_call[2], bible_call[3]), (0.7, 1200))
        n_first = len(re.findall(r"^\d+ \| ", sections[0][4], re.M))
        self.assertEqual((sections[0][2], sections[0][3]), (0.5, 160 * n_first + 100))
        # refrains repris : jamais redemandés ; le refrain repris montre ce qui a été vu au premier passage
        verse2 = next(c[4] for c in sections if "SECTION: verse, 2nd time" in c[4])
        self.assertIn("SHOWN IN THIS SECTION THE FIRST TIME", verse2)
        climax = next(c[4] for c in sections if "SECTION: chorus, 3rd time" in c[4])
        self.assertIn("| climax", climax)
        self.assertEqual(story["shots"][0]["role"], "establishing")
        self.assertTrue(any(s["role"] == "climax" for s in story["shots"]))
        self.assertEqual(story["video_size"], [832, 480])
        self.assertEqual(story["out_size"], [1280, 720])

    def test_valid_9_16(self):
        story, (tl, segs, shots, p) = build(FakeLLM("valid"), format="9:16", visualStyle="3d")
        self.check_story(story, segs, shots, "9:16")
        self.assertEqual(story["key_size"], [720, 1248])
        place = next(r for r in story["refs"] if r["kind"] == "place")
        self.assertEqual((place["w"], place["h"]), (720, 1248))
        self.assertIn("Vertical composition", place["prompt"])

    def test_each_visual_style(self):
        tl, segs, shots = make_cuts([("intro", 0, 9), ("verse", 9, 27), ("chorus", 27, 45), ("chorus", 45, 54)])
        for style in ("realiste", "dessin-anime", "aquarelle", "3d", "retro", "conte", "pastel", "cinema"):
            for fmt in ("16:9", "9:16"):
                story = sb.build(FakeLLM("valid"), params(visualStyle=style, format=fmt), tl, segs, shots, seed=50)
                self.check_story(story, segs, shots, fmt)
                self.assertEqual(story["visual_style"], style)
                self.assertEqual(story["key_gray"], style == "cinema")
                self.assertEqual(story["style_post"], {"cinema": "hue=s=0",
                                                       "retro": "curves=preset=vintage,noise=c0s=7:c0f=t"}.get(style, ""))
        # le nom du style et son conseil arrivent dans le message de la bible
        llm = FakeLLM("valid")
        sb.build(llm, params(visualStyle="conte"), tl, segs, shots)
        bible_user = next(c[4] for c in llm.calls if c[0] == "bible")
        self.assertIn("VISUAL STYLE: storybook fairy tale — castles", bible_user)

    def test_unknown_style_and_format_fall_back(self):
        story, _ = build(FakeLLM("valid"), visualStyle="manga", format="4:3")
        self.assertEqual((story["visual_style"], story["format"]), ("realiste", "16:9"))


class TestRepairsAndFallback(unittest.TestCase):
    def test_broken_json_is_repaired(self):
        llm = FakeLLM("broken")
        story, (tl, segs, shots, p) = build(llm)
        st = story["stats"]
        self.assertEqual(st["bible"], "ok")
        self.assertEqual(st["fallback_shots"], 0)
        self.assertGreaterEqual(st["repairs"], 1)  # plan en français au premier essai -> réparation
        self.assertGreaterEqual(st["json_first"], 1)  # bloc de code et virgule en trop lus sans réparation
        self.assertTrue(any(c[1] and c[2] == 0.2 for c in llm.calls if c[0] == "section"))
        repair_user = next(c[4] for c in llm.calls if c[0] == "section" and c[1])
        self.assertIn("Your JSON has these problems:", repair_user)
        self.assertIn("write it in English", repair_user)
        for s in story["shots"]:
            self.assertNotIn("Mamie arrose", s["image_prompt"])

    def test_empty_llm_gives_complete_fallback(self):
        for mode in ("empty", "raise"):
            llm = FakeLLM(mode)
            story, (tl, segs, shots, p) = build(llm)
            st = story["stats"]
            self.assertTrue(st["degraded"])
            self.assertTrue(story["bible"].get("fallback"))
            self.assertEqual(st["fallback_shots"], len(shots))
            self.assertEqual(len(story["shots"]), len(shots))
            for s in story["shots"]:
                self.assertTrue(s["fallback"])
                self.assertEqual((s["chars"], s["size"], s["role"]), ([], "wide", "establishing"))
                self.assertIn(s["camera"], ("static", "pan_left", "pan_right"))
                self.assertNotIn(s["camera"], ("push_in", "pull_out"))  # jamais un zoom sur un paysage vide
                self.assertIn("Wide shot: the place is empty and quiet, with ", s["image_prompt"])
            self.assertTrue(all(r["kind"] == "place" for r in story["refs"]))
            if mode == "raise":
                self.assertGreater(st["llm_errors"], 0)
            # aucune boucle de réparations sur un LLM muet
            self.assertLessEqual(len(llm.calls), 2 * (2 + 7) + 1)

    def test_types_inattendus_du_llm(self):
        """JSON valide mais mal typé (nombre, booléen, null, objet à la place d'une liste ou d'un texte) : jamais
        d'exception, un plan par plan demandé (fuzz de 12 graines)."""
        junk = [3, 7.5, True, False, None, "texte", {"x": 1}, [1, 2], [], {}]

        class TypesLLM(FakeLLM):
            def __init__(self, seed):
                super().__init__("valid")
                self.rng = random.Random(seed)

            def mangle(self, obj):
                if isinstance(obj, dict):
                    return {k: (self.rng.choice(junk) if self.rng.random() < 0.3 else self.mangle(v))
                            for k, v in obj.items()}
                if isinstance(obj, list):
                    return [self.rng.choice(junk) if self.rng.random() < 0.2 else self.mangle(v) for v in obj]
                return obj

            def generate(self, system, user, temperature=0.5, max_new_tokens=900):
                text = super().generate(system, user, temperature, max_new_tokens)
                try:
                    return json.dumps(self.mangle(json.loads(text)), ensure_ascii=False)
                except ValueError:
                    return text

        tl, segs, shots = make_cuts()
        for seed in range(12):
            story = sb.build(TypesLLM(seed), params(), tl, segs, shots, seed=8000)
            self.assertEqual([s["n"] for s in story["shots"]], [s["n"] for s in shots], seed)
        bible = sb._normalize_bible({"names": 3, "palette": 7, "characters": 1, "places": {"id": "P1", "look": "a park"},
                                     "must_show": True}, None)
        self.assertEqual((bible["names"], bible["characters"], bible["must_show"]), ([], [], []))
        self.assertEqual(bible["places"][0]["id"], "P1")
        sh = sb._normalize_shot({"characters": 2, "image": 5, "motion": None}, {"n": 0}, sb.fallback_bible())
        self.assertEqual(sh["chars"], [])

    def test_make_repli_si_l_ecriture_echoue(self):
        tl, segs, shots = make_cuts()
        real = sb.build
        calls = []

        def flaky(llm, *a, **k):
            calls.append(llm)
            if llm is not None:
                raise TypeError("'int' object is not iterable")
            return real(llm, *a, **k)

        with mock.patch.object(sb, "build", flaky):
            story = sb.make(params(), tl, segs, shots, llm=FakeLLM("valid"))
            self.assertTrue(story["stats"]["degraded"])
            self.assertIn("TypeError", story["stats"]["build_error"])
            self.assertEqual(len(story["shots"]), len(shots))
            with self.assertRaises(TypeError):
                sb.make(params(), tl, segs, shots, llm=FakeLLM("valid"), allow_degraded=False)

    def test_sections_au_gabarit_et_arret(self):
        tl, segs, shots = make_cuts()
        seen = []

        def near_deadline(i, total):
            seen.append((i, total))
            return "gabarit" if i >= 1 else None

        llm = FakeLLM("valid")
        story = sb.build(llm, params(), tl, segs, shots, on_section=near_deadline)
        total = seen[0][1]
        self.assertEqual([i for i, _ in seen], list(range(total)))
        self.assertEqual(story["stats"]["template_sections"], total - 1)
        self.assertEqual(sum(1 for c in llm.calls if c[0] == "section"), 1)   # une seule section écrite par le LLM
        self.assertEqual(len(story["shots"]), len(shots))

        def stop(i, total):
            raise sb.Stop("clip supprimé")

        with self.assertRaises(sb.Stop):
            sb.make(params(), tl, segs, shots, llm=FakeLLM("valid"), on_section=stop)

    def test_no_llm_at_all(self):
        tl, segs, shots = make_cuts()
        story = sb.build(None, params(), tl, segs, shots)
        self.assertTrue(story["stats"]["degraded"])
        self.assertEqual(story["stats"]["fallback_shots"], len(shots))

    def test_make_writes_json_and_degrades(self):
        tl, segs, shots = make_cuts()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "storyboard.json")
            story = sb.make(params(), tl, segs, shots, llm=FakeLLM("valid"), path=path)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["shots"][0]["n"], story["shots"][0]["n"])

    def test_fallback_shot_always_valid(self):
        bible = sb.fallback_bible()
        self.assertEqual(sb.validate_bible(bible, None), [])
        for place in sb.FALLBACK_PLACES + ["a cosy kitchen with a wooden table, a teapot and a window, morning",
                                           "a dining room with candles on a festive table, evening",
                                           "a quiet street with old houses, morning"]:
            b = dict(bible, places=[{"id": "P1", "look": place}])
            for n in range(4):
                fb = sb.fallback_shot({"n": n, "place": "P1"}, b)
                self.assertEqual(sb.validate_shots([fb], [{"n": n}], b), [], fb)
                self.assertTrue(fb["fallback"])
        kitchen = sb.fallback_shot({"n": 1}, dict(bible, places=[{"id": "P1", "look": "a cosy kitchen with a table"}]))
        self.assertIn("curtains", kitchen["motion"])
        sea = sb.fallback_shot({"n": 1}, dict(bible, places=[{"id": "P1", "look": "a calm sea at dawn"}]))
        self.assertEqual(sea["camera"], "static")

    def test_names_repaired_never_in_prompts(self):
        llm = FakeLLM("names")
        story, _ = build(llm)
        self.assertGreaterEqual(story["stats"]["repairs"], 2)  # bible et premier plan
        for text in all_prompts(story):
            for name in ("Jeanne", "Léa", "Lea", "Bretagne"):
                self.assertNotRegex(text, rf"\b{name}\b")
        self.assertNotIn("names", json.dumps([s["image_prompt"] for s in story["shots"]]))

    def test_must_show_coverage_call(self):
        bible = json.loads(json.dumps(GOOD_BIBLE))
        bible["must_show"].append({"what": "a small dog", "ids": []})  # jamais montré par le faux LLM
        llm = FakeLLM("valid", bible=bible)
        story, _ = build(llm)
        self.assertTrue(story["stats"].get("coverage_call"))
        must = [c[4] for c in llm.calls if c[0] == "section" and "MUST SHOW" in c[4]]
        self.assertEqual(len(must), 1)
        self.assertIn("SECTION: chorus", must[0])

    def test_realness_flagged_shot_rewritten_then_fallback(self):
        # Le contrôle signale toujours la ligne qui parle du cerf-volant : réécrite une fois, puis plan de secours.
        flag = lambda lines: [i + 1 for i, l in enumerate(lines) if "kite" in l and "the grandmother" in l]
        llm = FakeLLM("valid", flag=flag)
        story, _ = build(llm)
        self.assertGreater(story["stats"].get("realness_flagged", 0), 0)
        kinds = [c[0] for c in llm.calls]
        self.assertGreaterEqual(kinds.count("realness"), 2)
        for s in story["shots"]:
            if "kite" in s["text"]["image"] and "{C1}" in s["text"]["image"]:
                self.fail("plan signalé gardé")

    def test_realness_flagged_look_replaced(self):
        flag = lambda lines: [i + 1 for i, l in enumerate(lines) if "silver bob" in l]
        story, _ = build(FakeLLM("valid", flag=flag))
        c1 = story["bible"]["characters"][0]
        self.assertNotIn("silver bob", c1["look"])
        self.assertIn("seventies", c1["look"])  # look générique de grand-mère


class TestLanguages(unittest.TestCase):
    def test_import_without_lyrics_is_contemplative(self):
        tl, segs, shots = make_cuts([("intro", 0, 10), ("verse", 10, 40), ("outro", 40, 50)])
        tl["src"]["lines"] = "estime"
        p = params(lyrics="", songDescription="", description="", title="03 - Un Artiste - Ma Mélodie (Official Video).mp3",
                   audio={"kind": "url", "path": "/api/media/x/audio", "file": "x.mp3"}, language=None, mix=None,
                   style="", voice="")
        bible = dict(GOOD_BIBLE)  # le LLM propose quand même des personnages : retirés par Python
        llm = FakeLLM("valid", bible=bible)
        story = sb.build(llm, p, tl, segs, shots)
        bible_user = next(c[4] for c in llm.calls if c[0] == "bible")
        self.assertIn(sb.CONTEMPLATIVE_NOTE, bible_user)
        self.assertIn("LYRICS:\n(none)", bible_user)
        self.assertIn("SONG TITLE: «Ma Mélodie»", bible_user)  # vieux titre resté nom de fichier : nettoyé, contrôlé
        self.assertEqual(llm.calls[0][0], "realness")  # contrôle du titre avant tout
        self.assertNotIn("items", [c[0] for c in llm.calls])  # aucune demande
        self.assertEqual(story["bible"]["characters"], [])
        self.assertTrue(all(s["chars"] == [] for s in story["shots"]))
        self.assertEqual(story["stats"]["fallback_shots"], 0)
        self.assertEqual(story["stats"]["repairs"], 0)
        self.assertEqual(story["song"]["lyrics_source"], "none")
        self.assertFalse([r for r in story["refs"] if r["kind"] != "place"])

    def test_import_title_refused_when_flagged_or_silent(self):
        tl, segs, shots = make_cuts([("intro", 0, 10), ("verse", 10, 30)])
        p = params(lyrics="", songDescription="", title="Un Artiste Célèbre - Son Tube",
                   audio={"kind": "url", "path": "/x", "file": "x.mp3"})
        llm = FakeLLM("valid", flag=lambda lines: [1] if len(lines) == 1 else [])
        sb.build(llm, p, tl, segs, shots)
        bible_user = next(c[4] for c in llm.calls if c[0] == "bible")
        self.assertIn("SONG TITLE: «(none)»", bible_user)

    def test_import_with_transcription(self):
        tl, segs, shots = make_cuts([("intro", 0, 10), ("verse", 10, 40), ("chorus", 40, 58)])
        p = params(lyrics="", songDescription="", description="", audio={"kind": "url", "path": "/x", "file": "x.m4a"})
        llm = FakeLLM("valid")
        story = sb.build(llm, p, tl, segs, shots,
                         song_meta={"lyrics_transcribed": "La mer est belle ce matin\nOn marche sur le sable",
                                    "language": "fr"})
        bible_user = next(c[4] for c in llm.calls if c[0] == "bible")
        self.assertIn("automatic transcription", bible_user)
        self.assertEqual(story["song"]["lyrics_source"], "transcribed")
        sec = next(c[4] for c in llm.calls if c[0] == "section" and "verse" in c[4])
        self.assertNotIn("La mer est belle", sec)  # la transcription ne sert qu'à l'ambiance

    def test_hebrew_with_translation(self):
        tl, segs, shots = make_cuts([("intro", 0, 6), ("verse", 6, 20), ("chorus", 20, 34)], n_lines=4)
        p = params(language="he", mix="", lyrics=HE_LYRICS, translation=HE_TRANSLATION, songDescription="",
                   title="Joyeux anniversaire")
        llm = FakeLLM("valid")
        story = sb.build(llm, p, tl, segs, shots)
        bible_user = next(c[4] for c in llm.calls if c[0] == "bible")
        self.assertIn("LYRICS (French translation):", bible_user)
        self.assertIn("Le soleil se lève sur la mer", bible_user)
        self.assertIsNone(re.search("[א-ת]", bible_user))
        verse = next(c[4] for c in llm.calls if c[0] == "section" and "SECTION: verse" in c[4])
        self.assertIn("«Le soleil se lève sur la mer»", verse)
        self.assertEqual(story["song"]["language"], "he")
        self.assertEqual(story["stats"]["fallback_shots"], 0)

    def test_hebrew_without_translation(self):
        tl, segs, shots = make_cuts([("intro", 0, 6), ("verse", 6, 20)], n_lines=2)
        llm = FakeLLM("valid")
        sb.build(llm, params(language="he", mix="", lyrics=HE_LYRICS, songDescription=""), tl, segs, shots)
        bible_user = next(c[4] for c in llm.calls if c[0] == "bible")
        self.assertIn(f"LYRICS ({sb.HEBREW_NOTE}):", bible_user)

    def test_mixed_expressions_annotated_and_forbidden(self):
        text, found = sb.annotate_expressions("Gam zou lé-tova, c'est la vie", "fr", "he")
        self.assertIn("Gam zou lé-tova [hébreu : « tout est pour le bien »]", text)
        self.assertIn("גם זו לטובה", found)
        self.assertIn("Gam zu letova", found)
        llm = FakeLLM("valid")
        story, _ = build(llm)
        bible_user = next(c[4] for c in llm.calls if c[0] == "bible")
        self.assertIn("[hébreu : « tout est pour le bien »]", bible_user)
        ctx = sb.context(params())
        self.assertIn("Gam zu letova", ctx["forbidden_forms"])
        shot = {"n": 3, "chars": [], "place": "P1", "size": "wide", "camera": "static", "role": "story",
                "image": "A banner over the garden says Gam zu letova in the warm light", "motion":
                "The leaves move gently in the wind", "fallback": False}
        ps = sb.validate_shots([shot], [{"n": 3}], GOOD_BIBLE, ctx)
        self.assertTrue(any("foreign expression" in p for p in ps), ps)
        self.assertTrue(any("signs or screens" in p for p in ps), ps)


class TestRulesAndPrompts(unittest.TestCase):
    def setUp(self):
        self.ctx = sb.context(params(description="Mamie Rose et sa petite-fille Léa au bord de la mer"))
        self.bible = sb._normalize_bible(GOOD_BIBLE, self.ctx)

    def shot(self, image, motion="{C1} smiles and turns her head slowly", chars=("C1",), size="medium", n=4):
        return {"n": n, "chars": list(chars), "place": "P1", "size": size, "camera": "static", "role": "story",
                "image": image, "motion": motion, "fallback": False}

    def problems(self, shot, ctx=None):
        return sb.validate_shots([shot], [{"n": shot["n"]}], self.bible, ctx or self.ctx)

    def test_valid_shot(self):
        self.assertEqual(self.problems(self.shot("{C1} sits on the white bench and looks at the roses")), [])

    def test_singing_and_speaking_to_camera_refused(self):
        self.assertTrue(self.problems(self.shot("{C1} sings into a microphone on the white bench")))
        self.assertTrue(self.problems(self.shot("{C1} sits on the bench in the garden",
                                                "{C1} speaks softly to the camera and smiles")))

    def test_forbidden_words_and_children(self):
        self.assertTrue(self.problems(self.shot("{C1} holds a knife near the bench in the garden")))
        self.assertTrue(self.problems(self.shot("{C2} plays in the bath with a yellow duck in the house",
                                                "{C2} splashes the water and laughs", chars=("C2",))))
        # alcool : réécrit sans enfant, refusé avec un enfant
        raw = {"chars": ["C1"], "place": "P1", "size": "medium", "camera": "static", "role": "story",
               "image": "{C1} raises a glass of champagne near the bench in the garden",
               "motion": "{C1} lifts the glass of champagne and smiles"}
        sh = sb._normalize_shot(raw, {"n": 4}, self.bible)
        self.assertIn("sparkling drink", sh["image"])
        self.assertEqual(self.problems(sh), [])
        raw["chars"] = ["C1", "C2"]
        raw["image"] = "{C1} raises a glass of champagne next to {C2} near the bench"
        sh = sb._normalize_shot(raw, {"n": 4}, self.bible)
        self.assertTrue(any("child" in p for p in self.problems(sh)))

    def test_precise_hands_only_wide_or_medium(self):
        self.assertTrue(self.problems(self.shot("{C1} plays the piano by the window of the house", size="close")))
        self.assertEqual(self.problems(self.shot("{C1} plays the piano by the window of the house", size="wide")), [])

    def test_language_tags_names(self):
        self.assertTrue(self.problems(self.shot("{C1} regarde la mer avec sa petite fille dans le jardin")))
        self.assertTrue(self.problems(self.shot("{C3} waves at the camera near the old apple tree")))
        self.assertTrue(self.problems(self.shot("{C1} hugs Rose near the white bench in the garden")))
        self.assertEqual(self.problems(self.shot("{C1} cuts climbing roses near the white bench in the garden")), [])
        self.assertTrue(self.problems(self.shot("{C1} hugs Lea near the white bench in the garden")))

    def test_synonyms_and_tags_normalized(self):
        raw = {"n": "4", "chars": "C1", "place": "p2", "size": "Close-Up", "camera": "dolly in", "role": "emotional",
               "image": "The grandmother laughs with [c2] on the sand near the rocks",
               "motion": "C2 waves to the grandmother gently"}
        sh = sb._normalize_shot(raw, {"n": 4}, self.bible)
        self.assertEqual((sh["size"], sh["camera"], sh["role"], sh["place"]), ("close", "push_in", "emotion", "P2"))
        self.assertEqual(sh["chars"], ["C1", "C2"])
        self.assertTrue(sh["image"].startswith("{C1} laughs with {C2}"))

    def test_long_text_cut_at_sentence(self):
        long = "{C1} waters the roses near the bench. " + "She smiles in the warm light of the garden " * 10
        sh = sb._normalize_shot({"chars": ["C1"], "place": "P1", "image": long, "motion": "{C1} smiles"},
                                {"n": 1}, self.bible)
        self.assertLessEqual(len(sh["image"]), 260)
        self.assertTrue(sh["image"].endswith("."))

    def test_place_order_follows_request(self):
        ctx = dict(self.ctx, places_seen=[])
        sh = self.shot("{C1} walks slowly on the sand near the granite rocks")
        sh["place"] = "P2"
        self.assertTrue(any("before P2" in p for p in self.problems(sh, ctx)))
        ctx["places_seen"] = ["P1"]
        self.assertEqual(self.problems(sh, ctx), [])

    def test_reference_choice_by_position(self):
        b = self.bible
        ch = sb.choose_refs
        self.assertEqual(ch({"chars": ["C1"], "place": "P1", "size": "close"}, b), ["C1_face"])
        self.assertEqual(ch({"chars": ["C1", "C2"], "place": "P1", "size": "detail"}, b), ["C1_face", "C2_face"])
        self.assertEqual(ch({"chars": ["C1"], "place": "P1", "size": "medium"}, b), ["C1_body", "P1"])
        self.assertEqual(ch({"chars": ["C1", "C2"], "place": "P2", "size": "wide"}, b), ["C1_body", "C2_body", "P2"])
        self.assertEqual(ch({"chars": [], "place": "P2", "size": "wide"}, b), ["P2"])
        self.assertEqual(ch({"chars": [], "place": "P2", "size": "detail"}, b), [])

    def test_keyframe_prompt_like_the_example(self):
        shot = {"n": 7, "chars": ["C1", "C2"], "place": "P1", "size": "medium", "camera": "static", "role": "story",
                "image": "{C1} kneels beside the rose bed and hands a green watering can to {C2}",
                "motion": "{C1} hands the can to {C2}, who smiles"}
        prompt, refs = sb.keyframe_prompt(shot, self.bible, "aquarelle", "9:16")
        self.assertEqual(refs, ["C1_body", "C2_body", "P1"])
        self.assertTrue(prompt.startswith(sb.STYLES["aquarelle"]["LEAD"] + " Medium shot: the grandmother from "
                                          "image 1 (a woman in her seventies"))
        self.assertIn("the little girl from image 2 (a girl of about six", prompt)
        self.assertIn("The setting is the place from image 3: a cottage garden", prompt)
        self.assertIn("Soft late-afternoon sunlight from the left", prompt)
        self.assertIn(sb.COMPOSITION["9:16"], prompt)
        self.assertTrue(prompt.endswith("Style: loose watercolor illustration, airy light palette. Mood: tender, "
                                        "joyful, nostalgic."))
        motion = sb.motion_prompt(shot, self.bible, "aquarelle")
        self.assertEqual(motion, "Watercolor animation, soft painterly motion. The grandmother hands the can to the "
                                 "little girl, who smiles. The camera stays still.")
        poss = dict(shot, image="{C1}'s hands plant a small rose next to {C2} in the garden")
        prompt, _ = sb.keyframe_prompt(poss, self.bible, "aquarelle", "16:9")
        self.assertIn("the grandmother's hands plant", prompt)
        self.assertIn("The grandmother is the person from image 1 (a woman in her seventies", prompt)

    def test_ref_sheets_templates(self):
        refs = sb.ref_specs(self.bible, "realiste", "16:9", 8000)
        ids = [r["id"] for r in refs]
        self.assertEqual(ids, ["C1_body", "C1_face", "C2_body", "C2_face", "P1", "P2"])
        body = refs[0]
        self.assertEqual((body["w"], body["h"]), (832, 1248))
        self.assertIn("Full-body character reference of a woman in her seventies", body["prompt"])
        self.assertIn("She stands facing the camera", body["prompt"])
        self.assertEqual(refs[1]["refs"], ["C1_body"])
        self.assertIn("same person as in image 1", refs[1]["prompt"])
        self.assertIn("Wide establishing view of an empty, deserted a cottage garden".replace(" a cottage", " cottage")
                      if False else "Wide establishing view of an empty, deserted", refs[4]["prompt"])
        self.assertEqual(len({r["seed"] for r in refs}), len(refs))
        other = sb.ref_specs(self.bible, "realiste", "16:9", 9000)
        self.assertNotEqual(refs[0]["seed"], other[0]["seed"])  # « Réessayer » : nouvelles fiches aussi

    def test_motion_prompt_word_limit(self):
        shot = {"n": 1, "chars": ["C1"], "camera": "orbit",
                "motion": "{C1} " + " ".join(["slowly"] * 80) + " smiles"}
        m = sb.motion_prompt(shot, self.bible, "realiste")
        self.assertLess(len(m.split()), 60)
        self.assertTrue(m.endswith("The camera slowly circles around them."))


class TestAdapters(unittest.TestCase):
    def test_multi_turn_repair_with_chat(self):
        """Un LLM qui sait converser (comme StoryMinistral) reçoit la réponse fautive comme tour « assistant »."""
        class ChatLLM(FakeLLM):
            def __init__(self):
                super().__init__("broken")
                self.turns = []

            def chat(self, system, turns, temperature=0.5, max_new_tokens=900):
                self.turns.append(turns)
                user = turns[0][1] + ("\n\nYOUR PREVIOUS ANSWER" if len(turns) > 1 else "")
                return self.generate(system, user, temperature, max_new_tokens)

        llm = ChatLLM()
        story, _ = build(llm)
        multi = [t for t in llm.turns if len(t) > 1]
        self.assertTrue(multi)
        self.assertEqual([r for r, _ in multi[0]], ["user", "assistant", "user"])
        self.assertIn("Your JSON has these problems:", multi[0][2][1])
        self.assertEqual(story["stats"]["fallback_shots"], 0)

    def test_plain_function_llm(self):
        calls = []

        def fn(system, user, temperature, max_new_tokens):
            calls.append(temperature)
            return FakeLLM("valid").generate(system, user, temperature, max_new_tokens)

        story, _ = build(fn)
        self.assertEqual(story["stats"]["fallback_shots"], 0)
        self.assertIn(0.0, calls)  # éléments de la demande et contrôle à température 0

    def test_make_degrades_when_ministral_missing(self):
        tl, segs, shots = make_cuts([("intro", 0, 9), ("verse", 9, 27)])
        with mock.patch.object(sb, "load_llm", side_effect=RuntimeError("poids absents")):
            story = sb.make(params(), tl, segs, shots)
            self.assertTrue(story["stats"]["degraded"])
            with self.assertRaises(RuntimeError):
                sb.make(params(), tl, segs, shots, allow_degraded=False)

    def test_story_ministral_chat_greedy_and_turns(self):
        try:
            import torch
            cls = sb._story_class()
        except Exception as e:  # torch ou transformers absents : rien à tester ici
            self.skipTest(str(e))
        seen = {}

        class Tok:
            pad_token_id, eos_token_id = 0, 2

            def apply_chat_template(self, msgs, **kw):
                seen["msgs"] = msgs
                return {"input_ids": torch.tensor([[5, 6, 7]]), "attention_mask": torch.ones(1, 3)}

            def decode(self, ids, skip_special_tokens=True):
                return "{}" if list(ids) == [8, 9] else "?"

        class Model:
            device = "cpu"

            def generate(self, **kw):
                seen["kw"] = kw
                return torch.tensor([[5, 6, 7, 8, 9]])

        obj = cls.__new__(cls)
        obj.tok, obj.model = Tok(), Model()
        text, info = obj.chat("SYS", [("user", "u1"), ("assistant", "a1"), ("user", "u2")], temperature=0,
                              max_new_tokens=50)
        self.assertEqual(text, "{}")
        self.assertEqual(info["tokens"], 2)
        self.assertEqual([m["role"] for m in seen["msgs"]], ["system", "user", "assistant", "user"])
        self.assertFalse(seen["kw"]["do_sample"])
        self.assertNotIn("temperature", seen["kw"])
        obj.generate("SYS", "u", temperature=0.7, max_new_tokens=10)
        self.assertTrue(seen["kw"]["do_sample"])
        self.assertEqual(seen["kw"]["temperature"], 0.7)


class TestWithRealCuts(unittest.TestCase):
    def test_cuts_output_feeds_the_storyboard(self):
        """Créneaux et plans calculés par cuts.py (E2) : chaque plan unique reçoit ses prompts, sans clé interne."""
        try:
            from pipeline import cuts
            dur, beat = float(STANDARD[-1][2]), 0.625
            beats = [i * beat for i in range(int(dur / beat))]
            occ, sections = {}, []
            for lab, a, b in STANDARD:
                occ[lab] = occ.get(lab, 0) + 1
                sections.append({"label": lab, "occurrence": occ[lab], "s": float(a), "e": float(b)})
            lines = [{"n": i, "s": 10.5 + 4.0 * i, "e": 14.0 + 4.0 * i} for i in range(30)]
            segs = cuts.plan_cuts(dur, FPS, beats, beats[::4], sections, lines)
            shots = cuts.plan_reuse(segs, sections)
        except (ImportError, AttributeError, TypeError) as e:  # E2 absente ou en cours de changement
            self.skipTest(f"cuts.py indisponible : {e}")
        tl = {"v": 1, "duration_s": dur, "bpm": 96.0, "beats_per_bar": 4, "lines": lines,
              "sections": [dict(x, conf=0.9) for x in sections]}
        story = sb.build(FakeLLM("valid"), params(), tl, segs, shots, seed=8000)
        self.assertEqual(len(story["shots"]), len(shots))
        self.assertEqual(story["stats"]["fallback_shots"], 0)
        for s in story["shots"]:
            self.assertTrue(s["image_prompt"] and s["motion_prompt"])
            self.assertFalse({"done", "dropped"} & set(s))
            self.assertEqual(s["files"]["key"], f"clip/cles/cle_{s['n']:03d}.png")


class TestTextTools(unittest.TestCase):
    def test_parse_json(self):
        self.assertEqual(sb.parse_json('```json\n{"a": [1, 2,],}\n```'), {"a": [1, 2]})
        self.assertEqual(sb.parse_json('Voici : {"a": 1} merci'), {"a": 1})
        self.assertEqual(sb.parse_json('{"shots": [{"n": 1, "image": "x"}, {"n": 2, "ima'), {"shots": [{"n": 1, "image": "x"}]})
        self.assertEqual(sb.parse_json("{“a”: “b”}"), {"a": "b"})
        self.assertIsNone(sb.parse_json(""))
        self.assertIsNone(sb.parse_json("rien du tout"))

    def test_clean_import_title(self):
        """Même résultat que cleanImportTitle du Worker (valeurs relevées avec node sur worker/src/engine.js, jeux
        d'essais de worker/test/clip.test.mjs et site_clip.test.mjs) ; import_title ne touche pas un titre propre."""
        cases = [
            ("Notre_chanson.mp3", "Notre chanson"),
            ("01 - Artiste - Ma chanson.mp3", "Ma chanson"),
            ("03_Joyeux_anniversaire.m4a", "Joyeux anniversaire"),
            ("Track 07 - Ballade pour toi.wav", "Ballade pour toi"),
            ("99 Luftballons.mp3", "99 Luftballons"),
            ("2024.mp3", "2024"),
            ("Goldman – Quand la musique est bonne (Official Video).mp3", "Quand la musique est bonne"),
            ("Jean-Jacques.mp3", "Jean-Jacques"),
            ("02. La vie en rose - Remastered 2011.flac", "La vie en rose"),
            ("1, 2, 3 soleil.ogg", "1, 2, 3 soleil"),
            ("01 Mon titre.mp3", "Mon titre"),
            ("Artiste_-_Titre_lyrics.mp3", "Titre lyrics"),
            ("", ""),
            (".mp3", ""),
            ("piste 4 - Notre valse.mp3", "Notre valse"),
            ("Notre valse (clip officiel).mp3", "Notre valse"),
            ("שיר_לאמא.mp3", "שיר לאמא"),
            ("Edith Piaf - La vie en rose [HD].mp3", "La vie en rose"),
            ("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.mp3", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
            ("Chanson - live at Olympia.wav", "Chanson"),
            ("chanson.MP3", "chanson"),
            ("  espaces  .m4a", "espaces"),
            ("Joyeux anniversaire - Papa", "Papa"),
            ("Mamie - 80 ans", "80 ans"),
            ("99 Luftballons", "99 Luftballons"),
            ("1 2 3 Soleil", "1 2 3 Soleil"),
            ("Piste 03 - Le phare du matin (officiel).mp3", "Le phare du matin"),
            ("Le phare du matin", "Le phare du matin"),
            ("Chanson - mixé.mp3", "Chanson"),
            ("Titre\n.mp3", "Titre"),
            ("CD1-04 Le Groupe – La Chanson [Lyrics].mp3", "La Chanson"),
            ("07_mon_titre_prefere.m4a", "mon titre prefere"),
            ("Chanson feat. Quelqu'un.mp3", "Chanson feat. Quelqu'un"),
            ("03 - Artiste - Titre.mp3", "Titre"),
        ]
        for raw, want in cases:
            self.assertEqual(sb.clean_import_title(raw), want, raw)
        for clean in ("Joyeux anniversaire - Papa", "Mamie - 80 ans", "99 Luftballons", "1 2 3 Soleil",
                      "Le phare du matin"):
            self.assertEqual(sb.import_title(clean), clean)
        self.assertEqual(sb.import_title("03_Joyeux_anniversaire.m4a"), "Joyeux anniversaire")
        self.assertEqual(sb.clean_import_title(None), "")

    def test_private_names(self):
        names = sb.private_names("Pour les 70 ans de Mamie Jeanne, qui vit à Quimper avec son chien Filou.",
                                 "pour l'anniversaire de léa", "Joyeux anniversaire\nMa Mamie chérie")
        for n in ("Jeanne", "Quimper", "Filou", "léa"):
            self.assertIn(n, names)
        for n in ("Pour", "Mamie", "Joyeux", "Ma"):
            self.assertNotIn(n, names)
        names = sb.private_names(llm_names=["Noa", "Noah", "Grandma", "Mamie"])
        self.assertEqual(names, {"Noa", "Noah"})

    def test_name_hits_case_and_accents(self):
        ctx = {"private": {"Léa", "Rose", "Jade"}, "llm_names": set()}
        self.assertTrue(sb._name_hits("The girl waves at Lea near the bench.", ctx))
        self.assertTrue(sb._name_hits("The grandmother hugs Rose near the gate.", ctx))
        self.assertFalse(sb._name_hits("Climbing roses cover the gate.", ctx))
        self.assertFalse(sb._name_hits("Rose petals fall on the table.", ctx))  # début de phrase, nom commun
        self.assertFalse(sb._name_hits("A jade green ribbon on the gift.", ctx))
        ctx = {"private": set(), "llm_names": set(), "he_skeletons": sb._hebrew_skeletons("אברהם ושרה")}
        self.assertTrue(sb._name_hits("Then Abraham smiles near the table.", ctx) or
                        sb._name_hits("Then Avraham smiles near the table.", ctx))

    def test_children_detection(self):
        self.assertTrue(sb.is_child({"role": "the little one", "look": "curly hair"}))
        self.assertTrue(sb.is_child({"role": "the grandson", "look": "a 7-year-old with short hair"}))
        self.assertTrue(sb.is_child({"role": "the dancer", "look": "aged 12, long hair, pink dress"}))
        self.assertFalse(sb.is_child({"role": "the grandmother", "look": "a woman of about 70, grey hair"}))
        self.assertFalse(sb.is_child({"role": "the mother", "look": "a woman in her forties"}))

    def test_request_items_without_names(self):
        ctx = sb.context(params(description="Mamie Jeanne et son chien Filou sur une plage bretonne"))
        items = sb.request_items(FakeLLM("valid", items=["the grandmother Jeanne", "a dog named Filou",
                                                         "a beach in Brittany"]), ctx)
        self.assertEqual(items, ["the grandmother", "a dog named", "a beach in Brittany"])
        # élément absent de la bible -> problème (réparation qui l'impose)
        ps = sb.validate_bible(sb._normalize_bible(GOOD_BIBLE, ctx), ctx, ["a small dog"])
        self.assertTrue(any("small dog" in p for p in ps))

    def test_three_identical_sizes_rotated(self):
        shots = [{"n": i, "size": "close", "chars": ["C1"], "role": "story", "fallback": False} for i in range(4)]
        ctx = {"stats": sb.new_stats()}
        sb._sequence_fixes(shots, ctx)
        sizes = [s["size"] for s in shots]
        self.assertEqual(shots[0]["role"], "establishing")
        self.assertFalse(any(sizes[i] == sizes[i - 1] == sizes[i - 2] for i in range(2, len(sizes))), sizes)

    def test_recognised_lyrics_are_a_transcription(self):
        ctx = sb.context(params(lyricsSource="reconnues", lyrics="La mer est belle\nOn marche"))
        self.assertEqual(ctx["lyrics_source"], "transcribed")
        self.assertEqual(ctx["verse_texts"], [])
        self.assertIn("automatic transcription", sb.bible_user(ctx))

    def test_request_written_in_hebrew(self):
        ctx = sb.context(params(description="סבתא ונכדה בגן"))
        self.assertIn("(written in Hebrew)", sb.bible_user(ctx))

    def test_lines_from_timeline_when_segments_have_none(self):
        tl, segs, shots = make_cuts([("intro", 0, 9), ("verse", 9, 27)])
        for g in segs:
            g.pop("lines")
        tl["lines"] = [{"n": 0, "s": 9.5, "e": 13.0}, {"n": 1, "s": 13.5, "e": 17.0}]
        ctx = sb.context(params(), tl, None, segs)
        groups = sb.section_plan(segs, shots, tl, ctx)
        verse = groups[1]["slots"]
        self.assertTrue(verse[0]["sung"].startswith("Dans le jardin de Jeanne on rit au soleil 0"))
        self.assertEqual(groups[0]["slots"][0]["sung"], "")

    def test_section_plan_groups(self):
        tl, segs, shots = make_cuts()
        ctx = sb.context(params(), tl, None, segs)
        groups = sb.section_plan(segs, shots, tl, ctx)
        self.assertEqual([(g["label"], g["occurrence"]) for g in groups],
                         [("intro", 1), ("verse", 1), ("chorus", 1), ("verse", 2), ("bridge", 1), ("chorus", 3),
                          ("outro", 1)])
        self.assertEqual(sum(len(g["slots"]) for g in groups), len(shots))
        self.assertEqual(groups[0]["slots"][0]["size"], "wide")
        self.assertEqual(groups[0]["energy"], "low")
        self.assertEqual(groups[2]["energy"], "high")
        self.assertTrue(groups[1]["slots"][0]["sung"].startswith("Dans le jardin de Jeanne"))
        self.assertTrue(groups[5]["slots"][0]["climax"])
        # énergie lue dans la chronologie si elle y est
        for s, r in zip(tl["sections"], [0.1, 0.4, 0.9, 0.5, 0.8, 0.3, 0.95, 0.2]):
            s["rms"] = r
        groups = sb.section_plan(segs, shots, tl, ctx)
        self.assertEqual(groups[0]["energy"], "low")
        self.assertEqual(groups[1]["energy"], "medium")


if __name__ == "__main__":
    unittest.main()
