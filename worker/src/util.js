// Petits outils partagés (encodages, HMAC, JSON).
const enc = new TextEncoder();

export function b64url(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let s = '';
  for (let i = 0; i < arr.length; i++) s += String.fromCharCode(arr[i]);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function b64urlDecode(str) {
  const s = str.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((str.length + 3) % 4);
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function b64encodeUtf8(text) {
  const bytes = enc.encode(text);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

// Clé HMAC importée une seule fois par secret et par isolat (/api/state signe plusieurs liens par création, toutes
// les 15 s : réimporter la clé à chaque signature coûtait du temps de calcul pour rien).
// La clé résolue (CryptoKey) est gardée, pas la promesse : rien d'une requête n'attend sur une autre.
const hmacKeys = new Map();
async function hmacKey(secret) {
  let key = hmacKeys.get(secret);
  if (!key) {
    key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
    if (hmacKeys.size >= 8) hmacKeys.clear(); // quelques secrets au plus (session, tests)
    hmacKeys.set(secret, key);
  }
  return key;
}

export async function hmac(secret, data) {
  return b64url(await crypto.subtle.sign('HMAC', await hmacKey(secret), enc.encode(data)));
}

export function safeEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}

// Identifiant court, en minuscules (il sert aussi dans le nom des notebooks Kaggle).
export function newId(len = 10) {
  const alphabet = 'abcdefghijkmnpqrstuvwxyz23456789';
  const bytes = crypto.getRandomValues(new Uint8Array(len));
  return Array.from(bytes, (b) => alphabet[b % alphabet.length]).join('');
}

export function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...headers },
  });
}

export function clampText(v, max) {
  if (typeof v !== 'string') return '';
  return v.replace(/\u0000/g, '').trim().slice(0, max);
}

// Comme clampText, sans laisser une moitié d'emoji à la coupure : un caractère hors du plan de base (emoji, certains
// idéogrammes) compte pour deux unités en JavaScript, et sa première moitié seule rend le texte invalide (le site ne
// peut plus l'envoyer, le notebook ne peut plus l'écrire). Pour les titres d'import seulement.
export function clampTextWhole(v, max) {
  return clampText(v, max).replace(/[\uD800-\uDBFF]$/, '');
}

export function oneOf(v, allowed, fallback) {
  return allowed.includes(v) ? v : fallback;
}

// ---------- noms des fichiers téléchargés ----------
// Signes de voyelles et de cantillation hébreux (nikoud ; le maqaf U+05BE est traité à part) et voyelles
// arabes : retirés du nom de fichier, qui reste lisible sans eux et plus simple à retrouver.
const RTL_MARKS = /[\u0591-\u05BD\u05BF-\u05C7\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]/g;
const toWords = (s) => s.split(/[\s_-]+/).filter(Boolean).join('-');

// Deux noms pour un téléchargement : `unicode` garde le vrai titre (accents, hébreu, arabe), `ascii` sert aux
// navigateurs qui ne lisent que filename="…" (en-têtes HTTP limités à Latin-1). Un titre qui n'est pas en
// lettres latines donne le nom de repli en ASCII plutôt qu'un titre amputé ; un titre vide, le repli partout.
// Ne garde que lettres, chiffres, « - » et « _ » : ni caractère de contrôle bidirectionnel (U+202E…), ni
// chemin, ni ponctuation réservée par Windows.
export function downloadNames(title, fallback = 'Vocalia') {
  const clean = String(title || '').normalize('NFC')
    .replace(/\u05BE/g, ' ') // maqaf : trait d'union hébreu
    .replace(RTL_MARKS, '')
    .replace(/\p{M}/gu, '') // signes combinants restants (après NFC, les accents latins sont déjà composés)
    .replace(/[^\p{L}\p{N}_-]+/gu, ' ');
  const unicode = toWords(Array.from(toWords(clean)).slice(0, 60).join('')) || fallback;
  const latinOnly = !/[^\p{Script=Latin}\p{N}_-]/u.test(unicode);
  const folded = unicode.replace(/œ/g, 'oe').replace(/Œ/g, 'OE').replace(/æ/g, 'ae').replace(/Æ/g, 'AE').replace(/ß/g, 'ss')
    .normalize('NFD').replace(/\p{M}/gu, '').replace(/[^A-Za-z0-9_-]+/g, ' ');
  const ascii = (latinOnly && toWords(folded)) || fallback;
  return { unicode, ascii };
}

// En-tête Content-Disposition (RFC 6266 et RFC 5987) : valeur 100 % ASCII, donc acceptée par Headers.set().
export function contentDisposition(title, ext, fallback) {
  const { unicode, ascii } = downloadNames(title, fallback);
  const e = String(ext || 'bin').toLowerCase().replace(/[^a-z0-9]/g, '') || 'bin';
  const star = encodeURIComponent(`${unicode}.${e}`).replace(/['()*!]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);
  return `attachment; filename="${ascii}.${e}"; filename*=UTF-8''${star}`;
}
