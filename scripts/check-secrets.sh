#!/bin/bash
# Cherche dans les fichiers suivis (ou indexés) des motifs de secrets ou d'informations personnelles.
# Les motifs sensibles exacts ne sont pas écrits ici : on cherche des formes génériques.
cd "$(git rev-parse --show-toplevel)" || exit 1
pat='KGAT_[A-Za-z0-9]{8,}|cfut_[A-Za-z0-9]{8,}|cfat_[A-Za-z0-9]{8,}|"key" *: *"[0-9a-f]{32}"|ghp_[A-Za-z0-9]{20,}|github_pat_|-----BEGIN [A-Z ]*PRIVATE KEY|@laposte\.net|@gmail\.com|[a-z0-9-]+\.[a-z0-9-]+\.workers\.dev'
if git grep -n -I -E "$pat" -- . ':!scripts/check-secrets.sh' ':!CLAUDE.md'; then
  echo "check-secrets : motif sensible trouvé, vérifie avant de commiter." >&2
  exit 1
fi
# Valeurs passées en variables d'environnement (jamais écrites dans le repo)
for v in VOCALIA_KAGGLE_TOKEN CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID SITE_PASSWORD KAGGLE_USERNAME_PRIVATE; do
  val="${!v}"
  if [ -n "$val" ] && git grep -n -I -F -- "$val" -- . >/dev/null; then
    echo "check-secrets : la valeur de $v apparaît dans le repo !" >&2
    exit 1
  fi
done
echo "check-secrets : rien trouvé."
