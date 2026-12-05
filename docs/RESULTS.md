# Résultats et mesures

## Journal des exécutions GPU (compte Kaggle de la mère)

Toutes les exécutions sont en mode batch (nouvelle version qui s'arrête à la fin). Durée = temps de la session Kaggle (hors file d'attente) sauf mention contraire. Quota hebdomadaire : 30 h, remis à zéro le samedi 00:00 UTC.

| Date | Notebook (version) | GPU | Durée | Quota consommé | But | Résultat |
|---|---|---|---|---|---|---|
| 2026-12-05 | vocalia-sonde (v1) | T4 x2 | ~42 s (66 s avec file) | 0,01 h | Sonde de l'environnement | OK |

## Environnement Kaggle mesuré (2026-12-05, sonde v1)

- GPU : 2 × Tesla T4, 15 360 Mio chacune, capacité 7.5, pilote 580.178.04. Le T4 x2 est décompté comme une seule session (0,01 h pour ~40 s).
- CPU : 4 cœurs ; RAM : 31 Go ; `/kaggle/working` : 21 Go ; `/tmp` : 2,7 To libres (disque de travail éphémère).
- Python 3.13.16 ; torch 2.11.0+cu130 ; transformers 5.20.2 ; diffusers 0.42.0 ; accelerate 1.15.0 ; huggingface_hub 1.33.0 ; librosa 0.11.0 ; triton 3.6.0 ; ffmpeg 6.1.1. Absents : vllm, bitsandbytes, xformers, flash_attn.
- `torch.cuda.is_bf16_supported()` répond `True` sur T4 (émulation) : ne pas s'y fier, tester la capacité de calcul (≥ 8.0) comme le fait ACE-Step.
- Réseau : Hugging Face à ~308 Mo/s (1,19 Go en 3,9 s), `git clone` GitHub OK, `pip install` OK.
- Délai de démarrage : ~20 s de file d'attente avant le passage en « running ».
