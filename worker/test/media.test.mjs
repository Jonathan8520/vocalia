// Noms des fichiers téléchargés : un titre en hébreu (ou en arabe, ou fait d'emojis) doit donner un nom
// lisible et un en-tête HTTP valide (Cloudflare n'accepte que des octets Latin-1 dans les en-têtes).
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { test } from 'node:test';
import { contentDisposition, downloadNames } from '../src/util.js';

// worker.js importe les Durable Objects, qui dépendent du module « cloudflare:workers » absent sous Node.
registerHooks({
  resolve(spec, ctx, next) {
    if (spec === 'cloudflare:workers') return { url: 'data:text/javascript,export class DurableObject{}', shortCircuit: true };
    return next(spec, ctx);
  },
});
const { default: worker } = await import('../src/worker.js');
const { signMedia } = await import('../src/auth.js');

// Nom que le navigateur retiendra : filename* (RFC 6266) s'il le lit, sinon filename.
function parse(header) {
  const ascii = header.match(/filename="([^"]*)"/)[1];
  const star = decodeURIComponent(header.match(/filename\*=UTF-8''([^;\s]+)/)[1]);
  return { ascii, star };
}

test('titre en hébreu : nom lisible en hébreu, repli ASCII « Vocalia-chanson »', () => {
  assert.deepEqual(downloadNames('גם זו לטובה', 'Vocalia-chanson'), { unicode: 'גם-זו-לטובה', ascii: 'Vocalia-chanson' });
  // Nikoud et cantillation retirés, maqaf (trait d'union hébreu) changé en tiret.
  assert.equal(downloadNames('יוֹם הוּלֶדֶת שָׂמֵחַ').unicode, 'יום-הולדת-שמח');
  assert.equal(downloadNames('בית־ספר').unicode, 'בית-ספר');
  // Yiddish et arabe : mêmes règles.
  assert.equal(downloadNames('מאַזל טאָוו').unicode, 'מאזל-טאוו');
  assert.deepEqual(downloadNames('مبروك', 'Vocalia-chanson'), { unicode: 'مبروك', ascii: 'Vocalia-chanson' });
  // Titre mélangé : nom complet en Unicode, pas de titre amputé en ASCII.
  assert.deepEqual(downloadNames('Maman, גם זו לטובה', 'Vocalia-chanson'), { unicode: 'Maman-גם-זו-לטובה', ascii: 'Vocalia-chanson' });
});

test('titre en français : accents gardés en Unicode, repliés en ASCII', () => {
  assert.deepEqual(downloadNames('Gam zou lé-tova'), { unicode: 'Gam-zou-lé-tova', ascii: 'Gam-zou-le-tova' });
  assert.deepEqual(downloadNames('Lé’haïm, maman !'), { unicode: 'Lé-haïm-maman', ascii: 'Le-haim-maman' });
  assert.deepEqual(downloadNames('Mon cœur, Straße'), { unicode: 'Mon-cœur-Straße', ascii: 'Mon-coeur-Strasse' });
  assert.deepEqual(downloadNames('Joyeux anniversaire'), { unicode: 'Joyeux-anniversaire', ascii: 'Joyeux-anniversaire' });
  // Accents en forme décomposée (NFD) : recomposés, pas de signe combinant orphelin.
  assert.equal(downloadNames('Cafe\u0301 du matin').unicode, 'Café-du-matin');
});

test('titres vides ou dangereux : repli ou nettoyage', () => {
  for (const t of ['', '   ', null, undefined, '😀🎂🎉', '!!!', '\u200F\u202E']) {
    assert.deepEqual(downloadNames(t, 'Vocalia-chanson'), { unicode: 'Vocalia-chanson', ascii: 'Vocalia-chanson' }, JSON.stringify(t));
  }
  // Inversion bidirectionnelle (U+202E) retirée : pas de faux « .exe » affiché à l'envers.
  assert.equal(downloadNames('\u202Egnp.exe').unicode, 'gnp-exe');
  assert.equal(downloadNames('../../etc/passwd').unicode, 'etc-passwd');
  assert.equal(downloadNames('a/b\\c:d*e?f"g<h>i|j').ascii, 'a-b-c-d-e-f-g-h-i-j');
  // 60 caractères au plus, sans couper une lettre hors du plan de base (paire de substitution).
  const long = downloadNames('𐤀'.repeat(80)).unicode;
  assert.equal(Array.from(long).length, 60);
  assert.doesNotThrow(() => encodeURIComponent(long));
  assert.equal(downloadNames('a'.repeat(100)).ascii.length, 60);
});

test('en-tête Content-Disposition : 100 % ASCII et accepté par Headers', () => {
  for (const [title, ext, star, ascii] of [
    ['גם זו לטובה', 'mp3', 'גם-זו-לטובה.mp3', 'Vocalia-chanson.mp3'],
    ['Gam zou lé-tova', 'mp4', 'Gam-zou-lé-tova.mp4', 'Gam-zou-le-tova.mp4'],
    ['😀', 'mp3', 'Vocalia-chanson.mp3', 'Vocalia-chanson.mp3'],
    ["L'chaim (toujours)", 'mp3', 'L-chaim-toujours.mp3', 'L-chaim-toujours.mp3'],
  ]) {
    const h = contentDisposition(title, ext, 'Vocalia-chanson');
    assert.match(h, /^attachment; filename="[A-Za-z0-9_.-]+"; filename\*=UTF-8''[A-Za-z0-9%_.~-]+$/, h);
    assert.doesNotThrow(() => new Headers().set('content-disposition', h)); // refuse tout caractère > 0xFF
    assert.deepEqual(parse(h), { ascii, star });
  }
});

// ---------- par la vraie route du Worker ----------
const SECRET = 'secret-de-test';

function envWith(creations, store) {
  return {
    SESSION_SECRET: SECRET, KAGGLE_API_TOKEN: 'jeton-factice', KAGGLE_USERNAME: 'compte-factice',
    HUB: { idFromName: () => 'vocalia', get: () => ({ get: async (id) => creations[id] || null }) },
    FILES: { idFromName: (id) => id, get: (id) => ({ fetch: async () => new Response(store[id] || 'x', { headers: { 'content-type': 'audio/mpeg' } }) }) },
  };
}

async function download(env, id, kind) {
  const url = `https://api.exemple${await signMedia(env, `/api/media/${id}/${kind}`)}`;
  const res = await worker.fetch(new Request(url), env);
  const cd = res.headers.get('content-disposition');
  return { res, names: cd && parse(cd) };
}

test('route de téléchargement : chanson importée au titre hébreu', async () => {
  const env = envWith({
    imp0000001: { id: 'imp0000001', kind: 'song', source: 'import', title: 'גם זו לטובה', audio: { store: 'files', file: 'chanson.mp3', mime: 'audio/mpeg' } },
    imp0000002: { id: 'imp0000002', kind: 'song', source: 'import', title: '🎂', audio: { store: 'files', file: 'x.m4a', mime: 'audio/mp4' } },
  }, { imp0000001: 'son' });
  let { res, names } = await download(env, 'imp0000001', 'audio-dl');
  assert.equal(res.status, 200);
  assert.equal(await res.text(), 'son');
  assert.deepEqual(names, { ascii: 'Vocalia-chanson.mp3', star: 'גם-זו-לטובה.mp3' });
  ({ names } = await download(env, 'imp0000002', 'audio-dl'));
  assert.deepEqual(names, { ascii: 'Vocalia-chanson.m4a', star: 'Vocalia-chanson.m4a' });
});

test('route de téléchargement : chanson et clip générés sur Kaggle', async () => {
  const real = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url).includes('ListKernelSessionOutput')) {
      return new Response(JSON.stringify({ files: ['chanson.mp3', 'clip.mp4'].map((f) => ({ fileName: f, url: `https://stockage.exemple/${f}` })) }));
    }
    return new Response('media', { headers: { 'content-length': '5' } });
  };
  try {
    const env = envWith({
      gen0000001: { id: 'gen0000001', kind: 'song', title: 'יום הולדת שמח', kernel: 'vocalia-c-gen0000001', audio: { version: 2, file: 'chanson.mp3' } },
      gen0000002: { id: 'gen0000002', kind: 'clip', title: 'גם זו לטובה', kernel: 'vocalia-v-gen0000002', video: { version: 1, file: 'clip.mp4' } },
      gen0000003: { id: 'gen0000003', kind: 'song', title: 'Gam zou lé-tova', kernel: 'vocalia-c-gen0000003', audio: { version: 1, file: 'chanson.mp3' } },
    }, {});
    let { res, names } = await download(env, 'gen0000001', 'audio-dl');
    assert.equal(res.status, 200);
    assert.deepEqual(names, { ascii: 'Vocalia-chanson.mp3', star: 'יום-הולדת-שמח.mp3' });
    ({ res, names } = await download(env, 'gen0000002', 'video-dl'));
    assert.equal(res.headers.get('content-type'), 'video/mp4');
    assert.deepEqual(names, { ascii: 'Vocalia-clip.mp4', star: 'גם-זו-לטובה.mp4' });
    ({ names } = await download(env, 'gen0000003', 'audio-dl'));
    assert.deepEqual(names, { ascii: 'Gam-zou-le-tova.mp3', star: 'Gam-zou-lé-tova.mp3' });
    // L'écoute (sans téléchargement) n'a pas d'en-tête de pièce jointe.
    ({ res } = await download(env, 'gen0000001', 'audio'));
    assert.equal(res.headers.get('content-disposition'), null);
  } finally {
    globalThis.fetch = real;
  }
});
