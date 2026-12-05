// Vocalia : application d'une seule page (routage par #), sans framework.
import { api, ApiError, login, session, upload } from './api.js';
import { STYLES, VISUALS, clipSeconds, clock, cover, dateFr, esc, icon, labelOf, lyricsHtml, minutes, shortEta, toast } from './ui.js';

const $ = (sel, root = document) => root.querySelector(sel);
const view = $('#vue');
let current = { name: null, key: null, dirty: false, timer: null };
let state = null;
let pollTimer = null;
let lastFetch = 0;

// ---------- Données ----------
async function refresh(force = false) {
  if (!session.get()) return null;
  if (!force && state && Date.now() - lastFetch < 4000) return state;
  try {
    const prev = state;
    state = await api('/api/state');
    lastFetch = Date.now();
    notifyChanges(prev, state);
    schedulePoll();
    updateDot();
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 401) console.warn(e);
  }
  return state;
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (!state || document.hidden) return;
  const busy = state.queue && state.queue.length;
  pollTimer = setTimeout(async () => {
    await refresh(true);
    rerender();
  }, busy ? 15000 : 120000);
}

document.addEventListener('visibilitychange', async () => {
  if (!document.hidden && session.get()) {
    await refresh(true);
    rerender();
  } else schedulePoll();
});

const find = (id) => state && state.creations.find((c) => c.id === id);
const jobFor = (c) => c && state && state.queue.find((q) => q.target === c.id);

function notifyChanges(prev, next) {
  if (!prev) return;
  for (const c of next.creations) {
    const before = prev.creations.find((p) => p.id === c.id);
    if (!before || before.status === c.status) continue;
    const msg = {
      lyrics_ready: `Les paroles de « ${c.title || 'ta chanson'} » sont prêtes !`,
      ready: c.kind === 'clip' ? `Le clip de « ${c.title} » est prêt !` : `« ${c.title} » est prête, tu peux l'écouter !`,
      error: 'Une création a rencontré un souci.',
    }[c.status];
    if (msg) {
      toast(msg, 6000);
      if (navigator.vibrate) navigator.vibrate([60, 40, 60]);
      if (document.hidden && 'Notification' in window && Notification.permission === 'granted') new Notification('Vocalia', { body: msg, icon: 'icons/icon-192.png' });
    }
  }
}

function updateDot() {
  const dot = $('.tabbar .dot');
  if (dot) dot.hidden = !(state && state.queue.length);
  const busy = state && state.queue.length;
  document.title = busy ? 'Vocalia · en cours…' : 'Vocalia';
}

// ---------- Routage ----------
const routes = [
  [/^#\/connexion$/, () => viewLogin()],
  [/^#\/creer$/, () => viewCreate()],
  [/^#\/creations$/, () => viewLibrary()],
  [/^#\/chanson\/([a-z0-9]+)$/, (m) => viewSong(m[1])],
  [/^#\/chanson\/([a-z0-9]+)\/clip$/, (m) => viewClipNew(m[1])],
  [/^#\/clip\/([a-z0-9]+)$/, (m) => viewClip(m[1])],
  [/^#\/importer$/, () => viewImport()],
  [/^#\/aide$/, () => viewHelp()],
];

async function router() {
  const hash = location.hash || '#/creer';
  const logged = !!session.get();
  if (!logged && hash !== '#/connexion') return go('#/connexion', true);
  if (logged && hash === '#/connexion') return go('#/creer', true);
  $('#topbar').hidden = !logged;
  $('#tabbar').hidden = !logged;
  const tab = hash.startsWith('#/creations') || hash.startsWith('#/chanson') || hash.startsWith('#/clip') ? 'creations' : hash.startsWith('#/importer') ? 'creer' : hash.slice(2).split('/')[0];
  for (const a of document.querySelectorAll('[data-tab]')) {
    if (a.dataset.tab === tab) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  clearInterval(current.timer);
  current = { name: hash, key: null, dirty: false, timer: null };
  if (logged && !state) {
    view.innerHTML = '<div class="waiting" style="padding-top:20vh"><div class="vinyl" style="width:120px"></div></div>';
    await refresh(true);
  }
  for (const [re, fn] of routes) {
    const m = hash.match(re);
    if (m) {
      await fn(m);
      view.focus({ preventScroll: true });
      return;
    }
  }
  go('#/creer', true);
}

function go(hash, replace = false) {
  if (replace) history.replaceState(null, '', hash);
  else history.pushState(null, '', hash);
  router();
  window.scrollTo(0, 0);
}

function rerender() {
  if (current.dirty) return;
  const hash = location.hash;
  if (/^#\/(creations|chanson\/[a-z0-9]+|clip\/[a-z0-9]+|aide)$/.test(hash)) {
    for (const [re, fn] of routes) {
      const m = hash.match(re);
      if (m) return fn(m, true);
    }
  }
}

window.addEventListener('popstate', router);
window.addEventListener('hashchange', router);
window.addEventListener('vocalia:logout', () => {
  state = null;
  go('#/connexion', true);
});
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[href^="#/"]');
  if (a && !e.metaKey && !e.ctrlKey) {
    e.preventDefault();
    go(a.getAttribute('href'));
  }
});

function render(html, key) {
  if (key && current.key === key) return false;
  current.key = key || null;
  view.innerHTML = `<div class="fade-in">${html}</div>`;
  return true;
}

async function guard(btn, fn) {
  if (btn) btn.disabled = true;
  try {
    return await fn();
  } catch (e) {
    toast(e.message || 'Petit souci, réessaie.');
    return null;
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ---------- Connexion ----------
function viewLogin() {
  render(`
    <section class="login">
      <img class="logo-big" src="icons/icon-192.png" alt="" width="112" height="112">
      <div>
        <h1>Bonjour&nbsp;!</h1>
        <p class="lead">Entre ton mot de passe pour retrouver tes chansons.</p>
      </div>
      <form id="login-form" class="card" autocomplete="on">
        <label class="field" for="pw">Mot de passe</label>
        <div class="pw">
          <input id="pw" name="password" type="password" autocomplete="current-password" autocapitalize="none" required>
          <button type="button" class="icon-btn" id="pw-toggle" aria-label="Afficher le mot de passe">${icon('eye')}</button>
        </div>
        <button class="btn btn-main btn-block" type="submit">Entrer</button>
        <p class="notice err" id="login-err" hidden></p>
      </form>
    </section>`);
  const pw = $('#pw');
  $('#pw-toggle').onclick = () => {
    pw.type = pw.type === 'password' ? 'text' : 'password';
    pw.focus();
  };
  $('#login-form').onsubmit = async (e) => {
    e.preventDefault();
    const btn = e.submitter || $('#login-form button[type=submit]');
    btn.disabled = true;
    btn.innerHTML = '<span class="bars"><i></i><i></i><i></i></span> Un instant…';
    try {
      await login(pw.value);
      state = null;
      go('#/creer', true);
    } catch (err) {
      const box = $('#login-err');
      box.textContent = err.message;
      box.hidden = false;
      btn.disabled = false;
      btn.textContent = 'Entrer';
      pw.select();
    }
  };
  setTimeout(() => pw.focus(), 100);
}

// ---------- Création d'une chanson (pas à pas) ----------
const DRAFT = 'vocalia.brouillon';
const OCCASIONS = [
  ['Anniversaire', 'Pour l\'anniversaire de '],
  ['Mariage', 'Pour le mariage de '],
  ['Pour un enfant', 'Une chanson pour mon petit-enfant '],
  ['Fête des mères', 'Pour la fête des mères, pour dire merci à '],
  ['Un souvenir', 'En souvenir de '],
  ['Pour le plaisir', 'Une chanson joyeuse sur '],
];

function draft() {
  try {
    return { step: 0, description: '', style: '', voice: '', duration: 'standard', language: 'fr', mode: 'ia', lyrics: '', phrases: '', ...JSON.parse(sessionStorage.getItem(DRAFT) || '{}') };
  } catch {
    return { step: 0 };
  }
}
const saveDraft = (d) => sessionStorage.setItem(DRAFT, JSON.stringify(d));
const phraseCount = (d) => String(d.phrases || '').split('\n').filter((l) => l.trim()).length;

function viewCreate() {
  const d = draft();
  const steps = 5;
  const stepsBar = `<div class="steps" aria-hidden="true">${Array.from({ length: steps }, (_, i) => `<i class="${i <= d.step ? 'on' : ''}"></i>`).join('')}</div>`;
  const nav = (next = 'Suivant', canSkip = true) => `
    <div class="wizard-nav">
      ${d.step > 0 ? `<button class="btn btn-ghost" data-act="prev" aria-label="Étape précédente">${icon('back')}</button>` : ''}
      <button class="btn btn-main" data-act="next">${next}</button>
    </div>
    ${canSkip ? '<p style="text-align:center;margin:8px 0 0"><button class="skip-link" data-act="skip">Passer cette étape</button></p>' : ''}`;
  let body = '';
  if (d.step === 0) {
    body = `
      <p class="eyebrow">Nouvelle chanson</p>
      <h1>Raconte-moi ta <em>chanson</em></h1>
      <p class="lead">Pour qui ? Quelle occasion ? Des prénoms, des souvenirs, une ambiance… Tout est facultatif.</p>
      <div class="chips" style="margin:6px 0 14px">${OCCASIONS.map(([t], i) => `<button class="chip" data-occ="${i}">${esc(t)}</button>`).join('')}</div>
      <label class="field"><span class="sr-only">Description</span>
        <textarea id="desc" maxlength="2000" placeholder="Exemple : pour les 60 ans de Lucie, qui adore son jardin et les vacances en Bretagne avec ses petits-enfants.">${esc(d.description)}</textarea>
      </label>
      ${nav('Suivant', false)}
      <a class="import-card" href="#/importer">${icon('film')}<span><b>Tu as déjà une chanson&nbsp;?</b><small>Fais-en un clip vidéo à partir de ton fichier MP3.</small></span>${icon('back', 'go')}</a>`;
  } else if (d.step === 1) {
    body = `
      <p class="eyebrow">Étape 2 sur 5</p>
      <h2>Quel style de musique&nbsp;?</h2>
      <p class="muted">Choisis-en un, ou passe : Vocalia choisira pour toi.</p>
      <div class="choices styles">${STYLES.map(([k, name, sub, col]) => `
        <button class="choice" data-style="${k}" aria-pressed="${d.style === k}">
          <span class="disc" style="background:radial-gradient(circle, ${col} 0 30%, transparent 31%), repeating-radial-gradient(circle, ${col}55 0 2px, transparent 3px 6px)"></span>
          <b>${esc(name)}</b><small>${esc(sub)}</small>
        </button>`).join('')}</div>
      ${nav()}`;
  } else if (d.step === 2) {
    const voice = (k, label, sub) => `<button class="choice" data-voice="${k}" aria-pressed="${d.voice === k}"><b>${label}</b><small>${sub}</small></button>`;
    const dur = (k, label, sub) => `<button class="choice" data-duration="${k}" aria-pressed="${d.duration === k}"><b>${label}</b><small>${sub}</small></button>`;
    body = `
      <p class="eyebrow">Étape 3 sur 5</p>
      <h2>Qui chante&nbsp;?</h2>
      <div class="choices three">${voice('femme', 'Femme', 'voix féminine')}${voice('homme', 'Homme', 'voix masculine')}${voice('duo', 'Duo', 'à deux voix')}</div>
      <h2 style="margin-top:26px">Quelle durée&nbsp;?</h2>
      <div class="choices">${dur('courte', 'Courte', 'environ 1 minute')}${dur('standard', 'Normale', 'environ 3 minutes')}</div>
      <details style="margin-top:18px"><summary class="muted" style="cursor:pointer;font-weight:600">Chanter dans une autre langue</summary>
        <select id="lang" style="margin-top:10px">
          ${[['fr', 'Français'], ['en', 'Anglais'], ['es', 'Espagnol'], ['it', 'Italien'], ['de', 'Allemand'], ['pt', 'Portugais']].map(([k, l]) => `<option value="${k}" ${d.language === k ? 'selected' : ''}>${l}</option>`).join('')}
        </select>
      </details>
      ${nav()}`;
  } else if (d.step === 3) {
    body = `
      <p class="eyebrow">Étape 4 sur 5</p>
      <h2>Et les paroles&nbsp;?</h2>
      <div id="ia" ${d.mode === 'perso' ? 'hidden' : ''}>
        <p class="muted">Vocalia écrit les paroles pour toi. Tu pourras les lire et les changer avant de créer la musique.</p>
        <label class="field">Des phrases que tu aimerais entendre
          <span class="hint">Facultatif. Une phrase par ligne&nbsp;: elles seront chantées telles quelles, souvent dans le refrain.</span>
          <textarea id="phrases" maxlength="700" rows="4" placeholder="Exemple :&#10;Joyeux anniversaire mamie Jeanne&#10;Tu es notre soleil">${esc(d.phrases)}</textarea>
        </label>
      </div>
      <div id="own" ${d.mode === 'perso' ? '' : 'hidden'}>
        <p class="muted">Écris toutes tes paroles. Vocalia composera la musique dessus.</p>
        <label class="field">Tes paroles
          <span class="hint">Astuce : tu peux marquer les parties avec [Couplet] et [Refrain] sur une ligne à part.</span>
          <textarea id="own-lyrics" maxlength="4000" class="lyrics-edit" placeholder="[Couplet]&#10;…&#10;&#10;[Refrain]&#10;…">${esc(d.lyrics)}</textarea>
        </label>
      </div>
      <p style="margin:6px 0 0"><button class="skip-link" data-mode="${d.mode === 'perso' ? 'ia' : 'perso'}">${d.mode === 'perso' ? 'Finalement, laisser Vocalia écrire les paroles' : 'J\'ai déjà écrit toutes mes paroles'}</button></p>
      ${nav('Suivant', false)}`;
  } else {
    const row = (k, v) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`;
    body = `
      <p class="eyebrow">Dernière étape</p>
      <h2>On y va&nbsp;?</h2>
      <div class="card"><dl class="summary">
        ${row('Description', d.description ? `${d.description.slice(0, 60)}${d.description.length > 60 ? '…' : ''}` : 'au choix de Vocalia')}
        ${row('Style', labelOf(STYLES, d.style) || 'au choix de Vocalia')}
        ${row('Voix', { femme: 'une femme', homme: 'un homme', duo: 'en duo' }[d.voice] || 'au choix de Vocalia')}
        ${row('Durée', d.duration === 'courte' ? 'environ 1 minute' : 'environ 3 minutes')}
        ${row('Paroles', d.mode === 'perso' ? 'les tiennes' : phraseCount(d) ? `écrites par Vocalia, avec ${phraseCount(d) > 1 ? `tes ${phraseCount(d)} phrases` : 'ta phrase'}` : 'écrites par Vocalia')}
      </dl></div>
      <p class="muted small" style="margin-top:14px">${d.mode === 'perso' ? 'Ta chanson sera prête dans ' + minutes((state?.estimates?.[`song:${d.duration}`]) || 600) + '.' : 'Les paroles arrivent dans ' + minutes(state?.estimates?.lyrics || 300) + '. Tu pourras les lire et les changer avant de créer la musique.'}</p>
      <div class="wizard-nav">
        <button class="btn btn-ghost" data-act="prev" aria-label="Étape précédente">${icon('back')}</button>
        <button class="btn btn-main" data-act="go">${icon('sparkle')} ${d.mode === 'perso' ? 'Créer ma chanson' : 'Écrire mes paroles'}</button>
      </div>`;
  }
  render(`<div class="page-head">${stepsBar}${body}</div>`);

  const desc = $('#desc');
  if (desc) desc.oninput = () => { d.description = desc.value; saveDraft(d); };
  const own = $('#own-lyrics');
  if (own) own.oninput = () => { d.lyrics = own.value; saveDraft(d); };
  const phr = $('#phrases');
  if (phr) phr.oninput = () => { d.phrases = phr.value; saveDraft(d); };
  const lang = $('#lang');
  if (lang) lang.onchange = () => { d.language = lang.value; saveDraft(d); };

  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.occ) {
      const [title, start] = OCCASIONS[+t.dataset.occ];
      const text = desc.value.trim();
      if (!text || OCCASIONS.some(([, s]) => text === s.trim())) desc.value = start;
      else if (!text.toLowerCase().includes(title.toLowerCase())) desc.value = `${title} : ${text}`;
      for (const b of view.querySelectorAll('[data-occ]')) b.setAttribute('aria-pressed', b === t);
      d.description = desc.value;
      saveDraft(d);
      desc.focus();
      desc.setSelectionRange(desc.value.length, desc.value.length);
      return;
    }
    for (const key of ['style', 'voice', 'duration', 'mode']) {
      if (t.dataset[key] !== undefined) {
        const v = t.dataset[key];
        d[key] = key !== 'duration' && key !== 'mode' && d[key] === v ? '' : v;
        saveDraft(d);
        if (key === 'mode') {
          viewCreate();
          (d.mode === 'perso' ? $('#own-lyrics') : $('#phrases')).focus();
        } else {
          for (const b of view.querySelectorAll(`[data-${key}]`)) b.setAttribute('aria-pressed', b.dataset[key] === d[key]);
        }
        return;
      }
    }
    const act = t.dataset.act;
    if (act === 'prev') { d.step = Math.max(0, d.step - 1); saveDraft(d); viewCreate(); window.scrollTo(0, 0); }
    if (act === 'next' || act === 'skip') {
      if (act === 'next' && d.step === 3 && d.mode === 'perso' && !d.lyrics.trim()) { toast('Écris tes paroles, ou choisis « Vocalia les écrit ».'); return; }
      d.step = Math.min(4, d.step + 1); saveDraft(d); viewCreate(); window.scrollTo(0, 0);
    }
    if (act === 'go') {
      await guard(t, async () => {
        t.innerHTML = '<span class="bars"><i></i><i></i><i></i></span> C\'est parti…';
        const body = { description: d.description, style: d.style, voice: d.voice, duration: d.duration, language: d.language };
        if (d.mode === 'perso') body.lyrics = d.lyrics;
        else body.phrases = d.phrases;
        let song = await api('/api/songs', { method: 'POST', body });
        if (d.mode === 'perso') song = await api(`/api/songs/${song.id}/generate`, { method: 'POST' });
        sessionStorage.removeItem(DRAFT);
        await refresh(true);
        askNotifications();
        go(`#/chanson/${song.id}`);
      });
    }
  };
}

function askNotifications() {
  if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission().catch(() => {});
}

// ---------- Attente ----------
function waitingBlock(c, job, what) {
  const color = (STYLES.find((s) => s[0] === c.request?.style) || [0, 0, 0, '#ff6a55'])[3];
  const total = job ? job.totalSeconds : 600;
  const remaining = job ? job.remainingSeconds : total;
  if (job && job.held) {
    return `
    <div class="waiting">
      <div class="vinyl still" style="--label:${color}"></div>
      <p class="eyebrow">Demande bien reçue</p>
      <p class="eta">Bientôt</p>
      <p class="muted">La fabrication des clips est en train d'être mise au point. Ta demande est gardée&nbsp;: elle partira toute seule dès que ce sera prêt, sans que tu aies rien à refaire.</p>
      <p class="muted small">Tu peux fermer cette page&nbsp;: tout est gardé dans «&nbsp;Mes créations&nbsp;».</p>
    </div>`;
  }
  const queued = job && job.status === 'pending';
  const label = queued ? 'Dans la file d\'attente' : job && job.machine === 'waiting' ? 'En attente d\'une machine' : 'En cours de création';
  const late = job && job.late;
  return `
    <div class="waiting">
      <div class="vinyl" style="--label:${color}"></div>
      <p class="eyebrow"><span class="bars"><i></i><i></i><i></i></span>${label}</p>
      ${late ? `<p class="eta">Bientôt</p>
      <p class="muted">Ça prend plus longtemps que prévu&nbsp;: les machines de calcul gratuites sont très demandées en ce moment. ${esc(what)} arrive${what.endsWith('s') ? 'nt' : ''} dès que possible.</p>` : `
      <p class="eta" data-eta="${Date.now() + remaining * 1000}">${shortEta(remaining)}</p>
      <p class="muted">${esc(what)} arrive${what.endsWith('s') ? 'nt' : ''} dans <span data-eta-text>${minutes(remaining)}</span>.</p>`}
      <div class="progress" aria-hidden="true"><span data-progress="${total}" style="width:${Math.min(97, Math.max(4, 100 * (1 - remaining / (total + (queued ? remaining : 0)))))}%"></span></div>
      <p class="muted small">Tu peux fermer cette page&nbsp;: tout est gardé dans «&nbsp;Mes créations&nbsp;».</p>
    </div>`;
}

function liveEta() {
  clearInterval(current.timer);
  current.timer = setInterval(() => {
    const el = $('[data-eta]');
    if (!el) return;
    const left = (+el.dataset.eta - Date.now()) / 1000;
    el.textContent = left > 30 ? shortEta(left) : 'presque fini…';
    const t = $('[data-eta-text]');
    if (t) t.textContent = left > 30 ? minutes(left) : 'quelques instants';
  }, 15000);
}

function errorBlock(c) {
  return `<div class="notice err" style="margin:10px 0 16px">${esc(c.error || 'Un souci est survenu.')}</div>
    <div class="btn-stack"><button class="btn btn-main" data-act="retry">${icon('refresh')} Réessayer</button>
    <button class="btn btn-ghost" data-act="delete">${icon('trash')} Supprimer</button></div>`;
}

// ---------- Page d'une chanson ----------
function songHeader(c) {
  return `<a class="back" href="#/creations">${icon('back')} Mes créations</a>`;
}

function viewSong(id, fromPoll = false) {
  const c = find(id);
  if (!c) return render(`${songHeader()}<div class="empty"><h2>Chanson introuvable</h2><p class="muted">Elle a peut-être été supprimée.</p></div>`, `none-${id}`);
  const job = jobFor(c);
  const key = `${c.id}-${c.status}-${c.updatedAt}-${job ? job.status : ''}`;
  if (fromPoll && current.key === key) return;
  let html = songHeader(c);

  if (c.status === 'lyrics_pending') {
    html += `<div class="page-head"><h1>Ta chanson <em>s'écrit</em></h1></div>${waitingBlock(c, job, 'Tes paroles')}`;
    render(html, key);
    liveEta();
  } else if (c.status === 'lyrics_ready') {
    const opts = c.lyricsOptions || [];
    const idx = opts.findIndex((o) => o.lyrics === c.lyrics);
    html += `
      <div class="page-head">
        <p class="eyebrow">Tes paroles</p>
        <h1>Elles te plaisent&nbsp;?</h1>
        <p class="lead">Tu peux les garder, les modifier directement ici, ou demander d'autres paroles.</p>
      </div>
      <div class="stack">
        <label class="field">Titre<input type="text" id="title" maxlength="80" value="${esc(c.title)}"></label>
        ${opts.length > 1 ? `<div class="versions"><span class="muted small">Versions&nbsp;:</span>${opts.map((o, i) => `<button data-version="${i}" aria-pressed="${i === idx}">${i + 1}</button>`).join('')}</div>` : ''}
        <label class="field">Paroles<textarea id="lyrics" class="lyrics-edit" maxlength="4000">${esc(c.lyrics)}</textarea></label>
        ${c.error ? `<div class="notice err">${esc(c.error)}</div>` : ''}
        <button class="btn btn-main btn-block" data-act="generate">${icon('music')} Créer la musique</button>
        <div class="btn-row">
          <button class="btn btn-soft" data-act="new-lyrics">${icon('refresh')} D'autres paroles</button>
          <button class="btn btn-ghost" data-act="delete">${icon('trash')} Supprimer</button>
        </div>
        <p class="muted small" style="text-align:center">La musique prendra ${minutes(state.estimates?.[`song:${c.request.duration}`] || 600)}.</p>
      </div>`;
    render(html, key);
    const mark = () => { current.dirty = true; };
    $('#lyrics').oninput = mark;
    $('#title').oninput = mark;
  } else if (c.status === 'song_pending') {
    html += `<div class="page-head"><p class="eyebrow">${esc(c.title)}</p><h1>La musique <em>se compose</em></h1></div>${waitingBlock(c, job, 'Ta chanson')}`;
    render(html, key);
    liveEta();
  } else if (c.status === 'ready') {
    const clips = (c.clips || []).map(find).filter(Boolean);
    const imported = c.source === 'import';
    html += `
      <div class="song-hero page-head">
        <div class="cover">${cover(c.id, '', { text: false })}</div>
        <div><p class="eyebrow">${imported ? 'Ta chanson importée' : 'Ta chanson'}</p><h1 style="font-size:clamp(2rem,8vw,3rem)">${esc(c.title)}</h1>
        <p class="muted">${[imported ? 'Importée' : labelOf(STYLES, c.request.style) || 'Style libre', c.audio?.durationS ? clock(c.audio.durationS) : '', dateFr(c.createdAt)].filter(Boolean).join(' · ')}</p></div>
      </div>
      ${playerHtml(c)}
      <div class="btn-row" style="margin-top:14px">
        <a class="btn btn-soft" href="${esc(c.media?.download || '#')}" download>${icon('download')} Télécharger</a>
        <button class="btn btn-soft" data-act="share">${icon('share')} Partager</button>
      </div>
      <a class="btn btn-main btn-block" style="margin-top:12px" href="#/chanson/${c.id}/clip">${icon('film')} Créer le clip vidéo</a>
      ${clips.length ? `<h2 style="margin-top:30px">Ses clips</h2><div class="library">${clips.map(itemHtml).join('')}</div>` : ''}
      ${c.lyrics ? `<h2 style="margin-top:30px">Les paroles</h2>
      ${c.lyricsSource === 'reconnues' ? '<p class="muted small">Reconnues automatiquement pendant la création du clip&nbsp;: il peut y avoir des erreurs.</p>' : ''}
      <div class="lyrics-sheet">${lyricsHtml(c.lyrics)}</div>` : ''}
      <p style="text-align:center;margin-top:24px"><button class="skip-link" data-act="delete">Supprimer cette chanson</button></p>`;
    render(html, key);
    wirePlayer();
  } else {
    html += `<div class="page-head"><h1>${esc(c.title || 'Ta chanson')}</h1></div>${errorBlock(c)}`;
    render(html, key);
  }

  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.version !== undefined) {
      await guard(t, async () => {
        await api(`/api/songs/${id}/lyrics/choose`, { method: 'POST', body: { index: +t.dataset.version } });
        current.dirty = false;
        await refresh(true);
        current.key = null;
        viewSong(id);
      });
      return;
    }
    const act = t.dataset.act;
    if (act === 'generate') {
      await guard(t, async () => {
        const lyrics = $('#lyrics').value;
        const title = $('#title').value;
        if (lyrics !== c.lyrics || title !== c.title) await api(`/api/songs/${id}`, { method: 'PUT', body: { lyrics, title } });
        await api(`/api/songs/${id}/generate`, { method: 'POST' });
        current.dirty = false;
        await refresh(true);
        askNotifications();
        viewSong(id);
        window.scrollTo(0, 0);
      });
    } else if (act === 'new-lyrics') {
      if (current.dirty && !confirm('Tes modifications seront perdues. Demander d\'autres paroles ?')) return;
      await guard(t, async () => {
        await api(`/api/songs/${id}/lyrics`, { method: 'POST' });
        current.dirty = false;
        await refresh(true);
        viewSong(id);
        window.scrollTo(0, 0);
      });
    } else if (act === 'retry') {
      await guard(t, async () => {
        await api(`/api/creations/${id}/retry`, { method: 'POST' });
        await refresh(true);
        viewSong(id);
      });
    } else if (act === 'delete') {
      await removeCreation(t, c);
    } else if (act === 'share') {
      await share(c, t);
    }
  };
}

async function removeCreation(btn, c) {
  const what = c.kind === 'clip' ? 'ce clip' : `« ${c.title || 'cette chanson'} »${c.clips?.length ? ' et ses clips' : ''}`;
  if (!confirm(`Supprimer ${what} ? C'est définitif.`)) return;
  await guard(btn, async () => {
    await api(`/api/creations/${c.id}`, { method: 'DELETE' });
    current.dirty = false;
    await refresh(true);
    toast('Supprimé.');
    go('#/creations', true);
  });
}

async function share(c, btn) {
  const url = c.kind === 'clip' ? c.media?.download : c.media?.download;
  const ext = c.kind === 'clip' ? 'mp4' : 'mp3';
  const type = c.kind === 'clip' ? 'video/mp4' : 'audio/mpeg';
  await guard(btn, async () => {
    btn.innerHTML = '<span class="bars"><i></i><i></i><i></i></span> Préparation…';
    try {
      const blob = await (await fetch(url)).blob();
      const file = new File([blob], `${(c.title || 'vocalia').replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'vocalia'}.${ext}`, { type });
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], title: c.title });
      } else {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = file.name;
        a.click();
        toast('Ton téléphone ne sait pas partager directement : le fichier est téléchargé.');
      }
    } catch (e) {
      if (e.name !== 'AbortError') toast('Le partage n\'a pas marché, essaie « Télécharger ».');
    } finally {
      btn.innerHTML = `${icon('share')} Partager`;
    }
  });
}

function playerHtml(c) {
  return `
    <div class="player">
      <button class="play" data-play aria-label="Écouter">${icon('play')}</button>
      <div class="timeline">
        <input type="range" min="0" max="1000" value="0" step="1" aria-label="Position dans la chanson" data-seek>
        <div class="times"><span data-cur>0:00</span><span data-dur>${c.audio?.durationS ? clock(c.audio.durationS) : '--:--'}</span></div>
      </div>
      <audio preload="metadata" src="${esc(c.media?.audio || '')}"></audio>
    </div>`;
}

function wirePlayer() {
  const audio = $('.player audio');
  if (!audio) return;
  const btn = $('[data-play]');
  const seek = $('[data-seek]');
  const cur = $('[data-cur]');
  const dur = $('[data-dur]');
  let dragging = false;
  btn.onclick = (e) => {
    e.stopPropagation();
    if (audio.paused) audio.play().catch(() => toast('Lecture impossible pour le moment, réessaie.'));
    else audio.pause();
  };
  audio.onplay = () => { btn.innerHTML = icon('pause'); btn.setAttribute('aria-label', 'Pause'); };
  audio.onpause = () => { btn.innerHTML = icon('play'); btn.setAttribute('aria-label', 'Écouter'); };
  audio.onloadedmetadata = () => { dur.textContent = clock(audio.duration); };
  audio.ontimeupdate = () => {
    if (!dragging && audio.duration) seek.value = Math.round((1000 * audio.currentTime) / audio.duration);
    cur.textContent = clock(audio.currentTime);
  };
  audio.onerror = () => toast('Le son n\'a pas pu être chargé. Recharge la page.');
  seek.oninput = () => { dragging = true; if (audio.duration) cur.textContent = clock((seek.value / 1000) * audio.duration); };
  seek.onchange = () => { dragging = false; if (audio.duration) audio.currentTime = (seek.value / 1000) * audio.duration; };
}

// ---------- Clip ----------
const clipDraft = () => ({ visualStyle: 'realiste', format: '16:9', description: '' });

function clipOptionsHtml(d, placeholder) {
  return `
      <label class="field">Que doit-on voir&nbsp;? <span class="hint">Facultatif : sinon le clip s'inspire de la chanson et de ses paroles.</span>
        <textarea id="clip-desc" maxlength="2000" placeholder="${esc(placeholder || 'Exemple : une grand-mère et ses petits-enfants dans un jardin fleuri, puis sur une plage bretonne au coucher du soleil.')}">${esc(d.description)}</textarea>
      </label>
      <div><h2>Style des images</h2>
        <div class="choices styles">${VISUALS.map(([k, name, sub, col]) => `
          <button class="choice" data-visual="${k}" aria-pressed="${d.visualStyle === k}">
            <span class="disc" style="background:radial-gradient(circle, ${col} 0 30%, transparent 31%), repeating-radial-gradient(circle, ${col}55 0 2px, transparent 3px 6px)"></span>
            <b>${esc(name)}</b><small>${esc(sub)}</small></button>`).join('')}</div>
      </div>
      <div><h2>Format</h2>
        <div class="choices">
          <button class="choice with-icon" data-format="16:9" aria-pressed="${d.format === '16:9'}">${icon('screen')}<b>Horizontal</b><small>télé, ordinateur</small></button>
          <button class="choice with-icon" data-format="9:16" aria-pressed="${d.format === '9:16'}">${icon('phone')}<b>Vertical</b><small>WhatsApp, stories</small></button>
        </div>
      </div>`;
}

// Gère les tuiles style/format ; renvoie true si le clic a été traité.
function clipOptionClick(t, d) {
  if (t.dataset.visual) {
    d.visualStyle = t.dataset.visual;
    for (const b of view.querySelectorAll('[data-visual]')) b.setAttribute('aria-pressed', b.dataset.visual === d.visualStyle);
    return true;
  }
  if (t.dataset.format) {
    d.format = t.dataset.format;
    for (const b of view.querySelectorAll('[data-format]')) b.setAttribute('aria-pressed', b.dataset.format === d.format);
    return true;
  }
  return false;
}

// Message sous les options d'un clip : durée estimée, ou demande gardée tant que les clips sont en préparation.
function clipNotice(sec) {
  if (state.clipsReady === false) {
    return 'La fabrication des clips est encore en préparation&nbsp;: ta demande sera gardée et partira toute seule dès que ce sera prêt.';
  }
  return `Un clip demande beaucoup de calcul&nbsp;: il sera prêt dans <b>${minutes(sec)}</b>. Tu pourras fermer la page, il t'attendra dans «&nbsp;Mes créations&nbsp;».`;
}

function viewClipNew(songId) {
  const song = find(songId);
  if (!song || song.status !== 'ready') return go(`#/chanson/${songId}`, true);
  const d = clipDraft();
  const clipEst = clipSeconds(state.estimates, song.audio?.durationS || (song.request.duration === 'courte' ? 60 : 180));
  render(`
    <a class="back" href="#/chanson/${song.id}">${icon('back')} ${esc(song.title)}</a>
    <div class="page-head">
      <p class="eyebrow">Nouveau clip</p>
      <h1>Mets ta chanson en <em>images</em></h1>
      <p class="lead">De vraies petites scènes animées, calées sur la musique.</p>
    </div>
    <div class="stack">
      ${clipOptionsHtml(d)}
      <div class="notice info">${clipNotice(clipEst)}</div>
      <button class="btn btn-main btn-block" data-act="go">${icon('film')} Lancer le clip</button>
    </div>`);
  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t || clipOptionClick(t, d)) return;
    if (t.dataset.act === 'go') {
      await guard(t, async () => {
        d.description = $('#clip-desc').value;
        const clip = await api(`/api/songs/${songId}/clips`, { method: 'POST', body: d });
        await refresh(true);
        askNotifications();
        go(`#/clip/${clip.id}`, true);
      });
    }
  };
}

// ---------- Import d'une chanson (MP3) pour en faire un clip ----------
const AUDIO_EXT = { mp3: 'audio/mpeg', m4a: 'audio/mp4', mp4: 'audio/mp4', aac: 'audio/aac', wav: 'audio/wav', ogg: 'audio/ogg', oga: 'audio/ogg', flac: 'audio/flac', webm: 'audio/webm' };
const MAX_IMPORT = 30 * 1024 * 1024;

function audioType(file) {
  const ext = (file.name.match(/\.([a-z0-9]+)$/i) || [null, ''])[1].toLowerCase();
  const t = (file.type || '').toLowerCase();
  if (t.startsWith('audio/') && t !== 'audio/x-mpegurl') return t === 'audio/mp3' ? 'audio/mpeg' : t;
  return AUDIO_EXT[ext] || '';
}

function audioDuration(file) {
  return new Promise((resolve) => {
    const a = document.createElement('audio');
    const url = URL.createObjectURL(file);
    const done = (v) => { URL.revokeObjectURL(url); resolve(v); };
    a.preload = 'metadata';
    a.onloadedmetadata = () => done(isFinite(a.duration) ? a.duration : null);
    a.onerror = () => done(null);
    setTimeout(() => done(null), 8000);
    a.src = url;
  });
}

function viewImport() {
  const d = clipDraft();
  let picked = null; // { file, type, duration, url }
  const clipEst = (dur) => clipSeconds(state.estimates, dur);
  render(`
    <a class="back" href="#/creer">${icon('back')} Créer</a>
    <div class="page-head">
      <p class="eyebrow">Ta propre chanson</p>
      <h1>Un clip pour <em>ta chanson</em></h1>
      <p class="lead">Tu as déjà une chanson, en fichier MP3&nbsp;? Vocalia en fait un clip vidéo animé.</p>
    </div>
    <div class="stack">
      <label class="dropzone" id="drop">
        <input type="file" id="file" accept="audio/*,.mp3,.m4a,.wav,.aac,.ogg,.flac" class="sr-only">
        <span class="dz-icon">${icon('music')}</span>
        <b id="dz-title">Choisir ma chanson</b>
        <small id="dz-sub">Un fichier MP3 (ou M4A, WAV), 30 Mo au plus</small>
      </label>
      <div id="picked" hidden class="stack">
        <div class="player" id="preview"></div>
        <label class="field">Titre de la chanson<input type="text" id="imp-title" maxlength="80"></label>
      </div>
      ${clipOptionsHtml(d, 'Exemple : des amis qui dansent dans une guinguette au bord de l\'eau, des lampions, une nuit d\'été.')}
      <div class="notice info" id="imp-est">${clipNotice(clipEst(null))}</div>
      <div id="upload" hidden>
        <p class="muted small" id="up-text">Envoi de la chanson…</p>
        <div class="progress"><span id="up-bar" style="width:2%"></span></div>
      </div>
      <button class="btn btn-main btn-block" data-act="go" disabled>${icon('film')} Envoyer et créer le clip</button>
    </div>`);
  const input = $('#file');
  const goBtn = view.querySelector('[data-act=go]');
  input.onchange = async () => {
    const file = input.files && input.files[0];
    if (!file) return;
    const type = audioType(file);
    if (!type) return toast('Ce fichier n\'est pas un son. Choisis un fichier MP3.');
    if (file.size > MAX_IMPORT) return toast('Ce fichier est trop gros (30 Mo au plus).');
    const duration = await audioDuration(file);
    if (duration && duration > 8 * 60) return toast('La chanson est trop longue (8 minutes au plus).');
    if (picked) URL.revokeObjectURL(picked.url);
    picked = { file, type, duration, url: URL.createObjectURL(file) };
    $('#dz-title').textContent = file.name;
    $('#dz-sub').textContent = `${duration ? clock(duration) + ' · ' : ''}${(file.size / 1048576).toFixed(1).replace('.', ',')} Mo · toucher pour changer`;
    $('#drop').classList.add('done');
    $('#picked').hidden = false;
    $('#preview').outerHTML = playerHtml({ media: { audio: picked.url }, audio: { durationS: duration } }).replace('<div class="player">', '<div class="player" id="preview">');
    wirePlayer();
    const title = $('#imp-title');
    if (!title.value) title.value = file.name.replace(/\.[a-z0-9]{2,4}$/i, '').replace(/[_]+/g, ' ').trim().slice(0, 80);
    $('#imp-est').innerHTML = clipNotice(clipEst(duration));
    goBtn.disabled = false;
  };
  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t || clipOptionClick(t, d)) return;
    if (t.dataset.act !== 'go' || !picked) return;
    d.description = $('#clip-desc').value;
    const box = $('#upload');
    const bar = $('#up-bar');
    t.disabled = true;
    box.hidden = false;
    let song;
    try {
      song = await upload('/api/imports', picked.file, {
        'content-type': picked.type,
        'x-title': encodeURIComponent($('#imp-title').value.trim()),
        'x-file-name': encodeURIComponent(picked.file.name),
        'x-duration': picked.duration ? String(Math.round(picked.duration)) : '',
      }, (p) => {
        bar.style.width = `${Math.max(2, Math.round(p * 100))}%`;
        $('#up-text').textContent = p < 1 ? `Envoi de la chanson… ${Math.round(p * 100)} %` : 'Presque fini…';
      });
    } catch (err) {
      toast(err.message || 'L\'envoi a échoué, réessaie.');
      box.hidden = true;
      t.disabled = false;
      return;
    }
    try {
      const clip = await api(`/api/songs/${song.id}/clips`, { method: 'POST', body: d });
      URL.revokeObjectURL(picked.url);
      await refresh(true);
      askNotifications();
      go(`#/clip/${clip.id}`, true);
    } catch (err) {
      toast(err.message);
      await refresh(true);
      go(`#/chanson/${song.id}`, true);
    }
  };
}

function viewClip(id, fromPoll = false) {
  const c = find(id);
  if (!c) return render(`<a class="back" href="#/creations">${icon('back')} Mes créations</a><div class="empty"><h2>Clip introuvable</h2></div>`, `none-${id}`);
  const job = jobFor(c);
  const key = `${c.id}-${c.status}-${c.updatedAt}-${job ? job.status : ''}`;
  if (fromPoll && current.key === key) return;
  const song = find(c.songId);
  let html = `<a class="back" href="#/chanson/${c.songId}">${icon('back')} ${esc(song ? song.title : 'La chanson')}</a>`;
  if (c.status === 'pending') {
    html += `<div class="page-head"><p class="eyebrow">Clip · ${labelOf(VISUALS, c.request.visualStyle)}</p><h1>Ton clip <em>se tourne</em></h1></div>${waitingBlock(c, job, 'Ton clip')}`;
    render(html, key);
    liveEta();
  } else if (c.status === 'ready') {
    const vertical = c.request.format === '9:16';
    html += `
      <div class="page-head"><p class="eyebrow">Le clip</p><h1 style="font-size:clamp(2rem,8vw,3rem)">${esc(c.title)}</h1>
      <p class="muted">${labelOf(VISUALS, c.request.visualStyle)} · ${vertical ? 'vertical' : 'horizontal'} · ${dateFr(c.createdAt)}</p></div>
      <video class="clip" controls playsinline preload="metadata" ${c.media?.poster ? `poster="${esc(c.media.poster)}"` : ''} src="${esc(c.media?.video || '')}" ${vertical ? 'style="max-width:420px;margin:0 auto;display:block"' : ''}></video>
      <div class="btn-row" style="margin-top:14px">
        <a class="btn btn-main" href="${esc(c.media?.download || '#')}" download>${icon('download')} Télécharger</a>
        <button class="btn btn-soft" data-act="share">${icon('share')} Partager</button>
      </div>
      <p style="text-align:center;margin-top:24px"><button class="skip-link" data-act="delete">Supprimer ce clip</button></p>`;
    render(html, key);
  } else {
    html += `<div class="page-head"><h1>Ton clip</h1></div>${errorBlock(c)}`;
    render(html, key);
  }
  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.act === 'retry') await guard(t, async () => { await api(`/api/creations/${id}/retry`, { method: 'POST' }); await refresh(true); viewClip(id); });
    if (t.dataset.act === 'delete') await removeCreation(t, c);
    if (t.dataset.act === 'share') await share(c, t);
  };
}

// ---------- Mes créations ----------
function statusOf(c) {
  const job = jobFor(c);
  const eta = job ? ` · ${job.late ? 'bientôt' : shortEta(job.remainingSeconds)}` : '';
  switch (c.status) {
    case 'lyrics_pending': return `<span class="status wait"><span class="bars"><i></i><i></i><i></i></span>Paroles en cours${eta}</span>`;
    case 'lyrics_ready': return '<span class="status">Paroles à valider</span>';
    case 'song_pending': return `<span class="status wait"><span class="bars"><i></i><i></i><i></i></span>Musique en cours${eta}</span>`;
    case 'pending': return `<span class="status wait"><span class="bars"><i></i><i></i><i></i></span>Clip en cours${eta}</span>`;
    case 'ready': return `<span class="status ok">${icon('check')} Prêt${c.kind === 'clip' ? '' : 'e'}</span>`;
    default: return '<span class="status err">Souci</span>';
  }
}

function itemHtml(c) {
  const href = c.kind === 'clip' ? `#/clip/${c.id}` : `#/chanson/${c.id}`;
  return `<a class="item" href="${href}">
    <span class="thumb">${cover(c.kind === 'clip' ? c.songId : c.id, '', { text: false })}${c.kind === 'clip' ? `<span class="badge-film">${icon('film')}</span>` : ''}</span>
    <span><h3>${esc(c.kind === 'clip' ? `Clip · ${labelOf(VISUALS, c.request.visualStyle)}` : c.title || 'Nouvelle chanson')}</h3>
    <span class="meta">${dateFr(c.createdAt)}</span><br>${statusOf(c)}</span>
    ${icon('back', 'go')}
  </a>`;
}

function viewLibrary(_, fromPoll = false) {
  const items = state ? state.creations : [];
  const key = `lib-${items.map((c) => c.id + c.status + c.updatedAt).join('|')}-${(state?.queue || []).map((q) => q.status).join()}`;
  if (fromPoll && current.key === key) return;
  const songs = items.filter((c) => c.kind === 'song');
  const clipsOf = (s) => items.filter((c) => c.kind === 'clip' && c.songId === s.id);
  const html = `
    <div class="page-head"><p class="eyebrow">Ta bibliothèque</p><h1>Mes <em>créations</em></h1></div>
    ${songs.length ? `<div class="library">${songs.map((s) => {
      const clips = clipsOf(s);
      return itemHtml(s) + (clips.length ? `<div class="sub-items">${clips.map(itemHtml).join('')}</div>` : '');
    }).join('')}</div>
    <a class="import-card" href="#/importer">${icon('film')}<span><b>Un clip pour ta propre chanson</b><small>Envoie ton fichier MP3, Vocalia en fait un clip.</small></span>${icon('back', 'go')}</a>` : `
      <div class="empty"><div class="vinyl" style="margin:0 auto 22px"></div>
        <h2>Pas encore de chanson</h2><p class="muted">Ta première chanson t'attend&nbsp;!</p>
        <a class="btn btn-main" href="#/creer">${icon('plus')} Créer une chanson</a>
        <p style="margin-top:14px"><a class="skip-link" href="#/importer">ou faire un clip avec ma propre chanson</a></p></div>`}`;
  render(html, key);
  view.onclick = null;
}

// ---------- Aide ----------
function viewHelp() {
  const q = state?.quota;
  const est = state?.estimates || {};
  let quota = '';
  if (q && q.totalHours) {
    const left = Math.max(0, q.totalHours - q.usedHours);
    const songs = Math.floor((left * 3600) / (est['song:standard'] || 720));
    const clips = Math.floor((left * 3600) / clipSeconds(est, 180));
    const reset = q.refreshAt ? new Date(q.refreshAt).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }) : 'samedi';
    quota = `<div class="card"><h2>Ta réserve de la semaine</h2>
      <div class="meter" aria-hidden="true"><span style="width:${Math.min(100, (100 * left) / q.totalHours)}%"></span></div>
      <p style="margin-top:12px">Il te reste de quoi faire environ <b>${songs} chansons</b> ou <b>${clips} clip${clips > 1 ? 's' : ''}</b> de 3 minutes. La réserve se remplit à nouveau ${esc(reset)}.</p></div>`;
  }
  render(`
    <div class="page-head"><p class="eyebrow">Aide</p><h1>Comment ça <em>marche</em>&nbsp;?</h1></div>
    <div class="stack">
      ${quota}
      <div class="faq">
        <details open><summary>Créer une chanson</summary><p>Va dans «&nbsp;Créer&nbsp;», raconte en quelques mots pour qui et pour quelle occasion, choisis un style et une voix si tu veux. Vocalia écrit des paroles, tu les relis, tu peux les changer, puis la musique se crée. Une chanson prend ${minutes(est['song:standard'] || 720)}.</p></details>
        <details><summary>Créer un clip vidéo</summary><p>Depuis une chanson terminée, appuie sur «&nbsp;Créer le clip vidéo&nbsp;». Choisis le style des images et le format (vertical pour WhatsApp). Un clip demande beaucoup de calcul&nbsp;: compte ${minutes(clipSeconds(est, 180))} pour une chanson de 3 minutes.</p></details>
        <details><summary>Mettre Vocalia sur l'écran d'accueil</summary>
          <p><b>iPhone</b>&nbsp;: dans Safari, touche le bouton Partager (le carré avec une flèche), puis «&nbsp;Sur l'écran d'accueil&nbsp;».</p>
          <p><b>Android</b>&nbsp;: dans Chrome, touche le menu ⋮ puis «&nbsp;Ajouter à l'écran d'accueil&nbsp;» ou «&nbsp;Installer l'application&nbsp;».</p>
          <button class="btn btn-soft btn-sm" id="install" hidden>Installer Vocalia</button></details>
        <details><summary>Faire un clip avec ma propre chanson</summary><p>Dans «&nbsp;Créer&nbsp;», touche «&nbsp;Tu as déjà une chanson&nbsp;?&nbsp;», choisis ton fichier MP3 sur le téléphone, puis le style des images. La chanson est envoyée dans ton espace privé et le clip arrive quelques heures plus tard.</p></details>
        <details><summary>Glisser des phrases dans une chanson</summary><p>À l'étape «&nbsp;Et les paroles&nbsp;?&nbsp;», écris une ou quelques phrases que tu aimerais entendre, une par ligne (par exemple «&nbsp;Joyeux anniversaire mamie Jeanne&nbsp;»). Vocalia les place dans la chanson, souvent dans le refrain.</p></details>
        <details><summary>Envoyer une chanson sur WhatsApp</summary><p>Sur la page de la chanson ou du clip, touche «&nbsp;Partager&nbsp;» puis choisis WhatsApp. Si ton téléphone ne le propose pas, touche «&nbsp;Télécharger&nbsp;» puis envoie le fichier depuis WhatsApp.</p></details>
        <details><summary>Et si ça ne marche pas&nbsp;?</summary><p>Appuie sur «&nbsp;Réessayer&nbsp;». Si le souci continue, préviens Jonathan&nbsp;: rien n'est perdu.</p></details>
        <details><summary>Mes chansons sont-elles privées&nbsp;?</summary><p>Oui. Tes descriptions, paroles et chansons restent dans ton espace personnel, protégé par ton mot de passe. Elles ne servent à entraîner aucune intelligence artificielle.</p></details>
      </div>
      <button class="btn btn-ghost" id="logout">${icon('logout')} Se déconnecter</button>
    </div>`, `help-${q ? q.checkedAt : ''}`);
  $('#logout').onclick = () => {
    session.clear();
    state = null;
    go('#/connexion', true);
  };
  if (installEvent) {
    const b = $('#install');
    b.hidden = false;
    b.onclick = async () => { installEvent.prompt(); installEvent = null; b.hidden = true; };
  }
  view.onclick = null;
}

// ---------- Démarrage ----------
const onScroll = () => document.body.classList.toggle('scrolled', window.scrollY > 4);
window.addEventListener('scroll', onScroll, { passive: true });
onScroll();
let installEvent = null;
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  installEvent = e;
});
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
router();
