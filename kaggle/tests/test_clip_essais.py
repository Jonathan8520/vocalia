"""Enchaînement des essais d'un plan (pipeline/clip.py : post_shot, attempt_failed, next_try) sans GPU ni ffmpeg :
encodage, contrôles et réinterpolation remplacés par des faux. Un plan de secours coupé dont la réinterpolation sur CPU
échoue (exception, ou autre soupçon) reste le dernier essai : meilleur essai gardé ou plan raté, jamais le même
secours relancé à la même graine sans fin.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_essais.py\""""
import os
import sys
import tempfile
import threading
import unittest
from collections import deque
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import clip, clip_qa, montage  # noqa: E402

N, FR = 3, 9
EXPECTED = (FR - 1) * clip.INTERP + 1


def fake_check(path, expected, **k):
    """Plan Wan : seulement un soupçon de coupe. Réinterpolation (_r.mp4) : coupe gardée, autre soupçon."""
    if path.endswith("_r.mp4"):
        return {"pass": False, "problems": [], "suspect": ["transformation progressive (SSIM 0.2)"],
                "cut_inside": True, "frames": expected}
    return {"pass": False, "problems": [], "suspect": ["coupe dans le plan à 0.20 s"], "cut_inside": True,
            "frames": expected}


def fake_encode(frames, mp4, **k):
    open(mp4, "wb").close()


class EssaisTest(unittest.TestCase):
    def clip(self, tmp):
        c = clip.Clip.__new__(clip.Clip)
        c.lock, c.warnings, c.tmp, c.probe, c.rife, c.seq = threading.RLock(), [], tmp, {"missing": []}, "rife", 0
        c.pending, c.inflight, c.best, c.stage_times = deque(), {}, {}, {}
        c.p = {"seed": 100}
        c.state = {"seed": 100, "wan_shift": 0, "fallback": [], "keys": {}, "refs": {}, "shots": {},
                   "storyboard": {"segments": [], "shots": [
                       {"n": i, "seed": 100 + i, "frames_src": FR, "camera": "static", "segments": [i],
                        "files": {"video": f"clip/plans/plan_{i:03d}.mp4"}, "backup": {"camera": "static"}}
                       for i in range(5)]}}
        return c

    def drive(self, c, tmp, cpu, check=fake_check, reassign=False, start_ok=lambda n, backup: True):
        """Lance les essais de la file comme next_item + stage_full (images ComfyUI « tag_00001_.png »)."""
        launched = []
        with mock.patch.object(clip, "log", lambda *a, **k: None), \
                mock.patch.object(montage, "encode_frames", fake_encode), \
                mock.patch.object(clip_qa, "check_shot", check), \
                mock.patch.object(clip, "cpu_interpolate", cpu), \
                mock.patch.object(c, "reassign", return_value=reassign), \
                mock.patch.object(c, "start_ok", side_effect=start_ok), \
                mock.patch.object(c, "checkpoint"), \
                mock.patch.object(c, "shot_failed") as failed:
            c.pending.append(c.first_try(N))
            while c.pending and len(launched) < 8:
                spec = c.pending.popleft()
                c.seq += 1
                item = dict(spec, frames_src=FR, camera="static", tag=f"p{N:03d}_{spec['mode'][0]}{c.seq}", t0=0.0)
                launched.append((spec["mode"], spec["seed"]))
                frames = []
                for i in range(EXPECTED):
                    p = os.path.join(tmp, f"{item['tag']}_{i + 1:05d}_.png")
                    open(p, "wb").close()
                    frames.append(p)
                c.post_shot(item, frames)
        return launched, failed

    def test_secours_coupe_reinterpolation_en_exception(self):
        """Réinterpolation en erreur à chaque essai : les vidéos d'origine (soupçon de coupe seul) restaient
        utilisables ; la meilleure est gardée au dernier essai (plan en repli, jamais raté ni relancé sans fin)."""
        def cpu(src, mp4, expected, workdir, scd=False, presorted=False):
            raise ValueError("numérotation des images incomplète")
        with tempfile.TemporaryDirectory() as work, mock.patch.object(clip.common, "WORK", work):
            c = self.clip(work)
            c.done_times, c.session = [], {"shots": 0}
            launched, failed = self.drive(c, work, cpu)
            self.assertEqual(launched, [("main", 103), ("main", 103 + clip.SEED_RETRY),
                                        ("backup", 103 + clip.SEED_BACKUP)])
            failed.assert_not_called()
            r = c.rec(N)
            self.assertEqual((r["status"], r["accepted"], r["mode"]), ("done", True, "main"))  # 1er essai d'origine
            self.assertTrue(os.path.isfile(os.path.join(work, r["file"])))
            self.assertEqual(c.state["fallback"], [N])
            self.assertEqual((len(c.pending), c.best), (0, {}))
            self.assertEqual([p for p in os.listdir(os.path.join(work, "plans")) if p.startswith("meilleur")], [])

    @staticmethod
    def cpu_raise(src, mp4, expected, workdir, scd=False, presorted=False):
        raise ValueError("numérotation des images incomplète")

    @staticmethod
    def check_frozen_second(path, expected, **k):
        """2e essai Wan figé (problème) : seul le 1er essai (coupe seule) reste utilisable."""
        if os.path.basename(path).startswith("p003_m2"):
            return {"pass": False, "problems": ["image figée 2.00 s"], "suspect": [], "cut_inside": False,
                    "frames": expected}
        return fake_check(path, expected, **k)

    def test_meilleur_essai_efface_quand_le_plan_est_repris(self):
        """next_try reprend le plan d'un voisin après deux essais : le meilleur essai gardé est effacé (fichier et
        entrée), pas laissé dans /tmp jusqu'à la fin de la session."""
        with tempfile.TemporaryDirectory() as work, mock.patch.object(clip.common, "WORK", work):
            c = self.clip(work)
            c.done_times, c.session = [], {"shots": 0}
            launched, failed = self.drive(c, work, self.cpu_raise, check=self.check_frozen_second, reassign=True)
            self.assertEqual([m for m, _ in launched], ["main", "main"])
            failed.assert_not_called()
            self.assertEqual(c.best, {})
            self.assertEqual([p for p in os.listdir(os.path.join(work, "plans")) if p.startswith("meilleur")], [])

    def test_secours_impossible_meilleur_essai_garde(self):
        """Plan de secours impossible (pas d'image de départ) : le meilleur essai déjà fait est gardé avec son
        soupçon, le plan n'est pas déclaré raté."""
        with tempfile.TemporaryDirectory() as work, mock.patch.object(clip.common, "WORK", work):
            c = self.clip(work)
            c.done_times, c.session = [], {"shots": 0}
            launched, failed = self.drive(c, work, self.cpu_raise, check=self.check_frozen_second,
                                          start_ok=lambda n, backup: not backup)
            self.assertEqual([m for m, _ in launched], ["main", "main"])
            failed.assert_not_called()
            r = c.rec(N)
            self.assertEqual((r["status"], r["accepted"], c.state["fallback"], c.best), ("done", True, [N], {}))
            self.assertTrue(os.path.isfile(os.path.join(work, r["file"])))
            self.assertEqual([p for p in os.listdir(os.path.join(work, "plans")) if p.startswith("meilleur")], [])

    def test_plan_accepte_ou_rate_reste_en_vol(self):
        """attempt_failed : un plan accepté (meilleur essai) ou raté reste dans inflight jusqu'à shot_done ou
        shot_failed, qui tournent hors verrou : le maybe_degrade d'un autre fil ne peut pas le convertir entre-temps."""
        with tempfile.TemporaryDirectory() as work, mock.patch.object(clip.common, "WORK", work), \
                mock.patch.object(clip, "log", lambda *a, **k: None):
            for best in (True, False):
                c = self.clip(work)
                c.rec(N)["tries"] = [{"mode": "main"}, {"mode": "main"}]
                if best:
                    path = os.path.join(work, "meilleur.mp4")
                    open(path, "wb").close()
                    c.best[N] = {"score": 1, "path": path, "q": {"frames": EXPECTED, "suspect": ["x"]},
                                 "item": {"n": N, "mode": "main", "seed": 103, "frames_src": FR}}
                item = {"n": N, "mode": "backup", "seed": 2103, "rife": "rife", "frames_src": FR, "tag": "b",
                        "camera": "static", "t0": 0.0}
                c.inflight[N] = item
                seen = []
                with mock.patch.object(c, "shot_done", side_effect=lambda *a, **k: seen.append(N in c.inflight)), \
                        mock.patch.object(c, "shot_failed", side_effect=lambda *a, **k: seen.append(N in c.inflight)):
                    c.attempt_failed(item, {"pass": False, "problems": ["image figée 2.00 s"], "suspect": [],
                                            "frames": EXPECTED})
                self.assertEqual(seen, [True], best)
            c = self.clip(work)  # essai suivant en file : plus en vol
            c.inflight[N] = item = {"n": N, "mode": "main", "seed": 103, "rife": "rife", "frames_src": FR, "tag": "m",
                                    "camera": "static", "t0": 0.0}
            with mock.patch.object(c, "start_ok", return_value=True), mock.patch.object(c, "checkpoint"):
                c.attempt_failed(item, {"pass": False, "problems": ["image figée 2.00 s"], "suspect": [],
                                        "frames": EXPECTED})
            self.assertEqual((N in c.inflight, [it["n"] for it in c.pending]), (False, [N]))

    def test_secours_coupe_reinterpolation_avec_soupcon(self):
        def cpu(src, mp4, expected, workdir, scd=False, presorted=False):
            open(mp4, "wb").close()
        with tempfile.TemporaryDirectory() as work, mock.patch.object(clip.common, "WORK", work):
            c = self.clip(work)
            c.done_times, c.session = [], {"shots": 0}
            launched, failed = self.drive(c, work, cpu)
            self.assertEqual([m for m, _ in launched], ["main", "main", "backup"])
            failed.assert_not_called()
            r = c.rec(N)
            self.assertEqual((r["status"], r["accepted"]), ("done", True))  # meilleur essai gardé (à égalité : le 1er)
            self.assertTrue(os.path.isfile(os.path.join(work, r["file"])))
            self.assertEqual(c.state["fallback"], [N])
            self.assertEqual(len(c.pending), 0)

    def test_secours_reinterpole_reussi_compte_en_repli(self):
        def cpu(src, mp4, expected, workdir, scd=False, presorted=False):
            open(mp4, "wb").close()

        def check(path, expected, **k):
            if path.endswith("_r.mp4"):
                return {"pass": True, "problems": [], "suspect": [], "cut_inside": True, "frames": expected}
            return fake_check(path, expected, **k)
        with tempfile.TemporaryDirectory() as work, mock.patch.object(clip.common, "WORK", work), \
                mock.patch.object(clip_qa, "check_shot", check):
            c = self.clip(work)
            c.done_times, c.session = [], {"shots": 0}
            c.rec(N)["tries"] = [{"mode": "main"}, {"mode": "main"}]
            item = {"n": N, "mode": "backup", "seed": 2103, "rife": "rife", "frames_src": FR, "camera": "static",
                    "tag": "p003_b1", "t0": 0.0}
            frames = []
            for i in range(EXPECTED):
                frames.append(os.path.join(work, f"p003_b1_{i + 1:05d}_.png"))
                open(frames[-1], "wb").close()
            with mock.patch.object(clip, "log", lambda *a, **k: None), \
                    mock.patch.object(montage, "encode_frames", fake_encode), \
                    mock.patch.object(clip, "cpu_interpolate", cpu), mock.patch.object(c, "checkpoint"):
                c.post_shot(item, frames)
            self.assertEqual(c.rec(N)["status"], "done")
            self.assertEqual(c.state["fallback"], [N])  # un secours reste un plan en repli (2.8)


if __name__ == "__main__":
    unittest.main()
