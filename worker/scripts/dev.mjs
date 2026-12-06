// Prévisualisation locale du site avec le vrai code du Worker et un faux Kaggle (aucun GPU, aucun secret).
//   cd worker && npm run dev        puis ouvrir http://localhost:8080  (mot de passe : vocalia)
// Les jobs « se terminent » au bout de DEV_DELAY secondes (8 par défaut) avec des résultats fictifs.
// Mots-clés dans la description pour essayer les cas particuliers :
//   « erreur »      le notebook échoue ;
//   « occupé »      Kaggle refuse d'abord le lancement faute de machine libre (« En attente d'une machine ») ;
//   « sans synchro » la chanson arrive sans horodatage des vers (paroles fixes).
import { registerHooks } from 'node:module';
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { extname, join, normalize, resolve } from 'node:path';
import { randomBytes } from 'node:crypto';

registerHooks({
  resolve(spec, ctx, next) {
    if (spec === 'cloudflare:workers') {
      return { url: 'data:text/javascript,export class DurableObject{constructor(ctx,env){this.ctx=ctx;this.env=env;}}', shortCircuit: true };
    }
    return next(spec, ctx);
  },
});

const ROOT = resolve(import.meta.dirname, '..', '..');
const SITE = join(ROOT, 'site');
const PORT = parseInt(process.env.PORT || '8080', 10);
const DELAY = parseFloat(process.env.DEV_DELAY || '8') * 1000;
const PASSWORD = process.env.DEV_PASSWORD || 'vocalia';

const { default: worker } = await import('../src/worker.js');
const { Hub } = await import('../src/hub.js');
const { Files } = await import('../src/files.js');
const { Engine, lyricVerses } = await import('../src/engine.js');
const { KaggleError } = await import('../src/kaggle.js');
const { hashPassword } = await import('../src/auth.js');
const { contentDisposition } = await import('../src/util.js');

// Stockage du Durable Object en mémoire.
class MemStorage {
  constructor() {
    this.m = new Map();
    this.alarm = null;
  }
  async get(k) { return structuredClone(this.m.get(k)); }
  async put(k, v) { this.m.set(k, structuredClone(v)); }
  async delete(k) { return this.m.delete(k); }
  async list({ prefix = '' } = {}) {
    return new Map([...this.m].filter(([k]) => k.startsWith(prefix)).sort(([a], [b]) => (a < b ? -1 : 1)).map(([k, v]) => [k, structuredClone(v)]));
  }
  async deleteAll() { this.m.clear(); }
  async getAlarm() { return this.alarm; }
  async setAlarm(at) {
    this.alarm = at;
    clearTimeout(this.t);
    this.t = setTimeout(async () => {
      this.alarm = null;
      try { await hub.alarm(); } catch (e) { console.error(e); }
    }, Math.min(Math.max(0, at - Date.now()), 2000));
  }
}

const LYRICS = [
  "[Couplet]\nDans le jardin de ton enfance\nLes roses chantent ton prénom\nOn a gardé chaque silence\nComme un trésor dans la maison\n\n[Refrain]\nJoyeux anniversaire, toi qui fais briller nos jours\nOn lève nos verres, on t'offre tout notre amour\n\n[Couplet]\nLes vacances au bord de la mer\nTes éclats de rire au soleil\nTu nous apprends à tout refaire\nChaque matin est un réveil\n\n[Refrain]\nJoyeux anniversaire, toi qui fais briller nos jours\nOn lève nos verres, on t'offre tout notre amour",
  "[Couplet]\nIl était une fois une étoile\nQui dansait sur le toit des maisons\nElle a cousu pour toi une voile\nPour voguer au-delà des saisons\n\n[Refrain]\nC'est ta fête, ton jour, ton heure\nOn chante fort pour ton bonheur\n\n[Pont]\nEt si le temps passe trop vite\nOn gardera cette chanson",
];

// Chanson en hébreu (alphabet hébreu sans nikoud, balises en anglais, comme le demande le pipeline).
const HEBREW = (chorus) => `[Verse]\nהיום יום הולדת, השמש זורחת\nכל המשפחה כאן, השולחן ערוך\nנדליק את הנרות ונשיר יחד\n\n[Chorus]\n${chorus}\n\n[Verse]\nבכל יום את מלמדת אותנו לאהוב\nגם בימים קשים, גם זו לטובה\n\n[Chorus]\n${chorus}`;
// Mélange : quelques mots de l'autre langue, choisis selon le thème de la description (jamais une
// expression fétiche), écrits en lettres latines avec la graphie française usuelle.
const MIX_SAMPLES = { en: 'Happy birthday', es: 'Feliz cumpleaños', it: 'Tanti auguri', ar: 'Mabrouk', yi: 'Mazel tov' };
const HE_THEMES = [
  [/hanouk|hanouc|chanouk|sevivon|sévivon|hanoukia/i, "'Hag 'Hanouka saméa'h", 'Les bougies de Hanouka'],
  [/pessa|pâque|paque|seder/i, "'Hag Pessa'h saméa'h", 'La table du seder'],
  [/roch|rosh|hachana|nouvel an juif/i, 'Chana tova', 'Une douce année'],
  [/pourim/i, "'Hag Pourim saméa'h", 'Le carnaval de Pourim'],
  [/chabbat|shabbat/i, 'Chabbat chalom', 'Les bougies du vendredi'],
  [/mariage|mariés|mariée|noces/i, 'Mazal tov', 'Le plus beau des jours'],
];
function hebrewMix(description) {
  const [, expr, title] = HE_THEMES.find(([re]) => re.test(description || '')) || [null, 'Mazal tov', 'Une fête pour toi'];
  const lyrics = `[Couplet]\nCe soir on allume la lumière\nToute la famille est réunie\nOn chante ensemble comme hier\nLe cœur rempli de mélodies\n\n[Refrain]\n${expr}, on chante pour toi\nLa joie est là, tout près de moi\n\n[Couplet]\nLes enfants rient dans la maison\nLes souvenirs dansent avec nous\nOn garde au cœur cette chanson\nQui nous rassemble malgré tout\n\n[Refrain]\n${expr}, on chante pour toi\nLa joie est là, tout près de moi`;
  return { title, lyrics, caption: 'warm french pop, female vocals', mix_expressions: [expr] };
}

// Paroles fictives selon la langue (job.language) et le mélange (job.mix) demandés.
function fakeLyrics(job, n) {
  const expr = MIX_SAMPLES[job.mix] || '';
  const mixMeta = expr ? { mix_expressions: [expr] } : {};
  if (job.language === 'he') {
    const chorus = `יום הולדת שמח, אמא שלי\n${expr ? `${expr}, ` : 'מזל טוב, מזל טוב, '}את האור שלי`;
    // Traduction française écrite par le parolier (meta.translation), affichée sous les paroles.
    const translation = "[Couplet]\nCe matin le soleil se lève pour toi\nTa maison est pleine de rires\n\n[Refrain]\nJoyeux anniversaire, ma maman\nFélicitations, tu es ma lumière";
    return { title: 'יום הולדת שמח', lyrics: HEBREW(chorus), caption: 'warm pop, female vocals, Hebrew lyrics', translation, ...mixMeta };
  }
  if (job.mix === 'he') return hebrewMix(job.description);
  let lyrics = LYRICS[n % LYRICS.length];
  if (expr) lyrics = lyrics.replace(/On lève nos verres/g, expr).replace("C'est ta fête,", `${expr}, c'est`);
  return { title: (n + 1) % 2 ? 'Le jardin de nos étés' : 'Une étoile pour toi', lyrics, caption: 'warm french pop, female vocals', ...mixMeta };
}

// Horodatages des vers comme les produirait Whisper (meta.lyrics_timing) : vers régulièrement espacés sur la
// durée de l'audio. Un vers du milieu reste sans horodatage, comme quand Whisper ne l'a pas entendu.
const r2 = (x) => Math.round(x * 100) / 100;
function fakeTiming(lyrics, durationS) {
  const count = lyricVerses(lyrics).length;
  if (!count) return null;
  const dur = Number(durationS) > 10 ? Number(durationS) : 64;
  const start = Math.min(4, dur * 0.08);
  const slot = (dur - 2 - start) / count;
  const skip = count >= 6 ? Math.floor(count / 2) : -1;
  const lines = [];
  for (let n = 0; n < count; n++) if (n !== skip) lines.push({ n, t: r2(start + n * slot), e: r2(start + (n + 0.85) * slot) });
  return { v: 1, lines, confidence: 0.86 };
}

// Paroles « reconnues » d'une chanson importée (strophes séparées par une ligne vide, sans balise).
const TRANSCRIBED = "Paroles reconnues pendant le clip\nUne ligne après l'autre\nChacune à son moment\nDans la chanson importée\n\nTouche une ligne pour l'écouter\nLa musique repart de là\nC'est une simulation\nLa la la";

// Faux Kaggle : chaque push « tourne » DELAY ms puis renvoie un résultat plausible.
class FakeKaggle {
  constructor(clock) {
    this.clock = clock;
    this.runs = new Map();
    this.refusals = new Map(); // refus « machine occupée » déjà faits, par notebook
    this.n = 0;
  }
  async push(req) {
    const job = JSON.parse(Buffer.from(req.code.match(/b64decode\("([^"]+)"\)/)[1], 'base64').toString('utf8'));
    // « occupé » dans la description : les 4 premiers lancements sont refusés, comme quand le compte a déjà
    // 2 sessions GPU en cours (le Worker garde la demande en attente sans compter d'échec).
    if (/occup/i.test(job.description || job.songDescription || '') && (this.refusals.get(req.slug) || 0) < 4) {
      this.refusals.set(req.slug, (this.refusals.get(req.slug) || 0) + 1);
      console.log(`[kaggle simulé] ${req.slug} refusé : machines occupées`);
      throw new KaggleError('SaveKernel : Maximum batch GPU session count of 2 reached.', 400);
    }
    const prev = this.runs.get(req.slug);
    const version = (prev ? prev.version : 0) + 1;
    this.runs.set(req.slug, { version, job, at: Date.now() });
    console.log(`[kaggle simulé] ${req.slug} v${version} (${job.type})`);
    return { version };
  }
  async status(slug) {
    const r = this.runs.get(slug);
    if (!r) return { status: 'QUEUED' };
    if (r.job.description && /erreur/i.test(r.job.description)) return { status: 'ERROR', failure: 'erreur simulée' };
    return { status: Date.now() - r.at > DELAY ? 'COMPLETE' : 'RUNNING' };
  }
  async readJson(slug, version) {
    const r = this.runs.get(slug);
    if (!r || r.version !== version) return null;
    const type = r.job.type;
    if (type === 'lyrics') return { ok: true, type, meta: fakeLyrics(r.job, this.n++) };
    if (type === 'song') {
      const meta = { duration_s: 64, lyrics_timing: /sans synchro/i.test(r.job.description || '') ? null : fakeTiming(r.job.lyrics, 64) };
      return { ok: true, type, outputs: { audio: 'chanson.mp3', size_bytes: 1_200_000 }, meta, qa: {} };
    }
    if (type === 'clip') {
      const meta = { duration_s: 64 };
      if (r.job.audio && r.job.audio.kind === 'url') {
        // Comme le ferait le notebook : télécharge la chanson importée par le lien signé.
        const res = await fetch(r.job.audio.url);
        meta.source_bytes = res.ok ? (await res.arrayBuffer()).byteLength : `erreur ${res.status}`;
        console.log(`[kaggle simulé] chanson importée téléchargée : ${meta.source_bytes} octets`);
        meta.lyrics_transcribed = TRANSCRIBED;
        meta.lyrics_timing = fakeTiming(TRANSCRIBED, r.job.songDurationS);
      }
      return { ok: true, type, outputs: { video: 'clip.mp4', poster: 'poster.jpg', size_bytes: 8_000_000 }, meta, qa: {} };
    }
    return { ok: false, error: 'type inconnu' };
  }
  async quota() { return { usedHours: 7.5, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' }; }
  async remove() {}
}

const env = {
  ALLOWED_ORIGINS: `http://localhost:${PORT}`,
  PUBLIC_API_BASE: `http://localhost:${PORT}`,
  SITE_PASSWORD_HASH: await hashPassword(PASSWORD, randomBytes(16)),
  SESSION_SECRET: randomBytes(32).toString('hex'),
  SESSION_VERSION: '1',
  PIPELINE_REF: 'dev',
  MAX_RUNNING: '2',
  CLIPS_READY: process.env.CLIPS_READY || '1',
};
const storage = new MemStorage();
const hub = new Hub({ storage }, env);
const clock = { skew: 0 };
// Fichiers importés : un objet « Files » en mémoire par fichier.
const filesById = new Map();
env.FILES = {
  idFromName: (id) => id,
  get: (id) => {
    if (!filesById.has(id)) filesById.set(id, new Files({ storage: new MemStorage() }, env));
    const inst = filesById.get(id);
    return { fetch: (u, init = {}) => inst.fetch(new Request(u, { ...init, duplex: 'half' })) };
  },
};
const files = { remove: (id) => env.FILES.get(id).fetch('https://files/', { method: 'DELETE' }) };
hub.engine = new Engine({ store: hub.engine.store, kaggle: new FakeKaggle(clock), files, env, now: () => Date.now() + clock.skew });
// Le temps simulé avance d'une minute à chaque passage : le délai de grâce du moteur est franchi tout de suite.
const realTick = hub.engine.tick.bind(hub.engine);
hub.engine.tick = () => { clock.skew += 61_000; return realTick(); };
env.HUB = { idFromName: () => 'vocalia', get: () => hub };

// Médias de démonstration générés par ffmpeg (s'il est installé).
const media = {};
const dir = mkdtempSync(join(tmpdir(), 'vocalia-dev-'));
try {
  const ff = (args) => execFileSync('ffmpeg', ['-v', 'error', '-y', ...args]);
  media.audio = join(dir, 'demo.mp3');
  ff(['-f', 'lavfi', '-i', 'sine=frequency=440:duration=64', '-f', 'lavfi', '-i', 'sine=frequency=554:duration=64', '-filter_complex', 'amix=inputs=2,volume=0.3', media.audio]);
  media.video = join(dir, 'demo.mp4');
  ff(['-f', 'lavfi', '-i', 'testsrc2=size=854x480:rate=24:duration=8', '-i', media.audio, '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', media.video]);
  media.poster = join(dir, 'poster.jpg');
  ff(['-i', media.video, '-frames:v', '1', media.poster]);
} catch {
  console.warn('ffmpeg absent : pas de médias de démonstration.');
}

const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.webmanifest': 'application/manifest+json', '.mp3': 'audio/mpeg', '.mp4': 'video/mp4', '.jpg': 'image/jpeg' };

async function sendFile(res, file, req) {
  const info = await stat(file);
  const type = TYPES[extname(file)] || 'application/octet-stream';
  const range = /bytes=(\d*)-(\d*)/.exec(req.headers.range || '');
  const data = await readFile(file);
  if (range) {
    const start = range[1] ? +range[1] : 0;
    const end = range[2] ? Math.min(+range[2], info.size - 1) : info.size - 1;
    res.writeHead(206, { 'content-type': type, 'content-range': `bytes ${start}-${end}/${info.size}`, 'accept-ranges': 'bytes', 'content-length': end - start + 1 });
    return res.end(data.subarray(start, end + 1));
  }
  res.writeHead(200, { 'content-type': type, 'content-length': info.size, 'accept-ranges': 'bytes', 'cache-control': 'no-store' });
  res.end(data);
}

createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);
  try {
    const m = url.pathname.match(/^\/api\/media\/[a-z0-9]+\/(audio|audio-dl|video|video-dl|poster)$/);
    const item = m && (await hub.get(url.pathname.split('/')[3]));
    if (m && item?.audio?.store !== 'files') {
      const file = media[m[1].replace('-dl', '')];
      if (!file || !existsSync(file)) { res.writeHead(404); return res.end(); }
      // Même nom de fichier que le vrai Worker (titre en hébreu compris).
      if (m[1] === 'audio-dl') res.setHeader('content-disposition', contentDisposition(item?.title, 'mp3', 'Vocalia-chanson'));
      if (m[1] === 'video-dl') res.setHeader('content-disposition', contentDisposition(item?.title, 'mp4', 'Vocalia-clip'));
      return sendFile(res, file, req);
    }
    if (url.pathname.startsWith('/api/')) {
      const chunks = [];
      for await (const c of req) chunks.push(c);
      const headers = new Headers();
      for (const [k, v] of Object.entries(req.headers)) if (typeof v === 'string') headers.set(k, v);
      headers.set('cf-connecting-ip', req.socket.remoteAddress || 'local');
      const r = await worker.fetch(new Request(url, { method: req.method, headers, body: chunks.length ? Buffer.concat(chunks) : undefined, duplex: 'half' }), env);
      res.writeHead(r.status, Object.fromEntries(r.headers));
      return res.end(Buffer.from(await r.arrayBuffer()));
    }
    if (url.pathname === '/config.js') {
      res.writeHead(200, { 'content-type': TYPES['.js'] });
      return res.end("window.VOCALIA_CONFIG = { api: '' };");
    }
    const file = normalize(join(SITE, url.pathname.endsWith('/') ? `${url.pathname}index.html` : url.pathname));
    if (!file.startsWith(SITE) || !existsSync(file)) { res.writeHead(404); return res.end('Introuvable'); }
    return sendFile(res, file, req);
  } catch (e) {
    console.error(e);
    res.writeHead(500);
    res.end();
  }
}).listen(PORT, () => console.log(`Vocalia (simulation) : http://localhost:${PORT}  mot de passe : ${PASSWORD}`));
