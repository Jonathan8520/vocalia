# Polices du montage (karaoké et affiche)

Polices statiques lues par libass (filtre `ass` de ffmpeg, option `fontsdir`) dans `kaggle/pipeline/montage.py`.
Toutes sont sous SIL Open Font License 1.1 ; aucune licence ne déclare de nom réservé, l'instanciation et le
renommage sont donc permis (versions modifiées, toujours sous OFL 1.1, notices de copyright gardées dans la police).

| Fichier | Famille | Source | Instance | Licence |
|---|---|---|---|---|
| `VocaliaTexte.ttf` | Vocalia Texte | Atkinson Hyperlegible Next (`site/fonts/atkinson-next-var.woff2`, sous-ensemble du site : latin, latin-1, Œ œ, ponctuation) | wght 700 | `OFL-AtkinsonHyperlegibleNext.txt` |
| `VocaliaTitre.ttf` | Vocalia Titre | Fraunces (`site/fonts/fraunces-var.woff2`, même sous-ensemble) | wght 700, opsz 72 | `OFL-Fraunces.txt` |
| `VocaliaHebreu.ttf` | Vocalia Hebreu | Noto Sans Hebrew 3.001, `https://raw.githubusercontent.com/google/fonts/main/ofl/notosanshebrew/NotoSansHebrew[wdth,wght].ttf` (112 640 o, SHA-256 `7ef36a2c3593758cdb622e1bdef4f84523e92fbc3ccc667438dd80ff54c2de88`, téléchargée le 2026-12-06) | wght 700, wdth 100 | `OFL-NotoSansHebrew.txt` |

`VocaliaHebreu.ttf` contient aussi le latin étendu et les marques de direction U+200E et U+200F ; les deux autres
n'ont ni l'hébreu ni ces marques (le montage ne les met que dans les lignes du style `Hebreu`).

Refaire les fichiers (sortie identique octet pour octet avec fontTools 4.69.1, vérifié le 2026-12-06) :

```bash
pip install fonttools==4.69.1 brotli   # brotli : lecture des woff2 du site
python3 kaggle/fonts/prep_fonts.py . "NotoSansHebrew[wdth,wght].ttf" kaggle/fonts
sha256sum kaggle/fonts/Vocalia*.ttf
```

Empreintes attendues (SHA-256) :

| Fichier | Taille | SHA-256 |
|---|---|---|
| `VocaliaTexte.ttf` | 31 328 o | `85559d25dbcfc86bba2f0914f1acbf04b1286f012abcd7801fb347f38e196e9e` |
| `VocaliaTitre.ttf` | 36 824 o | `55d2abaefc2b33a3b878f2a5543be9a48b6c20781d7559af61dfd2c491145a22` |
| `VocaliaHebreu.ttf` | 47 732 o | `ba316c7337abb4005e206a0807cdca6336bb6fa855f505633b1daf3d15706493` |

Une autre version de fontTools peut donner des fichiers différents (ordre des tables, sous-ensemble) : refaire alors
les essais de `kaggle/tests/test_clip_montage.py` (glyphes, largeur mesurée sur un rendu libass).
