// Suivi d'un clip : où en est-il (« Plan 12 sur 31 · prêt vers 17 h 40 », heure du téléphone), départ différé
// quand la réserve de la semaine est presque vide, images clés de la phase 1, karaoké, titre d'un import.
// Fonctions pures, sans accès à la page : testées avec node (worker/test/site_clip.test.mjs).
import { esc } from './ui.js';

const DAYS = ['dimanche', 'lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi'];
const MONTHS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'];
const STEP_MS = 5 * 60_000; // heures annoncées « vers » : arrondies aux 5 minutes suivantes

export const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

// Heure à la française, dans le fuseau du téléphone : « 17 h 40 », « 1 h », « 9 h 05 ».
export function hourFr(d) {
  const m = d.getMinutes();
  return `${d.getHours()} h${m ? ` ${String(m).padStart(2, '0')}` : ''}`;
}

// Moment approximatif, arrondi aux 5 minutes suivantes (jamais plus tôt que prévu) :
// « vers 17 h 40 », « demain vers 1 h 20 », « samedi vers 1 h », « le 14 décembre vers 9 h ».
// today : mot ajouté pour le jour même (« aujourd'hui vers 23 h ») ; '' par défaut (« prêt vers 17 h 40 »).
export function whenFr(ts, now = Date.now(), { today = '' } = {}) {
  if (!Number.isFinite(ts)) return '';
  const d = new Date(Math.ceil(ts / STEP_MS) * STEP_MS);
  const a = new Date(now);
  a.setHours(0, 0, 0, 0);
  const b = new Date(d);
  b.setHours(0, 0, 0, 0);
  const days = Math.round((b - a) / 864e5); // jours entiers, changements d'heure compris
  const at = `vers ${hourFr(d)}`;
  if (days <= 0) return today ? `${today} ${at}` : at;
  if (days === 1) return `demain ${at}`;
  if (days < 7) return `${DAYS[d.getDay()]} ${at}`;
  return `le ${d.getDate() === 1 ? '1er' : d.getDate()} ${MONTHS[d.getMonth()]} ${at}`;
}

// Heure de fin d'un job : le reste calculé par le Worker, compté depuis la lecture de l'état (horloge du téléphone).
export function readyAtOf(job, fetchedAt) {
  const r = job && job.remainingSeconds;
  return typeof r === 'number' && Number.isFinite(r) && Number.isFinite(fetchedAt) ? fetchedAt + r * 1000 : null;
}

// « prêt vers 17 h 40 », « prêt demain vers 1 h 20 » ; « presque prêt » dans les 5 dernières minutes.
export function readyFr(readyAt, now = Date.now()) {
  if (!Number.isFinite(readyAt)) return '';
  if (readyAt - now <= STEP_MS) return 'presque prêt';
  return `prêt ${whenFr(readyAt, now)}`;
}

// Départ différé (réserve de la semaine presque vide) : « samedi vers 1 h », date de remise à zéro donnée par
// le Worker (startsAt, en ms). '' si elle est déjà passée : le clip va partir d'un instant à l'autre.
export function startsFr(startsAt, now = Date.now()) {
  if (!Number.isFinite(startsAt) || startsAt <= now) return '';
  return whenFr(startsAt, now, { today: 'aujourd\'hui' });
}

// Garde-fou du Worker : un nouveau clip ne part que s'il reste 1,25 × sa durée + 2 h de réserve (les chansons de
// la semaine). Nombre de clips de durée E (s) qui partiraient encore avec leftS secondes de réserve.
export const QUOTA_FACTOR = 1.25;
export const QUOTA_RESERVE_S = 2 * 3600;
export function clipsLeft(leftS, E) {
  if (!(E > 0) || !(leftS >= QUOTA_FACTOR * E + QUOTA_RESERVE_S)) return 0;
  return 1 + Math.floor((leftS - QUOTA_FACTOR * E - QUOTA_RESERVE_S) / E);
}
export function quotaTooLow(quota, E) {
  if (!quota || !(quota.totalHours > 0)) return false;
  const leftS = Math.max(0, (quota.totalHours - (Number(quota.usedHours) || 0)) * 3600);
  return clipsLeft(leftS, E) === 0;
}

// Texte de la carte « Ta réserve de la semaine » (page d'aide). leftS : réserve GPU restante (s) ; songCpu : durées de
// chanson faites sur CPU (SONG_CPU), qui ne puisent pas dans la réserve ; clips : clips qui partiraient encore
// (clipsLeft) ; reset, when : remise à zéro (date, puis heure de départ d'un clip différé). Rien sur les clips tant
// qu'ils sont fermés (clipsReady === false).
export function reserveText({ leftS, est = {}, songCpu = {}, clipsReady, clips, reset, when }) {
  const gpuSong = !songCpu?.standard ? 'standard' : !songCpu?.courte ? 'courte' : null;
  const n = gpuSong ? Math.floor(leftS / (est[`song:${gpuSong}`] || (gpuSong === 'courte' ? 480 : 840))) : 0;
  const songs = `<b>${n} chanson${n > 1 ? 's' : ''}${gpuSong === 'courte' ? ` courte${n > 1 ? 's' : ''}` : ''}</b>`;
  const refill = `La réserve se remplit à nouveau ${esc(reset)}.`;
  const clipsText = `<b>${clips} clip${clips > 1 ? 's' : ''}</b> de 3 minutes`;
  const late = `Pour un clip, la réserve est trop juste cette semaine&nbsp;: un clip demandé maintenant partira tout seul ${esc(when || reset)}.`;
  if (!gpuSong) {
    const head = 'Les chansons ne puisent pas dans cette réserve&nbsp;: crée-en autant que tu veux.';
    if (clipsReady === false) return `${head} ${refill}`;
    return clips ? `${head} Il te reste de quoi faire environ ${clipsText}. ${refill}` : `${head} ${late} ${refill}`;
  }
  if (clipsReady === false) return `Il te reste de quoi faire environ ${songs}. ${refill}`;
  return clips ? `Il te reste de quoi faire environ ${songs} ou ${clipsText}. ${refill}` : `Il te reste de quoi faire environ ${songs}. ${late}`;
}

// ---------- étapes ----------
export const STAGES = ['Les images', 'L\'animation', 'Le montage'];
const STEP_STAGE = { analyse: 0, storyboard: 0, images: 0, animation: 1, montage: 2, controles: 2 };

// Où en est un clip en cours : étape (0 images, 1 animation, 2 montage), remplissage de l'étape (0 à 1) et une
// phrase courte sans jargon. count : { n, of } pour « Plan 12 sur 31 » (n = plan en cours, done + 1).
export function clipStage(job, clip) {
  const p = (job && job.progress) || null;
  const phase = (p && p.phase) || (job && job.phase) || null;
  const step = p && p.step;
  const hasImages = !!(clip && clip.images && clip.images.count);
  let stage = STEP_STAGE[step];
  if (stage === undefined) stage = phase === 2 || (!phase && hasImages) ? 1 : 0;
  const ok = p && Number.isInteger(p.total) && p.total > 0 && Number.isInteger(p.done) && p.done >= 0;
  const count = ok ? { n: Math.min(p.total, p.done + 1), of: p.total } : null;
  const frac = ok ? Math.min(1, p.done / p.total) : 0;
  let text;
  let fill;
  if (!job || job.status !== 'running') {
    [text, fill] = ['', 0];
  } else if (step === 'demarrage' || (!step && job.machine === 'waiting')) {
    // Un notebook qui envoie son avancement tourne déjà, même si le Worker ne l'a pas encore vu « RUNNING ».
    [text, fill] = ['La machine se prépare', 0.04];
  } else if (step === 'analyse') {
    [text, fill] = ['Vocalia écoute ta chanson', 0.1];
  } else if (step === 'storyboard') {
    [text, fill] = ['Vocalia imagine les scènes', 0.3];
  } else if (step === 'images') {
    [text, fill] = [count ? `Image ${count.n} sur ${count.of}` : 'Vocalia dessine les images', 0.3 + 0.7 * frac];
  } else if (step === 'animation') {
    [text, fill] = [count ? `Plan ${count.n} sur ${count.of}` : 'Vocalia anime les images', Math.max(0.04, frac)];
  } else if (step === 'montage') {
    [text, fill] = ['Vocalia assemble ton clip', 0.4];
  } else if (step === 'controles') {
    [text, fill] = ['Dernières vérifications', 0.85];
  } else {
    [text, fill] = [stage === 1 ? 'Vocalia anime les images' : 'Vocalia prépare les images', 0.04];
  }
  return { stage, fill: Math.round(Math.min(1, Math.max(0, fill)) * 100) / 100, text, count: step === 'images' || step === 'animation' ? count : null };
}

// Barres des trois étapes : ['done' | 'now' | '', remplissage en %].
export function stageBars(st, started = true) {
  return STAGES.map((_, i) => {
    if (!started) return ['', 0];
    if (i < st.stage) return ['done', 100];
    if (i === st.stage) return ['now', Math.max(4, Math.round(st.fill * 100))];
    return ['', 0];
  });
}

export function stagesHtml(st, started = true) {
  const bars = stageBars(st, started);
  return `<ol class="stages" aria-label="Les étapes de ton clip">${STAGES.map((label, i) => {
    const [state, w] = bars[i];
    return `<li class="${state}"${state === 'now' ? ' aria-current="step"' : ''}><span class="bar" aria-hidden="true"><span style="width:${w}%"></span></span><span class="lbl">${esc(label)}<span class="sr-only">${state === 'done' ? ' : terminé' : state === 'now' ? ' : en cours' : ''}</span></span></li>`;
  }).join('')}</ol>`;
}

// ---------- images clés (phase 1) ----------
// Les images viennent de la liste envoyée par le Worker (aperçus des images dessinées), jamais du nombre de plans :
// à l'échéance ou après une erreur, il peut y en avoir moins que de plans. Grille, textes et visionneuse comptent
// donc les images reçues (« Image 2 sur 28 »), sans rien promettre de plus.
export const KEYS_FIRST = 6; // les suivantes sur demande (données mobiles)

export function keysOf(c) {
  return c && c.media && Array.isArray(c.media.keys) ? c.media.keys.filter((u) => typeof u === 'string' && u) : [];
}

// Texte d'une image clé (grille et visionneuse) : sa place parmi les images reçues.
export function keyLabel(i, n) {
  return `Image ${i + 1} sur ${n} de ton clip`;
}

export function keysGridHtml(c, { all = false } = {}) {
  const keys = keysOf(c);
  if (!keys.length) return '';
  const tall = c.request && c.request.format === '9:16';
  const [w, h] = tall ? [720, 1248] : [1248, 720];
  const shown = all ? keys : keys.slice(0, KEYS_FIRST);
  const rest = keys.length - shown.length;
  const more = rest > 0 ? `<button type="button" class="btn btn-soft btn-sm more-keys" data-act="more-keys">${rest === 1 ? 'Voir la dernière image' : `Voir les ${rest} autres images`}</button>` : '';
  return `<div class="key-grid${tall ? ' tall' : ''}">${shown.map((u, i) => `<button type="button" class="key" data-key="${i}"><img src="${esc(u)}" alt="${esc(keyLabel(i, keys.length))}" width="${w}" height="${h}" loading="lazy" decoding="async"></button>`).join('')}</div>${more}`;
}

// ---------- karaoké ----------
// Raisons (meta.karaoke.reason, timeline.karaoke_decision de kaggle/pipeline/timeline.py) pour lesquelles le clip
// n'a volontairement pas de paroles à l'écran (aucune parole connue) : pas de message. Toutes les autres
// (alignement_impossible, couverture_faible, boucle_whisper, glyphes_manquants, libass_absent…) : paroles connues
// mais pas placées au bon moment, message doux. Jamais le code lui-même à l'écran.
const NO_LYRICS = ['desactive', 'import_sans_paroles', 'pas_de_paroles'];
export const KARAOKE_MISSED = 'Les paroles n\'ont pas pu être placées au bon moment, ton clip est sans paroles à l\'écran.';

// 'both' : karaoké incrusté, deux versions à télécharger ; 'missed' : paroles connues mais pas placées au bon
// moment (message doux) ; '' : rien de particulier.
export function karaokeOf(c) {
  const k = c && c.video && c.video.karaoke;
  if (!k || typeof k !== 'object') return '';
  if (k.enabled) return c.media && c.media.plainDownload ? 'both' : '';
  return NO_LYRICS.includes(k.reason) ? '' : 'missed';
}

// Message affiché sous le clip ('' si rien à dire).
export function karaokeNote(c) {
  return karaokeOf(c) === 'missed' ? KARAOKE_MISSED : '';
}

// ---------- import ----------
// Titre tiré du nom de fichier, comme cleanImportTitle du Worker (mêmes cas : worker/test/titres_import.json) : sans extension,
// numéro de piste, « Artiste - », tirets bas ni mention de plateforme (« (Official Video) »).
export function cleanImportTitle(fileName) {
  let s = String(fileName || '').replace(/\.[a-z0-9]{2,4}$/i, '').trim();
  s = s.replace(/^(?:(?:track|piste)[\s_]*\d{1,3}|\d{1,3}(?=[\s_]*[-–—._)])|0\d(?=[\s_]))[\s_]*[-–—._):]*[\s_]*/i, '');
  s = s.replace(/_+/g, ' ').replace(/\s+/g, ' ').trim();
  s = s.replace(/\s+[-–—]\s+(?:remaster(?:ed)?|live|version|radio edit|edit|mix)\b[^-–—]*$/i, '');
  s = s.replace(/\s*[([](?:official|officiel|officielle|clip|lyrics?|paroles|audio|vid[eé]o|hd|hq|4k|remaster(?:ed)?)[^)\]]*[)\]]\s*$/i, '');
  const parts = s.split(/\s+[-–—]\s+/);
  if (parts.length > 1 && parts.slice(1).join('').trim()) s = parts.slice(1).join(' - ');
  // Jamais une moitié d'emoji à la coupure : elle ferait échouer l'envoi du titre.
  return s.replace(/^[\s\-–—.]+|[\s\-–—.]+$/g, '').replace(/\u0000/g, '').trim().slice(0, 80).replace(/[\uD800-\uDBFF]$/, '');
}

// Langue chantée d'un import : elle ne compte qu'avec des paroles données par elle (sans paroles, Vocalia
// reconnaît la langue toute seule et ignorerait le choix). '' : pas de langue transmise.
export function importLanguage(lyrics, lang) {
  return String(lyrics || '').trim() && typeof lang === 'string' ? lang : '';
}

// File des jobs qui comptent pour l'activité du site (pastille, rafraîchissement toutes les 15 s) : sans le job
// d'une création supprimée qui finit de s'arrêter (stopping).
export function activeQueue(queue) {
  return Array.isArray(queue) ? queue.filter((q) => q && !q.stopping) : [];
}

// Paroles données à l'import : dans l'en-tête x-lyrics si elles restent courtes une fois encodées, sinon envoyées
// juste après par PUT /api/songs/<id> (en-têtes limités en taille chez certains relais).
export const LYRICS_HEADER_MAX = 6000;
export function lyricsHeader(lyrics) {
  const t = String(lyrics || '').trim();
  if (!t) return { header: '', later: '' };
  const enc = encodeURIComponent(t);
  return enc.length <= LYRICS_HEADER_MAX ? { header: enc, later: '' } : { header: '', later: t };
}
