// Le site applique les mêmes règles que le Worker : mélange déduit de la description (inferMix), vers chantés et
// horodatages des paroles synchronisées. Il propose aussi des idées d'expressions triées par pertinence.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { inferMix as workerInferMix, lyricVerses as workerVerses, sanitizeTiming } from '../src/engine.js';
import { build, SOURCE, TARGET } from '../../scripts/site-lexique.mjs';
import { deLang, ideasFor, inferMix, mixExpressionCount, themesOf } from '../../site/js/langues.js';
import { cleanTiming, lyricVerses } from '../../site/js/synchro.js';
import { ENTRIES } from '../../site/js/lexique.js';
import { lyricsHtml } from '../../site/js/ui.js';
import { DESCRIBING } from './fixtures.mjs';

// ---------- inferMix : même résultat que le Worker ----------


const DESCRIPTIONS = [
  'Une chanson sur Hanouka avec quelques mots hébreu', 'avec quelques mots d’hébreu', "avec quelques mots d'hébreu", 'quelques mots d hébreu', 'un peu d hebreu', 'une chanson qui parle d amour',
  'Quelques mots en Hébreu pour la fin', 'quelques mots en hebreu', "QUELQUES MOTS D'HEBREU", 'quelques mots hébreux',
  'des mots hébreux', 'quelques expressions hébraïques', 'une expression hébraïque comme Mazal tov', 'un mot en hébreu à la fin',
  'un ou deux mots en hébreu', 'quelques petits mots doux en hébreu', 'quelques mots de mon enfance en arabe', "un peu d'hébreu",
  "un petit peu d'hébreu svp", 'Hanouka ! Avec un peu d’hébreu, mais pas trop', 'un peu de yiddish', 'un peu de yidiche',
  'avec des expressions en yiddish', 'quelques expressions yiddish de ma grand-mère', 'quelques expressions en anglais',
  "deux ou trois mots d'arabe", '2-3 mots en espagnol', "une touche d'italien", "avec de l'hébreu", 'avec du yiddish',
  "un mélange de français et d'hébreu", 'mélange français-hébreu', "mélangée à de l'anglais", 'saupoudrée de mots hébreux',
  "Chanson de Pessa'h, glisse quelques mots en hébreu", 'Pour Pourim.\nQuelques mots en hébreu', 'chanson pas triste avec quelques mots d’hébreu',
  "pas d'anglais, mais quelques mots en hébreu", 'quelques mots en anglais et en hébreu', 'a few words in Hebrew', 'some Yiddish expressions',
  'a bit of Spanish please', 'une chanson sur Hanouka', 'Chanson pour Hanouka avec les bougies, le sévivon et les beignets',
  'Pour Roch Hachana, Chana tova à toute la famille, pomme et miel', 'Bar mitsva de mon petit-fils, Mazal tov !',
  'Chabbat chalom, les bougies du vendredi soir', 'une chanson en hébreu', 'chanson en hebreu pour maman', 'une chanson hébraïque',
  'une chanson anglaise des années 60', 'le refrain en hébreu', 'des paroles en hébreu', 'des chansons en yiddish de mon enfance',
  'a song in Hebrew', 'a little Hebrew song', "sans un mot d'hébreu", 'surtout pas un mot en anglais', "pas d'hébreu",
  'no Hebrew words please', 'quelques mots pour mes amis anglais', 'quelques mots doux pour mamie', 'Un peu de douceur pour ma fille',
  'quelques mots en français', 'quelques mots en allemand', 'quelques mots', "l'hébreu de ma grand-mère", 'Chanson israélienne joyeuse',
  'une chanson avec des mots simples', '', '   ', 'quelques mots en anglais et quelques mots en hébreu', "quelques mots d'hébreu",
  'a few English words', 'quelques mots en anglais', 'jamais de mots en hébreu, mais un peu de yiddish',
  "Pour mes 80 ans (avec un peu d'arabe) et quelques mots en hébreu", 'sans quelques mots d’hébreu', 'Hébreu : quelques mots',
  `${'une chanson douce pour maman, '.repeat(60)}avec quelques mots en hébreu`.slice(-2000), 'quelques mots '.repeat(150), 'des '.repeat(500),
  ...DESCRIBING,
  "Une chanson qui parle de Hanouka avec quelques mots d'hébreu", 'Mamie voulait quelques mots en yiddish',
  'Pour notre famille mélangée de français et d’italien', 'my mom speaks a little Hebrew',
];

test('site : inferMix donne le même résultat que le Worker', () => {
  for (const d of DESCRIPTIONS) {
    for (const lang of ['fr', 'he', 'en', 'es', undefined]) {
      assert.equal(inferMix(d, lang), workerInferMix(d, lang), `${JSON.stringify(d)} (${lang})`);
    }
  }
  for (const v of [null, undefined, 42, {}, ['quelques mots en hébreu']]) assert.equal(inferMix(v, 'fr'), '');
});

test('site : aucune expression régulière avec « lookbehind » (vieux iPhone)', () => {
  const files = readdirSync(new URL('../../site/js/', import.meta.url)).filter((f) => f.endsWith('.js'));
  for (const f of ['langues.js', 'synchro.js', 'ui.js', 'app.js', 'api.js', 'clip.js']) assert.ok(files.includes(f), f);
  for (const f of files) {
    const src = readFileSync(new URL(`../../site/js/${f}`, import.meta.url), 'utf8');
    assert.ok(!/\(\?<[!=]/.test(src), `lookbehind dans site/js/${f}`);
  }
});

// ---------- idées d'expressions ----------

test('site : le lexique des idées est à jour (généré depuis le lexique du pipeline)', () => {
  assert.equal(readFileSync(TARGET, 'utf8'), build(JSON.parse(readFileSync(SOURCE, 'utf8'))),
    'lance : node scripts/site-lexique.mjs');
});

const top = (desc, n = 8, lang = 'fr', mix = 'he') => ideasFor(lang, mix, desc).items.slice(0, n).map((i) => i.text);

test('idées : Hanouka d’abord pour une chanson de Hanouka, aucune autre fête', () => {
  const r = ideasFor('fr', 'he', "Une chanson sur Hanouka avec quelques mots d'hébreu");
  assert.equal(r.theme, 'Hanouka');
  assert.equal(r.title, 'pour Hanouka');
  const first = r.items.slice(0, 8).map((i) => i.text);
  for (const want of ["'Hanouka", "'Hag 'Hanouka saméa'h", 'Sévivon', "'Hanoukia", 'Nès gadol haya cham']) assert.ok(first.includes(want), `${want} dans ${first}`);
  const all = r.items.map((i) => i.text);
  for (const other of ["Pessa'h", 'Chana tova', "Pourim saméa'h", 'Chabbat chalom', 'Gam zou lé-tova']) assert.ok(!all.slice(0, 8).includes(other), other);
  // Sens exact affiché avec chaque idée.
  assert.match(r.items.find((i) => i.text === 'Sévivon').sens, /toupie/);
  assert.match(r.items.find((i) => i.text === 'Nès gadol haya cham').sens, /grand miracle/);
});

test('idées : chaque fête a les siennes (mots-clés usuels, avec ou sans accents)', () => {
  const cases = [
    ['Seder de Pessah en famille', ["Pessa'h", "'Hag Pessa'h saméa'h"]],
    ['pour la Pâque juive', ["Pessa'h", "'Hag Pessa'h saméa'h"]],
    ['Roch Hachana, le nouvel an juif', ['Chana tova', 'Chana tova ou-métouka']],
    ['Pourim et ses déguisements', ['Pourim', "Pourim saméa'h"]],
    ['le vendredi soir, shabbat', ['Chabbat chalom']],
    ['Souccot dans la soucca', ['Souccot']],
    ['Tou Bichvat, le nouvel an des arbres', ['Tou Bichvat']],
    ['la bar mitsva de mon petit-fils', ['Bar mitsva', 'Mazal tov']],
    ['bat-mitsva de Léa', ['Bat mitsva', 'Mazal tov']],
    ['Le mariage de ma petite-fille', ['Mazal tov', 'Siman tov ou-mazal tov', "Lé'haïm"]],
    ['Chanukah avec les petits', ["'Hanouka", "'Hag 'Hanouka saméa'h"]],
    ['Hanoukka', ["'Hanouka"]],
  ];
  for (const [desc, wanted] of cases) {
    const first = top(desc, 8);
    for (const w of wanted) assert.ok(first.includes(w), `${desc} : ${w} attendu dans ${first.join(' | ')}`);
  }
  assert.deepEqual(themesOf('Une chanson pour Hanouka et Pessa’h').map((t) => t.key), ['hanouka', 'pessah']);
  assert.deepEqual(themesOf('une chanson pour maman'), []);
});

test('idées : aucune expression « toujours première », aucune fête sans qu’on en parle', () => {
  const descs = ['', 'Pour les 80 ans de maman', 'Hanouka', "Pessa'h", 'Pourim', 'Roch Hachana', 'Chabbat', 'mariage', 'naissance de Léa', 'merci papa'];
  const firsts = new Set(descs.map((d) => top(d, 1)[0]));
  assert.ok(firsts.size >= 7, [...firsts].join(' | '));
  // Sans fête dans la description : aucune expression propre à une fête.
  const plain = ideasFor('fr', 'he', 'Pour les 80 ans de maman').items.map((i) => i.text);
  for (const holiday of ["'Hanouka", 'Sévivon', "Pessa'h", 'Matsa', 'Chana tova', 'Pourim', 'Chabbat chalom', 'Kalla']) assert.ok(!plain.includes(holiday), holiday);
  assert.ok(plain.slice(0, 4).includes('Ad méa vé-essrim'), plain.slice(0, 4).join(' | '));
  // Saba et Amen sont aussi des mots français : jamais proposés seuls.
  for (const d of descs) assert.ok(!ideasFor('fr', 'he', d).items.some((i) => ['Saba', 'Amen'].includes(i.text)));
  // Expression déjà citée dans la description : en tête.
  assert.equal(top('Pour toute la famille : Chana tova !', 1)[0], 'Chana tova');
});

test('idées : graphies selon la langue chantée', () => {
  const he = ideasFor('he', '', 'Hanouka').items;
  assert.equal(he[0].text, 'חנוכה');
  assert.equal(he[0].latin, "'Hanouka");
  const en = ideasFor('en', 'he', 'Hanouka').items.map((i) => i.text);
  assert.ok(en.includes('Chag Chanukah sameach'), en.join(' | '));
  assert.ok(ideasFor('fr', 'yi', '').items.some((i) => i.text === 'Mazel tov'));
  assert.deepEqual(ideasFor('fr', '', 'Hanouka').items, []);
});

test('idées : le lexique du site garde le sens exact et l’alphabet hébreu de chaque entrée', () => {
  const lex = JSON.parse(readFileSync(SOURCE, 'utf8'));
  assert.equal(ENTRIES.length, lex.entrees.length);
  ENTRIES.forEach((e, i) => {
    assert.equal(e.fr, lex.entrees[i].affichage);
    assert.equal(e.he, lex.entrees[i].he);
    assert.equal(e.sens, lex.entrees[i].sens);
  });
});

test('idées : on compte les expressions du mélange déjà choisies (3 au plus)', () => {
  assert.equal(mixExpressionCount(["'Hag 'Hanouka saméa'h", 'Hag Hanouka sameah', 'Joyeux anniversaire mamie', 'Sévivon', 'מזל טוב'], 'he'), 4);
  assert.equal(mixExpressionCount(['Happy birthday', 'Mazal tov'], 'en'), 1);
  assert.equal(mixExpressionCount([], 'he'), 0);
});

test('idées : sans fête ni occasion, des mots de tous les jours, dans un ordre qui change', () => {
  const neutral = ['', 'Une chanson pour Lucie avec quelques mots d’hébreu', 'pour mon frère David, avec un peu d’hébreu',
    'Une chanson joyeuse sur le jardin de Paul', 'Pour ma sœur', 'Pour mon frère Paul qui part en voyage', 'Pour mes collègues'];
  const firsts = new Set(neutral.map((d) => top(d, 1)[0]));
  assert.ok(firsts.size >= 3, [...firsts].join(' | '));
  for (const d of ['', 'Pour mes collègues', 'Pour ma sœur']) {
    const all = ideasFor('fr', 'he', d).items.map((i) => i.text);
    for (const special of ["Yom houlédet saméa'h", 'Ani ohévèt otkha', 'Ani ohev otakh', 'Réfoua chéléma', 'Ima chéli']) assert.ok(!all.includes(special), `${d} : ${special}`);
  }
  // Une occasion : ses expressions d'abord, sans en épingler une.
  const birthdays = ['les 60 ans de Lucie', 'Pour les 80 ans de maman', 'Anniversaire de ma sœur', 'les 70 ans de papi'].map((d) => top(d, 1)[0]);
  assert.ok(new Set(birthdays).size >= 2, birthdays.join(' | '));
  // L'adjectif Saméa'h est reconnu dans les paroles, mais jamais proposé seul.
  assert.ok(!ideasFor('fr', 'he', 'Pourim, Hanouka, Pessa’h').items.some((i) => i.text === "Saméa'h"));
});

test('idées : le mariage, la naissance et Hanouka reconnus sous leurs formes courantes (pas le prénom Marie)', () => {
  const cases = [
    ['Pour la mariée, Sarah', 'mariage'], ['Ma fille se marie en juin', 'mariage'], ['Pour les jeunes mariés', 'mariage'],
    ['Ma petite-fille Léa vient de naître', 'naissance'], ['Pour Chanoukka', 'hanouka'], ['Joyeux Hanoukah', 'hanouka'],
  ];
  for (const [d, key] of cases) assert.deepEqual(themesOf(d).map((t) => t.key), [key], d);
  assert.deepEqual(themesOf('Pour les 60 ans de Marie'), []);
  const wedding = top('Pour la mariée, ma fille Léa', 8);
  for (const w of ['Mazal tov', 'Siman tov ou-mazal tov']) assert.ok(wedding.includes(w), wedding.join(' | '));
  // Prénom Marie : rien sur le mariage (vive les mariés...) en espagnol ou en italien.
  for (const mix of ['es', 'it']) assert.ok(!top('Pour les 60 ans de Marie', 20, 'fr', mix).some((t) => /novios|sposi/.test(t)), mix);
  // Une expression réservée à un évènement n'est proposée que s'il est cité.
  assert.ok(!top('', 20, 'fr', 'en').includes('Happy birthday'));
  assert.ok(top('Pour mes 60 ans', 20, 'fr', 'en').includes('Happy birthday'));
  assert.ok(top('Le mariage de Paul', 20, 'fr', 'it').includes('Evviva gli sposi'));
});

test('idées : titre lisible pour chaque fête ou évènement', () => {
  assert.equal(ideasFor('fr', 'he', 'le mariage de Sarah et Yoni').title, 'pour un mariage');
  assert.equal(ideasFor('fr', 'he', 'la naissance de Léa').title, 'pour une naissance');
  assert.equal(ideasFor('fr', 'he', 'la bar mitsva de Noé').title, 'pour une bar ou bat mitsva');
  assert.equal(ideasFor('fr', 'he', "Pessa'h en famille").title, "pour Pessa'h");
  assert.equal(ideasFor('fr', 'he', 'Pour maman').title, '');
  // Tou Bichvat a plus d'une expression à lui.
  assert.ok(top('Tou Bichvat', 2).includes("'Hag ha-Ilanot"), top('Tou Bichvat', 4).join(' | '));
});

test('nom de langue : « de yiddish », « d’hébreu »', () => {
  assert.equal(deLang('yi'), 'de yiddish');
  assert.equal(deLang('he'), "d'hébreu");
  assert.equal(deLang('ar'), "d'arabe");
  assert.equal(deLang('es'), "d'espagnol");
  assert.equal(deLang('it'), "d'italien");
});

// ---------- paroles synchronisées : même contrat que le Worker ----------

const LYRICS = [
  '[Couplet]\nUn\r\nDeux\n\n   \n  [Refrain]  \nTrois\r(x2)\n[Refrain] la la',
  '', null, '[Verse]\nהיום יום הולדת\n[Chorus]\nמזל טוב',
  "[Couplet]\nDans le jardin\nLes roses\n\n[Refrain]\n'Hag 'Hanouka saméa'h, on chante\nLa joie est là\n[ ]\n\t\n[Fin]",
];

test('vers chantés : le site numérote les vers comme le Worker', () => {
  for (const l of LYRICS) assert.deepEqual(lyricVerses(l), workerVerses(l), JSON.stringify(l));
});

test('horodatages : le site accepte et refuse les mêmes que le Worker', () => {
  const LYR = '[Couplet]\nUn\nDeux\n\n[Refrain]\nTrois\nQuatre';
  const ok = { v: 1, lines: [{ n: 0, t: 1, e: 2 }, { n: 1, t: 3, e: 4 }], confidence: 0.9 };
  const cases = [
    ok, null, undefined, 'x', 42, [], {}, { ...ok, v: 2 }, { ...ok, lines: [] }, { ...ok, confidence: 0.59 }, { ...ok, confidence: 1.2 },
    { ...ok, confidence: '0.9' }, { ...ok, lines: [{ n: 0.5, t: 1, e: 2 }] }, { ...ok, lines: [{ n: '0', t: 1, e: 2 }] },
    { ...ok, lines: [{ n: 0, t: 1, e: Infinity }] }, { ...ok, lines: [{ n: 0, t: 2, e: 2 }] }, { ...ok, lines: [{ n: 1, t: 1, e: 2 }, { n: 0, t: 3, e: 4 }] },
    { ...ok, lines: [{ n: 0, t: 5, e: 6 }, { n: 1, t: 3, e: 4 }] }, { ...ok, lines: [{ n: 0, t: 1, e: 2 }, null] }, { ...ok, lines: [{ n: 7, t: 1, e: 2 }] },
    { ...ok, lines: [{ n: 0, t: 100, e: 101 }] }, { v: 1, lines: [{ n: 0, t: 1.234, e: 2.5 }, { n: 3, t: 7, e: 9 }], confidence: 0.6 },
  ];
  for (const c of cases) {
    const w = sanitizeTiming(c, LYR, 60);
    const s = cleanTiming(c, LYR, 60);
    assert.equal(s === null, w === null, JSON.stringify(c));
    if (w) assert.deepEqual([...s.keys()], w.lines.map((x) => x.n));
  }
  // Ce que le Worker a nettoyé passe tel quel sur le site.
  const clean = sanitizeTiming({ v: 1, lines: [{ n: 0, t: 8.12, e: 11.5 }, { n: 2, t: 15, e: 18 }], confidence: 0.82 }, LYR, 64);
  assert.deepEqual([...cleanTiming(clean, LYR, 64)], [[0, { t: 8.12, e: 11.5 }], [2, { t: 15, e: 18 }]]);
  // Paroles changées depuis (moins de vers) : les vers en trop sont ignorés, pas décalés.
  assert.deepEqual([...cleanTiming(clean, 'Un seul vers', 64).keys()], [0]);
});

test('paroles : le sens de chaque vers suit son écriture majoritaire, pas son premier caractère', () => {
  const html = lyricsHtml('[Refrain]\nחנוכה, la fête des lumières\nנס גדול היה שם\nI love you אמא שלי היקרה\nBonjour', new Map([[0, { t: 1, e: 2 }]]));
  const dirs = [...html.matchAll(/class="ln[^"]*"[^>]*dir="(\w+)"/g)].map((m) => m[1]);
  assert.deepEqual(dirs, ['ltr', 'rtl', 'rtl', 'ltr']);
});
