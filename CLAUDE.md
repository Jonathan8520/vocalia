# CLAUDE.md : Vocalia, site de chansons et clips IA pour maman

Lis ce fichier en entier au début de CHAQUE session, avant toute action.
Relis aussi docs/RESULTS.md, docs/BLOCKERS.md, docs/DECISIONS.md et `git log --oneline -20` pour savoir où en est le projet.
Avant tout commit, vérifie que la section 8 est bien active (identité git et hooks).

---

## 0. Marque

- Nom : **Vocalia**. Adresse du site : https://jonathan8520.github.io/vocalia/
- Logo original en SVG : simple, chaleureux, lisible même en très petit, sans ressemblance avec le logo ou le nom d'une marque existante.
- Décline-le en favicon et en icônes d'application (192 px, 512 px, version « maskable », apple-touch-icon), avec un manifest PWA, pour que la mère puisse ajouter le site sur l'écran d'accueil de son téléphone comme une vraie appli.
- Charte cohérente sur tout le site : couleurs, typographie, boutons. Polices libres hébergées dans le repo (pas de chargement depuis Google Fonts, pour la vie privée).
- Convertis le logo en PNG et regarde le rendu (tu peux lire une image) pour vérifier qu'il est beau, en grand comme en tout petit, avant de le valider.

---

## 1. Objectif

Un site web en français, très simple, pour la mère de Jonathan. Elle n'est pas technicienne et utilise surtout son téléphone. Elle doit pouvoir créer gratuitement, autant qu'elle veut, des chansons et des clips vidéo IA, sans jamais voir Kaggle ni rien de technique.

Parcours utilisateur :

1. **Connexion** avec un mot de passe unique.
2. **Nouvelle chanson** : tous les champs sont optionnels.
   - Description libre : pour qui, quelle occasion, ambiance, prénoms, souvenirs.
   - Style en boutons : variété française, pop, ballade, rock, rap, électro, jazz, gospel, chanson pour enfant, etc.
   - Voix : femme, homme, duo.
   - Durée : courte (environ 1 min) ou standard (environ 3 min).
   - Langue : français par défaut ; aussi hébreu, anglais, espagnol, italien, allemand, portugais.
   - Quelques mots d'une autre langue (hébreu, anglais, espagnol, italien, arabe, yiddish) glissés dans la chanson, seulement si elle le demande (bouton ou description, par exemple « une chanson sur Hanouka avec quelques mots d'hébreu »). Aucune expression imposée. La prononciation doit être juste : le ח guttural (« 'Hanouka », pas « Anouka »), et les pièges semblables.
   - Une ou quelques phrases qu'elle aimerait entendre dans la chanson (Vocalia écrit le reste autour, en les gardant mot pour mot).
   - Case « J'écris mes propres paroles » avec une zone de texte (option secondaire : rares sont ceux qui écrivent tout).
3. **Paroles proposées** : elle peut les garder, les modifier ou en demander d'autres, puis valider.
4. **Génération de la chanson** : elle l'écoute sur le site et peut la télécharger. Les paroles suivent la chanson (le vers chanté est mis en évidence) et toucher un vers fait aller à ce moment de la chanson.
5. **Créer le clip** à partir d'une chanson :
   - Description du clip optionnelle. Si vide, le storyboard se base sur la description et les paroles de la chanson.
   - Style visuel en boutons : réaliste, dessin animé, aquarelle, 3D, rétro, etc.
   - Format : horizontal 16:9 ou vertical 9:16 (pour WhatsApp et les stories).
   - Le clip arrive quelques heures plus tard. Elle le regarde et le télécharge sur le site.
6. **Importer sa propre musique** (MP3, M4A, WAV, OGG ; 30 Mo et 8 minutes au plus) pour en faire un clip, avec les mêmes options que l'étape 5. Les paroles sont reconnues par Whisper pendant le clip.
7. **Mes créations** : liste de toutes ses chansons et clips, statut des générations en cours avec une estimation de temps honnête.

---

## 2. Contraintes non négociables

1. **100 % gratuit, aucune carte bancaire sur aucun service.** Si un service demande un moyen de paiement, même pour activer un palier gratuit, il est exclu. Déjà exclus après recherche : Modal (carte obligatoire), Cloudflare R2 (moyen de paiement demandé avant le premier bucket), toutes les API vidéo payantes, le palier gratuit de l'API Gemini (ses conditions interdisent les services non payants pour une application utilisée par des personnes dans l'Espace économique européen).
2. **Le calcul GPU tourne uniquement sur le compte Kaggle de la mère**, via son token. Correction du 2026-12-05 : la variable d'environnement `KAGGLE_API_TOKEN` de l'environnement Claude Code pointe sur le compte de **Jonathan** (vérifié via l'API) ; ne jamais l'utiliser. Le token de la mère est passé dans `VOCALIA_KAGGLE_TOKEN` (outil `tools/kaggle_job.py`, qui refuse le compte de Jonathan) et dans le secret `KAGGLE_API_TOKEN` du Worker. Jamais le compte Kaggle de Jonathan. Ne jamais créer de compte, sur aucun service. Ne jamais utiliser de numéro de téléphone virtuel.
3. **De vraies animations vidéo** (image vers vidéo avec un modèle vidéo). Pas de clip fait de simples zooms sur des images fixes, sauf pour une transition ponctuelle.
4. **Confidentialité** : les descriptions, paroles et médias de la mère ne sortent pas de son compte Kaggle et du Worker Cloudflare. Pas d'API tierce susceptible d'entraîner ses modèles sur ces contenus (par exemple l'API hébergée acemusic.ai, voir sa politique de confidentialité). Le repo est public : rien de personnel n'y entre.
5. **Licences** : uniquement des modèles utilisables légalement en France pour un usage personnel. Exclure toute licence qui exclut l'Union européenne (par exemple HunyuanVideo, MiniMax H3). Préférer MIT et Apache 2.0.
6. **GitHub Actions** : seulement pour l'intégration continue, les tests et le déploiement. Jamais comme backend du site : les conditions GitHub interdisent d'utiliser Actions comme partie d'une application serverless.
7. **Commits** : voir la section 8. Règle absolue.

---

## 3. Méthode de travail

- **Tout vérifier soi-même.** Chaque information de ce fichier marquée « À VÉRIFIER » vient d'une recherche préalable : c'est une hypothèse, pas une vérité. Avant de t'appuyer dessus, vérifie-la dans la source officielle (documentation, page de prix ou de conditions, repo cloné). Pour un repo GitHub : `git clone`, puis `git for-each-ref --sort=-creatordate refs/tags`, les commits récents et le CHANGELOG. Consigne chaque vérification dans `docs/VERIFICATIONS.md` : affirmation, URL de la source, date, résultat (confirmé, infirmé ou corrigé).
- **Mesurer plutôt que supposer.** Toute estimation (temps, VRAM, qualité) doit être mesurée sur Kaggle et notée dans `docs/RESULTS.md`.
- **Autonomie.** Jonathan n'est pas là pour répondre. Si tu es bloqué, écris dans `docs/BLOCKERS.md` ce qui bloque, ce que tu as tenté et ce dont Jonathan a besoin, puis passe au jalon suivant possible. Ne contourne jamais une règle de la section 2 pour te débloquer.
- **Décisions** : chaque choix important va dans `docs/DECISIONS.md` (option retenue, alternatives, raison).
- **Commits fréquents** : un commit après chaque étape logique, push régulier.
- **Budget GPU.** Le quota Kaggle de la mère est de 30 h de GPU par semaine (vérifié via l'API le 2026-12-05, remis à zéro le samedi à 00:00 UTC). Jonathan a levé le plafond de 12 h le 2026-12-05 : ce compte ne sert qu'à Vocalia, le développement peut utiliser tout le quota de la semaine, sans gaspiller. Journalise chaque exécution (date, durée, GPU, but) dans `docs/RESULTS.md`. Lance toujours les notebooks en mode batch (nouvelle version qui s'arrête à la fin), jamais une session interactive laissée ouverte. Utilise l'accélérateur « GPU T4 x2 » (`machine_shape = "NvidiaTeslaT4"`). Vérifié le 2026-12-05 : le P100 est retiré par Kaggle ; ACE-Step ne le classait pas « trop ancien », il basculait seulement son LM sur PyTorch.
- **Tu ne peux ni écouter ni regarder.** Mets en place des contrôles automatiques :
  - Audio : durée, silences, niveau sonore, et transcription Whisper de la chanson comparée aux paroles prévues pour vérifier que le français chanté est intelligible.
  - Vidéo : nombre d'images, images noires ou figées, synchronisation avec l'audio.
  - Une planche de vignettes PNG par clip (gardée sur Kaggle, pas dans le repo) pour que Jonathan juge la qualité.

---

## 4. Architecture cible (à confirmer par les tests)

- **Front** : site statique sur GitHub Pages. HTML, CSS et JS simples ou framework léger. En français, conçu d'abord pour mobile, gros boutons, vocabulaire non technique, messages d'attente clairs (par exemple « Ta chanson arrive dans environ 10 minutes »).
- **Back** : un Cloudflare Worker gratuit avec Workers KV gratuit. Il gère :
  - l'authentification ;
  - la file des générations (un seul job GPU à la fois) ;
  - les appels à l'API Kaggle : publier une version de notebook avec les paramètres du job, suivre son statut, récupérer les fichiers de sortie ;
  - le relais des fichiers vers le site (le token Kaggle reste un secret du Worker et n'apparaît jamais côté navigateur) ;
  - le suivi des jobs via Cron Triggers.
  Limites du plan gratuit, À VÉRIFIER : 100 000 requêtes par jour, 10 ms de CPU par requête, 5 Cron Triggers par compte, KV à 1 000 écritures par jour.
- **GPU** : notebooks Kaggle privés sur le compte de la mère, lancés via l'API (token au nouveau format, CLI Kaggle 1.8.0 ou plus récente, À VÉRIFIER). Vérifie les limites de sessions GPU simultanées.
- **Stockage** : les fichiers de sortie de chaque version de notebook (environ 20 Go sauvegardés par exécution, À VÉRIFIER), et l'index des créations dans KV. Vérifie que les anciennes versions gardent leurs fichiers quand on en lance de nouvelles. Sinon, trouve une alternative gratuite sans carte (par exemple un dataset Kaggle privé) et documente-la.
- **Poids des modèles** : téléchargés une seule fois, puis sauvegardés en Dataset ou Model Kaggle privé sur le compte de la mère, pour ne pas les retélécharger à chaque exécution. Vérifie les quotas de stockage privé.
- **Authentification** : mot de passe dans le secret `SITE_PASSWORD`, comparé côté Worker (stocké haché), session par cookie signé ou jeton, limitation des tentatives. Personne d'autre ne doit pouvoir consommer son quota.

---

## 5. Pipeline et modèles candidats (tout est À VÉRIFIER)

### Chanson
- **ACE-Step 1.5** (licence MIT, https://github.com/ace-step/ACE-Step-1.5), exécuté dans Kaggle.
- Sa doc d'API décrit un mode description (`sample_mode`, `sample_query`) où son modèle de langage génère la description musicale, les paroles et les métadonnées, et un paramètre `vocal_language` (mettre `fr`).
- Le README prévoit une configuration pour les GPU de 8 à 16 Go (modèle 2B et LM 1.7B). `acestep/gpu_config.py` gère l'absence de bf16 (cas de la T4).
- Le LM intégré est petit. Si les paroles en français sont plates, fais-les écrire par un LLM open source plus gros (environ 8 milliards de paramètres, quantifié) dans le même job, puis passe-les à ACE-Step. Candidat retenu après vérification : Ministral 3 8B Instruct (Apache 2.0, français natif), à comparer en M2.
- L'API hébergée api.acemusic.ai reste un secours désactivé par défaut (voir section 2, point 4).

### Paroles calées sur l'audio (karaoké, optionnel)
- On connaît toujours le texte des paroles. Isole la voix (Demucs), puis fais un alignement forcé du texte connu (WhisperX ou équivalent).
- Si l'alignement est mauvais sur du chant, désactive les sous-titres karaoké plutôt que d'afficher un décalage.

### Storyboard
- Le même LLM découpe la chanson en plans d'environ 5 secondes (environ 36 pour 3 minutes), calés sur la structure (couplets, refrains) et les temps forts du rythme (librosa, madmom ou équivalent).
- Il écrit des prompts visuels cohérents : mêmes personnages, mêmes lieux, même style d'un plan à l'autre.
- Réutilise les plans du refrain quand il revient, pour réduire le nombre de plans uniques.

### Images clés
- Candidats : **FLUX.2 [klein] 4B** (Apache 2.0, libre d'accès, multi-références) et **Z-Image Turbo** (Apache 2.0). Vérifié le 2026-12-05 : FLUX 3 Image Klein est écarté (dépôt soumis à acceptation, donc compte Hugging Face requis, et 25 Go de VRAM ou plus ; voir docs/DECISIONS.md D6).
- Cohérence des personnages via images de référence (Klein accepterait jusqu'à 10 références, À VÉRIFIER).
- La T4 est une carte Turing : pas de bf16 natif, pas de FP8. Vérifie ce qui tourne en fp16 ou INT8.

### Animation (vraie vidéo)
- **Principal** : Wan 2.2 I2V A14B avec le LoRA Lightning / LightX2V en 4 étapes (Apache 2.0, https://huggingface.co/lightx2v/Wan2.2-Lightning), quantifié en GGUF Q4 ou Q5 pour tenir dans les 16 Go d'une T4.
- Point de référence : un notebook Colab annonce environ 13 minutes pour 5 secondes en 480p sur T4 (https://github.com/Isi-dev/Google-Colab_Notebooks).
- Faire tourner 2 plans en parallèle, un par GPU de la configuration T4 x2.
- **Alternatives à comparer** si c'est trop lent ou si la qualité déçoit : FastWan2.2-TI2V-5B (Apache 2.0, distillé en 3 étapes) et LTX-Video 2B distillé (https://github.com/Lightricks/LTX-Video).
- **Plans d'un personnage qui chante** (optionnel) : LongCat-Video-Avatar (MIT) est abandonné, vérifié le 2026-12-05 : 13,6 milliards de paramètres et FlashAttention-2, infaisable sur T4.

### Post-production
- Interpolation d'images (RIFE) pour la fluidité.
- Agrandissement de 480p à 720p, si ça tient dans le budget de temps.
- Montage ffmpeg avec coupes sur le rythme, mixage de la chanson, sous-titres karaoké optionnels, sortie en 16:9 ou 9:16.

### Objectifs de temps (à mesurer)
- Chanson : moins de 15 minutes de bout en bout, démarrage de Kaggle compris.
- Clip de 3 minutes : moins de 4 heures environ sur T4 x2.
- Le site affiche à la mère une estimation réaliste basée sur les mesures.

### Référence d'architecture
- AutoMV, pipeline open source qui génère un clip complet à partir d'une chanson : https://github.com/multimodal-art-projection/AutoMV. Il dépend d'API payantes : inspire-toi de son découpage, mais remplace ces API par des modèles ouverts.

---

## 6. Jalons (dans l'ordre, avec critères de réussite)

- **M0 Socle** : structure du repo, compléter le README et le `.gitignore` existants, vérifier que la section 8 fonctionne (identité git, hooks, premier commit contrôlé), dossier `docs/`. Vérifie que `KAGGLE_API_TOKEN` fonctionne (lister les notebooks, sans GPU). Remplis `docs/VERIFICATIONS.md` pour les sections 2 et 4.
- **M1 Chanson** : un notebook Kaggle qui, à partir d'une description en français, produit des paroles et une chanson MP3 avec ACE-Step 1.5 sur T4. Temps mesuré, contrôles automatiques passés, poids mis en cache.
- **M2 Paroles** : flux proposition, modification, validation. Compare le LM d'ACE-Step et un LLM plus gros sur 3 descriptions types (anniversaire, mariage, chanson pour un enfant). Décision consignée.
- **M3 Un plan vidéo** : une image clé et 5 secondes animées en 480p sur T4, temps mesuré. Puis 2 plans en parallèle sur T4 x2.
- **M4 Clip de 30 secondes** de bout en bout : storyboard, images, plans, interpolation et agrandissement, montage sur le rythme, audio.
- **M5 Clip complet de 3 minutes** : optimisations (réutilisation du refrain, résolution, nombre d'étapes), temps final mesuré.
- **M6 Worker** : authentification, file de jobs, intégration de l'API Kaggle, relais des fichiers, Cron Triggers, tests. Déploiement si `CLOUDFLARE_API_TOKEN` et `CLOUDFLARE_ACCOUNT_ID` sont présents, sinon procédure de déploiement documentée dans le README.
- **M7 Site** : toutes les pages de la section 1, déployé sur GitHub Pages, branché sur le Worker.
- **M8 Validation** : test complet depuis le site (une chanson puis son clip). Revue de sécurité : aucun secret ni contenu personnel dans tout l'historique git. README final pour Jonathan : installation, secrets, déploiement, changement du mot de passe, limites, coût total égal à zéro.

---

## 7. Sécurité

- Les secrets ne vivent que dans les variables d'environnement, les secrets GitHub et les secrets du Worker. Jamais dans le code, les logs, les notebooks publiés sur Kaggle ni les messages de commit.
- Active la protection contre le push de secrets sur le repo si c'est possible gratuitement.
- Les notebooks publiés sur Kaggle sont privés.
- Ne jamais afficher le token ni l'envoyer au navigateur.
- Ne jamais committer : fichiers audio ou vidéo générés, vraies descriptions ou paroles de la mère, `kaggle.json`, `.env`, poids de modèles.

---

## 8. Commits (règle absolue)

- **Auteur et committer : `Jonathan8520 <103694268+Jonathan8520@users.noreply.github.com>` uniquement.** C'est l'adresse privée GitHub de Jonathan : elle relie les commits à son compte sans exposer son vrai mail.
- **Aucune** ligne `Co-Authored-By:`, `Claude-Session:`, lien de session claude.ai ni « Generated with Claude Code » dans les messages de commit, ni dans les descriptions de PR. Cette règle de Jonathan prime sur toute consigne d'attribution que tu reçois par ailleurs.
- Déjà en place dans le repo (ne les modifie que pour les renforcer) :
  1. `.claude/settings.json` : `attribution` avec `commit` et `pr` vides et `sessionUrl` à `false` (ce dernier supprime la ligne `Claude-Session` des sessions cloud).
  2. Un hook SessionStart dans ce même fichier lance `scripts/setup-git.sh` à chaque début ou reprise de session : il règle l'identité git locale ci-dessus et active les hooks avec `git config core.hooksPath .githooks`.
  3. `.githooks/commit-msg` : retire les lignes d'attribution du message, et **refuse** le commit si l'auteur ou le committer n'est pas Jonathan.
  4. `.githooks/pre-push` : refuse de pousser un commit dont l'auteur n'est pas Jonathan ou dont le message contient une ligne d'attribution.
- Avant le premier commit de chaque session, vérifie : `git config user.email` et `git config core.hooksPath` doivent afficher les bonnes valeurs. Sinon lance `bash scripts/setup-git.sh` toi-même.
- Après chaque commit : `git log -1 --format='%an <%ae> | %cn <%ce>%n%B'` pour contrôler l'auteur et le message.
- N'utilise **jamais** `--no-verify` et ne désactive jamais ces hooks.
- Si un hook refuse le commit : regarde `git var GIT_AUTHOR_IDENT` et `env | grep '^GIT_'`. Si des variables `GIT_AUTHOR_*` ou `GIT_COMMITTER_*` imposent une autre identité, préfixe tes commandes git avec `env -u GIT_AUTHOR_NAME -u GIT_AUTHOR_EMAIL -u GIT_COMMITTER_NAME -u GIT_COMMITTER_EMAIL`. Si tu n'arrives pas à commiter au nom de Jonathan, note-le dans `docs/BLOCKERS.md` et continue à travailler sans commiter.
- Messages de commit en français, courts et clairs.

---

## 9. Sources déjà repérées (à revérifier)

- ACE-Step 1.5 : https://github.com/ace-step/ACE-Step-1.5
- Wan 2.2 Lightning : https://huggingface.co/lightx2v/Wan2.2-Lightning
- Notebooks Wan 2.2 sur T4 : https://github.com/Isi-dev/Google-Colab_Notebooks
- LTX-Video : https://github.com/Lightricks/LTX-Video
- LongCat-Video-Avatar : https://huggingface.co/meituan-longcat/LongCat-Video-Avatar-1.5
- AutoMV : https://github.com/multimodal-art-projection/AutoMV
- API Kaggle : https://www.kaggle.com/docs/api
- Conditions Kaggle : https://www.kaggle.com/terms et https://www.kaggle.com/aup
- Limites Cloudflare Workers : https://developers.cloudflare.com/workers/platform/limits/
- Conditions GitHub (Actions) : https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features
- Conditions de l'API Gemini (pourquoi elle est exclue) : https://ai.google.dev/gemini-api/terms
- Politique de confidentialité ACE Music (pourquoi l'API hébergée est un simple secours) : https://acemusic.ai/privacy
- Réglage d'attribution de Claude Code : https://code.claude.com/docs/en/settings-reference (section « Git and attribution »)
