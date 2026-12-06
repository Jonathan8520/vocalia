"""Graphes ComfyUI (format API) pour les images clés (FLUX.2 klein 4B) et l'animation (Wan 2.2 I2V A14B + LoRA
lightx2v 4 étapes), assemblage des images en vidéo et contrôles automatiques (images noires ou figées, nombre d'images).

Deux façons d'animer un plan :
- graphe complet `i2v_graph` (banc M3, repli « deux serveurs indépendants ») : les deux experts dans le même serveur ;
- pipeline à deux étages, « un expert par GPU » (clip, §2.7 du document de conception) : le GPU 0 encode l'image de
  départ et fait les étapes 1-2 avec l'expert « bruit fort » (`wan_high_graph`), puis enregistre le latent bruité
  (SaveLatent) et le conditionnement (SaveConditioning) ; le pilote déplace ces fichiers (`comfy.take`) ; le GPU 1
  fait les étapes 3-4 avec l'expert « bruit faible », le décodage VAE tuilé et l'interpolation RIFE x2 vers 32 i/s
  (`wan_low_graph`). Chaque serveur ne garde ainsi qu'un expert en mémoire.

Les textes sont encodés en lot avant les images (`text_cond_graph` : Qwen3-4B pour FLUX, umt5 pour Wan), enregistrés
par SaveConditioning et relus par ConditioningLoader : l'encodeur de texte n'occupe plus la VRAM pendant le calcul."""
import json
import math
import os
import re
import shlex
import subprocess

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
# Interpolation (nœuds natifs FrameInterpolationModelLoader + FrameInterpolate de ComfyUI v0.47.3, dossier
# models/frame_interpolation) : RIFE 4.25 par défaut, 4.26 pour comparer, FILM en repli pour les plans à coupure.
RIFE = "rife_v4.25.safetensors"
RIFE_426 = "rife_v4.26.safetensors"
FILM = "film_net_fp16.safetensors"

FPS = 16  # cadence native de Wan 2.2 A14B
INTERP = 2  # RIFE x2 : n images Wan donnent 2n - 1 images
FPS_OUT = FPS * INTERP  # 32 i/s
MAX_FRAMES = 81  # plafond de Wan (4n+1)
# Décodage VAE tuilé (GPU 1) : tuiles SPATIALES de 512 px (64 latents, recouvrement 64 px), jamais de découpage
# temporel (4096 images >= 81). L'estimation mémoire de ComfyUI pour le VAE Wan 2.1 passe de ~5,6 Go (VAEDecode) à
# ~3,4 Go en 832x480 comme en 480x832 (7000 x 60 x 64 x 64 x 2 octets, comfy/sd.py), d'où moins de déchargement de
# l'expert à chaque plan (§2.7). Mesuré sur CPU (2026-12-06, vrai VAE, extraits d'une vraie vidéo Wan) : ces tuiles
# (2 en largeur, 528x64) donnent 57,0 dB contre VAEDecode (pire bande de 32 px : 48 dB, au recouvrement) ; un
# découpage temporel (temporal_size 16, préconisé au départ pour descendre à ~1,8 Go) recommence le décodeur causal
# à froid à chaque tuile : 18,7 dB à la jointure, 27,8 dB en moyenne (256x160, 25 images). Temps et VRAM sur T4 : M3.
TILED_DECODE = {"tile_size": 512, "overlap": 64, "temporal_size": 4096, "temporal_overlap": 4}
# Négatif recommandé par Wan (en chinois dans le dépôt officiel) ; inutile à cfg 1 mais gardé pour d'autres réglages.
NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，"
            "残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，"
            "背景人很多，倒着走")

SIZES = {  # (largeur, hauteur) : vidéo Wan 480p et image clé (même rapport, plus grande)
    "16:9": {"video": (832, 480), "key": (1248, 720)},
    "9:16": {"video": (480, 832), "key": (720, 1248)},
}

# Encodeurs de texte par famille de modèles : (fichier, type de CLIPLoader).
TEXT_ENCODERS = {"flux2": (QWEN, "flux2"), "wan": (UMT5, "wan")}
_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


# ---------------------------------------------------------------- images clés (FLUX.2 klein)


def _flux_graph(head, cond, width, height, seed, refs, steps, prefix, ref_megapixels):
    """Corps commun des graphes FLUX.2 klein : `head` contient le modèle, le VAE et le conditionnement `cond`."""
    g = dict(head)
    for i, name in enumerate(refs):
        g[f"ref{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g[f"refs{i}"] = {"class_type": "ImageScaleToTotalPixels",
                         "inputs": {"image": [f"ref{i}", 0], "upscale_method": "lanczos", "megapixels": ref_megapixels,
                                    "resolution_steps": 16}}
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


def keyframe_graph(prompt, width, height, seed, refs=(), steps=4, prefix="key", ref_megapixels=1.0):
    """FLUX.2 [klein] 4B distillé : 4 étapes, sans guidage. `refs` : noms d'images (dossier d'entrée) servant de
    références pour garder les mêmes personnages et lieux d'un plan à l'autre (la première est « image 1 »)."""
    head = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": FLUX, "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": QWEN, "type": "flux2", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": FLUX_VAE}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}},
    }
    return _flux_graph(head, ["pos", 0], width, height, seed, refs, steps, prefix, ref_megapixels)


def keyframe_graph_c(cond_name, width, height, seed, refs=(), steps=4, prefix="key", ref_megapixels=1.0):
    """Comme `keyframe_graph`, mais le prompt est un conditionnement déjà encodé (`text_cond_graph(kind="flux2")`,
    fichier du dossier models/embeddings) : Qwen3-4B (8 Go) n'est plus chargé à côté du DiT FLUX (7,75 Go)."""
    head = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": FLUX, "weight_dtype": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": FLUX_VAE}},
        "pos": {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_name}},
    }
    return _flux_graph(head, ["pos", 0], width, height, seed, refs, steps, prefix, ref_megapixels)


# ---------------------------------------------------------------- textes encodés en lot


def text_cond_graph(texts, kind, prefix):
    """Encode tous les textes d'un lot avec un seul chargement de l'encodeur et enregistre chaque conditionnement.

    texts : {clé: texte} ; clé de 1 à 64 caractères [A-Za-z0-9_-] (elle devient un nom de fichier).
    kind : "flux2" (Qwen3-4B, prompts des images clés) ou "wan" (umt5-xxl, prompts de mouvement).
    Le serveur écrit `<sortie>/<prefix>/<clé>_00001_.safetensors` (SaveConditioning ne publie aucune sortie
    d'interface : le pilote les retrouve avec `comfy.find_conds(serveur, f"{prefix}/{clé}")`). Préfixe unique par lot,
    sinon le compteur de ComfyUI repart du plus grand numéro existant."""
    if kind not in TEXT_ENCODERS:
        raise ValueError(f"famille inconnue : {kind} (attendu : {', '.join(TEXT_ENCODERS)})")
    if not texts:
        raise ValueError("aucun texte à encoder")
    clip_name, clip_type = TEXT_ENCODERS[kind]
    g = {"clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": clip_type, "device": "default"}}}
    for i, (key, text) in enumerate(texts.items()):
        if not _KEY.match(key):
            raise ValueError(f"clé invalide pour un nom de fichier : {key!r}")
        g[f"t{i}"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": text}}
        g[f"s{i}"] = {"class_type": "SaveConditioning", "inputs": {"conditioning": [f"t{i}", 0],
                                                                  "filename_prefix": f"{prefix}/{key}"}}
    return g


# ---------------------------------------------------------------- animation (Wan 2.2 I2V A14B)


def _check_wan(width, height, frames):
    if frames < 5 or frames > MAX_FRAMES or (frames - 1) % 4:
        raise ValueError(f"{frames} images : Wan attend 4n+1 images, de 5 à {MAX_FRAMES}")
    if width % 16 or height % 16:
        raise ValueError(f"taille {width}x{height} : multiples de 16 attendus")


def _expert(g, tag, unet, lora, shift):
    """Ajoute un expert Wan GGUF + LoRA lightx2v + décalage du bruit ; renvoie le nœud du modèle prêt."""
    g[tag] = {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet}}
    g[f"{tag}l"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": [tag, 0], "lora_name": lora, "strength_model": 1.0}}
    g[f"{tag}s"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": [f"{tag}l", 0], "shift": shift}}
    return [f"{tag}s", 0]


def _decode_tail(g, samples, prefix, interp=1, rife=RIFE, tiled=None):
    """Décodage VAE (tuilé si `tiled`), interpolation (RIFE ou FILM, x`interp`) puis images PNG `prefix_NNNNN_.png`."""
    if tiled:
        g["decode"] = {"class_type": "VAEDecodeTiled", "inputs": {"samples": samples, "vae": ["vae", 0], **tiled}}
    else:
        g["decode"] = {"class_type": "VAEDecode", "inputs": {"samples": samples, "vae": ["vae", 0]}}
    images = ["decode", 0]
    if interp and interp > 1:
        g["vfi_model"] = {"class_type": "FrameInterpolationModelLoader", "inputs": {"model_name": rife}}
        g["vfi"] = {"class_type": "FrameInterpolate", "inputs": {"interp_model": ["vfi_model", 0], "images": images,
                                                                "multiplier": int(interp)}}
        images = ["vfi", 0]
    g["save"] = {"class_type": "SaveImage", "inputs": {"images": images, "filename_prefix": prefix}}
    return g


def i2v_graph(image, prompt, width, height, frames, seed, shift=5.0, steps=4, split=2, prefix="shot", negative=NEGATIVE,
              cond_pos=None, interp=1, rife=RIFE, tiled=None):
    """Wan 2.2 I2V A14B : expert « bruit fort » sur les `split` premières étapes, expert « bruit faible » ensuite
    (réglages publiés avec le LoRA lightx2v : 4 étapes, coupure à 2, shift 5, euler/simple, cfg 1).

    Graphe complet dans un seul serveur : banc M3 et repli « deux serveurs indépendants » du clip. Par défaut, il est
    identique à celui du banc M3 (umt5 dans le graphe, VAEDecode, 16 i/s). Options du repli : `cond_pos` (prompt déjà
    encodé par `text_cond_graph(kind="wan")`, `prompt` et `negative` sont alors ignorés ; négatif = zéros, sans effet
    à cfg 1), `interp` (2 = RIFE x2 vers 32 i/s avec le modèle `rife`), `tiled` (réglages de VAEDecodeTiled)."""
    g = {
        "hi": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": WAN_HIGH}},
        "lo": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": WAN_LOW}},
        "hil": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["hi", 0], "lora_name": LORA_HIGH, "strength_model": 1.0}},
        "lol": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["lo", 0], "lora_name": LORA_LOW, "strength_model": 1.0}},
        "his": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["hil", 0], "shift": shift}},
        "los": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["lol", 0], "shift": shift}},
    }
    if cond_pos is None:
        g.update({
            "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": UMT5, "type": "wan", "device": "default"}},
            "pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}},
            "neg": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": negative}},
        })
    else:
        g.update({
            "pos": {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_pos}},
            "neg": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}},
        })
    g.update({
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
    })
    return _decode_tail(g, ["k2", 0], prefix, interp=interp, rife=rife, tiled=tiled)


def wan_high_graph(image, cond_pos, width, height, frames, seed, prefix, shift=5.0, steps=4, split=2, save_neg=False,
                   unet=WAN_HIGH, lora=LORA_HIGH):
    """Étage 0 (GPU 0) : encodage VAE de l'image de départ (WanImageToVideo) et étapes [0, split) avec l'expert
    « bruit fort ». Écrit dans le dossier de sortie du serveur :
      <prefix>/lat_00001_.latent        latent bruité (SaveLatent, publié sous "latents" : comfy.Server.run le relève)
      <prefix>/pos_00001_.safetensors   conditionnement positif avec l'image de départ encodée (concat_latent_image,
                                        concat_mask) : comfy.find_conds(serveur, f"{prefix}/pos")
      <prefix>/neg_00001_.safetensors   seulement si save_neg (inutile : le négatif vaut ConditioningZeroOut(pos))
    `image` : image de départ déjà à la taille de la vidéo (prepare_start_image) ; `cond_pos` : prompt Wan encodé
    (text_cond_graph(kind="wan")). Préfixe unique par plan ET par tentative."""
    _check_wan(width, height, frames)
    g = {}
    model = _expert(g, "hi", unet, lora, shift)
    g.update({
        "pos": {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_pos}},
        # À cfg 1, ComfyUI ne calcule pas le passage négatif : des zéros suffisent (même forme que le positif).
        "neg": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}},
        "img": {"class_type": "LoadImage", "inputs": {"image": image}},
        "i2v": {"class_type": "WanImageToVideo", "inputs": {
            "positive": ["pos", 0], "negative": ["neg", 0], "vae": ["vae", 0], "start_image": ["img", 0],
            "width": width, "height": height, "length": frames, "batch_size": 1}},
        "k1": {"class_type": "KSamplerAdvanced", "inputs": {
            "model": model, "add_noise": "enable", "noise_seed": seed, "steps": steps, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "positive": ["i2v", 0], "negative": ["i2v", 1],
            "latent_image": ["i2v", 2], "start_at_step": 0, "end_at_step": split, "return_with_leftover_noise": "enable"}},
        "sl": {"class_type": "SaveLatent", "inputs": {"samples": ["k1", 0], "filename_prefix": f"{prefix}/lat"}},
        "sp": {"class_type": "SaveConditioning", "inputs": {"conditioning": ["i2v", 0], "filename_prefix": f"{prefix}/pos"}},
    })
    if save_neg:
        g["sn"] = {"class_type": "SaveConditioning", "inputs": {"conditioning": ["i2v", 1], "filename_prefix": f"{prefix}/neg"}}
    return g


def wan_low_graph(latent_name, cond_pos, cond_neg, seed, prefix, shift=5.0, steps=4, split=2, interp=INTERP, rife=RIFE,
                  tiled=TILED_DECODE, decode=True, unet=WAN_LOW, lora=LORA_LOW):
    """Étage 1 (GPU 1) : étapes [split, steps) avec l'expert « bruit faible » sur le latent de l'étage 0, puis
    décodage VAE tuilé et interpolation x`interp` (RIFE 4.25 natif ; images d'origine recopiées aux indices pairs).
    Produit `prefix_NNNNN_.png` : (frames - 1) x interp + 1 images à FPS x interp i/s (161 pour 81 images Wan).

    latent_name : fichier .latent à la RACINE du dossier d'entrée de ce serveur (comfy.take(chemin, serveur)) ;
    cond_pos : conditionnement positif enregistré par l'étage 0, déplacé dans models/embeddings ;
    cond_neg : None (négatif = ConditioningZeroOut(cond_pos), identique à celui de l'étage 0) ou un fichier ;
    decode=False : enregistre seulement le latent final (`<prefix>/fin_00001_.latent`) pour le décoder ailleurs
    (`wan_decode_graph`, équilibrage des deux GPU) ; tiled=None : VAEDecode non tuilé ; interp <= 1 : 16 i/s."""
    g = {}
    model = _expert(g, "lo", unet, lora, shift)
    g["pos"] = {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_pos}}
    if cond_neg:
        g["neg"] = {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_neg}}
    else:
        g["neg"] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}}
    g.update({
        "lat": {"class_type": "LoadLatent", "inputs": {"latent": latent_name}},
        "k2": {"class_type": "KSamplerAdvanced", "inputs": {
            "model": model, "add_noise": "disable", "noise_seed": seed, "steps": steps, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "positive": ["pos", 0], "negative": ["neg", 0],
            "latent_image": ["lat", 0], "start_at_step": split, "end_at_step": 10000, "return_with_leftover_noise": "disable"}},
    })
    if not decode:
        g["sl"] = {"class_type": "SaveLatent", "inputs": {"samples": ["k2", 0], "filename_prefix": f"{prefix}/fin"}}
        return g
    g["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}}
    return _decode_tail(g, ["k2", 0], prefix, interp=interp, rife=rife, tiled=tiled)


def wan_decode_graph(latent_name, prefix, interp=INTERP, rife=RIFE, tiled=TILED_DECODE):
    """Décodage seul d'un latent Wan final (fichier .latent à la racine du dossier d'entrée) + interpolation :
    équilibrage (le GPU 0 décode un plan sur deux entre deux passages de l'expert fort) ou nouvelle interpolation
    avec FILM (`rife=FILM`) d'un plan où RIFE a fondu une coupure (§2.8)."""
    g = {"lat": {"class_type": "LoadLatent", "inputs": {"latent": latent_name}},
         "vae": {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}}}
    return _decode_tail(g, ["lat", 0], prefix, interp=interp, rife=rife, tiled=tiled)


def prepare_start_image(src, dst, width, height, gray=False):
    """Image clé -> image de départ de Wan à la taille exacte de la vidéo (832x480 ou 480x832), recadrée au centre
    puis réduite en Lanczos : WanImageToVideo la réduirait sinon en bilinéaire sans antialiasing (repliement sur les
    cheveux, l'aquarelle, les contours de dessin animé, §2.6). gray : noir et blanc (style « cinema »). L'image clé
    pleine taille reste pour l'affiche et les planches. Renvoie dst (PNG)."""
    from PIL import Image
    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        old, new = w / h, width / height
        x = y = 0  # même recadrage centré que comfy.utils.common_upscale(..., "center")
        if old > new:
            x = round((w - w * (new / old)) / 2)
        elif old < new:
            y = round((h - h * (old / new)) / 2)
        if x or y:
            im = im.crop((x, y, w - x, h - y))
        im = im.resize((width, height), Image.Resampling.LANCZOS)
        if gray:
            im = im.convert("L").convert("RGB")
        im.save(dst, format="PNG")
    return dst


def frames_for(seconds, fps=FPS):
    """Nombre d'images Wan pour une durée : de la forme 4n+1 (contrainte du VAE temporel), 81 au plus, arrondi PAR
    EXCÈS (un plan ne doit jamais être plus court que demandé : 3,6 s -> 61 images, et non 57)."""
    n = max(1, min(20, math.ceil((seconds * fps - 1) / 4 - 1e-9)))
    return 4 * n + 1


def out_frames(frames, interp=INTERP):
    """Images après interpolation x`interp` : n images Wan donnent (n - 1) x interp + 1 images (161 pour 81)."""
    return (frames - 1) * interp + 1 if interp > 1 else frames


# ---------------------------------------------------------------- encodage


def encode(frames, dst, fps=FPS, crf=18):
    """Images PNG (triées) -> MP4 H.264 lisible partout (yuv420p). Démultiplexeur concat : nombre d'images juste à
    16 i/s (banc M3), mais une image doublée à 32 i/s (162 au lieu de 161) : pour le clip, utiliser `encode_seq`."""
    lst = dst + ".txt"
    with open(lst, "w") as f:
        for p in sorted(frames):
            f.write(f"file '{p}'\nduration {1 / fps:.6f}\n")
    sh(f"ffmpeg -loglevel error -y -f concat -safe 0 -i {lst} -r {fps} -c:v libx264 -preset medium -crf {crf} "
       f"-pix_fmt yuv420p -movflags +faststart {dst}")
    os.remove(lst)
    return dst


_SEQ = re.compile(r"^(?P<stem>.+)_(?P<num>\d{5,})_\.png$")


def encode_seq(frames, dst, fps=FPS_OUT, crf=14, preset="veryfast", expected=None):
    """Images PNG de SaveImage (`<préfixe>_00001_.png`…, numérotation continue) -> MP4 H.264 yuv420p, par le
    démultiplexeur image2 (`-framerate fps -start_number n0`), qui donne exactement une image par PNG (161 pour 161).
    Contrôle strict : le MP4 doit avoir `expected` images (par défaut, autant que de PNG), sinon RuntimeError.
    Conversion RVB -> YUV par défaut (BT.601 non marquée) : le montage la convertit en BT.709."""
    if not frames:
        raise ValueError("aucune image à encoder")
    parts = []
    for p in sorted(frames):
        m = _SEQ.match(os.path.basename(p))
        if not m:
            raise ValueError(f"nom d'image inattendu : {os.path.basename(p)}")
        parts.append((os.path.dirname(p), m.group("stem"), int(m.group("num")), len(m.group("num"))))
    if len({(d, s, w) for d, s, _, w in parts}) != 1:
        raise ValueError("images de plusieurs préfixes ou dossiers : un préfixe unique par plan et par tentative")
    d, stem, n0, width = parts[0]
    nums = [n for _, _, n, _ in parts]
    if nums != list(range(n0, n0 + len(nums))):
        raise ValueError(f"numérotation discontinue ({nums[0]} à {nums[-1]} pour {len(nums)} images)")
    pattern = os.path.join(d, stem.replace("%", "%%") + f"_%0{width}d_.png")
    sh(f"ffmpeg -loglevel error -y -framerate {fps} -start_number {n0} -i {shlex.quote(pattern)} -frames:v {len(nums)} "
       f"-c:v libx264 -preset {preset} -crf {crf} -pix_fmt yuv420p -movflags +faststart {shlex.quote(dst)}")
    want = len(nums) if expected is None else int(expected)
    got = probe(dst)["frames"]
    if got != want:
        raise RuntimeError(f"{os.path.basename(dst)} : {got} images au lieu de {want}")
    return dst


def probe(path):
    out = sh(f"ffprobe -v error -select_streams v:0 -count_frames -show_entries stream=nb_read_frames,width,height,r_frame_rate "
             f"-show_entries format=duration -of json {shlex.quote(path)}", quiet=True)
    d = json.loads(out)
    s = d["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return {"frames": int(s["nb_read_frames"]), "width": s["width"], "height": s["height"],
            "fps": round(int(num) / int(den), 2), "duration_s": round(float(d["format"]["duration"]), 2)}


# ---------------------------------------------------------------- contrôles


def qa(path, expected_frames=None):
    """Contrôles automatiques du banc M3 : nombre d'images, passages noirs, images figées, mouvement moyen.
    Pour un plan de clip interpolé, utiliser `shot_qa` (seuils finaux, images d'origine seulement)."""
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


_FRAME = re.compile(r"frame:\s*(\d+)\s+pts:\s*\S+\s+pts_time:\s*([-\d.]+)")
_META = re.compile(r"lavfi\.([\w.]+)=(\S+)")


def _frames_meta(log):
    """Métadonnées par image du filtre `metadata=mode=print` : [{"t": s, "signalstats.YDIF": …, "scd.score": …}]."""
    frames = []
    for line in log.splitlines():
        m = _FRAME.search(line)
        if m:
            frames.append({"t": float(m.group(2))})
            continue
        m = _META.search(line)
        if m and frames:
            try:
                frames[-1][m.group(1)] = float(m.group(2))
            except ValueError:
                pass
    return frames


def _freeze_total(frames, end):
    """Durée figée totale ; une immobilité qui dure jusqu'à la fin n'a pas de freeze_end : on la compte jusqu'à `end`."""
    total, start = 0.0, None
    for f in frames:
        if "freezedetect.freeze_start" in f:
            start = f["freezedetect.freeze_start"]
        if "freezedetect.freeze_duration" in f:
            total += f["freezedetect.freeze_duration"]
            start = None
    if start is not None:
        total += max(0.0, end - start)
    return total


def ssim(a, b, win=7):
    """SSIM moyenne de deux images en niveaux de gris (tableaux numpy 2D, 0-255), fenêtre carrée `win` (numpy seul)."""
    import numpy as np
    a, b = a.astype(np.float64), b.astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2

    def box(x):
        s = np.pad(x, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        return (s[win:, win:] - s[:-win, win:] - s[win:, :-win] + s[:-win, :-win]) / (win * win)

    ma, mb = box(a), box(b)
    va, vb, cov = box(a * a) - ma * ma, box(b * b) - mb * mb, box(a * b) - ma * mb
    m = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
    return float(m.mean())


def _gray_frames(path, interp, width, height):
    """Images d'origine (indices multiples de `interp`) en niveaux de gris, réduites à ~1/4 : tableau (n, h, w)."""
    import numpy as np
    w = max(16, (width // 4) // 2 * 2)
    h = max(16, (height // 4) // 2 * 2)
    sel = f"select='not(mod(n\\,{interp}))'," if interp > 1 else ""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-an", "-vf", f"{sel}scale={w}:{h}:flags=area,format=gray",
                        "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg : {r.stderr.decode(errors='replace')[-800:]}")
    n = len(r.stdout) // (w * h)
    return np.frombuffer(r.stdout[:n * w * h], dtype=np.uint8).reshape(n, h, w)


# Mouvements de caméra qui changent toute l'image : la SSIM première/dernière image n'y dit rien d'une transformation.
SSIM_EXEMPT = ("orbit", "pan_left", "pan_right")


def shot_qa(path, expected_frames, interp=INTERP, camera=None, black_max_s=0.3, frozen_max_s=1.0, motion_min=0.4,
            cut_score=15.0, ssim_min=0.15, uniform_std=5.0, uniform_max=0.1):
    """Contrôles d'un plan de clip interpolé (§2.8), avec les seuils FINAUX : c'est le seul moment où l'on peut encore
    refaire le plan. Les contenus se mesurent sur les images d'origine de Wan (indices pairs pour RIFE x2 : le nœud
    natif les recopie à l'identique), sinon la différence entre images voisines serait divisée par deux.

    Bloquant (`problems`) : nombre d'images exactement égal à `expected_frames` (ffprobe) ; noir > black_max_s
    (blackdetect d=0,2 pix_th=0,08) ; figé > frozen_max_s (freezedetect n=-55dB d=0,75, comme le contrôle final) ;
    YDIF moyen < motion_min ; plus de `uniform_max` des images unies (écart-type de luminance < uniform_std sur 255).
    Suspect : `cut` (score scdet >= cut_score hors première image : RIFE a fondu une coupure, refaire ou interpoler
    avec FILM) ; `morph` (SSIM de luminance entre première et dernière image < ssim_min, hors caméra en orbite ou en
    panoramique : visage qui fond, personnage qui change). Seuils de mouvement, SSIM et coupe : à recaler en M3/M4.
    Renvoie {frames, width, height, fps, duration_s, black_s, frozen_s, motion_ydif, uniform_ratio, cut_at,
    max_cut_score, ssim_first_last, cut, morph, problems, pass}."""
    info = probe(path)
    sel = f"select='not(mod(n\\,{interp}))'," if interp > 1 else ""
    log = sh(f"ffmpeg -hide_banner -nostats -i {shlex.quote(path)} -an -vf \"{sel}scdet=threshold=100,"
             f"blackdetect=d=0.2:pix_th=0.08,freezedetect=n=-55dB:d=0.75,signalstats,metadata=mode=print\" "
             f"-f null - 2>&1", check=False, quiet=True)
    frames = _frames_meta(log)
    step = interp / (info["fps"] or FPS_OUT)
    end = (frames[-1]["t"] + step) if frames else info["duration_s"]
    black = sum(float(x) for x in re.findall(r"black_duration:\s*([\d.]+)", log))
    frozen = _freeze_total(frames, end)
    ydif = [f.get("signalstats.YDIF", 0.0) for f in frames[1:]]
    motion = round(sum(ydif) / len(ydif), 2) if ydif else 0.0
    cuts = [(round(f["t"], 3), round(f["scd.score"], 1)) for f in frames[1:] if f.get("scd.score", 0.0) >= cut_score]
    max_cut = max((f.get("scd.score", 0.0) for f in frames[1:]), default=0.0)

    gray = _gray_frames(path, interp, info["width"], info["height"])
    uniform = float((gray.reshape(len(gray), -1).std(axis=1) < uniform_std).mean()) if len(gray) else 1.0
    s = ssim(gray[0], gray[-1]) if len(gray) >= 2 else 0.0

    problems = []
    if info["frames"] != expected_frames:
        problems.append(f"{info['frames']} images au lieu de {expected_frames}")
    if black > black_max_s:
        problems.append(f"{black:.1f} s d'images noires")
    if frozen > frozen_max_s:
        problems.append(f"image figée {frozen:.1f} s")
    if motion < motion_min:
        problems.append(f"presque aucun mouvement (YDIF moyen {motion})")
    if uniform > uniform_max:
        problems.append(f"{uniform:.0%} d'images unies")
    morph = s < ssim_min and camera not in SSIM_EXEMPT
    if cuts:
        problems.append(f"coupure dans le plan à {cuts[0][0]} s (score {cuts[0][1]})")
    if morph:
        problems.append(f"première et dernière image trop différentes (SSIM {s:.2f})")
    return {**info, "expected_frames": expected_frames, "black_s": round(black, 2), "frozen_s": round(frozen, 2),
            "motion_ydif": motion, "uniform_ratio": round(uniform, 3), "cut_at": cuts, "max_cut_score": round(max_cut, 1),
            "ssim_first_last": round(s, 3), "cut": bool(cuts), "morph": bool(morph),
            "pass": not problems, "problems": problems}


def contact_sheet(path, dst, cols=4, rows=3, width=320):
    """Planche de vignettes régulièrement espacées (pour que Jonathan juge la qualité ; reste sur Kaggle)."""
    info = probe(path)
    step = max(1, info["frames"] // (cols * rows))
    sh(f"ffmpeg -loglevel error -y -i {path} -vf \"select='not(mod(n\\,{step}))',scale={width}:-2,tile={cols}x{rows}:padding=4:margin=4\" "
       f"-frames:v 1 {dst}")
    return dst
