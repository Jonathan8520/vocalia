// Outils d'interface : échappement, icônes, pochettes générées, durées, notifications.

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
  const h = Math.floor(m / 60);
  const rest = Math.round((m % 60) / 10) * 10;
  return `environ ${h} h${rest ? ` ${String(rest).padStart(2, '0')}` : ''}`;
}

export function shortEta(seconds) {
  const m = Math.max(1, Math.round(seconds / 60));
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `${h} h ${String(rest).padStart(2, '0')}` : `${h} h`;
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
const TAGS = { verse: 'Couplet', chorus: 'Refrain', bridge: 'Pont', intro: 'Intro', outro: 'Fin', 'pre-chorus': 'Pré-refrain', prechorus: 'Pré-refrain', hook: 'Refrain', interlude: 'Interlude' };
export function lyricsHtml(lyrics) {
  return esc(lyrics).replace(/^\[([^\]]+)\]\s*$/gm, (_, tag) => {
    const key = tag.toLowerCase().replace(/\s*\d+$/, '').trim();
    const num = (tag.match(/\d+$/) || [''])[0];
    return `<span class="tag">${esc((TAGS[key] || tag) + (num ? ` ${num}` : ''))}</span>`;
  });
}

// Durée estimée d'un clip (même formule que le Worker) : temps fixe + temps par minute de chanson.
export function clipSeconds(est, durationS) {
  const minutes = Math.max(0.5, (Number(durationS) || 180) / 60);
  return Math.round(((est && est['clip:base']) || 1200) + ((est && est['clip:minute']) || 4400) * minutes);
}
