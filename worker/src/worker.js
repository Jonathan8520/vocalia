// Point d'entrée du Worker Vocalia : API JSON pour le site, relais des médias, Cron Trigger.
import { bearer, checkMedia, checkPart, checkToken, issueToken, signMedia, verifyPassword } from './auth.js';
import { Kaggle } from './kaggle.js';
import { IMPORT_MAX_BYTES, IMPORT_TYPES, kernelsOf, safeOutputName } from './engine.js';
import { contentDisposition, json, newId } from './util.js';

export { Hub } from './hub.js';
export { Files } from './files.js';

const hubOf = (env) => env.HUB.get(env.HUB.idFromName('vocalia'));
const filesOf = (env, id) => env.FILES.get(env.FILES.idFromName(id));

function corsHeaders(request, env) {
  const origin = request.headers.get('origin') || '';
  const allowed = String(env.ALLOWED_ORIGINS || '').split(',').map((s) => s.trim()).filter(Boolean);
  if (!allowed.includes(origin)) return {};
  return {
    'access-control-allow-origin': origin,
    'access-control-allow-methods': 'GET, POST, PUT, DELETE, OPTIONS',
    'access-control-allow-headers': 'authorization, content-type, range, x-title, x-duration, x-file-name, x-lyrics, x-language',
    'access-control-expose-headers': 'content-length, content-range, accept-ranges',
    'access-control-max-age': '86400',
    vary: 'origin',
  };
}

// Corps d'une requête lu au plus jusqu'à `max` octets (jamais tout un corps énorme en mémoire) : texte, ou null
// s'il dépasse (Content-Length annoncé trop grand, ou flux plus long que prévu).
export async function readLimited(request, max) {
  const len = request.headers.get('content-length');
  if (len !== null && !(/^\d{1,12}$/.test(len) && parseInt(len, 10) <= max)) return null;
  if (!request.body) return '';
  const reader = request.body.getReader();
  const chunks = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > max) {
      await reader.cancel().catch(() => {});
      return null;
    }
    chunks.push(value);
  }
  const all = new Uint8Array(n);
  let o = 0;
  for (const c of chunks) {
    all.set(c, o);
    o += c.byteLength;
  }
  return new TextDecoder().decode(all);
}

const JSON_MAX_BYTES = 64_000;
const PROGRESS_MAX_BYTES = 4096;

async function readJson(request) {
  try {
    const text = await readLimited(request, JSON_MAX_BYTES);
    if (text === null) return null;
    return text ? JSON.parse(text) : {};
  } catch {
    return null;
  }
}

// Ajoute aux créations les URL signées de leurs médias.
async function withMedia(env, base, c) {
  const out = { ...c };
  if (c.kind === 'song' && c.audio) {
    out.media = {
      audio: base + (await signMedia(env, `/api/media/${c.id}/audio`)),
      download: base + (await signMedia(env, `/api/media/${c.id}/audio-dl`)),
    };
  }
  if (c.kind === 'clip' && (c.video || (c.images && c.images.count))) {
    const m = {};
    if (c.video) {
      m.video = base + (await signMedia(env, `/api/media/${c.id}/video`));
      m.download = base + (await signMedia(env, `/api/media/${c.id}/video-dl`));
      m.poster = c.video.poster ? base + (await signMedia(env, `/api/media/${c.id}/poster`)) : null;
      // Karaoké actif : même clip sans les paroles incrustées.
      m.plain = c.video.plain ? base + (await signMedia(env, `/api/media/${c.id}/video-plain`)) : null;
      m.plainDownload = c.video.plain ? base + (await signMedia(env, `/api/media/${c.id}/video-plain-dl`)) : null;
    }
    // Images clés de la phase 1 (« Voici les images de ton clip ») : une seule signature pour toutes.
    if (c.images && c.images.count) {
      const signed = base + (await signMedia(env, `/api/media/${c.id}/key`));
      m.keys = Array.from({ length: c.images.count }, (_, i) => `${signed}&i=${i}`);
    }
    out.media = m;
  }
  return out;
}

// fallback : nom du fichier téléchargé quand le titre ne donne rien de lisible (vide, emojis seuls...).
const MEDIA = {
  audio: { field: 'audio', type: 'audio/mpeg', ext: 'mp3' },
  'audio-dl': { field: 'audio', type: 'audio/mpeg', ext: 'mp3', download: true, fallback: 'Vocalia-chanson' },
  video: { field: 'video', type: 'video/mp4', ext: 'mp4' },
  'video-dl': { field: 'video', type: 'video/mp4', ext: 'mp4', download: true, fallback: 'Vocalia-clip' },
  'video-plain': { field: 'video', type: 'video/mp4', ext: 'mp4', plain: true },
  'video-plain-dl': { field: 'video', type: 'video/mp4', ext: 'mp4', plain: true, download: true, fallback: 'Vocalia-clip-sans-paroles', suffix: ' sans paroles' },
  poster: { field: 'video', type: 'image/jpeg', ext: 'jpg', poster: true },
  key: { field: 'images', key: true }, // ?i=<n> : n-ième image clé de la phase 1
};

const TYPES = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', mp4: 'video/mp4', json: 'application/json', wav: 'audio/wav', flac: 'audio/flac', mp3: 'audio/mpeg', m4a: 'audio/mp4' };
const typeOf = (file) => TYPES[(String(file).match(/\.([a-z0-9]{2,4})$/i) || [null, ''])[1].toLowerCase()] || 'application/octet-stream';

// Liste des fichiers de sortie d'une version (ListKernelSessionOutput, URL signées valables un moment), gardée
// 10 min par « notebook|version » : un seul appel à l'API Kaggle pour toutes les images clés, les plans relus par
// une suite et les requêtes Range d'une vidéo. Un fichier absent d'une liste de plus d'une minute la fait relire.
const LIST_TTL_MS = 10 * 60_000;
const LIST_MAX = 40;
const listCache = new Map();

async function outputUrl(env, kernel, version, file) {
  const key = `${kernel}|${version}`;
  const now = Date.now();
  let hit = listCache.get(key);
  if (hit && (hit.at < now - LIST_TTL_MS || (!hit.files.has(file) && hit.at < now - 60_000))) hit = null;
  if (!hit) {
    const files = new Map((await new Kaggle(env).outputs(kernel, version)).map((f) => [f.fileName, f.url]));
    hit = { at: now, files };
    listCache.delete(key);
    listCache.set(key, hit);
    while (listCache.size > LIST_MAX) listCache.delete(listCache.keys().next().value);
  }
  return hit.files.get(file) || null;
}

// Fichier à relayer pour un média : notebook, version, nom du fichier (null si absent).
function mediaSource(c, item, spec, params) {
  if (spec.key) {
    const i = /^\d{1,4}$/.test(params.get('i') || '') ? parseInt(params.get('i'), 10) : -1;
    const file = Array.isArray(item.files) ? item.files[i] : null;
    return safeOutputName(file) ? { kernel: item.kernel, version: item.version, file, type: typeOf(file) } : null;
  }
  const file = spec.poster ? item.poster : spec.plain ? item.plain : item.file;
  return file ? { kernel: item.kernel || c.kernel, version: item.version, file, type: spec.type } : null;
}

// Relais d'un fichier de sortie Kaggle (le token reste dans le Worker), requêtes Range comprises.
async function relay(request, env, src, { disposition = null, cache = 'private, max-age=3600' } = {}) {
  const u = await outputUrl(env, src.kernel, src.version, src.file);
  if (!u) return json({ error: 'Fichier introuvable chez Kaggle' }, 404);
  const headers = {};
  const range = request.headers.get('range');
  if (range) headers.range = range;
  const up = await fetch(u, { headers });
  if (!up.ok && up.status !== 206) {
    listCache.delete(`${src.kernel}|${src.version}`); // URL signée expirée : liste relue à la prochaine demande
    return json({ error: 'Fichier indisponible' }, 502);
  }
  const h = new Headers();
  h.set('content-type', src.type);
  for (const name of ['content-length', 'content-range', 'accept-ranges', 'etag', 'last-modified']) {
    const v = up.headers.get(name);
    if (v) h.set(name, v);
  }
  if (!h.has('accept-ranges')) h.set('accept-ranges', 'bytes');
  h.set('cache-control', cache);
  if (disposition) h.set('content-disposition', disposition);
  return new Response(up.body, { status: up.status, headers: h });
}

async function media(request, env, id, kind, params) {
  if (kind === 'part') return part(request, env, id, params);
  const spec = MEDIA[kind];
  if (!spec) return json({ error: 'Inconnu' }, 404);
  if (!(await checkMedia(env, `/api/media/${id}/${kind}`, params.get('exp'), params.get('sig')))) return json({ error: 'Lien expiré' }, 403);
  const c = await hubOf(env).get(id);
  const item = c && c[spec.field];
  if (!item) return json({ error: 'Fichier introuvable' }, 404);
  if (item.store === 'files') {
    const up = await filesOf(env, c.id).fetch('https://files/get', { headers: { range: request.headers.get('range') || '', 'x-type': item.mime || spec.type } });
    const h = new Headers(up.headers);
    h.set('cache-control', 'private, max-age=3600');
    if (spec.download) {
      const ext = (item.file.match(/\.([a-z0-9]{2,4})$/i) || [null, spec.ext])[1].toLowerCase();
      h.set('content-disposition', contentDisposition(c.title, ext, spec.fallback));
    }
    return new Response(up.body, { status: up.status, headers: h });
  }
  const src = mediaSource(c, item, spec, params);
  if (!src) return json({ error: 'Fichier introuvable' }, 404);
  return relay(request, env, src, { disposition: spec.download ? contentDisposition(`${c.title || ''}${spec.suffix || ''}`, spec.ext, spec.fallback) : null });
}

// Relais pour le notebook d'un clip : fichier `f` de la version `v` d'un des notebooks du clip (suite après une
// session en erreur, ou montage de la sortie précédente qui ne donne pas la bonne version). Lien signé par le Worker.
async function part(request, env, id, params) {
  const k = params.get('k') || '';
  const v = params.get('v') || '';
  const f = params.get('f') || '';
  if (!/^vocalia-v-[a-z0-9-]{6,40}$/.test(k) || !/^\d{1,6}$/.test(v) || !safeOutputName(f)) return json({ error: 'Requête invalide' }, 400);
  if (!(await checkPart(env, id, k, v, params.get('exp'), params.get('sig')))) return json({ error: 'Lien expiré' }, 403);
  const c = await hubOf(env).get(id);
  if (!c || c.kind !== 'clip' || !kernelsOf(c).includes(k)) return json({ error: 'Fichier introuvable' }, 404);
  return relay(request, env, { kernel: k, version: parseInt(v, 10), file: f, type: typeOf(f) }, { cache: 'private, no-store' });
}

// Avancement d'un clip ou d'une chanson envoyé par son notebook (lien signé progress_url, sans jeton de session).
// Réponse {stop: false} ou {stop: true} (création supprimée : le notebook s'arrête proprement, entre deux plans d'un
// clip, au début de l'étape suivante d'une chanson).
async function progress(request, env, jobId, params) {
  if (!(await checkMedia(env, `/api/progress/${jobId}`, params.get('exp'), params.get('sig')))) return json({ error: 'Lien expiré' }, 403);
  let body;
  try {
    // 4 096 octets au plus (Content-Length vérifié avant toute lecture, puis flux lu avec la même limite).
    const text = await readLimited(request, PROGRESS_MAX_BYTES);
    if (text === null) return json({ error: 'Trop long' }, 413);
    body = text ? JSON.parse(text) : {};
  } catch {
    return json({ error: 'Requête invalide' }, 400);
  }
  const res = await hubOf(env).progress(jobId, body && typeof body === 'object' && !Array.isArray(body) ? body : {});
  return json({ ok: true, stop: !!(res && res.stop) });
}

const HEADER_MAX = [['x-title', 2048], ['x-file-name', 2048], ['x-lyrics', 12_000], ['x-language', 16], ['x-duration', 32]];

// Import d'une chanson (MP3...) : le corps de la requête est transmis tel quel, en flux, au Durable Object « Files ».
async function importSong(request, env, hub, base) {
  const type = (request.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
  const len = parseInt(request.headers.get('content-length') || '0', 10);
  if (!IMPORT_TYPES.includes(type)) return json({ error: 'Ce fichier n\'est pas un son reconnu. Choisis un fichier MP3.' }, 415);
  if (len > IMPORT_MAX_BYTES) return json({ error: 'Le fichier est trop gros (30 Mo au plus).' }, 413);
  // En-têtes bornés avant tout traitement (le titre est nettoyé par des expressions régulières dans le Durable
  // Object unique) : le site envoie au plus file.name (255 octets), un titre de 80 caractères et des paroles
  // courtes encodées (6 000 caractères, sinon envoyées après par PUT).
  for (const [h, max] of HEADER_MAX) if ((request.headers.get(h) || '').length > max) return json({ error: 'Le nom du fichier ou le titre est trop long.' }, 400);
  if (!request.body) return json({ error: 'Fichier vide' }, 400);
  const dec = (h) => { try { return decodeURIComponent(request.headers.get(h) || ''); } catch { return ''; } };
  const id = newId();
  const put = await filesOf(env, id).fetch('https://files/put', { method: 'PUT', body: request.body, headers: { 'x-max-bytes': String(IMPORT_MAX_BYTES) } });
  const stored = await put.json().catch(() => ({ ok: false }));
  if (!stored.ok) return json({ error: put.status === 413 ? 'Le fichier est trop gros (30 Mo au plus).' : 'L\'envoi du fichier a échoué, réessaie.' }, put.status === 413 ? 413 : 400);
  // Paroles (facultatives, encodées comme le titre) et langue chantée (facultative) données à l'import.
  const res = await hub.act('importSong', {
    id, title: dec('x-title'), fileName: dec('x-file-name'), mime: type, sizeBytes: stored.size, durationS: parseFloat(request.headers.get('x-duration') || '0') || null,
    lyrics: dec('x-lyrics'), language: (request.headers.get('x-language') || '').trim() || null,
  });
  if (res && res.__error) {
    await filesOf(env, id).fetch('https://files/', { method: 'DELETE' });
    return json({ error: res.__error }, res.status || 400);
  }
  return json(await withMedia(env, base, res));
}

async function route(request, env) {
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, '');
  const method = request.method;
  const hub = hubOf(env);
  const base = env.PUBLIC_API_BASE || url.origin;

  if (path === '/api/health') return json({ ok: true });

  if (path === '/api/login' && method === 'POST') {
    const ip = request.headers.get('cf-connecting-ip') || 'inconnu';
    if (!(await hub.loginAllowed(ip))) return json({ error: 'Trop d\'essais. Réessaie dans un quart d\'heure.' }, 429);
    const body = await readJson(request);
    const ok = !!body && (await verifyPassword(body.password, env.SITE_PASSWORD_HASH));
    await hub.loginResult(ip, ok);
    if (!ok) return json({ error: 'Mot de passe incorrect' }, 401);
    return json(await issueToken(env));
  }

  const m = path.match(/^\/api\/media\/([a-z0-9]{6,16})\/([a-z-]+)$/);
  if (m && (method === 'GET' || method === 'HEAD')) return media(request, env, m[1], m[2], url.searchParams);

  const pr = path.match(/^\/api\/progress\/([a-z0-9]{6,16})$/);
  if (pr && method === 'POST') return progress(request, env, pr[1], url.searchParams);

  if (!(await checkToken(env, bearer(request)))) return json({ error: 'Session expirée', login: true }, 401);

  if (path === '/api/state' && method === 'GET') {
    const st = await hub.state();
    st.creations = await Promise.all(st.creations.map((c) => withMedia(env, base, c)));
    return json(st);
  }

  if (path === '/api/imports' && method === 'POST') return importSong(request, env, hub, base);

  let action = null;
  let args = {};
  const body = method === 'POST' || method === 'PUT' ? await readJson(request) : {};
  if (body === null) return json({ error: 'Requête invalide' }, 400);
  let r;
  if (path === '/api/songs' && method === 'POST') [action, args] = ['createSong', { input: body }];
  else if ((r = path.match(/^\/api\/songs\/([a-z0-9]+)$/)) && method === 'PUT') [action, args] = ['saveLyrics', { id: r[1], input: body }];
  else if ((r = path.match(/^\/api\/songs\/([a-z0-9]+)\/lyrics$/)) && method === 'POST') [action, args] = ['newLyrics', { id: r[1] }];
  else if ((r = path.match(/^\/api\/songs\/([a-z0-9]+)\/lyrics\/choose$/)) && method === 'POST') [action, args] = ['chooseLyrics', { id: r[1], index: body.index }];
  else if ((r = path.match(/^\/api\/songs\/([a-z0-9]+)\/generate$/)) && method === 'POST') [action, args] = ['generateSong', { id: r[1] }];
  else if ((r = path.match(/^\/api\/songs\/([a-z0-9]+)\/clips$/)) && method === 'POST') [action, args] = ['createClip', { id: r[1], input: body }];
  else if ((r = path.match(/^\/api\/creations\/([a-z0-9]+)\/retry$/)) && method === 'POST') [action, args] = ['retry', { id: r[1] }];
  else if ((r = path.match(/^\/api\/songs\/([a-z0-9]+)\/title$/)) && method === 'PUT') [action, args] = ['renameSong', { id: r[1], title: body.title }];
  else if ((r = path.match(/^\/api\/creations\/([a-z0-9]+)$/)) && method === 'DELETE') [action, args] = ['remove', { id: r[1] }];
  if (!action) return json({ error: 'Introuvable' }, 404);
  const res = await hub.act(action, args);
  if (res && res.__error) return json({ error: res.__error }, res.status || 400);
  return json(res && res.kind ? await withMedia(env, base, res) : res);
}

export default {
  async fetch(request, env) {
    const cors = corsHeaders(request, env);
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
    let res;
    try {
      res = await route(request, env);
    } catch (err) {
      console.error(err && err.stack ? err.stack : err);
      res = json({ error: 'Petit souci technique, réessaie dans un instant.' }, 500);
    }
    const out = new Response(res.body, res);
    for (const [k, v] of Object.entries(cors)) out.headers.set(k, v);
    out.headers.set('x-content-type-options', 'nosniff');
    return out;
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(hubOf(env).cron());
  },
};
