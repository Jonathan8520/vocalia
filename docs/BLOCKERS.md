# Blocages et actions attendues de Jonathan

Chaque entrée : ce qui bloque, ce qui a été tenté, ce dont Jonathan a besoin. Les entrées résolues sont barrées ou déplacées en bas.

## Ouverts

### B1. Variable `KAGGLE_API_TOKEN` de l'environnement = compte de Jonathan (2026-12-05)

- **Constat** : dans l'environnement Claude Code, `KAGGLE_API_TOKEN` authentifie le compte Kaggle de Jonathan, pas celui de sa mère. Je ne l'utilise pas.
- **Contournement en place** : le token donné dans le message de lancement (compte vide, 30 h de GPU par semaine) est traité comme celui de la mère, passé par `VOCALIA_KAGGLE_TOKEN`.
- **Action de Jonathan** : confirmer que ce second compte est bien celui de sa mère, puis dans les réglages de l'environnement Claude Code, remplacer `KAGGLE_API_TOKEN` par le token de la mère (ou ajouter `VOCALIA_KAGGLE_TOKEN`), pour les prochaines sessions.
