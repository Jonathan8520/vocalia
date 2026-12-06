"""ACE-Step côté Vocalia (pipeline/acestep_env.py, song.generate) sans GPU ni poids : garde de VRAM calculée avant le
LM et découpage en lots, graines (générateur de torch semé à chaque appel), meta.batches (pics de mémoire par appel,
temps par phase), meta.lm_language et meta.vram_pic_go, VAE en float32, sonde NaN v2 (petit modèle torch sur CPU).
Lancer : cd kaggle && python3 -m unittest discover -s tests"""
import os
import random
import sys
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import acestep_env as ae  # noqa: E402
from pipeline import common, song  # noqa: E402

try:
    import torch
    from torch import nn
except ImportError:  # la sonde et le chargement du DiT ont besoin de torch ; le reste non
    torch = nn = None

needs_torch = unittest.skipIf(torch is None, "torch absent : sonde NaN et chargement du DiT non testés")
MU = "acestep.core.generation.handler.memory_utils"
REAL_DIT_GPU = ae._dit_gpu


def fake_memory_utils(free=2.67, fail=False, dit_types=None):
    """Bouchon du module de la garde d'ACE-Step (memory_utils, ca1e85f) : mêmes noms que ceux qu'importe batch_guard."""
    mu = types.ModuleType(MU)
    mu.calls = []

    def get_effective_free_vram_gb(index=0):
        mu.calls.append(index)
        if fail:
            raise RuntimeError("pas de CUDA")
        return free

    def _cuda_device_index(device):
        s = str(device)
        return int(s.split(":", 1)[1]) if s.startswith("cuda:") else 0

    mu.get_effective_free_vram_gb = get_effective_free_vram_gb
    mu._cuda_device_index = _cuda_device_index
    mu._is_cuda_device = lambda device: str(device).startswith("cuda")
    mu.get_dit_type_from_path = lambda path: (dit_types or {}).get(path, "turbo")
    pkgs = {}
    for name in ("acestep", "acestep.core", "acestep.core.generation", "acestep.core.generation.handler"):
        pkgs[name] = types.ModuleType(name)
        pkgs[name].__path__ = []
    pkgs["acestep.core.generation.handler"].memory_utils = mu
    pkgs[MU] = mu
    return mu, pkgs


def dit_handler(device="cuda", config_path="acestep-v15-turbo", model=True):
    return types.SimpleNamespace(device=device, model=object() if model else None,
                                 last_init_params={"config_path": config_path}, vocalia_nan=[])


class ReleaseTests(unittest.TestCase):
    """acestep_env.release : modèles d'ACE-Step libérés avant les paroles synchronisées sur CPU."""

    def setUp(self):
        mock.patch.object(ae, "log").start()
        self.addCleanup(mock.patch.stopall)

    def handlers(self):
        dit = types.SimpleNamespace(model=object(), vae=object(), text_encoder=object(), text_tokenizer=object(),
                                    silence_latent=object(), mlx_vae=None, device="cpu", dtype="float32")
        llm = types.SimpleNamespace(llm=object(), unloads=0)

        def unload():
            llm.unloads += 1
            llm.llm = None
        llm.unload = unload
        return dit, llm

    def test_libere_lm_dit_vae_encodeur(self):
        dit, llm = self.handlers()
        self.assertEqual(ae.release(dit, llm),
                         ["lm", "model", "vae", "text_encoder", "text_tokenizer", "silence_latent"])
        self.assertEqual((llm.unloads, llm.llm, dit.model, dit.vae, dit.text_encoder), (1, None, None, None, None))
        self.assertEqual((dit.device, dit.dtype), ("cpu", "float32"))  # le reste du gestionnaire est gardé
        self.assertEqual(ae.release(dit, llm), [])  # deuxième appel : rien à libérer, pas d'erreur
        self.assertEqual(llm.unloads, 1)

    def test_jamais_d_exception(self):
        dit, llm = self.handlers()

        def boom():
            raise RuntimeError("unload")
        llm.unload = boom
        self.assertEqual(ae.release(dit, llm)[:2], ["model", "vae"])  # le LM n'a pas pu, le DiT si
        self.assertEqual(ae.release(None, None), [])

    @unittest.skipIf(torch is None, "torch absent")
    def test_memoire_vraiment_rendue(self):
        import gc
        import weakref
        t = torch.zeros(10)
        dit = types.SimpleNamespace(model=t)
        ref = weakref.ref(t)
        del t
        ae.release(dit, None)
        gc.collect()
        self.assertIsNone(ref())


@needs_torch
class QuantizeLmTests(unittest.TestCase):
    """acestep_env.quantize_lm : LM en int8 dynamique sur CPU (banc d'essai lm_quant)."""

    def setUp(self):
        mock.patch.object(ae, "log").start()
        self.addCleanup(mock.patch.stopall)

    def model(self):
        torch.manual_seed(0)
        return nn.Sequential(nn.Linear(16, 32), nn.SiLU(), nn.Linear(32, 8)).eval()

    def test_couches_quantifiees_resultat_proche(self):
        m = self.model()
        x = torch.randn(2, 16)
        with torch.inference_mode():
            ref = m(x)
        llm = types.SimpleNamespace(llm=m, device="cpu")
        out = ae.quantize_lm(llm)
        self.assertEqual(out["linears"], 2)
        self.assertFalse(any(isinstance(x, nn.Linear) for x in m.modules()))
        with torch.inference_mode():
            got = llm.llm(x)
        self.assertLess(float((got - ref).abs().max()), 0.05)

    def test_rien_hors_cpu_ou_sans_lm(self):
        m = self.model()
        self.assertIsNone(ae.quantize_lm(types.SimpleNamespace(llm=m, device="cuda:1")))
        self.assertTrue(any(isinstance(x, nn.Linear) for x in m.modules()))
        self.assertIsNone(ae.quantize_lm(types.SimpleNamespace(llm=None, device="cpu")))


class GuardFormulaTests(unittest.TestCase):
    """Même formule que MemoryUtilsMixin._vram_guard_reduce_batch d'ACE-Step (vérifiée contre la vraie méthode)."""

    def test_per_sample(self):
        self.assertAlmostEqual(ae.guard_per_sample_gb(60), 0.5)
        self.assertAlmostEqual(ae.guard_per_sample_gb(180), 0.8)
        self.assertAlmostEqual(ae.guard_per_sample_gb(30), 0.5)  # jamais moins que pour une minute
        for d in (None, 0, -5):  # durée inconnue : la garde suppose 60 s
            self.assertAlmostEqual(ae.guard_per_sample_gb(d), 0.5)
        self.assertAlmostEqual(ae.guard_per_sample_gb(180, "xl_turbo"), 0.8 * 1.7)
        self.assertAlmostEqual(ae.guard_per_sample_gb(180, "base"), 1.6)
        self.assertAlmostEqual(ae.guard_per_sample_gb(60, "xl_base"), 0.5 * 1.7 * 2)
        self.assertAlmostEqual(ae.guard_per_sample_gb(60, ""), 0.5)

    def test_batch_t4_measured(self):
        # « VRAM pre-flight: 2.67 GB free » mesuré sur T4 (DiT, encodeur de texte et VAE en float32 sur cuda:0)
        self.assertEqual(ae.guard_batch(2.67, 60), 2)
        self.assertEqual(ae.guard_batch(2.67, 180), 1)  # chanson « standard » : une candidate par appel

    def test_batch_edges(self):
        self.assertEqual(ae.guard_batch(1.4, 180), 1)  # moins que la marge : 1
        self.assertEqual(ae.guard_batch(0.0, 60), 1)
        self.assertEqual(ae.guard_batch(1.9, 180), 1)
        self.assertEqual(ae.guard_batch(3.2, 180), 2)
        self.assertEqual(ae.guard_batch(5.08, 60), 7)
        self.assertEqual(ae.guard_batch(5.08, 60, "base"), 3)


class BatchGuardTests(unittest.TestCase):
    """batch_guard lit la mémoire libre avec les fonctions mêmes de la garde, sur le GPU du DiT."""

    def run_guard(self, h, duration, **kw):
        mu, pkgs = fake_memory_utils(**kw)
        with mock.patch.dict(sys.modules, pkgs), mock.patch.object(ae, "log"):
            return ae.batch_guard(h, duration), mu

    def test_standard_song(self):
        g, mu = self.run_guard(dit_handler(), 180, free=2.67)
        self.assertEqual(g["k"], 1)
        self.assertEqual(g["free_gib"], 2.67)
        self.assertAlmostEqual(g["per_sample_gib"], 0.8)
        self.assertEqual(g["margin_gib"], 1.5)
        self.assertEqual(g["dit_type"], "turbo")
        self.assertEqual(mu.calls, [0])

    def test_short_song(self):
        self.assertEqual(self.run_guard(dit_handler(), 60, free=2.67)[0]["k"], 2)

    def test_dit_gpu_index(self):
        _, mu = self.run_guard(dit_handler(device="cuda:1"), 60)
        self.assertEqual(mu.calls, [1])

    def test_dit_type_multiplier_only_with_model(self):
        types_ = {"acestep-v15-base": "base"}
        g, _ = self.run_guard(dit_handler(config_path="acestep-v15-base"), 60, free=5.08, dit_types=types_)
        self.assertEqual((g["k"], g["dit_type"]), (3, "base"))
        g, _ = self.run_guard(dit_handler(config_path="acestep-v15-base", model=False), 60, free=5.08,
                              dit_types=types_)
        self.assertEqual((g["k"], g["dit_type"]), (7, ""))  # comme la garde : pas de modèle, pas de multiplicateur

    def test_inactive(self):
        for dev in ("cpu", "mps"):
            g, mu = self.run_guard(dit_handler(device=dev), 180)
            self.assertIsNone(g["k"])
            self.assertEqual(mu.calls, [])
        g, _ = self.run_guard(dit_handler(), 180, fail=True)  # la garde laisse alors tout passer
        self.assertIsNone(g["k"])
        self.assertIn("RuntimeError", g["reason"])


class SeedsAndSizesTests(unittest.TestCase):
    def test_fixed_seed(self):
        self.assertEqual(ae.candidate_seeds(3, 42), [42, 43, 44])
        self.assertEqual(ae.candidate_seeds(1, 7), [7])
        self.assertEqual(ae.candidate_seeds(2, 2**32 - 1), [2**32 - 1, 0])
        self.assertEqual(ae.candidate_seeds(1, 2**32 + 5), [5])
        self.assertEqual(ae.candidate_seeds(0, 3), [3])

    def test_random_base_reproducible(self):
        a = ae.candidate_seeds(3, -1, rng=random.Random(5))
        b = ae.candidate_seeds(3, -1, rng=random.Random(5))
        self.assertEqual(a, b)
        self.assertEqual(len(set(a)), 3)
        self.assertEqual(ae.candidate_seeds(3, a[0]), a)  # relancer avec seed = première graine
        for s in (None, -1):
            seeds = ae.candidate_seeds(2, s)
            self.assertTrue(all(0 <= x < 2**32 for x in seeds))
            self.assertEqual(len(set(seeds)), 2)

    def test_batch_sizes(self):
        self.assertEqual(ae.batch_sizes(2, 1), [1, 1])
        self.assertEqual(ae.batch_sizes(3, 2), [2, 1])
        self.assertEqual(ae.batch_sizes(3, 1), [1, 1, 1])
        self.assertEqual(ae.batch_sizes(2, None), [2])
        self.assertEqual(ae.batch_sizes(3, 7), [3])
        self.assertEqual(ae.batch_sizes(1, 1), [1])

    def test_audio_finite(self):
        import numpy as np
        self.assertIsNone(ae.audio_finite({"path": "x.wav"}))
        self.assertTrue(ae.audio_finite({"tensor": np.zeros((2, 10), dtype=np.float32)}))
        self.assertFalse(ae.audio_finite({"tensor": np.array([[0.0, np.nan]])}))
        self.assertFalse(ae.audio_finite({"tensor": np.array([[np.inf, 0.0]])}))
        if torch is not None:
            self.assertTrue(ae.audio_finite({"tensor": torch.zeros(2, 10)}))
            self.assertFalse(ae.audio_finite({"tensor": torch.tensor([[0.0, float("nan")]])}))


class FakeAceStep:
    """generate_music, GenerationParams et GenerationConfig d'ACE-Step en bouchons. limit : lot que la garde laisserait
    passer (les audios au-delà sont jetés comme le fait ACE-Step) ; plan : comportement de chaque appel ; langs : langue
    devinée par la phase 1 de chaque appel ; time_costs : extra_outputs["time_costs"] rendu par chaque appel.
    lm=True : imite le tirage du LM d'ACE-Step (ca1e85f, voie « pt ») avec le générateur global de torch : phase 1
    (CoT) jamais semée, et sautée si bpm, tonalité, mesure et durée sont fournis (has_all_metas) ; phase 2 semée graine
    par graine seulement en lot de 2 ou plus (llm_inference.py:1184-1191, 1345), sans graine pour un appel de 1.
    gpu (FakeCuda) : imite la mémoire du GPU du DiT, pic de diffusion puis décodage VAE par dit.tiled_decode."""

    def __init__(self, limit=None, plan=None, langs=None, time_costs=None, lm=False, gpu=None,
                 diffusion_gib=0.41, decode_gib=0.84):
        self.limit, self.plan, self.calls = limit, plan or {}, []
        self.langs, self.time_costs, self.lm, self.gpu = langs or {}, time_costs, lm, gpu
        self.diffusion_gib, self.decode_gib = diffusion_gib, decode_gib

        class Params:
            def __init__(p, **kw):
                p.kw = kw

        class Config:
            def __init__(c, **kw):
                c.kw = kw

        self.api = (Params, Config, self.generate_music)

    def lm_codes(self, params, seeds):
        """Tirages du LM imité : [(phase 1, phase 2)] par graine."""
        def draw():
            return int(torch.randint(0, 2**31 - 1, (1,)).item())
        all_metas = all(params.kw.get(key) for key in ("bpm", "keyscale", "timesignature", "duration"))
        cot = None if all_metas else draw()
        if len(seeds) == 1:
            return [(cot, draw())]
        out = []
        for s in seeds:
            torch.manual_seed(s)
            out.append((cot, draw()))
        return out

    def generate_music(self, dit, llm, params, config, save_dir=None):
        i = len(self.calls)
        call = {"params": params, "config": config.kw, "probe_at_start": list(dit.vocalia_nan),
                "save_dir": save_dir, "torch_seed": torch.initial_seed() if torch is not None else None}
        self.calls.append(call)
        what = self.plan.get(i, "ok")
        if self.gpu is not None:  # encodeur de texte et diffusion : pic temporaire au-dessus des poids
            self.gpu.spike(self.diffusion_gib * config.kw["batch_size"])
        if what == "raise":
            raise RuntimeError("CUDA out of memory")
        if what == "slow":  # appel qui dure un peu (avancement : nouvel essai d'un envoi pendant la musique)
            time.sleep(0.4)
        if what == "fail":
            dit.vocalia_nan.append("model.encoder.lyric_encoder.layers.7.mlp")
            return types.SimpleNamespace(success=False, audios=[], error="Generation produced NaN or Inf latents",
                                         status_message="Error")
        seeds = config.kw["seeds"][:self.limit or config.kw["batch_size"]]
        codes = self.lm_codes(params, seeds) if self.lm else [None] * len(seeds)
        if self.gpu is not None and hasattr(dit, "tiled_decode"):
            call["decoded"] = dit.tiled_decode(None, self.decode_gib)  # comme generate_music_decode.py:173
        audios = []
        for j, s in enumerate(seeds):
            bad = what == "nan" or (what == "nan_first" and j == 0)
            audios.append({"path": f"{save_dir}/{s}.wav", "params": {"seed": s}, "codes": codes[j],
                           "tensor": [[0.0, float("nan") if bad else 0.1]]})
            if bad:
                dit.vocalia_nan.append("vae.decoder.block.3")
        extra = {"lm_metadata": {"language": self.langs.get(i, "fr"), "call": i}}
        if self.time_costs is not None:
            extra["time_costs"] = dict(self.time_costs)
        return types.SimpleNamespace(success=True, audios=audios, error=None, extra_outputs=extra)


GIB = 1024 ** 3


class FakeCuda:
    """torch.cuda en bouchon pour un GPU : mémoire allouée, pic depuis la dernière remise à zéro."""

    def __init__(self, alloc_gib=11.81, peak_gib=12.15):
        self.alloc, self.peak, self.resets = int(alloc_gib * GIB), int(peak_gib * GIB), 0

    def is_available(self):
        return True

    def memory_allocated(self, i=0):
        return self.alloc

    def max_memory_allocated(self, i=0):
        return self.peak

    def reset_peak_memory_stats(self, i=0):
        self.peak, self.resets = self.alloc, self.resets + 1

    def spike(self, gib):
        """Mémoire temporaire de gib Gio, libérée aussitôt : seul le pic change."""
        self.peak = max(self.peak, self.alloc + int(gib * GIB))


class GpuDit:
    """DiT factice sur cuda:0 dont tiled_decode est une méthode de classe, comme VaeDecodeMixin.tiled_decode."""

    def __init__(self, gpu):
        self.device, self.model, self.last_init_params = "cuda:0", object(), {"config_path": "acestep-v15-turbo"}
        self.vocalia_nan, self.gpu, self.decodes = [], gpu, 0

    def tiled_decode(self, latents, extra_gib=0.84):
        self.decodes += 1
        self.gpu.spike(extra_gib)
        return "wav"


KW = {"caption": "variété, voix de femme", "lyrics": "[Verse]\nla la", "vocal_language": "fr", "duration": 180,
      "inference_steps": 8, "thinking": True}


class GenerateCandidatesTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(ae, "log")
        patcher.start()
        self.addCleanup(patcher.stop)

    def gen(self, fake, seeds, k, dit=None):
        dit = dit or dit_handler(device="cpu")
        guard = {"k": k, "free_gib": 2.67, "per_sample_gib": 0.8, "margin_gib": 1.5}
        return ae.generate_candidates(dit, "llm", KW, seeds, "/tmp/gen", guard=guard, api=fake.api)

    def test_standard_song_two_calls(self):
        fake = FakeAceStep()
        audios, b = self.gen(fake, [42, 43], k=1)
        self.assertEqual([c["config"]["batch_size"] for c in fake.calls], [1, 1])
        self.assertEqual([c["config"]["seeds"] for c in fake.calls], [[42], [43]])
        self.assertTrue(all(c["config"]["use_random_seed"] is False for c in fake.calls))
        self.assertEqual([c["config"]["audio_format"] for c in fake.calls], ["wav", "wav"])
        self.assertEqual([c["params"].kw["seed"] for c in fake.calls], [42, 43])
        self.assertIsNot(fake.calls[0]["params"], fake.calls[1]["params"])  # GenerationParams neuf à chaque appel
        self.assertEqual(fake.calls[0]["params"].kw["caption"], KW["caption"])
        self.assertEqual([a["params"]["seed"] for a in audios], [42, 43])
        self.assertEqual([a["lm_metadata"]["call"] for a in audios], [0, 1])
        self.assertEqual((b["n"], b["k"], b["calls"], b["planned_calls"]), (2, 1, 2, 2))
        self.assertEqual(b["seeds"], [42, 43])
        self.assertEqual(b["free_gib"], 2.67)
        self.assertEqual([(d["size"], d["seeds"], d["got"]) for d in b["detail"]], [(1, [42], 1), (1, [43], 1)])
        self.assertNotIn("nan_first", b)
        self.assertNotIn("k", KW)  # params_kw non modifié

    def test_single_call_when_it_fits(self):
        fake = FakeAceStep()
        audios, b = self.gen(fake, [5, 6], k=2)
        self.assertEqual([c["config"]["seeds"] for c in fake.calls], [[5, 6]])
        self.assertEqual((b["calls"], len(audios)), (1, 2))
        audios, b = self.gen(FakeAceStep(), [5, 6, 7], k=None)  # garde inactive : un seul appel
        self.assertEqual((b["calls"], len(audios)), (1, 3))

    def test_three_candidates_k2(self):
        fake = FakeAceStep()
        audios, b = self.gen(fake, [1, 2, 3], k=2)
        self.assertEqual([c["config"]["seeds"] for c in fake.calls], [[1, 2], [3]])
        self.assertEqual([a["params"]["seed"] for a in audios], [1, 2, 3])
        self.assertEqual(b["calls"], 2)

    def test_guard_still_reduces(self):
        # Si la garde d'ACE-Step réduit quand même (mémoire changée entre-temps), les graines restantes suivent.
        fake = FakeAceStep(limit=1)
        audios, b = self.gen(fake, [10, 11, 12], k=3)
        self.assertEqual([c["config"]["seeds"] for c in fake.calls], [[10, 11, 12], [11], [12]])
        self.assertEqual([a["params"]["seed"] for a in audios], [10, 11, 12])
        self.assertEqual([d["got"] for d in b["detail"]], [1, 1, 1])
        self.assertEqual((b["planned_calls"], b["calls"]), (1, 3))

    def test_probe_reset_each_call(self):
        dit = dit_handler(device="cpu")
        dit.vocalia_nan.append("ancien incident")
        fake = FakeAceStep(plan={0: "nan_first"})
        audios, b = self.gen(fake, [1, 2], k=1, dit=dit)
        self.assertEqual([c["probe_at_start"] for c in fake.calls], [[], []])
        self.assertEqual(b["detail"][0]["nan_first"], ["vae.decoder.block.3"])
        self.assertEqual(b["nan_first"], ["vae.decoder.block.3"])
        self.assertEqual(b["detail"][0]["nonfinite"], [1])  # candidate non finie écartée
        self.assertEqual([a["params"]["seed"] for a in audios], [2])

    def test_failure_first_call(self):
        fake = FakeAceStep(plan={0: "fail"})
        with self.assertRaises(ae.GenerationFailed) as cm:
            self.gen(fake, [1, 2], k=1)
        e = cm.exception
        self.assertIn("generate_music : Generation produced NaN", str(e))
        self.assertIn("model.encoder.lyric_encoder.layers.7.mlp", str(e))
        self.assertEqual(e.nan_first, ["model.encoder.lyric_encoder.layers.7.mlp"])
        self.assertEqual((e.batches["calls"], e.batches["detail"][0]["got"]), (1, 0))
        self.assertEqual(len(fake.calls), 1)

    def test_exception_becomes_generation_failed(self):
        with self.assertRaises(ae.GenerationFailed) as cm:
            self.gen(FakeAceStep(plan={0: "raise"}), [1], k=1)
        self.assertIn("CUDA out of memory", str(cm.exception))
        self.assertEqual(cm.exception.nan_first, [])
        self.assertIsInstance(cm.exception, RuntimeError)

    def test_later_failure_keeps_ready_candidates(self):
        fake = FakeAceStep(plan={1: "raise"})
        audios, b = self.gen(fake, [1, 2], k=1)
        self.assertEqual([a["params"]["seed"] for a in audios], [1])
        self.assertIn("CUDA out of memory", b["detail"][1]["error"])
        self.assertEqual(b["calls"], 2)

    def test_all_nonfinite(self):
        with self.assertRaises(ae.GenerationFailed) as cm:
            self.gen(FakeAceStep(plan={0: "nan", 1: "nan"}), [1, 2], k=1)
        self.assertIn("Audio non fini", str(cm.exception))
        self.assertEqual(cm.exception.nan_first, ["vae.decoder.block.3"])
        self.assertEqual([d["nonfinite"] for d in cm.exception.batches["detail"]], [[1], [2]])

    def test_no_seed(self):
        with self.assertRaises(ValueError):
            self.gen(FakeAceStep(), [], k=1)

    def test_time_costs_kept_per_call(self):
        # Découpage d'ACE-Step par phase (inference.py:1073-1094) : de quoi recaler l'estimation de 180 s du Worker.
        tc = {"lm_phase1_time": 10.0461, "lm_phase2_time": 187.0, "dit_diffusion_time_cost": 13.7,
              "dit_vae_decode_time_cost": 22.04, "pipeline_total_time": 232.8, "flag": True, "note": "x"}
        _, b = self.gen(FakeAceStep(time_costs=tc), [1, 2], k=1)
        expected = {"lm_phase1_time": 10.05, "lm_phase2_time": 187.0, "dit_diffusion_time_cost": 13.7,
                    "dit_vae_decode_time_cost": 22.04, "pipeline_total_time": 232.8}
        self.assertEqual([d["time_costs"] for d in b["detail"]], [expected, expected])
        _, b = self.gen(FakeAceStep(), [1], k=1)
        self.assertNotIn("time_costs", b["detail"][0])
        _, b = self.gen(FakeAceStep(plan={1: "raise"}, time_costs=tc), [1, 2], k=1)
        self.assertNotIn("time_costs", b["detail"][1])  # appel en exception : pas de résultat


@needs_torch
class SeedTests(unittest.TestCase):
    """Graines : générateur global de torch semé avant chaque appel (seed_torch), sinon le LM d'ACE-Step tire au hasard
    en phase 1 et pour tout appel d'une seule candidate (FakeAceStep(lm=True) imite son code)."""

    def setUp(self):
        patcher = mock.patch.object(ae, "log")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(torch.random.set_rng_state, torch.random.get_rng_state())

    def codes(self, seeds, k, noise, kw=KW):
        torch.manual_seed(1000 + noise)  # état laissé par ce qui précède (autre chanson, Whisper...)
        torch.rand(noise % 7 + 1)
        fake = FakeAceStep(lm=True)
        audios, b = ae.generate_candidates(dit_handler(device="cpu"), "llm", kw, seeds, "/tmp/gen", guard={"k": k},
                                           api=fake.api)
        return {a["params"]["seed"]: a["codes"] for a in audios}, fake, b

    def test_single_seed_calls_reproducible(self):
        a, fake, b = self.codes([42, 43], 1, noise=1)
        again, _, _ = self.codes([42, 43], 1, noise=2)
        self.assertEqual(a, again)
        self.assertNotEqual(a[42], a[43])
        self.assertEqual([c["torch_seed"] for c in fake.calls], [42, 43])  # semé avec la graine de l'appel
        self.assertTrue(all("seeded" not in d for d in b["detail"]))

    def test_candidate_replayed_alone(self):
        # Chanson standard (k=1) : la candidate de graine 43 se rejoue seule avec candidates=1, seed=43.
        a, _, _ = self.codes([42, 43], 1, noise=1)
        alone, _, _ = self.codes([43], 1, noise=5)
        self.assertEqual(alone[43], a[43])

    def test_batch_call_reproducible(self):
        a, fake, _ = self.codes([7, 8], 2, noise=1)
        again, _, _ = self.codes([7, 8], 2, noise=3)
        self.assertEqual(a, again)  # la phase 1, jamais semée par ACE-Step, l'est par la première graine
        self.assertEqual(fake.calls[0]["torch_seed"], 7)
        self.assertEqual(a[7][0], a[8][0])  # une seule phase 1 par appel

    def test_without_seeding_not_reproducible(self):
        # Le défaut corrigé : sans seed_torch, un appel d'une graine dépend de l'état laissé par ce qui précède.
        with mock.patch.object(ae, "seed_torch", return_value=True):
            a, _, _ = self.codes([42, 43], 1, noise=1)
            again, _, _ = self.codes([42, 43], 1, noise=2)
        self.assertNotEqual(a, again)

    def test_split_matters_when_phase1_runs(self):
        # Pas d'égalité promise entre découpages : phase 1 tirée par appel, pas de nouvelle graine avant la phase 2
        # d'un appel de 1 (cas de song.py, qui ne fournit pas la mesure).
        one, _, _ = self.codes([7, 8], 1, noise=1)
        two, _, _ = self.codes([7, 8], 2, noise=1)
        self.assertNotEqual(one[8], two[8])

    def test_phase1_skipped_codes_independent_of_split(self):
        # pron_bench fournit bpm, tonalité, mesure et durée : phase 1 sautée, mêmes tirages du LM que k vaille 1 ou 2.
        kw = dict(KW, bpm=100, keyscale="G major", timesignature="4", duration=48)
        one, _, _ = self.codes([11, 23], 1, noise=1, kw=kw)
        two, _, _ = self.codes([11, 23], 2, noise=4, kw=kw)
        self.assertEqual(one, two)

    def test_seed_torch(self):
        self.assertTrue(ae.seed_torch(2**32 + 5))
        self.assertEqual(torch.initial_seed(), 5)
        with mock.patch.object(torch, "manual_seed", side_effect=RuntimeError("indisponible")):
            self.assertFalse(ae.seed_torch(1))
        with mock.patch.object(ae, "seed_torch", return_value=False):
            _, _, b = self.codes([1], 1, noise=0)
        self.assertIs(b["detail"][0]["seeded"], False)


class PeakTests(unittest.TestCase):
    """Pics de mémoire du GPU du DiT par appel (diffusion, puis décodage VAE) et pic du job pour meta.vram_pic_go."""

    def setUp(self):
        self.gpu = FakeCuda()  # mesuré sur T4 : 11,81 Gio alloués avant le décodage, pic de 12,15 au chargement
        _, pkgs = fake_memory_utils(free=2.67)
        patchers = [mock.patch.object(ae, "log"), mock.patch.dict(sys.modules, pkgs),
                    mock.patch.object(ae, "_dit_gpu",
                                      lambda h: (self.gpu, 0) if str(getattr(h, "device", "")).startswith("cuda")
                                      else None)]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.dit = GpuDit(self.gpu)

    def gen(self, fake, seeds, k):
        return ae.generate_candidates(self.dit, "llm", KW, seeds, "/tmp/gen", guard={"k": k}, api=fake.api)

    def test_standard_song_each_call_measured(self):
        _, b = self.gen(FakeAceStep(gpu=self.gpu), [42, 43], 1)
        self.assertEqual(b["peak_load_gib"], 12.15)
        for d in b["detail"]:  # l'appel 2 est mesuré aussi (avant : pic cumulé, None s'il n'augmentait pas)
            self.assertEqual((d["free_gib"], d["alloc_gib"]), (2.67, 11.81))
            self.assertEqual(d["peak_diffusion_gib"], 12.22)  # 11,81 + 0,41 d'activations
            self.assertEqual(d["peak_decode_gib"], 12.65)     # 11,81 + 0,84 pour les tuiles du VAE
            self.assertNotIn("peak_gib", d)
        self.assertEqual(self.dit.decodes, 2)
        self.assertNotIn("tiled_decode", vars(self.dit))  # surcharge retirée : la méthode de la classe revient
        # meta.vram_pic_go en Go : 12,65 Gio = 13,58 Go (le pic de la T4 n° 0 mesuré le 2026-12-06)
        self.assertEqual(ae.merge_peak_go({"cuda:0": 12.6, "cuda:1": 8.31}, self.dit),
                         {"cuda:0": 13.58, "cuda:1": 8.31})

    def test_batch_of_two_diffusion_peak(self):
        _, b = self.gen(FakeAceStep(gpu=self.gpu), [5, 6], 2)
        self.assertEqual(b["detail"][0]["peak_diffusion_gib"], 12.63)  # 2 x 0,41
        self.assertEqual(b["detail"][0]["peak_decode_gib"], 12.65)     # tuiles : échantillon par échantillon

    def test_failure_before_decode(self):
        with self.assertRaises(ae.GenerationFailed) as cm:
            self.gen(FakeAceStep(gpu=self.gpu, plan={0: "raise"}), [1], 1)
        d = cm.exception.batches["detail"][0]
        self.assertEqual(d["peak_gib"], 12.22)
        self.assertNotIn("peak_decode_gib", d)
        self.assertNotIn("tiled_decode", vars(self.dit))

    def test_instance_override_restored(self):
        own = mock.Mock(return_value="wav")
        self.dit.tiled_decode = own
        self.gen(FakeAceStep(gpu=self.gpu), [1], 1)
        self.assertIs(vars(self.dit)["tiled_decode"], own)
        self.assertEqual(own.call_count, 1)

    def test_merge_peak(self):
        self.gen(FakeAceStep(gpu=self.gpu), [1], 1)
        self.assertEqual(ae.merge_peak_go({"cuda:0": 14.2}, self.dit), {"cuda:0": 14.2})  # pic courant plus haut
        self.assertEqual(ae.merge_peak_go(None, self.dit), {"cuda:0": 13.58})
        cpu = dit_handler(device="cpu")
        self.assertEqual(ae.merge_peak_go({"cuda:0": 1.0}, cpu), {"cuda:0": 1.0})
        _, b = ae.generate_candidates(cpu, "llm", KW, [1], "/tmp/gen", guard={"k": 1}, api=FakeAceStep().api)
        self.assertFalse([key for key in b["detail"][0] if "peak" in key or "gib" in key])
        self.assertNotIn("peak_load_gib", b)

    @needs_torch
    def test_real_gpu_detection(self):
        # La vraie _dit_gpu (remplacée ailleurs dans cette classe) : GPU du DiT d'après son device, None sans CUDA.
        with mock.patch.object(torch.cuda, "is_available", return_value=False):
            self.assertIsNone(REAL_DIT_GPU(self.dit))
        with mock.patch.object(torch.cuda, "is_available", return_value=True):
            self.assertEqual(REAL_DIT_GPU(self.dit), (torch.cuda, 0))
            self.assertEqual(REAL_DIT_GPU(dit_handler(device="cuda:1")), (torch.cuda, 1))
            self.assertIsNone(REAL_DIT_GPU(dit_handler(device="cpu")))


class SongGenerateTests(unittest.TestCase):
    """song.generate : k avant le LM, graines, meta.batches et meta.nan_first."""

    def setUp(self):
        for target in (ae, song):
            patcher = mock.patch.object(target, "log")
            patcher.start()
            self.addCleanup(patcher.stop)
        self.job = types.SimpleNamespace(result={"meta": {}})

    def run_song(self, fake, n, duration, seed, free=2.67):
        _, pkgs = fake_memory_utils(free=free)
        with mock.patch.dict(sys.modules, pkgs):
            return song.generate(self.job, dit_handler(), "llm", dict(KW, duration=duration), n, duration, seed,
                                 "/tmp/gen", api=fake.api)

    def test_standard_song_keeps_two_candidates(self):
        fake = FakeAceStep()
        audios = self.run_song(fake, 2, 180, 42)
        b = self.job.result["meta"]["batches"]
        self.assertEqual((b["n"], b["k"], b["calls"]), (2, 1, 2))
        self.assertEqual(b["seeds"], [42, 43])
        self.assertEqual(len(audios), 2)
        self.assertNotIn("nan_first", self.job.result["meta"])

    def test_short_song_one_call(self):
        fake = FakeAceStep()
        self.run_song(fake, 2, 60, 7)
        b = self.job.result["meta"]["batches"]
        self.assertEqual((b["n"], b["k"], b["calls"]), (2, 2, 1))
        self.assertEqual(fake.calls[0]["config"]["seeds"], [7, 8])

    def test_random_seed_recorded(self):
        audios = self.run_song(FakeAceStep(), 2, 180, -1)
        seeds = self.job.result["meta"]["batches"]["seeds"]
        self.assertEqual(seeds[1], (seeds[0] + 1) % 2**32)
        self.assertEqual([a["params"]["seed"] for a in audios], seeds)

    def test_failure_writes_nan_first(self):
        with self.assertRaises(ae.GenerationFailed):
            self.run_song(FakeAceStep(plan={0: "fail"}), 2, 180, 1)
        meta = self.job.result["meta"]
        self.assertEqual(meta["nan_first"], ["model.encoder.lyric_encoder.layers.7.mlp"])
        self.assertEqual(meta["batches"]["calls"], 1)

    def test_partial_trouble_writes_nan_first(self):
        audios = self.run_song(FakeAceStep(plan={1: "nan"}), 2, 180, 1)
        self.assertEqual(len(audios), 1)
        self.assertEqual(self.job.result["meta"]["nan_first"], ["vae.decoder.block.3"])


class FakeWorker:
    """Faux Worker de progress_url : garde les corps reçus (dans l'ordre) ; stop(body) -> répond {"stop": true} à partir
    de ce message (chanson supprimée) ; fail : le réseau est coupé (exception à chaque POST)."""
    URL = "https://worker.invalid/api/progress/job000000001?exp=1&sig=s"

    def __init__(self, stop=None, fail=False):
        self.bodies, self.urls, self.stop, self.fail, self.stopped = [], [], stop, fail, False

    def __call__(self, url, body, timeout=10):
        self.urls.append(url)
        self.bodies.append(dict(body))
        if self.fail:
            raise OSError("réseau coupé")
        self.stopped = self.stopped or bool(self.stop and self.stop(body))
        return {"ok": True, "stop": self.stopped}

    def steps(self):
        return [(b["step"], b.get("done"), b.get("total")) for b in self.bodies]


class SongRunTests(unittest.TestCase):
    """song.run de bout en bout avec ACE-Step, Whisper et ffmpeg en bouchons : chanson standard, 2 candidates."""

    class Job:
        def __init__(self, params):
            self.params = params
            self.result = {"ok": False, "timings": {}, "outputs": {}, "qa": {}, "meta": {}, "error": None}

        def start(self, name):
            pass

        def stop(self, name):  # comme common.Job.stop : note la durée et la renvoie
            self.result["timings"][name] = 0.0
            return 0.0

        def save(self):  # instantané de ce que le Worker relirait si la session était tuée ici
            import copy
            self.saved = copy.deepcopy(self.result)

    def run_standard(self, gpu=None, peaks=None, gpus=2, fails=(), plan=None, extra=None, transcribers=None,
                     worker=None):
        """Chanson standard, 2 candidates, graine 42 ; gpu : FakeCuda du GPU du DiT (sinon pas de CUDA) ; gpus : nombre
        de GPU vus par song (0 : session Kaggle sans GPU) ; fails : graines dont la candidate échoue aux contrôles ;
        plan : comportement de chaque appel d'ACE-Step (FakeAceStep) ; worker : faux Worker (FakeWorker) qui reçoit
        l'avancement sur progress_url (job.stopped : l'arrêt demandé, common.Stopped)."""
        import tempfile
        fake = FakeAceStep(langs={1: "he"}, gpu=gpu, plan=plan)  # chaque appel a sa phase 1 : langue devinée propre
        inference = types.ModuleType("acestep.inference")
        inference.GenerationParams, inference.GenerationConfig, inference.generate_music = fake.api
        inference.create_sample = mock.Mock(side_effect=AssertionError("paroles fournies : pas de create_sample"))
        _, pkgs = fake_memory_utils(free=2.67)
        pkgs["acestep.inference"] = inference
        pkgs["acestep"].inference = inference
        dit = dit_handler()

        self.checked = []

        def report(path, lyrics, tr, **kw):  # la graine 43 est la plus intelligible
            self.checked.append(path)
            ok = not any(f"/{x}.wav" in path for x in fails)
            return {"verdict": {"pass": ok}, "intelligibility": {"recall": 0.9 if "43" in path else 0.5},
                    "signal": {"duration_s": 179.5}}

        def mp3(src, dst):
            with open(dst, "wb") as f:
                f.write(b"ID3")

        self.release = mock.Mock(return_value=["lm", "model"])
        self.released_before_sync = []

        self.sync_tr, self.saved_before_sync = [], []

        def sync(*a, **k):
            self.released_before_sync.append(self.release.called)
            self.sync_tr.append(a[0])
            self.saved_before_sync.append(getattr(job, "saved", None))
            return None, {"seconds": 0.0}

        job = self.Job({"type": "song", "lyrics": "[Verse]\nUne chanson pour toi\n[Chorus]\nLa la la",
                        "style": "variete", "voice": "femme", "duration": "standard", "candidates": 2, "seed": 42,
                        "keep_candidates": True, **(extra or {})})
        if worker is not None:
            job.params["progress_url"] = FakeWorker.URL
        self.post = worker or mock.Mock(return_value={"stop": False})
        dit_gpu = (lambda h: (gpu, 0)) if gpu is not None else REAL_DIT_GPU
        self.load = mock.Mock(return_value=(dit, "llm"))
        self.transcriber = mock.Mock(return_value=types.SimpleNamespace(source="t"), side_effect=transcribers)
        with tempfile.TemporaryDirectory() as work, mock.patch.dict(sys.modules, pkgs), \
                mock.patch.multiple(song, WORK=work, TMP=work, log=mock.DEFAULT, gpu_report=mock.DEFAULT,
                                    peak_vram_gb=mock.Mock(return_value=peaks or {"cuda:0": 13.6}), full_report=report,
                                    encode_mp3=mp3, Transcriber=self.transcriber,
                                    cpu_setup=mock.Mock(return_value={"threads": 4, "threads_default": 2, "nproc": 4}),
                                    ram_peak_gib=mock.Mock(return_value=1.5),
                                    sync_lyrics=sync, _gpus=lambda: gpus, post_json=self.post), \
                mock.patch.multiple(ae, install=mock.DEFAULT, checkpoints=mock.Mock(return_value=("ck", "cache")),
                                    load=self.load, log=mock.DEFAULT, _dit_gpu=dit_gpu, release=self.release):
            job.stopped = None
            try:
                song.run(job)
            except common.Stopped as e:
                job.stopped = e
            files = sorted(os.listdir(work))
        return job, fake, files

    def test_standard_song(self):
        job, fake, files = self.run_standard()
        meta = job.result["meta"]
        self.assertEqual((meta["batches"]["n"], meta["batches"]["k"], meta["batches"]["calls"]), (2, 1, 2))
        self.assertEqual([c["config"]["seeds"] for c in fake.calls], [[42], [43]])
        self.assertEqual([c["params"].kw["duration"] for c in fake.calls], [180, 180])
        self.assertEqual([r["seed"] for r in job.result["qa"]["candidates"]], [42, 43])
        self.assertEqual(job.result["qa"]["chosen"], 1)
        self.assertEqual(meta["lm_language"], "he")  # celle de la candidate livrée, pas de la candidate 0
        self.assertEqual([r["lm_language"] for r in job.result["qa"]["candidates"]], ["fr", "he"])
        self.assertEqual(meta["vram_pic_go"], {"cuda:0": 13.6})  # sans CUDA, le pic de common reste tel quel
        self.assertEqual(meta["duration_target_s"], 180)
        self.assertNotIn("nan_first", meta)
        self.assertEqual(job.result["outputs"]["audio"], "chanson.mp3")
        self.assertIn("generation_musique", job.result["timings"])
        self.assertEqual(files, ["candidat_0.mp3", "chanson.mp3"])

    def test_appareils_avec_deux_gpu(self):
        job, _, _ = self.run_standard()
        self.release.assert_not_called()  # sur GPU, Whisper a son propre GPU : ACE-Step reste chargé
        self.load.assert_called_once_with(lm="acestep-5Hz-lm-1.7B", device="cuda")
        self.transcriber.assert_called_once_with(device="cuda:1")
        self.assertNotIn("cpu", job.result["meta"])

    def test_session_sans_gpu(self):
        # Session Kaggle CPU (D21) : DiT, LM et Whisper sur CPU, même contrat ; une candidate coûte ~20 min sur CPU :
        # la première passe les contrôles, on s'arrête là (pas de seconde candidate).
        job, fake, files = self.run_standard(gpus=0, peaks={})
        self.load.assert_called_once_with(lm="acestep-5Hz-lm-1.7B", device="cpu")
        self.transcriber.assert_called_once_with(device="cpu")
        meta = job.result["meta"]
        self.assertEqual(meta["cpu"], {"threads": 4, "threads_default": 2, "nproc": 4, "ram_pic_gio_musique": 1.5,
                                       "liberes": ["lm", "model"], "ram_pic_gio": 1.5})
        # ACE-Step libéré une fois la musique faite, avant les paroles synchronisées (session CPU tuée sinon)
        self.release.assert_called_once()
        self.assertIs(self.release.call_args[0][1], "llm")
        self.assertEqual(self.released_before_sync, [True])
        self.assertEqual([c["config"]["seeds"] for c in fake.calls], [[42]])
        b = meta["batches"]
        self.assertEqual((b["n"], b["calls"], b["planned_calls"], b["seeds"], b["sequential"]), (2, 1, 2, [42], True))
        self.assertEqual(len(b["detail"]), 1)
        self.assertEqual(files, ["chanson.mp3"])
        self.assertEqual(([r["seed"] for r in job.result["qa"]["candidates"]], job.result["qa"]["chosen"]), ([42], 0))
        self.assertTrue({"generation_musique", "controles"} <= set(job.result["timings"]))
        self.assertNotIn("vram_pic_go", meta)

    def test_sans_gpu_seconde_candidate_si_echec(self):
        job, fake, files = self.run_standard(gpus=0, peaks={}, fails=(42,))
        self.release.assert_called_once()  # après la seconde candidate seulement (le DiT servait encore)
        self.assertEqual(self.released_before_sync, [True])
        # Whisper libéré avant la seconde candidate (mémoire), rechargé pour la contrôler
        self.assertEqual(self.transcriber.call_args_list, [mock.call(device="cpu")] * 2)
        self.assertEqual([c["config"]["seeds"] for c in fake.calls], [[42], [43]])
        b = job.result["meta"]["batches"]
        self.assertEqual((b["calls"], b["seeds"], len(b["detail"])), (2, [42, 43], 2))
        self.assertEqual(([r["seed"] for r in job.result["qa"]["candidates"]], job.result["qa"]["chosen"]),
                         ([42, 43], 1))
        self.assertEqual(files, ["candidat_0.mp3", "chanson.mp3"])

    def test_sans_gpu_deux_echecs_la_meilleure_livree(self):
        job, fake, _ = self.run_standard(gpus=0, peaks={}, fails=(42, 43))
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(job.result["qa"]["chosen"], 1)  # aucune ne passe : la plus intelligible, comme sur GPU

    def test_sans_gpu_seconde_generation_impossible(self):
        # La première a échoué aux contrôles, la seconde ne se génère pas : on livre la première plutôt que rien.
        job, fake, files = self.run_standard(gpus=0, peaks={}, fails=(42,), plan={1: "raise"})
        self.assertEqual(len(fake.calls), 2)
        b = job.result["meta"]["batches"]
        self.assertEqual(b["calls"], 2)
        self.assertIn("stopped", b)
        self.assertEqual(([r["seed"] for r in job.result["qa"]["candidates"]], files), ([42], ["chanson.mp3"]))
        # Whisper, libéré avant la seconde candidate, est rechargé pour les paroles synchronisées (revue du
        # 2026-12-06 : il restait à None et la chanson perdait ses paroles synchronisées en silence).
        self.assertEqual(len(self.sync_tr), 1)
        self.assertIsNotNone(self.sync_tr[0])
        self.assertEqual(self.transcriber.call_count, 2)
        # result.json réécrit avant les paroles synchronisées : cumul des appels et mesures de mémoire.
        saved = self.saved_before_sync[0]
        self.assertEqual((saved["meta"]["batches"]["calls"], saved["meta"]["batches"]["sequential"]), (2, True))
        self.assertEqual(saved["meta"]["cpu"]["liberes"], ["lm", "model"])

    def test_sans_gpu_whisper_impossible_a_recharger(self):
        # Revue du 2026-12-06 : la vraie cause (mémoire, cache) va dans qa.lyrics_sync, pas une AttributeError sur None.
        job, _, files = self.run_standard(gpus=0, peaks={}, fails=(42,), plan={1: "raise"},
                                          transcribers=[types.SimpleNamespace(source="t"), MemoryError("plus de place")])
        self.assertEqual(self.sync_tr, [])  # pas d'appel à sync_lyrics sans Whisper
        self.assertEqual(job.result["qa"]["lyrics_sync"], {"error": "Whisper indisponible : MemoryError: plus de place",
                                                           "seconds": 0.0})
        self.assertIsNone(job.result["meta"]["lyrics_timing"])  # paroles fixes sur le site
        self.assertEqual(files, ["chanson.mp3"])  # la chanson est livrée quand même

    def test_sans_gpu_toutes_les_candidates_pour_le_banc(self):
        # all_candidates (banc d'essai) : la seconde est faite même si la première passe les contrôles.
        job, fake, files = self.run_standard(gpus=0, peaks={}, extra={"all_candidates": True})
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(len(job.result["qa"]["candidates"]), 2)
        self.assertEqual(sorted(files), ["candidat_0.mp3", "chanson.mp3"])

    def test_options_du_banc_lm(self):
        # thinking=False : pas de codes audio du LM ; lm_quant=int8 : LM quantifié, sur CPU seulement.
        with mock.patch.object(ae, "quantize_lm", return_value={"linears": 3}) as q:
            job, fake, _ = self.run_standard(gpus=0, peaks={}, extra={"thinking": False, "lm_quant": "int8"})
            self.assertEqual(job.result["meta"]["cpu"]["lm_quant"], {"linears": 3})
            self.assertEqual(q.call_count, 1)
            self.assertTrue(all(c["params"].kw["thinking"] is False for c in fake.calls))
            job, fake, _ = self.run_standard(gpus=2, peaks={"cuda:0": 13.6}, extra={"lm_quant": "int8"})
            self.assertEqual(q.call_count, 1)  # GPU : rien
            self.assertTrue(all(c["params"].kw["thinking"] is True for c in fake.calls))

    def test_autre_lm_pour_le_banc(self):
        # lm_model (banc d'essai) : LM téléchargé à une révision épinglée, puis chargé à la place du 1.7B.
        with mock.patch.object(ae, "extra_lm", side_effect=lambda n: n) as x:
            job, _, _ = self.run_standard(gpus=0, peaks={}, extra={"lm_model": "acestep-5Hz-lm-0.6B"})
            self.assertEqual(x.call_args.args, ("acestep-5Hz-lm-0.6B",))
            self.assertEqual(self.load.call_args.kwargs["lm"], "acestep-5Hz-lm-0.6B")
            self.assertEqual(job.result["meta"]["lm_model"], "acestep-5Hz-lm-0.6B")
            job, _, _ = self.run_standard(gpus=0, peaks={})
            self.assertEqual(x.call_count, 1)  # production : rien de téléchargé, LM 1.7B
            self.assertEqual(self.load.call_args.kwargs["lm"], "acestep-5Hz-lm-1.7B")
            self.assertNotIn("lm_model", job.result["meta"])

    def test_extra_lm_revision_et_empreinte(self):
        import hashlib
        import tempfile
        with self.assertRaises(ValueError):
            ae.extra_lm("../evil")
        name = "acestep-5Hz-lm-0.6B"
        repo, rev, sums = ae.EXTRA_LMS[name]
        hub = types.ModuleType("huggingface_hub")
        with tempfile.TemporaryDirectory() as ck:
            def dl(r, local_dir, revision, content=b"poids"):
                os.makedirs(local_dir, exist_ok=True)
                with open(os.path.join(local_dir, "model.safetensors"), "wb") as f:
                    f.write(content)
            hub.snapshot_download = mock.Mock(side_effect=dl)
            with mock.patch.dict(sys.modules, {"huggingface_hub": hub}), mock.patch.object(ae, "log"):
                with self.assertRaises(RuntimeError):  # empreinte différente : refusé
                    ae.extra_lm(name, ck)
                self.assertEqual(hub.snapshot_download.call_args.args, (repo,))
                self.assertEqual(hub.snapshot_download.call_args.kwargs["revision"], rev)
                good = {"model.safetensors": hashlib.sha256(b"poids").hexdigest()}
                with mock.patch.dict(ae.EXTRA_LMS, {name: (repo, rev, good)}):
                    self.assertEqual(ae.extra_lm(name, ck), name)
                    # Cache Kaggle monté : pas de téléchargement, mêmes empreintes vérifiées.
                    with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as ck2:
                        os.makedirs(os.path.join(src, name))
                        with open(os.path.join(src, name, "model.safetensors"), "wb") as f:
                            f.write(b"poids")
                        hub.snapshot_download.reset_mock()
                        with mock.patch.object(ae, "find_input_dir", return_value=os.path.join(src, name)):
                            self.assertEqual(ae.extra_lm(name, ck2), name)
                        hub.snapshot_download.assert_not_called()
                        self.assertTrue(os.path.exists(os.path.join(ck2, name, "model.safetensors")))

    def test_sans_gpu_aucune_candidate(self):
        with self.assertRaises(ae.GenerationFailed):
            self.run_standard(gpus=0, peaks={}, plan={0: "raise"})

    # ---------- avancement envoyé au Worker (progress_url) et arrêt d'une chanson supprimée ----------

    def test_avancement_sans_gpu_dans_l_ordre(self):
        # Session CPU, la première candidate échoue : musique et contrôles de chaque candidate (numéro à partir de 1,
        # 2 au plus), puis paroles synchronisées et MP3. Rien d'autre que des étapes et des nombres.
        w = FakeWorker()
        job, fake, files = self.run_standard(gpus=0, peaks={}, fails=(42,), worker=w)
        self.assertIsNone(job.stopped)
        self.assertEqual(w.steps(), [("musique", 1, 2), ("controles", 1, 2), ("musique", 2, 2), ("controles", 2, 2),
                                     ("synchro", None, None), ("encodage", None, None)])
        self.assertTrue(all(set(b) <= {"step", "done", "total"} for b in w.bodies))
        self.assertEqual(set(w.urls), {FakeWorker.URL})
        self.assertEqual(files, ["candidat_0.mp3", "chanson.mp3"])
        self.assertNotIn("stopped", job.result)

    def test_avancement_premiere_candidate_reussie(self):
        # La première passe : jamais de message « musique 2 » (le Worker n'annonce donc pas de seconde candidate).
        w = FakeWorker()
        job, fake, _ = self.run_standard(gpus=0, peaks={}, worker=w)
        self.assertEqual(w.steps(), [("musique", 1, 2), ("controles", 1, 2), ("synchro", None, None),
                                     ("encodage", None, None)])
        self.assertEqual(len(fake.calls), 1)

    def test_avancement_sur_gpu(self):
        # Sur GPU, les candidates sont faites en lots : un message pour la musique, un pour les contrôles.
        w = FakeWorker()
        job, fake, files = self.run_standard(worker=w)
        self.assertEqual(w.steps(), [("musique", 1, 2), ("controles", 1, 2), ("synchro", None, None),
                                     ("encodage", None, None)])
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(files, ["candidat_0.mp3", "chanson.mp3"])

    def test_avancement_erreurs_reseau_sans_effet(self):
        # Réseau coupé (ou Worker en panne) : la chanson est faite comme sans avancement.
        w = FakeWorker(fail=True)
        job, fake, files = self.run_standard(gpus=0, peaks={}, fails=(42,), worker=w)
        ref, ref_fake, ref_files = self.run_standard(gpus=0, peaks={}, fails=(42,))
        self.assertIsNone(job.stopped)
        deadline = time.time() + 5  # le fil d'avancement finit seul : la fin du job n'attend pas un Worker injoignable
        while len(w.bodies) < 6 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(w.bodies), 6)  # tous tentés, aucun n'a arrêté la chanson
        self.assertEqual((files, job.result["qa"]["chosen"], len(fake.calls)), (ref_files, 1, len(ref_fake.calls)))
        self.assertEqual(job.result["outputs"], ref.result["outputs"])

    def test_avancement_envoi_en_echec_refait(self):
        # Le POST « musique 2/2 » échoue une fois (5xx passager, coupure) : il est refait pendant la musique, le Worker
        # sait que la seconde candidate a commencé (revue du 2026-12-06 : sinon il gardait l'étape « controles 1/2 »).
        class Flaky(FakeWorker):
            def __call__(self, url, body, timeout=10):
                if body["step"] == "musique" and body.get("done") == 2 and not getattr(self, "failed", False):
                    self.failed = True
                    self.bodies.append(dict(body))
                    raise OSError("502 passager")
                return super().__call__(url, body, timeout)

        w = Flaky()
        with mock.patch.object(common.Progress, "RETRY_S", (0.05, 0.1)):
            job, fake, files = self.run_standard(gpus=0, peaks={}, fails=(42,), worker=w, plan={1: "slow"})
        self.assertIsNone(job.stopped)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(w.steps(), [("musique", 1, 2), ("controles", 1, 2), ("musique", 2, 2), ("musique", 2, 2),
                                     ("controles", 2, 2), ("synchro", None, None), ("encodage", None, None)])

    def test_avancement_worker_lent_jamais_bloquant(self):
        # Worker qui ne répond pas : chaque début d'étape attend sa réponse au plus WAIT_S, la chanson est livrée.
        gate = threading.Event()

        def stuck(url, body, timeout=10):
            gate.wait(5)
            return {"stop": False}

        self.addCleanup(gate.set)
        with mock.patch.multiple(common.Progress, WAIT_S=0.05, CLOSE_S=0.05):
            job, _, files = self.run_standard(gpus=0, peaks={}, worker=stuck)
        self.assertIsNone(job.stopped)
        self.assertEqual(files, ["chanson.mp3"])

    def test_arret_avant_une_nouvelle_candidate(self):
        # Chanson supprimée pendant les contrôles de la première (qui échoue) : pas de seconde candidate, Whisper
        # n'est pas libéré pour elle, ni paroles synchronisées ni MP3 ; les appels faits restent dans result.json.
        w = FakeWorker(stop=lambda b: b["step"] == "musique" and b.get("done") == 2)
        job, fake, files = self.run_standard(gpus=0, peaks={}, fails=(42,), worker=w)
        self.assertIsInstance(job.stopped, common.Stopped)
        self.assertEqual(job.stopped.where, "musique")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(self.transcriber.call_count, 1)
        self.assertEqual((self.sync_tr, files), ([], []))
        self.assertEqual(job.saved["meta"]["batches"]["calls"], 1)
        self.assertEqual(w.steps()[-1], ("musique", 2, 2))

    def test_arret_avant_les_controles(self):
        # Chanson supprimée pendant la musique : l'arrêt est lu au début des contrôles, qui ne sont pas faits.
        w = FakeWorker(stop=lambda b: b["step"] == "controles")
        job, fake, files = self.run_standard(gpus=0, peaks={}, worker=w)
        self.assertEqual(job.stopped.where, "controles")
        self.assertEqual((len(fake.calls), self.checked, files), (1, [], []))
        self.release.assert_not_called()

    def test_arret_avant_les_paroles_synchronisees_et_le_mp3(self):
        for step in ("synchro", "encodage"):
            with self.subTest(step=step):
                w = FakeWorker(stop=lambda b, step=step: b["step"] == step)
                job, _, files = self.run_standard(gpus=0, peaks={}, worker=w)
                self.assertEqual(job.stopped.where, step)
                self.assertEqual(len(self.sync_tr), 0 if step == "synchro" else 1)
                self.assertEqual(files, [])  # aucun MP3
                self.assertEqual(w.steps()[-1][0], step)

    def test_arret_avant_la_musique(self):
        # Supprimée pendant l'installation ou le chargement : aucune candidate.
        w = FakeWorker(stop=lambda b: True)
        job, fake, files = self.run_standard(worker=w)
        self.assertEqual((job.stopped.where, len(fake.calls), files), ("musique", 0, []))

    def test_sans_lien_aucun_message(self):
        # Worker plus ancien ou banc d'essai (pas de progress_url) : rien n'est envoyé, aucun fil lancé.
        before = threading.active_count()
        job, _, files = self.run_standard(gpus=0, peaks={}, fails=(42,))
        self.post.assert_not_called()
        self.assertEqual(threading.active_count(), before)
        self.assertIsNone(job.stopped)
        self.assertEqual(files, ["candidat_0.mp3", "chanson.mp3"])

    @unittest.skipIf(torch is None, "torch absent")
    def test_cpu_setup_tous_les_processeurs(self):
        before = torch.get_num_threads()
        self.addCleanup(torch.set_num_threads, before)
        with mock.patch.dict(os.environ, {"VOCALIA_CPU_THREADS": "3"}):
            os.environ.pop("ACESTEP_VAE_DECODE_CHUNK_SIZE", None)
            self.assertEqual(song.cpu_setup(), {"threads": 3, "threads_default": before, "nproc": os.cpu_count(),
                                                "vae_chunk": 512, "generation_timeout_s": 3 * 3600})
            self.assertEqual(os.environ["ACESTEP_VAE_DECODE_CHUNK_SIZE"], "512")  # lu par ACE-Step au décodage
            self.assertEqual(os.environ["ACESTEP_GENERATION_TIMEOUT"], "10800")  # lu par ACE-Step à l'import
        with mock.patch.dict(os.environ, {"ACESTEP_VAE_DECODE_CHUNK_SIZE": "384"}):
            self.assertEqual(song.cpu_setup(threads=2)["threads"], 2)
            self.assertEqual(song.cpu_setup()["vae_chunk"], 384)  # réglage déjà fixé : gardé
        self.assertNotIn("ACESTEP_VAE_DECODE_CHUNK_SIZE", os.environ)
        self.assertNotIn("ACESTEP_GENERATION_TIMEOUT", os.environ)

    @unittest.skipIf(torch is None, "torch absent")
    def test_cpu_setup_delai_de_diffusion_deja_importe(self):
        # Module d'ACE-Step déjà importé : sa constante (600 s, prévue pour un GPU bloqué) est remplacée aussi. Une
        # chanson de 3 min sur CPU l'a dépassée (banc du 2026-12-06).
        before = torch.get_num_threads()
        self.addCleanup(torch.set_num_threads, before)
        name = "acestep.core.generation.handler.generate_music_execute"
        gme = types.ModuleType(name)
        gme._DEFAULT_GENERATION_TIMEOUT = 600
        with mock.patch.dict(sys.modules, {name: gme}), mock.patch.dict(os.environ, {}):
            song.cpu_setup(threads=before)
        self.assertEqual(gme._DEFAULT_GENERATION_TIMEOUT, 3 * 3600)

    def test_pic_de_memoire_vive(self):
        self.assertGreater(song.ram_peak_gib(), 0)

    def test_standard_song_vram_peak(self):
        # Pic remis à zéro à chaque appel : common.peak_vram_gb ne voit plus que la fin du dernier appel (11,81 Gio =
        # 12,68 Go) ; meta.vram_pic_go garde le pic du job (12,22 Gio = 13,12 Go), en Go comme avant.
        gpu = FakeCuda()
        job, _, _ = self.run_standard(gpu=gpu, peaks={"cuda:0": 12.68, "cuda:1": 8.31})
        meta = job.result["meta"]
        self.assertEqual(meta["vram_pic_go"], {"cuda:0": 13.12, "cuda:1": 8.31})
        self.assertEqual(meta["batches"]["peak_load_gib"], 12.15)
        self.assertEqual([d["peak_gib"] for d in meta["batches"]["detail"]], [12.22, 12.22])  # pas de tiled_decode
        self.assertGreaterEqual(gpu.resets, 4)


# ---------------------------------------------------------------- sonde NaN (petit modèle torch sur CPU)
if torch is not None:
    class MLP(nn.Module):
        def __init__(self, d=8):
            super().__init__()
            self.up_proj, self.down_proj = nn.Linear(d, 16), nn.Linear(16, d)

        def forward(self, x):
            return self.down_proj(torch.relu(self.up_proj(x)))

    class Attn(nn.Module):
        def __init__(self, d=8):
            super().__init__()
            self.q_proj, self.o_proj = nn.Linear(d, d), nn.Linear(d, d)

        def forward(self, x):
            return self.o_proj(torch.tanh(self.q_proj(x))), None  # (sortie, poids d'attention) comme transformers

    class Layer(nn.Module):
        def __init__(self, cross=False):
            super().__init__()
            self.self_attn, self.mlp = Attn(), MLP()
            self.cross_attn = Attn() if cross else None

        def forward(self, x):
            x = x + self.self_attn(x)[0]
            if self.cross_attn is not None:
                x = x + self.cross_attn(x)[0]
            return (x + self.mlp(x),)

    class Stack(nn.Module):
        """Comme lyric_encoder, decoder du DiT ou encodeur de texte : layers (ModuleList) puis norme."""

        def __init__(self, cross=False, norm="norm"):
            super().__init__()
            self.layers = nn.ModuleList([Layer(cross), Layer(cross)])
            setattr(self, norm, nn.LayerNorm(8))
            self.norm_name = norm

        def forward(self, x):
            for layer in self.layers:
                x = layer(x)[0]
            return types.SimpleNamespace(last_hidden_state=getattr(self, self.norm_name)(x))  # façon ModelOutput

    class Encoder(nn.Module):
        def __init__(self):
            super().__init__()
            self.lyric_encoder = Stack()

        def forward(self, x):
            return self.lyric_encoder(x).last_hidden_state

    class DiT(nn.Module):
        def __init__(self):
            super().__init__()
            self.encoder, self.decoder = Encoder(), Stack(cross=True, norm="norm_out")

        def forward(self, x):
            return self.decoder(x + self.encoder(x)).last_hidden_state

    class VAEDecoder(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv1 = nn.Conv1d(8, 8, 1)
            self.block = nn.ModuleList([nn.Sequential(nn.Conv1d(8, 8, 1), nn.Tanh()) for _ in range(3)])
            self.conv2 = nn.Conv1d(8, 2, 1)

        def forward(self, z):
            z = self.conv1(z)
            for b in self.block:
                z = b(z)
            return self.conv2(z)

    class VAE(nn.Module):
        def __init__(self):
            super().__init__()
            self.decoder = VAEDecoder()

        def forward(self, z):
            return self.decoder(z)

    class Weird(nn.Module):
        """Sortie dont l'inspection lève une exception : la sonde doit l'ignorer sans casser la génération."""

        def forward(self, x):
            class Out:
                @property
                def __dict__(self):
                    raise RuntimeError("inspection impossible")
            return Out()


@needs_torch
class NanProbeTests(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(0)
        patcher = mock.patch.object(ae, "log")
        self.log = patcher.start()
        self.addCleanup(patcher.stop)
        self.h = types.SimpleNamespace(model=DiT().eval(), text_encoder=Stack().eval(), vae=VAE().eval(),
                                       dtype=torch.float32)
        self.seen = ae.nan_probe(self.h)

    def forward(self):
        with torch.inference_mode():
            x = torch.randn(1, 5, 8)
            self.h.text_encoder(x)
            self.h.model(x)
            self.h.vae.decoder(torch.randn(1, 8, 6))

    def poisoned(self, module, value=float("nan")):
        ae.nan_reset(self.h)
        # prepend : la valeur non finie naît dans le module, avant que le crochet de la sonde ne lise sa sortie
        handle = module.register_forward_hook(lambda m, i, o: o * value, prepend=True)
        try:
            self.forward()
        finally:
            handle.remove()
        return ae.nan_first(self.h)

    def test_clean_run(self):
        self.forward()
        self.assertEqual(ae.nan_first(self.h), [])
        self.assertIs(self.seen, self.h.vocalia_nan)

    def test_dit_layer_attributed(self):
        # v1 (profondeur 2) attribuait ce NaN à « model.decoder.norm_out » : les couches n'étaient pas surveillées.
        self.assertEqual(self.poisoned(self.h.model.decoder.layers[1].mlp.down_proj), ["model.decoder.layers.1.mlp"])
        self.assertEqual(self.poisoned(self.h.model.decoder.layers[0].cross_attn.o_proj),
                         ["model.decoder.layers.0.cross_attn"])

    def test_lyric_encoder_attributed(self):
        self.assertEqual(self.poisoned(self.h.model.encoder.lyric_encoder.layers[1].mlp.down_proj),
                         ["model.encoder.lyric_encoder.layers.1.mlp"])

    def test_text_encoder_and_vae_attributed(self):
        self.assertEqual(self.poisoned(self.h.text_encoder.layers[0].mlp.down_proj), ["text_encoder.layers.0.mlp"])
        self.assertEqual(self.poisoned(self.h.vae.decoder.block[1][0]), ["vae.decoder.block.1"])
        self.assertEqual(self.poisoned(self.h.vae.decoder.conv2, float("inf")), ["vae.decoder.conv2"])

    def test_first_only_then_reset(self):
        self.poisoned(self.h.model.encoder.lyric_encoder.layers[0].mlp.down_proj)
        self.assertEqual(len(self.h.vocalia_nan), 1)  # seulement le premier, pas toute la cascade
        self.forward()  # sans remise à zéro : on garde le premier incident
        self.assertEqual(ae.nan_first(self.h), ["model.encoder.lyric_encoder.layers.0.mlp"])
        ae.nan_reset(self.h)
        self.forward()
        self.assertEqual(ae.nan_first(self.h), [])
        self.assertEqual(self.poisoned(self.h.model.decoder.layers[1].mlp.down_proj), ["model.decoder.layers.1.mlp"])

    def test_no_hook_on_module_lists_and_no_duplicates(self):
        roots = {"model": self.h.model, "text_encoder": self.h.text_encoder, "vae": self.h.vae}
        expected = sum(1 for m in roots.values() for name, sub in m.named_modules()
                       if name and ae.NAN_PROBE_KEEP.search(name) and not isinstance(sub, nn.ModuleList))
        self.assertEqual(len(self.h.vocalia_nan_hooks), expected)
        for m in roots.values():
            for name, sub in m.named_modules():
                if isinstance(sub, nn.ModuleList):
                    self.assertEqual(len(sub._forward_hooks), 0, name)
        ae.nan_probe(self.h)  # resonder ne double pas les crochets
        self.assertEqual(len(self.h.model.decoder.layers[1].mlp._forward_hooks), 1)
        self.assertEqual(len(self.h.vocalia_nan_hooks), expected)

    def test_never_raises(self):
        h = types.SimpleNamespace(model=nn.Sequential(Weird()), text_encoder=None, vae=None, dtype=torch.float32)
        ae.nan_probe(h)
        with torch.inference_mode():
            h.model(torch.zeros(2))
        self.assertEqual(ae.nan_first(h), [])
        self.log.side_effect = RuntimeError("journal indisponible")  # même si le journal plante
        self.assertEqual(self.poisoned(self.h.model.decoder.layers[1].mlp.down_proj), ["model.decoder.layers.1.mlp"])

    def test_handler_without_probe(self):
        h = types.SimpleNamespace()
        ae.nan_reset(h)
        self.assertEqual(ae.nan_first(h), [])


@needs_torch
class TensorFiniteTests(unittest.TestCase):
    """tensor_finite : même verdict que torch.isfinite(x).all(), sans masque de la taille du tenseur si tout va bien."""

    def test_values(self):
        f = ae.tensor_finite
        self.assertTrue(f(torch.randn(4, 5)))
        for bad in (float("nan"), float("inf"), float("-inf")):
            for dtype in (torch.float32, torch.float16, torch.bfloat16, torch.float64):
                x = torch.zeros(3, 4, dtype=dtype)
                x[1, 2] = bad
                self.assertFalse(f(x), (bad, dtype))
        x = torch.zeros(4)
        x[0], x[1] = float("inf"), float("-inf")  # la somme vaut NaN
        self.assertFalse(f(x))
        self.assertTrue(f(torch.full((4,), 3e38)))  # éléments finis, somme débordée : vérification complète
        self.assertTrue(f(torch.full((1000,), 60000.0, dtype=torch.float16)))
        self.assertTrue(f(torch.full((3,), 1e300, dtype=torch.float64)))
        self.assertTrue(f(torch.tensor([1, 2, 3])))
        self.assertTrue(f(torch.zeros(0)))

    def test_fast_path(self):
        seen, real = [], torch.isfinite

        def spy(t):
            seen.append(t.numel())
            return real(t)

        with mock.patch.object(torch, "isfinite", spy):
            self.assertTrue(ae.tensor_finite(torch.randn(64, 128)))
            self.assertTrue(ae.tensor_finite(torch.full((1000,), 60000.0, dtype=torch.float16)))  # somme en float32
            self.assertEqual(seen, [1, 1])  # seulement la somme
            del seen[:]
            x = torch.randn(64, 128)
            x[3, 3] = float("nan")
            self.assertFalse(ae.tensor_finite(x))
            self.assertEqual(seen, [1, 64 * 128])  # somme non finie : vérification élément par élément


class ProbeSelectionTests(unittest.TestCase):
    def test_regex(self):
        keep = ["decoder", "encoder.lyric_encoder", "decoder.layers.11", "decoder.layers.0.self_attn",
                "decoder.layers.3.cross_attn", "decoder.layers.23.mlp", "encoder.lyric_encoder.layers.7.mlp",
                "encoder.timbre_encoder.layers.1.self_attn", "layers.27.mlp", "layers.3", "norm",
                "decoder.block.4", "decoder.conv2"]
        skip = ["decoder.layers.0.mlp.down_proj", "encoder.lyric_encoder.layers.7.mlp.down_proj",
                "decoder.layers.0.self_attn.q_proj", "encoder.lyric_encoder.norm", "decoder.block.4.res_unit1",
                "encoder.block.1", "layers.27.mlp.down_proj"]
        for name in keep:
            self.assertTrue(ae.NAN_PROBE_KEEP.search(name), name)
        for name in skip:
            self.assertFalse(ae.NAN_PROBE_KEEP.search(name), name)


# ---------------------------------------------------------------- chargement du DiT (VAE en float32)
@needs_torch
class LoadDitTests(unittest.TestCase):
    """_load_dit avec un AceStepHandler factice : _get_vae_dtype surchargé sur l'instance AVANT initialize_service."""

    def load(self, precision, device="cuda"):
        seen = {}
        gpu = types.ModuleType("acestep.gpu_config")
        gpu.cuda_supports_bfloat16 = lambda *a, **k: False  # T4

        class Handler:
            def _get_vae_dtype(self, device=None):  # MemoryUtilsMixin sur T4 : float16
                return torch.float16

            def initialize_service(self, project_root, config_path, device):
                bf16 = gpu.cuda_supports_bfloat16()
                seen["bf16_during_load"] = bf16
                seen["vae_dtype_at_load"] = self._get_vae_dtype(device)
                self.device = device
                self.dtype = torch.bfloat16 if bf16 else torch.float16
                self.model = nn.Sequential(nn.Linear(4, 4)).to(self.dtype)
                self.text_encoder = nn.Linear(4, 4).to(self.dtype)
                self.vae = nn.Linear(4, 4).to(self._get_vae_dtype(device))
                self.silence_latent = torch.zeros(1, 2, 4, dtype=self.dtype)
                return "ok", True

        pkg = types.ModuleType("acestep")
        pkg.__path__ = []
        pkg.gpu_config = gpu
        handler_mod = types.ModuleType("acestep.handler")
        handler_mod.AceStepHandler = Handler
        modules = {"acestep": pkg, "acestep.gpu_config": gpu, "acestep.handler": handler_mod}
        with mock.patch.dict(sys.modules, modules), mock.patch.object(ae, "log"):
            h = ae._load_dit("acestep-v15-turbo", device, precision)
            seen["bf16_after_load"] = gpu.cuda_supports_bfloat16()
        return h, seen

    def test_float32_vae_loaded_in_float32(self):
        h, seen = self.load("float32")
        self.assertIs(seen["vae_dtype_at_load"], torch.float32)  # directement, pas float16 puis float32
        self.assertIs(h._get_vae_dtype("cuda:0"), torch.float32)  # repli CPU après un manque de mémoire
        self.assertIs(h._get_vae_dtype("cpu"), torch.float32)
        self.assertTrue(seen["bf16_during_load"])
        self.assertFalse(seen["bf16_after_load"])
        self.assertIs(h.dtype, torch.float32)
        for m in (h.model, h.text_encoder, h.vae):
            self.assertIs(next(m.parameters()).dtype, torch.float32)
        self.assertIs(h.silence_latent.dtype, torch.float32)
        self.assertEqual(len(h.vocalia_nan_hooks), 1)  # sonde posée (model.0)
        self.assertEqual(h.vocalia_nan, [])

    def test_float16_keeps_ace_step_choice(self):
        h, seen = self.load("float16")
        self.assertIs(seen["vae_dtype_at_load"], torch.float16)
        self.assertNotIn("_get_vae_dtype", vars(h))
        self.assertFalse(seen["bf16_during_load"])
        self.assertIs(h.dtype, torch.float16)


if __name__ == "__main__":
    unittest.main()
