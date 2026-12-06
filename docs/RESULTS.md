# Résultats et mesures

## Journal des exécutions GPU (compte Kaggle de la mère)

Toutes les exécutions sont en mode batch (nouvelle version qui s'arrête à la fin). Durée = temps de la session Kaggle (hors file d'attente) sauf mention contraire. Quota hebdomadaire : 30 h, remis à zéro le samedi 00:00 UTC.

| Date | Notebook (version) | GPU | Durée | Quota consommé | But | Résultat |
|---|---|---|---|---|---|---|
| 2026-12-05 | vocalia-sonde (v1) | T4 x2 | ~42 s (66 s avec file) | 0,01 h | Sonde de l'environnement | OK |
| 2026-12-06 | vocalia-dev-chanson (v1) | T4 x2 | 289 s (file d'attente : 3 h 43, de 20:43 à 00:26 UTC) | ~0,08 h | M1 : chanson de 60 s, 2 candidates, LM d'ACE-Step pour les paroles | **Échec** : latents entièrement NaN en float16 (voir ci-dessous) |
| 2026-12-06 | vocalia-dev-paroles-ministral (v1) | T4 x2 | 357 s (file d'attente : ~4 h, de 20:43 à ~00:39 UTC) | ~0,1 h | M2 : banc de paroles Ministral 3 8B, 3 descriptions × 2 essais | OK : 4 sur 6 passent les contrôles au premier essai |
| 2026-12-06 | vocalia-dev-chanson (v3) | T4 x2 | 1 717 s (démarrage immédiat à 00:47 UTC) | ~0,48 h | M1 : même chanson, DiT en float32, LM sur la seconde T4, cache des poids attaché | **OK** : première chanson générée (60 s, 2 candidates) ; chargement des modèles anormalement lent (25 min, voir ci-dessous) |
| 2026-12-06 | vocalia-dev-video (v2) | T4 x2 | 372 s (v1 restée en file d'attente depuis 00:32, remplacée à 01:26 avant son démarrage) | ~0,1 h | M3 : banc FLUX.2 klein + Wan 2.2, copie locale des poids | **Échec** après la première image clé : déplacement de fichier entre `/tmp` et `/kaggle/working` (deux disques). Mesures utiles : installation de ComfyUI 51 s ; **copie des 9 fichiers de poids (44,9 Go) en 202 s, 222 Mo/s** ; démarrage des 2 serveurs 46 s ; image clé FLUX.2 klein (chargement compris) 70 s. Corrigé (`shutil.move`), relancé dès qu'une T4 se libère |
| 2026-12-06 | vocalia-dev-video (v3) | T4 x2 | 2 071 s (02:08 → 02:43 UTC) | ~0,58 h | M3 : 3 images clés FLUX.2 klein, 1 plan Wan 2.2 seul, puis 2 plans en parallèle (un par T4) | **OK** : 3 plans de 5 s en 832×480, 81 images à 16 i/s, aucun noir ni figé (voir « M3 » ci-dessous) |
| 2026-12-06 | vocalia-c-… (paroles, lancé par le Worker déployé) | T4 x2 | ~5 min de la demande aux paroles prêtes (01:34 → 01:39 UTC, démarrage compris) | ~0,07 h | M6 : paroles par Ministral, chanson courte avec quelques mots d'hébreu | OK ; en-tête en markdown resté dans les paroles, corrigé (voir ci-dessous) |
| 2026-12-06 | vocalia-c-… (musique, même notebook, version 2) | T4 x2 | 365 s de session ; ~8 min du clic « Créer la musique » à « prête » sur le site | ~0,1 h | M1 + M6 : chanson de 60 s de bout en bout depuis le site | **OK** : contrôles réussis, rappel Whisper 0,93, paroles synchronisées (confiance 0,83) |
| 2026-12-06 | vocalia-dev-pron (v1) | T4 x2 | 969 s (file d'attente : 3 h 05, de 02:43 à 05:48 UTC) | ~0,27 h | Banc `pron_bench` : graphie chantée du ח, 9 chansons de 48 s | **OK** : « kh » retenu (D18), voir « Prononciation du ח » ci-dessous |
| 2026-12-06 | vocalia-c-… (paroles de la chanson test de 3 min, lancé par le Worker) | T4 x2 | ~7 min de session (file d'attente : **4 h 55**, de 03:23 à ~08:18 UTC) | ~0,12 h | Chanson standard de bout en bout depuis le site | **OK** : paroles prêtes à ~08:25 UTC |
| 2026-12-06 | vocalia-dev-paroles-acestep (v1) | T4 x2 | 403 s (file d'attente : ~4 min, de 08:25 à 08:29 UTC) | ~0,11 h | M2 : LM d'ACE-Step (1.7B, mode description) sur les 3 descriptions du banc Ministral | **Écarté** : 1 essai sur 6 passe (voir « M2 : LM d'ACE-Step » ci-dessous) |
| 2026-12-06 | vocalia-dev-paroles-cpu (v1) | **sans GPU** (CPU, 4 processeurs) | 994 s (démarrage immédiat à 08:37 UTC) | 0 h GPU | M2 et B5 : Ministral 3 8B en GGUF Q4_K_M (llama.cpp) sur CPU, même banc que la version GPU | **OK** : 5 sur 6 passent, 3,4 jetons/s ; retenu pour les paroles (D20) |
| 2026-12-06 | vocalia-c-… (paroles sur CPU, lancé par le Worker déployé avec LYRICS_CPU = 1) | **sans GPU** | 263 s de session ; **8 min 13 s** du clic aux paroles prêtes (09:20:38 → 09:28:51 UTC) | 0 h GPU | D20 en production : description de test (départ à la retraite) | **OK** après correctif : 2e essai accepté ; indications de jeu dans les paroles, corrigées par `strip_directions` (voir « Paroles sur CPU ») |
| 2026-12-06 | vocalia-c-… (chanson courte de test sur CPU, lancée depuis le site, SONG_CPU = courte) | **sans GPU** | v1 : 1 486 s puis **session tuée** (manque de mémoire vive) ; v2 (« Réessayer » après correctif) : 1 644 s, **28 min 47 s** du clic à « prête » (10:56:58 → 11:25:45 UTC) | 0 h GPU | D21 en production | **OK** après correctif : rappel Whisper 0,94, paroles synchronisées 8 vers sur 8 (voir « Chanson sur CPU ») |
| 2026-12-06 | vocalia-dev-paroles-he-gemma4-cpu (v1) | **sans GPU** | 1 213 s (démarrage immédiat à 11:15 UTC) | 0 h GPU | M2 : Gemma 4 26B-A4B (GGUF Q4_0 officiel, QAT) sur CPU, chansons en hébreu, même banc que Ministral | Contrôles 6 sur 6 à l'époque, mais 4 textes sur 6 contiennent un mot dans une autre écriture (désormais refusé) ; **4,7 jetons/s** contre 2,7 pour Ministral (voir « Hébreu : Gemma 4 contre Ministral ») |
| 2026-12-06 | vocalia-dev-paroles-he-qwen3-cpu (v1) | **sans GPU** | 1 756 s (démarrage immédiat à 10:31 UTC) | 0 h GPU | M2 : Qwen3-8B GGUF sur CPU, chansons en hébreu, même banc que Ministral | Contrôles 6 sur 6, mais écarté par le jury à l'aveugle (voir « Hébreu : Qwen3 contre Ministral ») |
| 2026-12-06 | vocalia-dev-paroles-he-cpu (v1) | **sans GPU** | 1 947 s (démarrage immédiat vers 09:35 UTC) | 0 h GPU | M2 : chansons entièrement en hébreu, Ministral 3 8B GGUF sur CPU, 3 descriptions × 2 essais | Contrôles : 1 sur 6, puis 4 sur 6 après correction du seuil des vers longs ; hébreu faible à la lecture (voir « Paroles sur CPU : mélange et hébreu ») |
| 2026-12-06 | vocalia-dev-paroles-mix-cpu (v1) | **sans GPU** | 709 s (démarrage immédiat vers 09:35 UTC) | 0 h GPU | Quelques mots d'hébreu dans une chanson française, sur CPU, 2 descriptions × 2 essais | 3 bons sur 4 ; le 4e (vers en anglais) est désormais refusé par les contrôles |
| 2026-12-06 | vocalia-dev-chanson-cpu (v1) | **sans GPU** (4 processeurs) | 2 603 s dans le notebook (09:30 → 10:15 UTC, démarrage immédiat) | 0 h GPU | D21 : chanson courte (60 s, 2 candidates) avec ACE-Step en float32 sur CPU | **OK** : les deux candidates passent les contrôles ; 43 min (voir « Chanson sur CPU ») |

## M1 : premier essai de chanson sur T4 (2026-12-06)

- **Temps** : installation d'ACE-Step 24 s ; poids 42 s (téléchargés depuis Hugging Face : le cache n'était pas attaché à ce notebook) ; chargement des modèles 99 s ; paroles et légende par le LM d'ACE-Step 33 s ; génération 91 s jusqu'à l'échec. Total 289 s.
- **Échec** : « Generation produced NaN or Inf latents (shape=[2, 1500, 64], dtype=torch.float16, nan=192000) » : toutes les valeurs sont NaN. ACE-Step choisit float16 + attention « eager » sur les cartes d'avant Ampere ; ce réglage ne suffit pas sur T4. Le LM (bfloat16) a fonctionné.
- **Correctif** (`kaggle/pipeline/acestep_env.py`) : DiT chargé en bfloat16 puis calcul en float32, LM sur la seconde T4, sonde qui journalise le premier sous-module à sortie non finie. Validation sur CPU en cours, puis nouvel essai sur T4.
- **File d'attente** : 3 h 43 avant le démarrage, un samedi soir (jour de remise à zéro des quotas). Un notebook sans GPU démarre, lui, en moins de 5 s, même avec 16,8 Go de poids attachés (mesuré à 00:00 UTC).

## M1 : chanson réussie sur T4, version 3 (2026-12-06)

- **Correctif validé** : DiT chargé en bfloat16 puis calcul en float32 : latents finis, deux chansons de 60 s produites. Pics de VRAM : 13,6 Go sur la T4 n° 0 (DiT, encodeur de texte et VAE en float32), 8,3 Go sur la T4 n° 1 (LM bfloat16 puis Whisper). Décodage VAE par tuiles déclenché automatiquement (2,6 Go libres).
- **Temps** : installation 25 s ; poids 2 s (liens vers le cache) ; **chargement des modèles 1 499 s** (DiT, encodeur et VAE : 9 min 36 ; LM 1.7B : 14 min) ; paroles et plan par le LM 29 s ; génération de 2 × 60 s en float32 : 112 s (diffusion ~16 s, le reste est le raisonnement du LM et le décodage) ; contrôles Whisper 40 s ; MP3 10 s. Total 28 min 37.
- **Lecture du cache lente** : le chargement depuis la sortie montée d'un autre notebook (`/kaggle/input`, lecture dispersée par mmap) prend 25 min, contre 99 s en v1 avec des poids téléchargés depuis Hugging Face vers le disque local. Mesuré ensuite (notebook sans GPU `vocalia-sonde-lecture`, 2026-12-06 01:17 UTC) : la sortie montée est un montage `gcsfuse` en lecture seule. Lecture dispersée par pages de 4 Ko (ce que fait mmap) : ~2,2 Mo/s ; lecture séquentielle `dd` d'un fichier de 3,7 Go : 141 Mo/s ; copie vers `/tmp` : 122 Mo/s ; 4 `dd` en parallèle : 177 Mo/s. Correctif : les poids sont copiés du cache vers le disque local en gros blocs lus en parallèle (`common.copy_files`, 8 lecteurs, blocs de 256 Mo) avant le chargement : ~1 min pour les 10 Go d'ACE-Step au lieu de 25 min (voir D14). Débit réel à relever dans les prochains journaux (« Copie locale de … »).
- **Contrôles** : candidate 1 : rappel Whisper 0,28 (refusée, « paroles peu intelligibles ») ; candidate 2 : rappel 0,50, WER 0,54 (retenue). Silence 2,8 %, crête −2,5 dBFS, sonie −12,6 LUFS avant normalisation. Whisper invente des passages (« Sous-titres par … », hallucination classique) : le rappel sous-estime l'intelligibilité. **Jonathan doit écouter** `chanson.mp3` sur Kaggle pour juger.
- **Paroles du LM d'ACE-Step** (mode description, sans Ministral) : elles ignorent la description (« Lucie, 60 ans, jardin, roses, Bretagne » devient « Marjolène », une liste de prénoms inventés et une adresse « 67e rue de Brumé »). Cela confirme la décision M2 : en production, les paroles viennent de Ministral (étape paroles, validées par la mère), et le LM d'ACE-Step ne sert qu'au plan musical.

## M1 et M6 : première chanson de bout en bout depuis le site déployé (2026-12-06)

Chanson de test (description générique : Hanouka, petits-enfants, « quelques mots d hébreu » sans apostrophe), courte, variété, voix de femme, créée par l'API du Worker en production puis vérifiée sur le site en ligne.

- **Paroles** : Ministral 3 8B, ~5 min de la demande aux paroles prêtes, démarrage de Kaggle compris. Mélange hébreu bien déduit de la description (après correction de l'apostrophe oubliée). **Défaut trouvé** : Ministral a répondu en markdown (« **TITRE:** », sans ligne « PAROLES: », séparateur « --- ») ; ces lignes restaient dans les paroles et auraient été chantées. Corrigé dans `lyrics.parse` avec un test de non-régression ; pour cette chanson, lignes retirées par l'API (même chemin que « modifier les paroles » sur le site).
- **Musique** (session de 365 s) : installation 26 s ; **copie locale des poids 34 s (10,1 Go, 299 Mo/s)** ; **chargement des modèles 119 s** (contre 1 499 s depuis le montage en v3) ; génération de 2 × 60 s en float32 106 s ; contrôles Whisper 56 s (Whisper copié en 3 s) ; paroles synchronisées 20 s ; MP3 5 s. Pics de VRAM : 13,6 Go (T4 n° 0), 8,3 Go (T4 n° 1). **De bout en bout vu par la mère : ~8 min** du clic au morceau prêt (objectif : moins de 15 min). Estimation affichée par le site pour une chanson courte : 8 min (480 s), conforme.
- **Contrôles** : candidate retenue : rappel 0,93, WER 0,32 ; l'autre : rappel 0,83, avertissement « expressions de l'autre langue non reconnues ». Silence 3,4 %, crête −1,5 dBFS après normalisation, sonie −13,6 LUFS.
- **Prononciation** : couche active (graphie provisoire du ח : « r », 3 vers changés) : « 'Hag 'Hanouka saméa'h » chanté « Rag Ranouka saméar ». Whisper entend « A granoutin sa méa », « Ragrin… » : le son de gorge est présent, pas « Anouka ». Le banc `pron_bench` tranchera entre les graphies ; **Jonathan doit écouter**.
- **Paroles synchronisées** : 12 vers datés sur 16 chantables (couverture 0,75, précision 0,73, confiance 0,83). Sur le site en ligne (Playwright, Pixel 7) : toucher le vers n = 5 (t = 21,9 s) relance la lecture à 22,1 s et l'allume ; vers n = 11 (t = 42,1 s) : 43,1 s. Zéro erreur dans la console. Lecture et téléchargement par le relais signé du Worker : OK.
- Restent à affiner : la description musicale garde une partie en français quand Ministral écrit la ligne MUSIQUE en français (sans effet visible ici) ; `bpm` et `keyscale` ne sont pas remontés du LM d'ACE-Step.

## Prononciation du ח : banc `pron_bench` (2026-12-06)

Notebook `vocalia-dev-pron` (v1), T4 x2, poids du cache `vocalia-poids-chanson`.
- **Protocole** :
  - même chanson de test générique sur Hanouka ;
  - même légende, tempo 100, sol majeur, même graine (11) ;
  - seules les paroles chantées changent ;
  - 48 s par chanson ;
  - contrôles positifs : la chanson entièrement en hébreu, en alphabet hébreu puis romanisée.
- **Juges** : Whisper large-v3-turbo, par décodage forcé sur l'extrait de chaque mot (ח contre ר, ק, א, ה), en hébreu et en français. On lit l'écart apparié de log-vraisemblance de ח sur les mêmes mots.

| Graphie chantée | Whisper en français entend | ח en 1re place (juge hébreu) | Écart apparié contre « r » (juge hébreu) | Contre « r » (juge français) | Rappel Whisper de la chanson |
|---|---|---|---|---|---|
| « 'h » (témoin) | « Hanouka », « Haksa mea » | 87 % | non apparié (n'existe que pour les variantes) | non apparié | 0,55 et 0,67 (2 graines) |
| « r » (ancien défaut) | « Ranuka », « Raksamea » | 33 % | référence | référence | 0,48 |
| **« kh » (retenu)** | « Kranouka », « Raksamia » | **100 %** | **+4,93 (IC95 3,55 à 6,39), 6 sur 6** | **+2,54 (0,72 à 3,66)** | **0,64** |
| « ch » | « Chanukah », « Chaque samehash » | 100 % (mais [ʃ] n'est pas un candidat) | +3,01 (1,09 à 4,70) | +3,76 (1,42 à 5,91) | 0,54 |
| « ח » (alphabet hébreu) | « Chanukah », « Chak shemeyah » | 89 % | +4,93 (3,78 à 6,41) | +1,89 (−0,63 à 4,44) | 0,60 |

- **Contrôles positifs** : la mesure reconnaît un vrai ח chanté. ח arrive en 1re place pour 89 % des mots de la chanson en alphabet hébreu et pour 100 % de la version romanisée. Transcription de la version en alphabet hébreu : rappel 0,74.
- **Autres comparaisons de « kh »** :
  - contre « ch » : +1,92 (0,53 à 3,38) pour le juge hébreu, et « kh » est moins proche de [k] (+2,31) ;
  - contre « ח » : +1,76 (−0,33 à 4,01), écart non significatif.
  - Le banc proposait « ח » par 0,001 d'écart. « kh » est retenu : meilleur ou à égalité partout, et applicable à tout « 'h » (D18).
- **Temps** :
  - installation 64 s ;
  - chargement des modèles 112 s ;
  - une chanson de 48 s : 62 à 88 s, raisonnement du LM compris ;
  - mesures Whisper de 11 à 45 s par chanson ;
  - total 969 s.
  - Diffusion seule : 3,8 s pour 48 s (0,47 s par étape).
  - VRAM : 12,1 Go alloués avant le décodage VAE, décodage par tuiles déclenché (2,3 Go libres).
- **Paroles synchronisées sur de vrais chants** :
  - mots horodatés en ~11 s par chanson de 48 s ;
  - confiance de 0,79 à 0,95, publiée pour 9 chansons sur 10 ;
  - non publiée pour la version hébraïque romanisée (confiance 0,59), Whisper y ayant halluciné « תודה רבה » en boucle.
- **À écouter par Jonathan** (facultatif) :
  - sortie du notebook `vocalia-dev-pron` sur le compte Kaggle de la mère ;
  - `pron_bench/ecoute_aveugle.csv` et `aveugle/*.wav` (ordre mélangé, clé dans `aveugle_cle.csv`).
  - Pour changer de graphie sans toucher au code : `PRON_HET` dans `worker/wrangler.toml` (D18).

## M3 : un plan vidéo, puis deux en parallèle (2026-12-06)

Notebook `vocalia-dev-video` (v3), commit 81d6eb5 plus le correctif `shutil.move`, T4 x2.
- **Images clés** : FLUX.2 [klein] 4B, 4 étapes, 1248×720.
- **Animation** : Wan 2.2 I2V A14B en GGUF Q4_K_M (bruit fort et bruit faible) avec le LoRA lightx2v.
  - 4 étapes, coupure à 2, shift 5, cfg 1, euler/simple ;
  - 832×480, 81 images à 16 i/s, soit 5,06 s ;
  - encodeur de texte umt5-xxl fp8, VAE Wan 2.1.

| Étape | Temps mesuré |
|---|---|
| Installation de ComfyUI | 36 s |
| Copie locale des 9 fichiers de poids (44,9 Go, D14) | 203 s (223 Mo/s) |
| Démarrage des 2 serveurs ComfyUI (un par T4) | 54 s |
| Image clé A (premier chargement de FLUX.2 klein compris) | 70 s |
| Image clé B (sans référence) / C (avec la référence A) | 10 s / 20 s |
| **Plan A seul** (5 s animées, chargement de Wan compris) | **854 s (14,2 min)** ; génération 849 s |
| **Plans B et C en parallèle** (un par T4) | **823 s pour les deux** (B 766 s, C 823 s) |
| Session complète | 2 071 s (34,5 min) |

- **Mémoire** :
  - GPU 0 : 14,46 Go de pic, sur 15 ;
  - GPU 1 : 12,57 Go en parallèle ;
  - RAM : 20,2 Go pour un plan seul, 25,9 Go pour deux plans en parallèle, sur 31.
  - Ça tient, mais sans grande marge : pas de troisième processus pendant les plans.
- **Contrôles automatiques** : les 3 plans passent.
  - 81 images chacun ;
  - aucune seconde noire ni figée ;
  - mouvement moyen (YDIF) de 2,59, 2,89 et 1,80.
- **Lecture des planches de vignettes** : de vraies animations, pas des zooms.
  - Plan A : une grand-mère en dessin chaleureux (style demandé) souffle les bougies d'un gâteau ; la fumée apparaît et ses expressions changent.
  - Plan B : réaliste ; un couple sous des guirlandes lumineuses danse lentement, se rapproche puis s'enlace.
  - Plan C : dessin ; la grand-mère du plan A, assise sur un banc fleuri, fait un signe de la main.
  - La référence garde le même personnage de A à C (visage, lunettes, cheveux, pull gris).
  - Aucun défaut visible sur les vignettes (mains, visages).
- **Débit** : 2 plans de 5 s toutes les ~14 min sur T4 x2, soit environ 7 min par plan unique.
  - Clip de 3 minutes (36 plans) : ~4 h 10 sans réutilisation.
  - Avec environ 24 plans uniques (refrains réutilisés) : ~2 h 50 d'animation.
  - Total estimé : environ 3 h 15, avec la copie des poids, les images clés, l'interpolation et le montage.
  - C'est dans l'objectif de moins de 4 h ; à confirmer en M5.
- **Clip de 30 s (M4)** : 6 plans uniques, soit 3 tours de 2 plans (~42 min), plus ~10 min de mise en route et de montage, soit **environ 55 min**.

## M2 : banc de paroles Ministral 3 8B (2026-12-06)

- **Modèle** : Ministral 3 8B Instruct (BF16 chargé en float16, réparti sur les deux T4 : 9,1 Go de pic sur chacune). Poids téléchargés depuis Hugging Face (cache non attaché à ce notebook). Chargement 149 s.
- **Vitesse** : 11,2 à 11,8 jetons/s. Paroles standard (~3 min) : 390 à 560 jetons, 33 à 48 s. Chanson pour enfant (courte) : 220 à 240 jetons, ~20 s.
- **Contrôles automatiques** : 4 sur 6 passent au premier essai. Échecs : « pas de refrain » (une seule section `[Verse]`) et « trop de vers longs » (18 vers de plus de 12 syllabes). En production, une proposition refusée est réécrite (3 essais).
- **Qualité** (lecture) : français correct et personnalisé (prénoms, jardin, tartes, train, chien), refrain répété à l'identique ; rimes faibles (taux 0,17 à 0,58), quelques maladresses (« Dance » en anglais, images incohérentes), un `---` parasite avant la première section.
- **À corriger** : transformers signale une expression régulière incorrecte dans le tokenizer de Ministral (« set `fix_mistral_regex=True` ») : à passer au chargement (`lyrics.py`), puis comparer.
- Comparaison avec le LM d'ACE-Step et avec Qwen3-8B (hébreu) : bancs suivants, dès qu'une T4 se libère.

## M2 : LM d'ACE-Step comparé à Ministral (2026-12-06)

Notebook `vocalia-dev-paroles-acestep` (v1), T4 x2, même banc que Ministral : 3 descriptions (anniversaire de Monique, mariage de Camille et Thomas, chanson pour Léo), 2 essais chacune, un seul essai par proposition (pas de réécriture).

- **Vitesse** : chargement 145 s ; 10 à 33 s par proposition, sauf une de 165 s (230 vers). 8,3 Go de pic sur une T4.
- **Contrôles automatiques** : **1 sur 6 passe** (Ministral : 4 sur 6). Échecs : pas de refrain (3), longueur hors limites (5 et 7 vers pour une chanson de 3 min, 230 vers, 36 vers pour une chanson courte).
- **Personnalisation** : les prénoms et les détails donnés sont presque toujours ignorés : « Monique » devient « Marianne et Gérard », Camille et Thomas deviennent « Claudia », « Titi » et « Pénus », Léo et ses dinosaures deviennent « Je suis l'Allemagne » ou « Haïti est un petit village » répété quatre fois.
- **Langue** : fautes (« travaille », « résigé ») et vers sans sens. Une chanson pour enfant contient un mot grossier (« On se couvre de merde… ») : inacceptable.
- **Décision** : Ministral reste le parolier (D19). Le LM d'ACE-Step garde seulement son rôle dans la génération musicale (codes audio).

## Paroles sur CPU : Ministral 3 8B en GGUF (2026-12-06)

Notebook `vocalia-dev-paroles-cpu` (v1), **sans GPU**, même banc que Ministral sur GPU (3 descriptions, 2 essais chacune). Code au commit `ec86c27`. Modèle : `mistralai/Ministral-3-8B-Instruct-2512-GGUF`, fichier Q4_K_M (5,2 Go), téléchargé depuis Hugging Face (pas encore de cache). Moteur : llama-cpp-python 0.3.38, roue CPU précompilée.

- **Démarrage** : session « running » dès la poussée, alors que les deux places GPU du compte étaient prises.
- **Chargement** : 80 s, installation de llama.cpp et téléchargement du GGUF compris ; ouverture du modèle 6,7 s à chaud (fichier déjà en mémoire, rechargement du test des fils).
- **Fils** : 3,30 jetons/s avec 4 fils, 2,47 avec 2. Retenu : 4.
- **Vitesse** : 3,35 à 3,40 jetons/s en écriture. La lecture des consignes prend 71 s au premier appel (environ 900 jetons avec le modèle de dialogue). Elle tombe à 15 à 17 s quand seule la description change, et à 0,3 s quand la description est la même, grâce au cache de préfixe de llama.cpp.
- **Durée par proposition** : 124 à 228 s pour une chanson standard (417 à 556 jetons), 66 à 91 s pour une chanson courte.
- **Contrôles automatiques** : **5 sur 6 passent** (version GPU : 4 sur 6). Seul échec : « trop de vers longs ».
- **Qualité, à la lecture** :
  - français comparable à la version GPU ; prénoms et détails repris (Monique, tartes, rock, petits-enfants ; Léo, T-Rex, camions de pompiers, doudou lapin) ;
  - refrains répétés mot pour mot ;
  - rimes faibles, comme sur GPU ;
  - une erreur factuelle (« vingt-sept automnes » pour 70 ans) et un mot déformé (« défait'ère »). La version GPU a aussi ses maladresses.
- **Temps attendu d'une demande** : environ 5 à 7 min, du clic aux paroles prêtes (8 min 13 s mesurées ensuite en production, ligne D20 du journal). Sur GPU, il faut 5 min **plus** l'attente d'une T4 (0 à 5 h mesurées, B5).

**Premier essai réel depuis le site** (2026-12-06, Worker déployé avec `LYRICS_CPU = "1"`, description de test : un départ à la retraite, pêche et vieux vélo ; création supprimée ensuite) :

- **Du clic aux paroles prêtes : 8 min 13 s** (09:20:38 → 09:28:51 UTC). Session Kaggle : 263 s. Le reste est le lancement par le Worker (alarme chaque minute), le démarrage de la session (~1 min 15 entre « running » et la première ligne du journal), l'enregistrement de la sortie et la lecture du résultat.
- **Chargement du GGUF depuis le cache monté** (`/kaggle/input`, gcsfuse) : 17,7 s pour ouvrir le modèle (26 s avec l'installation de llama.cpp). Première lecture des consignes : 67 s (71 s au banc, fichier local) : le mmap sur le montage n'est pas plus lent que la copie locale.
- **Écriture** : 233 s, deux essais (3,3 jetons/s, 4 fils). Le premier est refusé (« pas de refrain »), le second passe.
- **Défaut trouvé** : le second essai commençait par huit lignes « [Tune] *(guitare douce)* », et le refrain était entre astérisques. Les contrôles l'ont accepté, alors qu'ACE-Step aurait chanté ces indications. **Correctif** (`lyrics.strip_directions`, commit `ee48da3`, appliqué à toutes les réponses du parolier) : retire les astérisques, les parenthèses d'indications de jeu (« (bis) », « (guitare seule) », « x2 »), les lignes sans lettre et les balises inconnues sans vers. Il garde les parenthèses chantées (« (oh oh) »). Rejoué sur cette réponse : quatre sections propres, contrôles passés.
- **Estimation apprise** par le Worker pour `lyrics:cpu` : 444 s.

## Paroles sur CPU : mélange et hébreu (2026-12-06)

Même moteur que ci-dessus (Ministral 3 8B GGUF Q4_K_M, 4 fils), descriptions de test.

- **Quelques mots d'hébreu dans une chanson française** (`vocalia-dev-paroles-mix-cpu`, 2 descriptions × 2 essais) :
  - 92 à 232 s par proposition ;
  - 3 propositions sur 4 bonnes à la lecture : français correct, mots hébreux glissés au bon endroit, ח écrit « 'h » (graphie d'affichage ; ACE-Step reçoit « kh » via `pronounce.to_singing`, D18) ;
  - la 4e (Hanouka, essai 2) contenait des vers entiers en anglais, que les contrôles laissaient passer. **Correctif** (commit `1139f6c`) : contrôle `english_lines` (deux vers en anglais ou plus font refuser la proposition, sauf si l'anglais est la langue du mélange) et `bracket_lines` (strophes entre crochets).
- **Chansons entièrement en hébreu** (`vocalia-dev-paroles-he-cpu`, 3 descriptions × 2 essais) :
  - 2,7 jetons/s, comme la sonde française de cette même session (2,8, contre 3,4 dans la session du mélange) : l'écart vient de la machine, pas de la langue. Les propositions sont plus longues en hébreu (455 à 1 034 jetons contre ~300), soit 163 à 475 s par proposition ;
  - contrôles : 1 sur 6 au départ, presque toujours pour « trop de vers longs ». L'estimation des syllabes en hébreu (sans voyelles écrites) compte en moyenne **1,7 syllabe de trop par vers** (9 vers comptés à la main). Le seuil sur l'estimation passe donc de 12 à 14 en hébreu (commit `b70344f`). Rejoué : **4 sur 6** ;
  - à la lecture, l'hébreu est faible : accords de genre erronés, quelques mots inventés. Le Q4 sur CPU n'y est peut-être pas pour rien. Une comparaison avec Qwen3 sur GPU attend une T4 (M2, décision de l'hébreu à venir). En attendant, les chansons en hébreu restent possibles mais à relire.

## Hébreu : Qwen3 contre Ministral, jury à l'aveugle (2026-12-06)

- **Banc `vocalia-dev-paroles-he-qwen3-cpu`** (sans GPU) : Qwen3-8B GGUF Q4_K_M officiel, mêmes 3 descriptions × 2 essais que Ministral sur CPU.
  - 2,9 à 3,0 jetons/s, soit 152 à 454 s par proposition ; modèle téléchargé depuis Hugging Face (pas de cache).
  - Contrôles automatiques : **6 sur 6** (Ministral : 4 sur 6).
- **Jury à l'aveugle** : 9 juges (3 descriptions × 3 angles : grammaire et lexique, naturel de chanson, fidélité et traduction). Les 12 textes ont été rendus anonymes (A à D, ordre tiré au hasard), sans que les juges sachent quel modèle avait écrit quoi. Notes sur 10 :

| Modèle | Grammaire | Naturel | Fidélité et traduction | Meilleur texte | Utilisable tel quel |
|---|---|---|---|---|---|
| Ministral 3 8B (GGUF Q4_K_M) | 3,2 | 3,3 | 3,9 | 9 fois sur 9 | 0 sur 18 |
| Qwen3-8B (GGUF Q4_K_M) | 2,1 | 1,5 | 1,6 | 0 sur 9 | 0 sur 18 |

- **Lecture** :
  - Qwen3 passe mieux les contrôles automatiques, mais il écrit pire : vers très répétitifs, images absurdes. Les contrôles comptent la forme (structure, longueur des vers, alphabet), pas la langue.
  - Ministral fait des fautes de genre (« אתה » avec un verbe féminin), invente des mots, se trompe d'état construit.
  - **Les traductions françaises embellissent** : elles ajoutent les éléments demandés absents de l'hébreu et masquent des mots déplacés (« souffrance », « deuil », « ton oncle le scélérat » traduit « ton doudou lapin »). La mère, qui ne lit pas l'hébreu, croirait que la chanson dit ce qu'elle ne dit pas.
- **Conséquence** : Qwen3-8B écarté. Aucun modèle de 8 milliards de paramètres quantifié ne suffit pour une chanson entièrement en hébreu. Essai suivant : Gemma 4 26B-A4B (Apache 2.0, mélange d'experts, ~4 milliards de paramètres actifs, donc rapide sur CPU), banc `vocalia-dev-paroles-he-gemma4-cpu` lancé à 11:15 UTC, puis même jury.

## Hébreu : Gemma 4 contre Ministral, jury à l'aveugle (2026-12-06, D22)

- **Banc `vocalia-dev-paroles-he-gemma4-cpu`** (sans GPU) : Gemma 4 26B-A4B instruit, GGUF Q4_0 QAT officiel de Google (14,4 Go), mêmes 3 descriptions × 2 essais que Ministral et Qwen3 sur CPU, même température (0,8), réglages de Google pour le reste (top_p 0,95, top_k 64).
  - **4,7 à 4,9 jetons/s** (mélange d'experts : ~4 milliards de paramètres actifs par jeton). Ministral, dans son banc, en faisait 2,7.
  - Chanson de 3 min : 744 à 839 jetons, **170 à 235 s** d'écriture. Chanson courte : 352 à 382 jetons, 79 à 85 s.
  - Chargement 97 s (poids téléchargés depuis Hugging Face, pas de cache). La première lecture d'invite a pris 78 s (poids lus à la demande), les suivantes 0,2 à 13 s.
- **Jury à l'aveugle** : 9 juges (3 descriptions × 3 angles), comme pour Qwen3. Les 12 textes (6 Gemma, 6 Ministral) ont été rendus anonymes (A à D, ordre tiré au hasard). Notes sur 10 :

| Modèle | Grammaire | Naturel | Fidélité et traduction | Meilleur texte | Utilisable tel quel |
|---|---|---|---|---|---|
| Ministral 3 8B (GGUF Q4_K_M) | 2,3 | 1,8 | 2,2 | 0 sur 9 | 0 sur 18 |
| Gemma 4 26B-A4B (GGUF Q4_0 QAT) | **5,8** | **5,2** | **5,8** | **9 sur 9** | 2 sur 18 |

- **Lecture** :
  - Gemma écrit un hébreu nettement plus correct : genres et accords justes (« את מטפלת », « אתה » pour un garçon), tournures naturelles (« יום הולדת שמח », « עוגה חמה יוצאת מהתנור »). Les juges ne relèvent le plus souvent qu'un ou deux mots faux par texte (« מעתק », « ומשפר » pour « ומשתפר », « משאית אש », calque de l'anglais, au lieu de « כבאית »). Ils jugent ces textes « utilisables après une ou deux corrections ».
  - Les notes de Ministral sont plus basses qu'au jury précédent (3,2 / 3,3 / 3,9) : les juges notent par comparaison, et Gemma relève la barre.
  - **Défaut propre à Gemma : des mots dans une autre écriture**, dans 4 textes sur 6 : arabe « بكل » pour « בכל », coréen « 들이 » collé à « רץ », thaï « รถ », lettres latines dans un mot hébreu (« סמTOות », « סמingly »). Le texte devient impossible à chanter, et la traduction le masque. Les contrôles de l'époque ne le voyaient pas (6 sur 6 réussis).
  - **Les traductions françaises embellissent toujours** (« מעתק », mot sans ce sens, traduit « magiques » ; « עושה עובדות של פעם » traduit « choses incroyables »).
- **Correctifs** :
  - **Contrôle** : `lyricsmetrics.stray_words` refuse tout mot qui contient une lettre ni latine ni hébraïque, ou qui mélange lettres hébraïques et latines. Le texte est alors réécrit.
  - **Garde d'écriture** (`lyrics.ScriptGuard`) : un processeur de logits de llama.cpp, appliqué avant le tirage de chaque jeton. Il interdit tout jeton qui contient une lettre ni latine ni hébraïque. À la jonction de deux jetons sans espace, il interdit aussi le passage d'une écriture à l'autre, dans les deux sens : fragment latin après une lettre hébraïque (« סמingly »), suffixe hébreu après une lettre latine (« selfieים »). Les masques sont calculés une fois sur les 262 144 jetons du vocabulaire. Vérifié en local avec llama-cpp-python 0.3.38 et Gemma 4 E4B (même vocabulaire, GGUF Q4_0 officiel) : les scores reçus couvrent tout le vocabulaire dans l'ordre des identifiants (aucun écart de taille). Masques calculés en 1,2 à 1,9 s : 93 397 jetons interdits partout ; 57 773 interdits après une lettre hébraïque ; 438 interdits après une lettre latine. Revue du 2026-12-06 : `Llama.detokenize` rendait vides les 379 jetons de plus de 32 octets (presque tous en bengali, devanagari ou tamoul, que la garde laissait donc passer). Ils sont désormais relus en entier (`lyrics._piece`). Sommé d'écrire « merci » en arabe, en coréen, en thaï et en russe (température 0), le modèle écrit sans la garde de l'arabe (« شكراً »), du japonais et du chinois ; avec la garde, il n'écrit plus aucune lettre d'une autre écriture (transcription latine ou drapeau). Les caractères de mise en forme bidirectionnelle qu'il glisse alors autour d'un mot latin sont retirés à la lecture (`lyrics.INVISIBLE`).
  - **Traduction littérale** (`lyrics.translate_literal`) : le même modèle traduit les paroles après coup, vers par vers, sans connaître la demande, et marque « (?) » ce qu'il ne comprend pas. Banc `vocalia-dev-trad-gemma4-cpu` (CPU, Gemma 4, 12 textes des deux jurys) : 26 à 95 s par texte (8,3 jetons/s), 10 traductions sur 12 ont la forme attendue (une ligne en trop dans un texte, balises différentes dans un autre). Résultat du jury ci-dessous.
- **Jury de la traduction (2026-12-06)** : 2 angles (fidélité à l'hébreu ; utilité pour une mère qui ne lit pas l'hébreu) × 3 descriptions, à l'aveugle (X et Y tirés au hasard), sur les 10 textes traduits. Notes sur 10 :

| | Fidélité | Utilité | Ajouts ou embellissements | Problèmes masqués | Meilleure |
|---|---|---|---|---|---|
| Traduction littérale | **7,6** | **6,5** | **1,2** | **1,6** | **20 fois sur 20** |
| Traduction d'origine | 4,7 | 3,6 | 5,0 | 4,4 | 0 |

  - Sur les textes de Gemma (hébreu plus propre) : fidélité 8,3 contre 6,7. Sur ceux de Ministral (hébreu dégradé) : 6,9 contre 2,7 ; la traduction d'origine y réécrit la chanson (« ton oncle le scélérat… des yeux comme des pélicans » devient « ton doudou lapin, yeux bruns comme des noisettes »).
  - La littérale garde les vers absurdes et marque « (?) » les mots inexistants ou mêlés de lettres latines (סמTOות, ממעיילן). Ses défauts : un français lourd, quelques contresens (« myrte » pour שקמה, le sycomore), un prénom traduit (רבקה → « Rebecca »). Aucune des deux ne signale les fautes de genre ni un mot thaï isolé : elle aide à repérer les vers à refaire, sans suffire.
  - **Branchée en production** pour les chansons entièrement en hébreu : prénoms transcrits et non traduits (consigne ajoutée), balises remises telles que dans la source, second essai un peu plus libre si la forme ne colle pas. La traduction d'origine reste en secours : `meta.translation_kind` dit laquelle est montrée, le Worker la garde (`translationKind`) et le site ne dit « approximative » que pour celle d'origine (et pour les chansons d'avant D22).
- **Conséquence** (D22) : les chansons entièrement en hébreu sont écrites par Gemma 4 sur CPU (`LYRICS_CPU_HE_ENGINE = "gemma4-cpu"`), avec la garde d'écriture. Le reste garde Ministral.
- **Sessions CPU simultanées** : 5 en même temps sans refus (2026-12-06 à 12:05 UTC : un cache, quatre bancs). La limite de Kaggle est au moins de 5.
- **Première vraie demande en hébreu depuis le site** (2026-12-06, 13:08 UTC, description de test « anniversaire de Noa, 7 ans, chats et mer », chanson courte, Worker au commit `9f8241a`) : **paroles prêtes en 12 min du clic** (13:08 → 13:20), sans attente de machine.
  - Session : 306 s. Chargement de Gemma 57 s, écriture 171 s (404 jetons, 4,4 jetons/s, acceptée du premier coup), traduction littérale 74 s (acceptée du premier coup, 20 lignes sur 20).
  - Garde d'écriture : masques en 3,9 s, aucun mot dans une autre écriture. Contrôles réussis (16 vers, 10,1 syllabes en moyenne, refrain régulier, 100 % d'hébreu).
  - Hébreu correct dans l'ensemble, avec une faute d'accord (« חתול … תשכב » : le chat, masculin, avec un verbe au féminin) : **la traduction littérale marque justement ce vers « (?) »**. Elle traduit « נועה שלנו » par « Noa notre » (maladroit, mais fidèle). Prénom bien transcrit (Noa).
  - Estimation du site : 690 s (11 min 30) ; mesuré 12 min.
- **Musique de cette chanson en hébreu, sur CPU** (13:23 → 14:03 UTC, **39 min du clic à « prête »**) : session 2 202 s, une seule candidate. Musique 1 020 s, puis contrôles **604 s** (au lieu de ~180) et paroles synchronisées 319 s.
  - **Whisper pris dans une boucle** : sa transcription commence par « א » suivi de ~600 « ה », puis retrouve correctement le second couplet. Rappel 0,12, simple avertissement (le seuil de l'hébreu n'est pas calibré, `audio_qa.NON_BLOCKING_LANGS`). La boucle explique aussi la lenteur : Whisper génère jusqu'à sa limite de jetons.
  - La passe des mots horodatés (fenêtres de 30 s, sans `chunk_length_s`) entend 36 mots sur 73 (49 %) : le chant est en partie intelligible, et le rappel de 0,12 vient surtout de la boucle. Paroles synchronisées désactivées : seulement 8 mots datés.
  - Le site a annoncé une seconde musique à tort (session plus longue que 1,15 fois l'estimation, à cause des contrôles), alors qu'il n'y en avait qu'une.
  - **En cours** : correctif de la boucle de Whisper, mesuré sur cet enregistrement et sur trois chansons françaises.

## Chanson sur CPU : ACE-Step en float32 (2026-12-06, D21)

Notebook `vocalia-dev-chanson-cpu` (v1), **sans GPU**, chanson courte (60 s), paroles fournies (anniversaire, texte de test), 2 candidates, code au commit `86554a7`. ACE-Step choisit lui-même le float32 sur CPU (le bfloat16 y est émulé) ; DiT, LM 1.7B et Whisper sur les 4 processeurs (`torch.set_num_threads(4)`, 2 par défaut).

| Étape | Durée |
|---|---|
| Installation | 34 s |
| Copie locale des poids (10,1 Go) | 42 s |
| Chargement des modèles | 156 s |
| LM, phase 1 (métadonnées, une fois par appel) | 77 s |
| LM, phase 2 (codes audio, 300 par candidate) | **944 s** (≈ 470 s par candidate : la voie PyTorch d'ACE-Step traite les candidates l'une après l'autre) |
| Diffusion (8 étapes, 2 candidates) | 365 s (46 s par étape) |
| Décodage VAE (2 candidates) | **536 s** |
| Contrôles Whisper (2 candidates) | 280 s |
| Paroles synchronisées | 116 s |
| Encodage MP3 | 19 s |
| **Total dans le notebook** | **2 603 s (43 min)** |

- **Qualité mesurée** : les deux candidates passent les contrôles. Rappel Whisper 0,67 (retenue) et 0,42, silence 1,5 à 2,8 %, crête −1,1 à −1,7 dBFS. C'est dans la fourchette des chansons faites sur T4 (rappel 0,50 à 0,93). Paroles synchronisées : confiance 0,97, 12 vers sur 12 chantables.
- **Lecture** : environ 18 min par candidate (LM phase 2 470 s, diffusion 180 s, VAE 270 s, Whisper 140 s ; 19 min avec la phase 1 du LM, refaite à chaque appel) plus ~7 à 8 min fixes (installation, poids, chargement, phase 1, paroles synchronisées, MP3). D'où le choix d'**une candidate à la fois sur CPU** : la seconde n'est faite que si la première échoue aux contrôles (`song.generate_until_pass`). Attendu : ~27 min quand la première passe, ~45 min sinon.
- **Comparaison** : 8 min sur T4, mais 3 à 5 h d'attente de machine mesurées ce week-end (B5). Sur CPU, la session démarre tout de suite.
- **Décodage VAE** : sur CPU, ACE-Step décode par fenêtres de 256 trames latentes avec 64 trames de recouvrement de chaque côté. Il n'en garde que 128 par fenêtre, soit 1,94 à 1,99 fois le calcul utile (calculé avec les bornes de `vae_decode_chunks`, pour 60 à 240 s). Fenêtres de 512 sur CPU (`song.CPU_VAE_CHUNK`) : 1,26 à 1,32 fois, environ un tiers de décodage en moins attendu, à mesurer. 1024 aurait gagné 0,2 de plus pour deux fois la mémoire de travail : écarté après l'incident ci-dessous. Le pic de mémoire vive est désormais noté (`meta.cpu.ram_pic_gio_musique` et `ram_pic_gio`).
- **Premier essai depuis le site : session tuée faute de mémoire vive** (2026-12-06, chanson courte de test, Worker avec `SONG_CPU = "courte"`, code au commit `1391b3e`). La session Kaggle a démarré tout de suite, sans file d'attente.
  - Installation 35 s, poids 48 s, chargement des modèles 201 s.
  - **Une seule candidate**, contrôles réussis, donc pas de seconde : musique en 994 s, dont LM 537 s (phase 1 : 100 s, phase 2 : 437 s), diffusion 184 s (23 s par étape) et VAE 256 s. Contrôles : 207 s, chargement de Whisper compris.
  - Puis **« Killed » pendant les paroles synchronisées**, 25 min après le départ. Whisper y garde toutes ses attentions (environ 2,9 Go par fenêtre en float16, le double en float32), alors que le DiT, le LM, l'encodeur de texte et le VAE d'ACE-Step (environ 20 Go en float32) étaient encore chargés. Le banc, lui, était passé de justesse.
  - **Correctifs** : ACE-Step est libéré (`acestep_env.release`) dès que la musique est faite, avant les paroles synchronisées. Whisper est libéré avant une seconde candidate éventuelle, puis rechargé. Fenêtres VAE de 512 au lieu de 1024.
  - **Second essai (« Réessayer », code au commit `ac09a68`) : réussi.**
    - **28 min 47 s** du clic à « prête » (10:56:58 → 11:25:45 UTC), sans attente de machine. Session : 1 644 s.
    - Une seule candidate, réussie du premier coup : musique 1 056 s, dont LM 654 s (phase 1 : 102 s, phase 2 : 553 s), diffusion 188 s et VAE 195 s (256 s avant avec des fenêtres de 256, soit −24 %). Contrôles : 182 s, paroles synchronisées : 168 s.
    - **Pic de mémoire vive : 25,3 Gio**, atteint pendant la musique et les contrôles, sur environ 29 Gio disponibles. Après libération d'ACE-Step, les paroles synchronisées restent en dessous.
    - **Qualité** : rappel Whisper 0,94 (WER 0,17), silence 4,7 %, crête −1,3 dBFS ; paroles synchronisées 8 vers sur 8, confiance 0,93.
    - Estimation apprise par le Worker pour `song:courte:cpu` : 1 770 s. La création de test a été supprimée ensuite.
- **Chanson standard (3 min) sur CPU** : banc `vocalia-dev-chanson-cpu` (v3, 11:28 UTC, une candidate à la fois) : **échec au bout de 43 min**, non pas faute de calcul mais à cause d'un délai d'ACE-Step.
  - Installation 32 s, poids 42 s, chargement 148 s.
  - LM, phase 1 : 89 s. LM, phase 2 : **1 694 s pour 900 codes** (1,88 s par code, comme pour 1 min : la phase 2 est proportionnelle à la durée).
  - Diffusion : encore en cours après 573 s quand ACE-Step l'a arrêtée (« Music generation timed out after 600 seconds »). Ce délai (`ACESTEP_GENERATION_TIMEOUT`, 600 s par défaut) est prévu pour repérer un GPU bloqué. Pour une chanson courte, la diffusion prend 184 à 215 s.
  - **Correctif** : délai porté à 3 h sur CPU (`song.cpu_setup`, `CPU_GENERATION_TIMEOUT_S`). Sur CPU, le délai de la session Kaggle sert de garde-fou. Banc relancé (v4, 12:17 UTC).
  - **v4 réussie** (12:17 → 13:17 UTC) : **3 657 s (61 min) de session**, une seule candidate, réussie du premier coup : **rappel Whisper 0,88**.
    - Installation 32 s, poids 48 s, chargement 128 s.
    - Musique 2 623 s : LM phase 2 1 325 s (900 codes, 1,47 s par code), diffusion et VAE 1 188 s, dont VAE 544 s.
    - Contrôles 444 s, paroles synchronisées 350 s, MP3 30 s. Pic de mémoire vive : 25,7 Gio.
    - Avec une seconde candidate : ~6 700 s attendues (musique et contrôles refaits), soit 1,84 fois une candidate, ce que le Worker prévoit déjà (1,85).
  - **Comparaison** : sur T4, ~14 min de calcul, mais des attentes de machine de 3 h 05, 4 h 55, plus de 4 h 30 et plus de 7 h mesurées ce week-end (B5). **Décision : chansons standard sur CPU aussi** (D21, `SONG_CPU = "courte,standard"`), environ 65 min du clic à la chanson quand la première candidate passe.
- **Première chanson standard sur CPU depuis le site** (création de test wzwashjqhb, description technique sans contenu personnel, variété, voix de femme, 3 min ; parcours complet par l'API du site, 2026-12-06) :
  - Demande à 14:21:35 UTC ; paroles prêtes à 14:28:08 (**6 min 32 s**, estimation affichée 7 min 24 s) ; musique demandée aussitôt, session CPU démarrée en 9 s ; **chanson prête à 15:48:07, soit 86 min 32 s du clic à la chanson** (80 min pour la musique, contre 63 min estimées).
  - Session de 4 717 s : installation 36 s, poids 32 s, chargement 168 s, musique 3 366 s, contrôles 600 s, paroles synchronisées 478 s, MP3 31 s. Une seule candidate, réussie du premier coup (rappel 0,88).
  - **Écart dû à la phase 2 du LM** : 2 009 s pour 900 codes (2,23 s par code), contre 1 325 s au banc v4 de midi et 1 694 s au banc v3 : d'une machine Kaggle sans GPU à l'autre, cette phase varie de ±25 %. Phase 1 115 s (89 s au banc), diffusion 625 s et VAE 578 s (comme au banc).
  - **Défaut d'affichage trouvé** : passé 1,15 fois l'estimation, le Worker supposait une seconde candidate et le site annonçait « Vocalia … refait la musique si besoin » avec une attente allongée, alors qu'il n'y en avait qu'une. Corrigé par l'avancement envoyé par le notebook (voir plus bas). L'estimation apprise est passée de 3 800 à 4 190 s.
- **Avancement des chansons envoyé par le notebook** (correctif du défaut ci-dessus, 2026-12-06) : le notebook d'une chanson envoie au Worker le début de chaque étape (musique de la candidate n, contrôles, paroles synchronisées, MP3), sur un lien signé, sans aucun contenu. Une seconde candidate n'est annoncée que si elle a commencé ; sa durée prévue tient compte de la musique de la première sur la même machine (cas wzwashjqhb : 8 616 s prévues pour ~8 737 s réelles, au lieu de 7 030). Après la musique, le reste vient de la part mesurée des étapes restantes (26 % de l'estimation au début des contrôles, 11 % au début des paroles synchronisées, 1 % au MP3) ; une étape qui dure trop est annoncée « en retard », jamais comme une musique refaite. Le site dit où en est la chanson (« Musique composée, Vocalia vérifie que les paroles s'entendent bien »). Une chanson supprimée pendant son calcul s'arrête au début de l'étape suivante (la musique d'une candidate, elle, ne s'interrompt pas). Worker injoignable : ~2 s de plus par chanson au total, envois refaits après 2 s puis 15 s. Workflow d'implémentation, trois relectures adversariales (5 défauts reproduits puis corrigés), 180 tests du Worker et 465 du pipeline.
- **Chanson courte sans la phase 2 du LM** (banc `vocalia-dev-chanson-cpu-nolm`, `thinking=False`, 2 candidates gardées pour comparer) : 475 à 498 s par candidate au lieu de ~1 000. ACE-Step garde la phase 1 (métadonnées, 65 à 74 s) mais pas les codes audio ; diffusion 203 à 215 s, VAE 178 à 180 s.
  - **Qualité moindre** : rappel Whisper 0,37 (réussie de justesse, seuil 0,35) et 0,29 (refusée), contre 0,42 à 0,94 avec la phase 2. Paroles synchronisées : confiance 0,82 contre 0,93 à 0,97.
  - **Non retenu** : le temps gagné serait perdu en secondes candidates, et le chant est moins intelligible. Pic de mémoire vive : 25,5 Gio.
- **LM d'ACE-Step quantifié en int8 sur CPU** (`torch.ao.quantization.quantize_dynamic` sur ses 197 couches linéaires, 40 s ; option de banc `lm_quant`) : phase 2 environ 2,3 fois plus rapide (186 à 219 s par minute de musique au lieu de 434 à 438 s).
  - Premier banc (2 candidates) : rappel Whisper 0,20 et 0,30, refusées toutes les deux.
  - **Banc apparié** (`vocalia-dev-chanson-cpu-q8` v2 contre `vocalia-dev-chanson-cpu-f32` v1, mêmes paroles, mêmes réglages, mêmes graines 20261206 à 20261208, chanson courte) :

| Graine | float32 : rappel | int8 : rappel |
|---|---|---|
| 20261206 | 0,80 (réussie) | 0,11 (refusée) |
| 20261207 | 1,00 (réussie) | 0,33 (refusée) |
| 20261208 | 0,61 (réussie) | 0,29 (refusée) |

  - **Écarté** : 0 réussite sur 5 en int8 contre 3 sur 3 en float32. Le temps gagné (~4 min par candidate) serait perdu en secondes candidates, et le chant n'est plus intelligible. En float32, une candidate d'une minute prend ici 850 à 865 s (14 min).
- **LM 0.6B d'ACE-Step au lieu du 1.7B, sur CPU** (MIT, libre d'accès, `acestep_env.EXTRA_LMS`, option de banc `lm_model`) : banc apparié `vocalia-dev-chanson-cpu-lm06` v1 contre `vocalia-dev-chanson-cpu-f32` v1, mêmes paroles, mêmes réglages, mêmes graines.

| Graine | 1.7B : rappel | 0.6B : rappel |
|---|---|---|
| 20261206 | 0,80 | **1,00** |
| 20261207 | 1,00 | **1,00** |
| 20261208 | 0,61 | **0,83** |

  - Toutes réussies. Phase 1 du LM 34 à 38 s au lieu de 72 à 87 s, phase 2 199 à 206 s au lieu de 434 à 438 s : **~600 s par candidate d'une minute au lieu de ~855 s (−30 %)**. Diffusion et VAE inchangés. Paroles synchronisées : confiance 1,0 des deux côtés.
  - Trois graines ne suffisent pas, et le rappel ne mesure que l'intelligibilité, pas la musicalité (le LM écrit le plan de la musique). Bancs élargis lancés à 14:15 UTC : 3 graines de plus pour chaque LM (pop, voix d'homme), et une chanson de 3 min avec le 0.6B pour mesurer le temps.
  - **Second banc apparié** (v2, 14:15 → 15:21 UTC ; pop, voix d'homme, autres paroles d'anniversaire, graines 20261209 à 20261211) :

| Graine | 1.7B : rappel, durée de la candidate | 0.6B : rappel, durée de la candidate |
|---|---|---|
| 20261209 | 0,94, 873 s | 0,92, 618 s |
| 20261210 | 0,99, 924 s | 0,71, 651 s |
| 20261211 | 0,91, 888 s | 0,82, 612 s |

  - Toutes réussies (seuil 0,35). Cette fois, le 1.7B est mieux entendu sur les trois graines. **Sur les 6 graines : 6 réussites sur 6 de chaque côté, rappel moyen 0,874 (1.7B) contre 0,880 (0.6B)** : pas de différence d'intelligibilité, l'écart entre graines domine. Temps : 612 à 651 s contre 873 à 924 s par candidate (−30 %), LM phase 1 33 à 42 s contre 68 à 77 s, phase 2 204 à 227 s contre 396 à 432 s. Paroles synchronisées : confiance 0,82 (0.6B) contre 0,95.
  - **Chanson de 3 min avec le 0.6B** (`vocalia-dev-chanson-cpu-lm06s`, mêmes paroles que la v4 du 1.7B, autre graine) : **réussie du premier coup, rappel 0,95**, 3 442 s de session (57 min) contre 3 657 s. Musique 2 140 s contre 2 623 s (−18 %) : LM phase 2 869 s contre 1 325 s pour 900 codes (0,97 s par code contre 1,47), diffusion et VAE 1 192 s contre 1 188 s. Le gain total est plus faible parce que les contrôles (566 s contre 444 s) et les paroles synchronisées (494 s contre 350 s ; confiance 0,89) ont pris plus de temps cette fois.
  - **Cache des poids du 0.6B** : notebook `vocalia-poids-chanson-lm06` (groupe `acestep_lm06`, sans GPU) : 1,37 Go, empreinte SHA-256 vérifiée, téléchargé en 10,7 s. Réglage `SONG_CPU_LM` du Worker prêt, désactivé.
  - **Troisième banc apparié** (v3, 15:23 → 16:21 UTC ; ballade, duo, paroles du premier banc, graines 20261212 à 20261214) :

| Graine | 1.7B : rappel, durée de la candidate | 0.6B : rappel, durée de la candidate |
|---|---|---|
| 20261212 | 1,00, 835 s | 0,86, 604 s |
| 20261213 | 0,71, 862 s | 0,98, 603 s |
| 20261214 | 0,61, 861 s | 0,92, 626 s |

  - **Sur les 9 graines (trois styles, deux jeux de paroles, trois voix) : 9 réussites sur 9 de chaque côté, rappel moyen 0,840 (1.7B) contre 0,892 (0.6B)**, et 603 à 651 s par candidate d'une minute contre 835 à 924 s (−29 %). Le 0.6B gagne 5 paires sur 9 en rappel : aucune perte d'intelligibilité.
  - Reste à juger la musicalité, que le rappel ne mesure pas : évaluation automatique en cours (score esthétique d'un modèle ouvert, mesures de rythme, de tonalité et de structure) sur les 18 candidates gardées.

## Caches de poids (sessions sans GPU, hors quota GPU)

Chaque cache est la sortie d'un notebook sans GPU, montée ensuite en entrée (`kernel_sources`) des notebooks de génération. Téléchargement depuis Hugging Face à ~300-400 Mo/s ; l'enregistrement de la sortie par Kaggle prend ensuite quelques minutes.

| Date | Notebook | Contenu | Taille | Téléchargement | Durée totale (avec enregistrement) |
|---|---|---|---|---|---|
| 2026-12-05 | vocalia-poids-chanson | ACE-Step 1.5 (DiT turbo, LM 1.7B, encodeurs) + Whisper large-v3-turbo | 11,7 Go | ~40 s | ~7 min |
| 2026-12-05 | vocalia-poids-paroles | Ministral 3 8B Instruct BF16 | 16,8 Go | — | terminé à 21:13 UTC |
| 2026-12-05 | vocalia-poids-video-haut | Wan 2.2 I2V A14B « bruit fort » GGUF Q4_K_M + LoRA lightx2v 4 étapes + umt5-xxl fp8 | 17,6 Go | 60 s | ~5 min |
| 2026-12-05 | vocalia-poids-video-bas | Wan 2.2 I2V A14B « bruit faible » GGUF Q4_K_M + LoRA lightx2v + VAE Wan 2.1 | 11,1 Go | 32 s | ~5 min |
| 2026-12-05 | vocalia-poids-images | FLUX.2 [klein] 4B + Qwen3-4B + VAE FLUX.2 (format ComfyUI) | 16,1 Go | 44 s | ~12 min |
| 2026-12-05 | vocalia-poids-qwen3 | Qwen3-8B (bf16, candidat pour les chansons entièrement en hébreu) | 16,4 Go | 42 s | ~12 min (22:23 → 22:35 UTC) |
| 2026-12-06 | vocalia-poids-clip-outils | Whisper large-v3-turbo, RIFE 4.25 et 4.26, FILM (fp16), beat_this final0, realesr-animevideov3 ; 5 empreintes SHA-256 vérifiées au téléchargement | ~1,8 Go (estimé) | 10 s | ~4 min (04:51 → 04:54 UTC, démarrage immédiat) |
| 2026-12-06 | vocalia-poids-paroles-gguf | Ministral 3 8B Instruct GGUF Q4_K_M officiel (révision `0102285`, empreinte SHA-256 vérifiée) pour les paroles sur CPU (D20) | 5,2 Go | 14 s | ~12 min (08:56 → 09:08 UTC, démarrage immédiat) |
| 2026-12-06 | vocalia-poids-paroles-gemma4 | Gemma 4 26B-A4B instruit, GGUF Q4_0 QAT officiel (révision `d1c082b`, empreinte SHA-256 vérifiée) pour les chansons entièrement en hébreu (D22) | 14,4 Go | 101 s | ~20 min (12:01 → 12:21 UTC, démarrage immédiat) |

## Environnement Kaggle mesuré (2026-12-05, sonde v1)

- GPU : 2 × Tesla T4, 15 360 Mio chacune, capacité 7.5, pilote 580.178.04. Le T4 x2 est décompté comme une seule session (0,01 h pour ~40 s).
- CPU : 4 cœurs ; RAM : 31 Go ; `/kaggle/working` : 21 Go ; `/tmp` : 2,7 To libres (disque de travail éphémère).
- Python 3.13.16 ; torch 2.11.0+cu130 ; transformers 5.20.2 ; diffusers 0.42.0 ; accelerate 1.15.0 ; huggingface_hub 1.33.0 ; librosa 0.11.0 ; triton 3.6.0 ; ffmpeg 6.1.1. Absents : vllm, bitsandbytes, xformers, flash_attn.
- `torch.cuda.is_bf16_supported()` répond `True` sur T4 (émulation) : ne pas s'y fier, tester la capacité de calcul (≥ 8.0) comme le fait ACE-Step.
- Réseau : Hugging Face à ~308 Mo/s (1,19 Go en 3,9 s), `git clone` GitHub OK, `pip install` OK.
- Délai de démarrage : ~20 s de file d'attente avant le passage en « running ».

## Session CPU Kaggle mesurée (2026-12-06, sonde `vocalia-dev-sonde-cpu`, sans GPU)

But : savoir si une partie du travail peut éviter la file d'attente des T4 (B5).

- **Démarrage** : poussée à 08:07:04 UTC, « running » à 08:07:12, alors que les deux places GPU du compte étaient prises (une en cours, une en file). La limite « 2 sessions » de Kaggle ne compte que les sessions GPU.
- **Machine** : 4 processeurs logiques (torch n'utilise que 2 fils, donc 2 cœurs physiques probables), Intel Xeon 2,20 GHz, AVX2 et FMA, ni AVX-512 ni bf16 natif ; 31,3 Go de RAM ; `/kaggle/working` 20 Go.
- **Débit** : multiplication de matrices 2048 × 2048 à 129 GFLOPS en float32, 0,3 GFLOPS en bfloat16 (émulé : à éviter absolument sur CPU).
- **llama.cpp** : la roue précompilée `llama-cpp-python` 0.3.38 (CPU, 33 Mo) s'installe en 3,6 s depuis l'index de son auteur.
- Durée totale 766 s, presque entièrement le test bfloat16 (sans lui : moins d'une minute).

## Worker Cloudflare mesuré en production (2026-12-05)

- **Import d'un fichier de 30 Mo** (WAV synthétique de 170 s, aucun contenu personnel ; supprimé après le test) depuis le conteneur de développement, par le relais Pages : envoi accepté en 3,5 s puis 4,2 s (deux essais). Pas de dépassement du temps CPU du plan gratuit : le Worker transmet le flux au Durable Object `Files` sans le garder en mémoire.
- **Relecture** : requête `Range` de 1 Mo → 206 avec le bon `content-range` et un contenu identique ; téléchargement complet → 200, 29 988 078 octets identiques au fichier envoyé, en 0,46 s, avec le nom « Test-technique.wav ».
- **Suppression** : la chanson passe à la corbeille, et son Durable Object est vidé au nettoyage suivant.
- **Bug trouvé grâce aux journaux du Worker (`wrangler tail`, 21:45 UTC)** : chaque appel du Worker à l'API Kaggle échouait en production avec « Illegal invocation » : le client gardait `fetch` comme méthode de l'objet, ce que le moteur de Cloudflare refuse (Node l'accepte, d'où des tests verts). Conséquence : quota jamais affiché, et aucun job n'aurait pu partir. Corrigé (`worker/src/kaggle.js`) et couvert par un test qui reproduit la contrainte (`worker/test/kaggle.test.mjs`).

## Résumé de la session du 5 au 6 décembre 2026 (mis à jour au fil de l'eau)

- **Jalons terminés** :
  - M0 socle ;
  - M1 chanson sur T4 (correctif des NaN en float16, copie locale des poids) ;
  - M3 un plan vidéo, puis deux en parallèle ;
  - M6 Worker déployé : mot de passe, file, API Kaggle, relais des fichiers, cron, tests ;
  - M7 site déployé : toutes les pages de la section 1, application installable.
- **Jalons commencés** :
  - M2 : Ministral reste le parolier. Le LM d'ACE-Step est écarté (D19, 1 proposition sur 6 passe les contrôles). Depuis D20, les paroles sont écrites sur CPU (GGUF Q4_K_M, llama.cpp ; 5 sur 6 au banc) sans attendre de T4. Mélange de langues sur CPU : 3 bons sur 4, le défaut restant (vers en anglais) est maintenant refusé. Hébreu complet sur CPU : 4 sur 6 après correction du compte des syllabes, mais hébreu faible à la lecture ; le banc Qwen3 sur GPU, pour comparer, attend une T4.
  - M4 : le pipeline de clip est écrit et testé sur CPU (420 tests du pipeline, quatre revues adversariales). Le premier clip de 30 s attend une T4 depuis 06:04 UTC (plus de 7 h à 13:08). Il tourne sur la version fc10ba3, sans les correctifs 2a5d0d6 à 272b694, qui portent sur des cas rares.
  - M8 : historique git vérifié, README mis à jour.
- **Chansons sur CPU (D21)** : courtes en production depuis le matin ; **standard aussi depuis 13:30 UTC** (`SONG_CPU = "courte,standard"`), après la mesure de 3 min sur CPU (61 min de session, rappel 0,88). LM d'ACE-Step en int8 écarté (0 réussite sur 5). Première chanson de test tuée faute de mémoire vive, corrigé (ACE-Step libéré avant les paroles synchronisées). Second essai : **28 min 47 s du clic à « prête »**, sans attente de machine, rappel Whisper 0,94.
- **Hébreu complet (D22)** : Gemma 4 26B-A4B sur CPU remplace Ministral pour les chansons entièrement en hébreu : meilleur texte 9 fois sur 9 au jury à l'aveugle, notes ~5,6 sur 10 contre ~2,1, et 4,7 jetons/s. Ses mots dans une autre écriture (arabe, coréen, thaï) sont empêchés par une garde d'écriture pendant la génération, et refusés par les contrôles. La traduction française montrée est désormais une traduction littérale faite après coup (meilleure 20 fois sur 20 au jury à l'aveugle).
- **Déployé à 13:05 UTC** (Worker et site, commit 9f8241a, après deux revues adversariales) : D22 et la traduction littérale en production. Première vraie demande en hébreu lancée depuis le site à 13:08 UTC (description de test, chanson courte).
- **Prononciation du ח** : le banc `pron_bench` a tranché pour la graphie chantée « kh » (D18) ; « r », la valeur provisoire, était la pire. Écoute de Jonathan facultative.
- **Mesures clés** :
  - paroles sur CPU en ~8 min du clic au résultat ;
  - chanson courte en ~8 min sur T4 une fois la machine obtenue, **29 min sur CPU du clic au résultat**, sans attente ;
  - un plan animé de 5 s en 849 s, deux en parallèle en 823 s ;
  - clip de 3 min estimé à ~3 h 15.
- **GPU consommé** : 2,55 h sur 30 h cette semaine (relevé à 10:13 UTC le 6).
- **Fabrication des clips** : fermée sur le site (`CLIPS_READY = "0"`) tant que le premier clip réel n'est pas validé. Les demandes de clip restent gardées en file.
- **Problèmes ouverts** :
  - attentes de 3 h à près de 5 h avant qu'une T4 démarre (B5) ; atténuées pour les paroles et les chansons courtes, désormais sur CPU (D20, D21) ;
  - session fantôme (B4) ;
  - chanson standard de test du site : sa musique attend une T4 depuis 08:36 UTC (plus de 4 h 30 à 13:08) ; les suivantes passent sur CPU.
- **Pause du 2026-12-06 vers 17:00 UTC** (demandée par Jonathan, quota de Claude épuisé). Tout le code est commité, poussé et déployé (Worker et site, avancement des chansons compris). En cours ou à reprendre :
  - **LM 0.6B pour les chansons sur CPU** : 9 réussites sur 9 de chaque côté, même intelligibilité, −29 % de temps ; cache `vocalia-poids-chanson-lm06` prêt, réglage `SONG_CPU_LM` désactivé. Il reste à juger la musicalité (évaluation automatique Audiobox Aesthetics, licence CC-BY 4.0, et mesures de rythme et de structure, interrompue avant sa conclusion), puis décider.
  - **Boucle de Whisper sur l'hébreu chanté** : piste trouvée, pas encore appliquée. Interdire la répétition de 8 mots (`no_repeat_ngram_size=8`) supprime la boucle (rappel 0,12 → 0,51 sur la chanson en hébreu) sans changer le français ; le décodage glouton est deux fois plus rapide mais perd des mots sur un morceau français.
  - **Chanson courte de test f6amuua2kk** lancée depuis le site à 16:48 UTC, pour vérifier l'avancement en production (étapes affichées).
  - Clip M4 (`vocalia-dev-clip`) et chanson de 3 min de test sur GPU toujours en attente d'une T4.
- **Prochaine étape** :
  1. analyser le clip M4 (contrôles, planches de vignettes, temps) ;
  2. première vraie chanson standard sur CPU depuis le site (temps du clic à la chanson) ;
  3. tester un clip depuis le site, puis ouvrir les clips ;
  4. M5 (clip de 3 min) ;
  5. hébreu : faire chanter la demande de test (musique sur CPU, prononciation) ;
  6. surveiller la qualité des paroles sur CPU sur les premières vraies demandes.
