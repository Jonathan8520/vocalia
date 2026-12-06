"""Numéros « image N » des prompts FLUX quand une fiche de référence est abandonnée en E5 (pipeline/clip.py,
renumber_keys puis make_key) : le prompt réellement donné à FLUX ne cite que les images reçues, dans leur ordre.
Sans GPU ni ComfyUI : vrai storyboard.assemble, faux encodeur de textes et faux FLUX. Exemples fictifs uniquement.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_key_refs.py\""""
import os
import re
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import clip, clip_qa, comfy, common, storyboard  # noqa: E402

BIBLE = {"characters": [{"id": "C1", "role": "grandmother", "look": "a woman in her seventies with silver hair"},
                        {"id": "C2", "role": "little girl", "look": "a girl of about six in a red dress"}],
         "places": [{"id": "P1", "look": "a cosy living room with candles on the window sill"}],
         "light": "warm candle light", "mood": "joyful"}
SHOTS = [{"n": 0, "chars": ["C1", "C2"], "place": "P1", "size": "wide", "camera": "static", "role": "story",
          "image": "{C1} lights the candles with {C2}", "motion": "{C1} lights a candle"},
         {"n": 1, "chars": ["C1", "C2"], "place": "P1", "size": "close", "camera": "static", "role": "story",
          "image": "{C1} smiles at {C2}", "motion": "{C1} smiles"}]
STYLE, FMT = "dessin-anime", "16:9"


class FakeServer:
    gpu = 0

    def __init__(self):
        self.frees = 0

    def free(self, *a, **k):
        self.frees += 1
        return True


class RenumberTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = tmp.name
        p = mock.patch.object(common, "WORK", self.work)
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(clip, "log", lambda *a, **k: None)
        q.start()
        self.addCleanup(q.stop)
        self.sb = storyboard.assemble(BIBLE, [{"k": 0, "f0": 0, "shot": 0}, {"k": 1, "f0": 5, "shot": 1}], SHOTS,
                                      STYLE, FMT, 100)
        self.assertEqual(self.sb["shots"][0]["refs"], ["C1_body", "C2_body", "P1"])
        self.assertEqual(self.sb["shots"][1]["refs"], ["C1_face", "C2_face"])

    def clip_with(self, missing):
        """Session factice : fiches de `missing` abandonnées en E5, les autres réussies (fichier présent)."""
        c = clip.Clip.__new__(clip.Clip)
        c.lock, c.stop_reason, c.keys_skipped, c.keys_done, c.seq = threading.RLock(), None, 0, 0, 0
        c.warnings, c.dead, c.deadline = [], set(), clip.Deadline(10200)
        c.servers = [FakeServer()]
        c.state = {"storyboard": self.sb, "keys": {}, "refs": {}}
        os.makedirs(os.path.join(self.work, clip.REFS_DIR), exist_ok=True)
        for r in self.sb["refs"]:
            if r["id"] in missing:
                c.state["refs"][r["id"]] = {"ok": False, "problems": ["image presque unie"]}
            else:
                rel = f"{clip.REFS_DIR}/{r['id']}.png"
                open(os.path.join(self.work, rel), "wb").close()
                c.state["refs"][r["id"]] = {"ok": True, "file": rel}
        c.texts = {}

        def encode(server, kind, texts):
            self.assertEqual(kind, "flux2")
            out = {}
            for k, t in texts.items():
                name = f"cond{len(c.texts)}"
                c.texts[name] = t
                out[k] = name
            return out
        c.encode_texts = encode
        return c

    def first_try(self, c, n, conds):
        """make_key du plan n (faux FLUX, contrôle réussi) : (texte du prompt donné, images données)."""
        calls = []

        def flux_try(s, cond, w, h, seed, refs, prefix):
            calls.append((cond, refs))
            p = os.path.join(self.work, f"img{len(calls)}.png")
            open(p, "wb").close()
            return p
        with mock.patch.object(c, "flux_try", flux_try), mock.patch.object(c, "make_preview", return_value=None), \
                mock.patch.object(c, "save_state"), mock.patch.object(c, "progress"), \
                mock.patch.object(clip_qa, "check_keyframe", return_value={"pass": True, "problems": []}):
            c.make_key(c.servers[0], self.sb["shots"][n], conds, 1)
        cond, refs = calls[0]
        return c.texts[cond], refs

    def originals(self, c):
        conds = {}
        for sh in self.sb["shots"]:
            conds.update(c.encode_texts(None, "flux2", {f"k{sh['n']:03d}": sh["image_prompt"],
                                                        f"b{sh['n']:03d}": sh["backup"]["image_prompt"]}))
        return conds

    def assertNumbersMatch(self, text, refs):
        cited = sorted({int(x) for x in re.findall(r"\bimage (\d+)", text)})
        self.assertEqual(cited, list(range(1, len(refs) + 1)), text)

    def test_fiche_corps_abandonnee(self):
        c = self.clip_with({"C1_body", "C1_face"})  # visage abandonné aussi (fiche de départ absente)
        conds = self.originals(c)
        conds.update(c.renumber_keys(self.sb["shots"]))
        self.assertEqual(c.servers[0].frees, 2)  # FLUX déchargé avant Qwen, Qwen après
        text, refs = self.first_try(c, 0, conds)
        self.assertEqual(refs, ["ref_C2_body.png", "ref_P1.png"])
        self.assertNumbersMatch(text, refs)
        self.assertIn("the little girl from image 1 (a girl of about six", text)
        self.assertIn("The setting is the place from image 2: a cosy living room", text)
        self.assertIn("the grandmother (a woman in her seventies", text)
        want, ids = storyboard.keyframe_prompt(SHOTS[0], BIBLE, STYLE, FMT, {"C2_body", "C2_face", "P1"})
        self.assertEqual((text, ids), (want, ["C2_body", "P1"]))
        text, refs = self.first_try(c, 1, conds)  # gros plan : visages
        self.assertEqual(refs, ["ref_C2_face.png"])
        self.assertNumbersMatch(text, refs)
        self.assertIn("the little girl from image 1", text)

    def test_plaque_du_lieu_abandonnee(self):
        c = self.clip_with({"P1"})
        conds = self.originals(c)
        new = c.renumber_keys(self.sb["shots"])
        self.assertEqual(sorted(new), ["b000", "b001", "k000"])  # gros plan sans lieu : inchangé
        conds.update(new)
        text, refs = self.first_try(c, 0, conds)
        self.assertEqual(refs, ["ref_C1_body.png", "ref_C2_body.png"])
        self.assertNumbersMatch(text, refs)
        self.assertIn("Setting: a cosy living room", text)
        backup = c.texts[new["b000"]]  # secours (lieu seul) : plus aucune image citée
        self.assertIn("Setting: a cosy living room", backup)
        self.assertNotIn("from image", backup)

    def test_toutes_les_fiches_presentes(self):
        c = self.clip_with(set())
        conds = self.originals(c)
        before = dict(c.texts)
        self.assertEqual(c.renumber_keys(self.sb["shots"]), {})
        self.assertEqual(c.texts, before)  # pas de 2e lot Qwen
        self.assertEqual(c.servers[0].frees, 0)
        text, refs = self.first_try(c, 0, conds)
        self.assertEqual(text, self.sb["shots"][0]["image_prompt"])
        self.assertEqual(refs, ["ref_C1_body.png", "ref_C2_body.png", "ref_P1.png"])
        self.assertNumbersMatch(text, refs)

    def test_erreur_d_encodage(self):
        c = self.clip_with({"C1_body", "C1_face"})

        def boom(server, kind, texts):
            raise comfy.ComfyError("serveur injoignable")
        c.encode_texts = boom
        self.assertEqual(c.renumber_keys(self.sb["shots"]), {})
        self.assertEqual(c.servers[0].frees, 2)
        self.assertTrue(any("non encodés" in w for w in c.warnings), c.warnings)


if __name__ == "__main__":
    unittest.main()
