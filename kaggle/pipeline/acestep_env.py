"""Installation d'ACE-Step 1.5 (licence MIT) dans l'image Kaggle et chargement des modèles."""
import contextlib
import io
import os
import random
import re
import sys
import tarfile
import time
import urllib.request

from .common import TMP, find_input_dir, link_tree, local_copy, log, pip

ACESTEP_REPO = "ace-step/ACE-Step-1.5"
ACESTEP_COMMIT = "ca1e85fe9430179831e6bc6be790c332190a3866"  # 2026-08-29, vérifié dans docs/VERIFICATIONS.md
MAIN_REPO = "ACE-Music/Ace-Step1.5"  # ex « ACE-Step/Ace-Step1.5 »
CACHE_NAME = "acestep-checkpoints"   # dossier produit par le notebook de cache des poids
CODE_DIR = os.path.join(TMP, "acestep")

# Dépendances d'inférence seulement (pas gradio, pas l'entraînement). transformers < 4.58 exigé par ACE-Step,
# ce qui impose huggingface-hub < 1.0, donc un diffusers compatible (0.39 : hub >= 0.34, < 2.0 ; 0.40+ exige hub >= 1.23).
DEPS = ["transformers==4.57.6", "huggingface-hub>=0.34,<1.0", "diffusers==0.39.0", "loguru>=0.7.3", "einops>=0.8.1", "vector-quantize-pytorch>=1.27.15",
        "toml", "diskcache", "pytorch-wavelets>=1.3.0", "PyWavelets>=1.9.0", "peft>=0.18.0", "typer-slim"]


def install():
    if not os.path.isdir(CODE_DIR):
        url = f"https://codeload.github.com/{ACESTEP_REPO}/tar.gz/{ACESTEP_COMMIT}"
        data = urllib.request.urlopen(url, timeout=120).read()
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            t.extractall(TMP, filter="data")
        os.rename(os.path.join(TMP, f"ACE-Step-1.5-{ACESTEP_COMMIT}"), CODE_DIR)
    pip(*DEPS)
    if CODE_DIR not in sys.path:
        sys.path.insert(0, CODE_DIR)
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def checkpoints():
    """Prépare CODE_DIR/checkpoints depuis le cache Kaggle si présent, sinon depuis Hugging Face."""
    ck = os.path.join(CODE_DIR, "checkpoints")
    cache = find_input_dir(CACHE_NAME)
    if cache:
        log("Poids ACE-Step depuis le cache Kaggle :", cache)
        if local_copy(cache, ck) == cache:  # copie désactivée : liens symboliques (chargement très lent sur gcsfuse)
            link_tree(cache, ck)
        return ck, "cache"
    from huggingface_hub import snapshot_download
    log("Poids ACE-Step depuis Hugging Face")
    snapshot_download(MAIN_REPO, local_dir=ck)
    return ck, "huggingface"


# Autres LM d'ACE-Step, pour les bancs seulement (option lm_model ; le Worker ne l'envoie pas) : dépôt Hugging Face,
# révision épinglée, empreintes vérifiées après téléchargement. 0.6B : MIT, libre d'accès, 1,33 Go (bfloat16), vérifié
# le 2026-12-06 (API Hugging Face ; ACE-Step/acestep-5Hz-lm-0.6B redirige vers ACE-Music).
EXTRA_LMS = {
    "acestep-5Hz-lm-0.6B": ("ACE-Music/acestep-5Hz-lm-0.6B", "148d8ea0225bdab342ee1ae3a354275ccd60ca80",
                            {"model.safetensors": "5d92a60806e2e88c04de58ddc6dde93f2bc8f1336162b3ad5853886c9bcc6b82"}),
}


def extra_lm(name, ck=None):
    """Prépare CODE_DIR/checkpoints/<name>, un LM de EXTRA_LMS : depuis le cache Kaggle (sortie du notebook de cache,
    groupe cache.acestep_lm06, dossier au nom du LM) s'il est monté, sinon depuis Hugging Face (révision épinglée).
    Empreintes vérifiées dans les deux cas. Renvoie son nom pour load(lm=...). Refuse tout autre nom."""
    import hashlib
    if name not in EXTRA_LMS:
        raise ValueError(f"LM inconnu : {name!r}")
    repo, rev, sums = EXTRA_LMS[name]
    dst = os.path.join(ck or os.path.join(CODE_DIR, "checkpoints"), name)
    cache = find_input_dir(name)
    if cache:
        log(f"LM {name} depuis le cache Kaggle :", cache)
        if local_copy(cache, dst) == cache:
            link_tree(cache, dst)
    else:
        from huggingface_hub import snapshot_download
        log(f"LM {name} depuis Hugging Face ({repo}@{rev[:8]})")
        snapshot_download(repo, local_dir=dst, revision=rev)
    for f, want in sums.items():
        h = hashlib.sha256()
        with open(os.path.join(dst, f), "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest() != want:
            raise RuntimeError(f"Empreinte inattendue pour {name}/{f}")
    return name


def pre_ampere():
    """Carte d'avant Ampere (T4 : capacité 7.5) : pas de bfloat16 natif."""
    import torch
    return torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] < 8


def load(lm="acestep-5Hz-lm-1.7B", dit="acestep-v15-turbo", device="cuda", precision=None, lm_device=None):
    """Charge le DiT (musique) et le LM (plan, métadonnées) d'ACE-Step.

    precision du DiT :
    - « float32 » (défaut sur T4) : poids chargés en bfloat16 (même plage que float32, aucun poids ne déborde),
      puis calcul en float32. Mesuré le 2026-12-06 : le réglage d'ACE-Step pour les cartes d'avant Ampere
      (float16 + attention « eager ») donne des latents entièrement NaN sur T4.
    - « float16 » : réglage d'origine d'ACE-Step ; « auto » : choix d'ACE-Step (bfloat16 sur Ampere et plus).
    Avec deux GPU, le LM va sur le second : le DiT en float32 occupe presque toute la mémoire du premier.
    """
    import torch
    from acestep.llm_inference import LLMHandler
    precision = precision or os.environ.get("VOCALIA_DIT_PRECISION") or ("float32" if pre_ampere() else "auto")
    if lm_device is None:
        lm_device = "cuda:1" if device == "cuda" and torch.cuda.device_count() > 1 else device
    dit_h = _load_dit(dit, device, precision)
    llm_h = LLMHandler()
    # Le LM a tourné en bfloat16 sur T4 (choix d'ACE-Step pour « cuda ») ; on le garde quel que soit le GPU.
    lm_dtype = torch.bfloat16 if lm_device.startswith("cuda") else None
    msg, ok = llm_h.initialize(checkpoint_dir=os.path.join(CODE_DIR, "checkpoints"), lm_model_path=lm,
                               backend="pt", device=lm_device, dtype=lm_dtype)
    if not ok:
        raise RuntimeError(f"LM : {msg}")
    log(f"LM ACE-Step sur {lm_device} ({llm_h.dtype})")
    return dit_h, llm_h


def _load_dit(dit, device, precision):
    import torch
    from acestep import gpu_config
    from acestep.handler import AceStepHandler
    h = AceStepHandler()
    if precision == "float32":
        # VAE chargé directement en float32, et remis en float32 (pas en float16 sur T4) par le repli CPU après un
        # manque de mémoire au décodage (vae_decode._decode_on_cpu). L'attribut d'instance prime sur la méthode de
        # MemoryUtilsMixin ; le remplacement de cuda_supports_bfloat16 ci-dessous n'atteint pas _get_vae_dtype, car
        # memory_utils importe cette fonction par son nom.
        h._get_vae_dtype = lambda device=None: torch.float32
    to_fp32 = precision == "float32" and device.startswith("cuda") and not gpu_config.cuda_supports_bfloat16()
    original = gpu_config.cuda_supports_bfloat16
    if to_fp32:
        # Pendant le chargement seulement : ACE-Step charge alors en bfloat16 avec l'attention SDPA.
        gpu_config.cuda_supports_bfloat16 = lambda *a, **k: True
    try:
        msg, ok = h.initialize_service(project_root=CODE_DIR, config_path=dit, device=device)
    finally:
        gpu_config.cuda_supports_bfloat16 = original
    if not ok:
        raise RuntimeError(f"DiT : {msg}")
    if precision == "float32" and h.dtype != torch.float32:
        h.dtype = torch.float32
        for name in ("model", "text_encoder", "vae"):
            m = getattr(h, name, None)
            if m is not None:
                m.to(torch.float32)
        if getattr(h, "silence_latent", None) is not None:
            h.silence_latent = h.silence_latent.to(torch.float32)
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    attn = getattr(getattr(h, "model", None), "config", None)
    log(f"DiT ACE-Step sur {device} : {h.dtype}, VAE {next(h.vae.parameters()).dtype}, "
        f"attention {getattr(attn, '_attn_implementation', '?')}")
    nan_probe(h)
    return h


# Sous-modules surveillés par la sonde : les deux premiers niveaux de chaque racine, chaque couche « layers.N » (DiT,
# encodeurs de paroles et de timbre, encodeur de texte) avec son attention et son MLP, et les blocs du décodeur du VAE.
# Les ModuleList/ModuleDict sont exclues : jamais appelées, leur crochet ne se déclencherait pas.
NAN_PROBE_KEEP = re.compile(r"^[^.]+(\.[^.]+)?$"                                  # deux premiers niveaux
                            r"|(^|\.)layers\.\d+(\.(self_attn|cross_attn|mlp))?$"  # couches, attention, MLP
                            r"|^decoder\.block\.\d+$")                               # blocs du décodeur du VAE


def nan_probe(h, roots=("model", "text_encoder", "vae")):
    """Sonde de diagnostic : note dans h.vocalia_nan (et dans le journal) le premier sous-module du DiT, de l'encodeur
    de texte ou du VAE dont la sortie contient une valeur non finie (NaN ou infini), pour localiser un dépassement de
    plage sans relancer de session GPU. Les crochets se déclenchent quand un module finit : le premier signalé est le
    plus profond des modules surveillés (par exemple « model.encoder.lyric_encoder.layers.7.mlp »).
    Ne lève jamais d'exception. nan_reset(h) avant chaque génération ; nan_first(h) après."""
    import torch
    for old in getattr(h, "vocalia_nan_hooks", None) or []:  # pas de crochets en double si on resonde
        try:
            old.remove()
        except Exception:
            pass
    seen = []

    def finite(x):
        if torch.is_tensor(x):
            return tensor_finite(x)
        if isinstance(x, (list, tuple)):
            return all(finite(v) for v in x)
        if isinstance(x, dict):
            return all(finite(v) for v in x.values())
        return all(finite(v) for v in getattr(x, "__dict__", {}).values() if torch.is_tensor(v))

    def hook(name):
        def fn(_module, _inputs, output):
            if seen:
                return
            try:
                if not finite(output):
                    seen.append(name)
                    log(f"Première valeur non finie à la sortie de « {name} » ({getattr(h, 'dtype', '?')})")
            except Exception as e:  # diagnostic seulement : ne doit jamais casser la génération
                try:
                    log(f"nan_probe : {name} : {e!r}"[:300])
                except Exception:
                    pass
        return fn

    handles = []
    for root in roots:
        m = getattr(h, root, None)
        if m is None or not hasattr(m, "named_modules"):
            continue
        try:
            for name, sub in m.named_modules():
                containers = (torch.nn.ModuleList, torch.nn.ModuleDict)
                if name and NAN_PROBE_KEEP.search(name) and not isinstance(sub, containers):
                    handles.append(sub.register_forward_hook(hook(f"{root}.{name}")))
        except Exception as e:
            log(f"nan_probe : {root} non surveillé : {e!r}"[:300])
    log(f"nan_probe : {len(handles)} sous-modules surveillés")
    h.vocalia_nan = seen
    h.vocalia_nan_hooks = handles
    return seen


def tensor_finite(x):
    """True si le tenseur ne contient ni NaN ni infini (un tenseur entier l'est toujours). Chemin rapide : la somme,
    accumulée en float32 (float64 pour un tenseur float64), n'est finie que si chaque élément l'est ; on ne vérifie
    élément par élément (torch.isfinite) que si elle ne l'est pas, NaN réel ou simple débordement de la somme. Évite,
    à chaque crochet de la sonde, la copie complète (abs) et les trois masques booléens de torch.isfinite : environ
    0,2 Go temporaire sur une sortie de 126 Mo d'un bloc du décodeur du VAE."""
    import torch
    if not x.is_floating_point() or x.numel() == 0:
        return True
    acc = torch.float64 if x.dtype == torch.float64 else torch.float32
    if bool(torch.isfinite(x.sum(dtype=acc))):
        return True
    return bool(torch.isfinite(x).all())


def nan_reset(h):
    """Remet la sonde à zéro avant une génération (même liste : les crochets continuent d'y écrire)."""
    seen = getattr(h, "vocalia_nan", None)
    if isinstance(seen, list):
        del seen[:]


def nan_first(h):
    """Ce que la sonde a vu depuis le dernier nan_reset : [] ou [nom du premier sous-module non fini]."""
    seen = getattr(h, "vocalia_nan", None)
    return list(seen) if isinstance(seen, list) else []


# ---------------------------------------------------------------- candidates et garde de VRAM
# Garde de VRAM d'ACE-Step (acestep/core/generation/handler/memory_utils.py, _vram_guard_reduce_batch, commit
# ca1e85f), appelée par le DiT (generate_music_request.py:97) APRÈS que le LM a produit les codes de toutes les
# candidates : elle ramène le lot à max(1, int((libre - 1,5) / par_chanson)) sans erreur, et les codes en trop sont
# jetés. On calcule la même limite avant le LM, sur la même mémoire libre, pour générer par lots qui passent.
GUARD_MARGIN_GB = 1.5  # safety_margin_gb de la garde (Go au sens d'ACE-Step : 1024**3 octets)


def guard_per_sample_gb(duration_s=None, dit_type="turbo"):
    """Mémoire par chanson supposée par la garde : 0,5 + 0,15 par minute au-delà de la première (×1,7 en XL,
    ×2 pour les DiT base/sft qui font deux passes)."""
    d = float(duration_s) if duration_s and float(duration_s) > 0 else 60.0
    per = 0.5 + max(0.0, 0.15 * (d - 60.0) / 60.0)
    if dit_type.startswith("xl_"):
        per *= 1.7
    if dit_type.endswith("_base") or dit_type == "base":
        per *= 2.0
    return per


def guard_batch(free_gb, duration_s=None, dit_type="turbo"):
    """Lot maximal que la garde laisse passer avec free_gb de mémoire libre effective (même formule)."""
    available = free_gb - GUARD_MARGIN_GB
    if available <= 0:
        return 1
    return max(1, int(available / guard_per_sample_gb(duration_s, dit_type)))


def batch_guard(h, duration_s=None):
    """Lot maximal sûr k du DiT, calculé avant le LM comme le fera la garde d'ACE-Step : même mémoire libre effective
    (get_effective_free_vram_gb du GPU du DiT, cache de PyTorch compris), mêmes fonctions, importées depuis le module
    de la garde. Renvoie {"k", "free_gib", "per_sample_gib", "margin_gib", "dit_type"} ; k = None quand la garde ne
    limite rien (DiT sur CPU ou MPS, mémoire illisible). Pas de branche « offload_to_cpu » : Vocalia ne décharge pas,
    et le calcul dynamique est de toute façon le plus prudent."""
    device = getattr(h, "device", None)
    if device in ("cpu", "mps"):
        return {"k": None, "free_gib": None, "reason": f"DiT sur {device}"}
    try:
        from acestep.core.generation.handler import memory_utils as mu
        free = float(mu.get_effective_free_vram_gb(mu._cuda_device_index(device)))
        dit_type = ""
        if getattr(h, "model", None) is not None:
            config_path = (getattr(h, "last_init_params", None) or {}).get("config_path", "")
            dit_type = mu.get_dit_type_from_path(config_path)
    except Exception as e:  # la garde, elle, laisse alors passer le lot entier
        log("Garde de VRAM : mémoire libre illisible :", repr(e)[:300])
        return {"k": None, "free_gib": None, "reason": f"{type(e).__name__}: {e}"[:200]}
    return {"k": guard_batch(free, duration_s, dit_type), "free_gib": round(free, 2),
            "per_sample_gib": round(guard_per_sample_gb(duration_s, dit_type), 3), "margin_gib": GUARD_MARGIN_GB,
            "dit_type": dit_type, "duration_s": duration_s}


def candidate_seeds(n, seed=-1, rng=None):
    """n graines distinctes : seed, seed+1, ... (modulo 2**32). Si seed < 0, la base est tirée au hasard ; toutes les
    graines sont notées (meta.batches, qa.candidates[].seed). Reproductibilité (voir seed_torch) : à découpage en
    appels identique (meta.batches.detail[].seeds), relancer avec seed = la première redonne les mêmes candidates, aux
    écarts numériques du GPU près ; une candidate issue d'un appel d'une seule graine s se rejoue seule (candidates=1,
    seed=s). Pas d'égalité garantie entre découpages différents : la phase 1 du LM (CoT) est tirée une fois par appel
    avec la première graine de l'appel, et ACE-Step ne resème pas le LM entre ses deux phases pour un appel de 1."""
    n = max(1, int(n))
    seed = -1 if seed is None else int(seed)
    base = seed % 2**32 if seed >= 0 else (rng or random.SystemRandom()).randrange(2**32)
    return [(base + i) % 2**32 for i in range(n)]


def batch_sizes(n, k=None):
    """Tailles des appels successifs : n candidates par lots de k au plus (k None : un seul appel)."""
    n = max(1, int(n))
    size = n if not k else max(1, min(int(k), n))
    return [min(size, n - i) for i in range(0, n, size)]


def audio_finite(a):
    """True ou False selon que l'audio décodé d'une candidate (a["tensor"]) est entièrement fini ; None sans tenseur."""
    t = a.get("tensor") if isinstance(a, dict) else None
    if t is None:
        return None
    try:
        import torch
        if torch.is_tensor(t):
            return bool(torch.isfinite(t).all())
    except ImportError:
        pass
    import numpy as np
    return bool(np.isfinite(np.asarray(t, dtype=np.float64)).all())


class GenerationFailed(RuntimeError):
    """Échec de generate_candidates. nan_first : premier sous-module non fini vu par la sonde ([] si rien) ;
    batches : le journal des appels (meta.batches) jusqu'à l'échec."""

    def __init__(self, message, nan_first=None, batches=None):
        super().__init__(message)
        self.nan_first = list(nan_first or [])
        self.batches = batches


def _failed(message, dit, batches):
    nf = nan_first(dit) or batches.get("nan_first") or []
    if nf:
        message += f" (première valeur non finie à la sortie de « {nf[0]} »)"
    return GenerationFailed(message, nf, batches)


GIB = 1024 ** 3  # Gio : unité de la garde d'ACE-Step (ses « GB »), de meta.batches (*_gib) ; meta.vram_pic_go est en Go


def seed_torch(seed):
    """Sème le générateur global de torch (CPU et tous les GPU, donc aussi le LM sur cuda:1), comme le fait le LM
    d'ACE-Step en lot (llm_inference._run_pt). ACE-Step (ca1e85f) ne sème son LM qu'en lot de 2 ou plus, et seulement
    avant la phase 2 de chaque candidate (llm_inference.py:1184-1191, 1345) : sa phase 1 (CoT : bpm, tonalité, langue,
    légende réécrite) n'est jamais semée, et un appel d'une seule candidate ne l'est pas du tout. Le DiT, lui, a son
    propre générateur par graine. Appelé avant chaque appel à generate_music. True si semé ; jamais d'exception."""
    try:
        import torch
        seed = int(seed) % 2**32
        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
        return True
    except Exception as e:
        try:
            log("Graine du LM non posée :", repr(e)[:300])
        except Exception:
            pass
        return False


def _dit_gpu(h):
    """(torch.cuda, index du GPU du DiT), ou None : pas de CUDA, DiT sur un autre appareil, ACE-Step absent."""
    try:
        import torch
        from acestep.core.generation.handler import memory_utils as mu
        if not torch.cuda.is_available() or not mu._is_cuda_device(getattr(h, "device", None)):
            return None
        return torch.cuda, mu._cuda_device_index(h.device)
    except Exception:
        return None


def _dit_memory(h):
    """Mémoire du GPU du DiT en Gio (comme la garde) : {"free_gib": libre effective, "alloc_gib": allouée}.
    {} sans CUDA ; jamais d'exception."""
    gpu = _dit_gpu(h)
    if not gpu:
        return {}
    cuda, i = gpu
    try:
        from acestep.core.generation.handler import memory_utils as mu
        return {"free_gib": round(float(mu.get_effective_free_vram_gb(i)), 2),
                "alloc_gib": round(cuda.memory_allocated(i) / GIB, 2)}
    except Exception:
        return {}


def _peak_take(h):
    """Pic de mémoire allouée du GPU du DiT depuis la dernière remise à zéro (octets), puis remise à zéro. Le pic lu est
    d'abord replié dans h.vocalia_peak_bytes (pic du job, lu par merge_peak_go). None sans CUDA ; jamais d'exception."""
    gpu = _dit_gpu(h)
    if not gpu:
        return None
    cuda, i = gpu
    try:
        peak = int(cuda.max_memory_allocated(i))
        h.vocalia_peak_bytes = max(int(getattr(h, "vocalia_peak_bytes", 0) or 0), peak)
        cuda.reset_peak_memory_stats(i)
        return peak
    except Exception:
        return None


@contextlib.contextmanager
def _watch_decode(h, marks):
    """Pendant un appel à generate_music : à l'entrée du décodage VAE (h.tiled_decode, appelé une fois par appel,
    generate_music_decode.py:173), note le pic de ce qui précède (encodeur de texte, diffusion ; le LM aussi s'il
    partage le GPU) dans marks["diffusion"] et remet le pic à zéro : le pic relevé en fin d'appel est alors celui du
    décodage. Surcharge d'instance retirée à la sortie, même en cas d'erreur. Rien sans CUDA ou sans tiled_decode."""
    orig = getattr(h, "tiled_decode", None)
    if orig is None or _dit_gpu(h) is None:
        yield
        return
    own = getattr(h, "__dict__", {})
    had, previous = "tiled_decode" in own, own.get("tiled_decode")

    def tiled_decode(*args, **kwargs):
        if "diffusion" not in marks:
            marks["diffusion"] = _peak_take(h)
        return orig(*args, **kwargs)

    h.tiled_decode = tiled_decode
    try:
        yield
    finally:
        if had:
            h.tiled_decode = previous
        else:
            try:
                del h.tiled_decode
            except AttributeError:
                pass


# Modèles tenus par le gestionnaire du DiT d'ACE-Step (init_service_loader*.py, ca1e85f) : DiT, VAE, encodeur de texte.
def quantize_lm(llm):
    """LM d'ACE-Step sur CPU : couches linéaires quantifiées en int8 dynamique (poids int8, activations quantifiées à la
    volée, calcul fbgemm). La phase 2 du LM (codes audio, un jeton à la fois) est limitée par la lecture des poids :
    1,7 milliard de paramètres en float32 = ~7 Go lus par jeton. Mesuré en local (2026-12-06, 4 processeurs, couches de
    la taille de Qwen3-1.7B, tête de 217 000 jetons) : 2,8 fois plus rapide par pas. Sans effet hors CPU.
    Renvoie {"linears": nombre de couches quantifiées, "seconds"} ou None si rien n'est fait."""
    import time
    import torch
    m = getattr(llm, "llm", None)
    if m is None or not str(getattr(llm, "device", "cpu")).startswith("cpu"):
        return None
    n = sum(isinstance(x, torch.nn.Linear) for x in m.modules())
    t0 = time.time()
    torch.ao.quantization.quantize_dynamic(m, {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
    left = sum(isinstance(x, torch.nn.Linear) for x in m.modules())
    out = {"linears": n - left, "seconds": round(time.time() - t0, 1)}
    log("LM ACE-Step quantifié en int8 :", out)
    return out


DIT_PARTS = ("model", "vae", "text_encoder", "text_tokenizer", "silence_latent", "mlx_vae")


def release(dit, llm):
    """Libère les modèles d'ACE-Step (LM par LLMHandler.unload, puis DiT, VAE et encodeur de texte) quand la musique
    est faite ; les audios déjà décodés ne sont pas touchés. Sur une session CPU (31 Go de mémoire vive, tout en
    float32), les paroles synchronisées (Whisper qui garde ses attentions) ne tenaient plus à côté : session tuée
    pendant « paroles_synchro » le 2026-12-06. Renvoie la liste de ce qui a été libéré. Ne lève jamais d'exception."""
    import gc
    freed = []
    try:
        if llm is not None and getattr(llm, "llm", None) is not None and hasattr(llm, "unload"):
            llm.unload()
            freed.append("lm")
    except Exception as e:
        log("Libération du LM d'ACE-Step impossible :", repr(e)[:300])
    for name in DIT_PARTS:
        if getattr(dit, name, None) is not None:
            try:
                setattr(dit, name, None)
                freed.append(name)
            except Exception as e:
                log(f"Libération de {name} impossible :", repr(e)[:300])
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    return freed


def merge_peak_go(peaks, h):
    """meta.vram_pic_go : pics par GPU en Go (1e9 octets, comme common.peak_vram_gb, à ne pas confondre avec les Gio de
    meta.batches : 13,58 Go = 12,65 Gio), corrigés pour le GPU du DiT, dont generate_candidates remet le pic à zéro à
    chaque appel (le pic du job y est gardé dans h.vocalia_peak_bytes). Jamais d'exception."""
    out = dict(peaks or {})
    gpu = _dit_gpu(h)
    if gpu:
        cuda, i = gpu
        try:
            peak = max(int(getattr(h, "vocalia_peak_bytes", 0) or 0), int(cuda.max_memory_allocated(i)))
            key = f"cuda:{i}"
            out[key] = round(max(float(out.get(key) or 0), peak / 1e9), 2)
        except Exception:
            pass
    return out


def _time_costs(res):
    """Temps par phase d'un appel selon ACE-Step (extra_outputs["time_costs"] : lm_phase1_time, lm_phase2_time,
    dit_diffusion_time_cost, dit_vae_decode_time_cost...), en secondes arrondies ; {} si absents."""
    try:
        tc = (getattr(res, "extra_outputs", None) or {}).get("time_costs") or {}
        return {str(k): round(float(v), 2) for k, v in tc.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)}
    except Exception:
        return {}


def generate_candidates(dit, llm, params_kw, seeds, save_dir, guard=None, api=None):
    """Une candidate par graine avec generate_music d'ACE-Step, en appels successifs de taille <= guard["k"], pour
    que la garde de VRAM ne jette aucune candidate après que le LM a produit ses codes. À chaque appel : sonde remise à
    zéro, générateur de torch semé avec la première graine de l'appel (seed_torch : phase 1 du LM, et tout l'appel s'il
    n'a qu'une graine), GenerationParams(**params_kw) neuf (generate_music le modifie), graines imposées, audio vérifié
    fini après le décodage (une candidate non finie est écartée). Si un appel échoue alors que des candidates sont déjà
    prêtes, on les garde (l'échec est noté dans batches) ; sinon GenerationFailed (avec .nan_first et .batches).
    Renvoie (audios, batches) : audios = dictionnaires d'ACE-Step (path, tensor, params...) avec en plus
    « lm_metadata » de leur appel (chaque appel a sa propre phase 1) ; batches = journal pour meta.batches : n, k,
    calls, graines, peak_load_gib (pic avant le premier appel : chargement), et par appel (detail) : free_gib et
    alloc_gib au départ, peak_diffusion_gib (jusqu'au décodage VAE) et peak_decode_gib (décodage VAE), ou peak_gib si
    le décodage n'a pas été atteint, time_costs d'ACE-Step. Mémoire en Gio (1024**3 octets, comme la garde)."""
    if api is None:
        from acestep.inference import GenerationConfig, GenerationParams, generate_music
    else:
        GenerationParams, GenerationConfig, generate_music = api
    guard = dict(guard or {})
    k = guard.pop("k", None)
    seeds = [int(s) for s in seeds]
    n = len(seeds)
    if not n:
        raise ValueError("generate_candidates : aucune graine")
    sizes = batch_sizes(n, k)
    batches = {"n": n, "k": k, "calls": 0, "planned_calls": len(sizes), "seeds": seeds, **guard, "detail": []}
    why = (f" ({guard['free_gib']} Gio libres sur le GPU du DiT, {guard.get('per_sample_gib')} Gio par chanson "
           f"+ {guard.get('margin_gib')} de marge)") if guard.get("free_gib") is not None else ""
    log(f"Candidates : n={n}, lot sûr k={k}{why} -> {len(sizes)} appel(s) de {sizes}")
    size, pos, audios = sizes[0], 0, []
    while pos < n:  # chaque tour avance d'au moins une graine, ou s'arrête
        chunk = seeds[pos:pos + size]
        det = {"size": len(chunk), "seeds": chunk}
        batches["detail"].append(det)
        batches["calls"] += 1
        nan_reset(dit)
        det.update(_dit_memory(dit))
        before = _peak_take(dit)  # pic du chargement (premier appel) ou de l'appel précédent, puis remise à zéro
        if before is not None and "peak_load_gib" not in batches:
            batches["peak_load_gib"] = round(before / GIB, 2)
        if not seed_torch(chunk[0]):
            det["seeded"] = False
        marks = {}
        t0 = time.time()
        res, error = None, None
        try:
            params = GenerationParams(**dict(params_kw, seed=chunk[0]))
            config = GenerationConfig(batch_size=len(chunk), seeds=list(chunk), use_random_seed=False,
                                      audio_format="wav")
            with _watch_decode(dit, marks):
                res = generate_music(dit, llm, params, config, save_dir=save_dir)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
        det["seconds"] = round(time.time() - t0, 1)
        after = _peak_take(dit)
        if after is not None:
            if marks.get("diffusion") is not None:
                det["peak_diffusion_gib"] = round(marks["diffusion"] / GIB, 2)
                det["peak_decode_gib"] = round(after / GIB, 2)
            else:
                det["peak_gib"] = round(after / GIB, 2)
        costs = _time_costs(res)
        if costs:
            det["time_costs"] = costs
        nf = nan_first(dit)
        if nf:
            det["nan_first"] = nf
            batches.setdefault("nan_first", nf)
        got = list(getattr(res, "audios", None) or [])[:len(chunk)] if getattr(res, "success", False) else []
        det["got"] = len(got)
        if not got:
            error = error or str(getattr(res, "error", None) or getattr(res, "status_message", "") or "aucun audio")
            det["error"] = error[:300]
            if audios:  # mieux vaut les candidates déjà prêtes que rien
                log(f"generate_music : échec de l'appel {batches['calls']} ({error[:300]}) ; "
                    f"on garde les {len(audios)} candidate(s) déjà prêtes")
                break
            raise _failed(f"generate_music : {error}", dit, batches)
        if len(got) < len(chunk):
            log(f"Garde de VRAM d'ACE-Step : lot ramené de {len(chunk)} à {len(got)} malgré le calcul préalable ; "
                "les graines restantes passent aux appels suivants")
            size = len(got)
        lm = (getattr(res, "extra_outputs", None) or {}).get("lm_metadata")
        bad = []
        for i, a in enumerate(got):
            a["lm_metadata"] = lm
            if audio_finite(a) is False:
                bad.append((a.get("params") or {}).get("seed", chunk[i]))
            else:
                audios.append(a)
        if bad:
            det["nonfinite"] = bad
            log(f"Audio non fini (NaN ou infini) après le décodage : candidate(s) écartée(s), graines {bad}")
        pos += len(got)
    if not audios:
        raise _failed("Audio non fini (NaN ou infini) après le décodage VAE pour toutes les candidates", dit, batches)
    return audios, batches


def load_lm(lm="acestep-5Hz-lm-1.7B", device="cuda"):
    """Charge seulement le LM d'ACE-Step (écriture de paroles, sans le DiT)."""
    from acestep.llm_inference import LLMHandler
    llm_h = LLMHandler()
    msg, ok = llm_h.initialize(checkpoint_dir=os.path.join(CODE_DIR, "checkpoints"), lm_model_path=lm,
                               backend="pt", device=device)
    if not ok:
        raise RuntimeError(f"LM : {msg}")
    return llm_h
