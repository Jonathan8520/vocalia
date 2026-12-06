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
        t0 = time.time()
        for step in ("musique", "controles", "synchro", "encodage"):
            pr.begin(step)  # jamais d'exception
        pr.close()
        # Worker injoignable : ni attente des réponses (sauf la première, qui échoue tout de suite) ni à la fin.
        self.assertLess(time.time() - t0, 1)
        pr._t.join(5)  # le fil finit seul (chaque message plus récent remplace le précédent, en échec)
        self.assertEqual([b["step"] for b in rec.bodies], ["musique", "controles", "synchro", "encodage"])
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

    def test_nouvel_essai_apres_une_erreur_passagere(self):
        # Une chanson n'envoie chaque étape qu'une fois : un envoi en échec (coupure, 5xx) est refait, sinon le Worker
        # garderait l'étape précédente pendant toute la suivante (jusqu'à ~55 min de musique sur CPU).
        calls = []

        def flaky(url, body, timeout=10):
            calls.append(body["step"])
            if len(calls) == 1:
                raise OSError("502 passager")
            return {"stop": body["step"] == "musique"}

        with mock.patch.object(Progress, "RETRY_S", (0.05, 0.1)):
            pr = Progress(URL, post=flaky)
            pr.begin("musique", 2, 2)  # premier envoi en échec : pas d'ordre d'arrêt lu, le calcul continue
            self.assertFalse(pr.stop)
            deadline = time.time() + 5
            while len(calls) < 2 and time.time() < deadline:
                time.sleep(0.01)
            pr.close()
        self.assertEqual(calls, ["musique", "musique"])
        self.assertTrue(pr.stop, "réponse du nouvel essai lue : arrêt au point de contrôle suivant")
        with self.assertRaises(Stopped):
            pr.begin("controles", 2, 2)

    def test_message_plus_recent_remplace_l_envoi_en_echec(self):
        # Un message plus récent en file remplace l'envoi en échec (l'ordre est gardé, rien n'est renvoyé en retard).
        calls = []

        def flaky(url, body, timeout=10):
            calls.append(body["step"])
            if len(calls) == 1:
                raise OSError("coupure")
            return {"stop": False}

        with mock.patch.object(Progress, "RETRY_S", (1.0, 1.0)):
            pr = Progress(URL, post=flaky)
            pr.begin("musique", 1, 2)
            pr.begin("controles", 1, 2)
            pr.close()
            pr._t.join(5)
        self.assertEqual(calls, ["musique", "controles"])

    def test_pas_de_nouvel_essai_pour_une_reponse_4xx(self):
        # Lien expiré (403) ou corps refusé : la même réponse au second essai, rien n'est refait. 5xx, 408, 429 et
        # erreurs réseau : refaits.
        import urllib.error
        self.assertTrue(common._retryable(OSError("x")))
        self.assertTrue(common._retryable(TimeoutError()))
        for code, again in ((403, False), (413, False), (404, False), (408, True), (429, True), (500, True), (503, True)):
            e = urllib.error.HTTPError(URL, code, "x", {}, None)
            self.assertEqual(common._retryable(e), again, code)
        calls = []

        def expired(url, body, timeout=10):
            calls.append(body["step"])
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

        with mock.patch.object(Progress, "RETRY_S", (0.01, 0.01)):
            pr = Progress(URL, post=expired)
            pr.begin("musique", 1, 2)
            time.sleep(0.1)
            pr.close()
            pr._t.join(5)
        self.assertEqual(calls, ["musique"])

    def test_worker_qui_ne_repond_pas_un_seul_point_attend(self):
        # Worker qui accepte la connexion sans répondre (revue du 2026-12-06 : +31 à +41 s par chanson avec une attente
        # de 5 s à chaque point de contrôle) : seul le premier point attend (WAIT_S), les suivants et la fin, rien.
        gate = threading.Event()
        self.addCleanup(gate.set)
        calls = []

        def stuck(url, body, timeout=10):
            calls.append(body["step"])
            gate.wait(10)
            return {"stop": False}

        with mock.patch.object(Progress, "WAIT_S", 0.3):
            pr = Progress(URL, post=stuck)
            t0 = time.time()
            for step, k in (("musique", 1), ("controles", 1), ("musique", 2), ("controles", 2), ("synchro", None),
                            ("encodage", None)):
                pr.begin(step, k, 2 if k else None)
            first = time.time() - t0
            pr.close()
            total = time.time() - t0
        self.assertGreaterEqual(first, 0.29)
        self.assertLess(first, 0.6)
        self.assertLess(total, 0.7)
        self.assertEqual(calls, ["musique"])
        gate.set()  # le Worker répond enfin : les messages en file partent dans l'ordre, puis le fil s'arrête
        pr._t.join(5)
        self.assertEqual(calls, ["musique", "controles", "musique", "controles", "synchro", "encodage"])
        self.assertFalse(pr._t.is_alive())

    def test_reponse_attendue_au_plus_wait_s(self):
        # Worker lent mais qui répond (0,2 s) : la réponse est attendue (au plus WAIT_S), l'ordre d'arrêt est lu.
        def slow(url, body, timeout=10):
            time.sleep(0.2)
            return {"stop": True}

        with mock.patch.object(Progress, "WAIT_S", 1.0):
            pr = Progress(URL, post=slow)
            with self.assertRaises(Stopped):
                pr.begin("musique", 1, 2)
            pr.close()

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
