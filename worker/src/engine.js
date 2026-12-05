// Logique métier : créations (chansons, clips), file des jobs GPU, suivi Kaggle.
// Indépendante de Cloudflare pour être testée avec un stockage en mémoire (voir test/).
import { signMedia } from './auth.js';
import { BOOTSTRAP_TEMPLATE } from './bootstrap_tpl.js';
import { b64encodeUtf8, clampText, newId, oneOf } from './util.js';

export const STYLES = ['variete', 'pop', 'ballade', 'rock', 'rap', 'electro', 'jazz', 'gospel', 'enfant', 'folk', 'disco', 'reggae', 'bossa', 'orchestral'];
export const VOICES = ['femme', 'homme', 'duo'];
export const DURATIONS = ['courte', 'standard'];
export const LANGUAGES = ['fr', 'en', 'es', 'it', 'de', 'pt'];
export const VISUALS = ['realiste', 'dessin-anime', 'aquarelle', '3d', 'retro', 'conte', 'pastel', 'cinema'];
export const FORMATS = ['16:9', '9:16'];

// Estimations initiales (secondes), remplacées par les durées mesurées au fil des créations.
export const DEFAULT_ESTIMATES = {
  lyrics: 300,
  'song:courte': 480,
  'song:standard': 720,
  // Clip : temps fixe (démarrage, modèles, montage) + temps par minute de chanson. 3 min -> 4 h au départ.
  'clip:base': 1200,
  'clip:minute': 4400,
};

export function clipSeconds(est, durationS) {
  const minutes = Math.max(0.5, (Number(durationS) || 180) / 60);
  return Math.round((est['clip:base'] || DEFAULT_ESTIMATES['clip:base']) + (est['clip:minute'] || DEFAULT_ESTIMATES['clip:minute']) * minutes);
}
const songSeconds = (job) => job.params.songDurationS || (job.variant === 'courte' ? 60 : 180);
const TIMEOUTS = { lyrics: 1800, song: 3000, clip: 11.5 * 3600 };
const START_GRACE_MS = 60_000; // juste après un lancement, Kaggle peut encore renvoyer le statut de la version précédente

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

  async activeJobs() {
    const map = await this.store.list('j:');
    return [...map.values()].filter((j) => j.status === 'pending' || j.status === 'running').sort((a, b) => a.createdAt - b.createdAt);
  }

  async get(id) {
    const c = await this.store.get(`c:${id}`);
    if (!c) throw new UserError('Création introuvable', 404);
    return c;
  }

  async estimates() {
    return { ...DEFAULT_ESTIMATES, ...((await this.store.get('meta:estimates')) || {}) };
  }

  // Vue complète pour le site : créations, file d'attente avec estimations, quota.
  async state() {
    const [creations, jobs, est, quota] = await Promise.all([this.creations(), this.activeJobs(), this.estimates(), this.store.get('meta:quota')]);
    const now = this.now();
    const queue = [];
    const clipsReady = this.clipsReady();
    let ahead = 0; // secondes de travail devant soi
    for (const j of jobs) {
      if (j.kind === 'clip' && j.status === 'pending' && !clipsReady) {
        queue.push({ jobId: j.id, kind: j.kind, target: j.target, status: j.status, held: true, remainingSeconds: null, totalSeconds: null, startedAt: null, machine: null, late: false });
        continue;
      }
      const total = j.kind === 'clip' ? clipSeconds(est, songSeconds(j)) : est[estimateKey(j)] || 600;
      let remaining;
      let late = false;
      if (j.status === 'running') {
        const elapsed = (now - j.startedAt) / 1000;
        late = elapsed > total * 1.15;
        remaining = Math.max(late ? 300 : 60, total - elapsed);
      } else remaining = ahead + total + 60;
      queue.push({
        jobId: j.id, kind: j.kind, target: j.target, status: j.status, remainingSeconds: Math.round(remaining), totalSeconds: total,
        startedAt: j.startedAt || null, machine: j.status === 'running' ? (j.lastStatus === 'RUNNING' ? 'running' : 'waiting') : null, late,
      });
      if (j.status === 'pending') ahead += total;
    }
    return { creations, queue, quota: quota || null, estimates: est, clipsReady, serverTime: now };
  }

  // Tant que le pipeline vidéo n'est pas validé sur Kaggle (jalons M3 à M5), les demandes de clip
  // sont gardées dans la file sans lancer de session GPU ; elles partent seules quand CLIPS_READY vaut 1.
  clipsReady() {
    return this.env.CLIPS_READY === '1';
  }

  // ---------- actions de l'utilisatrice ----------
  async createSong(input) {
    const id = newId();
    const req = {
      description: clampText(input.description, 2000),
      style: oneOf(input.style, STYLES, ''),
      voice: oneOf(input.voice, VOICES, ''),
      duration: oneOf(input.duration, DURATIONS, 'standard'),
      language: oneOf(input.language, LANGUAGES, 'fr'),
      phrases: clampPhrases(input.phrases),
    };
    const own = clampText(input.lyrics, 4000);
    const t = this.now();
    const song = {
      id, kind: 'song', createdAt: t, updatedAt: t, request: req,
      title: clampText(input.title, 80) || '', lyrics: '', caption: '', lyricsOptions: [],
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

  // Chanson importée (MP3 envoyé par l'utilisatrice) : déjà prête, sert de base à des clips.
  async importSong({ id, title, mime, sizeBytes, durationS, fileName }) {
    if (!/^[a-z0-9]{6,16}$/.test(String(id))) throw new UserError('Identifiant invalide');
    if (!(sizeBytes > 0) || sizeBytes > IMPORT_MAX_BYTES) throw new UserError('Le fichier est trop gros (30 Mo au plus)', 413);
    const dur = Number(durationS);
    if (dur && dur > IMPORT_MAX_SECONDS) throw new UserError('La chanson est trop longue (8 minutes au plus)');
    const used = (await this.creations()).filter((c) => c.source === 'import').reduce((n, c) => n + ((c.audio && c.audio.sizeBytes) || 0), 0);
    if (used + sizeBytes > IMPORT_TOTAL_BYTES) throw new UserError('Il n\'y a plus de place pour de nouvelles chansons importées : supprime d\'anciennes chansons importées.', 507);
    const t = this.now();
    const name = clampText(String(fileName || '').replace(/\.[a-z0-9]{2,4}$/i, '').replace(/[_]+/g, ' '), 80);
    const song = {
      id, kind: 'song', source: 'import', createdAt: t, updatedAt: t,
      request: { description: '', style: '', voice: '', duration: dur && dur <= 90 ? 'courte' : 'standard', language: 'fr', phrases: [] },
      title: clampText(title, 80) || name || 'Ma chanson', lyrics: '', caption: '', lyricsOptions: [],
      status: 'ready', jobId: null, kernel: null, qa: null, error: null, clips: [],
      audio: { store: 'files', file: clampText(fileName, 120) || 'chanson', mime: oneOf(mime, IMPORT_TYPES, 'audio/mpeg'), sizeBytes, durationS: dur > 0 ? Math.round(dur) : null },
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
    await this.store.put(`c:${id}`, song);
    await this.enqueue('lyrics', song, this.lyricsParams(song));
    return this.get(id);
  }

  async saveLyrics(id, { lyrics, title }) {
    const song = await this.get(id);
    if (song.status !== 'lyrics_ready' && !(song.status === 'error' && !song.audio)) throw new UserError('Les paroles ne sont pas modifiables maintenant');
    if (typeof lyrics === 'string') {
      const l = clampText(lyrics, 4000);
      if (!l) throw new UserError('Les paroles sont vides');
      if (l !== song.lyrics) song.lyricsSource = song.lyricsSource === 'ia' ? 'ia-modifiees' : song.lyricsSource || 'perso';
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
    Object.assign(song, { lyrics: opt.lyrics, title: opt.title || song.title, caption: opt.caption || song.caption, lyricsSource: 'ia', updatedAt: this.now() });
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
    await this.store.put(`c:${id}`, song);
    await this.enqueue('song', song, {
      type: 'song', id: song.id, title: song.title, lyrics: song.lyrics, caption: song.caption,
      description: song.request.description, style: song.request.style, voice: song.request.voice,
      duration: song.request.duration, language: song.request.language, candidates: 2,
    });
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
      duration: song.request.duration, status: 'pending', jobId: null, kernel: `vocalia-v-${id}`, video: null, error: null,
    };
    await this.store.put(`c:${id}`, clip);
    song.clips = [...(song.clips || []), id];
    song.updatedAt = t;
    await this.store.put(`c:${songId}`, song);
    await this.enqueue('clip', clip, {
      type: 'clip', id, songId, title: song.title, songDescription: song.request.description, lyrics: song.lyrics,
      caption: song.caption, description: clip.request.description, visualStyle: clip.request.visualStyle,
      format: clip.request.format, duration: song.request.duration, songDurationS: song.audio.durationS || null,
      ...(song.source === 'import'
        ? { audio: { kind: 'url', path: `/api/media/${song.id}/audio`, mime: song.audio.mime, file: song.audio.file } }
        : { audio: { kind: 'kernel', kernel: song.kernel, version: song.audio.version, file: song.audio.file }, songKernel: song.kernel, songVersion: song.audio.version }),
    }, song.source === 'import' ? [] : [song.kernel]);
    return this.get(id);
  }

  async remove(id) {
    const c = await this.get(id);
    const ids = [id, ...(c.kind === 'song' ? c.clips || [] : [])];
    for (const cid of ids) {
      const item = await this.store.get(`c:${cid}`);
      if (!item) continue;
      if (item.jobId) {
        const job = await this.store.get(`j:${item.jobId}`);
        if (job && job.status === 'pending') {
          job.status = 'canceled';
          await this.store.put(`j:${job.id}`, job);
        }
      }
      await this.store.delete(`c:${cid}`);
      await this.store.put(`trash:${cid}`, { kernel: item.kernel || null, file: item.source === 'import' ? cid : null, at: this.now() });
    }
    if (c.kind === 'clip') {
      const song = await this.store.get(`c:${c.songId}`);
      if (song) {
        song.clips = (song.clips || []).filter((x) => x !== id);
        await this.store.put(`c:${song.id}`, song);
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
      c.status = 'pending';
      c.error = null;
      await this.store.put(`c:${id}`, c);
      await this.enqueue('clip', c, job.params, job.kernelSources || []);
      return this.get(id);
    }
    if (c.lyrics) return this.generateSong(id);
    return this.newLyrics(id);
  }

  // ---------- file des jobs ----------
  lyricsParams(song) {
    return {
      type: 'lyrics', id: song.id, description: song.request.description, style: song.request.style,
      voice: song.request.voice, duration: song.request.duration, language: song.request.language,
      phrases: song.request.phrases || [],
      avoid: song.lyricsOptions.map((o) => o.title).filter(Boolean).slice(-5),
    };
  }

  async enqueue(kind, creation, params, kernelSources = []) {
    const job = {
      id: newId(12), kind, target: creation.id, status: 'pending', createdAt: this.now(), startedAt: null,
      finishedAt: null, slug: creation.kernel, version: null, params, kernelSources, attempts: 0, lastStatus: null, error: null,
      variant: params.duration || creation.duration || creation.request?.duration || 'standard',
    };
    await this.store.put(`j:${job.id}`, job);
    creation.jobId = job.id;
    creation.updatedAt = this.now();
    await this.store.put(`c:${creation.id}`, creation);
    return job;
  }

  async kernelCode(params) {
    const full = { ...params, ref: this.env.PIPELINE_REF || 'main', repo: this.env.PIPELINE_REPO || 'Jonathan8520/vocalia' };
    if (full.audio && full.audio.kind === 'url') {
      // Lien signé, créé au lancement : le notebook télécharge le MP3 importé depuis le Worker.
      full.audio = { ...full.audio, url: (this.env.PUBLIC_API_BASE || '') + (await signMedia(this.env, full.audio.path, SOURCE_URL_TTL)) };
    }
    return BOOTSTRAP_TEMPLATE.replace('__JOB_B64__', b64encodeUtf8(JSON.stringify(full)));
  }

  weightSources(kind) {
    const key = { lyrics: 'WEIGHTS_LYRICS', song: 'WEIGHTS_SONG', clip: 'WEIGHTS_CLIP' }[kind];
    return String(this.env[key] || '').split(',').map((s) => s.trim()).filter(Boolean);
  }

  // Appelé chaque minute (alarme du Durable Object) tant qu'un job est actif, et par le Cron Trigger.
  async tick() {
    const jobs = await this.activeJobs();
    const now = this.now();
    const log = [];
    for (const job of jobs.filter((j) => j.status === 'running')) {
      if (now - job.startedAt < START_GRACE_MS) continue;
      let st;
      try {
        st = await this.kaggle.status(job.slug);
      } catch (e) {
        log.push(`statut ${job.id} : ${e.message}`);
        continue;
      }
      if (st.status !== job.lastStatus) {
        job.lastStatus = st.status;
        await this.store.put(`j:${job.id}`, job);
      }
      if (['COMPLETE', 'ERROR', 'CANCEL_ACKNOWLEDGED'].includes(st.status)) {
        await this.finish(job, st);
        log.push(`fin ${job.id} ${st.status}`);
      } else if ((now - job.startedAt) / 1000 > TIMEOUTS[job.kind] + 600) {
        await this.fail(job, 'La génération a pris trop de temps.', `délai dépassé (${st.status})`);
      }
    }
    // Lancement des jobs en attente selon la capacité (Kaggle : 2 sessions batch simultanées au plus).
    const fresh = await this.activeJobs();
    let running = fresh.filter((j) => j.status === 'running');
    const maxRunning = parseInt(this.env.MAX_RUNNING || '2', 10);
    for (const job of fresh.filter((j) => j.status === 'pending')) {
      if (running.length >= maxRunning) break;
      if (job.kind === 'clip' && (!this.clipsReady() || running.some((j) => j.kind === 'clip'))) continue;
      if (running.some((j) => j.slug === job.slug)) continue; // un seul run à la fois par notebook
      try {
        const r = await this.kaggle.push({
          slug: job.slug,
          title: job.slug.replace(/-/g, ' '),
          code: await this.kernelCode(job.params),
          kernelSources: [...this.weightSources(job.kind), ...(job.kernelSources || [])],
          timeoutSeconds: TIMEOUTS[job.kind],
        });
        Object.assign(job, { status: 'running', startedAt: this.now(), version: r.version, lastStatus: 'QUEUED' });
        await this.store.put(`j:${job.id}`, job);
        running = [...running, job];
        log.push(`lancé ${job.id} v${r.version}`);
      } catch (e) {
        job.attempts += 1;
        job.error = e.message;
        if (job.attempts >= 4) await this.fail(job, 'Le service de calcul a refusé la demande.', e.message);
        else await this.store.put(`j:${job.id}`, job);
        log.push(`échec lancement ${job.id} : ${e.message}`);
        break;
      }
    }
    await this.refreshQuota();
    await this.purgeTrash();
    return { active: (await this.activeJobs()).length, log };
  }

  async finish(job, st) {
    let result = null;
    try {
      result = await this.kaggle.readJson(job.slug, job.version);
    } catch (e) {
      result = null;
    }
    if (!result || !result.ok) {
      const tech = (result && result.error) || st.failure || st.status;
      return this.fail(job, friendlyError(job.kind), tech);
    }
    const c = await this.store.get(`c:${job.target}`);
    job.status = 'done';
    job.finishedAt = this.now();
    job.result = { timings: result.timings, qa: summarizeQa(result.qa) };
    await this.store.put(`j:${job.id}`, job);
    await this.learn(job);
    if (!c) return; // supprimée entre-temps
    const m = result.meta || {};
    if (job.kind === 'lyrics') {
      const opt = { lyrics: m.lyrics || '', title: m.title || '', caption: m.caption || '', source: 'ia' };
      c.lyricsOptions = [...(c.lyricsOptions || []), opt].slice(-6);
      Object.assign(c, { lyrics: opt.lyrics, title: opt.title || c.title || titleFromLyrics(opt.lyrics), caption: opt.caption, lyricsSource: 'ia', status: 'lyrics_ready' });
    } else if (job.kind === 'song') {
      c.audio = { version: job.version, file: (result.outputs || {}).audio || 'chanson.mp3', durationS: m.duration_s || null, sizeBytes: (result.outputs || {}).size_bytes || null };
      c.qa = summarizeQa(result.qa);
      if (m.caption) c.caption = m.caption;
      c.status = 'ready';
    } else if (job.kind === 'clip') {
      const o = result.outputs || {};
      c.video = { version: job.version, file: o.video || 'clip.mp4', poster: o.poster || null, durationS: m.duration_s || null, sizeBytes: o.size_bytes || null };
      c.qa = summarizeQa(result.qa);
      c.status = 'ready';
      // Chanson importée : les paroles reconnues pendant le clip sont gardées sur la chanson.
      const song = await this.store.get(`c:${c.songId}`);
      if (song && !song.lyrics && m.lyrics_transcribed) {
        song.lyrics = clampText(m.lyrics_transcribed, 4000);
        song.lyricsSource = 'reconnues';
        await this.store.put(`c:${song.id}`, song);
      }
    }
    c.error = null;
    c.updatedAt = this.now();
    await this.store.put(`c:${c.id}`, c);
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

  // Moyenne glissante des durées mesurées, pour des estimations honnêtes.
  async learn(job) {
    if (!job.startedAt || !job.finishedAt) return;
    const key = estimateKey(job);
    const est = (await this.store.get('meta:estimates')) || {};
    const measured = (job.finishedAt - job.startedAt) / 1000 + 30;
    if (job.kind === 'clip') {
      const base = est['clip:base'] || DEFAULT_ESTIMATES['clip:base'];
      const perMinute = Math.max(600, (measured - base) / (songSeconds(job) / 60));
      est['clip:minute'] = Math.round((est['clip:minute'] || DEFAULT_ESTIMATES['clip:minute']) * 0.6 + perMinute * 0.4);
    } else {
      const prev = est[key] || DEFAULT_ESTIMATES[key] || measured;
      est[key] = Math.round(prev * 0.6 + measured * 0.4);
    }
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

  // Supprime les notebooks Kaggle des créations effacées (quelques-uns par passage).
  async purgeTrash() {
    const trash = await this.store.list('trash:');
    let n = 0;
    for (const [key, item] of trash) {
      if (n++ >= 3) break;
      try {
        if (item.file && this.files) await this.files.remove(item.file);
        if (item.kernel) await this.kaggle.remove(item.kernel);
        await this.store.delete(key);
      } catch (e) {
        if (e.status === 404) await this.store.delete(key);
      }
    }
  }
}

export function estimateKey(job) {
  return job.kind === 'lyrics' ? 'lyrics' : `${job.kind}:${job.variant || 'standard'}`;
}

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
  };
}

// Phrases que l'utilisatrice veut entendre : au plus 6 lignes de 120 caractères.
export function clampPhrases(v) {
  const lines = Array.isArray(v) ? v : String(v || '').split('\n');
  return lines.map((l) => clampText(String(l).replace(/^[\s«»"'-]+|[\s«»"']+$/g, ''), 120)).filter(Boolean).slice(0, 6);
}
