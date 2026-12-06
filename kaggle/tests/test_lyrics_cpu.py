"""Moteur de paroles « ministral-cpu » (lyrics.MinistralCpu) sans llama.cpp ni poids : module llama_cpp factice.
Vérifie l'assemblage du flux, les mesures (lecture du contexte, jetons/s), le choix du nombre de fils et la recherche
du GGUF (cache Kaggle monté, sinon Hugging Face).
Lancer : cd kaggle && python3 -m unittest tests.test_lyrics_cpu"""
import itertools
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import lyrics  # noqa: E402

LOADS = []
SEEDS = []


class FakeLlama:
    def __init__(self, model_path, n_ctx, n_threads, n_batch, verbose):
        LOADS.append(n_threads)
        self.threads = n_threads
        self.metadata = {}

    def tokenize(self, b):
        return b.split()

    def create_chat_completion(self, messages, temperature, top_p, max_tokens, stream, seed):
        assert stream and messages[0]["role"] == "system" and messages[1]["role"] == "user"
        SEEDS.append(seed)
        yield {"choices": [{"delta": {"role": "assistant"}}]}
        words = ["TITRE:", " Le", " jardin\n", "PAROLES:\n", "[Verse 1]"][:max_tokens]
        if self.threads == 2:
            words = words[:3]  # 2 fils : moins de jetons dans le même temps (plus lent)
        for w in words:
            yield {"choices": [{"delta": {"content": w}}]}
        yield {"choices": [{"delta": {}, "finish_reason": "stop"}]}


class MinistralCpuTest(unittest.TestCase):
    def setUp(self):
        LOADS.clear()
        self.mods = mock.patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(Llama=FakeLlama)})
        self.mods.start()
        self.addCleanup(self.mods.stop)
        self.pip = mock.patch.object(lyrics, "pip")
        self.pip_mock = self.pip.start()
        self.addCleanup(self.pip.stop)
        mock.patch.object(lyrics, "log", lambda *a, **k: None).start()
        self.addCleanup(mock.patch.stopall)

    def test_cache_monte_puis_flux_et_mesures(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, lyrics.GGUF_FILE), "wb").close()
            with mock.patch.object(lyrics, "find_input_dir", return_value=d):
                e = lyrics.MinistralCpu(threads=4)
            self.assertEqual((e.source, e.path, e.threads), ("cache", os.path.join(d, lyrics.GGUF_FILE), 4))
        args = self.pip_mock.call_args[0]
        self.assertIn(lyrics.LLAMA_CPP, args)
        self.assertIn(lyrics.LLAMA_CPP_INDEX, args)
        text, st = e.generate("sys", "un deux", 0.8, 900)
        e.generate("sys", "un deux", 0.8, 900)
        self.assertEqual(len(set(SEEDS[-2:])), 2)  # graine différente à chaque appel (sinon mêmes paroles)
        self.assertTrue(all(isinstance(x, int) and 0 <= x < 2 ** 32 for x in SEEDS))
        self.assertEqual(text, "TITRE: Le jardin\nPAROLES:\n[Verse 1]")
        self.assertEqual((st["tokens"], st["threads"], st["prompt_tokens_approx"]), (5, 4, 3))
        self.assertGreaterEqual(st["prompt_s"], 0)
        self.assertIsInstance(e, lyrics.Ministral)  # mêmes consignes, même format, write_checked

    def test_telechargement_si_pas_de_cache(self):
        hub = types.SimpleNamespace(hf_hub_download=mock.Mock(return_value="/tmp/x/m.gguf"))
        with mock.patch.object(lyrics, "find_input_dir", return_value=None), \
                mock.patch.dict(sys.modules, {"huggingface_hub": hub}):
            e = lyrics.MinistralCpu(threads=2)
        hub.hf_hub_download.assert_called_once_with(lyrics.GGUF_REPO, lyrics.GGUF_FILE, revision=lyrics.GGUF_REV,
                                                    local_dir="/tmp/vocalia/" + lyrics.GGUF_CACHE)
        self.assertEqual((e.source, e.path), ("huggingface", "/tmp/x/m.gguf"))

    def test_choix_des_fils(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, lyrics.GGUF_FILE), "wb").close()
            with mock.patch.object(lyrics, "find_input_dir", return_value=d):
                e = lyrics.MinistralCpu(threads=2)
                ticks = itertools.count()  # une seconde par appel : écriture en 1 s pour les deux essais
                with mock.patch.object(lyrics.time, "time", lambda: float(next(ticks))):
                    out = e.probe_threads((2, 4))
        self.assertEqual([o["threads"] for o in out], [2, 4])
        self.assertEqual(e.threads, 4)  # 4 fils : plus de jetons en autant de temps
        self.assertEqual(LOADS[-1], 4)

    def test_moteur_choisi_par_nom(self):
        with mock.patch.object(lyrics, "MinistralCpu", return_value="cpu") as m:
            self.assertEqual(lyrics._engine("ministral-cpu"), "cpu")
        m.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
