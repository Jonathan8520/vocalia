# Vérifications

Chaque affirmation « À VÉRIFIER » de CLAUDE.md, vérifiée dans sa source officielle. Résultat : confirmé, infirmé ou corrigé.

## Section 2 et section 4 (infrastructure)

| Affirmation | Source | Date | Résultat |
|---|---|---|---|
| Quota GPU Kaggle d'environ 30 h par semaine | API Kaggle `GetAcceleratorQuotaStatistics` (compte de la mère) | 2026-12-05 | **Confirmé** : 108 000 s = 30 h de GPU, 20 h de TPU, remise à zéro le samedi 00:00 UTC (`quotaRefreshTime` 2026-12-12T00:00:00Z). |
| CLI Kaggle 1.8.0 ou plus récente, token au nouveau format | CLI installé (`kaggle --version`), code de `kagglesdk` | 2026-12-05 | **Confirmé** : CLI 2.2.5. Le token `KGAT_…` est envoyé en `Authorization: Bearer` à `https://api.kaggle.com/v1/<service>/<méthode>` (POST JSON, champs en camelCase). Testé en `curl` : HTTP 200 (un en-tête `User-Agent` est nécessaire). |
| Accélérateur « GPU T4 x2 » | Métadonnée `machine_shape` dans `kagglesdk` ; sonde | 2026-12-05 | **Confirmé** : `machine_shape = "NvidiaTeslaT4"` donne 2 × T4. Le P100 est retiré (le CLI 2.2.5 le signale et le remplace par T4). |
| ACE-Step classe le P100 comme trop ancien | `docs/en/GPU_COMPATIBILITY.md` d'ACE-Step 1.5 | 2026-12-05 | **Corrigé** : sous la capacité 7.0 (P100), ACE-Step passe seulement son LM sur le backend PyTorch au lieu de vLLM. Sans objet : le P100 n'est plus proposé par Kaggle. |
| Les anciennes versions d'un notebook gardent leurs sorties | `kagglesdk` : `ListKernelSessionOutput` accepte `version_label`, `DownloadKernelOutput` accepte `version_number` | 2026-12-05 | **Plausible, à mesurer** : l'API permet de demander les sorties d'une version précise. Test réel prévu pendant M1. |
| Token Cloudflare et compte prêts | API Cloudflare `user/tokens/verify`, `workers/scripts`, `storage/kv/namespaces` | 2026-12-05 | **Confirmé** : token actif, droits Workers et KV ; sous-domaine workers.dev déjà défini ; aucune Cron Trigger utilisée sur le compte (les 5 sont libres). |


### Cloudflare (vérifié le 2026-12-05)

| Affirmation | Source | Résultat |
|---|---|---|
| Workers gratuit : 100 000 requêtes par jour | https://developers.cloudflare.com/workers/platform/limits/ | **Confirmé** (remise à zéro 00:00 UTC, erreur 1027 au-delà). |
| 10 ms de CPU par requête | idem | **Confirmé**, et aussi 10 ms par exécution de Cron Trigger (durée murale d'un cron : 15 min). Le temps d'attente réseau (`fetch`) ne compte pas comme CPU. |
| 5 Cron Triggers | idem + https://developers.cloudflare.com/workers/configuration/cron-triggers/ | **Confirmé**, par compte. Intervalle minimal : chaque minute. Une modification peut mettre jusqu'à 15 min à se propager. |
| Relais de gros fichiers par le Worker | page des limites | **Confirmé** : 50 sous-requêtes par invocation, corps de requête ≤ 100 Mo, « pas de limite de taille de réponse », mémoire 128 Mo : il faut streamer, pas mettre en mémoire. |
| KV gratuit : 1 000 écritures par jour | https://developers.cloudflare.com/kv/platform/limits/ | **Confirmé** : 100 000 lectures, 1 000 écritures, 1 000 suppressions, 1 000 listes par jour ; 1 Go ; valeur ≤ 25 Mio ; clé ≤ 512 o ; 1 écriture par seconde sur une même clé ; `expirationTtl` ≥ 60 s. **Correction** : `cacheTtl` minimal = 30 s. Conséquence : le cron n'écrit dans KV que quand un état change. |
| Workers gratuit sans carte, sous-domaine workers.dev gratuit | https://developers.cloudflare.com/workers/configuration/routing/workers-dev/ | **Confirmé**. |
| R2 demande un moyen de paiement | https://developers.cloudflare.com/r2/get-started/ , https://developers.cloudflare.com/r2/pricing/ | **Confirmé** (abonnement R2 via un parcours de paiement). R2 reste exclu. |
| Durable Objects (stockage SQLite) pour les MP3 importés | https://developers.cloudflare.com/durable-objects/platform/limits/ (page du 2026-11-13) | **Confirmé** : clé + valeur ≤ 8 Mo (API clé-valeur) ; ligne ou BLOB SQL ≤ 8 Mo ; 5 Go au total sur le plan gratuit. **Contradiction dans la doc** : la FAQ annonce 1 Go par objet sur le plan gratuit, le tableau 10 Go par objet. Sans conséquence ici (un objet par fichier, 30 Mo au plus, 3 Go au total pour les imports). CPU par requête : « 30 secondes par défaut », mais la page dit aussi que les Durable Objects ont « les mêmes limites que les Workers » (10 ms en gratuit) : **mesuré le 2026-12-05** : un import réel de 30 Mo passe en 3,5 s sans erreur (voir docs/RESULTS.md). |
| Corps de requête entrant ≤ 100 Mo | https://developers.cloudflare.com/workers/platform/limits/ (page du 2026-11-25) | **Confirmé** : la limite dépend du plan du domaine (« Free : 100 MB »), pas du plan Workers. Les imports sont plafonnés à 30 Mo. |
| Modal demande une carte | https://modal.com/pricing , https://modal.com/docs/guide/gpu | **Confirmé** : « Using a GPU requires having a valid payment method on file ». Exclu. |

### Kaggle (vérifié le 2026-12-05)

Les pages Kaggle se chargent en JavaScript : vérifiées via les extraits des moteurs de recherche, les messages du personnel Kaggle et le dépôt officiel `Kaggle/kaggle-cli` (v2.2.5, commit du 2026-12-03), plus les mesures sur le compte de la mère.

| Affirmation | Source | Résultat |
|---|---|---|
| Environ 30 h de GPU par semaine | https://www.kaggle.com/docs/notebooks + API | **Confirmé** (30 h, « parfois plus selon la demande »), remise à zéro le samedi 00:00 UTC. |
| Durée maximale d'une session | https://www.kaggle.com/docs/notebooks | **Corrigé** : 12 h pour les sessions CPU et GPU (9 h pour TPU), y compris en mode batch. |
| Sessions GPU simultanées | https://www.kaggle.com/general/105509 (personnel Kaggle) | **Non documenté officiellement** : « 1 session GPU interactive et 2 sessions batch », variable dans le temps. À mesurer. |
| Sorties : 20 Go par version, anciennes versions conservées | docs notebooks ; `kaggle-cli` docs/kernels.md | **Confirmé** pour les 20 Go ; `kaggle kernels output <notebook>/<version>` permet de lire la sortie d'une ancienne version. Durée de conservation non documentée. Sorties paginées (200 fichiers par page). |
| Quota de stockage privé | https://www.kaggle.com/discussions/product-feedback/512322 | **Corrigé** : 200 Go pour les datasets privés et 200 Go pour les modèles privés. |
| GPU disponibles, vérification par téléphone | `kaggle-cli` docs/kernels.md, commit bc6f535 (2026-09-11) | **Confirmé** : T4 x2 est le GPU par défaut, P100 retiré. Vérification du téléphone requise pour GPU et Internet (forum) : le compte de la mère l'a déjà (la sonde a eu GPU et Internet). |
| Token `KGAT_` | `kaggle-cli` CHANGELOG, `kagglesdk` | **Confirmé**, version minimale **1.8.0** (2025-11-20), format `KGAT_` + 32 hexadécimaux, en-tête `Authorization: Bearer`. |
| Conditions d'utilisation | https://www.kaggle.com/terms , https://www.kaggle.com/aup | **Point de vigilance** : usage « interne, personnel, non commercial », pas « pour le compte d'un tiers » ; l'AUP interdit le « server farming », le minage et les activités « sans rapport avec le ML / la data science », et de laisser quelqu'un d'autre se connecter à sa place. Rien n'interdit explicitement les notebooks lancés par API ni la génération de médias par des modèles de ML. Voir la décision D5 et le blocage B2. |

### GitHub, Google, ACE Music (vérifié le 2026-12-05)

| Affirmation | Source | Résultat |
|---|---|---|
| Actions interdit comme backend | https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features | **Confirmé** : « don't use Actions as a content delivery network or as part of a serverless application ». |
| GitHub Pages gratuit, limites | https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits | **Confirmé** : site ≤ 1 Go, bande passante souple de 100 Go par mois, 10 builds par heure. Remarque : « Pages ne devrait pas servir aux transactions sensibles comme l'envoi de mots de passe » ; ici le mot de passe est envoyé en HTTPS au Worker, pas à Pages (voir D5). |
| Protection contre le push de secrets gratuite | https://docs.github.com/en/code-security/secret-scanning/introduction/about-push-protection | **Confirmé** gratuite sur les repos publics, mais désactivée par défaut au niveau du repo ; l'API de réglage n'est pas accessible depuis cet environnement (voir B3). |
| API Gemini gratuite exclue dans l'EEE | https://ai.google.dev/gemini-api/terms (→ aistudio.google.com/docs/terms, en vigueur le 2026-03-23) | **Confirmé** : « You may use only Paid Services when making API Clients available to users … in the European Economic Area, Switzerland, or the United Kingdom ». |
| L'API hébergée ACE Music peut entraîner ses modèles sur les contenus | https://acemusic.ai/privacy (en vigueur le 2026-11-01) | **Confirmé** : « We may use submitted content, generated results, and related feedback to evaluate, improve, and train music generation ». Reste désactivée. |

## Section 5 (modèles), vérifié le 2026-12-05

Sources : dépôts clonés (`git clone`, tags, commits), fiches et API Hugging Face, fichiers LICENSE. Les dépôts Hugging Face `ACE-Step/*` redirigent désormais vers `ACE-Music/*`.

| Affirmation | Source | Résultat |
|---|---|---|
| ACE-Step 1.5 sous licence MIT | https://github.com/ace-step/ACE-Step-1.5 (LICENSE), https://huggingface.co/ACE-Music/Ace-Step1.5 | **Confirmé** (code et poids). Dernier tag v0.1.8 (2026-05-18), dernier commit 2026-08-29 (`ca1e85f`). Pas de version 1.6 ni 2.0. Nouveauté : DiT XL 4B (2026-04-02, ≥ 12 Go avec déchargement). |
| Config 8 à 16 Go : DiT 2B + LM 1.7B | README d'ACE-Step | **Confirmé** : « 8-16GB : 2B turbo/sft, LM 0.6B pour 8-12 Go, 1.7B pour 12-16 Go ». LM disponibles : 0.6B, 1.7B, 4B (base Qwen3). Paquet principal : 10,1 Go (DiT turbo 4,79 Go, LM 1.7B 3,71 Go, encodeur texte 1,19 Go, VAE 0,34 Go). |
| `acestep/gpu_config.py` gère l'absence de bf16 | `gpu_config.py`, `core/generation/handler/init_service_orchestrator.py` | **Confirmé** : sous la capacité 8.0, float16 + attention « eager » (évite les NaN, commit 7f18549 du 2026-03-24) ; les modèles turbo forcent `guidance_scale=1.0`. |
| Mode description `sample_mode`, `sample_query`, `vocal_language` | `docs/en/API.md`, `docs/en/INFERENCE.md` | **Confirmé** (API serveur). En Python : `create_sample(query=…, vocal_language="fr")` puis `generate_music`. `fr` est dans la liste des langues. Vitesse sur T4 non publiée : mesurée en M1. |
| ACE-Step et l'environnement Kaggle | `pyproject.toml` | **Écart** : ACE-Step demande Python 3.11-3.12 et transformers < 4.58 ; Kaggle a Python 3.13 et transformers 5.20. Traité dans le notebook M1. |
| LLM d'environ 8B pour les paroles | https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512 , https://huggingface.co/Qwen/Qwen3.5-9B , https://huggingface.co/google/gemma-4-12B-it | **Corrigé** : Ministral 3 8B Instruct (Apache 2.0, français natif ; checkpoint par défaut en FP8 non exécutable sur T4 → variante BF16 ou GGUF officiel). Qwen3.5-9B (Apache 2.0, architecture récente, support T4 non prouvé). Gemma 4 est désormais sous Apache 2.0. Llama 4 : licence propriétaire, écarté. |
| FLUX 3 Image Klein : 5,6B, ~8 Go en INT8, licence Kommunity, 10 références | https://huggingface.co/black-forest-labs/flux-3-image-klein | **Partiellement infirmé** : existe (2026-10-13), 5,6B, 10 références, mais pic de VRAM 25 à 31 Go, aucune variante INT8/fp16 publiée, et le dépôt est **soumis à acceptation (compte Hugging Face requis)**. Écarté (D6). Alternative : FLUX.2 [klein] 4B, Apache 2.0, libre d'accès, ~13 Go, multi-références. |
| Z-Image Turbo sous Apache 2.0 | https://huggingface.co/Tongyi-MAI/Z-Image-Turbo | **Confirmé** : 6B, encodeur Qwen3-4B, 8 étapes, « tient dans 16 Go ». Poids bf16 ; des NaN en fp16 sont signalés. Pas d'images de référence. |
| Wan 2.2 Lightning 4 étapes, Apache 2.0, GGUF Q4/Q5 | https://huggingface.co/lightx2v/Wan2.2-Lightning , https://huggingface.co/lightx2v/Wan2.2-Distill-Loras , https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF | **Confirmé, versions corrigées** : LoRA I2V `Wan2.2-I2V-A14B-4steps-lora-rank64-Seko-V1` ; plus récent : `wan2.2_i2v_A14b_{high,low}_noise_lora_rank64_lightx2v_4step_1022`. GGUF par expert : Q4_K_M 9,65 Go, Q5_K_M 10,79 Go, Q3_K_M 7,18 Go. Les deux experts ne tiennent pas ensemble sur une T4. |
| ~13 min pour 5 s en 480p sur T4 (Isi-dev) | https://github.com/Isi-dev/Google-Colab_Notebooks (`wan2_2/wan22_Lightx2v.ipynb`) | **Confirmé** (citation : « about 13 minutes » pour 81 images en 480p, GGUF Q4_K_M), via ComfyUI sans interface + ComfyUI-GGUF, LoRA lightx2v de Wan 2.1. |
| FastWan2.2-TI2V-5B | https://huggingface.co/FastVideo/FastWan2.2-TI2V-5B-FullAttn-Diffusers | Licence Apache 2.0 confirmée ; **T4 non prouvé** (FlashAttention par défaut, ≥ 24 Go pour le modèle de base, avertissement mémoire sur Kaggle). |
| LTX-Video 2B distillé | https://github.com/Lightricks/LTX-Video | **Corrigé** : dépôt marqué « legacy » (2026-11-01). Code Apache 2.0, poids sous « LTXV Open Weights License » (gratuit sous 10 M$ de revenus, pas d'exclusion de l'UE). T4 à mesurer. |
| LongCat-Video-Avatar (MIT, ≥ 16 Go en INT8) | https://huggingface.co/meituan-longcat/LongCat-Video-Avatar-1.5 | Licence MIT confirmée ; **infaisable sur T4** : DiT de 13,6B (≈ 13,6 Go en INT8 pour les seuls poids), FlashAttention-2 par défaut (absent sur Turing). Option abandonnée (D6). |
| HunyuanVideo et MiniMax H3 excluent l'UE | LICENSE des dépôts Hugging Face `tencent/HunyuanVideo`, `MiniMaxAI/MiniMax-H3` | **Confirmé** : « DOES NOT APPLY IN THE EUROPEAN UNION… » ; MiniMax H3 (2026-07-28) exclut l'UE, le Royaume-Uni, la Corée et les États-Unis. Exclus. |
| Outils de post-production | LICENSE des dépôts | RIFE : MIT. Real-ESRGAN : BSD-3. Whisper : MIT (large-v3-turbo). WhisperX : BSD-2, **mais son modèle d'alignement français par défaut est CC-BY-NC** → passer `jonatasgrosman/wav2vec2-large-xlsr-53-french` (Apache 2.0). Demucs : code MIT, **licence des poids floue** (README). madmom : modèles CC BY-NC-SA, évité. beat_this : MIT. librosa : ISC. Qwen3-ASR-1.7B : Apache 2.0, gère le chant. |
| Pile vidéo ComfyUI : licences et accès | LICENSE de https://github.com/comfyanonymous/ComfyUI (commit e99239b) et https://github.com/city96/ComfyUI-GGUF (commit 6ea2651) ; API Hugging Face des dépôts `QuantStack/Wan2.2-I2V-A14B-GGUF`, `Comfy-Org/Wan_2.2_ComfyUI_Repackaged`, `Comfy-Org/Wan_2.1_ComfyUI_repackaged`, `Comfy-Org/flux2-klein`, `black-forest-labs/FLUX.2-klein-4B` (2026-12-05) | **Confirmé** : ComfyUI GPL-3.0 (utilisé comme outil, non redistribué), ComfyUI-GGUF Apache 2.0 ; les cinq dépôts de poids sont sous Apache 2.0 et `gated = false`. Tailles : Wan I2V A14B GGUF Q4_K_M 9,65 Go par expert, LoRA lightx2v 4 étapes 1,23 Go par expert (version ComfyUI de Comfy-Org), umt5-xxl fp8 6,74 Go, VAE Wan 2.1 0,25 Go, FLUX.2 klein 4B 7,75 Go, Qwen3-4B 8,04 Go, VAE FLUX.2 0,34 Go. |
| Nœuds ComfyUI disponibles dans v0.47.3 + ComfyUI-GGUF | serveur ComfyUI lancé en local (torch 2.11 CPU), `/object_info` (2026-12-05) | **Confirmé** : UnetLoaderGGUF, WanImageToVideo, KSamplerAdvanced, ModelSamplingSD3, LoraLoaderModelOnly, CLIPLoader (types `wan` et `flux2`), EmptyFlux2LatentImage, Flux2Scheduler, ReferenceLatent, SamplerCustomAdvanced, BasicGuider, CreateVideo, SaveVideo… (710 nœuds). Les graphes de `video.py` passent la validation. |

