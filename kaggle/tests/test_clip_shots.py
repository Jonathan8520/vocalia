"""Encodage et contrôles d'un plan de clip (pipeline/video.py) sur de petites vidéos synthétiques, sans GPU ni
modèle : encode_seq (nombre d'images exact, numérotation), shot_qa (plan correct, coupure fondue, image figée,
noir), prepare_start_image (recadrage centré + Lanczos), ssim. Saute si ffmpeg manque.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from pipeline import video  # noqa: E402

W, H, N = 160, 96, 49  # 25 images « Wan » interpolées x2 -> 49 images, 1,53 s à 32 i/s


def pattern(t, phase=0.0, scene=0):
    """Motif doux (basses fréquences) qui glisse lentement : du mouvement sans changer de contenu. scene=1 : un autre
    décor (couleurs et luminosité différentes), pour simuler une coupure."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float64)
    v = np.clip(128 + 60 * np.sin((x + 0.2 * t) / 13.0 + phase) + 50 * np.cos((y - 0.1 * t) / 11.0 + 2 * phase), 0, 255)
    if scene:
        return np.stack([np.full_like(v, 30), 0.3 * v, 0.2 * v + 20], axis=-1).astype(np.uint8)
    return np.stack([v, v * 0.8, 255 - v], axis=-1).astype(np.uint8)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg absent")
class ShotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vocalia_shots_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def seq(self, name, frame_fn, n=N, start=1):
        d = os.path.join(self.tmp, name)
        os.makedirs(d)
        paths = []
        for i in range(n):
            p = os.path.join(d, f"p007_t1_{start + i:05d}_.png")
            Image.fromarray(frame_fn(i)).save(p)
            paths.append(p)
        return paths

    def mp4(self, name, frame_fn, n=N):
        return video.encode_seq(self.seq(name, frame_fn, n), os.path.join(self.tmp, name + ".mp4"))

    def test_encode_seq_exact(self):
        paths = self.seq("a", pattern, start=3)  # numérotation qui ne commence pas à 1 (tentative suivante)
        dst = video.encode_seq(list(reversed(paths)), os.path.join(self.tmp, "a b.mp4"))
        info = video.probe(dst)
        self.assertEqual((info["frames"], info["width"], info["height"], info["fps"]), (N, W, H, 32.0))
        with self.assertRaises(RuntimeError):
            video.encode_seq(paths, os.path.join(self.tmp, "c.mp4"), expected=N + 1)

    def test_encode_seq_refus(self):
        paths = self.seq("b", pattern, n=5)
        with self.assertRaises(ValueError):
            video.encode_seq(paths[:2] + paths[3:], os.path.join(self.tmp, "x.mp4"))  # trou
        other = os.path.join(self.tmp, "b", "p007_t2_00006_.png")
        shutil.copy(paths[0], other)
        with self.assertRaises(ValueError):
            video.encode_seq(paths + [other], os.path.join(self.tmp, "x.mp4"))  # deux préfixes
        with self.assertRaises(ValueError):
            video.encode_seq([os.path.join(self.tmp, "b", "image.png")], os.path.join(self.tmp, "x.mp4"))
        with self.assertRaises(ValueError):
            video.encode_seq([], os.path.join(self.tmp, "x.mp4"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x.mp4")))

    def test_plan_correct(self):
        r = video.shot_qa(self.mp4("ok", pattern), N)
        self.assertTrue(r["pass"], r["problems"])
        self.assertFalse(r["cut"] or r["morph"])
        self.assertGreater(r["motion_ydif"], 0.4)
        self.assertGreater(r["ssim_first_last"], 0.5)
        self.assertEqual(r["expected_frames"], N)
        r = video.shot_qa(os.path.join(self.tmp, "ok.mp4"), N + 2)
        self.assertFalse(r["pass"])
        self.assertIn(f"{N} images au lieu de {N + 2}", r["problems"])

    def test_coupure_fondue(self):
        r = video.shot_qa(self.mp4("cut", lambda i: pattern(i, 1.7, scene=1) if i >= 24 else pattern(i)), N)
        self.assertTrue(r["cut"])
        self.assertFalse(r["pass"])
        self.assertAlmostEqual(r["cut_at"][0][0], 0.75, delta=0.07)  # image 24 sur 32 i/s
        self.assertTrue(r["morph"])
        r2 = video.shot_qa(os.path.join(self.tmp, "cut.mp4"), N, camera="orbit")
        self.assertFalse(r2["morph"])  # en orbite, la SSIM première/dernière image ne dit rien
        self.assertTrue(r2["cut"])

    def test_image_figee(self):
        still = pattern(0)
        r = video.shot_qa(self.mp4("still", lambda i: still), N)
        self.assertFalse(r["pass"])
        self.assertGreater(r["frozen_s"], 1.0)  # figé jusqu'à la fin : pas de freeze_end, compté quand même
        self.assertLess(r["motion_ydif"], 0.4)
        self.assertFalse(r["cut"])

    def test_noir_et_images_unies(self):
        black = np.zeros((H, W, 3), np.uint8)
        r = video.shot_qa(self.mp4("black", lambda i: black if i < 20 else pattern(i)), N)
        self.assertGreater(r["black_s"], 0.3)
        self.assertGreater(r["uniform_ratio"], 0.1)
        self.assertFalse(r["pass"])

    def test_image_de_depart(self):
        src = os.path.join(self.tmp, "key.png")
        img = np.zeros((540, 960, 3), np.uint8)
        img[:, :, 0] = 200
        img[:, 420:540, 1] = 255  # bande verte au centre exact
        Image.fromarray(img).save(src)
        for w, h in ((832, 480), (480, 832)):
            dst = video.prepare_start_image(src, os.path.join(self.tmp, f"start_{w}.png"), w, h)
            with Image.open(dst) as im:
                self.assertEqual(im.size, (w, h))
                a = np.asarray(im.convert("RGB"))
            self.assertGreater(a[h // 2, w // 2, 1], 200)  # le centre reste au centre
        dst = video.prepare_start_image(src, os.path.join(self.tmp, "gray.png"), 480, 832, gray=True)
        a = np.asarray(Image.open(dst).convert("RGB")).astype(int)
        self.assertEqual(int(np.abs(a[..., 0] - a[..., 1]).max()), 0)
        # même recadrage que WanImageToVideo (common_upscale « center ») : en 9:16, 304 px de large gardés sur 960
        self.assertGreater(a[416, 240, 1], 100)

    def test_ssim(self):
        a = pattern(0)[..., 0]
        self.assertAlmostEqual(video.ssim(a, a), 1.0, places=6)
        self.assertLess(video.ssim(a, 255 - a), 0.0)
        rng = np.random.default_rng(0)
        self.assertLess(video.ssim(a, rng.integers(0, 256, a.shape)), 0.2)


if __name__ == "__main__":
    unittest.main()
