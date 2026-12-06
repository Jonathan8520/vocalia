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

## D12. Hébreu et mélange de langues (2026-12-05, demande de Jonathan)

- **Deux options distinctes** : « Elle chante en… » (langue principale : français par défaut, hébreu, anglais, espagnol, italien, allemand, portugais) et « Glisser quelques mots d'une autre langue » (aucune par défaut ; hébreu, anglais, espagnol, italien, arabe, yiddish). Le mélange ne s'applique **que s'il est demandé** : par le bouton, ou par la description (« une chanson sur Hanouka avec quelques mots d'hébreu »). Aucune expression n'est imposée : « Gam zou lé-tova » n'est qu'une idée parmi d'autres, proposée seulement si l'occasion s'y prête.
- **Un seul code de langue pour ACE-Step** : ACE-Step 1.5 ne sait pas changer de langue au milieu d'une chanson (un seul en-tête `# Languages` par chanson ; la détection ligne par ligne d'ACE-Step v1 a disparu). Une chanson mélangée garde donc `vocal_language` = langue principale, et les expressions étrangères sont écrites **en lettres latines, comme elles se prononcent dans la langue principale** (« Gam zou lé-tova », « Mazel tov »). C'est le format des exemples officiels (anglais glissé dans des chansons chinoises ou japonaises, paroles japonaises en rōmaji), et l'entraînement d'ACE-Step a romanisé 50 % des paroles en écriture non latine (rapport technique, §2.3).
- **Chanson entièrement en hébreu** : `vocal_language = "he"`, alphabet hébreu **sans voyelles (nikoud)**. Avec nikoud, le tokenizer de Qwen3-Embedding coupe chaque voyelle en octets (20 jetons au lieu de 5 pour « גם זו לטובה ») : les voyelles sont retirées avant ACE-Step. Le parolier écrit aussi une traduction française (`meta.translation`), pour qu'elle comprenne ce qui est chanté.
- **Moteur de paroles** : Ministral 3 8B reste le moteur par défaut, y compris pour les mélanges (il recopie des expressions d'un glossaire fermé). Ministral n'annonce pas l'hébreu sur sa fiche : pour une chanson entièrement en hébreu, Qwen3-8B (Apache 2.0, hébreu dans ses langues officielles, accès libre, 16,4 Go) est prêt (`engine: "qwen3"`, cache `vocalia-poids-qwen3`) et sera comparé à Ministral dans un banc d'essai en hébreu. Décision après mesure ; Jonathan devra juger lui-même un échantillon, car aucun contrôle automatique ne mesure la justesse de la langue.
- **Contrôles adaptés** : normalisation qui retire le nikoud au lieu de couper les mots ; mots, syllabes (estimées par les consonnes) et rimes en hébreu ; phrases imposées retrouvées quelle que soit l'écriture (squelette de consonnes : « גם זו לטובה » = « Gam zu letova » = « Gam zou lé-tova ») ; Whisper transcrit dans la langue de la chanson (bug corrigé : il était forcé en français pour toutes les langues). Dans une chanson mélangée, seuls les mots des expressions sont retirés des paroles attendues. Le seuil d'intelligibilité de l'hébreu n'est pas calibré : un rappel bas donne un avertissement, pas un refus.
- **Affichage** : `dir="auto"` et `unicode-bidi: plaintext` sur les champs ; sur la page de la chanson, le sens de chaque vers suit son écriture majoritaire (un vers hébreu va de droite à gauche même entre deux vers français, « חנוכה, la fête des lumières » reste un vers français) ; polices de repli système pour l'hébreu, rien de chargé depuis l'extérieur. Noms de fichiers téléchargés : titre réel en `filename*=UTF-8''…`, repli ASCII (« Vocalia-chanson.mp3 »).
- **Alternatives écartées** : deux chansons générées puis raccordées (coupure audible, double coût GPU) ; alphabet hébreu au milieu de paroles françaises (un seul en-tête de langue, mélange d'écritures non mesuré) ; yiddish comme langue principale (`yi` n'est pas dans les langues d'ACE-Step) ; DictaLM 3.0 24B (meilleur en hébreu mais 47 Go en bf16, ou llama.cpp en Q4) ; Aya Expanse (non commercial, accès soumis à acceptation).

## D13. Prononciation de l'hébreu, paroles synchronisées, mélange déduit, machines occupées (2026-12-06, demandes de Jonathan)

- **Couche de prononciation** (`kaggle/pipeline/pronounce.py`) : les paroles montrées à la mère gardent la graphie usuelle ('Hanouka, Pessa'h, lé'haïm) ; seul le texte envoyé à ACE-Step est réécrit pour qu'une voix qui lit « à la française » chante le bon son (ח, « ou », « é », « gu », « ss », « ts », h muet). Sources : un lexique de 114 entrées (`data/lexique_hebreu.json`, variantes d'écriture et pluriels compris, sens vérifiés) puis, hors lexique, des règles prudentes : « 'h » interne, « kh » seulement dans un mot en minuscules (jamais Mikhaël, Tchekhov, Khéops) et jamais « ckh » (Stockholm, Beckham). Une clé « souple » rattrape les graphies courantes (Hannouka, Chanoukka, Pesah) sauf pour une liste de mots français (FRENCH_KH, SOFT_SKIP). Garde-fou mesuré sur 60 000 mots français fréquents : les seuls mots touchés sont des mots hébreux voulus ou des noms propres en minuscules.
- **Graphie du ח en paramètre** : `params.pron.het` (job chanson), sinon la variable `PRON_HET` du Worker, sinon `DEFAULT_HET` du pipeline (« kh » depuis D18). « r » était **provisoire** : le [ʁ] français est le son le plus proche de [χ] qu'une voix française produise sans effort. Le banc `pron_bench` (à lancer, T4 x2, environ 18 générations de 48 s) comparera « 'h » (témoin), « kh », « r », « ch » et « ח » ; il ne fait qu'une proposition, la valeur ne change qu'après écoute par Jonathan (résultat à noter dans docs/RESULTS.md). Le Worker (`pronHet`) et le pipeline (`clean_het`) acceptent exactement les mêmes valeurs (test de parité) ; une valeur refusée par le pipeline est notée dans `meta.pron.het_requested`.
- **Limite assumée : arabe**. Les idées arabes (Habibi, Hamdoulillah) n'ont pas de couche de prononciation : leurs sons ح/ه ne sont pas ceux du ח, et le banc ne mesure que le ח. À reprendre si Jonathan le demande, avec son propre banc.
- **Paroles synchronisées** : Whisper (déjà lancé pour les contrôles) donne des mots horodatés ; les vers connus y sont alignés (Needleman-Wunsch sur les mots repliés). Un vers prend le groupe principal de ses mots retrouvés (un mot isolé à plusieurs secondes des autres est ignoré) ; un vers trop long pour son nombre de mots est retiré plutôt que tronqué. Contrat : `meta.lyrics_timing = {v: 1, lines: [{n, t, e}], confidence}` avec t < e, publié seulement si la confiance vaut au moins 0,6 et que 60 % des vers sont datés, sinon `null`. Le Worker et le site revérifient (mêmes règles, tests de parité) : au moindre doute les paroles restent fixes, jamais de décalage affiché.
- **Mélange déduit de la description** (`inferMix`, identique dans le Worker et le site) : seulement une **demande** explicite (« avec quelques mots d'hébreu », « glisse un peu d'arabe »), jamais le thème seul (« une chanson sur Hanouka ») ni une phrase qui décrit quelqu'un (« qui parle un peu arabe », « mon fils apprend quelques mots d'anglais »). Si elle touche un bouton de mélange, même « Aucune », le site envoie `mixChosen: true` et le Worker ne relit pas la description : son choix l'emporte toujours. Alternative écartée : un modèle de langue pour comprendre la demande (pas de GPU côté Worker, et une règle simple est vérifiable par des tests).
- **Idées d'expressions** : celles du site sont générées depuis le lexique du pipeline (`scripts/site-lexique.mjs`, test de fraîcheur). Triées par pertinence (expression déjà citée, fête ou évènement, occasion) ; à égalité, un petit hachage de la description départage (FNV-1a sur le site, sha256 dans le pipeline) : aucune n'est « toujours première ». Une fête ou un évènement non cité n'apporte pas ses mots ; sans thème, seules des expressions de tous les jours (fête, vie, famille) sont proposées.
- **Traduction** : pour une chanson entièrement en hébreu, la traduction française du parolier est gardée avec la version de paroles et affichée (« Ce que ça veut dire ») ; elle est effacée si elle modifie les paroles.
- **Machines occupées** : quand Kaggle refuse un lancement (« Maximum batch GPU session count » ou statut 429), la demande reste en file sans compter d'échec et repart au passage suivant du Cron ; le site affiche « En attente d'une machine » sans compte à rebours.

## D14. Poids copiés du cache Kaggle vers le disque local avant chargement (2026-12-06)

- **Retenu** : au début de chaque job, les dossiers de poids trouvés dans `/kaggle/input` (sorties des notebooks de cache) sont copiés sur le disque local (`/tmp/vocalia/…`, ou les dossiers de modèles de ComfyUI) par gros blocs lus en parallèle, puis chargés depuis la copie. Désactivable avec `VOCALIA_LOCAL_COPY=0`.
- **Raison** : mesuré (docs/RESULTS.md, M1 v3 et sonde de lecture) : l'entrée montée est un montage gcsfuse ; safetensors et GGUF la lisent par mmap, en lecture dispersée (~2 Mo/s équivalent, 25 min pour charger ACE-Step). En lecture séquentielle, le même montage donne 140 à 180 Mo/s.
- **Alternatives écartées** : liens symboliques vers le cache (trop lent, voir ci-dessus) ; retélécharger depuis Hugging Face à chaque job (plus rapide, ~280 Mo/s, mais dépend d'un service extérieur à chaque chanson et contredit la consigne « téléchargés une seule fois ») ; Dataset Kaggle privé (même montage, même lenteur attendue).

## D15. Suites d'un clip : 2 automatiques, 6 au plus avec « Réessayer » (2026-12-06, revue du Worker)

- **Écart avec le plan du clip** (CLIP_PIPELINE 4.7.5 et annexe B : « au plus 2 suites par clip ») : le Worker lance **au plus 2 suites automatiques** (`MAX_AUTO_SUITES`) quand une session s'arrête avec des plans sauvegardés (`partial: true`). Ensuite le clip passe en erreur avec le message « ce qui est fait est gardé ». Chaque « Réessayer » de la mère remet le compteur automatique à zéro et peut lancer une suite de plus, jusqu'à **6 suites au total** (`MAX_SUITES`), plus la phase 1 et la phase 2 ; chaque session reste plafonnée par `deadline_s` (9 h au plus).
- **Garde-fous** : une suite automatique ne demande que 1,25 × le travail restant (plans de `todo` × rythme mesuré + 25 min fixes + post-production), sans la réserve de 2 h, et son échéance est ramenée à ce travail ; un « Réessayer » passe le garde-fou complet (1,25 × reste + 2 h de réserve), relu avant chaque lancement. Un clip ne peut donc pas vider le quota de la semaine sans qu'elle ait cliqué plusieurs fois, et jamais en entamant la réserve.
- **Au-delà de 6 suites** : « Réessayer » repart de la phase 2 si les images clés sont faites (nouvelle graine), sinon de zéro, et le site ne promet plus de garder les plans faits (message d'erreur ordinaire).
- **Raison** : refuser toute reprise après 2 suites forcerait la mère à tout recommencer (plusieurs heures de quota perdues) pour un clip presque fini, par exemple après des coupures passagères de Kaggle. Le quota reste protégé par le garde-fou, pas par le nombre de suites.
- **Alternative écartée** : `MAX_SUITES = 2` plus une seule manuelle, comme le plan. Plus simple, mais elle jette du travail déjà payé en quota. À revoir si les mesures montrent des suites en boucle (le compteur `c.suites` et le temps cumulé `c.spentS` sont gardés sur le clip).

## D16. Animation : Wan 2.2 Lightning en Q4_K_M confirmé, pas de modèle de repli (2026-12-06)

- **Retenu** : Wan 2.2 I2V A14B en GGUF Q4_K_M avec le LoRA lightx2v en 4 étapes, en 832×480 (16:9) et 81 images à 16 i/s, un plan par T4. Les alternatives de la section 5 ne sont pas évaluées pour l'instant.
- **Raison** (mesuré, docs/RESULTS.md, M3) :
  - 849 s par plan ; 823 s pour deux plans en parallèle ;
  - les 3 plans passent les contrôles automatiques ;
  - les vignettes montrent de vrais mouvements cohérents (souffler des bougies, s'enlacer, saluer) et la référence d'image garde le même personnage.
  - Un clip de 3 minutes est estimé à environ 3 h 15 avec la réutilisation des refrains, sous l'objectif de 4 h.
- **Alternatives gardées en réserve** :
  - FastWan2.2-TI2V-5B (3 étapes) ;
  - LTX-Video 2B distillé.
  - On ne les essaie que si la mesure du clip complet (M5) dépasse l'objectif ou si Jonathan juge la qualité insuffisante sur les planches.
- **Marge de mémoire** : 14,5 Go de VRAM sur 15 et 26 Go de RAM sur 31 en parallèle.
  - Aucun autre modèle ne tourne pendant les plans : Whisper, RIFE et l'agrandissement passent avant ou après.
  - Le 720p natif n'est pas tenté : il compte 2,25 fois plus de pixels et il ne reste que 0,5 Go de marge (non mesuré). L'agrandissement se fait après coup, s'il tient dans le budget de temps.

## D17. Worker du clip : deux phases, résultats partiels, garde-fou de quota, suivi signé (2026-12-06)

- **Deux notebooks par clip** (`CLIP_PHASES = "2"`) : phase 1 « images » (`vocalia-v-<id>` : analyse, storyboard, images clés), puis phase 2 « animation » (`-a`, qui monte la sortie de la phase 1), lancée seule par le Worker dès la fin réussie de la phase 1. Entre les deux, le site montre les images clés par un lien signé (`/api/media/<id>/key`). `CLIP_PHASES = "1"` : un seul notebook (repli). Les demandes restent en file tant que `CLIPS_READY` vaut `0`.
- **Résultats partiels et suite** : le Worker teste `partial` avant `ok` (un `ok: true, partial: true` n'est jamais un clip prêt). Une sortie partielle avec des plans faits lance un notebook de suite (`-r1`, `-r2`, limites en D15 « Suites d'un clip ») qui monte la session précédente si elle a fini normalement, sinon lit ses fichiers par un lien signé (`/api/media/<id>/part`). La vidéo est relayée depuis le notebook qui l'a produite. Le délai est compté depuis le premier statut « RUNNING », et l'échéance `deadline_s` est transmise au notebook.
- **Garde-fou de quota** : un nouveau clip (ou « Réessayer ») ne part que si quota restant − 1,25 × durée prévue ≥ 2 h, quota relu juste avant le lancement. Sinon il attend la remise à zéro (samedi 00:00 UTC) et le site affiche « Ton clip partira samedi vers 1 h ». Cette attente est posée dès la demande d'après le dernier quota lu (aucun appel à Kaggle), pour que la page n'affiche pas une heure de fin fausse avant le passage suivant.
- **Suivi signé** : le notebook envoie `{phase, step, done, total, rate_s, eta_s}` (aucun contenu) à `progress_url`, un lien HMAC sans jeton de session, corps limité à 4 Ko. La réponse `{stop: true}` arrête proprement un clip supprimé. Le site affiche « Plan 12 sur 31 · prêt vers 17 h 40 » à l'heure du téléphone.
- **Alternatives écartées** :
  - un seul notebook : la mère attendrait environ 3 h sans rien voir, et un storyboard raté coûterait tout le quota du clip ;
  - suivi dans Workers KV : 1 000 écritures par jour (voir D7) ;
  - lire l'avancement chez Kaggle : aucune API ne le donne ;
  - arrêter un clip supprimé par `CancelKernelSession` seul : aucune réponse connue de l'API ne donne l'identifiant de session, il n'est utilisé que si le notebook le transmet ;
  - tout relancer à zéro après une coupure : des heures de quota perdues.
- **File d'attente de Kaggle (ajout du 2026-12-06)** : une demande lancée mais jamais vue « RUNNING » n'est mise en échec qu'au bout de 12 h, pour les paroles et les chansons comme pour les clips. Avant : 1 h environ pour une chanson.
  - Raison : on a mesuré jusqu'à 4 h d'attente d'une T4 x2.
  - Une session encore en file ne peut pas être annulée par l'API. Elle compte dans les 2 places de Kaggle et partirait quand même après un échec annoncé.
  - La durée apprise et le temps restant affiché partent du vrai démarrage de la machine (`runningAt`), pas du lancement : l'attente dans la file n'est pas du calcul.

## D18. Graphie chantée du ח : « kh » (2026-12-06, banc `pron_bench`)

- **Décision** : `DEFAULT_HET = "kh"` dans `kaggle/pipeline/pronounce.py`. La mère voit toujours « 'Hanouka », « lé'haïm », « Pessa'h » ; ACE-Step reçoit « Khanouka », « lékhaïme », « Pessakh ». La variable `PRON_HET` du Worker reste vide (défaut du pipeline).
- **Mesure** (détail dans docs/RESULTS.md) : même chanson, même graine, même tempo, seules les paroles chantées changent. Whisper juge chaque mot par décodage forcé (ח contre ר, ק, א, ה), en hébreu et en français. Comparé à « r » sur les mêmes mots :
  - « kh » gagne nettement : +4,9 (IC95 3,6 à 6,4) pour le juge hébreu, 6 mots sur 6 ;
  - +2,5 (0,7 à 3,7) pour le juge français ;
  - il est aussi moins confondu avec [k] : +1,6 (0,7 à 2,3).
  - « r » fait même moins bien que le témoin « 'h », celui que la voix lit « Anouka ». Sur le premier essai en production, « Rag Ranouka saméar » était entendu « Ragrin » ; « r » sonne comme un ר.
- **Alternatives écartées** :
  - **« ח » (l'expression écrite en alphabet hébreu)** : aussi bon que « kh » pour le juge hébreu, moins bon en moyenne pour le juge français (écart non significatif). Il ne marche que pour les mots du lexique, alors que « kh » s'applique à tout « 'h ».
  - **« ch »** : lu à la française (« chanouka », « chaque samehash »), donc [ʃ] ; moins bon que « kh » pour le juge hébreu et plus proche de [k].
  - **« 'h »** : le témoin, lu « Anouka ».
- **Réserves** :
  - une seule graine par variante, 6 mots appariés ;
  - Whisper n'est pas une oreille humaine.
  - Les extraits sont dans la sortie du notebook `vocalia-dev-pron`, sur le compte Kaggle de la mère :
    - `pron_bench/ecoute.csv` liste les variantes ;
    - `pron_bench/ecoute_aveugle.csv` est en ordre mélangé, la clé étant dans `aveugle_cle.csv`.
  - **Jonathan peut écouter** et revenir sur ce choix sans redéployer de code : `PRON_HET = "r"` (ou une autre graphie) dans `worker/wrangler.toml`, puis `bash scripts/deploy.sh worker`.
- **Fins de mots** : on garde `standard`. Le bras « fins » du banc n'a pas de mesure appariée. Le rappel Whisper d'une seule graine (0,58 « aucune », 0,49 « toutes », 0,48 « standard ») ne départage pas : entre deux graines, le témoin varie déjà de 0,55 à 0,67.
- Cette décision remplace la règle de D13 « la valeur ne change qu'après écoute par Jonathan ». La mesure montre que la valeur provisoire « r » était la pire. Garder « r » en attendant une écoute aurait fait chanter un ר à la mère, contre la demande explicite de Jonathan (« pas Anouka, faut le ח »).

## D19. Parolier : Ministral 3 8B, pas le LM d'ACE-Step (2026-12-06, M2)

- **Retenu** : Ministral 3 8B Instruct pour écrire les paroles (déjà en production).
- **Écarté** : le LM 1.7B d'ACE-Step en mode description. Mesure (RESULTS, « M2 : LM d'ACE-Step ») : 1 proposition sur 6 passe les contrôles automatiques, contre 4 sur 6 pour Ministral ; prénoms et détails ignorés ; un mot grossier dans une chanson pour enfant.
- **Pourquoi** : la personnalisation (prénoms, souvenirs) est le cœur du site ; un parolier qui les ignore ou qui peut écrire un mot grossier pour un enfant n'est pas utilisable, même plus rapide (10 à 30 s au lieu de 30 à 50 s).
- **Reste à comparer** : Qwen3-8B contre Ministral pour les chansons entièrement en hébreu (bancs en attente d'une T4), et Ministral sur CPU (llama.cpp, GGUF Q4_K_M) contre Ministral sur GPU, pour éviter la file d'attente des T4 (B5).

## D20. Paroles écrites sur CPU (Ministral 3 8B en GGUF, llama.cpp) (2026-12-06, B5)

- **Retenu** : les demandes de paroles tournent dans une session Kaggle **sans GPU** (`LYRICS_CPU = "1"` dans `worker/wrangler.toml`).
  - Modèle : Ministral 3 8B Instruct en GGUF Q4_K_M officiel, lancé par llama-cpp-python. Mêmes consignes et mêmes contrôles qu'avant.
  - Poids : cache `vocalia-poids-paroles-gguf`, à la révision et avec l'empreinte épinglées.
  - Le Worker gère deux files qui ne s'attendent pas : GPU (`MAX_RUNNING`) et CPU (`MAX_RUNNING_CPU`).
- **Pourquoi** :
  - Sur GPU, chaque demande de paroles attendait une T4 : jusqu'à 4 h 55 mesurées (B5). Une session CPU démarre en quelques secondes, même quand les deux places GPU sont prises.
  - Banc `vocalia-dev-paroles-cpu` : 5 propositions sur 6 passent les contrôles (4 sur 6 sur GPU), avec une qualité comparable à la lecture, à 3,4 jetons/s. Une demande prend environ 5 à 7 min au lieu de « 5 min + l'attente d'une T4 » (8 min 13 s mesurées ensuite du clic aux paroles, voir RESULTS).
  - Les paroles ne consomment plus de quota GPU.
  - Une seule attente de T4 par chanson au lieu de deux : la musique.
- **Alternatives écartées** :
  - Garder les paroles sur GPU : attente de plusieurs heures.
  - Q8_0 (9 Go) : environ deux fois plus lent sur ce CPU limité par la mémoire, pour un gain de qualité non mesuré.
  - Binaire officiel de llama.cpp : la roue précompilée (AVX2) suffit, le CPU de Kaggle n'a pas d'AVX-512.
  - Le LM d'ACE-Step : écarté (D19).
- **Limites** :
  - Écriture environ 3,4 fois plus lente que sur GPU : une chanson entièrement en hébreu (jusqu'à 1 800 jetons) peut prendre 9 min par proposition. Délai du Worker relevé à 50 min pour les paroles sur CPU.
  - La quantification Q4 peut coûter un peu de qualité : à surveiller sur les vraies demandes. Revenir au GPU : `LYRICS_CPU = "0"`, puis redéployer le Worker.
- **Non concerné** : le storyboard des clips (Ministral sur GPU, dans la phase 1 du clip, qui a de toute façon besoin d'une T4).


## D21. Chansons sur CPU, une candidate à la fois (2026-12-06, B5)

- **Retenu** : les chansons **courtes** (environ 1 min), puis **standard** (environ 3 min, depuis 13:30 UTC) sont faites dans une session Kaggle **sans GPU** (`SONG_CPU = "courte,standard"` dans `worker/wrangler.toml`).
  - ACE-Step 1.5 (DiT, LM 1.7B) et Whisper en float32 sur les 4 processeurs ; mêmes poids (`vocalia-poids-chanson`), mêmes contrôles, même résultat pour le site.
  - Sur CPU, les candidates sont faites **une par une** : la seconde seulement si la première échoue aux contrôles (`song.generate_until_pass`). Sur GPU, rien ne change : 2 candidates, puis la meilleure.
  - Estimation affichée (Worker, revue du 2026-12-06) : celle d'une candidate réussie du premier coup. Passé 1,15 fois ce temps, le site annonce une seconde candidate (« Un peu plus long que prévu… ») : durée totale multipliée par 1,6 pour 1 min de musique, 1,85 pour 3 min (le temps d'une candidate croît avec la durée, pas le temps fixe). L'estimation apprise ramène une session à deux candidates à une seule, et ignore une session dont la seconde a été tentée puis abandonnée.
  - Le Worker garde une place CPU pour les paroles (`MAX_RUNNING_SONG_CPU`, défaut : `MAX_RUNNING_CPU − 1`) et annonce une attente honnête. Avec les chansons standard (une heure de session), `MAX_RUNNING_CPU = "3"` : deux chansons à la fois, plus les paroles. Kaggle a accepté 5 sessions CPU simultanées (mesuré). Son API de quota (`GetAcceleratorQuotaStatistics`) ne connaît que le GPU (30 h) et le TPU (20 h), et les nombreuses heures de CPU de la journée n'ont pas bougé le compteur GPU (2,55 h à 13:30 UTC).
  - Mémoire vive (31 Go, tout en float32) : ACE-Step est libéré avant les paroles synchronisées, et Whisper avant une seconde candidate. Sans cela, la première chanson de test a été tuée (voir RESULTS, « Chanson sur CPU »).
- **Pourquoi** :
  - Banc `vocalia-dev-chanson-cpu` : 43 min pour 2 candidates, les deux réussies (rappel Whisper 0,67 et 0,42, dans la fourchette des chansons faites sur T4). Environ 18 min par candidate (19 avec la phase 1 du LM, refaite à chaque appel) plus ~7 à 8 min fixes : une à la fois donne ~27 min quand la première passe.
  - Sur T4, la même chanson prend 8 min, mais une T4 se fait attendre 3 à 5 h ce week-end (B5). Une session CPU démarre tout de suite. Un résultat sûr en une demi-heure vaut mieux qu'un résultat incertain entre 10 min et 5 h.
  - Aucun quota GPU consommé : les 30 h restent pour les clips.
- **Alternatives écartées** :
  - Lancer sur GPU et basculer sur CPU si l'attente est trop longue : une version en file ne s'annule pas par l'API et semble rester comptée si on la remplace (B4).
  - Lancer les deux et garder la première arrivée : même problème, et gaspille une place GPU et du quota.
  - LM 0.6B d'ACE-Step sur CPU (environ 3 fois plus rapide sur la phase 2) : qualité non mesurée, un poids de plus à mettre en cache. À essayer si les 27 min déçoivent.
  - LM 1.7B quantifié en int8 (`quantize_dynamic`) : phase 2 2,3 fois plus rapide, mais 0 candidate réussie sur 5 (rappel 0,11 à 0,33) contre 3 sur 3 en float32 avec les mêmes graines (RESULTS). Écarté.
  - Sans la phase 2 du LM (`thinking=False`) : ~8 min gagnées par candidate, rappel 0,37 et 0,29. Écarté.
  - Regrouper les candidates dans un seul passage du LM (la voie PyTorch d'ACE-Step les traite l'une après l'autre) : demanderait de réécrire une partie de la génération d'ACE-Step. Écarté pour l'instant.
- **Chansons standard (3 min)** : banc `vocalia-dev-chanson-cpu` v4, **61 min de session**, une candidate réussie du premier coup (rappel 0,88) ; ~1 h 50 avec une seconde. Sur T4 : ~14 min de calcul, mais 3 h à plus de 7 h d'attente de machine mesurées ce week-end (B5). **Passées sur CPU** (`SONG_CPU = "courte,standard"`) : environ 65 min du clic à la chanson, sans incertitude, et aucun quota GPU pris aux clips. Revenir en arrière : `SONG_CPU = "courte"`, puis redéployer le Worker.
- **Revenir en arrière** : `SONG_CPU = ""`, puis redéployer le Worker.


## D22. Chansons entièrement en hébreu : paroles par Gemma 4 sur CPU, avec une garde d'écriture (2026-12-06, M2)

- **Retenu** : une chanson dont la langue est l'hébreu a ses paroles écrites par **Gemma 4 26B-A4B** instruit.
  - Poids : GGUF Q4_0 QAT officiel de Google, 14,4 Go, Apache 2.0, non soumis à acceptation.
  - Exécution : llama-cpp-python 0.3.38, dans une session Kaggle sans GPU (`LYRICS_CPU_HE_ENGINE = "gemma4-cpu"`).
  - Cache : `vocalia-poids-paroles-gemma4` (`WEIGHTS_LYRICS_CPU_HE`), à la révision et avec l'empreinte épinglées.
  - Mêmes consignes, mêmes contrôles et même format de sortie que Ministral.
  - **Garde d'écriture** (`lyrics.ScriptGuard`, processeur de logits de llama.cpp) pendant l'écriture : aucune lettre ni latine ni hébraïque, et pas de lettre latine collée à un mot hébreu. Le contrôle `lyricsmetrics.stray_words` refuse ces mots s'il en passait un quand même.
  - Tout le reste garde Ministral, y compris une chanson en français avec quelques mots d'hébreu : Ministral écrit mieux le français, et les mots hébreux y sont transcrits en lettres latines.
- **Pourquoi** :
  - Jury à l'aveugle (9 juges, 6 textes par modèle, voir RESULTS) :
    - notes de 5,8 / 5,2 / 5,8 sur 10 (grammaire, naturel, fidélité), contre 2,3 / 1,8 / 2,2 pour Ministral ;
    - meilleur texte 9 fois sur 9 ;
    - la plupart des textes ne demandent qu'un ou deux mots corrigés.
  - Plus rapide que Ministral sur le CPU de Kaggle : 4,7 jetons/s contre 2,7. C'est un mélange d'experts, avec ~4 milliards de paramètres actifs par jeton. Une chanson de 3 min s'écrit en 3 à 4 min.
  - Son défaut principal, des mots dans une autre écriture (4 textes sur 6), est empêché à la source par la garde.
- **Alternatives écartées** :
  - **Ministral 3 8B** : fautes de genre, mots inventés, vers absurdes (deux jurys).
  - **Qwen3-8B** : pire que Ministral (jury précédent).
  - **DictaLM 3.0 24B** : spécialisé en hébreu, mais 24 milliards de paramètres actifs, trop lent sur CPU.
  - **DictaLM 3.0 Nemotron 12B** : licence NVIDIA Open Model, moins simple que MIT ou Apache 2.0.
  - **Gemma 4 sur GPU** : attente d'une T4 (B5), pour 3 à 4 min d'écriture sur CPU.
  - **Interdire les jetons latins partout** : une chanson en hébreu garde ses balises de structure (`[Verse 1]`) et peut citer un prénom en lettres latines ; seule la lettre latine collée à un mot hébreu est interdite.
- **Limites** :
  - L'hébreu n'est pas encore impeccable. Le site le dit déjà et conseille de faire relire.
  - La traduction française écrite en même temps que les paroles embellit. Elle est remplacée par une traduction littérale faite après coup (`lyrics.translate_literal`), meilleure 20 fois sur 20 au jury à l'aveugle (fidélité 7,6 contre 4,7, voir RESULTS). Celle d'origine reste en secours si la littérale n'a pas la forme attendue, même après un second essai.
  - 14,4 Go à charger (~100 s), puis ~1 min de traduction : la demande prend ~11 min au lieu de ~7 (estimation à part, `lyrics:cpu:he`, apprise au fil des demandes).
- **Revenir en arrière** : `LYRICS_CPU_HE_ENGINE = ""`, puis redéployer le Worker.
