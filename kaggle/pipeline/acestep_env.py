"""Installation d'ACE-Step 1.5 (licence MIT) dans l'image Kaggle et chargement des modèles."""
import io
import os
import sys
import tarfile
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


def nan_probe(h, depth=2):
    """Journalise le premier sous-module du DiT ou de l'encodeur de texte qui sort une valeur non finie
    (NaN ou infini), pour localiser un dépassement de plage sans relancer de session GPU."""
    import torch
    seen = []

    def finite(x):
        if torch.is_tensor(x):
            return not x.is_floating_point() or bool(torch.isfinite(x).all())
        if isinstance(x, (list, tuple)):
            return all(finite(v) for v in x)
        if isinstance(x, dict):
            return all(finite(v) for v in x.values())
        return all(finite(v) for v in getattr(x, "__dict__", {}).values() if torch.is_tensor(v))

    def hook(name):
        def fn(_module, _inputs, output):
            if not seen and not finite(output):
                seen.append(name)
                log(f"Première valeur non finie à la sortie de « {name} » ({h.dtype})")
        return fn

    for root in ("model", "text_encoder"):
        m = getattr(h, root, None)
        if m is None:
            continue
        for name, sub in m.named_modules():
            if name and name.count(".") < depth:
                sub.register_forward_hook(hook(f"{root}.{name}"))
    h.vocalia_nan = seen
    return seen


def load_lm(lm="acestep-5Hz-lm-1.7B", device="cuda"):
    """Charge seulement le LM d'ACE-Step (écriture de paroles, sans le DiT)."""
    from acestep.llm_inference import LLMHandler
    llm_h = LLMHandler()
    msg, ok = llm_h.initialize(checkpoint_dir=os.path.join(CODE_DIR, "checkpoints"), lm_model_path=lm,
                               backend="pt", device=device)
    if not ok:
        raise RuntimeError(f"LM : {msg}")
    return llm_h
