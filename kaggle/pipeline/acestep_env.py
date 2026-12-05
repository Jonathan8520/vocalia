"""Installation d'ACE-Step 1.5 (licence MIT) dans l'image Kaggle et chargement des modèles."""
import io
import os
import sys
import tarfile
import urllib.request

from .common import TMP, find_input_dir, link_tree, log, pip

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
        link_tree(cache, ck)
        return ck, "cache"
    from huggingface_hub import snapshot_download
    log("Poids ACE-Step depuis Hugging Face")
    snapshot_download(MAIN_REPO, local_dir=ck)
    return ck, "huggingface"


def load(lm="acestep-5Hz-lm-1.7B", dit="acestep-v15-turbo", device="cuda"):
    from acestep.handler import AceStepHandler
    from acestep.llm_inference import LLMHandler
    dit_h = AceStepHandler()
    msg, ok = dit_h.initialize_service(project_root=CODE_DIR, config_path=dit, device=device)
    if not ok:
        raise RuntimeError(f"DiT : {msg}")
    llm_h = LLMHandler()
    msg, ok = llm_h.initialize(checkpoint_dir=os.path.join(CODE_DIR, "checkpoints"), lm_model_path=lm,
                               backend="pt", device=device)
    if not ok:
        raise RuntimeError(f"LM : {msg}")
    return dit_h, llm_h


def load_lm(lm="acestep-5Hz-lm-1.7B", device="cuda"):
    """Charge seulement le LM d'ACE-Step (écriture de paroles, sans le DiT)."""
    from acestep.llm_inference import LLMHandler
    llm_h = LLMHandler()
    msg, ok = llm_h.initialize(checkpoint_dir=os.path.join(CODE_DIR, "checkpoints"), lm_model_path=lm,
                               backend="pt", device=device)
    if not ok:
        raise RuntimeError(f"LM : {msg}")
    return llm_h
