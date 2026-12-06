# Lancer Claude Code sur Vocalia

## A. Avant la première session (une seule fois)

1. **Environnement Claude Code** : crée un environnement réservé à ce projet.
   - Accès réseau : **Full**. Le niveau Limited par défaut ne laisse pas passer Kaggle, Hugging Face ni Cloudflare.
   - Variables d'environnement :
     - `VOCALIA_KAGGLE_TOKEN` : le token du compte Kaggle de maman (pas `KAGGLE_API_TOKEN`, qui dans l'environnement actuel est celui de ton propre compte, voir docs/BLOCKERS.md, B1)
     - `SITE_PASSWORD` : le mot de passe que maman utilisera sur le site
     - `CLOUDFLARE_API_TOKEN` et `CLOUDFLARE_ACCOUNT_ID` : si le compte Cloudflare est prêt (sinon Claude Code documentera le déploiement pour plus tard)
   - Ces variables sont lisibles par quiconque utilise l'environnement : ne le partage avec personne.
2. **Session** : lance une session sur le repo `vocalia` seul, en dehors d'un projet Claude, sinon les réglages et les hooks du repo ne s'appliquent pas.
3. **Réglages** : mode auto, effort high.

## B. Prompt de la première session

```
Lis CLAUDE.md en entier avant toute action et respecte-le strictement pendant toute la session, en particulier les sections 2 (contraintes) et 8 (commits).

Ta mission : construire le projet décrit dans CLAUDE.md, jalon par jalon (M0 à M8), en autonomie complète. Je ne serai pas disponible pour répondre.

Règles de travail :
- Commence par le jalon M0. Ne passe au jalon suivant que quand les critères de réussite du jalon en cours sont remplis, ou quand il est bloqué et documenté dans docs/BLOCKERS.md.
- Ne considère aucune information de CLAUDE.md comme acquise : vérifie chaque point marqué « À VÉRIFIER » dans sa source officielle avant de t'en servir, et consigne le résultat dans docs/VERIFICATIONS.md. Si une information s'avère fausse, corrige ton plan, note la décision dans docs/DECISIONS.md et mets à jour CLAUDE.md.
- Mesure tout sur Kaggle (temps, VRAM, qualité) et consigne-le dans docs/RESULTS.md, avec chaque exécution GPU journalisée. Utilise le quota GPU de la semaine sans le gaspiller (CLAUDE.md, section 3).
- Commite après chaque étape logique et pousse régulièrement sur main. Avant le premier commit, vérifie que la section 8 est active, puis contrôle l'auteur et le message de chaque commit.
- Ne contourne jamais une contrainte de la section 2. En cas de doute entre deux options, choisis celle qui respecte le mieux la gratuité totale, la confidentialité de ma mère et les licences.

À la fin de la session, mets à jour docs/RESULTS.md avec un résumé : jalons terminés, mesures clés, problèmes ouverts et prochaine étape.
```

## C. Prompt des sessions suivantes (chaque soir)

```
Reprends le projet. Lis CLAUDE.md en entier, puis docs/RESULTS.md, docs/BLOCKERS.md, docs/DECISIONS.md et git log --oneline -20. Continue au premier jalon non terminé, avec les mêmes règles que lors de la première session : tout vérifier, tout mesurer, respecter strictement les sections 2 et 8 de CLAUDE.md, commiter et pousser sur main après chaque étape, et terminer la session par un résumé dans docs/RESULTS.md.
```

## D. À vérifier le matin

- `docs/RESULTS.md` : ce qui a été fait, les temps mesurés, le GPU consommé.
- `docs/BLOCKERS.md` : ce qui attend une action de ta part.
- L'historique des commits sur GitHub : tous à ton nom, sans ligne Co-Authored-By ni Claude-Session.
- Le quota GPU restant dans les réglages du compte Kaggle de maman.
