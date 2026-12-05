// Calcule la valeur du secret SITE_PASSWORD_HASH à partir d'un mot de passe lu sur l'entrée standard.
//   printf '%s' 'mot de passe' | node scripts/hash-password.mjs
import { hashPassword } from '../src/auth.js';

let input = '';
process.stdin.setEncoding('utf8');
for await (const chunk of process.stdin) input += chunk;
const password = input.replace(/\r?\n$/, '');
if (!password) {
  console.error('Mot de passe vide');
  process.exit(1);
}
process.stdout.write(await hashPassword(password, crypto.getRandomValues(new Uint8Array(16))));
