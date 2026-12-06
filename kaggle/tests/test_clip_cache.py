"""Cache des poids du clip (pipeline/cache.py), sans réseau : entrées des groupes, empreintes, téléchargement direct
contre un serveur HTTP local (bonne et mauvaise empreinte, nouvel essai, taille maximale), job complet avec un faux
huggingface_hub. Lancer : cd kaggle && python3 -m unittest discover -s tests -p "test_clip_*.py\""""
import hashlib
import http.server
import os
import re
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import cache, comfy, timeline, video  # noqa: E402

BLOB = bytes(range(256)) * 400  # 100 Ko de faux poids
SHA = "sha256:" + hashlib.sha256(BLOB).hexdigest()


class _Files(http.server.BaseHTTPRequestHandler):
    hits = []
    fail_first = 0  # nombre de réponses 500 avant la bonne

    def log_message(self, *a):
        pass

    def do_GET(self):
        _Files.hits.append(self.path)
        if _Files.fail_first > 0:
            _Files.fail_first -= 1
            self.send_error(500)
            return
        self.send_response(200)
        self.send_header("content-length", str(len(BLOB)))
        self.end_headers()
        self.wfile.write(BLOB)


class GroupsTest(unittest.TestCase):
    def test_entrees_normalisees(self):
        for g in cache.GROUPS:
            for e in cache.entries(g):
                self.assertIn(e["kind"], ("hf", "url"))
                if e["kind"] == "url":
                    self.assertTrue(e["url"].startswith("https://"))
                    self.assertRegex(e["digest"], r"^sha256:[0-9a-f]{64}$")
                    self.assertTrue(e["name"])
                else:
                    for rel, d in e["sha256"].items():
                        self.assertRegex(d, r"^[0-9a-f]{64}$")
                        self.assertTrue(e["patterns"] is None or rel in e["patterns"])

    def test_caches_gguf_alignes_sur_les_moteurs_de_paroles(self):
        # Le moteur cherche dans le cache le dossier et le fichier qu'il connaît, à la même révision ; sinon il
        # retéléchargerait 5 à 14 Go depuis Hugging Face à chaque demande de paroles.
        from pipeline import lyrics
        for group, engine in (("ministral_gguf", lyrics.MinistralCpu), ("gemma4_gguf", lyrics.Gemma4Cpu)):
            (e,) = cache.entries(group)
            folder, repo, fname, rev = engine.gguf
            self.assertEqual((e["repo"], e["folder"], e["revision"]), (repo, folder, rev), group)
            self.assertEqual(e["patterns"], [fname])
            self.assertIn(fname, e["sha256"])

    def test_outils_du_clip(self):
        es = cache.entries("clip_outils")
        fi = next(e for e in es if e["kind"] == "hf" and e["folder"] == "frame-interpolation")
        self.assertRegex(fi["revision"], r"^[0-9a-f]{40}$")
        names = {os.path.basename(p) for p in fi["sha256"]}
        self.assertEqual(names, {video.RIFE, video.RIFE_426, video.FILM})  # tout est vérifié
        urls = {e["folder"]: e for e in es if e["kind"] == "url"}
        # comfy.py relie les poids par leur nom ComfyUI
        self.assertIn(urls["realesrgan"]["name"], comfy.MODEL_DIRS)
        self.assertIn("whisper-large-v3-turbo", {e["folder"] for e in es})
        self.assertFalse(any(e["kind"] == "hf" and e["patterns"] is None for e in es))  # jamais un dépôt entier
        lora = cache.entries("video_lora_1022")[0]
        self.assertTrue(set(lora["sha256"]) <= set(comfy.MODEL_DIRS))

    def test_groupes_existants_inchanges(self):
        self.assertEqual([(e["repo"], e["folder"]) for e in cache.entries("video_low")],
                         [("QuantStack/Wan2.2-I2V-A14B-GGUF", "wan-low"), ("Comfy-Org/Wan-2.2", "wan-lora-low"),
                          ("Comfy-Org/Wan-2.1", "wan-vae")])
        self.assertTrue(all(e["revision"] is None and not e["sha256"] for g in ("acestep", "whisper", "images")
                            for e in cache.entries(g)))

    def test_cache_du_lm_06_aligne_sur_acestep_env(self):
        from pipeline import acestep_env
        (e,) = cache.entries("acestep_lm06")
        repo, rev, sums = acestep_env.EXTRA_LMS["acestep-5Hz-lm-0.6B"]
        self.assertEqual((e["repo"], e["folder"], e["revision"], e["sha256"]), (repo, "acestep-5Hz-lm-0.6B", rev, sums))

    def test_timeline_trouve_beat_this(self):
        e = next(e for e in cache.entries("clip_outils") if e["kind"] == "url" and e["folder"] == timeline.BEAT_THIS_DIR)
        self.assertEqual(e["name"], timeline.BEAT_THIS_CKPT)


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vocalia_cache_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_verify(self):
        p = os.path.join(self.tmp, "w.bin")
        with open(p, "wb") as f:
            f.write(BLOB)
        self.assertTrue(cache.verify(p, SHA))
        self.assertTrue(cache.verify(p, SHA.upper().replace("SHA256", "sha256")))
        self.assertTrue(cache.verify(p, "sha1:" + hashlib.sha1(BLOB).hexdigest()))
        self.assertFalse(cache.verify(p, "sha256:" + "0" * 64))
        self.assertFalse(cache.verify(os.path.join(self.tmp, "absent"), SHA))
        with self.assertRaises(ValueError):
            cache.verify(p, "md5:abc")
        with self.assertRaises(ValueError):
            cache.verify(p, hashlib.sha256(BLOB).hexdigest())  # préfixe d'algorithme obligatoire


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vocalia_cache_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Files)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/public.php/dav/files/SECRETID/final0.ckpt"
        _Files.hits, _Files.fail_first = [], 0
        for p in (mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1,localhost", "NO_PROXY": "127.0.0.1,localhost"}),
                  mock.patch.object(cache.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)
        self.dst = os.path.join(self.tmp, "beat-this", "final0.ckpt")

    def test_bonne_empreinte_puis_rien_a_refaire(self):
        self.assertEqual(cache.download_url(self.url, self.dst, SHA), self.dst)
        self.assertTrue(cache.verify(self.dst, SHA))
        cache.download_url(self.url, self.dst, SHA)
        self.assertEqual(len(_Files.hits), 1)
        self.assertEqual(os.listdir(os.path.dirname(self.dst)), ["final0.ckpt"])

    def test_mauvaise_empreinte_rien_garde(self):
        with mock.patch.object(cache, "log") as lg, self.assertRaises(ValueError):
            cache.download_url(self.url, self.dst, "sha256:" + "1" * 64, retries=2)
        self.assertEqual(len(_Files.hits), 2)
        self.assertFalse(os.listdir(os.path.dirname(self.dst)))  # ni fichier final ni .part
        logged = " ".join(str(a) for c in lg.call_args_list for a in c.args)
        self.assertIn("127.0.0.1", logged)
        self.assertNotIn("SECRETID", logged)  # chemin de l'adresse jamais journalisé

    def test_nouvel_essai_apres_erreur_serveur(self):
        _Files.fail_first = 1
        cache.download_url(self.url, self.dst, SHA, retries=3)
        self.assertEqual(len(_Files.hits), 2)
        self.assertTrue(cache.verify(self.dst, SHA))
        _Files.fail_first = 5
        os.remove(self.dst)
        with self.assertRaises(RuntimeError):
            cache.download_url(self.url, self.dst, SHA, retries=2)

    def test_fichier_corrompu_remplace_et_taille_max(self):
        os.makedirs(os.path.dirname(self.dst))
        with open(self.dst, "wb") as f:
            f.write(b"page d'erreur HTML")
        cache.download_url(self.url, self.dst, SHA)
        self.assertTrue(cache.verify(self.dst, SHA))
        other = os.path.join(self.tmp, "x", "gros.bin")
        with self.assertRaises(ValueError):
            cache.download_url(self.url, other, SHA, retries=1, max_bytes=len(BLOB) // 2, chunk=4096)
        self.assertFalse(os.path.exists(other) or os.path.exists(other + ".part"))


class _FakeJob:
    def __init__(self, params):
        self.params, self.result, self.marks = params, {"outputs": {}}, []

    def start(self, name):
        self.marks.append(("start", name))

    def stop(self, name):
        self.marks.append(("stop", name))


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vocalia_cache_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.calls = []

        def snapshot_download(repo, local_dir, allow_patterns=None, revision=None):
            self.calls.append((repo, revision, tuple(allow_patterns or ())))
            for pat in allow_patterns or ():
                p = os.path.join(local_dir, pat)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as f:
                    f.write(BLOB)
            os.makedirs(os.path.join(local_dir, ".cache", "huggingface"), exist_ok=True)

        hub = types.ModuleType("huggingface_hub")
        hub.snapshot_download = snapshot_download
        for p in (mock.patch.dict(sys.modules, {"huggingface_hub": hub}), mock.patch.object(cache, "WORK", self.tmp)):
            p.start()
            self.addCleanup(p.stop)
        self.want = SHA.split(":")[1]

    def groups(self, sha):
        return {"test": [("Org/Interp", "interp", ["frame_interpolation/a.safetensors"],
                          {"revision": "a" * 40, "sha256": {"frame_interpolation/a.safetensors": sha}}),
                         ("Org/Libre", "libre", ["b.safetensors"])]}

    def test_job_verifie_et_rend_les_empreintes(self):
        job = _FakeJob({"groups": ["test"]})
        with mock.patch.dict(cache.GROUPS, self.groups(self.want)):
            cache.run(job)
        self.assertEqual(self.calls[0][:2], ("Org/Interp", "a" * 40))
        self.assertIsNone(self.calls[1][1])  # sans révision épinglée : branche principale, comme avant
        out = job.result["outputs"]
        self.assertEqual(out["verified"], {"interp/frame_interpolation/a.safetensors": SHA})
        self.assertEqual(sorted(out["folders_gb"]), ["interp", "libre"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "interp", ".cache")))
        self.assertEqual(job.marks[:2], [("start", "telechargement_interp"), ("stop", "telechargement_interp")])

    def test_job_refuse_un_poids_modifie(self):
        job = _FakeJob({"groups": ["test"]})
        with mock.patch.dict(cache.GROUPS, self.groups("0" * 64)), self.assertRaises(ValueError) as cm:
            cache.run(job)
        self.assertIn("Org/Interp/frame_interpolation/a.safetensors", str(cm.exception))
        self.assertNotIn("verified", job.result["outputs"])

    def test_job_url(self):
        job = _FakeJob({"groups": ["u"]})
        seen = []

        def fake_dl(url, dst, digest):
            seen.append((url, os.path.relpath(dst, self.tmp), digest))
            return dst

        with mock.patch.dict(cache.GROUPS, {"u": [("url", "https://exemple.org/a/final0.ckpt", "beat-this", SHA)]}), \
                mock.patch.object(cache, "download_url", fake_dl):
            cache.run(job)
        self.assertEqual(seen, [("https://exemple.org/a/final0.ckpt", os.path.join("beat-this", "final0.ckpt"), SHA)])
        self.assertEqual(job.result["outputs"]["verified"], {os.path.join("beat-this", "final0.ckpt"): SHA})

    def test_groupes_par_defaut(self):
        job = _FakeJob({})
        cache.run(job)
        self.assertEqual([c[0] for c in self.calls], ["ACE-Music/Ace-Step1.5", "openai/whisper-large-v3-turbo"])
        self.assertTrue(re.match(r"^[\d.]+$", str(job.result["outputs"]["folders_gb"]["whisper-large-v3-turbo"])))


if __name__ == "__main__":
    unittest.main()
