"""Job « cache des poids » (sans GPU) : télécharge les poids une fois ; la sortie de ce notebook
sert ensuite d'entrée (kernel_sources) aux notebooks de génération, sans retéléchargement.

Entrées d'un groupe :
- (dépôt Hugging Face, dossier, motifs) ou (dépôt, dossier, motifs, {"revision": …, "sha256": {chemin: empreinte}}) :
  snapshot_download, à une révision épinglée si elle est donnée ; chaque fichier listé dans "sha256" est vérifié ;
- ("url", adresse, dossier, "sha256:<hex>") : téléchargement direct, écrit sous un nom temporaire et gardé seulement
  si l'empreinte correspond (le Nextcloud de JKU qui héberge beat_this a déjà cassé une fois)."""
import hashlib
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request

from .acestep_env import EXTRA_LMS
from .common import WORK, log

# Révision de Comfy-Org/Frame-Interpolation vérifiée le 2026-12-06 (API HF : non soumis à acceptation) ; les
# empreintes sont celles de l'API (LFS) et des fichiers téléchargés. rife_v4.25/4.26 sont identiques tenseur par
# tenseur aux poids officiels de Practical-RIFE (MIT).
FRAME_INTERP_REV = "aa7009be4d1471ea0bac91d6fe4d7e4b637cbbfc"
BEAT_THIS_URL = "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt"  # beat_this/inference.py:13
REALESR_URL = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-animevideov3.pth"

GROUPS = {
    "acestep": [("ACE-Music/Ace-Step1.5", "acestep-checkpoints", None)],
    # LM 0.6B d'ACE-Step (chansons sur CPU, à l'essai) : dossier au nom du LM, que acestep_env.extra_lm retrouve.
    "acestep_lm06": [(EXTRA_LMS["acestep-5Hz-lm-0.6B"][0], "acestep-5Hz-lm-0.6B", None,
                      {"revision": EXTRA_LMS["acestep-5Hz-lm-0.6B"][1], "sha256": EXTRA_LMS["acestep-5Hz-lm-0.6B"][2]})],
    "ministral": [("mistralai/Ministral-3-8B-Instruct-2512-BF16", "ministral-3-8b",
                   ["model-*.safetensors", "model.safetensors.index.json", "config.json", "generation_config.json",
                    "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "chat_template.jinja",
                    "processor_config.json"])],
    # Ministral sur CPU (llama.cpp) : GGUF officiel Q4_K_M, 5,2 Go, Apache 2.0, non soumis à acceptation (API HF,
    # 2026-12-06) ; révision et empreinte épinglées (lfs.oid de l'API).
    "ministral_gguf": [("mistralai/Ministral-3-8B-Instruct-2512-GGUF", "ministral-3-8b-gguf",
                        ["Ministral-3-8B-Instruct-2512-Q4_K_M.gguf"],
                        {"revision": "0102285ad796bd99af90f58de616092e5630e970",
                         "sha256": {"Ministral-3-8B-Instruct-2512-Q4_K_M.gguf":
                                    "33e7a72cf5e6e2cfc2f2847075acc013d68bba023e35310cef86b5cf8fdca761"}})],
    # Paroles entièrement en hébreu sur CPU (D22) : Gemma 4 26B-A4B, GGUF Q4_0 QAT officiel de Google, 14,4 Go,
    # Apache 2.0, non soumis à acceptation ; révision et empreinte (lfs.oid de l'API HF) vérifiées le 2026-12-06.
    "gemma4_gguf": [("google/gemma-4-26B-A4B-it-qat-q4_0-gguf", "gemma4-26b-a4b-gguf", ["gemma-4-26B_q4_0-it.gguf"],
                     {"revision": "d1c082be9cf3c8a514acf63b8761f4b41935842e",
                      "sha256": {"gemma-4-26B_q4_0-it.gguf":
                                 "3eca3b8f6d7baf218a7dd6bba5fb59a56ee25fe2d567b6f5f589b4f697eca51d"}})],
    # Candidat pour les chansons entièrement en hébreu (Ministral n'annonce pas l'hébreu) : 16,4 Go, Apache 2.0.
    "qwen3": [("Qwen/Qwen3-8B", "qwen3-8b",
               ["*.safetensors", "*.json", "merges.txt", "vocab.json", "LICENSE"])],
    "whisper": [("openai/whisper-large-v3-turbo", "whisper-large-v3-turbo",
                 ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken"])],
    # Vidéo (Wan 2.2 I2V A14B en GGUF Q4_K_M + LoRA lightx2v 4 étapes, format ComfyUI). Un notebook de cache
    # garde au plus ~20 Go : l'expert « bruit fort » et l'expert « bruit faible » vont dans deux caches distincts.
    # Dépôts Comfy-Org renommés depuis la création des caches (anciens noms redirigés en HTTP 307, mêmes fichiers,
    # mêmes tailles, Apache 2.0, vérifié le 2026-12-06) : Wan_2.2_ComfyUI_Repackaged -> Wan-2.2,
    # Wan_2.1_ComfyUI_repackaged -> Wan-2.1, flux2-klein -> Flux-2-Klein-4B.
    "video_high": [
        ("QuantStack/Wan2.2-I2V-A14B-GGUF", "wan-high", ["HighNoise/Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf"]),
        ("Comfy-Org/Wan-2.2", "wan-lora-high",
         ["split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"]),
        ("Comfy-Org/Wan-2.1", "umt5",
         ["split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"]),
    ],
    "video_low": [
        ("QuantStack/Wan2.2-I2V-A14B-GGUF", "wan-low", ["LowNoise/Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf"]),
        ("Comfy-Org/Wan-2.2", "wan-lora-low",
         ["split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"]),
        ("Comfy-Org/Wan-2.1", "wan-vae", ["split_files/vae/wan_2.1_vae.safetensors"]),
    ],
    # Images clés : FLUX.2 [klein] 4B distillé (4 étapes), encodeur Qwen3-4B, VAE FLUX.2.
    "images": [
        ("Comfy-Org/Flux-2-Klein-4B", "flux2-klein", [
            "split_files/diffusion_models/flux-2-klein-4b.safetensors",
            "split_files/text_encoders/qwen_3_4b.safetensors",
            "split_files/vae/flux2-vae.safetensors",
        ]),
    ],
    # Outils du clip (cache vocalia-poids-clip-outils, ~1,8 Go) : Whisper pour l'analyse des paroles (copie, pour ne
    # pas monter tout le cache de la chanson), interpolation RIFE 4.25 (principal), 4.26 (comparaison) et FILM
    # (plans à coupure), rythme beat_this final0 (MIT ; SHA1 e1506282faf66ca10e8ab50ee26bd542b7b9ff0a), option
    # « dessin animé » realesr-animevideov3 (BSD-3). Les polices du karaoké sont dans le dépôt (kaggle/fonts).
    "clip_outils": [
        ("openai/whisper-large-v3-turbo", "whisper-large-v3-turbo",
         ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken"]),
        ("Comfy-Org/Frame-Interpolation", "frame-interpolation", [
            "frame_interpolation/rife_v4.25.safetensors",
            "frame_interpolation/rife_v4.26.safetensors",
            "frame_interpolation/film_net_fp16.safetensors",
        ], {"revision": FRAME_INTERP_REV, "sha256": {
            "frame_interpolation/rife_v4.25.safetensors": "1505884b9bdae956795430d2a70f7e2317b2abd8f130f8cfdb35a5759f909481",
            "frame_interpolation/rife_v4.26.safetensors": "151874592c877740e5db11522f4514df569eeafb0a0fcb2696f16e9e8d317c94",
            "frame_interpolation/film_net_fp16.safetensors": "f226e51375dc839d4b40e5c3d63da560dd1ea1c962364ec78f5adf2d05db05c0",
        }}),
        ("url", BEAT_THIS_URL, "beat-this", "sha256:8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331"),
        ("url", REALESR_URL, "realesrgan", "sha256:b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d"),
    ],
    # LoRA lightx2v « 1022 » (lightx2v/Wan2.2-Distill-Loras, Apache 2.0, libre d'accès, 1,37 Go) : à comparer à la v1
    # au banc M3 ; à garder dans un cache seulement si elle est retenue.
    "video_lora_1022": [
        ("lightx2v/Wan2.2-Distill-Loras", "wan-lora-1022", [
            "wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors",
            "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors",
        ], {"sha256": {
            "wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors":
                "887c3bdeb74e83859c920438e16ca31f39ab18ce189abc5f0e36f8348c5bbb19",
            "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors":
                "8833bd4fd7c8eabebf0bc8ee5cfaf47f4f310ce116928a02c1adf8941dd4b0f1",
        }}),
    ],
}


def entries(group):
    """Entrées normalisées d'un groupe : {"kind": "hf", repo, folder, patterns, revision, sha256} ou
    {"kind": "url", url, folder, name, digest}."""
    out = []
    for e in GROUPS[group]:
        if e[0] == "url":
            _, url, folder, digest = e[:4]
            name = e[4] if len(e) > 4 else os.path.basename(urllib.parse.urlparse(url).path)
            out.append({"kind": "url", "url": url, "folder": folder, "name": name, "digest": digest})
        else:
            opts = e[3] if len(e) > 3 else {}
            out.append({"kind": "hf", "repo": e[0], "folder": e[1], "patterns": e[2],
                        "revision": opts.get("revision"), "sha256": dict(opts.get("sha256") or {})})
    return out


def file_digest(path, algo="sha256", chunk=8 << 20):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _parse_digest(digest):
    algo, _, hexa = digest.partition(":")
    if algo not in ("sha256", "sha1") or not hexa:
        raise ValueError(f"empreinte attendue sous la forme sha256:<hex> : {digest!r}")
    return algo, hexa.lower()


def verify(path, digest):
    """Vrai si le fichier existe et a l'empreinte `algo:hex` donnée."""
    algo, hexa = _parse_digest(digest)
    return os.path.isfile(path) and file_digest(path, algo) == hexa


def download_url(url, dst, digest, timeout=120, retries=3, max_bytes=4 << 30, chunk=8 << 20):
    """Télécharge `url` vers `dst` en calculant l'empreinte au fil de l'eau ; le fichier n'est gardé sous son nom
    final que si l'empreinte correspond (sinon ValueError, après `retries` essais). Rien à faire si `dst` est déjà
    bon. En-tête User-Agent générique ; l'adresse n'est pas journalisée en entier."""
    algo, want = _parse_digest(digest)
    if verify(dst, digest):
        return dst
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    host = urllib.parse.urlparse(url).netloc
    tmp = dst + ".part"
    err = None
    for attempt in range(1, retries + 1):
        h, size = hashlib.new(algo), 0
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "vocalia-cache/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
                while True:
                    b = r.read(chunk)
                    if not b:
                        break
                    size += len(b)
                    if size > max_bytes:
                        raise ValueError(f"fichier trop gros (> {max_bytes} octets)")
                    h.update(b)
                    f.write(b)
            got = h.hexdigest()
            if got != want:
                raise ValueError(f"empreinte {algo} inattendue pour {os.path.basename(dst)} : {got}")
            os.replace(tmp, dst)
            return dst
        except Exception as e:  # nouvel essai, puis échec
            err = e
            if isinstance(e, urllib.error.HTTPError):
                e.close()
            log(f"téléchargement depuis {host} : essai {attempt}/{retries} raté ({type(e).__name__}: {str(e)[:200]})")
            if os.path.exists(tmp):
                os.remove(tmp)
            if attempt < retries:
                time.sleep(2 * attempt)
    raise err if isinstance(err, ValueError) else RuntimeError(f"téléchargement impossible depuis {host} : {err}")


def _size_gb(d):
    return round(sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs) / 1e9, 2)


def run(job):
    groups = job.params.get("groups") or ["acestep", "whisper"]
    sizes, digests = {}, {}
    for g in groups:
        for e in entries(g):
            folder = e["folder"]
            job.start(f"telechargement_{folder}")
            dst = os.path.join(WORK, folder)
            if e["kind"] == "url":
                download_url(e["url"], os.path.join(dst, e["name"]), e["digest"])
                digests[os.path.join(folder, e["name"])] = e["digest"]
                log(f"{e['name']} : empreinte vérifiée")
            else:
                from huggingface_hub import snapshot_download
                snapshot_download(e["repo"], local_dir=dst, allow_patterns=e["patterns"], revision=e["revision"])
                p = os.path.join(dst, ".cache")
                if os.path.isdir(p):
                    shutil.rmtree(p)
                for rel, want in e["sha256"].items():
                    path = os.path.join(dst, rel)
                    got = file_digest(path) if os.path.isfile(path) else None
                    if got != want:
                        raise ValueError(f"empreinte SHA-256 inattendue pour {e['repo']}/{rel} : {got}")
                    digests[os.path.join(folder, rel)] = f"sha256:{want}"
                if e["sha256"]:
                    log(f"{folder} : {len(e['sha256'])} empreintes vérifiées")
            sizes[folder] = _size_gb(dst)
            job.stop(f"telechargement_{folder}")
    job.result["outputs"] = {"folders_gb": sizes, "verified": digests}
