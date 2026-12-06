"""Contrôles automatiques du clip (pipeline/clip_qa.py) sans GPU ni modèle, sur des vidéos synthétiques lavfi en
208x120 et 320x180 :
- E7 (check_shot) : bon plan, plan figé, plan noir, coupe dans le plan, transformation progressive (et exemption des
  mouvements de caméra en orbite), nombre d'images différent de l'attendu ; images clés noires ou unies ;
- E9 (check_final) : clip conforme (coupes au bon endroit, audio calé), sans faststart, audio décalé de 100 ms,
  clip tronqué et mauvaise définition, contrôle allégé de la version sans paroles, réparation par remux (audio
  refait, faststart) sans réencoder l'image ;
- lecture des journaux ffmpeg, SSIM, ordre des boîtes MP4, résumé pour result.json, planches de vignettes.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import clip_qa as Q  # noqa: E402
from pipeline import montage  # noqa: E402

FPS = Q.FPS_OUT
_quiet = mock.patch.object(Q, "log", lambda *a, **k: None)
TMP = None
SHOT = {}
FINAL = {}

T2 = f"testsrc2=s=208x120:r={FPS}"
GRAD = f"gradients=s=208x120:r={FPS}:seed=11:nb_colors=3:type=0:speed=0.03"
LIFE = f"life=s=208x120:r={FPS}:seed=5:ratio=0.3:death_color=#303030:life_color=#E0C040"
ENC = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-pix_fmt", "yuv420p"]


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args], check=True,
                   stdin=subprocess.DEVNULL)


def make_shot(name, graph, frames=161):
    path = os.path.join(TMP, f"{name}.mp4")
    ff("-filter_complex", graph, "-frames:v", str(frames), *ENC, path)
    return path


def setUpModule():
    global TMP
    _quiet.start()
    TMP = tempfile.mkdtemp(prefix="vocalia_qa_")
    # Plans de 161 images (81 images Wan interpolées x 2) à 32 i/s.
    SHOT["bon"] = make_shot("bon", T2)
    SHOT["fige"] = make_shot("fige", f"{T2},trim=end_frame=1,loop=loop=200:size=1:start=0,setpts=N/{FPS}/TB")
    SHOT["noir"] = make_shot("noir", f"color=c=black:s=208x120:r={FPS}")
    SHOT["coupe"] = make_shot("coupe", f"{GRAD},trim=end_frame=80[a];{T2},trim=end_frame=81[b];[a][b]concat=n=2")
    SHOT["morphose"] = make_shot(  # fondu lent vers une tout autre image : transformation progressive
        "morphose", f"{T2}[a];{LIFE},trim=end_frame=1,loop=loop=200:size=1:start=0,setpts=N/{FPS}/TB[b];"
                    "[a][b]blend=all_expr='A*(1-N/160)+B*(N/160)'")
    # Clip final de 15 s en 320x180 : trois sources, coupes franches aux images 160 et 320 ; bruit rose.
    song = os.path.join(TMP, "chanson.wav")
    ff("-f", "lavfi", "-i", "anoisesrc=d=15:c=pink:r=44100:a=0.3", "-ac", "2", "-c:a", "pcm_s16le", song)
    srcs = [f"testsrc2=s=320x180:r={FPS}", f"gradients=s=320x180:r={FPS}:seed=3:nb_colors=4:speed=0.05",
            f"mandelbrot=s=320x180:r={FPS}"]
    graph = ";".join(f"{s},trim=end_frame=160,setpts=N/{FPS}/TB[v{i}]" for i, s in enumerate(srcs))
    graph += ";[v0][v1][v2]concat=n=3,format=yuv420p[v]"
    final = os.path.join(TMP, "clip.mp4")
    ff("-filter_complex", graph, "-i", song, "-map", "[v]", "-map", "0:a", *ENC, "-c:a", "aac", "-b:a", "192k",
       "-movflags", "+faststart", final)
    FINAL.update(song=song, clip=final, duration=15.0, frames=480, cuts=[5.0, 10.0])


def tearDownModule():
    _quiet.stop()
    if TMP:
        shutil.rmtree(TMP, ignore_errors=True)


def dims(png):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", png],
                         capture_output=True, text=True, check=True).stdout
    return tuple(int(x) for x in out.strip().split(","))


# ---------------------------------------------------------------- lecture des journaux, calculs


class TestJournaux(unittest.TestCase):
    def test_metadonnees_par_image(self):
        log = ("[Parsed_metadata_5 @ 0x55d] frame:0    pts:0       pts_time:0\n"
               "[Parsed_metadata_5 @ 0x55d] lavfi.scd.mafd=0.000\n"
               "[Parsed_metadata_5 @ 0x55d] lavfi.scd.score=0.000\n"
               "[h264 @ 0x55e] autre ligne\n"
               "[Parsed_metadata_5 @ 0x55d] frame:1    pts:1024    pts_time:0.0625\n"
               "[Parsed_metadata_5 @ 0x55d] lavfi.scd.score=21.5\n"
               "[Parsed_metadata_5 @ 0x55d] lavfi.signalstats.YDIF=3.25\n"
               "[Parsed_metadata_5 @ 0x55d] lavfi.signalstats.HUEMED=nan\n")
        frames = Q.parse_metadata(log)
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0], {"frame": 0, "t": 0.0, "lavfi.scd.mafd": 0.0, "lavfi.scd.score": 0.0})
        self.assertEqual((frames[1]["t"], frames[1]["lavfi.scd.score"], frames[1]["lavfi.signalstats.YDIF"]),
                         (0.0625, 21.5, 3.25))

    def test_noir_et_fige_jusqu_a_la_fin(self):
        log = ("[blackdetect @ 0x1] black_start:0 black_end:0.5 black_duration:0.5\n"
               "[freezedetect @ 0x2] lavfi.freezedetect.freeze_start: 1\n"
               "[freezedetect @ 0x2] lavfi.freezedetect.freeze_duration: 2\n"
               "[freezedetect @ 0x2] lavfi.freezedetect.freeze_end: 3\n"
               "[freezedetect @ 0x2] lavfi.freezedetect.freeze_start: 4.25\n")
        blacks, freezes = Q.parse_events(log, 5.0)
        self.assertEqual(blacks, [(0.0, 0.5)])
        self.assertEqual(freezes, [(1.0, 2.0), (4.25, 0.75)])     # le dernier figé dure jusqu'à la fin

    def test_coupes_prevues(self):
        segs = [{"f0": 0, "f1": 100}, {"f0": 100, "f1": 200, "xout": 8}, {"f0": 200, "f1": 320, "xin": 8},
                {"f0": 320, "f1": 400}]
        self.assertEqual(Q.planned_cuts(segs), [100 / FPS, 320 / FPS])   # pas de coupe franche sous un fondu

    def test_ssim_et_uniforme(self):
        rng = np.random.default_rng(1)
        a = rng.random((60, 104)).astype(np.float32)
        self.assertAlmostEqual(Q.ssim(a, a), 1.0, places=6)
        self.assertLess(Q.ssim(a, 1 - a), 0.0)
        smooth = np.tile(np.linspace(0, 1, 104, dtype=np.float32), (60, 1))
        self.assertGreater(Q.ssim(smooth, np.clip(smooth + 0.02, 0, 1)), 0.9)
        self.assertTrue(Q._uniform({"mean": 0.02, "std": 0.2}, Q.SHOT_LIMITS))
        self.assertTrue(Q._uniform({"mean": 0.5, "std": 0.01}, Q.SHOT_LIMITS))
        self.assertFalse(Q._uniform({"mean": 0.5, "std": 0.2}, Q.SHOT_LIMITS))

    def test_ordre_des_boites_mp4(self):
        p = os.path.join(TMP, "boites.mp4")
        with open(p, "wb") as f:
            f.write(struct.pack(">I4s", 16, b"ftyp") + b"isom\x00\x00\x02\x00")
            f.write(struct.pack(">I4s", 8, b"moov"))
            f.write(struct.pack(">I4sQ", 1, b"mdat", 20) + b"abcd")      # taille sur 64 bits
            f.write(struct.pack(">I4s", 0, b"free"))                      # jusqu'à la fin du fichier
        self.assertEqual(Q.top_atoms(p), ["ftyp", "moov", "mdat", "free"])

    def test_resume_pour_result_json(self):
        final = {"pass": False, "issues": ["durée vidéo 9 s au lieu de 10 s"], "warnings": ["coupes 1/2"],
                 "video": {"duration": "9.0"}}
        shots = {3: {"pass": True, "problems": [], "suspect": [], "frames": 161, "motion_ydif": 2.0,
                     "frozen_s": 0, "black_s": 0, "ssim_first_last": 0.7, "cuts": [], "width": 832}}
        r = Q.summarize(final, shots, warnings=["plan 3 refait"])
        self.assertEqual(r["verdict"], {"pass": False, "issues": ["durée vidéo 9 s au lieu de 10 s"],
                                        "warnings": ["plan 3 refait", "coupes 1/2"]})
        self.assertEqual(r["signal"], {"duration_s": 9.0})
        self.assertEqual(set(r["shots"]["3"]), {"pass", "problems", "suspect", "frames", "motion_ydif", "frozen_s",
                                                "black_s", "ssim_first_last"})
        self.assertTrue(Q.summarize(duration_s=12.5)["verdict"]["pass"])


# ---------------------------------------------------------------- E7 : plans et images clés


class TestPlan(unittest.TestCase):
    def test_bon_plan(self):
        r = Q.check_shot(SHOT["bon"], 161)
        self.assertTrue(r["pass"], r)
        self.assertEqual((r["frames"], r["expected"], r["fps"], r["cuts"], r["cut_inside"]), (161, 161, 32.0, [], False))
        self.assertGreater(r["motion_ydif"], Q.SHOT_LIMITS["motion"])
        self.assertEqual((r["black_s"], r["frozen_s"]), (0, 0))
        self.assertGreater(r["ssim_first_last"], 0.15)

    def test_nombre_d_images_strict(self):
        r = Q.check_shot(SHOT["bon"], 160)
        self.assertFalse(r["pass"])
        self.assertIn("161 images au lieu de 160", r["problems"])

    def test_plan_fige(self):
        r = Q.check_shot(SHOT["fige"], 161)
        self.assertFalse(r["pass"])
        self.assertGreater(r["frozen_s"], 4.0)
        self.assertLess(r["motion_ydif"], Q.SHOT_LIMITS["motion"])
        self.assertTrue(any(p.startswith("image figée") for p in r["problems"]))
        self.assertTrue(any(p.startswith("presque aucun mouvement") for p in r["problems"]))

    def test_plan_noir(self):
        r = Q.check_shot(SHOT["noir"], 161)
        self.assertGreater(r["black_s"], 4.5)
        self.assertTrue(any("images noires" in p for p in r["problems"]))
        self.assertTrue(any(p.startswith("image uniforme") for p in r["problems"]))

    def test_coupe_dans_le_plan(self):
        r = Q.check_shot(SHOT["coupe"], 161)
        self.assertEqual(r["problems"], [])
        self.assertTrue(r["cut_inside"])
        self.assertFalse(r["pass"])
        self.assertEqual(len(r["cuts"]), 1)
        self.assertAlmostEqual(r["cuts"][0], 80 / FPS, delta=2 / FPS)

    def test_transformation_progressive(self):
        r = Q.check_shot(SHOT["morphose"], 161)
        self.assertEqual((r["problems"], r["cut_inside"]), ([], False))
        self.assertLess(r["ssim_first_last"], 0.15)
        self.assertTrue(any(s.startswith("transformation progressive") for s in r["suspect"]))
        self.assertTrue(Q.check_shot(SHOT["morphose"], 161, camera="orbit_left")["pass"])   # orbite : permis

    def test_images_cles(self):
        out = {}
        for name, src in (("noire", "color=c=black:s=208x120"), ("grise", "color=c=0x808080:s=208x120"),
                          ("mire", "testsrc2=s=208x120")):
            p = os.path.join(TMP, f"cle_{name}.png")
            ff("-f", "lavfi", "-i", src, "-frames:v", "1", "-update", "1", p)
            out[name] = Q.check_keyframe(p)
        self.assertFalse(out["noire"]["pass"])
        self.assertTrue(any("luminance moyenne" in p for p in out["noire"]["problems"]))
        self.assertFalse(out["grise"]["pass"])
        self.assertTrue(any("presque unie" in p for p in out["grise"]["problems"]))
        self.assertTrue(out["mire"]["pass"], out["mire"])


# ---------------------------------------------------------------- E9 : clip final


class TestClipFinal(unittest.TestCase):
    def check(self, clip, **kw):
        args = dict(W=320, H=180)
        args.update(kw)
        return Q.check_final(clip, FINAL["song"], FINAL["duration"], FPS, FINAL["frames"], FINAL["cuts"], **args)

    def test_clip_conforme(self):
        r = self.check(FINAL["clip"])
        self.assertTrue(r["pass"], r["issues"])
        self.assertEqual(r["warnings"], [])
        self.assertEqual((r["cuts_planned"], r["cuts_detected_on_plan"], r["cuts_stray"]), (2, 2, []))
        self.assertLess(abs(r["av_offset_ms"]), 1000 / FPS / 2)
        self.assertGreater(r["av_peak"], 0.9)
        self.assertEqual(r["atoms"][:2], ["ftyp", "moov"])
        self.assertEqual((r["video"]["codec_name"], r["video"]["pix_fmt"], r["audio"]["codec_name"]),
                         ("h264", "yuv420p", "aac"))
        self.assertLess(r["size_mb"], 5)

    def test_sans_faststart(self):
        p = os.path.join(TMP, "sans_faststart.mp4")
        ff("-i", FINAL["clip"], "-c", "copy", p)
        r = self.check(p)
        self.assertFalse(r["pass"])
        self.assertEqual(len(r["issues"]), 1)
        self.assertTrue(r["issues"][0].startswith("pas de faststart"))

    def test_audio_decale_de_100_ms(self):
        p = os.path.join(TMP, "decale.mp4")
        ff("-i", FINAL["clip"], "-i", FINAL["song"], "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af",
           "adelay=100:all=1", "-t", "15", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", p)
        r = self.check(p)
        self.assertFalse(r["pass"])
        self.assertAlmostEqual(r["av_offset_ms"], 100, delta=2)
        self.assertTrue(any(i.startswith("audio décalé de 100 ms") for i in r["issues"]))

    def test_clip_tronque_et_mauvaise_taille(self):
        p = os.path.join(TMP, "tronque.mp4")
        ff("-i", FINAL["clip"], "-c", "copy", "-t", "14", "-movflags", "+faststart", p)
        r = self.check(p, W=1280, H=720)
        self.assertFalse(r["pass"])
        text = " | ".join(r["issues"])
        for part in ("durée vidéo", "durée audio", "images au lieu de 480", "taille 320x180 au lieu de 1280x720"):
            self.assertIn(part, text)
        self.assertFalse(Q.remux_fixable(r["issues"]))  # image tronquée : réencodage nécessaire

    def test_controle_allege(self):
        """Version sans paroles (content False) : en-têtes, durées, nombre d'images de l'en-tête, faststart ; ni
        décalage audio ni détection des coupes, noirs et figés."""
        r = self.check(FINAL["clip"], content=False)
        self.assertTrue(r["pass"], r["issues"])
        self.assertTrue(r["light"])
        self.assertIsNone(r["av_offset_ms"])
        p = os.path.join(TMP, "tronque_leger.mp4")
        ff("-i", FINAL["clip"], "-c", "copy", "-t", "14", "-movflags", "+faststart", p)
        r = self.check(p, content=False)
        self.assertFalse(r["pass"])
        self.assertTrue(any("images au lieu de 480" in i for i in r["issues"]), r["issues"])

    def test_remux_repare_audio_et_faststart(self):
        """Contrôles finaux en échec sur l'audio ou le faststart seulement : montage.remux (image copiée, audio
        refait depuis la chanson, faststart) suffit, sans réencoder l'image."""
        self.assertFalse(Q.remux_fixable([]))
        self.assertTrue(Q.remux_fixable(["pas de faststart (['ftyp', 'mdat', 'moov'])", "audio décalé de 100 ms"]))
        self.assertFalse(Q.remux_fixable(["audio décalé de 100 ms", "471 images au lieu de 480"]))
        bad = os.path.join(TMP, "a_reparer.mp4")
        ff("-i", FINAL["clip"], "-i", FINAL["song"], "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af",
           "adelay=100:all=1", "-t", "15", "-c:a", "aac", "-b:a", "192k", bad)  # décalé et sans faststart
        r = self.check(bad)
        self.assertFalse(r["pass"])
        self.assertTrue(Q.remux_fixable(r["issues"]), r["issues"])
        fixed = montage.remux(bad, FINAL["song"], bad, title="Essai")  # en place, comme le pipeline
        r = self.check(fixed)
        self.assertTrue(r["pass"], r["issues"])
        self.assertLess(abs(r["av_offset_ms"]), 1000 / FPS / 2)
        self.assertFalse(os.path.exists(bad + ".part.mp4"))


# ---------------------------------------------------------------- planches


class TestPlanches(unittest.TestCase):
    def test_planche_d_images(self):
        dst = os.path.join(TMP, "planches", "planche.png")
        Q.contact_sheet(FINAL["clip"], [0, 100, 200, 300, 400], dst, cols=3, width=160)
        self.assertEqual(dims(dst), (496, 192))        # 3 x 2 vignettes de 160x90, marges 4, intervalles 4
        segs = [{"f0": 0, "f1": 160}, {"f0": 160, "f1": 320}, {"f0": 320, "f1": 480}]
        Q.segments_sheet(FINAL["clip"], segs, dst, cols=6, width=160)
        self.assertEqual(dims(dst), (496, 98))
        with self.assertRaises(ValueError):
            Q.contact_sheet(FINAL["clip"], [], dst)

    def test_planche_d_images_de_tailles_differentes(self):
        key = os.path.join(TMP, "cle_planche.png")
        ff("-f", "lavfi", "-i", "testsrc2=s=120x208", "-frames:v", "1", "-update", "1", key)
        dst = os.path.join(TMP, "planche_cles.png")
        Q.image_sheet([key, {"path": FINAL["clip"], "at": 6.0, "label": "plan 3 (refait)"},
                       {"path": SHOT["bon"], "label": "plan 1"}], dst, cols=2, cell=(160, 90))
        self.assertEqual(dims(dst), (332, 192))
        Q.image_sheet([key], dst, cols=6, cell=(160, 90), labels=False)
        self.assertEqual(dims(dst), (168, 98))


if __name__ == "__main__":
    unittest.main()
