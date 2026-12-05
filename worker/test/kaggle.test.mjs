// Le client Kaggle ne doit jamais appeler fetch avec un `this` qui n'est pas le global (erreur
// « Illegal invocation » du moteur de Cloudflare, qui ne se voit pas sous Node).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Kaggle } from '../src/kaggle.js';

test('fetch global appelé sans this étranger (Illegal invocation sous Cloudflare)', async () => {
  const real = globalThis.fetch;
  let seenThis = 'non appelé';
  globalThis.fetch = function (url) {
    seenThis = this;
    if (this !== undefined && this !== globalThis) throw new TypeError('Illegal invocation');
    return Promise.resolve(new Response(JSON.stringify({ gpuQuota: { timeUsed: '3600s', totalTimeAllowed: '108000s' }, quotaRefreshTime: 'x' })));
  };
  try {
    const k = new Kaggle({ KAGGLE_API_TOKEN: 't', KAGGLE_USERNAME: 'u' });
    const q = await k.quota();
    assert.equal(q.usedHours, 1);
    assert.equal(q.totalHours, 30);
    assert.ok(seenThis === undefined || seenThis === globalThis);
  } finally {
    globalThis.fetch = real;
  }
});
