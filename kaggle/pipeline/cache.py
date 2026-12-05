"""Job « cache des poids » (sans GPU) : télécharge les poids une fois ; la sortie de ce notebook
sert ensuite d'entrée (kernel_sources) aux notebooks de génération, sans retéléchargement."""
import os

from .common import WORK

GROUPS = {
    "acestep": [("ACE-Music/Ace-Step1.5", "acestep-checkpoints", None)],
    "ministral": [("mistralai/Ministral-3-8B-Instruct-2512-BF16", "ministral-3-8b",
                   ["model-*.safetensors", "model.safetensors.index.json", "config.json", "generation_config.json",
                    "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "chat_template.jinja",
                    "processor_config.json"])],
    "whisper": [("openai/whisper-large-v3-turbo", "whisper-large-v3-turbo",
                 ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken"])],
    # Vidéo (Wan 2.2 I2V A14B en GGUF Q4_K_M + LoRA lightx2v 4 étapes, format ComfyUI). Un notebook de cache
    # garde au plus ~20 Go : l'expert « bruit fort » et l'expert « bruit faible » vont dans deux caches distincts.
    "video_high": [
        ("QuantStack/Wan2.2-I2V-A14B-GGUF", "wan-high", ["HighNoise/Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf"]),
        ("Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "wan-lora-high",
         ["split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"]),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "umt5",
         ["split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"]),
    ],
    "video_low": [
        ("QuantStack/Wan2.2-I2V-A14B-GGUF", "wan-low", ["LowNoise/Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf"]),
        ("Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "wan-lora-low",
         ["split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"]),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "wan-vae", ["split_files/vae/wan_2.1_vae.safetensors"]),
    ],
    # Images clés : FLUX.2 [klein] 4B distillé (4 étapes), encodeur Qwen3-4B, VAE FLUX.2.
    "images": [
        ("Comfy-Org/flux2-klein", "flux2-klein", [
            "split_files/diffusion_models/flux-2-klein-4b.safetensors",
            "split_files/text_encoders/qwen_3_4b.safetensors",
            "split_files/vae/flux2-vae.safetensors",
        ]),
    ],
}


def run(job):
    from huggingface_hub import snapshot_download
    groups = job.params.get("groups") or ["acestep", "whisper"]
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
