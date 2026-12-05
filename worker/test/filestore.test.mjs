import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CHUNK, parseRange, readResponse, storeStream } from '../src/filestore.js';

class MemStorage {
  constructor() { this.m = new Map(); }
  async get(k) { return this.m.get(k); }
  async put(k, v) { this.m.set(k, v); }
  async deleteAll() { this.m.clear(); }
}

function streamOf(bytes, piece = 300_000) {
  let off = 0;
  return new ReadableStream({
    pull(ctrl) {
      if (off >= bytes.length) return ctrl.close();
      ctrl.enqueue(bytes.slice(off, off + piece));
      off += piece;
    },
  });
}

const data = Uint8Array.from({ length: CHUNK * 2 + 12345 }, (_, i) => (i * 7) % 251);

test('stockage en morceaux et relecture complète', async () => {
  const s = new MemStorage();
  const r = await storeStream(s, streamOf(data), CHUNK * 5);
  assert.deepEqual(r, { ok: true, size: data.length });
  assert.equal((await s.get('meta')).chunks, 3);
  const res = await readResponse(s, null, 'audio/mpeg');
  assert.equal(res.status, 200);
  assert.equal(res.headers.get('content-length'), String(data.length));
  assert.deepEqual(new Uint8Array(await res.arrayBuffer()), data);
});

test('lecture partielle (Range) à cheval sur deux morceaux', async () => {
  const s = new MemStorage();
  await storeStream(s, streamOf(data), CHUNK * 5);
  const start = CHUNK - 10;
  const res = await readResponse(s, `bytes=${start}-${start + 99}`, 'audio/mpeg');
  assert.equal(res.status, 206);
  assert.equal(res.headers.get('content-range'), `bytes ${start}-${start + 99}/${data.length}`);
  assert.deepEqual(new Uint8Array(await res.arrayBuffer()), data.slice(start, start + 100));
  const tail = await readResponse(s, 'bytes=-5', 'audio/mpeg');
  assert.deepEqual(new Uint8Array(await tail.arrayBuffer()), data.slice(-5));
  assert.equal((await readResponse(s, `bytes=${data.length + 5}-`, 'x')).status, 416);
  assert.deepEqual(parseRange('bytes=0-', 10), { start: 0, end: 9 });
});

test('fichier trop gros : refusé et rien ne reste', async () => {
  const s = new MemStorage();
  const r = await storeStream(s, streamOf(data), CHUNK);
  assert.equal(r.ok, false);
  assert.equal(r.status, 413);
  assert.equal(s.m.size, 0);
});
