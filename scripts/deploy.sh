#!/usr/bin/env bash
# Déploiement complet de Vocalia (gratuit) :
#   1. tests du Worker ;
#   2. Worker Cloudflare « vocalia » (le pipeline Kaggle utilise le commit poussé courant) ;
#   3. proxy Cloudflare Pages « vocalia-api » (adresse publique de l'API) ;
#   4. site statique sur la branche gh-pages (GitHub Pages).
# Prérequis : CLOUDFLARE_API_TOKEN et CLOUDFLARE_ACCOUNT_ID dans l'environnement ; commits déjà poussés.
# Usage : bash scripts/deploy.sh [worker|pages|site|all]   (all par défaut)
set -euo pipefail
cd "$(dirname "$0")/.."
what="${1:-all}"

need() { [ -n "${!1:-}" ] || { echo "Variable $1 manquante" >&2; exit 1; }; }

if [[ "$what" == all || "$what" == worker ]]; then
  need CLOUDFLARE_API_TOKEN; need CLOUDFLARE_ACCOUNT_ID
  git fetch -q origin main
  ref="$(git rev-parse HEAD)"
  if ! git merge-base --is-ancestor "$ref" origin/main; then
    echo "Le commit $ref n'est pas sur origin/main : pousse d'abord (Kaggle télécharge le pipeline depuis GitHub)." >&2
    exit 1
  fi
  (cd worker && npm test --silent && npx wrangler deploy --var "PIPELINE_REF:$ref")
fi

if [[ "$what" == all || "$what" == pages ]]; then
  need CLOUDFLARE_API_TOKEN; need CLOUDFLARE_ACCOUNT_ID
  (cd worker/pages && npx --prefix .. wrangler pages deploy dist --project-name vocalia-api --branch main --commit-dirty=true)
fi

if [[ "$what" == all || "$what" == site ]]; then
  git subtree split --prefix site -b gh-pages >/dev/null
  git push origin gh-pages
fi
echo "Déploiement terminé."
