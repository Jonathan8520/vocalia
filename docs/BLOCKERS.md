# Blocages et actions attendues de Jonathan

Chaque entrée : ce qui bloque, ce qui a été tenté, ce dont Jonathan a besoin. Les entrées résolues sont barrées ou déplacées en bas.

## Ouverts

### B1. Variable `KAGGLE_API_TOKEN` de l'environnement = compte de Jonathan (2026-12-05)

- **Constat** : dans l'environnement Claude Code, `KAGGLE_API_TOKEN` authentifie le compte Kaggle de Jonathan, pas celui de sa mère. Je ne l'utilise pas.
- **Contournement en place** : le token donné dans le message de lancement (compte vide, 30 h de GPU par semaine) est traité comme celui de la mère, passé par `VOCALIA_KAGGLE_TOKEN`.
- **Action de Jonathan** : confirmer que ce second compte est bien celui de sa mère, puis dans les réglages de l'environnement Claude Code, remplacer `KAGGLE_API_TOKEN` par le token de la mère (ou ajouter `VOCALIA_KAGGLE_TOKEN`), pour les prochaines sessions.

### B2. Conditions d'utilisation de Kaggle à relire (2026-12-05)

- **Constat** : les conditions de Kaggle visent un usage personnel du titulaire du compte, et l'AUP interdit de laisser quelqu'un d'autre se connecter à sa place. Le développement passe par le token de la mère, utilisé par Jonathan (via Claude Code) pour elle.
- **Fait** : précautions décrites dans D5.
- **Action de Jonathan** : relire https://www.kaggle.com/terms et https://www.kaggle.com/aup et confirmer que l'usage lui convient ; idéalement que sa mère génère elle-même le token depuis son compte (c'est déjà le cas si c'est elle qui l'a créé).

### B3. Réglages GitHub inaccessibles depuis cet environnement (2026-12-05)

- **Constat** : le proxy de l'environnement refuse les API GitHub de Pages, d'Actions (variables, secrets) et des réglages de sécurité.
- **Contournement** : le site est publié en poussant la branche `gh-pages` (voir README).
- **Mise à jour du 2026-12-06** : la lecture du repo par l'API montre `secret_scanning` et `secret_scanning_push_protection` à `enabled`. La protection contre le push de secrets est donc active ; plus rien à faire de ce côté.
- **Action de Jonathan** (seulement en cas de problème) : si le site n'apparaît pas sur https://jonathan8520.github.io/vocalia/, vérifier Settings → Pages → Source = branche `gh-pages`, dossier `/`.

### B4. Session GPU « fantôme » comptée par Kaggle (2026-12-06)

- **Constat** : à plusieurs reprises (vers 01:27, 01:34 et depuis ~02:10 UTC), Kaggle refuse une nouvelle version avec « Maximum batch GPU session count of 2 reached » alors qu'un seul notebook visible tourne. La liste des notebooks du compte contient deux entrées masquées « [Private Notebook] » (sans nom, date affichée 2010-04-01), dont une passée en tête du tri par date d'exécution après 02:08 : une session qu'on ne peut ni identifier ni annuler par l'API (`CancelKernelSession` demande un identifiant de session que l'API publique ne donne pas). Aucun des agents de développement n'a poussé de notebook à ce moment (vérifié dans leurs journaux) ; le Worker n'avait aucun job.
- **Effet** : une seule T4 utilisable pendant ces périodes. Pour la mère : sa demande attend « En attente d'une machine », sans échec, et part dès qu'une place se libère (comportement du Worker vérifié).
- **Hypothèse** : notebook supprimé (corbeille du Worker ou essai d'hier) dont la session reste comptée jusqu'à sa fin ; ou une ancienne version remplacée encore en file.
- **Action de Jonathan** (facultative) : en se connectant au compte de sa mère sur kaggle.com, regarder « Your Work → Notebooks → Active / Sessions » et arrêter une session qui n'a rien à faire là. Le Worker ne supprime plus de notebook encore en cours (voir le chantier Worker du clip).
