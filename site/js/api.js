// Accès à l'API du Worker. Le jeton de session reste dans le navigateur (localStorage).
const BASE = (window.VOCALIA_CONFIG && window.VOCALIA_CONFIG.api) || '';
const KEY = 'vocalia.session';

export const session = {
  get() {
    try {
      const s = JSON.parse(localStorage.getItem(KEY) || 'null');
      return s && s.expires > Date.now() ? s.token : null;
    } catch {
      return null;
    }
  },
  set(data) {
    localStorage.setItem(KEY, JSON.stringify(data));
  },
  clear() {
    localStorage.removeItem(KEY);
  },
};

export class ApiError extends Error {
  constructor(message, status, data) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

export async function api(path, { method = 'GET', body } = {}) {
  const headers = {};
  const token = session.get();
  if (token) headers.authorization = `Bearer ${token}`;
  if (body !== undefined) headers['content-type'] = 'application/json';
  let res;
  try {
    res = await fetch(BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError('Pas de connexion Internet. Vérifie ton réseau et réessaie.', 0);
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    if (res.status === 401 && data && data.login) {
      session.clear();
      window.dispatchEvent(new CustomEvent('vocalia:logout'));
    }
    throw new ApiError((data && data.error) || 'Petit souci, réessaie dans un instant.', res.status, data);
  }
  return data;
}

export async function login(password) {
  const data = await api('/api/login', { method: 'POST', body: { password } });
  session.set(data);
  return data;
}
