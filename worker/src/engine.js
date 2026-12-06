// Logique métier : créations (chansons, clips), file des jobs GPU, suivi Kaggle.
// Indépendante de Cloudflare pour être testée avec un stockage en mémoire (voir test/).
import { signMedia, signPart } from './auth.js';
import { BOOTSTRAP_TEMPLATE } from './bootstrap_tpl.js';
import { b64encodeUtf8, clampText, clampTextWhole, newId, oneOf } from './util.js';

export const STYLES = ['variete', 'pop', 'ballade', 'rock', 'rap', 'electro', 'jazz', 'gospel', 'enfant', 'folk', 'disco', 'reggae', 'bossa', 'orchestral'];
export const VOICES = ['femme', 'homme', 'duo'];
export const DURATIONS = ['courte', 'standard'];
export const LANGUAGES = ['fr', 'en', 'es', 'it', 'de', 'pt', 'he'];
// Langue dont on glisse quelques mots dans la chanson (1 à 3 expressions courtes choisies selon le thème, par
// exemple « 'Hag 'Hanouka saméa'h » dans une chanson française sur Hanouka). '' : aucun mélange. Toujours
// différente de la langue principale. Choisie sur le site, ou déduite de la description (inferMix).
export const MIX_LANGUAGES = ['he', 'en', 'es', 'it', 'ar', 'yi'];
export const VISUALS = ['realiste', 'dessin-anime', 'aquarelle', '3d', 'retro', 'conte', 'pastel', 'cinema'];
export const FORMATS = ['16:9', '9:16'];

// Estimations initiales (secondes), remplacées par les durées mesurées au fil des créations.
export const DEFAULT_ESTIMATES = {
  lyrics: 300,
  // Paroles sur CPU (LYRICS_CPU, D20) : démarrage immédiat, ~80 s de chargement, 1 à 4 min par proposition (banc
  // vocalia-dev-paroles-cpu : 3,4 jetons/s), une réécriture de temps en temps.
  'lyrics:cpu': 420,
  // Paroles entièrement en hébreu, écrites par Gemma 4 26B-A4B sur CPU (D22) : 14,4 Go de poids à lire (~100 s de
  // chargement), 170 à 235 s d'écriture pour une chanson de 3 min (banc vocalia-dev-paroles-he-gemma4-cpu, 4,7 jetons/s),
  // puis 26 à 95 s de traduction littérale (banc vocalia-dev-trad-gemma4-cpu, 8,3 jetons/s).
  'lyrics:cpu:he': 690,
  'song:courte': 480,
  'song:standard': 840, // 3 min, 2 candidates en lots successifs sur T4 (11 à 13 min attendues, à affiner par la mesure)
  // Chansons sur CPU (SONG_CPU, D21) : session Kaggle sans GPU, démarrage immédiat, une candidate à la fois (la
  // seconde seulement si besoin). Courte : 28 min 47 s du clic à la chanson (1 770 s appris). Standard : 3 657 s de
  // session (banc vocalia-dev-chanson-cpu v4, une candidate), plus le démarrage et la récupération.
  'song:courte:cpu': 1800,
  'song:standard:cpu': 3800,
  // Clip, formule de départ (gardée jusqu'à deux clips mesurés) : temps fixe + temps par minute de chanson
  // (3 min -> 4 h). clip:base sert aussi de temps fixe au modèle mesuré (meta.timings_model.fixe_s).
  'clip:base': 1200,
  'clip:minute': 4400,
  // Modèle mesuré : clip:base + plans uniques × clip:par_plan + clip:post × minutes de chanson.
  // clip:par_plan : rythme d'animation (secondes par plan unique, débit du pipeline sur T4 x2) de l'ordonnancement
  // choisi, donné par estimates() : appris pour cet ordonnancement (meta.timings_model.par_plan_s, rangé sous
  // 'clip:par_plan:<ordonnancement>', voir learnClip), sinon son défaut (SHOT_RATE_DEFAULTS).
  'clip:par_plan': 425,
  'clip:post': 190, // secondes par minute de chanson (montage, contrôles finaux)
  // Phase 1 « images » (analyse, storyboard, images clés, démarrage compris) d'une chanson de 3 min (32 plans) ;
  // ramenée à la durée et au nombre de plans de chaque chanson par clipPhase1Seconds.
  'clip:phase1': 2100,
  'clip:mesures': 0, // clips mesurés avec meta.timings_model : le modèle mesuré sert à partir de 2
};

// Rythme d'animation par défaut (s par plan unique) selon l'ordonnancement du notebook (CLIP_SCHEDULE) :
// « independent » (défaut) : mesure M3 (docs/RESULTS.md), un plan de 5 s en ~850 s par T4, deux T4 en parallèle,
// soit ~425 s par plan en débit (clip.py prévoit 410 s, SHOT_RATE_S, d'après les 823 s des deux plans en parallèle :
// le Worker garde la valeur la plus prudente) ; « experts » : 290 s, estimation de clip.py, pas encore mesurée.
export const SHOT_RATE_DEFAULTS = { independent: 425, experts: 290 };
const SHOT_RATE_MIN_S = 10; // bornes de params.shot_rate_s, comme normalize_params de clip.py
const SHOT_RATE_MAX_S = 3600;
// Rythme appris et nombre de clips qui l'ont mesuré, par ordonnancement (meta:estimates) : un rythme mesuré en
// « experts » n'est jamais envoyé à « independent » (ni l'inverse) après un changement de CLIP_SCHEDULE.
const rateKey = (schedule) => `clip:par_plan:${schedule}`;
const rateCountKey = (schedule) => `clip:mesures:${schedule}`;

// lyrics:cpu : jusqu'à 3 propositions de 9 min en hébreu (1 800 jetons à 3,4 jetons/s) et le chargement.
const TIMEOUTS = { lyrics: 1800, 'lyrics:cpu': 3000, song: 3000, 'song:cpu': 3 * 3600, clip: 11.5 * 3600 };
export const MAX_DEADLINE_S = 9 * 3600; // une session de clip n'est jamais prévue au-delà de 9 h
// Arrêt d'une session de clip : le notebook s'arrête de lui-même à deadline_s − MARGIN_S (clip.py, 20 min,
// mesurés depuis son propre démarrage) et écrit sa sortie partielle ; Kaggle coupe à sessionTimeoutSeconds =
// deadline_s + 15 min de temps d'exécution (pushTimeout). La sortie propre a donc lieu 35 min avant la coupure
// (au moins MARGIN_S, démarrage du conteneur compris), et clip.py compte sur cette coupure à deadline_s + 15 min
// pour décider s'il monte aussi la version sans paroles. Vérifié contre clip.py par worker/test/clip.test.mjs.
export const DEADLINE_MARGIN_S = 1200;
const CLIP_PLAN_CAP_S = 7 * 3600; // plafond de plans uniques calculé pour 7 h
export const KAGGLE_TIMEOUT_MARGIN_S = 900; // sessionTimeoutSeconds = deadline_s + 15 min
// Paroles, chanson : délai dépassé si (maintenant − runningAt) > durée maximale + 10 min (Kaggle a déjà coupé).
// Clip : au-delà de deadline_s + 10 min, le job est seulement marqué « en retard » (overdue) et reste suivi :
// Kaggle coupe à deadline_s + 15 min de temps d'exécution (runningAt est toujours posé après le vrai démarrage),
// et le statut final (COMPLETE ou ERROR) dit s'il y a un clip, une sortie partielle ou rien. Il ne conclut sans
// statut final qu'après deadline_s + 15 min + 30 min.
const RUN_GRACE_S = 600;
const CLIP_OVERDUE_MAX_S = KAGGLE_TIMEOUT_MARGIN_S + 1800;
// Job jamais vu « RUNNING » (paroles, chanson ou clip) : échec après 12 h dans la file de Kaggle seulement. Mesuré :
// jusqu'à 4 h d'attente d'une T4 x2 ; aucune API ne permet d'annuler une session encore en file, qui partirait donc
// quand même (et consommerait la réserve) après un échec annoncé trop tôt.
const QUEUE_MAX_MS = 12 * 3600_000;
const START_GRACE_MS = 60_000; // juste après un lancement, Kaggle peut encore renvoyer le statut de la version précédente
const TERMINAL = ['COMPLETE', 'ERROR', 'CANCEL_ACKNOWLEDGED'];
// Lecture de result.json à la fin d'une session : une erreur de l'API (429, 5xx, coupure) n'est pas un échec du
// job, on relit au passage suivant pendant 30 min au plus ; un result.json absent de la liste des sorties
// (sorties pas encore listées) est relu pendant 5 min avant de conclure qu'il n'y en a pas.
const READ_RETRY_MS = 30 * 60_000;
const OUTPUT_WAIT_MS = 5 * 60_000;
// Avancement envoyé par le notebook : heure de fin dépassée de 10 min, ou silence de plus de 20 min (montage
// exclu) : il n'est plus cru, le clip est affiché « en retard » et le reste est recalculé.
const STALE_ETA_MS = 10 * 60_000;
const STALE_PROGRESS_MS = 20 * 60_000;
// Temps fixe d'une phase 2 ou d'une suite : démarrage, installation de ComfyUI, liens des poids, serveurs, umt5,
// remplissage du pipeline (CLIP_PIPELINE 4.2 : 5 à 15 min ; plancher prudent tant que M4 n'a pas mesuré).
const CLIP_RESTART_FIXED_S = 1500;
// Jobs terminés : supprimés après 30 jours (une fois par jour), sauf ceux qu'une création désigne encore.
const JOB_KEEP_MS = 30 * 864e5;
const JOB_PURGE_EVERY_MS = 864e5;
// Chanson sur CPU qui refait une candidate : durée totale / celle d'une candidate réussie du premier coup, soit
// (F + 2C) / (F + C), F le temps fixe et C le temps d'une candidate, qui croît avec la durée de la musique.
// 1 min : ~8 min fixes + ~18 min par candidate (banc vocalia-dev-chanson-cpu), ~45 contre ~27 min.
// 3 min : ~5 min fixes + ~51 min par candidate (banc vocalia-dev-chanson-cpu v4 : 3 657 s pour une candidate,
// ~6 700 s attendues pour deux, soit 1,84).
const CPU_SONG_SECOND = { courte: 1.6, standard: 1.85 };
const cpuSongSecond = (j) => CPU_SONG_SECOND[j.variant] || CPU_SONG_SECOND.standard;
// Marge avant de supposer une seconde candidate : l'estimation apprise est une moyenne, et une chanson réussie du
// premier coup la dépasse une fois sur deux, de peu (même tolérance que le retard sur GPU ; revue du 2026-12-06).
const CPU_SONG_SECOND_AFTER = 1.15;
const START_OVERHEAD_S = 60; // de « Créer » au démarrage de la machine quand Kaggle a une place libre (mesuré : ~1 min)
const ACTIVE_INDEX = 'meta:active'; // ids des jobs en attente ou en cours (seuls relus à chaque passage)

// Garde-fou de quota : un clip ne part que s'il reste au moins 2 h pour les chansons de la semaine après lui.
const QUOTA_FACTOR = 1.25;
const QUOTA_RESERVE_S = 2 * 3600;
const QUOTA_FRESH_MS = 5 * 60_000; // quota relu juste avant un lancement de clip
const QUOTA_RECHECK_MS = 30 * 60_000; // clip en attente de quota : nouvel essai toutes les 30 min au plus
const CONTINUE_MIN_QUOTA_S = 900; // phase 2 lancée à la fin de la phase 1 (clip déjà accepté) : 15 min suffisent

// Reprise d'un clip (sorties partielles, notebooks de suite). Au plus 2 suites automatiques (CLIP_PIPELINE 4.7) ;
// chaque « Réessayer » de la mère peut en lancer une de plus, avec le garde-fou complet, 6 au total
// (écart consigné dans docs/DECISIONS.md). Au-delà, « Réessayer » repart de zéro et le site ne promet plus de
// garder ce qui est fait.
const MAX_AUTO_SUITES = 2;
const MAX_SUITES = 6;
const MAX_AUTO_RETRIES = 1;
const PARAMS_CONTRACT = 2; // version du contrat des paramètres du clip (CLIP_PIPELINE 1.2)
const TRASH_WAIT_MAX_MS = 14 * 3600_000;

const MSG_CLIP_PARTIAL = 'Ton clip n\'a pas pu être terminé. Tu peux réessayer : ce qui est déjà fait sera gardé.';
const MSG_CLIP_LATE = 'Ton clip a pris trop de temps. Tu peux réessayer.';
const MSG_NEVER_STARTED = 'La machine de calcul n\'a pas pu démarrer. Tu peux réessayer.';

const pos = (v, d) => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : d);

// Durée affichée pour un clip, toutes sessions comprises (phase 1, phase 2, suites), en secondes.
// Tant que moins de deux clips ont été mesurés : la plus prudente de la formule de départ (temps fixe + temps par
// minute), plafonnée à 7 h + post × minutes, et de la somme des deux phases prévues (phase 1, puis redémarrage, tous
// les plans au rythme par défaut, montage) : avec le rythme mesuré en M3, la formule seule annonçait moins que ce que
// la phase 2 prévoit ensuite. Cette somme n'a pas le plafond de 7 h + post × minutes, qui suppose un temps fixe de
// clip:base alors qu'en deux phases il vaut la phase 1 plus le redémarrage (son nombre de plans est déjà plafonné par
// clipShots) : plafonnée, elle annonçait jusqu'à 35 min de moins que le plan du Worker au-delà de ~4 min 45.
// Puis modèle mesuré au 75e centile (× 1,15), plafonné à 7 h + post × minutes (son temps fixe appris compte déjà
// la phase 1 et les redémarrages). Toujours sous l'échéance interne de 9 h − 20 min. Même calcul sur le site
// (site/js/ui.js, voir le test).
export function clipSeconds(est, durationS) {
  const e = est || {};
  const D = Number(durationS) > 0 ? Number(durationS) : 180;
  const minutes = Math.max(0.5, D / 60);
  const base = pos(e['clip:base'], DEFAULT_ESTIMATES['clip:base']);
  const post = pos(e['clip:post'], DEFAULT_ESTIMATES['clip:post']);
  const cap = CLIP_PLAN_CAP_S + post * minutes;
  let t;
  if ((Number(e['clip:mesures']) || 0) >= 2) {
    const perShot = pos(e['clip:par_plan'], DEFAULT_ESTIMATES['clip:par_plan']);
    t = Math.min(1.15 * (base + clipShots(e, D) * perShot + post * minutes), cap);
  } else {
    t = Math.max(Math.min(base + pos(e['clip:minute'], DEFAULT_ESTIMATES['clip:minute']) * minutes, cap),
      clipPhase1Seconds(e, D) + clipWorkSeconds(e, D, clipShots(e, D)));
  }
  return Math.round(Math.min(t, MAX_DEADLINE_S - DEADLINE_MARGIN_S));
}

// Plans uniques prévus pour une chanson de D secondes (0,78 : part non réutilisée, refrains), sous le plafond de 7 h.
export function clipShots(est, durationS) {
  const e = est || {};
  const D = Number(durationS) > 0 ? Number(durationS) : 180;
  const minutes = Math.max(0.5, D / 60);
  const base = pos(e['clip:base'], DEFAULT_ESTIMATES['clip:base']);
  const post = pos(e['clip:post'], DEFAULT_ESTIMATES['clip:post']);
  const perShot = pos(e['clip:par_plan'], DEFAULT_ESTIMATES['clip:par_plan']);
  const ceiling = Math.max(1, Math.floor((CLIP_PLAN_CAP_S - base - post * minutes) / perShot));
  return Math.min(Math.ceil((0.78 * D) / 4.5), ceiling);
}

// Phase 1 « images » (CLIP_PIPELINE 1.6), modèle : temps fixe (installation, copie et chargement des poids, serveurs
// ComfyUI) + analyse et storyboard par minute de chanson (sections de Ministral) + images clés (KEY_EST_S = 45 s de
// clip.py sur deux T4, soit 22,5 s par plan unique). Il vaut 2 100 s pour 3 min (32 plans) ; recalé sur la durée
// apprise 'clip:phase1' (une phase 1 ramenée à une chanson de 3 min, voir learnPhase1). Une chanson de 8 min (52 plans
// au plafond) a ainsi une échéance de phase 1 assez longue pour toutes ses images clés.
const P1_FIXED_S = 900;
const P1_PER_MINUTE_S = 160;
const P1_PER_KEY_S = 22.5;
const P1_REF_S = 180;
const phase1Model = (e, D) => P1_FIXED_S + P1_PER_MINUTE_S * Math.max(0.5, D / 60) + P1_PER_KEY_S * clipShots(e, D);

export function clipPhase1Seconds(est, durationS) {
  const e = est || {};
  const D = Number(durationS) > 0 ? Number(durationS) : 180;
  const ref = pos(e['clip:phase1'], DEFAULT_ESTIMATES['clip:phase1']);
  return Math.round((ref * phase1Model(e, D)) / phase1Model(e, P1_REF_S));
}

// Rythme appris envoyé au notebook (params.shot_rate_s, CLIP_PIPELINE 1.2) : 'clip:par_plan' appris des clips
// terminés avec l'ordonnancement choisi (meta.timings_model.par_plan_s ; 'clip:mesures_plan' clips, voir
// estimates()), borné à 10..3600 s comme normalize_params de clip.py. null tant qu'aucun clip n'a été mesuré avec cet
// ordonnancement : le notebook garde alors le rythme de son ordonnancement (SHOT_RATE_S), doublé s'il n'a qu'un GPU
// (un rythme envoyé, lui, est pris tel quel).
export function learnedShotRate(est) {
  const e = est || {};
  const r = e['clip:par_plan'];
  if (!((Number(e['clip:mesures_plan']) || 0) >= 1) || typeof r !== 'number' || !Number.isFinite(r)) return null;
  return Math.round(Math.min(SHOT_RATE_MAX_S, Math.max(SHOT_RATE_MIN_S, r)));
}

// params.shot_rate_s mis à jour (ou retiré) pour une nouvelle session du clip.
function withShotRate(params, est) {
  const out = { ...params };
  const r = learnedShotRate(est);
  if (r) out.shot_rate_s = r;
  else delete out.shot_rate_s;
  return out;
}

// Travail d'une session qui reprend `shots` plans à animer (phase 2 complète, ou suite) : temps fixe de
// redémarrage + plans + montage et contrôles. Sert de plancher à la phase 2 et d'estimation à une suite.
export function clipWorkSeconds(est, durationS, shots) {
  const e = est || {};
  const D = Number(durationS) > 0 ? Number(durationS) : 180;
  const minutes = Math.max(0.5, D / 60);
  const perShot = pos(e['clip:par_plan'], DEFAULT_ESTIMATES['clip:par_plan']);
  const post = pos(e['clip:post'], DEFAULT_ESTIMATES['clip:post']);
  return Math.round(CLIP_RESTART_FIXED_S + Math.max(0, shots) * perShot + post * minutes);
}

// Phase 2 complète : le reste du clip après la phase 1, jamais moins que son travail réel (redémarrage, tous
// les plans, montage). Sans ce plancher, une chanson très courte avait une échéance trop juste pour la phase 2.
export function clipPhase2Seconds(est, durationS) {
  const e = est || {};
  const D = Number(durationS) > 0 ? Number(durationS) : 180;
  return Math.max(clipSeconds(e, D) - clipPhase1Seconds(e, D), clipWorkSeconds(e, D, clipShots(e, D)));
}

// Durée maximale d'une session de clip (params.deadline_s) pour une estimation E (secondes).
export function clipDeadline(E) {
  return Math.min(TIMEOUTS.clip, Math.round(1.5 * E + 1800), MAX_DEADLINE_S);
}

// Remise à zéro du quota GPU : date donnée par Kaggle, sinon samedi 00:00 UTC suivant (en millisecondes).
export function quotaResetAt(quota, now) {
  const t = quota && quota.refreshAt ? Date.parse(quota.refreshAt) : NaN;
  if (Number.isFinite(t) && t > now - 6 * 3600_000) return t;
  const d = new Date(now);
  const add = (6 - d.getUTCDay() + 7) % 7 || 7;
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() + add);
}

const songSeconds = (job) => job.params.songDurationS || (job.variant === 'courte' ? 60 : 180);

// Chansons importées (MP3 de l'utilisatrice) : stockées dans le Worker (Durable Object « Files »), jamais ailleurs que chez Kaggle.
export const IMPORT_MAX_BYTES = 30 * 1024 * 1024;
export const IMPORT_MAX_SECONDS = 8 * 60;
export const IMPORT_TOTAL_BYTES = 3 * 1000 ** 3; // marge sous les 5 Go gratuits de Durable Objects
export const IMPORT_TYPES = ['audio/mpeg', 'audio/mp3', 'audio/mp4', 'audio/x-m4a', 'audio/aac', 'audio/wav', 'audio/x-wav', 'audio/wave', 'audio/ogg', 'audio/flac', 'audio/x-flac', 'audio/webm'];
const SOURCE_URL_TTL = 72 * 3600; // le notebook télécharge le fichier à son démarrage, parfois après une longue file d'attente

export class UserError extends Error {
  constructor(message, status = 400) {
    super(message);
    this.status = status;
  }
}

export class Engine {
  constructor({ store, kaggle, files = null, env, now = () => Date.now() }) {
    this.store = store;
    this.kaggle = kaggle;
    this.files = files;
    this.env = env;
    this.now = now;
  }

  // ---------- lecture ----------
  async creations() {
    const map = await this.store.list('c:');
    return [...map.values()].sort((a, b) => b.createdAt - a.createdAt);
  }

  // Jobs en attente ou en cours, lus par l'index meta:active (jamais toute la liste des jobs : elle grandit avec
  // le temps et chaque passage de l'alarme, chaque /api/state la relisaient). Index absent (première lecture après
  // cette version) : reconstruit une fois depuis tous les jobs. Un job terminé en sort à la lecture suivante.
  async activeJobs() {
    const ids = await this.store.get(ACTIVE_INDEX);
    let jobs;
    if (!Array.isArray(ids)) {
      jobs = [...(await this.store.list('j:')).values()].filter(isActive);
      await this.store.put(ACTIVE_INDEX, jobs.map((j) => j.id));
    } else {
      const all = await Promise.all(ids.map((id) => this.store.get(`j:${id}`)));
      jobs = all.filter((j) => j && isActive(j));
      const gone = ids.filter((id, i) => !all[i] || !isActive(all[i]));
      if (gone.length) {
        const cur = (await this.store.get(ACTIVE_INDEX)) || [];
        await this.store.put(ACTIVE_INDEX, cur.filter((id) => !gone.includes(id)));
      }
    }
    return jobs.sort((a, b) => a.createdAt - b.createdAt);
  }

  async get(id) {
    const c = await this.store.get(`c:${id}`);
    if (!c) throw new UserError('Création introuvable', 404);
    return c;
  }

  // Estimations apprises, complétées par les valeurs par défaut. 'clip:par_plan' : rythme d'animation appris avec
  // l'ordonnancement choisi (CLIP_SCHEDULE), sinon son défaut ; 'clip:mesures_plan' : clips qui l'ont mesuré. Un
  // ancien 'clip:par_plan' rangé sans ordonnancement est ignoré (ordonnancement inconnu).
  async estimates() {
    const stored = (await this.store.get('meta:estimates')) || {};
    const schedule = clipSchedule(this.env) || 'independent';
    const n = Number(stored[rateCountKey(schedule)]) || 0;
    const rate = n >= 1 ? pos(stored[rateKey(schedule)], null) : null;
    return { ...DEFAULT_ESTIMATES, ...stored, 'clip:par_plan': rate || SHOT_RATE_DEFAULTS[schedule], 'clip:mesures_plan': rate ? n : 0 };
  }

  // Vue complète pour le site : créations, file d'attente avec estimations, quota.
  async state() {
    const [creations, jobs, est, quota] = await Promise.all([this.creations(), this.activeJobs(), this.estimates(), this.store.get('meta:quota')]);
    const now = this.now();
    const byId = new Map(creations.map((c) => [c.id, c]));
    const queue = [];
    const clipsReady = this.clipsReady();
    // Paroles et chansons en attente devant, par file (elles tournent à côté des clips). Les chansons sur CPU ont leurs
    // places à elles (capacity().songCpu) : des paroles les dépassent, elles ne comptent donc pas devant elles.
    const ahead = { gpu: 0, cpu: 0, cpuSong: 0 };
    const aheadKey = (j) => (isCpuSong(j) ? 'cpuSong' : onGpu(j) ? 'gpu' : 'cpu');
    let aheadClips = 0; // un seul clip à la fois : reste du clip en cours + clips en attente devant
    // Attente d'une place pour une demande en file : si sa file est pleine (ou, pour une chanson sur CPU, si les
    // places des chansons sont prises), le plus court reste des paroles et chansons qui l'occupent. Sans cela, des
    // paroles bloquées derrière des chansons sur CPU afficheraient « dans 8 min » pendant une heure.
    const cap = this.capacity();
    const laneOf = (j) => (onGpu(j) ? 'gpu' : 'cpu');
    const busy = jobs.filter((j) => j.status === 'running');
    const leftOf = (j) => runEstimate(j, est[estimateKey(j)] || 600, now).left;
    const slotWait = (j) => {
      const inLane = busy.filter((r) => laneOf(r) === laneOf(j));
      const cpuSongs = busy.filter(isCpuSong);
      const blockers = isCpuSong(j) && cpuSongs.length >= cap.songCpu ? cpuSongs : inLane.length >= cap[laneOf(j)] ? inLane : [];
      const left = blockers.filter((r) => r.kind !== 'clip').map(leftOf);
      return left.length ? Math.min(...left) : 0;
    };
    for (const j of jobs) {
      if (j.kind === 'clip') {
        if (j.status === 'pending' && !clipsReady) {
          queue.push({
            jobId: j.id, kind: j.kind, target: j.target, status: j.status, held: true, remainingSeconds: null, totalSeconds: null, startedAt: null,
            machine: null, waitingCapacity: false, late: false, phase: (j.params && j.params.phase) || null, progress: null, quotaWait: false, startsAt: null,
          });
          continue;
        }
        const { entry, add } = clipEntry(j, byId.get(j.target), est, now, aheadClips);
        queue.push(entry);
        aheadClips += add;
        continue;
      }
      const total = est[estimateKey(j)] || 600;
      let remaining;
      let shown = total; // durée prévue de la session, pour la barre de progression du site
      let late = false;
      let second = false;
      let progress = null;
      if (j.status === 'running') {
        ({ shown, remaining, late, second, progress } = runEstimate(j, total, now));
      } else remaining = slotWait(j) + ahead[aheadKey(j)] + total + 60;
      // machine : 'running' (le calcul tourne, ou vient de finir), 'waiting' (lancé mais Kaggle ne l'a pas encore
      // démarré, ou refusé faute de place : toutes les sessions GPU du compte sont occupées), null (en file chez nous).
      const waitingCapacity = machinesBusy(j, now);
      const machine = machineOf(j);
      queue.push({
        jobId: j.id, kind: j.kind, target: j.target, status: j.status, held: false, remainingSeconds: Math.round(remaining), totalSeconds: Math.round(shown),
        startedAt: j.startedAt || null, machine, waitingCapacity, late, phase: null, quotaWait: false, startsAt: null,
        // Chanson : dernière étape envoyée par son notebook ({step, done, total, at}), tant qu'elle est fraîche ; le
        // site dit où en est la chanson (musique, vérification, paroles synchronisées, dernière touche).
        progress,
        cpu: !onGpu(j), // session sans GPU : pas d'attente de machine, un retard n'est pas dû à l'affluence
        // Chanson sur CPU : seconde candidate en cours, annoncée par son notebook (candidate 2 ou plus) ou, sans
        // avancement, supposée passé CPU_SONG_SECOND_AFTER fois l'estimation (repli d'expectedRunS).
        second,
      });
      if (j.status === 'pending') ahead[aheadKey(j)] += total;
    }
    return {
      creations, queue, quota: quota || null, quotaResetAt: quotaResetAt(quota, now), estimates: est, clipsReady,
      // Durée prévue d'une demande de paroles, et de la musique par durée, dans la file qu'elle prendra (CPU ou GPU,
      // LYRICS_CPU et SONG_CPU), pour le formulaire.
      lyricsEstimate: this.lyricsEstimate(est, 'fr'),
      // Chanson entièrement en hébreu : son propre moteur sur CPU (D22), donc sa propre durée.
      lyricsEstimates: { he: this.lyricsEstimate(est, 'he') },
      songEstimates: Object.fromEntries(['courte', 'standard'].map((d) => {
        const key = estimateKey({ kind: 'song', variant: d, gpu: !this.songOnCpu(d) });
        return [d, est[key] || DEFAULT_ESTIMATES[key]];
      })),
      // Musique sur CPU par durée : elle ne compte pas dans le quota GPU (page d'aide).
      songCpu: { courte: this.songOnCpu('courte'), standard: this.songOnCpu('standard') },
      clipPhases: this.clipPhases(), serverTime: now,
    };
  }

  // Tant que le pipeline vidéo n'est pas validé sur Kaggle (jalons M3 à M5), les demandes de clip
  // sont gardées dans la file sans lancer de session GPU ; elles partent seules quand CLIPS_READY vaut 1.
  clipsReady() {
    return this.env.CLIPS_READY === '1';
  }

  // Places de chaque file : sessions GPU (MAX_RUNNING, 2 chez Kaggle), sessions CPU (MAX_RUNNING_CPU) et, parmi elles,
  // chansons sur CPU (MAX_RUNNING_SONG_CPU ; par défaut toutes les places CPU sauf une, gardée pour les paroles quand
  // elles sont sur CPU). Au moins une place pour les chansons s'il y a des places CPU : jamais de chanson bloquée.
  capacity() {
    const int = (v, d) => (Number.isFinite(parseInt(v, 10)) ? parseInt(v, 10) : d);
    const gpu = int(this.env.MAX_RUNNING, 2);
    const cpu = Math.max(0, int(this.env.MAX_RUNNING_CPU, 2));
    const songCpu = int(this.env.MAX_RUNNING_SONG_CPU, this.lyricsOnCpu() ? cpu - 1 : cpu);
    return { gpu, cpu, songCpu: cpu ? Math.min(cpu, Math.max(1, songCpu)) : 0 };
  }

  // Paroles écrites sur CPU (Ministral quantifié, llama.cpp ; D20) : LYRICS_CPU = "1". Sinon sur GPU (T4).
  lyricsOnCpu() {
    return String(this.env.LYRICS_CPU || '').trim() === '1';
  }

  // Durée prévue d'une demande de paroles dans cette langue, dans la file qu'elle prendra (CPU ou GPU, moteur).
  lyricsEstimate(est, language) {
    const key = estimateKey({ kind: 'lyrics', gpu: !this.lyricsOnCpu(), params: { engine: this.cpuLyricsEngine(language) } });
    return est[key] || DEFAULT_ESTIMATES[key] || DEFAULT_ESTIMATES.lyrics;
  }

  // Moteur des paroles sur CPU : Gemma 4 pour une chanson entièrement en hébreu si LYRICS_CPU_HE_ENGINE le demande
  // (D22 : nettement meilleur en hébreu que Ministral, jury à l'aveugle), Ministral pour tout le reste, y compris une
  // chanson en français avec quelques mots d'hébreu. Un nom inconnu retombe sur Ministral (le notebook prendrait sinon
  // le moteur GPU).
  cpuLyricsEngine(language) {
    const he = String(this.env.LYRICS_CPU_HE_ENGINE || '').trim();
    return language === 'he' && CPU_LYRICS_ENGINES.includes(he) ? he : 'ministral-cpu';
  }

  // Musique sur CPU (ACE-Step en float32 sur une session Kaggle sans GPU ; D21) pour les durées listées dans
  // SONG_CPU (« courte », « standard », séparées par des virgules ; vide : toutes sur GPU).
  songOnCpu(duration) {
    return String(this.env.SONG_CPU || '').split(',').map((d) => d.trim()).includes(duration || 'standard');
  }

  // Deux notebooks par clip (phase 1 « images », phase 2 « animation ») ; CLIP_PHASES = "1" : un seul (repli).
  clipPhases() {
    return String(this.env.CLIP_PHASES || '2').trim() === '1' ? 1 : 2;
  }

  // ---------- actions de l'utilisatrice ----------
  async createSong(input) {
    const id = newId();
    const language = oneOf(input.language, LANGUAGES, 'fr');
    const description = clampText(input.description, 2000);
    const req = {
      description,
      style: oneOf(input.style, STYLES, ''),
      voice: oneOf(input.voice, VOICES, ''),
      duration: oneOf(input.duration, DURATIONS, 'standard'),
      language,
      // Choix fait sur le site (mixChosen : elle a touché une langue ou « Aucune ») ; sinon, demande explicite
      // dans la description (« avec quelques mots d'hébreu »).
      mix: input.mixChosen === true ? mixOf(input.mix, language) : mixOf(input.mix, language) || inferMix(description, language),
      phrases: clampPhrases(input.phrases),
    };
    const own = clampText(input.lyrics, 4000);
    const t = this.now();
    const song = {
      id, kind: 'song', createdAt: t, updatedAt: t, request: req,
      title: clampText(input.title, 80) || '', lyrics: '', caption: '', translation: '', lyricsOptions: [], lyricsTiming: null,
      status: 'lyrics_pending', jobId: null, kernel: `vocalia-c-${id}`, audio: null, qa: null, error: null, clips: [],
    };
    if (own) {
      song.lyrics = own;
      song.lyricsSource = 'perso';
      song.status = 'lyrics_ready';
      if (!song.title) song.title = titleFromLyrics(own);
      await this.store.put(`c:${id}`, song);
      return song;
    }
    await this.store.put(`c:${id}`, song);
    await this.enqueue('lyrics', song, this.lyricsParams(song));
    return this.get(id);
  }

  // Chanson importée (MP3 envoyé par l'utilisatrice) : déjà prête, sert de base à des clips. Les paroles
  // (facultatives) sont celles qu'elle a données : elles sont « connues » pour le clip (karaoké possible).
  async importSong({ id, title, mime, sizeBytes, durationS, fileName, lyrics, language }) {
    if (!/^[a-z0-9]{6,16}$/.test(String(id))) throw new UserError('Identifiant invalide');
    if (!(sizeBytes > 0) || sizeBytes > IMPORT_MAX_BYTES) throw new UserError('Le fichier est trop gros (30 Mo au plus)', 413);
    const dur = Number(durationS);
    if (dur && dur > IMPORT_MAX_SECONDS) throw new UserError('La chanson est trop longue (8 minutes au plus)');
    const used = (await this.creations()).filter((c) => c.source === 'import').reduce((n, c) => n + ((c.audio && c.audio.sizeBytes) || 0), 0);
    if (used + sizeBytes > IMPORT_TOTAL_BYTES) throw new UserError('Il n\'y a plus de place pour de nouvelles chansons importées : supprime d\'anciennes chansons importées.', 507);
    const t = this.now();
    const own = clampText(lyrics, 4000);
    const lang = oneOf(language, LANGUAGES, null);
    // Nom de fichier coupé AVANT le nettoyage du titre (expressions régulières sur un texte borné) ; le site ne
    // passe que file.name (255 octets au plus).
    const name = clampTextWhole(fileName, 255);
    const song = {
      id, kind: 'song', source: 'import', createdAt: t, updatedAt: t,
      // Langue chantée : seulement si elle l'a choisie (languageChosen), sinon null : le clip la reconnaît.
      // Les imports antérieurs portent language: 'fr' mis en dur, sans languageChosen : jamais transmis.
      request: { description: '', style: '', voice: '', duration: dur && dur <= 90 ? 'courte' : 'standard', language: lang, languageChosen: !!lang, mix: '', phrases: [] },
      title: clampTextWhole(title, 80) || cleanImportTitle(name) || 'Ma chanson', lyrics: own, lyricsSource: own ? 'perso' : null,
      caption: '', translation: '', lyricsOptions: [], lyricsTiming: null,
      status: 'ready', jobId: null, kernel: null, qa: null, error: null, clips: [],
      audio: { store: 'files', file: clampText(name, 120) || 'chanson', mime: oneOf(mime, IMPORT_TYPES, 'audio/mpeg'), sizeBytes, durationS: dur > 0 ? Math.round(dur) : null },
    };
    await this.store.put(`c:${id}`, song);
    return song;
  }

  async renameSong(id, title) {
    const song = await this.get(id);
    const t = clampText(title, 80);
    if (!t) throw new UserError('Le titre est vide');
    song.title = t;
    song.updatedAt = this.now();
    await this.store.put(`c:${id}`, song);
    return song;
  }

  async newLyrics(id) {
    const song = await this.get(id);
    if (!['lyrics_ready', 'error'].includes(song.status) || song.audio) throw new UserError('Les paroles ne peuvent plus être changées pour cette chanson');
    song.status = 'lyrics_pending';
    song.error = null;
    song.lyricsTiming = null; // de nouvelles paroles arrivent : les horodatages ne correspondraient plus
    await this.store.put(`c:${id}`, song);
    await this.enqueue('lyrics', song, this.lyricsParams(song));
    return this.get(id);
  }

  // Paroles modifiées avant la musique ; pour une chanson importée, à tout moment (paroles données ou
  // corrigées par elle : elles deviennent « perso », donc connues pour le prochain clip).
  async saveLyrics(id, { lyrics, title }) {
    const song = await this.get(id);
    const imported = song.source === 'import' && song.status === 'ready';
    if (song.status !== 'lyrics_ready' && !(song.status === 'error' && !song.audio) && !imported) throw new UserError('Les paroles ne sont pas modifiables maintenant');
    if (typeof lyrics === 'string') {
      const l = clampText(lyrics, 4000);
      if (!l) throw new UserError('Les paroles sont vides');
      if (l !== song.lyrics) {
        song.lyricsSource = imported ? 'perso' : song.lyricsSource === 'ia' ? 'ia-modifiees' : song.lyricsSource || 'perso';
        song.lyricsTiming = null;
        song.translation = ''; // la traduction ne correspond plus aux paroles changées
        song.translationKind = '';
      }
      song.lyrics = l;
    }
    if (typeof title === 'string' && clampText(title, 80)) song.title = clampText(title, 80);
    song.updatedAt = this.now();
    await this.store.put(`c:${id}`, song);
    return song;
  }

  async chooseLyrics(id, index) {
    const song = await this.get(id);
    const opt = song.lyricsOptions[index];
    if (!opt || song.status !== 'lyrics_ready') throw new UserError('Version de paroles introuvable');
    Object.assign(song, { lyrics: opt.lyrics, title: opt.title || song.title, caption: opt.caption || song.caption, translation: opt.translation || '', translationKind: opt.translation ? opt.translationKind || 'origine' : '', lyricsSource: 'ia', lyricsTiming: null, updatedAt: this.now() });
    await this.store.put(`c:${id}`, song);
    return song;
  }

  async generateSong(id) {
    const song = await this.get(id);
    if (song.source === 'import') throw new UserError('Cette chanson a été importée : elle est déjà prête');
    if (!song.lyrics) throw new UserError('Il faut d\'abord des paroles');
    if (!['lyrics_ready', 'error'].includes(song.status) || song.audio) throw new UserError('Cette chanson est déjà en cours ou terminée');
    song.status = 'song_pending';
    song.error = null;
    song.lyricsTiming = null;
    await this.store.put(`c:${id}`, song);
    // mix et phrases servent aux contrôles Whisper (expressions attendues dans l'autre langue, phrases à entendre).
    const params = {
      type: 'song', id: song.id, title: song.title, lyrics: song.lyrics, caption: song.caption,
      description: song.request.description, style: song.request.style, voice: song.request.voice,
      duration: song.request.duration, language: song.request.language, mix: requestMix(song.request),
      phrases: song.request.phrases || [], candidates: 2,
    };
    // Graphie du ח pour la couche de prononciation (choisie par le banc d'essai) ; absente : défaut du pipeline.
    const het = pronHet(this.env.PRON_HET);
    if (het) params.pron = { het };
    await this.enqueue('song', song, params);
    return this.get(id);
  }

  async createClip(songId, input) {
    const song = await this.get(songId);
    if (song.kind !== 'song' || song.status !== 'ready' || !song.audio) throw new UserError('Le clip se crée à partir d\'une chanson terminée');
    const id = newId();
    const t = this.now();
    const clip = {
      id, kind: 'clip', songId, createdAt: t, updatedAt: t, title: song.title,
      request: {
        description: clampText(input.description, 2000),
        visualStyle: oneOf(input.visualStyle, VISUALS, 'realiste'),
        format: oneOf(input.format, FORMATS, '16:9'),
      },
      duration: song.request.duration, status: 'pending', jobId: null, kernel: clipSlug(id), kernels: [], phase: null,
      // runS : travail utile (sessions dont le résultat sert encore : phase 1 réussie, phase 2 et ses suites) ;
      // spentS : tout le temps consommé, sessions perdues comprises ; phase1S : durée de la phase 1 réussie.
      images: null, video: null, resume: null, runS: 0, spentS: 0, phase1S: null, suites: 0, autoSuites: 0, autoRetries: 0, error: null,
    };
    await this.store.put(`c:${id}`, clip);
    song.clips = [...(song.clips || []), id];
    song.updatedAt = t;
    await this.store.put(`c:${songId}`, song);
    await this.startClip(clip, song);
    return this.get(id);
  }

  // Paramètres communs à toutes les sessions d'un clip (contrat CLIP_PIPELINE 1.2). progress_url, et les liens
  // signés de images / resume, sont ajoutés au lancement (kernelCode) : ils ne sont pas gardés dans l'état.
  clipBaseParams(song, clip) {
    const imported = song.source === 'import';
    const req = song.request || {};
    const audio = song.audio || {};
    const lyricsSource = song.lyricsSource || null;
    const schedule = clipSchedule(this.env);
    return {
      type: 'clip', contract: PARAMS_CONTRACT, id: clip.id, songId: song.id, title: song.title, songDescription: req.description || '',
      lyrics: song.lyrics || '', caption: song.caption || '', description: clip.request.description, visualStyle: clip.request.visualStyle,
      format: clip.request.format, duration: req.duration || clip.duration || 'standard', songDurationS: audio.durationS || null,
      // Langue et mélange : connus pour une chanson générée. Pour un import, la langue n'est transmise que si elle
      // l'a choisie (languageChosen) avec ses propres paroles (lyricsSource 'perso') : c'est le seul cas où le
      // notebook s'en sert ; sinon null et la langue est celle reconnue par Whisper (jamais le « fr » des anciens imports).
      language: imported ? (req.languageChosen === true && lyricsSource === 'perso' ? oneOf(req.language, LANGUAGES, null) : null) : oneOf(req.language, LANGUAGES, 'fr'),
      mix: imported ? null : requestMix(req),
      // Ordonnancement de l'animation (CLIP_SCHEDULE) : absent = défaut du notebook (« independent »).
      ...(schedule ? { schedule } : {}),
      style: req.style || '', voice: req.voice || '',
      source: imported ? 'import' : 'generee',
      lyricsSource,
      translation: song.translation || '',
      lyricsTiming: song.lyricsTiming || null,
      // Karaoké : chanson générée, ou import dont elle a donné les paroles ; jamais sur des paroles reconnues.
      karaoke: !imported || (song.lyrics && lyricsSource === 'perso') ? 'auto' : 'off',
      seed: newSeed(),
      ...(imported
        ? { audio: { kind: 'url', path: `/api/media/${song.id}/audio`, mime: audio.mime, file: audio.file } }
        : { audio: { kind: 'kernel', kernel: song.kernel, version: audio.version, file: audio.file }, songKernel: song.kernel, songVersion: audio.version }),
    };
  }

  // Première session d'un clip (ou nouveau départ complet) : phase 1, ou un seul notebook si CLIP_PHASES = 1.
  // Échéance de la phase 1 : sa durée prévue pour cette chanson (durée et nombre de plans, clipPhase1Seconds).
  async clipStart(song, clip) {
    const est = await this.estimates();
    const params = withShotRate(this.clipBaseParams(song, clip), est);
    const D = clipDurationS(params);
    const E = clipSeconds(est, D);
    if (this.clipPhases() === 2) {
      params.phase = 1;
      params.deadline_s = clipDeadline(Math.min(E, clipPhase1Seconds(est, D)));
    } else params.deadline_s = clipDeadline(E);
    return { params, sources: audioSources(params), slug: clipSlug(clip.id) };
  }

  async startClip(c, song) {
    const { params, sources, slug } = await this.clipStart(song, c);
    Object.assign(c, { status: 'pending', error: null, images: null, resume: null, runS: 0, phase1S: null, autoSuites: 0 });
    return this.enqueue('clip', c, params, sources, { slug, guard: true });
  }

  // Phase 2 « animation » : monte la sortie de la phase 1 (images clés, clip/etat.json). keepPlace : garde la
  // place du clip dans la file (enchaînement automatique) au lieu de repasser derrière les autres.
  // Échéance : clipPhase2Seconds (reste après la phase 1, avec un plancher réaliste). Une phase 2 qui repart de
  // zéro ne garde du travail utile (runS) que la phase 1 : les sessions perdues ne comptent plus dans le reste.
  // guard : garde-fou complet (« Réessayer ») ; retry : nouvelle tentative automatique, 1,25 × E2 de quota sans la
  // réserve ; ni l'un ni l'autre : enchaînement normal après la phase 1 (15 min de quota suffisent).
  async startPhase2(c, from, { guard = false, retry = false, seed = null, keepPlace = true } = {}) {
    const est = await this.estimates();
    const D = clipDurationS(from.params);
    const E2 = clipPhase2Seconds(est, D);
    const params = withShotRate({ ...from.params, phase: 2, images: { kernel: c.images.kernel, version: c.images.version }, deadline_s: clipDeadline(E2) }, est);
    delete params.resume;
    if (seed) params.seed = seed;
    const schedule = clipSchedule(this.env);
    if (schedule) params.schedule = schedule;
    c.phase = 2;
    c.runS = Number.isFinite(c.phase1S) ? c.phase1S : Math.min(c.runS || 0, clipPhase1Seconds(est, D));
    return this.enqueue('clip', c, params, uniq([...audioSources(params), c.images.kernel]), {
      slug: `${clipSlug(c.id)}-a`, guard, needS: guard || retry ? E2 : null, createdAt: keepPlace ? from.createdAt : null,
    });
  }

  // Notebook de suite (CLIP_PIPELINE 4.7) : reprend la session `prev` (sortie partielle). Sa sortie est montée
  // si la session s'est terminée normalement ; sinon le notebook la lit par le lien signé resume.url.
  // Échéance calculée sur le travail restant (plans que la suite animera d'après result.todo, voir suiteTodo,
  // montage), plafonnée par celle d'une phase 2 complète (du clip entier pour un notebook unique) ou de la session
  // reprise si elle était plus longue : jamais par une suite précédente plus courte, qui reconduirait une échéance
  // sous-dimensionnée de suite en suite. Quota : 1,25 × ce travail (suite automatique), plus la réserve de 2 h
  // (« Réessayer »).
  async startSuite(c, prev, { guard = false, keepPlace = true } = {}) {
    const r = c.resume;
    const n = (c.suites || 0) + 1;
    c.suites = n;
    c.phase = prev.params.phase || null;
    const est = await this.estimates();
    const params = withShotRate({ ...prev.params, resume: { kernel: r.kernel, version: r.version } }, est); // graine inchangée
    const todo = prev.result ? prev.result.todo : null;
    let needS = null;
    if (params.phase !== 1 && Number.isInteger(todo) && todo >= 0) {
      const D = clipDurationS(params);
      needS = clipWorkSeconds(est, D, todo);
      const full = clipDeadline(params.phase === 2 ? clipPhase2Seconds(est, D) : clipSeconds(est, D));
      const cap = Math.max(full, Number(prev.params.deadline_s) || 0);
      params.deadline_s = Math.min(cap, clipDeadline(needS));
    }
    const sources = uniq([...(prev.kernelSources || []), ...(r.mounted ? [r.kernel] : [])]);
    return this.enqueue('clip', c, params, sources, { slug: `${clipSlug(c.id)}-r${n}`, guard, needS, createdAt: keepPlace ? prev.createdAt : null });
  }

  // Nouvelle tentative d'un clip en erreur : suite si au moins un plan est sauvegardé, sinon phase 2 seule
  // (images déjà faites) ou nouveau départ, avec une nouvelle graine. Une nouvelle tentative automatique n'exige
  // pas la réserve de 2 h des chansons (seulement 1,25 × son travail) ; « Réessayer » passe le garde-fou complet.
  // Phase 2 tombée sur « trop de plans ratés » sans aucun plan fait alors que des images clés manquent : une autre
  // phase 2 sur les mêmes images échouerait pareil (plans sans image clé ni plaque du lieu, et une phase 2 ne
  // dessine jamais d'image) : nouveau départ, qui redessine les images clés et les fiches de lieu.
  async relaunchClip(c, failed, { auto }) {
    if (c.resume && c.resume.jobId && (c.suites || 0) < MAX_SUITES) {
      const prev = await this.store.get(`j:${c.resume.jobId}`);
      if (prev) return this.startSuite(c, prev, { guard: !auto, keepPlace: auto });
    }
    c.resume = null;
    if (c.images && failed && failed.params && failed.params.phase === 2 && !missingKeysFailure(c, failed)) {
      return this.startPhase2(c, failed, { guard: !auto, retry: auto, seed: newSeed(), keepPlace: auto });
    }
    const song = await this.store.get(`c:${c.songId}`);
    if (!song || !song.audio) throw new UserError('Impossible de relancer ce clip');
    return this.startClip(c, song);
  }

  async remove(id) {
    const c = await this.get(id);
    const ids = [id, ...(c.kind === 'song' ? c.clips || [] : [])];
    const cancel = [];
    for (const cid of ids) {
      const item = await this.store.get(`c:${cid}`);
      if (!item) continue;
      let waitJob = null;
      if (item.jobId) {
        const job = await this.store.get(`j:${item.jobId}`);
        if (job && job.status === 'pending') {
          job.status = 'canceled';
          await this.store.put(`j:${job.id}`, job);
        } else if (job && job.status === 'running') {
          // Calcul en cours : le notebook reçoit {"stop": true} sur progress_url et s'arrête proprement ;
          // ses notebooks ne partent à la corbeille qu'une fois la session finie.
          job.stop = true;
          job.stopAt = this.now();
          await this.store.put(`j:${job.id}`, job);
          waitJob = job.id;
          if (job.sessionId) cancel.push(job.sessionId);
        }
      }
      await this.store.delete(`c:${cid}`);
      await this.store.put(`trash:${cid}`, { kernels: kernelsOf(item), file: item.source === 'import' ? cid : null, at: this.now(), waitJob });
    }
    if (c.kind === 'clip') {
      const song = await this.store.get(`c:${c.songId}`);
      if (song) {
        song.clips = (song.clips || []).filter((x) => x !== id);
        await this.store.put(`c:${song.id}`, song);
      }
    }
    // Arrêt immédiat de la session, seulement si le notebook a donné son identifiant de session Kaggle.
    for (const sid of cancel) {
      try {
        await this.kaggle.cancelSession(sid);
      } catch (e) {
        console.warn(`arrêt de la session ${sid} : ${e.message}`);
      }
    }
    return { ok: true };
  }

  async retry(id) {
    const c = await this.get(id);
    if (c.status !== 'error') throw new UserError('Rien à relancer');
    if (c.kind === 'clip') {
      const job = c.jobId && (await this.store.get(`j:${c.jobId}`));
      if (!job) throw new UserError('Impossible de relancer ce clip');
      Object.assign(c, { status: 'pending', error: null, autoRetries: 0, autoSuites: 0 });
      await this.relaunchClip(c, job, { auto: false });
      return this.get(id);
    }
    if (c.lyrics) return this.generateSong(id);
    return this.newLyrics(id);
  }

  // Avancement envoyé par le notebook d'un clip ou d'une chanson (POST sur progress_url). Réponse {stop: true} si la
  // création a été supprimée, si la session n'est plus suivie (échec déclaré, autre tentative) : le notebook s'arrête
  // alors proprement (clip : entre deux plans ; chanson : au début de l'étape suivante, song.py).
  // Écriture dans le stockage seulement si l'avancement change. Chanson : jamais pour un message répété, pour que
  // progress.at reste le début de l'étape (le reste de la chanson en est compté, voir cpuSongRun).
  async progress(jobId, body) {
    const job = await this.store.get(`j:${jobId}`);
    if (!job || !PROGRESS_KINDS.includes(job.kind) || job.status !== 'running' || job.stop) return { stop: true };
    const c = await this.store.get(`c:${job.target}`);
    if (!c || c.jobId !== job.id) return { stop: true };
    const p = cleanProgress(body, this.now(), job.kind);
    // Chanson : un message sans étape connue est ignoré (il effacerait l'étape en cours, dont le reste est compté).
    if (p && (job.kind !== 'song' || p.step)) {
      const prev = job.progress;
      const changed = !prev || prev.done !== p.done || prev.total !== p.total || prev.phase !== p.phase || prev.step !== p.step
        || (job.kind === 'clip' && p.at - prev.at > 60_000);
      // kaggle_session_id : identifiant de session Kaggle (facultatif, À VÉRIFIER : aucune API connue ne le donne ;
      // clip.py ne l'envoie pas). Sans lui, l'arrêt d'un clip supprimé repose sur {stop: true} seul. Jamais pour une
      // chanson (cleanProgress) : son notebook exécute du code tiers, qui ne doit pas pouvoir désigner une autre
      // session du compte à CancelKernelSession (remove).
      const newSession = !!p.sessionId && !job.sessionId;
      if (newSession) job.sessionId = p.sessionId;
      delete p.sessionId;
      // Un avancement reçu prouve que la session tourne : le délai part de là si « RUNNING » n'a pas encore été vu.
      const started = !job.runningAt;
      if (started) job.runningAt = p.at;
      if (job.kind === 'song' && changed) {
        // Durée de la musique de la dernière candidate finie (de son message « musique » à celui de ses contrôles) :
        // la suivante, sur la même machine, en prendra autant (cpuSongRun). Gardée d'une étape à l'autre.
        const music = prev && prev.step === 'musique' && p.step === 'controles' && prev.done === p.done && Number.isFinite(prev.at)
          ? Math.round((p.at - prev.at) / 1000) : 0;
        if (music > 0) p.musicS = music;
        else if (prev && prev.musicS > 0) p.musicS = prev.musicS;
      }
      if (changed || newSession || started) {
        if (changed || job.kind === 'clip') job.progress = p; // chanson : progress.at reste le début de l'étape
        await this.store.put(`j:${job.id}`, job);
      }
    }
    return { stop: false };
  }

  // ---------- file des jobs ----------
  lyricsParams(song) {
    return {
      type: 'lyrics', id: song.id, description: song.request.description, style: song.request.style,
      voice: song.request.voice, duration: song.request.duration, language: song.request.language,
      mix: requestMix(song.request), phrases: song.request.phrases || [],
      avoid: song.lyricsOptions.map((o) => o.title).filter(Boolean).slice(-5),
    };
  }

  // opts.slug : notebook (défaut : celui de la création) ; opts.guard : garde-fou de quota complet au lancement
  // (1,25 × reste + 2 h de réserve) ; opts.needS : durée prévue de cette session pour le garde-fou (sinon le reste
  // du clip) ; opts.createdAt : place dans la file (une phase 2 ou une suite garde la place du clip).
  async enqueue(kind, creation, params, kernelSources = [], opts = {}) {
    // Paroles sur CPU (LYRICS_CPU = "1", D20) et musique sur CPU (SONG_CPU, D21) : session Kaggle sans GPU, qui
    // démarre sans attendre une T4 (B5). Fixé à la demande : changer le réglage ne déplace pas une demande déjà en file.
    // Le notebook de la chanson voit seul qu'il n'a pas de GPU (song.py) : mêmes paramètres.
    const variant = params.duration || creation.duration || creation.request?.duration || 'standard';
    const gpu = !(kind === 'lyrics' && this.lyricsOnCpu()) && !(kind === 'song' && this.songOnCpu(variant));
    if (!gpu && kind === 'lyrics') params = { ...params, engine: this.cpuLyricsEngine(params.language) };
    // Chanson sur CPU avec un autre LM d'ACE-Step (SONG_CPU_LM, nom connu de acestep_env.EXTRA_LMS ; vide : le 1.7B).
    const cpuLm = String(this.env.SONG_CPU_LM || '').trim();
    if (!gpu && kind === 'song' && cpuLm) params = { ...params, lm_model: cpuLm };
    const job = {
      id: newId(12), kind, target: creation.id, status: 'pending', createdAt: opts.createdAt || this.now(), startedAt: null, runningAt: null,
      finishedAt: null, slug: opts.slug || creation.kernel, version: null, params, kernelSources, attempts: 0, lastStatus: null, error: null, gpu,
      variant, guard: !!opts.guard,
      needS: opts.needS > 0 ? Math.round(opts.needS) : null,
    };
    if (kind === 'clip' && this.clipsReady()) await this.provisionalQuotaWait(job, creation);
    await this.store.put(`j:${job.id}`, job);
    const ids = await this.store.get(ACTIVE_INDEX);
    if (Array.isArray(ids)) await this.store.put(ACTIVE_INDEX, [...ids.filter((x) => x !== job.id), job.id]); // sinon reconstruit à la lecture
    creation.jobId = job.id;
    creation.updatedAt = this.now();
    if (kind === 'clip') {
      creation.kernels = uniq([...kernelsOf(creation), job.slug]);
      creation.phase = params.phase || null;
    }
    await this.store.put(`c:${creation.id}`, creation);
    return job;
  }

  async kernelCode(params, job = null) {
    const full = { ...params, ref: this.env.PIPELINE_REF || 'main', repo: this.env.PIPELINE_REPO || 'Jonathan8520/vocalia' };
    const base = this.env.PUBLIC_API_BASE || '';
    if (full.audio && full.audio.kind === 'url') {
      // Lien signé, créé au lancement : le notebook télécharge le MP3 importé depuis le Worker.
      full.audio = { ...full.audio, url: base + (await signMedia(this.env, full.audio.path, SOURCE_URL_TTL)) };
    }
    if (job && job.kind === 'song') {
      // Avancement et ordre d'arrêt d'une chanson (song.py) : valable le temps de la file d'attente de Kaggle et de
      // la session (coupée par Kaggle à pushTimeout : 50 min sur GPU, 3 h sur CPU), plus une heure de marge.
      const ttl = Math.round(pushTimeout(job) + QUEUE_MAX_MS / 1000 + 3600);
      full.progress_url = base + (await signMedia(this.env, `/api/progress/${job.id}`, ttl));
    }
    if (job && job.kind === 'clip' && params.contract) {
      // Avancement et ordre d'arrêt : valable le temps de la file d'attente et de la session.
      const ttl = Math.round((params.deadline_s || TIMEOUTS.clip) + KAGGLE_TIMEOUT_MARGIN_S + QUEUE_MAX_MS / 1000 + 3600);
      full.progress_url = base + (await signMedia(this.env, `/api/progress/${job.id}`, ttl));
      // Fichiers d'une session précédente (images de la phase 1, sortie partielle) : relais signé, en secours du
      // montage par kernelSources (obligatoire si la session précédente a fini en erreur).
      for (const key of ['images', 'resume']) {
        const r = full[key];
        if (r && r.kernel && r.version) full[key] = { ...r, url: base + (await signPart(this.env, params.id, r.kernel, r.version, SOURCE_URL_TTL)) };
      }
    }
    return BOOTSTRAP_TEMPLATE.replace('__JOB_B64__', b64encodeUtf8(JSON.stringify(full)));
  }

  weightSources(job) {
    const list = (key) => String(this.env[key] || '').split(',').map((s) => s.trim()).filter(Boolean);
    if (job.kind === 'lyrics' && !onGpu(job) && job.params && job.params.engine === 'gemma4-cpu') {
      // Sans cache Gemma (WEIGHTS_LYRICS_CPU_HE vide), le notebook télécharge les poids depuis Hugging Face.
      return list('WEIGHTS_LYRICS_CPU_HE');
    }
    if (job.kind === 'song' && !onGpu(job) && job.params && job.params.lm_model) {
      // Poids de ce LM en plus (WEIGHTS_SONG_CPU_LM) ; sans cache, le notebook le télécharge (révision épinglée).
      return uniq([...list('WEIGHTS_SONG'), ...list('WEIGHTS_SONG_CPU_LM')]);
    }
    if (job.kind !== 'clip') return list({ lyrics: onGpu(job) ? 'WEIGHTS_LYRICS' : 'WEIGHTS_LYRICS_CPU', song: 'WEIGHTS_SONG' }[job.kind]);
    const phase = job.params && job.params.phase;
    const own = phase === 1 ? list('WEIGHTS_CLIP1') : phase === 2 ? list('WEIGHTS_CLIP2') : [];
    return own.length ? own : list('WEIGHTS_CLIP');
  }

  // Appelé chaque minute (alarme du Durable Object) tant qu'un job est actif, et par le Cron Trigger.
  async tick() {
    const jobs = await this.activeJobs();
    const log = [];
    for (const j0 of jobs.filter((j) => j.status === 'running')) {
      if (this.now() - j0.startedAt < START_GRACE_MS) continue;
      let st;
      try {
        st = await this.kaggle.status(j0.slug);
      } catch (e) {
        log.push(`statut ${j0.id} : ${e.message}`);
        continue;
      }
      const now = this.now();
      // Relu après l'appel à Kaggle : une suppression ou un avancement a pu arriver pendant l'attente.
      const job = await this.store.get(`j:${j0.id}`);
      if (!job || job.status !== 'running') continue;
      let dirty = st.status !== job.lastStatus;
      job.lastStatus = st.status;
      if (!TERMINAL.includes(st.status) && job.readWait) {
        // Attente posée sur un statut final périmé (version précédente du même notebook) : le délai de lecture de
        // result.json doit repartir de la vraie fin de la session.
        delete job.readWait;
        dirty = true;
      }
      if (st.status === 'RUNNING' && !job.runningAt) {
        job.runningAt = now; // le délai et la durée mesurée partent du vrai démarrage, pas du lancement
        dirty = true;
      }
      if (dirty) await this.store.put(`j:${job.id}`, job);
      if (TERMINAL.includes(st.status)) {
        const r = await this.finish(job, st);
        log.push(r === 'later' ? `fin ${job.id} ${st.status} : résultat relu au prochain passage` : `fin ${job.id} ${st.status}`);
      } else if (job.runningAt) {
        const over = (now - job.runningAt) / 1000 - runLimitS(job);
        if (job.kind !== 'clip' ? over > RUN_GRACE_S : over > CLIP_OVERDUE_MAX_S) {
          await this.timeout(job, st);
          log.push(`délai dépassé ${job.id}`);
        } else if (job.kind === 'clip' && over > RUN_GRACE_S && !job.overdue) {
          // Échéance passée mais Kaggle dit encore « en cours » : on attend son statut final (il coupe à
          // deadline_s + 15 min) au lieu de conclure sur un result.json pas encore publié.
          job.overdue = now;
          await this.store.put(`j:${job.id}`, job);
          log.push(`en retard ${job.id}`);
        }
      } else if (now - job.startedAt > QUEUE_MAX_MS) {
        const h = Math.round((now - job.startedAt) / 360_000) / 10;
        await this.fail(job, MSG_NEVER_STARTED, `jamais démarré (${st.status} depuis ${h} h)`);
        log.push(`jamais démarré ${job.id}`);
      }
    }
    // Lancement des jobs en attente selon la capacité : deux files, GPU (Kaggle : 2 sessions GPU batch simultanées au
    // plus, MAX_RUNNING) et CPU (paroles, chansons de SONG_CPU ; MAX_RUNNING_CPU, dont MAX_RUNNING_SONG_CPU chansons au
    // plus), qui ne s'attendent pas l'une l'autre.
    const fresh = await this.activeJobs();
    let running = fresh.filter((j) => j.status === 'running');
    const max = this.capacity();
    const full = { gpu: false, cpu: false }; // file pleine pour ce passage (refus de Kaggle faute de place)
    const lane = (j) => (onGpu(j) ? 'gpu' : 'cpu');
    for (let job of fresh.filter((j) => j.status === 'pending')) {
      const l = lane(job);
      if (full[l] || running.filter((j) => lane(j) === l).length >= max[l]) continue;
      // Chansons sur CPU (SONG_CPU, ~30 à 80 min chacune) : jamais toute la file CPU, pour que des paroles partent
      // toujours sans attendre (D20).
      if (l === 'cpu' && job.kind === 'song' && running.filter(isCpuSong).length >= max.songCpu) continue;
      if (job.kind === 'clip') {
        if (!this.clipsReady() || running.some((j) => j.kind === 'clip')) continue;
        if (!job.params.contract) job = await this.upgradeClipJob(job); // demande enregistrée avant le contrat 2
        if (!(await this.quotaAllows(job))) {
          log.push(`quota insuffisant ${job.id}`);
          continue;
        }
      }
      if (running.some((j) => j.slug === job.slug)) continue; // un seul run à la fois par notebook
      // Relu juste avant le lancement : la création a pu être supprimée pendant le lancement du job précédent.
      const latest = await this.store.get(`j:${job.id}`);
      if (!latest || latest.status !== 'pending') continue;
      try {
        const r = await this.kaggle.push({
          slug: job.slug,
          title: job.slug.replace(/-/g, ' '),
          code: await this.kernelCode(job.params, job),
          gpu: onGpu(job),
          kernelSources: uniq([...this.weightSources(job), ...(job.kernelSources || [])]),
          timeoutSeconds: pushTimeout(job),
        });
        const cur = (await this.store.get(`j:${job.id}`)) || job;
        const canceled = cur.status === 'canceled'; // supprimée pendant le lancement : on suit la session pour l'arrêter
        Object.assign(cur, { status: 'running', startedAt: this.now(), runningAt: null, version: r.version, lastStatus: 'QUEUED', waitingCapacity: false, quotaWait: null, progress: null });
        if (canceled) {
          cur.stop = true;
          const trash = await this.store.get(`trash:${cur.target}`);
          if (trash) await this.store.put(`trash:${cur.target}`, { ...trash, waitJob: cur.id });
        }
        await this.store.put(`j:${cur.id}`, cur);
        // Une suppression suivie d'un /api/state pendant le lancement a pu retirer l'id de l'index : sans lui, ce job
        // ne serait plus jamais suivi (il resterait « running » et sa corbeille attendrait 14 h).
        const idx = await this.store.get(ACTIVE_INDEX);
        if (Array.isArray(idx) && !idx.includes(cur.id)) await this.store.put(ACTIVE_INDEX, [...idx, cur.id]);
        running = [...running, cur];
        log.push(`lancé ${cur.id} v${r.version}`);
      } catch (e) {
        const message = String((e && e.message) || e);
        const cur = (await this.store.get(`j:${job.id}`)) || job;
        if (isCapacityError(e)) {
          // Toutes les sessions GPU du compte sont prises (par exemple un banc d'essai lancé à la main) :
          // ce n'est pas un échec de la demande. Elle reste en file et repart au prochain passage.
          cur.waitingCapacity = true;
          cur.capacityAt = this.now();
          cur.error = message.slice(0, 500);
          await this.store.put(`j:${cur.id}`, cur);
          log.push(`machine occupée ${cur.id} : ${message}`);
          full[l] = true; // les demandes suivantes de cette file attendent aussi ; l'autre file continue
          continue;
        }
        cur.attempts = (cur.attempts || 0) + 1;
        cur.waitingCapacity = false;
        cur.error = message;
        if (cur.attempts >= 4) await this.fail(cur, 'Le service de calcul a refusé la demande.', message);
        else await this.store.put(`j:${cur.id}`, cur);
        log.push(`échec lancement ${cur.id} : ${message}`);
        // Cette file s'arrête pour ce passage (au plus un essai de lancement consommé par file et par passage, même
        // pendant une panne de Kaggle) ; l'autre file continue.
        full[l] = true;
        continue;
      }
    }
    await this.refreshQuota();
    await this.purgeTrash();
    await this.purgeJobs();
    return { active: (await this.activeJobs()).length, log };
  }

  // Garde-fou de quota (CLIP_PIPELINE 1.5, point 6) : un nouveau clip (ou « Réessayer ») ne part que si
  // quota restant − 1,25 × E ≥ 2 h (E : durée prévue de la session, needS, sinon reste estimé du clip), quota relu
  // juste avant. Une suite ou une phase 2 relancée automatiquement demande 1,25 × sa durée prévue, sans la réserve ;
  // la phase 2 lancée à la fin de la phase 1 (clip déjà accepté), 15 min. Sinon, le clip attend la remise à zéro.
  async quotaAllows(job) {
    const now = this.now();
    if (job.quotaWait && now < job.quotaWait.recheckAt) return false;
    let q = await this.store.get('meta:quota');
    if (!q || !(now - q.checkedAt < QUOTA_FRESH_MS)) q = await this.refreshQuota(true);
    const cur = (await this.store.get(`j:${job.id}`)) || job;
    if (cur.status !== 'pending') return false;
    const need = await this.quotaNeed(cur);
    const left = q && q.totalHours > 0 ? (q.totalHours - q.usedHours) * 3600 : Infinity; // quota inconnu : on ne bloque pas
    if (left >= need - 1) { // 1 s de tolérance : les heures de Kaggle sont des flottants
      if (cur.quotaWait) {
        cur.quotaWait = null;
        await this.store.put(`j:${cur.id}`, cur);
      }
      return true;
    }
    const resetAt = quotaResetAt(q, now);
    cur.quotaWait = { resetAt, recheckAt: Math.min(resetAt > now ? resetAt + 60_000 : Infinity, now + QUOTA_RECHECK_MS), leftS: Math.round(left), needS: Math.round(need) };
    await this.store.put(`j:${cur.id}`, cur);
    return false;
  }

  // Quota demandé par un job de clip (secondes), voir quotaAllows. c : la création, si elle est déjà en main.
  async quotaNeed(job, c = undefined) {
    if (!(job.guard || job.needS > 0)) return CONTINUE_MIN_QUOTA_S;
    let rest = job.needS > 0 ? job.needS : 0;
    if (!rest) {
      const cc = c === undefined ? await this.store.get(`c:${job.target}`) : c;
      rest = Math.max(600, clipSeconds(await this.estimates(), clipDurationS(job.params)) - ((cc && cc.runS) || 0));
    }
    return QUOTA_FACTOR * rest + (job.guard ? QUOTA_RESERVE_S : 0);
  }

  // Attente de quota provisoire, posée dès la demande d'après le dernier quota lu (aucun appel à Kaggle) : le site
  // annonce tout de suite « Ton clip partira samedi vers 1 h », comme la page de création venait de le dire, au lieu
  // d'une heure de fin fausse jusqu'au passage suivant. recheckAt = maintenant : ce passage relit le quota et décide.
  // Rien si le quota gardé date d'avant la dernière remise à zéro (il ne dit plus rien de la semaine en cours).
  async provisionalQuotaWait(job, creation) {
    const q = await this.store.get('meta:quota');
    const now = this.now();
    if (!q || !(q.totalHours > 0) || !Number.isFinite(q.checkedAt)) return;
    const given = q.refreshAt ? Date.parse(q.refreshAt) : NaN;
    if (Number.isFinite(given) ? !(given > now) : q.checkedAt < quotaResetAt(null, now) - 7 * 864e5) return;
    const left = Math.max(0, (q.totalHours - (Number(q.usedHours) || 0)) * 3600);
    const need = await this.quotaNeed(job, creation);
    if (left >= need - 1) return;
    job.quotaWait = { resetAt: quotaResetAt(q, now), recheckAt: now, leftS: Math.round(left), needS: Math.round(need), provisional: true };
  }

  // Demande de clip enregistrée avant le contrat 2 (gardée en file quand CLIPS_READY valait 0) :
  // paramètres reconstruits depuis la chanson, pour qu'elle parte avec les deux phases et toutes les clés.
  async upgradeClipJob(job) {
    const cur = (await this.store.get(`j:${job.id}`)) || job;
    const c = await this.store.get(`c:${cur.target}`);
    const song = c && (await this.store.get(`c:${c.songId}`));
    if (c && song && song.audio) {
      const { params, sources, slug } = await this.clipStart(song, c);
      Object.assign(cur, { params, kernelSources: sources, slug, guard: true });
      Object.assign(c, { kernels: uniq([...kernelsOf(c), slug]), phase: params.phase || null, runS: c.runS || 0 });
      await this.store.put(`c:${c.id}`, c);
    } else {
      // Création introuvable : jamais sans échéance (le notebook prendrait 41 400 s, sans la marge d'arrêt avant la
      // coupure de Kaggle, voir pushTimeout).
      const deadline = Number(cur.params.deadline_s) > 0 ? Number(cur.params.deadline_s) : clipDeadline(clipSeconds(await this.estimates(), clipDurationS(cur.params)));
      cur.params = { ...cur.params, contract: PARAMS_CONTRACT, deadline_s: Math.min(deadline, MAX_DEADLINE_S) };
    }
    await this.store.put(`j:${cur.id}`, cur);
    return cur;
  }

  // Session terminée (statut final de Kaggle). 'later' : result.json pas encore lisible, le job reste en cours et
  // sera relu au passage suivant (une erreur passagère de l'API ne doit jamais faire refaire des heures de calcul).
  async finish(job0, st) {
    let result = null;
    try {
      result = await this.kaggle.readJson(job0.slug, job0.version);
    } catch (e) {
      if (await this.readLater(job0, `lecture de result.json : ${(e && e.message) || e}`, READ_RETRY_MS)) return 'later';
    }
    if (!result && (await this.readLater(job0, 'result.json absent des sorties', OUTPUT_WAIT_MS))) return 'later';
    if (job0.kind === 'clip') return this.finishClip(job0, st, result);
    const job = (await this.store.get(`j:${job0.id}`)) || job0;
    if (job.status !== 'running') return;
    if (job.stop && !(result && result.ok)) {
      // Création supprimée pendant le calcul, notebook arrêté au début d'une étape (song.py, result.stopped) : ni
      // échec ni mesure, et ses paramètres (paroles) ne sont pas gardés, comme pour un clip supprimé.
      Object.assign(job, { status: 'canceled', finishedAt: this.now() });
      await this.store.put(`j:${job.id}`, lightJob(job));
      return;
    }
    if (!result || !result.ok) {
      const tech = (result && result.error) || st.failure || st.status;
      return this.fail(job, friendlyError(job.kind), tech);
    }
    const c = await this.store.get(`c:${job.target}`);
    job.status = 'done';
    job.finishedAt = this.now();
    // stopped : chanson sur CPU dont la seconde candidate a été tentée puis abandonnée (song.generate_until_pass,
    // meta.batches.stopped) ; sa durée n'est ni celle d'une candidate ni celle de deux (learn l'ignore).
    const stopped = !!(result.meta && result.meta.batches && result.meta.batches.stopped);
    job.result = { timings: result.timings, qa: summarizeQa(result.qa), ...(stopped ? { stopped: true } : {}) };
    await this.store.put(`j:${job.id}`, lightJob(job));
    await this.learn(job);
    if (!c) return; // supprimée entre-temps
    const m = result.meta || {};
    if (job.kind === 'lyrics') {
      const opt = { lyrics: m.lyrics || '', title: m.title || '', caption: m.caption || '', source: 'ia' };
      // Chanson en hébreu : traduction française des paroles, pour qu'elle comprenne ce qui est chanté.
      // translationKind : 'litterale' (faite après coup, vers par vers, D22) ou 'origine' (écrite avec les paroles,
      // qui embellit) ; le site ne dit « approximative » que pour la seconde.
      const translation = clampText(m.translation, 4000);
      const translationKind = translation ? (m.translation_kind === 'litterale' ? 'litterale' : 'origine') : '';
      if (translation) Object.assign(opt, { translation, translationKind });
      c.lyricsOptions = [...(c.lyricsOptions || []), opt].slice(-6);
      Object.assign(c, { lyrics: opt.lyrics, title: opt.title || c.title || titleFromLyrics(opt.lyrics), caption: opt.caption, translation, translationKind, lyricsSource: 'ia', lyricsTiming: null, status: 'lyrics_ready' });
    } else if (job.kind === 'song') {
      c.audio = { version: job.version, file: (result.outputs || {}).audio || 'chanson.mp3', durationS: m.duration_s || null, sizeBytes: (result.outputs || {}).size_bytes || null };
      c.qa = summarizeQa(result.qa);
      if (m.caption) c.caption = m.caption;
      // Horodatage des vers (Whisper) : seulement s'il porte sur les paroles affichées, sinon paroles fixes.
      c.lyricsTiming = job.params.lyrics === undefined || job.params.lyrics === c.lyrics ? sanitizeTiming(m.lyrics_timing, c.lyrics, m.duration_s) : null;
      c.status = 'ready';
    }
    c.error = null;
    c.updatedAt = this.now();
    await this.store.put(`c:${c.id}`, c);
  }

  // Lecture du résultat remise au passage suivant : vrai tant que `limitMs` ne s'est pas écoulé depuis le premier
  // essai (job.readWait.since). Faux ensuite : on conclut avec ce qu'on a (pas de résultat).
  async readLater(job0, why, limitMs) {
    const job = await this.store.get(`j:${job0.id}`);
    if (!job || job.status !== 'running') return false;
    const now = this.now();
    const since = (job.readWait && job.readWait.since) || now;
    if (now - since >= limitMs) return false;
    job.readWait = { since, n: ((job.readWait && job.readWait.n) || 0) + 1, why: String(why).slice(0, 300) };
    await this.store.put(`j:${job.id}`, job);
    return true;
  }

  // Fin d'une session de clip. Ordre des tests : partial AVANT ok (un ok: true avec partial: true n'est jamais
  // un clip prêt), puis échec, puis réussite (phase 1 : images clés et lancement de la phase 2 ; sinon vidéo).
  async finishClip(job0, st, result) {
    const phase = (job0.params && job0.params.phase) || null;
    const partial = !!(result && result.partial === true);
    const ok = !!(result && result.ok === true) && !partial;
    // Liste des images clés lue avant toute écriture (appel à Kaggle si le résultat ne la donne pas).
    const keys = ok && phase === 1 ? await this.keyFiles(job0, result) : null;
    const now = this.now();
    const job = (await this.store.get(`j:${job0.id}`)) || job0;
    if (job.status !== 'running') return;
    job.finishedAt = now;
    job.sessionS = Math.round(sessionSeconds(job, now));
    job.result = {
      timings: (result && result.timings) || null, qa: summarizeQa(result && result.qa), partial, done: countOf(result && result.done), todo: suiteTodo(result),
      clipError: clipErrorKind(result), meta: clipMeta(result && result.meta),
    };
    const c = await this.store.get(`c:${job.target}`);
    if (!c || job.stop) {
      job.status = 'canceled'; // clip supprimé : aucune suite, la corbeille peut effacer ses notebooks
      await this.store.put(`j:${job.id}`, lightJob(job));
      return;
    }
    // Temps consommé (quota) et travail utile : une session ratée sans rien de gardé ne compte plus dans le reste
    // une fois relancée (startClip, startPhase2 remettent runS au travail déjà acquis).
    c.spentS = Math.round((c.spentS || 0) + job.sessionS);
    c.runS = Math.round((c.runS || 0) + job.sessionS);
    c.updatedAt = now;
    if (partial) return this.clipPartial(job, st, result, c);
    if (!ok) return this.clipFailed(job, st, result, c);
    job.status = 'done';
    await this.store.put(`j:${job.id}`, lightJob(job));
    const m = result.meta || {};
    await this.keepTranscribed(c, m);
    if (phase === 1) {
      // Une suite de la phase 1 republie dans sa propre sortie tout ce qui était déjà fait (images clés,
      // clip/etat.json) et liste toutes les images dans outputs.keys : les images viennent de ce seul notebook.
      // shots : plans uniques du storyboard (meta.shots_unique), gardé pour savoir s'il manque des images clés
      // (relaunchClip).
      const known = Number.isInteger(m.shots_unique) && m.shots_unique > 0;
      c.images = { kernel: job.slug, version: job.version, files: keys, count: keys.length, ...(known ? { shots: m.shots_unique } : {}) };
      c.error = null;
      c.resume = null; // une reprise ne concerne plus la phase 1
      c.phase1S = c.runS;
      // Images clés manquantes (échéance de la phase 1, erreurs) : la phase 2 part de la plaque du lieu ou reprend
      // un plan voisin ; le site ne montre que les images faites. Le temps qu'il aurait fallu compte dans l'appris.
      const shots = known ? m.shots_unique : keys.length;
      await this.learnPhase1(job.sessionS, clipDurationS(job.params), Math.max(0, shots - keys.length));
      await this.startPhase2(c, job, { guard: false }); // sans attendre la mère (v1) ; enregistre le clip
      return;
    }
    const o = result.outputs || {};
    const k = m.karaoke && typeof m.karaoke === 'object' ? { enabled: !!m.karaoke.enabled, reason: clampText(m.karaoke.reason, 80) } : null;
    c.video = {
      kernel: job.slug, version: job.version, file: safeOutputName(o.video) ? o.video : 'clip.mp4', plain: safeOutputName(o.video_plain) ? o.video_plain : null,
      poster: safeOutputName(o.poster) ? o.poster : null, durationS: m.duration_s || null, sizeBytes: o.size_bytes || null, karaoke: k,
    };
    c.kernel = job.slug; // le relais /api/media lit la vidéo dans le notebook qui l'a produite
    c.qa = summarizeQa(result.qa);
    Object.assign(c, { status: 'ready', error: null, resume: null });
    await this.store.put(`c:${c.id}`, c);
    await this.learnClip(job, c, m);
  }

  async clipPartial(job, st, result, c) {
    job.status = 'partial';
    job.error = result.error ? String(result.error).slice(0, 1500) : null;
    await this.store.put(`j:${job.id}`, job);
    // Au moins un plan sauvegardé (le notebook n'écrit partial que dans ce cas ; done: [] dit le contraire).
    const resumable = !(Array.isArray(result.done) && result.done.length === 0);
    if (resumable) c.resume = { kernel: job.slug, version: job.version, phase: job.params.phase || null, mounted: st.status === 'COMPLETE', jobId: job.id };
    if (resumable && (c.autoSuites || 0) < MAX_AUTO_SUITES && (c.suites || 0) < MAX_SUITES) {
      c.autoSuites = (c.autoSuites || 0) + 1;
      await this.startSuite(c, job, { guard: false });
      return;
    }
    Object.assign(c, { status: 'error', error: clipErrorMessage(c) });
    await this.store.put(`c:${c.id}`, c);
  }

  // Échec sans sortie partielle. Une seule nouvelle tentative automatique (autoRetries), dans trois cas :
  // - erreur passagère (isTransient : session tuée, mémoire épuisée) ;
  // - échec définitif de clip.py après des plans sauvegardés (ClipError : « trop de plans ratés » ou contrôles
  //   finaux ; result.done non vide, partial: false ; la sorte est notée dans clip/etat.json, clip_error) : une
  //   SUITE depuis cette session (params.resume), jamais un nouveau départ : clip.py refait les plans ratés ou en
  //   repli avec d'autres graines, ou remonte prudemment le clip ; graine de base inchangée ;
  // - phase 1 arrêtée par son échéance avant la première image clé : la durée de la phase 1 est apprise (borne
  //   basse) et la phase 1 repart avec une échéance plus longue.
  // « Réessayer » suit le même chemin (relaunchClip) : suite s'il reste une session à reprendre (c.resume).
  async clipFailed(job, st, result, c) {
    const tech = (result && result.error) || st.failure || st.status;
    job.status = 'error';
    job.error = String(tech || '').slice(0, 1500);
    await this.store.put(`j:${job.id}`, job);
    const saved = !!(result && Array.isArray(result.done) && result.done.length > 0);
    if (saved) {
      c.resume = { kernel: job.slug, version: job.version, phase: job.params.phase || null, mounted: st.status === 'COMPLETE', jobId: job.id };
    }
    const resumable = saved && isClipError(result) && (c.suites || 0) < MAX_SUITES;
    const late = isPhase1Late(job, result);
    if (late) {
      const D = clipDurationS(job.params);
      await this.learnPhase1(job.sessionS, D, clipShots(await this.estimates(), D));
    }
    if ((isTransient(st, result) || resumable || late) && (c.autoRetries || 0) < MAX_AUTO_RETRIES) {
      c.autoRetries = (c.autoRetries || 0) + 1; // une seule nouvelle tentative automatique
      try {
        await this.relaunchClip(c, job, { auto: true });
        return;
      } catch (e) {
        console.warn(`nouvelle tentative ${c.id} : ${e.message}`);
      }
    }
    Object.assign(c, { status: 'error', error: clipErrorMessage(c) });
    await this.store.put(`c:${c.id}`, c);
  }

  // Délai dépassé (compté depuis runningAt). Pour un clip, seulement si Kaggle n'a donné aucun statut final 30 min
  // après sa propre coupure (deadline_s + 15 min) : session bloquée. Il garde de quoi reprendre si son result.json
  // (lisible ou non tant que la version n'est pas finie) est partiel.
  async timeout(job, st) {
    if (job.kind !== 'clip') return this.fail(job, 'La génération a pris trop de temps.', `délai dépassé (${st.status})`);
    let result = null;
    try {
      result = await this.kaggle.readJson(job.slug, job.version);
    } catch {
      result = null;
    }
    const cur = await this.store.get(`j:${job.id}`);
    if (!cur || cur.status !== 'running') return;
    const c = await this.store.get(`c:${cur.target}`);
    cur.sessionS = Math.round(sessionSeconds(cur, this.now()));
    cur.result = {
      timings: (result && result.timings) || null, qa: null, partial: !!(result && result.partial === true), done: countOf(result && result.done), todo: suiteTodo(result),
      clipError: clipErrorKind(result), meta: clipMeta(result && result.meta),
    };
    if (c && !cur.stop) {
      c.spentS = Math.round((c.spentS || 0) + cur.sessionS);
      c.runS = Math.round((c.runS || 0) + cur.sessionS);
      if (result && result.partial === true && !(Array.isArray(result.done) && result.done.length === 0)) {
        c.resume = { kernel: cur.slug, version: cur.version, phase: cur.params.phase || null, mounted: false, jobId: cur.id };
      }
      await this.store.put(`c:${c.id}`, c);
    }
    if (cur.sessionId) {
      try {
        await this.kaggle.cancelSession(cur.sessionId);
      } catch (e) {
        console.warn(`arrêt de la session ${cur.sessionId} : ${e.message}`);
      }
    }
    return this.fail(cur, c ? clipErrorMessage(c, MSG_CLIP_LATE) : MSG_CLIP_LATE, `délai dépassé (${st.status})`);
  }

  // Images clés de la phase 1 : outputs.keys du résultat (aperçus JPEG clip/cles/apercu_NNN.jpg, parfois moins que
  // de plans : images manquantes à l'échéance ou après des erreurs), sinon les fichiers de la sortie, un par plan
  // dessiné, l'aperçu de préférence à l'image clé PNG (~1,5 Mo sur un téléphone).
  async keyFiles(job, result) {
    const listed = result.outputs && Array.isArray(result.outputs.keys) ? result.outputs.keys.filter(safeOutputName) : null;
    let files = listed;
    if (!files) {
      try {
        const byShot = new Map();
        for (const name of (await this.kaggle.outputs(job.slug, job.version)).map((f) => f.fileName)) {
          const m = KEY_FILE.exec(name);
          if (!m || !safeOutputName(name)) continue;
          const n = parseInt(m[3], 10);
          const preview = m[2] === 'apercu';
          const had = byShot.get(n);
          if (!had || (preview && !had.preview)) byShot.set(n, { name, preview });
        }
        files = [...byShot.entries()].sort((a, b) => a[0] - b[0]).map(([, f]) => f.name);
      } catch {
        files = [];
      }
    }
    return files.slice(0, 200);
  }

  // Chanson importée : les paroles reconnues pendant le clip (phase 1 ou notebook unique) sont gardées sur la chanson.
  async keepTranscribed(clip, m) {
    const text = clampText(m.lyrics_transcribed, 4000);
    if (!text) return;
    const song = await this.store.get(`c:${clip.songId}`);
    if (!song || song.lyrics) return;
    song.lyrics = text;
    song.lyricsSource = 'reconnues';
    // Horodatages des vers reconnus. Durée : la plus longue connue (mesurée par le navigateur à l'import, ou clip).
    const dur = Math.max(Number(song.audio && song.audio.durationS) || 0, Number(m.song_duration_s ?? m.duration_s) || 0);
    song.lyricsTiming = sanitizeTiming(m.lyrics_timing, song.lyrics, dur || null);
    song.updatedAt = this.now(); // sinon la page de la chanson ne se rafraîchit pas
    await this.store.put(`c:${song.id}`, song);
  }

  async fail(job, friendly, technical) {
    job.status = 'error';
    job.finishedAt = this.now();
    job.error = String(technical || '').slice(0, 1500);
    await this.store.put(`j:${job.id}`, job);
    const c = await this.store.get(`c:${job.target}`);
    if (!c) return;
    c.status = job.kind === 'lyrics' && c.lyrics ? 'lyrics_ready' : 'error';
    c.error = friendly;
    c.updatedAt = this.now();
    await this.store.put(`c:${c.id}`, c);
  }

  // Moyenne glissante des durées mesurées (paroles, chansons : depuis le lancement, file comprise).
  async learn(job) {
    if (!job.startedAt || !job.finishedAt || job.kind === 'clip') return;
    const key = estimateKey(job);
    const est = (await this.store.get('meta:estimates')) || {};
    // Mesuré depuis le vrai démarrage (runningAt) : l'attente dans la file de Kaggle n'est pas du calcul. Sans
    // runningAt (session finie entre deux passages), depuis le lancement.
    let measured = job.runningAt
      ? (job.finishedAt - job.runningAt) / 1000 + START_OVERHEAD_S
      : (job.finishedAt - job.startedAt) / 1000 + 30;
    // Chanson sur CPU faite en plusieurs candidates (la première a échoué aux contrôles) : ramenée à une seule, pour
    // que l'estimation reste celle d'une réussite du premier coup (expectedRunS y ajoute la seconde au besoin).
    // Seconde candidate tentée puis abandonnée (stopped) : durée ni d'une ni de deux candidates, pas apprise.
    if (isCpuSong(job) && job.result && job.result.stopped) return;
    const n = isCpuSong(job) ? Number(job.result && job.result.qa && job.result.qa.candidates) || 1 : 1;
    if (n > 1) measured /= 1 + (cpuSongSecond(job) - 1) * (n - 1);
    const prev = est[key] || DEFAULT_ESTIMATES[key] || measured;
    est[key] = Math.round(prev * 0.6 + measured * 0.4);
    await this.store.put('meta:estimates', est);
  }

  // Clip terminé : somme des sessions (phase 1, phase 2, suites), chacune mesurée depuis son runningAt.
  // Formule de départ (clip:minute) et modèle mesuré (clip:base, clip:par_plan, clip:post) depuis meta.timings_model.
  // Première mesure : prise telle quelle ; ensuite moyenne glissante 0,6 / 0,4. Le rythme par plan est rangé avec
  // l'ordonnancement qui l'a mesuré (measuredSchedule) ; un clip qui a basculé d'« experts » à « independent » en
  // cours de route ne l'apprend pas (mélange des deux).
  async learnClip(job, c, m) {
    const est = (await this.store.get('meta:estimates')) || {};
    const minutes = Math.max(0.5, clipDurationS(job.params) / 60);
    const total = c.runS || 0;
    if (total > 60) {
      const base = pos(est['clip:base'], DEFAULT_ESTIMATES['clip:base']);
      const perMinute = Math.max(600, (total - base) / minutes);
      est['clip:minute'] = Math.round(pos(est['clip:minute'], DEFAULT_ESTIMATES['clip:minute']) * 0.6 + perMinute * 0.4);
    }
    const tm = cleanTimingsModel(m.timings_model);
    if (tm) {
      const avg = (key, v) => {
        est[key] = Math.round(typeof est[key] === 'number' ? est[key] * 0.6 + v * 0.4 : v);
      };
      avg('clip:base', tm.fixe_s);
      const schedule = measuredSchedule(m, job);
      if (schedule) {
        avg(rateKey(schedule), tm.par_plan_s);
        est[rateCountKey(schedule)] = (Number(est[rateCountKey(schedule)]) || 0) + 1;
      }
      avg('clip:post', tm.post_s / minutes);
      est['clip:mesures'] = (Number(est['clip:mesures']) || 0) + 1;
    }
    await this.store.put('meta:estimates', est);
  }

  // Durée d'une phase 1 ramenée à une chanson de 3 min ('clip:phase1', voir clipPhase1Seconds) : session mesurée,
  // plus le temps des images clés qui manquent (missing), qu'elle aurait dû prendre. Une phase 1 arrêtée par son
  // échéance (toutes les images manquent) donne ainsi une borne basse : la suivante a une échéance plus longue.
  async learnPhase1(sessionS, durationS = 180, missing = 0) {
    if (!(sessionS > 60 && sessionS < MAX_DEADLINE_S)) return;
    const merged = await this.estimates();
    const D = Number(durationS) > 0 ? Number(durationS) : 180;
    const measured = sessionS + P1_PER_KEY_S * Math.max(0, Math.round(Number(missing) || 0));
    const ref = Math.min(MAX_DEADLINE_S, (measured * phase1Model(merged, P1_REF_S)) / phase1Model(merged, D));
    const est = (await this.store.get('meta:estimates')) || {};
    est['clip:phase1'] = Math.round(typeof est['clip:phase1'] === 'number' ? est['clip:phase1'] * 0.6 + ref * 0.4 : ref);
    await this.store.put('meta:estimates', est);
  }

  async refreshQuota(force = false) {
    const q = await this.store.get('meta:quota');
    if (!force && q && this.now() - q.checkedAt < 30 * 60_000) return q;
    try {
      const fresh = { ...(await this.kaggle.quota()), checkedAt: this.now() };
      await this.store.put('meta:quota', fresh);
      return fresh;
    } catch (e) {
      console.warn(`quota Kaggle : ${e.message}`);
      return q;
    }
  }

  // Jobs terminés depuis plus de 30 jours : supprimés, une fois par jour au plus (200 par passage), sauf ceux
  // qu'une création désigne encore (jobId : « Réessayer » ; resume.jobId : suite à lancer).
  async purgeJobs() {
    const now = this.now();
    const last = await this.store.get('meta:jobsPurgedAt');
    if (typeof last === 'number' && now - last < JOB_PURGE_EVERY_MS) return 0;
    await this.store.put('meta:jobsPurgedAt', now);
    const keep = new Set();
    for (const c of await this.creations()) {
      if (c.jobId) keep.add(c.jobId);
      if (c.resume && c.resume.jobId) keep.add(c.resume.jobId);
    }
    const listed = await this.store.list('j:');
    // Resynchronise l'index des jobs actifs (une fois par jour) : un job en attente ou en cours absent de l'index
    // (écrit par une autre version du Worker, ou retiré par une course) ne serait sinon plus jamais lancé ni suivi.
    const idx = await this.store.get(ACTIVE_INDEX);
    if (Array.isArray(idx)) {
      const missing = [...listed.values()].filter((j) => j && isActive(j) && !idx.includes(j.id)).map((j) => j.id);
      if (missing.length) await this.store.put(ACTIVE_INDEX, [...idx, ...missing]);
    }
    let n = 0;
    for (const [key, j] of listed) {
      if (n >= 200) break;
      if (!j || isActive(j) || keep.has(j.id)) continue;
      const end = j.finishedAt || j.startedAt || j.createdAt || 0;
      if (now - end < JOB_KEEP_MS) continue;
      await this.store.delete(key);
      n += 1;
    }
    return n;
  }

  // Supprime les notebooks Kaggle des créations effacées (trois opérations par passage au plus). Une création
  // effacée pendant son calcul attend la fin de sa session (waitJob), 14 h au plus.
  async purgeTrash() {
    const trash = await this.store.list('trash:');
    let ops = 0;
    for (const [key, raw] of trash) {
      if (ops >= 3) break;
      const item = { ...raw, kernels: raw.kernels || (raw.kernel ? [raw.kernel] : []) };
      delete item.kernel;
      if (item.waitJob && this.now() - item.at < TRASH_WAIT_MAX_MS) {
        const j = await this.store.get(`j:${item.waitJob}`);
        if (j && (j.status === 'running' || j.status === 'pending')) continue;
      }
      try {
        if (item.file && this.files) {
          ops += 1;
          await this.files.remove(item.file);
        }
        item.file = null;
        while (item.kernels.length && ops < 3) {
          ops += 1;
          try {
            await this.kaggle.remove(item.kernels[0]);
          } catch (e) {
            if (e.status !== 404) throw e;
          }
          item.kernels.shift();
        }
      } catch {
        // on réessaiera au prochain passage
      }
      if (!item.file && !item.kernels.length) await this.store.delete(key);
      else await this.store.put(key, item);
    }
  }
}

// ---------- clips : petites fonctions ----------
export const clipSlug = (id) => `vocalia-v-${id}`;
const clipDurationS = (params) => (params && Number(params.songDurationS)) || (params && params.duration === 'courte' ? 60 : 180);
const audioSources = (params) => (params.audio && params.audio.kind === 'kernel' && params.audio.kernel ? [params.audio.kernel] : []);
const uniq = (list) => [...new Set(list.filter(Boolean))];
const countOf = (v) => (Array.isArray(v) ? v.length : Number.isInteger(v) && v >= 0 ? v : null);
const timeoutKey = (job) => (job.kind !== 'clip' && !onGpu(job) ? `${job.kind}:cpu` : job.kind);
const runLimitS = (job) => (job.kind === 'clip' ? Number(job.params && job.params.deadline_s) || TIMEOUTS.clip : TIMEOUTS[timeoutKey(job)]);
const pushTimeout = (job) => (job.kind === 'clip' ? Math.min(TIMEOUTS.clip, runLimitS(job) + KAGGLE_TIMEOUT_MARGIN_S) : TIMEOUTS[timeoutKey(job)]);
const sessionSeconds = (job, now) => Math.max(0, (now - (job.runningAt || job.startedAt || now)) / 1000);
const isActive = (j) => j.status === 'pending' || j.status === 'running';
// 'running' : la session tourne (ou vient de finir, résultat en lecture) ; 'waiting' : lancée, pas encore démarrée
// par Kaggle, ou refusée faute de place ; null : en file chez nous.
// Machines occupées, affiché « En attente d'une machine · Bientôt » sans compte à rebours : Kaggle a refusé le lancement
// faute de place, ou l'a accepté mais ne l'a pas démarré depuis plus de 3 min (file de Kaggle, jusqu'à 4 h mesurées).
const QUEUED_SHOWN_MS = 180_000;
const machinesBusy = (j, now) => (j.status === 'pending' && !!j.waitingCapacity)
  || (j.status === 'running' && !j.runningAt && j.lastStatus === 'QUEUED' && !!j.startedAt && now - j.startedAt > QUEUED_SHOWN_MS);
const machineOf = (j) => (j.status === 'running' ? (j.lastStatus === 'RUNNING' || TERMINAL.includes(j.lastStatus) ? 'running' : 'waiting') : j.status === 'pending' && j.waitingCapacity ? 'waiting' : null);

// Job terminé (réussi ou annulé) : ses paramètres complets (paroles, descriptions, horodatages) ne servent plus.
// Seuls les jobs en erreur ou partiels les gardent (« Réessayer », suite).
function lightJob(job) {
  const p = job.params || {};
  return { ...job, params: { type: p.type || job.kind, phase: p.phase ?? null, contract: p.contract ?? null, deadline_s: p.deadline_s ?? null }, progress: null };
}

// Message d'un clip en erreur : « ce qui est déjà fait sera gardé » seulement si « Réessayer » reprendra vraiment
// (une session à reprendre et le plafond de suites pas atteint).
function clipErrorMessage(c, fallback = null) {
  return c.resume && (c.suites || 0) < MAX_SUITES ? MSG_CLIP_PARTIAL : fallback || friendlyError('clip');
}

// Ordonnancement de l'animation choisi par Jonathan (variable CLIP_SCHEDULE, une fois le banc M3 fait) ; null sinon.
const SCHEDULES = ['independent', 'experts'];
function clipSchedule(env) {
  return oneOf(String((env && env.CLIP_SCHEDULE) || '').trim(), SCHEDULES, null);
}

// Ordonnancement qui a mesuré le rythme d'un clip terminé : meta.schedule de clip.py (« independent », « experts »,
// ou « experts->independent » après une bascule : null, mesure mêlée), sinon celui envoyé (params.schedule), sinon
// « independent », le défaut de clip.py.
function measuredSchedule(m, job) {
  const s = m && typeof m.schedule === 'string' ? m.schedule.trim() : '';
  if (s) return SCHEDULES.includes(s) ? s : null;
  const sent = job && job.params ? job.params.schedule : null;
  return SCHEDULES.includes(sent) ? sent : 'independent';
}

// Tous les notebooks d'une création (clip : phase 1, phase 2, suites ; anciennes créations : kernel seul).
export function kernelsOf(c) {
  if (c && Array.isArray(c.kernels) && c.kernels.length) return uniq([...c.kernels, c.kernel]);
  return c && c.kernel ? [c.kernel] : [];
}

// Graine de base du clip (entier positif) : nouvelle à chaque nouveau départ, gardée par une suite.
export function newSeed() {
  return (crypto.getRandomValues(new Uint32Array(1))[0] % 2_000_000_000) + 1;
}

// Nom de fichier de sortie Kaggle sûr (chemin relatif, sans « .. ») : clip.mp4, clip/cles/cle_000.png…
export function safeOutputName(f) {
  return typeof f === 'string' && /^[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}$/.test(f) && !f.includes('..') && !f.includes('//');
}
const KEY_FILE = /(^|\/)(cle|apercu)_(\d{3,4})\.(png|jpe?g|webp)$/;

// Erreur passagère (une nouvelle tentative automatique) : session tuée sans result.json lisible, session tuée
// avec seulement un résultat intermédiaire (clip.py réécrit result.json à chaque étape avec ok: false, error: null,
// sans partial : noyau tué faute de RAM, session coupée par Kaggle), mémoire épuisée. Les échecs définitifs de
// clip.py (ClipError) n'en sont pas : ils sont repris par une suite (isClipError, clipFailed).
function isTransient(st, result) {
  if (!result) return st.status === 'ERROR' || st.status === 'CANCEL_ACKNOWLEDGED';
  if (st.status !== 'COMPLETE' && result.ok !== true && result.partial !== true && !result.error) return true;
  return /out of memory|outofmemory|mémoire épuisée|memoire epuisee|CUDA error|RemoteDisconnected|ConnectionResetError/i.test(String(result.error || ''));
}

// Échec définitif de clip.py (ClipError) : sa sorte, « fallback » (trop de plans ratés) ou « final » (contrôles
// finaux), lue dans result.clip_error {kind} (écrit par hard_failure), sinon dans « ClipError: … » de result.error
// (Job.run) ; null si ce n'en est pas un. Sorte inconnue : « fallback », la plus prudente pour une suite.
function clipErrorKind(result) {
  if (!result) return null;
  const ce = result.clip_error;
  if (ce && typeof ce === 'object' && ['fallback', 'final'].includes(ce.kind)) return ce.kind;
  const err = String(result.error || '');
  if (!/^ClipError\b/.test(err)) return null;
  return /contrôles finaux/.test(err) ? 'final' : 'fallback';
}
const isClipError = (result) => clipErrorKind(result) !== null;

// Plans qu'une suite de cette session animera (job.result.todo : échéance et quota de la suite, startSuite). Après
// « trop de plans ratés », la suite refait aussi tous les plans en repli (adopt_previous de clip.py : reprises d'un
// voisin annulées, plans faits en secours refaits), absents de todo_ns() : clip.py les met dans result.todo quand il
// écrit result.clip_error. Sortie sans clip_error : on ajoute le nombre de plans en repli (meta.shots_fallback, sinon
// celui du message « trop de plans ratés (N sur M) »), un majorant.
function suiteTodo(result) {
  const todo = countOf(result && result.todo);
  if (todo === null || clipErrorKind(result) !== 'fallback') return todo;
  if (result.clip_error && typeof result.clip_error === 'object') return todo;
  const fb = result.meta && Number.isInteger(result.meta.shots_fallback) && result.meta.shots_fallback >= 0 ? result.meta.shots_fallback : 0;
  const m = /trop de plans ratés \((\d{1,5}) sur/.exec(String(result.error || ''));
  return todo + Math.max(fb, m ? Number(m[1]) : 0);
}

// Phase 2 en échec « trop de plans ratés » (ClipError « fallback ») sans aucun plan fait, sur des images clés
// incomplètes (c.images.shots connu et plus grand que c.images.count) : les images manquantes en sont la cause probable.
// Sorte lue sur job.result.clipError, sinon sur le message gardé (job.error).
function missingKeysFailure(c, failed) {
  const r = failed && failed.result;
  const im = c && c.images;
  const kind = r && r.clipError ? r.clipError : clipErrorKind({ error: failed && failed.error });
  return !!(r && kind === 'fallback' && !(r.done > 0) && im && Number.isInteger(im.shots) && Number.isInteger(im.count) && im.count < im.shots);
}

// Phase 1 arrêtée par son échéance avant la première image clé (clip.py : « échéance de la session atteinte avant la
// première image clé ») : échéance trop courte pour cette chanson, pas une erreur de contenu.
function isPhase1Late(job, result) {
  return !!(job.params && job.params.phase === 1 && result && /échéance de la session atteinte/i.test(String(result.error || '')));
}

// Étapes envoyées par chaque sorte de notebook. Chanson (song.py, common.Progress) : début de la musique d'une
// candidate (done = son numéro à partir de 1, total = nombre maximal de candidates prévu), de ses contrôles (mêmes
// nombres), des paroles synchronisées, de l'encodage MP3.
export const SONG_STEPS = ['musique', 'controles', 'synchro', 'encodage'];
const STEPS = {
  clip: ['demarrage', 'analyse', 'storyboard', 'images', 'animation', 'montage', 'controles'],
  song: SONG_STEPS,
};
const PROGRESS_KINDS = Object.keys(STEPS);
// Corps du POST d'avancement : {phase, step, done, total, rate_s, eta_s} comme clip.py ({step, done, total} pour une
// chanson), plus kaggle_session_id facultatif (alias du document de conception : k = done, N = total, rythme =
// rate_s). Aucun contenu, seulement des nombres et une étape connue de cette sorte de job (kind). kaggle_session_id
// (clip seulement) : identifiant entier de la session Kaggle (CancelKernelSession), À VÉRIFIER (aucune API connue ne le
// donne) ; à ne pas confondre avec session_id de clip.py (identifiant interne hexadécimal écrit dans etat.json), qui
// est ignoré ici.
export function cleanProgress(body, now, kind = 'clip') {
  if (!body || typeof body !== 'object') return null;
  const int = (v, lo, hi) => (Number.isInteger(v) && v >= lo && v <= hi ? v : null);
  const real = (v, lo, hi) => (typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi ? Math.round(v) : null);
  const total = int(body.total ?? body.N, 1, 2000);
  let done = int(body.done ?? body.k, 0, 2000);
  if (done !== null && total !== null && done > total) done = total;
  const sid = body.kaggle_session_id;
  return {
    phase: body.phase === 1 || body.phase === 2 ? body.phase : null,
    step: oneOf(body.step, STEPS[kind] || [], null),
    done, total,
    rateS: real(body.rate_s ?? body.rythme, 0, 36_000),
    etaS: real(body.eta_s, 0, 43_200),
    at: now,
    sessionId: kind === 'clip' && Number.isSafeInteger(sid) && sid > 0 ? sid : null, // clip seulement (progress)
  };
}

// Résumé de result.meta d'un clip gardé sur le job (job.result.meta), pour Jonathan et les mesures : seulement des
// nombres et des codes, jamais de contenu (pas de paroles, de prompts ni de chronologie). shot_times : durées par
// étape (image clé, étages Wan, post-traitement), nombre et médiane (la liste complète reste sur Kaggle) ;
// montage.timings : durées d'encodage par version ; output : fichiers et octets de la sortie ; timings_model : le
// modèle appris (learnClip) ; language : langue chantée, null pour un import instrumental (R25) ; karaoké : actif
// ou sa raison. Le rythme par plan est appris de timings_model (débit sur toutes les sessions) et non de
// shot_times, qui donne la durée d'un plan sur un GPU, pas le débit des deux T4 ensemble.
const META_KEY = /^[a-z][a-z0-9_]{0,23}$/;
export function clipMeta(m) {
  if (!m || typeof m !== 'object') return null;
  const num = (v, max = 1e12) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= max ? Math.round(v * 10) / 10 : null);
  const int = (v) => (Number.isInteger(v) && v >= 0 && v <= 100_000 ? v : null);
  const out = { language: typeof m.language === 'string' && /^[a-z]{2,3}$/.test(m.language) ? m.language : null };
  for (const k of ['phase', 'shots_unique', 'shots_reused', 'shots_fallback', 'segments']) if (int(m[k]) !== null) out[k] = m[k];
  if (m.shot_times && typeof m.shot_times === 'object') {
    const st = {};
    for (const [k, v] of Object.entries(m.shot_times).slice(0, 12)) {
      if (!META_KEY.test(k) || !v || typeof v !== 'object' || int(v.n) === null || num(v.median_s) === null) continue;
      st[k] = { n: v.n, median_s: num(v.median_s) };
    }
    out.shot_times = st;
  }
  const mt = m.montage && typeof m.montage === 'object' && m.montage.timings && typeof m.montage.timings === 'object' ? m.montage.timings : null;
  if (mt) {
    const t = {};
    for (const [k, v] of Object.entries(mt).slice(0, 12)) if (META_KEY.test(k) && num(v) !== null) t[k] = num(v);
    out.montage = { timings: t };
  }
  if (m.output && typeof m.output === 'object' && int(m.output.files) !== null && num(m.output.bytes, 1e13) !== null) {
    out.output = { files: m.output.files, bytes: Math.round(m.output.bytes) };
  }
  const tm = cleanTimingsModel(m.timings_model);
  if (tm) out.timings_model = { ...tm, ...(int(m.timings_model.plans_uniques) !== null ? { plans_uniques: m.timings_model.plans_uniques } : {}) };
  if (m.karaoke && typeof m.karaoke === 'object') out.karaoke = { enabled: !!m.karaoke.enabled, reason: clampText(m.karaoke.reason, 80) };
  return out;
}

function cleanTimingsModel(tm) {
  if (!tm || typeof tm !== 'object') return null;
  const ok = (v, lo, hi) => typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi;
  if (!ok(tm.fixe_s, 60, 6 * 3600) || !ok(tm.par_plan_s, 10, 3600) || !ok(tm.post_s, 0, 6 * 3600)) return null;
  return { fixe_s: tm.fixe_s, par_plan_s: tm.par_plan_s, post_s: tm.post_s };
}

// Ligne de la file pour un job de clip : reste du clip (toutes sessions) plafonné à l'échéance ; devant lui,
// seulement le reste du clip en cours et les clips en attente (les chansons tournent à côté).
// Avancement du notebook : son heure de fin (eta_s) sert tant qu'elle est crédible ; dépassée de 10 min, ou
// silence de plus de 20 min (montage : 1,5 × sa durée prévue), elle est ignorée et le clip passe « en retard ».
// Montage et contrôles (aucune heure envoyée) : au moins leur durée prévue depuis le début de l'étape.
// Job d'un clip supprimé qui s'arrête (stop) : 15 min au plus devant le clip suivant, marqué stopping.
function clipEntry(j, c, est, now, aheadClips) {
  const D = clipDurationS(j.params);
  const total = clipSeconds(est, D);
  const phase = (j.params && j.params.phase) || null;
  const done = (c && c.runS) || 0;
  const rest = j.needS > 0 ? j.needS : Math.max(600, total - done);
  const waitingCapacity = machinesBusy(j, now);
  const quotaWait = j.status === 'pending' && !!j.quotaWait;
  const stopping = !!j.stop;
  let remaining = null;
  let late = false;
  let progress = null;
  if (j.status === 'running') {
    const elapsed = j.runningAt ? Math.max(0, (now - j.runningAt) / 1000) : 0;
    const after = phase === 1 ? clipPhase2Seconds(est, D) : 0; // phase 2 encore à faire
    const postS = pos(est && est['clip:post'], DEFAULT_ESTIMATES['clip:post']) * Math.max(0.5, D / 60);
    const p = j.progress;
    if (p && !stopping) progress = { phase: p.phase, step: p.step, done: p.done, total: p.total, readyAt: p.etaS !== null && p.etaS !== undefined ? p.at + p.etaS * 1000 : null, at: p.at };
    const finishing = !!progress && (progress.step === 'montage' || progress.step === 'controles');
    const since = progress ? Math.max(0, (now - progress.at) / 1000) : Infinity;
    const fresh = since <= (finishing ? Math.max(STALE_PROGRESS_MS / 1000, 1.5 * postS + 600) : STALE_PROGRESS_MS / 1000);
    const staleEta = !!(progress && progress.readyAt && now > progress.readyAt + STALE_ETA_MS);
    if (fresh && progress.readyAt && !staleEta) remaining = Math.max(60, (progress.readyAt - now) / 1000) + after;
    else if (fresh && finishing) remaining = Math.max(60, (progress.step === 'montage' ? postS : Math.min(postS, 300)) - since) + after;
    else {
      late = staleEta || done + elapsed > total * 1.15;
      remaining = Math.max(late ? 300 : 60, rest - elapsed);
    }
    if (j.overdue) late = true; // échéance passée, Kaggle n'a pas encore rendu son statut final
    const cap = Math.max(60, runLimitS(j) + KAGGLE_TIMEOUT_MARGIN_S - elapsed) + (phase === 1 ? clipDeadline(after) : 0);
    remaining = Math.round(Math.max(late ? 300 : 60, Math.min(remaining, cap)));
    if (stopping) remaining = Math.min(remaining, CONTINUE_MIN_QUOTA_S);
  } else if (!quotaWait) remaining = Math.round(aheadClips + rest + 60);
  return {
    entry: {
      jobId: j.id, kind: j.kind, target: j.target, status: j.status, held: false, remainingSeconds: remaining, totalSeconds: total,
      startedAt: j.startedAt || null, machine: machineOf(j), waitingCapacity, late, phase, progress,
      quotaWait, startsAt: quotaWait ? j.quotaWait.resetAt : null, stopping,
    },
    add: j.status === 'running' || stopping ? remaining : rest,
  };
}

// Titre d'une chanson importée tiré du nom de fichier : sans extension, numéro de piste, « Artiste - »,
// tirets bas ni mention de plateforme (« (Official Video) »). « 99 Luftballons » garde son nombre. 80 unités au plus,
// sans couper un emoji en deux. Portages : site/js/clip.js et kaggle/pipeline/storyboard.py (cas partagés :
// worker/test/titres_import.json).
export function cleanImportTitle(fileName) {
  let s = String(fileName || '').replace(/\.[a-z0-9]{2,4}$/i, '').trim();
  s = s.replace(/^(?:(?:track|piste)[\s_]*\d{1,3}|\d{1,3}(?=[\s_]*[-–—._)])|0\d(?=[\s_]))[\s_]*[-–—._):]*[\s_]*/i, '');
  s = s.replace(/_+/g, ' ').replace(/\s+/g, ' ').trim();
  s = s.replace(/\s+[-–—]\s+(?:remaster(?:ed)?|live|version|radio edit|edit|mix)\b[^-–—]*$/i, '');
  s = s.replace(/\s*[([](?:official|officiel|officielle|clip|lyrics?|paroles|audio|vid[eé]o|hd|hq|4k|remaster(?:ed)?)[^)\]]*[)\]]\s*$/i, '');
  const parts = s.split(/\s+[-–—]\s+/);
  if (parts.length > 1 && parts.slice(1).join('').trim()) s = parts.slice(1).join(' - ');
  return clampTextWhole(s.replace(/^[\s\-–—.]+|[\s\-–—.]+$/g, ''), 80);
}

export function estimateKey(job) {
  if (job.kind === 'lyrics') return onGpu(job) ? 'lyrics' : job.params && job.params.engine === 'gemma4-cpu' ? 'lyrics:cpu:he' : 'lyrics:cpu';
  return `${job.kind}:${job.variant || 'standard'}${onGpu(job) ? '' : ':cpu'}`;
}

// Temps de calcul d'un job en cours depuis le vrai démarrage de la machine (plus son démarrage, compté dans
// l'estimation) ; 0 tant que Kaggle ne l'a pas démarré.
const runElapsedS = (j, now) => (j.runningAt ? (now - j.runningAt) / 1000 + START_OVERHEAD_S : 0);
// Durée prévue d'un job en cours. Chanson sur CPU (D21) : l'estimation apprise est celle d'une candidate réussie du
// premier coup (learn la ramène à cela) ; passé ce temps, le notebook en fait sans doute une seconde (la première a
// échoué aux contrôles), soit cpuSongSecond fois plus en tout. On l'annonce au lieu de déclarer la demande en retard,
// passé une marge (CPU_SONG_SECOND_AFTER) : jusque-là, c'est une candidate un peu plus lente que la moyenne.
// Repli quand le notebook n'envoie pas d'avancement (ancien pipeline, POST perdus) ; sinon cpuSongRun fait foi.
const expectedRunS = (j, total, elapsed) =>
  (isCpuSong(j) && elapsed > total * CPU_SONG_SECOND_AFTER ? total * cpuSongSecond(j) : total);

// Chanson sur CPU : part de la session qui reste au début de chaque étape d'après la musique, mesurée sur trois
// sessions (contrôles + paroles synchronisées + MP3 : 444 + 350 + 30 s sur 3 657 s, 600 + 478 + 31 s sur 4 717 s,
// 552 + 161 + 25 s sur 2 853 s, soit 22,5 %, 23,5 % et 25,9 % ; paroles synchronisées + MP3 : 10,4 %, 10,8 % et
// 6,5 % ; MP3 : 0,8 %, 0,7 % et 0,9 %) : la plus haute des trois, arrondie au-dessus, appliquée à l'estimation apprise.
const CPU_SONG_TAIL = { controles: 0.26, synchro: 0.11, encodage: 0.01 };
const SONG_NEXT_STEP = { controles: 'synchro', synchro: 'encodage' }; // étape suivante (point d'arrêt, song.py)

// Dernier avancement d'une chanson en cours (song.py), s'il est frais : envoyé pendant cette session (remis à null à
// chaque lancement). Seuls les contrôles d'une candidate qui peut encore être suivie d'une autre (done < total)
// périment, passé deux fois la part prévue de leur étape (20 min au moins) : un message « musique » de la candidate
// suivante a pu se perdre, null et repli d'expectedRunS. Les autres étapes ne périment jamais : la musique d'une
// candidate 1 très lente ne doit pas redevenir une « seconde candidate » supposée, et après la musique de la dernière
// candidate possible (contrôles de la dernière, paroles synchronisées, MP3) aucune candidate ne peut plus commencer :
// le repli, qui en supposerait une, serait faux (revue du 2026-12-06). Une étape trop longue (Whisper qui boucle,
// result.json relu plus tard) est annoncée « en retard » par cpuSongRun, jamais comme une musique refaite.
function songProgress(j, total, now) {
  const p = j.kind === 'song' ? j.progress : null;
  if (!p || !SONG_STEPS.includes(p.step) || !Number.isFinite(p.at)) return null;
  const done = Number.isInteger(p.done) ? p.done : null;
  const all = Number.isInteger(p.total) ? p.total : null;
  const more = p.step === 'controles' && !(done !== null && all !== null && done >= all);
  const age = Math.max(0, (now - p.at) / 1000);
  if (more && age > Math.max(STALE_PROGRESS_MS / 1000, 2 * CPU_SONG_TAIL.controles * total)) return null;
  return { step: p.step, done, total: all, at: p.at };
}

// Chanson sur CPU avec un avancement frais (songProgress) : il fait foi.
// - Musique de la candidate 1 : jamais de seconde candidate annoncée, même passé l'estimation ; candidate 2 ou plus :
//   seconde candidate, cpuSongSecond fois l'estimation, et pas moins que son début plus la musique de la candidate
//   précédente sur la même machine (musicS, mesurée par progress) plus la suite : une machine lente l'est pour les
//   deux. Contrôles, paroles synchronisées et MP3 restent à faire : jamais moins que leur part
//   (CPU_SONG_TAIL.controles de l'estimation). « En retard » dès que la fin ainsi prévue dépasse 1,15 fois la durée
//   prévue (comme sur GPU), au lieu de garder le même reste figé tant que la musique dure.
// - Contrôles, paroles synchronisées, MP3 : part de l'estimation qui reste au début de l'étape (CPU_SONG_TAIL) moins
//   le temps déjà passé dans l'étape, une minute au moins ; « en retard » si l'étape dure nettement plus que prévu.
// left : délai avant que sa place se libère ; chanson supprimée (stop) : fin de l'étape en cours, le notebook
// s'arrêtant au début de la suivante.
function cpuSongRun(j, p, total, elapsed, now, musicS) {
  const since = Math.max(0, (now - p.at) / 1000);
  const tail = (step) => (CPU_SONG_TAIL[step] || 0) * total;
  const second = (p.step === 'musique' || p.step === 'controles') && p.done >= 2;
  let rest;
  let late;
  let stopRest;
  let shown;
  if (p.step === 'musique') {
    let expected = second ? total * cpuSongSecond(j) : total;
    if (second && musicS > 0) expected = Math.max(expected, elapsed - since + musicS + tail('controles'));
    rest = Math.max(expected - elapsed, tail('controles'));
    late = elapsed + rest > expected * 1.15;
    stopRest = expected - tail('controles') - elapsed;
    shown = expected;
  } else {
    const t = tail(p.step);
    late = since > Math.max(1.15 * t, t + 300);
    rest = t - since;
    stopRest = t - tail(SONG_NEXT_STEP[p.step]) - since;
    shown = 0;
  }
  const remaining = Math.max(late ? 300 : 60, rest);
  return { shown: Math.max(shown, elapsed + remaining), remaining, late, second, left: Math.max(60, j.stop ? stopRest : rest) };
}

// Demande de paroles ou de chanson en cours : durée prévue de la session (shown, barre du site), reste, retard,
// seconde candidate (chanson sur CPU), avancement frais d'une chanson, et left (attente des demandes en file derrière
// elle). Temps écoulé depuis le vrai démarrage de la machine (runElapsedS) : une attente dans la file de Kaggle, qui
// peut durer des heures, ne doit ni passer la demande « en retard » ni fausser ce qu'il reste. Chanson sur GPU :
// l'avancement ne sert qu'à dire l'étape (parts mesurées sur CPU seulement).
function runEstimate(j, total, now) {
  const elapsed = runElapsedS(j, now);
  const progress = songProgress(j, total, now);
  if (progress && isCpuSong(j)) return { ...cpuSongRun(j, progress, total, elapsed, now, j.progress.musicS), progress };
  const shown = expectedRunS(j, total, elapsed);
  const late = elapsed > shown * 1.15;
  return { shown, remaining: Math.max(late ? 300 : 60, shown - elapsed), late, second: shown > total, progress, left: Math.max(60, shown - elapsed) };
}

// Moteurs de paroles sur CPU connus du notebook (lyrics._engine).
export const CPU_LYRICS_ENGINES = ['ministral-cpu', 'gemma4-cpu'];

// Job sur GPU (tous, sauf les paroles et les chansons demandées sur CPU ; jobs enregistrés avant D20 : sur GPU).
export const onGpu = (job) => job.gpu !== false;
const isCpuSong = (job) => job.kind === 'song' && !onGpu(job);

export function titleFromLyrics(lyrics) {
  for (const raw of String(lyrics || '').split('\n')) {
    const line = raw.trim();
    if (line && !line.startsWith('[') && line.length > 3) return line.replace(/[ ,.!?;:]+$/, '').slice(0, 60);
  }
  return 'Ma chanson';
}

function friendlyError(kind) {
  return {
    lyrics: 'Les paroles n\'ont pas pu être écrites. Tu peux réessayer.',
    song: 'La chanson n\'a pas pu être créée. Tu peux réessayer.',
    clip: 'Le clip n\'a pas pu être créé. Tu peux réessayer.',
  }[kind];
}

function summarizeQa(qa) {
  if (!qa) return null;
  const chosen = qa.candidates ? qa.candidates[qa.chosen || 0] : qa;
  if (!chosen) return null;
  return {
    pass: chosen.verdict ? chosen.verdict.pass : null,
    issues: chosen.verdict ? chosen.verdict.issues : [],
    recall: chosen.intelligibility ? chosen.intelligibility.recall : null,
    durationS: chosen.signal ? chosen.signal.duration_s : null,
    // Candidates générées (chanson) : sur CPU, plus d'une veut dire une seconde musique (learn).
    ...(Array.isArray(qa.candidates) ? { candidates: qa.candidates.length } : {}),
  };
}

// Langue du mélange : une des MIX_LANGUAGES, jamais la langue principale ; sinon '' (aucun mélange).
export function mixOf(mix, language) {
  const m = oneOf(mix, MIX_LANGUAGES, '');
  return m === language ? '' : m;
}

// Les créations antérieures au mélange n'ont pas de champ mix : '' par défaut.
const requestMix = (req) => mixOf(req && req.mix, req && req.language);

// Phrases que l'utilisatrice veut entendre : au plus 6 lignes de 120 caractères. Guillemets, tirets de liste et
// espaces retirés aux bords. Une apostrophe de tête suivie d'une lettre est gardée : elle marque le ח
// (« 'Hag 'Hanouka saméa'h », « 'Hana ») ; des guillemets simples autour de toute la phrase sont retirés.
export function clampPhrases(v) {
  const lines = Array.isArray(v) ? v : String(v || '').split('\n');
  return lines.map((l) => {
    let t = String(l).replace(/^[\s«»"“”-]+|[\s«»"“”]+$/g, '');
    const quoted = t.match(/^['‘’]([^'‘’]*)['‘’]$/); // 'Joyeux anniversaire'
    if (quoted) t = quoted[1];
    return clampText(t.replace(/^['‘’]+(?!\p{L})/u, ''), 120);
  }).filter(Boolean).slice(0, 6);
}

// ---------- refus de Kaggle faute de place ----------
// Kaggle limite les sessions GPU simultanées d'un compte (2 en mode batch). Au-delà, SaveKernel répond
// « Maximum batch GPU session count of 2 reached » (ou un statut 429) : la demande attend, ce n'est pas un échec.
export function isCapacityError(e) {
  if (!e) return false;
  // « Maximum batch GPU session count of 2 reached » (mesuré) ; la même forme est attendue pour les sessions CPU.
  return Number(e.status) === 429 || /maximum batch (?:\w+ )?session count/i.test(String(e.message || e));
}

// Graphie du ח (son « kh ») imposée au pipeline par la variable PRON_HET : même règle que clean_het() de
// kaggle/pipeline/pronounce.py, 1 à 3 lettres a-z (minuscules) éventuellement précédées d'une apostrophe
// (« 'h », « kh », « r », « ch »), ou « ח ». Vide ou invalide : '' (le pipeline garde sa valeur par défaut).
export function pronHet(v) {
  const s = String(v || '').trim().toLowerCase().replace(/’/g, "'");
  return s === 'ח' || /^'?[a-z]{1,3}$/.test(s) ? s : '';
}

// ---------- paroles synchronisées ----------
// Contrat commun au pipeline, au Worker et au site : les vers chantés sont les lignes non vides des paroles,
// dans l'ordre, hors balises de section (« [Refrain] »). Le numéro n d'un vers est sa place dans cette liste.
const SECTION_TAG = /^\s*\[[^\]]+\]\s*$/;
export function lyricVerses(lyrics) {
  return String(lyrics ?? '').replace(/\r\n?/g, '\n').split('\n').filter((l) => l.trim() && !SECTION_TAG.test(l));
}

const round2 = (x) => Math.round(x * 100) / 100;

// meta.lyrics_timing du pipeline -> { v: 1, lines: [{ n, t, e }], confidence } ou null. Au moindre doute
// (forme inattendue, nombre non fini, vers dans le désordre, fin avant le début, confiance trop basse),
// null : les paroles restent fixes plutôt que d'afficher un décalage. Les vers au-delà des paroles gardées
// (coupées à 4 000 caractères) et ceux qui commencent après la fin de la chanson sont ignorés.
export const TIMING_MIN_CONFIDENCE = 0.6;
export function sanitizeTiming(timing, lyrics, durationS = null) {
  if (!timing || typeof timing !== 'object' || timing.v !== 1 || !Array.isArray(timing.lines) || !timing.lines.length) return null;
  const confidence = timing.confidence;
  if (typeof confidence !== 'number' || !Number.isFinite(confidence) || confidence < TIMING_MIN_CONFIDENCE || confidence > 1) return null;
  if (timing.lines.length > 2000) return null;
  const count = lyricVerses(lyrics).length;
  const end = Number(durationS) > 0 ? Number(durationS) + 1 : Infinity; // 1 s de marge (durées arrondies)
  const lines = [];
  let lastN = -1;
  let lastT = -Infinity;
  for (const x of timing.lines) {
    if (!x || typeof x !== 'object') return null;
    const { n, t, e } = x;
    if (!Number.isInteger(n) || n < 0 || typeof t !== 'number' || typeof e !== 'number' || !Number.isFinite(t) || !Number.isFinite(e)) return null;
    if (t < 0 || !(t < e) || n <= lastN || t < lastT) return null; // ordre des paroles = ordre du temps
    lastN = n;
    lastT = t;
    if (n >= count || t >= end) continue;
    const t2 = round2(t);
    lines.push({ n, t: t2, e: Math.max(round2(Math.min(e, end)), round2(t2 + 0.01)) }); // t < e même après arrondi
  }
  if (!lines.length) return null;
  return { v: 1, lines, confidence: round2(confidence) };
}

// ---------- mélange déduit de la description ----------
// « Une chanson sur Hanouka avec quelques mots d'hébreu » : la mère peut le demander par écrit sans cocher
// l'option du site. Seule une demande explicite compte (quelques mots, un peu, des expressions… dans une
// langue) ; jamais le thème seul (« une chanson sur Hanouka » ne donne aucun mélange), ni une description de
// quelqu'un (« ma mère, qui parle un peu d'arabe »), ni un style (« une musique un peu espagnole ») ; « une
// chanson en hébreu » (langue entière) ne change rien : la langue principale reste celle choisie sur le site.
// N'est appelée que si le site n'a rien choisi (mixChosen) : « Aucune » touché par la mère l'emporte toujours.
// Même code que inferMix() de site/js/langues.js, sans « lookbehind » (test : worker/test/site.test.mjs).
const MIX_NAMES = [
  ['he', 'hebreux|hebreu|hebraiques|hebraique|ivrit|hebrew'],
  ['yi', 'yiddish|yiddisch|yidisch|yidish|yiddiche|yidiche|yiddich|yidich'],
  ['en', 'anglaises|anglaise|anglais|english'],
  ['es', 'espagnoles|espagnole|espagnols|espagnol|spanish'],
  ['it', 'italiennes|italienne|italiens|italien|italian'],
  ['ar', 'arabes|arabe|arabic'],
];
const LANG = `(?<l>${MIX_NAMES.map(([, names]) => names).join('|')})(?![a-z])`;
const MIX_CODE = MIX_NAMES.map(([code, names]) => [code, new RegExp(`^(?:${names})$`)]);
// Préposition devant la langue : « en hébreu », « d'hébreu », « de l'hébreu », « du yiddish ».
const PREP = "(?:\\s+en\\s+|\\s+de\\s+l'\\s*|\\s+d'\\s*|\\s+de\\s+|\\s+du\\s+)";
// Même chose, ou la langue en adjectif juste après un nom (« quelques mots hébreux »).
const PREP_OR_ADJ = `(?:${PREP}|\\s+)`;
const QTY = [
  'quelques', 'qq', 'qques', 'plusieurs', 'certains', 'certaines', 'des', 'de petits', 'de petites',
  'un ou deux', 'une ou deux', 'un ou 2', 'une ou 2', '1 ou 2', '1-2', 'deux ou trois', 'deux-trois', 'deux trois',
  '2 ou 3', '2-3', 'trois ou quatre', '3 ou 4', '3-4', 'un', 'une', 'deux', 'trois', '1', '2', '3',
].sort((a, b) => b.length - a.length).map((q) => q.replace(/ /g, '\\s+')).join('|');
const NOUN = '(?:mots|mot|expressions|expression|phrases|phrase|termes|terme|bribes|formules|formule|mots-cles)';
// Mots qui annoncent une chanson entière dans la langue, pas quelques mots : ils coupent la recherche.
const WHOLE = '(?:chansons?|chants?|musiques?|morceaux?|refrains?|couplets?|paroles|textes?|songs?|lyrics)';
const BETWEEN = `(?:\\s+(?!${WHOLE}(?![a-z]))[a-z'-]+){0,3}?`;
const EN_QTY = '(?:a\\s+few|a\\s+couple\\s+of|some|several|one\\s+or\\s+two|two\\s+or\\s+three|a)';
const EN_NOUN = '(?:words?|expressions?|phrases?|terms?)';
const ART = "(?:de\\s+l'\\s*|du\\s+|d'\\s*|l'\\s*|en\\s+)";
// Début de mot sans « lookbehind » (vieux iPhone) : le caractère d'avant est capturé (groupe b).
const B = (cls) => `(?<b>^|[^${cls}])`;
const MIX_PATTERNS = [
  // quelques mots d'hébreu, des expressions en yiddish, quelques petits mots doux de mon enfance en arabe
  new RegExp(`${B('a-z0-9')}(?:${QTY})\\s+(?:[a-z]+\\s+)?${NOUN}(?![a-z])${BETWEEN}${PREP}${LANG}`, 'g'),
  // quelques mots hébreux, 2-3 expressions yiddish (langue en adjectif, juste après le nom)
  new RegExp(`${B('a-z0-9')}(?:${QTY})\\s+(?:[a-z]+\\s+)?${NOUN}\\s+${LANG}`, 'g'),
  // un peu d'hébreu, un petit peu de yiddish, une touche d'anglais : préposition obligatoire (« une musique un
  // peu espagnole », « une touche anglaise » parlent du style, pas de mots à glisser)
  new RegExp(`${B('a-z')}(?:un\\s+(?:(?:tout\\s+)?petit\\s+)?(?:peu|soupcon|zeste|brin)|une\\s+(?:petite\\s+)?(?:touche|pointe|pincee))${PREP}${LANG}`, 'g'),
  // avec de l'hébreu, avec du yiddish
  new RegExp(`${B('a-z')}avec\\s+(?:de\\s+l'\\s*|du\\s+)${LANG}`, 'g'),
  // mélangé à de l'hébreu, mélangée d'anglais (préposition obligatoire : « famille mélangée italienne » ne demande rien)
  new RegExp(`${B('a-z')}(?:melangee?s?|melanges?)\\s+(?:(?:a|avec)\\s+)?${ART}${LANG}`, 'g'),
  // mélange de français et d'hébreu, mélange français-hébreu
  new RegExp(`${B('a-z')}(?:melangee?s?|melanges?)\\s+(?:de\\s+|d'\\s*)?(?:francais|french)(?:\\s*[-/]\\s*|\\s+et\\s+${ART}?|\\s+avec\\s+${ART}?|\\s+and\\s+)${LANG}`, 'g'),
  // saupoudrée d'hébreu, parsemée de mots hébreux
  new RegExp(`${B('a-z')}(?:saupoudr|teint|parsem|truff|agrement|ponctu|emaill)[a-z]*\\s+(?:de\\s+l'\\s*|du\\s+|d'\\s*|de\\s+|en\\s+)(?:(?:quelques\\s+|petits\\s+)*${NOUN}${PREP_OR_ADJ})?${LANG}`, 'g'),
  // descriptions en anglais : a few Hebrew words, some words in Yiddish, a bit of Hebrew
  new RegExp(`${B('a-z')}${EN_QTY}\\s+(?:[a-z]+\\s+)?${LANG}\\s+${EN_NOUN}(?![a-z])`, 'g'),
  new RegExp(`${B('a-z')}${EN_QTY}\\s+(?:[a-z]+\\s+)?${EN_NOUN}\\s+(?:in|of|from)\\s+${LANG}`, 'g'),
  new RegExp(`${B('a-z')}(?:a\\s+(?:little\\s+)?bit\\s+of|a\\s+little|a\\s+touch\\s+of|a\\s+sprinkle\\s+of|a\\s+dash\\s+of|a\\s+hint\\s+of)\\s+${LANG}(?!\\s+${WHOLE}(?![a-z]))`, 'g'),
];
// Négation juste avant la demande : « sans un mot d'hébreu », « pas un peu de yiddish », « no Hebrew words ».
const NEGATION = /(?:^|[^a-z])(?:pas|sans|ni|jamais|aucun|aucune|no|not|without|never)(?:\s+(?:de|d'|du|des|meme|trop|forcement|vraiment|surtout|besoin\s+de|besoin\s+d'|la\s+peine\s+de|any|even))?\s*$/;
// Verbes qui décrivent quelqu'un au lieu de demander quelque chose : « ma mère, qui parle un peu d'arabe »,
// « mon fils apprend quelques mots d'anglais », « il a lu trois phrases en hébreu », « mamie nous apprenait des
// mots en yiddish ». Un verbe à l'imparfait compte aussi (« il glissait toujours des mots en arabe »).
const STATEMENT = new Set(`parle parles parlent parlons parlait parlais parlaient parlions apprend apprends apprennent
apprenait apprenais apprenaient appris apprit connait connais connaissent connaissait connaissais connaissaient connu
comprend comprends comprennent comprenait comprenais compris sait sais savent savait savais savaient dit disent disait
disais disaient lu lit lisent lisait lisais ecrit ecrivent ecrivait etudie etudies etudient etudiait avait avaient
etait etaient adorait adoraient murmurait murmuraient emploie emploient speaks speak spoke knows know knew learns learn
learned learnt says said understands understand understood reads used`.split(/\s+/));
// -rait : conditionnel (« aimerait ») ; -fait : fait, parfait ; voulait, souhaitait : un souhait, pas un constat.
const IMPERFECT = /^(?!voul|souhait)[a-z]{2,}[a-eg-qs-z](?:ait|aient)$/;
// Mots de demande : s'il en vient un après le verbe, la demande reprend (« une chanson qui parle de Hanouka avec
// quelques mots d'hébreu »).
const REQUEST = /^(?:avec|gliss(?:e|es|ez|er|ant)|ajout(?:e|es|ez|er|ant)|rajout(?:e|es|ez|er|ant)|met|mets|mettre|mettez|mettant|inclu(?:s|t|e|es|re|ez|ant)|integr(?:e|es|ez|er|ant)|incorpor(?:e|es|ez|er|ant)|inser(?:e|es|ez|er|ant)|voudrais|voudrait|voudrions|aimerais|aimerait|aimerions|souhait(?:e|es|ons|ez|ait|aient)|veux|veut|voulons|voulez|voulait|voulaient|contient|contiennent|contenant|with|add|adding|include|including|put|want|wants|would|like)$/;

function describes(clause) {
  let verb = -1;
  let ask = -1;
  clause.split(/[^a-z]+/).forEach((w, i) => {
    if (!w) return;
    if (STATEMENT.has(w) || IMPERFECT.test(w)) verb = i;
    else if (REQUEST.test(w)) ask = i;
  });
  return verb > ask;
}

// Minuscules sans accents ni signes (« Hébreu » -> « hebreu »), apostrophes et tirets typographiques unifiés ;
// un retour à la ligne compte comme une fin de phrase.
const foldText = (s) => String(s || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
  .replace(/[’‘ʼ`´]/g, "'").replace(/[‐‑–—]/g, '-').replace(/\s*[\r\n]+\s*/g, '. ').replace(/\s+/g, ' ')
  // apostrophe oubliée au téléphone : « quelques mots d hébreu » se lit « d'hébreu »
  .replace(/(^|[^a-z])(d|l|j|qu) (?=[aeiouyh])/g, "$1$2'");

// Langue des quelques mots demandés par écrit dans la description ('' si rien de tel), jamais la langue principale.
export function inferMix(description, language) {
  if (typeof description !== 'string') return '';
  const text = foldText(description.slice(0, 4000));
  if (!text.trim()) return '';
  const found = [];
  for (const re of MIX_PATTERNS) {
    re.lastIndex = 0;
    for (const m of text.matchAll(re)) found.push({ index: m.index + m.groups.b.length, l: m.groups.l });
  }
  found.sort((a, b) => a.index - b.index);
  for (const m of found) {
    const clause = text.slice(0, m.index).split(/[.;:!?,()]/).pop();
    if (NEGATION.test(clause) || describes(clause)) continue;
    const code = (MIX_CODE.find(([, re]) => re.test(m.l)) || [''])[0];
    const mix = mixOf(code, language);
    if (mix) return mix;
  }
  return '';
}
