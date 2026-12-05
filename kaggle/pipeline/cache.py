"""Job « cache des poids » (sans GPU) : télécharge les poids une fois ; la sortie de ce notebook
sert ensuite d'entrée (kernel_sources) aux notebooks de génération, sans retéléchargement."""
import os

from .common import WORK

GROUPS = {
    "acestep": [("ACE-Music/Ace-Step1.5", "acestep-checkpoints", None)],
    "whisper": [("openai/whisper-large-v3-turbo", "whisper-large-v3-turbo",
                 ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken"])],
}


def run(job):
    from huggingface_hub import snapshot_download
    groups = job.params.get("groups") or list(GROUPS)
    sizes = {}
    for g in groups:
        for repo, folder, patterns in GROUPS[g]:
            job.start(f"telechargement_{folder}")
            dst = os.path.join(WORK, folder)
            snapshot_download(repo, local_dir=dst, allow_patterns=patterns)
            for junk in (".cache",):
                p = os.path.join(dst, junk)
                if os.path.isdir(p):
                    import shutil
                    shutil.rmtree(p)
            sizes[folder] = round(sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(dst) for f in fs) / 1e9, 2)
            job.stop(f"telechargement_{folder}")
    job.result["outputs"] = {"folders_gb": sizes}
