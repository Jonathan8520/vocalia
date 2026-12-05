// Durable Object « Files » : un objet par chanson importée (voir filestore.js).
import { DurableObject } from 'cloudflare:workers';
import { CHUNK, readResponse, storeStream } from './filestore.js';

export class Files extends DurableObject {
  async fetch(request) {
    const s = this.ctx.storage;
    if (request.method === 'PUT') {
      const max = parseInt(request.headers.get('x-max-bytes') || '0', 10) || CHUNK * 15;
      const r = await storeStream(s, request.body, max);
      return Response.json(r, { status: r.ok ? 200 : r.status });
    }
    if (request.method === 'DELETE') {
      await s.deleteAll();
      return Response.json({ ok: true });
    }
    return readResponse(s, request.headers.get('range'), request.headers.get('x-type'));
  }
}
