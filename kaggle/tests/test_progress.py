"""Avancement envoyé au Worker (common.Progress, progress_url) et arrêt propre d'un job (common.Stopped, Job.run) :
messages dans l'ordre, jamais bloquant, erreurs réseau sans effet, ordre d'arrêt lu au début d'une étape, lien jamais
journalisé, result.json clair après un arrêt. Le déroulé d'une chanson est testé dans test_acestep_env.SongRunTests.
Lancer : cd kaggle && python3 -m pytest -q tests/test_progress.py"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import common  # noqa: E402
from pipeline.common import Job, Progress, Stopped  # noqa: E402

URL = "https://worker.invalid/api/progress/job000000001?exp=1&sig=secret"


class Recorder:
    def __init__(self, answer=None, fail=False):
        self.bodies, self.answer, self.fail = [], answer or {"ok": True, "stop": False}, fail

    def __call__(self, url, body, timeout=10):
        self.bodies.append(dict(body))
        if self.fail:
            raise OSError("réseau coupé")
        return self.answer(body) if callable(self.answer) else self.answer


class ProgressTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(common, "log")
        self.log = patcher.start()
        self.addCleanup(patcher.stop)

    def test_sans_lien_rien(self):
        for url in (None, "", 42, "/api/progress/x?exp=1&sig=s"):  # lien relatif (PUBLIC_API_BASE vide) : rien
            post = mock.Mock()
            pr = Progress(url, post=post)
            pr.send("musique", 1, 2)
            pr.begin("synchro")
            pr.close()
            post.assert_not_called()
            self.assertIsNone(pr._t)

    def test_messages_dans_l_ordre(self):
        rec = Recorder()
        pr = Progress(URL, post=rec)
        pr.begin("musique", 1, 2)
        pr.send("controles", 1.0, 2)
        pr.begin("synchro")
        pr.send("encodage")
        pr.close()
        self.assertEqual(rec.bodies, [{"step": "musique", "done": 1, "total": 2}, {"step": "controles", "done": 1, "total": 2},
                                      {"step": "synchro"}, {"step": "encodage"}])
        self.assertFalse(pr._t.is_alive())

    def test_erreurs_reseau_sans_effet(self):
        rec = Recorder(fail=True)
        pr = Progress(URL, post=rec)
        for step in ("musique", "controles", "synchro", "encodage"):
            pr.begin(step)  # jamais d'exception
        pr.close()
        self.assertEqual(len(rec.bodies), 4)
        self.assertFalse(pr.stop)
        # Le lien signé n'est jamais journalisé (seulement le type de l'erreur).
        logged = " ".join(str(a) for c in self.log.call_args_list for a in c.args)
        self.assertIn("OSError", logged)
        self.assertNotIn("secret", logged)
        self.assertNotIn("worker.invalid", logged)

    def test_ordre_d_arret_au_debut_d_une_etape(self):
        rec = Recorder(answer=lambda b: {"ok": True, "stop": b["step"] == "controles"})
        pr = Progress(URL, post=rec)
        pr.begin("musique", 1, 2)
        with self.assertRaises(Stopped) as ctx:
            pr.begin("controles", 1, 2)
        self.assertEqual(ctx.exception.where, "controles")
        self.assertIn("arrêt demandé par le site", str(ctx.exception))
        with self.assertRaises(Stopped):  # l'ordre reste : toute étape suivante s'arrête aussi
            pr.begin("synchro")
        pr.close()

    def test_reponses_inattendues_ignorees(self):
        for answer in (None, [], "stop", {"stop": "true"}, {"stop": 1}, {"ok": False}):
            pr = Progress(URL, post=Recorder(answer=lambda b, a=answer: a))
            pr.begin("musique", 1, 2)
            pr.close()
            self.assertFalse(pr.stop, answer)

    def test_worker_lent_jamais_bloquant(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        calls = []

        def stuck(url, body, timeout=10):
            calls.append(body["step"])
            gate.wait(5)
            return {"stop": False}

        pr = Progress(URL, post=stuck, size=2)
        t0 = time.time()
        pr.begin("musique", 1, 2, wait=0.05)  # réponse attendue au plus 0,05 s
        for _ in range(10):  # file pleine : messages sautés, jamais d'attente
            pr.send("controles", 1, 2)
        pr.close(timeout=0.05)
        self.assertLess(time.time() - t0, 3)
        self.assertEqual(calls, ["musique"])
        self.assertTrue(any("file pleine" in str(c.args) for c in self.log.call_args_list))

    def test_vrai_post_json(self):
        # post_json : corps JSON, en-tête générique, réponse JSON lue (4 Kio au plus), sans réseau.
        class Resp:
            def __init__(self, data):
                self.data = data

            def read(self, n):
                return self.data[:n]

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        seen = []

        def urlopen(req, timeout):
            seen.append((req.full_url, req.get_method(), json.loads(req.data), req.get_header("User-agent"), timeout))
            return Resp(b'{"ok": true, "stop": true}')

        with mock.patch.object(common.urllib.request, "urlopen", urlopen):
            self.assertEqual(common.post_json(URL, {"step": "synchro"}), {"ok": True, "stop": True})
        self.assertEqual(seen, [(URL, "POST", {"step": "synchro"}, common.USER_AGENT, 10)])


class JobStoppedTests(unittest.TestCase):
    def test_result_json_apres_un_arret(self):
        def fn(job):
            job.start("controles")
            raise Stopped("synchro")

        with tempfile.TemporaryDirectory() as work, mock.patch.object(common, "WORK", work), \
                mock.patch.object(common, "log"):
            Job({"type": "song", "id": "abc"}).run(fn)
            with open(os.path.join(work, "result.json"), encoding="utf-8") as f:
                r = json.load(f)
        self.assertFalse(r["ok"])
        self.assertEqual(r["stopped"], "synchro")
        self.assertEqual(r["error"], "Stopped: arrêt demandé par le site (avant l'étape synchro)")

    def test_erreur_ordinaire_sans_stopped(self):
        def fn(job):
            raise RuntimeError("panne")

        with tempfile.TemporaryDirectory() as work, mock.patch.object(common, "WORK", work), \
                mock.patch.object(common, "log"), mock.patch("traceback.print_exc"):
            job = Job({"type": "song", "id": "abc"})
            job.run(fn)
        self.assertNotIn("stopped", job.result)
        self.assertEqual(job.result["error"], "RuntimeError: panne")


if __name__ == "__main__":
    unittest.main()
