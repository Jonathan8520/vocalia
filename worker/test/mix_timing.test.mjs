// Mélange déduit de la description (inferMix) et contrat des paroles synchronisées (lyricVerses, sanitizeTiming).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { inferMix, isCapacityError, lyricVerses, pronHet, sanitizeTiming } from '../src/engine.js';
import { DESCRIBING } from './fixtures.mjs';

// ---------- inferMix ----------

test('mélange déduit : demandes explicites de quelques mots dans une autre langue', () => {
  const cases = [
    // Les mots de Jonathan
    ['Une chanson sur Hanouka avec quelques mots hébreu', 'he'],
    ['avec quelques mots d’hébreu', 'he'],
    ["avec quelques mots d'hébreu", 'he'],
    ['Une chanson sur Hanouka avec quelques mots d hébreu', 'he'], // apostrophe oubliée au téléphone
    ['un peu d hebreu', 'he'],
    ['Quelques mots en Hébreu pour la fin', 'he'],
    ['quelques mots en hebreu', 'he'], // sans accent
    ["QUELQUES MOTS D'HEBREU", 'he'],
    ['quelques mots hébreux', 'he'],
    ['des mots hébreux', 'he'],
    ['quelques expressions hébraïques', 'he'],
    ['quelques expressions hebraiques', 'he'],
    ['une expression hébraïque comme Mazal tov', 'he'],
    ['un mot en hébreu à la fin', 'he'],
    ['un ou deux mots en hébreu', 'he'],
    ['quelques petits mots doux en hébreu', 'he'],
    ['quelques mots de mon enfance en arabe', 'ar'],
    ["un peu d'hébreu", 'he'],
    ["un petit peu d'hébreu svp", 'he'],
    ["Hanouka ! Avec un peu d’hébreu, mais pas trop", 'he'],
    ['un peu de yiddish', 'yi'],
    ['un peu de yidiche', 'yi'],
    ['avec des expressions en yiddish', 'yi'],
    ['quelques expressions yiddish de ma grand-mère', 'yi'],
    ['quelques expressions en anglais', 'en'],
    ["deux ou trois mots d'arabe", 'ar'],
    ['2-3 mots en espagnol', 'es'],
    ["une touche d'italien", 'it'],
    ["avec de l'hébreu", 'he'],
    ['avec du yiddish', 'yi'],
    ["un mélange de français et d'hébreu", 'he'],
    ['mélange français-hébreu', 'he'],
    ["mélangée à de l'anglais", 'en'],
    ['saupoudrée de mots hébreux', 'he'],
    ["Chanson de Pessa'h, glisse quelques mots en hébreu", 'he'],
    ['Pour Pourim.\nQuelques mots en hébreu', 'he'],
    ['chanson pas triste avec quelques mots d’hébreu', 'he'], // « pas » ne nie pas la demande qui suit
    ["pas d'anglais, mais quelques mots en hébreu", 'he'],
    // Un verbe qui décrit, puis une demande dans la même phrase : la demande compte.
    ["Une chanson qui parle de Hanouka avec quelques mots d'hébreu", 'he'],
    ['Pour maman qui parle arabe, glisse quelques mots en hébreu', 'he'],
    ['Mamie voulait quelques mots en yiddish', 'yi'],
    ['quelques mots en anglais et en hébreu', 'en'], // la première langue demandée
    // Descriptions en anglais
    ['a few words in Hebrew', 'he'],
    ['some Yiddish expressions', 'yi'],
    ['a bit of Spanish please', 'es'],
  ];
  for (const [d, want] of cases) assert.equal(inferMix(d, 'fr'), want, d);
});

test('mélange déduit : jamais à partir du seul thème ni d’une langue entière', () => {
  const cases = [
    'une chanson sur Hanouka',
    'Chanson pour Hanouka avec les bougies, le sévivon et les beignets',
    "Pour Roch Hachana, Chana tova à toute la famille, pomme et miel",
    "Bar mitsva de mon petit-fils, Mazal tov !",
    'Chabbat chalom, les bougies du vendredi soir',
    'une chanson en hébreu',
    'chanson en hebreu pour maman',
    'une chanson hébraïque',
    'une chanson anglaise des années 60',
    'le refrain en hébreu',
    'des paroles en hébreu',
    'des chansons en yiddish de mon enfance',
    'a song in Hebrew',
    'a little Hebrew song',
    "sans un mot d'hébreu",
    'surtout pas un mot en anglais',
    "pas d'hébreu",
    'no Hebrew words please',
    'quelques mots pour mes amis anglais',
    'quelques mots doux pour mamie',
    'Un peu de douceur pour ma fille',
    'quelques mots en français',
    'quelques mots en allemand', // l'allemand n'est pas une langue de mélange
    'quelques mots',
    "l'hébreu de ma grand-mère",
    'Chanson israélienne joyeuse',
    'une chanson avec des mots simples',
    '',
    '   ',
  ];
  for (const d of cases) assert.equal(inferMix(d, 'fr'), '', d);
  for (const v of [null, undefined, 42, {}, ['quelques mots en hébreu']]) assert.equal(inferMix(v, 'fr'), '', String(v));
});

test('mélange déduit : jamais d’une description de quelqu’un ni d’un style musical', () => {
  for (const d of DESCRIBING) assert.equal(inferMix(d, 'fr'), '', d);
});

test('mélange déduit : jamais la langue principale', () => {
  assert.equal(inferMix("quelques mots d'hébreu", 'he'), '');
  assert.equal(inferMix('a few English words', 'en'), '');
  assert.equal(inferMix('quelques mots en anglais', 'en'), '');
  // La langue principale est ignorée, la suivante est retenue.
  assert.equal(inferMix('quelques mots en anglais et quelques mots en hébreu', 'en'), 'he');
  assert.equal(inferMix("quelques mots d'hébreu", 'en'), 'he');
  assert.equal(inferMix('un peu de yiddish', 'he'), 'yi');
  // Langue principale inconnue : mélange gardé (comme mixOf).
  assert.equal(inferMix("quelques mots d'hébreu", undefined), 'he');
});

test('mélange déduit : description très longue traitée vite', () => {
  const d = `${'une chanson douce pour maman, '.repeat(60)}avec quelques mots en hébreu`.slice(-2000);
  const t0 = performance.now();
  assert.equal(inferMix(d, 'fr'), 'he');
  assert.equal(inferMix('quelques mots '.repeat(150), 'fr'), '');
  assert.equal(inferMix('des '.repeat(500), 'fr'), '');
  assert.ok(performance.now() - t0 < 200, 'inferMix trop lent');
});

// ---------- refus de Kaggle faute de place, graphie du ח ----------

test('refus pour capacité reconnu (message ou statut 429)', () => {
  assert.equal(isCapacityError(Object.assign(new Error('SaveKernel : Maximum batch GPU session count of 2 reached.'), { status: 400 })), true);
  assert.equal(isCapacityError(new Error('SaveKernel 409 {"message":"maximum BATCH gpu Session Count reached"}')), true);
  assert.equal(isCapacityError(Object.assign(new Error('SaveKernel 429 Too Many Requests'), { status: 429 })), true);
  assert.equal(isCapacityError(Object.assign(new Error('SaveKernel 500 boom'), { status: 500 })), false);
  assert.equal(isCapacityError(new Error('Kaggle non configuré')), false);
  assert.equal(isCapacityError(null), false);
});

test('graphie du ח : quelques lettres seulement, sinon valeur par défaut du pipeline', () => {
  for (const ok of ['r', 'kh', "'h", 'ch', 'ח', 'x']) assert.equal(pronHet(ok), ok);
  // Même règle que clean_het() du pipeline : minuscules, apostrophe droite.
  assert.equal(pronHet('  kh '), 'kh');
  assert.equal(pronHet('R'), 'r');
  assert.equal(pronHet('’h'), "'h");
  for (const bad of ['', null, undefined, 'khhhh', '<b>', 'k h', '1', '{H}', 'ḥ', 'é', 'חח', "h'", "x'h", 'rrrr']) assert.equal(pronHet(bad), '', String(bad));
});

// ---------- paroles synchronisées ----------

test('vers chantés : lignes non vides hors balises, dans l’ordre (contrat commun)', () => {
  assert.deepEqual(lyricVerses('[Couplet]\nUn\r\nDeux\n\n   \n  [Refrain]  \nTrois\r(x2)\n[Refrain] la la'), ['Un', 'Deux', 'Trois', '(x2)', '[Refrain] la la']);
  assert.deepEqual(lyricVerses(''), []);
  assert.deepEqual(lyricVerses(null), []);
  assert.deepEqual(lyricVerses('[Verse]\nהיום יום הולדת\n[Chorus]\nמזל טוב'), ['היום יום הולדת', 'מזל טוב']);
});

const LYR = '[Couplet]\nUn\nDeux\n\n[Refrain]\nTrois\nQuatre';

test('horodatages valides : copie propre, arrondie, sans champ inconnu', () => {
  const t = { v: 1, lines: [{ n: 0, t: 1.234, e: 2.5, i: 1, x: 'y' }, { n: 2, t: 5, e: 7.006 }, { n: 3, t: 7, e: 9 }], confidence: 0.8123, extra: true };
  assert.deepEqual(sanitizeTiming(t, LYR, 12), { v: 1, lines: [{ n: 0, t: 1.23, e: 2.5 }, { n: 2, t: 5, e: 7.01 }, { n: 3, t: 7, e: 9 }], confidence: 0.81 });
  // Vers au-delà des paroles (coupées) et vers qui commencent après la fin : ignorés ; fin bornée.
  const long = { v: 1, lines: [{ n: 0, t: 1, e: 2 }, { n: 1, t: 11, e: 20 }, { n: 2, t: 30, e: 31 }, { n: 9, t: 32, e: 33 }], confidence: 0.9 };
  assert.deepEqual(sanitizeTiming(long, LYR, 12).lines, [{ n: 0, t: 1, e: 2 }, { n: 1, t: 11, e: 13 }]);
  assert.deepEqual(sanitizeTiming(long, LYR, null).lines.length, 3); // durée inconnue : seule la fin des paroles borne
  assert.equal(sanitizeTiming(t, LYR, 12).confidence, 0.81);
  assert.equal(sanitizeTiming({ ...t, confidence: 1 }, LYR).confidence, 1);
  assert.equal(sanitizeTiming({ ...t, confidence: 0.6 }, LYR).confidence, 0.6);
  // Début et fin très proches : la fin reste après le début une fois arrondie.
  assert.deepEqual(sanitizeTiming({ ...t, lines: [{ n: 0, t: 1.001, e: 1.004 }, { n: 1, t: 11.996, e: 30 }] }, LYR, 11).lines, [{ n: 0, t: 1, e: 1.01 }, { n: 1, t: 12, e: 12.01 }]);
});

test('horodatages douteux : null (les paroles restent fixes)', () => {
  const ok = { v: 1, lines: [{ n: 0, t: 1, e: 2 }, { n: 1, t: 3, e: 4 }], confidence: 0.9 };
  assert.ok(sanitizeTiming(ok, LYR));
  const bad = [
    null, undefined, 'x', 42, [], {},
    { ...ok, v: 2 }, { ...ok, v: '1' }, { ...ok, lines: [] }, { ...ok, lines: 'x' }, { ...ok, lines: null },
    { ...ok, confidence: 0.59 }, { ...ok, confidence: 1.2 }, { ...ok, confidence: '0.9' }, { ...ok, confidence: NaN }, { v: 1, lines: ok.lines },
    { ...ok, lines: [{ n: 0.5, t: 1, e: 2 }] },
    { ...ok, lines: [{ n: -1, t: 1, e: 2 }] },
    { ...ok, lines: [{ n: '0', t: 1, e: 2 }] },
    { ...ok, lines: [{ n: 0, t: '1', e: 2 }] },
    { ...ok, lines: [{ n: 0, t: 1, e: Infinity }] },
    { ...ok, lines: [{ n: 0, t: NaN, e: 2 }] },
    { ...ok, lines: [{ n: 0, t: -0.5, e: 2 }] },
    { ...ok, lines: [{ n: 0, t: 2, e: 2 }] }, // fin = début
    { ...ok, lines: [{ n: 0, t: 3, e: 2 }] }, // fin avant le début
    { ...ok, lines: [{ n: 1, t: 1, e: 2 }, { n: 0, t: 3, e: 4 }] }, // vers dans le désordre
    { ...ok, lines: [{ n: 0, t: 1, e: 2 }, { n: 0, t: 3, e: 4 }] }, // vers en double
    { ...ok, lines: [{ n: 0, t: 5, e: 6 }, { n: 1, t: 3, e: 4 }] }, // temps à rebours
    { ...ok, lines: [{ n: 0, t: 1, e: 2 }, null] },
    { ...ok, lines: [{ n: 0, t: 1 }] },
    { ...ok, lines: [{ n: 7, t: 1, e: 2 }] }, // aucun vers des paroles
  ];
  for (const b of bad) assert.equal(sanitizeTiming(b, LYR, 60), null, JSON.stringify(b));
  assert.equal(sanitizeTiming({ ...ok, lines: [{ n: 0, t: 100, e: 101 }] }, LYR, 60), null); // après la fin
  assert.equal(sanitizeTiming(ok, ''), null); // pas de paroles
});
