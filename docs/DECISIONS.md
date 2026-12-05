# Décisions

Chaque choix important : option retenue, alternatives, raison. Le plus récent en bas.

## D1. Compte Kaggle utilisé (2026-12-05)

- **Constat** : la variable `KAGGLE_API_TOKEN` de l'environnement Claude Code authentifie le compte **de Jonathan** (ses notebooks personnels apparaissent dans `kaggle kernels list --mine`). Le token fourni par Jonathan dans le message de lancement authentifie un autre compte, vide, avec 30 h de GPU par semaine : c'est celui de la mère.
- **Retenu** : le token de la mère est passé à l'outil local par `VOCALIA_KAGGLE_TOKEN` et deviendra le secret `KAGGLE_API_TOKEN` du Worker. `tools/kaggle_job.py` refuse de tourner sans `VOCALIA_KAGGLE_TOKEN` et refuse le compte de Jonathan.
- **Alternative écartée** : utiliser la variable d'environnement telle quelle (contraire à la section 2, point 2).
- Le nom d'utilisateur Kaggle de la mère n'est écrit nulle part dans le repo : il est lu via l'API.

## D2. Pas de plafond de 12 h de GPU (2026-12-05)

- Jonathan a précisé en cours de session que le compte Kaggle de la mère ne sert qu'à Vocalia : le développement peut utiliser tout le quota hebdomadaire (30 h, remis à zéro le samedi 00:00 UTC). On reste économe : runs en mode batch, journalisés dans `docs/RESULTS.md`. CLAUDE.md mis à jour.

## D3. Accélérateur Kaggle (2026-12-05)

- **Retenu** : `machine_shape = "NvidiaTeslaT4"` dans les métadonnées du notebook. Mesuré : la session reçoit 2 × Tesla T4 (15 Go chacune), c'est le « GPU T4 x2 » de l'interface.
- Le P100 est retiré par Kaggle (le CLI 2.2.5 l'indique : les sessions P100 tombent sur T4). La question « P100 trop ancien pour ACE-Step » est donc sans objet. (D'ailleurs ACE-Step ne l'exclut pas : il bascule seulement son LM sur le backend PyTorch sous la capacité 7.0.)

## D4. Identité visuelle (2026-12-05)

- **Logo** : un « V » dont la branche droite devient la hampe d'une croche, la tête de note au creux du V. Prune `#2B1838` sur dégradé abricot `#FFB547` → corail `#FF6A55`. Lisible à 16 px (vérifié sur rendu PNG). Écartés : micro (trop générique), V + bouton lecture (banal), V en barres d'égaliseur (illisible en petit), bouche qui chante (ambigu).
- **Polices** (SIL OFL, hébergées dans `site/fonts/`, sous-ensemble latin en woff2) : Fraunces (titres, axe SOFT à 100 pour un dessin plus rond et chaleureux) et Atkinson Hyperlegible Next (texte courant, conçue pour la lisibilité, utile pour une utilisatrice non technicienne sur téléphone). Pas de Google Fonts au chargement.
- Les fichiers source sont dans `brand/` ; `python3 brand/build_icons.py` régénère favicon, icônes 192/512, maskable et apple-touch-icon.

## D5. Conditions Kaggle et GitHub Pages : précautions (2026-12-05)

- **Kaggle** : les conditions réservent le service à un usage personnel et non commercial et interdisent le « server farming ». Vocalia reste dans l'esprit : une seule utilisatrice, propriétaire du compte, qui crée ses propres chansons avec des modèles de ML, sans revente. Précautions retenues : jobs en mode batch uniquement, une file d'attente côté Worker (pas de rafales), aucun accès public (mot de passe + limitation des tentatives), interrogation de l'API Kaggle au plus une fois par minute et seulement quand un job tourne.
- **GitHub Pages** : la page de connexion est servie par Pages, mais le mot de passe part en HTTPS directement vers le Worker ; rien n'est envoyé à Pages. Conforme à l'esprit de la recommandation.

## D6. Choix de modèles après vérification (2026-12-05)

- **Chanson** : ACE-Step 1.5, DiT 2B turbo + LM 1.7B, `vocal_language="fr"`, une T4 en float16. Le DiT XL ne sera essayé que si la qualité déçoit.
- **Paroles et storyboard** : Ministral 3 8B Instruct (Apache 2.0, français natif), en float16 réparti sur les deux T4 (transformers, `device_map="auto"`) ; à comparer en M2 au LM d'ACE-Step. Écartés : Llama (licence), Qwen3.5 (support T4 incertain), vLLM (réinstallerait torch, gain faible pour quelques centaines de tokens).
- **Images clés** : FLUX.2 [klein] 4B (Apache 2.0, multi-références pour garder les mêmes personnages), alternative Z-Image Turbo. **FLUX 3 Image Klein écarté** : dépôt soumis à acceptation (il faudrait un compte Hugging Face, or on ne crée aucun compte) et 25 Go de VRAM ou plus.
- **Animation** : Wan 2.2 I2V A14B en GGUF Q4_K_M + LoRA lightx2v 4 étapes, en reproduisant d'abord la voie éprouvée sur T4 (ComfyUI sans interface + ComfyUI-GGUF). **LongCat-Video-Avatar abandonné** (13,6B paramètres, FlashAttention-2 requis).
- **Contrôle de l'audio** : Whisper large-v3-turbo (MIT) pour la transcription ; pas de Demucs par défaut (licence des poids floue) : alignement sur le mixage, ou extraction de la voix par ACE-Step lui-même si besoin. Rythme : beat_this (MIT) ou librosa ; pas madmom (modèles NC).

## D7. État et file d'attente dans un Durable Object plutôt que dans Workers KV (2026-12-05)

- **Constat** : KV gratuit est limité à 1 000 écritures par jour et n'est cohérent qu'à terme (jusqu'à 60 s). Une file d'attente modifiée à la fois par le site et par le suivi des jobs risque des pertes de mises à jour.
- **Vérifié** (https://developers.cloudflare.com/durable-objects/platform/pricing/, 2026-12-05) : les Durable Objects à stockage SQLite sont inclus dans le plan Workers Free (100 000 requêtes par jour, 13 000 Go-s par jour, 5 millions de lignes lues, 100 000 lignes écrites, 5 Go), sans carte ; au-delà, les opérations échouent sans facturation.
- **Retenu** : un Durable Object unique `Hub` garde les créations, les jobs, les estimations et la limitation des tentatives de connexion, avec une cohérence forte. Il se réveille lui-même chaque minute (alarme) tant qu'un job tourne. Un Cron Trigger toutes les 5 minutes sert de filet de sécurité. KV n'est plus nécessaire.
- **Alternative écartée** : KV + Cron Trigger chaque minute (écritures limitées, conflits possibles).

## D8. Adresse publique de l'API : Cloudflare Pages en proxy (2026-12-05)

- **Constat** : le sous-domaine workers.dev du compte Cloudflare est dérivé de l'adresse e-mail de Jonathan. Le mettre dans le site (repo public) exposerait une donnée personnelle.
- **Retenu** : le Worker n'a pas d'adresse publique (`workers_dev = false`). Un projet Cloudflare Pages gratuit (`worker/pages/`), sur un sous-domaine pages.dev neutre, relaie `/api/*` vers le Worker par liaison de service.
- **Alternatives écartées** : servir tout le site depuis le Worker (adresse imposée par CLAUDE.md : GitHub Pages) ; injecter l'adresse au déploiement par GitHub Actions (l'adresse resterait visible dans le site publié).

## D9. Un notebook Kaggle par chanson et par clip (2026-12-05)

- Chaque chanson a son notebook `vocalia-c-<id>` : les versions successives contiennent les propositions de paroles puis la musique. Chaque clip a son notebook `vocalia-v-<id>`, qui reçoit en entrée la sortie du notebook de sa chanson (`kernel_sources`).
- L'API permet de lire la sortie d'une version précise (`ListKernelSessionOutput` avec `versionLabel = "v<N>"`), donc la musique reste accessible même si d'autres versions suivent.
- Les poids sont lus depuis la sortie d'un notebook de cache sans GPU (`vocalia-poids-chanson` : ACE-Step 10,1 Go + Whisper 1,6 Go ; 40 s de téléchargement, ~6 min de sauvegarde), monté en entrée des notebooks de génération.
- Le mot de passe est comparé sans tenir compte des majuscules ni des espaces autour (claviers de téléphone qui ajoutent une majuscule) ; la sécurité repose sur la limitation des tentatives (8 échecs par IP en 15 min, 40 au total par heure).

## D10. Phrases imposées et import de MP3 pour les clips (2026-12-05, demande de Jonathan)

- **Phrases imposées** : à l'étape « Paroles », le choix par défaut devient « quelques phrases à entendre dans la chanson » (6 lignes de 120 caractères au plus) ; « J'ai déjà écrit toutes mes paroles » reste accessible par un lien. Le Worker nettoie les phrases (`clampPhrases`) et les transmet au job de paroles. Ministral reçoit la consigne de les placer mot pour mot, de préférence dans le refrain ; le contrôle automatique (`lyricsmetrics.phrases_found`, comparaison sans accents ni ponctuation) refuse une proposition où il en manque une et la fait réécrire (3 essais). Avec le LM d'ACE-Step, les phrases sont ajoutées à la requête.
- **Import de MP3** : la mère peut importer sa propre musique pour en faire un clip. Formats MP3, M4A, AAC, WAV, OGG, FLAC, OPUS, WEBM ; 30 Mo et 8 minutes au plus ; 3 Go au total pour les imports.
  - **Stockage** : un Durable Object `Files` par fichier importé, découpé en morceaux de 2 Mio (stockage SQLite du plan gratuit, sans carte). Lecture en flux avec prise en charge des requêtes `Range` (lecture et avance rapide dans le lecteur du téléphone).
  - **Transmission au GPU** : le job de clip reçoit un lien signé (HMAC avec `SESSION_SECRET`, valable 72 h) vers `/api/media/<id>/audio` ; le notebook Kaggle télécharge la musique par ce lien. Le fichier ne passe que par le Worker et le compte Kaggle de la mère (section 2, point 4).
  - **Suppression** : quand la chanson importée part de la corbeille, son Durable Object est vidé (`deleteAll`).
  - **Paroles** : si la chanson importée n'a pas de paroles, le job de clip les transcrit avec Whisper (`lyrics_transcribed`) ; le Worker les garde sur la chanson, marquées « reconnues ».
  - **Alternatives écartées** : Workers KV (25 Mio par valeur mais 1 000 écritures par jour : un seul MP3 en consommerait une part importante, et sa cohérence n'est garantie qu'à terme) ; R2 (moyen de paiement exigé, section 2) ; envoi direct du navigateur vers Kaggle (exposerait le token) ; dataset Kaggle créé à chaque import (création asynchrone, lente, et quota de datasets à surveiller).
- **Estimation du clip** : elle est maintenant proportionnelle à la durée de la chanson (`clip:base` + `clip:minute` × minutes), puisqu'un MP3 importé peut durer de 30 secondes à 8 minutes. Le coefficient par minute s'ajuste sur les durées mesurées (moyenne glissante).

## D11. Pile vidéo : ComfyUI sans interface, un serveur par T4, poids répartis en trois caches (2026-12-05)

- **Retenu** : ComfyUI v0.47.3 (commit `e99239b`) + ComfyUI-GGUF (commit `6ea2651`), téléchargés au début du job à un commit fixé, dépendances installées sans toucher à torch (fichier de contraintes). Un serveur ComfyUI par GPU (`--cuda-device 0` et `1`), piloté par son API HTTP (`/prompt`, `/history`, `/free`) depuis `kaggle/pipeline/comfy.py`. Graphes au format API dans `kaggle/pipeline/video.py` : FLUX.2 [klein] 4B pour les images clés (4 étapes, références par `ReferenceLatent`), Wan 2.2 I2V A14B GGUF Q4_K_M + LoRA lightx2v 4 étapes (coupure 2/2, shift 5, euler/simple, cfg 1, 81 images à 16 i/s) pour l'animation.
- **Licences** : ComfyUI est sous GPL-3.0 ; il est utilisé comme outil dans le notebook, ni modifié ni redistribué, et le code de Vocalia ne fait que lui envoyer des requêtes HTTP. ComfyUI-GGUF, les poids Wan 2.2 (QuantStack, Comfy-Org), le LoRA lightx2v repackagé par Comfy-Org et FLUX.2 klein 4B sont sous Apache 2.0, sans acceptation préalable.
- **Caches** (sortie d'un notebook ≤ 20 Go) : `vocalia-poids-video-haut` (expert « bruit fort » + son LoRA + umt5, 17,6 Go), `vocalia-poids-video-bas` (expert « bruit faible » + son LoRA + VAE, 11,1 Go), `vocalia-poids-images` (FLUX.2 klein + Qwen3-4B + VAE, 16,1 Go). Le Worker les monte via `WEIGHTS_CLIP` (liste séparée par des virgules).
- **Validation avant GPU** : la pile ComfyUI + ComfyUI-GGUF a été installée dans le conteneur de développement avec torch 2.11 CPU (même version que Kaggle) : les 25 nœuds utilisés existent et les trois graphes passent la validation de ComfyUI (l'exécution n'échoue qu'au chargement de poids factices). La mesure réelle sur T4 est le banc `video_bench` (M3).
- **Alternatives écartées** : la version de ComfyUI du notebook d'Isi-dev (juillet 2025, sans FLUX.2) ; les poids Wan fp8 « scaled » de 14,3 Go par expert (plus lourds que le GGUF Q4_K_M de 9,65 Go sur une carte de 15 Go, sans FP8 natif sur Turing) : plan B si le greffon GGUF ne fonctionne pas sur T4.
