"""Graphes ComfyUI (format API) pour les images clés (FLUX.2 klein 4B) et l'animation (Wan 2.2 I2V A14B + LoRA
lightx2v 4 étapes), assemblage des images en vidéo et contrôles automatiques (images noires ou figées, nombre d'images)."""
import json
import os
import re

from .common import sh

WAN_HIGH = "Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf"
WAN_LOW = "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf"
LORA_HIGH = "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"
LORA_LOW = "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"
UMT5 = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
WAN_VAE = "wan_2.1_vae.safetensors"
FLUX = "flux-2-klein-4b.safetensors"
QWEN = "qwen_3_4b.safetensors"
FLUX_VAE = "flux2-vae.safetensors"

FPS = 16  # cadence native de Wan 2.2 A14B
# Négatif recommandé par Wan (en chinois dans le dépôt officiel) ; inutile à cfg 1 mais gardé pour d'autres réglages.
NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，"
            "残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，"
            "背景人很多，倒着走")

SIZES = {  # (largeur, hauteur) : vidéo Wan 480p et image clé (même rapport, plus grande)
    "16:9": {"video": (832, 480), "key": (1248, 720)},
    "9:16": {"video": (480, 832), "key": (720, 1248)},
}


def keyframe_graph(prompt, width, height, seed, refs=(), steps=4, prefix="key"):
    """FLUX.2 [klein] 4B distillé : 4 étapes, sans guidage. `refs` : noms d'images (dossier d'entrée) servant de
    références pour garder les mêmes personnages et lieux d'un plan à l'autre."""
    g = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": FLUX, "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN, "type": "flux2", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": FLUX_VAE}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}},
    }
    cond = ["pos", 0]
    for i, name in enumerate(refs):
        g[f"ref{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g[f"refs{i}"] = {"class_type": "ImageScaleToTotalPixels",
                         "inputs": {"image": [f"ref{i}", 0], "upscale_method": "lanczos", "megapixels": 1.0, "resolution_steps": 16}}
        g[f"refl{i}"] = {"class_type": "VAEEncode", "inputs": {"pixels": [f"refs{i}", 0], "vae": ["vae", 0]}}
        g[f"refc{i}"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": cond, "latent": [f"refl{i}", 0]}}
        cond = [f"refc{i}", 0]
    g.update({
        "latent": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "sigmas": {"class_type": "Flux2Scheduler", "inputs": {"steps": steps, "width": width, "height": height}},
        "sampler": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "guider": {"class_type": "BasicGuider", "inputs": {"model": ["unet", 0], "conditioning": cond}},
        "sample": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler", 0], "sigmas": ["sigmas", 0],
            "latent_image": ["latent", 0]}},
        "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
        "save": {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": prefix}},
    })
    return g


def i2v_graph(image, prompt, width, height, frames, seed, shift=5.0, steps=4, split=2, prefix="shot", negative=NEGATIVE):
    """Wan 2.2 I2V A14B : expert « bruit fort » sur les `split` premières étapes, expert « bruit faible » ensuite
    (réglages publiés avec le LoRA lightx2v : 4 étapes, coupure à 2, shift 5, euler/simple, cfg 1)."""
    return {
        "hi": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": WAN_HIGH}},
        "lo": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": WAN_LOW}},
        "hil": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["hi", 0], "lora_name": LORA_HIGH, "strength_model": 1.0}},
        "lol": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["lo", 0], "lora_name": LORA_LOW, "strength_model": 1.0}},
        "his": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["hil", 0], "shift": shift}},
        "los": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["lol", 0], "shift": shift}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": UMT5, "type": "wan", "device": "default"}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}},
        "neg": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": negative}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}},
        "img": {"class_type": "LoadImage", "inputs": {"image": image}},
        "i2v": {"class_type": "WanImageToVideo", "inputs": {
            "positive": ["pos", 0], "negative": ["neg", 0], "vae": ["vae", 0], "start_image": ["img", 0],
            "width": width, "height": height, "length": frames, "batch_size": 1}},
        "k1": {"class_type": "KSamplerAdvanced", "inputs": {
            "model": ["his", 0], "add_noise": "enable", "noise_seed": seed, "steps": steps, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "positive": ["i2v", 0], "negative": ["i2v", 1],
            "latent_image": ["i2v", 2], "start_at_step": 0, "end_at_step": split, "return_with_leftover_noise": "enable"}},
        "k2": {"class_type": "KSamplerAdvanced", "inputs": {
            "model": ["los", 0], "add_noise": "disable", "noise_seed": seed, "steps": steps, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "positive": ["i2v", 0], "negative": ["i2v", 1],
            "latent_image": ["k1", 0], "start_at_step": split, "end_at_step": 10000, "return_with_leftover_noise": "disable"}},
        "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["k2", 0], "vae": ["vae", 0]}},
        "save": {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": prefix}},
    }


def frames_for(seconds):
    """Nombre d'images Wan pour une durée : de la forme 4n+1 (contrainte du VAE temporel), 81 au plus."""
    n = max(1, min(20, round(seconds * FPS / 4)))
    return 4 * n + 1


def encode(frames, dst, fps=FPS, crf=18):
    """Images PNG (triées) -> MP4 H.264 lisible partout (yuv420p)."""
    lst = dst + ".txt"
    with open(lst, "w") as f:
        for p in sorted(frames):
            f.write(f"file '{p}'\nduration {1 / fps:.6f}\n")
    sh(f"ffmpeg -loglevel error -y -f concat -safe 0 -i {lst} -r {fps} -c:v libx264 -preset medium -crf {crf} "
       f"-pix_fmt yuv420p -movflags +faststart {dst}")
    os.remove(lst)
    return dst


def probe(path):
    out = sh(f"ffprobe -v error -select_streams v:0 -count_frames -show_entries stream=nb_read_frames,width,height,r_frame_rate "
             f"-show_entries format=duration -of json {path}", quiet=True)
    d = json.loads(out)
    s = d["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return {"frames": int(s["nb_read_frames"]), "width": s["width"], "height": s["height"],
            "fps": round(int(num) / int(den), 2), "duration_s": round(float(d["format"]["duration"]), 2)}


def qa(path, expected_frames=None):
    """Contrôles automatiques : nombre d'images, passages noirs, images figées, mouvement moyen."""
    info = probe(path)
    out = sh(f"ffmpeg -hide_banner -nostats -i {path} -vf blackdetect=d=0.2:pix_th=0.08,freezedetect=n=0.003:d=0.8,"
             f"signalstats,metadata=print:key=lavfi.signalstats.YDIF -f null - 2>&1", check=False, quiet=True)
    black = sum(float(x) for x in re.findall(r"black_duration:\s*([\d.]+)", out))
    frozen = sum(float(x) for x in re.findall(r"freeze_duration:\s*([\d.]+)", out))
    ydif = [float(x) for x in re.findall(r"YDIF=([\d.]+)", out)]
    motion = round(sum(ydif) / len(ydif), 2) if ydif else 0.0
    problems = []
    if expected_frames and info["frames"] < expected_frames - 1:
        problems.append(f"{info['frames']} images au lieu de {expected_frames}")
    if black > 0.3:
        problems.append(f"{black:.1f} s d'images noires")
    if frozen > 0.5 * info["duration_s"]:
        problems.append(f"image figée {frozen:.1f} s sur {info['duration_s']} s")
    if motion < 0.4:
        problems.append(f"presque aucun mouvement (YDIF moyen {motion})")
    return {**info, "black_s": round(black, 2), "frozen_s": round(frozen, 2), "motion_ydif": motion,
            "pass": not problems, "problems": problems}


def contact_sheet(path, dst, cols=4, rows=3, width=320):
    """Planche de vignettes régulièrement espacées (pour que Jonathan juge la qualité ; reste sur Kaggle)."""
    info = probe(path)
    step = max(1, info["frames"] // (cols * rows))
    sh(f"ffmpeg -loglevel error -y -i {path} -vf \"select='not(mod(n\\,{step}))',scale={width}:-2,tile={cols}x{rows}:padding=4:margin=4\" "
       f"-frames:v 1 {dst}")
    return dst
