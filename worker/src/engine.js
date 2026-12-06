// Logique métier : créations (chansons, clips), file des jobs GPU, suivi Kaggle.
// Indépendante de Cloudflare pour être testée avec un stockage en mémoire (voir test/).
import { signMedia } from './auth.js';
import { BOOTSTRAP_TEMPLATE } from './bootstrap_tpl.js';
import { b64encodeUtf8, clampText, newId, oneOf } from './util.js';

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
        queue.push({ jobId: j.id, kind: j.kind, target: j.target, status: j.status, held: true, remainingSeconds: null, totalSeconds: null, startedAt: null, machine: null, waitingCapacity: false, late: false });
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
      // machine : 'running' (le calcul tourne), 'waiting' (lancé mais Kaggle ne l'a pas encore démarré, ou
      // refusé faute de place : toutes les sessions GPU du compte sont occupées), null (en file chez nous).
      const waitingCapacity = j.status === 'pending' && !!j.waitingCapacity;
      const machine = j.status === 'running' ? (j.lastStatus === 'RUNNING' ? 'running' : 'waiting') : waitingCapacity ? 'waiting' : null;
      queue.push({
        jobId: j.id, kind: j.kind, target: j.target, status: j.status, remainingSeconds: Math.round(remaining), totalSeconds: total,
        startedAt: j.startedAt || null, machine, waitingCapacity, late,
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
      request: { description: '', style: '', voice: '', duration: dur && dur <= 90 ? 'courte' : 'standard', language: 'fr', mix: '', phrases: [] },
      title: clampText(title, 80) || name || 'Ma chanson', lyrics: '', caption: '', lyricsOptions: [], lyricsTiming: null,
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
    song.lyricsTiming = null; // de nouvelles paroles arrivent : les horodatages ne correspondraient plus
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
      if (l !== song.lyrics) {
        song.lyricsSource = song.lyricsSource === 'ia' ? 'ia-modifiees' : song.lyricsSource || 'perso';
        song.lyricsTiming = null;
        song.translation = ''; // la traduction ne correspond plus aux paroles changées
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
    Object.assign(song, { lyrics: opt.lyrics, title: opt.title || song.title, caption: opt.caption || song.caption, translation: opt.translation || '', lyricsSource: 'ia', lyricsTiming: null, updatedAt: this.now() });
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
      mix: requestMix(song.request), phrases: song.request.phrases || [],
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
        Object.assign(job, { status: 'running', startedAt: this.now(), version: r.version, lastStatus: 'QUEUED', waitingCapacity: false });
        await this.store.put(`j:${job.id}`, job);
        running = [...running, job];
        log.push(`lancé ${job.id} v${r.version}`);
      } catch (e) {
        const message = String((e && e.message) || e);
        if (isCapacityError(e)) {
          // Toutes les sessions GPU du compte sont prises (par exemple un banc d'essai lancé à la main) :
          // ce n'est pas un échec de la demande. Elle reste en file et repart au prochain passage.
          job.waitingCapacity = true;
          job.capacityAt = this.now();
          job.error = message.slice(0, 500);
          await this.store.put(`j:${job.id}`, job);
          log.push(`machine occupée ${job.id} : ${message}`);
          break;
        }
        job.attempts += 1;
        job.waitingCapacity = false;
        job.error = message;
        if (job.attempts >= 4) await this.fail(job, 'Le service de calcul a refusé la demande.', message);
        else await this.store.put(`j:${job.id}`, job);
        log.push(`échec lancement ${job.id} : ${message}`);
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
      // Chanson en hébreu : traduction française des paroles, pour qu'elle comprenne ce qui est chanté.
      const translation = clampText(m.translation, 4000);
      if (translation) opt.translation = translation;
      c.lyricsOptions = [...(c.lyricsOptions || []), opt].slice(-6);
      Object.assign(c, { lyrics: opt.lyrics, title: opt.title || c.title || titleFromLyrics(opt.lyrics), caption: opt.caption, translation, lyricsSource: 'ia', lyricsTiming: null, status: 'lyrics_ready' });
    } else if (job.kind === 'song') {
      c.audio = { version: job.version, file: (result.outputs || {}).audio || 'chanson.mp3', durationS: m.duration_s || null, sizeBytes: (result.outputs || {}).size_bytes || null };
      c.qa = summarizeQa(result.qa);
      if (m.caption) c.caption = m.caption;
      // Horodatage des vers (Whisper) : seulement s'il porte sur les paroles affichées, sinon paroles fixes.
      c.lyricsTiming = job.params.lyrics === undefined || job.params.lyrics === c.lyrics ? sanitizeTiming(m.lyrics_timing, c.lyrics, m.duration_s) : null;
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
        // Horodatages des vers reconnus. Durée : la plus longue connue (mesurée par le navigateur à l'import, ou clip).
        const dur = Math.max(Number(song.audio && song.audio.durationS) || 0, Number(m.duration_s) || 0);
        song.lyricsTiming = sanitizeTiming(m.lyrics_timing, song.lyrics, dur || null);
        song.updatedAt = this.now(); // sinon la page de la chanson ne se rafraîchit pas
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
  return Number(e.status) === 429 || /maximum batch gpu session count/i.test(String(e.message || e));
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
