# Vérifications

Chaque affirmation « À VÉRIFIER » de CLAUDE.md, vérifiée dans sa source officielle. Résultat : confirmé, infirmé ou corrigé.

## Section 2 et section 4 (infrastructure)

| Affirmation | Source | Date | Résultat |
|---|---|---|---|
| Quota GPU Kaggle d'environ 30 h par semaine | API Kaggle `GetAcceleratorQuotaStatistics` (compte de la mère) | 2026-12-05 | **Confirmé** : 108 000 s = 30 h de GPU, 20 h de TPU, remise à zéro le samedi 00:00 UTC (`quotaRefreshTime` 2026-12-12T00:00:00Z). |
| CLI Kaggle 1.8.0 ou plus récente, token au nouveau format | CLI installé (`kaggle --version`), code de `kagglesdk` | 2026-12-05 | **Confirmé** : CLI 2.2.5. Le token `KGAT_…` est envoyé en `Authorization: Bearer` à `https://api.kaggle.com/v1/<service>/<méthode>` (POST JSON, champs en camelCase). Testé en `curl` : HTTP 200 (un en-tête `User-Agent` est nécessaire). |
| Accélérateur « GPU T4 x2 » | Métadonnée `machine_shape` dans `kagglesdk` ; sonde | 2026-12-05 | **Confirmé** : `machine_shape = "NvidiaTeslaT4"` donne 2 × T4. Le P100 est retiré (le CLI 2.2.5 le signale et le remplace par T4). |
| ACE-Step classe le P100 comme trop ancien | `docs/en/GPU_COMPATIBILITY.md` d'ACE-Step 1.5 | 2026-12-05 | **Corrigé** : sous la capacité 7.0 (P100), ACE-Step passe seulement son LM sur le backend PyTorch au lieu de vLLM. Sans objet : le P100 n'est plus proposé par Kaggle. |
| Les anciennes versions d'un notebook gardent leurs sorties | `kagglesdk` : `ListKernelSessionOutput` accepte `version_label`, `DownloadKernelOutput` accepte `version_number` | 2026-12-05 | **Plausible, à mesurer** : l'API permet de demander les sorties d'une version précise. Test réel prévu pendant M1. |
| Token Cloudflare et compte prêts | API Cloudflare `user/tokens/verify`, `workers/scripts`, `storage/kv/namespaces` | 2026-12-05 | **Confirmé** : token actif, droits Workers et KV ; sous-domaine workers.dev déjà défini ; aucune Cron Trigger utilisée sur le compte (les 5 sont libres). |

Les limites Cloudflare, Kaggle (sessions, sorties, stockage), GitHub et les conditions d'utilisation sont en cours de vérification (voir plus bas, ajout dès réception des sources).
