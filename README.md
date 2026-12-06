# Vocalia

Site personnel et gratuit pour créer des chansons et des clips vidéo avec l'IA, à partir d'une simple description, pensé pour une utilisatrice non technicienne sur téléphone.

Adresse : https://jonathan8520.github.io/vocalia/ (à ajouter sur l'écran d'accueil du téléphone : Safari → Partager → « Sur l'écran d'accueil », ou Chrome → ⋮ → « Ajouter à l'écran d'accueil »).

Le cahier des charges est dans [CLAUDE.md](CLAUDE.md). Les mesures sont dans [docs/RESULTS.md](docs/RESULTS.md), les choix dans [docs/DECISIONS.md](docs/DECISIONS.md), les vérifications dans [docs/VERIFICATIONS.md](docs/VERIFICATIONS.md), et ce qui attend une action de ta part dans [docs/BLOCKERS.md](docs/BLOCKERS.md).

## Comment ça marche

```
Téléphone ──► Site statique (GitHub Pages, branche gh-pages = dossier site/)
                 │  HTTPS, jeton de session
                 ▼
             Cloudflare Pages « vocalia-api » (adresse publique neutre, relaie /api/*)
                 │  liaison de service
                 ▼
             Worker Cloudflare « vocalia » (dossier worker/, plan gratuit)
               · mot de passe haché, limitation des tentatives, jetons de session signés
               · Durable Object « Hub » : créations, file d'attente, estimations, quota
               · Durable Objects « Files » : les MP3 importés (un objet par fichier)
               · lance et suit les notebooks Kaggle (alarme chaque minute, cron toutes les 5 min)
               · relaie l'audio et la vidéo (le token Kaggle ne quitte jamais le Worker)
                 │  API Kaggle
                 ▼
             Notebooks Kaggle privés du compte de ta mère (dossier kaggle/, GPU T4 x2)
               · paroles (Ministral 3 8B ; Gemma 4 26B-A4B pour l'hébreu) et chanson (ACE-Step 1.5) sur CPU, contrôles (Whisper)
               · clip : images clés (FLUX.2 klein), animation (Wan 2.2 + LoRA 4 étapes), montage
```

**Coût total : zéro.** Aucun service utilisé ne demande de carte bancaire : GitHub Pages, Cloudflare Workers et Pages (plan gratuit), Kaggle (30 h de GPU par semaine), modèles ouverts sous licences MIT ou Apache 2.0.

**Confidentialité** : les descriptions, paroles, chansons et MP3 importés ne passent que par le Worker Cloudflare et le compte Kaggle de ta mère (notebooks privés). Aucune API tierce, aucun entraînement sur ses contenus. Le repo est public et ne contient rien de personnel.

## Ce que ta mère peut faire

1. Se connecter avec le mot de passe.
2. Créer une chanson : description libre (pour qui, quelle occasion, prénoms, souvenirs), style, voix, durée, langue (français par défaut, aussi l'hébreu, et « quelques mots d'une autre langue »), et éventuellement quelques phrases qu'elle veut entendre. Tout est facultatif.
3. Relire les paroles proposées, les modifier ou en demander d'autres, puis lancer la musique.
4. Écouter, télécharger, partager (WhatsApp).
5. Créer un clip à partir d'une chanson, ou de sa propre musique (MP3 importé), au format horizontal ou vertical.
6. Suivre ses créations, avec une estimation de temps honnête.

## Déploiement

Prérequis : Node.js 20+, Python 3, un compte Cloudflare (gratuit, sans carte) et le compte Kaggle de ta mère.

### Première installation

1. **Token Kaggle de ta mère** : sur kaggle.com, connectée à son compte → Settings → API → « Generate New Token » (format `KGAT_…`).
2. **Secrets du Worker** (une seule fois, depuis `worker/`, avec `CLOUDFLARE_API_TOKEN` et `CLOUDFLARE_ACCOUNT_ID` dans l'environnement) :
   ```bash
   cd worker && npm install
   npx wrangler secret put KAGGLE_API_TOKEN      # le token KGAT_ de ta mère
   npx wrangler secret put KAGGLE_USERNAME       # son nom d'utilisateur Kaggle
   openssl rand -base64 32 | npx wrangler secret put SESSION_SECRET
   printf '%s' 'le mot de passe' | node scripts/hash-password.mjs | npx wrangler secret put SITE_PASSWORD_HASH
   ```
3. **Notebooks de cache des poids** (une fois, sans GPU, quelques minutes chacun) : chaque notebook télécharge des groupes de poids de `kaggle/pipeline/cache.py` et vérifie leurs empreintes ; les notebooks suivants les lisent dans sa sortie au lieu de tout retélécharger. Les noms sont ceux des variables `WEIGHTS_*` de `worker/wrangler.toml` :

   | Notebook | Groupes | Pour |
   |---|---|---|
   | `vocalia-poids-chanson` | `acestep`, `whisper` | musique et contrôles |
   | `vocalia-poids-paroles` | `ministral` | paroles sur GPU, storyboard du clip |
   | `vocalia-poids-paroles-gguf` | `ministral_gguf` | paroles sur CPU |
   | `vocalia-poids-paroles-gemma4` | `gemma4_gguf` | paroles entièrement en hébreu |
   | `vocalia-poids-images` | `images` | images clés du clip |
   | `vocalia-poids-video-haut`, `vocalia-poids-video-bas` | `video_high`, `video_low` | animation |
   | `vocalia-poids-clip-outils` | `clip_outils` | Whisper, rythme, fluidité du clip |
   | `vocalia-poids-chanson-lm06` (facultatif) | `acestep_lm06` | réglage `SONG_CPU_LM` |

   Par exemple :
   ```bash
   echo '{"type":"warmup","id":"cache-chanson","groups":["acestep","whisper"]}' > cache.json
   python3 tools/make_job.py cache.json job-cache/
   VOCALIA_KAGGLE_TOKEN=… python3 tools/kaggle_job.py run job-cache --slug vocalia-poids-chanson --internet
   ```
4. **Déploiement** : `bash scripts/deploy.sh` (tests, Worker, proxy Pages, site). Le Worker indique au notebook Kaggle de télécharger le code du pipeline au commit déployé : pousse tes commits avant de déployer.
5. **GitHub Pages** : Settings → Pages → Source = branche `gh-pages`, dossier `/`.

### Mises à jour

- Tout : `bash scripts/deploy.sh` ; seulement le site : `bash scripts/deploy.sh site` ; seulement le Worker : `bash scripts/deploy.sh worker`.
- Ouvrir la fabrication des clips une fois le pipeline vidéo validé : `CLIPS_READY = "1"` dans `worker/wrangler.toml`, puis redéployer le Worker. Les demandes gardées en file partent alors toutes seules.

### Changer le mot de passe

```bash
cd worker
printf '%s' 'nouveau mot de passe' | node scripts/hash-password.mjs | npx wrangler secret put SITE_PASSWORD_HASH
```

Pour déconnecter tous les appareils déjà connectés, augmente aussi `SESSION_VERSION` dans `worker/wrangler.toml` et redéploie le Worker. Le mot de passe est comparé sans tenir compte des majuscules ni des espaces autour (claviers de téléphone).

## Limites

- **Paroles et chansons sans GPU** (sessions Kaggle CPU, qui démarrent tout de suite et ne comptent pas dans le quota) : paroles en ~8 min du clic (12 min pour une chanson entièrement en hébreu, D22), chanson courte en ~30 min, chanson standard en ~65 min (61 min de calcul mesurées), un peu plus quand la première musique ne passe pas les contrôles et qu'il faut la refaire (D20, D21 ; réglage `SONG_CPU` dans `worker/wrangler.toml`).
- **GPU** : 30 h par semaine sur Kaggle, remises à zéro le samedi à 00:00 UTC, pour les clips : un clip de 3 min est estimé à ~3 h 15 de GPU (voir docs/RESULTS.md). Le site affiche ce qui reste du quota.
- **Deux générations sur GPU à la fois au plus** (limite de Kaggle), et à côté deux chansons et des paroles sur CPU (`MAX_RUNNING_CPU`). Les suivantes attendent leur tour, automatiquement.
- **File d'attente de Kaggle** (GPU seulement, donc les clips) : les machines gratuites sont partagées ; aux heures chargées (surtout le samedi, quand les quotas de tout le monde repartent à zéro), une génération peut attendre plusieurs heures avant de démarrer (3 h à plus de 7 h mesurées ce week-end, voir docs/BLOCKERS.md, B5). Le site l'affiche (« En attente d'une machine ») et la demande part toute seule dès qu'une machine se libère ; inutile de garder la page ouverte.
- **Imports** : MP3, M4A, WAV, OGG… jusqu'à 30 Mo et 8 minutes par fichier, 3 Go au total.
- **Cloudflare gratuit** : 100 000 requêtes par jour, largement assez pour une personne.

## Organisation du repo

| Dossier | Contenu |
|---|---|
| `site/` | Le site (HTML, CSS, JS sans framework), icônes, polices libres, manifest PWA |
| `worker/` | Le Worker Cloudflare (authentification, file de jobs, API Kaggle, fichiers importés, relais), le proxy Pages (`worker/pages/`), les tests et un serveur de prévisualisation |
| `kaggle/` | Le code Python exécuté dans les notebooks Kaggle (paroles, chanson, clip, contrôles automatiques) |
| `brand/` | Sources du logo et script de génération des icônes |
| `tools/` | Outils de développement (lancer un notebook Kaggle à la main) |
| `scripts/` | Réglage git, détection de secrets, déploiement |
| `docs/` | Vérifications, décisions, résultats mesurés, blocages |

## Secrets

Les secrets ne sont jamais dans le repo. Ils vivent uniquement :

- dans les secrets du Worker Cloudflare : `KAGGLE_API_TOKEN`, `KAGGLE_USERNAME` (compte Kaggle de ta mère), `SITE_PASSWORD_HASH`, `SESSION_SECRET` ;
- dans les variables de l'environnement de développement : `VOCALIA_KAGGLE_TOKEN`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`.

Avant chaque commit : `bash scripts/check-secrets.sh` (avec les secrets dans l'environnement, il vérifie qu'aucun n'apparaît dans les fichiers suivis).

## Développement

- Identité git et garde-fous : `bash scripts/setup-git.sh` (lancé automatiquement au début de chaque session Claude Code).
- Tests du Worker : `cd worker && npm test`. Tests du pipeline sans GPU : `cd kaggle && python3 -m unittest discover -s tests`.
- Prévisualisation complète du site avec un faux Kaggle : `cd worker && npm run dev`, puis http://localhost:8080 (mot de passe `vocalia`).
- Lancer un notebook Kaggle à la main : `python3 tools/make_job.py params.json dossier/` puis `VOCALIA_KAGGLE_TOKEN=… python3 tools/kaggle_job.py run dossier --slug <nom> --gpu --internet`. L'outil refuse le compte Kaggle de Jonathan.
- Régénérer les icônes : `python3 brand/build_icons.py`.
