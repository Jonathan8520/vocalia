// Site, chanson en cours : la ligne d'attente dit où en est la chanson d'après l'avancement de son notebook (file du
// Worker, entrée.progress), sans jargon ; « refait la musique » seulement si une seconde version a vraiment commencé.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { SONG_STEPS } from '../src/engine.js';
import { songStep } from '../../site/js/ui.js';

const JARGON = /kaggle|gpu|cpu|quota|notebook|session|phase|candidate|whisper|mp3|encod|synchro/i;
const job = (progress, extra = {}) => ({ kind: 'song', status: 'running', machine: 'running', progress, ...extra });

test('étape d’une chanson : une phrase simple pour chaque étape envoyée par le notebook', () => {
  for (const step of SONG_STEPS) {
    for (const done of [null, 1, 2]) {
      const text = songStep(job({ step, done, total: 2, at: 1 }));
      assert.ok(text.length > 10, `${step} ${done}`);
      assert.ok(!JARGON.test(text), text);
      assert.ok(text.startsWith('Un peu plus long') || text.includes('Vocalia'), text);
    }
  }
  assert.equal(songStep(job({ step: 'musique', done: 1, total: 2, at: 1 })), 'Vocalia compose la musique.');
  assert.equal(songStep(job({ step: 'controles', done: 1, total: 2, at: 1 })), 'Musique composée, Vocalia vérifie que les paroles s\'entendent bien.');
  assert.match(songStep(job({ step: 'synchro', at: 1 })), /paroles qui suivent la chanson/);
  assert.match(songStep(job({ step: 'encodage', at: 1 })), /^Presque fini/);
});

test('« refait la musique » seulement quand la seconde version a vraiment commencé', () => {
  const again = songStep(job({ step: 'musique', done: 2, total: 2, at: 1 }));
  assert.match(again, /refait la musique/);
  assert.match(again, /^Un peu plus long que prévu/);
  assert.match(songStep(job({ step: 'controles', done: 2, total: 2, at: 1 })), /^Nouvelle musique composée/);
  for (const p of [{ step: 'musique', done: 1, total: 2 }, { step: 'musique' }, { step: 'controles', done: 1 }, { step: 'synchro' }, { step: 'encodage' }]) {
    assert.doesNotMatch(songStep(job({ ...p, at: 1 })), /refait/, JSON.stringify(p));
  }
  // Seconde version seulement supposée par le Worker (pas d'avancement) : aucune étape, donc rien de « refait ».
  assert.equal(songStep(job(null, { second: true })), '');
});

test('pas d’étape sans avancement, en file, pour des paroles ou une étape inconnue', () => {
  assert.equal(songStep(null), '');
  assert.equal(songStep(undefined), '');
  assert.equal(songStep(job(null)), '');
  assert.equal(songStep(job({ step: 'musique', done: 1 }, { status: 'pending' })), '');
  assert.equal(songStep(job({ step: 'musique', done: 1 }, { kind: 'lyrics' })), '');
  assert.equal(songStep(job({ step: 'animation', done: 3, total: 10 })), '');
});

test('page d’attente : la phrase « refait la musique » ne vient que de songStep', () => {
  const app = readFileSync(new URL('../../site/js/app.js', import.meta.url), 'utf8');
  assert.doesNotMatch(app, /refait la musique/);
  assert.match(app, /songStep\(job\)/);
});
