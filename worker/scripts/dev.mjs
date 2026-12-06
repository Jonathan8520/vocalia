// Prévisualisation locale du site avec le vrai code du Worker et un faux Kaggle (aucun GPU, aucun secret).
//   cd worker && npm run dev        puis ouvrir http://localhost:8080  (mot de passe : vocalia)
// Les jobs « se terminent » au bout de DEV_DELAY secondes (8 par défaut) avec des résultats fictifs.
// Mots-clés dans la description pour essayer les cas particuliers :
//   « erreur »      le notebook échoue (pour un clip : une nouvelle tentative automatique, puis l'erreur) ;
//   « occupé »      Kaggle refuse d'abord le lancement faute de machine libre (« En attente d'une machine ») ;
//   « sans synchro » la chanson arrive sans horodatage des vers (paroles fixes) ;
//   « deux versions » la première musique échoue aux contrôles : le notebook en compose une seconde ;
//   « partiel »     (description du clip) la première session d'animation finit avec une sortie partielle
//                   (ok: true, partial: true) : le Worker lance seul un notebook de suite qui reprend ;
//   « coupure »     (description du clip) la première session d'animation finit en ERROR avec un result.json
//                   partiel : la suite récupère l'état par le relais signé /api/media/<id>/part ;
//   « toujours partiel » (description du clip) l'animation et ses deux suites automatiques restent partielles :
//                   le clip passe en erreur (« ce qui est déjà fait sera gardé ») ; « Réessayer » le termine ;
//   « sans sous-titres » (description du clip) le karaoké n'a pas pu être calé : clip sans sous-titres, une seule
//                   version à télécharger (le site affiche un message doux) ;
//   « tuée »        (description du clip) la première session d'animation est tuée par Kaggle (ERROR) avec
//                   seulement le result.json intermédiaire de clip.py (ok: false, error: null, sans partial) :
//                   le Worker relance seul la phase 2, une fois.
// Clips : deux notebooks (images clés, puis animation) qui envoient leur avancement au Worker par progress_url,
// avec le même corps que kaggle/pipeline/clip.py (phase, step, done, total, rate_s, eta_s ; aucune heure de fin
// pendant la phase 1 ni pendant le montage ; pas d'identifiant de session Kaggle : l'arrêt après suppression passe
// par la réponse {stop: true}) ; les fichiers de sortie passent par le vrai relais du Worker.
// Chansons : le notebook envoie aussi son avancement (song.py : musique, contrôles de chaque version, paroles
// synchronisées, MP3) ; {"stop": true} en réponse (chanson supprimée) l'arrête au début de l'étape suivante.
// Variables : PORT (8080), DEV_DELAY (8 s ; 16 s par session de clip), CLIPS_READY (1), CLIP_PHASES (2),
// DEV_QUOTA_USED (heures déjà utilisées sur 30, 7.5 par défaut ; 27 fait attendre un clip la remise à zéro).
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
const CLIP_DELAY = DELAY * 2; // durée d'une session de clip simulée
const QUOTA_USED = parseFloat(process.env.DEV_QUOTA_USED || '7.5');
const FAKE_HOST = 'kaggle-simule.invalid'; // adresses des fichiers de sortie simulés (jamais résolues)
const KEYS = 12; // images clés de la phase 1 (le site en montre 6, puis les autres sur demande)
const SHOTS = 12; // plans animés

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

// Samedi 00:00 UTC suivant (remise à zéro du quota hebdomadaire).
function nextSaturday() {
  const d = new Date();
  d.setUTCHours(0, 0, 0, 0);
  d.setUTCDate(d.getUTCDate() + ((6 - d.getUTCDay() + 7) % 7 || 7));
  return d.toISOString();
}
const range = (a, b) => Array.from({ length: Math.max(0, b - a) }, (_, i) => a + i);
const keyName = (i) => `clip/cles/cle_${String(i).padStart(3, '0')}.png`;

// Faux Kaggle : chaque push « tourne » DELAY ms (CLIP_DELAY pour un clip) puis renvoie un résultat plausible.
class FakeKaggle {
  constructor(clock) {
    this.clock = clock;
    this.runs = new Map(); // dernière version de chaque notebook
    this.history = new Map(); // "<slug>/<version>" -> run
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
    const run = { slug: req.slug, version, job, at: Date.now(), sources: req.kernelSources || [], timeout: req.timeoutSeconds };
    this.runs.set(req.slug, run);
    this.history.set(`${req.slug}/${version}`, run);
    const what = job.type === 'clip' ? `clip${job.phase ? ` phase ${job.phase}` : ''}${job.resume ? ' (suite)' : ''}` : job.type;
    console.log(`[kaggle simulé] ${req.slug} v${version} (${what}) sources : ${run.sources.join(', ') || 'aucune'}`);
    if (job.type === 'clip' && job.progress_url) this.notebook(run);
    if (job.type === 'song' && job.progress_url) this.songNotebook(run);
    return { version };
  }

  // Ce que ferait le notebook d'une chanson (song.py, common.Progress) : début de chaque étape envoyé au Worker,
  // arrêt au début de l'étape suivante si la réponse est {"stop": true}.
  songNotebook(run) {
    const { job } = run;
    const steps = [['musique', 1, 2], ['controles', 1, 2]];
    if (/deux versions/i.test(job.description || '')) steps.push(['musique', 2, 2], ['controles', 2, 2]);
    steps.push(['synchro'], ['encodage']);
    const post = async (i) => {
      if (run.stoppedAt || run.canceled) return;
      const [step, done, total] = steps[i];
      const body = done ? { step, done, total } : { step };
      try {
        const res = await realFetch(job.progress_url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
        const r = await res.json().catch(() => ({}));
        if (r.stop) {
          run.stoppedAt = Date.now();
          run.stoppedStep = step;
          console.log(`[kaggle simulé] ${run.slug} arrêt demandé par le Worker, avant l'étape ${step}`);
        }
      } catch (e) {
        console.log(`[kaggle simulé] ${run.slug} avancement : ${e.message}`);
      }
    };
    for (let i = 0; i < steps.length; i++) setTimeout(() => post(i), 300 + ((DELAY - 600) * i) / steps.length);
  }

  // Ce que ferait le notebook d'un clip : reprise par le relais signé si besoin, puis avancement envoyé au Worker
  // (progress_url) ; {"stop": true} en réponse l'arrête entre deux plans.
  notebook(run) {
    const { job } = run;
    run.total = job.phase === 1 ? KEYS : SHOTS;
    run.firstDone = job.resume ? 3 : 0; // une suite repart des plans déjà faits
    // Étape de chacun des 6 envois (même ordre que clip.py ; l'animation occupe l'essentiel de la phase 2).
    const steps = job.phase === 1 ? ['demarrage', 'analyse', 'storyboard', 'images', 'images', 'images']
      : job.phase === 2 ? ['demarrage', 'animation', 'animation', 'animation', 'montage', 'controles']
        : ['demarrage', 'analyse', 'images', 'animation', 'montage', 'controles'];
    const fetchPart = async (what, ref, file) => {
      if (!ref || !ref.url) return;
      const mounted = run.sources.includes(ref.kernel);
      const res = await realFetch(`${ref.url}&f=${encodeURIComponent(file)}`);
      const body = Buffer.from(await res.arrayBuffer());
      console.log(`[kaggle simulé] ${run.slug} ${what} (${ref.kernel} v${ref.version}, ${mounted ? 'monté' : 'non monté'}) : relais ${res.status}, ${body.length} octets`);
    };
    const post = async (i) => {
      if (run.stoppedAt || run.canceled) return;
      const frac = i / 6;
      const done = Math.min(run.total, run.firstDone + Math.round((run.total - run.firstDone) * frac));
      const step = steps[i];
      // Comme clip.py : progress("images", done, total) en phase 1 ; progress("animation", done, total, rate_s,
      // eta_s) après chaque plan ; les autres étapes sans nombres.
      const body = { phase: job.phase ?? null, step };
      if (step === 'images' || step === 'animation') Object.assign(body, { done, total: run.total });
      if (step === 'animation') Object.assign(body, { rate_s: 290.0, eta_s: Math.round((1 - frac) * 1800) });
      try {
        const res = await realFetch(job.progress_url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
        const r = await res.json().catch(() => ({}));
        if (res.status !== 200) console.log(`[kaggle simulé] ${run.slug} avancement refusé : ${res.status}`);
        if (r.stop) {
          run.stoppedAt = Date.now();
          run.doneList = range(0, done);
          console.log(`[kaggle simulé] ${run.slug} arrêt demandé par le Worker après ${done}/${run.total}`);
        }
      } catch (e) {
        console.log(`[kaggle simulé] ${run.slug} avancement : ${e.message}`);
      }
    };
    setTimeout(async () => {
      await fetchPart('reprise', job.resume, 'clip/etat.json');
      if (job.phase === 2 && job.images) await fetchPart('images clés', job.images, keyName(0));
    }, 300);
    for (let i = 0; i < 6; i++) setTimeout(() => post(i), 400 + (CLIP_DELAY * i) / 6);
  }

  // Première session d'animation sans reprise : cas « partiel » et « coupure ».
  firstFinal(r) {
    return r.job.type === 'clip' && r.job.phase !== 1 && !r.job.resume;
  }
  cut(r) {
    return this.firstFinal(r) && /coupure/i.test(r.job.description || '');
  }
  partialOk(r) {
    return this.firstFinal(r) && /partiel/i.test(r.job.description || '');
  }
  killed(r) {
    return this.firstFinal(r) && /tu[ée]e/i.test(r.job.description || '') && r.version === 1;
  }
  // « toujours partiel » : session d'animation et suites -r1, -r2 partielles ; la suite -r3 (Réessayer) aboutit.
  stubborn(r) {
    return r.job.type === 'clip' && r.job.phase !== 1 && /toujours partiel/i.test(r.job.description || '') && !/-r([3-9]|\d{2,})$/.test(r.slug);
  }
  finished(r) {
    return !!(r.canceled || r.stoppedAt || Date.now() - r.at > (r.job.type === 'clip' ? CLIP_DELAY : DELAY));
  }

  async status(slug) {
    const r = this.runs.get(slug);
    if (!r) return { status: 'QUEUED' };
    if (r.canceled) return { status: 'CANCEL_ACKNOWLEDGED' };
    if (r.job.description && /erreur/i.test(r.job.description)) return { status: 'ERROR', failure: 'erreur simulée' };
    if (!this.finished(r)) return { status: 'RUNNING' };
    if ((this.cut(r) || this.killed(r)) && !r.stoppedAt) return { status: 'ERROR', failure: 'session interrompue (simulation)' };
    return { status: 'COMPLETE' };
  }

  async readJson(slug, version) {
    const r = this.history.get(`${slug}/${version}`);
    if (!r || r.canceled || !this.finished(r)) return null;
    const type = r.job.type;
    if (type === 'lyrics') return r.result || (r.result = { ok: true, type, meta: fakeLyrics(r.job, this.n++) });
    if (type === 'song') {
      if (r.stoppedAt) return { ok: false, type, stopped: r.stoppedStep, error: `Stopped: arrêt demandé par le site (avant l'étape ${r.stoppedStep})` };
      const meta = { duration_s: 64, lyrics_timing: /sans synchro/i.test(r.job.description || '') ? null : fakeTiming(r.job.lyrics, 64) };
      return { ok: true, type, outputs: { audio: 'chanson.mp3', size_bytes: 1_200_000 }, meta, qa: {} };
    }
    if (type === 'clip') return r.result || (r.result = await this.clipResult(r));
    return { ok: false, error: 'type inconnu' };
  }

  async clipResult(r) {
    const { job } = r;
    if (/erreur/i.test(job.description || '')) return null; // session tuée : pas de result.json
    const phase = job.phase || null;
    const total = phase === 1 ? KEYS : SHOTS;
    if (r.stoppedAt) return { ok: false, partial: true, type: 'clip', phase, done: r.doneList, todo: range(r.doneList.length, total), error: 'arrêt demandé' };
    if (this.cut(r)) return { ok: false, partial: true, type: 'clip', phase, done: range(0, 3), todo: range(3, total), error: 'Session interrompue (simulation)' };
    // result.json intermédiaire de clip.py (écrit à chaque étape avant le premier plan sauvegardé).
    if (this.killed(r)) return { ok: false, type: 'clip', id: job.id, timings: { demarrage: 90.0 }, outputs: {}, qa: {}, meta: { seed: job.seed }, error: null };
    if (this.stubborn(r)) return { ok: false, partial: true, type: 'clip', phase, done: range(0, 3), todo: range(3, total), error: 'échéance atteinte (simulation)' };
    if (this.partialOk(r)) return { ok: true, partial: true, type: 'clip', phase, done: range(0, 3), todo: range(3, total), error: 'échéance atteinte (simulation)' };
    const meta = {};
    if (phase !== 2 && job.audio && job.audio.kind === 'url') {
      // Comme le ferait le notebook : télécharge la chanson importée par le lien signé, puis Whisper.
      const res = await realFetch(job.audio.url);
      meta.source_bytes = res.ok ? (await res.arrayBuffer()).byteLength : `erreur ${res.status}`;
      console.log(`[kaggle simulé] chanson importée téléchargée : ${meta.source_bytes} octets`);
      if (!job.lyrics) {
        meta.lyrics_transcribed = TRANSCRIBED;
        meta.lyrics_timing = fakeTiming(TRANSCRIBED, job.songDurationS);
      }
      meta.song_duration_s = job.songDurationS || 64;
    }
    if (phase === 1) return { ok: true, partial: false, type: 'clip', phase: 1, outputs: { keys: range(0, KEYS).map(keyName), keys_sheet: 'planche_cles.png' }, meta, timings: {} };
    // Karaoké (raisons de kaggle/pipeline/timeline.py karaoke_decision) : désactivé sans paroles connues, raté
    // (« sans sous-titres »), sinon incrusté avec une version sans paroles.
    const missed = /sans sous-titres/i.test(job.description || '');
    const karaoke = job.karaoke === 'off' ? { enabled: false, reason: job.source === 'import' ? 'import_sans_paroles' : 'desactive' }
      : missed ? { enabled: false, reason: 'couverture_faible' } : { enabled: true, reason: '' };
    Object.assign(meta, {
      duration_s: job.songDurationS || 64,
      karaoke,
      timings_model: { fixe_s: 1500, par_plan_s: 290, plans_uniques: 30, post_s: 560 },
    });
    const outputs = { video: 'clip.mp4', poster: 'affiche.jpg', size_bytes: 8_000_000 };
    if (karaoke.enabled) outputs.video_plain = 'clip_sans_paroles.mp4';
    return { ok: true, partial: false, type: 'clip', phase, outputs, meta, qa: { verdict: { pass: true, issues: [] } } };
  }

  // Fichiers de sortie d'une version (ListKernelSessionOutput) : [{fileName, url}].
  async outputs(slug, version) {
    const r = version ? this.history.get(`${slug}/${version}`) : this.runs.get(slug);
    if (!r || r.canceled || !this.finished(r)) return [];
    const files = ['result.json'];
    if (r.job.type === 'song') files.push('chanson.mp3');
    if (r.job.type === 'clip') {
      const res = await this.readJson(slug, r.version);
      if (res && res.partial) files.push('clip/etat.json', ...res.done.map((i) => `clip/plans/plan_${String(i).padStart(3, '0')}.mp4`));
      else if (res && res.ok && r.job.phase === 1) files.push(...range(0, KEYS).map(keyName), 'planche_cles.png', 'clip/etat.json');
      else if (res && res.ok) files.push('clip.mp4', 'clip_sans_paroles.mp4', 'affiche.jpg', 'clip/etat.json');
    }
    return files.map((fileName) => ({ fileName, url: `https://${FAKE_HOST}/${slug}/${r.version}/${fileName}` }));
  }

  // Contenu d'un fichier de sortie simulé (adresse donnée par outputs), requêtes Range comprises.
  async serve(u, init = {}) {
    const [, slug, version, ...rest] = u.pathname.split('/');
    const file = decodeURIComponent(rest.join('/'));
    const r = this.history.get(`${slug}/${version}`);
    if (!r || !(await this.outputs(slug, r.version)).some((f) => f.fileName === file)) return new Response('introuvable', { status: 404 });
    const v = r.job.format === '9:16' ? 'v' : 'h';
    let data;
    let type = 'application/octet-stream';
    if (file === 'result.json') [data, type] = [Buffer.from(JSON.stringify(await this.readJson(slug, r.version))), 'application/json'];
    else if (file === 'clip/etat.json') [data, type] = [Buffer.from(JSON.stringify({ version: 1, plans_faits: r.doneList || range(0, 3), graine: r.job.seed })), 'application/json'];
    else {
      const m = file.match(/cle_(\d+)\.png$/);
      const path = m ? media.keys?.[v]?.[parseInt(m[1], 10) % 4] : file.endsWith('.png') ? media.keys?.[v]?.[0] : file.endsWith('.jpg') ? media[`poster_${v}`] : file.endsWith('.mp4') ? media[`video_${v}`] : file.endsWith('.mp3') ? media.audio : null;
      if (!path || !existsSync(path)) return new Response('média de démonstration absent (ffmpeg)', { status: 404 });
      data = await readFile(path);
      type = TYPES[extname(path)] || type;
    }
    const headers = new Headers(init.headers || {});
    const rg = /bytes=(\d*)-(\d*)/.exec(headers.get('range') || '');
    if (rg) {
      const start = rg[1] ? +rg[1] : 0;
      const end = rg[2] ? Math.min(+rg[2], data.length - 1) : data.length - 1;
      return new Response(data.subarray(start, end + 1), { status: 206, headers: { 'content-type': type, 'content-range': `bytes ${start}-${end}/${data.length}`, 'content-length': String(end - start + 1), 'accept-ranges': 'bytes' } });
    }
    return new Response(data, { headers: { 'content-type': type, 'content-length': String(data.length), 'accept-ranges': 'bytes' } });
  }

  async quota() { return { usedHours: QUOTA_USED, totalHours: 30, refreshAt: nextSaturday() }; }
  async remove(slug) {
    console.log(`[kaggle simulé] notebook ${slug} supprimé`);
  }
  // Jamais appelé ici : le faux notebook, comme clip.py, n'envoie pas de kaggle_session_id.
  async cancelSession(id) {
    console.log(`[kaggle simulé] session ${id} : arrêt demandé (aucune session connue sous cet identifiant)`);
  }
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
  CLIP_PHASES: process.env.CLIP_PHASES || '2',
  WEIGHTS_CLIP1: 'poids-paroles,poids-images,poids-outils',
  WEIGHTS_CLIP2: 'poids-video-haut,poids-video-bas,poids-outils',
  WEIGHTS_CLIP: 'poids-paroles,poids-images,poids-video-haut,poids-video-bas,poids-outils',
  // Valeurs factices : le relais du Worker construit un client Kaggle, dont les appels sont interceptés plus bas.
  KAGGLE_API_TOKEN: 'simulation',
  KAGGLE_USERNAME: 'simulation',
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
const fakeKaggle = new FakeKaggle(clock);
hub.engine = new Engine({ store: hub.engine.store, kaggle: fakeKaggle, files, env, now: () => Date.now() + clock.skew });
// Aucun appel réel à Kaggle : la liste des fichiers de sortie (relais /api/media du Worker) est simulée, tout autre
// appel à api.kaggle.com est refusé ; les fichiers simulés sont servis par le faux Kaggle.
const realFetch = globalThis.fetch.bind(globalThis);
globalThis.fetch = async (input, init = {}) => {
  const u = new URL(typeof input === 'string' || input instanceof URL ? String(input) : input.url);
  if (u.hostname === 'api.kaggle.com') {
    const method = u.pathname.split('/').pop();
    if (method === 'ListKernelSessionOutput') {
      const body = JSON.parse(init.body || '{}');
      const files = await fakeKaggle.outputs(body.kernelSlug, parseInt(String(body.versionLabel || '').replace(/^v/, ''), 10) || null);
      return new Response(JSON.stringify({ files }), { headers: { 'content-type': 'application/json' } });
    }
    console.warn(`[kaggle simulé] appel ${method} refusé (simulation)`);
    return new Response(JSON.stringify({ error: 'simulation' }), { status: 501 });
  }
  if (u.hostname === FAKE_HOST) return fakeKaggle.serve(u, init);
  return realFetch(input, init);
};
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
  // Clips simulés : vidéo et affiche horizontales (16:9) ou verticales (9:16), 4 images clés de chaque sens.
  media.video_h = media.video;
  media.poster_h = media.poster;
  media.video_v = join(dir, 'demo_v.mp4');
  ff(['-f', 'lavfi', '-i', 'testsrc2=size=480x854:rate=24:duration=8', '-i', media.audio, '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', media.video_v]);
  media.poster_v = join(dir, 'poster_v.jpg');
  ff(['-i', media.video_v, '-frames:v', '1', media.poster_v]);
  media.keys = {};
  for (const [v, size] of [['h', '854x480'], ['v', '480x854']]) {
    ff(['-f', 'lavfi', '-i', `testsrc2=size=${size}:rate=1:duration=4`, join(dir, `cle_${v}_%d.png`)]);
    media.keys[v] = [1, 2, 3, 4].map((i) => join(dir, `cle_${v}_${i}.png`));
  }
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
    // Chansons générées : MP3 de démonstration. Clips et chansons importées : vrai relais du Worker (faux Kaggle).
    const m = url.pathname.match(/^\/api\/media\/[a-z0-9]+\/(audio|audio-dl)$/);
    const item = m && (await hub.get(url.pathname.split('/')[3]));
    if (m && item?.audio?.store !== 'files') {
      const file = media[m[1].replace('-dl', '')];
      if (!file || !existsSync(file)) { res.writeHead(404); return res.end(); }
      // Même nom de fichier que le vrai Worker (titre en hébreu compris).
      if (m[1] === 'audio-dl') res.setHeader('content-disposition', contentDisposition(item?.title, 'mp3', 'Vocalia-chanson'));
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
