// Site, suivi d'un clip : mêmes règles que le Worker (estimation, titre d'un import, garde-fou de la réserve),
// heures affichées dans le fuseau du téléphone, étapes sans jargon, images clés, karaoké.
process.env.TZ = 'Europe/Paris'; // heures attendues ci-dessous : fuseau de Paris (changé plus bas pour Jérusalem)
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { clipSeconds as workerClipSeconds, cleanImportTitle as workerTitle, DEFAULT_ESTIMATES } from '../src/engine.js';
import { clipSeconds, minutes } from '../../site/js/ui.js';
import {
  reserveText,
  activeQueue, cap, cleanImportTitle, clipStage, clipsLeft, hourFr, importLanguage, KARAOKE_MISSED, karaokeNote, karaokeOf, keyLabel, keysGridHtml, keysOf, KEYS_FIRST,
  LYRICS_HEADER_MAX, lyricsHeader, quotaTooLow, readyAtOf, readyFr, stageBars, stagesHtml, startsFr, whenFr,
} from '../../site/js/clip.js';

const at = (iso) => Date.parse(iso);
const JARGON = /kaggle|gpu|quota|notebook|session|phase/i;

// ---------- mêmes calculs que le Worker ----------

test('estimation d’un clip : le site calcule comme le Worker (formule de départ, modèle mesuré, plafonds)', () => {
  const ests = [
    {}, null, DEFAULT_ESTIMATES, { 'clip:base': 1500, 'clip:minute': 3000 }, { 'clip:mesures': 1, 'clip:par_plan': 100 },
    { 'clip:mesures': 2 }, { 'clip:mesures': 5, 'clip:base': 1380, 'clip:par_plan': 288, 'clip:post': 203 },
    { 'clip:mesures': 3, 'clip:base': 2000, 'clip:par_plan': 900, 'clip:post': 600 }, // plafond de plans atteint
    { 'clip:base': -5, 'clip:minute': 'x', 'clip:post': Infinity, 'clip:mesures': '2' },
    { 'clip:par_plan': 290 }, { 'clip:par_plan': 150, 'clip:minute': 6000 }, { 'clip:phase1': 3600 }, { 'clip:phase1': 900, 'clip:par_plan': 600 },
    { 'clip:phase1': -1, 'clip:par_plan': 'x' }, { 'clip:mesures': 1, 'clip:phase1': 2500, 'clip:par_plan': 400, 'clip:base': 1500 },
  ];
  const durations = [null, undefined, 0, -3, 'abc', '150', 20, 30, 59.5, 60, 64, 75, 90, 120, 179.98, 180, 240, 300, 420, 480, 600];
  for (const est of ests) for (const d of durations) assert.equal(clipSeconds(est, d), workerClipSeconds(est, d), `${JSON.stringify(est)} / ${d}`);
  // Valeurs repères : 3 min → la plus prudente de la formule de départ (1 200 + 4 400 × 3 = 4 h) et des deux phases
  // prévues au rythme M3 (2 100 s d'images + 1 500 s de redémarrage + 32 plans × 425 s + 570 s de montage ≈ 4,9 h) ;
  // jamais plus de 7 h + finition × minutes.
  assert.equal(clipSeconds({}, 180), 2100 + 1500 + 32 * 425 + 570);
  assert.equal(clipSeconds({ 'clip:par_plan': 290 }, 180), 1200 + 4400 * 3, 'ordonnancement « experts » : la formule de départ reste la plus prudente');
  // 8 min : les deux étapes prévues dépassent 7 h + finition × minutes (plafond de la seule formule de départ).
  assert.ok(clipSeconds({}, 480) > 7 * 3600 + 190 * 8);
  assert.ok(clipSeconds({}, 480) <= 9 * 3600 - 1200);
});

test('titre d’un import : le site nettoie le nom du fichier comme le Worker', () => {
  const names = [
    'Notre_chanson.mp3', '01 - Artiste - Ma chanson.mp3', '03_Joyeux_anniversaire.m4a', 'Track 07 - Ballade pour toi.wav',
    '99 Luftballons.mp3', '2024.mp3', 'Goldman – Quand la musique est bonne (Official Video).mp3', 'Jean-Jacques.mp3',
    '02. La vie en rose - Remastered 2011.flac', '1, 2, 3 soleil.ogg', '01 Mon titre.mp3', 'Artiste_-_Titre_lyrics.mp3', '', '.mp3',
    'piste 4 - Notre valse.mp3', 'Notre valse (clip officiel).mp3', 'שיר_לאמא.mp3', 'Edith Piaf - La vie en rose [HD].mp3',
    `${'a'.repeat(120)}.mp3`, 'Chanson - live at Olympia.wav', null, undefined, 'chanson.MP3', '  espaces  .m4a',
  ];
  for (const n of names) assert.equal(cleanImportTitle(n), workerTitle(n), String(n));
  assert.equal(cleanImportTitle('01 - Artiste - Notre_valse.mp3'), 'Notre valse');
});

// Cas partagés avec le portage du notebook (kaggle/tests/test_clip_storyboard.py lit le même fichier) : si la règle
// du Worker change, ce test échoue jusqu'à la mise à jour du fichier, puis le test Python jusqu'à celle du portage.
const TITRES = JSON.parse(readFileSync(new URL('./titres_import.json', import.meta.url), 'utf8'));

test('titre d’un import : cas partagés avec le notebook (Worker, site)', () => {
  assert.ok(TITRES.cas.length >= 60);
  for (const [name, want] of TITRES.cas) {
    assert.equal(workerTitle(name), want, `Worker : ${JSON.stringify(name)}`);
    assert.equal(cleanImportTitle(name), want, `site : ${JSON.stringify(name)}`);
  }
});

test('titre d’un import : un emoji au 80e signe n’est jamais coupé en deux (l’envoi du titre échouait)', () => {
  const lone = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/;
  for (const name of [`${'a'.repeat(79)}🎉b.mp3`, `${'🎉'.repeat(90)}.mp3`, `Artiste - ${'é'.repeat(70)} 🎂🎂🎂🎂🎂.m4a`]) {
    for (const t of [workerTitle(name), cleanImportTitle(name)]) {
      assert.ok(!lone.test(t), JSON.stringify(t));
      assert.ok(t.length <= 80 && t.length >= 79, String(t.length));
      assert.doesNotThrow(() => encodeURIComponent(t));
    }
    assert.equal(cleanImportTitle(name), workerTitle(name));
  }
  assert.equal(workerTitle(`${'a'.repeat(79)}🎉b.mp3`), 'a'.repeat(79));
  assert.equal(workerTitle(`${'🎉'.repeat(90)}.mp3`), '🎉'.repeat(40));
});

test('réserve de la semaine : un clip part seulement s’il reste 1,25 × sa durée + 2 h (comme le Worker)', () => {
  const E = 4 * 3600;
  assert.equal(clipsLeft(1.25 * E + 7200, E), 1); // limite exacte : il part
  assert.equal(clipsLeft(1.25 * E + 7199, E), 0);
  assert.equal(clipsLeft(1.25 * E + 7200 + E, E), 2); // le deuxième part si la réserve tient encore après le premier
  assert.equal(clipsLeft(30 * 3600, E), 6); // 30 h : le 6e part encore avec 10 h restantes, pas le 7e (6 h)
  assert.equal(clipsLeft(0, E), 0);
  assert.equal(clipsLeft(NaN, E), 0);
  assert.equal(quotaTooLow({ usedHours: 27, totalHours: 30 }, E), true);
  assert.equal(quotaTooLow({ usedHours: 7.5, totalHours: 30 }, E), false);
  assert.equal(quotaTooLow({ usedHours: 23, totalHours: 30 }, E), false); // 7 h restantes = 1,25 × 4 h + 2 h
  assert.equal(quotaTooLow(null, E), false); // réserve inconnue : pas d'alerte
});

// ---------- heures affichées ----------

test('heure de fin : « prêt vers 17 h 40 » dans le fuseau du téléphone, arrondie aux 5 minutes suivantes', () => {
  const now = at('2026-12-06T13:00:00Z'); // 14 h à Paris
  assert.equal(hourFr(new Date(at('2026-12-06T08:05:00Z'))), '9 h 05');
  assert.equal(hourFr(new Date(at('2026-12-06T16:00:00Z'))), '17 h');
  assert.equal(readyFr(at('2026-12-06T16:37:10Z'), now), 'prêt vers 17 h 40');
  assert.equal(readyFr(at('2026-12-06T16:40:00Z'), now), 'prêt vers 17 h 40'); // pile : pas arrondie plus loin
  assert.equal(readyFr(at('2026-12-06T16:40:01Z'), now), 'prêt vers 17 h 45');
  assert.equal(readyFr(at('2026-12-07T00:17:00Z'), now), 'prêt demain vers 1 h 20');
  assert.equal(readyFr(at('2026-12-06T22:58:00Z'), now), 'prêt demain vers 0 h'); // minuit passé : demain
  assert.equal(readyFr(now + 4 * 60_000, now), 'presque prêt');
  assert.equal(readyFr(null, now), '');
  // Reste du Worker compté depuis la lecture de l'état.
  const fetchedAt = at('2026-12-06T13:00:00Z');
  assert.equal(readyAtOf({ remainingSeconds: 9600 }, fetchedAt), at('2026-12-06T15:40:00Z'));
  assert.equal(readyAtOf({ remainingSeconds: null }, fetchedAt), null);
  assert.equal(readyAtOf(undefined, fetchedAt), null);
  assert.equal(cap(readyFr(at('2026-12-06T16:37:10Z'), now)), 'Prêt vers 17 h 40');
});

test('départ différé : « samedi vers 1 h » (samedi 00:00 UTC), selon le fuseau et l’heure d’été', () => {
  const thursday = at('2026-12-10T13:00:00Z');
  const reset = at('2026-12-12T00:00:00Z');
  assert.equal(startsFr(reset, thursday), 'samedi vers 1 h');
  assert.equal(startsFr(reset, at('2026-12-11T15:00:00Z')), 'demain vers 1 h');
  assert.equal(startsFr(reset, at('2026-12-11T23:30:00Z')), 'aujourd\'hui vers 1 h'); // 0 h 30 samedi à Paris : c'est aujourd'hui
  assert.equal(startsFr(at('2026-07-04T00:00:00Z'), at('2026-07-01T10:00:00Z')), 'samedi vers 2 h'); // heure d'été
  assert.equal(startsFr(reset, reset), ''); // déjà passée : « va bientôt partir »
  assert.equal(startsFr(reset - 1000, reset), '');
  assert.equal(startsFr(null, thursday), '');
  assert.equal(whenFr(at('2027-01-01T08:00:00Z'), thursday), 'le 1er janvier vers 9 h');
  assert.equal(whenFr(at('2026-12-21T08:00:00Z'), thursday), 'le 21 décembre vers 9 h');
  // Téléphone réglé sur Jérusalem : même instant, autre heure.
  process.env.TZ = 'Asia/Jerusalem';
  try {
    assert.equal(startsFr(reset, thursday), 'samedi vers 2 h');
  } finally {
    process.env.TZ = 'Europe/Paris';
  }
  assert.equal(startsFr(reset, thursday), 'samedi vers 1 h');
});

// ---------- étapes ----------

const running = (progress, extra = {}) => ({ status: 'running', machine: 'running', phase: progress ? progress.phase : null, progress, ...extra });

test('étapes d’un clip : « Plan 12 sur 31 », « Image 4 sur 31 », phrases sans jargon', () => {
  const anim = clipStage(running({ phase: 2, step: 'animation', done: 11, total: 31 }), {});
  assert.deepEqual([anim.stage, anim.text, anim.count], [1, 'Plan 12 sur 31', { n: 12, of: 31 }]);
  assert.equal(anim.fill, 0.35);
  assert.equal(clipStage(running({ phase: 2, step: 'animation', done: 31, total: 31 })).text, 'Plan 31 sur 31');
  const img = clipStage(running({ phase: 1, step: 'images', done: 3, total: 31 }));
  assert.deepEqual([img.stage, img.text], [0, 'Image 4 sur 31']);
  assert.equal(clipStage(running({ phase: 1, step: 'analyse', done: 0, total: 31 })).text, 'Vocalia écoute ta chanson');
  assert.equal(clipStage(running({ phase: 1, step: 'analyse', done: 0, total: 31 })).count, null); // pas de compte hors images/plans
  assert.equal(clipStage(running({ phase: 1, step: 'storyboard' })).text, 'Vocalia imagine les scènes');
  assert.deepEqual([clipStage(running({ phase: 2, step: 'montage' })).stage, clipStage(running({ phase: 2, step: 'montage' })).text], [2, 'Vocalia assemble ton clip']);
  assert.equal(clipStage(running({ phase: 2, step: 'controles' })).text, 'Dernières vérifications');
  assert.equal(clipStage(running({ phase: 2, step: 'demarrage' })).text, 'La machine se prépare');
  assert.equal(clipStage(running({ phase: 2, step: 'demarrage' })).stage, 1); // démarrage de la phase 2 : l'animation
  assert.equal(clipStage(running(null, { machine: 'waiting', phase: 1 })).text, 'La machine se prépare');
  // Avancement reçu avant que le Worker voie la session « RUNNING » : c'est l'avancement qui compte.
  assert.equal(clipStage(running({ phase: 2, step: 'animation', done: 0, total: 12 }, { machine: 'waiting' })).text, 'Plan 1 sur 12');
  // Sans avancement (ancien notebook) : étape déduite de la phase, ou des images déjà faites (notebook unique).
  assert.deepEqual([clipStage(running(null, { phase: 2 })).stage, clipStage(running(null, { phase: 2 })).text], [1, 'Vocalia anime les images']);
  assert.equal(clipStage(running(null), { images: { count: 12 } }).stage, 1);
  assert.equal(clipStage(running(null), {}).stage, 0);
  // Avancement incohérent : pas de « Plan NaN sur 0 ».
  assert.equal(clipStage(running({ phase: 2, step: 'animation', done: null, total: 0 })).text, 'Vocalia anime les images');
  // En file : pas de phrase d'étape.
  assert.equal(clipStage({ status: 'pending', progress: null }).text, '');
  assert.equal(clipStage(undefined).text, '');
  for (const step of ['demarrage', 'analyse', 'storyboard', 'images', 'animation', 'montage', 'controles', 'inconnue']) {
    assert.ok(!JARGON.test(clipStage(running({ phase: 1, step, done: 2, total: 9 })).text), step);
  }
});

test('barres des étapes : terminées, en cours (aria-current), à venir', () => {
  const st = clipStage(running({ phase: 2, step: 'animation', done: 15, total: 30 }));
  assert.deepEqual(stageBars(st), [['done', 100], ['now', 50], ['', 0]]);
  assert.deepEqual(stageBars(st, false), [['', 0], ['', 0], ['', 0]]); // en file : rien n'a commencé
  assert.deepEqual(stageBars(clipStage(running({ phase: 1, step: 'analyse' })))[0], ['now', 10]);
  const html = stagesHtml(st);
  assert.equal((html.match(/aria-current="step"/g) || []).length, 1);
  assert.match(html, /<li class="done">.*Les images<span class="sr-only"> : terminé<\/span>/);
  assert.match(html, /<li class="now" aria-current="step">.*L&#39;animation<span class="sr-only"> : en cours<\/span>/);
  assert.ok(!JARGON.test(html.replace(/<[^>]+>/g, '')));
});

// ---------- images clés ----------

test('images clés : 6 d’abord (chargement paresseux, texte alternatif), les autres sur demande', () => {
  const keys = Array.from({ length: 12 }, (_, i) => `https://api.test/api/media/abc123/key?exp=1&sig=x&i=${i}`);
  const c = { request: { format: '16:9' }, media: { keys } };
  const html = keysGridHtml(c);
  assert.equal((html.match(/<img /g) || []).length, KEYS_FIRST);
  assert.equal((html.match(/loading="lazy"/g) || []).length, KEYS_FIRST);
  assert.match(html, /alt="Image 1 sur 12 de ton clip"/);
  assert.match(html, /src="https:\/\/api\.test\/api\/media\/abc123\/key\?exp=1&amp;sig=x&amp;i=0"/); // échappé
  assert.match(html, /width="1248" height="720"/);
  assert.match(html, /data-act="more-keys">Voir les 6 autres images</);
  const all = keysGridHtml(c, { all: true });
  assert.equal((all.match(/<img /g) || []).length, 12);
  assert.ok(!all.includes('more-keys'));
  const tall = keysGridHtml({ request: { format: '9:16' }, media: { keys: keys.slice(0, 7) } });
  assert.match(tall, /class="key-grid tall"/);
  assert.match(tall, /width="720" height="1248"/);
  assert.match(tall, />Voir la dernière image</);
  assert.equal(keysGridHtml({ request: {}, media: {} }), '');
  assert.equal(keysGridHtml({ request: {}, media: { keys: [] } }), '');
});

test('images clés : comptées d’après les images reçues, jamais une par plan (R10)', () => {
  // Phase 1 finie à l'échéance : 3 aperçus pour un clip de 31 plans.
  const keys = [0, 3, 7].map((n) => `https://api.test/api/media/abc123/key?exp=1&sig=x&i=${n}`);
  const c = { request: { format: '16:9' }, media: { keys }, images: { count: 3 } };
  const html = keysGridHtml(c);
  assert.equal((html.match(/<img /g) || []).length, 3);
  assert.match(html, /alt="Image 3 sur 3 de ton clip"/);
  assert.doesNotMatch(html, /sur 31|more-keys/);
  assert.equal(keyLabel(0, 3), 'Image 1 sur 3 de ton clip');
  assert.deepEqual(keysOf({ media: { keys: ['a', null, '', 'b', 3] } }), ['a', 'b']);
  assert.deepEqual(keysOf({ media: { keys: 'x' } }), []);
  assert.deepEqual(keysOf(null), []);
  // Pendant le dessin, « Image x sur y » suit l'avancement envoyé par le notebook (images à dessiner), sans dépasser y.
  const st = clipStage(running({ phase: 1, step: 'images', done: 31, total: 31 }));
  assert.equal(st.text, 'Image 31 sur 31');
  // La page du clip et la visionneuse comptent les images reçues (keysOf, keyLabel), pas les plans.
  const app = readFileSync(new URL('../../site/js/app.js', import.meta.url), 'utf8');
  const viewer = app.slice(app.indexOf('function showKey('), app.indexOf('const closeViewer'));
  assert.match(viewer, /img\.alt = keyLabel\(viewer\.i, n\)/);
  assert.match(viewer, /const keys = keysOf\(c\);/);
  assert.match(app, /function keysSection\(c, mode\) \{\n  const n = keysOf\(c\)\.length;/);
  assert.doesNotMatch(app, /shots_unique|plans? \$\{/, 'aucun nombre de plans tiré des images');
});

// ---------- karaoké ----------

test('karaoké : deux téléchargements s’il est incrusté, message doux s’il n’a pas pu être placé', () => {
  const clip = (karaoke, plain = true) => ({ video: { karaoke }, media: plain ? { plainDownload: 'x' } : {} });
  assert.equal(karaokeOf(clip({ enabled: true, reason: '' })), 'both');
  assert.equal(karaokeOf(clip({ enabled: true, reason: '' }, false)), ''); // pas de version sans paroles : un seul bouton
  for (const reason of ['couverture_faible', 'boucle_whisper', 'glyphes_manquants', 'libass_absent', 'accord_ace_whisper', 'ecart_vers_worker', 'autre']) {
    assert.equal(karaokeOf(clip({ enabled: false, reason }, false)), 'missed', reason);
  }
  // Pas de paroles connues (import sans paroles, karaoké désactivé) : aucun message.
  for (const reason of ['desactive', 'import_sans_paroles', 'pas_de_paroles']) assert.equal(karaokeOf(clip({ enabled: false, reason })), '', reason);
  assert.equal(karaokeOf(clip(null)), '');
  assert.equal(karaokeOf({ video: null }), '');
  assert.equal(karaokeOf(undefined), '');
});

test('karaoké coupé : chaque raison du pipeline a son traitement, message doux sans jargon (R8)', () => {
  // Raisons relues dans le code du pipeline (timeline.karaoke_decision et les coupures de clip.py).
  const tl = readFileSync(new URL('../../kaggle/pipeline/timeline.py', import.meta.url), 'utf8');
  const cp = readFileSync(new URL('../../kaggle/pipeline/clip.py', import.meta.url), 'utf8');
  const dec = tl.slice(tl.indexOf('def karaoke_decision('), tl.indexOf('def set_karaoke_off('));
  const reasons = new Set([...dec.matchAll(/reason = "([a-z_]+)"/g), ...dec.matchAll(/ else "([a-z_]+)"/g)].map((m) => m[1]));
  for (const m of cp.matchAll(/set_karaoke_off\(\s*\w+,\s*"([a-z_]+)"\)/g)) reasons.add(m[1]);
  for (const r of ['alignement_impossible', 'desactive', 'import_sans_paroles', 'pas_de_paroles', 'glyphes_manquants', 'libass_absent']) assert.ok(reasons.has(r), r);
  assert.ok(reasons.size >= 11, [...reasons].join());
  const silent = ['desactive', 'import_sans_paroles', 'pas_de_paroles']; // aucune parole connue : rien à dire
  const clip = (reason) => ({ video: { karaoke: { enabled: false, reason } }, media: {} });
  for (const r of [...reasons, 'raison_future', '']) {
    assert.equal(karaokeOf(clip(r)), silent.includes(r) ? '' : 'missed', r);
    assert.equal(karaokeNote(clip(r)), silent.includes(r) ? '' : KARAOKE_MISSED, r);
  }
  assert.equal(karaokeNote({ video: { karaoke: { enabled: true, reason: '' } }, media: { plainDownload: 'x' } }), '');
  assert.equal(karaokeNote(undefined), '');
  assert.equal(KARAOKE_MISSED, 'Les paroles n\'ont pas pu être placées au bon moment, ton clip est sans paroles à l\'écran.');
  assert.ok(!JARGON.test(KARAOKE_MISSED));
  assert.doesNotMatch(KARAOKE_MISSED, /sous-titre|karaok|alignement|whisper|libass|glyphe/i);
  // La page du clip affiche ce message, jamais la raison technique.
  const app = readFileSync(new URL('../../site/js/app.js', import.meta.url), 'utf8');
  assert.match(app, /\$\{esc\(karaokeNote\(c\)\)\}/);
  assert.doesNotMatch(app, /karaoke\.reason/);
  assert.doesNotMatch(app, /sans sous-titres/);
});

// ---------- import : paroles ----------

test('import : paroles courtes dans l’en-tête x-lyrics, longues envoyées juste après', () => {
  assert.deepEqual(lyricsHeader('  '), { header: '', later: '' });
  assert.deepEqual(lyricsHeader(null), { header: '', later: '' });
  const fr = lyricsHeader('  Sous le ciel de Paris\nS\'envole une chanson\n');
  assert.equal(decodeURIComponent(fr.header), 'Sous le ciel de Paris\nS\'envole une chanson');
  assert.equal(fr.later, '');
  assert.match(fr.header, /^[\x21-\x7e]+$/); // en-tête en ASCII seulement
  const he = 'היום יום הולדת, השמש זורחת\n'.repeat(150).slice(0, 4000);
  const long = lyricsHeader(he);
  assert.equal(long.header, '');
  assert.equal(long.later, he.trim());
  const edge = 'a'.repeat(LYRICS_HEADER_MAX);
  assert.equal(lyricsHeader(edge).header, edge);
  assert.equal(lyricsHeader(`${edge}a`).later, `${edge}a`);
});

// ---------- service worker ----------

test('service worker : chaque script du site est gardé pour le hors-ligne', () => {
  const sw = readFileSync(new URL('../../site/sw.js', import.meta.url), 'utf8');
  for (const f of readdirSync(new URL('../../site/js/', import.meta.url)).filter((x) => x.endsWith('.js'))) {
    assert.ok(sw.includes(`'js/${f}'`), `js/${f} absent de SHELL dans sw.js`);
  }
  assert.match(sw, /const VERSION = 'vocalia-v\d+';/);
});

test('import : la langue choisie n’est envoyée qu’avec des paroles ; page d’import sans choix de langue sans paroles', () => {
  assert.equal(importLanguage('', 'he'), '');
  assert.equal(importLanguage('   \n ', 'he'), '');
  assert.equal(importLanguage('שיר לאמא', 'he'), 'he');
  assert.equal(importLanguage('La la', ''), '');
  assert.equal(importLanguage('La la', undefined), '');
  const app = readFileSync(new URL('../../site/js/app.js', import.meta.url), 'utf8');
  assert.match(app, /<div id="imp-lang" hidden>/, 'choix de la langue caché tant qu’il n’y a pas de paroles');
  assert.match(app, /'x-language': importLanguage\(lyricsArea\.value, impLang\)/);
});

test('activité du site : le job d’une création supprimée qui s’arrête ne compte pas', () => {
  const q = [{ target: 'a', stopping: true, status: 'running' }, { target: 'b', status: 'pending' }, null];
  assert.deepEqual(activeQueue(q).map((x) => x.target), ['b']);
  assert.deepEqual(activeQueue([{ target: 'a', stopping: true }]), []);
  assert.deepEqual(activeQueue(undefined), []);
});

test('Aide : aucune promesse de départ de clip tant que les clips sont fermés', () => {
  for (const songCpu of [{}, { courte: true }, { courte: true, standard: true }]) {
    for (const clips of [0, 3]) {
      const t = reserveText({ leftS: 20 * 3600, est: DEFAULT_ESTIMATES, songCpu, clipsReady: false, clips, reset: 'samedi 12 décembre' });
      assert.doesNotMatch(t, /clip/i, JSON.stringify(songCpu));
      assert.match(t, /samedi 12 décembre/);
    }
  }
});

test('Aide : réserve de la semaine, chansons sur GPU ou sur CPU (SONG_CPU)', () => {
  const base = { leftS: 7 * 3600, est: { 'song:standard': 840, 'song:courte': 480 }, clipsReady: true, reset: 'samedi', when: 'samedi vers 1 h' };
  assert.equal(reserveText({ ...base, clips: 1 }),
    'Il te reste de quoi faire environ <b>30 chansons</b> ou <b>1 clip</b> de 3 minutes. La réserve se remplit à nouveau samedi.');
  // Chansons standard sur CPU : seules les courtes (sur GPU) puisent dans la réserve.
  assert.match(reserveText({ ...base, songCpu: { standard: true }, clips: 0 }), /^Il te reste de quoi faire environ <b>52 chansons courtes<\/b>\. Pour un clip.*samedi vers 1 h\.$/);
  // Toutes les chansons sur CPU : réserve vide, jamais « 0 chanson ».
  const t = reserveText({ ...base, leftS: 0, songCpu: { courte: true, standard: true }, clips: 0 });
  assert.doesNotMatch(t, /0 chanson/);
  assert.match(t, /^Les chansons ne puisent pas dans cette réserve&nbsp;: crée-en autant que tu veux\. Pour un clip/);
  assert.match(reserveText({ ...base, songCpu: { courte: true, standard: true }, clips: 2 }), /environ <b>2 clips<\/b> de 3 minutes\. La réserve/);
  assert.match(reserveText({ ...base, leftS: 600, clips: 0 }), /<b>0 chanson<\/b>/);
});

test('durées affichées : arrondies aux 10 minutes, jamais « h 60 »', () => {
  assert.equal(minutes(17770), 'environ 5 h');
  assert.equal(minutes(14400), 'environ 4 h');
  assert.equal(minutes(4800), 'environ 1 h 20');
  assert.equal(minutes(600), 'environ 10 minutes');
  for (let s = 3000; s <= 40000; s += 7) assert.doesNotMatch(minutes(s), /h 60/, `${s} s`);
  for (let D = 20; D <= 480; D += 1) assert.doesNotMatch(minutes(clipSeconds(DEFAULT_ESTIMATES, D)), /h 60/, `chanson de ${D} s`);
});
