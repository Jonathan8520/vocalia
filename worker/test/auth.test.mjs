import assert from 'node:assert/strict';
import { test } from 'node:test';
import { checkMedia, checkToken, hashPassword, issueToken, signMedia, verifyPassword } from '../src/auth.js';

const env = { SESSION_SECRET: 'secret-de-test-assez-long-pour-hmac', SESSION_VERSION: '1' };

test('mot de passe : vérification, majuscules et espaces tolérés', async () => {
  const stored = await hashPassword('Tartelette', new Uint8Array(16).fill(7));
  assert.ok(await verifyPassword('tartelette', stored));
  assert.ok(await verifyPassword(' Tartelette ', stored));
  assert.ok(!(await verifyPassword('tartelettes', stored)));
  assert.ok(!(await verifyPassword('', stored)));
  assert.ok(!(await verifyPassword('x', 'mauvais-format')));
});

test('jeton de session : valide, falsifié, expiré, révoqué', async () => {
  const { token } = await issueToken(env, 1000);
  assert.ok(await checkToken(env, token, 2000));
  const [p, s] = token.split('.');
  assert.ok(!(await checkToken(env, `${p}x.${s}`, 2000)));
  assert.ok(!(await checkToken(env, token, 1000 + 181 * 864e5)));
  assert.ok(!(await checkToken({ ...env, SESSION_VERSION: '2' }, token, 2000)));
  assert.ok(!(await checkToken(env, null)));
});

test('URL de média signée', async () => {
  const now = Date.now();
  const u = await signMedia(env, '/api/media/abc123def/audio', 60, now);
  const q = new URL(`https://x${u}`).searchParams;
  assert.ok(await checkMedia(env, '/api/media/abc123def/audio', q.get('exp'), q.get('sig'), now));
  assert.ok(!(await checkMedia(env, '/api/media/autre1234/audio', q.get('exp'), q.get('sig'), now)));
  assert.ok(!(await checkMedia(env, '/api/media/abc123def/audio', q.get('exp'), q.get('sig'), now + 120_000)));
});
