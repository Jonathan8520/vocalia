"""Découpe en créneaux et réutilisation des plans du clip (pipeline/cuts.py), sans GPU ni modèle : chronologies
synthétiques (grilles de temps, sections, vers) de 30 s, 3 min et 8 min, tempos lent et rapide, durée qui n'est pas
un multiple d'un temps, import sans paroles, tempo libre.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import cuts as C  # noqa: E402

FPS = C.FPS_OUT


def timeline(bpm, duration, plan, t0=0.3, per_bar=4, lines=None, free=False):
    """Chronologie au format 2.2 : grille régulière, sections [(libellé, début en s)] numérotées par libellé."""
    beat = 60.0 / bpm
    beats = [round(t0 + i * beat, 4) for i in range(int((duration - t0) / beat) + 1) if t0 + i * beat < duration]
    secs, occ = [], {}
    for i, (label, s) in enumerate(plan):
        occ[label] = occ.get(label, 0) + 1
        e = plan[i + 1][1] if i + 1 < len(plan) else duration
        secs.append({"label": label, "occurrence": occ[label], "s": float(s), "e": float(e), "conf": 1.0, "lines": []})
    return {"v": 1, "duration_s": duration, "bpm": bpm, "beats_per_bar": per_bar, "free_tempo": free,
            "beats": beats, "downbeats": beats[::per_bar], "sections": secs, "lines": lines or []}


def bars_plan(bpm, labels, bars=8, t0=0.3, intro_bars=2):
    """Sections calées sur les mesures : intro puis `bars` mesures par section."""
    bar = 4 * 60.0 / bpm
    out, t = [("intro", 0.0)], t0 + intro_bars * bar
    for lab in labels:
        out.append((lab, round(t, 4)))
        t += bars * bar
    return out, t


STANDARD = ["verse", "chorus", "verse", "chorus", "bridge", "chorus", "outro"]


class FramesTest(unittest.TestCase):
    def test_frames_src_exemples(self):
        self.assertEqual(C.frames_src(144), 73)     # 4,5 s sans fondu (exemple du document)
        self.assertEqual(C.frames_src(161), 81)
        self.assertEqual(C.frames_src(1), 5)
        with self.assertRaises(ValueError):
            C.frames_src(162)                        # plus long qu'un plan : jamais d'étirement

    def test_frames_src_par_exces_et_minimal(self):
        for need in range(1, C.MAX_OUT + 1):
            n = C.frames_src(need)
            self.assertEqual((n - 1) % 4, 0)
            self.assertLessEqual(n, C.MAX_SRC)
            self.assertGreaterEqual(C.frames_out(n), need, need)
            if n > 5:
                self.assertLess(C.frames_out(n - 4), need, need)  # le plus petit 4n+1 qui suffit


class CutsTest(unittest.TestCase):
    def check_segments(self, tl, segs, lmin=2.5, lmax=5.0):
        total = int(round(tl["duration_s"] * FPS))
        self.assertEqual(segs[0]["f0"], 0)
        self.assertEqual(segs[-1]["f1"], total)
        for a, b in zip(segs, segs[1:]):
            self.assertEqual(a["f1"], b["f0"])
        for sg in segs:
            self.assertEqual(sg["need"], sg["f1"] - sg["f0"] + sg["xin"] + sg["xout"])
            self.assertLessEqual(sg["need"], C.MAX_OUT)
            self.assertLessEqual((sg["f1"] - sg["f0"]) / FPS, lmax + 1e-9)
        return total

    def test_trois_minutes_standard(self):
        plan, end = bars_plan(96, STANDARD)
        tl = timeline(96, end + 6.0, plan)
        segs = C.plan_cuts(tl["duration_s"], FPS, tl["beats"], tl["downbeats"], tl["sections"])
        self.check_segments(tl, segs)
        beat_frames = {round(b * FPS) for b in tl["beats"]}
        inner = [sg["f0"] for sg in segs[1:]]
        self.assertTrue(all(any(abs(f - b) <= 1 for b in beat_frames) for f in inner))  # coupes sur les temps
        for sg in segs:
            self.assertGreaterEqual((sg["f1"] - sg["f0"]) / FPS, 2.5 - 1e-9)
        # fondus seulement aux changements de section vers verse/chorus/bridge/outro, des deux côtés
        for a, b in zip(segs, segs[1:]):
            if b["xin"]:
                self.assertEqual(a["xout"], b["xin"])
                self.assertNotEqual(a["label"], b["label"])
                self.assertIn(b["label"], C.XFADE_AT)
            if a["section"] == b["section"]:
                self.assertFalse(b["xin"] or a["xout"])
        self.assertTrue(30 <= len(segs) <= 50, len(segs))

    def test_tempo_lent_et_rapide(self):
        for bpm in (60, 180):
            plan, end = bars_plan(bpm, STANDARD, bars=4)
            tl = timeline(bpm, end + 3.0, plan)
            segs = C.plan_cuts(tl["duration_s"], FPS, tl["beats"], tl["downbeats"], tl["sections"])
            self.check_segments(tl, segs)
            down = {round(d * FPS) for d in tl["downbeats"]}
            inner = [sg["f0"] for sg in segs[1:]]
            on = sum(f in down for f in inner) / len(inner)
            self.assertGreaterEqual(on, 0.85, (bpm, on))

    def test_duree_non_multiple_d_un_temps(self):
        plan, end = bars_plan(103, STANDARD)
        D = end + 4.37
        tl = timeline(103, D, plan)
        segs = C.plan_cuts(D, FPS, tl["beats"], tl["downbeats"], tl["sections"])
        self.assertEqual(segs[-1]["f1"], int(round(D * FPS)))
        self.check_segments(tl, segs)

    def test_section_courte_fusionnee(self):
        tl = timeline(100, 40.0, [("intro", 0.0), ("verse", 1.5), ("chorus", 20.1), ("outro", 38.9)])
        segs = C.plan_cuts(40.0, FPS, tl["beats"], tl["downbeats"], tl["sections"])
        self.check_segments(tl, segs)
        self.assertNotIn(0, {sg["section"] for sg in segs})   # intro de 1,5 s absorbée par le couplet
        self.assertNotIn(3, {sg["section"] for sg in segs})   # fin de 1,1 s absorbée par le refrain
        self.assertEqual(segs[0]["label"], "verse")

    def test_sans_grille_decoupe_reguliere(self):
        tl = timeline(100, 47.3, [("verse", 0.0), ("chorus", 21.0)])
        segs = C.plan_cuts(47.3, FPS, [], [], tl["sections"])
        self.check_segments(tl, segs)
        lens = [sg["f1"] - sg["f0"] for sg in segs if sg["section"] == 0]
        self.assertLessEqual(max(lens) - min(lens), 1)        # morceaux égaux

    def test_tempo_libre_coupe_sur_les_vers(self):
        lines = [{"n": i, "s": 3.1 + 4.4 * i, "e": 3.1 + 4.4 * i + 3.6} for i in range(9)]
        tl = timeline(80, 44.0, [("verse", 0.0)], lines=lines, free=True)
        nodes = dict(C.cut_nodes(tl["beats"], [], 4, lines, free=True))
        for ln in lines:
            self.assertLessEqual(nodes[ln["s"]], 0.0)           # début de vers : coupe favorisée
        segs = C.plan_cuts(44.0, FPS, tl["beats"], [], tl["sections"], lines=lines, free=True)
        starts = {round(ln["s"] * FPS) for ln in lines}
        inner = [sg["f0"] for sg in segs[1:]]
        self.assertGreaterEqual(sum(f in starts for f in inner) / len(inner), 0.6)
        self.assertTrue(all(sg["lines"] for sg in segs[1:-1]))

    def test_couts_des_noeuds(self):
        beats = [0.5 * i for i in range(16)]
        nodes = dict(C.cut_nodes(beats, beats[::4], 4))
        self.assertEqual(nodes[0.0], 0.0)    # premier temps
        self.assertEqual(nodes[1.0], 0.4)    # temps 3 en 4/4
        self.assertEqual(nodes[0.5], 1.0)
        lines = [{"n": 0, "s": 2.0, "e": 5.0}]
        nodes = dict(C.cut_nodes(beats, beats[::4], 4, lines))
        self.assertAlmostEqual(nodes[2.0], -0.2)   # début de vers
        self.assertAlmostEqual(nodes[3.0], 1.0)    # temps 3 (0,4) au milieu du vers (+0,6)


class ReuseTest(unittest.TestCase):
    def plan(self, tl, **kw):
        out = C.plan(tl, **kw)
        C.check_plan(out["segments"], out["shots"], int(round(tl["duration_s"] * FPS)))
        return out

    def test_refrains_repris_avec_variations(self):
        plan, end = bars_plan(96, STANDARD)
        tl = timeline(96, end + 6.0, plan)
        out = self.plan(tl)
        segs, shots = out["segments"], out["shots"]
        ch = {}
        for sg in segs:
            if sg["label"] == "chorus":
                ch.setdefault(sg["occurrence"], []).append(sg)
        self.assertEqual(sorted(ch), [1, 2, 3])
        for sg in ch[1]:
            self.assertEqual((sg["var"], sg["window"], sg["reuse"]), ("original", "debut", False))
            self.assertEqual(shots[sg["shot"]]["frames_src"], C.MAX_SRC)      # généré à 81 images
            self.assertTrue(shots[sg["shot"]]["reusable"])
        for occ, var in ((2, "miroir"), (3, "recadrage")):
            for q, sg in enumerate(ch[occ]):
                if q < len(ch[1]):
                    self.assertEqual(sg["shot"], ch[1][q]["shot"])          # même plan, même ordre
                    self.assertEqual((sg["var"], sg["window"]), (var, "fin"))
        for sg in segs:
            self.assertIn(sg["var"], C.VARIATIONS)
            self.assertLessEqual(sg["need"], C.frames_out(shots[sg["shot"]]["frames_src"]))
        st = out["reuse"]
        self.assertLessEqual(st["uses_max"], 3)
        self.assertLessEqual(st["share"], 0.40)
        self.assertLess(st["shots_unique"], st["segments"])

    def test_quatre_refrains_plafond_de_trois_utilisations(self):
        plan, end = bars_plan(110, ["verse", "chorus", "verse", "chorus", "chorus", "bridge", "chorus", "outro"])
        tl = timeline(110, end + 5.0, plan)
        out = self.plan(tl)
        uses = {}
        for sg in out["segments"]:
            uses.setdefault(sg["shot"], []).append(sg)
        self.assertLessEqual(max(len(u) for u in uses.values()), 3)
        ch4 = [sg for sg in out["segments"] if sg["label"] == "chorus" and sg["occurrence"] == 4]
        self.assertTrue(ch4 and all(not sg["reuse"] for sg in ch4))       # 4e refrain : plans neufs
        # deux refrains consécutifs : coupe franche, pas de fondu
        for a, b in zip(out["segments"], out["segments"][1:]):
            if a["label"] == b["label"] == "chorus" and a["occurrence"] != b["occurrence"]:
                self.assertEqual(b["xin"], 0)

    def test_ecart_de_vingt_secondes(self):
        plan, end = bars_plan(120, STANDARD, bars=8)
        tl = timeline(120, end + 4.0, plan)
        out = self.plan(tl, budget=10)
        for sh in out["shots"]:
            uses = [out["segments"][k] for k in sh["segments"]]
            for i, a in enumerate(uses):
                for b in uses[i + 1:]:
                    same_place = a["label"] == b["label"] == "chorus" and a["q"] == b["q"]
                    if not same_place:
                        self.assertGreaterEqual((b["f0"] - a["f1"]) / FPS, 20.0)

    def test_climax_si_le_budget_le_permet(self):
        plan, end = bars_plan(96, STANDARD)
        tl = timeline(96, end + 6.0, plan)
        base = self.plan(tl)
        out = self.plan(tl, budget=base["reuse"]["shots_unique"] + 5)
        climax = [sh for sh in out["shots"] if sh["climax"]]
        self.assertEqual(len(climax), 1)
        last_chorus = [sg for sg in out["segments"] if sg["label"] == "chorus"][-1]
        self.assertEqual(last_chorus["shot"], climax[0]["n"])
        self.assertFalse(any(sh["climax"] for sh in base["shots"]))   # sans budget : pas de climax

    def test_trente_secondes(self):
        plan = [("intro", 0.0), ("verse", 2.7), ("chorus", 12.3), ("verse", 19.5), ("chorus", 24.3)]
        tl = timeline(100, 30.4, plan)
        out = self.plan(tl)
        segs = out["segments"]
        self.assertTrue(5 <= len(segs) <= 10, len(segs))
        self.assertTrue(any(sg["reuse"] for sg in segs if sg["label"] == "chorus"))
        self.assertEqual(segs[-1]["f1"], int(round(30.4 * FPS)))

    def test_import_huit_minutes_sans_paroles(self):
        bpm, D = 118.0, 480.0
        bar = 4 * 60 / bpm
        plan = [("intro", 0.0)] + [("verse", round(0.3 + bar * 8 * k, 3)) for k in range(1, 15)] + [("outro", 456.0)]
        tl = timeline(bpm, D, plan)
        free = self.plan(tl)
        self.assertEqual(free["reuse"]["shots_reused"], 0)               # sans refrain : aucune reprise
        n_segs = free["reuse"]["segments"]
        self.assertTrue(95 <= n_segs <= 125, n_segs)
        out = self.plan(tl, budget=57)
        st = out["reuse"]
        self.assertLessEqual(st["share"], 0.40)
        self.assertLessEqual(st["uses_max"], 3)
        self.assertGreaterEqual(st["min_gap_s"], 20.0)
        self.assertTrue(st["over_budget"])                               # 57 plans impossibles dans les plafonds
        self.assertIn(st["target_s"], (4.5, 4.75))
        self.assertLess(st["shots_unique"], free["reuse"]["shots_unique"])
        relaxed = self.plan(tl, budget=57, max_share=0.45)
        self.assertLessEqual(relaxed["reuse"]["shots_unique"], st["shots_unique"])

    def test_budget_serre_creneaux_allonges(self):
        plan, end = bars_plan(90, STANDARD)
        tl = timeline(90, end + 6.0, plan)
        base = self.plan(tl)["reuse"]
        st = self.plan(tl, budget=base["shots_unique"] - 8)["reuse"]
        self.assertTrue(st["over_budget"])
        self.assertEqual((st["target_s"], st["lmin_s"]), (4.75, 3.5))   # second essai, plus de créneaux longs
        self.assertLess(st["segments"], base["segments"])
        self.assertLessEqual(st["share"], 0.40)

    def test_degradation_pendant_le_job(self):
        plan, end = bars_plan(96, STANDARD)
        tl = timeline(96, end + 6.0, plan)
        out = self.plan(tl)
        segs, shots = out["segments"], out["shots"]
        unique = len(shots)
        done = list(range(12))                     # plans déjà générés : jamais supprimés
        before = {n: shots[n]["frames_src"] for n in done}
        n = C.reuse_more(segs, shots, unique - 3, done=done)
        self.assertGreaterEqual(n, 1)
        self.assertEqual(len(shots), unique)       # numéros stables : plans supprimés marqués
        dropped = [sh for sh in shots if sh.get("dropped")]
        self.assertEqual(len(dropped), n)
        for k in done:
            self.assertFalse(shots[k].get("dropped"))
            self.assertEqual(shots[k]["frames_src"], before[k])
        for sg in segs:
            sh = shots[sg["shot"]]
            self.assertFalse(sh.get("dropped"))
            self.assertLessEqual(sg["need"], C.frames_out(sh["frames_src"]))
        self.assertLessEqual(C.reuse_stats(segs)["share"], 0.40)

    def test_garde_fou_jamais_d_etirement(self):
        plan, end = bars_plan(96, ["verse", "chorus"])
        tl = timeline(96, end + 2.0, plan)
        out = self.plan(tl)
        segs, shots = out["segments"], out["shots"]
        sg = max(segs, key=lambda s: s["need"])
        shots[sg["shot"]]["frames_src"] = C.frames_src(sg["need"]) - 4
        with self.assertRaises(ValueError):
            C.check_plan(segs, shots)

    def test_part_reutilisee_plafonnee(self):
        plan, end = bars_plan(100, ["chorus", "verse", "chorus", "chorus", "chorus", "chorus"], bars=4)
        tl = timeline(100, end + 3.0, plan)
        out = self.plan(tl)
        self.assertLessEqual(out["reuse"]["share"], 0.40)
        self.assertLessEqual(out["reuse"]["uses_max"], 3)


class PropertyTest(unittest.TestCase):
    """Propriété : après cuts.plan (budget) et reuse_more (dégradation pendant le job), chaque créneau désigne un
    plan non supprimé qui le contient. Régression : un plan devenu source d'une reprise était ensuite supprimé
    (créneau orphelin, « plan absent pour le créneau » au montage ; KeyError dans compact)."""

    LABELS = ["verse", "chorus", "verse", "chorus", "chorus", "bridge", "instrumental", "outro"]

    def random_timeline(self, rng):
        D = rng.uniform(20, 480)
        bpm = rng.uniform(60, 170)
        plan, t = [("intro", 0.0)], rng.uniform(3, 15)
        while t < D - 5:
            plan.append((rng.choice(self.LABELS), round(t, 3)))
            t += rng.uniform(8, 40)
        return timeline(bpm, D, plan)

    def assert_links(self, segs, shots):
        by = {sh["n"]: sh for sh in shots}
        for sg in segs:
            sh = by.get(sg["shot"])
            self.assertTrue(sh is not None and not sh.get("dropped") and sg["k"] in sh["segments"], sg)
            self.assertLessEqual(sg["need"], C.frames_out(sh["frames_src"]))

    def test_plans_et_degradation_aleatoires(self):
        import copy
        import random
        rng = random.Random(20261206)
        for _ in range(200):
            tl = self.random_timeline(rng)
            budget = rng.randint(4, 80)
            res = C.plan(tl, budget=budget)
            self.assert_links(res["segments"], res["shots"])
            segs, shots = copy.deepcopy(res["segments"]), copy.deepcopy(res["shots"])
            done = sorted(rng.sample(range(len(shots)), rng.randint(0, len(shots))))
            before = {n: shots[n]["frames_src"] for n in done}
            C.reuse_more(segs, shots, rng.randint(max(1, len(done)), len(shots)), done=done)
            self.assert_links(segs, shots)
            for n in done:
                self.assertFalse(shots[n].get("dropped"))
                self.assertEqual(shots[n]["frames_src"], before[n])
            self.assertLessEqual(C.reuse_stats(segs)["share"], 0.40)


if __name__ == "__main__":
    unittest.main()
