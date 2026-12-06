"""Pilote ComfyUI du clip (pipeline/comfy.py), sans GPU ni vrai ComfyUI : poids obligatoires et facultatifs,
copie ou lien des poids, passage de fichiers entre serveurs (take, share, find_conds, take_conds), options de
lancement, Server.run contre un faux serveur HTTP (latents relevés, graphe refusé, délai dépassé : graphe retiré
de la file et interrompu, serveur injoignable ou arrêté : ComfyError), free suivi du graphe barrière, relevés de
mémoire par phase.
Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import comfy, video  # noqa: E402


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vocalia_comfy_")
        self.root = os.path.join(self.tmp, "ComfyUI")
        p1 = mock.patch.object(comfy, "ROOT", self.root)
        p2 = mock.patch.object(comfy, "EMBEDDINGS", os.path.join(self.root, "models", "embeddings"))
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, path, data=b"x"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path


class WeightsTest(Tmp):
    def test_constantes_coherentes(self):
        for name in (video.WAN_HIGH, video.WAN_LOW, video.LORA_HIGH, video.LORA_LOW, video.UMT5, video.WAN_VAE,
                     video.FLUX, video.QWEN, video.FLUX_VAE, video.RIFE, video.RIFE_426, video.FILM):
            self.assertIn(name, comfy.MODEL_DIRS)
        for name in (video.RIFE, video.RIFE_426, video.FILM):
            self.assertEqual(comfy.MODEL_DIRS[name], "frame_interpolation")
            self.assertIn(name, comfy.OPTIONAL)
        self.assertEqual(len(comfy.REQUIRED), 9)  # les poids du banc M3, inchangés
        self.assertTrue(comfy.OPTIONAL <= set(comfy.MODEL_DIRS))
        for names in comfy.WEIGHTS.values():
            self.assertTrue(set(names) <= set(comfy.MODEL_DIRS))
        self.assertFalse(set(comfy.WEIGHTS["images"]) & set(comfy.WEIGHTS["animation"]))

    def test_facultatifs_jamais_exiges(self):
        inp = os.path.join(self.tmp, "input")
        for n in comfy.REQUIRED:  # banc M3 : cache des outils absent -> rien ne manque
            self.write(os.path.join(inp, "cache-a", "sub", n))
        self.assertEqual(comfy.link_models(inp), [])
        self.assertFalse(comfy.available(video.RIFE))
        self.assertTrue(comfy.available(video.WAN_HIGH))
        self.assertTrue(os.path.islink(os.path.join(self.root, "models", "unet", video.WAN_HIGH)))

    def test_facultatifs_relies_et_obligatoires_par_phase(self):
        inp = os.path.join(self.tmp, "input")
        for n in comfy.WEIGHTS["images"] + (video.RIFE, video.FILM):
            self.write(os.path.join(inp, "outils", n))
        self.assertEqual(comfy.link_models(inp, required=comfy.WEIGHTS["images"]), [])
        self.assertTrue(comfy.available(video.RIFE) and comfy.available(video.FILM))
        self.assertFalse(comfy.available(video.RIFE_426))
        self.assertTrue(os.path.islink(os.path.join(self.root, "models", "frame_interpolation", video.RIFE)))
        missing = comfy.link_models(inp, required=comfy.WEIGHTS["animation"])
        self.assertEqual(missing, sorted(comfy.WEIGHTS["animation"]))
        self.assertEqual(comfy.link_models(inp, required=()), [])
        self.assertFalse(comfy.available("inconnu.safetensors"))

    def test_copie_sequentielle(self):
        inp = os.path.join(self.tmp, "input")
        src = self.write(os.path.join(inp, "c", video.FLUX_VAE), os.urandom(300_000))
        self.write(os.path.join(inp, "c", video.FLUX))
        dst = os.path.join(self.root, "models", "vae", video.FLUX_VAE)
        os.makedirs(os.path.dirname(dst))
        os.symlink(src, dst)  # un lien existant est remplacé par une vraie copie
        comfy.link_models(inp, required=(), copy={video.FLUX_VAE})
        self.assertFalse(os.path.islink(dst))
        with open(src, "rb") as a, open(dst, "rb") as b:
            self.assertEqual(a.read(), b.read())
        self.assertTrue(os.path.islink(os.path.join(self.root, "models", "diffusion_models", video.FLUX)))
        self.assertFalse(any(f.endswith(".part") for f in os.listdir(os.path.dirname(dst))))


class TransferTest(Tmp):
    def setUp(self):
        super().setUp()
        work = os.path.join(self.tmp, "work")
        self.s0, self.s1 = comfy.Server(0, 1, work), comfy.Server(1, 2, work)
        for s in (self.s0, self.s1):
            os.makedirs(s.out)
            os.makedirs(s.inp)

    def test_take_latent_a_la_racine_et_conditionnement(self):
        lat = self.write(os.path.join(self.s0.out, "p007_t1", "lat_00001_.latent"), b"L" * 1000)
        name = comfy.take(lat, self.s1)
        self.assertEqual(name, "p007_t1_lat_00001_.latent")
        self.assertTrue(os.path.isfile(os.path.join(self.s1.inp, name)))  # racine : LoadLatent ne voit que la racine
        self.assertFalse(os.path.exists(lat))
        cond = self.write(os.path.join(self.s0.out, "p007_t1", "pos_00001_.safetensors"))
        cname = comfy.take(cond, "embeddings")
        self.assertTrue(os.path.isfile(os.path.join(comfy.EMBEDDINGS, cname)))
        self.assertFalse([f for f in os.listdir(comfy.EMBEDDINGS) if f.endswith(".part")])
        comfy.discard(cname, "embeddings")
        comfy.discard(name, self.s1)
        comfy.discard(name, self.s1)  # deux fois : sans erreur
        self.assertFalse(os.listdir(comfy.EMBEDDINGS) or os.listdir(self.s1.inp))

    def test_take_refus(self):
        f = self.write(os.path.join(self.s0.out, "a.latent"))
        with self.assertRaises(ValueError):
            comfy.take(f, self.s1, name="sous/a.latent")
        with self.assertRaises(ValueError):
            comfy.take(f, "in1")
        self.assertTrue(os.path.exists(f))

    def test_share_copie_vers_les_deux(self):
        ref = self.write(os.path.join(self.tmp, "fiches", "C1_body.png"), b"PNG")
        self.assertEqual(comfy.share(ref, [self.s0, self.s1]), "C1_body.png")
        for s in (self.s0, self.s1):
            self.assertTrue(os.path.isfile(os.path.join(s.inp, "C1_body.png")))
        self.assertTrue(os.path.exists(ref))

    def test_find_conds_strict_et_take_conds(self):
        d = os.path.join(self.s1.out, "txt_wan")
        for n in ("s1_00001_.safetensors", "s1_00002_.safetensors", "s1_b_00001_.safetensors", "s2_00001_.safetensors"):
            self.write(os.path.join(d, n))
        self.assertEqual([os.path.basename(p) for p in comfy.find_conds(self.s1, "txt_wan/s1")],
                         ["s1_00001_.safetensors", "s1_00002_.safetensors"])
        self.assertEqual(comfy.find_conds(self.s1, "txt_wan/s9"), [])
        names = comfy.take_conds(self.s1, "txt_wan", ["s1", "s1_b", "s2"])
        self.assertEqual(names, {"s1": "txt_wan_s1_00002_.safetensors", "s1_b": "txt_wan_s1_b_00001_.safetensors",
                                 "s2": "txt_wan_s2_00001_.safetensors"})
        with self.assertRaises(comfy.ComfyError):
            comfy.take_conds(self.s1, "txt_wan", ["s3"])


class _Fake(http.server.BaseHTTPRequestHandler):
    history = {}
    refuse = False
    hang = False   # graphe accepté mais jamais terminé (délai dépassé)
    posts = []     # (route, corps) des POST reçus

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n) or b"null")
        _Fake.posts.append((self.path, body))
        if self.path in ("/free", "/queue", "/interrupt"):
            return self._send(200, {})
        graph = body["prompt"]
        if _Fake.hang:
            return self._send(200, {"prompt_id": "p2", "number": 2, "node_errors": {}})
        if _Fake.refuse:
            return self._send(400, {"error": {"message": "Prompt outputs failed validation"},
                                    "node_errors": {"lat": {"errors": [{"details": "latent - Invalid latent file"}]}}})
        _Fake.history["p1"] = {"status": {"completed": True, "status_str": "success", "messages": []}, "outputs": {
            "save": {"images": [{"filename": "p_00001_.png", "subfolder": "", "type": "output"}]},
            "sl": {"latents": [{"filename": "lat_00001_.latent", "subfolder": "p007_t1", "type": "output"}]},
            "sp": {}}, "graph": graph}
        self._send(200, {"prompt_id": "p1", "number": 1, "node_errors": {}})

    def do_GET(self):
        if self.path == "/queue":
            return self._send(200, {"queue_running": [], "queue_pending": []})
        pid = self.path.rsplit("/", 1)[-1]
        self._send(200, {pid: _Fake.history[pid]} if pid in _Fake.history else {})


class _Proc:
    pid = os.getpid()

    @staticmethod
    def poll():
        return None


class _Dead:
    pid = os.getpid()

    @staticmethod
    def poll():
        return 1


class ServerTest(Tmp):
    def setUp(self):
        super().setUp()
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.s = comfy.Server(1, self.httpd.server_address[1], os.path.join(self.tmp, "w"))
        self.s.proc = _Proc()
        _Fake.refuse = _Fake.hang = False
        _Fake.posts = []
        _Fake.history = {}

    def test_run_releve_images_et_latents(self):
        files = self.s.run({"save": {"class_type": "SaveImage", "inputs": {}}}, timeout=10)
        self.assertEqual(files["save"], [os.path.join(self.s.out, "", "p_00001_.png")])
        self.assertEqual(files["sl"], [os.path.join(self.s.out, "p007_t1", "lat_00001_.latent")])
        self.assertNotIn("sp", files)

    def test_graphe_refuse(self):
        _Fake.refuse = True
        with self.assertRaises(comfy.ComfyError) as cm:
            self.s.run({}, timeout=10)
        self.assertIn("Invalid latent file", str(cm.exception))

    def test_delai_depasse_graphe_retire_et_interrompu(self):
        _Fake.hang = True
        with self.assertRaises(comfy.ComfyError) as cm:
            self.s.run({"save": {"class_type": "SaveImage", "inputs": {}}}, timeout=0)
        self.assertIn("Délai dépassé", str(cm.exception))
        self.assertIn(("/queue", {"delete": ["p2"]}), _Fake.posts)
        self.assertIn(("/interrupt", {"prompt_id": "p2"}), _Fake.posts)

    def test_serveur_injoignable_donne_comfyerror(self):
        import socket
        with socket.socket() as sk:  # port libre, fermé aussitôt : connexion refusée
            sk.bind(("127.0.0.1", 0))
            port = sk.getsockname()[1]
        s = comfy.Server(0, port, os.path.join(self.tmp, "w"))
        s.proc = _Proc()
        with self.assertRaises(comfy.ComfyError) as cm:
            s.call("/system_stats", tries=1)
        self.assertIn("injoignable", str(cm.exception))
        s.proc = _Dead()  # serveur arrêté : pas de nouvel essai, ComfyError aussitôt
        with self.assertRaises(comfy.ComfyError):
            s.run({"save": {"class_type": "SaveImage", "inputs": {}}}, timeout=5)
        with mock.patch.object(comfy, "log", lambda *a, **k: None):
            self.assertFalse(s.free())  # jamais d'exception

    def test_free_attend_le_dechargement(self):
        self.assertTrue(self.s.free())
        self.assertEqual(_Fake.posts[0], ("/free", {"unload_models": True, "free_memory": True}))
        graph = _Fake.history["p1"]["graph"]  # graphe barrière exécuté juste après /free
        self.assertEqual({n["class_type"] for n in graph.values()}, {"PrimitiveString", "PreviewAny"})
        g2 = comfy.barrier_graph()
        self.assertNotEqual(g2["v"]["inputs"]["value"], graph["v"]["inputs"]["value"])  # jamais servi par le cache
        _Fake.posts = []
        self.assertTrue(self.s.free(wait=False))
        self.assertEqual([p for p, _ in _Fake.posts], ["/free"])

    def test_options_de_lancement(self):
        self.assertEqual(comfy.SERVER_FLAGS, ["--disable-metadata", "--disable-pinned-memory"])
        self.assertEqual(comfy.server_flags(pinned=True), ["--disable-metadata"])
        self.assertIn("--disable-dynamic-vram", comfy.server_flags(dynamic_vram=False))
        self.assertIn("--use-sage-attention", comfy.server_flags(sage=True))
        calls = []

        class P:
            def __init__(self, args, **kw):
                calls.append(args)
                kw["stdout"].close()

        with mock.patch.object(comfy.subprocess, "Popen", P):
            comfy.Server(0, 8188, os.path.join(self.tmp, "w")).start()
            comfy.Server(None, 8189, os.path.join(self.tmp, "w")).start(extra=comfy.server_flags(sage=True))
        a0, a1 = calls
        self.assertEqual(a0.count("--disable-metadata"), 1)  # toujours mis, même pour le banc
        self.assertEqual(a1.count("--disable-metadata"), 1)
        self.assertIn("--cuda-device", a0)
        self.assertNotIn("--disable-pinned-memory", a0)  # banc M3 : réglages par défaut inchangés
        self.assertIn("--cpu", a1)
        self.assertIn("--use-sage-attention", a1)

    def test_journal_garde_apres_redemarrage(self):
        """Clip.revive : save_log, start ; puis stop_servers : save_log vers le même nom. La trace du plantage
        d'avant le redémarrage doit rester dans le journal copié à la fin."""
        lines = iter(["Traceback : CUDA out of memory\n", "Starting server (redémarrage)\n"])

        class P:
            def __init__(self, args, **kw):
                kw["stdout"].write(next(lines))
                kw["stdout"].close()

        s = comfy.Server(0, 8188, os.path.join(self.tmp, "w"))
        dst = os.path.join(self.tmp, "journaux")
        with mock.patch.object(comfy.subprocess, "Popen", P):
            s.start()
            s.save_log(dst)  # copie faite par revive avant le redémarrage
            s.start()
        path = s.save_log(dst)  # copie de stop_servers, même nom : écrase la précédente
        self.assertEqual(path, os.path.join(dst, "comfy0.log"))
        with open(path) as f:
            text = f.read()
        self.assertIn("CUDA out of memory", text)
        self.assertIn("redémarrage", text)
        self.assertLess(text.index("CUDA out of memory"), text.index("redémarrage"))

    def test_sage_et_mesures_par_phase(self):
        os.makedirs(os.path.dirname(self.s.logpath), exist_ok=True)
        with open(self.s.logpath, "w") as f:
            f.write("Error running sage attention: no kernel image, using pytorch attention instead.\n")
        self.assertTrue(comfy.sage_fallback(self.s))
        self.assertFalse(comfy.sage_fallback(comfy.Server(5, 1, os.path.join(self.tmp, "nulle-part"))))
        with mock.patch.object(comfy.subprocess, "run", side_effect=FileNotFoundError):
            with comfy.GpuSampler(servers=[self.s], interval=0.05) as g:
                with g.phase("images"):
                    g.sample_once()
                with g.phase("animation"):
                    with g.phase("plan_1"):
                        g.sample_once()
        r = g.report()
        self.assertEqual(sorted(r["phases"]), ["animation", "images", "plan_1"])
        self.assertGreater(r["server_rss_peak_gb"]["1"], 0)
        self.assertGreater(r["phases"]["images"]["ram_peak_gb"], 0)
        self.assertEqual(r["vram_peak_gb"], {})
        self.assertIn("server_rss_peak_gb", r["phases"]["plan_1"])
        self.assertEqual(comfy.GpuSampler().report(), {"vram_peak_gb": {}, "ram_peak_gb": 0.0})  # format du banc


if __name__ == "__main__":
    unittest.main()
