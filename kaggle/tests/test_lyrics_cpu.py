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
PROMPTS = []
# Petit vocabulaire pour la garde d'écriture : vide (jeton spécial), latin, hébreu, retour à la ligne, fragment latin,
# arabe, octet isolé d'une lettre hébraïque (morceau de caractère), mot latin, suffixe hébreu collé (« ים »), et un
# jeton de plus de 32 octets (bengali) que Llama.detokenize rend vide comme llama-cpp-python 0.3.38 : relu en entier
# par llama_token_to_piece (LONG).
VOCAB = [b"", "TITRE:".encode(), " שיר".encode(), b"\n", b"ingly", " بكل".encode(), b"\xd7", " Biscuit".encode(),
         "ים".encode(), b""]
LONG = {9: " প্রধানমন্ত্রী".encode()}


def fake_token_to_piece(vocab, token, buf, length, lstrip, special):
    import ctypes
    data = LONG.get(token, VOCAB[token])
    if len(data) > length:
        return -len(data)
    ctypes.memmove(buf, data, len(data))
    return len(data)


class FakeLPL(list):
    def __call__(self, input_ids, scores):
        for proc in self:
            scores = proc(input_ids, scores)
        return scores


class FakeLlama:
    def __init__(self, model_path, n_ctx, n_threads, n_batch, verbose):
        LOADS.append(n_threads)
        self.threads = n_threads
        self.metadata = {}
        self._model = types.SimpleNamespace(vocab=object())

    def tokenize(self, b):
        return b.split()

    def n_vocab(self):
        return len(VOCAB)

    def detokenize(self, ids):
        return b"".join(VOCAB[i] for i in ids)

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

    def create_completion(self, prompt, temperature, top_p, top_k, max_tokens, stream, seed, stop, **kw):
        assert stream
        PROMPTS.append({"prompt": prompt, "top_p": top_p, "top_k": top_k, "stop": stop, "max_tokens": max_tokens, **kw})
        if kw.get("logits_processor") is not None:  # comme llama.cpp : logits de tout le vocabulaire, dans l'ordre
            import numpy as np
            lp = kw["logits_processor"]
            PROMPTS[-1]["after_hebrew"] = list(lp(np.array([1, 2], dtype=np.intc), np.zeros(len(VOCAB), np.single)))
            PROMPTS[-1]["after_latin"] = list(lp(np.array([2, 1], dtype=np.intc), np.zeros(len(VOCAB), np.single)))
            PROMPTS[-1]["after_latin_letter"] = list(lp(np.array([1, 7], dtype=np.intc),
                                                        np.zeros(len(VOCAB), np.single)))
        SEEDS.append(seed)
        for w in ["TITRE:", " שיר", "\n", "PAROLES:\n", "[Verse 1]"]:
            yield {"choices": [{"text": w, "finish_reason": None}]}
        yield {"choices": [{"text": "", "finish_reason": "stop"}]}


class MinistralCpuTest(unittest.TestCase):
    def setUp(self):
        LOADS.clear()
        self.mods = mock.patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(
            Llama=FakeLlama, LogitsProcessorList=FakeLPL, llama_token_to_piece=fake_token_to_piece)})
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
        with mock.patch.object(lyrics, "Qwen3Cpu", return_value="qwen") as m:
            self.assertEqual(lyrics._engine("qwen3-cpu"), "qwen")
        m.assert_called_once_with()

    def test_qwen3_cpu_sans_reflexion(self):
        PROMPTS.clear()
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, lyrics.QWEN_GGUF_FILE), "wb").close()
            with mock.patch.object(lyrics, "find_input_dir", return_value=d) as f:
                e = lyrics.Qwen3Cpu(threads=4)
            f.assert_called_with(lyrics.QWEN_GGUF_CACHE)
            self.assertEqual((e.source, e.path), ("cache", os.path.join(d, lyrics.QWEN_GGUF_FILE)))
        text, st = e.generate("Tu es parolier.", "Une chanson", 0.8, 1800)
        self.assertEqual(text, "TITRE: שיר\nPAROLES:\n[Verse 1]")
        self.assertEqual(st["tokens"], 5)
        p = PROMPTS[-1]
        self.assertEqual(p["prompt"], "<|im_start|>system\nTu es parolier.<|im_end|>\n<|im_start|>user\nUne chanson"
                                      "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")
        self.assertEqual((p["top_p"], p["top_k"], p["min_p"], p["stop"], p["max_tokens"]),
                         (0.8, 20, 0.0, ["<|im_end|>", "<|endoftext|>"], 1800))
        self.assertNotIn("logits_processor", p)  # pas de garde d'écriture pour Qwen3
        self.assertEqual(st["finish"], "stop")
        self.assertEqual(e.name, "qwen3-8b-cpu")
        self.assertIsInstance(e, lyrics.MinistralCpu)  # même banc (fils), mêmes consignes

    def test_qwen3_cpu_telechargement(self):
        hub = types.SimpleNamespace(hf_hub_download=mock.Mock(return_value="/tmp/q/m.gguf"))
        with mock.patch.object(lyrics, "find_input_dir", return_value=None), \
                mock.patch.dict(sys.modules, {"huggingface_hub": hub}):
            e = lyrics.Qwen3Cpu(threads=2)
        hub.hf_hub_download.assert_called_once_with(lyrics.QWEN_GGUF_REPO, lyrics.QWEN_GGUF_FILE,
                                                    revision=lyrics.QWEN_GGUF_REV,
                                                    local_dir="/tmp/vocalia/" + lyrics.QWEN_GGUF_CACHE)
        self.assertEqual(e.source, "huggingface")

    def test_gemma4_cpu_sans_reflexion(self):
        PROMPTS.clear()
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, lyrics.GEMMA_GGUF_FILE), "wb").close()
            with mock.patch.object(lyrics, "find_input_dir", return_value=d) as f:
                e = lyrics.Gemma4Cpu(threads=4)
            f.assert_called_with(lyrics.GEMMA_GGUF_CACHE)
        text, _ = e.generate(" Tu es parolier.\n", "Une chanson ", 0.8, 900)
        self.assertEqual(text, "TITRE: שיר\nPAROLES:\n[Verse 1]")
        p = PROMPTS[-1]
        self.assertEqual(p["prompt"], "<|turn>system\nTu es parolier.<turn|>\n<|turn>user\nUne chanson<turn|>\n"
                                      "<|turn>model\n<|channel>thought\n<channel|>")
        self.assertEqual((p["top_p"], p["top_k"], p["stop"]), (0.95, 64, ["<turn|>", "<|turn>"]))
        # Garde d'écriture : arabe et bengali (jeton long relu en entier) toujours interdits ; fragment latin interdit
        # juste après une lettre hébraïque, suffixe hébreu interdit juste après une lettre latine, mot avec son espace
        # permis ; octet isolé et jeton vide (spécial) jamais interdits.
        inf = float("-inf")
        self.assertEqual(p["after_hebrew"], [0, inf, 0, 0, inf, inf, 0, 0, 0, inf])
        self.assertEqual(p["after_latin"], [0, 0, 0, 0, 0, inf, 0, 0, 0, inf])  # « TITRE: » finit par « : »
        self.assertEqual(p["after_latin_letter"], [0, 0, 0, 0, 0, inf, 0, 0, inf, inf])  # pas de « Biscuitים »
        self.assertEqual({k: v for k, v in e.guard.stats.items() if k != "seconds"},
                         {"vocab": 10, "other": 2, "latin_start": 2, "latin_end": 2, "he_start": 1, "he_end": 2,
                          "partial": 1, "long": 1})
        guard = e.guard
        e.generate("Tu es parolier.", "Encore", 0.8, 900)
        self.assertIs(e.guard, guard)  # masques calculés une seule fois
        with mock.patch.object(lyrics, "Gemma4Cpu", return_value="g") as m:
            self.assertEqual(lyrics._engine("gemma4-cpu"), "g")
        m.assert_called_once_with()

    def test_traduction_litterale(self):
        lyr = "[Verse 1]\nהשמש עולה\nעושה עובדות של פעם\n\n[Chorus]\nריבקה שלנו"

        class Fake:
            def __init__(self, *answers):
                self.answers, self.calls = list(answers), []

            def generate(self, system, user, temperature=0.8, max_new_tokens=900):
                self.calls.append((system, user, temperature, max_new_tokens))
                return self.answers[min(len(self.calls), len(self.answers)) - 1], {"tokens": 10}

        good = "[Verse 1]\nLe soleil se lève\nFait des faits d'autrefois (?)\n\n[Chorus]\nNotre Rivka"
        ok = Fake("<|channel>thought\n…<channel|>**TRADUCTION:**\n[Verse 1]\nLe soleil se lève\n"
                  "Fait des faits d'autrefois (?)\n\n[Chorus]\nNotre Rivka")
        text, st = lyrics.translate_literal(ok, lyr)
        self.assertEqual(text, good)
        self.assertEqual((st["lines"], st["lines_expected"], st["doubtful"], st["tries"]), (5, 5, 1, 1))
        self.assertEqual(len(ok.calls), 1)
        system, user, temp, _ = ok.calls[0]
        self.assertEqual((user, temp), (lyr, 0.2))
        self.assertNotIn("Rivka", system)  # le modèle ne voit pas la demande, seulement les paroles
        self.assertIn("prénoms", system)
        # Balises traduites (« [Refrain] ») remises telles que dans la source ; mise en page (lignes vides) de la source.
        tagged = Fake("[Couplet premier]\nLe soleil se lève\nFait des faits d'autrefois (?)\n[Refrain final]\nNotre Rivka")
        self.assertEqual(lyrics.translate_literal(tagged, lyr)[0], good)
        # Forme ratée deux fois : vers fusionnés, balise perdue ou déplacée -> rien plutôt qu'une traduction trompeuse.
        for bad in ("[Verse 1]\nLe soleil se lève, fait des faits\n\n[Chorus]\nNotre Rivka",
                    "Verse 1\nLe soleil se lève\nFait des faits\nChorus\nNotre Rivka",
                    "[Verse 1]\n[Le soleil se lève]\nFait des faits\nChorus\nNotre Rivka"):
            f = Fake(bad)
            with mock.patch.object(lyrics, "log"):
                text, st = lyrics.translate_literal(f, lyr)
            self.assertEqual((text, st["tries"], len(f.calls)), ("", 2, 2))
        # Second essai, un peu plus libre, quand le premier n'a pas la forme.
        retry = Fake("[Verse 1]\nLe soleil se lève, fait des faits\n\n[Chorus]\nNotre Rivka", good)
        with mock.patch.object(lyrics, "log"):
            text, st = lyrics.translate_literal(retry, lyr)
        self.assertEqual((text, st["tries"]), (good, 2))
        self.assertEqual([c[2] for c in retry.calls], [0.2, 0.35])

    def _run_production(self, language, engine, translation="Traduction d'origine embellie"):
        r = {"title": "Shir", "lyrics": "[Verse 1]\nהשמש עולה\nשירה שלנו", "caption": "pop", "translation": translation}

        class Job:
            def __init__(self):
                self.params = {"language": language, "engine": "gemma4-cpu", "description": "x"}
                self.result = {"meta": {}}
                self.timings = []

            def start(self, name):
                self.timings.append(("start", name))

            def stop(self, name):
                self.timings.append(("stop", name))

        job = Job()
        with mock.patch.object(lyrics, "_engine", return_value=engine), \
                mock.patch.object(lyrics, "write_checked", return_value=((r, {}, {"ok": True}), [{"stats": {}}])), \
                mock.patch.object(lyrics, "gpu_report", return_value=""), \
                mock.patch.object(lyrics, "peak_vram_gb", return_value=0.0), \
                mock.patch.object(lyrics, "log"):
            lyrics.run(job)
        return job

    def test_production_traduction_litterale_hebreu(self):
        class Engine:
            name, source = "gemma-4-26b-a4b-cpu", None

            def __init__(self, answer):
                self.answer, self.calls = answer, 0

            def generate(self, system, user, temperature=0.8, max_new_tokens=900):
                self.calls += 1
                if isinstance(self.answer, Exception):
                    raise self.answer
                return self.answer, {"tokens": 10}

        lit = "[Verse 1]\nLe soleil se lève\nNotre Shira"
        job = self._run_production("he", Engine(lit))
        meta = job.result["meta"]
        self.assertEqual((meta["translation"], meta["translation_kind"]), (lit, "litterale"))
        self.assertEqual(meta["translation_stats"]["tries"], 1)
        self.assertIn(("stop", "traduction"), job.timings)
        # Forme ratée : la traduction d'origine reste, signalée comme telle.
        job = self._run_production("he", Engine("Le soleil se lève et notre Shira"))
        meta = job.result["meta"]
        self.assertEqual((meta["translation"], meta["translation_kind"]), ("Traduction d'origine embellie", "origine"))
        # Erreur du modèle : jamais une raison de perdre les paroles.
        job = self._run_production("he", Engine(RuntimeError("llama")), translation="")
        meta = job.result["meta"]
        self.assertNotIn("translation", meta)
        self.assertIsNone(meta["translation_kind"])
        self.assertIn("RuntimeError", meta["translation_stats"]["error"])
        self.assertEqual(meta["lyrics"], "[Verse 1]\nהשמש עולה\nשירה שלנו")
        # Chanson en français (mots d'hébreu glissés) : pas de traduction littérale.
        eng = Engine(lit)
        job = self._run_production("fr", eng)
        self.assertEqual(eng.calls, 0)
        self.assertNotIn("translation_kind", job.result["meta"])

    def test_caracteres_invisibles_retires(self):
        r = lyrics.parse("TITRE: Le jardin\nPAROLES:\n[Verse 1]\nשיר \u2067\u202bשל\u202c\u2069 אהבה\u200f\n")
        self.assertEqual(r["lyrics"], "[Verse 1]\nשיר של אהבה")

    def test_reflexion_retiree_des_paroles(self):
        for head in ("<think>\nJe réfléchis.\n</think>\n\n", "<|channel>thought\nJe réfléchis.\n<channel|>"):
            r = lyrics.parse(head + "TITRE: Le jardin\nPAROLES:\n[Verse 1]\nUn vers ici")
            self.assertEqual(r["title"], "Le jardin")
            self.assertNotIn("réfléchis", r["lyrics"])


if __name__ == "__main__":
    unittest.main()
