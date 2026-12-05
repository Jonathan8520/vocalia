# Résultats et mesures

## Journal des exécutions GPU (compte Kaggle de la mère)

Toutes les exécutions sont en mode batch (nouvelle version qui s'arrête à la fin). Durée = temps de la session Kaggle (hors file d'attente) sauf mention contraire. Quota hebdomadaire : 30 h, remis à zéro le samedi 00:00 UTC.

| Date | Notebook (version) | GPU | Durée | Quota consommé | But | Résultat |
|---|---|---|---|---|---|---|
| 2026-12-05 | vocalia-sonde (v1) | T4 x2 | ~42 s (66 s avec file) | 0,01 h | Sonde de l'environnement | OK |

## Caches de poids (sessions sans GPU, hors quota GPU)

Chaque cache est la sortie d'un notebook sans GPU, montée ensuite en entrée (`kernel_sources`) des notebooks de génération. Téléchargement depuis Hugging Face à ~300-400 Mo/s ; l'enregistrement de la sortie par Kaggle prend ensuite quelques minutes.

| Date | Notebook | Contenu | Taille | Téléchargement | Durée totale (avec enregistrement) |
|---|---|---|---|---|---|
| 2026-12-05 | vocalia-poids-chanson | ACE-Step 1.5 (DiT turbo, LM 1.7B, encodeurs) + Whisper large-v3-turbo | 11,7 Go | ~40 s | ~7 min |
| 2026-12-05 | vocalia-poids-paroles | Ministral 3 8B Instruct BF16 | 16,8 Go | — | terminé à 21:13 UTC |
| 2026-12-05 | vocalia-poids-video-haut | Wan 2.2 I2V A14B « bruit fort » GGUF Q4_K_M + LoRA lightx2v 4 étapes + umt5-xxl fp8 | 17,6 Go | 60 s | ~5 min |
| 2026-12-05 | vocalia-poids-video-bas | Wan 2.2 I2V A14B « bruit faible » GGUF Q4_K_M + LoRA lightx2v + VAE Wan 2.1 | 11,1 Go | 32 s | ~5 min |
| 2026-12-05 | vocalia-poids-images | FLUX.2 [klein] 4B + Qwen3-4B + VAE FLUX.2 (format ComfyUI) | 16,1 Go | 44 s | ~12 min |

## Environnement Kaggle mesuré (2026-12-05, sonde v1)

- GPU : 2 × Tesla T4, 15 360 Mio chacune, capacité 7.5, pilote 580.178.04. Le T4 x2 est décompté comme une seule session (0,01 h pour ~40 s).
- CPU : 4 cœurs ; RAM : 31 Go ; `/kaggle/working` : 21 Go ; `/tmp` : 2,7 To libres (disque de travail éphémère).
- Python 3.13.16 ; torch 2.11.0+cu130 ; transformers 5.20.2 ; diffusers 0.42.0 ; accelerate 1.15.0 ; huggingface_hub 1.33.0 ; librosa 0.11.0 ; triton 3.6.0 ; ffmpeg 6.1.1. Absents : vllm, bitsandbytes, xformers, flash_attn.
- `torch.cuda.is_bf16_supported()` répond `True` sur T4 (émulation) : ne pas s'y fier, tester la capacité de calcul (≥ 8.0) comme le fait ACE-Step.
- Réseau : Hugging Face à ~308 Mo/s (1,19 Go en 3,9 s), `git clone` GitHub OK, `pip install` OK.
- Délai de démarrage : ~20 s de file d'attente avant le passage en « running ».

## Worker Cloudflare mesuré en production (2026-12-05)

- **Import d'un fichier de 30 Mo** (WAV synthétique de 170 s, aucun contenu personnel ; supprimé après le test) depuis le conteneur de développement, par le relais Pages : envoi accepté en 3,5 s puis 4,2 s (deux essais). Pas de dépassement du temps CPU du plan gratuit : le Worker transmet le flux au Durable Object `Files` sans le garder en mémoire.
- **Relecture** : requête `Range` de 1 Mo → 206 avec le bon `content-range` et un contenu identique ; téléchargement complet → 200, 29 988 078 octets identiques au fichier envoyé, en 0,46 s, avec le nom « Test-technique.wav ».
- **Suppression** : la chanson passe à la corbeille, et son Durable Object est vidé au nettoyage suivant.
- **Bug trouvé grâce aux journaux du Worker (`wrangler tail`, 21:45 UTC)** : chaque appel du Worker à l'API Kaggle échouait en production avec « Illegal invocation » : le client gardait `fetch` comme méthode de l'objet, ce que le moteur de Cloudflare refuse (Node l'accepte, d'où des tests verts). Conséquence : quota jamais affiché, et aucun job n'aurait pu partir. Corrigé (`worker/src/kaggle.js`) et couvert par un test qui reproduit la contrainte (`worker/test/kaggle.test.mjs`).
