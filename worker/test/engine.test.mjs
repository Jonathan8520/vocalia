import assert from 'node:assert/strict';
import { test } from 'node:test';
import { clampPhrases, DEFAULT_ESTIMATES, Engine, isCapacityError, LANGUAGES, MIX_LANGUAGES, mixOf } from '../src/engine.js';
import { KaggleError } from '../src/kaggle.js';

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
    this.pushErrors = []; // erreurs à lever, une par tentative de lancement
    this.pushAttempts = 0;
  }
  async push(req) {
    this.pushAttempts += 1;
    if (this.pushErrors.length) throw this.pushErrors.shift();
    if (this.pushHook) await this.pushHook(req); // ce qui arrive pendant l'appel à Kaggle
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
  const files = { removed: [], async remove(id) { this.removed.push(id); } };
  const engine = new Engine({
    store: new MemStore(), kaggle, files, now: clock.now,
    env: { PIPELINE_REF: 'abc123', WEIGHTS_SONG: 'vocalia-poids-chanson', SESSION_SECRET: 'test', PUBLIC_API_BASE: 'https://api.exemple', CLIPS_READY: '1', ...env },
  });
  return { engine, kaggle, clock, files };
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

const jobOf = (push) => JSON.parse(Buffer.from(push.code.match(/b64decode\("([^"]+)"\)/)[1], 'base64').toString('utf8'));

test('phrases à entendre : nettoyées et transmises au job de paroles', async () => {
  const { engine, kaggle } = setup();
  const s = await engine.createSong({ description: 'Pour mamie', phrases: '« On t\'aime mamie Jeanne »\n\n  Joyeux anniversaire  \n' + 'x'.repeat(300) + '\na\nb\nc\nd\ne' });
  assert.deepEqual(s.request.phrases.slice(0, 2), ['On t\'aime mamie Jeanne', 'Joyeux anniversaire']);
  assert.equal(s.request.phrases.length, 6);
  assert.equal(s.request.phrases[2].length, 120);
  await engine.tick();
  assert.deepEqual(jobOf(kaggle.pushes[0]).phrases, s.request.phrases);
});

test('chanson importée : prête tout de suite, clip avec lien signé, suppression du fichier', async () => {
  const { engine, kaggle, clock, files } = setup();
  const song = await engine.importSong({ id: 'imp0000001', title: '', fileName: 'Notre_chanson.mp3', mime: 'audio/mpeg', sizeBytes: 5_000_000, durationS: 75.4 });
  assert.equal(song.status, 'ready');
  assert.equal(song.title, 'Notre chanson');
  assert.equal(song.request.duration, 'courte');
  await assert.rejects(engine.generateSong(song.id), /importée/);
  const clip = await engine.createClip(song.id, { format: '9:16' });
  await engine.tick();
  const push = kaggle.pushes[0];
  assert.deepEqual(push.kernelSources, []);
  const job = jobOf(push);
  assert.equal(job.audio.kind, 'url');
  assert.match(job.audio.url, /^https:\/\/api\.exemple\/api\/media\/imp0000001\/audio\?exp=\d+&sig=/);
  // Phase 1 (images) : les paroles reconnues arrivent avec elle ; la phase 2 part seule.
  clock.advance(1800);
  kaggle.statuses[clip.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${clip.kernel}/1`] = { ok: true, outputs: { keys: [] }, meta: { duration_s: 75, lyrics_transcribed: '[Verse]\nla la la' } };
  await engine.tick();
  assert.equal((await engine.get(clip.id)).status, 'pending');
  assert.equal((await engine.get(song.id)).lyrics, '[Verse]\nla la la');
  const phase2 = `${clip.kernel}-a`;
  assert.equal(kaggle.pushes[1].slug, phase2);
  assert.deepEqual(kaggle.pushes[1].kernelSources, [clip.kernel]); // sortie de la phase 1 montée, aucun poids configuré
  assert.equal(jobOf(kaggle.pushes[1]).audio.kind, 'url');
  clock.advance(3600);
  kaggle.statuses[phase2] = { status: 'COMPLETE' };
  kaggle.results[`${phase2}/1`] = { ok: true, outputs: { video: 'clip.mp4' }, meta: { duration_s: 75 } };
  await engine.tick();
  assert.equal((await engine.get(clip.id)).status, 'ready');
  await engine.remove(song.id);
  await engine.tick();
  assert.deepEqual(files.removed, [song.id]);
  assert.deepEqual(kaggle.removed, [clip.kernel, phase2]);
});

test('clips pas encore prêts : demande gardée sans session GPU, lancée ensuite', async () => {
  const { engine, kaggle } = setup({ CLIPS_READY: '0' });
  const song = await engine.importSong({ id: 'imp0000002', title: 'Test', fileName: 'a.mp3', mime: 'audio/mpeg', sizeBytes: 1_000_000, durationS: 60 });
  const clip = await engine.createClip(song.id, {});
  await engine.createSong({ description: 'après le clip' });
  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
  assert.match(kaggle.pushes[0].slug, /^vocalia-c-/);
  const st = await engine.state();
  assert.equal(st.clipsReady, false);
  const held = st.queue.find((q) => q.target === clip.id);
  assert.equal(held.held, true);
  assert.equal(held.remainingSeconds, null);
  engine.env.CLIPS_READY = '1';
  await engine.tick();
  assert.equal(kaggle.pushes.length, 2);
  assert.equal(kaggle.pushes[1].slug, clip.kernel);
});

test('import refusé : trop gros, trop long, plus de place', async () => {
  const { engine } = setup();
  await assert.rejects(engine.importSong({ id: 'imp0000002', sizeBytes: 40 * 1024 * 1024, durationS: 100 }), /trop gros/);
  await assert.rejects(engine.importSong({ id: 'imp0000003', sizeBytes: 1000, durationS: 900 }), /trop longue/);
  for (let i = 0; i < 110; i++) await engine.importSong({ id: `imp1${String(i).padStart(6, '0')}`, sizeBytes: 29_000_000, durationS: 200 }).catch(() => {});
  await assert.rejects(engine.importSong({ id: 'imp0000004', sizeBytes: 29_000_000, durationS: 200 }), /plus de place/);
});

// ---------- hébreu et mélange de langues ----------

// Termine la version en cours du notebook `slug` avec le résultat `result`.
async function complete({ engine, kaggle, clock }, slug, result) {
  clock.advance(300);
  kaggle.statuses[slug] = { status: 'COMPLETE' };
  kaggle.results[`${slug}/${kaggle.versions[slug]}`] = { ok: true, timings: {}, ...result };
  await engine.tick();
}

test('hébreu accepté comme langue principale, texte hébreu intact jusqu’au notebook', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  assert.ok(LANGUAGES.includes('he'));
  const s = await engine.createSong({ description: 'Anniversaire', language: 'he', phrases: 'גם זו לטובה\nמזל טוב' });
  assert.equal(s.request.language, 'he');
  assert.equal(s.request.mix, '');
  assert.deepEqual(s.request.phrases, ['גם זו לטובה', 'מזל טוב']);
  await engine.tick();
  const lp = jobOf(kaggle.pushes[0]);
  assert.equal(lp.language, 'he');
  assert.equal(lp.mix, '');
  assert.deepEqual(lp.phrases, ['גם זו לטובה', 'מזל טוב']);

  const lyrics = '[Verse]\nהיום יום הולדת, השמש זורחת\n\n[Chorus]\nמזל טוב, מזל טוב\nגם זו לטובה';
  await complete(ctx, s.kernel, { meta: { lyrics, title: 'יום הולדת שמח', caption: 'warm pop, Hebrew lyrics' } });
  const ready = await engine.get(s.id);
  assert.equal(ready.status, 'lyrics_ready');
  assert.equal(ready.title, 'יום הולדת שמח');
  await engine.generateSong(s.id);
  await engine.tick();
  const sp = jobOf(kaggle.pushes[1]);
  assert.equal(sp.type, 'song');
  assert.equal(sp.language, 'he');
  assert.equal(sp.lyrics, lyrics); // aller-retour base64 UTF-8 sans perte
  assert.equal(sp.title, 'יום הולדת שמח');
});

test('mélange de langues : valeur inconnue ou égale à la langue principale ramenée à aucun mélange', async () => {
  const { engine } = setup();
  assert.deepEqual(MIX_LANGUAGES, ['he', 'en', 'es', 'it', 'ar', 'yi']);
  const mixOfInput = async (input) => (await engine.createSong({ lyrics: 'La la la', ...input })).request.mix;
  assert.equal(await mixOfInput({ mix: 'he' }), 'he'); // français par défaut + quelques mots d'hébreu
  assert.equal(await mixOfInput({ language: 'fr', mix: 'yi' }), 'yi');
  assert.equal(await mixOfInput({ language: 'he', mix: 'en' }), 'en');
  assert.equal(await mixOfInput({ language: 'he', mix: 'he' }), ''); // identique à la langue principale
  assert.equal(await mixOfInput({ language: 'en', mix: 'en' }), '');
  assert.equal(await mixOfInput({ language: 'klingon', mix: 'he' }), 'he'); // langue invalide -> fr, mélange gardé
  for (const bad of ['fr', 'de', 'pt', 'HE', 'hébreu', 'xx', ' he', '', null, 42, ['he'], { he: 1 }]) {
    assert.equal(await mixOfInput({ mix: bad }), '', `mix ${JSON.stringify(bad)}`);
  }
  assert.equal(await mixOfInput({}), '');
  assert.equal(mixOf('ar', 'fr'), 'ar');
  assert.equal(mixOf('ar', undefined), 'ar');
  assert.equal(mixOf(undefined, 'fr'), '');
});

test('mélange transmis aux jobs : paroles, nouvelles paroles, chanson (avec les phrases)', async () => {
  const ctx = setup();
  const { engine, kaggle } = ctx;
  const s = await engine.createSong({ description: 'Pour maman', language: 'fr', mix: 'he', phrases: 'Gam zou lé-tova' });
  assert.equal(s.request.mix, 'he');
  await engine.tick();
  let job = jobOf(kaggle.pushes[0]);
  assert.equal(job.type, 'lyrics');
  assert.equal(job.language, 'fr');
  assert.equal(job.mix, 'he');

  const lyrics = '[Refrain]\nGam zou lé-tova, tout est pour le bien\nOn avance ensemble, main dans la main';
  await complete(ctx, s.kernel, { meta: { lyrics, title: 'Tout est pour le bien' } });
  await engine.newLyrics(s.id);
  await engine.tick();
  job = jobOf(kaggle.pushes[1]);
  assert.equal(job.type, 'lyrics');
  assert.equal(job.mix, 'he');
  assert.deepEqual(job.avoid, ['Tout est pour le bien']);

  await complete(ctx, s.kernel, { meta: { lyrics, title: 'Gam zou lé-tova' } });
  await engine.generateSong(s.id);
  await engine.tick();
  job = jobOf(kaggle.pushes[2]);
  assert.equal(job.type, 'song');
  assert.equal(job.language, 'fr');
  assert.equal(job.mix, 'he');
  assert.deepEqual(job.phrases, ['Gam zou lé-tova']);

  // Paroles écrites par l'utilisatrice : le mélange sert aux contrôles du job chanson.
  const own = await engine.createSong({ lyrics: 'Forever and ever, mon amour', mix: 'en' });
  await engine.generateSong(own.id);
  await engine.tick();
  job = jobOf(kaggle.pushes.find((p) => p.slug === own.kernel));
  assert.equal(job.mix, 'en');
  assert.deepEqual(job.phrases, []);
});

test('création ancienne sans mélange : continue de marcher (mix vide)', async () => {
  const ctx = setup({ MAX_RUNNING: '3' });
  const { engine, kaggle } = ctx;
  const old = (id, extra = {}) => ({
    id, kind: 'song', createdAt: 1, updatedAt: 1, title: 'Ancienne', lyrics: '[Couplet]\nLa la la', caption: '', lyricsOptions: [],
    request: { description: 'avant', style: 'pop', voice: 'femme', duration: 'courte', language: 'fr' }, // ni mix ni phrases
    status: 'lyrics_ready', jobId: null, kernel: `vocalia-c-${id}`, audio: null, qa: null, error: null, clips: [], ...extra,
  });
  await engine.store.put('c:old0000001', old('old0000001'));
  await engine.store.put('c:old0000002', old('old0000002', { request: { language: 'en', mix: 'zz' } })); // valeur corrompue
  await engine.store.put('c:old0000003', old('old0000003', { status: 'error', error: 'x' }));
  assert.equal((await engine.state()).creations.length, 3);

  await engine.generateSong('old0000001');
  await engine.newLyrics('old0000002');
  await engine.retry('old0000003'); // a des paroles : relance la chanson
  await engine.tick();
  const bySlug = (id) => jobOf(kaggle.pushes.find((p) => p.slug === `vocalia-c-${id}`));
  assert.equal(bySlug('old0000001').type, 'song');
  assert.equal(bySlug('old0000001').mix, '');
  assert.deepEqual(bySlug('old0000001').phrases, []);
  assert.equal(bySlug('old0000002').type, 'lyrics');
  assert.equal(bySlug('old0000002').mix, '');
  assert.equal(bySlug('old0000003').type, 'song');
  assert.equal(bySlug('old0000003').mix, '');
});

test('chanson importée : aucun mélange', async () => {
  const { engine } = setup();
  const song = await engine.importSong({ id: 'imp0000009', title: 'גם זו לטובה', fileName: 'a.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 60 });
  assert.equal(song.request.mix, '');
  assert.equal(song.request.language, null); // langue inconnue tant qu'elle ne l'a pas donnée (reconnue par le clip)
  assert.equal(song.title, 'גם זו לטובה');
});

test('mélange déduit de la description quand le site n’a rien choisi', async () => {
  const { engine, kaggle } = setup();
  const s = await engine.createSong({ description: 'Une chanson sur Hanouka avec quelques mots hébreu' });
  assert.equal(s.request.language, 'fr');
  assert.equal(s.request.mix, 'he');
  await engine.tick();
  assert.equal(jobOf(kaggle.pushes[0]).mix, 'he');
  const mixFor = async (input) => (await engine.createSong({ lyrics: 'La la la', ...input })).request.mix;
  assert.equal(await mixFor({ description: 'une chanson sur Hanouka' }), ''); // le thème seul ne suffit pas
  assert.equal(await mixFor({ description: 'un peu de yiddish pour papi' }), 'yi');
  assert.equal(await mixFor({ description: 'quelques expressions en anglais', mix: 'es' }), 'es'); // le choix du site prime
  assert.equal(await mixFor({ description: "quelques mots d'hébreu", language: 'he' }), ''); // jamais la langue principale
  assert.equal(await mixFor({ description: "quelques mots d'hébreu", mix: 'zz' }), 'he'); // valeur invalide = rien choisi
  // « Une chanson en hébreu » ne change pas la langue choisie sur le site.
  const whole = await engine.createSong({ lyrics: 'La la la', description: 'une chanson en hébreu pour maman' });
  assert.equal(whole.request.language, 'fr');
  assert.equal(whole.request.mix, '');
  // Une description qui parle de quelqu'un ne demande rien.
  assert.equal(await mixFor({ description: 'Pour ma mère, qui parle un peu arabe et adore cuisiner le couscous' }), '');
  assert.equal(await mixFor({ description: 'Une musique un peu espagnole, avec des guitares' }), '');
});

test('« Aucune » touché sur le site : jamais de mélange, même si la description en demande un', async () => {
  const { engine, kaggle } = setup();
  const s = await engine.createSong({ description: "Une chanson sur Hanouka avec quelques mots d'hébreu", mix: '', mixChosen: true });
  assert.equal(s.request.mix, '');
  await engine.tick();
  assert.equal(jobOf(kaggle.pushes[0]).mix, '');
  const mixFor = async (input) => (await engine.createSong({ lyrics: 'La la la', ...input })).request.mix;
  assert.equal(await mixFor({ description: "quelques mots d'hébreu", mix: 'yi', mixChosen: true }), 'yi'); // son choix
  assert.equal(await mixFor({ description: "quelques mots d'hébreu", mix: '', mixChosen: false }), 'he'); // rien choisi
  assert.equal(await mixFor({ description: "quelques mots d'hébreu", mix: '', mixChosen: 'oui' }), 'he'); // valeur invalide
  assert.equal(await mixFor({ description: "quelques mots d'hébreu", mix: 'zz', mixChosen: true }), ''); // langue inconnue
});

test('phrases imposées : l’apostrophe qui marque le ח est gardée, les guillemets retirés', () => {
  assert.deepEqual(clampPhrases("'Hag 'Hanouka saméa'h\n'Hanouka\n’Hana, ma chérie\n'Joyeux anniversaire'\n- Mazal tov\n\"Lé'haïm\""),
    ["'Hag 'Hanouka saméa'h", "'Hanouka", '’Hana, ma chérie', 'Joyeux anniversaire', 'Mazal tov', "Lé'haïm"]);
  assert.deepEqual(clampPhrases(["' Bonjour", "'''", '« Tu es mon soleil »', "Pessa'h"]), ['Bonjour', 'Tu es mon soleil', "Pessa'h"]);
});

test('chanson en hébreu : traduction française gardée avec ses paroles, effacée si les paroles changent', async () => {
  const ctx = setup();
  const { engine } = ctx;
  const s = await engine.createSong({ description: 'Pour maman', language: 'he' });
  assert.equal(s.translation, '');
  await engine.tick();
  await complete(ctx, s.kernel, { meta: { lyrics: '[בית]\nאמא שלי', title: 'Ima', translation: '[Couplet]\nMa maman', translation_kind: 'litterale' } });
  let c = await engine.get(s.id);
  assert.equal(c.status, 'lyrics_ready');
  assert.equal(c.translation, '[Couplet]\nMa maman');
  assert.equal(c.translationKind, 'litterale');
  assert.equal(c.lyricsOptions[0].translation, '[Couplet]\nMa maman');
  // Autres paroles (sans traduction), puis retour à la première version : sa traduction revient.
  await engine.newLyrics(s.id);
  await engine.tick();
  await complete(ctx, s.kernel, { meta: { lyrics: '[בית]\nתודה אמא', title: 'Toda' } });
  c = await engine.get(s.id);
  assert.deepEqual([c.translation, c.translationKind], ['', '']);
  // Traduction littérale écartée : celle d'origine, signalée comme telle (le site la dit « approximative »).
  await engine.newLyrics(s.id);
  await engine.tick();
  await complete(ctx, s.kernel, { meta: { lyrics: '[בית]\nשלום', title: 'Shalom', translation: 'Bonjour', translation_kind: 'origine' } });
  c = await engine.get(s.id);
  assert.deepEqual([c.translation, c.translationKind], ['Bonjour', 'origine']);
  c = await engine.chooseLyrics(s.id, 0);
  assert.equal(c.translation, '[Couplet]\nMa maman');
  assert.equal(c.translationKind, 'litterale');
  // Mêmes paroles : traduction gardée ; paroles modifiées : traduction effacée.
  c = await engine.saveLyrics(s.id, { lyrics: '[בית]\nאמא שלי', title: 'Ima' });
  assert.equal(c.translation, '[Couplet]\nMa maman');
  c = await engine.saveLyrics(s.id, { lyrics: '[בית]\nאמא שלי היקרה' });
  assert.deepEqual([c.translation, c.translationKind], ['', '']);
});


// ---------- paroles synchronisées ----------

const TIMED_LYRICS = '[Couplet]\nLes bougies de Hanouka\nBrillent dans la maison\n\n[Refrain]\nHag saméa\'h, maman\nOn chante ta chanson';
const TIMING = { v: 1, lines: [{ n: 0, t: 8.12, e: 11.5 }, { n: 1, t: 11.6, e: 15 }, { n: 3, t: 21.004, e: 25, i: 1 }], confidence: 0.82 };

// Chanson aux paroles écrites, puis job chanson terminé avec `meta`.
async function songWith(ctx, meta) {
  const { engine, kaggle } = ctx;
  const s = await engine.createSong({ lyrics: TIMED_LYRICS });
  assert.equal(s.lyricsTiming, null);
  await engine.generateSong(s.id);
  await engine.tick();
  assert.equal(jobOf(kaggle.pushes.at(-1)).lyrics, TIMED_LYRICS);
  await complete(ctx, s.kernel, { outputs: { audio: 'chanson.mp3' }, meta: { duration_s: 64, ...meta } });
  return engine.get(s.id);
}

test('horodatages des vers gardés à la fin du job chanson et exposés dans l’état', async () => {
  const ctx = setup();
  const song = await songWith(ctx, { lyrics_timing: TIMING });
  assert.equal(song.status, 'ready');
  assert.deepEqual(song.lyricsTiming, { v: 1, lines: [{ n: 0, t: 8.12, e: 11.5 }, { n: 1, t: 11.6, e: 15 }, { n: 3, t: 21, e: 25 }], confidence: 0.82 });
  const st = await ctx.engine.state();
  assert.deepEqual(st.creations.find((c) => c.id === song.id).lyricsTiming, song.lyricsTiming);
});

test('horodatages absents ou douteux : null, la chanson est prête quand même', async () => {
  for (const lyrics_timing of [undefined, null, { ...TIMING, confidence: 0.4 }, { ...TIMING, lines: [{ n: 1, t: 5, e: 6 }, { n: 0, t: 7, e: 8 }] }, { ...TIMING, lines: [{ n: 0, t: 'x', e: 2 }] }, 'n’importe quoi']) {
    const song = await songWith(setup(), { lyrics_timing });
    assert.equal(song.status, 'ready');
    assert.equal(song.lyricsTiming, null, JSON.stringify(lyrics_timing));
  }
});

test('horodatages effacés quand les paroles changent', async () => {
  const ctx = setup();
  const { engine } = ctx;
  // Chanson aux paroles prêtes portant des horodatages (cas défensif : ils ne doivent jamais survivre à un changement).
  const s = await engine.createSong({ description: 'test' });
  await engine.tick();
  await complete(ctx, s.kernel, { meta: { lyrics: TIMED_LYRICS, title: 'Hanouka' } });
  assert.equal((await engine.get(s.id)).lyrics, TIMED_LYRICS);
  const put = async (extra) => engine.store.put(`c:${s.id}`, { ...(await engine.get(s.id)), lyricsTiming: TIMING, ...extra });

  await put();
  let c = await engine.saveLyrics(s.id, { lyrics: TIMED_LYRICS, title: 'Nouveau titre' }); // mêmes paroles : gardés
  assert.deepEqual(c.lyricsTiming, TIMING);
  c = await engine.saveLyrics(s.id, { lyrics: `${TIMED_LYRICS}\nUn vers de plus` });
  assert.equal(c.lyricsTiming, null);

  await put();
  c = await engine.chooseLyrics(s.id, 0);
  assert.equal(c.lyricsTiming, null);

  await put();
  c = await engine.newLyrics(s.id);
  assert.equal(c.lyricsTiming, null);
  await engine.tick();
  await put({ status: 'lyrics_pending' });
  await complete(ctx, s.kernel, { meta: { lyrics: '[Couplet]\nAutres paroles', title: 'Autre' } });
  c = await engine.get(s.id);
  assert.equal(c.status, 'lyrics_ready');
  assert.equal(c.lyricsTiming, null); // nouvelles paroles proposées

  await put();
  c = await engine.generateSong(s.id);
  assert.equal(c.lyricsTiming, null);
});

test('chanson importée : paroles reconnues et horodatages gardés à la fin du clip', async () => {
  const ctx = setup();
  const { engine, clock } = ctx;
  const song = await engine.importSong({ id: 'imp0000010', title: 'Hanouka', fileName: 'h.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 63.6 });
  assert.equal(song.lyricsTiming, null);
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  const before = (await engine.get(song.id)).updatedAt;
  clock.advance(60);
  const transcribed = 'Les bougies brillent\nDans la maison\n\nHag saméa\'h maman\nOn chante pour toi';
  const timing = { v: 1, lines: [{ n: 0, t: 4, e: 7 }, { n: 1, t: 7.2, e: 10 }, { n: 2, t: 30, e: 33 }, { n: 3, t: 63.9, e: 66 }], confidence: 0.7 };
  await complete(ctx, clip.kernel, { outputs: { video: 'clip.mp4' }, meta: { duration_s: 64, lyrics_transcribed: transcribed, lyrics_timing: timing } });
  const s = await engine.get(song.id);
  assert.equal(s.lyrics, transcribed);
  assert.equal(s.lyricsSource, 'reconnues');
  assert.deepEqual(s.lyricsTiming, { v: 1, lines: [{ n: 0, t: 4, e: 7 }, { n: 1, t: 7.2, e: 10 }, { n: 2, t: 30, e: 33 }, { n: 3, t: 63.9, e: 65 }], confidence: 0.7 });
  assert.ok(s.updatedAt > before, 'la page de la chanson doit se rafraîchir');

  // Deuxième clip : la chanson a déjà ses paroles, rien ne change.
  const clip2 = await engine.createClip(song.id, {});
  await engine.tick();
  await complete(ctx, clip2.kernel, { outputs: { video: 'clip.mp4' }, meta: { duration_s: 64, lyrics_transcribed: 'Autre chose', lyrics_timing: { ...timing, confidence: 0.99 } } });
  const s2 = await engine.get(song.id);
  assert.equal(s2.lyrics, transcribed);
  assert.equal(s2.lyricsTiming.confidence, 0.7);
});

test('chanson importée : paroles reconnues sans horodatage fiable', async () => {
  const ctx = setup();
  const { engine } = ctx;
  const song = await engine.importSong({ id: 'imp0000011', title: 'x', fileName: 'h.mp3', mime: 'audio/mpeg', sizeBytes: 1000, durationS: 60 });
  const clip = await engine.createClip(song.id, {});
  await engine.tick();
  await complete(ctx, clip.kernel, { outputs: { video: 'clip.mp4' }, meta: { duration_s: 60, lyrics_transcribed: 'La la la\nLo lo lo', lyrics_timing: null } });
  const s = await engine.get(song.id);
  assert.equal(s.lyrics, 'La la la\nLo lo lo');
  assert.equal(s.lyricsTiming, null);
});

// ---------- refus de Kaggle faute de place ----------

const capacityError = () => new KaggleError('SaveKernel : Maximum batch GPU session count of 2 reached.', 400);

test('Kaggle plein : la demande attend une machine sans compter d’échec, puis part', async () => {
  const { engine, kaggle, clock } = setup();
  const a = await engine.createSong({ description: 'première' });
  const b = await engine.createSong({ description: 'deuxième' });
  for (let i = 0; i < 10; i++) {
    kaggle.pushErrors.push(i % 2 ? new KaggleError('SaveKernel 429 Too Many Requests', 429) : capacityError());
    const before = kaggle.pushAttempts;
    await engine.tick();
    assert.equal(kaggle.pushAttempts - before, 1, 'on arrête d’essayer les autres demandes à ce passage');
    clock.advance(60);
  }
  assert.equal(kaggle.pushes.length, 0);
  const jobA = await engine.store.get(`j:${(await engine.get(a.id)).jobId}`);
  assert.equal(jobA.status, 'pending');
  assert.equal(jobA.attempts, 0);
  assert.equal(jobA.waitingCapacity, true);
  assert.equal((await engine.get(a.id)).status, 'lyrics_pending');
  assert.equal((await engine.get(a.id)).error, null);
  let st = await engine.state();
  const qa = st.queue.find((q) => q.target === a.id);
  const qb = st.queue.find((q) => q.target === b.id);
  assert.equal(qa.machine, 'waiting');
  assert.equal(qa.waitingCapacity, true);
  assert.equal(qa.status, 'pending');
  assert.equal(qb.machine, null);
  assert.equal(qb.waitingCapacity, false);

  // Une place se libère : les deux partent, l'attente est oubliée.
  await engine.tick();
  assert.equal(kaggle.pushes.length, 2);
  const jobA2 = await engine.store.get(`j:${jobA.id}`);
  assert.equal(jobA2.status, 'running');
  assert.equal(jobA2.waitingCapacity, false);
  st = await engine.state();
  assert.ok(st.queue.every((q) => q.status === 'running' && !q.waitingCapacity));
});

test('Kaggle plein en cours de file : la demande suivante attend, la première tourne', async () => {
  const { engine, kaggle } = setup();
  await engine.createSong({ description: 'première' });
  const b = await engine.createSong({ description: 'deuxième' });
  const realPush = kaggle.push.bind(kaggle);
  let n = 0;
  kaggle.push = async (req) => {
    n += 1;
    if (n === 2) {
      kaggle.pushAttempts += 1;
      throw new KaggleError('SaveKernel : maximum BATCH gpu session COUNT reached', 400);
    }
    return realPush(req);
  };
  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
  const st = await engine.state();
  const qb = st.queue.find((q) => q.target === b.id);
  assert.equal(qb.status, 'pending');
  assert.equal(qb.machine, 'waiting');
  const jobB = await engine.store.get(`j:${qb.jobId}`);
  assert.equal(jobB.attempts, 0);
});

test('autre refus de Kaggle : compté, erreur claire au 4e', async () => {
  const { engine, kaggle } = setup();
  const s = await engine.createSong({ description: 'x' });
  for (let i = 0; i < 4; i++) {
    kaggle.pushErrors.push(new KaggleError('SaveKernel 500 erreur interne', 500));
    await engine.tick();
  }
  const c = await engine.get(s.id);
  assert.equal(c.status, 'error');
  assert.match(c.error, /refusé/);
  const job = await engine.store.get(`j:${c.jobId}`);
  assert.equal(job.attempts, 4);
  assert.equal(job.waitingCapacity, false);
});

test('refus pour capacité puis autre erreur : seule l’autre erreur compte', async () => {
  const { engine, kaggle } = setup();
  const s = await engine.createSong({ description: 'x' });
  kaggle.pushErrors.push(capacityError(), capacityError(), new KaggleError('SaveKernel 500 erreur', 500), capacityError());
  for (let i = 0; i < 4; i++) await engine.tick();
  const job = await engine.store.get(`j:${(await engine.get(s.id)).jobId}`);
  assert.equal(job.status, 'pending');
  assert.equal(job.attempts, 1);
  assert.equal(job.waitingCapacity, true);
  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
});

// ---------- graphie du ח transmise au job chanson ----------

test('graphie du ח : transmise seulement si PRON_HET est réglée et valide', async () => {
  for (const [het, want] of [[undefined, undefined], ['', undefined], ['kh', { het: 'kh' }], ['<script>', undefined]]) {
    const { engine, kaggle } = setup(het === undefined ? {} : { PRON_HET: het });
    const s = await engine.createSong({ lyrics: "'Hag saméa'h", mix: 'he' });
    await engine.generateSong(s.id);
    await engine.tick();
    assert.deepEqual(jobOf(kaggle.pushes[0]).pron, want, String(het));
  }
});

test('suppression pendant le lancement chez Kaggle : job suivi jusqu’au bout, notebook supprimé à la fin de la session', async () => {
  const { engine, kaggle, clock } = setup();
  const s = await engine.createSong({ description: 'Une chanson pour un anniversaire' });
  await engine.store.put('meta:jobsPurgedAt', clock.now()); // pas de resynchronisation quotidienne dans ce test
  kaggle.pushHook = async () => {
    kaggle.pushHook = null;
    await engine.remove(s.id); // la mère supprime pendant SaveKernel
    await engine.state(); // le site se rafraîchit aussitôt
  };
  await engine.tick();
  const job = await engine.store.get(`j:${s.jobId}`);
  assert.equal(job.status, 'running');
  assert.equal(job.stop, true);
  assert.ok((await engine.store.get('meta:active')).includes(job.id), 'le job lancé reste dans l’index');
  assert.deepEqual(kaggle.removed, [], 'notebook gardé tant que la session tourne');
  kaggle.statuses[s.kernel] = { status: 'COMPLETE' };
  for (let i = 0; i < 20 && !kaggle.removed.length; i++) {
    clock.advance(60);
    await engine.tick();
  }
  assert.deepEqual(kaggle.removed, [s.kernel], 'notebook supprimé peu après la fin de la session, pas au bout de 14 h');
  assert.notEqual((await engine.store.get(`j:${job.id}`)).status, 'running');
});

test('création supprimée pendant le lancement du job précédent : son job n’est jamais lancé', async () => {
  const { engine, kaggle } = setup();
  const a = await engine.createSong({ description: 'Première chanson' });
  const b = await engine.createSong({ description: 'Deuxième chanson' });
  kaggle.pushHook = async () => {
    kaggle.pushHook = null;
    await engine.remove(b.id);
  };
  await engine.tick();
  assert.deepEqual(kaggle.pushes.map((p) => p.slug), [a.kernel]);
});

test('statut final périmé puis vraie session : le délai de lecture de result.json repart de la vraie fin', async () => {
  const { engine, kaggle, clock } = setup();
  const s = await engine.createSong({ lyrics: 'la la\nlo lo' });
  kaggle.versions[s.kernel] = 1; // version 1 = paroles, déjà finie
  await engine.generateSong(s.id);
  await engine.tick(); // lancement de la version 2
  kaggle.statuses[s.kernel] = { status: 'COMPLETE' }; // statut de la version 1, encore renvoyé par Kaggle
  clock.advance(70);
  await engine.tick();
  clock.advance(60);
  await engine.tick();
  kaggle.statuses[s.kernel] = { status: 'RUNNING' };
  for (let i = 0; i < 12; i++) {
    clock.advance(60);
    await engine.tick();
  }
  kaggle.statuses[s.kernel] = { status: 'COMPLETE' };
  clock.advance(60);
  await engine.tick(); // result.json pas encore listé
  assert.notEqual((await engine.get(s.id)).status, 'error');
  kaggle.results[`${s.kernel}/2`] = { ok: true, outputs: { audio: 'chanson.mp3' }, meta: { duration_s: 60 } };
  clock.advance(120);
  await engine.tick();
  assert.equal((await engine.get(s.id)).status, 'ready');
});

test('index des jobs actifs resynchronisé : un job en attente absent de l’index finit par être lancé', async () => {
  const { engine, kaggle, clock } = setup();
  const s = await engine.createSong({ description: 'Une chanson' });
  await engine.store.put('meta:active', []); // job écrit hors de l'index (autre version du Worker)
  await engine.tick();
  assert.equal(kaggle.pushes.length, 0);
  clock.advance(25 * 3600);
  await engine.tick(); // purge quotidienne : l'index est resynchronisé
  await engine.tick();
  assert.deepEqual(kaggle.pushes.map((p) => p.slug), [s.kernel]);
});

test('attente dans la file de Kaggle : ni « en retard » ni comptée dans la durée apprise', async () => {
  const { engine, kaggle, clock } = setup();
  const s = await engine.createSong({ lyrics: 'la la\nlo lo', duration: 'standard' });
  await engine.generateSong(s.id);
  await engine.tick(); // lancé chez Kaggle
  kaggle.statuses[s.kernel] = { status: 'QUEUED' }; // pas de machine libre
  clock.advance(60);
  await engine.tick();
  let q0 = (await engine.state()).queue.find((j) => j.target === s.id);
  assert.equal(q0.waitingCapacity, false, 'juste après le lancement : démarrage normal, compte à rebours affiché');
  for (let i = 0; i < 179; i++) {
    clock.advance(60);
    await engine.tick();
  }
  let q = (await engine.state()).queue.find((j) => j.target === s.id);
  assert.equal(q.machine, 'waiting');
  assert.equal(q.late, false, '3 h dans la file de Kaggle : pas « en retard »');
  assert.equal(q.waitingCapacity, true, 'file de Kaggle : « en attente d’une machine », sans compte à rebours');
  assert.equal(q.remainingSeconds, q.totalSeconds);
  kaggle.statuses[s.kernel] = { status: 'RUNNING' };
  for (let i = 0; i < 10; i++) {
    clock.advance(60);
    await engine.tick();
  }
  q = (await engine.state()).queue.find((j) => j.target === s.id);
  assert.equal(q.waitingCapacity, false);
  assert.ok(q.remainingSeconds < q.totalSeconds && q.remainingSeconds > 60, `reste ${q.remainingSeconds} s sur ${q.totalSeconds}`);
  kaggle.statuses[s.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${s.kernel}/1`] = { ok: true, outputs: { audio: 'chanson.mp3' }, meta: { duration_s: 180 } };
  clock.advance(60);
  await engine.tick();
  assert.equal((await engine.get(s.id)).status, 'ready');
  const learned = (await engine.state()).estimates['song:standard'];
  assert.ok(learned < 900, `durée apprise ${learned} s : la file de Kaggle (3 h) n'y est pas`);
});

test('paroles sur CPU (LYRICS_CPU) : session sans GPU, poids GGUF, file à part, estimation à part', async () => {
  const { engine, kaggle, clock } = setup({ MAX_RUNNING: '1', WEIGHTS_LYRICS: 'vocalia-poids-paroles', WEIGHTS_LYRICS_CPU: 'vocalia-poids-paroles-gguf' });
  const onGpuSong = await engine.createSong({ description: 'Pour Lucie' }); // demandée avant le réglage : reste sur GPU
  engine.env.LYRICS_CPU = '1';
  const cpuSong = await engine.createSong({ description: 'Pour Paul' });
  const state0 = await engine.state();
  const q = (id) => state0.queue.find((e) => e.target === id);
  assert.equal(q(cpuSong.id).totalSeconds, DEFAULT_ESTIMATES['lyrics:cpu']);
  assert.equal(q(cpuSong.id).remainingSeconds, DEFAULT_ESTIMATES['lyrics:cpu'] + 60); // rien devant dans sa file
  assert.equal(q(onGpuSong.id).totalSeconds, DEFAULT_ESTIMATES.lyrics);
  assert.equal(state0.lyricsEstimate, DEFAULT_ESTIMATES['lyrics:cpu']); // formulaire : la file que prendront les paroles

  // Toutes les sessions GPU prises : la demande GPU attend, la demande CPU part quand même.
  kaggle.pushErrors = [new Error('SaveKernel : Maximum batch GPU session count of 2 reached')];
  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
  const cp = kaggle.pushes[0];
  assert.equal(cp.slug, cpuSong.kernel);
  assert.equal(cp.gpu, false);
  assert.deepEqual(cp.kernelSources, ['vocalia-poids-paroles-gguf']);
  assert.equal(cp.timeoutSeconds, 3000);
  assert.equal(jobOf(cp).engine, 'ministral-cpu');
  const waiting = (await engine.state()).queue.find((e) => e.target === onGpuSong.id);
  assert.equal(waiting.waitingCapacity, true);

  // MAX_RUNNING = 1 : la session CPU en cours ne prend pas la place GPU.
  await engine.tick();
  assert.equal(kaggle.pushes.length, 2);
  const gp = kaggle.pushes[1];
  assert.equal(gp.slug, onGpuSong.kernel);
  assert.equal(gp.gpu, true);
  assert.deepEqual(gp.kernelSources, ['vocalia-poids-paroles']);
  assert.equal(jobOf(gp).engine, undefined);

  // Durée apprise sous sa propre clé.
  clock.advance(500);
  kaggle.statuses[cpuSong.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${cpuSong.kernel}/1`] = { ok: true, meta: { lyrics: '[Couplet]\nPaul', title: 'Paul' }, timings: {} };
  await engine.tick();
  assert.equal((await engine.get(cpuSong.id)).status, 'lyrics_ready');
  const est = await engine.estimates();
  assert.notEqual(est['lyrics:cpu'], DEFAULT_ESTIMATES['lyrics:cpu']);
  assert.equal(est.lyrics, DEFAULT_ESTIMATES.lyrics);
});

test('paroles entièrement en hébreu sur CPU : Gemma 4 et son cache (D22), le reste sur Ministral', async () => {
  const env = { LYRICS_CPU: '1', MAX_RUNNING_CPU: '4', WEIGHTS_LYRICS_CPU: 'vocalia-poids-paroles-gguf', WEIGHTS_LYRICS_CPU_HE: 'vocalia-poids-paroles-gemma4' };
  const { engine, kaggle, clock } = setup(env);
  const before = await engine.createSong({ description: 'Pour Rivka', language: 'he' }); // réglage absent : Ministral
  engine.env.LYRICS_CPU_HE_ENGINE = 'gemma4-cpu';
  const he = await engine.createSong({ description: 'Pour Rivka', language: 'he' });
  const mix = await engine.createSong({ description: 'Hanouka', language: 'fr', mix: 'he' }); // français + quelques mots
  const fr = await engine.createSong({ description: 'Pour Paul' });
  const state0 = await engine.state();
  assert.equal(state0.lyricsEstimate, DEFAULT_ESTIMATES['lyrics:cpu']);
  assert.equal(state0.lyricsEstimates.he, DEFAULT_ESTIMATES['lyrics:cpu:he']);
  assert.equal(state0.queue.find((e) => e.target === he.id).totalSeconds, DEFAULT_ESTIMATES['lyrics:cpu:he']);
  assert.equal(state0.queue.find((e) => e.target === fr.id).totalSeconds, DEFAULT_ESTIMATES['lyrics:cpu']);
  for (let i = 0; i < 4; i++) await engine.tick();
  const push = (c) => kaggle.pushes.find((p) => p.slug === c.kernel);
  assert.equal(jobOf(push(before)).engine, 'ministral-cpu');
  assert.deepEqual(push(before).kernelSources, ['vocalia-poids-paroles-gguf']);
  assert.equal(jobOf(push(he)).engine, 'gemma4-cpu');
  assert.equal(jobOf(push(he)).language, 'he');
  assert.deepEqual(push(he).kernelSources, ['vocalia-poids-paroles-gemma4']);
  assert.equal(push(he).gpu, false);
  assert.equal(push(he).timeoutSeconds, 3000);
  assert.equal(jobOf(push(mix)).engine, 'ministral-cpu');
  assert.equal(jobOf(push(fr)).engine, 'ministral-cpu');

  // Durée apprise sous sa propre clé : les paroles en français gardent la leur.
  clock.advance(700);
  kaggle.statuses[he.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${he.kernel}/1`] = { ok: true, meta: { lyrics: '[Verse 1]\nרבקה', title: 'רבקה', translation: 'Rivka' }, timings: {} };
  await engine.tick();
  assert.equal((await engine.get(he.id)).status, 'lyrics_ready');
  const est = await engine.estimates();
  assert.notEqual(est['lyrics:cpu:he'], DEFAULT_ESTIMATES['lyrics:cpu:he']);
  assert.equal(est['lyrics:cpu'], DEFAULT_ESTIMATES['lyrics:cpu']);

  // Nom de moteur inconnu : Ministral (le notebook prendrait sinon le moteur GPU).
  engine.env.LYRICS_CPU_HE_ENGINE = 'gemma5-cpu';
  assert.equal(engine.cpuLyricsEngine('he'), 'ministral-cpu');
  // Paroles sur GPU : pas de moteur CPU, estimation des paroles sur GPU pour toutes les langues.
  engine.env.LYRICS_CPU = '0';
  engine.env.LYRICS_CPU_HE_ENGINE = 'gemma4-cpu';
  assert.equal((await engine.state()).lyricsEstimates.he, DEFAULT_ESTIMATES.lyrics);
});

test('chanson sur CPU plus longue que prévu : seconde candidate annoncée, pas de retard dû à l\'affluence', async () => {
  const { engine, kaggle, clock } = setup({ MAX_RUNNING: '1', SONG_CPU: 'courte' });
  const cpuSong = await engine.createSong({ lyrics: 'Courte\nLa la', duration: 'courte' });
  const gpuSong = await engine.createSong({ lyrics: 'Longue\nLa la la', duration: 'standard' });
  await engine.generateSong(cpuSong.id);
  await engine.generateSong(gpuSong.id);
  await engine.tick(); // les deux partent (CPU et GPU)
  await engine.tick();
  clock.advance(300); // délai de grâce passé : Kaggle les dit en cours, le temps compte depuis ce démarrage
  await engine.tick();
  const q = async (id) => (await engine.state()).queue.find((e) => e.target === id);
  const T = DEFAULT_ESTIMATES['song:courte:cpu'];
  const G = DEFAULT_ESTIMATES['song:standard'];
  let c = await q(cpuSong.id);
  assert.equal(c.status, 'running');
  assert.equal(c.cpu, true);
  assert.equal(c.second, false);
  assert.equal(c.totalSeconds, T);
  assert.equal((await q(gpuSong.id)).cpu, false);
  // Un peu après l'estimation (moyenne apprise) : encore une seule candidate, un peu plus lente ; ni seconde
  // candidate ni retard, plancher d'une minute (revue du 2026-12-06).
  clock.advance(Math.round(1.05 * T) - 60);
  c = await q(cpuSong.id);
  assert.deepEqual([c.second, c.late, c.totalSeconds, c.remainingSeconds], [false, false, T, 60]);
  // Passé 1,15 de l'estimation : la seconde candidate est comptée, la demande n'est pas en retard. La durée prévue
  // (totalSeconds, barre du site) suit, pour que la barre ne retombe pas à 40 % (revue du 2026-12-06).
  clock.advance(Math.round(0.15 * T));
  const el = Math.round(1.05 * T) - 60 + Math.round(0.15 * T) + 60; // 60 : démarrage compté dans l'estimation
  c = await q(cpuSong.id);
  assert.equal(c.late, false);
  assert.equal(c.second, true);
  assert.equal(c.totalSeconds, Math.round(1.6 * T));
  assert.equal(c.remainingSeconds, Math.round(1.6 * T - el));
  assert.equal((await q(gpuSong.id)).second, false);
  // Au-delà de 1,6 × 1,15 de l'estimation : en retard, comme une chanson sur GPU au-delà de 1,15.
  clock.advance(Math.round(T * 0.7));
  c = await q(cpuSong.id);
  assert.equal(c.late, true);
  assert.equal(c.remainingSeconds, 300);
  assert.equal((await q(gpuSong.id)).late, (el + Math.round(T * 0.7)) > G * 1.15);
});

test('seconde candidate sur CPU : la chanson en file derrière attend aussi, l\'estimation apprise reste d\'une candidate', async () => {
  // MAX_RUNNING_CPU = 2 et LYRICS_CPU = 1 : une seule place pour les chansons sur CPU (revue du 2026-12-06).
  const { engine, kaggle, clock } = setup({ SONG_CPU: 'courte', LYRICS_CPU: '1', MAX_RUNNING_CPU: '2' });
  const a = await engine.createSong({ lyrics: 'Courte\nLa la', duration: 'courte' });
  const b = await engine.createSong({ lyrics: 'Autre\nLa la', duration: 'courte' });
  await engine.generateSong(a.id);
  await engine.generateSong(b.id);
  await engine.tick();
  await engine.tick();
  clock.advance(300);
  await engine.tick();
  const T = DEFAULT_ESTIMATES['song:courte:cpu'];
  clock.advance(Math.round(1.2 * T));
  const st = await engine.state();
  const qa = st.queue.find((e) => e.target === a.id);
  const qb = st.queue.find((e) => e.target === b.id);
  assert.equal(qa.status, 'running');
  assert.equal(qb.status, 'pending');
  assert.equal(qa.second, true);
  // B part quand A finit (seconde candidate comprise), puis prend T : plus de « prête 15 min après A ».
  assert.equal(qb.remainingSeconds, qa.remainingSeconds + T + 60);
  // A finit avec 2 candidates, en ~1,6 T : ramenée à une candidate, l'estimation apprise reste T.
  clock.advance(Math.round(1.6 * T) - Math.round(1.2 * T) - 60); // fin à 1,6 T du démarrage (60 s de démarrage comptées)
  kaggle.statuses[a.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${a.kernel}/1`] = { ok: true, outputs: { audio: 'chanson.mp3' }, meta: { duration_s: 60 },
    qa: { candidates: [{ verdict: { pass: false } }, { verdict: { pass: true }, intelligibility: { recall: 0.8 } }], chosen: 1 } };
  await engine.tick();
  assert.equal((await engine.get(a.id)).status, 'ready');
  assert.equal((await engine.get(a.id)).qa.candidates, 2);
  const learned = (await engine.estimates())['song:courte:cpu'];
  assert.ok(Math.abs(learned - T) <= 0.03 * T, `appris ${learned} s pour T = ${T} s`);
});

test('chanson sur CPU : seconde candidate abandonnée non apprise ; chanson standard, rapport de sa propre durée', async () => {
  const { engine, kaggle, clock } = setup({ SONG_CPU: 'courte,standard', LYRICS_CPU: '1', MAX_RUNNING_CPU: '3' });
  const a = await engine.createSong({ lyrics: 'Courte\nLa la', duration: 'courte' });
  const b = await engine.createSong({ lyrics: 'Longue\nLa la la', duration: 'standard' });
  await engine.generateSong(a.id);
  await engine.generateSong(b.id);
  await engine.tick();
  await engine.tick();
  clock.advance(300);
  await engine.tick();
  const T = DEFAULT_ESTIMATES['song:courte:cpu'];
  const S = DEFAULT_ESTIMATES['song:standard:cpu'];
  // Standard passée 1,15 de son estimation : seconde candidate comptée avec le rapport d'une chanson de 3 min.
  clock.advance(Math.round(1.2 * S));
  const qb = (await engine.state()).queue.find((e) => e.target === b.id);
  assert.equal(qb.status, 'running');
  assert.deepEqual([qb.second, qb.late, qb.totalSeconds], [true, false, Math.round(1.85 * S)]);
  // A : seconde candidate tentée puis impossible (GenerationFailed) ; une seule candidate rapportée. Sa durée
  // n'est ni celle d'une candidate ni celle de deux : l'estimation ne bouge pas.
  kaggle.statuses[a.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${a.kernel}/1`] = { ok: true, outputs: { audio: 'chanson.mp3' },
    meta: { duration_s: 60, batches: { calls: 2, stopped: 'GenerationFailed: x' } },
    qa: { candidates: [{ verdict: { pass: false } }], chosen: 0 } };
  await engine.tick();
  assert.equal((await engine.get(a.id)).status, 'ready');
  assert.equal((await engine.estimates())['song:courte:cpu'], T);
  // B finit avec 2 candidates en 1,85 S : ramenée à une candidate, l'estimation apprise reste S.
  clock.advance(Math.round(1.85 * S) - Math.round(1.2 * S) - 60);
  kaggle.statuses[b.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${b.kernel}/1`] = { ok: true, outputs: { audio: 'chanson.mp3' }, meta: { duration_s: 180 },
    qa: { candidates: [{ verdict: { pass: false } }, { verdict: { pass: true } }], chosen: 1 } };
  await engine.tick();
  const learned = (await engine.estimates())['song:standard:cpu'];
  assert.ok(Math.abs(learned - S) <= 0.03 * S, `appris ${learned} s pour S = ${S} s`);
});

test('musique sur CPU (SONG_CPU) : durées listées seulement, mêmes poids, file et estimation à part', async () => {
  const { engine, kaggle, clock } = setup({ MAX_RUNNING: '1', SONG_CPU: ' courte ' });
  const st0 = await engine.state();
  assert.deepEqual(st0.songEstimates, { courte: DEFAULT_ESTIMATES['song:courte:cpu'], standard: DEFAULT_ESTIMATES['song:standard'] });
  const gpuSong = await engine.createSong({ lyrics: 'Longue\nLa la la', duration: 'standard' });
  const cpuSong = await engine.createSong({ lyrics: 'Courte\nLa la', duration: 'courte' });
  await engine.generateSong(gpuSong.id);
  await engine.generateSong(cpuSong.id);
  const q = (st, id) => st.queue.find((e) => e.target === id);
  const st1 = await engine.state();
  assert.equal(q(st1, cpuSong.id).totalSeconds, DEFAULT_ESTIMATES['song:courte:cpu']);
  assert.equal(q(st1, cpuSong.id).remainingSeconds, DEFAULT_ESTIMATES['song:courte:cpu'] + 60); // rien devant sur CPU
  assert.equal(q(st1, gpuSong.id).totalSeconds, DEFAULT_ESTIMATES['song:standard']);

  // GPU plein : la chanson courte part quand même, sur CPU, avec les poids d'ACE-Step et un délai de 3 h.
  kaggle.pushErrors = [new Error('SaveKernel : Maximum batch GPU session count of 2 reached')];
  await engine.tick();
  assert.equal(kaggle.pushes.length, 1);
  const cp = kaggle.pushes[0];
  assert.equal(cp.slug, cpuSong.kernel);
  assert.equal(cp.gpu, false);
  assert.deepEqual(cp.kernelSources, ['vocalia-poids-chanson']);
  assert.equal(cp.timeoutSeconds, 3 * 3600);
  assert.equal(jobOf(cp).type, 'song');
  assert.equal(jobOf(cp).engine, undefined); // le notebook voit seul qu'il n'a pas de GPU
  await engine.tick(); // la session CPU ne prend pas la place GPU
  assert.equal(kaggle.pushes.length, 2);
  assert.equal(kaggle.pushes[1].gpu, true);

  // Durée apprise sous sa propre clé.
  clock.advance(1500);
  kaggle.statuses[cpuSong.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${cpuSong.kernel}/1`] = { ok: true, outputs: { audio: 'chanson.mp3', size_bytes: 1234 }, meta: { duration_s: 60.5 }, qa: { candidates: [{ verdict: { pass: true }, intelligibility: { recall: 0.6 }, signal: { duration_s: 60.5 } }], chosen: 0 } };
  await engine.tick();
  assert.equal((await engine.get(cpuSong.id)).status, 'ready');
  const est = await engine.estimates();
  assert.notEqual(est['song:courte:cpu'], DEFAULT_ESTIMATES['song:courte:cpu']);
  assert.equal(est['song:courte'], DEFAULT_ESTIMATES['song:courte']);
  assert.equal((await engine.state()).songEstimates.courte, est['song:courte:cpu']);

  // Autre LM pour les chansons sur CPU (SONG_CPU_LM) : paramètre du notebook et poids en plus ; jamais sur GPU.
  engine.env.SONG_CPU_LM = 'acestep-5Hz-lm-0.6B';
  engine.env.WEIGHTS_SONG_CPU_LM = 'vocalia-poids-chanson-lm06';
  engine.env.MAX_RUNNING = '2';
  const lmSong = await engine.createSong({ lyrics: 'Petit\nLa la', duration: 'courte' });
  const lmGpu = await engine.createSong({ lyrics: 'Grand\nLa la la', duration: 'standard' });
  await engine.generateSong(lmSong.id);
  await engine.generateSong(lmGpu.id);
  await engine.tick();
  const lp = kaggle.pushes.find((p) => p.slug === lmSong.kernel);
  assert.equal(lp.gpu, false);
  assert.equal(jobOf(lp).lm_model, 'acestep-5Hz-lm-0.6B');
  assert.deepEqual(lp.kernelSources, ['vocalia-poids-chanson', 'vocalia-poids-chanson-lm06']);
  const gp = kaggle.pushes.find((p) => p.slug === lmGpu.kernel);
  assert.equal(gp.gpu, true);
  assert.equal(jobOf(gp).lm_model, undefined);
  assert.deepEqual(gp.kernelSources, ['vocalia-poids-chanson']);
  engine.env.SONG_CPU_LM = '';

  // Réglage retiré : les nouvelles demandes repartent sur GPU.
  engine.env.SONG_CPU = '';
  assert.deepEqual((await engine.state()).songEstimates, { courte: DEFAULT_ESTIMATES['song:courte'], standard: DEFAULT_ESTIMATES['song:standard'] });
});

test('chansons sur CPU : une place CPU toujours gardée pour les paroles, attente annoncée honnêtement', async () => {
  const { engine, kaggle, clock } = setup({ SONG_CPU: 'courte,standard', LYRICS_CPU: '1', MAX_RUNNING_CPU: '2' });
  assert.deepEqual(engine.capacity(), { gpu: 2, cpu: 2, songCpu: 1 });
  const s1 = await engine.createSong({ lyrics: 'Une\nLa la', duration: 'courte' });
  const s2 = await engine.createSong({ lyrics: 'Deux\nLa la', duration: 'courte' });
  await engine.generateSong(s1.id);
  await engine.generateSong(s2.id);
  const l1 = await engine.createSong({ description: 'Pour Paul' }); // paroles sur CPU
  await engine.tick();
  assert.deepEqual(kaggle.pushes.map((p) => [p.slug, p.gpu]), [[s1.kernel, false], [l1.kernel, false]]); // s2 attend
  const total = DEFAULT_ESTIMATES['song:courte:cpu'];
  let q = (await engine.state()).queue.find((e) => e.target === s2.id);
  assert.equal(q.remainingSeconds, total + total + 60); // fin de s1 (pas encore démarrée), puis la sienne
  clock.advance(600);
  kaggle.statuses[s1.kernel] = { status: 'RUNNING' };
  await engine.tick();
  q = (await engine.state()).queue.find((e) => e.target === s2.id);
  assert.ok(q.remainingSeconds < 2 * total + 60, 'le compte à rebours avance avec s1');

  // Une deuxième demande de paroles, file CPU pleine (une chanson, des paroles) : attend la plus courte des deux.
  const l2 = await engine.createSong({ description: 'Pour Léa' });
  await engine.tick();
  assert.equal(kaggle.pushes.length, 2);
  q = (await engine.state()).queue.find((e) => e.target === l2.id);
  assert.ok(q.remainingSeconds > DEFAULT_ESTIMATES['lyrics:cpu'] + 60, 'attente d’une place comptée');
  assert.ok(q.remainingSeconds <= DEFAULT_ESTIMATES['lyrics:cpu'] * 2 + 60);

  // Les paroles finissent : l2 part, s2 attend toujours la place des chansons.
  kaggle.statuses[l1.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${l1.kernel}/1`] = { ok: true, meta: { lyrics: '[Couplet]\nPaul', title: 'Paul' }, timings: {} };
  await engine.tick();
  assert.deepEqual(kaggle.pushes.slice(2).map((p) => p.slug), [l2.kernel]);
  // s1 finit : s2 part.
  kaggle.statuses[s1.kernel] = { status: 'COMPLETE' };
  kaggle.results[`${s1.kernel}/1`] = { ok: true, outputs: { audio: 'chanson.mp3', size_bytes: 9 }, meta: { duration_s: 60 }, qa: { candidates: [{ verdict: { pass: true }, signal: { duration_s: 60 } }], chosen: 0 } };
  await engine.tick();
  assert.deepEqual(kaggle.pushes.slice(3).map((p) => [p.slug, p.gpu]), [[s2.kernel, false]]);
});

test('places des chansons sur CPU : réglage, bornes, paroles sur GPU', () => {
  const cap = (env) => setup(env).engine.capacity();
  assert.equal(cap({ LYRICS_CPU: '1', MAX_RUNNING_CPU: '3' }).songCpu, 2);
  assert.equal(cap({ LYRICS_CPU: '1', MAX_RUNNING_CPU: '1' }).songCpu, 1); // jamais aucune place : chanson jamais bloquée
  assert.equal(cap({ LYRICS_CPU: '0', MAX_RUNNING_CPU: '2' }).songCpu, 2); // paroles sur GPU : toute la file
  assert.equal(cap({ LYRICS_CPU: '1', MAX_RUNNING_CPU: '3', MAX_RUNNING_SONG_CPU: '9' }).songCpu, 3);
  assert.equal(cap({ MAX_RUNNING_CPU: '0' }).songCpu, 0);
  assert.equal(cap({ MAX_RUNNING_CPU: 'x' }).cpu, 2);
});

test('détection « plus de place » : sessions GPU et CPU', () => {
  assert.ok(isCapacityError(new Error('Maximum batch GPU session count of 2 reached')));
  assert.ok(isCapacityError(new Error('Maximum batch CPU session count of 5 reached')));
  assert.ok(isCapacityError(new Error('maximum batch session count reached')));
  assert.ok(!isCapacityError(new Error('Notebook not found')));
});

test('échec de lancement : seule sa file attend le passage suivant', async () => {
  const { engine, kaggle } = setup({ WEIGHTS_LYRICS_CPU: 'vocalia-poids-paroles-gguf', MAX_RUNNING_CPU: '4' });
  const gpuSong = await engine.createSong({ description: 'Pour Lucie' });
  engine.env.LYRICS_CPU = '1';
  const cpuSong = await engine.createSong({ description: 'Pour Paul' });
  const cpuSong2 = await engine.createSong({ description: 'Pour Léa' });
  kaggle.pushErrors = [new KaggleError('SaveKernel 400 Data source not found', 400)]; // paroles GPU refusées
  await engine.tick();
  assert.deepEqual(kaggle.pushes.map((p) => p.slug), [cpuSong.kernel, cpuSong2.kernel]); // la file CPU part quand même
  assert.equal(kaggle.pushAttempts, 3);
  // Panne côté CPU : un seul essai consommé par passage dans cette file, la file GPU repart.
  const cpuSong3 = await engine.createSong({ description: 'Pour Max' });
  const cpuSong4 = await engine.createSong({ description: 'Pour Zoé' });
  kaggle.pushErrors = [];
  const push = kaggle.push.bind(kaggle);
  kaggle.push = async (req) => {
    if (req.gpu === false) { kaggle.pushAttempts += 1; throw new KaggleError('SaveKernel 500', 500); }
    return push(req);
  };
  await engine.tick();
  assert.ok(kaggle.pushes.some((p) => p.slug === gpuSong.kernel)); // relancée malgré la panne CPU
  const tried = await Promise.all([cpuSong3, cpuSong4].map(async (s) => (await engine.store.get(`j:${(await engine.get(s.id)).jobId}`)).attempts));
  assert.deepEqual(tried, [1, 0]);
});
