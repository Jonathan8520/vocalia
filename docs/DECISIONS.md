# Décisions

Chaque choix important : option retenue, alternatives, raison. Le plus récent en bas.

## D1. Compte Kaggle utilisé (2026-12-05)

- **Constat** : la variable `KAGGLE_API_TOKEN` de l'environnement Claude Code authentifie le compte **de Jonathan** (ses notebooks personnels apparaissent dans `kaggle kernels list --mine`). Le token fourni par Jonathan dans le message de lancement authentifie un autre compte, vide, avec 30 h de GPU par semaine : c'est celui de la mère.
- **Retenu** : le token de la mère est passé à l'outil local par `VOCALIA_KAGGLE_TOKEN` et deviendra le secret `KAGGLE_API_TOKEN` du Worker. `tools/kaggle_job.py` refuse de tourner sans `VOCALIA_KAGGLE_TOKEN` et refuse le compte de Jonathan.
- **Alternative écartée** : utiliser la variable d'environnement telle quelle (contraire à la section 2, point 2).
- Le nom d'utilisateur Kaggle de la mère n'est écrit nulle part dans le repo : il est lu via l'API.

## D2. Pas de plafond de 12 h de GPU (2026-12-05)

- Jonathan a précisé en cours de session que le compte Kaggle de la mère ne sert qu'à Vocalia : le développement peut utiliser tout le quota hebdomadaire (30 h, remis à zéro le samedi 00:00 UTC). On reste économe : runs en mode batch, journalisés dans `docs/RESULTS.md`. CLAUDE.md mis à jour.

## D3. Accélérateur Kaggle (2026-12-05)

- **Retenu** : `machine_shape = "NvidiaTeslaT4"` dans les métadonnées du notebook. Mesuré : la session reçoit 2 × Tesla T4 (15 Go chacune), c'est le « GPU T4 x2 » de l'interface.
- Le P100 est retiré par Kaggle (le CLI 2.2.5 l'indique : les sessions P100 tombent sur T4). La question « P100 trop ancien pour ACE-Step » est donc sans objet. (D'ailleurs ACE-Step ne l'exclut pas : il bascule seulement son LM sur le backend PyTorch sous la capacité 7.0.)

## D4. Identité visuelle (2026-12-05)

- **Logo** : un « V » dont la branche droite devient la hampe d'une croche, la tête de note au creux du V. Prune `#2B1838` sur dégradé abricot `#FFB547` → corail `#FF6A55`. Lisible à 16 px (vérifié sur rendu PNG). Écartés : micro (trop générique), V + bouton lecture (banal), V en barres d'égaliseur (illisible en petit), bouche qui chante (ambigu).
- **Polices** (SIL OFL, hébergées dans `site/fonts/`, sous-ensemble latin en woff2) : Fraunces (titres, axe SOFT à 100 pour un dessin plus rond et chaleureux) et Atkinson Hyperlegible Next (texte courant, conçue pour la lisibilité, utile pour une utilisatrice non technicienne sur téléphone). Pas de Google Fonts au chargement.
- Les fichiers source sont dans `brand/` ; `python3 brand/build_icons.py` régénère favicon, icônes 192/512, maskable et apple-touch-icon.
