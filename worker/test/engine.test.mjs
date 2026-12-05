import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Engine } from '../src/engine.js';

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
    return this.results[`${slug}/${version}`] || null;
  }
  async quota() {
    return { usedHours: 1, totalHours: 30, refreshAt: '2026-12-12T00:00:00Z' };
  }
  async remove(slug) {
    this.removed.push(slug);
  }
}

function setup(env = {}) {
  let t = 1_000_000;
  const clock = { now: () => t, advance: (s) => (t += s * 1000) };
  const kaggle = new FakeKaggle();
  const engine = new Engine({ store: new MemStore(), kaggle, env: { PIPELINE_REF: 'abc123', WEIGHTS_SONG: 'vocalia-poids-chanson', ...env }, now: clock.now });
  return { engine, kaggle, clock };
}

test('parcours complet : paroles, modification, chanson, clip', async () => {
  const { engine, kaggle, clock } = setup();
  const song = await engine.createSong({ description: 'Anniversaire de Lucie', style: 'pop', voice: 'femme', duration: 'courte', style_inconnu: 'x' });
  assert.equal(song.status, 'lyrics_pending');
  assert.equal(song.request.style, 'pop');

  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
  const push = kaggle.pushes[0];
  assert.equal(push.slug, song.kernel);
  const b64 = push.code.match(/b64decode\("([^"]+)"\)/)[1];
  const params = JSON.parse(Buffer.from(b64, 'base64').toString('utf8'));
  assert.equal(params.type, 'lyrics');
  assert.equal(params.ref, 'abc123');
  assert.equal(params.description, 'Anniversaire de Lucie');

  // Pendant le délai de grâce, pas d'interrogation : un statut COMPLETE (ancienne version) est ignoré.
  kaggle.statuses[song.kernel] = { status: 'COMPLETE' };
  await engine.tick();
  assert.equal((await engine.get(song.id)).status, 'lyrics_pending');

  clock.advance(240);
  kaggle.results[`${song.kernel}/1`] = { ok: true, meta: { lyrics: '[Couplet]\nJoyeux anniversaire Lucie', title: 'Lucie', caption: 'pop' }, timings: {} };
  await engine.tick();
  let s = await engine.get(song.id);
  assert.equal(s.status, 'lyrics_ready');
  assert.equal(s.title, 'Lucie');
  assert.equal(s.lyricsOptions.length, 1);

  s = await engine.saveLyrics(song.id, { lyrics: '[Couplet]\nJoyeux anniversaire ma Lucie', title: 'Pour Lucie' });
  assert.equal(s.lyricsSource, 'ia-modifiees');

  await engine.generateSong(song.id);
  await engine.tick();
  assert.equal(kaggle.pushes.length, 2);
  assert.deepEqual(kaggle.pushes[1].kernelSources, ['vocalia-poids-chanson']);
  clock.advance(600);
  kaggle.statuses[song.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${song.kernel}/2`] = { ok: true, outputs: { audio: 'chanson.mp3', size_bytes: 1234 }, meta: { duration_s: 61.2 }, qa: { candidates: [{ verdict: { pass: true, issues: [] }, intelligibility: { recall: 0.7 }, signal: { duration_s: 61.2 } }], chosen: 0 } };
  await engine.tick();
  s = await engine.get(song.id);
  assert.equal(s.status, 'ready');
  assert.equal(s.audio.version, 2);
  assert.equal(s.qa.recall, 0.7);
  const est = await engine.estimates();
  assert.notEqual(est['song:courte'], 480); // estimation apprise

  const clip = await engine.createClip(song.id, { visualStyle: 'aquarelle', format: '9:16' });
  assert.equal(clip.status, 'pending');
  await engine.tick();
  const cp = kaggle.pushes[2];
  assert.ok(cp.kernelSources.includes(song.kernel));
  assert.equal((await engine.get(song.id)).clips[0], clip.id);
});

test('paroles écrites par l’utilisatrice : pas de job GPU', async () => {
  const { engine, kaggle } = setup();
  const s = await engine.createSong({ lyrics: 'Mes paroles à moi\nLa la la' });
  assert.equal(s.status, 'lyrics_ready');
  assert.equal(s.title, 'Mes paroles à moi');
  await engine.tick();
  assert.equal(kaggle.pushes.length, 0);
});

test('échec du notebook : message clair et relance possible', async () => {
  const { engine, kaggle, clock } = setup();
  const s = await engine.createSong({ lyrics: 'Bonjour' });
  await engine.generateSong(s.id);
  await engine.tick();
  clock.advance(300);
  kaggle.statuses[s.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${s.kernel}/1`] = { ok: false, error: 'CUDA out of memory' };
  await engine.tick();
  let c = await engine.get(s.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /réessayer/);
  await engine.retry(s.id);
  c = await engine.get(s.id);
  assert.equal(c.status, 'song_pending');
});

test('capacité : 2 jobs en parallèle au plus, un seul clip', async () => {
  const { engine, kaggle } = setup();
  for (let i = 0; i < 3; i++) await engine.createSong({ description: `chanson ${i}` });
  await engine.tick();
  assert.equal(kaggle.pushes.length, 2);
  const st = await engine.state();
  assert.equal(st.queue.length, 3);
  assert.equal(st.queue[2].status, 'pending');
  assert.ok(st.queue[2].remainingSeconds > st.queue[0].remainingSeconds);
});

test('suppression : job annulé, notebook Kaggle supprimé ensuite', async () => {
  const { engine, kaggle } = setup();
  const s = await engine.createSong({ lyrics: 'Bonjour' });
  await engine.generateSong(s.id);
  await engine.remove(s.id);
  await engine.tick();
  assert.equal(kaggle.pushes.length, 0);
  assert.deepEqual(kaggle.removed, [s.kernel]);
  await assert.rejects(engine.get(s.id), /introuvable/);
});

test('entrées invalides ramenées à des valeurs sûres', async () => {
  const { engine } = setup();
  const s = await engine.createSong({ description: 'x'.repeat(5000), style: '<script>', voice: 'robot', duration: 'longue' });
  assert.equal(s.request.description.length, 2000);
  assert.equal(s.request.style, '');
  assert.equal(s.request.voice, '');
  assert.equal(s.request.duration, 'standard');
});
