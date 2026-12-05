// Point d'entrée du Worker Vocalia : API JSON pour le site, relais des médias, Cron Trigger.
import { bearer, checkMedia, checkToken, issueToken, signMedia, verifyPassword } from './auth.js';
import { Kaggle } from './kaggle.js';
import { IMPORT_MAX_BYTES, IMPORT_TYPES } from './engine.js';
import { json, newId } from './util.js';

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
    'access-control-allow-headers': 'authorization, content-type, range, x-title, x-duration, x-file-name',
    'access-control-expose-headers': 'content-length, content-range, accept-ranges',
    'access-control-max-age': '86400',
    vary: 'origin',
  };
}

async function readJson(request) {
  try {
    const text = await request.text();
    if (text.length > 64_000) return null;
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
  if (c.kind === 'clip' && c.video) {
    out.media = {
      video: base + (await signMedia(env, `/api/media/${c.id}/video`)),
      download: base + (await signMedia(env, `/api/media/${c.id}/video-dl`)),
      poster: c.video.poster ? base + (await signMedia(env, `/api/media/${c.id}/poster`)) : null,
    };
  }
  return out;
}

const MEDIA = {
  audio: { field: 'audio', type: 'audio/mpeg', ext: 'mp3' },
  'audio-dl': { field: 'audio', type: 'audio/mpeg', ext: 'mp3', download: true },
  video: { field: 'video', type: 'video/mp4', ext: 'mp4' },
  'video-dl': { field: 'video', type: 'video/mp4', ext: 'mp4', download: true },
  poster: { field: 'video', type: 'image/jpeg', ext: 'jpg', poster: true },
};

const urlCache = new Map(); // URL signées Kaggle, valables un moment : évite un appel d'API par requête Range

function fileName(title, ext) {
  const base = String(title || 'vocalia').normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^A-Za-z0-9 _-]+/g, '').trim().replace(/\s+/g, '-').slice(0, 60);
  return `${base || 'vocalia'}.${ext}`;
}

async function media(request, env, id, kind, params) {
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
      const name = fileName(c.title, ext);
      h.set('content-disposition', `attachment; filename="${name}"; filename*=UTF-8''${encodeURIComponent(name)}`);
    }
    return new Response(up.body, { status: up.status, headers: h });
  }
  const file = spec.poster ? item.poster : item.file;
  if (!file) return json({ error: 'Fichier introuvable' }, 404);
  const key = `${c.kernel}|${item.version}|${file}`;
  let url = urlCache.get(key);
  if (!url || url.at < Date.now() - 10 * 60_000) {
    const u = await new Kaggle(env).fileUrl(c.kernel, item.version, file);
    if (!u) return json({ error: 'Fichier introuvable chez Kaggle' }, 404);
    url = { u, at: Date.now() };
    urlCache.set(key, url);
  }
  const headers = {};
  const range = request.headers.get('range');
  if (range) headers.range = range;
  const up = await fetch(url.u, { headers });
  if (!up.ok && up.status !== 206) {
    urlCache.delete(key);
    return json({ error: 'Fichier indisponible' }, 502);
  }
  const h = new Headers();
  h.set('content-type', spec.type);
  for (const name of ['content-length', 'content-range', 'accept-ranges', 'etag', 'last-modified']) {
    const v = up.headers.get(name);
    if (v) h.set(name, v);
  }
  if (!h.has('accept-ranges')) h.set('accept-ranges', 'bytes');
  h.set('cache-control', 'private, max-age=3600');
  if (spec.download) {
    const name = fileName(c.title, spec.ext);
    h.set('content-disposition', `attachment; filename="${name}"; filename*=UTF-8''${encodeURIComponent(name)}`);
  }
  return new Response(up.body, { status: up.status, headers: h });
}

// Import d'une chanson (MP3...) : le corps de la requête est transmis tel quel, en flux, au Durable Object « Files ».
async function importSong(request, env, hub, base) {
  const type = (request.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
  const len = parseInt(request.headers.get('content-length') || '0', 10);
  if (!IMPORT_TYPES.includes(type)) return json({ error: 'Ce fichier n\'est pas un son reconnu. Choisis un fichier MP3.' }, 415);
  if (len > IMPORT_MAX_BYTES) return json({ error: 'Le fichier est trop gros (30 Mo au plus).' }, 413);
  if (!request.body) return json({ error: 'Fichier vide' }, 400);
  const dec = (h) => { try { return decodeURIComponent(request.headers.get(h) || ''); } catch { return ''; } };
  const id = newId();
  const put = await filesOf(env, id).fetch('https://files/put', { method: 'PUT', body: request.body, headers: { 'x-max-bytes': String(IMPORT_MAX_BYTES) } });
  const stored = await put.json().catch(() => ({ ok: false }));
  if (!stored.ok) return json({ error: put.status === 413 ? 'Le fichier est trop gros (30 Mo au plus).' : 'L\'envoi du fichier a échoué, réessaie.' }, put.status === 413 ? 413 : 400);
  const res = await hub.act('importSong', { id, title: dec('x-title'), fileName: dec('x-file-name'), mime: type, sizeBytes: stored.size, durationS: parseFloat(request.headers.get('x-duration') || '0') || null });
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
