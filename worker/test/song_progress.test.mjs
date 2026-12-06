// Avancement d'une chanson envoyé par son notebook (song.py, progress_url) : lien signé dans le code du notebook,
// étapes acceptées, arrêt d'une chanson supprimée, estimation honnête (seconde candidate seulement si elle a vraiment
// commencé, reste estimé après la musique), repli sans avancement.
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { test } from 'node:test';

registerHooks({
  resolve(spec, ctx, next) {
    if (spec === 'cloudflare:workers') return { url: 'data:text/javascript,export class DurableObject{}', shortCircuit: true };
    return next(spec, ctx);
  },
});
const { Engine, DEFAULT_ESTIMATES, SONG_STEPS, cleanProgress } = await import('../src/engine.js');
const { checkMedia } = await import('../src/auth.js');
const { default: worker } = await import('../src/worker.js');

class MemStore {
  constructor() {
    this.m = new Map();
    this.writes = [];
  }
  async get(k) {
    const v = this.m.get(k);
    return v === undefined ? undefined : structuredClone(v);
  }
  async put(k, v) {
    this.writes.push(k);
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
    this.removed = [];
    this.versions = {};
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
    if (this.readErr) throw this.readErr;
    return this.results[`${slug}/${version}`] || null;
  }
  async cancelSession(id) {
    (this.canceled ||= []).push(id);
  }
  async quota() {
    return { usedHours: 1, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
  }
  async remove(slug) {
    this.removed.push(slug);
  }
}

const SECRET = 'secret-de-test';
const S = DEFAULT_ESTIMATES['song:standard:cpu']; // 3 800 s : une candidate réussie du premier coup
const TAIL = { controles: Math.round(0.26 * S), synchro: Math.round(0.11 * S) }; // reste au début de l'étape

function setup(env = {}) {
  let t = 1_000_000;
  const clock = { now: () => t, advance: (s) => (t += s * 1000) };
  const kaggle = new FakeKaggle();
  const engine = new Engine({
    store: new MemStore(), kaggle, files: { async remove() {} }, now: clock.now,
    env: { PIPELINE_REF: 'abc123', WEIGHTS_SONG: 'vocalia-poids-chanson', SESSION_SECRET: SECRET, PUBLIC_API_BASE: 'https://api.exemple', SONG_CPU: 'standard', ...env },
  });
  return { engine, kaggle, clock };
}

const jobOf = (push) => JSON.parse(Buffer.from(push.code.match(/b64decode\("([^"]+)"\)/)[1], 'base64').toString('utf8'));

// Chanson lancée puis vue « RUNNING » : temps écoulé compté depuis là (plus la minute de démarrage de l'estimation).
async function running(ctx, duration = 'standard', lyrics = 'Pour toi\nLa la la') {
  const { engine, clock } = ctx;
  const song = await engine.createSong({ lyrics, duration });
  await engine.generateSong(song.id);
  await engine.tick();
  await engine.tick();
  clock.advance(300);
  await engine.tick();
  const jobId = (await engine.get(song.id)).jobId;
  assert.equal((await engine.store.get(`j:${jobId}`)).status, 'running');
  return { song, jobId };
}
const entry = async (engine, id) => (await engine.state()).queue.find((e) => e.target === id);
const ELAPSED0 = 60; // juste après le démarrage vu par le Worker (START_OVERHEAD_S)

test('lien progress_url dans le code du notebook d’une chanson (CPU et GPU), valable file d’attente et session comprises', async () => {
  const ctx = setup({ SONG_CPU: 'standard', LYRICS_CPU: '0' });
  const { engine, kaggle } = ctx;
  const cpu = await engine.createSong({ lyrics: 'Pour toi\nLa la la', duration: 'standard' });
  const gpu = await engine.createSong({ lyrics: 'Courte\nLa la', duration: 'courte' });
  const words = await engine.createSong({ description: 'Pour Lucie' }); // paroles : pas d'avancement
  await engine.generateSong(cpu.id);
  await engine.generateSong(gpu.id);
  await engine.tick();
  const now = Date.now() / 1000; // signMedia compte depuis l'horloge réelle
  for (const [c, sessionS] of [[cpu, 3 * 3600], [gpu, 3000]]) {
    const push = kaggle.pushes.find((p) => p.slug === c.kernel);
    const p = jobOf(push);
    const jobId = (await engine.get(c.id)).jobId;
    const m = p.progress_url.match(/^https:\/\/api\.exemple(\/api\/progress\/([a-z0-9]+))\?exp=(\d+)&sig=([A-Za-z0-9_-]+)$/);
    assert.ok(m, p.progress_url);
    assert.equal(m[2], jobId);
    assert.ok(await checkMedia({ SESSION_SECRET: SECRET }, m[1], m[3], m[4]));
    const ttl = Number(m[3]) - now;
    assert.ok(Math.abs(ttl - (push.timeoutSeconds + 12 * 3600 + 3600)) < 60, `${ttl} s`);
    assert.equal(push.timeoutSeconds, sessionS);
  }
  const lyricsPush = kaggle.pushes.find((p) => p.slug === words.kernel);
  assert.equal(jobOf(lyricsPush).progress_url, undefined);
});

test('avancement d’une chanson accepté : étapes de la chanson seulement, écriture seulement s’il change', async () => {
  const ctx = setup();
  const { engine, clock } = ctx;
  const { song, jobId } = await running(ctx);
  assert.deepEqual(await engine.progress(jobId, { step: 'musique', done: 1, total: 2 }), { stop: false });
  const at = clock.now();
  const rec = await engine.store.get(`j:${jobId}`);
  assert.deepEqual(rec.progress, { phase: null, step: 'musique', done: 1, total: 2, rateS: null, etaS: null, at });
  let e = await entry(engine, song.id);
  assert.deepEqual(e.progress, { step: 'musique', done: 1, total: 2, at });
  assert.equal(e.second, false);
  // Même message deux minutes plus tard : rien d'écrit, le début de l'étape reste.
  clock.advance(120);
  const writes = engine.store.writes.length;
  assert.deepEqual(await engine.progress(jobId, { step: 'musique', done: 1, total: 2 }), { stop: false });
  assert.equal(engine.store.writes.length, writes);
  // Étape d'un clip, étape inconnue ou contenu : ignorés, l'étape en cours reste.
  for (const body of [{ step: 'animation', done: 3, total: 10 }, { step: '<b>' }, { lyrics: 'des paroles' }, {}]) {
    assert.deepEqual(await engine.progress(jobId, body), { stop: false });
  }
  assert.equal(engine.store.writes.length, writes);
  assert.deepEqual((await engine.store.get(`j:${jobId}`)).progress.at, at);
  // Étape suivante : écrite.
  await engine.progress(jobId, { step: 'controles', done: 1, total: 2 });
  assert.equal(engine.store.writes.length, writes + 1);
  e = await entry(engine, song.id);
  assert.deepEqual(e.progress, { step: 'controles', done: 1, total: 2, at: clock.now() });
  // Étapes propres à chaque sorte de job.
  assert.deepEqual(SONG_STEPS, ['musique', 'controles', 'synchro', 'encodage']);
  assert.equal(cleanProgress({ step: 'musique' }, 1).step, null, 'clip : pas d’étape « musique »');
  assert.equal(cleanProgress({ step: 'synchro' }, 1, 'song').step, 'synchro');
  assert.equal(cleanProgress({ step: 'montage' }, 1, 'song').step, null);
  assert.equal(cleanProgress({ step: 'montage' }, 1, 'clip').step, 'montage');
});

test('chanson supprimée pendant son calcul : stop sur progress_url, corbeille après la fin de la session', async () => {
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  const { song, jobId } = await running(ctx);
  await engine.progress(jobId, { step: 'musique', done: 1, total: 2 });
  await engine.remove(song.id);
  assert.deepEqual(await engine.progress(jobId, { step: 'controles', done: 1, total: 2 }), { stop: true });
  await engine.tick();
  assert.deepEqual(kaggle.removed, [], 'notebook gardé tant que la session tourne');
  // Le notebook s'arrête au début des contrôles (song.py : common.Stopped).
  clock.advance(60);
  kaggle.statuses[song.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${song.kernel}/1`] = { ok: false, stopped: 'controles', error: 'Stopped: arrêt demandé par le site (avant l\'étape controles)' };
  await engine.tick();
  const job = await engine.store.get(`j:${jobId}`);
  assert.equal(job.status, 'canceled', 'ni échec ni mesure');
  assert.equal(job.params.lyrics, undefined, 'paroles de la chanson supprimée non gardées');
  assert.equal((await engine.estimates())['song:standard:cpu'], S);
  await engine.tick();
  assert.deepEqual(kaggle.removed, [song.kernel]);
  assert.equal((await engine.store.list('trash:')).size, 0);
  // Job inconnu, terminé, ou qui n'est plus celui de la chanson : stop.
  assert.deepEqual(await engine.progress('inconnu00001', { step: 'musique' }), { stop: true });
  assert.deepEqual(await engine.progress(jobId, { step: 'synchro' }), { stop: true });
  const other = await running(ctx);
  const c = await engine.get(other.song.id);
  await engine.store.put(`c:${c.id}`, { ...c, jobId: 'autrejob0001' });
  assert.deepEqual(await engine.progress(other.jobId, { step: 'synchro' }), { stop: true });
});

test('candidate 1 plus lente que prévu : jamais de seconde candidate annoncée ; « en retard » au-delà de 1,15', async () => {
  const ctx = setup();
  const { engine, clock } = ctx;
  const { song, jobId } = await running(ctx);
  clock.advance(240); // installation et chargement des modèles
  await engine.progress(jobId, { step: 'musique', done: 1, total: 2 });
  let el = ELAPSED0 + 240;
  // Début de la musique : reste = estimation − temps écoulé.
  let e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.totalSeconds, e.remainingSeconds], [false, false, S, S - el]);
  // Musique encore en cours près de la fin prévue : contrôles, paroles synchronisées et MP3 restent à faire.
  clock.advance(Math.round(0.85 * S) - el);
  el = Math.round(0.85 * S);
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds, e.totalSeconds], [false, false, TAIL.controles, el + TAIL.controles]);
  // Fin prévue au-delà de 1,15 fois l'estimation (musique encore en cours à 0,9 fois, il reste au moins la part
  // d'après la musique) : « en retard », au lieu d'un reste figé jusqu'à 1,15 fois (revue du 2026-12-06).
  clock.advance(Math.round(0.9 * S) - el);
  el = Math.round(0.9 * S);
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds], [false, true, TAIL.controles]);
  // Passé 1,15 fois l'estimation (le repli y supposait une seconde candidate) : une seule candidate, en retard.
  clock.advance(Math.round(1.2 * S) - el);
  el = Math.round(1.2 * S);
  e = await entry(engine, song.id);
  assert.equal(e.second, false);
  assert.equal(e.late, true);
  assert.equal(e.remainingSeconds, TAIL.controles);
  // Même très longtemps après (messages suivants perdus) : jamais de seconde candidate supposée.
  clock.advance(Math.round(0.8 * S));
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late], [false, true]);
  assert.deepEqual(e.progress.step, 'musique');
});

test('seconde candidate commencée : annoncée dès son début, durée prévue cpuSongSecond fois l’estimation', async () => {
  const ctx = setup();
  const { engine, clock } = ctx;
  const { song, jobId } = await running(ctx);
  clock.advance(240); // installation et chargement des modèles
  await engine.progress(jobId, { step: 'musique', done: 1, total: 2 });
  clock.advance(Math.round(0.7 * S) - ELAPSED0 - 240);
  await engine.progress(jobId, { step: 'controles', done: 1, total: 2 });
  assert.equal((await engine.store.get(`j:${jobId}`)).progress.musicS, Math.round(0.7 * S) - ELAPSED0 - 240);
  let e = await entry(engine, song.id);
  assert.equal(e.second, false);
  // La première échoue aux contrôles : la seconde commence (avant 1,15 fois l'estimation, que le repli attendait).
  clock.advance(Math.round(0.12 * S));
  const el = Math.round(0.7 * S) + Math.round(0.12 * S);
  await engine.progress(jobId, { step: 'musique', done: 2, total: 2 });
  assert.equal((await engine.store.get(`j:${jobId}`)).progress.musicS, Math.round(0.7 * S) - ELAPSED0 - 240, 'gardée');
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.totalSeconds, e.remainingSeconds], [true, false, Math.round(1.85 * S), Math.round(1.85 * S) - el]);
  assert.deepEqual([e.progress.step, e.progress.done], ['musique', 2]);
  // Contrôles de la seconde : encore une seconde candidate ; reste compté depuis le début des contrôles.
  clock.advance(Math.round(0.7 * S));
  await engine.progress(jobId, { step: 'controles', done: 2, total: 2 });
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds], [true, false, TAIL.controles]);
  // Paroles synchronisées : la musique est faite, plus de « refait la musique ».
  clock.advance(500);
  await engine.progress(jobId, { step: 'synchro' });
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds], [false, false, TAIL.synchro]);
});

test('seconde candidate sur une machine lente : durée prévue d’après la musique de la première', async () => {
  // Création wzwashjqhb (revue du 2026-12-06) : chargement 236 s, musique de la candidate 1 en 3 366 s, contrôles
  // 600 s ; si elle avait échoué, la seconde aurait commencé à 4 262 s et fini vers 4 262 + 3 366 + 1 109 s. Avec
  // cpuSongRun seul (1,85 × 3 800 = 7 030 s), le reste annoncé à son début (2 768 s) était plus court que sa musique.
  const ctx = setup();
  const { engine, clock } = ctx;
  const { song, jobId } = await running(ctx);
  clock.advance(236);
  await engine.progress(jobId, { step: 'musique', done: 1, total: 2 });
  clock.advance(3366);
  await engine.progress(jobId, { step: 'controles', done: 1, total: 2 });
  clock.advance(600);
  await engine.progress(jobId, { step: 'musique', done: 2, total: 2 });
  const start = ELAPSED0 + 236 + 3366 + 600;
  const expected = start + 3366 + TAIL.controles;
  assert.ok(expected > Math.round(1.85 * S));
  let e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.totalSeconds, e.remainingSeconds], [true, false, expected, expected - start]);
  // Fin de la musique de la seconde à la même vitesse : il reste la part d'après la musique, sans retard.
  clock.advance(3366);
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds], [true, false, TAIL.controles]);
  // Musique de la seconde nettement plus lente encore : « en retard » dès que la fin prévue dépasse 1,15 fois.
  clock.advance(Math.ceil(0.15 * expected) + 1);
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late], [true, true]);
});

test('après la musique : reste estimé sur la part mesurée de chaque étape, moins le temps passé, une minute au moins', async () => {
  const ctx = setup();
  const { engine, clock } = ctx;
  const { song, jobId } = await running(ctx);
  await engine.progress(jobId, { step: 'musique', done: 1, total: 2 });
  // Création wzwashjqhb : musique finie vers 3 668 s de session (estimation 3 800 s), alors 600 + 478 + 31 s restaient.
  clock.advance(3668 - ELAPSED0);
  await engine.progress(jobId, { step: 'controles', done: 1, total: 2 });
  let e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds, e.totalSeconds], [false, false, TAIL.controles, 3668 + TAIL.controles]);
  clock.advance(600);
  e = await entry(engine, song.id);
  assert.deepEqual([e.late, e.remainingSeconds], [false, TAIL.controles - 600]);
  await engine.progress(jobId, { step: 'synchro' });
  e = await entry(engine, song.id);
  assert.deepEqual([e.late, e.remainingSeconds], [false, TAIL.synchro]);
  clock.advance(478);
  await engine.progress(jobId, { step: 'encodage' });
  e = await entry(engine, song.id);
  assert.deepEqual([e.late, e.remainingSeconds, e.progress.step], [false, 60, 'encodage']); // plancher d'une minute
  // Étape nettement plus longue que prévu (Whisper qui boucle) : en retard, sans seconde candidate.
  clock.advance(400);
  e = await entry(engine, song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds], [false, true, 300]);
  // Plancher pendant les contrôles, puis retard passé max(1,15 × part, part + 5 min).
  const b = await running(ctx);
  await engine.progress(b.jobId, { step: 'controles', done: 1, total: 2 });
  clock.advance(TAIL.controles + 100);
  e = await entry(engine, b.song.id);
  assert.deepEqual([e.late, e.remainingSeconds], [false, 60]);
  clock.advance(250);
  e = await entry(engine, b.song.id);
  assert.deepEqual([e.late, e.remainingSeconds], [true, 300]);
});

test('repli sans avancement (ancien pipeline, messages perdus) : seconde candidate supposée passé 1,15 fois l’estimation', async () => {
  const ctx = setup();
  const { engine, clock } = ctx;
  const a = await running(ctx);
  clock.advance(Math.round(1.2 * S) - ELAPSED0);
  let e = await entry(engine, a.song.id);
  assert.deepEqual([e.progress, e.second, e.late, e.totalSeconds], [null, true, false, Math.round(1.85 * S)]);
  // Contrôles commencés mais plus aucun message depuis bien plus longtemps que prévu (la seconde candidate a pu
  // commencer sans que son message arrive) : l'avancement est périmé, le repli reprend.
  const b = await running(ctx);
  await engine.progress(b.jobId, { step: 'controles', done: 1, total: 2 });
  clock.advance(2 * TAIL.controles - 10);
  e = await entry(engine, b.song.id);
  assert.equal(e.progress.step, 'controles');
  clock.advance(20);
  e = await entry(engine, b.song.id);
  const el = ELAPSED0 + 2 * TAIL.controles + 10;
  assert.deepEqual([e.progress, e.second, e.late, e.totalSeconds, e.remainingSeconds], [null, false, false, S, S - el]);
});

test('après la musique de la dernière candidate : jamais de repli sur une seconde candidate supposée', async () => {
  // Revue du 2026-12-06 : une étape synchro ou encodage restée sans nouvelles plus de 20 min périmait, et le repli
  // (expectedRunS) annonçait une seconde candidate (1,85 fois l'estimation, retard effacé) alors que la musique était
  // finie. Ces étapes ne périment plus : la chanson est « en retard », sans seconde candidate.
  const ctx = setup();
  const { engine, kaggle, clock } = ctx;
  // Synchro très longue (Whisper qui boucle).
  const a = await running(ctx);
  await engine.progress(a.jobId, { step: 'musique', done: 1, total: 2 });
  clock.advance(3668 - ELAPSED0);
  await engine.progress(a.jobId, { step: 'controles', done: 1, total: 2 });
  clock.advance(600);
  await engine.progress(a.jobId, { step: 'synchro' });
  for (const wait of [1190, 20, 3600]) {
    clock.advance(wait);
    const e = await entry(engine, a.song.id);
    assert.deepEqual([e.second, e.late, e.remainingSeconds, e.progress && e.progress.step], [false, true, 300, 'synchro'], `+${wait} s`);
  }
  // MP3 encodé, session finie, mais result.json relu plus tard (erreurs de l'API pendant READ_RETRY_MS).
  const b = await running(ctx);
  await engine.progress(b.jobId, { step: 'musique', done: 1, total: 2 });
  clock.advance(3668 - ELAPSED0);
  await engine.progress(b.jobId, { step: 'controles', done: 1, total: 2 });
  clock.advance(600);
  await engine.progress(b.jobId, { step: 'synchro' });
  clock.advance(478);
  await engine.progress(b.jobId, { step: 'encodage' });
  clock.advance(60);
  kaggle.statuses[b.song.kernel] = { status: 'COMPLETE' };
  kaggle.readErr = Object.assign(new Error('503'), { status: 503 });
  for (let i = 0; i < 22; i++) {
    await engine.tick();
    clock.advance(60);
  }
  assert.equal((await engine.store.get(`j:${b.jobId}`)).status, 'running', 'lecture remise à plus tard');
  let e = await entry(engine, b.song.id);
  assert.deepEqual([e.second, e.late, e.remainingSeconds, e.progress.step], [false, true, 300, 'encodage']);
  kaggle.readErr = null;
  // Contrôles de la dernière candidate possible (2 sur 2, ou 1 sur 1) : pas de candidate de plus, jamais périmés.
  for (const [done, total] of [[2, 2], [1, 1]]) {
    const c = await running(ctx);
    await engine.progress(c.jobId, { step: 'controles', done, total });
    clock.advance(3 * TAIL.controles);
    e = await entry(engine, c.song.id);
    assert.deepEqual([e.second, e.late, e.remainingSeconds, e.progress.step], [done >= 2, true, 300, 'controles']);
  }
});

test('chanson supprimée : sa place se libère à la fin de l’étape en cours, la suivante attend moins', async () => {
  const ctx = setup({ MAX_RUNNING_CPU: '1' }); // une seule place de chanson sur CPU
  const { engine, clock } = ctx;
  const a = await running(ctx);
  const b = await engine.createSong({ lyrics: 'Autre\nLa la', duration: 'standard' });
  await engine.generateSong(b.id);
  await engine.tick();
  await engine.progress(a.jobId, { step: 'musique', done: 1, total: 2 });
  clock.advance(1000 - ELAPSED0);
  let eb = await entry(engine, b.id);
  assert.equal(eb.status, 'pending');
  assert.equal(eb.remainingSeconds, (S - 1000) + S + 60);
  await engine.remove(a.song.id);
  eb = await entry(engine, b.id);
  // A s'arrête au début des contrôles : fin de sa musique seulement.
  assert.equal(eb.remainingSeconds, (S - TAIL.controles - 1000) + S + 60);
});

test('chanson sur GPU : l’avancement dit l’étape, l’estimation reste celle du GPU', async () => {
  const ctx = setup({ SONG_CPU: '' });
  const { engine, clock } = ctx;
  const { song, jobId } = await running(ctx);
  const G = DEFAULT_ESTIMATES['song:standard'];
  await engine.progress(jobId, { step: 'musique', done: 1, total: 2 });
  clock.advance(300);
  let e = await entry(engine, song.id);
  assert.deepEqual([e.cpu, e.second, e.progress.step, e.totalSeconds, e.remainingSeconds], [false, false, 'musique', G, G - ELAPSED0 - 300]);
  await engine.progress(jobId, { step: 'controles', done: 1, total: 2 });
  e = await entry(engine, song.id);
  assert.deepEqual([e.progress.step, e.remainingSeconds], ['controles', G - ELAPSED0 - 300]);
});

test('kaggle_session_id ignoré pour une chanson : son notebook ne peut pas faire arrêter une autre session', async () => {
  // Revue du 2026-12-06 : le notebook d'une chanson exécute du code tiers (ACE-Step, paquets pip) ; un identifiant de
  // session envoyé sur son progress_url était gardé, puis passé à CancelKernelSession quand la chanson était supprimée.
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const { song, jobId } = await running(ctx);
  assert.deepEqual(await engine.progress(jobId, { step: 'musique', done: 1, total: 2, kaggle_session_id: 424242 }), { stop: false });
  const job = await engine.store.get(`j:${jobId}`);
  assert.equal(job.sessionId, undefined);
  assert.equal(job.progress.sessionId, undefined);
  await engine.remove(song.id);
  assert.equal(kaggle.canceled, undefined, 'aucun CancelKernelSession');
  assert.equal(cleanProgress({ kaggle_session_id: 424242 }, 1, 'song').sessionId, null);
  assert.equal(cleanProgress({ kaggle_session_id: 424242 }, 1, 'clip').sessionId, 424242);
});

test('route progress_url d’une chanson : signature vérifiée, stop après suppression', async () => {
  const ctx = setup({ SESSION_SECRET: SECRET });
  const { engine, kaggle } = ctx;
  const { song } = await running(ctx);
  const url = jobOf(kaggle.pushes.at(-1)).progress_url;
  const env = {
    SESSION_SECRET: SECRET, KAGGLE_API_TOKEN: 'jeton-factice', KAGGLE_USERNAME: 'compte-factice', PUBLIC_API_BASE: 'https://api.exemple',
    HUB: { idFromName: () => 'vocalia', get: () => ({ progress: (j, b) => engine.progress(j, b) }) },
  };
  const post = (u) => worker.fetch(new Request(u, { method: 'POST', body: JSON.stringify({ step: 'synchro' }) }), env);
  let res = await post(url);
  assert.deepEqual(await res.json(), { ok: true, stop: false });
  const u = new URL(url);
  u.searchParams.set('exp', String(Number(u.searchParams.get('exp')) + 60));
  assert.equal((await post(u.toString())).status, 403);
  await engine.remove(song.id);
  res = await post(url);
  assert.deepEqual(await res.json(), { ok: true, stop: true });
});
