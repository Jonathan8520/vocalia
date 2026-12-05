// Génère src/bootstrap_tpl.js à partir de kaggle/bootstrap.py (une seule source pour le gabarit du notebook).
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const tpl = readFileSync(join(here, '..', '..', 'kaggle', 'bootstrap.py'), 'utf8');
writeFileSync(join(here, '..', 'src', 'bootstrap_tpl.js'),
  `// Fichier généré par scripts/build.mjs depuis kaggle/bootstrap.py : ne pas modifier à la main.\nexport const BOOTSTRAP_TEMPLATE = ${JSON.stringify(tpl)};\n`);
console.log('src/bootstrap_tpl.js généré');
