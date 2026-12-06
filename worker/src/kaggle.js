// Client minimal de l'API Kaggle (même protocole que le SDK officiel kagglesdk) :
// POST JSON vers https://api.kaggle.com/v1/<service>/<méthode>, token "KGAT_…" en Bearer.
const BASE = 'https://api.kaggle.com/v1/';

export class KaggleError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export class Kaggle {
  constructor(env, fetchImpl = null) {
    this.token = env.KAGGLE_API_TOKEN;
    this.user = env.KAGGLE_USERNAME;
    // Jamais `this.fetch = fetch` : le moteur de Cloudflare refuse d'appeler fetch avec un autre `this`
    // (« Illegal invocation »), ce qui faisait échouer tous les appels à Kaggle en production.
    this.fetch = fetchImpl || ((...args) => fetch(...args));
  }

  async call(service, method, body, { redirect = 'follow' } = {}) {
    if (!this.token || !this.user) throw new KaggleError('Kaggle non configuré', 500);
    const res = await this.fetch(`${BASE}${service}/${method}`, {
      method: 'POST',
      redirect,
      headers: {
        authorization: `Bearer ${this.token}`,
        'content-type': 'application/json',
        'user-agent': 'vocalia-worker/1.0',
      },
      body: JSON.stringify(body || {}),
    });
    if (redirect === 'manual' && res.status >= 300 && res.status < 400) return res;
    const text = await res.text();
    if (!res.ok) throw new KaggleError(`${method} ${res.status} ${text.slice(0, 300)}`, res.status);
    return text ? JSON.parse(text) : {};
  }

  // Crée ou met à jour un notebook et lance une nouvelle version (mode batch).
  async push({ slug, title, code, gpu = true, internet = true, kernelSources = [], datasetSources = [], modelSources = [], timeoutSeconds }) {
    const body = {
      slug: `${this.user}/${slug}`,
      newTitle: title,
      text: code,
      language: 'python',
      kernelType: 'script',
      isPrivate: true,
      enableGpu: gpu,
      enableInternet: internet,
      kernelDataSources: kernelSources.map((s) => (s.includes('/') ? s : `${this.user}/${s}`)),
      datasetDataSources: datasetSources,
      modelDataSources: modelSources,
    };
    if (gpu) body.machineShape = 'NvidiaTeslaT4';
    if (timeoutSeconds) body.sessionTimeoutSeconds = timeoutSeconds;
    const r = await this.call('kernels.KernelsApiService', 'SaveKernel', body);
    if (r.error) throw new KaggleError(`SaveKernel : ${r.error}`, 400);
    return { version: r.versionNumber, url: r.url, kernelId: r.kernelId };
  }

  // Statut de la dernière version : QUEUED, RUNNING, COMPLETE, ERROR, CANCEL_REQUESTED, CANCEL_ACKNOWLEDGED.
  async status(slug) {
    const r = await this.call('kernels.KernelsApiService', 'GetKernelSessionStatus', { userName: this.user, kernelSlug: slug });
    // Enum protobuf : la valeur par défaut (QUEUED) est omise de la réponse, qui vaut alors {}.
    return { status: String(r.status || 'QUEUED').replace(/^KERNEL_WORKER_STATUS_/, ''), failure: r.failureMessage || '' };
  }

  // Liste des fichiers de sortie d'une version précise : [{fileName, url}].
  async outputs(slug, version) {
    const files = [];
    let pageToken;
    for (let i = 0; i < 5; i++) {
      const body = { userName: this.user, kernelSlug: slug, pageSize: 200 };
      if (version) body.versionLabel = `v${version}`;
      if (pageToken) body.pageToken = pageToken;
      const r = await this.call('kernels.KernelsApiService', 'ListKernelSessionOutput', body);
      files.push(...(r.files || []).map((f) => ({ fileName: f.fileName, url: f.url })));
      pageToken = r.nextPageToken;
      if (!pageToken) break;
    }
    return files;
  }

  async fileUrl(slug, version, fileName) {
    const f = (await this.outputs(slug, version)).find((x) => x.fileName === fileName);
    return f ? f.url : null;
  }

  async readJson(slug, version, fileName = 'result.json') {
    const url = await this.fileUrl(slug, version, fileName);
    if (!url) return null;
    const res = await this.fetch(url);
    if (!res.ok) throw new KaggleError(`lecture ${fileName} : ${res.status}`, res.status);
    return res.json();
  }

  async quota() {
    const r = await this.call('kernels.KernelsApiService', 'GetAcceleratorQuotaStatistics', {});
    const sec = (d) => parseFloat(String(d || '0').replace('s', '')) || 0;
    const g = r.gpuQuota || {};
    return {
      usedHours: sec(g.timeUsed) / 3600,
      totalHours: sec(g.totalTimeAllowed) / 3600,
      refreshAt: r.quotaRefreshTime || null,
    };
  }

  async remove(slug) {
    return this.call('kernels.KernelsApiService', 'DeleteKernel', { userName: this.user, kernelSlug: slug });
  }

  // Arrêt d'une session en cours (kagglesdk 0.1.39 : CancelKernelSession, kernel_session_id entier). Aucune réponse
  // de l'API utilisée ici (SaveKernel, GetKernelSessionStatus) ne donne cet identifiant : le Worker ne l'appelle
  // que si le notebook l'a lui-même transmis (session_id dans son avancement).
  async cancelSession(kernelSessionId) {
    if (!Number.isSafeInteger(kernelSessionId) || kernelSessionId <= 0) throw new KaggleError('identifiant de session invalide', 400);
    return this.call('kernels.KernelsApiService', 'CancelKernelSession', { kernelSessionId });
  }
}
