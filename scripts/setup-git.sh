#!/bin/bash
# Lancé à chaque début de session Claude Code (hook SessionStart de .claude/settings.json).
# Règle l'identité git du repo sur Jonathan et active les hooks de .githooks.

cd "${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null)}" || exit 0
git rev-parse --git-dir >/dev/null 2>&1 || exit 0

git config user.name "Jonathan8520"
git config user.email "103694268+Jonathan8520@users.noreply.github.com"
git config core.hooksPath .githooks
chmod +x .githooks/* 2>/dev/null

echo "Git : identité Jonathan8520 et hooks .githooks activés pour ce repo."
