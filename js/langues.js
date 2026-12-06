// Langues des chansons, mélange de langues et idées d'expressions toutes prêtes.
// Contrat partagé avec le Worker : request.language (langue chantée) et request.mix
// (langue dont on glisse quelques mots « de temps en temps », '' = aucun mélange).
// Pas de « lookbehind » dans les expressions régulières : les iPhone d'avant iOS 16.4 ne le comprennent pas
// (le module entier refuserait de se charger).
import { ENTRIES as HE_ENTRIES, THEMES as HE_THEMES } from './lexique.js';

// Langue principale chantée (même liste que LANGUAGES dans worker/src/engine.js).
export const LANGUAGES = [
  ['fr', 'Français'], ['he', 'Hébreu'], ['en', 'Anglais'], ['es', 'Espagnol'],
  ['it', 'Italien'], ['de', 'Allemand'], ['pt', 'Portugais'],
];
// Langues dont on peut glisser quelques mots (même liste que MIX_LANGUAGES dans le Worker).
export const MIX_LANGUAGES = [['he', 'Hébreu'], ['en', 'Anglais'], ['es', 'Espagnol'], ['it', 'Italien'], ['ar', 'Arabe'], ['yi', 'Yiddish']];

const NAMES = { fr: 'français', he: 'hébreu', en: 'anglais', es: 'espagnol', it: 'italien', de: 'allemand', pt: 'portugais', ar: 'arabe', yi: 'yiddish' };
export const langName = (code) => NAMES[code] || NAMES.fr;
// « d'hébreu », « de yiddish », « d'anglais » (pour « quelques mots d'hébreu ») : pas d'élision devant le y.
export const deLang = (code) => (/^[aeiouh]/.test(langName(code)) ? `d'${langName(code)}` : `de ${langName(code)}`);

// Langue principale et mélange cohérents : jamais deux fois la même langue.
export function cleanLang(language, mix) {
  const lang = LANGUAGES.some(([k]) => k === language) ? language : 'fr';
  const m = MIX_LANGUAGES.some(([k]) => k === mix) && mix !== lang ? mix : '';
  return { language: lang, mix: m };
}

// « français », « français, avec quelques mots en hébreu », « hébreu ».
export function langSummary(language, mix) {
  const { language: l, mix: m } = cleanLang(language, mix);
  return m ? `${langName(l)}, avec quelques mots en ${langName(m)}` : langName(l);
}

// Le mélange reste léger : au plus 3 expressions glissées (demande de Jonathan : « juste quelques mots »).
export const MAX_MIX_IDEAS = 3;

// ---------- Idées d'expressions ----------
// Hébreu : le lexique du pipeline (site/js/lexique.js, généré depuis kaggle/pipeline/data/lexique_hebreu.json),
// fêtes juives comprises, en graphie d'affichage à la française ('Hanouka, Pessa'h, lé'haïm) : c'est le pipeline
// qui indique ensuite à la voix comment prononcer le « 'h ».
// Autres langues : fr = graphie à la française (chanson en français) ; intl = graphie internationale (chanson
// dans une autre langue) ; native = écriture d'origine, utilisée seulement dans une chanson en hébreu.
// tags : occasions qui font remonter l'idée quand la description en parle. Aucune idée n'est épinglée en tête.
const IDEAS = {
  yi: [
    { fr: 'Mazel tov', native: 'מזל טוב', sens: 'félicitations !', tags: ['anniv', 'mariage', 'enfant', 'fete'] },
    { fr: 'Mamélé', intl: 'Mamele', native: 'מאמעלע', sens: 'petite maman (mot tendre)', tags: ['maman', 'enfant'] },
    { fr: 'Boubélé', intl: 'Bubbele', native: 'בובעלע', sens: 'mon petit chou', tags: ['enfant'] },
    { fr: 'Hertsélé', intl: 'Hertsele', native: 'הערצעלע', sens: 'mon petit cœur', tags: ['amour', 'enfant'] },
    { fr: 'Zaï guézount', intl: 'Zay gezunt', native: 'זיי געזונט', sens: 'porte-toi bien', tags: ['reconfort', 'vie'] },
    { fr: 'Na\'hès', intl: 'Nakhes', native: 'נחת', sens: 'la fierté que donnent les enfants', tags: ['enfant', 'maman', 'anniv'] },
  ],
  ar: [
    { fr: 'Mabrouk', sens: 'félicitations !', tags: ['mariage', 'enfant', 'anniv', 'fete'] },
    { fr: 'Inch\'Allah', intl: 'Inshallah', sens: 'si Dieu le veut', tags: ['vie', 'reconfort'] },
    { fr: 'Hamdoulillah', intl: 'Alhamdulillah', sens: 'Dieu merci', tags: ['reconfort', 'vie'] },
    { fr: 'Habibi', sens: 'mon chéri', tags: ['amour', 'enfant'] },
    { fr: 'Yallah', intl: 'Yalla', sens: 'allez, on y va !', tags: ['fete'] },
    { fr: 'Ahlan wa sahlan', sens: 'bienvenue', tags: ['enfant', 'mariage'] },
  ],
  en: [
    { fr: 'Happy birthday', sens: 'joyeux anniversaire', tags: ['anniv'] },
    { fr: 'I love you', sens: 'je t\'aime', tags: ['amour', 'maman'] },
    { fr: 'Forever and ever', sens: 'pour toujours', tags: ['amour', 'mariage'] },
    { fr: 'Love you, Mom', sens: 'je t\'aime, maman', tags: ['maman'] },
    { fr: 'Cheers!', sens: 'santé !', tags: ['fete', 'mariage'] },
    { fr: 'Home sweet home', sens: 'on est si bien chez soi', tags: ['souvenir'] },
  ],
  es: [
    { fr: 'Feliz cumpleaños', sens: 'joyeux anniversaire', tags: ['anniv'] },
    { fr: 'Te quiero', sens: 'je t\'aime', tags: ['amour', 'maman', 'enfant'] },
    { fr: 'Mi corazón', sens: 'mon cœur', tags: ['amour', 'enfant'] },
    { fr: '¡Salud!', sens: 'santé !', tags: ['fete'] },
    { fr: 'Muchas gracias', sens: 'merci beaucoup', tags: ['maman', 'souvenir'] },
    { fr: '¡Vivan los novios!', sens: 'vive les mariés !', tags: ['mariage'] },
  ],
  it: [
    { fr: 'Tanti auguri', sens: 'tous mes vœux, joyeux anniversaire', tags: ['anniv', 'fete'] },
    { fr: 'Ti voglio bene', sens: 'je t\'aime (en famille)', tags: ['maman', 'enfant'] },
    { fr: 'Ti amo', sens: 'je t\'aime (en amour)', tags: ['amour', 'mariage'] },
    { fr: 'Amore mio', sens: 'mon amour', tags: ['amour'] },
    { fr: 'Cin cin', sens: 'tchin-tchin !', tags: ['fete', 'mariage'] },
    { fr: 'Evviva gli sposi', sens: 'vive les mariés !', tags: ['mariage'] },
  ],
};

// Mots de la description qui désignent une occasion (mêmes règles que OCCASION_WORDS dans kaggle/pipeline/langs.py).
const OCCASION_WORDS = [
  ['anniv', /anniversaire|\bans\b|bougie/],
  ['mariage', /mariage|mariee|marier|maries\b|se marie|noces|fianc|epouser|epousent/], // pas le prénom Marie
  ['enfant', /enfant|bebe|naissance|petit|fille|fils|berceuse/],
  ['maman', /maman|mere|mamie|grand-mere|mamy|papa|pere|parents|famille/],
  ['reconfort', /courage|epreuve|maladie|guerison|souvenir|deuil|confiance|reconfort/],
  ['amour', /amour|aime|cheri|coeur/],
  ['fete', /fete|chabbat|shabbat|repas|danse|soiree/],
  ['souvenir', /souvenir|merci|enfance|maison/],
  ['vie', /vie|avenir|projet|depart|nouveau/],
];
// Thèmes du lexique hébreu (mêmes familles que kaggle/pipeline/pronounce.py) : une expression propre à une fête
// n'est proposée que si la description parle de cette fête ; une expression propre au mariage, à la naissance ou à
// la bar-mitsva (Kalla, Sim'hat bat) seulement pour cet évènement.
const HOLIDAYS = new Set(['hanouka', 'pessah', 'roch_hachana', 'kippour', 'souccot', 'pourim', 'chabbat', 'tou_bichvat', 'chavouot', 'lag_baomer']);
const EVENTS = new Set(['mariage', 'naissance', 'bar_mitsva']);
const GENERIC = new Set(['fete', 'vie', 'amour', 'maman', 'famille', 'anniv', 'enfant', 'reconfort', 'souvenir']);
// Idées sans lien avec la description (pertinence nulle) : seulement des mots de tous les jours, sans occasion
// particulière (pas « joyeux anniversaire » ni « je t'aime » pour une chanson à des collègues). Même règle que
// NEUTRAL dans kaggle/pipeline/pronounce.py.
const NEUTRAL = new Set(['fete', 'vie', 'famille']);
// Expressions courantes : à pertinence égale (et non nulle), elles passent devant les mots plus rares.
const COMMON = new Set([
  "'Hag 'Hanouka saméa'h", "'Hanouka", 'Sévivon', "'Hanoukia", 'Nès gadol haya cham', 'Soufganiya',
  "'Hag Pessa'h saméa'h", "Pessa'h", 'Ma nichtana', 'Dayénou',
  'Chana tova', 'Chana tova ou-métouka', 'Roch Hachana', 'Pourim saméa\'h', 'Pourim', 'Souccot', 'Tou Bichvat',
  'Chabbat chalom', 'Chabbat', 'Bar mitsva', 'Bat mitsva',
  'Mazal tov', 'Siman tov ou-mazal tov', "Lé'haïm", "'Hag saméa'h", "Yom houlédet saméa'h", 'Ad méa vé-essrim',
  'Toda raba', 'Ima chéli', 'Néchama', 'Motek', "Sim'ha", 'Ahava', 'Kol hakavod', 'Baroukh haba', 'Lé-dor va-dor', 'Hava naguila',
]);

const fold = (s) => String(s || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
  .replace(/[’‘ʼ`´]/g, "'").replace(/œ/g, 'oe');
const plain = (t) => fold(t).replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const THEME_RES = Object.entries(HE_THEMES).map(([k, t]) => [k, t, t.mots.map((m) => new RegExp(`(?:^|[^a-z])${escapeRe(fold(m))}`))]);

// Fêtes et évènements juifs dont parle la description (« Hanouka », « Pâque juive », « bar mitsva »…).
// titre : fin du titre des idées (« pour Hanouka », « pour un mariage »).
export function themesOf(description) {
  const desc = fold(description);
  return THEME_RES.filter(([, , res]) => res.some((re) => re.test(desc))).map(([k, t]) => ({ key: k, nom: t.nom, titre: t.titre || `pour ${t.nom}` }));
}
const occasionsOf = (description) => new Set(OCCASION_WORDS.filter(([, re]) => re.test(fold(description))).map(([tag]) => tag));

const heIdea = (e) => ({ fr: e.fr, intl: e.intl, native: e.he, sens: e.sens, tags: e.th, forms: [e.fr, e.intl, e.he, ...(e.v || [])].filter(Boolean), seul: e.seul !== false, idee: e.idee !== false });
const HE_IDEAS = HE_ENTRIES.map(heIdea);
const listOf = (source) => (source === 'he' ? HE_IDEAS : (IDEAS[source] || []).map((it) => ({ ...it, forms: [it.fr, it.intl, it.native].filter(Boolean), seul: true })));

// Pertinence d'une expression hébraïque pour la description ; null si elle n'a rien à faire là
// (fête précise dont la description ne parle pas, mot propre à un évènement non cité).
function heScore(it, themes, occasions) {
  const th = new Set(it.tags);
  const tHit = [...th].filter((t) => themes.has(t)).length;
  const oHit = [...th].filter((t) => occasions.has(t)).length;
  if (!it.seul || !it.idee) return null; // Saba, Amen : aussi des mots français ; Saméa'h : un adjectif seul
  if (!tHit && [...th].some((t) => HOLIDAYS.has(t))) return null;
  if (!tHit && [...th].some((t) => EVENTS.has(t)) && ![...th].some((t) => GENERIC.has(t) && t !== 'fete')) return null;
  if (!tHit && !oHit && ![...th].some((t) => NEUTRAL.has(t))) return null;
  return 3 * tHit + oHit;
}

// Autres langues : une expression réservée à un évènement (« Happy birthday », « vive les mariés ! ») n'est
// proposée que si la description en parle (même règle que ideas() dans kaggle/pipeline/langs.py).
const ONLY_FOR = new Set(['anniv', 'mariage']);
function otherScore(it, occasions) {
  const hit = it.tags.filter((t) => occasions.has(t)).length;
  return !hit && it.tags.every((t) => ONLY_FOR.has(t)) ? null : hit;
}

// Petit hachage (FNV-1a) pour départager les idées de même pertinence : l'ordre change d'une description à
// l'autre (comme le hachage de la description dans le pipeline), aucune idée n'est « toujours première ».
function tieBreak(description, text) {
  let h = 0x811c9dc5;
  const s = `${description}|${text}`;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h;
}

// Idées pour une chanson : langue du mélange (ou hébreu pour une chanson en hébreu), triées par pertinence avec la
// description : d'abord celles qu'elle cite déjà, puis la fête ou l'évènement dont elle parle, puis l'occasion.
// Aucune idée n'est « toujours première » : à pertinence égale, l'ordre dépend de la description (tieBreak).
// Chaque idée renvoie le texte à ajouter (text), la graphie lisible (latin) et toutes ses formes (forms).
// theme : nom de la fête ou de l'évènement reconnu (« Hanouka ») ; title : fin du titre (« pour un mariage »).
export function ideasFor(language, mix, description = '') {
  const source = mix || (language === 'he' ? 'he' : '');
  const list = listOf(source);
  if (!list.length) return { lang: '', theme: '', title: '', items: [] };
  const descPlain = ` ${plain(description)} `;
  const occasions = occasionsOf(description);
  const found = source === 'he' ? themesOf(description) : [];
  const themes = new Set(found.map((t) => t.key));
  if (source === 'he') occasions.delete('mariage'); // le mariage est un thème du lexique, avec ses propres mots-clés
  const native = language === 'he' && (source === 'he' || source === 'yi');
  const items = [];
  list.forEach((it, i) => {
    const base = source === 'he' ? heScore(it, themes, occasions) : otherScore(it, occasions);
    if (base === null) return;
    // Déjà citée dans la description (« Chana tova à toute la famille ») : en tête.
    const named = it.forms.some((f) => plain(f).length > 3 && descPlain.includes(` ${plain(f)} `));
    // Graphie lisible par l'utilisatrice : à la française dans une chanson en français ou à côté de
    // l'alphabet hébreu ; sinon la graphie internationale, celle que la voix lira dans l'autre langue.
    const showNative = native && !!it.native;
    const latin = language === 'fr' || showNative ? it.fr : it.intl || it.fr;
    items.push({
      text: showNative ? it.native : latin,
      latin,
      native: showNative ? it.native : '',
      sens: it.sens,
      forms: it.forms,
      // Expression courante : devant les mots plus rares, à pertinence égale et seulement si elle a un lien avec la
      // description (sinon Mazal tov et Lé'haïm seraient toujours en tête d'une description neutre).
      score: (named ? 10 : 0) + base + (base > 0 && COMMON.has(it.fr) ? 0.5 : 0),
      tie: tieBreak(String(description || ''), it.fr),
      i,
    });
  });
  items.sort((a, b) => b.score - a.score || a.tie - b.tie || a.i - b.i);
  const theme = found.find((t) => HOLIDAYS.has(t.key)) || found[0];
  return { lang: source, theme: theme ? theme.nom : '', title: theme ? theme.titre : '', items };
}

// Comparaison tolérante (accents, voyelles hébraïques, ponctuation, casse) pour éviter les doublons.
export const phraseKey = (s) => fold(s).replace(/[^\p{L}\p{N}]+/gu, '');

// Nombre de phrases qui sont des expressions toutes prêtes de la langue du mélange (pour rester à 3 au plus).
export function mixExpressionCount(lines, mix) {
  const keys = new Set(listOf(mix).flatMap((it) => it.forms.map(phraseKey)));
  return lines.filter((l) => keys.has(phraseKey(l))).length;
}

// Écriture la plus probable d'un texte : 'rtl' si l'hébreu ou l'arabe domine, sinon 'ltr'.
export function mainDir(text) {
  const s = String(text || '');
  const rtl = (s.match(/[֐-׿؀-ۿיִ-﷿ﹰ-﻿]/g) || []).length;
  const ltr = (s.match(/[A-Za-zÀ-ɏ]/g) || []).length;
  return rtl > ltr ? 'rtl' : 'ltr';
}

// ---------- Mélange déduit de la description ----------
// Même règle que inferMix() dans worker/src/engine.js (le test worker/test/site.test.mjs vérifie qu'elles
// donnent le même résultat) : « Une chanson sur Hanouka avec quelques mots d'hébreu » demande un mélange ;
// « une chanson sur Hanouka » (le thème seul) ou « une chanson en hébreu » (langue entière) n'en demandent pas.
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
    const known = MIX_LANGUAGES.some(([k]) => k === code);
    if (known && code !== language) return code;
  }
  return '';
}
