"""Montage du clip (pipeline/montage.py) sans GPU ni modèle : plans et chansons synthétiques faits par lavfi
(dégradés animés, bruit rose), au plus 4 plans et 10 s en 320x180 ou 180x320, et un essai 1280x720 de 10 s.
Couvre : PNG -> MP4 à 32 i/s (démultiplexeur image2), fenêtres des créneaux, graphe (fondus, total d'images),
karaoké ASS français et hébreu (sens de lecture vérifié au rendu), traduction, vers coupés en 9:16, deux versions
avec et sans paroles, audio MP3 réencodé une fois ou AAC copié, styles déterministes, filtres absents, montage par
morceaux identique au montage direct, affiche.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import montage as M  # noqa: E402

FPS = M.FPS_OUT
HAS_FONTTOOLS = importlib.util.find_spec("fontTools") is not None
_quiet = mock.patch.object(M, "log", lambda *a, **k: None)
TMP = None
SHOTS_169, SHOTS_916, SHOTS_HD = {}, {}, {}
SONGS = {}

# Exemples fictifs (aucun contenu personnel).
FR_WORDS = "Joyeux anniversaire petite étoile".split()
FR_WORDS_2 = "On danse sous les lampions dorés".split()
HE_WORDS = "יום הולדת שמח לך".split()


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args], check=True,
                   stdin=subprocess.DEVNULL)


def make_shot(path, w, h, i, frames=161):
    """Plan factice : dégradé animé (calculé en petit puis agrandi, plus rapide) et carré blanc qui traverse l'image,
    32 i/s, H.264 non marqué (comme encode_frames)."""
    gw, gh = min(w, 208), min(h, 208)
    ff("-f", "lavfi", "-i", f"gradients=s={gw}x{gh}:r={FPS}:seed={1000 + 7 * i}:nb_colors=3:type={i % 4}:speed=0.03",
       "-frames:v", str(frames), "-vf",
       f"scale={w}:{h}:flags=bilinear,"
       f"drawbox=x='mod(t*{w // 2},{w})':y={h * 2 // 3}:w={w // 10}:h={h // 10}:color=white:t=fill",
       "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-pix_fmt", "yuv420p", path)
    return path


def make_song(stem, seconds, kind):
    """Bruit rose stéréo : MP3 (+ WAV décodé du MP3, fichier sans perte) ou AAC-LC en M4A."""
    if kind == "mp3":
        mp3, wav = f"{stem}.mp3", f"{stem}.wav"
        ff("-f", "lavfi", "-i", f"anoisesrc=d={seconds}:c=pink:r=44100:a=0.3", "-ac", "2", "-c:a", "libmp3lame",
           "-b:a", "192k", mp3)
        ff("-i", mp3, "-c:a", "pcm_s16le", wav)
        return {"song": mp3, "lossless": wav, "duration": M.audio_duration_exact(wav)}
    m4a = f"{stem}.m4a"
    ff("-f", "lavfi", "-i", f"anoisesrc=d={seconds}:c=pink:r=44100:a=0.3", "-ac", "2", "-c:a", "aac", "-b:a", "160k",
       m4a)
    return {"song": m4a, "lossless": None, "duration": M.audio_duration_exact(m4a)}


def setUpModule():
    global TMP
    _quiet.start()
    TMP = tempfile.mkdtemp(prefix="vocalia_montage_")
    for i in range(4):
        SHOTS_169[i] = make_shot(os.path.join(TMP, f"plan169_{i}.mp4"), 208, 120, i)
    for i in range(3):
        SHOTS_916[i] = make_shot(os.path.join(TMP, f"plan916_{i}.mp4"), 120, 208, i + 4)
    for i in range(2):
        SHOTS_HD[i] = make_shot(os.path.join(TMP, f"planhd_{i}.mp4"), 832, 480, i + 8)
    SONGS["mp3"] = make_song(os.path.join(TMP, "chanson10"), 10, "mp3")
    SONGS["aac"] = make_song(os.path.join(TMP, "chanson8"), 8, "aac")


def tearDownModule():
    _quiet.stop()
    if TMP:
        shutil.rmtree(TMP, ignore_errors=True)


def make_segs(total, lengths, fades=(), shots=None, var=None, window=None):
    """Créneaux au format 3.4 : longueurs (la dernière complète le total), fondus de 2 x 8 images avant les créneaux
    `fades`."""
    lengths = list(lengths) + [total - sum(lengths)]
    segs, f0 = [], 0
    for k, n in enumerate(lengths):
        segs.append({"k": k, "f0": f0, "f1": f0 + n, "xin": 0, "xout": 0, "shot": (shots or range(99))[k],
                     "var": (var or {}).get(k, "original"), "window": (window or {}).get(k, "debut"),
                     "section": f"s{k}"})
        f0 += n
    for k in fades:
        segs[k - 1]["xout"] = segs[k]["xin"] = 8
    for s in segs:
        s["need"] = s["f1"] - s["f0"] + s["xin"] + s["xout"]
    return segs


def words_at(words, t0, step=0.5, dur=0.4):
    return [{"w": w, "s": round(t0 + step * i, 3), "e": round(t0 + step * i + dur, 3)} for i, w in enumerate(words)]


def frame_rgb(path, t, w, h):
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True)
    return np.frombuffer(p.stdout, np.uint8).reshape(h, w, 3).astype(int)


def frame_yuv(path, t, w, h):
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"], check=True, capture_output=True)
    a = np.frombuffer(p.stdout, np.uint8).astype(int)
    return a[: w * h].reshape(h, w), a[w * h: w * h * 5 // 4], a[w * h * 5 // 4:]


def stream_md5(path, kind):
    args = ["-map", "0:a:0", "-c", "copy"] if kind == "a-copy" else ["-map", "0:v:0"]
    out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, *args, "-f", "md5", "-"], check=True,
                         capture_output=True, text=True).stdout
    return out.strip()


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def ass_events(path):
    out = []
    for line in read(path).splitlines():
        if line.startswith("Dialogue:"):
            f = line.split(",", 9)
            out.append({"layer": int(f[0].split()[1]), "start": _t(f[1]), "end": _t(f[2]), "style": f[3],
                        "margin_v": int(f[7]), "text": f[9]})
    return out


def _t(s):
    h, m, rest = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


# ---------------------------------------------------------------- calculs sans ffmpeg


class TestCalculs(unittest.TestCase):
    def test_recadrage_vrai_16_9_et_9_16(self):
        f = M.crop_scale("original", 832, 480, 1280, 720)
        self.assertEqual(f[0], "crop=832:468:0:6")
        self.assertTrue(f[1].startswith("scale=1280:720:flags=lanczos:in_color_matrix=bt601:out_color_matrix=bt709"))
        self.assertEqual(M.crop_scale("original", 480, 832, 720, 1280)[0], "crop=468:832:6:0")
        self.assertEqual(len(M.crop_scale("original", 832, 480, 832, 480)), 1)   # natif : pas de recadrage
        f = M.crop_scale("miroir+recadrage", 832, 480, 1280, 720)
        self.assertEqual(f[0], "hflip")
        self.assertEqual(f[1], "crop=714:402:58:46")
        self.assertEqual(M.crop_scale("recadrage", 832, 480, 1280, 720)[0], "crop=714:402:58:26")
        with self.assertRaises(ValueError):
            M.crop_scale("zoom anime", 832, 480, 1280, 720)

    def test_plafond_de_debit_et_definition(self):
        self.assertEqual(M.video_bitrate_cap(180, 1280, 720), 2394)       # 3 min en 720p
        self.assertEqual(M.video_bitrate_cap(480, 1280, 720), 778)        # import de 8 min
        self.assertEqual(M.video_bitrate_cap(30, 1280, 720), 3500)
        self.assertEqual(M.video_bitrate_cap(30, 832, 480), 1800)
        self.assertEqual(M.video_bitrate_cap(3000, 832, 480), 500)
        self.assertEqual(M.output_size("16:9", 180), (1280, 720))
        self.assertEqual(M.output_size("9:16", 180), (720, 1280))
        self.assertEqual(M.output_size("16:9", 480), (832, 480))
        self.assertEqual(M.output_size("9:16", 480), (480, 832))

    def test_echappement_des_options(self):
        self.assertEqual(M.fesc("/a/b.ass"), "/a/b.ass")
        self.assertEqual(M.fesc("a:b"), r"a\\:b")
        self.assertEqual(M.fesc("x,y[z];"), r"x\,y\[z\]\;")
        self.assertEqual(M.fesc("l'a"), r"l\\\'a")

    def test_fenetres_des_creneaux(self):
        media = {"0": {"path": "a.mp4", "frames": 161, "width": 832, "height": 480, "fps": 32},
                 1: {"path": "b.mp4", "frames": 161, "width": 832, "height": 480}}
        trop = make_segs(300, [140], fades=(1,), shots=[0, 1], window={1: "fin"})   # 160 + 8 = 168 > 161
        with self.assertRaises(ValueError):                                      # jamais d'étirement
            M.windows(trop, media)
        ok = make_segs(290, [140], fades=(1,), shots=[0, 1], window={1: "fin"})     # 150 + 8 = 158
        e = M.windows(ok, media)
        self.assertEqual((e[0]["path"], e[0]["src0"], e[0]["src1"], e[0]["need"]), ("a.mp4", 0, 148, 148))
        self.assertEqual((e[1]["src0"], e[1]["src1"], e[1]["iw"], e[1]["ih"]), (3, 161, 832, 480))
        with self.assertRaises(ValueError):                                      # besoin incohérent
            M.windows([dict(ok[0], need=99)], media)
        with self.assertRaises(ValueError):                                      # plan pas encore à 32 i/s
            M.windows(ok, {0: dict(media["0"], fps=16), 1: media[1]})
        with self.assertRaises(KeyError):
            M.windows(ok, {0: media["0"]})
        self.assertEqual(len(M.windows(ok, [media["0"], media[1]])), 2)

    def test_graphe_fondus_et_total(self):
        dims = {"iw": 832, "ih": 480}
        segs = make_segs(600, [120, 130, 150, 100], fades=(2, 4), shots=[0, 1, 2, 3, 0])
        entries = [dict(s, path=f"p{s['shot']}.mp4", src0=0, src1=s["need"], **dims) for s in segs]
        inputs, graph, label, n = M.build_graph(entries, FPS, 1280, 720, total_frames=600, ass_path="/x/k.ass",
                                                fonts_dir="/x/fonts", style_post=M.style_filter("retro"))
        self.assertEqual((len(inputs), label, n), (5, "vout", 600))
        offs = [float(x) for x in re.findall(r"offset=([\d.]+)", graph)]
        # groupes [0, 1] (258 images avec la rallonge), [2, 3] puis [4] : offset = (L_acc - 16) / 32
        self.assertAlmostEqual(offs[0], (120 + 138 - 16) / FPS, places=5)
        self.assertAlmostEqual(offs[1], (120 + 138 + 158 + 108 - 16 - 16) / FPS, places=5)
        self.assertEqual(graph.count("duration=0.500000"), 2)
        self.assertIn("concat=n=1", graph)                         # groupe d'un seul créneau
        self.assertIn("curves=preset=vintage", graph)
        self.assertIn("cas=strength=0.4:planes=1", graph)
        self.assertIn(f"fade=t=out:st={600 / FPS - 0.8:.6f}", graph)
        self.assertIn("ass=filename=/x/k.ass:shaping=complex:fontsdir=/x/fonts", graph)
        self.assertTrue(graph.rstrip().endswith("format=yuv420p[vout]"))
        self.assertLess(graph.index("cas="), graph.index("ass="))   # pas d'accentuation des lettres
        with self.assertRaises(ValueError):
            M.build_graph(entries, FPS, 1280, 720, total_frames=601)
        _, g2, _, n2 = M.build_graph(entries, FPS, 1280, 720, total_frames=600, transition=None)
        self.assertNotIn("xfade", g2)
        self.assertEqual(n2, 600)
        hard = M.hard_cut_windows(entries)
        self.assertEqual(sum(e["src1"] - e["src0"] for e in hard), 600)

    def test_fondu_d_un_seul_cote(self):
        segs = make_segs(300, [150], fades=(1,), shots=[0, 1])
        segs[1]["xin"] = 4
        with self.assertRaises(ValueError):
            M.groups_of(segs)

    def test_morceaux_jamais_au_milieu_d_un_fondu(self):
        segs = make_segs(600, [120, 130, 150, 100], fades=(2, 4), shots=[0, 1, 2, 3, 0])
        self.assertEqual(M.plan_chunks(segs, 2), [[0], [1, 2], [3, 4]])
        self.assertEqual(M.plan_chunks(segs, 64), [[0, 1, 2, 3, 4]])
        chain = make_segs(600, [120, 130, 150, 100], fades=(1, 2, 3, 4), shots=[0, 1, 2, 3, 0])
        self.assertEqual(M.plan_chunks(chain, 2), [[0, 1, 2, 3, 4]])   # fondus partout : un seul morceau
        chunks = M.plan_chunks(make_segs(1200, [100] * 11, shots=list(range(12))), 5)
        self.assertEqual([len(c) for c in chunks], [5, 5, 2])

    def test_texte_affiche(self):
        self.assertEqual(M.display_text("  Café du  matin​ "), "Café du matin")
        self.assertEqual(M.display_text("‏שלום‎"), "שלום")
        self.assertEqual(M.display_text("lʼami"), "l’ami")

    def test_traduction_vers_par_vers(self):
        lyrics = "[verse]\nשנה טובה\nיום הולדת שמח\n"
        trad = "[verse]\nBonne année\nJoyeux anniversaire\n"
        self.assertEqual(M.translation_map(lyrics, trad), {0: "Bonne année", 1: "Joyeux anniversaire"})
        self.assertEqual(M.translation_map(lyrics, "Bonne année"), {})

    def test_noms_des_images_comfyui(self):
        d = os.path.join(TMP, "noms")
        os.makedirs(d, exist_ok=True)
        names = [os.path.join(d, f"plan_{i:05d}_.png") for i in (3, 1, 2)]
        self.assertEqual([os.path.basename(p) for p in M.frame_files(names)],
                         ["plan_00001_.png", "plan_00002_.png", "plan_00003_.png"])
        with self.assertRaises(ValueError):
            M.frame_files([os.path.join(d, "plan_00001_.png"), os.path.join(d, "plan_00003_.png")])
        with self.assertRaises(ValueError):
            M.frame_files([os.path.join(d, "a_00001_.png"), os.path.join(d, "b_00002_.png")])
        with self.assertRaises(ValueError):
            M.frame_files([os.path.join(d, "a_00001_.png"), os.path.join(d, "x.png")])


class TestKaraokeAss(unittest.TestCase):
    def test_francais_balayage_sans_chevauchement(self):
        lines = [{"n": 0, "sweep": True, "words": words_at(FR_WORDS, 2.0)},
                 {"n": 1, "sweep": True, "words": words_at(FR_WORDS_2, 4.2)},
                 {"n": 2, "sweep": True, "words": []}]
        p = os.path.join(TMP, "fr.ass")
        r = M.build_ass(lines, 1280, 720, p)
        self.assertEqual((r["events"], r["verses"], r["parts"], r["translations"]), (2, 2, 2, 0))
        self.assertEqual((r["fontsize"], r["margin_v"]), (54, 43))
        text = read(p)
        self.assertIn("PlayResX: 1280", text)
        self.assertIn("YCbCr Matrix: TV.709", text)
        self.assertIn("Style: Texte,Vocalia Texte,54,&H0047B5FF,&H00ECF6FF,&H0038182B", text)
        ev = ass_events(p)
        self.assertAlmostEqual(ev[0]["start"], 1.4, places=2)                 # 0,6 s avant le premier mot
        self.assertLessEqual(ev[0]["end"], ev[1]["start"])                     # jamais deux vers à la fois
        self.assertLessEqual(ev[0]["end"], 4.2 - 0.05 + 1e-6)
        self.assertIn(r"{\kf40}Joyeux", ev[0]["text"])
        self.assertTrue(ev[0]["text"].startswith(r"{\fad(120,150)}{\k60}"))  # attente de 0,6 s avant le 1er mot
        self.assertNotIn("‏", ev[0]["text"])

    def test_hebreu_k_et_marque_de_direction(self):
        lines = [{"n": 0, "sweep": True, "words": words_at(HE_WORDS, 1.0)}]
        p = os.path.join(TMP, "he.ass")
        M.build_ass(lines, 720, 1280, p, language="he")
        ev = ass_events(p)[0]
        self.assertEqual(ev["style"], "Hebreu")
        self.assertTrue(ev["text"].startswith("‏{"))
        self.assertNotIn(r"\kf", ev["text"])
        self.assertIn(r"{\k40}יום", ev["text"])
        self.assertIn(",-1", [x for x in read(p).splitlines() if x.startswith("Style: Hebreu")][0])
        M.build_ass(lines, 720, 1280, p, language="fr")    # mot hébreu dans une chanson française : U+200E
        self.assertTrue(ass_events(p)[0]["text"].startswith("‎{"))

    def test_vers_sans_balayage_en_creme(self):
        lines = [{"n": 0, "sweep": False, "words": words_at(FR_WORDS, 1.0)}]
        p = os.path.join(TMP, "plat.ass")
        M.build_ass(lines, 1280, 720, p)
        ev = ass_events(p)[0]
        self.assertTrue(ev["text"].startswith(r"{\fad(120,150)\1c&HECF6FF&}Joyeux"))
        self.assertNotIn(r"\k", ev["text"])
        M.build_ass([dict(lines[0], sweep=True)], 1280, 720, p, sweep=False)
        self.assertNotIn(r"\k", ass_events(p)[0]["text"])

    def test_traduction_au_dessus_du_vers(self):
        lines = [{"n": 0, "sweep": True, "words": words_at(HE_WORDS, 1.0)},
                 {"n": 1, "sweep": True, "words": words_at(FR_WORDS, 4.0)}]
        p = os.path.join(TMP, "trad.ass")
        r = M.build_ass(lines, 1280, 720, p, language="he", translation={"0": "Joyeux anniversaire à toi"})
        self.assertEqual(r["translations"], 1)
        ev = ass_events(p)
        tr = [e for e in ev if e["style"] == "Traduction"]
        self.assertEqual(len(tr), 1)
        self.assertEqual(tr[0]["layer"], 1)
        self.assertGreater(tr[0]["margin_v"], r["margin_v"] + r["fontsize"])
        self.assertEqual((tr[0]["start"], tr[0]["end"]), (ev[0]["start"], ev[0]["end"]))

    @unittest.skipUnless(HAS_FONTTOOLS, "fontTools absent : mesure des largeurs approchée")
    def test_vers_trop_long_coupe_en_9_16(self):
        long_verse = ("Sous les lampions dorés de la place on danse encore jusqu'au matin "
                      "et la musique nous emporte loin").split()
        lines = [{"n": 0, "sweep": True, "words": words_at(long_verse, 1.0, step=0.3, dur=0.25)},
                 {"n": 1, "sweep": True, "words": words_at(FR_WORDS, 8.0)}]
        p = os.path.join(TMP, "long.ass")
        r = M.build_ass(lines, 720, 1280, p)
        self.assertEqual((r["fontsize"], r["margin_v"]), (61, 256))
        self.assertEqual(r["verses"], 2)
        self.assertGreater(r["parts"], 2)
        ev = ass_events(p)
        for a, b in zip(ev, ev[1:]):
            self.assertLessEqual(a["end"], b["start"])
        joined = " ".join(re.sub(r"\{[^}]*\}", "", e["text"]) for e in ev[:-1])
        self.assertEqual(joined.split(), long_verse)
        self.assertLess(M.build_ass(lines, 1280, 720, p)["parts"], r["parts"])   # lignes plus longues en 16:9

    @unittest.skipUnless(HAS_FONTTOOLS, "fontTools absent : contrôle des glyphes impossible")
    def test_glyphes_des_polices(self):
        fr = [{"words": [{"w": w} for w in "Œuvre à l’été, ça va ? « Oui » — déjà !".split()]}]
        self.assertEqual(M.glyph_coverage(fr), [])
        he = [{"words": [{"w": w} for w in "חֲנֻכָּה שמח Shalom".split()]}]
        self.assertEqual(M.glyph_coverage(he), [])
        # emoji, sélecteur de variante, symbole : retirés du texte affiché, le karaoké reste ; ligature : NFKC
        self.assertEqual(M.glyph_coverage([{"words": [{"w": "fête\U0001F389"}, {"w": "\u2764\ufe0f"}]}]), [])
        self.assertEqual(M.glyph_coverage([{"words": [{"w": "\ufb01n"}, {"w": "\ufb02eur"}]}]), [])
        self.assertEqual(M.glyph_coverage(fr, translation={0: "Привет"}), sorted(set("Привет")))
        cmap = M._cmap(M.font_files()["Texte"])
        self.assertEqual(M.renderable("Joyeux anniversaire \U0001F382 \ufb01n\u00a0!", cmap), "Joyeux anniversaire fin\u00a0!")
        lines = [{"n": 0, "sweep": True, "words": words_at(["Bonne", "f\u00eate", "\U0001F382", "\ufb01nale"], 1.0)}]
        p = os.path.join(TMP, "emoji.ass")
        r = M.build_ass(lines, 640, 360, p)
        txt = read(p)
        self.assertEqual(r["events"], 1)
        self.assertNotIn("\U0001F382", txt)
        self.assertIn("finale", txt)

    def test_titre_de_l_affiche(self):
        self.assertEqual(M.poster_title("La fête au jardin"), "La fête au jardin")
        long_fr = "Une très longue chanson pour la fête du village avec tous les amis réunis au bord de la mer ce soir"
        t = M.poster_title(long_fr)
        self.assertTrue(t.endswith("…") and len(t) <= 91)
        self.assertTrue(long_fr.startswith(t[:-1]) and long_fr[len(t) - 1] == " ", "coupé à une espace")
        he = "שָׁלוֹם" * 20                                 # sans espace : jamais entre une lettre et son niqqud
        t = M.poster_title(he)
        self.assertTrue(t.endswith("…") and he.startswith(t[:-1]))
        self.assertFalse(M.unicodedata.combining(he[len(t) - 1]))

    @unittest.skipUnless(HAS_FONTTOOLS, "fontTools absent : mesure impossible")
    def test_largeur_comme_libass(self):
        """Largeur estimée (text_width) contre l'encre d'un rendu libass réel, à ±5 % (largeur de l'encre : un peu
        sous la somme des avances, à cause des approches de la première et de la dernière lettre)."""
        W, H, fs = 1280, 360, 54
        for key, text in (("Texte", "Le vent se lève sur le vieux port"), ("Titre", "Bon voyage petit bateau"),
                          ("Hebreu", "חג חנוכה שמח לכולם")):
            p = os.path.join(TMP, f"largeur_{key}.ass")
            style = (f"Style: S,{M.FAMILIES[key]},{fs},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,"
                     f"0,0,1,0,0,5,0,0,0,{-1 if key == 'Hebreu' else 1}")
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(M.ass_header(W, H, [style]) +
                                  [f"Dialogue: 0,0:00:00.00,0:00:01.00,S,,0,0,0,,{text}"]) + "\n")
            out = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:d=0.1",
                 "-vf", f"ass=filename={M.fesc(p)}:fontsdir={M.fesc(M.FONTS_DIR)}:shaping=complex,format=gray",
                 "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], check=True, capture_output=True).stdout
            img = np.frombuffer(out, np.uint8).reshape(H, W)
            cols = np.where(img.max(axis=0) > 40)[0]
            ink = cols[-1] - cols[0] + 1
            est = M.text_width(text, fs, M.font_files()[key])
            self.assertLess(abs(est / ink - 1), 0.05, f"{key} : estimé {est:.0f} px, rendu {ink} px")


# ---------------------------------------------------------------- ffmpeg


class TestRenduKaraoke(unittest.TestCase):
    """Rendu libass réel sur un fond prune : le chanté (abricot) est à droite du reste (crème) pour l'hébreu, à
    gauche pour le français."""

    def render(self, lines, t, language):
        W, H = 640, 360
        p = os.path.join(TMP, f"rendu_{language}.ass")
        M.build_ass(lines, W, H, p, language=language)
        out = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x2B1838:s={W}x{H}:r={FPS}:d=8",
             "-vf", f"ass=filename={M.fesc(p)}:fontsdir={M.fesc(M.FONTS_DIR)}:shaping=complex,format=rgb24",
             "-ss", f"{t:.3f}", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True, capture_output=True).stdout
        img = np.frombuffer(out, np.uint8).reshape(H, W, 3).astype(int)
        r, g, b = img[..., 0], img[..., 1], img[..., 2]
        apricot = (r > 200) & (g > 140) & (g < 215) & (b < 130)
        cream = (r > 220) & (g > 225) & (b > 200)
        self.assertGreater(apricot.sum(), 30)
        self.assertGreater(cream.sum(), 30)
        xs = np.arange(W)[None, :].repeat(H, 0)
        return xs[apricot].mean(), xs[cream].mean()

    def test_sens_de_lecture(self):
        lines = [{"n": 0, "sweep": True, "words": words_at(HE_WORDS, 1.0)},
                 {"n": 1, "sweep": True, "words": words_at(FR_WORDS, 4.0)}]
        a, c = self.render(lines, 1.75, "he")
        self.assertGreater(a, c + 20, "hébreu : le début chanté doit être à droite")
        a, c = self.render(lines, 4.75, "he")
        self.assertLess(a, c - 20, "français : le début chanté doit être à gauche")


class TestPlans(unittest.TestCase):
    def test_png_vers_mp4_161_images(self):
        d = os.path.join(TMP, "png")
        os.makedirs(d, exist_ok=True)
        ff("-f", "lavfi", "-i", f"testsrc2=s=208x120:r={FPS}", "-frames:v", "161", os.path.join(d, "plan_%05d_.png"))
        files = [os.path.join(d, f) for f in os.listdir(d)]
        info = M.encode_frames(files, os.path.join(TMP, "png_plan.mp4"), expected=161)
        self.assertEqual((info["frames"], info["fps"], info["width"], info["pix_fmt"]), (161, 32.0, 208, "yuv420p"))
        self.assertAlmostEqual(info["duration_s"], 161 / FPS, places=2)
        self.assertEqual(M.encode_frames(os.path.join(d, "plan"), os.path.join(TMP, "png_plan2.mp4"))["frames"], 161)
        with self.assertRaises(RuntimeError):
            M.encode_frames(files, os.path.join(TMP, "png_plan3.mp4"), expected=160)
        os.remove(os.path.join(d, "plan_00080_.png"))
        with self.assertRaises(ValueError):
            M.encode_frames(os.path.join(d, "plan"), os.path.join(TMP, "png_plan4.mp4"))
        self.assertEqual([x for x in os.listdir(TMP) if x.startswith("seq_")], [])   # dossier de liens retiré


class TestMontage(unittest.TestCase):
    def test_16_9_karaoke_francais_mp3(self):
        s = SONGS["mp3"]
        total = round(s["duration"] * FPS)
        segs = make_segs(total, [90, 80, 80], fades=(2,), shots=[0, 1, 2, 0],
                         var={3: "miroir+recadrage"}, window={3: "fin"})
        entries = M.windows(segs, SHOTS_169)
        odd = os.path.join(TMP, "k, a:b'[c]")          # chemin avec les caractères à échapper
        os.makedirs(odd, exist_ok=True)
        ass = os.path.join(odd, "karaoke.ass")
        lines = [{"n": 0, "sweep": True, "words": words_at(FR_WORDS, 1.5)},
                 {"n": 1, "sweep": True, "words": words_at(FR_WORDS_2, 5.0)}]
        M.build_ass(lines, 320, 180, ass, translation={1: "Sous les lampions"})
        res = M.make_videos(entries, s["song"], os.path.join(TMP, "fr"), 320, 180, ass_path=ass, title="Essai",
                            lossless=s["lossless"], style_post=M.style_filter("retro"), preset="ultrafast")
        self.assertEqual((res["frames"], res["audio"], res["staged"]), (total, "aac", False))
        self.assertEqual(res["maxrate_kbps"], 1800)
        for key in ("video", "video_plain"):
            info = M.probe_video(res[key])
            self.assertEqual((info["frames"], info["width"], info["height"], info["codec"], info["pix_fmt"]),
                             (total, 320, 180, "h264", "yuv420p"))
            a = M.probe_audio(res[key])
            self.assertEqual((a["codec"], a["profile"], a["channels"]), ("aac", "LC", 2))
            self.assertAlmostEqual(M.audio_duration_exact(res[key]), s["duration"], delta=0.05)
        self.assertEqual(os.path.basename(res["video_plain"]), "clip_sans_paroles.mp4")
        diff = np.abs(frame_rgb(res["video"], 2.5, 320, 180) - frame_rgb(res["video_plain"], 2.5, 320, 180))
        rows = diff.mean(axis=(1, 2))
        self.assertGreater(rows[120:].max(), 3 * rows[:60].max() + 5,
                           f"karaoké invisible (bas {rows[120:].max():.1f}, haut {rows[:60].max():.1f})")
        tags = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title:stream=color_space",
                               "-of", "default=nw=1", res["video"]], capture_output=True, text=True).stdout
        self.assertIn("TAG:title=Essai", tags)
        self.assertIn("color_space=bt709", tags)

    def test_9_16_karaoke_hebreu_aac_copie(self):
        s = SONGS["aac"]
        total = round(s["duration"] * FPS)
        segs = make_segs(total, [90, 80], fades=(2,), shots=[0, 1, 2])
        entries = M.windows(segs, SHOTS_916)
        ass = os.path.join(TMP, "he_916.ass")
        M.build_ass([{"n": 0, "sweep": True, "words": words_at(HE_WORDS, 1.5)}], 180, 320, ass, language="he")
        res = M.make_videos(entries, s["song"], os.path.join(TMP, "he"), 180, 320, ass_path=ass,
                            title="יום הולדת", preset="ultrafast")
        self.assertEqual(res["audio"], "copy")
        for key in ("video", "video_plain"):
            info = M.probe_video(res[key])
            self.assertEqual((info["frames"], info["width"], info["height"]), (total, 180, 320))
            self.assertEqual(stream_md5(res[key], "a-copy"), stream_md5(s["song"], "a-copy"))   # audio intact
        self.assertNotEqual(stream_md5(res["video"], "v"), stream_md5(res["video_plain"], "v"))

    def test_sans_karaoke_noir_et_blanc_filtres_absents(self):
        s = SONGS["aac"]
        total = round(s["duration"] * FPS)
        segs = make_segs(total, [90, 80], fades=(1,), shots=[0, 1, 2])
        entries = M.windows(segs, SHOTS_169)
        res = M.make_videos(entries, s["song"], os.path.join(TMP, "nb"), 320, 180,
                            style_post=M.style_filter("cinema"), preset="ultrafast",
                            probe={"missing": ["xfade", "cas"], "libass": True})
        self.assertIsNone(res["video_plain"])
        self.assertIn("xfade absent : coupes franches", res["notes"])
        self.assertIn("cas absent : unsharp", res["notes"])
        self.assertEqual(M.probe_video(res["video"])["frames"], total)
        for t in (1.0, 6.0):
            _, u, v = frame_yuv(res["video"], t, 320, 180)
            self.assertLessEqual(max(np.abs(u - 128).max(), np.abs(v - 128).max()), 2)   # noir et blanc exact
        self.assertIsNone(M._degrade({"missing": [], "libass": False}, "k.ass", "", 0.4, "fade")[0])

    def test_morceaux_identiques_au_montage_direct(self):
        s = SONGS["aac"]
        total = round(s["duration"] * FPS)
        segs = make_segs(total, [70, 60, 70], fades=(2,), shots=[0, 1, 2, 3])
        entries = M.windows(segs, SHOTS_169)
        kw = dict(preset="ultrafast", style_post=M.style_filter("retro"))
        direct = M.make_videos(entries, s["song"], os.path.join(TMP, "direct"), 320, 180, **kw)
        staged = M.make_videos(entries, s["song"], os.path.join(TMP, "morceaux"), 320, 180, staged=True,
                               max_inputs=2, workdir=TMP, **kw)
        self.assertEqual((direct["staged"], staged["staged"], staged["chunks"]), (False, True, 3))
        self.assertEqual(stream_md5(direct["video"], "v"), stream_md5(staged["video"], "v"))
        self.assertEqual(stream_md5(direct["video"], "a-copy"), stream_md5(staged["video"], "a-copy"))
        self.assertEqual([x for x in os.listdir(TMP) if x.startswith("montage_")], [])   # morceaux effacés

    def test_720p_depuis_plans_832x480(self):
        s = SONGS["mp3"]
        total = round(s["duration"] * FPS)
        segs = make_segs(total, [110, 100], fades=(1,), shots=[0, 1, 0], var={2: "recadrage"}, window={2: "fin"})
        entries = M.windows(segs, SHOTS_HD)
        inputs, graph, _, _ = M.build_graph(entries, FPS, 1280, 720, total_frames=total)
        self.assertIn("crop=832:468:0:6,scale=1280:720", graph)
        res = M.make_videos(entries, s["song"], os.path.join(TMP, "hd"), 1280, 720, lossless=s["lossless"],
                            preset="ultrafast", names=("clip_hd.mp4", "inutile.mp4"))
        self.assertEqual(res["maxrate_kbps"], 3500)
        info = M.probe_video(res["video"])
        self.assertEqual((info["frames"], info["width"], info["height"]), (total, 1280, 720))
        self.assertEqual(os.path.basename(res["video"]), "clip_hd.mp4")
        self.assertLess(res["size_bytes"], 60e6)


class TestAudioEtAffiche(unittest.TestCase):
    def test_choix_audio(self):
        mp3, m4a = SONGS["mp3"], SONGS["aac"]
        p = M.audio_plan(mp3["song"], mp3["lossless"])
        self.assertEqual((p["copy"], p["path"], p["kbps"]), (False, mp3["lossless"], 192))
        self.assertEqual(p["args"], ["-c:a", "aac", "-b:a", "192k", "-ac", "2"])
        p = M.audio_plan(m4a["song"])
        self.assertEqual((p["copy"], p["args"]), (True, ["-c:a", "copy"]))
        self.assertTrue(150 <= p["kbps"] <= 175)
        self.assertFalse(M.audio_plan(m4a["song"], force_aac=True)["copy"])
        with self.assertRaises(ValueError):
            M.audio_plan(SHOTS_169[0])

    def test_affiches(self):
        key = os.path.join(TMP, "cle.png")
        ff("-i", SHOTS_HD[0], "-frames:v", "1", "-update", "1", key)
        for i, (title, lang, W, H) in enumerate([("La fête au jardin", "fr", 1280, 720),
                                                 ("יום הולדת שמח", "he", 720, 1280),
                                                 ("Chanson d’été — Ÿvette & Zoë", "fr", 640, 360)]):
            dst = os.path.join(TMP, f"affiche_{i}.jpg")
            M.build_poster(key, title, W, H, None, dst, TMP, language=lang)
            info = M.probe_video(dst, count=False)
            self.assertEqual((info["width"], info["height"], info["codec"]), (W, H, "mjpeg"))
        ass = read(os.path.join(TMP, "affiche.ass"))
        self.assertIn("VOCALIA", ass)
        bare = M.build_poster(key, "Sans titre", 640, 360, None, os.path.join(TMP, "nue.jpg"), TMP, with_title=False)
        self.assertTrue(os.path.getsize(bare) > 1000)


if __name__ == "__main__":
    unittest.main()
