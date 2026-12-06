// Génère site/js/lexique.js à partir de kaggle/pipeline/data/lexique_hebreu.json : une seule source pour les
// expressions hébraïques (graphie d'affichage, alphabet hébreu, sens exact, thèmes) du site et du pipeline.
// Le site n'a pas d'étape de construction : le fichier généré est commité avec le reste du site.
//   node scripts/site-lexique.mjs           écrit le fichier
//   node scripts/site-lexique.mjs --check   vérifie qu'il est à jour (tests du Worker)
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
export const SOURCE = join(root, 'kaggle', 'pipeline', 'data', 'lexique_hebreu.json');
export const TARGET = join(root, 'site', 'js', 'lexique.js');

// Graphie internationale (chanson dans une autre langue en lettres latines) : même règle que lexicon_idea()
// dans kaggle/pipeline/langs.py, la première variante en lettres simples écrite avec « sh » ou « ch ».
const intlOf = (e) => (e.variantes || []).find((v) => /sh|ch/i.test(v) && /^[\x20-\x7e]+$/.test(v)) || e.affichage;

export function build(data = JSON.parse(readFileSync(SOURCE, 'utf8'))) {
  const themes = Object.fromEntries(Object.entries(data.themes || {}).map(([k, t]) => [k, { nom: t.nom, titre: t.titre || `pour ${t.nom}`, mots: t.mots_cles || [] }]));
  const entries = data.entrees.map((e) => {
    const x = { fr: e.affichage, he: e.he || '', sens: e.sens, th: e.themes || [] };
    const intl = intlOf(e);
    if (intl !== e.affichage) x.intl = intl;
    // Autres écritures, pluriel compris (Soufganiyot) : pour reconnaître une expression déjà choisie.
    const v = [...(e.variantes || []), ...(e.pluriel ? [e.pluriel.affichage, e.pluriel.he, ...(e.pluriel.variantes || [])].filter(Boolean) : [])];
    if (v.length) x.v = v;
    if (e.seul === false) x.seul = false; // homographe d'un mot français (Saba, Amen) : jamais proposé seul
    if (e.idee === false) x.idee = false; // reconnu dans les paroles (adjectif Saméa'h) mais jamais proposé
    return x;
  });
  return `// Fichier généré par scripts/site-lexique.mjs depuis kaggle/pipeline/data/lexique_hebreu.json : ne pas modifier à la main.
// fr : graphie d'affichage à la française ; intl : graphie internationale ; he : alphabet hébreu ; sens : sens exact ;
// th : thèmes (fêtes, évènements, occasions) ; v : autres écritures (pluriel compris) ; seul : false si le mot seul est aussi
// un mot français ; idee : false si le mot n'est jamais proposé comme idée. THEMES : nom, titre (« pour un mariage »), mots-clés.
export const THEMES = ${JSON.stringify(themes)};
export const ENTRIES = [
${entries.map((x) => `  ${JSON.stringify(x)},`).join('\n')}
];
`;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const text = build();
  if (process.argv.includes('--check')) {
    const now = readFileSync(TARGET, 'utf8');
    if (now !== text) {
      console.error('site/js/lexique.js n\'est pas à jour : lance node scripts/site-lexique.mjs');
      process.exit(1);
    }
    console.log('site/js/lexique.js à jour');
  } else {
    writeFileSync(TARGET, text);
    console.log(`site/js/lexique.js généré (${text.length} caractères)`);
  }
}
