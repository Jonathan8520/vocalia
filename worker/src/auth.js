// Authentification : mot de passe unique (haché PBKDF2), jeton de session signé (HMAC).
import { b64url, b64urlDecode, hmac, safeEqual } from './util.js';

const enc = new TextEncoder();
export const SESSION_DAYS = 180;

// Format du secret SITE_PASSWORD_HASH : "pbkdf2$<itérations>$<sel base64url>$<hash base64url>".
// 20 000 itérations : environ 2 ms de CPU, compatible avec la limite de 10 ms du plan gratuit.
export async function hashPassword(password, saltBytes, iterations = 20000) {
  const norm = password.normalize('NFC').trim().toLowerCase();
  const key = await crypto.subtle.importKey('raw', enc.encode(norm), 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: saltBytes, iterations }, key, 256);
  return `pbkdf2$${iterations}$${b64url(saltBytes)}$${b64url(bits)}`;
}

export async function verifyPassword(password, stored) {
  if (typeof password !== 'string' || password.length > 200 || !stored) return false;
  const parts = stored.split('$');
  if (parts.length !== 4 || parts[0] !== 'pbkdf2') return false;
  const candidate = await hashPassword(password, b64urlDecode(parts[2]), parseInt(parts[1], 10));
  return safeEqual(candidate, stored);
}

export async function issueToken(env, now = Date.now()) {
  const data = { iat: now, exp: now + SESSION_DAYS * 864e5, v: env.SESSION_VERSION || '1' };
  const payload = b64url(enc.encode(JSON.stringify(data)));
  return { token: `${payload}.${await hmac(env.SESSION_SECRET, payload)}`, expires: data.exp };
}

export async function checkToken(env, token, now = Date.now()) {
  if (!token || typeof token !== 'string' || !env.SESSION_SECRET) return false;
  const [payload, sig] = token.split('.');
  if (!payload || !sig) return false;
  if (!safeEqual(sig, await hmac(env.SESSION_SECRET, payload))) return false;
  try {
    const data = JSON.parse(new TextDecoder().decode(b64urlDecode(payload)));
    return data.exp > now && data.v === (env.SESSION_VERSION || '1');
  } catch {
    return false;
  }
}

export function bearer(request) {
  const h = request.headers.get('authorization') || '';
  return h.startsWith('Bearer ') ? h.slice(7).trim() : null;
}

// URL signée pour un média : les balises <audio> et <video> ne peuvent pas envoyer d'en-tête.
export async function signMedia(env, path, ttlSeconds = 12 * 3600, now = Date.now()) {
  const exp = Math.floor(now / 1000) + ttlSeconds;
  const sig = await hmac(env.SESSION_SECRET, `${path}|${exp}`);
  return `${path}?exp=${exp}&sig=${sig}`;
}

export async function checkMedia(env, path, exp, sig, now = Date.now()) {
  if (!exp || !sig || !/^\d{1,12}$/.test(String(exp)) || parseInt(exp, 10) < Math.floor(now / 1000)) return false;
  return safeEqual(sig, await hmac(env.SESSION_SECRET, `${path}|${exp}`));
}

// Relais des fichiers d'une session précédente d'un clip (notebook de suite, phase 2) : la signature couvre le
// clip, le notebook et la version ; le notebook ajoute seulement &f=<fichier> (CLIP_PIPELINE 4.7, point 6).
export async function signPart(env, id, kernel, version, ttlSeconds = 72 * 3600, now = Date.now()) {
  const exp = Math.floor(now / 1000) + ttlSeconds;
  const sig = await hmac(env.SESSION_SECRET, `/api/media/${id}/part|${kernel}|${version}|${exp}`);
  return `/api/media/${id}/part?k=${encodeURIComponent(kernel)}&v=${encodeURIComponent(version)}&exp=${exp}&sig=${sig}`;
}

export async function checkPart(env, id, kernel, version, exp, sig, now = Date.now()) {
  if (!exp || !sig || !/^\d{1,12}$/.test(String(exp)) || parseInt(exp, 10) < Math.floor(now / 1000)) return false;
  return safeEqual(sig, await hmac(env.SESSION_SECRET, `/api/media/${id}/part|${kernel}|${version}|${exp}`));
}
