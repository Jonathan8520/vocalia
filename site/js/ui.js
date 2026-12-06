// Outils d'interface : échappement, icônes, pochettes générées, durées, notifications.
import { mainDir } from './langues.js';

export function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

export const icon = (name, cls = '') => `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;

export const STYLES = [
  ['variete', 'Variété', 'chanson française', '#ff8a5b'],
  ['pop', 'Pop', 'entraînante', '#ff6aa2'],
  ['ballade', 'Ballade', 'douce, émouvante', '#9d7bd8'],
  ['rock', 'Rock', 'guitares, énergie', '#e2553f'],
  ['rap', 'Rap', 'rythmé, parlé', '#5a6bd8'],
  ['electro', 'Électro', 'pour danser', '#29b3c7'],
  ['jazz', 'Jazz', 'swing, piano', '#c99a3b'],
  ['gospel', 'Gospel', 'chœurs, joie', '#e0a326'],
  ['enfant', 'Pour enfant', 'gai et simple', '#56b870'],
  ['folk', 'Folk', 'guitare acoustique', '#a3784a'],
  ['disco', 'Disco', 'funky, festif', '#d64fc0'],
  ['bossa', 'Bossa nova', 'douce, ensoleillée', '#3fa58f'],
];
export const VISUALS = [
  ['realiste', 'Réaliste', 'comme un film', '#7a8a99'],
  ['dessin-anime', 'Dessin animé', 'coloré, rond', '#ff8a5b'],
  ['aquarelle', 'Aquarelle', 'doux, peint', '#7fb3d5'],
  ['3d', '3D', 'comme au cinéma', '#9d7bd8'],
  ['retro', 'Rétro', 'années 70-80', '#d9822b'],
  ['conte', 'Conte de fées', 'magique', '#d64fc0'],
  ['pastel', 'Pastel', 'tendre, lumineux', '#f0a6b8'],
  ['cinema', 'Noir et blanc', 'élégant', '#4a4a4a'],
];
export const labelOf = (list, key) => (list.find((x) => x[0] === key) || [null, ''])[1];

// Pochette abstraite et déterministe à partir de l'identifiant de la création.
const PALETTES = [
  ['#ffb547', '#ff6a55', '#2b1838'], ['#ff9eb5', '#9d7bd8', '#2b1838'], ['#8fd3c8', '#3f7fa5', '#14273a'],
  ['#ffd36e', '#56b870', '#1f3a2a'], ['#f6c1a7', '#e2553f', '#3a1420'], ['#b9c7ff', '#5a6bd8', '#1b1d4a'],
  ['#ffcf99', '#d64fc0', '#2d1340'], ['#e8d8b0', '#a3784a', '#2e2116'],
];
function rng(seed) {
  let h = 2166136261;
  for (const c of String(seed)) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return () => {
    h ^= h << 13; h ^= h >>> 17; h ^= h << 5;
    return ((h >>> 0) % 10000) / 10000;
  };
}
export function cover(id, title = '', { text = true } = {}) {
  const r = rng(id);
  const [a, b, ink] = PALETTES[Math.floor(r() * PALETTES.length)];
  const kind = Math.floor(r() * 3);
  const gid = `g${String(id).replace(/[^a-z0-9]/gi, '')}`;
  let shapes = '';
  if (kind === 0) {
    // soleil couchant et ondes
    shapes = `<circle cx="${60 + r() * 80}" cy="${70 + r() * 30}" r="${38 + r() * 18}" fill="${a}"/>` +
      [0, 1, 2, 3].map((i) => `<path d="M-10 ${125 + i * 16} Q 50 ${110 + i * 16 - r() * 20} 100 ${125 + i * 16} T 210 ${125 + i * 16}" stroke="${i % 2 ? a : '#fff6ec'}" stroke-width="6" fill="none" opacity="${0.9 - i * 0.15}"/>`).join('');
  } else if (kind === 1) {
    // disques concentriques décalés
    const cx = 60 + r() * 80;
    shapes = [70, 52, 34, 16].map((rad, i) => `<circle cx="${cx}" cy="${80 + r() * 20}" r="${rad}" fill="${i % 2 ? ink : a}" opacity="${i % 2 ? 0.55 : 0.95}"/>`).join('');
  } else {
    // collines
    shapes = `<circle cx="${140 - r() * 60}" cy="${50 + r() * 20}" r="22" fill="#fff6ec" opacity=".9"/>` +
      `<path d="M-5 150 C 40 ${95 + r() * 20}, 80 ${95 + r() * 30}, 120 130 S 180 ${100 + r() * 20}, 205 120 V205 H-5Z" fill="${a}"/>` +
      `<path d="M-5 170 C 50 ${135 + r() * 15}, 120 ${150 + r() * 10}, 205 ${140 + r() * 15} V205 H-5Z" fill="${ink}" opacity=".7"/>`;
  }
  const t = esc(title).slice(0, 42);
  return `<svg viewBox="0 0 200 200" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Pochette">
    <defs><linearGradient id="${gid}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${b}"/><stop offset="1" stop-color="${ink}"/></linearGradient></defs>
    <rect width="200" height="200" fill="url(#${gid})"/>${shapes}
    ${text && t ? `<text x="16" y="184" fill="#fff6ec" font-family="Fraunces, Georgia, serif" font-weight="600" font-size="${t.length > 22 ? 13 : 17}">${t}</text>` : ''}
  </svg>`;
}

export function minutes(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return 'environ 1 minute';
  const m = Math.round(s / 60);
  if (m < 60) return `environ ${m} minutes`;
  const m10 = Math.round(m / 10) * 10; // arrondi aux 10 minutes avant de séparer : jamais « 4 h 60 »
  const h = Math.floor(m10 / 60);
  const rest = m10 % 60;
  return `environ ${h} h${rest ? ` ${String(rest).padStart(2, '0')}` : ''}`;
}

export function shortEta(seconds) {
  const m = Math.max(1, Math.round(seconds / 60));
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `${h} h ${String(rest).padStart(2, '0')}` : `${h} h`;
}

// Où en est une chanson en cours, d'après l'avancement envoyé par son notebook (job.progress de la file du Worker :
// musique d'une version, vérification, paroles qui suivent la chanson, dernière touche) ; '' sans avancement. « Refait
// la musique » seulement si une seconde version a vraiment commencé (done ≥ 2), jamais supposé d'après le temps.
export function songStep(job) {
  const p = job && job.status === 'running' && job.kind === 'song' ? job.progress : null;
  if (!p) return '';
  const again = Number.isInteger(p.done) && p.done >= 2;
  switch (p.step) {
    case 'musique':
      return again ? 'Un peu plus long que prévu : la première version ne convenait pas, Vocalia refait la musique.' : 'Vocalia compose la musique.';
    case 'controles':
      return `${again ? 'Nouvelle musique composée' : 'Musique composée'}, Vocalia vérifie que les paroles s'entendent bien.`;
    case 'synchro':
      return 'Musique vérifiée, Vocalia prépare les paroles qui suivent la chanson.';
    case 'encodage':
      return 'Presque fini : Vocalia prépare ta chanson à écouter.';
    default:
      return '';
  }
}

export function clock(t) {
  if (!isFinite(t)) return '0:00';
  const s = Math.floor(t);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function dateFr(ts) {
  const d = new Date(ts);
  const today = new Date();
  const diff = Math.floor((today.setHours(0, 0, 0, 0) - new Date(ts).setHours(0, 0, 0, 0)) / 864e5);
  if (diff === 0) return `aujourd'hui à ${d.getHours()} h ${String(d.getMinutes()).padStart(2, '0')}`;
  if (diff === 1) return 'hier';
  return d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'long' });
}

let toastTimer;
export function toast(message, ms = 3500) {
  const el = document.getElementById('toast');
  el.textContent = message;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), ms);
}

// Paroles affichées joliment : les balises [Refrain] deviennent des étiquettes en français.
// Chaque vers est une ligne à part avec dir="auto" : un vers en hébreu s'affiche de droite à gauche,
// même au milieu de vers en français. timing (Map n -> { t, e }, voir synchro.js) : les vers datés deviennent
// des boutons (toucher = écouter à partir de là) ; les autres restent du texte.
const TAGS = {
  verse: 'Couplet', chorus: 'Refrain', bridge: 'Pont', intro: 'Intro', outro: 'Fin', 'pre-chorus': 'Pré-refrain', prechorus: 'Pré-refrain', hook: 'Refrain', interlude: 'Interlude',
  'בית': 'Couplet', 'פזמון': 'Refrain', 'גשר': 'Pont', 'פתיחה': 'Intro', 'סיום': 'Fin',
};
export function lyricsHtml(lyrics, timing = null, { describedBy = '' } = {}) {
  let n = -1;
  return String(lyrics ?? '').replace(/\r\n?/g, '\n').split('\n').map((raw) => {
    const line = raw.trim();
    const m = line.match(/^\[([^\]]+)\]$/);
    if (m) {
      const tag = m[1].trim();
      const key = tag.toLowerCase().replace(/\s*\d+$/, '').trim();
      const num = (tag.match(/\d+$/) || [''])[0];
      return `<span class="tag" dir="auto">${esc((TAGS[key] || tag) + (num ? ` ${num}` : ''))}</span>`;
    }
    if (!line) return '<span class="gap"></span>';
    n += 1;
    const text = esc(raw.trimEnd());
    // Sens d'après l'écriture majoritaire du vers, pas son premier caractère : « חנוכה, la fête des
    // lumières » reste un vers français (aligné à gauche, virgule à sa place) dans une chanson mélangée.
    const dir = mainDir(line);
    if (timing && timing.has(n)) {
      return `<button type="button" class="ln sync" data-n="${n}" dir="${dir}"${describedBy ? ` aria-describedby="${esc(describedBy)}"` : ''}>${text}</button>`;
    }
    return `<span class="ln" dir="${dir}">${text}</span>`;
  }).join('');
}

// Texte isolé dans une phrase (titre en hébreu dans un message en français) : garde l'ordre des guillemets.
export const iso = (s) => `\u2068${s}\u2069`;

// ---------- Menus dépliants (<details>) fluides ----------
// Délégation sur le document : marche pour tous les <details> du site, même rendus plus tard.
// La hauteur s'anime à l'ouverture comme à la fermeture, le contenu apparaît en fondu, un clic pendant
// l'animation la fait repartir dans l'autre sens depuis la hauteur atteinte. L'attribut open reste
// celui du navigateur (clavier et lecteurs d'écran) : il est posé au début d'une ouverture et retiré
// à la fin d'une fermeture. Si le téléphone demande moins d'animations, le comportement natif est gardé.
const OPEN_MS = 280;
const EASE = 'cubic-bezier(0.33, 1, 0.68, 1)'; // « ease-out » doux
const anims = new WeakMap();
const morphs = new WeakMap();
const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const bodyOf = (d) => [...d.children].filter((el) => el.tagName !== 'SUMMARY');

function heightWhen(d, open) {
  const was = d.open;
  if (was !== open) d.open = open;
  const h = d.getBoundingClientRect().height;
  if (was !== open) d.open = was;
  return h;
}

function stopAnim(d) {
  const a = anims.get(d);
  if (!a) return null;
  anims.delete(d);
  a.height.cancel();
  for (const f of a.fades) f.cancel();
  return a;
}

function toggleDetails(d) {
  const kids = bodyOf(d);
  const running = anims.get(d);
  // Hauteur et opacité visibles en ce moment (éventuellement au milieu d'une animation).
  const from = d.getBoundingClientRect().height;
  const opacity = running ? kids.map((k) => parseFloat(getComputedStyle(k).opacity)) : null;
  const opening = running ? running.closing : !d.open;
  stopAnim(d);
  const m = morphs.get(d);
  if (m) { morphs.delete(d); m.cancel(); }
  d.style.height = '';
  if (opening) {
    d.classList.remove('is-closing');
    d.open = true;
  } else {
    d.classList.add('is-closing');
  }
  const openH = heightWhen(d, true);
  const closedH = heightWhen(d, false);
  const to = opening ? openH : closedH;
  const span = Math.max(1, Math.abs(openH - closedH));
  const ms = Math.round(OPEN_MS * Math.min(1, Math.max(0.4, Math.abs(to - from) / span)));
  d.classList.add('is-animating');
  const height = d.animate({ height: [`${from}px`, `${to}px`] }, { duration: ms, easing: EASE, fill: 'forwards' });
  const fades = kids.map((k, i) => {
    const start = opacity ? opacity[i] : opening ? 0 : 1;
    return opening
      ? k.animate({ opacity: [start, 1], transform: [`translateY(${(1 - start) * -6}px)`, 'none'] }, { duration: opacity ? ms : ms * 0.88, delay: opacity ? 0 : ms * 0.12, easing: 'ease-out', fill: 'backwards' })
      : k.animate({ opacity: [start, 0] }, { duration: ms * 0.7, easing: 'ease-in', fill: 'forwards' });
  });
  const entry = { height, fades, closing: !opening };
  anims.set(d, entry);
  height.onfinish = () => {
    if (anims.get(d) !== entry) return;
    // Retrait de l'attribut open avant d'annuler l'animation : aucune image intermédiaire.
    if (!opening) d.open = false;
    d.classList.remove('is-animating', 'is-closing');
    stopAnim(d);
  };
}

let detailsReady = false;
export function smoothDetails() {
  if (detailsReady) return;
  detailsReady = true;
  document.addEventListener('click', (e) => {
    const summary = e.target.closest('summary');
    if (!summary || e.defaultPrevented || e.button > 0) return;
    const d = summary.parentElement;
    if (!d || d.tagName !== 'DETAILS' || summary !== d.querySelector(':scope > summary')) return;
    // Un lien ou un bouton placé dans le titre garde son propre rôle.
    const control = e.target.closest('a, button, input, select, textarea');
    if (control && summary.contains(control)) return;
    if (reduceMotion() || typeof d.animate !== 'function') return;
    e.preventDefault();
    toggleDetails(d);
  });
}

// Change le contenu d'un bloc ouvert (par exemple les idées qui apparaissent) en animant sa hauteur.
export function morph(el, change) {
  if (!el || reduceMotion() || anims.has(el) || typeof el.animate !== 'function') return change();
  const prev = morphs.get(el);
  const from = el.getBoundingClientRect().height;
  if (prev) prev.cancel();
  change();
  const to = el.getBoundingClientRect().height;
  if (Math.abs(to - from) < 1) {
    if (prev) { morphs.delete(el); el.classList.remove('is-animating'); }
    return undefined;
  }
  el.classList.add('is-animating');
  const a = el.animate({ height: [`${from}px`, `${to}px`] }, { duration: 260, easing: EASE });
  morphs.set(el, a);
  a.onfinish = () => {
    if (morphs.get(el) !== a) return;
    morphs.delete(el);
    if (!anims.has(el)) el.classList.remove('is-animating');
  };
  return undefined;
}

// Durée estimée d'un clip, toutes étapes comprises (même formule que clipSeconds du Worker, voir le test).
// Tant que moins de deux clips ont été mesurés : la plus prudente de « temps fixe + temps par minute de chanson »,
// sous 7 h + finition × minutes, et de la somme des deux étapes prévues (images, puis animation de tous les plans et
// finition), sans ce plafond. Ensuite, modèle mesuré : 1,15 × (temps fixe + plans × temps par plan + finition ×
// minutes), le nombre de plans étant plafonné, sous 7 h + finition × minutes. Toujours sous 8 h 40.
const CLIP_DEFAULTS = { 'clip:base': 1200, 'clip:minute': 4400, 'clip:par_plan': 425, 'clip:post': 190, 'clip:phase1': 2100 };
const CLIP_PLAN_CAP_S = 7 * 3600;
const CLIP_MAX_S = 9 * 3600 - 1200;
const CLIP_RESTART_S = 1500; // redémarrage de la deuxième étape
const positive = (v, d) => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : d);
const clipMinutes = (D) => Math.max(0.5, D / 60);
function clipShots(e, D) {
  const base = positive(e['clip:base'], CLIP_DEFAULTS['clip:base']);
  const post = positive(e['clip:post'], CLIP_DEFAULTS['clip:post']);
  const perShot = positive(e['clip:par_plan'], CLIP_DEFAULTS['clip:par_plan']);
  const ceiling = Math.max(1, Math.floor((CLIP_PLAN_CAP_S - base - post * clipMinutes(D)) / perShot));
  return Math.min(Math.ceil((0.78 * D) / 4.5), ceiling);
}
// Première étape (images) : temps fixe + écoute et scènes par minute + images (comme clipPhase1Seconds du Worker).
const phase1Model = (e, D) => 900 + 160 * clipMinutes(D) + 22.5 * clipShots(e, D);
function phase1Seconds(e, D) {
  return Math.round((positive(e['clip:phase1'], CLIP_DEFAULTS['clip:phase1']) * phase1Model(e, D)) / phase1Model(e, 180));
}
export function clipSeconds(est, durationS) {
  const e = est || {};
  const D = Number(durationS) > 0 ? Number(durationS) : 180;
  const min = clipMinutes(D);
  const base = positive(e['clip:base'], CLIP_DEFAULTS['clip:base']);
  const post = positive(e['clip:post'], CLIP_DEFAULTS['clip:post']);
  const perShot = positive(e['clip:par_plan'], CLIP_DEFAULTS['clip:par_plan']);
  const shots = clipShots(e, D);
  const cap = CLIP_PLAN_CAP_S + post * min;
  let t;
  if ((Number(e['clip:mesures']) || 0) >= 2) t = Math.min(1.15 * (base + shots * perShot + post * min), cap);
  else {
    const work = Math.round(CLIP_RESTART_S + shots * perShot + post * min);
    t = Math.max(Math.min(base + positive(e['clip:minute'], CLIP_DEFAULTS['clip:minute']) * min, cap), phase1Seconds(e, D) + work);
  }
  return Math.round(Math.min(t, CLIP_MAX_S));
}
