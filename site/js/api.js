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

// Envoi d'un fichier avec suivi de la progression (fetch ne donne pas l'avancement de l'envoi).
export function upload(path, file, headers, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', BASE + path);
    const token = session.get();
    if (token) xhr.setRequestHeader('authorization', `Bearer ${token}`);
    for (const [k, v] of Object.entries(headers || {})) if (v) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
    xhr.onerror = () => reject(new ApiError('L\'envoi a été interrompu. Vérifie ta connexion et réessaie.', 0));
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { data = null; }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data);
      if (xhr.status === 401 && data && data.login) {
        session.clear();
        window.dispatchEvent(new CustomEvent('vocalia:logout'));
      }
      reject(new ApiError((data && data.error) || 'L\'envoi a échoué, réessaie.', xhr.status, data));
    };
    xhr.send(file);
  });
}
