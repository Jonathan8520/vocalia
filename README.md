# Vocalia

Site personnel et gratuit pour créer des chansons et des clips vidéo avec l'IA, à partir d'une simple description, pensé pour une utilisatrice non technicienne sur téléphone.

Adresse : https://jonathan8520.github.io/vocalia/

Le cahier des charges complet est dans [CLAUDE.md](CLAUDE.md). L'avancement est dans [docs/RESULTS.md](docs/RESULTS.md).

## Comment ça marche

```
Téléphone ──► Site statique (GitHub Pages, dossier site/)
                 │  HTTPS, jeton de session
                 ▼
             Worker Cloudflare (dossier worker/, plan gratuit)
               · mot de passe, file d'attente, index des créations (Workers KV)
               · lance et suit les notebooks Kaggle (Cron Trigger)
               · relaie les fichiers audio et vidéo (le token Kaggle reste secret)
                 │  API Kaggle
                 ▼
             Notebooks Kaggle privés (dossier kaggle/, GPU T4 x2)
               · paroles (LLM), chanson (ACE-Step 1.5), clip (images + Wan 2.2)
```

Coût total : zéro. Aucun service utilisé ne demande de carte bancaire.

## Organisation du repo

| Dossier | Contenu |
|---|---|
| `site/` | Le site (HTML, CSS, JS sans framework), icônes, polices libres, manifest PWA |
| `worker/` | Le Worker Cloudflare (authentification, file de jobs, API Kaggle, relais) et ses tests |
| `kaggle/` | Le code Python exécuté dans les notebooks Kaggle (paroles, chanson, clip, contrôles automatiques) |
| `brand/` | Sources du logo et script de génération des icônes |
| `tools/` | Outils de développement (lancer un notebook Kaggle à la main) |
| `scripts/` | Réglage git, détection de secrets, déploiement |
| `docs/` | Vérifications, décisions, résultats mesurés, blocages |

## Secrets

Les secrets ne sont jamais dans le repo. Ils vivent uniquement :

- dans les secrets du Worker Cloudflare : `KAGGLE_API_TOKEN` (compte Kaggle de la mère), `SITE_PASSWORD_HASH`, `SESSION_SECRET` ;
- dans les variables de l'environnement de développement : `VOCALIA_KAGGLE_TOKEN`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`.

Avant chaque commit : `bash scripts/check-secrets.sh`.

## Développement

- Identité git et garde-fous : `bash scripts/setup-git.sh` (lancé automatiquement au début de chaque session Claude Code).
- Lancer un notebook Kaggle à la main : `VOCALIA_KAGGLE_TOKEN=… python3 tools/kaggle_job.py run <dossier> --slug <nom> --gpu --internet -o out/`. L'outil refuse le compte Kaggle de Jonathan.
- Régénérer les icônes : `python3 brand/build_icons.py`.

Le déploiement, le changement de mot de passe et les limites seront détaillés ici à la fin du projet (jalon M8).
