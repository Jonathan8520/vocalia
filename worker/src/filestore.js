// Stockage d'un fichier en morceaux de 2 Mo dans un Durable Object (une valeur fait 8 Mo au plus sur le plan gratuit),
// et lecture avec prise en charge des requêtes Range. Sans dépendance à Cloudflare, pour les tests.
export const CHUNK = 2 * 1024 * 1024;

export async function storeStream(storage, stream, maxBytes) {
  await storage.deleteAll();
  const reader = stream.getReader();
  let buf = new Uint8Array(CHUNK);
  let fill = 0;
  let size = 0;
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    let off = 0;
    size += value.byteLength;
    if (size > maxBytes) {
      await reader.cancel();
      await storage.deleteAll();
      return { ok: false, status: 413 };
    }
    while (off < value.byteLength) {
      const take = Math.min(CHUNK - fill, value.byteLength - off);
      buf.set(value.subarray(off, off + take), fill);
      fill += take;
      off += take;
      if (fill === CHUNK) {
        await storage.put(`c:${n++}`, buf);
        buf = new Uint8Array(CHUNK);
        fill = 0;
      }
    }
  }
  if (fill) await storage.put(`c:${n++}`, buf.slice(0, fill));
  if (!size) return { ok: false, status: 400 };
  await storage.put('meta', { size, chunks: n });
  return { ok: true, size };
}

export function parseRange(header, size) {
  const m = /^bytes=(\d*)-(\d*)$/.exec(header || '');
  if (!m || (!m[1] && !m[2])) return null;
  let start;
  let end;
  if (!m[1]) {
    start = Math.max(0, size - parseInt(m[2], 10));
    end = size - 1;
  } else {
    start = parseInt(m[1], 10);
    end = m[2] ? Math.min(parseInt(m[2], 10), size - 1) : size - 1;
  }
  if (start > end || start >= size) return { invalid: true };
  return { start, end };
}

export async function readResponse(storage, range, type) {
  const meta = await storage.get('meta');
  if (!meta) return new Response('Introuvable', { status: 404 });
  const r = range ? parseRange(range, meta.size) : null;
  if (r && r.invalid) return new Response(null, { status: 416, headers: { 'content-range': `bytes */${meta.size}` } });
  const start = r ? r.start : 0;
  const end = r ? r.end : meta.size - 1;
  let i = Math.floor(start / CHUNK);
  const last = Math.floor(end / CHUNK);
  const body = new ReadableStream({
    async pull(ctrl) {
      if (i > last) return ctrl.close();
      const chunk = await storage.get(`c:${i}`);
      const base = i * CHUNK;
      const from = Math.max(start - base, 0);
      const to = Math.min(end - base + 1, chunk.byteLength);
      ctrl.enqueue(chunk.slice(from, to));
      i += 1;
    },
  });
  const headers = { 'content-type': type || 'application/octet-stream', 'content-length': String(end - start + 1), 'accept-ranges': 'bytes' };
  if (r) headers['content-range'] = `bytes ${start}-${end}/${meta.size}`;
  return new Response(body, { status: r ? 206 : 200, headers });
}

