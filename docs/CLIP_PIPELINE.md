# Vocalia : document de conception du pipeline de clip

- Version 2, 2026-12-06 (version 1 du 2026-12-05 relue et corrigée : chaque critique a été revérifiée dans le code, la documentation ou par un essai local ; les vérifications nouvelles sont en 6.7). Document de conception versé au dépôt le 2026-12-06, après l'écriture du pipeline. Les chemins `scratchpad/…` désignent les prototypes et bancs de la session de recherche : ils ne sont pas conservés, le code du dépôt (`kaggle/pipeline/`, `worker/src/`) fait foi.
- Les numéros de ligne cités pour le dépôt sont ceux du 2026-12-06 (travail en cours non commité) : ils bougent, le nom de la fonction citée fait foi.
- Destinataire : le développeur qui écrira `kaggle/pipeline/clip.py` et les modules associés (jalons M4 et M5), puis les retouches du Worker.
- Sources : CLAUDE.md (sections 2, 3, 5), le code du dépôt (`worker/src/engine.js`, `kaggle/pipeline/*.py`, `site/js/app.js`), six rapports de recherche (interpolation, agrandissement, rythme et karaoké, storyboard, montage, budget), et quelques essais complémentaires faits pour ce document (signalés « essai du 2026-12-05 »).

Marqueurs utilisés dans tout le document :

| Marqueur | Sens |
|---|---|
| **[C]** | Confirmé par lecture du code ou de la documentation (source donnée) |
| **[M]** | Mesuré en local (CPU 4 cœurs, ffmpeg 6.1.1, Python 3.13, torch 2.11 CPU), sans GPU |
| **[E]** | Estimé (calcul, extrapolation). À remplacer par une mesure Kaggle |
| **[V]** | À vérifier sur Kaggle avant de s'y fier |

---

## 0. Décisions en bref

| Sujet | Décision | Repli |
|---|---|---|
| Découpage temporel | Calculé par Python (programmation dynamique sur la grille des temps), jamais par le LLM. Créneaux de 2,5 à 5,0 s, cible 4,5 s | Découpe régulière sans étirement |
| Rythme | beat_this `final0` (MIT) sur GPU, contrôlé par le BPM d'ACE-Step | librosa `beat_track` avec tempo imposé |
| Vers et sections | Réutiliser `kaggle/pipeline/lyricsync.py` (déjà écrit dans le dépôt, non commité au 2026-12-06) : `transcribe_words` (fenêtres Whisper de 30 s, pas de 25 s) + `align_lyrics` / `locate_words` pour des paroles connues, `transcribe_import` pour un import. LRC natif d'ACE-Step en option | Nouveauté spectrale (Foote) ; sinon répartition proportionnelle |
| Découpage du job | Deux notebooks enchaînés par le Worker : phase 1 « images » (analyse, storyboard, images clés, ~25 à 35 min), phase 2 « animation » (Wan, RIFE, montage). Le site montre les images clés entre les deux (voir 1.6) | Un seul notebook qui enchaîne tout si le second démarrage coûte trop ou si le montage de la sortie de la phase 1 échoue (mesure M4) |
| Karaoké | Incrusté (ASS, libass). Activé seulement si les contrôles d'alignement passent ; désactivé par défaut pour un import, sauf si la mère donne les paroles. Quand il est actif, deux MP4 : avec et sans paroles | Pas de sous-titres plutôt qu'un décalage, avec un message doux sur le site |
| Storyboard | Ministral 3 8B (déjà en cache) : 1 appel « bible » + 1 appel par section unique, JSON validé, 2 réparations, plan de secours déterministe. Python assemble les prompts | Plan d'ambiance du lieu sans personnage |
| Cohérence visuelle | Fiches de référence FLUX (corps, visage, lieu), 3 références au plus par image clé, désignées par leur position (« image 1 ») | Prompt sans référence |
| Images clés | FLUX.2 [klein] 4B (Apache 2.0), 4 étapes, 1248x720 ou 720x1248, une candidate (v1) | Nouvelle graine, puis prompt réduit |
| Animation | Wan 2.2 I2V A14B GGUF Q4_K_M + LoRA lightx2v 4 étapes (v1 ou 1022 selon le banc M3), 832x480 ou 480x832, longueur utile (4n+1 ≤ 81 images). Image clé réduite en Lanczos à la taille Wan avant `LoadImage` | Nouvelle graine, puis réutilisation d'un plan voisin avec variation, dans les plafonds de 2.3 (jamais de zoom sur image fixe) |
| Ordonnancement | « Un expert par GPU » : GPU 0 = expert bruit fort (encodage VAE + pas 1-2), GPU 1 = expert bruit faible (pas 3-4 + décodage VAE tuilé + RIFE). Passage par fichiers (SaveLatent / SaveConditioning) | Deux serveurs indépendants, plans complets groupés par expert |
| Encodage des plans | Démultiplexeur image2 (`-framerate 32 -i <préfixe>_%05d_.png`), nombre d'images vérifié à l'égalité stricte | — (le démultiplexeur concat donne 162 images au lieu de 161 à 32 i/s, 6.7) |
| Interpolation | Nœuds natifs ComfyUI v0.47.3 `FrameInterpolationModelLoader` + `FrameInterpolate`, RIFE 4.25, ×2 : 16 → 32 i/s, dans le graphe du GPU 1 | FILM (plans à grands mouvements) ; ffmpeg `minterpolate` sur CPU ; sinon 16 i/s |
| Agrandissement | Lanczos (recadrage 2,5 %) vers 1280x720 / 720x1280 + CAS 0,4 sur la luma, dans l'encodage final. Aucun GPU | Option désactivée : realesr-animevideov3 à 50 % pour « dessin animé » |
| Réutilisation | Refrains 2 et suivants : mêmes plans que le refrain 1, variations miroir / recadrage fixe / fenêtre de fin | Plus de réutilisation si le temps manque |
| Montage | Une seule commande ffmpeg : trim, variation, mise à l'échelle 601→709, concat, `xfade` 0,5 s aux changements de section, fondu de sortie, styles déterministes, CAS, ASS. H.264 High, CRF 20 plafonné pour rester sous 60 Mo, audio copié s'il est en AAC sinon AAC 192 k une seule fois | Coupes franches seulement ; 480p pour les imports longs |
| Budget | ~1,5 h pour 1 min, ~3,4 h pour 3 min de sessions cumulées (profil central, ajouts de la version 2 compris, à mesurer, 4.3). Échéance `deadline_s = min(TIMEOUTS.clip, 1,5 × estimation + 30 min, 9 h)` ; réserve de quota de 2 h pour les chansons | Leviers chiffrés en 4.6 |
| Reprise | Échéance interne, sauvegarde plan par plan, sortie propre `partial` (aussi après une exception si au moins un plan est fait), notebook de suite qui monte la sortie du premier ; « Réessayer » reprend au lieu de tout refaire | Liens signés du Worker (obligatoires pour une version en ERROR) |

---

## 1. Vue d'ensemble

### 1.1 Le job « clip » en une page

```
Worker (createClip) ── params ──► phase 1 : notebook vocalia-v-<id> (T4 x2, mode batch, internet)
                                   │
 E0  démarrage : installation ComfyUI (avant tout import de torch), code du dépôt, chanson (montée ou lien
     signé) convertie en WAV, sonde ffmpeg et paquets
 E1  analyse audio (GPU) : Whisper par mot, beat_this, alignement des paroles, sections, décision karaoké
 E2  découpe (CPU) : créneaux calés sur le rythme, plan de réutilisation des refrains, nombre d'images par plan
 E3  storyboard (Ministral 3 8B sur les 2 GPU) : bible, plans par section, validation, prompts assemblés
 E4  encodage des prompts FLUX en lot (Qwen3-4B) + fiches de référence FLUX
 E5  images clés FLUX.2 klein (2 serveurs ComfyUI), contrôles ; planche des images clés
                                   │
Worker (finish phase 1) ◄── result.json + clip/etat.json + images clés ──┘
   → le site montre « Voici les images de ton clip » ; le Worker lance seul la phase 2
                                   │
Worker ── params (phase 2) ──► notebook vocalia-v-<id>-a (monte la sortie de la phase 1 + caches Wan et outils)
 E4b encodage des prompts Wan en lot (umt5, GPU 1), puis /free
 E6  animation Wan 2.2 en pipeline à 2 étages (GPU 0 → fichiers → GPU 1), RIFE x2 dans le graphe du GPU 1
 E7  contrôles de contenu par plan (seuils finaux), régénération ou repli ; sauvegarde du plan (reprise)
 E8  montage ffmpeg (agrandissement, styles, karaoké, audio d'origine) + version sans paroles + affiche
 E9  contrôles techniques finaux, planches de vignettes, result.json
                                   │
Worker (finish) ◄── result.json + clip.mp4 (+ clip_sans_paroles.mp4) + affiche.jpg ──┘
```

Le point d'entrée existe déjà : `kaggle/pipeline/run.py` importe `from .clip import run` pour `type == "clip"` [C]. Le notebook est lancé par `Engine.tick()` avec `kernelSources = WEIGHTS_CLIP + [song.kernel]` (chanson générée) ou `WEIGHTS_CLIP` seul (import), `timeoutSeconds = TIMEOUTS.clip = 41 400` (11,5 h) [C `worker/src/engine.js` : `TIMEOUTS` l. 33, `kaggle.push` dans `tick` l. 387-394]. Tant que `CLIPS_READY` ne vaut pas `1`, les demandes de clip restent en file [C `engine.js` `clipsReady`, l. 115]. Le découpage en deux phases (1.6) et l'échéance réduite (1.2, 4.7) sont des changements à faire.

### 1.2 Contrat d'entrée : paramètres transmis par le Worker

Clés envoyées aujourd'hui par `createClip` [C `engine.js` `createClip`, l. 246-273] et complétées par `kernelCode` [C `engine.js` `kernelCode`, l. 340-347] :

| Clé | Type | Contenu |
|---|---|---|
| `type` | `"clip"` | |
| `id` | str | identifiant du clip (notebook `vocalia-v-<id>`) |
| `songId` | str | identifiant de la chanson |
| `title` | str | titre de la chanson (affiche, métadonnée MP4) |
| `songDescription` | str | description saisie pour la chanson (`song.request.description`, vide pour un import) |
| `lyrics` | str | paroles avec balises `[Verse 1]`, `[Chorus]`… (vide pour un import non transcrit). **Attention** : au deuxième clip d'un import, ce sont les paroles reconnues par Whisper au premier clip (`finish` les recopie sur la chanson, `engine.js` l. 462-466), sans indication d'origine tant que `lyricsSource` n'est pas transmis |
| `caption` | str | description musicale en anglais (ACE-Step) |
| `description` | str | description du clip (≤ 2 000 caractères, peut être vide) |
| `visualStyle` | str | `realiste`, `dessin-anime`, `aquarelle`, `3d`, `retro`, `conte`, `pastel`, `cinema` [C `engine.js` VISUALS, `site/js/ui.js` VISUALS] |
| `format` | str | `16:9` ou `9:16` |
| `duration` | str | `courte` ou `standard` (durée demandée pour la chanson) |
| `songDurationS` | nombre ou null | durée connue de la chanson ; arrondie à la seconde pour un import seulement (`Math.round` dans `importSong`) ; pour une chanson générée, `meta.duration_s` du job chanson, à 2 décimales [C `song.py:139`, `engine.js` `finish` l. 449] |
| `audio` | obj | `{kind:"kernel", kernel, version, file}` (chanson générée : sortie du notebook `vocalia-c-<songId>` montée en entrée) ou `{kind:"url", path, mime, file, url}` (import : lien signé HMAC valable 72 h ajouté par `kernelCode`) |
| `songKernel`, `songVersion` | str, int | chanson générée seulement |
| `ref`, `repo` | str | commit ou branche du pipeline, dépôt public (ajoutés par `kernelCode`) |

Clés à **ajouter** dans `createClip` (voir 1.5) ; le notebook doit fonctionner sans elles (valeurs par défaut entre parenthèses) :

| Clé | Contenu | Défaut côté notebook |
|---|---|---|
| `language` | langue chantée (`song.request.language`), **chanson générée seulement** ; `null` pour un import, car `importSong` fixe `request.language = 'fr'` en dur [C `engine.js` `importSong`, l. 166] | côté notebook, ignorée quand `audio.kind == "url"` : la langue est celle votée par `transcribe_import` ; sinon `fr` |
| `mix` | langue du mélange (`requestMix(song.request)`), chanson générée seulement | `""` |
| `style`, `voice` | style musical et voix | `""` |
| `source` | `"import"` ou `"generee"` | déduit de `audio.kind` |
| `lyricsSource` | `song.lyricsSource` : `ia`, `ia-modifiees`, `perso`, `reconnues` | absent = paroles connues. Avec `reconnues`, les paroles sont traitées comme une transcription (karaoké coupé, chemin « import ») ; elles redeviennent connues si la mère les a corrigées (le Worker passe alors `lyricsSource` à `perso`) |
| `translation` | traduction française des paroles en hébreu (`meta.translation` du job paroles, aujourd'hui perdue par le Worker : `finish` crée `opt` sans `translation`, `engine.js` l. 445) | absente |
| `lyricsTiming` | `song.lyricsTiming` (contrat `{v:1, lines:[{n,t,e}], confidence}`). Le Worker le range déjà sur la chanson à partir de `meta.lyrics_timing` du job chanson (`sanitizeTiming`, `engine.js` l. 453, 467), mais `createClip` ne le transmet pas encore | absent |
| `karaoke` | `"auto"` ou `"off"` | `"auto"` pour une chanson générée ou pour un import dont la mère a donné les paroles, `"off"` pour un import sans paroles |
| `deadline_s` | durée maximale de la session : `clipDeadline(x) = min(TIMEOUTS.clip, round(1,5 × x + 1 800), 32 400)`. Deux phases (1.6) : phase 1, x = `min(E, clipPhase1Seconds(est, D))`, durée des images apprise (`clip:phase1`, rapportée à une chanson de 3 min) puis mise à l'échelle selon la durée D de la chanson et son nombre de plans (900 s + 160 s par minute + 22,5 s par plan) ; phase 2, x = `clipPhase2Seconds` (reste après la phase 1, avec un plancher) ; suite, x = travail restant (redémarrage + `todo` plans × `clip:par_plan` + montage ; après « trop de plans ratés », `todo` compte aussi les plans en repli que la suite refait, voir 4.7 point 8), plafonné par l'échéance d'une phase 2 complète (du clip entier pour un notebook unique) ou par celle de la session reprise si elle était plus longue, jamais par une suite précédente plus courte. Un seul notebook (repli) : x = E, l'estimation affichée, plafonnée (4.5). Kaggle coupe à `deadline_s + 900` (`timeoutSeconds`, plafonné à `TIMEOUTS.clip`, 11,5 h, jamais atteint puisque `deadline_s ≤ 32 400`), soit 35 min après l'arrêt interne (`deadline_s − MARGIN_S`, 1 200 s) | 41 400 si absent (comportement actuel) |
| `shot_rate_s` | rythme par plan appris par le Worker pour l'ordonnancement choisi (`CLIP_SCHEDULE` ; rangé sous `clip:par_plan:<ordonnancement>`, s entre deux plans faits ; un clip qui a basculé d'« experts » à « independent » ne l'apprend pas), arrondi et borné à 10–3 600 s ; envoyé seulement après au moins un clip mesuré avec cet ordonnancement (`clip:mesures:<ordonnancement> ≥ 1`), aussi pour la phase 2 et les suites | absent ou hors bornes : `SHOT_RATE_S` de l'ordonnancement (410 s en indépendant, 290 s en experts), doublé avec un seul GPU ; puis remplacé par la mesure pendant la session |
| `seed` | graine de base tirée par le Worker. Gardée telle quelle pour une reprise (`resume`) ; **nouvelle graine** pour un « Réessayer » demandé par la mère (`retry` relance aujourd'hui `job.params` à l'identique, `engine.js` l. 310 : un échec lié à la graine se reproduirait) | tirée au hasard puis écrite dans `result.meta.seed` |
| `resume` | `{kernel, version}` de la session précédente (suite après arrêt, ou après un échec avec au moins un plan fait) | absent |
| `phase` | `1` (images) ou `2` (animation, montage) ; `images: {kernel, version}` pour la phase 2 (1.6) | absent = les deux phases dans le même notebook (repli) |
| `progress_url` | lien signé pour remonter l'avancement et recevoir un ordre d'arrêt (v1, 4.5) | absent |

Ce que le notebook lit en plus dans la sortie montée de la chanson générée : `result.json` du notebook `vocalia-c-<songId>` (champs `meta.bpm`, `meta.keyscale`, `meta.caption`, `meta.duration_s`, `meta.lm_language`, et à terme `meta.timing`). Contrôle obligatoire : ce `result.json` doit avoir `type == "song"`, `id == songId`, `ok == true` et `outputs.audio == audio.file`, sinon le job échoue avec « la chanson montée n'est pas la bonne version » (Kaggle monte la dernière version réussie d'un notebook [V]).

### 1.3 Contrat de sortie : `result.json` lu par le Worker

`Engine.finish()` [C `engine.js` `finish`, l. 425-475] lit `result.json` de la version lancée et attend :

| Champ | Utilisation par le Worker |
|---|---|
| `ok` | `false` → échec (« Le clip n'a pas pu être créé ») avec `error` comme détail technique. Le Worker actuel ne teste que `!result.ok` (l. 432) : un `ok: true` avec `partial: true` passerait le clip à « prêt » avec `outputs.video` à sa valeur par défaut `clip.mp4`, fichier inexistant (lien cassé). D'où deux règles : le notebook n'écrit jamais `ok: true` pour une sortie partielle (voir ci-dessous), et le Worker teste `partial` avant `ok` (1.5) |
| `error` | texte technique (≤ 1 500 caractères gardés) |
| `outputs.video` | nom du MP4 (défaut `clip.mp4`), relayé par `/api/media/<id>/video` |
| `outputs.poster` | nom de l'affiche JPEG ou `null` (relayée par `/api/media/<id>/poster`, affichée par le site) |
| `outputs.size_bytes` | taille du MP4 |
| `meta.duration_s` | durée du clip. Pour un import, c'est aussi elle qui borne les horodatages des vers reconnus : `dur = Math.max(song.audio.durationS, m.duration_s)` [C `engine.js` `finish`, l. 466-467]. Elle doit donc valoir au moins la durée décodée de la chanson (c'est le cas : le clip a exactement la durée D de la chanson) |
| `meta.song_duration_s` | durée décodée de la chanson. **Ignorée par le Worker aujourd'hui** (il ne la lit nulle part). Option : faire lire `m.song_duration_s ?? m.duration_s` à `finish` |
| `meta.lyrics_transcribed` | import : paroles reconnues, une ligne par vers (le Worker les copie sur la chanson si elle n'a pas de paroles, `lyricsSource = "reconnues"`, l. 462-466). Le Worker copie tout ce qu'il reçoit, et `transcribe_import` renvoie `lyrics` même quand la confiance est sous 0,6 (seul `timing` passe à `None`, `lyricsync.py:594`). Le notebook ne publie donc ce champ que si : confiance ≥ 0,6, au moins 40 mots, débit de 0,8 à 5 mots/s sur les passages chantés, et langue votée dans `LANGUAGES` du Worker (`fr en es it de pt he`). Sinon : aucune parole publiée (voir 2.1, morceau instrumental ou langue hors liste) |
| `meta.lyrics_timing` | import : `{v:1, lines:[{n, t, e}], confidence}` où `n` est l'indice du vers dans `lyricVerses(lyrics_transcribed)` (lignes non vides hors balises) ; rejeté par `sanitizeTiming` si `confidence < 0,6` [C `engine.js` `sanitizeTiming`] |
| `qa` | résumé par `summarizeQa` : lit `qa.verdict.pass`, `qa.verdict.issues`, `qa.intelligibility.recall`, `qa.signal.duration_s`. Le job clip écrit donc `qa = {verdict:{pass, issues, warnings}, signal:{duration_s}, final:{…}, shots:{…}}` |
| `timings` | gardé dans `job.result.timings` |

Champs supplémentaires recommandés (ignorés aujourd'hui, utiles demain) :

```json
{
 "ok": true, "partial": false, "type": "clip", "id": "<id>",
 "outputs": {"video": "clip.mp4", "video_plain": "clip_sans_paroles.mp4", "poster": "affiche.jpg", "size_bytes": 41234567,
             "sheet": "planche.png", "keys_sheet": "planche_cles.png", "storyboard": "storyboard.json"},
 "meta": {
   "duration_s": 180.0, "song_duration_s": 180.0, "fps": 32, "size": [1280, 720], "format": "16:9",
   "visual_style": "aquarelle", "language": "fr", "seed": 8000,
   "segments": 40, "shots_unique": 31, "shots_reused": 9, "shots_fallback": 0,
   "karaoke": {"enabled": true, "reason": "", "coverage": 0.84, "ace_whisper_med": null},
   "timing": {"v": 1, "src": {"lines": "whisper", "beats": "beat_this"}, "bpm": 96.0, "...": "voir 2.2"},
   "timings_model": {"fixe_s": 1380, "par_plan_s": 288, "plans_uniques": 31, "post_s": 610},
   "lyrics_transcribed": "…(import seulement)…", "lyrics_timing": {"v": 1, "lines": [], "confidence": 0.9}
 },
 "qa": {"verdict": {"pass": true, "issues": [], "warnings": []}, "signal": {"duration_s": 180.0},
        "final": {"…": "qa_final.check"}, "shots": {"7": {"pass": true, "motion_ydif": 1.9}}},
 "timings": {"demarrage": 95.0, "analyse_audio": 160.2, "storyboard": 470.0, "images_cles": 520.0,
             "animation": 9120.0, "montage": 600.0, "controles": 40.0, "total": 11080.0}
}
```

Pendant le calcul, `result.json` est réécrit après chaque plan avec `ok: false, partial: true` (voir 4.7). Seule la fin normale écrit `ok: true, partial: false`.

**À corriger dans `kaggle/pipeline/common.py`** : `Job.run` met `result["ok"] = True` dès que la fonction `run` se termine sans exception [C `common.py` `Job.run`, l. 90-98]. Un arrêt propre à l'échéance écrirait donc `ok: true, partial: true`. Correction : `self.result["ok"] = not self.result.get("partial", False)` après `fn(self)` (ou une exception `PartialStop` levée par `clip.run` et traitée à part par `Job.run`, qui écrit alors `ok: false, partial: true` sans `error`). De même, toute exception levée **après** au moins un plan sauvegardé écrit `partial: true` avec l'erreur (4.7).

### 1.4 Fichiers produits dans `/kaggle/working` (sortie privée, ≤ 20 Go)

| Fichier | Taille typique (3 min) | Rôle |
|---|---|---|
| `result.json` | ~20 Ko | contrat Worker |
| `clip.mp4` | 25 à 58 Mo | le clip |
| `clip_sans_paroles.mp4` | 25 à 58 Mo | même clip sans karaoké (seulement si le karaoké est actif, 2.9) |
| `affiche.jpg` | ~125 Ko | affiche (vignette du site) |
| `planche.png`, `planche_cles.png` | ~1 Mo chacune | planches de vignettes pour Jonathan (restent sur Kaggle, CLAUDE.md §3) |
| `storyboard.json` | ~60 Ko | storyboard complet (contient des éléments dérivés des descriptions : reste sur Kaggle, jamais dans le dépôt) |
| `clip/etat.json` | ~80 Ko | état pour la reprise |
| `clip/plans/plan_NNN.mp4` | 3 à 6 Mo × 31 | plans interpolés à 32 i/s (reprise, montage) |
| `clip/cles/cle_NNN.png`, `clip/refs/*.png` | ~1,5 Mo × 35 | images clés et fiches |

Total ≈ 0,3 à 0,6 Go, moins de 150 fichiers. Le Worker lit au plus 1 000 fichiers de sortie (`Kaggle.outputs` parcourt jusqu'à 5 pages de 200, `worker/src/kaggle.js` l. 69-81) [C] : la sortie prévue en reste très loin. Les PNG intermédiaires de ComfyUI restent dans `/tmp/vocalia` (2,7 To libres [C `docs/RESULTS.md`]).

### 1.5 Changements à faire hors du notebook

**Worker (`worker/src/engine.js`)**
1. `createClip` : ajouter les clés du tableau 1.2 (`language` et `mix` pour une chanson générée seulement, `null` pour un import ; `style`, `voice`, `source`, `lyricsSource`, `translation`, `lyricsTiming`, `karaoke`, `deadline_s`, `seed`, `progress_url`).
2. Job paroles : garder `meta.translation` dans `lyricsOptions[i].translation` et sur la chanson (`chooseLyrics` la recopie). Sans cela, le storyboard d'une chanson en hébreu n'a pas le sens des paroles (Ministral n'annonce pas l'hébreu [C `docs/VERIFICATIONS.md`]), et la seconde ligne de traduction du karaoké (2.9) est impossible.
3. `finish` (clip) : tester `result.partial` **avant** `!result.ok` et lancer la suite (4.7) ; mettre `c.kernel = job.slug` quand la vidéo vient d'un notebook de suite ou de la phase 2 (le relais `/api/media` lit `c.kernel` [C `worker/src/worker.js` `media`]) ; garder la liste de tous les notebooks du clip pour la corbeille. **Ce changement et son test (`worker/test/engine.test.mjs` : un `result.json` avec `ok: true, partial: true` ne doit jamais donner un clip « prêt ») sont déployés avant de passer `CLIPS_READY` à `1`.**
4. Délai et apprentissage : enregistrer `job.runningAt` au premier statut `RUNNING` observé par `tick`. Aujourd'hui le délai est compté depuis `job.startedAt`, posé au moment du push (l. 395), et l'échec est déclaré quand il dépasse `TIMEOUTS.clip + 600` s (l. 375), alors que Kaggle compte `sessionTimeoutSeconds` en « seconds of runtime » [C kagglesdk 0.1.39 `kernels/types/kernels_api_service.py:2013-2015`] et que le notebook mesure son échéance depuis son propre démarrage : au-delà d'environ 30 min de file et de démarrage (marge interne de 20 min + grâce de 10 min), le Worker déclarerait l'échec d'un clip qui tourne encore ou sauvegarde. Règle : délai dépassé si `now − runningAt > deadline_s + 600` ; un job jamais vu `RUNNING` n'échoue qu'après 12 h de file, avec un message distinct.
5. `learn` : mesurer depuis `runningAt` (pas depuis le push) ; additionner toutes les sessions d'un même clip (phase 1, phase 2, suites) ; apprendre `clip:base`, `clip:par_plan`, `clip:post` à partir de `meta.timings_model` (aujourd'hui seul `clip:minute` bouge [C `engine.js` `learn`, l. 491-505]).
6. Garde-fou de quota : `MAX_RUNNING = 2` fait tourner chansons et clip en parallèle sur le même quota (seuls deux clips simultanés sont exclus) [C `engine.js` `tick`, l. 382-385]. Ne lancer un clip que si `quota restant − 1,25 × E ≥ 2 h` (réserve pour les chansons de la semaine ; quota rafraîchi juste avant). Sinon le laisser en file avec le message « Ton clip partira samedi vers 1 h » (remise à zéro le samedi 00:00 UTC [C `docs/VERIFICATIONS.md`], heure affichée par le site dans le fuseau du téléphone).
7. `state()` : devant un clip, ne compter que le reste du clip en cours et les clips en attente (les chansons tournent en parallèle, mais `state` les ajoute aujourd'hui à `ahead` [C `engine.js` `state`, l. 81-111]) ; plafonner l'estimation à l'échéance (4.5) ; quand le quota manque, renvoyer la date de remise à zéro au lieu d'un temps restant.
8. `retry` (clip) : ne plus relancer `job.params` à l'identique [C `engine.js` `retry`, l. 301-311]. Si la version échouée a sauvegardé au moins un plan (`clip/etat.json`), lancer un notebook de suite (mécanisme 4.7) : graines inchangées pour les plans faits, + 1 000 pour le plan fautif ; sinon relancer avec une nouvelle graine de base. Le Worker retente aussi seul, une fois, une erreur passagère (statut `ERROR` sans `result.json` lisible, `ComfyError` de mémoire épuisée) avant d'afficher « Le clip n'a pas pu être créé ».
9. Suppression d'un clip en cours : `Engine.remove` n'annule que les jobs en attente [C `engine.js` `remove`, l. 281-286] ; un clip supprimé pendant le calcul continuerait des heures sur le quota. Deux mécanismes : (a) côté notebook, la réponse de `progress_url` peut valoir `{"stop": true}`, lue entre deux plans → sortie propre sans montage ; (b) côté Worker, `CancelKernelSession` (`POST /api/v1/kernels/cancel-session/{kernel_session_id}`) [C kagglesdk 0.1.39 `kernels/services/kernels_api_service.py:124-134`, `kernels/types/kernels_api_service.py:138-144`]. **Comment obtenir `kernel_session_id` reste À VÉRIFIER** : la réponse de `SaveKernel` ne le donne pas (champs `ref, url, version_number, …, kernel_id`, `types` l. 2420-2433).
10. Import (`importSong`) : nettoyer le titre tiré du nom de fichier (numéro de piste en tête, préfixe « Artiste - », tirets bas) [C `engine.js` l. 163] ; accepter un champ facultatif `lyrics` (paroles données par la mère, `lyricsSource = 'perso'`) et éventuellement la langue (`language`, sinon `null`).
11. Phase 2 (1.6) : à la fin réussie de la phase 1, créer et lancer le job de phase 2 sans attendre la mère ; exposer les images clés au site par le relais signé (`/api/media/<id>/key?i=…`).
12. Variables de poids : `WEIGHTS_CLIP1` (phase 1) = `vocalia-poids-paroles, vocalia-poids-images, vocalia-poids-clip-outils` ; `WEIGHTS_CLIP2` (phase 2) = `vocalia-poids-video-haut, vocalia-poids-video-bas, vocalia-poids-clip-outils`, plus la sortie de la phase 1 dans `kernelSources`. Un seul notebook (repli) : `WEIGHTS_CLIP` = les cinq caches. `vocalia-poids-clip-outils` est à créer (2.11).

**Job chanson (`kaggle/pipeline/song.py`), recommandé mais pas bloquant**
- Déjà fait (travail en cours, non commité au 2026-12-06) : `song.sync_lyrics` produit `meta.lyrics_timing` (vers datés) avec `lyricsync` pendant les contrôles [C `song.py:119-124`, `:144-158`].
- À ajouter : garder aussi les mots datés (`locate_words`) et, en option, le LRC natif d'ACE-Step et les temps beat_this dans un `meta.timing` (format 2.2), pour que le clip n'ait pas à refaire Whisper. Tant que ce n'est pas fait, le clip refait la passe Whisper (2 à 3 min de GPU).
- Garder un FLAC du master normalisé (`chanson.flac`, ~25 Mo pour 3 min) à côté du MP3 : le montage encodera l'AAC depuis le FLAC (une seule génération de compression au lieu de MP3 → AAC).

**Site**
- v1 : suivi « plan 12 sur 31, prêt vers 17 h 40 » (`progress_url`) ; « Voici les images de ton clip » dès la fin de la phase 1 ; deux boutons de téléchargement quand le karaoké est actif (« avec les paroles », « sans les paroles ») ; si le karaoké n'a pas pu être calé, un message doux (« Les paroles n'ont pas pu être placées au bon moment : le clip est sans sous-titres ») ; page d'import : champ facultatif « Les paroles, si tu les as » (`textarea`, `dir="auto"`), avec la langue en option ; message « Ton clip partira samedi vers 1 h » quand le quota manque.
- v2 : « Refaire les images » avant le départ de la phase 2 (voir 1.6) ; « Obtenir aussi la version verticale » et « Extrait pour un statut » (notebook CPU, 5.8).

**Dépôt** : `kaggle/fonts/` avec trois TTF statiques (≈ 116 Ko au total) et leurs licences OFL (2.9).

### 1.6 Deux notebooks : phase 1 « images », phase 2 « animation »

**Pourquoi** : (1) la mère attend sinon ~3 h sans rien voir, et si le storyboard a mal compris sa demande, tout le quota du clip est perdu ; avec les images clés montrées après ~30 min, on peut au moins détecter le problème tôt ; (2) un seul notebook monte ~63 Go d'entrées et enchaîne Ministral, FLUX et Wan dans 31 Gio de RAM (R3, R17) ; chaque phase n'en monte qu'environ la moitié.

| | Phase 1 `vocalia-v-<id>` | Phase 2 `vocalia-v-<id>-a` |
|---|---|---|
| Étapes | E0 à E5 (+ contrôle des images clés), sans l'encodage umt5 | E0 réduit, encodage des prompts Wan par umt5 (sur le GPU 1, ~2 min [E]), puis E6 à E9 |
| Entrées | caches paroles (Ministral, 16,8 Go), images (FLUX, 16,1 Go), outils (Whisper, beat_this, 1,8 Go), chanson : ≈ 35 Go | caches Wan haut (umt5 compris, 17,6 Go) et bas (11,1 Go), outils (RIFE), **sortie de la phase 1** : ≈ 31 Go |
| Sortie | `result.json` (`phase: 1`), `clip/etat.json` (chronologie, segments, storyboard avec prompts Wan, graines), `clip/cles/*.png`, `planche_cles.png`, copie de la chanson (`clip/chanson.wav`, plus l'original s'il est en AAC-LC) | sortie normale (1.3, 1.4) |
| Durée | ~25 à 35 min [E] | le reste |

- Le Worker lance la phase 2 dès la fin réussie de la phase 1. Le site montre les images (relais signé) pendant que la phase 2 tourne.
- Coût : un second démarrage Kaggle (file, démarrage, installation de ComfyUI, montage des entrées) : +5 à 10 min [E], à mesurer en M4. Si ce coût dépasse ~15 min, ou si le montage de la sortie de la phase 1 ne donne pas la bonne version (R15), repli : un seul notebook (`phase` absent).
- v2 (à décider avec Jonathan) : délai de 15 min avant la phase 2, pendant lequel la mère peut « Refaire les images » (phase 1 relancée avec de nouvelles graines, ~25 min de quota) ou « Lancer tout de suite ».
- La phase 1 contrôle elle-même les images clés (2.6) ; la mère ne valide rien en v1.

---

## 2. Étapes détaillées

Organisation du code (nouveaux modules en **gras**) :

| Module | Rôle |
|---|---|
| **`kaggle/pipeline/clip.py`** | orchestration, échéance, reprise, `result.json` |
| **`kaggle/pipeline/timeline.py`** | rythme, sections, décision karaoké ; s'appuie sur `lyricsync.py` (existant) pour Whisper, l'alignement et la transcription d'un import |
| **`kaggle/pipeline/cuts.py`** | découpe en créneaux, réutilisation, nombre d'images par plan |
| **`kaggle/pipeline/storyboard.py`** | bible, plans, validation, réparation, assemblage des prompts, styles |
| `kaggle/pipeline/video.py` | graphes ComfyUI (ajouts : encodage des textes en lot, Wan en deux étages, RIFE), `frames_for` corrigé, contrôles par plan |
| `kaggle/pipeline/comfy.py` | options des serveurs, poids obligatoires et facultatifs, transfert de fichiers entre serveurs |
| **`kaggle/pipeline/montage.py`** | graphe de filtres ffmpeg, ASS, encodage, affiche (port du prototype testé) |
| **`kaggle/pipeline/clip_qa.py`** | contrôles finaux (port de `qa_final.py`), contrôle des images clés |
| `kaggle/pipeline/cache.py` | nouveau groupe `clip_outils`, téléchargements par URL avec empreinte |
| **`kaggle/fonts/`** | polices statiques pour libass |

Prototypes testés à porter (scratchpad de la session de recherche) :
- `scratchpad/wf-clip/scripts/montage.py` (découpe, réutilisation, graphe, ASS, encodage, affiche) et `scratchpad/wf-clip/scripts/qa_final.py` (contrôles finaux) ;
- `scratchpad/bench/align_proto.py` (alignement Gotoh, décision karaoké, banc synthétique), `scratchpad/bench/novelty_bench.py` (nouveauté de Foote), `scratchpad/bench/beats_bench.py` (beat_this contre librosa) ;
- `scratchpad/wf-clip/scripts/prep_fonts.py` (polices statiques) ;
- `scratchpad/budget/model.py` et `scratchpad/wf-clip/calc/budget2.py` (modèles de temps).

### 2.0 E0 : démarrage

**Outils** : ffmpeg 6.1.1 de l'image Kaggle [C `docs/RESULTS.md`], ComfyUI v0.47.3 + ComfyUI-GGUF aux commits fixés (`comfy.install()`) [C `comfy.py:18-19`].

**Code** (`clip.py`)

```python
def run(job): ...                                   # appelé par run.main ; écrit result.json à chaque étape
class Deadline:
    def __init__(self, deadline_s: float, t0: float | None = None, margin_s: float = 1200): ...
    # t0 = démarrage de la session (time.time() à la première ligne du notebook), pas l'heure du push
    def left(self) -> float: ...                    # secondes avant l'arrêt interne
    def can_start(self, est_s: float) -> bool: ...  # vrai si une tâche de est_s secondes finit avant l'arrêt
def fetch_audio(p: dict, dst_dir: str) -> tuple[str, str]: ...  # (WAV PCM 16 bits pour l'analyse, original pour le montage)
def mounted_song_result(p: dict) -> dict | None: ...  # result.json de la chanson montée, contrôlé (1.2)
def probe_ffmpeg() -> dict: ...                     # {"ok": bool, "missing": [...], "libass": bool, ...}
def decoded_duration(path: str) -> float: ...       # échantillons / fréquence (voir 5.9)
```

**Déroulé**
0. `comfy.install()` **en tout premier, avant d'importer torch ou transformers** (1 à 2 min [E]). Elle lance `pip install -r requirements.txt` de ComfyUI dans le site-packages commun (`av>=17.1.0`, `pydantic~=2.0`, `transformers>=4.50.3`, `tokenizers`, `safetensors`, `comfy-aimdo`, `kornia`, `spandrel`…) en ne figeant que torch, torchvision, torchaudio et numpy [C `comfy.py` `install`, l. 41-57]. transformers 5.20.2 de l'image satisfait déjà `>=4.50.3`, mais d'autres paquets peuvent être installés ou mis à jour pendant que Whisper importe ses sous-modules à la demande : pas d'installation en tâche de fond pendant l'analyse (le banc M3 n'a pas testé ce cas). Autre option : installer ces dépendances dans un dossier `--target` ajouté au `PYTHONPATH` du seul sous-processus ComfyUI.
1. `fetch_audio` : `audio.kind == "kernel"` → chercher sous `/kaggle/input` un fichier nommé `audio.file` dans un dossier dont le chemin contient `audio.kernel` ; `audio.kind == "url"` → télécharger `audio.url` (timeout 120 s, 30 Mo au plus, en-tête `User-Agent` générique). **Ne jamais écrire l'URL signée dans le journal** (la signature donne accès au fichier pendant 72 h). Préférer `chanson.flac` s'il existe à côté du MP3. Puis **convertir systématiquement** avec ffmpeg en WAV PCM 16 bits à la fréquence d'origine (`ffmpeg -v error -i <original> -map 0:a:0 -c:a pcm_s16le chanson.wav`) : ce WAV sert à Whisper, à beat_this, à `signal_checks` et à `decoded_duration`. Raison : `audio_qa.load_mono` (donc `Transcriber.load`, `signal_checks` et `lyricsync.transcribe_import`) lit tout avec soundfile sans repli [C `audio_qa.py:27-31`, `lyricsync.py:604`], et soundfile 0.14.0 / libsndfile 1.2.2 refuse le M4A/AAC et le WebM (« Format not recognised ») alors que le MP3 passe [M, essai du 2026-12-06]. Or le Worker accepte `audio/mp4`, `audio/x-m4a`, `audio/aac` et `audio/webm` (`IMPORT_TYPES`) : un M4A d'iPhone ferait planter le job. La version de libsndfile de l'image Kaggle (lecture du MP3) n'est pas relevée [V] ; la conversion rend la question sans objet. L'original ne sert plus qu'à décider de `-c:a copy` au montage (AAC-LC seulement, 2.9).
2. `decoded_duration` : durée de référence D = durée décodée du WAV, pas l'en-tête (en-tête MP3 75,0498 s contre 75,000 s décodés [M]).
3. `probe_ffmpeg` (5.10) : filtres `xfade ass subtitles scdet freezedetect blackdetect cas hue curves noise minterpolate` comparés **sur la colonne du nom** (un `grep` sur la ligne entière trouve « noise » dans la description d'autres filtres, voir 5.10), encodeurs `libx264 aac`, `--enable-libass --enable-libfribidi --enable-libharfbuzz` dans `-buildconf`. Présents en local avec la même version [M] ; sur Kaggle [V]. Sans libass : karaoké désactivé, affiche sans titre (image clé seule). Sans `xfade` : coupes franches seulement.
4. Sonde des paquets : `import torchaudio, soxr, einops, fontTools`. beat_this importe torchaudio dès le chargement du module (`preprocessing.py:3`, pour `MelSpectrogram`) et soxr (`inference.py:4`) ; ses dépendances déclarées sont torchaudio, einops, rotary-embedding-torch et soxr [C `pyproject.toml` de beat_this]. La présence de torchaudio dans l'image Kaggle n'est pas relevée dans `docs/RESULTS.md` (le banc local utilisait une roue torchaudio 2.11.1, `Requires-Dist torch>=2.11`) [V]. S'il manque : installer torchaudio de la version de torch (2.11.x, index cu130) **avec `--no-deps` uniquement**. soxr devrait être là (librosa 0.11 en dépend) ; einops est installé par les dépendances de ComfyUI.
5. `pip install --no-deps beat-this==1.1.0 rotary-embedding-torch==0.9.2 json-repair==0.64.10`. Jamais sans `--no-deps` (beat_this déclare `torchaudio` et `torch>=2`) : ne jamais toucher à torch.

**Contrôles** : durée ≤ 8 min + 2 s ; audio non silencieux (`audio_qa.signal_checks` sur le WAV) ; reprise : si `p.resume`, charger `clip/etat.json` de la session précédente (4.7) et sauter les étapes faites ; phase 2 : charger `clip/etat.json` de la phase 1.

### 2.1 E1 : analyse audio (fichier `timeline.py`)

**Modèles et outils**

| Outil | Licence | Poids | Cache |
|---|---|---|---|
| Whisper large-v3-turbo (transformers 5.20.2, `return_timestamps="word"`) | MIT | `openai/whisper-large-v3-turbo`, ~1,6 Go | `vocalia-poids-clip-outils` (copie ; l'original est dans `vocalia-poids-chanson`) |
| beat_this 1.1.0, modèle `final0`, sans DBN (donc sans madmom) | MIT (code et poids, README commit b95c8ab) | `final0.ckpt`, 81 058 141 o, SHA1 `e1506282faf66ca10e8ab50ee26bd542b7b9ff0a`, hébergé sur le Nextcloud de JKU | `vocalia-poids-clip-outils` |
| librosa 0.11.0 (déjà sur Kaggle) | ISC | — | — |

**Code**

**Ne pas réécrire l'alignement** : le dépôt contient désormais `kaggle/pipeline/lyricsync.py` (travail en cours d'une autre session, non commité au 2026-12-06), écrit pour le job chanson et prévu pour le clip (sa docstring donne l'usage dans `clip.py`) [C `lyricsync.py:1-30`] :

| Fonction existante | Rôle dans le clip |
|---|---|
| `Transcriber.words(x, language, win=30, hop=25, batch_size=1)` (`audio_qa.py:114-146`) | mots Whisper horodatés, **chaque fenêtre de 30 s passée seule** (le `chunk_length_s` du pipeline transformers dégrade les horodatages : 4,5 s d'erreur au pire contre 0,3 s, mesure de l'autre session [C docstring `lyricsync.py:15-17`]) |
| `transcribe_words(tr, audio, language)` | fusion des fenêtres → `[(mot, début, fin)]` |
| `align_lyrics(lyrics, words, duration, language, sung)` | paroles connues → `lyrics_timing` du contrat (ou `None`) + détails (`cover`, `density`, `confidence`…) ; alignement global monotone, refrains répétés départagés par la position attendue, mots hébreux, graphie chantée (`pronounce.to_singing`) |
| `locate_words(display_verses, sung_verses, words, duration, language)` | **mots datés de chaque vers** : c'est ce qu'il faut pour le balayage karaoké `\kf` |
| `transcribe_import(path, tr)` | import : langue (vote sur 3 fenêtres), mots, vers reconstruits (`lines_from_transcript`, 4 à 9 mots, coupures à la ponctuation, aux majuscules, aux pauses ; strophe après 3 s de silence), `lyrics_timing` publié si confiance ≥ 0,6. **Les vers (`lyrics`) sont renvoyés même sous 0,6** (`lyricsync.py:594`) : le filtre de publication est à faire dans le clip (voir « Chanson importée »). Lui passer le WAV de `fetch_audio`, jamais le fichier importé |
| `verses`, `section_of`, `clean_words` (liste `HALLUCINATIONS`, boucles), `words_sane` | contrat des vers, sections par balise, nettoyage |

Le prototype Gotoh de la recherche (`scratchpad/bench/align_proto.py`) reste une référence de comparaison (ses chiffres sont plus bas) ; si `lyricsync` donne de moins bons résultats sur le banc de l'annexe A, porter ses idées (trous affines, ajustement Theil-Sen par syllabes) dans `lyricsync`, pas dans un second module.

**Code à écrire** (`timeline.py`, au-dessus de `lyricsync`)

```python
def load_audio(path) -> tuple[np.ndarray, int, float]           # mono float32, fréquence, durée décodée
def rhythm(y, sr, ace_bpm=None, device="cuda:1") -> dict         # {bpm, beats, downbeats, beats_per_bar, cv, source}
def novelty_boundaries(y, sr, beats, kernel_beats=16) -> list[float]
def known_lyrics_timing(p, tr, x16k, duration, language, mix) -> tuple[dict | None, dict, dict]
    # (lyrics_timing, mots datés par vers via locate_words, détails) ; réutilise p["lyricsTiming"] pour les vers
    # s'il est fourni, mais refait transcribe_words pour les mots (balayage karaoké).
    # Utilisé pour une chanson générée et pour un import dont la mère a donné les paroles (lyricsSource "perso") ;
    # pas pour des paroles « reconnues » non corrigées (on ne réaligne pas Whisper sur sa propre transcription :
    # la couverture serait flatteuse et le karaoké afficherait ses erreurs)
def fill_unanchored(words_by_line, syllables) -> None             # temps des mots non ancrés pris entre deux ancres,
                                                                  # interpolés au prorata des syllabes
def import_timing(path_wav, tr) -> dict                          # = lyricsync.transcribe_import + filtre de publication
def sections_from_lyrics(lyrics, timing, beats, downbeats, duration) -> list[dict]
def label_import_sections(lines, boundaries) -> list[dict]       # refrains = blocs de vers répétés
def karaoke_decision(details, timing, p, probe) -> dict          # {enabled, word_level, reason, coverage, shown_ratio}
def build_timeline(audio_path, p, song_meta, tr, device) -> dict # format 2.2 ; appelle tout le reste
```

Mémoire de l'horodatage par mot : toutes les attentions de l'encodeur sont gardées (~2,9 Go en fp16 par fenêtre de 30 s ; en fp32 sur CPU, mémoire épuisée à 13,4 Go avec un lot de 4 comme de 1 [M]) ; le mode par mot force l'attention « eager » [C transformers 5.20.2 `generation_whisper.py:704-707`]. D'où `batch_size=1`, déjà le défaut de `Transcriber.words`. Pic de VRAM sur T4 [V].

**Rythme** (pseudo-code testé sur CPU [M])

```python
beats, downs = Audio2Beats(checkpoint_path=CK_FINAL0, device="cuda:1", float16=True, dbn=False)(y, sr)
ibi = np.diff(beats); bpm = 60 / np.median(ibi); cv = ibi.std() / ibi.mean()
per_bar = mode(np.diff(np.searchsorted(beats, downs)))           # 2, 3, 4 ou 6
ok = len(beats) >= 8 and cv <= 0.15 and per_bar in (2, 3, 4, 6)
if ace_bpm: ok &= any(abs(bpm / (ace_bpm * k) - 1) <= 0.04 for k in (0.5, 1, 2))
if not ok:   # repli librosa, tempo imposé (BPM d'ACE-Step pour une chanson générée)
    oenv = librosa.onset.onset_strength(y=y22, sr=22050)
    _, beats = librosa.beat.beat_track(onset_envelope=oenv, sr=22050, bpm=ace_bpm, tightness=400, units="time")
    per_bar = 4; phase = argmax_p(sum(onsets_graves[beats[p::per_bar]])); downs = beats[phase::per_bar]
```

- beat_this final0 : 96,3 s pour 219 s d'audio sur CPU 4 cœurs, donc GPU obligatoire ; quelques secondes attendues sur T4 [M CPU, E GPU].
- Accord beat_this / librosa : F-mesure de 0,15 à 0,73 selon la piste, erreurs d'octave (88 contre 117,5 BPM) [M] : d'où le contrôle par le BPM d'ACE-Step (`meta.bpm` de la chanson montée). Pour un import, pas de BPM de référence : garder beat_this si `cv ≤ 0,15`.
- Tempo libre (`cv > 0,15`, ballade rubato) : couper sur les débuts de vers et les attaques, pas sur la grille.

**Vers et sections : cascade**
1. Chanson générée avec `meta.timing` fourni par le job chanson (mots datés, LRC natif d'ACE-Step `get_lyric_timestamp` [C ACE-Step `ca1e85f` `acestep/core/generation/handler/lyric_timestamp.py:15`]) : le réutiliser tel quel (pas encore produit, 1.5).
2. Sinon, paroles connues : `transcribe_words` puis `align_lyrics` (vers) et `locate_words` (mots), avec `sung = pronounce.to_singing(...)` comme le job chanson [C `song.py:119-124`]. **Chanson mélangée** : Whisper est forcé dans la langue principale, donc « Gam zou lé-tova » ou « Lé'haïm » dans une chanson française sortent en pseudo-français ; et `locate_words` n'utilise la graphie chantée que si le découpage en mots est identique (`lyricsync.py:471`), alors que la couche de prononciation peut le changer (`lyricsync.py:312` : « lé'haïm -> léraïme »). Sans correction, le vers qui porte l'expression, souvent le plus important pour la famille, perd le balayage ou disparaît (moins de 50 % de mots ancrés). Corrections : apparier chaque expression du lexique (`langs.IDEAS`, graphies `fr`, `intl`, `native`, `he`) **comme un bloc**, avec sa graphie d'affichage et sa graphie chantée ; interpoler au prorata des syllabes les temps des mots non ancrés pris entre deux ancres (`fill_unanchored`) ; garder le vers (en `\k` sans balayage) si ses autres mots sont ancrés. `lyricsTiming` du Worker, s'il est fourni, sert de référence de vers : écart médian des débuts de vers entre les deux > 0,5 s → karaoké désactivé (même rôle que l'accord ACE/Whisper). Repère de qualité (prototype Gotoh, banc synthétique de 20 tirages) : début de vers médiane 0,11 s, p90 0,27 à 0,29 s pour un WER de 10 à 25 %, contre un p90 de 25 à 45 s avec difflib (refrains confondus) [M] ; mesurer `lyricsync` sur le même banc.
3. Repli audio : nouveauté de Foote sur `[chroma_cqt ; mfcc13]` synchronisés sur les temps (médiane), `recurrence_matrix(width=3, mode="affinity", sym=True)`, `path_enhance(R, 15)`, noyau en damier gaussien de 2 × 16 temps ; frontières = maxima locaux (± 8 temps, nouveauté ≥ 0,3, espacés d'au moins 8 mesures). **Pas** `librosa.util.peak_pick` avec `pre_avg/post_avg` (il a raté la frontière principale [M]). 1,7 à 2,0 s pour 194 s sur CPU ; pic à 132,7 s pour une jonction réelle à 133,0 s [M]. `recurrence_novelty` n'existe pas dans librosa 0.11.0 [C].
4. Dernier repli : sections réparties en proportion du nombre de vers.

**Hallucinations de Whisper** : `lyricsync.clean_words` a déjà une liste `HALLUCINATIONS` et retire les boucles [C `lyricsync.py:140-194`]. Motifs relevés pendant la recherche, à comparer à cette liste et à y ajouter s'ils manquent :

```python
HALLU_RE = re.compile(r"sous[- ]titr\w*(?: \S+){0,6}? \S*(?:amara|radio[- ]canada|st' ?501)\S*"
                      r"|merci d'avoir regard\w*(?: \S+){0,4}|abonnez[- ]vous\S*", re.I)
```

Boucles : même trigramme ≥ 4 fois de suite → couper. Mot étiré (premier mot daté de 0 à 11,2 s, un mot de 22,7 s [M]) : règle d'openai `whisper/timing.py:303-360` (durée médiane plafonnée à 0,7 s, maximum = 2 × médiane ; un mot trop long garde sa fin).

**Sections** : `intro` = du début au premier vers chanté s'il y a plus de 2 s ; une balise `[Verse 1]`, `[Chorus]`… donne une section datée par son premier vers chanté ; plus de 2 mesures sans mot entre deux vers → section `instrumental` ; `outro` = après le dernier vers. Libellés normalisés : `intro, verse, chorus, bridge, outro, instrumental` (+ numéro d'occurrence). Calage : début de section = premier temps de mesure le plus proche du premier mot si l'écart est ≤ 1 temps (anacrouse : jusqu'à 0,15 s avant), sinon le temps le plus proche.

**Chanson importée avec paroles données par la mère** (champ « Les paroles, si tu les as », `lyricsSource = "perso"`) : chemin « paroles connues » ci-dessus (`align_lyrics`, `locate_words`, karaoké `auto`) ; la langue est celle qu'elle a choisie, sinon celle votée par Whisper ; le storyboard comprend la chanson.

**Chanson importée (pas de paroles connues, ou paroles « reconnues » non corrigées)**
- Tout passe par `lyricsync.transcribe_import(wav, tr)` [C `lyricsync.py:599-611`] : langue (`detect_language` sur 3 fenêtres puis `vote_language`), mots, vers reconstruits, `lyrics_timing` (confiance = qualité des horodatages × part des fenêtres d'accord avec la langue retenue ; publié si ≥ 0,6). La clé `language` des paramètres est ignorée (1.2).
- **Filtre de publication** (le Worker copie sans contrôle tout `lyrics_transcribed` sur la chanson, `engine.js` l. 462-466) : publier `meta.lyrics_transcribed` seulement si la confiance est ≥ 0,6, s'il y a au moins 40 mots, si le débit est de 0,8 à 5 mots/s sur les passages chantés et si la langue votée est dans `LANGUAGES` du Worker. Morceau instrumental (presque aucun mot, ou mots isolés dans `HALLUCINATIONS`), langue hors liste, import qui mélange deux langues (votes partagés) : aucune parole publiée, storyboard « contemplatif » (3.3.1).
- Si publié : `meta.lyrics_transcribed = imp["lyrics"]` (un vers par ligne, ligne vide entre strophes, sans balise : on n'affirme pas une structure incertaine) ; `meta.lyrics_timing = imp["timing"]` (indices `n` au contrat `lyricVerses`, vérifié par `sanitizeTiming` du Worker). `imp["text"]` sert au storyboard (ambiance et thèmes seulement) ; `imp["language"]` donne la langue.
- Les vers sont tronqués à 3 900 caractères (`MAX_CHARS`) pour qu'aucun vers daté ne tombe au-delà des 4 000 caractères gardés par le Worker [C `lyricsync.py:502`].
- Sections : sim(Li, Lj) = ratio difflib des mots repliés ; un bloc d'au moins 2 vers consécutifs dont chaque vers a un jumeau (sim ≥ 0,7) avec le même décalage, répété au moins 2 fois → `chorus` ; le reste `verse` ; plus de 2 mesures sans mot → `instrumental`. Frontières ajustées au pic de nouveauté à ± 2 s, puis calées sur les premiers temps.

**Décision karaoké** (seuils provisoires, issus d'un banc synthétique de parole simulée [M], à recaler sur du vrai chant [V])
- Toute la chanson est désactivée si : couverture < 0,60, ou moins de 75 % de vers affichables, ou (quand le LRC d'ACE-Step existe) accord ACE/Whisper de médiane > 0,5 s ou de p90 > 1,0 s, ou boucle d'hallucination détectée, ou `karaoke == "off"`, ou libass absent, ou glyphes manquants (`glyph_coverage`).
- Un vers est affichable si au moins 50 % de ses syllabes sont appariées et s'il a au moins 3 ancres ; sinon on le laisse vide. Les syllabes d'une expression du lexique appariée comme un bloc comptent comme appariées.
- Surlignage mot par mot (`\kf`) seulement si confiance du vers ≥ 0,85 et tous ses mots sont des ancres ou des mots interpolés entre deux ancres proches (≤ 2 mots) ; sinon le vers s'affiche entier sans balayage.
- Import sans paroles données : `karaoke = "off"` par défaut en v1 (erreurs de Whisper visibles). v2 : autorisé si 2/3 des votes de langue concordent, débit de 0,8 à 5 mots/s, et un second décodage (langue imposée contre automatique) donne une couverture ≥ 0,8 et un écart médian des débuts de vers ≤ 0,3 s. Import avec paroles données : comme une chanson générée.
- Mesure dédiée (annexe A, point 3) : sur la chanson mélangée, taux de vers affichés et taux de vers **à expression** affichés.
- Banc synthétique (40 tirages) : karaoké gardé 40/40 à WER 10 %, 39/40 à WER 25 % ; coupé 33/40 avec un refrain sauté, 36/40 à WER 60 % ; quand il est gardé, erreur maximale d'un vers affiché : médiane 0,4 s, pire 1,2 à 1,8 s [M].

**Pourquoi pas WhisperX** : il épingle `torch~=2.8.0` (casserait torch 2.11+cu130 de Kaggle) ; son aligneur français par défaut est CC BY-NC 4.0 ; l'aligneur hébreu n'a pas de licence déclarée ; les modèles MMS sont CC BY-NC [C, voir section 6]. stable-ts épingle `transformers<=4.47.1` [C].

**Pourquoi pas Demucs** (prévu par CLAUDE.md §5 pour isoler la voix) : code MIT, mais licence des poids floue (« The license of the weights is not clear… likely means CC-NC-BY » [C README adefossez/demucs, section License, l. 320-324]) ; décision déjà consignée [C `docs/DECISIONS.md:38`] : alignement sur le mixage.

**Alternatives à évaluer au banc** (annexe A, point 3 ; Apache 2.0, libres d'accès [C API et README HF, créés le 2026-01-28, modifiés le 2026-01-30]) :
- Qwen3-ASR-1.7B : annonce « Speech, Singing Voice, Songs with BGM » pour 30 langues dont fr, en, es, it, de, pt et ar, **mais pas l'hébreu** [C README, tableau l. 39] ;
- Qwen3-ForcedAligner-0.6B : aligne un texte connu, 11 langues dont le français, 5 min au plus, annoncé pour la parole (« Speech ») seulement [C README l. 22, 40].
- Le paquet `qwen-asr` 0.0.6 épingle `transformers==4.57.6` [C PyPI] : à tester dans un venv isolé ou avec `--no-deps`, jamais dans l'environnement du pipeline.

**Contrôles** : nombre de temps ≥ 8 ; sections couvrant [0, D] sans trou ; vers datés dans l'ordre ; `coverage` journalisée ; temps de chaque sous-étape dans `timings`.

**Ordre d'occupation des GPU** : Whisper sur `cuda:1` puis libéré (`del` + `torch.cuda.empty_cache()`), beat_this sur `cuda:1` (petit) ; GPU 0 libre (ComfyUI est déjà installé, E0). Durée attendue : 2 à 4 min chargement compris [E].

### 2.2 Format de la chronologie (`timeline`, gardé dans `clip/etat.json` et `meta.timing`)

Environ 5 à 15 Ko, sans recopier le texte des paroles (les vers sont désignés par leur indice `n`, contrat `lyricVerses`) :

```json
{"v": 1,
 "src": {"lines": "ace+whisper|whisper|ace|transcription|estime", "beats": "beat_this|librosa|aucun"},
 "duration_s": 180.0, "bpm": 96.0, "beats_per_bar": 4, "cv": 0.03,
 "beats": [0.42, 1.05, "..."], "downbeats": [0.42, 2.92, "..."],
 "sections": [{"label": "chorus", "occurrence": 1, "s": 41.2, "e": 63.0, "conf": 0.86, "lines": [8, 9, 10, 11]}],
 "lines": [{"n": 0, "s": 12.34, "e": 15.9, "conf": 0.9, "ok": true,
            "words": [{"i": 0, "s": 12.34, "e": 12.6, "anchor": true}]}],
 "karaoke": {"enabled": true, "word_level": true, "coverage": 0.81, "shown_ratio": 0.9, "ace_whisper_med": 0.21, "reason": ""}}
```

Le site (fonction « toucher un vers ») ne doit utiliser que les vers `ok`. Le contrat Worker (`lyrics_timing`) est celui produit par `lyricsync` ; la chronologie ne fait qu'y ajouter mots, sections et temps.

### 2.3 E2 : découpe en créneaux et réutilisation (fichier `cuts.py`)

Port de `plan_cuts` et `assign_shots` du prototype `montage.py`, exécuté **avant** toute génération (le nombre d'images de chaque plan en dépend).

**Code**

```python
FPS_SRC, INTERP = 16, 2
FPS_OUT = FPS_SRC * INTERP                     # 32 i/s
MAX_SRC = 81                                   # plafond Wan (4n+1)
MAX_OUT = (MAX_SRC - 1) * INTERP + 1           # 161 images à 32 i/s = 5,03 s

def plan_cuts(duration, fps, beats, downbeats, sections, lines=None, max_frames=MAX_OUT,
              lmin=2.5, lmax=5.0, target=4.5, xfade_s=0.5,
              xfade_at=("verse", "chorus", "bridge", "outro")) -> list[dict]
def plan_reuse(segs, sections, budget) -> list[dict]           # remplit seg["shot"], seg["var"], seg["window"]
def frames_src(need_out: int, interp=INTERP) -> int            # 4n+1 ≤ 81, arrondi PAR EXCÈS
def frames_for(seconds) -> int                                 # dans video.py, corrigé (ceil au lieu de round)
```

**Découpe** (programmation dynamique testée [M])
- Nœuds candidats : les temps détectés, quantifiés à l'image de sortie (`round(t × 32)`). Coût d'un nœud : 0 pour un premier temps de mesure, 0,4 pour le temps 3 en 4/4, 1 pour les autres. **Extension à écrire** (non testée) : +0,6 si le nœud tombe au milieu d'un vers chanté (entre deux mots d'un même vers), −0,2 au début d'un vers.
- Contraintes dures : `lmin ≤ L ≤ lmax` et `L + rallonges de fondu ≤ max_frames`.
- Coût : 0,5 × (L − target)² + coût du nœud. Cible 4,5 s (et non 3,4 s comme le prototype) : moins de plans uniques, donc moins de GPU (4.3).
- Sections de moins de `lmin` fusionnées avec la voisine. Sans grille (pas de temps), découpe régulière.
- Le nombre total d'images est exactement `round(D × 32)` (assertion). Une coupe tombe à ± 1/64 s de l'instant visé.
- Les fenêtres de montage (`debut` : images `[0, besoin)` ; `fin` : `[n − besoin, n)`) sont calculées à partir du nombre d'images `n` **mesuré par ffprobe** sur le MP4 du plan, pas à partir de `frames_src` (un encodage décalé d'une image décalerait toutes les fenêtres, voir 5.1).
- Mesures du prototype : 2 ms de calcul pour 3 min ; à 60 BPM 14 coupes sur 14 sur des premiers temps, à 180 BPM 13 sur 15 [M].

**Fondus** : `xfade` de 0,5 s seulement quand la section suivante change de libellé et vaut `verse`, `chorus`, `bridge` ou `outro` (deux refrains consécutifs : coupe franche). Centré sur le temps fort : `h = round(0,25 × 32) = 8` images ajoutées en fin de segment sortant et en début de segment entrant.

**Nombre d'images à générer** : `need_out = (f1 − f0) + xin + xout` ; `m = ceil((need_out + 1) / 2)` (RIFE ×2 : m images donnent 2m − 1) ; `frames_src = min(81, 4 × ceil((m − 1) / 4) + 1)`. Exemple : 4,5 s sans fondu → 144 images de sortie → m = 73 → 73 images Wan.

**Bug à corriger dans le dépôt** : `video.frames_for` [C `video.py:94-97`] arrondit au plus proche : 3,6 s demande 58 images mais la fonction en donne 57 [M]. Remplacer par :

```python
def frames_for(seconds, fps=FPS):
    n = max(1, min(20, math.ceil((seconds * fps - 1) / 4)))
    return 4 * n + 1
```

**Réutilisation des refrains** (décision Python, jamais du LLM)
1. Refrain 1 : plans neufs, **générés à 81 images** (ils seront repris par des fenêtres différentes, donc on leur donne la longueur maximale).
2. Refrains suivants : mêmes plans, même ordre, variation selon l'occurrence : 2e = `miroir` (hflip), 3e = `recadrage` (86 %, ax 0,5, ay 0,35, fixe), 4e = `miroir+recadrage` (ay 0,6) ; fenêtre de **fin** du plan (`src0 = images − besoin`).
3. Si le budget le permet (4.6), le dernier refrain reçoit un plan neuf « climax » à la place d'une reprise.
4. Intro, instrumental, outro : plans neufs par défaut ; s'il faut gagner du temps, reprendre les plans d'ouverture ou de détail avec la fenêtre de fin.
5. Garde-fou : erreur si un segment demande plus d'images que son plan (jamais d'étirement, jamais de ralenti, jamais d'image figée) [C prototype `assign_shots`].
6. Le recadrage n'est **jamais animé** (pas de zoom progressif sur image fixe, CLAUDE.md §2.3).
7. **Plafonds** (réutilisation des refrains, replis de 2.8 et dégradation de 4.6 s'additionnent sinon sans limite) : un même plan sert au plus 3 fois ; jamais deux fois à moins de 20 s d'écart, sauf correspondance de refrain à refrain ; au plus 40 % de segments réutilisés dans le clip. Si la dégradation ou les replis dépassent ces plafonds : allonger les plans restants (jusqu'à `lmax`) ou réduire la part réutilisée, jamais l'inverse. Tout est journalisé dans `meta.reuse = {uses_max, min_gap_s, share}`. Import de 8 min (57 plans uniques pour ~105 segments, 46 % de réutilisation) : plafond dépassé ; avec des plans de 5,0 s (~96 segments) on tombe à ~41 % [E]. Le reste se règle soit en relâchant le plafond à 45 % pour les imports de plus de 6 min, soit en relevant le plafond de plans uniques si le rythme mesuré le permet (4.5) : choix à valider avec Jonathan.

Sur une structure de 3 min à 4 refrains, le prototype donne 48 segments pour 33 plans uniques (≈ 31 % de GPU économisé) [M]. Avec la structure « standard » de Vocalia (3 refrains de 4 vers sur 34 vers [C `lyrics.py:33-36`]) et une cible de 4,5 s : ~40 segments, ~31 plans uniques [E].

**Sortie** : liste `segments` du storyboard (3.4) et liste `shots` (plans uniques à générer, avec `frames_src`, `reusable`).

### 2.4 E3 : storyboard (fichier `storyboard.py`)

**Modèle** : Ministral 3 8B Instruct BF16 (`mistralai/Ministral-3-8B-Instruct-2512-BF16`, Apache 2.0, libre d'accès), chargé en float16 réparti sur les deux T4 comme dans le job paroles [C `lyrics.py:253` `Mistral3ForConditionalGeneration.from_pretrained(..., dtype=torch.float16, device_map="auto")`]. Cache existant `vocalia-poids-paroles` (16,8 Go). Réutiliser la classe du job paroles (`generate(system, user, temperature, max_new_tokens)`, qui journalise déjà `tokens_per_s` [C `lyrics.py:274`]).

**Paquets** : `json-repair` 0.64.10 (MIT, 56 Ko). Option : `xgrammar` 0.2.9 (Apache 2.0, roue cp313, `xgrammar.contrib.hf.LogitsProcessor`, un processeur neuf par appel) pour contraindre le JSON ; repli pur Python `lm-format-enforcer` 0.11.3 (MIT). L'installation de xgrammar sur Kaggle sans réinstaller torch et son fonctionnement sur T4 sont [V] ; v1 fonctionne sans.

**Code**

```python
STYLES: dict[str, dict]          # 3.6 : LEAD, TAG, WAN, HINT, POST
MOOD_BY_MUSIC: dict[str, str]    # 3.6
def context(p, timeline, song_meta) -> dict                 # textes d'entrée, priorités (3.5), expressions annotées
def annotate_expressions(text, language, mix) -> tuple[str, set[str]]
    # « Gam zou lé-tova » -> « Gam zou lé-tova [hébreu : « tout est pour le bien »] » (sens de langs.IDEAS) ;
    # renvoie aussi toutes les graphies (fr, intl, native, he) à interdire dans les prompts
def clean_import_title(title) -> str                        # « 03 - Artiste - Titre » -> « Titre »
def private_names(*texts, llm_names=()) -> set[str]         # prénoms à ne jamais écrire dans un prompt (3.3.6)
def request_items(llm, ctx) -> list[str]                    # éléments visuels concrets de la demande (température 0)
def write_bible(llm, ctx) -> dict                           # 1 appel + validation + 2 réparations
def validate_bible(b, ctx, items) -> list[str]              # liste des problèmes (vide = valide)
def write_section(llm, bible, section, slots, shown_before, prev_shot) -> list[dict]
def validate_shots(shots, slots, bible, ctx) -> list[str]
def fallback_shot(slot, bible) -> dict                      # toujours valide
def realness_check(llm, lines: list[str]) -> list[int]      # numéros de lignes signalées (3.3.4)
def assemble(bible, segments, shots, style, fmt, seed) -> dict   # storyboard.json (3.4)
def ref_specs(bible, style, fmt, seed) -> list[dict]        # fiches de référence (2.5)
def keyframe_prompt(shot, bible, style, fmt) -> tuple[str, list[str]]   # (prompt, ids des références)
def motion_prompt(shot, bible, style) -> str
```

**Déroulé**
0. Un appel « éléments de la demande » (prompt 3.3.7, température 0, `max_new_tokens = 200`) si la description du clip ou de la chanson n'est pas vide.
1. Un appel « bible » (prompt 3.3.1, température 0,7, `max_new_tokens = 1 200`).
2. Un appel par section **unique** à écrire (prompt 3.3.2, température 0,5, `max_new_tokens = 160 × nombre de plans + 100`) : intro, couplet 1, refrain 1, couplet 2, pont, outro, plus le plan climax éventuel ; 5 à 7 appels. Les plans réutilisés ne sont pas demandés. Ces valeurs ne sont que des plafonds (la génération s'arrête d'elle-même) : un plan à ses longueurs maximales (image 260 caractères, motion 180, ~125 caractères de clés) fait ~565 caractères, soit 140 à 160 jetons ; une bible à ses maxima (3 personnages, 3 lieux, 5 `must_show`, `names`, arc sans limite) fait ~4 000 caractères, soit ~1 000 jetons [E] ; les anciens plafonds (700 ; 90 × N + 100) tronquaient le JSON. Longueurs réelles à mesurer en M2/M4.
3. Validation Python (3.3.6) ; en cas de problème, message de réparation (3.3.3, température 0,2), deux fois au plus ; puis plan de secours déterministe pour les plans encore invalides.
4. Un appel « personnes réelles et marques » (3.3.4) sur toutes les lignes ; une ligne signalée est réécrite une fois, sinon remplacée par le plan de secours.
5. Assemblage des prompts FLUX et Wan par gabarits (3.6, 3.7) ; écriture de `storyboard.json`.
6. Déchargement du modèle (`del`, `gc.collect()`, `torch.cuda.empty_cache()`).

Volume : ~400 jetons pour la bible et ~70 à 120 par plan, soit ~3 500 jetons pour 3 min ; vitesse estimée 12 jetons/s (borne mémoire ~19) → ~5 min plus ~2 min de chargement [E]. À recaler avec `tokens_per_s` du banc M2 [V].

**Langues**
- Chanson générée en hébreu : utiliser `translation` (à transmettre par le Worker, 1.5) comme paroles pour le sens ; sinon passer les paroles en hébreu avec la mention « may be in Hebrew: rely on the request and the music description first ».
- Mélange (expressions comme « Gam zou lé-tova », « Néchama », « Ad méa vé-essrim ») : sans leur sens, Ministral risque de les ignorer ou de les prendre au mot (« a lady named Nechama »), et FLUX rendrait en texte tout mot étranger recopié dans un prompt. Avant les appels bible et sections, `annotate_expressions` annote chaque expression connue du lexique avec son sens, pris dans le champ `sens` de `langs.IDEAS` [C `kaggle/pipeline/langs.py:66-128`] ou dans la ligne `EXPRESSIONS:` du job paroles [C `lyrics.py:115-116`] : « Gam zou lé-tova [hébreu : « tout est pour le bien »] ». Toutes les graphies de ces expressions rejoignent la liste des mots interdits dans les prompts, comme `private_names` (3.3.6). On illustre le sens, jamais les mots.
- Import en hébreu, ou description écrite en alphabet hébreu (`textnorm.text_script`) : v1 = même mention ; v2 = traduction courte par Qwen3-8B (cache `vocalia-poids-qwen3`, 16,4 Go de plus en entrée). Whisper large-v3-turbo ne traduit pas (modèle non entraîné pour la traduction [C README openai/whisper:88, 102]).

**Contrôles** : taux de JSON valides du premier coup, nombre de réparations, plans de secours, couverture de `must_show` et des éléments de la demande (3.3.7), longueur en jetons de chaque réponse (contre les plafonds), durée et jetons/s, tout dans `meta.storyboard_stats`.

### 2.5 E4 : encodage des textes en lot et fiches de référence

**Pourquoi en lot** : l'encodeur Qwen3-4B (8,04 Go) et le DiT FLUX (7,75 Go) ne tiennent pas ensemble sur 15 Go ; sans regroupement, ComfyUI échangerait l'encodeur à chaque image [C tailles dans `docs/VERIFICATIONS.md`]. De même, umt5 (6,74 Go) n'a rien à faire en VRAM pendant l'animation.

**Nœuds natifs utilisés** [C ComfyUI `e99239b`] : `SaveConditioning` (enregistre un conditionnement et ses options tensorielles en safetensors dans le dossier de sortie, `comfy_extras/nodes_cond.py:96-131`), `ConditioningLoader` (relit depuis `models/embeddings`, `nodes_cond.py:67-94`), `SaveLatent` / `LoadLatent` (`nodes.py:510-600`, le second lit le dossier d'entrée du serveur). La liste des fichiers d'un dossier de modèles est mise en cache avec la date de modification du dossier, donc un fichier ajouté après le démarrage est vu [C `folder_paths.py:493-519`]. Les deux serveurs partagent `ROOT/models` (même installation), donc `models/embeddings` est commun.

**Où sont les fichiers produits** (à prendre en compte dans le pilote) :
- `Server.run` ne relève que les sorties `images`, `gifs` et `videos` [C `comfy.py` `Server.run`, l. 162-164]. `SaveLatent` publie son fichier sous `latents` (`return {"ui": {"latents": results}, …}`) [C ComfyUI `nodes.py:556`] : **étendre `Server.run` à `out.get("latents", [])`**.
- `SaveConditioning` ne renvoie aucune sortie d'interface (`io.NodeOutput(conditioning)` sans `ui`) ; il écrit `<préfixe>_<compteur:05>_.safetensors` dans le dossier de sortie [C `nodes_cond.py:130-134`]. Le pilote retrouve donc ces fichiers par `glob` sur un préfixe **unique par plan et par tentative** (le compteur reste alors à `_00001_`).
- `LoadLatent` ne liste que la **racine** du dossier d'entrée, fichiers en `.latent` seulement (`os.listdir(input_dir)`), et la validation du graphe refuse un nom absent de cette liste [C `nodes.py:567-569`] : `take` dépose le latent à la racine de `in1`, jamais dans un sous-dossier.

**Code** (`video.py`)

```python
def text_cond_graph(texts: dict[str, str], kind: str, prefix: str) -> dict
    # kind "flux2" : CLIPLoader(qwen_3_4b, type="flux2") ; kind "wan" : CLIPLoader(umt5, type="wan")
    # un CLIPTextEncode + un SaveConditioning(filename_prefix=f"{prefix}/{cle}") par texte
def keyframe_graph_c(cond_name, width, height, seed, refs=(), steps=4, prefix="key",
                     ref_megapixels=1.0) -> dict
    # comme keyframe_graph, mais ConditioningLoader au lieu de CLIPLoader + CLIPTextEncode
```

`comfy.py` :

```python
SERVER_FLAGS = ["--disable-metadata", "--disable-pinned-memory"]   # + "--disable-dynamic-vram" en réserve
def take(server, produced_path, dest: str) -> str
    # DÉPLACE un fichier de server.out vers dest ∈ {"embeddings" (commun), "in0", "in1"} ; à la racine pour in0/in1 ;
    # renvoie le nom à donner au nœud. Pour un fichier nécessaire aux deux serveurs, ne pas utiliser take :
def share(path, servers) -> str
    # COPIE un fichier vers le dossier d'entrée de chaque serveur (put_image sur chacun) ; renvoie le nom commun
def find_conds(server, prefix) -> list[str]                   # glob f"{server.out}/{prefix}_*_.safetensors"
```

- `--disable-metadata` : sinon `SaveImage` et `SaveLatent` écrivent le prompt (donc des éléments de la description de la mère) dans les métadonnées des fichiers [C `nodes.py:531-541`, `cli_args.py:217`].
- `--disable-pinned-memory` : chaque processus pourrait épingler jusqu'à ~15 Gio sur 31 Gio [C `model_management.py:1690-1698`, `cli_args.py:207`].

**Fiches de référence** (FLUX.2 klein, sur le GPU 0, avant les images clés)

| Fiche | Taille | Références | Gabarit (3.6) |
|---|---|---|---|
| `C{k}_body` : corps entier de chaque personnage | 832x1248 | aucune | « Full-body character reference… » |
| `C{k}_face` : visage | 832x1040 | `[C{k}_body]` | « Head-and-shoulders portrait of the same person as in image 1… » |
| `P{k}` : plaque de lieu, vide | format du clip (1248x720 ou 720x1248) | aucune | « Wide establishing view of an empty, deserted … » (formulation positive, 3.7) |

Au plus 3 personnages × 2 + 3 lieux = 9 fiches. Les fiches produites par le GPU 0 servent aux deux serveurs (`LoadImage` lit le dossier d'entrée de **son** serveur, et chaque GPU fait la moitié des images clés) : chacune est **copiée** dans `in0` et dans `in1` (`share`, c'est-à-dire `put_image` vers les deux serveurs), pas déplacée par `take`.

**Contrôles** : image non noire ni unie (moyenne de luminance entre 0,06 et 0,94, écart-type > 0,04, pas de NaN) ; sinon nouvelle graine (+1000), une fois. **Plaques de lieu** : nombre de personnes visibles = 0 (contrôle de vision de 2.6) avant de s'en servir comme références, car une personne sur une plaque se propagerait dans tous les plans du lieu ; sinon nouvelle graine, puis plaque abandonnée (plans du lieu sans référence de lieu).

### 2.6 E5 : images clés (FLUX.2 [klein] 4B)

**Modèle** : `flux-2-klein-4b.safetensors` + `qwen_3_4b.safetensors` + `flux2-vae.safetensors` (dépôt `Comfy-Org/Flux-2-Klein-4B`, anciennement `Comfy-Org/flux2-klein` qui redirige en HTTP 307 ; Apache 2.0, libre d'accès ; tailles 7 751 105 712, 8 044 982 048 et 336 211 292 octets confirmées [C API HF, 2026-12-06]), cache existant `vocalia-poids-images` (16,1 Go) [C `cache.py`, `docs/RESULTS.md`]. Le cache reste valide : `snapshot_download` suit la redirection. Graphe existant `keyframe_graph` : 4 étapes, euler, `Flux2Scheduler`, `ReferenceLatent` enchaînés [C `video.py:31-60`].

**Références** : d'après le tableau « Which Model to Choose? » de BFL : klein « Up to 4 » ; max, pro et flex « Up to 8 (API), 10 (playground) » ; dev « Recommended max 6 » [C https://docs.bfl.ai/flux_2/flux2_overview, lu le 2026-12-06]. On en donne 3 au plus. Dans ComfyUI, la première `ReferenceLatent` est « image 1 » (méthode « index », pas de 10, comme le code de BFL) [C `comfy/model_detection.py:287-288`, `comfy/ldm/flux/model.py:431-433`, flux2 `sampling.py:76`]. Choix par Python :

| Cadrage | Références |
|---|---|
| gros plan ou détail avec un personnage | `[Ck_face]` |
| plan moyen | corps des personnages présents, puis plaque du lieu s'il reste une place |
| plan large | corps des personnages + plaque du lieu |
| sans personnage | plaque du lieu |
| gros plan d'objet | aucune |

Chaque référence est ramenée à 1 Mpx (`video.py:44`), soit ~4 000 jetons de plus par référence [E] ; tester 0,5 Mpx en M4 (temps et ressemblance).

**Paramètres** : taille `SIZES[fmt]["key"]` (1248x720 ou 720x1248) ; graine du plan = base + n ; une candidate en v1. Style « cinema » : convertir l'image clé en niveaux de gris (PIL `convert("L").convert("RGB")`) avant Wan.

**Image donnée à Wan** : `WanImageToVideo` réduit l'image de départ en **bilinéaire** avec recadrage centré (`common_upscale(..., "bilinear", "center")`) [C ComfyUI e99239b `comfy_extras/nodes_wan.py:48`], et `common_upscale` passe alors par `torch.nn.functional.interpolate` sans antialiasing [C `comfy/utils.py:1166`] : une réduction de 1,5× crée du repliement sur les traits fins (cheveux, aquarelle, contours de dessin animé), qui se retrouve dans la première image du plan. Le pilote réduit donc lui-même l'image clé à 832x480 ou 480x832 en Lanczos (PIL `Image.resize(..., Image.LANCZOS)`) avant `put_image` (l'image clé pleine taille reste pour l'affiche et les planches). Autre option : `ImageScale` en `lanczos` dans le graphe.

**Répartition** : les deux serveurs font chacun la moitié des images clés (GPU 0 a fait les fiches ; il copie les fiches vers le GPU 1). Le GPU 1 a d'abord encodé tous les prompts Wan avec umt5, puis `/free`.

**Temps** [E] : ~12 s sans référence, ~20 à 28 s avec 1 référence, ~35 à 45 s avec 2 ; central 25 s. 31 images clés + 6 fiches sur 2 GPU ≈ 8 min.

**Contrôles et repli** : contrôle numérique de 2.5 ; échec ou image rejetée → nouvelle graine ; second échec → prompt réduit (lieu seul, sans personnage).

**Contrôle de vision dès la v1** (phase 1, après les images clés) : rien ne vérifiait sinon que les images clés sont sans texte et ont le bon nombre de personnes. Ministral 3 8B en mode vision (encodeur 0,4B déjà dans le cache) recharge ~2 min [E] et répond au prompt 3.3.5 réduit à `people` et `text` ; une image avec du texte, ou avec un nombre de personnes ≠ attendu (tolérance 1 en plan large), est refaite une fois avec une nouvelle graine. Autre candidat : Florence-2 (MIT annoncé) [À VÉRIFIER : licence, `trust_remote_code`, compatibilité transformers 5.20]. La fiabilité du vérificateur est mesurée au banc (annexe A, point 5) ; tant qu'elle n'est pas établie, un refus ne déclenche qu'une seule nouvelle tentative et un avertissement.

v2 : 2 candidates + vérificateur complet (prompt 3.3.5 : style, défauts, note `match`), seulement si FLUX met ≤ 30 s par image (mesure M3) et si Jonathan valide l'accord du vérificateur sur ~30 images.

### 2.7 E6 : animation Wan 2.2 en pipeline à deux étages, RIFE dans le graphe

**Modèles** (caches existants) :

| Fichier | Cache | Taille |
|---|---|---|
| `Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf` + LoRA `wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors` + `umt5_xxl_fp8_e4m3fn_scaled.safetensors` | `vocalia-poids-video-haut` | 17,6 Go |
| `Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf` + LoRA bruit faible + `wan_2.1_vae.safetensors` | `vocalia-poids-video-bas` | 11,1 Go |
| `rife_v4.25.safetensors` (+ `rife_v4.26`, `film_net_fp16` pour comparer et en repli) | `vocalia-poids-clip-outils` (nouveau) | 114 Mo |
| À comparer : `wan2.2_i2v_A14b_{high,low}_noise_lora_rank64_lightx2v_4step_1022.safetensors` (dépôt `lightx2v/Wan2.2-Distill-Loras`, Apache 2.0, libre d'accès, modifié le 2026-10-16 ; 634 645 944 + 739 472 104 octets) [C API HF, 2026-12-06] | banc M3 seulement ; dans un cache si retenu | 1,37 Go |

Les LoRA du cache sont la v1 repackagée par Comfy-Org. lightx2v a publié depuis la version « 1022 » ci-dessus ; le gain de mouvement qu'on lui prête n'est pas vérifié, et sa prise en charge par `LoraLoaderModelOnly` est [V]. Comparaison au banc M3 : même image, même graine, mouvement YDIF et planche de vignettes ; garder la meilleure et consigner la décision dans `docs/DECISIONS.md`.

Licences : Wan 2.2 et ses GGUF, LoRA lightx2v (Comfy-Org) : Apache 2.0, libres d'accès [C `docs/VERIFICATIONS.md`] (dépôts `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` et `Comfy-Org/Wan_2.1_ComfyUI_repackaged` renommés `Comfy-Org/Wan-2.2` et `Comfy-Org/Wan-2.1`, redirection HTTP 307, Apache 2.0 [C API HF, 2026-12-06]) ; RIFE 4.25/4.26 : MIT (poids Practical-RIFE, README:16), republiés en safetensors par Comfy-Org (« mit-and-apache-2.0 », dépôt non soumis à acceptation, révision `aa7009be4d1471ea0bac91d6fe4d7e4b637cbbfc`), **identiques tenseur par tenseur** aux originaux (158 tenseurs, écart maximal 0,0) [M].

**Réglages Wan** (inchangés) : 4 étapes, coupure 2/2, shift 5, euler/simple, cfg 1 [C `video.py:63-91`]. À cfg = 1, ComfyUI saute le passage négatif [C `comfy/samplers.py:610`] : le négatif peut être `ConditioningZeroOut` du positif.

**Pourquoi deux étages (« un expert par GPU »)** : en mode naïf (chaque serveur fait des plans complets), chaque serveur garde en RAM l'expert inactif (9,65 Go, ComfyUI-GGUF le recopie en mémoire ordinaire [C ComfyUI-GGUF `nodes.py:92-121`]), les patchs LoRA (2,46 Go, sur CPU [C `nodes.py:46`]), umt5 (6,74 Go), le VAE et le processus : ≈ 21 Go par serveur, ≈ 43 Go pour deux, plus que les 31 Gio de la machine → évictions, rechargements disque à chaque plan, risque d'arrêt faute de mémoire [E]. Avec un expert par GPU : ~4 à 5 Go de RAM par serveur, aucun rechargement **depuis le disque** pendant l'animation, VRAM ≈ 9,65 Go + 3 à 4 Go d'activations sur 15 [E].

**Mémoire du VAE Wan : l'expert peut être en partie déchargé à chaque plan.** ComfyUI v0.47.3 réserve la mémoire du VAE Wan 2.1 d'après ses estimations : décodage `(2200 si trames latentes ≤ 4 sinon 7000) × h × l × 64 × octets`, encodage `(1500 si ≤ 4 sinon 6000) × H × L × octets` [C `comfy/sd.py:891-892`]. Le VAE tourne en fp16 sur T4 (`vae_dtype` : bf16 refusé, fp16 accepté en capacité 7.5) [C `model_management.py:1287-1302`]. À 832x480 : décodage 7000 × 60 × 104 × 64 × 2 ≈ **5,6 Go**, encodage 6000 × 480 × 832 × 2 ≈ **4,8 Go**. Un expert de 9,65 Go plus 5,6 Go dépasse les ~15 Go d'une T4 : `load_models_gpu` déchargera une partie de l'expert faible à chaque décodage (GPU 1), et peut-être de l'expert fort à chaque encodage de `WanImageToVideo` (GPU 0, 9,65 + 4,8 Go, à la limite), puis les rechargera au plan suivant. Le rechargement se fait depuis la RAM (ComfyUI-GGUF y garde une copie) : quelques secondes par plan attendues [E], à mesurer.
- GPU 1 : `VAEDecodeTiled` au lieu de `VAEDecode`. **Attention** : l'estimation ne dépend du nombre d'images que par le seuil « ≤ 4 trames latentes » ; un découpage temporel seul de 32 images (8 trames latentes) garde l'estimation à 5,6 Go. Réglages qui la font vraiment baisser : `temporal_size = 16` (4 trames latentes) avec `tile_size = 1024` (pas de découpage spatial à 832x480) → 2200 × 60 × 104 × 64 × 2 ≈ 1,8 Go ; ou `tile_size = 512` (tuiles de 64 latents) avec `temporal_size = 32` → 7000 × 60 × 64 × 64 × 2 ≈ 3,4 Go [C `nodes.py:348-381` `VAEDecodeTiled`, `sd.py` `_tile_bounded_shape` ; calcul]. Coutures temporelles ou spatiales et temps de décodage : [V] en M3 (comparer au `VAEDecode` d'un même latent).
- GPU 0 : `WanImageToVideo` n'a pas de version tuilée. Mesurer en M3, avec `GpuSampler` et le temps de chaque plan, s'il y a déchargement ; si oui, intégrer le coût du rechargement dans le rythme `r` (4.5).

**Graphe du GPU 0** (`wan_high_graph`)

```python
def wan_high_graph(image, cond_pos, width, height, frames, seed, prefix, shift=5.0, steps=4, split=2) -> dict:
    return {
      "hi":  {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": WAN_HIGH}},
      "hil": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["hi", 0], "lora_name": LORA_HIGH, "strength_model": 1.0}},
      "his": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["hil", 0], "shift": shift}},
      "pos": {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_pos}},
      "neg": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}},
      "vae": {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}},
      "img": {"class_type": "LoadImage", "inputs": {"image": image}},
      "i2v": {"class_type": "WanImageToVideo", "inputs": {"positive": ["pos", 0], "negative": ["neg", 0], "vae": ["vae", 0],
              "start_image": ["img", 0], "width": width, "height": height, "length": frames, "batch_size": 1}},
      "k1":  {"class_type": "KSamplerAdvanced", "inputs": {"model": ["his", 0], "add_noise": "enable", "noise_seed": seed,
              "steps": steps, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "positive": ["i2v", 0],
              "negative": ["i2v", 1], "latent_image": ["i2v", 2], "start_at_step": 0, "end_at_step": split,
              "return_with_leftover_noise": "enable"}},
      "sl":  {"class_type": "SaveLatent", "inputs": {"samples": ["k1", 0], "filename_prefix": f"{prefix}/lat"}},
      "sp":  {"class_type": "SaveConditioning", "inputs": {"conditioning": ["i2v", 0], "filename_prefix": f"{prefix}/pos"}},
      "sn":  {"class_type": "SaveConditioning", "inputs": {"conditioning": ["i2v", 1], "filename_prefix": f"{prefix}/neg"}},
    }
```

Le conditionnement de sortie de `WanImageToVideo` porte `concat_latent_image` et `concat_mask` [C `comfy_extras/nodes_wan.py:55-60`], que `SaveConditioning` sait enregistrer (options tensorielles) [C `nodes_cond.py:114-124`].

**Graphe du GPU 1** (`wan_low_graph`)

```python
def wan_low_graph(latent_name, cond_pos, cond_neg, seed, prefix, shift=5.0, steps=4, split=2,
                  interp=2, rife="rife_v4.25.safetensors") -> dict:
    g = {
      "lo":  {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": WAN_LOW}},
      "lol": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["lo", 0], "lora_name": LORA_LOW, "strength_model": 1.0}},
      "los": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["lol", 0], "shift": shift}},
      "pos": {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_pos}},
      "neg": {"class_type": "ConditioningLoader", "inputs": {"conditioning_name": cond_neg}},
      "lat": {"class_type": "LoadLatent", "inputs": {"latent": latent_name}},
      "k2":  {"class_type": "KSamplerAdvanced", "inputs": {"model": ["los", 0], "add_noise": "disable", "noise_seed": seed,
              "steps": steps, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "positive": ["pos", 0],
              "negative": ["neg", 0], "latent_image": ["lat", 0], "start_at_step": split, "end_at_step": 10000,
              "return_with_leftover_noise": "disable"}},
      "vae": {"class_type": "VAELoader", "inputs": {"vae_name": WAN_VAE}},
      "decode": {"class_type": "VAEDecodeTiled", "inputs": {"samples": ["k2", 0], "vae": ["vae", 0],
              "tile_size": 1024, "overlap": 64, "temporal_size": 16, "temporal_overlap": 4}},   # réglages [V], voir plus haut
      "vfi_model": {"class_type": "FrameInterpolationModelLoader", "inputs": {"model_name": rife}},
      "vfi": {"class_type": "FrameInterpolate", "inputs": {"interp_model": ["vfi_model", 0], "images": ["decode", 0],
              "multiplier": interp}},
      "save": {"class_type": "SaveImage", "inputs": {"images": ["vfi", 0], "filename_prefix": prefix}},
    }
    return g
```

- `KSamplerAdvanced` ne renvoie que `{"samples": …}` (copie du latent d'entrée) [C `nodes.py:1600-1603`], et `WanImageToVideo` produit un latent sans autre clé : `LoadLatent` (qui renvoie `{"samples": tensor.float()}`) est équivalent au branchement direct [C `nodes.py:579-585`]. **Équivalence à mesurer** : un même plan, même graine, en graphe unique (`i2v_graph`) et en deux étages ; PSNR attendu ≥ 35 dB [V].
- Fichiers échangés par plan : latent ~8,4 Mo, conditionnements ~8 à 17 Mo (umt5 512 × 4096 + latent de concaténation) [E].
- RIFE natif : 5 blocs (4.25, 4.26 ; les 4.7 à 4.22 sont refusés), fp16 sur T4 (`should_use_fp16` vrai en capacité 7.5), sortie (n − 1) × 2 + 1 images, **images d'origine recopiées à l'identique** (indices pairs) [C `nodes_frame_interpolation.py`, M sur CPU : 5 → 9 images, `torch.equal` vrai, erreur de l'image calculée 0,0043 contre 0,0226 pour un fondu]. Coût : 18,9 GFLOPs par image calculée à 832x512 [M] → 2 à 4 s de GPU par plan [E]. Le résultat reste en float32 sur CPU : ~0,8 Go de RAM par serveur.
- Le nœud natif ne détecte pas les coupes de scène : `scdet` sur le plan (2.8).

**Pilote Python** (`clip.py`)

```python
def animate(shots, s0, s1, deadline, state) -> None
    # étage 0 (fil 1) : pour chaque plan à faire, dans l'ordre : clé réduite en Lanczos à la taille Wan -> put_image ->
    #                   run(wan_high_graph, prefix=f"p{n:03d}_t{essai}") -> take(latent relevé sous "latents" -> racine de "in1"),
    #                   find_conds(s0, prefix) -> take(-> "embeddings") -> file d'attente
    # étage 1 (fil 2) : prend dans la file -> run(wan_low_graph) -> PNG (32 i/s) -> encode (image2, 5.1) -> contrôles (2.8) ->
    #                   sauvegarde (4.7) -> efface PNG, latent, conds
    # deadline.can_start(rythme_mesuré × 1,3 + post_estimé) avant chaque plan de l'étage 0 ;
    # entre deux plans : POST {k, N, rythme} sur progress_url ; réponse {"stop": true} -> arrêt propre (1.5, point 9)
```

Préfixes uniques par plan **et par tentative** : le compteur de `SaveImage` repart du plus grand numéro existant pour un même préfixe ; deux tentatives sous le même préfixe mélangeraient leurs images dans le motif `%05d` de l'encodage.

- Les plans réutilisables (refrain 1) passent en premier, puis l'ordre chronologique : si l'échéance coupe, le début du clip et le refrain sont faits.
- Les plans dont le segment est enchaîné (option `continue_from`, désactivée par défaut) ne sont pas pris en charge en v1.
- Équilibre estimé (central, 73 images) : étage 0 ≈ 248 s, étage 1 ≈ 286 s → un plan toutes les ~4,8 min [E]. Si l'étage 1 est nettement plus lent à la mesure, déplacer `VAEDecode + FrameInterpolate` vers le GPU 0 pour un plan sur deux : le GPU 1 enregistre alors le latent final avec `SaveLatent`, et le GPU 0 le décode (`LoadLatent → VAEDecode → FrameInterpolate → SaveImage`) entre deux passages de l'expert fort.

**Plan B (secours)** : deux serveurs indépendants faisant des plans complets, groupés par lots de 4 à 6 plans et par phase (umt5 + encodage VAE → expert fort → expert faible → décodage, `/free` entre les phases). Même débit (~5,15 min par plan [E]), plus de RAM, mais continue si un GPU tombe. Basculer automatiquement après deux erreurs ComfyUI consécutives sur un même étage.

**Options à mesurer** : `--use-sage-attention` (SageAttention 1.0.6, BSD-3, Triton pur, 20 Ko ; gain **non chiffré tant qu'il n'est pas mesuré**). Que le notebook Isi-dev l'active sur T4 (patch `PathchSageAttentionKJ` de KJNodes, triton 3.2.0, sageattention 1.0.6 [C `wan2_2/wan22_Lightx2v.ipynb`]) ne prouve pas qu'il s'exécute sur sm75 : ComfyUI intercepte toute exception de `sageattn` et repasse **en silence** sur l'attention PyTorch (message « Error running sage attention: …, using pytorch attention instead ») [C `comfy/ldm/modules/attention.py:744-749`], et la description PyPI de la 1.0.6 dit « optimized for RTX4090 and RTX3090 GPUs. Performance improvements may not be significant on other GPU architectures » [C PyPI]. En M3 : chercher ce message dans `comfy{gpu}.log` et comparer les s/it avec et sans l'option. `--disable-dynamic-vram` si des rechargements ou fuites apparaissent avec ComfyUI-GGUF (DynamicVRAM est actif par défaut [C `main.py:285-322`]).

### 2.8 E7 : contrôles par plan et repli

**Encodage du plan** : PNG (32 i/s) → `clip/plans/plan_NNN.mp4` (H.264 CRF 14, veryfast, yuv420p ; conversion par défaut BT.601 non marquée, que le montage convertit en BT.709) : commande 5.1.

**Contrôles** (`video.qa` adapté). Tous les contrôles **de contenu** se font ici, plan par plan, avec les seuils finaux : c'est le seul moment où l'on peut encore régénérer. Au contrôle final (2.10), ces critères ne sont plus que des avertissements.
- nombre d'images **exactement** égal à `(frames_src − 1) × 2 + 1`, mesuré par ffprobe (le `video.qa` actuel ne refuse que « < attendu − 1 » [C `video.py:132`] et laisserait passer en silence l'image en trop du démultiplexeur concat, 5.1) ;
- images noires (`blackdetect=d=0.2:pix_th=0.08`) ≤ 0,3 s ;
- images figées, **sur les images d'origine** (indices pairs) avec le détecteur du contrôle final (`freezedetect=n=-55dB:d=0.75`) : ≤ 1,0 s au total (au lieu de ≤ 50 % du plan, soit jusqu'à 2,5 s acceptées, alors que le contrôle final faisait échouer tout le clip au-delà de 1,5 s, après ~3 h de GPU) ;
- mouvement : YDIF moyen calculé **sur les images d'origine** (indices pairs : `select='not(mod(n\,2))'`), seuil 0,4 [C `video.py:122-141`]. Sur la vidéo à 32 i/s, la différence entre images voisines est à peu près divisée par deux : ne pas appliquer le seuil tel quel ;
- coupe dans le plan : `scdet` sur le plan, score ≥ 15 hors des bords → plan suspect ;
- transformation progressive (visage qui fond, personnage qui change, défaut courant à 4 étapes, que seule la planche de Jonathan montrerait sinon) : similarité entre la première et la dernière image d'origine. v1 : SSIM de la luminance (calcul numpy, aucun modèle), seuil large (plan suspect si SSIM < 0,15 hors mouvement de caméra `orbit`/`pan_*`) [E] ; v2 : distance d'embeddings DINOv2 ou SigLIP (Apache 2.0 [À VÉRIFIER]), plus robuste aux mouvements de caméra. Seuils à calibrer sur les plans du banc M3/M4 ; un plan suspect est refait avec une nouvelle graine ;
- pas de NaN ni d'image uniforme (moyenne et écart-type de luminance).

**Repli, dans l'ordre**
1. Échec ou plan rejeté → refaire le plan avec la graine + 1000 (une fois).
2. Coupe détectée dans le plan → interpoler ce plan avec FILM (`film_net_fp16`, ~96 fois plus coûteux que RIFE : 25 à 50 s par plan [E]) ou `minterpolate` (5.7) qui gère les changements de scène ; sinon refaire.
3. Deuxième échec → le segment reprend un plan voisin de la même section avec la variation `miroir` ou la fenêtre de fin (jamais de zoom sur image fixe), **dans les plafonds de 2.3** (3 utilisations, 20 s d'écart, 40 % du clip) ; sinon plan de secours (3.3.6, point 6), soumis aux mêmes contrôles de mouvement ; `meta.shots_fallback += 1`.
4. Plus de 20 % des plans en repli → échec du job (« trop de plans ratés »), avec la planche des plans pour Jonathan.

**Encodage** : nouvelle fonction `video.encode_seq(prefix, dst, fps=32, crf=14, preset="veryfast")` sur le démultiplexeur image2, avec contrôle strict du nombre d'images (5.1) ; `video.encode` (démultiplexeur concat, `-preset medium` codé en dur [C `video.py:106`]) reste pour le banc à 16 i/s, où elle donne le bon compte.

**Planche par plan** : `video.contact_sheet` existe [C `video.py:144-150`] ; une seule planche globale suffit (2.10).

### 2.9 E8 : montage et affiche (fichier `montage.py`)

Port direct du prototype testé `scratchpad/wf-clip/scripts/montage.py` (fonctions `build_graph`, `crop_scale`, `build_ass`, `glyph_coverage`, `video_bitrate_cap`, `audio_args`, `encode`, `build_poster`), avec trois ajouts : CAS, styles déterministes, définition de sortie.

**Signatures**

```python
def crop_scale(var, iw, ih, W, H, in_matrix="bt601") -> list[str]
def build_graph(segs, fps, W, H, shot_dims, ass_path=None, fonts_dir=None, fade_out_s=0.8, total_frames=None,
                transition="fade", in_matrix="bt601", style_post="", sharpen=0.4) -> tuple[list[str], str, str, int]
def build_ass(lines, W, H, path, lead=0.6, tail=0.5, sweep=True) -> dict
def glyph_coverage(lines, font_paths) -> list[str]
def video_bitrate_cap(duration_s, W, H, budget_mb=60.0, audio_kbps=192) -> int
def audio_args(song) -> list[str]
def encode(inputs, graph, vlabel, song, dst, fps, W, H, duration_s, title=None, preset="slow", crf=20,
           threads_per_input=2) -> dict
def build_poster(key_png, title, W, H, fonts_dir, dst, workdir) -> str
```

**Définition de sortie**

| Format | Plans Wan | Sortie par défaut | Recadrage avant mise à l'échelle |
|---|---|---|---|
| 16:9 | 832x480 | 1280x720 | `crop=832:468:0:6` (2,5 % de hauteur) |
| 9:16 | 480x832 | 720x1280 | `crop=468:832:6:0` |
| Import long (plafond de débit < 1 500 kb/s, environ au-delà de 5 min) | | 832x480 ou 480x832 natif | aucun |

Choix 1280x720 plutôt que 1248x720 (facteur 1,5 exact) : vrai 16:9, sans bandes dans les lecteurs ; le recadrage de 6 lignes est invisible. Les mesures de qualité de l'agrandissement ont été faites en 1248x720 ; lanczos + CAS se comporte de même [E].

**Agrandissement** : lanczos dans `crop_scale` (avec la conversion BT.601 → BT.709) puis `cas=strength=0.4:planes=1` (luma seule) une seule fois dans la chaîne finale, avant le karaoké (on n'accentue pas les lettres). Mesures (moyenne de 2 clips Wan Lightning, PSNR-Y / SSIM / scintillement TDE) : lanczos 38,24 / 0,983 / 0,809 ; lanczos + CAS 38,70 / 0,984 / 0,850 ; Real-ESRGAN general-x4v3 seul 31,42 / 0,946 / 1,178 ; animevideov3 seul 35,14 / 0,965 / 1,044 ; animevideov3 à 50 % 38,92 / 0,981 / 0,823 [M]. CAS 0,9 crée des halos (TDE +31 %) : rester entre 0,3 et 0,5 [M]. Coût : +1 à 1,5 s de CPU pour 81 images [M]. Testé dans la commande complète en 1280x720 (essai du 2026-12-05 : 192 images, 12,000 s vidéo et audio, 4,6 s) [M].

**Option désactivée « dessin animé »** : realesr-animevideov3 (BSD-3, 2,5 Mo, SHA-256 `b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d`) en fp16 par spandrel (déjà installé avec ComfyUI), mélangé à 50 % avec le lanczos, sur les images à 16 i/s **avant** RIFE. Cela impose de sortir RIFE du graphe Wan pour ces clips (graphe `LoadVideo → GetVideoComponents → FrameInterpolate → SaveImage`, [V] que `LoadVideo` voit un fichier copié après le démarrage). Conditions : Jonathan valide une planche sur de vrais plans Vocalia, la marge de temps le permet, rétro-projection ≥ 33 dB. Ne pas installer le paquet pip `realesrgan` : basicsr 1.4.2 importe `torchvision.transforms.functional_tensor`, supprimé en torchvision 0.17 [C].

**Styles déterministes** (chaîne `style_post`, testés le 2026-12-05 [M])

| Style | Filtre ajouté avant CAS | Effet mesuré |
|---|---|---|
| `cinema` (noir et blanc) | `hue=s=0,` | saturation moyenne 0 (SATAVG = 0) |
| `retro` | `curves=preset=vintage,noise=c0s=7:c0f=t,` | commande valide, grain temporel sur la luma |
| autres | rien | |

**Karaoké ASS** (`build_ass`, testé [M])
- `PlayResX/Y` = définition de sortie, `WrapStyle: 0`, `ScaledBorderAndShadow: yes`, `YCbCr Matrix: TV.709`.
- Couleurs de la charte : chanté abricot `#FFB547` (`&H0047B5FF`), à chanter crème `#FFF6EC`, contour prune `#2B1838`, ombre prune transparente.
- Taille : 16:9 = 7,5 % de la hauteur (54 px en 720p), marge basse 6 % ; 9:16 = 8,5 % de la largeur (61 px en 720x1280), marge basse 20 % (au-dessus de la barre de réponse des statuts WhatsApp). Contour 9 %, ombre 4,5 % de la taille.
- Un événement par vers affichable : apparition 0,6 s avant le premier mot, disparition 0,5 s après le dernier, sans chevauchement, `\fad(120,150)`. Balises calculées depuis les temps absolus arrondis au centième (aucune dérive) : `{\k avance}{\kf durée}mot{\k pause}`.
- Vers sans surlignage mot par mot (2.1) : texte entier sans `\k`.
- **Hébreu** : style `Hebreu` (police Vocalia Hebreu) avec `Encoding = -1` (direction de base détectée, mise en page du texte entier) ; **`\k` au lieu de `\kf`** pour toute ligne contenant de l'hébreu ou de l'arabe. Mesuré avec libass 0.17.1 : avec `Encoding=1`, les mots déjà chantés apparaissent à gauche (ordre faux) ; avec `-1`, à droite (juste) ; un `\kf` dans un mot hébreu se remplit de gauche à droite [M, C libass `ass_shaper.c` et Changelog 0.16.0].
- **Lignes mixtes (marques de direction)** : avec `Encoding -1`, libass choisit la direction de base d'après le premier caractère fort de la ligne. Dans une chanson en hébreu mélangée d'anglais, d'espagnol ou d'italien, les expressions restent en lettres latines [C `lyrics.py:87-88` et `:138` « gardés tels quels »] et la consigne les place « en début ou en fin de vers » [C `lyrics.py:84`] : un vers « Happy birthday, יום הולדת שמח » prend alors une base gauche-droite et se lit dans le mauvais ordre. Mesuré avec la libass locale : sans marque, base LTR (faux) ; avec U+200F (RLM) en tête, base RTL (juste), et `\k` surligne bien le premier mot logique [M, `scratchpad/review_bidi/out.png`]. Règle : toute ligne rendue dans le style `Hebreu` commence par U+200F si la chanson est en hébreu (`language == "he"`), par U+200E (LRM) sinon (chanson française dont un vers commence par un mot en alphabet hébreu, cas des paroles écrites par la mère). `VocaliaHebreu.ttf` contient U+200E et U+200F ; `VocaliaTexte.ttf` et `VocaliaTitre.ttf` n'en ont pas [M fontTools, 2026-12-06] : les marques ne vont donc que dans les lignes du style `Hebreu`, et `glyph_coverage` exclut U+200E et U+200F.
- Expressions translittérées dans une chanson en français (« Gam zou lé-tova ») : style `Texte`. L'affirmation « aucune écriture de droite à gauche à mélanger » ne vaut que pour les paroles écrites par le LM : des paroles écrites par la mère (« J'écris mes propres paroles ») peuvent mêler l'alphabet hébreu à une chanson en français (règle ci-dessus). Bancs à ajouter : une ligne mixte hébreu + latin dans chaque sens, et une ligne en yiddish (alphabet hébreu).
- **Traduction (chanson en hébreu, option)** : la mère lit le français, mais le clip n'afficherait que l'hébreu. Seconde ligne plus petite (style `Texte`, ~60 % de la taille, au-dessus du vers chanté), avec la traduction française du vers de même indice `n`. La traduction est écrite « vers par vers, avec les mêmes balises » [C `lyrics.py:117`] ; si le nombre de vers de la traduction diffère de celui des paroles, aucune traduction n'est affichée. Suppose que le Worker transmette `translation` (1.5, point 2).
- Vers de plus d'environ 34 caractères en 9:16 : couper en deux événements (sinon 3 lignes à l'écran).
- `glyph_coverage` (fontTools) : un caractère absent des polices → pas de karaoké (U+200E et U+200F exclus du contrôle).

**Deux versions** : les sous-titres sont gravés dans l'image, on ne peut plus les retirer. Quand le karaoké est actif, le montage encode aussi `clip_sans_paroles.mp4` à partir des mêmes plans (même graphe sans `ass=`) : +5 à 9 min de CPU [E], **comptées dans la session donc dans le quota GPU** (Kaggle compte la durée de la session, pas l'usage du GPU), environ 3 à 5 % d'un clip de 3 min. Si ce coût gêne, le notebook CPU de 5.8 peut produire cette version à la demande, hors quota GPU [V]. Quand le karaoké est désactivé, une seule version et `meta.karaoke.reason` pour le message doux du site.

**Format vertical et statuts** : la composition « headroom » ignorait les bandes couvertes par l'interface des stories (environ 14 % en haut, 20 % en bas [E, à vérifier sur un téléphone]). Pour le 9:16 : visages et sujet dans la bande de 20 % à 80 % de la hauteur (gabarit COMPOSITION, 3.7) ; le karaoké est déjà au-dessus de la marge basse de 20 %. Un statut WhatsApp est limité à 90 s (FAQ WhatsApp citée en 6.6, non revérifiée le 2026-12-06) alors qu'un clip standard dure 3 min : produire sur CPU un extrait de 60 à 90 s (premier refrain, fondus d'entrée et de sortie, commande 5.8) à côté du clip 9:16, en v2 par le notebook CPU de 5.8.

**Polices** : les woff2 du site sont des sous-ensembles variables sans aucune lettre hébraïque (Atkinson 215 glyphes, Fraunces 221, 0 hébreu) [M fontTools]. `prep_fonts.py` fige des TTF statiques, à committer dans `kaggle/fonts/` avec les textes OFL :

| Fichier | Source | Instance | Taille |
|---|---|---|---|
| `VocaliaTexte.ttf` (« Vocalia Texte ») | `site/fonts/atkinson-next-var.woff2` (OFL 1.1) | wght 700 | 31 348 o |
| `VocaliaTitre.ttf` (« Vocalia Titre ») | `site/fonts/fraunces-var.woff2` (OFL 1.1) | wght 700, opsz 72 | 36 812 o |
| `VocaliaHebreu.ttf` (« Vocalia Hebreu ») | Noto Sans Hebrew `[wdth,wght]` (OFL 1.1, google/fonts) | wght 700 | 47 724 o |

Aucune des trois licences ne déclare de nom réservé, l'instanciation et le renommage sont permis [C].

**Encodage** : commande 5.2. Plafond de débit : `cap = min(3500 si 720p sinon 1800, 60 Mo × 8000 / D × 0,97 − 192)` kb/s (3 min en 720p → 2 394 kb/s, ~58 Mo au plus ; import de 8 min → 778 kb/s, d'où la bascule en 480p) [M]. WhatsApp : 64 Mo au plus pour une vidéo envoyée ou transférée, 2 Go en document, statut 90 s [C FAQ WhatsApp, 2026-12-05]. Audio : `-c:a copy` si le fichier **d'origine** est en AAC-LC (flux identique octet pour octet, décalage 0 ms [M]), sinon `-c:a aac -b:a 192k -ac 2` depuis le WAV de `fetch_audio` (ou `chanson.flac`), sans aucun filtre audio. Pas de `-shortest` : la vidéo a exactement la bonne longueur.

**Affiche** (`build_poster`, testé en français et en hébreu [M]) : image clé FLUX du premier refrain (plus nette que la vidéo), `scale=…:force_original_aspect_ratio=increase,crop`, bande prune floue en dessin vectoriel ASS, titre en Vocalia Titre (ou Vocalia Hebreu avec `Encoding -1` et la marque de direction ci-dessus), signature « VOCALIA » en abricot, JPEG `-q:v 3` (~125 Ko en 1280x720). Fichier `affiche.jpg`. Pour un import sans titre saisi, le titre vient du nom de fichier [C `engine.js` `importSong`, l. 163] : « 03 - Artiste - Titre » finirait sur l'affiche. Utiliser `clean_import_title` (numéro de piste et préfixe « Artiste - » retirés), et ce même titre nettoyé partout.

**Mémoire et temps** [M, synthétique] : 48 entrées en 720p → 1,95 Go de mémoire au pic, graphe de 10 274 caractères passé en argument (pas `-filter_complex_script`, déprécié en ffmpeg 7). Encodage de 3 min en 1280x720 à 32 i/s : 269 s (slow) ou 234 s (medium) sur 4 cœurs ; prévoir 1,5 à 2 fois plus sur de vraies images [E]. Au-delà d'environ 100 entrées (import long), monter section par section en intermédiaire sans perte puis assembler.

### 2.10 E9 : contrôles finaux, planches, résultat (fichier `clip_qa.py`)

Port de `qa_final.check` [M sur 3 bancs : 75 s 16:9 16 i/s, 75 s 9:16 32 i/s en hébreu, 3 min 720p 32 i/s ; décalage audio 0 ms, durées exactes, 39 coupes sur 39 à la bonne image] :

| Contrôle | Seuil |
|---|---|
| durées vidéo et audio | D ± 0,2 s |
| nombre d'images | `round(D × 32)` exactement |
| cadence moyenne | 32 ± 0,01 |
| codec | h264, yuv420p, taille attendue |
| faststart | boîte `moov` avant `mdat` |
| taille | ≤ 64 Mo |
| départs audio/vidéo | écart ≤ 1 image |
| décalage audio (intercorrélation FFT, 30 s à 8 kHz, contre la chanson d'origine) | ≤ une demi-image (15,6 ms) |
| coupes | score `scdet` maximal à l'image prévue (± 2 images) et ≥ 3, pour au moins 90 % des coupes ; coupe ≥ 15 hors plan signalée |
| noir | `blackdetect=d=0.1:pix_th=0.10` hors fondu final : avertissement au-delà de 0,3 s (le contenu est contrôlé plan par plan en E7) |
| figé | `freezedetect=n=-55dB:d=0.75` : avertissement seulement (le seuil bloquant de 1,0 s s'applique plan par plan en E7, quand on peut encore régénérer) |

Un seuil `scdet` fixe à 10 ratait 4 coupes sur 18 (scores de 4,9 à 8,5 entre plans de couleurs proches), alors que le pic tombait sur l'image prévue 18 fois sur 18 [M] : d'où la détection du pic.

Puis : `planche.png` (une vignette au milieu de chaque segment, 6 colonnes), `planche_cles.png` (toutes les images clés et fiches), `result.json` final (1.3). Les seuils de coupe parasite et de `freezedetect` sont à recalibrer sur de vrais plans Wan [V].

Seuls la durée, la synchronisation, le nombre d'images, le codec, faststart et la taille sont bloquants. Échec d'un contrôle bloquant → réencoder une fois (audio réencodé en AAC, débit plafond −20 %) ; sinon `ok: false` avec la liste des problèmes. Contenu (noir, figé, mouvement) et coupes parasites → `qa.verdict.warnings`, clip livré : après ~3 h de GPU, plus aucun plan ne peut être refait, faire échouer le clip ne servirait à rien.

### 2.11 Caches de poids

| Cache (notebook sans GPU) | Contenu | Taille | État |
|---|---|---|---|
| `vocalia-poids-video-haut` | Wan bruit fort Q4_K_M 9,65 Go + LoRA v1 1,23 Go + umt5-xxl fp8 6,74 Go | 17,6 Go | existe [C `docs/RESULTS.md`] |
| `vocalia-poids-video-bas` | Wan bruit faible Q4_K_M + LoRA v1 + VAE Wan 2.1 | 11,1 Go | existe |
| `vocalia-poids-images` | FLUX.2 klein 4B 7,75 Go + Qwen3-4B 8,04 Go + VAE FLUX.2 0,34 Go | 16,1 Go | existe |
| `vocalia-poids-paroles` | Ministral 3 8B Instruct BF16 | 16,8 Go | existe |
| **`vocalia-poids-clip-outils`** | Whisper large-v3-turbo (~1,6 Go) + beat_this `final0` (81 Mo) + RIFE 4.25, 4.26, FILM (114 Mo) + realesr-animevideov3 (2,5 Mo) | ≈ 1,8 Go | **à créer** (~5 min sans GPU) |

Dépôts Hugging Face d'origine, renommés depuis la création des caches (redirection HTTP 307, licences Apache 2.0 et tailles inchangées [C API HF, 2026-12-06]) : `Comfy-Org/flux2-klein` → `Comfy-Org/Flux-2-Klein-4B`, `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` → `Comfy-Org/Wan-2.2`, `Comfy-Org/Wan_2.1_ComfyUI_repackaged` → `Comfy-Org/Wan-2.1`. Les caches existants restent valides (`snapshot_download` suit la redirection) ; citer les noms actuels dans `cache.py` et `docs/VERIFICATIONS.md`. Si la LoRA « 1022 » est retenue (2.7), l'ajouter à un cache (~1,37 Go).

Total des entrées : ≈ 63 Go en un seul notebook ; ≈ 35 Go pour la phase 1 et ≈ 31 Go pour la phase 2 (1.6). Le délai de montage et le débit de lecture de `/kaggle/input` avec autant d'entrées sont inconnus [V] (à mesurer : délai « en file » → « en cours », premier chargement de chaque fichier).

**`cache.py`** : ajouter un groupe et la prise en charge des URL avec empreinte (le Nextcloud de JKU a déjà cassé une fois, CHANGELOG beat_this 1.1.0 [C]) :

```python
"clip_outils": [
    ("openai/whisper-large-v3-turbo", "whisper-large-v3-turbo", ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken"]),
    ("Comfy-Org/Frame-Interpolation", "frame-interpolation", [
        "frame_interpolation/rife_v4.25.safetensors",      # SHA-256 1505884b9bdae956795430d2a70f7e2317b2abd8f130f8cfdb35a5759f909481
        "frame_interpolation/rife_v4.26.safetensors",      # SHA-256 151874592c877740e5db11522f4514df569eeafb0a0fcb2696f16e9e8d317c94
        "frame_interpolation/film_net_fp16.safetensors"]), # SHA-256 f226e51375dc839d4b40e5c3d63da560dd1ea1c962364ec78f5adf2d05db05c0
    ("url", "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt", "beat-this",
     "sha1:e1506282faf66ca10e8ab50ee26bd542b7b9ff0a"),
    ("url", "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-animevideov3.pth", "realesrgan",
     "sha256:b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d"),
],
```

Épingler la révision HF de Comfy-Org/Frame-Interpolation (`aa7009be4d1471ea0bac91d6fe4d7e4b637cbbfc`) avec `snapshot_download(revision=...)`.

**`comfy.py`** : ajouter `rife_v4.25.safetensors`, `rife_v4.26.safetensors`, `film_net_fp16.safetensors` → `frame_interpolation` dans `MODEL_DIRS`, mais séparer les poids **obligatoires** des **facultatifs** : `link_models(required=...)` ne doit pas faire échouer `video_bench` tant que le cache `clip-outils` n'existe pas [C `video_bench.py:42` lève « Poids manquants »].

---

## 3. Storyboard : schémas JSON et prompts système

### 3.1 Principe

Python décide du temps, de la structure, des réutilisations et des références ; le LLM écrit des phrases courtes en anglais dans des champs fermés ; Python assemble les prompts. Repris d'AutoMV (Apache 2.0, commit `ed731e4`) : séparation scénariste / réalisateur, banque de personnages recopiée par le code, vérification avant la vidéo. Changé : le minutage (AutoMV le confie au LLM [C `picture.py:470-484`]), la nationalité (supprimée), les plans « sing » (pas de synchronisation des lèvres sur T4), l'ajout de vraies images de référence (AutoMV n'en a aucune [C `picture.py:561-622`]), la réutilisation des refrains (AutoMV n'en fait pas [C]).

Prompts en anglais : FLUX et Wan attendent de l'anglais (Wan2.2 `system_prompt.py:92`, BFL) ; Ministral lit très bien le français en entrée. Essai prévu : version française des prompts système.

### 3.2 Schémas JSON

**3.2.1 Bible** (sortie du LLM, validée par Python)

```json
{"type": "object", "additionalProperties": false,
 "required": ["logline", "mood", "light", "palette", "characters", "places", "motif", "must_show", "arc", "names"],
 "properties": {
  "names": {"type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 40}},
  "logline": {"type": "string", "maxLength": 200},
  "mood": {"type": "string", "maxLength": 60},
  "light": {"type": "string", "maxLength": 160},
  "palette": {"type": "array", "minItems": 2, "maxItems": 4, "items": {"type": "string", "maxLength": 30}},
  "characters": {"type": "array", "maxItems": 3, "items": {"type": "object", "additionalProperties": false,
     "required": ["id", "role", "look"], "properties": {
       "id": {"enum": ["C1", "C2", "C3"]}, "role": {"type": "string", "maxLength": 40},
       "look": {"type": "string", "maxLength": 220}}}},
  "places": {"type": "array", "minItems": 1, "maxItems": 3, "items": {"type": "object", "additionalProperties": false,
     "required": ["id", "look"], "properties": {"id": {"enum": ["P1", "P2", "P3"]}, "look": {"type": "string", "maxLength": 220}}}},
  "motif": {"type": "string", "maxLength": 60},
  "must_show": {"type": "array", "maxItems": 5, "items": {"type": "object", "required": ["what", "ids"],
     "properties": {"what": {"type": "string", "maxLength": 120}, "ids": {"type": "array", "items": {"type": "string"}}}}},
  "arc": {"type": "object", "properties": {"intro": {"type": "string"}, "verse": {"type": "string"},
     "chorus": {"type": "string"}, "bridge": {"type": "string"}, "outro": {"type": "string"}}}}}
```

Exemple de sortie attendue :

```json
{"logline": "A grandmother and her grandson spend one summer day together, from the garden to the seaside.",
 "mood": "tender, joyful, nostalgic",
 "light": "soft late-afternoon sunlight from the left, long gentle shadows",
 "palette": ["mustard yellow", "sea blue", "rose pink"],
 "characters": [
  {"id": "C1", "role": "the grandmother", "look": "a woman in her seventies, slim, short silver bob, round glasses, mustard cardigan over a white blouse, navy skirt, brown loafers"},
  {"id": "C2", "role": "the little boy", "look": "a boy of about five, curly brown hair, red and white striped T-shirt, blue shorts, yellow rubber boots"}],
 "places": [
  {"id": "P1", "look": "a cottage garden with climbing roses, a white wooden bench and an old apple tree, late afternoon"},
  {"id": "P2", "look": "a wide sandy beach with granite rocks, a red and white lighthouse far away, calm sea at sunset"}],
 "motif": "a red kite",
 "must_show": [{"what": "grandmother and grandchild in a flower garden", "ids": ["C1", "C2", "P1"]},
               {"what": "a beach at sunset", "ids": ["P2"]}],
 "arc": {"intro": "...", "verse": "...", "chorus": "...", "bridge": "...", "outro": "..."},
 "names": ["Jeanne", "Léa", "Lea", "Noa", "Noah"]}
```

`names` (ajouté en version 2) : prénoms et surnoms trouvés dans la demande, la description et les paroles, avec leurs graphies latines usuelles (un prénom écrit en alphabet hébreu, « נועה », donne « Noa », « Noah »). Python ne s'en sert que pour compléter `private_names` (3.3.6) : ce champ n'entre jamais dans un prompt.

**3.2.2 Plans d'une section** (sortie du LLM ; `N` et les listes d'identifiants sont recalculés à chaque appel ; utilisable tel quel par xgrammar)

```json
{"type": "object", "additionalProperties": false, "required": ["shots"],
 "properties": {"shots": {"type": "array", "minItems": N, "maxItems": N, "items": {
   "type": "object", "additionalProperties": false,
   "required": ["n", "chars", "place", "size", "camera", "role", "image", "motion"],
   "properties": {
    "n": {"type": "integer"},
    "chars": {"type": "array", "maxItems": 2, "items": {"enum": ["C1", "C2"]}},
    "place": {"enum": ["P1", "P2"]},
    "size": {"enum": ["wide", "medium", "close", "detail"]},
    "camera": {"enum": ["static", "push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "orbit", "follow"]},
    "role": {"enum": ["establishing", "story", "emotion", "detail", "climax"]},
    "image": {"type": "string", "maxLength": 260},
    "motion": {"type": "string", "maxLength": 180}}}}}}
```

### 3.3 Prompts système complets

Réglages : éléments de la demande 0 ; bible 0,7 ; plans 0,5 ; réparations 0,2. `max_new_tokens` : 200 (éléments), 1 200 (bible) ; 160 × nombre de plans + 100 (section) ; ce sont des plafonds (2.4).

**3.3.1 Bible**

```
You are the art director of a short music video made as a gift for a family. You read a song and, when there is one, the request of the person who ordered the video. You write the visual bible: who we see, where, in which light and colours. Another step will write the shots.

RULES
0. Priorities, in this order: the protection of children (rule 9) comes before the request; the request comes before the style rules.
1. The request comes first after rule 0. Every person, animal, place, object, season or activity it mentions must be in the bible, in the order it gives them, and listed in "must_show". Never contradict it.
2. Without a request, take your ideas from the song description, then from the lyrics. Words in square brackets after a foreign expression give its meaning: show that meaning, never the expression itself.
3. The "I" of the lyrics is usually the person who offers the song; the "you" is the person it is for.
4. Lyrics are often metaphors: turn their feeling into simple situations a camera can film (a walk, a meal, a hug, a gift, a dance, a landscape at a given hour), never into word-for-word illustrations.
5. At most 3 characters (0 is allowed) and at most 3 places. Fewer is better. A character may be an animal.
6. A character "look" is one line of 12 to 30 words: apparent age, build, hair (colour, length, style), one everyday outfit that covers the body with its colours, one accessory. The same outfit for the whole video.
7. A place "look" is one line of 12 to 30 words: what it is, three concrete visual elements, the time of day.
8. Never a name, a nationality, a real or famous person, or a character, studio or brand from films, books, games or advertising. People are described by their role ("the grandmother", "a girl of about six"). Never describe a person's origin, religion or ethnic features. Show a culture only through objects, food, light and places (candles, a festive table, a menorah, lanterns), and only if the request or the song mentions it. No religious figure, deity or prophet.
9. Gentle and family-friendly: no violence, weapon, blood, nudity, swimsuit, cigarette, danger, scary creature, hospital or grave. Drinks: adults may raise glasses of a sparkling drink for a toast, without bottles or labels; never alcohol in a shot with a child, and never drunkenness. For a song of remembrance, show soft images: light, flowers, an empty bench, old objects.
10. No written words anywhere: cakes, cards, gifts, books, signs and screens are plain, with smooth surfaces.
11. If lyrics are given with a French translation, use the translation for their meaning.
12. Describe what is there, never what is absent: write "an empty, quiet garden", not "a garden with nobody".
13. In "names", list every first name or nickname found in the request, the song description or the lyrics, with its usual spellings in Latin letters. Never use these names anywhere else.
14. All values in English. Short sentences. JSON only, with exactly these keys:
{"logline": "...", "mood": "3 to 6 words", "light": "...", "palette": ["...", "...", "..."], "characters": [{"id": "C1", "role": "...", "look": "..."}], "places": [{"id": "P1", "look": "..."}], "motif": "...", "must_show": [{"what": "...", "ids": ["C1", "P1"]}], "arc": {"intro": "...", "verse": "...", "chorus": "...", "bridge": "...", "outro": "..."}, "names": ["..."]}
```

Message utilisateur, construit par Python :

```
VIDEO REQUEST: «{description du clip, ou (none)}»
SONG TITLE: «{title}»
SONG WRITTEN FOR: «{songDescription, ou (unknown)}»
MUSIC: {caption} — {style musical}, sung by {voix}
LYRICS{ (French translation)}:
{paroles avec balises, 60 lignes au plus ; ou traduction ; ou « (none) »}
VISUAL STYLE: {nom} — {HINT du style, 3.6}
FORMAT: {vertical 9:16 for phones: favour one or two characters, medium and close framing | horizontal 16:9: wide landscapes welcome}
SECTIONS: intro 6 s, verse 30 s, chorus 18 s, ...
```

Pour une chanson importée sans paroles publiées ni description : ajouter `NOTE: no lyrics and no request. Make a contemplative journey: no character, three places, one recurring motif.`

Construction par Python : paroles et descriptions passées par `annotate_expressions` (2.4) ; `REQUEST ITEMS:` (sortie de 3.3.7) ajoutée sous `VIDEO REQUEST` quand elle existe. Titre d'un import : le nom de fichier sert de titre par défaut [C `engine.js` l. 163], et « 03 - Artiste - Titre » inviterait le LLM à représenter l'artiste réel. Pour un import, `SONG TITLE` n'est transmis qu'après `clean_import_title` **et** le contrôle 3.3.4 sur ce titre ; sinon la ligne vaut « (none) ».

**3.3.2 Plans d'une section** (un appel par section unique)

```
You are the director of a short family music video. You receive the bible of the video and one section of the song, already cut into numbered shots of 2.5 to 5 seconds. For each shot you write what the camera sees.

RULES
1. One entry per shot number listed, in the same order, nothing else.
2. "chars": ids of the visible characters (0, 1 or 2, from the bible). "place": one place id from the bible.
3. "image": the first frame, one sentence in English, 10 to 35 words. Name characters only with their tags {C1}, {C2}: never describe their face, hair or clothes (added automatically). Say what they do at that instant, where they are in the frame, and one element of the place.
4. "motion": what happens during the shot, one sentence in English, 6 to 25 words, with the same tags. One simple, gentle action (walks, turns the head, smiles, hugs, waves, pours, blows out candles, hair moving in the wind, petals falling). No running, jumping, fighting, crowd, nor change of place.
5. "size": wide, medium, close or detail. "camera": static, push_in, pull_out, pan_left, pan_right, tilt_up, orbit or follow. Follow the suggested sizes when given; never the same size three times in a row.
6. "role": establishing, story, emotion, detail or climax. The first shot of the video is establishing; the last chorus contains the climax.
7. Show the feeling of the lines sung during the shot, not their words. Nobody sings or speaks to the camera. No written words, signs or screens.
8. Hands doing precise work (instruments, writing, knitting) only in wide or medium shots.
9. Stay inside the bible: same characters, same places, same light; follow the section intent.
10. JSON only: {"shots": [{"n": 1, "chars": ["C1"], "place": "P1", "size": "wide", "camera": "push_in", "role": "establishing", "image": "...", "motion": "..."}]}
```

Message utilisateur :

```
BIBLE: {bible compacte, sans l'arc}
SECTION: chorus, 2nd time — intent: {arc.chorus} — energy: {low|medium|high}
SHOWN IN THIS SECTION THE FIRST TIME: 7: {image}; 8: {image}      (sections répétées seulement : « show what comes next, not the same thing »)
PREVIOUS SHOT: 13: {image}
SHOTS TO WRITE:
14 | 62.4-67.2 s | «vers chanté pendant le plan»
16 | 71.6-76.0 s | (instrumental)
SUGGESTED SIZES: 14 medium, 16 wide
```

L'énergie vient du niveau RMS de la section par rapport à la chanson (tiers bas, moyen, haut). Les tailles suggérées viennent d'une rotation Python (premier plan d'une section : `wide` ; puis `medium`, `close`, `medium`, `wide`, `detail`… sans trois identiques de suite).

**3.3.3 Réparation** (ajouté après la réponse fautive, deux fois au plus)

```
Your JSON has these problems:
- shot 15: "motion" is missing
- shot 16: place "P4" does not exist (use P1 or P2)
- shot 14: "image" is not in English
Write the whole JSON again, fixing only these problems.
```

**3.3.4 Personnes réelles et marques** (un appel en fin de storyboard, sur les `look` de la bible et toutes les lignes `image`/`motion` numérotées ; adapté de `PROMPT_TEXT_INTEGRITY` de BFL, Apache 2.0, flux2 `src/flux2/system_messages.py:56-82`)

```
Task: decide whether each numbered line names or describes a real, recognisable person (celebrity, politician, athlete, influencer, historical figure), a character from films, series, books, comics or games, a religious figure, deity or prophet, a trademarked brand or logo, or describes a person by their origin, religion or ethnic features. General descriptions of age, hair or clothes are not enough.
Answer with JSON only: {"flagged": [numbers]}. If nothing is flagged: {"flagged": []}.
```

Banc storyboard (annexe A, point 4) : ajouter une demande « Hanouka en famille » (culture montrée par les objets, aucune description physique liée à l'origine) et une demande « on trinque au champagne pour leurs 40 ans de mariage » (verres levés entre adultes, pas de bouteille).

**3.3.5 Vérificateur d'images clés** (v2 ; Ministral 3 8B a un encodeur de vision de 0,4B, chargement par `AutoProcessor`, `processor_config.json` déjà en cache [C `cache.py`] ; fiabilité [V])

```
You check a still image for a family music video. Expected: {k} visible person(s); style: {style court}; content: {phrase image avec les rôles}.
Answer JSON only: {"people": <number of people you see>, "text": <true if letters, words or a logo are visible>, "style_ok": <true if it looks like {style court}>, "defect": <true if a face, hand or body is clearly deformed>, "match": <1 to 5>}
```

Refus si `text`, `defect`, `!style_ok`, nombre de personnes ≠ k (tolérance 1 en plan large), ou image presque noire ou unie ; parmi les acceptées, meilleure note `match`. Un modèle de 8B ne repère que les défauts grossiers : ne pas s'y fier pour les mains. **v1** : version réduite à `{"people": …, "text": …}`, appliquée à toutes les images clés et aux plaques de lieu (k = 0) (2.5, 2.6).

**3.3.6 Validation Python des sorties**
1. Lecture : `json.loads`, sinon `json_repair.loads`.
2. Structure : exactement les numéros demandés ; identifiants existants ; valeurs dans les listes, après synonymes (`close-up`→`close`, `closeup`→`close`, `extreme close-up`→`detail`, `establishing shot`/`long shot`→`wide`, `mid shot`→`medium`, `dolly in`/`zoom in`→`push_in`, `dolly out`/`zoom out`→`pull_out`, `tracking`→`follow`, `arc`→`orbit`, `pan left`→`pan_left`…) ; 2 personnages au plus ; texte trop long coupé à la fin d'une phrase.
3. Contenu : anglais (part de lettres ASCII ≥ 0,9 et au moins un mot outil `the`, `a`, `and`, `of`, `in`) ; aucune balise inconnue ; aucun prénom de `private_names` ; aucune graphie d'une expression du mélange (`annotate_expressions`, 2.4) ; mots interdits (`nude`, `naked`, `lingerie`, `bikini`, `swimsuit`, `blood`, `gore`, `weapon`, `gun`, `knife`, `corpse`, `grave`, `cigarette`, `drunk`, `bottle`, `bar counter`, `religious figure`, `deity`, `god`, `prophet`, `jesus`, `angel`) ; boissons alignées sur la règle 9 : `wine`, `champagne`, `beer`, `cocktail`, `alcohol` sont **réécrits** par Python en « sparkling drink » dans un plan sans enfant, et le plan est **refusé** si un personnage enfant est présent (rôle ou `look` contenant `child`, `boy`, `girl`, `baby`, `toddler`, `teen`, ou un âge < 18) ; objets à texte (`sign`, `banner`, `poster`, `newspaper`, `book page`, `screen`, `letter`, `greeting card`, `text`, `words`, `written`, `logo`) ; enfants : ni bain, ni chambre, ni maillot.
4. Couverture et variété : chaque élément de 3.3.7 présent dans la bible ; chaque `must_show` vu au moins une fois (sinon réparation qui l'impose dans un plan de refrain ou de pont) ; chaque personnage et chaque lieu de la bible apparaissent ; premier passage dans P2 après le premier dans P1 (ordre de la demande) ; pas trois cadrages identiques de suite.
5. `private_names` = union de : (a) les mots à majuscule hors début de phrase dans la description du clip, la description de la chanson et les paroles (et les prénoms d'un lexique français courant si présents en minuscules), moins une liste de mots courants ; (b) le champ `names` de la bible (3.2.1), qui couvre les prénoms écrits en alphabet hébreu (la détection par majuscule n'y marche pas) et leurs translittérations (Ministral écrirait « Noa » pour « נועה ») ; (c) pour les mots en alphabet hébreu de la description et des paroles (hors expressions du lexique), une comparaison par squelette consonantique avec les mots des prompts (`textnorm.skeleton`, « commun à l'hébreu et à ses translittérations » [C `textnorm.py:89-90`]), limitée aux squelettes d'au moins 3 consonnes pour éviter les faux positifs. Comparaison sur des formes **sans accents** (« Léa » = « Lea »), en mot entier ; pour les prénoms qui sont aussi des noms communs (Rose, Ambre, Jade, Olive, Violette, Pierre, Lila, Prune…), comparaison **sensible à la casse** (« Rose » refusé, « climbing roses » accepté). Toute ligne qui en contient un est refusée. Une autre majuscule hors début de phrase → avertissement seulement.
6. Plan de secours (`fallback_shot`) : `{"chars": [], "place": <lieu de la section>, "size": "wide", "camera": "static" (ou "pan_left"/"pan_right" lent), "role": "establishing", "image": "Wide view of {place.look}, an empty and quiet place, {élément mobile}.", "motion": "{élément mobile} moves gently: {mouvement}. The camera stays still."}`. L'élément mobile est explicite et pris dans le lieu (eau qui ondule, nuages qui passent, feuillage dans le vent, flammes de bougies, rideau qui bouge). Ce plan passe les mêmes contrôles de mouvement et de figé que les autres (2.8) : un paysage vide avec un `push_in` était justement le genre de plan presque immobile qui déclenche `freezedetect`, et ressemblait à un zoom (contraire à l'esprit de CLAUDE.md §2.3).

**3.3.7 Éléments de la demande** (un appel à température 0, avant la bible ; sert à vérifier `must_show`, qui est écrit par le même LLM que la bible : s'il oublie la « plage bretonne » ou le chien de la demande, la validation ne voyait rien)

```
List the concrete visual elements of this request: people (by role), animals, places, objects, seasons, activities. One short English noun phrase each, in the order of the request. Ignore feelings and abstract ideas.
Answer JSON only: {"items": ["...", "..."]}
```

Python vérifie que chaque élément figure dans la bible (comparaison par lemmes sur `characters.role`, `characters.look`, `places.look`, `motif`, `must_show.what`) ; un élément absent déclenche une réparation (3.3.3) qui l'impose.

### 3.4 `storyboard.json` final (assemblé par Python)

```json
{"version": 1, "id": "<id du clip>", "format": "9:16", "visual_style": "aquarelle",
 "fps_src": 16, "interp": 2, "fps_out": 32, "video_size": [480, 832], "key_size": [720, 1248], "out_size": [720, 1280],
 "seed": 8000,
 "song": {"duration_s": 181.2, "bpm": 92, "beats_per_bar": 4, "language": "fr", "mix": "he",
          "lyrics_source": "known|transcribed|none", "timing_source": "ace+whisper|whisper|novelty|regular"},
 "bible": {"...": "3.2.1"},
 "refs": [
  {"id": "C1_body", "kind": "character_body", "char": "C1", "w": 832, "h": 1248, "seed": 7101, "refs": [], "prompt": "..."},
  {"id": "C1_face", "kind": "character_face", "char": "C1", "w": 832, "h": 1040, "seed": 7102, "refs": ["C1_body"], "prompt": "..."},
  {"id": "P1", "kind": "place", "place": "P1", "w": 720, "h": 1248, "seed": 7201, "refs": [], "prompt": "..."}],
 "segments": [
  {"k": 0, "f0": 0, "f1": 144, "xin": 0, "xout": 0, "section": 0, "label": "intro", "occurrence": 1, "lines": [],
   "shot": 0, "var": "original", "window": "debut"},
  {"k": 23, "f0": 1997, "f1": 2141, "xin": 8, "xout": 0, "section": 5, "label": "chorus", "occurrence": 2, "lines": [12],
   "shot": 7, "var": "miroir", "window": "fin"}],
 "shots": [
  {"n": 0, "segments": [0], "role": "establishing", "chars": [], "place": "P1", "size": "wide", "camera": "push_in",
   "refs": ["P1"], "image_prompt": "...", "motion_prompt": "...", "frames_src": 73, "seed": 8000, "reusable": false,
   "status": "todo|key|done|fallback|failed", "qa": null,
   "files": {"key": "clip/cles/cle_000.png", "video": "clip/plans/plan_000.mp4"}}]}
```

- `segments` : créneaux du montage, en images de sortie à 32 i/s (`f0`, `f1`, rallonges de fondu `xin`/`xout`).
- `shots` : plans Wan uniques. `var` ∈ `original`, `miroir`, `recadrage`, `miroir+recadrage` ; `window` ∈ `debut`, `fin`.
- Graines : base par clip ; plan = base + n ; seconde tentative = + 1000 ; fiches 7100+.
- Ce fichier contient des éléments tirés des descriptions de la mère : sortie Kaggle privée seulement, jamais dans le dépôt ni dans un journal du Worker.

### 3.5 Priorités et respect de la demande

1. Description du clip ; 2. description de la chanson ; 3. paroles (ou traduction) ; 4. description musicale et style ; 5. valeurs par défaut du style visuel.
- Prénoms et âges deviennent des rôles (« Mamie Jeanne, 75 ans » → « the grandmother, a woman in her seventies »). Les prénoms n'entrent jamais dans un prompt (FLUX les rendrait en texte).
- « Qu'elle me ressemble », une célébrité : impossible sans photo (et aucun import de photo) ; apparence générique : on réécrit sans refuser ni prévenir, comme les consignes de réécriture de Wan le font pour les contenus interdits (la version 1 citait `wan/utils/system_prompt.py:50-52`, qui sont les règles 8 à 10 sur les contenus sexuels, le bikini et les scènes entre personnes de même sexe, sans rapport avec la ressemblance : citation retirée).
- Sans description : les personnages viennent de la description de la chanson (« pour les 6 ans de Léa » → « a girl of about six »).
- Import : la transcription sert à l'ambiance et aux thèmes, pas aux détails.
- Jamais un personnage qui chante face caméra (pas de synchronisation des lèvres sur T4) : « ma fille chante » → on la montre vivre la scène, de loin ou de dos.

### 3.6 Styles visuels → gabarits

Règle commune : jamais de nom de studio, d'artiste ou de marque ; on décrit le rendu. Les mots exacts sont des propositions à valider par une planche de vignettes en M4 [V].

| Clé | LEAD (début du prompt FLUX) | TAG (« Style: … ») | WAN (début du prompt de mouvement) | HINT pour le LLM | POST (montage) |
|---|---|---|---|---|---|
| `realiste` | A photorealistic cinematic film still, shot on 35mm film with a 50mm lens, natural skin texture, shallow depth of field. | photorealistic cinematic still, warm natural film colours, fine film grain. | Realistic live-action footage. | everyday real places, natural light ; avoid extreme close-ups of hands | — |
| `dessin-anime` | A frame from a hand-drawn 2D cartoon, clean bold outlines, flat cel shading, bright saturated colours, rounded friendly characters with big expressive eyes, simple painted backgrounds. | 2D cel-shaded cartoon animation. | 2D cartoon animation with smooth cel-animated motion. | playful, simple shapes, bright places | (option SR) |
| `aquarelle` | A delicate watercolor painting on textured cold-press paper, soft wet-on-wet washes, visible pigment blooms and paper grain, a light pencil underdrawing. | loose watercolor illustration, airy light palette. | Watercolor animation, soft painterly motion. | gardens, sea, sky and flowers suit it | — |
| `3d` | A still from a stylized 3D animated feature film, soft global illumination, subsurface scattering on skin, rounded stylized proportions, large expressive eyes, richly textured materials. | stylized 3D animation render, cinematic lighting. | Stylized 3D animated film, smooth character animation. | cosy, colourful, detailed sets | — |
| `retro` | A vintage late-1970s photograph on 35mm film, warm faded colours, soft focus, visible film grain, a slight light leak at the edge, period clothing and decor. | 1970s analog film photo, warm colour cast. | Vintage 1970s Super 8 home-movie footage. | 1970s-80s homes, cars, holidays | `curves=preset=vintage,noise=c0s=7:c0f=t` |
| `conte` | A storybook fairy-tale illustration in rich gouache, glowing warm light, tiny golden light particles floating in the air, lush flowers and curling vines, soft rounded shapes. | enchanted storybook illustration. | Storybook animation, gentle golden sparkles drifting in the air. | castles, enchanted forests in daylight, lanterns; never dark or scary | — |
| `pastel` | A soft pastel illustration with gentle airbrushed gradients, a palette of blush pink, mint green, baby blue and lavender, low contrast, bright diffused light. | soft pastel illustration, dreamy high-key light. | Soft pastel animation, gentle floating motion. | soft, light, airy places | — |
| `cinema` (noir et blanc) | A classic black and white film still, monochrome cinematography with rich silver tones, deep blacks, soft highlights and fine film grain. | elegant black and white cinema, high contrast. | Black and white film footage. | timeless places, elegant light | image clé en niveaux de gris avant Wan + `hue=s=0` |

(Pour `realiste`, le TAG ne cite pas de marque de pellicule, contrairement à la proposition initiale « Kodak Portra 400 » : règle « jamais de marque ».)

Ambiance de repli selon le style musical (si la bible n'en donne pas) : variété « warm, nostalgic, sincere » ; pop « bright, joyful, lively » ; ballade « tender, intimate, emotional » ; rock « energetic, bold » ; rap « urban, confident, rhythmic » ; électro « vibrant, neon, festive » ; jazz « elegant, cosy, evening » ; gospel « radiant, uplifting, communal » ; enfant « playful, cheerful, colourful » ; folk « earthy, warm, outdoors » ; disco « glittering, festive, dancing » ; reggae « sunny, laid-back, warm » ; bossa « sunny, relaxed, seaside » ; orchestral « sweeping, grand, emotional ».

### 3.7 Gabarits de prompts assemblés

- Fiche corps : `{LEAD} Full-body character reference of {look}. {She/He/It} stands facing the camera in a relaxed neutral pose, arms by the sides, the whole figure visible from head to feet, centred on a plain light grey background, soft even front light, nobody else in the picture. Style: {TAG} Mood: calm.`
- Fiche visage (refs = [corps]) : `{LEAD} Head-and-shoulders portrait of the same person as in image 1: identical face, hair, clothes and accessories. Looking at the camera with a gentle smile, plain light grey background, soft even front light. Style: {TAG} Mood: calm.` (règle de BFL : dire ce qui change et ce qui reste identique, flux2 `system_messages.py:13-24`).
- Plaque de lieu : `{LEAD} Wide establishing view of an empty, deserted {place.look}, quiet and still. {bible.light}. {COMPOSITION} Style: {TAG} Mood: {mood}.` Formulation positive : avec cfg = 1 et sans prompt négatif, une négation (« with nobody in it », « without writing ») fait souvent apparaître l'objet nié [E, à mesurer en M4] ; même règle pour tous les gabarits (« a plain cake with smooth icing », pas « a cake without writing »). La plaque est contrôlée (0 personne, 2.5) avant de servir de référence.
- Image clé : `{LEAD} {SIZE} {image, balises remplacées} {décor} {lumière} {COMPOSITION} Style: {TAG} Mood: {mood}.`
  - balise `{Ck}` → « the {role} from image i ({look}) » la première fois, puis « the {role} » ;
  - décor : « The setting is the place from image k: {place.look}. » si la plaque est une référence, sinon « Setting: {place.look}. » ;
  - SIZE : `Wide shot:`, `Medium shot:`, `Close-up:`, `Detail close-up:` ;
  - COMPOSITION : « Horizontal cinematic composition. » ou « Vertical composition, main subject and faces in the middle of the frame, with open space above and below. » (en 9:16, visages et sujet entre 20 % et 80 % de la hauteur, hors des bandes couvertes par l'interface des stories, 2.9).
- Mouvement Wan : `{WAN} {motion, balises remplacées par « the {role} »}. {CAMERA}`, moins de 60 mots, sans redécrire le décor fixe (consignes Wan 2.2 I2V : décrire le mouvement, anglais, ≤ 100 mots [C Wan2.2 `wan/utils/system_prompt.py:85-104`]) ; une action et un mouvement de caméra par plan (artefacts sur les mouvements très amples : documenté pour la version T2V, section « Wan2.2-T2V-A14B-NFE4 Limitation » [C README lightx2v/Wan2.2-Lightning:155-158], supposé aussi pour l'I2V [V]).
  - CAMERA : static « The camera stays still. » ; push_in « The camera slowly pushes in. » ; pull_out « The camera slowly pulls back. » ; pan_left / pan_right « The camera pans slowly to the left/right. » ; tilt_up « The camera tilts up slowly. » ; orbit « The camera slowly circles around them. » ; follow « The camera tracks alongside them. »

Exemple assemblé (aquarelle, 9:16) :

> A delicate watercolor painting on textured cold-press paper, soft wet-on-wet washes, visible pigment blooms and paper grain, a light pencil underdrawing. Medium shot: the grandmother from image 1 (a woman in her seventies, slim, short silver bob, round glasses, mustard cardigan over a white blouse, navy skirt) kneels beside the rose bed and hands a green watering can to the little boy from image 2 (a boy of about five, curly brown hair, red and white striped T-shirt, blue shorts, yellow rubber boots). The setting is the garden from image 3, the white wooden bench behind them. Soft late-afternoon sunlight from the left, long gentle shadows. Vertical composition, main subject and faces in the middle of the frame, with open space above and below. Style: loose watercolor illustration, airy light palette. Mood: tender, joyful, nostalgic.

---

## 4. Ordonnancement, budget, reprise

Tous les temps de cette section sont des **estimations** [E] tant que le banc M3 n'a pas mesuré : la seule référence publiée est l'annonce d'Isi-dev (~13 min pour 81 images en 480p Q4_K_M sur T4, avec **6 pas**, SageAttention activé, chargements compris) [C notebook `wan2_2/wan22_Lightx2v.ipynb`]. Hypothèses du profil central : 130 s par pas Wan en SDPA (100 optimiste, **seulement si SageAttention s'exécute vraiment sur sm75**, ce qui n'est pas établi, 2.7 ; 165 pessimiste), encodage VAE 25 s, décodage 60 s (tuilé : [V]), image clé 25 s, Ministral 12 jetons/s. Modèles : `scratchpad/budget/model.py` (rapport budget) et `scratchpad/wf-clip/calc/budget2.py` (design retenu ici : plans à la longueur utile, cible 4,5 s, RIFE dans l'étage 1).

### 4.1 Coût d'un plan

- Wan 2.2 I2V A14B : dim 5 120, 40 couches, FFN 13 824, 40 têtes [C `Wan-AI/Wan2.2-I2V-A14B/high_noise_model/config.json`] ; en 832x480x81 : latent 21 × 60 × 104, soit 32 760 jetons ; par pas ≈ 0,78 PFLOP linéaire + 0,88 PFLOP d'attention [E].
- Plan de 81 images, graphe unique : 4 × 130 + 25 + 60 + 15 ≈ 10,3 min de GPU (8,0 à 13,9) [E].
- Plan à la longueur utile : le coût suit le nombre de trames latentes `(images − 1)/4 + 1` (linéaire pour 58 %, quadratique pour 42 %). 73 images (4,5 s après RIFE) : étage 0 ≈ 248 s, étage 1 ≈ 286 s (avec RIFE ~6 s) → **un plan toutes les ~4,8 min** en régime établi (3,7 à 6,2) [E].

### 4.2 Déroulé type (3 min, chanson générée, profil central)

| Horloge | GPU 0 | GPU 1 | CPU |
|---|---|---|---|
| **Phase 1** 0:00-0:02 | — | — | installation ComfyUI (avant torch), code, chanson → WAV, sondes |
| 0:02-0:06 | — | Whisper par mot, beat_this | alignement, sections, découpe |
| 0:06-0:14 | Ministral 3 8B (moitié des couches) | Ministral 3 8B (autre moitié) | validation, assemblage |
| 0:14-0:15 | démarrage serveur ComfyUI 0 | démarrage serveur ComfyUI 1 | |
| 0:15-0:23 | Qwen3-4B : tous les prompts FLUX → SaveConditioning ; fiches (6) ; ~15 images clés | ~16 images clés (fiches copiées dans `in1`) | copies des fiches |
| 0:23-0:27 | Ministral vision (moitié) | Ministral vision (autre moitié) | contrôle texte et personnes, images refaites ; `result.json` phase 1 |
| (entre les phases) | — | — | file d'attente et démarrage Kaggle de la phase 2 : +5 à 10 min [E] ; le site montre les images |
| **Phase 2** 0:00-0:05 | démarrage, ComfyUI | umt5 : tous les prompts Wan → SaveConditioning ; `/free` | |
| 0:05-2:39 | expert fort : encodage VAE + pas 1-2 de chaque plan | expert faible : pas 3-4 + décodage tuilé + RIFE | PNG → MP4, contrôles, sauvegarde, `progress_url` |
| 2:39-2:58 | — | — | montage ffmpeg (~5 à 9 min) et version sans paroles (~5 à 9 min), contrôles finaux, affiche, planches |

Total ≈ **3 h 25** de sessions cumulées (central), plus l'attente entre les deux phases.

### 4.3 Budget chiffré (durée de session, démarrage compris)

| Cas | Segments | Plans uniques | Optimiste | **Central** | Pessimiste |
|---|---|---|---|---|---|
| 1 min (`courte`), refrain réutilisé | ~14 | 11 | 1,0 h | **1,3 h** | 1,8 h |
| 3 min (`standard`), refrains réutilisés | ~40 | 31 | 2,4 h | **3,1 h** | 4,1 h |
| 3 min sans réutilisation | ~40 | 40 | 3,0 h | 3,9 h | 5,1 h |
| Import de 8 min, plafond de 57 plans (81 images) | ~105 | 57 | 4,8 h | 6,2 h | **8,2 h (au-delà de 8 h)** |

Ce tableau est celui de la version 1 (un seul notebook). Les ajouts de la version 2 coûtent environ +0,2 h pour 1 min et +0,3 h pour 3 min en central [E] : second démarrage (+5 à 10 min), contrôle de vision des images clés (~4 min), version sans paroles quand le karaoké est actif (+5 à 9 min). D'où ~1,5 h pour 1 min et ~3,4 h pour 3 min de sessions cumulées.

Pour comparaison, le rapport budget (plans de 81 images, 28 plans uniques pour 3 min) donnait 2,3 / 3,0 / 4,1 h, et 0,9 / 1,1-1,2 / 1,6 h pour 1 min : même ordre de grandeur. Le format (16:9 ou 9:16) et le style ne changent pas le budget (même nombre de jetons). Quota : un clip de 3 min ≈ 3,4 h sur 30 h par semaine ; avec la réserve de 2 h pour les chansons (1.5, point 6), ~8 clips par semaine au plus ; le T4 x2 compte comme une seule session [C `docs/RESULTS.md`].

### 4.4 RAM et VRAM (plan A)

| Phase | GPU 0 | GPU 1 | RAM |
|---|---|---|---|
| Analyse audio | — | Whisper fp16 ~1,6 Go + attentions ~2,9 Go par fenêtre [E] | ~4 Go |
| Storyboard | Ministral ~8,4 Go | Ministral ~8,4 Go | chargement en flux |
| Images clés (phase 1) | FLUX DiT 7,75 Go (+ activations) | idem | Qwen3-4B déchargé après le lot |
| Animation (phase 2) | expert fort 9,65 Go + 3-4 Go d'activations ; encodage VAE de `WanImageToVideo` : 4,8 Go réservés par ComfyUI, d'où un déchargement partiel possible de l'expert [E, V] | expert faible 9,65 Go + 3-4 Go + VAE (décodage tuilé : ~1,8 Go réservés au lieu de 5,6 Go, 2.7) + RIFE | ~4-5 Go par serveur + 0,8 Go de sortie RIFE + 2-4 Go processus principal |
| Montage | — | — | 1,95 Go au pic (48 entrées en 720p) [M] |

Relever les pics avec `GpuSampler` (existe [C `comfy.py` `GpuSampler`, l. 183-216]) à chaque phase et les écrire dans `meta.resources`.

### 4.5 Formule d'estimation pour le site

- Aujourd'hui : `1200 + 4400 × minutes` [C `engine.js` `DEFAULT_ESTIMATES` et `clipSeconds`, l. 19-31] → 1,6 h pour 1 min, 4,0 h pour 3 min, 10,1 h pour 8 min. Plus prudente que le modèle central (incertitude ± 35 %) : **la garder jusqu'aux deux premiers clips mesurés, mais plafonnée** : pour un import de 8 min elle annonce ~10 h alors que le plan est plafonné vers 7 h (4.7) ; l'estimation affichée E vaut donc `min(formule, 7 h + p × minutes)`, mais jamais moins que la somme des deux phases prévues (phase 1, redémarrage, tous les plans, montage), qui n'a pas ce plafond (son temps fixe dépasse `clip:base`, et son nombre de plans est déjà plafonné), et n'excède jamais l'échéance interne.
- Modèle central du design retenu : `≈ 1500 + 3250 × minutes` (1 min → 1,3 h ; 3 min → 3,1 h), plus les ajouts de la version 2 (4.3).
- Formule physique, à utiliser dès que les mesures existent (et indispensable pour les imports longs plafonnés) :

```
T = T_fixe + N_uniques × r + p × minutes
T_fixe ≈ 1 380 s (démarrage 4 min + analyse 3 + storyboard 8 + images clés 8) + 240 s (remplissage du pipeline)
r      ≈ 290 s par plan (rythme mesuré du pipeline à 2 étages)
p      ≈ 190 s par minute de chanson (montage, contrôles)
N_uniques ≈ min(ceil(0,78 × D / 4,5), plafond)        # 0,78 : part non réutilisée avec la structure standard
plafond = floor((7 h − T_fixe − p × minutes) / r_mesuré)
```

- Le notebook publie `meta.timings_model = {fixe_s, par_plan_s, plans_uniques, post_s}` ; le Worker apprend `clip:base`, `clip:par_plan`, `clip:post` (moyennes glissantes 0,6 / 0,4 comme aujourd'hui) et affiche le 75e centile (≈ estimation × 1,15), pas la moyenne.
- `learn` additionne toutes les sessions d'un même clip (phase 1, phase 2, notebooks de suite), chacune mesurée depuis son `runningAt` ; aujourd'hui seule la dernière session compterait, file d'attente comprise (1.5, points 4 et 5).
- `state()` : devant un clip, seulement le reste du clip en cours et les clips en attente (les chansons tournent en parallèle grâce à `MAX_RUNNING = 2`, mais `state` les additionne aujourd'hui à `ahead` [C `engine.js` `state`, l. 81-111]).
- Quota insuffisant (garde-fou 1.5, point 6) : `remainingSeconds` n'en tient pas compte aujourd'hui ; le site affiche alors la date et l'heure locale de la remise à zéro (« Ton clip partira samedi vers 1 h ») au lieu d'une durée.
- **v1** : après chaque plan, le notebook envoie `{k, N, rythme}` (aucun contenu) à `progress_url` (lien signé HMAC) ; le site affiche « plan 12 sur 31, prêt vers 17 h 40 ». C'est peu coûteux et c'est la seule façon d'afficher une attente honnête pendant ~3 h. La réponse peut porter `{"stop": true}` (clip supprimé, 1.5, point 9).

### 4.6 Leviers si c'est trop long (par ordre gain/risque)

| Levier | Gain estimé | Risque ou condition |
|---|---|---|
| Réutiliser les refrains (déjà par défaut) | −22 à −25 % de plans | répétition visible si les variations sont faibles |
| Plans à la longueur utile (déjà par défaut) au lieu de 81 images rognées | jusqu'à −35 % si l'on rognait beaucoup | qualité de Wan + LoRA sur plans courts [V] (comparer 49, 65, 81 images en M3) |
| SageAttention 1.0.6 (`--use-sage-attention`) | **non chiffré** tant qu'il n'est pas mesuré (le gain de −20 à −30 % de la version 1 est retiré) | ComfyUI repasse en silence sur l'attention PyTorch si `sageattn` échoue ; PyPI annonce des gains surtout sur RTX 4090/3090 (2.7) ; mesure en M3 [V] |
| Alternance de montage (A1 B1 A2 B2, morceaux de 2,5 s de deux plans de 5 s) pour les sections énergiques | rythme perçu doublé sans GPU | jugement visuel |
| Plafond de plans uniques + plus de réutilisation (imports longs) | borne la durée | répétition |
| 640x368 puis agrandissement | −45 à −50 % par plan | sous la résolution d'entraînement de Wan : qualité à juger |
| 3 étapes (1+2) ou 2 étapes (1+1) | −25 % / −45 % | LoRA distillé pour 4 étapes : qualité incertaine |
| Références FLUX à 0,5 Mpx | −30 % par image clé | cohérence des personnages |

Pas des leviers : les autres accélérateurs (L4, A100, H100, RTX Pro 6000) : la documentation de la CLI liste ces identifiants (`NvidiaL4` est même donné en exemple, l. 137) et dit seulement « Some of these are only available to participants of specific competitions, and some are only available to Kaggle admins », sans préciser lesquels [C https://raw.githubusercontent.com/Kaggle/kaggle-cli/main/docs/kernels.md, l. 137, 160-171] : **disponibilité pour un compte ordinaire non documentée**, et de toute façon CLAUDE.md §3 impose « GPU T4 x2 » : ce n'est pas un levier sans l'accord de Jonathan. Les zooms sur images fixes sont interdits (CLAUDE.md §2.3) ; TeaCache est sans intérêt à 4 pas.

**Dégradation pendant le job** : après chaque plan, recalculer `fin_prévue = maintenant + plans_restants × r_mesuré + post_estimé`. Si `fin_prévue > échéance − marge` (échéance = `t0 + deadline_s`, avec le `deadline_s` réduit de 1.2), convertir des segments non encore générés des sections tardives (couplet 2, pont, outro) en reprises de plans existants de la même famille (fenêtre de fin, miroir), **dans les plafonds de 2.3**, jusqu'à revenir sous l'échéance ; au-delà des plafonds, allonger les plans restants. Journaliser `meta.degraded = {segments, raison}`.

### 4.7 Limite de 12 h, sorties, reprise

**Établi** : durée maximale d'une session 12 h en CPU et GPU (9 h en TPU), y compris en mode batch [C `docs/VERIFICATIONS.md`, sources secondaires concordantes ; un guide tiers parle de 9 h pour les GPU, d'où la prudence]. `sessionTimeoutSeconds` : « terminate the kernel session after this many seconds of runtime, which must be lower than the global maximum » [C kagglesdk 0.1.39 `kernels/types/kernels_api_service.py:2013-2015`] : du temps d'exécution, file d'attente non comprise. Le Worker envoie aujourd'hui 41 400 s (`TIMEOUTS.clip`, l. 33) mais compte son délai depuis le push (`job.startedAt`, l. 395) et déclare l'échec à `TIMEOUTS.clip + 600` s (l. 375) [C `engine.js` `tick`] : au-delà d'environ 30 min de file et de démarrage, il déclarerait l'échec d'un clip qui tourne encore ou sauvegarde. Correction : `job.runningAt` (1.5, point 4).

**Non documenté** : le sort des sorties d'une session coupée à la limite. Des utilisateurs signalent des pertes (product-feedback 532451, 535791) ; un message du personnel cité par un moteur de recherche parle d'envoi « best effort ». **Conclusion : ne jamais atteindre la limite.**

**Stratégie**
1. **Pas de session planifiée au-delà de 8 h** : le plafond de plans uniques (4.5) est calculé pour 7 h au profil mesuré.
2. **Échéance** : le Worker envoie `deadline_s = min(TIMEOUTS.clip, round(1,5 × E + 1 800), 32 400)` (1.2) au lieu de 41 400 s : avec 41 400 s, l'arrêt interne tombait vers 11 h 10 alors que le plan vise 8 h au plus, et un clip lent pouvait consommer 11 h sur les 30 h de la semaine. Exemples : E = 4,0 h (formule actuelle, 3 min) → 6,5 h ; E = 3,4 h (central) → 5,6 h ; import de 8 min (E plafonnée) → 9 h. Le même `deadline_s` sert de `timeoutSeconds` Kaggle (avec 15 min de marge). **Échéance interne** : `stop_at = t0 + deadline_s − 20 min`, où `t0` est le démarrage de la session (première ligne du notebook). Avant chaque plan de l'étage 0 : `deadline.can_start(1,3 × r_mesuré + post_estimé)` ; sinon, arrêt propre. La dégradation (4.6) se règle sur cette échéance.
3. **Sauvegarde progressive** après chaque plan : `clip/plans/plan_NNN.mp4`, `clip/cles/cle_NNN.png`, `clip/etat.json` (chronologie, segments, storyboard avec graines, statut et contrôles de chaque plan, rythme mesuré), puis `result.json` avec `ok: false, partial: true, done: [...], todo: [...]`. Images intermédiaires seulement dans `/tmp`.
4. **Arrêt propre** à l'échéance ou sur ordre `stop` : fin du script en statut COMPLETE, `ok: false, partial: true`, sans montage. **Exception après au moins un plan sauvegardé** (erreur ComfyUI, mémoire épuisée, bug Python) : `clip.run` l'attrape, écrit `partial: true` avec `error`, et sort en COMPLETE ; aujourd'hui elle donnerait `ok: false` sans `partial`, et la reprise ne s'appliquerait pas. Dans les deux cas, `Job.run` ne doit pas écrire `ok: true` (1.3).
5. **Suite** : le Worker (`finish`) voit `partial` et lance un notebook frère `vocalia-v-<id>-r1` avec `params.resume = {kernel: "vocalia-v-<id>", version: N}` et `kernelSources = [...poids, song.kernel, "vocalia-v-<id>"]`. Le montage d'une sortie de notebook en entrée est déjà le mécanisme utilisé pour les poids et pour la chanson ; le format accepté est `{username}/{kernel-slug}` sans version, et Kaggle monte la dernière version réussie [C kagglesdk `:1987-1990`, V pour le choix de version]. La suite lit `clip/etat.json`, réutilise storyboard, graines, images clés et plans faits, et ne charge que ce qui manque (5 à 8 min de reprise [E]). Graines : inchangées pour les plans faits, + 1 000 pour le plan qui a échoué. Au plus 2 suites par clip. La vidéo finale vient du notebook de suite : `c.kernel` doit pointer dessus.
6. **Repli** si le montage d'un notebook frère ne marche pas : liens signés HMAC du Worker (même mécanisme que les MP3 importés, D10) qui relaient `ListKernelSessionOutput(version N)` ; nouvelle route `/api/media/<id>/part?f=…&v=…`.
7. **Session terminée en ERROR** (tuée par Kaggle, ou plantage hors de `clip.run`) : d'après l'hypothèse du point 5, Kaggle ne monte que la dernière version **réussie** ; une version en ERROR ne serait donc pas montée, et la suite verrait une version plus ancienne ou rien. Si le `result.json` de la version N est lisible et `partial`, la suite passe **directement par le repli du point 6** (relais HMAC des fichiers de la version N) ; sinon, une seule nouvelle tentative automatique (1.5, point 8), puis échec normal.
8. **« Réessayer »** demandé par la mère après un échec : même mécanisme que la suite si `clip/etat.json` contient au moins un plan fait ; sinon nouvelle graine de base (1.5, point 8). Échec définitif (`ClipError`) : `result.clip_error = {kind}` (« fallback » : trop de plans ratés ; « final » : contrôles finaux) ; pour « fallback », `result.todo` liste aussi les plans en repli (repris d'un voisin, faits en secours), que la suite refait (`adopt_previous`), pour que le Worker dimensionne son échéance et son quota ; une sortie sans `clip_error` est majorée par le Worker (`todo` + plans en repli). Phase 2 en « trop de plans ratés » sans aucun plan fait alors que des images clés manquent (phase 1 arrêtée par son échéance) : nouveau départ par la phase 1, une phase 2 ne dessinant jamais d'image.
9. **Garde-fou de quota** (Worker) : lancer seulement si `quota restant − 1,25 × E ≥ 2 h` (réserve pour les chansons, 1.5, point 6) ; ce qui arrive quand le quota s'épuise en pleine session n'est pas documenté [V].

Test de la reprise sans quota GPU : petits notebooks CPU (`enableGpu: false`) — (a) le premier écrit `clip/etat.json` et sort en `partial` (COMPLETE), le second le monte et le relit ; (b) un premier qui écrit `clip/etat.json` puis **se termine en ERROR** (exception non attrapée), pour vérifier quelle version Kaggle monte alors, si `ListKernelSessionOutput` liste ses fichiers, et que le relais HMAC du point 6 fonctionne.

---

## 5. Commandes ffmpeg exactes

Toutes testées en local avec ffmpeg 6.1.1-3ubuntu5 (la version mesurée sur Kaggle) et libass 0.17.1, sur des plans synthétiques ; les vraies images d'IA coûteront 1,5 à 2 fois plus à encoder [E].

### 5.1 Plan : PNG (32 i/s) → MP4 intermédiaire

**Ne pas réutiliser `video.encode` telle quelle à 32 i/s.** Elle passe par le démultiplexeur `concat` avec `duration 1/fps` et `-r fps` [C `video.py:100-109`]. Mesuré le 2026-12-06 sur 161 PNG : à 32 i/s, `concat` donne **162 images** (5,0625 s, dernière image doublée) ; le démultiplexeur `image2` en donne **161** (5,031 s) ; à 16 i/s, `concat` donne bien 81 images [M, ffmpeg 6.1.1]. Une image doublée en fin de plan fausse le contrôle du nombre d'images (2.3, `MAX_OUT = 161`) et, pour un segment qui utilise le plan jusqu'au bout, ajoute une image figée et décale `L_acc` (5.2). Nouvelle fonction `video.encode_seq` :

```bash
# PNG RIFE de ComfyUI : <prefix>_00001_.png … (numérotation continue, compteur propre au préfixe)
ffmpeg -loglevel error -y -framerate 32 -start_number 1 -i /tmp/vocalia/out1/plan_007_%05d_.png \
  -c:v libx264 -preset veryfast -crf 14 -pix_fmt yuv420p -movflags +faststart clip/plans/plan_007.mp4
```

`-start_number` = plus petit numéro trouvé (ComfyUI reprend le compteur d'un préfixe déjà utilisé ; un préfixe unique par plan et par tentative, par exemple `plan_007_t1`, l'évite). Contrôle : `probe(...)["frames"] == attendu` (161 pour 81 images Wan interpolées par RIFE ×2), sinon erreur. Alternative non testée : nœud `SaveVideo`/`CreateVideo` de ComfyUI directement dans le graphe RIFE [V].

La conversion RVB → YUV par défaut est BT.601 et non marquée (rouge pur : Y = 81, contre 63 en BT.709 [M]) : le montage convertit avec `in_color_matrix=bt601:out_color_matrix=bt709`.

### 5.2 Montage complet (démonstration testée, `scripts/demo.sh`)

4 segments sur la grille, 1 fondu centré sur un temps fort, 1 plan réutilisé (miroir + recadrage fixe, fenêtre de fin), karaoké ASS incrusté, AAC 192 k, faststart. Résultat : 192 images, 12,000 s vidéo et audio, décalage 0 ms, 2 coupes sur 2 [M].

```bash
S=../t16/shots ; F=../../fonts
M="flags=lanczos:in_color_matrix=bt601:out_color_matrix=bt709:in_range=tv:out_range=tv"
ffmpeg -hide_banner -loglevel error -y \
  -i $S/shot00.mp4 -i $S/shot01.mp4 -i $S/shot08.mp4 -i $S/shot08.mp4 -i chanson12.wav \
  -filter_complex "
[0:v]trim=start_frame=0:end_frame=44,setpts=N/(16*TB),scale=832:480:$M,setsar=1,format=yuv420p[s0];
[1:v]trim=start_frame=0:end_frame=46,setpts=N/(16*TB),scale=832:480:$M,setsar=1,format=yuv420p[s1];
[2:v]trim=start_frame=0:end_frame=54,setpts=N/(16*TB),scale=832:480:$M,setsar=1,format=yuv420p[s2];
[3:v]trim=start_frame=25:end_frame=81,setpts=N/(16*TB),hflip,crop=714:412:58:40,scale=832:480:$M,setsar=1,format=yuv420p[s3];
[s0][s1]concat=n=2:v=1:a=0[g0];
[s2][s3]concat=n=2:v=1:a=0[g1];
[g0][g1]xfade=transition=fade:duration=0.5:offset=5.125[x1];
[x1]fade=t=out:st=11.2:d=0.8,ass=karaoke.ass:fontsdir=$F:shaping=complex,format=yuv420p[v]" \
  -map "[v]" -map 4:a:0 \
  -c:v libx264 -preset slow -crf 20 -maxrate 1800k -bufsize 3600k -profile:v high -pix_fmt yuv420p -g 32 \
  -fps_mode passthrough -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv \
  -c:a aac -b:a 192k -ac 2 -map_metadata -1 -movflags +faststart demo.mp4
```

Offset du fondu : groupe 0 = 44 + 46 = 90 images, h = 4 images à 16 i/s, offset = (90 − 2h)/16 = 5,125 s ; total = 90 + 110 − 8 = 192 images. Formule générale : `offset_k = (L_acc − 2h)/F`, puis `L_acc ← L_acc + L_groupe − 2h` (le total retombe exactement sur `round(D × F)`, assertion vérifiée [M]).

Variante audio déjà en AAC (import M4A) : remplacer `-c:a aac -b:a 192k -ac 2` par `-c:a copy` (flux identique octet pour octet, décalage 0 ms [M], `scripts/demo_copy.sh`).

### 5.3 Montage en 1280x720 avec recadrage et CAS (essai du 2026-12-05)

Même démonstration, sortie 720p, recadrage au vrai 16:9 et accentuation de la luma avant le karaoké. Résultat : 192 images, 12,000 s, 4,6 s d'encodage [M].

```bash
ffmpeg -hide_banner -loglevel error -y \
  -i $S/shot00.mp4 -i $S/shot01.mp4 -i $S/shot08.mp4 -i $S/shot08.mp4 -i chanson12.wav \
  -filter_complex "
[0:v]trim=start_frame=0:end_frame=44,setpts=N/(16*TB),crop=832:468:0:6,scale=1280:720:$M,setsar=1,format=yuv420p[s0];
[1:v]trim=start_frame=0:end_frame=46,setpts=N/(16*TB),crop=832:468:0:6,scale=1280:720:$M,setsar=1,format=yuv420p[s1];
[2:v]trim=start_frame=0:end_frame=54,setpts=N/(16*TB),crop=832:468:0:6,scale=1280:720:$M,setsar=1,format=yuv420p[s2];
[3:v]trim=start_frame=25:end_frame=81,setpts=N/(16*TB),hflip,crop=714:402:58:40,scale=1280:720:$M,setsar=1,format=yuv420p[s3];
[s0][s1]concat=n=2:v=1:a=0[g0];
[s2][s3]concat=n=2:v=1:a=0[g1];
[g0][g1]xfade=transition=fade:duration=0.5:offset=5.125[x1];
[x1]cas=strength=0.4:planes=1,fade=t=out:st=11.2:d=0.8,ass=k.ass:fontsdir=$F:shaping=complex,format=yuv420p[v]" \
  -map "[v]" -map 4:a:0 \
  -c:v libx264 -preset slow -crf 20 -maxrate 3500k -bufsize 7000k -profile:v high -pix_fmt yuv420p -g 32 \
  -fps_mode passthrough -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv \
  -c:a aac -b:a 192k -ac 2 -map_metadata -1 -movflags +faststart demo_cas.mp4
```

(`k.ass` = `karaoke.ass` avec `PlayResX: 1280`, `PlayResY: 720` et une taille de 54.)

### 5.4 Modèle général généré par `montage.encode` (testé sur 3 min, 48 entrées, 720p à 32 i/s : 269 s en `slow`, 234 s en `medium`, 25 à 27 Mo, 39 coupes sur 39, 0 ms [M])

```
ffmpeg -hide_banner -loglevel error -nostats -y \
 -threads 2 -i clip/plans/plan_000.mp4 … -threads 2 -i clip/plans/plan_NNN.mp4 -i chanson.(flac|mp3|m4a) \
 -filter_complex "<graphe>" -map "[vout]" -map K:a:0 \
 -c:v libx264 -preset slow -crf 20 -maxrate {cap}k -bufsize {2cap}k -profile:v high -pix_fmt yuv420p \
 -g 64 -fps_mode passthrough -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv \
 -c:a aac -b:a 192k -ac 2   (ou -c:a copy si AAC-LC) \
 -map_metadata -1 -map_chapters -1 -metadata title="{titre}" -movflags +faststart clip.mp4
```

Chaîne d'un segment : `[k:v]trim=start_frame={src0}:end_frame={src1},setpts=N/(32*TB)[,hflip][,crop=…],scale=W:H:flags=lanczos:in_color_matrix=bt601:out_color_matrix=bt709:in_range=tv:out_range=tv,setsar=1,format=yuv420p[sk]`.
Chaîne finale : `[acc]{style_post}cas=strength=0.4:planes=1,fade=t=out:st={D−0.8}:d=0.8,ass={ass}:fontsdir={fonts}:shaping=complex,format=yuv420p[vout]` (sans `ass=` si le karaoké est désactivé). Niveau H.264 choisi par x264 : 3.0 en 480p16, 3.2 en 720p32 [M].

### 5.5 Styles déterministes (essai du 2026-12-05)

```bash
# noir et blanc : saturation moyenne mesurée 0 (signalstats SATAVG = 0)
[g0]hue=s=0,cas=strength=0.4:planes=1,…
# rétro : commande valide (161 images produites), grain temporel sur la luma
[g0]curves=preset=vintage,noise=c0s=7:c0f=t,cas=strength=0.4:planes=1,…
```

### 5.6 Affiche (`build_poster`, testée en français et en hébreu)

```bash
ffmpeg -hide_banner -loglevel error -y -i clip/cles/cle_007.png \
  -vf "scale=1280:720:force_original_aspect_ratio=increase:flags=lanczos,crop=1280:720,setsar=1,ass=poster.ass:fontsdir=kaggle/fonts:shaping=complex" \
  -frames:v 1 -q:v 3 affiche.jpg
```

`poster.ass` : styles `Titre` (Vocalia Titre, Encoding 1), `Hebreu` (Vocalia Hebreu, Encoding −1), `Marque` (Vocalia Texte, abricot), `Fond` ; événement de fond `{\pos(0,H−0,42H)\blur(0,05H)\1a&H38&\p1}m 0 … {\p0}` (rectangle flou), puis titre et « VOCALIA » [M, prototype].

### 5.7 Contrôles

```bash
# plan : noir, figé, mouvement (images d'origine seulement = indices pairs)
ffmpeg -hide_banner -nostats -i plan.mp4 -vf "select='not(mod(n\,2))',blackdetect=d=0.2:pix_th=0.08,freezedetect=n=0.003:d=0.8,signalstats,metadata=print:key=lavfi.signalstats.YDIF" -f null - 2>&1
# clip final : coupes, noir, figé en un seul décodage
ffmpeg -hide_banner -nostats -i clip.mp4 -an -vf "scdet=threshold=10,metadata=mode=print:key=lavfi.scd.score,blackdetect=d=0.1:pix_th=0.10,freezedetect=n=-55dB:d=0.75" -f null -
# audio pour l'intercorrélation (30 s, 8 kHz, mono, float32)
ffmpeg -v error -i clip.mp4 -map 0:a:0 -ac 1 -ar 8000 -t 30 -f f32le -
# description du flux
ffprobe -v error -count_frames -show_entries stream=index,codec_type,codec_name,profile,level,pix_fmt,width,height,avg_frame_rate,r_frame_rate,nb_read_frames,duration,start_time,sample_rate,channels,bit_rate,color_space,color_primaries,color_transfer:format=duration,size,bit_rate -of json clip.mp4
```

### 5.8 Replis et notebook CPU

```bash
# interpolation sans GPU (10,6 s par plan de 81 images en mci, 17,0 s avec les options ci-dessous ; 159 images en sortie) [M]
ffmpeg -loglevel error -y -i plan16.mp4 -vf minterpolate=fps=32:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1 \
  -c:v libx264 -preset medium -crf 18 -pix_fmt yuv420p plan32.mp4
# 9:16 déduit d'un clip 16:9 (fond flou) : 192 images, 12,000 s (essai du 2026-12-05) ;
# incruster les sous-titres APRÈS cette étape (sinon minuscules et en double dans le flou)
ffmpeg -hide_banner -loglevel error -y -i clip169.mp4 -filter_complex \
  "[0:v]split=2[bg][fg];[bg]scale=720:1280:force_original_aspect_ratio=increase:flags=bilinear,crop=720:1280,gblur=sigma=30,eq=brightness=-0.08[b];[fg]scale=720:-2:flags=lanczos[f];[b][f]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]" \
  -map "[v]" -map 0:a -c:v libx264 -preset veryfast -crf 20 -c:a copy -movflags +faststart clip916.mp4
# accentuation si cas manquait : unsharp en remplacement
… ,unsharp=5:5:0.5:5:5:0, …
# extrait pour un statut (T0 = début du premier refrain, D ≤ 90 s ; testé le 2026-12-06 sur 20 s en 720x1280 32 i/s :
# valeurs calculées en Python ; T0 = 5, D = 10 → 320 images, 10,000 s, fondus vidéo et audio présents [M])
ffmpeg -hide_banner -loglevel error -y -ss {T0} -i clip916.mp4 -t {D} -filter_complex \
  "[0:v]fade=t=in:st=0:d=0.5,fade=t=out:st={D-1}:d=1,format=yuv420p[v];[0:a]afade=t=in:st=0:d=0.5,afade=t=out:st={D-1.5}:d=1.5[a]" \
  -map "[v]" -map "[a]" -c:v libx264 -preset veryfast -crf 20 -c:a aac -b:a 192k -movflags +faststart extrait.mp4
```

Avec `-ss` avant `-i` et un réencodage, la coupe est exacte à l'image (pas besoin d'une image clé à T0) [M : 320 images pour 10 s à 32 i/s].

**Notebook CPU `vocalia-x-<id>`** (v2) : « Obtenir aussi la version verticale », « Version sans paroles » quand elle n'a pas été faite dans la session GPU, « Extrait pour un statut ». Métadonnées `enableGpu: false`, `kernelSources` = le notebook du clip (sa dernière version réussie, 4.7 point 5) ; il relit `clip/plans/`, `clip/etat.json` et la chanson, et remonte avec `montage.encode` (le 9:16 natif demande de recadrer les plans 16:9 : préférer le fond flou ci-dessus) ou coupe l'extrait. Une session CPU **ne consomme pas le quota GPU** d'après la page de quota de Kaggle [V : à confirmer en relevant le quota avant et après l'essai] ; elle reste limitée à 12 h. Nouveau type de job `extra` dans la même file : avec `MAX_RUNNING` = 2 par défaut [C `engine.js:382`], il peut tourner pendant un autre clip, mais seulement une fois **son** clip terminé (il lit les sorties de la dernière version réussie) ; la règle « un seul clip à la fois » (`engine.js:385`) ne doit pas le bloquer, donc `kind: 'extra'` et non `'clip'`. Durée attendue : 5 à 15 min selon l'encodage [E, à mesurer].

### 5.9 Durée décodée de la chanson

```bash
ffprobe -v error -select_streams a:0 -show_entries stream=sample_rate -of json chanson.mp3
ffmpeg -v error -i chanson.mp3 -map 0:a:0 -ac 1 -f s16le -   # durée = octets / 2 / fréquence
```

### 5.10 Sonde au début du job

```bash
# 2e colonne = nom du filtre ; les 11 doivent sortir (11 sur 11 avec ffmpeg 6.1.1 [M]).
# L'ancienne forme grep " (xfade|…) " sortait 16 lignes (5 descriptions contiennent « noise ») : un compte faux, et un filtre absent pouvait passer inaperçu [M].
ffmpeg -hide_banner -filters | awk '{print $2}' | grep -xE 'xfade|ass|subtitles|scdet|freezedetect|blackdetect|cas|hue|curves|noise|minterpolate'
ffmpeg -hide_banner -encoders | awk '{print $2}' | grep -xE 'libx264|aac'
ffmpeg -hide_banner -buildconf | grep -E "libass|libfribidi|libharfbuzz|libx264"
```

---

## 6. Vérifications à consigner dans `docs/VERIFICATIONS.md`

Format du fichier : affirmation | source | date | résultat. Date : 2026-12-05 pour les tableaux 6.1 à 6.6, sauf les lignes marquées « (2026-12-06) », corrigées lors de la revue ; 2026-12-06 pour tout le tableau 6.7.

### 6.1 Interpolation

| Affirmation | Source | Résultat |
|---|---|---|
| ComfyUI v0.47.3 contient des nœuds natifs `FrameInterpolationModelLoader` (model_name) et `FrameInterpolate` (interp_model, images, multiplier 2 à 16), pour RIFE et FILM | `comfy_extras/nodes_frame_interpolation.py:17-197`, `nodes.py:2550`, `folder_paths.py:61` (commit e99239b) | Confirmé (code lu, nœuds exécutés sur CPU) |
| Le RIFE natif n'accepte que les modèles à 5 blocs (4.25, 4.26), pas 4.7 à 4.22 | `comfy_extras/frame_interpolation_models/ifnet.py:64-131` | Confirmé |
| Sur T4, le chargeur passe RIFE en fp16 | `nodes_frame_interpolation.py:39`, `comfy/model_management.py:2048-2056` | Confirmé par le code (capacité 7.5) |
| Poids Practical-RIFE sous MIT, 4.25 conseillée par défaut | https://github.com/hzwer/Practical-RIFE README:13,16,17 et LICENSE | Confirmé |
| Comfy-Org/Frame-Interpolation : non soumis à acceptation, safetensors RIFE 4.25, 4.26, FILM, carte « mit-and-apache-2.0 » | https://huggingface.co/api/models/Comfy-Org/Frame-Interpolation (sha aa7009be) | Confirmé, téléchargé sans jeton |
| `rife_v4.25` et `rife_v4.26` de Comfy-Org sont identiques aux `flownet.pkl` officiels | zips Google Drive de Practical-RIFE, comparaison tenseur par tenseur | Confirmé : 158 tenseurs, écart maximal 0,0 |
| Le miroir HF Isi99999/Frame_Interpolation_Models a une licence claire | https://huggingface.co/api/models/Isi99999/Frame_Interpolation_Models | Infirmé (étiqueté Apache 2.0 pour des poids MIT, pickles et fichiers parasites) : à éviter |
| Le pack Fannovel16 se charge sans cupy | `config.yaml`, `vfi_models/ops/__init__.py` | Infirmé : cupy ou taichi obligatoire |
| GIMM-VFI est sous MIT ou Apache | LICENSE GSeanCDAT/GIMM-VFI, carte Kijai | Infirmé : S-Lab License 1.0, non commercial ; écarté |
| Code FILM Apache 2.0 ; poids sans licence propre | https://github.com/google-research/frame-interpolation | Confirmé ; RIFE reste le choix principal |
| Coût RIFE 4.26 : 18,9 GFLOPs par image calculée à 832x512 ; FILM 1 814 | torch FlopCounter sur le code ComfyUI | Mesuré |
| Les vrais nœuds ComfyUI fonctionnent avec les poids Comfy-Org | venv CPU, ComfyUI v0.47.3 | Confirmé pour RIFE 4.26 (originaux identiques, erreur 0,0043 contre 0,0226 pour un fondu) ; FILM non testé par le nœud |
| ffmpeg `minterpolate` est un repli utilisable | mesure locale ffmpeg 6.1.1 | Mesuré : 10,6 à 17,0 s par plan, 159 images |
| `--fps` de Practical-RIFE recadence la vidéo | `inference_video.py:106-140` | Infirmé : `--multi=2 --fps=30` sur du 16 i/s ralentit de 6 % (cas des notebooks Isi-dev) |
| Temps RIFE sur T4 | extrapolation (supplément ECCV 2022, FLOPs, fiche T4) | Estimé 2 à 4 s par plan ; à mesurer en M3 |

### 6.2 Agrandissement

| Affirmation | Source | Résultat |
|---|---|---|
| Real-ESRGAN sous BSD-3, poids dans les releases sans licence propre | https://github.com/xinntao/Real-ESRGAN LICENSE, docs/model_zoo.md:13-42 | Confirmé (BSD-3 du dépôt) |
| Lanczos + CAS est la méthode la plus fidèle, Real-ESRGAN seul dégrade et scintille | mesures sur deux sorties officielles Wan 2.2 Lightning 720p (lightx2v/Wan2.2-Lightning) | Mesuré : modèles seuls −3 à −7 dB, scintillement +16 à +68 % ; animevideov3 à 50 % meilleur sur l'illustré |
| Le paquet pip `realesrgan` est inutilisable avec torch 2.11 | basicsr 1.4.2 `degradations.py:8` ; torchvision 0.17 sans `functional_tensor` | Confirmé |
| `ImageUpscaleWithModel` de ComfyUI calcule en fp32 et alloue la sortie entière en float32 sur CPU | `comfy_extras/nodes_upscale_model.py`, `comfy/utils.py:1236` | Confirmé : 6,2 Go de RAM pour 81 images en x4 |
| SeedVR2 : Apache 2.0, pris en charge par ComfyUI, mais trop lent sur T4 | API HF ByteDance-Seed/SeedVR2-3B ; README numz/SeedVR2_comfyUI | Licence confirmée ; 10 à 16 min par plan estimées ; écarté |
| FlashVSR inutilisable sur T4 | README OpenImagingLab/FlashVSR:116-123, flash-attention README:145 | Confirmé |
| Upscalers communautaires (4x-UltraSharp, Remacri…) sous CC-BY-NC-SA | OpenModelDB | Confirmé ; non retenus |
| Le filtre `cas` existe dans ffmpeg 6.1.1 et s'enchaîne avec xfade et ass | Changelog ffmpeg 4.3 ; essai du 2026-12-05 (1280x720, 192 images) | Confirmé en local ; Kaggle à vérifier par la sonde |
| WhatsApp envoie en 480p en qualité standard, 720p au plus en HD | TechCrunch 2023-08-25, 9to5mac 2023-08-24 | Confirmé (presse) |

### 6.3 Rythme, paroles, karaoké

| Affirmation | Source | Résultat |
|---|---|---|
| beat_this : code et poids sous MIT | LICENSE, pyproject, README section License (commit b95c8ab, 2026-05-28) | Confirmé |
| Poids beat_this hébergés sur le Nextcloud de JKU, final0 = 81 058 141 o, SHA1 e1506282… | `beat_this/inference.py:13`, téléchargement | Confirmé ; lien déjà cassé une fois (CHANGELOG 1.1.0) → cache Kaggle |
| beat_this tourne sous Python 3.13 et torch 2.11 sans madmom | exécution locale (`dbn=False`) | Confirmé |
| beat_this et librosa s'accordent | beats_bench.py, F-mesure à 70 ms | Infirmé (0,15 à 0,73, erreurs d'octave) → contrôle par le BPM d'ACE-Step |
| librosa 0.11.0 n'a pas `recurrence_novelty` | librosa 0.11.0 `segment.py` | Confirmé |
| ACE-Step 1.5 produit un LRC natif (attention croisée du DiT + DTW) ; tenseurs dans `extra_outputs` sauf `ACESTEP_SAVE_MEMORY=1` | `lyric_timestamp.py:15`, `dit_alignment.py`, `inference.py:1069-1102`, `gpu_config.py:1573` (commit ca1e85f) | Confirmé ; précision non documentée |
| Whisper large-v3-turbo a des têtes d'alignement pour l'horodatage par mot | `generation_config.json` HF ; `whisper/__init__.py:49` | Confirmé, identiques des deux côtés |
| transformers 5.20.2 gère `return_timestamps="word"` (attention eager forcée) | `pipelines/automatic_speech_recognition.py:548-580`, `generation_whisper.py:704-707` | Confirmé |
| L'horodatage par mot est léger en mémoire | mesure locale | Infirmé : ~2,9 Go par fenêtre de 30 s en fp16 ; `batch_size=1` |
| Le découpage `chunk_length_s` du pipeline transformers garde des horodatages par mot fiables | docstring `kaggle/pipeline/lyricsync.py:15-17` (mesure d'une autre session) | Infirmé : 4,5 s d'erreur au pire contre 0,3 s avec des fenêtres de 30 s passées seules → `Transcriber.words` |
| difflib suffit pour aligner transcription et paroles | align_proto.py, banc synthétique | Infirmé (p90 de 25 à 45 s) ; Gotoh : médiane 0,11 s, p90 0,27 à 0,29 s |
| WhisperX installable sur l'image Kaggle | `pyproject.toml` de WhisperX | Infirmé : torch~=2.8.0 |
| Aligneur français par défaut de WhisperX | `alignment.py:54`, README voxpopuli | CC BY-NC 4.0 : exclu |
| Aligneur hébreu libre | `imvladikon/wav2vec2-xls-r-300m-hebrew`, modèles MMS | Infirmé (pas de licence ; MMS CC BY-NC) |
| Les polices du site couvrent l'hébreu | fontTools sur les woff2 du site | Infirmé : 0 lettre hébraïque |
| libass : `Encoding=-1` met en page le texte hébreu dans le bon ordre ; `\kf` se remplit de gauche à droite dans un mot hébreu | `libass/ass_shaper.c`, Changelog 0.16.0, mesure pixel par pixel libass 0.17.1 | Confirmé et mesuré |
| Noto Sans Hebrew : OFL, sans nom réservé, 88 glyphes hébreux | google/fonts `ofl/notosanshebrew/METADATA.pb`, OFL.txt | Confirmé |
| Atkinson Hyperlegible Next et Fraunces : OFL sans nom réservé (instanciation permise) | `site/fonts/OFL-*.txt` | Confirmé |

### 6.4 Storyboard et images

| Affirmation | Source | Résultat |
|---|---|---|
| AutoMV : Apache 2.0, dépend d'API payantes (Gemini, Volcengine, Jimeng) | LICENSE, `config.py:7-13` (commit ed731e4) | Confirmé ; référence de lecture seulement |
| AutoMV confie le minutage au LLM et ne réutilise pas les refrains | `picture.py:470-484`, `:460-542` | Confirmé |
| FLUX.2 klein accepte 10 références (CLAUDE.md) | https://docs.bfl.ai/flux_2/flux2_overview, tableau « Which Model to Choose? », ligne « Multi-reference » | **Corrigé (2026-12-06)** : « Up to 4 » pour [klein] ; « Up to 8 (API), 10 (playground) » pour [max], [pro] et [flex] ; « Recommended max 6 » pour [dev]. Les 10 de CLAUDE.md sont la limite du playground des modèles payants. Le nœud ComfyUI n'impose pas de plafond : 4 est la limite annoncée par BFL, le pipeline en utilise 3 au plus |
| Dans ComfyUI, la première ReferenceLatent est « image 1 » | `comfy/model_detection.py:287-288`, `comfy/ldm/flux/model.py:431-433`, flux2 `sampling.py:76` | Confirmé |
| FLUX.2 klein 4B : Apache 2.0, libre d'accès ; klein 9B non commercial | API HF black-forest-labs/FLUX.2-klein-4B | Confirmé |
| Ministral 3 8B a un encodeur de vision (0,4B) | fiche HF Ministral-3-8B-Instruct-2512-BF16 | Confirmé ; fiabilité comme vérificateur à mesurer |
| Consignes de prompt Wan 2.2 I2V : mouvement, anglais, ≤ 100 mots | Wan2.2 `wan/utils/system_prompt.py:85-104` | Confirmé |
| Le LoRA Lightning produit des artefacts sur les mouvements amples | lightx2v/Wan2.2-Lightning README:155-157 (section « Wan2.2-T2V-A14B-NFE4 Limitation ») | **Précisé (2026-12-06)** : énoncé pour le LoRA **T2V** ; rien d'écrit pour l'I2V. Appliqué à l'I2V par prudence (mouvements modérés dans les prompts) [E] |
| Whisper large-v3-turbo traduit | README openai/whisper:88, 102 | Infirmé |
| xgrammar contraint `generate` de transformers | PyPI xgrammar 0.2.9, `xgrammar/contrib/hf.py` | Licence et API confirmées ; installation sur Kaggle à vérifier |
| Le job clip reçoit style, voix, langue, traduction | `worker/src/engine.js` `createClip` | Infirmé : à ajouter (1.5) |

### 6.5 ComfyUI, ordonnancement, budget

| Affirmation | Source | Résultat |
|---|---|---|
| `SaveConditioning` / `ConditioningLoader` enregistrent et relisent un conditionnement avec ses options tensorielles | ComfyUI `comfy_extras/nodes_cond.py:67-131` | Confirmé (code) |
| `SaveLatent` / `LoadLatent` natifs ; `LoadLatent` renvoie `{"samples": …}` | `nodes.py:510-600` | Confirmé (code) |
| Un fichier ajouté dans un dossier de modèles après le démarrage est vu (cache invalidé par la date du dossier) | `folder_paths.py:493-519` | Confirmé (code) ; à vérifier en réel |
| `SaveImage` et `SaveLatent` écrivent le prompt en métadonnées, sauf `--disable-metadata` | `nodes.py:531-541`, `cli_args.py:217` | Confirmé |
| À cfg = 1, le passage négatif est sauté | `comfy/samplers.py:610` | Confirmé |
| `KSamplerAdvanced` ne renvoie que le latent copié | `nodes.py:1600-1603` | Confirmé |
| ComfyUI-GGUF recopie l'expert en RAM et garde les patchs LoRA sur CPU | ComfyUI-GGUF 6ea2651 `nodes.py:46`, `:92-121` | Confirmé (code) → ~21 Go par serveur en mode naïf |
| Mémoire épinglée jusqu'à ~15 Gio par processus | `model_management.py:1690-1698`, `cli_args.py:207` | Confirmé (formule) |
| DynamicVRAM actif par défaut | `main.py:285-322`, `cli_args.py:336-339` | Confirmé ; compatibilité avec GGUF à vérifier |
| Wan 2.2 I2V A14B : dim 5120, 40 couches, Apache 2.0, libre d'accès | `high_noise_model/config.json`, API HF | Confirmé |
| Repère Isi-dev ~13 min par plan 480p sur T4 | notebook `wan2_2/wan22_Lightx2v.ipynb` (0c35588 à eaf321d) | Confirmé comme annonce : **6 pas**, SageAttention activé par le nœud `PathchSageAttentionKJ` de KJNodes (triton 3.2.0, sageattention 1.0.6) ; qu'il s'exécute vraiment sur T4 n'est pas montré (2026-12-06) |
| SageAttention 1.0.6 : BSD-3, Triton pur | PyPI, LICENSE de la roue | Licence confirmée ; T4 + torch 2.11 à mesurer. PyPI : « optimized for RTX4090 and RTX3090 GPUs. Performance improvements may not be significant on other GPU architectures » ; ComfyUI repasse en silence sur l'attention PyTorch si `sageattn` échoue (`comfy/ldm/modules/attention.py:744-749`) → gain non supposé (2026-12-06) |
| `sessionTimeoutSeconds` doit rester sous le maximum global | kagglesdk 0.1.39 `kernels/types/kernels_api_service.py:2013-2015` | Confirmé ; compté en « seconds of runtime » (file non comprise), d'où `runningAt` côté Worker (2026-12-06) |
| Sorties conservées après une coupure à 12 h | forums Kaggle 532451, 535791 | Non confirmé, non documenté → ne jamais atteindre la limite |
| L4, A100, H100 disponibles par l'API | kaggle-cli `docs/kernels.md:137`, `:160-171` | **Précisé (2026-12-06)** : 8 accélérateurs listés (septembre 2026) ; « Some of these are only available to participants of specific competitions, and some are only available to Kaggle admins », sans dire lesquels ; `NvidiaL4` est cité en exemple de `--accelerator`. Disponibilité pour le compte de la mère **non vérifiée** [V] (Annexe A) ; le plan reste sur T4 x2 |
| `video.frames_for` peut produire un plan trop court | `kaggle/pipeline/video.py:94-97` | Confirmé : 3,6 s → 57 images au lieu de 58 |

### 6.6 Montage

| Affirmation | Source | Résultat |
|---|---|---|
| WhatsApp : 64 Mo au plus par vidéo, 2 Go en document, statut 90 s | https://faq.whatsapp.com/823886715479103/ | Confirmé (la limite de 16 Mo souvent citée est périmée) |
| `xfade` : offset relatif au premier flux, entrées à cadence constante et même format | https://ffmpeg.org/ffmpeg-filters.html#xfade + essais | Confirmé ; nombre d'images exact (192, 1 200, 2 400, 5 760) |
| Le filtre `ass` accepte `fontsdir` et `shaping=complex` | ffmpeg-filters#ass, `ffmpeg -h filter=ass` | Confirmé |
| ffmpeg convertit par défaut en BT.601 non marqué | essai : rouge Y = 81 contre 63 en BT.709 | Confirmé → conversion 601→709 au montage |
| Un flux AAC-LC copié reste identique et synchronisé | `cmp` du flux, intercorrélation | Confirmé : identique octet pour octet, 0 ms |
| La durée de l'en-tête MP3 n'est pas fiable | ffprobe 75,0498 s contre 75,000 s décodés | Confirmé |
| `scdet` à seuil fixe rate des coupes | documentation + mesure | Confirmé → détection du pic à l'image prévue |
| `hue=s=0` donne un noir et blanc exact ; `curves=preset=vintage,noise=c0s=7:c0f=t` est valide | essai du 2026-12-05 (signalstats) | Confirmé (SATAVG = 0) |
| L'image Kaggle a libass, fribidi, harfbuzz et libx264 | sonde à lancer | **À vérifier** (présents en local avec la même version) |

### 6.7 Vérifications de la revue (2026-12-06)

| Affirmation | Source | Résultat |
|---|---|---|
| `video.encode` (démultiplexeur `concat`, `duration 1/fps`, `-r fps`) donne le bon nombre d'images à 32 i/s | `kaggle/pipeline/video.py:100-109` ; essai local ffmpeg 6.1.1 sur 161 PNG | **Infirmé** : 162 images (5,0625 s) ; `image2` (`-framerate 32 -i …_%05d_.png`) : 161 images (5,031 s) ; à 16 i/s, `concat` donne bien 81 images → `encode_seq` (5.1) |
| soundfile lit tous les formats acceptés à l'import | `kaggle/pipeline/audio_qa.py:27-31`, `lyricsync.py:604`, `worker/src/engine.js` `IMPORT_TYPES` ; essai soundfile 0.14.0 / libsndfile 1.2.2 | **Infirmé** : M4A/AAC et WebM refusés (« Format not recognised »), MP3 lu → conversion en WAV PCM16 par ffmpeg (2.0) |
| `Job.run` distingue une fin partielle | `kaggle/pipeline/common.py:90-98` | **Infirmé** : `ok = True` dès que la fonction rend la main → `ok = not partial` (1.3) |
| Le Worker reconnaît un résultat partiel | `worker/src/engine.js:432` (`if (!result \|\| !result.ok)`) | **Infirmé** : seul `ok` est testé → tester `partial` d'abord (1.5, point 3) |
| Le délai du Worker suit celui de Kaggle | `engine.js:33` (`TIMEOUTS.clip = 41 400 s`), `:375` (`+ 600`), `:395` (`startedAt` au push) ; kagglesdk 0.1.39 `kernels/types/kernels_api_service.py:2013-2015` (« seconds of runtime ») | **Infirmé** : le Worker compte depuis le push, Kaggle depuis le début de l'exécution → `runningAt` (1.5, point 4) |
| L'API Kaggle permet d'arrêter une session | kagglesdk 0.1.39 `kernels/services/kernels_api_service.py:124-134`, `kernels/types/kernels_api_service.py:138-144` (`CancelKernelSession`, `POST /api/v1/kernels/cancel-session/{kernel_session_id}`) | Confirmé (code) ; obtention de `kernel_session_id` **à vérifier** |
| `kernelSources` accepte la sortie d'un notebook | kagglesdk `:1987-1990` (`{username}/{kernel-slug}`) | Confirmé pour le format ; version montée (dernière réussie ?) **à vérifier** par l'essai CPU de 4.7 |
| Le Worker lit toutes les sorties d'une version | `worker/src/kaggle.js:69-81` | Confirmé jusqu'à 1 000 fichiers (5 pages de 200) ; sortie prévue < 150 fichiers |
| `MAX_RUNNING` = 2 ; un seul clip à la fois ; chansons en parallèle | `engine.js:382-385` | Confirmé |
| `Engine.remove` arrête un clip en cours | `engine.js:281-286` | **Infirmé** : seuls les jobs en attente sont annulés (1.5, point 9) |
| `retry` reprend le travail fait | `engine.js:301-311` | **Infirmé** : relance `job.params` à l'identique (1.5, point 8) |
| `SaveLatent` est relevé par `Server.run` | ComfyUI e99239b `nodes.py:556` (`{"ui": {"latents": …}}`) ; `kaggle/pipeline/comfy.py:162-164` | **Infirmé** : `Server.run` ne lit que `images`, `gifs`, `videos` → ajouter `latents` |
| `SaveConditioning` publie une sortie d'interface | `comfy_extras/nodes_cond.py:130-134` | **Infirmé** : aucune → `glob` sur un préfixe unique |
| `LoadLatent` lit les sous-dossiers de l'entrée | `nodes.py:567-569` | **Infirmé** : racine seulement, `.latent` seulement |
| Le décodage VAE Wan réserve peu de mémoire | `comfy/sd.py:891-892`, `model_management.py:1287-1302` (fp16 sur T4) | **Infirmé** : ~5,6 Go au décodage, ~4,8 Go à l'encodage à 832x480 ; `VAEDecodeTiled` ne baisse l'estimation qu'avec `temporal_size` 16 ou des tuiles spatiales (~1,8 Go) [calcul ; à mesurer] |
| `WanImageToVideo` réduit l'image de départ proprement | `comfy_extras/nodes_wan.py:48`, `comfy/utils.py:1166` | **Infirmé** : bilinéaire sans antialiasing → réduction Lanczos par PIL avant `put_image` (2.6) |
| beat_this n'a besoin que de torch | `pyproject.toml`, `beat_this/preprocessing.py:3`, `inference.py:4` | **Infirmé** : torchaudio, soxr, einops, rotary-embedding-torch → sonde + `--no-deps` (2.0) |
| Qwen3-ASR / Qwen3-ForcedAligner remplacent Whisper pour le chant | README QwenLM/Qwen3-ASR l. 22, 39, 40 ; PyPI `qwen-asr` 0.0.6 | Non retenus : ASR sans hébreu, aligneur annoncé pour la parole seulement, paquet épinglé sur `transformers==4.57.6` |
| Dépôt `lightx2v/Wan2.2-Distill-Loras` | API HF | Confirmé : Apache 2.0, libre d'accès, modifié le 2026-10-16, deux LoRA I2V « 1022 » (634 645 944 + 739 472 104 octets) → à comparer en M3 |
| Dépôts Comfy-Org des caches toujours valides | API HF | Confirmé avec renommage (HTTP 307) : `flux2-klein` → `Flux-2-Klein-4B`, `Wan_2.2_ComfyUI_Repackaged` → `Wan-2.2`, `Wan_2.1_ComfyUI_repackaged` → `Wan-2.1` ; licences et tailles inchangées |
| `wan/utils/system_prompt.py:50-52` justifie la réécriture des célébrités | Wan2.2 `wan/utils/system_prompt.py` | **Infirmé** : ces lignes portent sur d'autres contenus ; citation retirée (3.5) |
| Demucs pour isoler la voix (CLAUDE.md §5) | README adefossez/demucs l. 320-324 | Code MIT, poids de licence floue (« likely … CC-NC-BY ») → non utilisé (2.1) |
| Polices : marques bidi U+200E / U+200F | fontTools sur `kaggle/fonts` | Mesuré : présentes dans `VocaliaHebreu.ttf`, absentes de `VocaliaTexte.ttf` et `VocaliaTitre.ttf` → marques seulement dans le style `Hebreu` |
| libass donne la bonne direction à un vers mêlant latin et hébreu | `kaggle/pipeline/lyrics.py:84` ; essai libass 0.17.1 | **Infirmé sans marque** (base gauche-droite si le vers commence en latin) ; juste avec U+200F en tête (2.9) |
| La sonde `grep " (xfade\|…) "` compte les filtres | essai ffmpeg 6.1.1 | **Infirmé** : 16 lignes pour 11 filtres (descriptions contenant « noise ») → `awk '{print $2}' \| grep -x` (5.10) |
| Un extrait coupé avec `-ss` avant `-i` et réencodé est exact | essai ffmpeg 6.1.1, 720x1280 à 32 i/s | Mesuré : 320 images pour 10,000 s (5.8) |
| Une session CPU ne compte pas dans le quota GPU | page de quota Kaggle (non relue) | **À vérifier** : relever le quota avant et après l'essai CPU de 4.7 |

---

## 7. Risques et plan B

| # | Risque | Signe ou mesure | Plan B |
|---|---|---|---|
| R1 | Les temps réels Wan dépassent l'estimation (pas > 165 s en SDPA) | s/it dans `comfy{gpu}.log`, rythme mesuré après 2 plans | plafond de plans uniques et dégradation (4.6) ; 640x368 ; 3 étapes ; SageAttention **seulement si la mesure M3 montre un gain** et aucun message « Error running sage attention » dans le journal (repli silencieux de ComfyUI, 2.7) |
| R2 | Le passage par fichiers entre les deux serveurs (plan A) ne donne pas le même résultat ou échoue | PSNR plan A contre graphe unique < 35 dB, erreur ComfyUI | Plan B : deux serveurs indépendants groupés par expert |
| R3 | RAM saturée (31 Gio) | `GpuSampler.ram_peak`, processus tué | `--disable-pinned-memory`, plan A, lots plus petits, `--disable-dynamic-vram` |
| R4 | ComfyUI-GGUF incompatible avec DynamicVRAM (rechargements, fuites) | temps par plan qui monte, VRAM qui ne redescend pas | `--disable-dynamic-vram` |
| R5 | Images noires ou NaN en fp16 sur Turing (Wan, FLUX) | contrôles 2.5 et 2.8 | nouvelle graine ; repli par plan ; sinon `--force-fp32` sur le VAE [V] |
| R6 | Dérive de style dans Wan (aquarelle ou dessin animé vers la photo, noir et blanc recoloré) ou dérive du visage sur 5 s | planche de vignettes, avis de Jonathan | post-traitement déterministe pour noir et blanc et rétro ; mots du WAN LEAD ; plans plus courts |
| R7 | Ressemblance des personnages insuffisante avec les références FLUX, ou fiches qui imposent leur pose | planche de 8 plans en M4 | face seule en gros plan, références à 0,5 Mpx, moins de personnages (0 ou 1) |
| R8 | Ministral produit un JSON invalide ou hors sujet | taux de JSON valides, réparations | xgrammar ou lm-format-enforcer ; plan de secours déterministe |
| R9 | Karaoké décalé sur du vrai chant | accord ACE/Whisper, couverture ; écoute de Jonathan sur une vidéo d'aperçu | désactiver (règles 2.1) ; par vers sans balayage |
| R10 | Hallucinations de Whisper en français ou en hébreu sur la musique | liste noire, boucles | compléter la liste ; karaoké coupé |
| R11 | Chanson en hébreu : Ministral ne comprend pas les paroles | storyboard générique | `translation` transmise par le Worker ; v2 Qwen3-8B |
| R12 | ffmpeg de Kaggle sans libass, fribidi ou harfbuzz | sonde 5.10 | pas de karaoké ni de titre ; ffmpeg statique GPL en dernier recours |
| R13 | Coupe interne dans un plan Wan (RIFE fond deux scènes) | `scdet` par plan | FILM ou `minterpolate` ; refaire le plan |
| R14 | Session coupée par Kaggle, sorties perdues | statut ERROR sans `result.json` lisible | échéance interne (`deadline_s`, 4.7), sauvegarde par plan, notebook de suite, ≤ 8 h planifiées ; ERROR avec `result.json` partiel → relais HMAC (4.7 points 6-7) ; sinon une seule nouvelle tentative automatique |
| R15 | Montage d'un notebook frère en entrée non conforme (mauvaise version) | test CPU sans GPU | liens signés du Worker (4.7 point 6) |
| R16 | Quota épuisé en pleine session, ou clip qui prive les chansons de la semaine | quota relu avant lancement | garde-fou `quota restant − 1,25 × E ≥ 2 h` (réserve pour les chansons) ; `deadline_s` plafonné à 9 h ; message « le clip partira samedi » |
| R17 | Débit de `/kaggle/input` et délai de démarrage avec ~63 Go d'entrées | délai « en file » → « en cours », premier chargement de chaque fichier | réduire les entrées (Whisper dans le cache outils, pas le cache chanson entier) ; plus tard, regrouper les caches |
| R18 | Lien du Nextcloud de JKU cassé (beat_this) | échec du notebook de cache | copie déjà en cache Kaggle ; repli librosa |
| R19 | Cadence de 32 i/s mal prise par WhatsApp ou les stories | test d'envoi par Jonathan | 24 i/s exacts (`multiplier=3`, une image sur deux) ; vérifier alors l'offset de `xfade` (non entier en images) |
| R20 | Import long (8 min) : débit plafonné à ~780 kb/s en 720p | `video_bitrate_cap` | 480p natif au-delà de ~5 min ; envoi en document |
| R21 | Répétitions visibles (refrains réutilisés) | planche, avis de Jonathan | plafonds de réutilisation de 2.3 (3 utilisations par plan, 20 s d'écart, 40 % du clip) ; plus de plans neufs dans le dernier refrain si le budget le permet ; variations |
| R22 | Contenu personnel dans des fichiers ou journaux | relecture du code | `--disable-metadata`, URL signée jamais journalisée, `storyboard.json` et planches seulement dans la sortie Kaggle privée |
| R23 | Enfants à l'image | règles du prompt et liste interdite | vêtements du quotidien, ni bain ni maillot ; contrôle 3.3.4 |
| R24 | Une seule commande ffmpeg avec ~130 entrées (import de 8 min) | mémoire au pic | montage section par section en intermédiaire sans perte, puis assemblage |
| R25 | ComfyUI natif récent (nœuds d'interpolation, conditionnements) qui change d'interface | mise à jour de ComfyUI | commit fixé dans `comfy.py` ; ne monter de version qu'avec le banc |
| R26 | Import M4A/AAC (iPhone) ou WebM illisible par soundfile | « Format not recognised » | conversion systématique en WAV PCM16 par ffmpeg avant toute analyse (2.0) ; l'original sert seulement au `-c:a copy` |
| R27 | Le Worker déclare l'échec d'un clip qui tourne encore (délai compté depuis le push, file d'attente longue) | `runningAt − startedAt` > 30 min | délai compté depuis `runningAt` (1.5, point 4) ; un job jamais vu `RUNNING` échoue après 12 h avec un message distinct |
| R28 | Clip supprimé ou abandonné qui continue des heures sur le quota | job supprimé encore `RUNNING` | `{"stop": true}` par `progress_url` ; `CancelKernelSession` (obtention de `kernel_session_id` à vérifier) (1.5, point 9) |
| R29 | Vers mêlant latin et hébreu affiché dans le mauvais ordre | rendu de l'affiche et de l'aperçu karaoké | U+200F / U+200E en tête des lignes du style `Hebreu` (2.9) ; `glyph_coverage` ; sinon karaoké coupé pour la chanson |
| R30 | Transformation progressive dans un plan (visage qui fond, personnage qui change) | SSIM première/dernière image (2.8) ; planche | nouvelle graine ; mouvements plus modérés ; v2 distance d'embeddings |
| R31 | Second démarrage (phase 2) trop coûteux ou montage de la sortie de phase 1 qui échoue | mesure M4 (file + démarrage + montage) | un seul notebook qui enchaîne tout (sections 0 et 1.6) |
| R32 | « Réessayer » qui jette les plans déjà faits | `retry` relance `job.params` à l'identique aujourd'hui | reprise par notebook de suite si `clip/etat.json` a au moins un plan (1.5, point 8 ; 4.7 point 8) |
| R33 | Image doublée en fin de plan (démultiplexeur `concat` à 32 i/s) | `probe(...)["frames"]` ≠ attendu | `encode_seq` (image2), contrôle d'égalité stricte (5.1) |

---

## Annexe A. Mesures à faire sur Kaggle, dans l'ordre

0. **Essais CPU, hors quota GPU** (`enableGpu: false`, quelques minutes chacun ; relever le quota GPU avant et après pour confirmer qu'il ne bouge pas) : reprise (4.7, essais a et b : version montée par `kernelSources` après COMPLETE puis après ERROR, `ListKernelSessionOutput` d'une version en ERROR, relais HMAC) ; moyen d'obtenir `kernel_session_id` pour `CancelKernelSession` (réponses de `push` et du statut) ; `result.json` partiel lu par le Worker de test ; notebook CPU `extra` (5.8) sur un clip de démonstration ; sonde des paquets (`torchaudio`, `soxr`, `einops`, `fontTools`, version de libsndfile) et sonde ffmpeg (5.10) ; conversion d'un M4A et d'un WebM synthétiques en WAV.
1. **M3 (banc `video_bench`, en cours)** : s/it de chaque expert ; durées d'encodage et de décodage VAE ; premier chargement de chaque fichier (débit de `/kaggle/input`) ; délai de démarrage avec toutes les entrées ; plan A sur 4 plans (rythme, pics de RAM et de VRAM par GPU) ; équivalence plan A / graphe unique (PSNR) ; temps RIFE (barre tqdm « Frame interpolation » dans `comfy{gpu}.log`) et `SaveImage` ; variantes `--use-sage-attention` (chercher « Error running sage attention » dans le journal), 49 / 65 / 81 images, 640x368, `--disable-pinned-memory` ; `VAEDecodeTiled` (`temporal_size` 16) contre `VAEDecode` : VRAM réservée, temps, écart PSNR ; LoRA `Wan2.2-Distill-Loras` « 1022 » contre lightx2v v1 sur 4 plans ; image clé réduite en Lanczos contre réduction bilinéaire de `WanImageToVideo` ; nombre d'images de `encode_seq` (161). Environ 1 à 1,5 h de quota.
2. **Sonde ffmpeg** (5.10) et paquets, si l'essai 0 ne l'a pas déjà fait sur l'image GPU (l'image CPU peut différer [V]).
3. **Analyse audio** (`timeline.py` + `lyricsync`) sur 3 chansons générées (anniversaire, mariage, enfant), 1 en hébreu et 1 mélangée : |ACE − Whisper| sur les débuts de vers, couverture, décision karaoké, pic de VRAM de Whisper par mot, temps de beat_this sur GPU, tempo comparé au BPM d'ACE-Step. Environ 10 min de GPU. Produire une vidéo d'aperçu karaoké (image fixe + ASS + audio) pour Jonathan.
4. **Storyboard** (sans vidéo) : 3 demandes fictives × 2 formats × 2 styles ; JSON valides du premier coup, réparations, jetons/s, couverture de `must_show`.
5. **FLUX** : temps sans référence et avec 1, 2, 3 références à 1 et 0,5 Mpx ; planche de ressemblance.
6. **M4** : clip de 30 s de bout en bout, en deux phases (1.6) ; coût mesuré du second démarrage (file, installation, montage des entrées : si > 15 min, un seul notebook) ; planche lanczos + CAS par style ; contrôle SSIM de transformation sur les plans du banc ; envoi WhatsApp d'essai par Jonathan ; un import M4A de bout en bout.
7. **M5** : clip complet de 3 min ; recalage de la formule d'estimation et de `deadline_s` ; vrai arrêt provoqué avec `deadline_s` réduit, puis suite automatique ; « Réessayer » après une exception provoquée au plan 3 (reprise et non relance).
8. **Optionnel** : un push court avec l'accélérateur `NvidiaL4` (refus immédiat ou démarrage) pour savoir si le compte y a accès (6.5) ; quelques minutes de quota au plus.

Chaque exécution est journalisée dans `docs/RESULTS.md` (date, durée, GPU, but), chaque choix dans `docs/DECISIONS.md`.

## Annexe B. Points ouverts pour Jonathan

- Valider à l'œil : styles (planche par style, en particulier « pastel » : illustration ou photo aux tons pastel), karaoké (aperçu), répétitions des refrains, option « dessin animé » avec Real-ESRGAN.
- Dire si les sous-titres karaoké doivent être actifs par défaut pour une chanson générée (proposition : oui si l'alignement passe).
- Tester un envoi WhatsApp d'un clip à 32 i/s (aucun contrôle automatique possible).
- Valider la réserve de quota : un clip ne part que s'il reste au moins 2 h de quota après lui (1,25 × estimation), et une session de clip est plafonnée à 9 h (`deadline_s`), suite comprise au plus deux fois.
- Regarder sur un téléphone l'affiche et l'aperçu karaoké d'une chanson française contenant une phrase en hébreu (ordre des mots, 2.9) et dire si les bandes de 20 % des stories sont bien évitées en 9:16.
- Décider du comportement entre les deux phases : en v1, la phase 2 part seule et la mère voit les images clés pendant l'animation ; en v2, bouton « Refaire les images » avant le départ.
- Dire si « Extrait pour un statut » et « Version verticale » (notebook CPU, 5.8) valent l'ajout de deux boutons sur le site.
- Si l'essai 8 de l'Annexe A montre que le compte a accès au L4 (24 Go, bf16), une révision du plan s'imposera (moins de quantification, un seul GPU).
