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
- **Indice (relu le 2026-12-06)** : la v1 de `vocalia-dev-video`, encore en file, a été remplacée par la v2 à 01:26 UTC. Le premier refus « fantôme » date de 01:27. Une version remplacée alors qu'elle attend une machine semble donc rester comptée, et peut-être partir plus tard. Règle retenue : ne jamais pousser une nouvelle version sur un notebook dont une version est en file (le Worker ne relance un notebook qu'après la fin de sa session ; seule exception : une demande abandonnée après 12 h d'attente sans démarrage (D17), que la mère relancerait avec « Réessayer », cas rare). Un repli automatique « GPU trop long, alors CPU » par remplacement est donc écarté (D21).
- **Action de Jonathan** (facultative) : en se connectant au compte de sa mère sur kaggle.com, regarder « Your Work → Notebooks → Active / Sessions » et arrêter une session qui n'a rien à faire là. Le Worker ne supprime plus de notebook encore en cours (voir le chantier Worker du clip).

### B5. Longues files d'attente des GPU Kaggle (2026-12-06)

- **Constat (mesuré)** : un notebook GPU attend souvent plusieurs heures avant de démarrer. Samedi 5 au soir, deux notebooks ont attendu 3 h 43 et ~4 h. Dimanche 6 : le banc de prononciation a attendu 3 h 05 (02:43 → 05:48 UTC). Les paroles de la chanson de test de 3 min, demandées par le site, ont attendu 4 h 55 (03:23 → ~08:18 UTC). Le premier clip de 30 s (`vocalia-dev-clip`), lancé à 06:04 UTC, attendait encore une T4 à 12:40 UTC (plus de 6 h 30). Un notebook sans GPU démarre, lui, en quelques secondes (mesuré : 8 s, même quand les deux places GPU sont prises). La file dépend de la demande de tous les utilisateurs de Kaggle, pas de notre quota.
- **Effet** : l'objectif « chanson en moins de 15 minutes, démarrage compris » (CLAUDE.md, section 5) ne peut pas être garanti. Une fois la machine obtenue, une chanson standard prend environ 14 min.
- **Fait** : le Worker ne fait plus échouer une demande qui attend une machine ; il patiente jusqu'à 12 h (D17). Après 3 min d'attente côté Kaggle, le site affiche « En attente d'une machine · Bientôt » au lieu d'un compte à rebours mensonger. L'estimation apprise ne compte que le temps de calcul réel, pas l'attente.
- **Atténué (D20, D21)** : les paroles puis toutes les chansons (courtes, puis standard depuis le 2026-12-06 à 13:30 UTC) sont faites sur CPU, sans attendre de T4 : ~8 min du clic aux paroles, ~30 min (courte) ou ~65 min (standard) pour la musique. Seuls les clips attendent encore une T4.
- **Pistes non retenues** : payer un accès prioritaire (exclu, section 2) ; un autre fournisseur de GPU (la section 2 réserve le calcul au compte Kaggle de la mère) ; garder une session ouverte en permanence (interdit par la méthode de travail et gaspille le quota).
- **Action de Jonathan** : rien d'obligatoire. Prévenir sa mère qu'une chanson peut arriver en quelques minutes comme en quelques heures selon l'affluence sur Kaggle, et qu'elle n'a pas besoin de garder la page ouverte.
