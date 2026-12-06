// Durable Object unique (stockage SQLite, plan gratuit) : état cohérent, file des jobs,
// alarme toutes les minutes tant qu'un job est actif, limitation des tentatives de connexion.
import { DurableObject } from 'cloudflare:workers';
import { Engine, UserError } from './engine.js';
import { Kaggle } from './kaggle.js';

const TICK_MS = 60_000;

class DoStore {
  constructor(storage) {
    this.s = storage;
  }
  get(k) {
    return this.s.get(k);
  }
  put(k, v) {
    return this.s.put(k, v);
  }
  delete(k) {
    return this.s.delete(k);
  }
  list(prefix) {
    return this.s.list({ prefix });
  }
}

export class Hub extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    const files = { remove: (id) => env.FILES.get(env.FILES.idFromName(id)).fetch('https://files/', { method: 'DELETE' }) };
    this.engine = new Engine({ store: new DoStore(ctx.storage), kaggle: new Kaggle(env), files, env });
  }

  async wake(delayMs = 2000) {
    const current = await this.ctx.storage.getAlarm();
    const at = Date.now() + delayMs;
    if (!current || current > at) await this.ctx.storage.setAlarm(at);
  }

  async alarm() {
    let active = 0;
    try {
      const r = await this.engine.tick();
      active = r.active;
      if (r.log.length) console.log(r.log.join('\n'));
    } finally {
      if (active > 0) await this.ctx.storage.setAlarm(Date.now() + TICK_MS);
    }
  }

  // Appelé par le Cron Trigger : filet de sécurité si l'alarme s'était perdue.
  async cron() {
    const jobs = await this.engine.activeJobs();
    if (jobs.length) await this.wake(1000);
    else await this.engine.refreshQuota();
    return jobs.length;
  }

  // RPC appelées par le Worker
  state() {
    return this.engine.state();
  }
  async get(id) {
    return (await this.engine.store.get(`c:${id}`)) || null;
  }
  // Avancement d'un clip ou d'une chanson (POST du notebook sur progress_url, signature déjà vérifiée par le Worker).
  progress(jobId, body) {
    return this.engine.progress(jobId, body);
  }
  // Les erreurs « utilisateur » sont renvoyées comme valeurs (les propriétés d'une exception ne traversent pas le RPC).
  async act(action, args) {
    try {
      return await this.doAct(action, args);
    } catch (err) {
      if (err instanceof UserError) return { __error: err.message, status: err.status };
      throw err;
    }
  }

  async doAct(action, args) {
    const e = this.engine;
    const r = await ({
      createSong: () => e.createSong(args.input || {}),
      newLyrics: () => e.newLyrics(args.id),
      saveLyrics: () => e.saveLyrics(args.id, args.input || {}),
      chooseLyrics: () => e.chooseLyrics(args.id, args.index),
      generateSong: () => e.generateSong(args.id),
      createClip: () => e.createClip(args.id, args.input || {}),
      importSong: () => e.importSong(args),
      renameSong: () => e.renameSong(args.id, args.title),
      retry: () => e.retry(args.id),
      remove: () => e.remove(args.id),
    }[action] || (() => Promise.reject(new Error('action inconnue'))))();
    await this.wake();
    return r;
  }

  // Limitation des tentatives de connexion : 8 échecs par IP en 15 min, 40 échecs au total par heure.
  async loginAllowed(ip) {
    const now = Date.now();
    const per = (await this.ctx.storage.get(`rl:${ip}`)) || { n: 0, reset: now + 15 * 60_000 };
    const glob = (await this.ctx.storage.get('rl:*')) || { n: 0, reset: now + 3600_000 };
    if (per.reset < now) per.n = 0;
    if (glob.reset < now) glob.n = 0;
    return per.n < 8 && glob.n < 40;
  }

  async loginResult(ip, ok) {
    const now = Date.now();
    if (ok) {
      await this.ctx.storage.delete(`rl:${ip}`);
      return;
    }
    for (const [key, win] of [[`rl:${ip}`, 15 * 60_000], ['rl:*', 3600_000]]) {
      const cur = (await this.ctx.storage.get(key)) || { n: 0, reset: now + win };
      if (cur.reset < now) Object.assign(cur, { n: 0, reset: now + win });
      cur.n += 1;
      await this.ctx.storage.put(key, cur);
    }
  }
}
