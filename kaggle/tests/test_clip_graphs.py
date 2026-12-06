"""Graphes ComfyUI du clip (pipeline/video.py), sans serveur ni modèle : structure, liens entre nœuds et types
(table des sorties des nœuds de ComfyUI v0.47.3 + ComfyUI-GGUF 6ea2651), tailles 16:9 et 9:16, nombre d'images
(frames_for, 4n+1), et graphes du banc M3 inchangés par défaut.
La validation contre un vrai serveur ComfyUI v0.47.3 sur CPU se fait hors de ces tests (voir le rapport de la tâche).
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import video as V  # noqa: E402

# Types de sortie de chaque nœud utilisé (ComfyUI v0.47.3, e99239b ; ComfyUI-GGUF 6ea2651).
OUTPUTS = {
    "UNETLoader": ["MODEL"], "UnetLoaderGGUF": ["MODEL"], "LoraLoaderModelOnly": ["MODEL"], "ModelSamplingSD3": ["MODEL"],
    "CLIPLoader": ["CLIP"], "VAELoader": ["VAE"], "CLIPTextEncode": ["CONDITIONING"],
    "ConditioningLoader": ["CONDITIONING"], "ConditioningZeroOut": ["CONDITIONING"], "SaveConditioning": ["CONDITIONING"],
    "LoadImage": ["IMAGE", "MASK"], "ImageScaleToTotalPixels": ["IMAGE"], "VAEEncode": ["LATENT"],
    "ReferenceLatent": ["CONDITIONING"], "EmptyFlux2LatentImage": ["LATENT"], "Flux2Scheduler": ["SIGMAS"],
    "KSamplerSelect": ["SAMPLER"], "RandomNoise": ["NOISE"], "BasicGuider": ["GUIDER"],
    "SamplerCustomAdvanced": ["LATENT", "LATENT"], "VAEDecode": ["IMAGE"], "VAEDecodeTiled": ["IMAGE"], "SaveImage": [],
    "WanImageToVideo": ["CONDITIONING", "CONDITIONING", "LATENT"], "KSamplerAdvanced": ["LATENT"],
    "SaveLatent": ["LATENT"], "LoadLatent": ["LATENT"], "FrameInterpolationModelLoader": ["INTERP_MODEL"],
    "FrameInterpolate": ["IMAGE"],
}
# Type attendu des entrées reliées (les autres entrées sont des valeurs).
LINKED = {
    "LoraLoaderModelOnly": {"model": "MODEL"}, "ModelSamplingSD3": {"model": "MODEL"},
    "CLIPTextEncode": {"clip": "CLIP"}, "ConditioningZeroOut": {"conditioning": "CONDITIONING"},
    "SaveConditioning": {"conditioning": "CONDITIONING"}, "ImageScaleToTotalPixels": {"image": "IMAGE"},
    "VAEEncode": {"pixels": "IMAGE", "vae": "VAE"}, "ReferenceLatent": {"conditioning": "CONDITIONING", "latent": "LATENT"},
    "BasicGuider": {"model": "MODEL", "conditioning": "CONDITIONING"},
    "SamplerCustomAdvanced": {"noise": "NOISE", "guider": "GUIDER", "sampler": "SAMPLER", "sigmas": "SIGMAS",
                              "latent_image": "LATENT"},
    "VAEDecode": {"samples": "LATENT", "vae": "VAE"}, "VAEDecodeTiled": {"samples": "LATENT", "vae": "VAE"},
    "SaveImage": {"images": "IMAGE"}, "SaveLatent": {"samples": "LATENT"},
    "WanImageToVideo": {"positive": "CONDITIONING", "negative": "CONDITIONING", "vae": "VAE", "start_image": "IMAGE"},
    "KSamplerAdvanced": {"model": "MODEL", "positive": "CONDITIONING", "negative": "CONDITIONING", "latent_image": "LATENT"},
    "FrameInterpolate": {"interp_model": "INTERP_MODEL", "images": "IMAGE"},
}
OUTPUT_NODES = {"SaveImage", "SaveLatent", "SaveConditioning"}


def check_graph(tc, g):
    """Comme la validation de /prompt : nœuds connus, liens vers des nœuds existants, bon indice et bon type,
    toutes les entrées reliées présentes, au moins un nœud de sortie, pas de cycle."""
    tc.assertTrue(any(n["class_type"] in OUTPUT_NODES for n in g.values()), "aucun nœud de sortie")
    for nid, node in g.items():
        ct = node["class_type"]
        tc.assertIn(ct, OUTPUTS, f"nœud inconnu {ct}")
        for name, want in LINKED.get(ct, {}).items():
            tc.assertIn(name, node["inputs"], f"{nid}.{name} manquant")
            tc.assertIsInstance(node["inputs"][name], list, f"{nid}.{name} devrait être relié")
        for name, v in node["inputs"].items():
            if isinstance(v, list):
                tc.assertEqual(len(v), 2, f"{nid}.{name}")
                src, idx = v
                tc.assertIn(src, g, f"{nid}.{name} -> nœud absent {src}")
                outs = OUTPUTS[g[src]["class_type"]]
                tc.assertLess(idx, len(outs), f"{nid}.{name} -> sortie {idx} de {src}")
                tc.assertEqual(outs[idx], LINKED[ct][name], f"{nid}.{name} : type {outs[idx]}")
    seen, stack = set(), set()

    def visit(n):
        tc.assertNotIn(n, stack, f"cycle par {n}")
        if n in seen:
            return
        stack.add(n)
        for v in g[n]["inputs"].values():
            if isinstance(v, list):
                visit(v[0])
        stack.discard(n)
        seen.add(n)

    for n in g:
        visit(n)


def of(g, ct):
    return {k: n for k, n in g.items() if n["class_type"] == ct}


class FramesTest(unittest.TestCase):
    def test_frames_for_4n1_par_exces(self):
        for tenth in range(1, 80):
            s = tenth / 10
            n = V.frames_for(s)
            self.assertEqual((n - 1) % 4, 0, s)
            self.assertTrue(5 <= n <= 81, s)
            if s * 16 <= 81:
                self.assertGreaterEqual(n, s * 16 - 1e-9, f"{s} s : {n} images, trop court")
                self.assertLess(n - 4, s * 16, f"{s} s : {n} images, une marche de trop")
        self.assertEqual(V.frames_for(3.6), 61)  # 57,6 images : 57 (ancien arrondi) serait trop court
        self.assertEqual(V.frames_for(5), 81)
        self.assertEqual(V.frames_for(4.0), 65)
        self.assertEqual(V.frames_for(4.0625), 65)  # 65 images exactement : pas d'excès dû à l'arrondi flottant
        self.assertEqual(V.frames_for(30), 81)
        self.assertEqual(V.frames_for(0.01), 5)

    def test_out_frames(self):
        self.assertEqual(V.out_frames(81), 161)
        self.assertEqual(V.out_frames(73), 145)
        self.assertEqual(V.out_frames(81, interp=1), 81)
        self.assertEqual(V.FPS_OUT, 32)

    def test_tailles(self):
        for fmt, (vw, vh) in (("16:9", (832, 480)), ("9:16", (480, 832))):
            self.assertEqual(V.SIZES[fmt]["video"], (vw, vh))
            kw, kh = V.SIZES[fmt]["key"]
            self.assertAlmostEqual(kw / kh, vw / vh, places=6)
            for x in (vw, vh, kw, kh):
                self.assertEqual(x % 16, 0)


class TextCondTest(unittest.TestCase):
    def test_lot_wan_et_flux(self):
        texts = {"s001": "A grandmother smiles.", "s002": "Wind in the trees.", "C1_body": "Full-body reference."}
        for kind, clip, typ in (("wan", V.UMT5, "wan"), ("flux2", V.QWEN, "flux2")):
            g = V.text_cond_graph(texts, kind, f"txt_{kind}")
            check_graph(self, g)
            loaders = of(g, "CLIPLoader")
            self.assertEqual(len(loaders), 1, "un seul chargement de l'encodeur pour tout le lot")
            self.assertEqual(list(loaders.values())[0]["inputs"], {"clip_name": clip, "type": typ, "device": "default"})
            saves = of(g, "SaveConditioning")
            self.assertEqual(sorted(n["inputs"]["filename_prefix"] for n in saves.values()),
                             sorted(f"txt_{kind}/{k}" for k in texts))
            enc = {k: n["inputs"]["text"] for k, n in of(g, "CLIPTextEncode").items()}
            self.assertEqual(sorted(enc.values()), sorted(texts.values()))
            for n in saves.values():  # chaque sauvegarde reçoit le texte de sa clé
                key = n["inputs"]["filename_prefix"].split("/", 1)[1]
                self.assertEqual(g[n["inputs"]["conditioning"][0]]["inputs"]["text"], texts[key])

    def test_refus(self):
        with self.assertRaises(ValueError):
            V.text_cond_graph({"s 1": "x"}, "wan", "p")
        with self.assertRaises(ValueError):
            V.text_cond_graph({"../x": "x"}, "wan", "p")
        with self.assertRaises(ValueError):
            V.text_cond_graph({"a": "x"}, "sdxl", "p")
        with self.assertRaises(ValueError):
            V.text_cond_graph({}, "wan", "p")


class KeyframeTest(unittest.TestCase):
    def test_conditionnement_charge(self):
        for fmt in ("16:9", "9:16"):
            w, h = V.SIZES[fmt]["key"]
            for refs in ((), ("C1_face.png",), ("C1_body.png", "C2_body.png", "P1.png")):
                g = V.keyframe_graph_c("txt_flux2_s001_00001_.safetensors", w, h, 8007, refs=refs, prefix="cle_007_t1",
                                       ref_megapixels=0.5)
                check_graph(self, g)
                self.assertFalse(of(g, "CLIPLoader"), "pas d'encodeur de texte dans le graphe")
                self.assertEqual(g["pos"]["inputs"], {"conditioning_name": "txt_flux2_s001_00001_.safetensors"})
                self.assertEqual(g["latent"]["inputs"], {"width": w, "height": h, "batch_size": 1})
                self.assertEqual(g["sigmas"]["inputs"]["width"], w)
                self.assertEqual([n["inputs"]["image"] for n in of(g, "LoadImage").values()], list(refs))
                self.assertTrue(all(n["inputs"]["megapixels"] == 0.5 for n in of(g, "ImageScaleToTotalPixels").values()))
                # les références s'enchaînent dans l'ordre : la première est « image 1 »
                cond = g["guider"]["inputs"]["conditioning"]
                chain = []
                while g[cond[0]]["class_type"] == "ReferenceLatent":
                    chain.append(cond[0])
                    cond = g[cond[0]]["inputs"]["conditioning"]
                self.assertEqual(cond, ["pos", 0])
                self.assertEqual(chain[::-1], [f"refc{i}" for i in range(len(refs))])

    def test_graphe_du_banc_inchange(self):
        g = V.keyframe_graph("a cozy kitchen", 1248, 720, 100, refs=("key_A.png",), prefix="key_C")
        check_graph(self, g)
        self.assertEqual(list(g), ["unet", "clip", "vae", "pos", "ref0", "refs0", "refl0", "refc0", "latent", "sigmas",
                                   "sampler", "noise", "guider", "sample", "decode", "save"])
        self.assertEqual(g["refs0"]["inputs"]["megapixels"], 1.0)
        self.assertEqual(g["clip"]["inputs"], {"clip_name": V.QWEN, "type": "flux2", "device": "default"})


class WanTest(unittest.TestCase):
    def test_etage_haut(self):
        for fmt in ("16:9", "9:16"):
            w, h = V.SIZES[fmt]["video"]
            for frames in (5, 49, 73, 81):
                g = V.wan_high_graph("p007_start.png", "txt_wan_s007_00001_.safetensors", w, h, frames, 8007, "p007_t1")
                check_graph(self, g)
                i2v = g["i2v"]["inputs"]
                self.assertEqual((i2v["width"], i2v["height"], i2v["length"]), (w, h, frames))
                self.assertEqual(g["img"]["inputs"]["image"], "p007_start.png")
                self.assertEqual(g["hi"]["inputs"]["unet_name"], V.WAN_HIGH)
                self.assertEqual(g["hil"]["inputs"]["lora_name"], V.LORA_HIGH)
                self.assertFalse(of(g, "CLIPLoader"), "umt5 ne doit pas être chargé pendant l'animation")
                self.assertEqual(g["neg"]["class_type"], "ConditioningZeroOut")
                k1 = g["k1"]["inputs"]
                self.assertEqual((k1["start_at_step"], k1["end_at_step"], k1["steps"]), (0, 2, 4))
                self.assertEqual((k1["add_noise"], k1["return_with_leftover_noise"], k1["cfg"]), ("enable", "enable", 1.0))
                self.assertEqual(g["sl"]["inputs"], {"samples": ["k1", 0], "filename_prefix": "p007_t1/lat"})
                self.assertEqual(g["sp"]["inputs"], {"conditioning": ["i2v", 0], "filename_prefix": "p007_t1/pos"})
                self.assertNotIn("sn", g)
                self.assertFalse(of(g, "SaveImage"))
        g = V.wan_high_graph("s.png", "c.safetensors", 832, 480, 81, 1, "p", save_neg=True, shift=8.0, steps=6, split=3)
        check_graph(self, g)
        self.assertEqual(g["sn"]["inputs"], {"conditioning": ["i2v", 1], "filename_prefix": "p/neg"})
        self.assertEqual(g["his"]["inputs"]["shift"], 8.0)
        self.assertEqual((g["k1"]["inputs"]["steps"], g["k1"]["inputs"]["end_at_step"]), (6, 3))

    def test_longueur_et_taille_refusees(self):
        for frames in (4, 80, 82, 85, 1):
            with self.assertRaises(ValueError):
                V.wan_high_graph("s.png", "c", 832, 480, frames, 1, "p")
        with self.assertRaises(ValueError):
            V.wan_high_graph("s.png", "c", 830, 480, 81, 1, "p")

    def test_etage_bas(self):
        g = V.wan_low_graph("p007_t1_lat_00001_.latent", "p007_t1_pos_00001_.safetensors", None, 8007, "p007_t1")
        check_graph(self, g)
        self.assertEqual(g["lat"]["inputs"], {"latent": "p007_t1_lat_00001_.latent"})
        self.assertEqual(g["lo"]["inputs"]["unet_name"], V.WAN_LOW)
        self.assertEqual(g["lol"]["inputs"]["lora_name"], V.LORA_LOW)
        self.assertEqual(g["neg"], {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}})
        k2 = g["k2"]["inputs"]
        self.assertEqual((k2["start_at_step"], k2["end_at_step"], k2["steps"]), (2, 10000, 4))
        self.assertEqual((k2["add_noise"], k2["return_with_leftover_noise"]), ("disable", "disable"))
        self.assertEqual(k2["latent_image"], ["lat", 0])
        self.assertEqual(g["decode"]["class_type"], "VAEDecodeTiled")
        d = g["decode"]["inputs"]
        # jamais de découpage temporel (coutures mesurées) : une tuile temporelle couvre les 21 trames latentes de 81 images
        self.assertGreaterEqual(d["temporal_size"] // 4, (V.MAX_FRAMES - 1) // 4 + 1)
        self.assertLessEqual(d["temporal_size"], 4096)  # maximum accepté par VAEDecodeTiled
        # estimation mémoire de ComfyUI pour le VAE Wan 2.1 (comfy/sd.py) : sous les ~5,6 Go de VAEDecode, en 16:9 et 9:16
        for w, h in (V.SIZES["16:9"]["video"], V.SIZES["9:16"]["video"]):
            t = d["tile_size"] // 8
            est = 7000 * min(h // 8, t) * min(w // 8, t) * 64 * 2
            self.assertLess(est, 3.6e9)
            self.assertLess(est, 7000 * (h // 8) * (w // 8) * 64 * 2)
        self.assertGreaterEqual(d["tile_size"], 4 * d["overlap"])  # sinon ComfyUI réduit le recouvrement
        self.assertEqual(g["vfi_model"]["inputs"], {"model_name": "rife_v4.25.safetensors"})
        self.assertEqual(g["vfi"]["inputs"]["multiplier"], 2)
        self.assertEqual(g["vfi"]["inputs"]["images"], ["decode", 0])
        self.assertEqual(g["save"]["inputs"], {"images": ["vfi", 0], "filename_prefix": "p007_t1"})
        self.assertFalse(of(g, "CLIPLoader") or of(g, "WanImageToVideo") or of(g, "UnetLoaderGGUF").get("hi"))

    def test_etage_bas_variantes(self):
        g = V.wan_low_graph("l.latent", "pos.safetensors", "neg.safetensors", 1, "p", interp=1, tiled=None)
        check_graph(self, g)
        self.assertEqual(g["neg"]["class_type"], "ConditioningLoader")
        self.assertEqual(g["decode"]["class_type"], "VAEDecode")
        self.assertNotIn("vfi", g)
        self.assertEqual(g["save"]["inputs"]["images"], ["decode", 0])
        g = V.wan_low_graph("l.latent", "pos.safetensors", None, 1, "p", decode=False)
        check_graph(self, g)
        self.assertEqual(g["sl"]["inputs"], {"samples": ["k2", 0], "filename_prefix": "p/fin"})
        self.assertFalse(of(g, "VAELoader") or of(g, "SaveImage"))
        g = V.wan_decode_graph("p_fin_00001_.latent", "p_film", rife=V.FILM)
        check_graph(self, g)
        self.assertEqual(g["decode"]["inputs"]["samples"], ["lat", 0])
        self.assertEqual(g["vfi_model"]["inputs"]["model_name"], "film_net_fp16.safetensors")

    def test_deux_etages_equivalents_au_graphe_complet(self):
        """Mêmes réglages des deux échantillonneurs que dans i2v_graph : seule la plomberie change."""
        full = V.i2v_graph("s.png", "move", 832, 480, 73, 8007)
        hi = V.wan_high_graph("s.png", "c.safetensors", 832, 480, 73, 8007, "p")
        lo = V.wan_low_graph("l.latent", "c.safetensors", None, 8007, "p", interp=1, tiled=None)
        skip = {"model", "positive", "negative", "latent_image"}
        self.assertEqual({k: v for k, v in full["k1"]["inputs"].items() if k not in skip},
                         {k: v for k, v in hi["k1"]["inputs"].items() if k not in skip})
        self.assertEqual({k: v for k, v in full["k2"]["inputs"].items() if k not in skip},
                         {k: v for k, v in lo["k2"]["inputs"].items() if k not in skip})
        for a, b in (("his", "his"), ("hil", "hil"), ("hi", "hi")):
            self.assertEqual(full[a]["inputs"].get("shift"), hi[b]["inputs"].get("shift"))
        self.assertEqual(full["los"]["inputs"]["shift"], lo["los"]["inputs"]["shift"])
        self.assertEqual(full["i2v"]["inputs"]["length"], hi["i2v"]["inputs"]["length"])

    def test_i2v_banc_inchange_et_repli(self):
        g = V.i2v_graph("key_A.png", "The grandmother smiles", 832, 480, 81, 7, prefix="shot_A")
        check_graph(self, g)
        self.assertEqual(sorted(g), sorted(["hi", "lo", "hil", "lol", "his", "los", "clip", "pos", "neg", "vae", "img",
                                            "i2v", "k1", "k2", "decode", "save"]))
        self.assertEqual(g["decode"]["class_type"], "VAEDecode")
        self.assertEqual(g["neg"]["inputs"]["text"], V.NEGATIVE)
        self.assertEqual(g["save"]["inputs"], {"images": ["decode", 0], "filename_prefix": "shot_A"})
        r = V.i2v_graph("k.png", "ignored", 480, 832, 49, 7, prefix="p", cond_pos="c.safetensors", interp=2,
                        tiled=V.TILED_DECODE)
        check_graph(self, r)
        self.assertFalse(of(r, "CLIPLoader") or of(r, "CLIPTextEncode"))
        self.assertEqual(r["decode"]["class_type"], "VAEDecodeTiled")
        self.assertEqual(r["save"]["inputs"]["images"], ["vfi", 0])
        self.assertEqual((r["i2v"]["inputs"]["width"], r["i2v"]["inputs"]["height"]), (480, 832))


if __name__ == "__main__":
    unittest.main()
