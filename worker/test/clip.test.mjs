// Clips : contrat des paramètres, deux phases, sorties partielles et suites, délais comptés depuis le vrai
// démarrage, garde-fou de quota, avancement et arrêt par progress_url, relais signés (CLIP_PIPELINE 1.2 à 1.6, 4.5, 4.7).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { test } from 'node:test';

registerHooks({
  resolve(spec, ctx, next) {
    if (spec === 'cloudflare:workers') return { url: 'data:text/javascript,export class DurableObject{}', shortCircuit: true };
    return next(spec, ctx);
  },
});
const {
  Engine, DEFAULT_ESTIMATES, DEADLINE_MARGIN_S, KAGGLE_TIMEOUT_MARGIN_S, MAX_DEADLINE_S, SHOT_RATE_DEFAULTS, clipMeta, clipSeconds, clipDeadline,
  clipPhase1Seconds, clipPhase2Seconds, clipShots, clipWorkSeconds, cleanImportTitle, learnedShotRate, quotaResetAt,
} = await import('../src/engine.js');
const { checkMedia, checkPart, signMedia, signPart } = await import('../src/auth.js');
const { default: worker } = await import('../src/worker.js');

class MemStore {
  constructor() {
    this.m = new Map();
  }
  async get(k) {
    const v = this.m.get(k);
    return v === undefined ? undefined : structuredClone(v);
  }
  async put(k, v) {
    this.m.set(k, structuredClone(v));
  }
  async delete(k) {
    this.m.delete(k);
  }
  async list(prefix) {
    return new Map([...this.m].filter(([k]) => k.startsWith(prefix)).map(([k, v]) => [k, structuredClone(v)]));
  }
}

class FakeKaggle {
  constructor() {
    this.pushes = [];
    this.statuses = {};
    this.results = {};
    this.outputsBy = {};
    this.removed = [];
    this.canceled = [];
    this.versions = {};
    this.quotaValue = { usedHours: 1, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
    this.quotaCalls = 0;
  }
  async push(req) {
    this.pushes.push(req);
    this.versions[req.slug] = (this.versions[req.slug] || 0) + 1;
    this.statuses[req.slug] = { status: 'RUNNING' };
    return { version: this.versions[req.slug] };
  }
  async status(slug) {
    return this.statuses[slug] || { status: 'QUEUED' };
  }
  async readJson(slug, version) {
    return this.results[`${slug}/${version}`] || null;
  }
  async outputs(slug, version) {
    return (this.outputsBy[`${slug}/${version}`] || []).map((fileName) => ({ fileName, url: `https://stockage.exemple/${slug}/${version}/${fileName}` }));
  }
  async quota() {
    this.quotaCalls += 1;
    return { ...this.quotaValue };
  }
  async remove(slug) {
    this.removed.push(slug);
  }
  async cancelSession(id) {
    this.canceled.push(id);
  }
}

const SECRET = 'secret-de-test';
const WEIGHTS = { WEIGHTS_CLIP1: 'poids-paroles,poids-images,poids-outils', WEIGHTS_CLIP2: 'poids-haut,poids-bas,poids-outils', WEIGHTS_CLIP: 'poids-tout' };

function setup(env = {}) {
  let t = 1_000_000;
  const clock = { now: () => t, advance: (s) => (t += s * 1000) };
  const kaggle = new FakeKaggle();
  const engine = new Engine({
    store: new MemStore(), kaggle, files: { async remove() {} }, now: clock.now,
    env: { PIPELINE_REF: 'abc123', SESSION_SECRET: SECRET, PUBLIC_API_BASE: 'https://api.exemple', CLIPS_READY: '1', ...WEIGHTS, ...env },
  });
  return { engine, kaggle, clock };
}

const jobOf = (push) => JSON.parse(Buffer.from(push.code.match(/b64decode\("([^"]+)"\)/)[1], 'base64').toString('utf8'));
const lastJob = (kaggle) => jobOf(kaggle.pushes.at(-1));
const jobRec = async (engine, id) => engine.store.get(`j:${(await engine.get(id)).jobId}`);

// Chanson générée, terminée (comme après le job chanson).
async function readySong(engine, extra = {}) {
  const id = extra.id || 'gen0000001';
  const song = {
    id, kind: 'song', createdAt: 1, updatedAt: 1, title: 'Pour Lucie',
    request: { description: 'Anniversaire de Lucie', style: 'pop', voice: 'femme', duration: 'standard', language: 'fr', mix: 'he', phrases: [] },
    lyrics: '[Couplet]\nJoyeux anniversaire Lucie\n\n[Refrain]\nMazal tov, Lucie', lyricsSource: 'ia', caption: 'warm pop', translation: '',
    lyricsOptions: [], lyricsTiming: { v: 1, lines: [{ n: 0, t: 4, e: 8 }], confidence: 0.8 },
    status: 'ready', jobId: null, kernel: `vocalia-c-${id}`, audio: { version: 2, file: 'chanson.mp3', durationS: 180, sizeBytes: 3000 },
    qa: null, error: null, clips: [], ...extra,
  };
  await engine.store.put(`c:${id}`, song);
  return song;
}

// Termine la version courante du notebook `slug` (statut Kaggle `status`, result.json `result` ou rien).
async function finishRun({ engine, kaggle, clock }, slug, result, status = 'COMPLETE', seconds = 300) {
  clock.advance(seconds);
  kaggle.statuses[slug] = { status };
  if (result !== undefined) kaggle.results[`${slug}/${kaggle.versions[slug]}`] = result;
  await engine.tick();
}

const FINAL = (extra = {}) => ({ ok: true, partial: false, type: 'clip', outputs: { video: 'clip.mp4', video_plain: 'clip_sans_paroles.mp4', poster: 'affiche.jpg', size_bytes: 4e7 }, meta: { duration_s: 180, karaoke: { enabled: true, reason: '' } }, qa: { verdict: { pass: true, issues: [] }, signal: { duration_s: 180 } }, timings: {}, ...extra });
const PHASE1 = (keys = ['clip/cles/cle_000.png', 'clip/cles/cle_001.png']) => ({ ok: true, partial: false, type: 'clip', phase: 1, outputs: { keys, keys_sheet: 'planche_cles.png' }, meta: {}, timings: {} });

// ---------- contrat d'entrée ----------

test('createClip : toutes les clés du contrat pour une chanson générée (phase 1)', async () => {
  const { engine, kaggle } = setup();
  const song = await readySong(engine, { translation: '' });
  const clip = await engine.createClip(song.id, { description: 'Des ballons', visualStyle: 'aquarelle', format: '9:16' });
  assert.equal(clip.phase, 1);
  assert.deepEqual(clip.kernels, [`vocalia-v-${clip.id}`]);
  await engine.tick();
  const push = kaggle.pushes[0];
  const p = jobOf(push);
  assert.equal(push.slug, `vocalia-v-${clip.id}`);
  assert.deepEqual(push.kernelSources, ['poids-paroles', 'poids-images', 'poids-outils', song.kernel]);
  const E = clipSeconds(DEFAULT_ESTIMATES, 180);
  assert.equal(p.deadline_s, clipDeadline(Math.min(E, 2100)));
  assert.equal(p.deadline_s, 4950);
  assert.equal(push.timeoutSeconds, p.deadline_s + 900);
  for (const [k, v] of Object.entries({
    type: 'clip', contract: 2, phase: 1, id: clip.id, songId: song.id, title: 'Pour Lucie', songDescription: 'Anniversaire de Lucie',
    description: 'Des ballons', visualStyle: 'aquarelle', format: '9:16', duration: 'standard', songDurationS: 180,
    language: 'fr', mix: 'he', style: 'pop', voice: 'femme', source: 'generee', lyricsSource: 'ia', translation: '', karaoke: 'auto',
    songKernel: song.kernel, songVersion: 2, ref: 'abc123', caption: 'warm pop', lyrics: song.lyrics,
  })) assert.deepEqual(p[k], v, k);
  assert.deepEqual(p.lyricsTiming, song.lyricsTiming);
  assert.deepEqual(p.audio, { kind: 'kernel', kernel: song.kernel, version: 2, file: 'chanson.mp3' });
  assert.ok(Number.isInteger(p.seed) && p.seed > 0);
  assert.equal(p.resume, undefined);
  // Lien d'avancement signé pour ce job précis.
  const jobId = (await engine.get(clip.id)).jobId;
  const m = p.progress_url.match(/^https:\/\/api\.exemple(\/api\/progress\/([a-z0-9]+))\?exp=(\d+)&sig=([A-Za-z0-9_-]+)$/);
  assert.ok(m, p.progress_url);
  assert.equal(m[2], jobId);
  assert.ok(await checkMedia({ SESSION_SECRET: SECRET }, m[1], m[3], m[4]));
  assert.ok(Number(m[3]) * 1000 - Date.now() > (p.deadline_s + 12 * 3600) * 1000, 'valable file d’attente et session comprises');
});

test('createClip : chanson hébreu avec traduction transmise', async () => {
  const { engine, kaggle } = setup();
  const song = await readySong(engine, { request: { description: 'x', style: '', voice: '', duration: 'courte', language: 'he', mix: '', phrases: [] }, translation: '[Couplet]\nMa maman' });
  await engine.createClip(song.id, {});
  await engine.tick();
  const p = lastJob(kaggle);
  assert.equal(p.language, 'he');
  assert.equal(p.mix, '');
  assert.equal(p.translation, '[Couplet]\nMa maman');
});

test('createClip : chanson importée (langue et mélange null, karaoké selon les paroles données)', async () => {
  const { engine, kaggle } = setup();
  const plain = await engine.importSong({ id: 'imp0000001', title: '', fileName: '01 - Artiste - Ma_chanson.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 75 });
  assert.equal(plain.title, 'Ma chanson');
  assert.equal(plain.request.language, null);
  assert.equal(plain.lyricsSource, null);
  await engine.createClip(plain.id, {});
  await engine.tick();
  let p = lastJob(kaggle);
  assert.equal(p.source, 'import');
  assert.equal(p.language, null);
  assert.equal(p.mix, null);
  assert.equal(p.karaoke, 'off');
  assert.equal(p.lyricsSource, null);
  assert.equal(p.style, '');
  assert.equal(p.audio.kind, 'url');
  assert.deepEqual(kaggle.pushes.at(-1).kernelSources, ['poids-paroles', 'poids-images', 'poids-outils']);

  // Paroles et langue données à l'import : paroles « perso », karaoké possible.
  const own = await engine.importSong({ id: 'imp0000002', fileName: 'x.m4a', mime: 'audio/mp4', sizeBytes: 1000, durationS: 75, lyrics: '  Hello my love\nForever  ', language: 'en' });
  assert.equal(own.lyrics, 'Hello my love\nForever');
  assert.equal(own.lyricsSource, 'perso');
  assert.equal(own.request.language, 'en');
  const bad = await engine.importSong({ id: 'imp0000003', fileName: 'y.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 75, language: 'klingon' });
  assert.equal(bad.request.language, null);
  const c2 = await engine.createClip(own.id, {});
  await engine.tick(); // un seul clip à la fois : celui-ci attend le premier
  assert.equal(kaggle.pushes.length, 1);
  const job2 = await engine.store.get(`j:${c2.jobId}`);
  assert.equal(job2.params.karaoke, 'auto');
  assert.equal(job2.params.language, 'en');
  assert.equal(job2.params.lyricsSource, 'perso');

  // Paroles reconnues corrigées par elle : elles redeviennent connues (« perso »).
  await engine.store.put('c:imp0000003', { ...(await engine.get('imp0000003')), lyrics: 'la la', lyricsSource: 'reconnues', lyricsTiming: { v: 1, lines: [], confidence: 1 } });
  const fixed = await engine.saveLyrics('imp0000003', { lyrics: 'La la la, corrigé' });
  assert.equal(fixed.lyricsSource, 'perso');
  assert.equal(fixed.lyricsTiming, null);
});

test('titre d’un import tiré du nom de fichier : numéro de piste, artiste, tirets bas', () => {
  for (const [name, want] of [
    ['Notre_chanson.mp3', 'Notre chanson'], ['01 - Artiste - Ma chanson.mp3', 'Ma chanson'], ['03_Joyeux_anniversaire.m4a', 'Joyeux anniversaire'],
    ['Track 07 - Ballade pour toi.wav', 'Ballade pour toi'], ['99 Luftballons.mp3', '99 Luftballons'], ['2024.mp3', '2024'],
    ['Goldman – Quand la musique est bonne (Official Video).mp3', 'Quand la musique est bonne'], ['Jean-Jacques.mp3', 'Jean-Jacques'],
    ['02. La vie en rose - Remastered 2011.flac', 'La vie en rose'], ['1, 2, 3 soleil.ogg', '1, 2, 3 soleil'], ['01 Mon titre.mp3', 'Mon titre'],
    ['Artiste_-_Titre_lyrics.mp3', 'Titre lyrics'], ['', ''], ['.mp3', ''],
  ]) assert.equal(cleanImportTitle(name), want, name);
});

test('import : titre tapé ou nom de fichier coupés sans moitié d’emoji (titre envoyé tel quel au notebook)', async () => {
  const { engine } = setup();
  const typed = await engine.importSong({ id: 'imp0000050', title: `${'a'.repeat(79)}🎂 fin`, fileName: 'x.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 75 });
  assert.equal(typed.title, 'a'.repeat(79));
  const named = await engine.importSong({ id: 'imp0000051', title: '', fileName: `${'b'.repeat(200)} - ${'c'.repeat(51)}🎂.mp3`, mime: 'audio/mpeg', sizeBytes: 1000, durationS: 75 });
  assert.equal(named.title, 'c'.repeat(51), 'nom coupé à 255 unités au milieu de l’emoji : la moitié restante est retirée');
  const plain = await engine.importSong({ id: 'imp0000052', title: 'Pour toi 🎂', fileName: 'x.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 75 });
  assert.equal(plain.title, 'Pour toi 🎂');
});

// ---------- fin de session : partial avant ok ----------

test('ok: true + partial: true ne donne jamais un clip prêt : suite lancée, même graine', async () => {
  for (const phases of ['1', '2']) {
    const ctx = setup({ CLIP_PHASES: phases });
    const { engine, kaggle } = ctx;
    const song = await readySong(engine);
    const clip = await engine.createClip(song.id, {});
    await engine.tick();
    let slug = clip.kernel;
    if (phases === '2') {
      await finishRun(ctx, slug, PHASE1());
      slug = `${clip.kernel}-a`;
      assert.equal(kaggle.pushes.at(-1).slug, slug);
    }
    const seed = lastJob(kaggle).seed;
    await finishRun(ctx, slug, { ...FINAL(), ok: true, partial: true, done: [0, 1, 2], todo: [3, 4] });
    const c = await engine.get(clip.id);
    assert.notEqual(c.status, 'ready', phases);
    assert.equal(c.video, null);
    assert.equal(c.status, 'pending');
    const partialJob = [...(await engine.store.list('j:')).values()].find((j) => j.slug === slug);
    assert.equal(partialJob.status, 'partial');
    assert.equal(partialJob.result.done, 3);
    // Notebook de suite lancé dans le même passage.
    const suite = kaggle.pushes.at(-1);
    assert.equal(suite.slug, `${clip.kernel}-r1`);
    const sp = jobOf(suite);
    assert.deepEqual({ kernel: sp.resume.kernel, version: sp.resume.version }, { kernel: slug, version: 1 });
    assert.match(sp.resume.url, /^https:\/\/api\.exemple\/api\/media\/[a-z0-9]+\/part\?k=/);
    assert.equal(sp.seed, seed);
    assert.ok(suite.kernelSources.includes(slug), 'sortie partielle montée');
    assert.ok(suite.kernelSources.includes(song.kernel));
    // La suite finit : le clip est prêt, la vidéo vient du notebook de suite.
    await finishRun(ctx, suite.slug, FINAL());
    const done = await engine.get(clip.id);
    assert.equal(done.status, 'ready');
    assert.equal(done.kernel, suite.slug);
    assert.equal(done.video.kernel, suite.slug);
    assert.equal(done.video.plain, 'clip_sans_paroles.mp4');
    assert.deepEqual(done.video.karaoke, { enabled: true, reason: '' });
    assert.ok(done.kernels.includes(clip.kernel) && done.kernels.includes(suite.slug));
  }
});

test('phase 1 partielle (ok: true, partial: true) : pas de phase 2, suite de la phase 1', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, { ...PHASE1(), partial: true });
  const c = await engine.get(clip.id);
  assert.equal(c.images, null);
  assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-r1`);
  assert.equal(lastJob(kaggle).phase, 1);
});

test('deux suites automatiques au plus, puis « Réessayer » reprend au lieu de tout refaire', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, PHASE1());
  const phase2 = `${clip.kernel}-a`;
  await finishRun(ctx, phase2, { ok: false, partial: true, done: [0, 1], todo: [2, 3] });
  await finishRun(ctx, `${clip.kernel}-r1`, { ok: false, partial: true, done: [0, 1, 2], todo: [3] });
  assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-r2`);
  await finishRun(ctx, `${clip.kernel}-r2`, { ok: false, partial: true, done: [0, 1, 2], todo: [3], error: 'arrêt à l’échéance' });
  let c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /déjà fait sera gardé/);
  assert.equal(kaggle.pushes.length, 4);
  await engine.retry(clip.id);
  await engine.tick();
  const r3 = kaggle.pushes.at(-1);
  assert.equal(r3.slug, `${clip.kernel}-r3`);
  assert.deepEqual({ kernel: jobOf(r3).resume.kernel, version: jobOf(r3).resume.version }, { kernel: `${clip.kernel}-r2`, version: 1 });
  assert.equal(jobOf(r3).phase, 2);
  await finishRun(ctx, r3.slug, FINAL());
  c = await engine.get(clip.id);
  assert.equal(c.status, 'ready');
  assert.equal(c.kernel, r3.slug);
  assert.deepEqual(c.kernels, [clip.kernel, phase2, `${clip.kernel}-r1`, `${clip.kernel}-r2`, r3.slug]);
});

test('session en ERROR avec result.json partiel : suite par le relais signé, sans monter la version en erreur', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, PHASE1());
  const phase2 = `${clip.kernel}-a`;
  await finishRun(ctx, phase2, { ok: false, partial: true, done: [0], todo: [1, 2], error: 'MemoryError' }, 'ERROR');
  const suite = kaggle.pushes.at(-1);
  assert.equal(suite.slug, `${clip.kernel}-r1`);
  assert.ok(!suite.kernelSources.includes(phase2), 'une version en erreur n’est pas montée');
  assert.ok(suite.kernelSources.includes(clip.kernel), 'les images de la phase 1 restent montées');
  const r = jobOf(suite).resume;
  const u = new URL(r.url);
  assert.equal(u.searchParams.get('k'), phase2);
  assert.equal(u.searchParams.get('v'), '1');
  assert.ok(await checkPart({ SESSION_SECRET: SECRET }, clip.id, phase2, '1', u.searchParams.get('exp'), u.searchParams.get('sig')));
  assert.ok(!(await checkPart({ SESSION_SECRET: SECRET }, clip.id, phase2, '2', u.searchParams.get('exp'), u.searchParams.get('sig'))), 'autre version refusée');
});

// ---------- deux phases ----------

test('phase 2 lancée seule à la fin de la phase 1, images clés gardées et exposées', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, { format: '16:9' });
  await engine.tick();
  clock.advance(120);
  await engine.tick(); // RUNNING vu : runningAt posé
  const p1 = await jobRec(engine, clip.id);
  assert.ok(p1.runningAt);
  await finishRun(ctx, clip.kernel, PHASE1(['clip/cles/cle_000.png', '../secret', 'clip/cles/cle_001.png', 'clip/cles/cle_002.png']), 'COMPLETE', 1800);
  const c = await engine.get(clip.id);
  assert.deepEqual(c.images, { kernel: clip.kernel, version: 1, files: ['clip/cles/cle_000.png', 'clip/cles/cle_001.png', 'clip/cles/cle_002.png'], count: 3 });
  assert.equal(c.status, 'pending');
  assert.equal(c.phase, 2);
  assert.equal(c.runS, 1800);
  assert.equal((await engine.estimates())['clip:phase1'], 1800); // première mesure prise telle quelle
  // Phase 2 poussée dans le même passage, sans action de la mère.
  assert.equal(kaggle.pushes.length, 2);
  const push = kaggle.pushes[1];
  assert.equal(push.slug, `${clip.kernel}-a`);
  assert.deepEqual(push.kernelSources, ['poids-haut', 'poids-bas', 'poids-outils', song.kernel, clip.kernel]);
  const p = jobOf(push);
  assert.equal(p.phase, 2);
  assert.equal(p.images.kernel, clip.kernel);
  assert.equal(p.images.version, 1);
  assert.match(p.images.url, /\/api\/media\/[a-z0-9]+\/part\?k=vocalia-v-/);
  const E = clipSeconds(await engine.estimates(), 180);
  assert.equal(p.deadline_s, clipDeadline(E - 1800));
  assert.equal(p.seed, jobOf(kaggle.pushes[0]).seed);
  // La file montre la phase en cours ; la phase 2 garde la place du clip.
  const st = await engine.state();
  assert.equal(st.queue[0].phase, 2);
  assert.equal(st.clipPhases, 2);
});

test('phase 1 sans liste d’images : fichiers cle_NNN de la sortie', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  kaggle.outputsBy[`${clip.kernel}/1`] = ['result.json', 'clip/cles/cle_001.png', 'clip/etat.json', 'clip/cles/cle_000.png', 'planche_cles.png'];
  await finishRun(ctx, clip.kernel, { ok: true, phase: 1, outputs: {}, meta: {} });
  assert.deepEqual((await engine.get(clip.id)).images.files, ['clip/cles/cle_000.png', 'clip/cles/cle_001.png']);
  // Aperçus JPEG (clip.py, R10) préférés aux PNG ; une image par plan dessiné, dans l'ordre des plans, trous compris.
  const ctx2 = setup();
  const song2 = await readySong(ctx2.engine);
  const clip2 = await ctx2.engine.createClip(song2.id, {});
  await ctx2.engine.tick();
  ctx2.kaggle.outputsBy[`${clip2.kernel}/1`] = ['clip/cles/cle_010.png', 'clip/cles/apercu_010.jpg', 'clip/cles/cle_002.png', 'clip/cles/apercu_000.jpg',
    'clip/cles/cle_000.png', 'clip/cles/apercu_..1.jpg', 'planche_cles.png'];
  await finishRun(ctx2, clip2.kernel, { ok: true, phase: 1, outputs: {}, meta: {} });
  const img = (await ctx2.engine.get(clip2.id)).images;
  assert.deepEqual(img.files, ['clip/cles/apercu_000.jpg', 'clip/cles/cle_002.png', 'clip/cles/apercu_010.jpg']);
  assert.equal(img.count, 3);
});

test('CLIP_PHASES = 1 : un seul notebook avec WEIGHTS_CLIP et l’échéance du clip entier', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  const push = kaggle.pushes[0];
  const p = jobOf(push);
  assert.equal(p.phase, undefined);
  assert.deepEqual(push.kernelSources, ['poids-tout', song.kernel]);
  assert.equal(p.deadline_s, clipDeadline(clipSeconds(DEFAULT_ESTIMATES, 180)));
  assert.equal(p.deadline_s, 28455); // E = 17 770 s (phase 1 + tous les plans au rythme M3 + montage)
  await finishRun(ctx, clip.kernel, FINAL());
  assert.equal((await engine.get(clip.id)).status, 'ready');
  assert.equal(kaggle.pushes.length, 1);
});

// ---------- délais comptés depuis le vrai démarrage ----------

test('runningAt : longue file d’attente sans échec, délai compté depuis le premier RUNNING', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  const deadline = lastJob(kaggle).deadline_s;
  kaggle.statuses[clip.kernel] = { status: 'QUEUED' };
  clock.advance(6 * 3600);
  await engine.tick();
  let job = await jobRec(engine, clip.id);
  assert.equal(job.status, 'running');
  assert.equal(job.runningAt, null);
  assert.equal((await engine.state()).queue[0].machine, 'waiting');
  kaggle.statuses[clip.kernel] = { status: 'RUNNING' };
  await engine.tick();
  job = await jobRec(engine, clip.id);
  const runningAt = job.runningAt;
  assert.equal(runningAt, clock.now());
  // Bien au-delà de l'échéance comptée depuis le lancement, mais pas depuis le démarrage : on attend.
  clock.advance(deadline + 500);
  await engine.tick();
  assert.equal((await jobRec(engine, clip.id)).status, 'running');
  assert.equal((await jobRec(engine, clip.id)).runningAt, runningAt, 'runningAt ne bouge plus');
  // Échéance + 10 min dépassée, mais Kaggle dit encore « en cours » (il coupe à échéance + 15 min) : en retard,
  // toujours suivi, aucun échec déclaré sur un result.json pas encore publié.
  clock.advance(200);
  await engine.tick();
  job = await jobRec(engine, clip.id);
  assert.equal(job.status, 'running');
  assert.ok(job.overdue);
  assert.equal((await engine.state()).queue[0].late, true);
  clock.advance(1990); // échéance + 15 min + 30 min - 10 s : toujours suivi
  await engine.tick();
  assert.equal((await jobRec(engine, clip.id)).status, 'running');
  // Toujours aucun statut final 30 min après la coupure de Kaggle : session bloquée, échec.
  clock.advance(20);
  await engine.tick();
  const c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /trop de temps/);
  assert.equal(kaggle.pushes.length, 1, 'pas de nouvelle tentative automatique pour un délai dépassé');
});

test('échéance dépassée pendant que Kaggle tourne encore, puis fin réussie : rien n’est perdu', async () => {
  // Cas de la revue : phase 1 d'échéance 4950 s ; le Worker concluait à 4950 + 601 s pendant que la session
  // finissait 4 min plus tard avec ok: true. Le clip restait en erreur et « Réessayer » repartait de zéro.
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  clock.advance(120);
  await engine.tick(); // RUNNING vu
  const deadline = lastJob(kaggle).deadline_s;
  assert.equal(deadline, 4950);
  clock.advance(deadline + 601);
  await engine.tick();
  assert.equal((await jobRec(engine, clip.id)).status, 'running');
  assert.equal((await engine.get(clip.id)).status, 'pending');
  await finishRun(ctx, clip.kernel, PHASE1(), 'COMPLETE', 240);
  const c = await engine.get(clip.id);
  assert.equal(c.status, 'pending');
  assert.equal(c.images.count, 2);
  assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-a`, 'phase 2 lancée');
});

test('échéance dépassée puis session coupée par Kaggle (ERROR) avec un result.json partiel : suite par le relais', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  clock.advance(120);
  await engine.tick();
  const deadline = lastJob(kaggle).deadline_s;
  // Pendant la session, la sortie n'est pas listée : rien n'est lu tant que le statut n'est pas final.
  clock.advance(deadline + 700);
  await engine.tick();
  assert.equal((await jobRec(engine, clip.id)).status, 'running');
  await finishRun(ctx, clip.kernel, { ok: false, partial: true, done: [0, 1], todo: [2], stopped: 'echeance' }, 'ERROR', 200);
  const r1 = kaggle.pushes.at(-1);
  assert.equal(r1.slug, `${clip.kernel}-r1`);
  assert.ok(!r1.kernelSources.includes(clip.kernel), 'version en erreur : relais, pas de montage');
  assert.ok(jobOf(r1).resume.url);
  assert.equal(jobOf(r1).deadline_s, Math.min(deadline, clipDeadline(clipWorkSeconds(DEFAULT_ESTIMATES, 180, 1))), 'échéance de la suite sur le travail restant');
});

test('session bloquée (aucun statut final) avec un result.json partiel : « Réessayer » reprend par le relais', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  clock.advance(120);
  await engine.tick();
  kaggle.results[`${clip.kernel}/1`] = { ok: false, partial: true, done: [0, 1], todo: [2] };
  clock.advance(lastJob(kaggle).deadline_s + 900 + 1800 + 10);
  await engine.tick();
  const c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /déjà fait sera gardé/);
  assert.deepEqual(c.resume, { kernel: clip.kernel, version: 1, phase: null, mounted: false, jobId: c.jobId });
  await engine.retry(clip.id);
  await engine.tick();
  const r1 = kaggle.pushes.at(-1);
  assert.equal(r1.slug, `${clip.kernel}-r1`);
  assert.ok(!r1.kernelSources.includes(clip.kernel));
  assert.ok(jobOf(r1).resume.url);
});

test('jamais vu RUNNING : chanson comme clip en échec après 12 h de file seulement', async () => {
  // Une session encore en file chez Kaggle ne peut pas être annulée et compte dans ses 2 places : l'annoncer en
  // échec plus tôt ne libère rien, et elle partirait quand même ensuite (réserve consommée pour rien).
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  const s = await engine.createSong({ lyrics: 'La la la' });
  await engine.generateSong(s.id);
  await engine.tick();
  kaggle.statuses[s.kernel] = { status: 'QUEUED' };
  kaggle.statuses[clip.kernel] = { status: 'QUEUED' };
  // 4 h de file (mesuré sur Kaggle) : toujours en attente, sans erreur.
  clock.advance(4 * 3600);
  await engine.tick();
  assert.equal((await engine.get(s.id)).status, 'song_pending');
  assert.equal((await engine.get(clip.id)).status, 'pending');
  clock.advance(7.9 * 3600);
  await engine.tick();
  assert.equal((await engine.get(s.id)).status, 'song_pending');
  clock.advance(0.2 * 3600);
  await engine.tick();
  const c = await engine.get(s.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /n'a pas pu démarrer/);
  assert.match((await engine.store.get(`j:${c.jobId}`)).error, /jamais démarré \(QUEUED depuis 12\.1 h\)/);
  const cc = await engine.get(clip.id);
  assert.equal(cc.status, 'error');
  assert.match(cc.error, /n'a pas pu démarrer/);
});

test('un avancement reçu prouve que la session tourne : le délai part de là', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  kaggle.statuses[clip.kernel] = { status: 'QUEUED' }; // Kaggle tarde à dire « RUNNING »
  clock.advance(300);
  const jobId = (await engine.get(clip.id)).jobId;
  await engine.progress(jobId, { phase: null, step: 'analyse' });
  assert.equal((await engine.store.get(`j:${jobId}`)).runningAt, clock.now());
  clock.advance(60);
  await engine.progress(jobId, { phase: null, step: 'storyboard' });
  assert.equal((await engine.store.get(`j:${jobId}`)).runningAt, clock.now() - 60_000, 'premier avancement seulement');
});

test('clip déjà en cours avant cette version (sans runningAt ni échéance) : suivi sans échec, puis prêt', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const id = 'old0000001';
  await engine.store.put(`c:${id}`, { id, kind: 'clip', songId: song.id, createdAt: 1, updatedAt: 1, title: 'x', request: { description: '', visualStyle: 'realiste', format: '16:9' }, duration: 'standard', status: 'pending', jobId: 'oldjob000001', kernel: `vocalia-v-${id}`, video: null, error: null });
  await engine.store.put('j:oldjob000001', { id: 'oldjob000001', kind: 'clip', target: id, status: 'running', createdAt: 1, startedAt: 1, finishedAt: null, slug: `vocalia-v-${id}`, version: 1, params: { type: 'clip', id, songDurationS: 180 }, kernelSources: [], attempts: 0, lastStatus: 'RUNNING', error: null, variant: 'standard' });
  kaggle.versions[`vocalia-v-${id}`] = 1;
  kaggle.statuses[`vocalia-v-${id}`] = { status: 'RUNNING' };
  clock.advance(20 * 3600); // l'ancienne règle (depuis le lancement) aurait déclaré l'échec
  await engine.tick();
  assert.equal((await engine.store.get('j:oldjob000001')).status, 'running');
  assert.equal((await engine.store.get('j:oldjob000001')).runningAt, clock.now());
  await finishRun(ctx, `vocalia-v-${id}`, { ok: true, outputs: { video: 'clip.mp4' }, meta: { duration_s: 180 } });
  const c = await engine.get(id);
  assert.equal(c.status, 'ready');
  assert.equal(c.video.kernel, `vocalia-v-${id}`);
});

test('demande de clip gardée avant cette version : relancée avec le nouveau contrat', async () => {
  const ctx = setup({ CLIPS_READY: '0' });
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const id = 'old0000002';
  await engine.store.put(`c:${id}`, { id, kind: 'clip', songId: song.id, createdAt: 1, updatedAt: 1, title: 'x', request: { description: 'Un jardin', visualStyle: 'conte', format: '9:16' }, duration: 'standard', status: 'pending', jobId: 'oldjob000002', kernel: `vocalia-v-${id}`, video: null, error: null });
  await engine.store.put('j:oldjob000002', { id: 'oldjob000002', kind: 'clip', target: id, status: 'pending', createdAt: 2, startedAt: null, finishedAt: null, slug: `vocalia-v-${id}`, version: null, params: { type: 'clip', id, songId: song.id, description: 'Un jardin', visualStyle: 'conte', format: '9:16', duration: 'standard', songDurationS: 180, audio: { kind: 'kernel', kernel: song.kernel, version: 2, file: 'chanson.mp3' } }, kernelSources: [song.kernel], attempts: 0, lastStatus: null, error: null, variant: 'standard' });
  await engine.tick();
  assert.equal(kaggle.pushes.length, 0);
  engine.env.CLIPS_READY = '1';
  await engine.tick();
  const p = lastJob(kaggle);
  assert.equal(p.contract, 2);
  assert.equal(p.phase, 1);
  assert.equal(p.visualStyle, 'conte');
  assert.equal(p.karaoke, 'auto');
  assert.ok(p.seed > 0 && p.deadline_s === 4950 && p.progress_url);
  assert.deepEqual(kaggle.pushes[0].kernelSources, ['poids-paroles', 'poids-images', 'poids-outils', song.kernel]);
});

// ---------- garde-fou de quota ----------

test('garde-fou de quota : le clip attend la remise à zéro, les chansons partent, quota relu avant de lancer', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  kaggle.quotaValue = { usedHours: 25, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {}); // 3 min : E ≈ 4,9 h, il faudrait 1,25 × 4,9 + 2 ≈ 8,2 h
  const other = await engine.createSong({ description: 'une chanson' });
  await engine.tick();
  assert.deepEqual(kaggle.pushes.map((p) => p.slug), [other.kernel]);
  let job = await jobRec(engine, clip.id);
  assert.equal(job.status, 'pending');
  assert.equal(job.quotaWait.resetAt, Date.parse('2026-12-12T00:00:00Z'));
  assert.equal(job.quotaWait.needS, Math.round(1.25 * clipSeconds(DEFAULT_ESTIMATES, 180) + 7200));
  let st = await engine.state();
  let q = st.queue.find((x) => x.target === clip.id);
  assert.equal(q.quotaWait, true);
  assert.equal(q.startsAt, Date.parse('2026-12-12T00:00:00Z'));
  assert.equal(q.remainingSeconds, null);
  assert.equal(st.quotaResetAt, Date.parse('2026-12-12T00:00:00Z'));
  // Pas de nouvel essai (ni d'appel au quota) avant 30 min.
  kaggle.quotaValue = { usedHours: 0, totalHours: 30, refreshAt: '2026-12-19T00:00:00Z' };
  const calls = kaggle.quotaCalls;
  clock.advance(600);
  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
  assert.equal(kaggle.quotaCalls, calls, 'quota gardé en cache 30 min hors lancement de clip');
  // Après 30 min : quota relu juste avant (il a été remis à zéro), le clip part.
  clock.advance(21 * 60);
  await engine.tick();
  assert.equal(kaggle.pushes.at(-1).slug, clip.kernel);
  assert.ok(kaggle.quotaCalls > calls);
  job = await jobRec(engine, clip.id);
  assert.equal(job.quotaWait, null);
  st = await engine.state();
  q = st.queue.find((x) => x.target === clip.id);
  assert.equal(q.quotaWait, false);
  assert.equal(q.startsAt, null);
});

test('garde-fou de quota : la limite exacte (reste − 1,25 × E ≥ 2 h) et la phase 2 d’un clip accepté', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine, { audio: { version: 2, file: 'chanson.mp3', durationS: 60 } });
  const need = 1.25 * clipSeconds(DEFAULT_ESTIMATES, 60) + 7200; // E = 7 673 s (phase 1 + 11 plans + montage)
  kaggle.quotaValue = { usedHours: 30 - (need - 60) / 3600, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  assert.equal(kaggle.pushes.length, 0);
  kaggle.quotaValue = { usedHours: 30 - need / 3600, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
  ctx.clock.advance(31 * 60);
  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
  // Quota presque vide après la phase 1 : la phase 2 part quand même (15 min suffisent).
  kaggle.quotaValue = { usedHours: 29.5, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
  await finishRun(ctx, clip.kernel, PHASE1());
  assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-a`);
});

test('garde-fou de quota : attente annoncée dès la demande (dernier quota lu), confirmée ou levée au passage suivant', async () => {
  const low = { usedHours: 25, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
  const start = async (quota, env = {}) => {
    const ctx = setup(env);
    ctx.kaggle.quotaValue = { ...quota };
    await ctx.engine.refreshQuota(true); // quota déjà lu par un passage précédent
    const calls = ctx.kaggle.quotaCalls;
    const song = await readySong(ctx.engine);
    const clip = await ctx.engine.createClip(song.id, {});
    assert.equal(ctx.kaggle.quotaCalls, calls, 'aucun appel à Kaggle pendant la demande');
    const q = (await ctx.engine.state()).queue.find((x) => x.target === clip.id);
    return { ...ctx, clip, q };
  };
  // Réserve trop juste d'après le dernier quota lu : le site l'annonce tout de suite (pas d'heure de fin fausse).
  const a = await start(low);
  assert.equal(a.q.quotaWait, true);
  assert.equal(a.q.startsAt, Date.parse('2026-12-12T00:00:00Z'));
  assert.equal(a.q.remainingSeconds, null);
  assert.equal((await jobRec(a.engine, a.clip.id)).quotaWait.provisional, true);
  // Passage suivant : quota relu, attente confirmée (sans la marque « provisoire »), rien n'est lancé.
  a.clock.advance(6 * 60);
  await a.engine.tick();
  assert.equal(a.kaggle.pushes.length, 0);
  const confirmed = (await jobRec(a.engine, a.clip.id)).quotaWait;
  assert.equal(confirmed.provisional, undefined);
  assert.equal(confirmed.needS, Math.round(1.25 * clipSeconds(DEFAULT_ESTIMATES, 180) + 7200));
  // Quota remis à zéro entre-temps : le passage suivant relit le quota, lève l'attente et lance le clip.
  const b = await start(low);
  b.kaggle.quotaValue = { usedHours: 0, totalHours: 30, refreshAt: '2026-12-19T00:00:00Z' };
  b.clock.advance(6 * 60);
  await b.engine.tick();
  assert.equal(b.kaggle.pushes.at(-1).slug, b.clip.kernel);
  assert.equal((await jobRec(b.engine, b.clip.id)).quotaWait, null);
  // Assez de réserve : rien d'annoncé, une heure de fin.
  const c = await start({ usedHours: 1, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' });
  assert.equal(c.q.quotaWait, false);
  assert.ok(c.q.remainingSeconds > 0);
  // Quota gardé d'avant la dernière remise à zéro (date de Kaggle passée) : il ne dit plus rien, rien d'annoncé.
  const d = await start({ ...low, refreshAt: new Date(500_000).toISOString() });
  assert.equal(d.q.quotaWait, false);
  // Clips encore en préparation (CLIPS_READY = 0) : demande gardée, sans attente de quota.
  const e = await start(low, { CLIPS_READY: '0' });
  assert.equal(e.q.held, true);
  assert.equal((await jobRec(e.engine, e.clip.id)).quotaWait, undefined);
});

test('remise à zéro du quota : date de Kaggle, sinon samedi 00:00 UTC', () => {
  const now = Date.parse('2026-12-09T15:00:00Z'); // mercredi
  assert.equal(quotaResetAt({ refreshAt: '2026-12-12T00:00:00Z' }, now), Date.parse('2026-12-12T00:00:00Z'));
  assert.equal(quotaResetAt(null, now), Date.parse('2026-12-12T00:00:00Z'));
  assert.equal(quotaResetAt({ refreshAt: 'n’importe quoi' }, Date.parse('2026-12-12T10:00:00Z')), Date.parse('2026-12-19T00:00:00Z'));
});

// ---------- nouvelles tentatives ----------

test('erreur passagère : une seule nouvelle tentative automatique, nouvelle graine ; erreur de code : aucune', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  const seed1 = lastJob(kaggle).seed;
  await finishRun(ctx, clip.kernel, undefined, 'ERROR'); // tuée sans result.json
  assert.equal(kaggle.pushes.length, 1, 'result.json relu pendant 5 min (sorties pas encore listées)');
  clock.advance(300);
  await engine.tick();
  let c = await engine.get(clip.id);
  assert.equal(c.status, 'pending');
  assert.equal(c.autoRetries, 1);
  assert.equal(kaggle.pushes.length, 2);
  assert.equal(kaggle.pushes[1].slug, clip.kernel);
  assert.notEqual(lastJob(kaggle).seed, seed1);
  await finishRun(ctx, clip.kernel, undefined, 'ERROR');
  clock.advance(300);
  await engine.tick();
  c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /n'a pas pu être créé/);
  assert.equal(kaggle.pushes.length, 2);
  // « Réessayer » sans plan sauvegardé : nouveau départ, nouvelle graine.
  await engine.retry(clip.id);
  await engine.tick();
  assert.equal(kaggle.pushes.length, 3);
  assert.ok(![seed1, jobOf(kaggle.pushes[1]).seed].includes(lastJob(kaggle).seed));
  assert.equal(lastJob(kaggle).resume, undefined);
  // Erreur de code (result.json lisible) : pas de nouvelle tentative automatique.
  await finishRun(ctx, clip.kernel, { ok: false, error: 'ValueError: storyboard vide' });
  c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.equal(kaggle.pushes.length, 3);
});

test('mémoire épuisée en phase 2 sans plan fait : la phase 2 seule est relancée (images gardées)', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, PHASE1());
  const seed = lastJob(kaggle).seed;
  await finishRun(ctx, `${clip.kernel}-a`, { ok: false, error: 'ComfyError: CUDA out of memory' });
  const p = lastJob(kaggle);
  assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-a`);
  assert.equal(p.phase, 2);
  assert.equal(p.images.kernel, clip.kernel);
  assert.notEqual(p.seed, seed);
  assert.equal(kaggle.pushes.length, 3);
});

// ---------- arrêt et avancement ----------

test('avancement exposé au site ; suppression pendant le calcul : stop sur progress_url, corbeille après la fin', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, PHASE1());
  const phase2 = `${clip.kernel}-a`;
  clock.advance(120);
  await engine.tick();
  const jobId = (await engine.get(clip.id)).jobId;
  assert.deepEqual(await engine.progress(jobId, { phase: 2, step: 'animation', k: 3, N: 10, rythme: 290.4, eta_s: 2030 }), { stop: false });
  const st = await engine.state();
  const q = st.queue.find((x) => x.target === clip.id);
  assert.deepEqual(q.progress, { phase: 2, step: 'animation', done: 3, total: 10, readyAt: clock.now() + 2030 * 1000, at: clock.now() });
  assert.equal(q.remainingSeconds, 2030);
  // Valeurs invalides ignorées (aucun contenu accepté).
  await engine.progress(jobId, { done: 'trois', total: -1, step: '<b>', eta_s: 1e9 });
  const p = (await engine.store.get(`j:${jobId}`)).progress;
  assert.equal(p.done, null);
  assert.equal(p.step, null);
  assert.equal(p.etaS, null);
  assert.deepEqual(await engine.progress('inconnu00001', { k: 1, N: 2 }), { stop: true });

  await engine.remove(clip.id);
  assert.deepEqual(await engine.progress(jobId, { k: 4, N: 10 }), { stop: true });
  assert.deepEqual(kaggle.canceled, [], 'pas d’arrêt Kaggle sans identifiant de session');
  await engine.tick();
  assert.deepEqual(kaggle.removed, [], 'notebooks gardés tant que la session tourne');
  // Le notebook s'arrête proprement (sortie partielle) : aucune suite, puis corbeille.
  await finishRun(ctx, phase2, { ok: false, partial: true, done: [0, 1, 2, 3], todo: [4] });
  assert.equal((await engine.store.get(`j:${jobId}`)).status, 'canceled');
  assert.equal(kaggle.pushes.length, 2);
  await engine.tick();
  assert.deepEqual(kaggle.removed, [clip.kernel, phase2]);
  assert.equal((await engine.store.list('trash:')).size, 0);
});

test('kaggle_session_id donné par le notebook : CancelKernelSession à la suppression ; session_id de clip.py ignoré', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  const jobId = (await engine.get(clip.id)).jobId;
  // session_id : identifiant interne de clip.py (hexadécimal, ou entier qui n'est pas une session Kaggle) : ignoré.
  await engine.progress(jobId, { phase: 1, step: 'analyse', session_id: '3f2a9c1b7d4e' });
  await engine.progress(jobId, { phase: 1, step: 'analyse', session_id: 777 });
  assert.equal((await engine.store.get(`j:${jobId}`)).sessionId, undefined);
  await engine.progress(jobId, { phase: 1, step: 'analyse', kaggle_session_id: 123456789 });
  await engine.progress(jobId, { kaggle_session_id: 42 }); // le premier identifiant reste
  await engine.remove(song.id); // la chanson et son clip
  assert.deepEqual(kaggle.canceled, [123456789]);
});

test('état : un clip ne compte que les clips devant lui, plafonné ; les chansons ne comptent pas les clips', async () => {
  const ctx = setup({ CLIP_PHASES: '1', MAX_RUNNING: '2' });
  const { engine, clock } = ctx;
  const song = await readySong(engine);
  const a = await engine.createClip(song.id, {});
  await engine.tick();
  clock.advance(120);
  await engine.tick();
  const b = await engine.createClip(song.id, {});
  const s1 = await engine.createSong({ description: 'une' });
  const s2 = await engine.createSong({ description: 'deux' });
  await engine.tick();
  clock.advance(3600);
  const st = await engine.state();
  const E = clipSeconds(DEFAULT_ESTIMATES, 180);
  const qa = st.queue.find((x) => x.target === a.id);
  const qb = st.queue.find((x) => x.target === b.id);
  assert.equal(qa.status, 'running');
  assert.equal(qa.remainingSeconds, E - 3600);
  assert.equal(qb.status, 'pending');
  assert.equal(qb.remainingSeconds, (E - 3600) + E + 60);
  const q1 = st.queue.find((x) => x.target === s1.id);
  const q2 = st.queue.find((x) => x.target === s2.id);
  assert.ok(q1.status === 'running' && q1.remainingSeconds < 3600, 'la chanson tourne à côté du clip');
  assert.ok(q2.remainingSeconds < 2 * 3600, 'aucun clip compté devant une chanson');
  // Import de 8 min : plans plafonnés ; l'estimation est la somme des deux phases prévues (au-delà de 7 h + post ×
  // minutes, plafond de la seule formule de départ), jamais au-delà de l'échéance interne.
  assert.equal(clipSeconds(DEFAULT_ESTIMATES, 480), clipPhase1Seconds(DEFAULT_ESTIMATES, 480) + clipPhase2Seconds(DEFAULT_ESTIMATES, 480));
  assert.ok(clipSeconds(DEFAULT_ESTIMATES, 480) > 7 * 3600 + 190 * 8);
  assert.equal(clipDeadline(clipSeconds(DEFAULT_ESTIMATES, 480)), 9 * 3600);
  assert.ok(clipSeconds({ ...DEFAULT_ESTIMATES, 'clip:post': 2000 }, 480) <= 9 * 3600 - 1200);
});

test('apprentissage : sessions additionnées depuis runningAt, modèle mesuré depuis meta.timings_model', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const run = async (extraFinal) => {
    const clip = await engine.createClip(song.id, {});
    await engine.tick();
    clock.advance(600); // 10 min de file : non comptées
    kaggle.statuses[clip.kernel] = { status: 'RUNNING' };
    await engine.tick();
    await finishRun(ctx, clip.kernel, PHASE1(), 'COMPLETE', 1800);
    const phase2 = `${clip.kernel}-a`;
    clock.advance(300);
    await engine.tick();
    await finishRun(ctx, phase2, FINAL(extraFinal), 'COMPLETE', 3 * 3600);
    return engine.get(clip.id);
  };
  const c = await run({ meta: { duration_s: 180, timings_model: { fixe_s: 1400, par_plan_s: 300, plans_uniques: 31, post_s: 600 } } });
  assert.equal(c.status, 'ready');
  assert.equal(c.runS, 1800 + 3 * 3600);
  let est = await engine.estimates();
  assert.equal(est['clip:base'], 1400);
  assert.equal(est['clip:par_plan'], 300);
  assert.equal(est['clip:post'], 200);
  assert.equal(est['clip:mesures'], 1);
  assert.equal(est['clip:minute'], Math.round(4400 * 0.6 + ((12600 - 1200) / 3) * 0.4));
  assert.equal(clipSeconds(est, 180), Math.round(1400 + est['clip:minute'] * 3), 'formule de départ jusqu’à deux clips mesurés');
  await run({ meta: { duration_s: 180, timings_model: { fixe_s: 1600, par_plan_s: 280, plans_uniques: 30, post_s: 540 } } });
  est = await engine.estimates();
  assert.equal(est['clip:mesures'], 2);
  assert.equal(est['clip:base'], Math.round(1400 * 0.6 + 1600 * 0.4));
  assert.equal(est['clip:par_plan'], Math.round(300 * 0.6 + 280 * 0.4));
  const shots = Math.ceil((0.78 * 180) / 4.5);
  assert.equal(clipSeconds(est, 180), Math.round(1.15 * (est['clip:base'] + shots * est['clip:par_plan'] + est['clip:post'] * 3)));
  // Modèle absurde ignoré.
  await run({ meta: { duration_s: 180, timings_model: { fixe_s: -5, par_plan_s: 'x', post_s: 1 } } });
  assert.equal((await engine.estimates())['clip:mesures'], 2);
});

// ---------- routes du Worker : progress_url, images clés, relais ----------

function workerEnv(engine) {
  return {
    SESSION_SECRET: SECRET, KAGGLE_API_TOKEN: 'jeton-factice', KAGGLE_USERNAME: 'compte-factice', PUBLIC_API_BASE: 'https://api.exemple',
    HUB: { idFromName: () => 'vocalia', get: () => ({ get: async (id) => (await engine.store.get(`c:${id}`)) || null, progress: (j, b) => engine.progress(j, b) }) },
  };
}

test('route progress_url : signature HMAC vérifiée (altérée, expirée, autre job refusées)', async () => {
  const ctx = setup({ SESSION_SECRET: SECRET });
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  await engine.createClip(song.id, {});
  await engine.tick();
  const url = lastJob(kaggle).progress_url;
  const env = workerEnv(engine);
  const post = (u, body = { phase: 1, step: 'storyboard', done: 1, total: 4 }) => worker.fetch(new Request(u, { method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body) }), env);
  let res = await post(url);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true, stop: false });
  const u = new URL(url);
  const sig = u.searchParams.get('sig');
  u.searchParams.set('sig', (sig[0] === 'A' ? 'B' : 'A') + sig.slice(1));
  assert.equal((await post(u.toString())).status, 403);
  const other = new URL(url);
  other.pathname = '/api/progress/autrejob0001';
  assert.equal((await post(other.toString())).status, 403);
  const longer = new URL(url);
  longer.searchParams.set('exp', String(Number(longer.searchParams.get('exp')) + 3600));
  assert.equal((await post(longer.toString())).status, 403, 'expiration repoussée : signature fausse');
  const jobId = new URL(url).pathname.split('/').pop();
  const expired = await signMedia({ SESSION_SECRET: SECRET }, `/api/progress/${jobId}`, 60, Date.now() - 3600_000);
  assert.equal((await post(`https://api.exemple${expired}`)).status, 403);
  assert.equal((await post(url, 'pas du json')).status, 400);
  assert.equal((await worker.fetch(new Request(url), env)).status, 401, 'GET : route d’API ordinaire, jeton exigé');
  // Clip supprimé : {stop: true}.
  await engine.remove((await engine.creations()).find((c) => c.kind === 'clip').id);
  res = await post(url);
  assert.deepEqual(await res.json(), { ok: true, stop: true });
});

test('routes images clés, version sans paroles et relais d’une session précédente', async () => {
  const ctx = setup();
  const { engine } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, PHASE1(['clip/cles/cle_000.png', 'clip/cles/cle_001.png']));
  await finishRun(ctx, `${clip.kernel}-a`, FINAL());
  const env = workerEnv(engine);
  const real = globalThis.fetch;
  const seen = [];
  globalThis.fetch = async (url, init) => {
    if (String(url).includes('ListKernelSessionOutput')) {
      const body = JSON.parse(init.body);
      seen.push(`${body.kernelSlug}@${body.versionLabel}`);
      const files = ['clip/cles/cle_000.png', 'clip/cles/cle_001.png', 'clip.mp4', 'clip_sans_paroles.mp4', 'clip/etat.json'];
      return new Response(JSON.stringify({ files: files.map((f) => ({ fileName: f, url: `https://stockage.exemple/${body.kernelSlug}/${f}` })) }));
    }
    return new Response(`contenu de ${url}`, { headers: { 'content-length': '10' } });
  };
  try {
    // Liens signés ajoutés à l'état : images clés, clip, clip sans paroles.
    const st = await worker.fetch(new Request('https://api.exemple/api/state', { headers: { authorization: `Bearer ${(await (await import('../src/auth.js')).issueToken(env)).token}` } }), { ...env, HUB: { idFromName: () => 'vocalia', get: () => ({ state: () => engine.state() }) } });
    const media = (await st.json()).creations.find((c) => c.id === clip.id).media;
    assert.equal(media.keys.length, 2);
    assert.match(media.keys[1], /^https:\/\/api\.exemple\/api\/media\/[a-z0-9]+\/key\?exp=\d+&sig=[^&]+&i=1$/);
    assert.ok(media.plain && media.plainDownload && media.video && media.download);
    let res = await worker.fetch(new Request(media.keys[1]), env);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get('content-type'), 'image/png');
    assert.equal(await res.text(), `contenu de https://stockage.exemple/${clip.kernel}/clip/cles/cle_001.png`);
    assert.equal((await worker.fetch(new Request(media.keys[1].replace('&i=1', '&i=7')), env)).status, 404);
    res = await worker.fetch(new Request(media.video), env);
    assert.equal(await res.text(), `contenu de https://stockage.exemple/${clip.kernel}-a/clip.mp4`, 'vidéo lue dans le notebook de la phase 2');
    res = await worker.fetch(new Request(media.plainDownload), env);
    assert.equal(await res.text(), `contenu de https://stockage.exemple/${clip.kernel}-a/clip_sans_paroles.mp4`);
    assert.match(res.headers.get('content-disposition'), /filename="Pour-Lucie-sans-paroles\.mp4"/);
    // Relais pour le notebook : fichier de la version signée d'un notebook du clip, rien d'autre.
    const base = `https://api.exemple${await signPart(env, clip.id, `${clip.kernel}-a`, 1)}`;
    res = await worker.fetch(new Request(`${base}&f=clip/etat.json`), env);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get('content-type'), 'application/json');
    assert.equal(res.headers.get('cache-control'), 'private, no-store');
    assert.ok(seen.includes(`${clip.kernel}-a@v1`));
    assert.equal((await worker.fetch(new Request(`${base}&f=../../secret`), env)).status, 400);
    assert.equal((await worker.fetch(new Request(`${base.replace('&v=1', '&v=2')}&f=clip/etat.json`), env)).status, 403);
    const foreign = `https://api.exemple${await signPart(env, clip.id, 'vocalia-v-autreclip01', 1)}&f=clip/etat.json`;
    assert.equal((await worker.fetch(new Request(foreign), env)).status, 404, 'notebook qui n’est pas à ce clip');
  } finally {
    globalThis.fetch = real;
  }
});

// ---------- revue du 2026-12-06 ----------

// Clip arrivé en phase 2 : phase 1 réussie en `p1S` secondes, phase 2 lancée dans le même passage.
async function toPhase2(ctx, { p1S = 1800, extra = {} } = {}) {
  const { engine, kaggle } = ctx;
  const song = await readySong(engine, extra);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, PHASE1(), 'COMPLETE', p1S);
  assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-a`);
  return { song, clip, phase2: `${clip.kernel}-a` };
}
const leftHours = (s) => ({ usedHours: 30 - s / 3600, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' });

test('session tuée avec un result.json intermédiaire (ok: false, error: null, sans partial) : erreur passagère', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const { clip, phase2 } = await toPhase2(ctx);
  // Quota : assez pour 1,25 × la phase 2, pas pour la réserve de 2 h en plus.
  const E2 = clipPhase2Seconds(await engine.estimates(), 180);
  kaggle.quotaValue = leftHours(1.25 * E2 + 100);
  await finishRun(ctx, phase2, { ok: false, type: 'clip', error: null, timings: { demarrage: 90 }, outputs: {}, meta: {} }, 'ERROR', 9000);
  let c = await engine.get(clip.id);
  assert.equal(c.status, 'pending', 'nouvelle tentative automatique');
  assert.equal(c.autoRetries, 1);
  const push = kaggle.pushes.at(-1);
  assert.equal(push.slug, phase2);
  assert.equal(kaggle.versions[phase2], 2, 'phase 2 relancée (images gardées), sans attendre la remise à zéro');
  let job = await jobRec(engine, clip.id);
  assert.equal(job.guard, false);
  assert.equal(job.needS, E2);
  // Travail utile ramené à la phase 1 ; la session perdue ne compte que dans le temps consommé.
  assert.equal(c.runS, 1800);
  assert.equal(c.phase1S, 1800);
  assert.equal(c.spentS, 1800 + 9000);
  // Même cas, sans aucun résultat lisible ensuite : plus de tentative automatique ; « Réessayer » passe le
  // garde-fou complet (1,25 × E2 + 2 h) et attend la remise à zéro.
  await finishRun(ctx, phase2, { ok: false, type: 'clip', error: null, timings: {} }, 'ERROR', 600);
  c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /n'a pas pu être créé/);
  await engine.retry(clip.id);
  await engine.tick();
  job = await jobRec(engine, clip.id);
  assert.equal(job.status, 'pending');
  assert.equal(job.guard, true);
  assert.equal(job.quotaWait.needS, Math.round(1.25 * E2 + 7200));
  // Une erreur de code COMPLETE avec ok: false sans message n'est pas passagère.
  const other = setup();
  const p = await toPhase2(other);
  await finishRun(other, p.phase2, { ok: false, error: null }, 'COMPLETE');
  assert.equal((await other.engine.get(p.clip.id)).status, 'error');
});

test('lecture de result.json impossible (API Kaggle 503) : le job reste suivi et le résultat est relu', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const { clip, phase2 } = await toPhase2(ctx);
  const real = kaggle.readJson.bind(kaggle);
  let failures = 2;
  kaggle.readJson = async (slug, version) => {
    if (slug === phase2 && failures-- > 0) throw new Error('ListKernelSessionOutput 503');
    return real(slug, version);
  };
  const pushes = kaggle.pushes.length;
  await finishRun(ctx, phase2, FINAL(), 'COMPLETE', 3 * 3600);
  let job = await jobRec(engine, clip.id);
  assert.equal(job.status, 'running');
  assert.equal(job.readWait.n, 1);
  assert.equal((await engine.get(clip.id)).status, 'pending');
  assert.equal(machineOfQueue(await engine.state(), clip.id), 'running');
  clock.advance(60);
  await engine.tick();
  assert.equal((await jobRec(engine, clip.id)).status, 'running');
  clock.advance(60);
  await engine.tick();
  const c = await engine.get(clip.id);
  assert.equal(c.status, 'ready', 'la vidéo existante est gardée');
  assert.equal(c.video.kernel, phase2);
  assert.equal(kaggle.pushes.length, pushes, 'rien n’est relancé');

  // Échec persistant : on conclut après 30 min (pas de résultat : échec normal, sans relance d'une phase 2).
  const ctx2 = setup();
  const q = await toPhase2(ctx2);
  ctx2.kaggle.readJson = async () => { throw new Error('ListKernelSessionOutput 500'); };
  await finishRun(ctx2, q.phase2, FINAL(), 'COMPLETE', 3600);
  ctx2.clock.advance(29 * 60);
  await ctx2.engine.tick();
  assert.equal((await jobRec(ctx2.engine, q.clip.id)).status, 'running');
  ctx2.clock.advance(61);
  await ctx2.engine.tick();
  assert.equal((await ctx2.engine.get(q.clip.id)).status, 'error');
});

function machineOfQueue(st, target) {
  return st.queue.find((x) => x.target === target).machine;
}

test('result.json pas encore listé à la fin de la session : relu, puis clip prêt', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const { clip, phase2 } = await toPhase2(ctx);
  await finishRun(ctx, phase2, undefined, 'COMPLETE', 3600);
  assert.equal((await jobRec(engine, clip.id)).status, 'running');
  kaggle.results[`${phase2}/1`] = FINAL();
  clock.advance(60);
  await engine.tick();
  assert.equal((await engine.get(clip.id)).status, 'ready');
});

test('ClipError après des plans sauvegardés (done non vide, partial: false) : suite automatique, puis « Réessayer » reprend aussi', async () => {
  // clip.py note la sorte d'échec dans clip/etat.json (clip_error « fallback » ou « final ») ; une suite (params.resume)
  // refait les plans ratés avec d'autres graines, ou remonte prudemment le clip. Jamais un nouveau départ complet.
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const { clip, phase2 } = await toPhase2(ctx);
  const seed = lastJob(kaggle).seed;
  const p2Deadline = lastJob(kaggle).deadline_s;
  const p2Job = (await engine.get(clip.id)).jobId;
  await finishRun(ctx, phase2, { ok: false, partial: false, type: 'clip', error: 'ClipError: trop de plans ratés (8 sur 31)', done: [0, 1, 2], todo: [3, 4], outputs: {} });
  let c = await engine.get(clip.id);
  assert.equal(c.status, 'pending', 'suite automatique : rien à faire pour elle');
  assert.equal(c.autoRetries, 1);
  assert.deepEqual(c.resume, { kernel: phase2, version: 1, phase: 2, mounted: true, jobId: p2Job });
  const r1 = kaggle.pushes.at(-1);
  assert.equal(r1.slug, `${clip.kernel}-r1`);
  let p = jobOf(r1);
  assert.deepEqual({ kernel: p.resume.kernel, version: p.resume.version }, { kernel: phase2, version: 1 });
  assert.equal(p.phase, 2);
  assert.equal(p.seed, seed, 'graines gardées : clip.py avance celles des plans ratés (essais gardés dans etat.json)');
  assert.ok(r1.kernelSources.includes(phase2), 'sortie COMPLETE montée');
  // Sortie sans result.clip_error : la suite refait les 2 plans à faire ET les 8 plans en repli (adopt_previous de
  // clip.py), majorant ; pas seulement les 2 de todo.
  let work = clipWorkSeconds(await engine.estimates(), 180, 2 + 8);
  assert.equal(p.deadline_s, Math.min(p2Deadline, clipDeadline(work)));
  let job = await jobRec(engine, clip.id);
  assert.equal(job.guard, false, 'suite automatique : 1,25 × son travail, sans la réserve');
  assert.equal(job.needS, work);
  // La suite échoue encore (contrôles finaux, tous les plans faits) : plus de tentative automatique, la reprise
  // reste promise ; « Réessayer » lance une suite depuis cette dernière session, avec le garde-fou complet.
  await finishRun(ctx, r1.slug, { ok: false, partial: false, type: 'clip', error: 'ClipError: contrôles finaux : coupe absente', done: [0, 1, 2, 3, 4], todo: [], outputs: {} });
  c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /déjà fait sera gardé/);
  assert.equal(c.resume.kernel, r1.slug);
  assert.equal(kaggle.pushes.length, 3);
  await engine.retry(clip.id);
  await engine.tick();
  const r2 = kaggle.pushes.at(-1);
  assert.equal(r2.slug, `${clip.kernel}-r2`);
  p = jobOf(r2);
  assert.deepEqual({ kernel: p.resume.kernel, version: p.resume.version }, { kernel: r1.slug, version: 1 });
  assert.equal(p.seed, seed);
  work = clipWorkSeconds(await engine.estimates(), 180, 0); // montage prudent seulement
  assert.equal(p.deadline_s, Math.min(jobOf(r1).deadline_s, clipDeadline(work)));
  job = await jobRec(engine, clip.id);
  assert.equal(job.guard, true);
  assert.equal(job.needS, work);
  assert.equal((await engine.get(clip.id)).suites, 2);

  // Format à venir : result.clip_error {kind} reconnu aussi.
  const other = setup();
  const o = await toPhase2(other);
  await finishRun(other, o.phase2, { ok: false, partial: false, clip_error: { kind: 'final' }, error: 'RuntimeError: x', done: [0], todo: [], outputs: {} });
  assert.equal(other.kaggle.pushes.at(-1).slug, `${o.clip.kernel}-r1`);
  // ClipError sans plan sauvegardé : rien à reprendre, pas de nouvelle tentative automatique (erreur de contenu).
  const none = setup();
  const n = await toPhase2(none);
  await finishRun(none, n.phase2, { ok: false, partial: false, error: 'ClipError: trop de plans ratés (31 sur 31)', done: [], todo: [0, 1], outputs: {} });
  const cn = await none.engine.get(n.clip.id);
  assert.equal(cn.status, 'error');
  assert.equal(cn.resume, null);
  assert.equal(none.kaggle.pushes.length, 2);
  // Erreur de code après des plans sauvegardés (pas une ClipError) : « Réessayer » reprendra, mais pas d'essai seul.
  const code = setup();
  const k = await toPhase2(code);
  await finishRun(code, k.phase2, { ok: false, partial: false, error: 'ValueError: x', done: [0, 1], todo: [2], outputs: {} });
  assert.equal((await code.engine.get(k.clip.id)).status, 'error');
  assert.equal(code.kaggle.pushes.length, 2);
});

test('suite après « trop de plans ratés » : dimensionnée sur les plans qu’elle refera, jamais plafonnée par une suite plus courte', async () => {
  // Fin d'animation, 3 min : 25 plans faits, 5 repris d'un voisin et 2 ratés (7 en repli sur 32). Sans clip_error, clip.py
  // ne mettait dans todo que les 2 ratés, alors que la suite refait les 7 (reprises annulées) : échéance trop courte.
  const cases = [
    // [résultat, plans que la suite doit pouvoir animer]
    [{ error: 'ClipError: trop de plans ratés (7 sur 32)', done: 25, todo: [30, 31] }, 2 + 7],
    [{ error: 'ClipError: trop de plans ratés (7 sur 32)', done: 25, todo: [], meta: { shots_fallback: 7 } }, 7],
    [{ error: 'ClipError: trop de plans ratés (7 sur 32)', done: 25, todo: [26, 27, 28, 29, 30, 31], meta: { shots_fallback: 6 } }, 6 + 7],
    // clip.py écrit clip_error et met lui-même les plans en repli dans todo : rien à ajouter.
    [{ error: 'ClipError: trop de plans ratés (7 sur 32)', clip_error: { kind: 'fallback' }, done: 25, todo: [3, 9, 14, 20, 22, 30, 31], meta: { shots_fallback: 7 } }, 7],
    // Contrôles finaux : seul le montage est refait.
    [{ error: 'ClipError: contrôles finaux : coupe absente', done: 32, todo: [], meta: { shots_fallback: 3 } }, 0],
  ];
  for (const [res, shots] of cases) {
    const ctx = setup();
    const { clip, phase2 } = await toPhase2(ctx);
    const p2Deadline = lastJob(ctx.kaggle).deadline_s;
    const done = Array.from({ length: res.done }, (_, i) => i);
    await finishRun(ctx, phase2, { ok: false, partial: false, type: 'clip', outputs: {}, ...res, done }, 'COMPLETE', 6 * 3600);
    assert.equal(ctx.kaggle.pushes.at(-1).slug, `${clip.kernel}-r1`, res.error);
    const work = clipWorkSeconds(await ctx.engine.estimates(), 180, shots);
    const job = await jobRec(ctx.engine, clip.id);
    assert.equal(job.needS, work, JSON.stringify(res));
    assert.equal(lastJob(ctx.kaggle).deadline_s, Math.min(p2Deadline, clipDeadline(work)), JSON.stringify(res));
  }
  // Chaîne : une suite courte (2 plans), puis « trop de plans ratés » avec 9 plans à refaire : la suite suivante a
  // l'échéance de ses 9 plans, pas celle, plus courte, de la suite qu'elle reprend.
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const { clip, phase2 } = await toPhase2(ctx);
  const p2Deadline = lastJob(kaggle).deadline_s;
  await finishRun(ctx, phase2, { ok: false, partial: true, done: Array.from({ length: 30 }, (_, i) => i), todo: [30, 31] }, 'COMPLETE', 6 * 3600);
  const r1 = kaggle.pushes.at(-1);
  assert.equal(r1.slug, `${clip.kernel}-r1`);
  const est = await engine.estimates();
  assert.equal(jobOf(r1).deadline_s, clipDeadline(clipWorkSeconds(est, 180, 2)));
  ctx.clock.advance(60);
  await engine.tick();
  await finishRun(ctx, r1.slug, {
    ok: false, partial: false, type: 'clip', outputs: {}, error: 'ClipError: trop de plans ratés (7 sur 32)', clip_error: { kind: 'fallback' },
    done: Array.from({ length: 30 }, (_, i) => i), todo: [3, 9, 14, 20, 22, 25, 28, 30, 31],
  }, 'COMPLETE', 3000);
  const r2 = kaggle.pushes.at(-1);
  assert.equal(r2.slug, `${clip.kernel}-r2`);
  const work = clipWorkSeconds(est, 180, 9);
  assert.equal((await jobRec(engine, clip.id)).needS, work);
  assert.equal(jobOf(r2).deadline_s, Math.min(p2Deadline, clipDeadline(work)));
  assert.ok(jobOf(r2).deadline_s > jobOf(r1).deadline_s, 'plus longue que la suite reprise');
  assert.ok(jobOf(r2).deadline_s <= p2Deadline, 'jamais plus qu’une phase 2 complète');
});

test('phase 2 d’une chanson très courte : échéance avec un plancher réaliste', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const imp = await engine.importSong({ id: 'imp0000030', fileName: 'court.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 30 });
  const clip = await engine.createClip(imp.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, PHASE1(), 'COMPLETE', 2100);
  const est = await engine.estimates();
  const p = lastJob(kaggle);
  assert.equal(p.phase, 2);
  // Jamais moins que le travail réel de la phase 2 : redémarrage, tous les plans au rythme M3, montage.
  const floor = clipWorkSeconds(est, 30, Math.ceil((0.78 * 30) / 4.5));
  assert.equal(floor, 1500 + 6 * 425 + 95);
  assert.equal(clipPhase2Seconds(est, 30), floor);
  assert.equal(p.deadline_s, clipDeadline(floor));
  assert.ok(p.deadline_s > 3750);
  // L'estimation affichée couvre les deux phases (avant : 3 400 s annoncées pour 30 s, la phase 2 en prévoyait plus),
  // aussi pour les imports longs (jusqu'à 8 min) : le plafond de 7 h + post × minutes ne s'applique pas à leur somme.
  for (const e of [DEFAULT_ESTIMATES, est, { ...DEFAULT_ESTIMATES, 'clip:par_plan': SHOT_RATE_DEFAULTS.experts }, { ...DEFAULT_ESTIMATES, 'clip:phase1': 3600 }]) {
    for (const D of [30, 60, 75, 180, 240, 270, 285, 300, 360, 420, 480]) {
      // Seule limite : l'échéance interne de 8 h 40 (phase 1 apprise très longue).
      const sum = Math.min(clipPhase1Seconds(e, D) + clipPhase2Seconds(e, D), MAX_DEADLINE_S - DEADLINE_MARGIN_S);
      assert.ok(clipSeconds(e, D) >= sum - 1, `${D} s : ${clipSeconds(e, D)} < ${sum}`);
      assert.ok(clipSeconds(e, D) <= MAX_DEADLINE_S - DEADLINE_MARGIN_S);
    }
  }
  assert.equal(clipPhase2Seconds(DEFAULT_ESTIMATES, 180), clipWorkSeconds(DEFAULT_ESTIMATES, 180, 32));
});

test('langue d’un import : transmise seulement si elle l’a choisie avec ses propres paroles', async () => {
  const { engine } = setup({ CLIPS_READY: '0' });
  const langOf = async (songId) => (await engine.store.get(`j:${(await engine.createClip(songId, {})).jobId}`)).params.language;
  // Import d'avant cette version : language 'fr' mis en dur, sans languageChosen. Paroles ajoutées ensuite.
  await engine.store.put('c:old0000009', {
    id: 'old0000009', kind: 'song', source: 'import', createdAt: 1, updatedAt: 1, title: 'Shir', lyrics: '', lyricsSource: null,
    request: { description: '', style: '', voice: '', duration: 'standard', language: 'fr', mix: '', phrases: [] },
    caption: '', translation: '', lyricsOptions: [], lyricsTiming: null, status: 'ready', jobId: null, kernel: null, qa: null, error: null, clips: [],
    audio: { store: 'files', file: 'shir.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 120 },
  });
  assert.equal(await langOf('old0000009'), null);
  await engine.saveLyrics('old0000009', { lyrics: 'שיר לאמא\nאני אוהב אותך' });
  assert.equal((await engine.get('old0000009')).lyricsSource, 'perso');
  assert.equal(await langOf('old0000009'), null, 'jamais le « fr » mis en dur : Whisper vote');
  // Choisie avec des paroles : transmise.
  const he = await engine.importSong({ id: 'imp0000040', fileName: 'a.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 120, lyrics: 'שיר', language: 'he' });
  assert.equal(he.request.languageChosen, true);
  assert.equal(await langOf(he.id), 'he');
  // Choisie sans paroles (paroles longues envoyées juste après par PUT) : transmise une fois les paroles là.
  const later = await engine.importSong({ id: 'imp0000041', fileName: 'b.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 120, language: 'en' });
  assert.equal(await langOf(later.id), null);
  await engine.saveLyrics(later.id, { lyrics: 'Hello my love' });
  assert.equal(await langOf(later.id), 'en');
  // Paroles reconnues par Whisper (pas les siennes) : jamais transmise.
  await engine.store.put('c:imp0000041', { ...(await engine.get(later.id)), lyricsSource: 'reconnues' });
  assert.equal(await langOf(later.id), null);
});

test('plafond de suites atteint : pas de promesse « ce qui est déjà fait sera gardé », « Réessayer » repart de la phase 2', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const { clip, phase2 } = await toPhase2(ctx);
  await engine.store.put(`c:${clip.id}`, { ...(await engine.get(clip.id)), suites: 5 });
  await finishRun(ctx, phase2, { ok: false, partial: true, done: [0, 1], todo: [2, 3] });
  const r6 = kaggle.pushes.at(-1).slug;
  assert.equal(r6, `${clip.kernel}-r6`);
  await finishRun(ctx, r6, { ok: false, partial: true, done: [0, 1, 2], todo: [3] });
  let c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.equal(c.suites, 6);
  assert.doesNotMatch(c.error, /gardé/);
  assert.match(c.error, /n'a pas pu être créé/);
  await engine.retry(clip.id);
  await engine.tick();
  assert.equal(kaggle.pushes.at(-1).slug, phase2, 'phase 2 neuve (images gardées), pas une 7e suite');
  c = await engine.get(clip.id);
  assert.equal(c.resume, null);
});

test('CLIP_SCHEDULE : ordonnancement transmis au notebook (valeur reconnue seulement)', async () => {
  for (const [env, want] of [[{}, undefined], [{ CLIP_SCHEDULE: 'experts' }, 'experts'], [{ CLIP_SCHEDULE: ' independent ' }, 'independent'], [{ CLIP_SCHEDULE: 'turbo' }, undefined]]) {
    const ctx = setup(env);
    const { engine, kaggle } = ctx;
    const song = await readySong(engine);
    const clip = await engine.createClip(song.id, {});
    await engine.tick();
    assert.equal(lastJob(kaggle).schedule, want, JSON.stringify(env));
    await finishRun(ctx, clip.kernel, PHASE1());
    assert.equal(lastJob(kaggle).schedule, want, `phase 2 ${JSON.stringify(env)}`);
  }
  // Réglé entre la phase 1 et la phase 2 : la phase 2 prend la nouvelle valeur.
  const ctx = setup();
  const song = await readySong(ctx.engine);
  const clip = await ctx.engine.createClip(song.id, {});
  await ctx.engine.tick();
  ctx.engine.env.CLIP_SCHEDULE = 'experts';
  await finishRun(ctx, clip.kernel, PHASE1());
  assert.equal(lastJob(ctx.kaggle).schedule, 'experts');
});

test('suite automatique : échéance sur le travail restant, quota 1,25 × ce travail sans la réserve', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const { clip, phase2 } = await toPhase2(ctx);
  const prevDeadline = lastJob(kaggle).deadline_s;
  const work = clipWorkSeconds(await engine.estimates(), 180, 2);
  kaggle.quotaValue = leftHours(1.25 * work - 600);
  await finishRun(ctx, phase2, { ok: false, partial: true, done: [0, 1, 2], todo: [3, 4] }, 'COMPLETE', 6 * 3600);
  let job = await jobRec(engine, clip.id);
  assert.equal(job.slug, `${clip.kernel}-r1`);
  assert.equal(job.status, 'pending');
  assert.equal(job.guard, false);
  assert.equal(job.needS, work);
  assert.equal(job.quotaWait.needS, Math.round(1.25 * work), 'sans la réserve de 2 h');
  assert.equal(job.params.deadline_s, Math.min(prevDeadline, clipDeadline(work)));
  assert.ok(job.params.deadline_s < prevDeadline, 'bien plus court que la session reprise');
  // File : le reste affiché est celui de la suite.
  const q = (await engine.state()).queue.find((x) => x.target === clip.id);
  assert.equal(q.quotaWait, true);
  kaggle.quotaValue = leftHours(1.25 * work + 10);
  clock.advance(31 * 60);
  await engine.tick();
  job = await jobRec(engine, clip.id);
  assert.equal(job.status, 'running');
  assert.equal(kaggle.pushes.at(-1).timeoutSeconds, job.params.deadline_s + 900);
});

test('avancement périmé : heure de fin dépassée ou silence, le clip passe « en retard » ; montage compté', async () => {
  const ctx = setup();
  const { engine, clock } = ctx;
  const { clip } = await toPhase2(ctx, { p1S: 1800 });
  clock.advance(120);
  await engine.tick(); // RUNNING : runningAt
  const jobId = (await engine.get(clip.id)).jobId;
  const entry = async () => (await engine.state()).queue.find((x) => x.target === clip.id);
  await engine.progress(jobId, { phase: 2, step: 'animation', done: 30, total: 31, rate_s: 290, eta_s: 900 });
  let q = await entry();
  assert.equal(q.remainingSeconds, 900);
  assert.equal(q.late, false);
  clock.advance(15 * 60); // heure de fin passée de 5 min : « presque prêt »
  q = await entry();
  assert.equal(q.remainingSeconds, 60);
  assert.equal(q.late, false);
  clock.advance(3600); // cas de la revue : plus rien depuis une heure
  q = await entry();
  assert.equal(q.late, true, 'plus « presque prêt » pendant des heures');
  assert.ok(q.remainingSeconds >= 300);
  // Montage (aucune heure envoyée) : au moins sa durée prévue (190 s × 3 min) depuis le début de l'étape.
  await engine.progress(jobId, { phase: 2, step: 'montage' });
  q = await entry();
  assert.equal(q.late, false);
  assert.equal(q.remainingSeconds, 570);
  clock.advance(300);
  q = await entry();
  assert.equal(q.remainingSeconds, 270);
  clock.advance(10 * 60); // montage plus long que prévu, sans nouvelle : jamais moins d'une minute
  q = await entry();
  assert.equal(q.remainingSeconds, 60);
});

test('index des jobs actifs : ni le passage de l’alarme ni l’état ne relisent tous les jobs ; purge après 30 jours', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  let scans = 0;
  const list = engine.store.list.bind(engine.store);
  engine.store.list = (prefix) => {
    if (prefix === 'j:') scans += 1;
    return list(prefix);
  };
  const s = await engine.createSong({ description: 'une chanson' });
  await engine.tick();
  assert.equal(scans, 2, 'index construit une fois (aucun index) + purge quotidienne');
  await finishRun(ctx, s.kernel, { ok: true, meta: { lyrics: '[Couplet]\nLa la', title: 'A' }, timings: {} });
  const first = (await engine.get(s.id)).jobId;
  const done = await engine.store.get(`j:${first}`);
  assert.equal(done.status, 'done');
  assert.deepEqual(Object.keys(done.params).sort(), ['contract', 'deadline_s', 'phase', 'type'], 'paramètres complets retirés');
  await engine.newLyrics(s.id);
  await engine.tick();
  await engine.state();
  await finishRun(ctx, s.kernel, { ok: true, meta: { lyrics: '[Couplet]\nLo lo', title: 'B' }, timings: {} });
  for (let i = 0; i < 5; i++) {
    clock.advance(60);
    await engine.tick();
    await engine.state();
  }
  assert.equal(scans, 2, 'aucune relecture complète des jobs');
  assert.deepEqual(await engine.store.get('meta:active'), []);
  // 31 jours plus tard : le premier job (plus désigné par la chanson) est supprimé, le dernier gardé.
  const second = (await engine.get(s.id)).jobId;
  clock.advance(31 * 86400);
  await engine.tick();
  assert.equal(scans, 3);
  assert.equal(await engine.store.get(`j:${first}`), undefined);
  assert.ok(await engine.store.get(`j:${second}`));
  await engine.tick();
  assert.equal(scans, 3, 'une purge par jour au plus');
  // Un job ajouté pendant que l'index existe est vu au passage suivant.
  await engine.createSong({ description: 'une autre' });
  await engine.tick();
  assert.equal(kaggle.pushes.length, 3);
});

test('clip supprimé qui finit de s’arrêter : 15 min au plus devant le clip suivant, marqué stopping', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, clock } = ctx;
  const song = await readySong(engine);
  const a = await engine.createClip(song.id, {});
  await engine.tick();
  clock.advance(120);
  await engine.tick();
  const b = await engine.createClip(song.id, {});
  await engine.remove(a.id);
  const st = await engine.state();
  const qa = st.queue.find((x) => x.target === a.id);
  const qb = st.queue.find((x) => x.target === b.id);
  assert.equal(qa.stopping, true);
  assert.ok(qa.remainingSeconds <= 900);
  assert.equal(qa.progress, null);
  assert.equal(qb.stopping, false);
  assert.equal(qb.remainingSeconds, qa.remainingSeconds + clipSeconds(DEFAULT_ESTIMATES, 180) + 60);
});

test('suite de la phase 1 : toutes les images clés viennent de la sortie de la suite', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await finishRun(ctx, clip.kernel, { ...PHASE1(['clip/cles/cle_000.png']), ok: false, partial: true });
  const r1 = `${clip.kernel}-r1`;
  assert.equal(kaggle.pushes.at(-1).slug, r1);
  // La suite republie les images de la session reprise et liste toutes les images dans outputs.keys.
  const all = ['clip/cles/cle_000.png', 'clip/cles/cle_001.png', 'clip/cles/cle_002.png', 'clip/cles/cle_003.png'];
  await finishRun(ctx, r1, PHASE1(all));
  const c = await engine.get(clip.id);
  assert.deepEqual(c.images, { kernel: r1, version: 1, files: all, count: 4 });
  const push = kaggle.pushes.at(-1);
  assert.equal(push.slug, `${clip.kernel}-a`);
  assert.ok(push.kernelSources.includes(r1));
  assert.ok(!push.kernelSources.includes(clip.kernel), 'seule la sortie complète est montée');
  assert.equal(jobOf(push).images.kernel, r1);
});

test('relais : une seule liste des sorties Kaggle par version pour toutes les images clés', async () => {
  const ctx = setup();
  const { engine } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  const keys = ['clip/cles/cle_000.png', 'clip/cles/cle_001.png', 'clip/cles/cle_002.png'];
  await finishRun(ctx, clip.kernel, PHASE1(keys));
  const env = workerEnv(engine);
  const real = globalThis.fetch;
  let lists = 0;
  globalThis.fetch = async (url, init) => {
    if (String(url).includes('ListKernelSessionOutput')) {
      lists += 1;
      const body = JSON.parse(init.body);
      return new Response(JSON.stringify({ files: keys.map((f) => ({ fileName: f, url: `https://stockage.exemple/${body.kernelSlug}/${f}` })) }));
    }
    return new Response(`contenu de ${url}`);
  };
  try {
    const signed = `https://api.exemple${await signMedia(env, `/api/media/${clip.id}/key`)}`;
    for (const i of [0, 1, 2, 1, 0]) assert.equal((await worker.fetch(new Request(`${signed}&i=${i}`), env)).status, 200);
    assert.equal(lists, 1);
  } finally {
    globalThis.fetch = real;
  }
});

test('route progress_url : corps limité à 4 096 octets (Content-Length, puis octets réels)', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  await engine.createClip(song.id, {});
  await engine.tick();
  const url = lastJob(kaggle).progress_url;
  const env = workerEnv(engine);
  const post = (body, headers = {}) => worker.fetch(new Request(url, { method: 'POST', body, headers }), env);
  assert.equal((await post('{}', { 'content-length': '5000' })).status, 413, 'refus avant toute lecture');
  // 2 100 caractères accentués : moins de 4 096 caractères, mais plus de 4 096 octets.
  const accents = JSON.stringify({ phase: 1, step: 'images', pad: 'é'.repeat(2100) });
  assert.ok(accents.length < 4096);
  assert.equal((await post(accents)).status, 413);
  assert.equal((await post(JSON.stringify({ phase: 1, step: 'images', pad: 'é'.repeat(2000) }))).status, 200);
  assert.equal((await post(new Uint8Array(10_000).fill(32))).status, 413, 'flux sans Content-Length');
});

test('import : nom de fichier énorme coupé avant le nettoyage du titre ; en-têtes trop longs refusés', async () => {
  const { engine } = setup();
  // Sans la coupe : 237 ms et 50 ms mesurés sous Node (coût quadratique de la mention « (Official… »).
  for (const name of ['(official'.repeat(6000), '[hd '.repeat(4000)]) {
    const t0 = performance.now();
    const song = await engine.importSong({ id: `imp${Math.random().toString(36).slice(2, 9)}`, fileName: name, mime: 'audio/mpeg', sizeBytes: 1000, durationS: 60 });
    assert.ok(performance.now() - t0 < 30, 'pas de coût quadratique');
    assert.ok(song.title.length <= 80);
  }
  const { issueToken } = await import('../src/auth.js');
  const env = { SESSION_SECRET: SECRET, HUB: { idFromName: () => 'vocalia', get: () => ({}) } };
  const token = (await issueToken(env)).token;
  const send = (headers) => worker.fetch(new Request('https://api.exemple/api/imports', { method: 'POST', body: 'abc', headers: { authorization: `Bearer ${token}`, 'content-type': 'audio/mpeg', ...headers } }), env);
  const res = await send({ 'x-file-name': encodeURIComponent('(official'.repeat(400)) });
  assert.equal(res.status, 400);
  assert.match((await res.json()).error, /trop long/);
  assert.equal((await send({ 'x-title': 'a'.repeat(3000) })).status, 400);
});

test('signatures : une seule importation de la clé HMAC par secret', async () => {
  const { hmac } = await import('../src/util.js');
  const subtle = globalThis.crypto.subtle;
  const real = subtle.importKey;
  let imports = 0;
  subtle.importKey = function (...args) {
    imports += 1;
    return real.apply(this, args);
  };
  try {
    const a = await hmac('secret-unique-1', 'x');
    for (let i = 0; i < 20; i++) assert.equal(await hmac('secret-unique-1', 'x'), a);
    assert.equal(imports, 1);
    assert.notEqual(await hmac('secret-unique-2', 'x'), a);
    assert.equal(imports, 2);
  } finally {
    subtle.importKey = real;
  }
});

// ---------- suites du chantier du notebook (2026-12-06) ----------

// Constantes de clip.py relues dans le code (il fait foi) : le Worker doit rester d'accord avec elles.
const CLIP_PY = readFileSync(new URL('../../kaggle/pipeline/clip.py', import.meta.url), 'utf8');
const pyNum = (name) => {
  const m = CLIP_PY.match(new RegExp(`^${name}\\s*=\\s*([0-9]+(?:\\.[0-9]+)?)\\s*(?:#|$)`, 'm'));
  assert.ok(m, `${name} introuvable dans clip.py`);
  return Number(m[1]);
};
const pyRate = (sched) => {
  const m = CLIP_PY.match(new RegExp(`"${sched}":\\s*([0-9]+(?:\\.[0-9]+)?)`));
  assert.ok(m, `SHOT_RATE_S["${sched}"] introuvable`);
  return Number(m[1]);
};

test('rythme par plan : défaut aligné sur clip.py et la mesure M3, selon l’ordonnancement (R5, R29)', async () => {
  // clip.py : 410 s en « independent » (823 s pour deux plans en parallèle), 290 s en « experts » (estimé).
  assert.equal(pyRate('experts'), SHOT_RATE_DEFAULTS.experts);
  const nb = pyRate('independent');
  assert.ok(SHOT_RATE_DEFAULTS.independent >= nb && SHOT_RATE_DEFAULTS.independent <= nb * 1.05, 'au plus 5 % plus prudent que clip.py');
  assert.equal(SHOT_RATE_DEFAULTS.independent, Math.round(850 / 2), 'M3 : ~850 s par plan et par T4, deux T4 en parallèle');
  assert.equal(DEFAULT_ESTIMATES['clip:par_plan'], SHOT_RATE_DEFAULTS.independent);
  assert.equal((await setup().engine.estimates())['clip:par_plan'], 425);
  assert.equal((await setup({ CLIP_SCHEDULE: 'experts' }).engine.estimates())['clip:par_plan'], 290);
  assert.equal((await setup({ CLIP_SCHEDULE: 'turbo' }).engine.estimates())['clip:par_plan'], 425);
  const learned = setup({ CLIP_SCHEDULE: 'experts' });
  await learned.engine.store.put('meta:estimates', { 'clip:mesures': 1, 'clip:par_plan:experts': 333, 'clip:mesures:experts': 1 });
  assert.equal((await learned.engine.estimates())['clip:par_plan'], 333, 'le rythme appris l’emporte');
  // Phase 2 et suites suivent ce rythme : 3 min, 32 plans.
  assert.equal(clipWorkSeconds(DEFAULT_ESTIMATES, 180, 32), 1500 + 32 * 425 + 570);
});

test('params.shot_rate_s : absent avant toute mesure, puis rythme appris envoyé à chaque session (borné 10 à 3 600 s)', async () => {
  // Bornes de normalize_params (clip.py) : un rythme hors bornes y serait ignoré.
  assert.match(CLIP_PY, /10 <= r <= 3600/);
  assert.equal(learnedShotRate({}), null);
  assert.equal(learnedShotRate(DEFAULT_ESTIMATES), null, 'défaut : le notebook garde le rythme de son ordonnancement');
  assert.equal(learnedShotRate({ 'clip:mesures_plan': 1, 'clip:par_plan': 300.4 }), 300);
  assert.equal(learnedShotRate({ 'clip:mesures_plan': 1, 'clip:par_plan': 4 }), 10);
  assert.equal(learnedShotRate({ 'clip:mesures_plan': 2, 'clip:par_plan': 9000 }), 3600);
  assert.equal(learnedShotRate({ 'clip:mesures_plan': 1, 'clip:par_plan': 'x' }), null);
  assert.equal(learnedShotRate({ 'clip:mesures_plan': 1, 'clip:par_plan': NaN }), null);
  assert.equal(learnedShotRate({ 'clip:mesures': 3, 'clip:par_plan': 300 }), null, 'clips mesurés avec un autre ordonnancement');

  const ctx = setup();
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const first = await engine.createClip(song.id, {});
  await engine.tick();
  assert.equal(lastJob(kaggle).shot_rate_s, undefined);
  assert.ok(!('shot_rate_s' in lastJob(kaggle)));
  await finishRun(ctx, first.kernel, PHASE1(), 'COMPLETE', 1800);
  assert.equal(lastJob(kaggle).shot_rate_s, undefined, 'phase 2 : toujours rien d’appris');
  await finishRun(ctx, `${first.kernel}-a`, FINAL({ meta: { duration_s: 180, timings_model: { fixe_s: 1500, par_plan_s: 380.4, plans_uniques: 30, post_s: 600 } } }), 'COMPLETE', 4 * 3600);
  assert.equal((await engine.get(first.id)).status, 'ready');
  assert.equal((await engine.estimates())['clip:par_plan'], 380);
  // Clip suivant : phase 1, phase 2 et suite reçoivent le rythme appris.
  const second = await engine.createClip(song.id, {});
  await engine.tick();
  assert.equal(lastJob(kaggle).shot_rate_s, 380);
  await finishRun(ctx, second.kernel, PHASE1(), 'COMPLETE', 1800);
  assert.equal(kaggle.pushes.at(-1).slug, `${second.kernel}-a`);
  assert.equal(lastJob(kaggle).shot_rate_s, 380);
  await finishRun(ctx, `${second.kernel}-a`, { ok: false, partial: true, done: [0], todo: [1, 2] });
  assert.equal(kaggle.pushes.at(-1).slug, `${second.kernel}-r1`);
  assert.equal(lastJob(kaggle).shot_rate_s, 380);
});

test('rythme appris par ordonnancement : un changement de CLIP_SCHEDULE ne reprend jamais le rythme de l’autre', async () => {
  const ctx = setup({ CLIP_SCHEDULE: 'experts' });
  const { engine, kaggle } = ctx;
  const song = await readySong(engine);
  const tm = (rate) => ({ fixe_s: 3500, par_plan_s: rate, plans_uniques: 32, post_s: 570 });
  const measure = async (meta) => {
    const clip = await engine.createClip(song.id, {});
    await engine.tick();
    await finishRun(ctx, clip.kernel, PHASE1(), 'COMPLETE', 1800);
    await finishRun(ctx, `${clip.kernel}-a`, FINAL({ meta: { duration_s: 180, ...meta } }), 'COMPLETE', 3 * 3600);
    assert.equal((await engine.get(clip.id)).status, 'ready');
  };
  const sent = async () => { // params.shot_rate_s d'un nouveau clip (demande en attente, puis supprimée)
    const clip = await engine.createClip(song.id, {});
    const p = (await jobRec(engine, clip.id)).params;
    await engine.remove(clip.id);
    return p.shot_rate_s;
  };
  // Deux clips mesurés en « experts » (meta.schedule de clip.py).
  await measure({ schedule: 'experts', timings_model: tm(290) });
  await measure({ schedule: 'experts', timings_model: tm(290) });
  let est = await engine.estimates();
  assert.equal(est['clip:mesures'], 2);
  assert.equal(est['clip:par_plan'], 290);
  assert.equal(await sent(), 290);
  // Retour à « independent » : son défaut (mesure M3), rien envoyé ; le modèle mesuré garde base et montage appris.
  delete engine.env.CLIP_SCHEDULE;
  est = await engine.estimates();
  assert.equal(est['clip:par_plan'], SHOT_RATE_DEFAULTS.independent);
  assert.equal(learnedShotRate(est), null);
  assert.equal(await sent(), undefined);
  assert.equal(clipSeconds(est, 180), clipSeconds({ ...est, 'clip:par_plan': 425 }, 180));
  // Mesuré en « independent » : appris pour lui seul ; « experts » garde le sien.
  await measure({ schedule: 'independent', timings_model: tm(430) });
  assert.equal((await engine.estimates())['clip:par_plan'], 430);
  assert.equal(await sent(), 430);
  engine.env.CLIP_SCHEDULE = 'experts';
  assert.equal((await engine.estimates())['clip:par_plan'], 290);
  // Bascule d'« experts » à « independent » pendant le clip : mesure mêlée, aucun rythme appris.
  await measure({ schedule: 'experts->independent', timings_model: tm(360) });
  est = await engine.estimates();
  assert.equal(est['clip:par_plan'], 290);
  assert.equal(est['clip:mesures'], 4);
  delete engine.env.CLIP_SCHEDULE;
  assert.equal((await engine.estimates())['clip:par_plan'], 430);
  // Sans meta.schedule (sortie plus ancienne) : l'ordonnancement envoyé, sinon « independent ».
  await measure({ timings_model: tm(440) });
  assert.equal((await engine.estimates())['clip:par_plan'], Math.round(430 * 0.6 + 440 * 0.4));
  // Ancien rythme rangé sans ordonnancement : ignoré.
  const old = setup({ CLIP_SCHEDULE: 'experts' });
  await old.engine.store.put('meta:estimates', { 'clip:mesures': 2, 'clip:par_plan': 500 });
  assert.equal((await old.engine.estimates())['clip:par_plan'], SHOT_RATE_DEFAULTS.experts);
});

test('échéance de la phase 1 selon la durée et le nombre de plans ; apprise ramenée à 3 min (R6, R28)', async () => {
  const e = DEFAULT_ESTIMATES;
  assert.equal(clipPhase1Seconds(e, 180), 2100, '3 min, 32 plans : la valeur de référence');
  let prev = 0;
  for (const D of [30, 60, 120, 180, 240, 300, 480]) {
    const p1 = clipPhase1Seconds(e, D);
    assert.ok(p1 > prev, `croît avec la durée (${D} s)`);
    prev = p1;
    // Le notebook ne dessine les images clés que si son échéance le permet (KEY_EST_S par image sur deux T4, après
    // PHASE1_FIXED_S de démarrage) : l'arrêt interne (deadline_s − MARGIN_S) leur laisse au moins ce temps.
    const stop = clipDeadline(Math.min(clipSeconds(e, D), p1)) - pyNum('MARGIN_S');
    const keys = pyNum('PHASE1_FIXED_S') + (pyNum('KEY_EST_S') * clipShots(e, D)) / 2;
    assert.ok(stop >= keys + 600, `${D} s : arrêt interne ${stop} s pour ${keys} s d’images clés`);
    assert.ok(p1 >= keys, `${D} s : la phase 1 prévue couvre ses images clés`);
  }
  assert.equal(clipShots(e, 480), 52, '8 min : plafond de plans');
  assert.equal(clipPhase1Seconds(e, 480), Math.round(900 + 160 * 8 + 22.5 * 52));
  assert.equal(clipPhase1Seconds({ ...e, 'clip:phase1': 4200 }, 480), 2 * clipPhase1Seconds(e, 480));
  // Paramètres poussés : un import de 8 min a une échéance de phase 1 plus longue qu'une chanson de 3 min.
  const ctx = setup();
  const imp = await ctx.engine.importSong({ id: 'imp0000060', fileName: 'long.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 480 });
  const long = await ctx.engine.createClip(imp.id, {});
  await ctx.engine.tick();
  const p = lastJob(ctx.kaggle);
  assert.equal(p.phase, 1);
  assert.equal(p.deadline_s, clipDeadline(clipPhase1Seconds(e, 480)));
  assert.ok(p.deadline_s > 4950 + 1500);
  // Apprentissage : une phase 1 de 3 000 s pour 8 min vaut 1 881 s ramenée à 3 min (3 000 × 2 100 / 3 350).
  ctx.clock.advance(60);
  await ctx.engine.tick(); // RUNNING
  await finishRun(ctx, long.kernel, PHASE1(Array.from({ length: 52 }, (_, i) => `clip/cles/apercu_${String(i).padStart(3, '0')}.jpg`)), 'COMPLETE', 3000);
  assert.equal((await ctx.engine.estimates())['clip:phase1'], Math.round((3000 * 2100) / 3350));
});

test('phase 1 avec une partie des images clés : phase 2 lancée, seules les images faites exposées (R6, R10)', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  clock.advance(60);
  await engine.tick();
  const keys = ['clip/cles/apercu_000.jpg', 'clip/cles/apercu_003.jpg'];
  await finishRun(ctx, clip.kernel, { ...PHASE1(keys), meta: { phase: 1, shots_unique: 31, language: 'fr' } }, 'COMPLETE', 1800);
  const c = await engine.get(clip.id);
  assert.deepEqual(c.images, { kernel: clip.kernel, version: 1, files: keys, count: 2, shots: 31 });
  assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-a`, 'la phase 2 part de la plaque du lieu ou d’un plan voisin');
  // 29 images manquantes : le temps qu'elles auraient pris compte dans la durée apprise.
  assert.equal((await engine.estimates())['clip:phase1'], Math.round(1800 + 22.5 * 29));
  // Le site reçoit deux images, pas 31 ; l'image 2 est l'aperçu du plan 3, en JPEG.
  const env = workerEnv(engine);
  const real = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (String(url).includes('ListKernelSessionOutput')) {
      const body = JSON.parse(init.body);
      return new Response(JSON.stringify({ files: keys.map((f) => ({ fileName: f, url: `https://stockage.exemple/${body.kernelSlug}/${f}` })) }));
    }
    return new Response(`contenu de ${url}`);
  };
  try {
    const st = await worker.fetch(new Request('https://api.exemple/api/state', { headers: { authorization: `Bearer ${(await (await import('../src/auth.js')).issueToken(env)).token}` } }), { ...env, HUB: { idFromName: () => 'vocalia', get: () => ({ state: () => engine.state() }) } });
    const media = (await st.json()).creations.find((x) => x.id === clip.id).media;
    assert.equal(media.keys.length, 2);
    const res = await worker.fetch(new Request(media.keys[1]), env);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get('content-type'), 'image/jpeg');
    assert.equal(await res.text(), `contenu de https://stockage.exemple/${clip.kernel}/clip/cles/apercu_003.jpg`);
    assert.equal((await worker.fetch(new Request(media.keys[1].replace('&i=1', '&i=2')), env)).status, 404);
  } finally {
    globalThis.fetch = real;
  }
});

test('phase 2 en « trop de plans ratés » sans plan fait, images clés incomplètes : « Réessayer » repart de la phase 1', async () => {
  // Phase 1 arrêtée par son échéance après 24 images clés sur 32 ; les plans sans image ni plaque du lieu échouent dès
  // le début de la phase 2. Une autre phase 2 sur les mêmes images (une phase 2 ne dessine jamais d'image) échouerait
  // pareil, à chaque « Réessayer ».
  const keysOf = (n) => Array.from({ length: n }, (_, i) => `clip/cles/apercu_${String(i).padStart(3, '0')}.jpg`);
  const failP2 = (extra = {}) => ({
    ok: false, partial: false, type: 'clip', outputs: {}, error: 'ClipError: trop de plans ratés (7 sur 32)', clip_error: { kind: 'fallback' },
    done: [], todo: Array.from({ length: 32 }, (_, i) => i), ...extra,
  });
  const run = async (keys, result) => {
    const ctx = setup();
    const { engine, kaggle } = ctx;
    const song = await readySong(engine);
    const clip = await engine.createClip(song.id, {});
    await engine.tick();
    await finishRun(ctx, clip.kernel, { ...PHASE1(keys), meta: { phase: 1, shots_unique: 32 } }, 'COMPLETE', 1800);
    assert.equal(kaggle.pushes.at(-1).slug, `${clip.kernel}-a`, 'images partielles : phase 2 lancée');
    await finishRun(ctx, `${clip.kernel}-a`, result);
    const c = await engine.get(clip.id);
    assert.equal(c.status, 'error');
    assert.equal(c.resume, null);
    assert.equal(kaggle.pushes.length, 2, 'aucune tentative automatique : erreur de contenu sans plan fait');
    await engine.retry(clip.id);
    await engine.tick();
    assert.equal(kaggle.pushes.length, 3);
    return { ctx, clip, push: kaggle.pushes.at(-1), c: await engine.get(clip.id) };
  };
  let r = await run(keysOf(24), failP2());
  assert.equal(r.push.slug, r.clip.kernel, 'nouveau départ : images clés et fiches de lieu redessinées');
  assert.equal(jobOf(r.push).phase, 1);
  assert.equal(r.c.images, null);
  // Message d'avant cette version (sans clip_error) : même chose.
  r = await run(keysOf(24), failP2({ clip_error: undefined }));
  assert.equal(r.push.slug, r.clip.kernel);
  // Toutes les images clés : la phase 2 seule est relancée (nouvelle graine), les images sont gardées.
  r = await run(keysOf(32), failP2());
  assert.equal(r.push.slug, `${r.clip.kernel}-a`);
  assert.equal(jobOf(r.push).phase, 2);
  assert.equal(r.c.images.count, 32);
  // Images incomplètes mais un autre échec sans plan fait (erreur de code) : phase 2 seule, comme avant.
  r = await run(keysOf(24), failP2({ clip_error: undefined, error: 'ValueError: x' }));
  assert.equal(r.push.slug, `${r.clip.kernel}-a`);
});

test('phase 1 arrêtée par son échéance avant la première image clé : durée apprise, phase 1 relancée plus longue (R6)', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const song = await readySong(engine);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  clock.advance(60);
  await engine.tick(); // RUNNING
  const d1 = lastJob(kaggle).deadline_s;
  assert.equal(d1, 4950);
  const late = { ok: false, partial: false, type: 'clip', error: 'RuntimeError: échéance de la session atteinte avant la première image clé', outputs: {}, meta: {} };
  await finishRun(ctx, clip.kernel, late, 'COMPLETE', d1 - 1200);
  let c = await engine.get(clip.id);
  assert.equal(c.status, 'pending', 'une nouvelle phase 1, sans action de sa part');
  assert.equal(c.autoRetries, 1);
  assert.equal(kaggle.pushes.at(-1).slug, clip.kernel);
  assert.equal(kaggle.versions[clip.kernel], 2);
  const p = lastJob(kaggle);
  assert.equal(p.phase, 1);
  // Borne basse apprise : la session entière, plus les 32 images clés qu'elle n'a pas pu dessiner.
  assert.equal((await engine.estimates())['clip:phase1'], Math.round(d1 - 1200 + 22.5 * 32));
  assert.equal(p.deadline_s, clipDeadline(Math.round(d1 - 1200 + 22.5 * 32)));
  assert.ok(p.deadline_s - 1200 > d1, 'l’arrêt interne tombe après l’ancienne échéance');
  // Encore trop court : plus de tentative automatique, « Réessayer » relance la phase 1, plus longue encore.
  clock.advance(60);
  await engine.tick();
  await finishRun(ctx, clip.kernel, late, 'COMPLETE', p.deadline_s - 1200);
  c = await engine.get(clip.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /n'a pas pu être créé/);
  assert.equal(kaggle.pushes.length, 2);
  await engine.retry(clip.id);
  await engine.tick();
  assert.equal(kaggle.pushes.length, 3);
  assert.ok(lastJob(kaggle).deadline_s > p.deadline_s);
  // Le même message en phase 2 (notebook unique ou autre) n'est pas une échéance de la phase 1.
  const other = setup();
  const o = await toPhase2(other);
  await finishRun(other, o.phase2, { ...late, error: 'RuntimeError: échéance atteinte avant le premier plan' });
  assert.equal((await other.engine.get(o.clip.id)).status, 'error');
  assert.equal(other.kaggle.pushes.length, 2);
});

test('sessionTimeoutSeconds : la sortie propre de clip.py (MARGIN_S) a lieu avant la coupure de Kaggle (item 9)', async () => {
  const MARGIN = pyNum('MARGIN_S');
  assert.equal(DEADLINE_MARGIN_S, MARGIN, 'même marge d’arrêt que clip.py');
  // clip.py compte sur une coupure à deadline_s + 900 s pour décider de monter la version sans paroles.
  assert.match(CLIP_PY, /self\.deadline\.left\(\) \+ MARGIN_S \+ 900/);
  assert.equal(KAGGLE_TIMEOUT_MARGIN_S, 900);
  assert.ok(MAX_DEADLINE_S <= pyNum('MAX_DEADLINE_S'), 'jamais coupée par le plafond de normalize_params');
  const pushes = [];
  for (const [phases, D] of [['2', 30], ['2', 180], ['2', 480], ['1', 30], ['1', 180], ['1', 480]]) {
    const ctx = setup({ CLIP_PHASES: phases });
    const imp = await ctx.engine.importSong({ id: `imp00007${phases}${String(D).padStart(3, '0')}`.slice(0, 16), fileName: 'a.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: D });
    const clip = await ctx.engine.createClip(imp.id, {});
    await ctx.engine.tick();
    if (phases === '2') {
      await finishRun(ctx, clip.kernel, PHASE1(), 'COMPLETE', 1800);
      await finishRun(ctx, `${clip.kernel}-a`, { ok: false, partial: true, done: [0], todo: [1, 2, 3] }, 'COMPLETE', 3600);
    }
    pushes.push(...ctx.kaggle.pushes);
  }
  // Demande ancienne sans contrat ni échéance, dont la création n'existe plus : une échéance est quand même posée.
  const old = setup();
  await old.engine.store.put('j:oldjob000009', { id: 'oldjob000009', kind: 'clip', target: 'gone000009', status: 'pending', createdAt: 2, startedAt: null, finishedAt: null, slug: 'vocalia-v-gone000009', version: null, params: { type: 'clip', id: 'gone000009', songDurationS: 180 }, kernelSources: [], attempts: 0, lastStatus: null, error: null, variant: 'standard' });
  await old.engine.tick();
  assert.equal(old.kaggle.pushes.length, 1);
  pushes.push(...old.kaggle.pushes);
  assert.equal(pushes.length, 3 * 3 + 3 + 1, 'phase 1, phase 2 et suite ; notebook unique ; ancienne demande');
  for (const push of pushes) {
    const p = jobOf(push);
    assert.ok(p.deadline_s > 0 && p.deadline_s <= MAX_DEADLINE_S, `${push.slug} : échéance ${p.deadline_s}`);
    assert.equal(push.timeoutSeconds, p.deadline_s + KAGGLE_TIMEOUT_MARGIN_S, push.slug);
    assert.ok(push.timeoutSeconds <= 12 * 3600, 'sous la limite de 12 h de Kaggle');
    const stop = p.deadline_s - MARGIN; // arrêt interne de clip.py, compté depuis son démarrage
    assert.ok(push.timeoutSeconds - stop >= MARGIN + KAGGLE_TIMEOUT_MARGIN_S, `${push.slug} : sortie propre ${push.timeoutSeconds - stop} s avant la coupure`);
  }
});

test('job.result.meta : shot_times, montage.timings, output et timings_model gardés, sans aucun contenu (R32)', async () => {
  const meta = {
    phase: 2, duration_s: 180, language: 'fr', shots_unique: 31, shots_fallback: 1, segments: 40, fps: 32,
    shot_times: { image: { n: 31, median_s: 14.26, list: [12, 14] }, full: { n: 31, median_s: 851.2, list: Array(120).fill(850) }, 'mauvais nom': { n: 1, median_s: 1 }, hi: { n: 'x' } },
    montage: { audio: 'aac', timings: { morceaux: 12.3, avec_paroles: 260.04, sans_paroles: 241, 'x y': 3, notes: 'texte' }, notes: ['…'] },
    output: { files: 87, bytes: 512345678.9 }, timings_model: { fixe_s: 1500, par_plan_s: 420, plans_uniques: 31, post_s: 610 },
    karaoke: { enabled: false, reason: 'alignement_impossible', coverage: 0.3 }, timing: { lines: [{ t: 1, text: 'paroles' }] },
    lyrics_transcribed: 'des paroles', resources: { gpu0: 14.4 },
  };
  const m = clipMeta(meta);
  assert.deepEqual(m, {
    language: 'fr', phase: 2, shots_unique: 31, shots_fallback: 1, segments: 40,
    shot_times: { image: { n: 31, median_s: 14.3 }, full: { n: 31, median_s: 851.2 } },
    montage: { timings: { morceaux: 12.3, avec_paroles: 260, sans_paroles: 241 } },
    output: { files: 87, bytes: 512345679 }, timings_model: { fixe_s: 1500, par_plan_s: 420, post_s: 610, plans_uniques: 31 },
    karaoke: { enabled: false, reason: 'alignement_impossible' },
  });
  for (const k of ['timing', 'lyrics_transcribed', 'resources', 'fps', 'duration_s']) assert.ok(!(k in m), k);
  assert.ok(!JSON.stringify(m).includes('des paroles') && !JSON.stringify(m).includes('texte'));
  assert.equal(clipMeta(null), null);
  assert.deepEqual(clipMeta({ language: null }), { language: null });
  assert.deepEqual(clipMeta({ language: '<script>' }), { language: null });
  // Gardé sur le job, fin réussie comme sortie partielle (avant : meta était perdue).
  const ctx = setup();
  const { clip, phase2 } = await toPhase2(ctx);
  await finishRun(ctx, phase2, { ok: false, partial: true, done: [0, 1], todo: [2], meta });
  const partial = [...(await ctx.engine.store.list('j:')).values()].find((j) => j.slug === phase2);
  assert.deepEqual(partial.result.meta.shot_times.full, { n: 31, median_s: 851.2 });
  await finishRun(ctx, `${clip.kernel}-r1`, FINAL({ meta }));
  const done = await jobRec(ctx.engine, clip.id);
  assert.equal(done.status, 'done');
  assert.deepEqual(done.result.meta.output, { files: 87, bytes: 512345679 });
  assert.deepEqual(done.result.meta.montage.timings.avec_paroles, 260);
  assert.ok(JSON.stringify(done).length < 4000, 'job léger');
});

test('import instrumental : meta.language null accepté, aucune parole ni langue inventée (R25)', async () => {
  const ctx = setup({ CLIP_PHASES: '1' });
  const { engine, kaggle } = ctx;
  const imp = await engine.importSong({ id: 'imp0000080', fileName: 'Valse_instrumentale.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 120 });
  const clip = await engine.createClip(imp.id, {});
  await engine.tick();
  assert.equal(lastJob(kaggle).language, null);
  assert.equal(lastJob(kaggle).karaoke, 'off');
  const meta = { duration_s: 120, song_duration_s: 120, language: null, source: 'import', karaoke: { enabled: false, reason: 'import_sans_paroles' } };
  await finishRun(ctx, clip.kernel, FINAL({ outputs: { video: 'clip.mp4', poster: 'affiche.jpg', size_bytes: 1e7 }, meta, qa: { verdict: { pass: true, issues: [], warnings: [] }, signal: { duration_s: 120 } } }));
  const c = await engine.get(clip.id);
  assert.equal(c.status, 'ready');
  assert.deepEqual(c.video.karaoke, { enabled: false, reason: 'import_sans_paroles' });
  assert.equal(c.video.plain, null);
  assert.deepEqual(c.qa, { pass: true, issues: [], recall: null, durationS: 120 });
  const song = await engine.get(imp.id);
  assert.equal(song.lyrics, '');
  assert.equal(song.lyricsSource, null);
  assert.equal(song.request.language, null);
  assert.equal(song.lyricsTiming, null);
  assert.equal((await jobRec(engine, clip.id)).result.meta.language, null);
  assert.ok((await engine.state()).creations.some((x) => x.id === clip.id));
  // Clip suivant de la même chanson : toujours sans langue ni karaoké.
  const again = await engine.createClip(imp.id, {});
  await engine.tick();
  const p = jobOf(kaggle.pushes.at(-1));
  assert.equal(kaggle.pushes.at(-1).slug, again.kernel);
  assert.equal(p.language, null);
  assert.equal(p.karaoke, 'off');
  assert.equal(p.lyrics, '');
});
