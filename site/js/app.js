// Vocalia : application d'une seule page (routage par #), sans framework.
import { api, ApiError, login, session, upload } from './api.js';
import { STYLES, VISUALS, clipSeconds, clock, cover, dateFr, esc, icon, iso, labelOf, lyricsHtml, minutes, morph, shortEta, smoothDetails, songStep, toast } from './ui.js';
import { LANGUAGES, MAX_MIX_IDEAS, MIX_LANGUAGES, cleanLang, deLang, ideasFor, inferMix, langName, langSummary, mainDir, mixExpressionCount, phraseKey } from './langues.js';
import { cleanTiming, syncLyrics } from './synchro.js';
import { KEYS_FIRST, activeQueue, cap, cleanImportTitle, clipStage, clipsLeft, reserveText, importLanguage, karaokeNote, karaokeOf, keyLabel, keysGridHtml, keysOf, lyricsHeader, quotaTooLow, readyAtOf, readyFr, stageBars, stagesHtml, startsFr } from './clip.js';

const $ = (sel, root = document) => root.querySelector(sel);
const view = $('#vue');
let current = { name: null, key: null, dirty: false, timer: null };
let state = null;
let pollTimer = null;
let lastFetch = 0;

// ---------- Données ----------
// Durée prévue de la musique (courte ou standard), dans la file qu'elle prendra (GPU, ou CPU avec SONG_CPU).
const songEstimate = (duration) => state?.songEstimates?.[duration] || state?.estimates?.[`song:${duration}`] || 600;

async function refresh(force = false) {
  if (!session.get()) return null;
  if (!force && state && Date.now() - lastFetch < 4000) return state;
  try {
    const prev = state;
    state = await api('/api/state');
    lastFetch = Date.now();
    state.fetchedAt = lastFetch; // les restes de la file sont comptés depuis cet instant (horloge du téléphone)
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
  const busy = activeQueue(state.queue).length;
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
    if (!before) continue;
    // Fin de la première étape d'un clip : ses images clés sont visibles avant l'animation.
    const keysNow = c.kind === 'clip' && c.status === 'pending' && c.images && c.images.count;
    if (keysNow && !(before.images && before.images.count)) {
      alertUser('Les images de ton clip sont prêtes : viens les voir !');
      continue;
    }
    if (before.status === c.status) continue;
    const msg = {
      lyrics_ready: `Les paroles de «\u00a0${iso(c.title || 'ta chanson')}\u00a0» sont prêtes\u00a0!`,
      ready: c.kind === 'clip' ? `Le clip de «\u00a0${iso(c.title)}\u00a0» est prêt\u00a0!` : `«\u00a0${iso(c.title)}\u00a0» est prête, tu peux l'écouter\u00a0!`,
      error: 'Une création a rencontré un souci.',
    }[c.status];
    if (msg) alertUser(msg);
  }
}

function alertUser(msg) {
  toast(msg, 6000);
  if (navigator.vibrate) navigator.vibrate([60, 40, 60]);
  if (document.hidden && 'Notification' in window && Notification.permission === 'granted') new Notification('Vocalia', { body: msg, icon: 'icons/icon-192.png' });
}

function updateDot() {
  const dot = $('.tabbar .dot');
  const busy = !!state && activeQueue(state.queue).length > 0;
  if (dot) dot.hidden = !busy;
  document.title = busy ? 'Vocalia · en cours…' : 'Vocalia';
}

// ---------- Routage ----------
const routes = [
  [/^#\/connexion$/, () => viewLogin()],
  [/^#\/creer$/, () => viewCreate()],
  [/^#\/creations$/, (m, poll) => viewLibrary(m, poll)],
  [/^#\/chanson\/([a-z0-9]+)$/, (m, poll) => viewSong(m[1], poll)],
  [/^#\/chanson\/([a-z0-9]+)\/clip$/, (m) => viewClipNew(m[1])],
  [/^#\/clip\/([a-z0-9]+)$/, (m, poll) => viewClip(m[1], poll)],
  [/^#\/importer$/, () => viewImport()],
  [/^#\/aide$/, (m, poll) => viewHelp(m, poll)],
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
  syncLyrics(null); // détache les paroles synchronisées de la page précédente
  closeViewer(); // image d'un clip ouverte en grand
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
    const saved = JSON.parse(sessionStorage.getItem(DRAFT) || '{}');
    // Brouillon d'avant mixChosen : un mélange déjà présent avait été choisi à la main.
    if (saved.mixChosen === undefined) saved.mixChosen = !!saved.mix;
    const d = { step: 0, description: '', style: '', voice: '', duration: 'standard', language: 'fr', mix: '', mixChosen: false, mode: 'ia', lyrics: '', phrases: '', ...saved };
    return inferDraftMix({ ...d, ...cleanLang(d.language, d.mix) });
  } catch {
    return { step: 0, mix: '', mixChosen: false };
  }
}

// « Une chanson sur Hanouka avec quelques mots d'hébreu » : tant qu'elle n'a pas choisi elle-même le mélange,
// celui que demande sa description est pré-sélectionné (même règle que inferMix du Worker). Un choix fait à la
// main n'est jamais remplacé.
function inferDraftMix(d) {
  d.mixAsked = inferMix(d.description, d.language);
  d.mixInferred = false;
  if (!d.mixChosen) {
    d.mix = d.mixAsked;
    d.mixInferred = !!d.mix;
  }
  return d;
}
const saveDraft = (d) => sessionStorage.setItem(DRAFT, JSON.stringify(d));
const phraseLines = (d) => String(d.phrases || '').split('\n').filter((l) => l.trim());
const phraseCount = (d) => phraseLines(d).length;
const MAX_PHRASES = 6; // comme clampPhrases dans le Worker
const MAX_PHRASES_CHARS = 700; // maxlength de la zone « phrases »

// Bloc « Langue de la chanson » : langue chantée, mélange, et idées d'expressions.
function langChips(d) {
  const chip = (attr, k, label, on) => `<button class="chip" data-${attr}="${k}" aria-pressed="${on}">${esc(label)}</button>`;
  let note = '';
  if (d.mixInferred && d.mix) {
    note = `<p class="mix-note" role="status">${icon('check')}<span>Tu as demandé quelques mots ${esc(deLang(d.mix))} dans ta description&nbsp;: c'est noté.</span></p>`;
  } else if (d.mixChosen && !d.mix && d.mixAsked) {
    // Choix explicite « Aucune » : envoyé au Worker (mixChosen), qui ne relit alors pas la description.
    note = `<p class="hint">Tu as choisi «&nbsp;Aucune&nbsp;»&nbsp;: pas de mots ${esc(deLang(d.mixAsked))} dans la chanson, même si ta description en parle.</p>`;
  }
  return `
    <h3>Elle chante en…</h3>
    <div class="chips" role="group" aria-label="Langue de la chanson">${LANGUAGES.map(([k, l]) => chip('lang', k, l, d.language === k)).join('')}</div>
    <h3>Glisser quelques mots d'une autre langue</h3>
    <p class="hint">Juste quelques petites expressions au milieu de la chanson (trois au plus), choisies selon le thème. Tu peux aussi l'écrire dans ta description, par exemple «&nbsp;avec quelques mots d'hébreu&nbsp;».</p>
    <div class="chips" role="group" aria-label="Langue des quelques mots glissés">${chip('mix', '', 'Aucune', !d.mix)}${MIX_LANGUAGES.filter(([k]) => k !== d.language).map(([k, l]) => chip('mix', k, l, d.mix === k)).join('')}</div>
    ${note}
    <div id="ideas-step2">${ideasHtml(d, 'phrases')}</div>`;
}

// Idées toutes prêtes. target 'phrases' : un appui ajoute ou retire l'expression des phrases à entendre ;
// target 'lyrics' : un appui l'insère dans les paroles écrites par l'utilisatrice.
let showAllIdeas = false;
const MORE_IDEAS = 20; // « Voir d'autres idées » : les 20 plus pertinentes, pas tout le lexique
function ideasHtml(d, target) {
  const { lang, theme, title, items } = ideasFor(d.language, d.mix, d.description);
  if (!items.length) return '';
  if (target === 'phrases' && d.mode === 'perso') {
    return `<p class="notice info small" style="margin:4px 0 0">Tu trouveras des idées d'expressions en ${langName(lang)} à côté de tes paroles, à l'étape suivante.</p>`;
  }
  const have = new Set(phraseLines(d).map(phraseKey));
  const limit = showAllIdeas ? Math.min(items.length, MORE_IDEAS) : 8;
  const btn = (it) => {
    const on = target === 'phrases' && it.forms.some((f) => have.has(phraseKey(f)));
    const label = it.native ? `<b><bdi lang="he">${esc(it.native)}</bdi></b><small>${esc(it.latin)} · ${esc(it.sens)}</small>` : `<b>${esc(it.latin)}</b><small>${esc(it.sens)}</small>`;
    return `<button class="idea" data-idea="${esc(it.text)}" data-target="${target}" ${target === 'phrases' ? `aria-pressed="${on}"` : ''} title="${esc(`${it.latin} : ${it.sens}`)}">${label}</button>`;
  };
  return `<div class="ideas">
      <p class="ideas-title">${icon('sparkle')} Des idées en ${langName(lang)}${title ? ` ${esc(title)}` : ''}</p>
      <p class="hint">${target === 'phrases' ? `Touche celles qui te plaisent (${d.mix ? `${MAX_MIX_IDEAS} au plus, ` : ''}c'est facultatif)&nbsp;: elles s'ajoutent aux phrases que tu aimerais entendre${d.step < 3 ? ' (à l\'étape suivante)' : ''}.` : 'Touche une expression pour l\'ajouter dans tes paroles, là où se trouve le curseur.'}${lang === 'he' && !theme ? ' Parle d\'une fête dans ta description (Hanouka, Pessa\'h, Pourim…) pour voir les idées qui vont avec.' : ''}</p>
      <div class="idea-list">${items.slice(0, limit).map(btn).join('')}</div>
      ${!showAllIdeas && items.length > limit ? '<button class="skip-link more" data-act="more-ideas">Voir d\'autres idées</button>' : ''}
    </div>`;
}

// Ajoute ou retire une expression des phrases à entendre, sans doublon et dans la limite permise.
function togglePhrase(d, text) {
  const { items } = ideasFor(d.language, d.mix, d.description);
  const idea = items.find((it) => it.text === text);
  const keys = new Set((idea ? idea.forms : [text]).map(phraseKey));
  const lines = phraseLines(d);
  const kept = lines.filter((l) => !keys.has(phraseKey(l)));
  if (kept.length !== lines.length) {
    d.phrases = kept.join('\n');
    return 'removed';
  }
  if (lines.length >= MAX_PHRASES) return 'full';
  // Mélange : quelques mots seulement, pas une chanson bilingue.
  if (d.mix && mixExpressionCount(lines, d.mix) >= MAX_MIX_IDEAS) return 'enough';
  const next = [...lines, text].join('\n');
  if (next.length > MAX_PHRASES_CHARS) return 'full';
  d.phrases = next;
  return 'added';
}

// Insère une expression dans une zone de texte, sur sa propre ligne, à l'endroit du curseur.
// Sur téléphone, toucher le bouton fait perdre le focus à la zone avant le clic : on se sert alors de la
// dernière position du curseur (gardée par la zone même sans focus) si elle a déjà été touchée.
function insertLine(area, text) {
  const v = area.value;
  const pos = document.activeElement === area || area.dataset.caret ? Math.min(area.selectionEnd, v.length) : v.length;
  const before = v.slice(0, pos);
  const after = v.slice(pos);
  const add = `${before && !before.endsWith('\n') ? '\n' : ''}${text}${after && !after.startsWith('\n') ? '\n' : ''}`;
  if ((v + add).length > (+area.maxLength > 0 ? +area.maxLength : Infinity)) return false;
  area.value = before + add + after;
  const caret = before.length + add.length;
  area.focus();
  area.setSelectionRange(caret, caret);
  return true;
}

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
        <textarea id="desc" maxlength="2000" dir="auto" placeholder="Exemple : pour les 60 ans de Lucie, qui adore son jardin et les vacances en Bretagne avec ses petits-enfants.">${esc(d.description)}</textarea>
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
    // Durée de la musique, et le temps qu'elle met à se créer (estimation du Worker : CPU ou GPU selon SONG_CPU).
    const dur = (k, label, sub) => `<button class="choice" data-duration="${k}" aria-pressed="${d.duration === k}"><b>${label}</b><small>${sub}</small><small>se crée en ${shortEta(songEstimate(k))}</small></button>`;
    body = `
      <p class="eyebrow">Étape 3 sur 5</p>
      <h2>Qui chante&nbsp;?</h2>
      <div class="choices three">${voice('femme', 'Femme', 'voix féminine')}${voice('homme', 'Homme', 'voix masculine')}${voice('duo', 'Duo', 'à deux voix')}</div>
      <h2 style="margin-top:26px">Quelle durée&nbsp;?</h2>
      <div class="choices">${dur('courte', 'Courte', 'environ 1 minute')}${dur('standard', 'Normale', 'environ 3 minutes')}</div>
      <details class="disclosure" id="lang-box" ${d.language !== 'fr' || d.mix || d.mixAsked ? 'open' : ''}>
        <summary><span>Langue de la chanson<small id="lang-now">${langNow(d)}</small></span></summary>
        <div class="disclosure-body" id="lang-body">${langChips(d)}</div>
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
          <textarea id="phrases" maxlength="${MAX_PHRASES_CHARS}" rows="4" dir="auto" placeholder="Exemple :&#10;Joyeux anniversaire mamie Jeanne&#10;Tu es notre soleil">${esc(d.phrases)}</textarea>
        </label>
        <div id="ideas-phrases">${ideasHtml(d, 'phrases')}</div>
      </div>
      <div id="own" ${d.mode === 'perso' ? '' : 'hidden'}>
        <p class="muted">Écris toutes tes paroles. Vocalia composera la musique dessus.</p>
        <label class="field">Tes paroles
          <span class="hint">Astuce : tu peux marquer les parties avec [Couplet] et [Refrain] sur une ligne à part.</span>
          <textarea id="own-lyrics" maxlength="4000" class="lyrics-edit" dir="auto" placeholder="[Couplet]&#10;…&#10;&#10;[Refrain]&#10;…">${esc(d.lyrics)}</textarea>
        </label>
        <div id="ideas-lyrics">${ideasHtml(d, 'lyrics')}</div>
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
        ${row('Langue', langSummary(d.language, d.mix))}
        ${row('Paroles', d.mode === 'perso' ? 'les tiennes' : phraseCount(d) ? `écrites par Vocalia, avec ${phraseCount(d) > 1 ? `tes ${phraseCount(d)} phrases` : 'ta phrase'}` : 'écrites par Vocalia')}
      </dl></div>
      <p class="muted small" style="margin-top:14px">${d.mode === 'perso' ? 'Ta chanson sera prête dans ' + minutes(songEstimate(d.duration)) + '.' : 'Les paroles arrivent dans ' + minutes(((d.language === 'he' && state?.lyricsEstimates?.he) || state?.lyricsEstimate || state?.estimates?.lyrics || 300) + 60) + '. Tu pourras les lire et les changer avant de créer la musique.'}</p>
      <div class="wizard-nav">
        <button class="btn btn-ghost" data-act="prev" aria-label="Étape précédente">${icon('back')}</button>
        <button class="btn btn-main" data-act="go">${icon('sparkle')} ${d.mode === 'perso' ? 'Créer ma chanson' : 'Écrire mes paroles'}</button>
      </div>`;
  }
  render(`<div class="page-head">${stepsBar}${body}</div>`);

  const desc = $('#desc');
  if (desc) desc.oninput = () => { d.description = desc.value; saveDraft(d); };
  const own = $('#own-lyrics');
  if (own) {
    own.oninput = () => { d.lyrics = own.value; saveDraft(d); };
    own.onfocus = () => { own.dataset.caret = '1'; };
  }
  const phr = $('#phrases');
  if (phr) phr.oninput = () => { d.phrases = phr.value; saveDraft(d); syncIdeas(d); };

  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.lang !== undefined || t.dataset.mix !== undefined) {
      const chosen = t.dataset.mix !== undefined;
      const next = cleanLang(t.dataset.lang ?? d.language, t.dataset.mix ?? d.mix);
      if (next.language === d.language && next.mix === d.mix && (!chosen || d.mixChosen)) return;
      const focusKey = t.dataset.lang !== undefined ? `[data-lang="${next.language}"]` : `[data-mix="${next.mix}"]`;
      Object.assign(d, next);
      if (chosen) d.mixChosen = true;
      inferDraftMix(d);
      showAllIdeas = false;
      saveDraft(d);
      $('#lang-now').innerHTML = langNow(d);
      morph($('#lang-box'), () => { $('#lang-body').innerHTML = langChips(d); });
      const again = view.querySelector(focusKey);
      if (again) again.focus({ preventScroll: true });
      return;
    }
    if (t.dataset.idea !== undefined) {
      const text = t.dataset.idea;
      if (t.dataset.target === 'lyrics') {
        const area = $('#own-lyrics');
        if (!insertLine(area, text)) { toast('Tes paroles sont déjà très longues.'); return; }
        d.lyrics = area.value;
        saveDraft(d);
        return;
      }
      const res = togglePhrase(d, text);
      if (res === 'full') { toast(`Tu as déjà ${MAX_PHRASES} phrases : retires-en une pour en ajouter une autre.`); return; }
      if (res === 'enough') { toast(`${MAX_MIX_IDEAS} expressions, c'est déjà bien : la chanson reste en ${langName(d.language)}. Retires-en une pour en choisir une autre.`, 4500); return; }
      saveDraft(d);
      if (phr) phr.value = d.phrases;
      syncIdeas(d);
      toast(res === 'added' ? `«\u00a0${iso(text)}\u00a0» ajoutée à tes phrases` : `«\u00a0${iso(text)}\u00a0» retirée de tes phrases`, 2500);
      return;
    }
    if (t.dataset.act === 'more-ideas') {
      showAllIdeas = true;
      const area = t.closest('[id^="ideas-"]');
      if (!area) { viewCreate(); return; }
      morph(t.closest('details') || area, () => { area.innerHTML = ideasHtml(d, area.id === 'ideas-lyrics' ? 'lyrics' : 'phrases'); });
      return;
    }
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
    if (act === 'prev' || act === 'next' || act === 'skip') showAllIdeas = false;
    if (act === 'prev') { d.step = Math.max(0, d.step - 1); saveDraft(d); viewCreate(); window.scrollTo(0, 0); }
    if (act === 'next' || act === 'skip') {
      if (act === 'next' && d.step === 3 && d.mode === 'perso' && !d.lyrics.trim()) { toast('Écris tes paroles, ou choisis « Vocalia les écrit ».'); return; }
      d.step = Math.min(4, d.step + 1); saveDraft(d); viewCreate(); window.scrollTo(0, 0);
    }
    if (act === 'go') {
      await guard(t, async () => {
        t.innerHTML = '<span class="bars"><i></i><i></i><i></i></span> C\'est parti…';
        // mixChosen : elle a touché un bouton de mélange (même « Aucune ») ; le Worker ne relit alors pas la description.
        const body = { description: d.description, style: d.style, voice: d.voice, duration: d.duration, language: d.language, mix: d.mix, mixChosen: !!d.mixChosen };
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

// Texte sous « Langue de la chanson » : le choix en cours, ou une invitation à ouvrir le bloc.
function langNow(d) {
  if (d.language === 'fr' && !d.mix) return 'Français. Tu peux aussi choisir l\'hébreu ou mélanger les langues.';
  const s = langSummary(d.language, d.mix);
  return esc(s.charAt(0).toUpperCase() + s.slice(1));
}

// Met à jour l'état « choisie » des idées sans redessiner la page (la saisie n'est pas interrompue).
function syncIdeas(d) {
  const have = new Set(phraseLines(d).map(phraseKey));
  const { items } = ideasFor(d.language, d.mix, d.description);
  for (const b of view.querySelectorAll('.idea[data-target="phrases"]')) {
    const it = items.find((x) => x.text === b.dataset.idea);
    const on = !!it && it.forms.some((f) => have.has(phraseKey(f)));
    b.setAttribute('aria-pressed', on);
  }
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
  if (job && job.waitingCapacity) {
    // Kaggle a refusé le lancement faute de place (toutes les sessions GPU du compte sont prises) :
    // pas de compte à rebours, l'attente peut durer.
    return `
    <div class="waiting">
      <div class="vinyl still" style="--label:${color}"></div>
      <p class="eyebrow">En attente d'une machine</p>
      <p class="eta">Bientôt</p>
      <p class="muted">Les machines de calcul gratuites sont toutes occupées en ce moment&nbsp;: ta demande partira toute seule dès qu'une se libère.</p>
      <p class="muted small">Tu peux fermer cette page&nbsp;: tout est gardé dans «&nbsp;Mes créations&nbsp;».</p>
    </div>`;
  }
  const queued = job && job.status === 'pending';
  const label = queued ? 'Dans la file d\'attente' : job && job.machine === 'waiting' ? 'En attente d\'une machine' : 'En cours de création';
  const late = job && job.late;
  // Chanson : étape envoyée par son notebook (musique, vérification…). Sans elle (ancien pipeline, messages perdus),
  // une seconde version seulement supposée par le Worker (job.second) n'est jamais annoncée comme refaite.
  const step = songStep(job);
  const note = step ? esc(step) : !late && job && job.second ? 'Un peu plus long que prévu&nbsp;: Vocalia vérifie que tout s\'entend bien.' : '';
  return `
    <div class="waiting">
      <div class="vinyl" style="--label:${color}"></div>
      <p class="eyebrow"><span class="bars"><i></i><i></i><i></i></span>${label}</p>
      ${late ? `<p class="eta">Bientôt</p>
      <p class="muted">Ça prend plus longtemps que prévu${job.cpu ? '' : '&nbsp;: les machines de calcul gratuites sont très demandées en ce moment'}. ${esc(what)} arrive${what.endsWith('s') ? 'nt' : ''} dès que possible.</p>` : `
      <p class="eta" data-eta="${Date.now() + remaining * 1000}">${shortEta(remaining)}</p>
      <p class="muted">${esc(what)} arrive${what.endsWith('s') ? 'nt' : ''} dans <span data-eta-text>${minutes(remaining)}</span>.</p>`}
      ${note ? `<p class="muted small">${note}</p>` : ''}
      <div class="progress" aria-hidden="true"><span data-progress="${total}" style="width:${Math.min(97, Math.max(4, 100 * (1 - remaining / (total + (queued ? remaining : 0)))))}%"></span></div>
      <p class="muted small">Tu peux fermer cette page&nbsp;: tout est gardé dans «&nbsp;Mes créations&nbsp;».</p>
    </div>`;
}

function tickEta() {
  const el = $('[data-eta]');
  if (!el) return;
  const left = (+el.dataset.eta - Date.now()) / 1000;
  el.textContent = left > 30 ? shortEta(left) : 'presque fini…';
  const t = $('[data-eta-text]');
  if (t) t.textContent = left > 30 ? minutes(left) : 'quelques instants';
}

function liveEta() {
  clearInterval(current.timer);
  current.timer = setInterval(tickEta, 15000);
}

// Page restée ouverte, sans redessin : le compte à rebours est recalé sur ce qu'annonce le Worker (une seconde
// candidate sur CPU, une file qui avance), au lieu de rester sur l'heure calculée à l'ouverture.
function syncEta(job) {
  const el = $('[data-eta]');
  if (!el || !job || job.late || job.remainingSeconds == null || !state) return;
  const at = state.fetchedAt + job.remainingSeconds * 1000;
  // 60 s : plancher du Worker pour une demande en cours pas encore en retard, pas une vraie estimation. Le compte à
  // rebours local continue (« presque fini… ») au lieu de remonter à 1 min à chaque mise à jour (revue du 2026-12-06).
  if (job.status === 'running' && job.remainingSeconds <= 60 && at > +el.dataset.eta) return;
  el.dataset.eta = String(at);
  tickEta();
}

function errorBlock(c) {
  return `<div class="notice err" style="margin:10px 0 16px">${esc(c.error || 'Un souci est survenu.')}</div>
    <div class="btn-stack"><button class="btn btn-main" data-act="retry">${icon('refresh')} Réessayer</button>
    <button class="btn btn-ghost" data-act="delete">${icon('trash')} Supprimer</button></div>`;
}

// ---------- Clip en cours : étapes, heure de fin, départ différé ----------
const visualColor = (c) => (VISUALS.find((v) => v[0] === c.request?.visualStyle) || [0, 0, 0, '#ff6a55'])[3];
const otherClipRunning = (c) => !!(state && state.queue.some((q) => q.kind === 'clip' && q.target !== c.id && q.status === 'running'));

// Ce qui change pendant le calcul (relu à chaque mise à jour, sans redessiner la page) : heure de fin, phrase de
// l'étape en cours, barres des étapes.
function clipLive(c, job) {
  const running = !!job && job.status === 'running';
  const st = clipStage(job, c);
  const readyAt = readyAtOf(job, state.fetchedAt);
  let eta = readyAt ? cap(readyFr(readyAt, Date.now())) : 'Bientôt';
  let line = st.text;
  if (!running) line = otherClipRunning(c) ? 'Il partira juste après le clip en cours.' : 'Il va partir dans un instant.';
  else if (job.late) {
    eta = 'Bientôt';
    line = 'Ça prend plus longtemps que prévu : ton clip arrive dès que possible.';
  }
  return { eta, line, st, running };
}

function clipWaitBlock(c, job) {
  if (job && (job.held || job.waitingCapacity)) return waitingBlock(c, job, 'Ton clip');
  const color = visualColor(c);
  const small = c.images && c.images.count ? ' small' : ''; // les images clés passent alors au premier plan
  if (job && job.quotaWait) {
    // Réserve de la semaine presque vide : le Worker garde le clip jusqu'à la remise à zéro (startsAt).
    const when = startsFr(job.startsAt, Date.now());
    return `
    <div class="waiting">
      <div class="vinyl still${small}" style="--label:${color}"></div>
      <p class="eyebrow">${when ? 'Ton clip partira' : 'Ton clip attend son tour'}</p>
      <p class="eta clip-eta">${esc(when ? cap(when) : 'Bientôt')}</p>
      <p class="muted">La réserve de la semaine est presque vide&nbsp;: on garde ce qui reste pour tes chansons. Tu n'as rien à faire, ton clip partira tout seul.</p>
      <p class="muted small">Tu peux fermer cette page&nbsp;: tout est gardé dans «&nbsp;Mes créations&nbsp;».</p>
    </div>`;
  }
  const live = clipLive(c, job);
  return `
    <div class="waiting clip-wait">
      <div class="vinyl${small}${live.running ? '' : ' still'}" style="--label:${color}"></div>
      <p class="eyebrow"><span class="bars"><i></i><i></i><i></i></span>${live.running ? 'En cours de création' : 'Dans la file d\'attente'}</p>
      <div class="clip-live" data-clip-live aria-live="polite" aria-atomic="true">
        <p class="eta clip-eta">${esc(live.eta)}</p>
        <p class="clip-now">${esc(live.line)}</p>
      </div>
      ${stagesHtml(live.st, live.running)}
      <p class="muted small">Tu peux fermer cette page&nbsp;: tout est gardé dans «&nbsp;Mes créations&nbsp;».</p>
    </div>`;
}

function updateClipLive(c, job) {
  const box = view.querySelector('[data-clip-live]');
  if (!box) return;
  const live = clipLive(c, job);
  const set = (el, text) => { if (el && el.textContent !== text) el.textContent = text; };
  set(box.querySelector('.clip-eta'), live.eta);
  set(box.querySelector('.clip-now'), live.line);
  const bars = stageBars(live.st, live.running);
  view.querySelectorAll('.stages li').forEach((li, i) => {
    const [cls, w] = bars[i];
    if (li.className !== cls) {
      li.className = cls;
      if (cls === 'now') li.setAttribute('aria-current', 'step');
      else li.removeAttribute('aria-current');
      set(li.querySelector('.sr-only'), cls === 'done' ? ' : terminé' : cls === 'now' ? ' : en cours' : '');
    }
    const bar = li.querySelector('.bar > span');
    if (bar) bar.style.width = `${w}%`;
  });
}

// Statut court d'un clip en cours dans « Mes créations » : « Plan 12 sur 31 · prêt vers 17 h 40 ».
function clipStatusText(c, job) {
  if (!job) return 'Clip en cours';
  if (job.held) return 'Clip demandé';
  if (job.quotaWait) {
    const when = startsFr(job.startsAt, Date.now());
    return `Clip en attente · part ${when || 'bientôt'}`;
  }
  if (job.waitingCapacity) return 'Clip en attente d\'une machine';
  const ready = job.late ? 'bientôt' : readyFr(readyAtOf(job, state.fetchedAt), Date.now());
  if (job.status !== 'running') return `Clip en attente${ready ? ` · ${ready}` : ''}`;
  const st = clipStage(job, c);
  return `${st.count ? st.text : 'Clip en cours'}${ready ? ` · ${ready}` : ''}`;
}

// ---------- Images clés d'un clip (dès la fin de la première étape) ----------
const keysOpen = new Set(); // clips dont elle a demandé à voir toutes les images

function keysSection(c, mode) {
  const n = keysOf(c).length; // images reçues, parfois moins que de plans
  if (!n) return '';
  const grid = keysGridHtml(c, { all: keysOpen.has(c.id) });
  if (mode === 'ready') {
    return `<details class="disclosure keys-box"><summary><span>Les images de ton clip<small>${n > 1 ? `Les ${n} images dessinées` : 'L\'image dessinée'} avant l'animation.</small></span></summary>
      <div class="disclosure-body">${grid}</div></details>`;
  }
  const intro = mode === 'error'
    ? 'Elles sont gardées&nbsp;: si tu réessaies, Vocalia repart de là.'
    : 'Vocalia est en train de les animer. Touche une image pour la voir en grand.';
  return `<section class="keys" aria-labelledby="keys-title">
      <h2 id="keys-title">${mode === 'error' ? 'Les images de ton clip' : 'Voici les images de ton clip'}</h2>
      <p class="muted small">${intro}</p>${grid}</section>`;
}

// Image en grand (fenêtre par-dessus la page) : précédente, suivante, fermer ; Échap ou toucher le fond ferme.
let viewer = null;
function showKey(i) {
  const n = viewer.keys.length;
  viewer.i = ((i % n) + n) % n;
  const img = viewer.el.querySelector('img');
  img.src = viewer.keys[viewer.i];
  img.alt = keyLabel(viewer.i, n);
  viewer.el.querySelector('.viewer-count').textContent = `${viewer.i + 1} sur ${n}`;
}
function openViewer(c, i) {
  const keys = keysOf(c);
  if (!keys.length || typeof HTMLDialogElement !== 'function') return;
  if (!viewer) {
    const el = document.createElement('dialog');
    el.className = 'viewer';
    el.setAttribute('aria-label', 'Image de ton clip');
    el.innerHTML = `<img alt="" decoding="async">
      <div class="viewer-bar">
        <button type="button" class="icon-btn" data-v="prev" aria-label="Image précédente">${icon('back')}</button>
        <span class="viewer-count"></span>
        <button type="button" class="icon-btn" data-v="next" aria-label="Image suivante">${icon('back', 'flip')}</button>
        <button type="button" class="btn btn-soft btn-sm" data-v="close">${icon('close')} Fermer</button>
      </div>`;
    document.body.appendChild(el);
    el.addEventListener('click', (e) => {
      if (e.target === el) return el.close(); // toucher le fond
      const b = e.target.closest('[data-v]');
      if (!b) return undefined;
      if (b.dataset.v === 'close') return el.close();
      return showKey(viewer.i + (b.dataset.v === 'next' ? 1 : -1));
    });
    el.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      e.preventDefault();
      showKey(viewer.i + (e.key === 'ArrowRight' ? 1 : -1));
    });
    viewer = { el, keys: [], i: 0 };
  }
  viewer.keys = keys;
  viewer.el.classList.toggle('tall', c.request?.format === '9:16');
  showKey(i);
  viewer.el.showModal();
}
const closeViewer = () => { if (viewer && viewer.el.open) viewer.el.close(); };

// Image clé pas (encore) disponible : vignette neutre plutôt qu'une image cassée.
view.addEventListener('error', (e) => {
  const key = e.target && e.target.tagName === 'IMG' && e.target.closest('.key');
  if (key) {
    key.classList.add('broken');
    key.disabled = true;
  }
}, true);

// ---------- Page d'une chanson ----------
// Traduction française d'une chanson chantée en hébreu, pour comprendre ce qui est chanté. Depuis D22, traduction
// littérale faite après coup, vers par vers (translationKind 'litterale') ; « (?) » y marque un mot que le traducteur
// n'a pas compris (souvent un mot faux). Sinon (secours, chansons d'avant D22) : traduction écrite avec les paroles,
// qui embellit (jury du 2026-12-06), dite « approximative ». L'hébreu écrit par l'IA a des fautes : on le dit
// simplement, avec le conseil de faire relire.
function translationHtml(c, heading = 'h2') {
  if (!c.translation) return '';
  const literal = c.translationKind === 'litterale';
  const doubt = literal && /\(\?\)/.test(c.translation)
    ? ' Un «&nbsp;(?)&nbsp;» marque un mot que la traduction n\'a pas compris&nbsp;: c\'est souvent un mot à corriger.' : '';
  return `<${heading}${heading === 'h2' ? ' style="margin-top:30px"' : ''}>Ce que ça veut dire</${heading}>
    <p class="muted small">${literal ? 'La traduction mot à mot' : 'La traduction en français'} de ${c.status === 'ready' ? 'ta chanson' : 'ces paroles'}. ${literal ? 'Elle peut être maladroite' : 'Elle peut être approximative'}, et l'hébreu peut contenir des fautes&nbsp;: si tu peux, fais relire les paroles par quelqu'un qui parle hébreu avant d'offrir la chanson.${doubt}</p>
    <div class="lyrics-sheet translation" dir="ltr" lang="fr">${lyricsHtml(c.translation)}</div>`;
}

function songHeader(c) {
  return `<a class="back" href="#/creations">${icon('back')} Mes créations</a>`;
}

function viewSong(id, fromPoll = false) {
  const c = find(id);
  // Mise à jour automatique pendant l'écoute : on attend (redessiner la page couperait la musique).
  const playing = $('.player audio');
  if (fromPoll && playing && !playing.paused) return;
  if (!c) return render(`${songHeader()}<div class="empty"><h2>Chanson introuvable</h2><p class="muted">Elle a peut-être été supprimée.</p></div>`, `none-${id}`);
  const job = jobFor(c);
  const key = `${c.id}-${c.status}-${c.updatedAt}-${job ? `${job.status}-${job.machine}-${job.waitingCapacity}-${!!job.late}-${!!job.second}-${songStep(job)}` : ''}`;
  const keep = fromPoll && playing && playing.currentTime > 0 ? { src: mediaPath(playing), t: playing.currentTime } : null;
  // Même contenu qu'avant (mise à jour automatique) : on ne redessine pas, on rafraîchit seulement les liens.
  if (fromPoll && current.key === key) {
    freshenMedia(c);
    syncEta(job);
  } else {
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
          <label class="field">Titre<input type="text" id="title" maxlength="80" dir="auto" value="${esc(c.title)}"></label>
          ${opts.length > 1 ? `<div class="versions"><span class="muted small">Versions&nbsp;:</span>${opts.map((o, i) => `<button data-version="${i}" aria-pressed="${i === idx}">${i + 1}</button>`).join('')}</div>` : ''}
          <label class="field">Paroles<textarea id="lyrics" class="lyrics-edit" maxlength="4000" dir="auto">${esc(c.lyrics)}</textarea></label>
          ${c.translation ? `<div>${translationHtml(c, 'h3')}</div>` : ''}
          ${c.error ? `<div class="notice err">${esc(c.error)}</div>` : ''}
          <button class="btn btn-main btn-block" data-act="generate">${icon('music')} Créer la musique</button>
          <div class="btn-row">
            <button class="btn btn-soft" data-act="new-lyrics">${icon('refresh')} D'autres paroles</button>
            <button class="btn btn-ghost" data-act="delete">${icon('trash')} Supprimer</button>
          </div>
          <p class="muted small" style="text-align:center">La musique prendra ${minutes(songEstimate(c.request.duration))}.</p>
        </div>`;
      render(html, key);
      const mark = () => { current.dirty = true; };
      $('#lyrics').oninput = mark;
      $('#title').oninput = mark;
    } else if (c.status === 'song_pending') {
      html += `<div class="page-head"><p class="eyebrow"><bdi>${esc(c.title)}</bdi></p><h1>La musique <em>se compose</em></h1></div>${waitingBlock(c, job, 'Ta chanson')}`;
      render(html, key);
      liveEta();
    } else if (c.status === 'ready') {
      const clips = (c.clips || []).map(find).filter(Boolean);
      const imported = c.source === 'import';
      // Paroles synchronisées : seulement si les horodatages sont propres (sinon paroles fixes, jamais de décalage).
      const timing = c.lyrics ? cleanTiming(c.lyricsTiming, c.lyrics, c.audio?.durationS) : null;
      const lyricsNote = [
        c.lyricsSource === 'reconnues' ? 'Reconnues automatiquement pendant la création du clip&nbsp;: il peut y avoir des erreurs.' : '',
        timing ? 'Touche une ligne&nbsp;: la chanson repart de là.' : '',
      ].filter(Boolean).join(' ');
      html += `
        <div class="song-hero page-head">
          <div class="cover">${cover(c.id, '', { text: false })}</div>
          <div><p class="eyebrow">${imported ? 'Ta chanson importée' : 'Ta chanson'}</p><h1 dir="auto" style="font-size:clamp(2rem,8vw,3rem)">${esc(c.title)}</h1>
          <p class="muted">${[imported ? 'Importée' : labelOf(STYLES, c.request.style) || 'Style libre', !imported && ((c.request.language && c.request.language !== 'fr') || c.request.mix) ? langSummary(c.request.language, c.request.mix) : '', c.audio?.durationS ? clock(c.audio.durationS) : '', dateFr(c.createdAt)].filter(Boolean).join(' · ')}</p></div>
        </div>
        ${playerHtml(c, { sticky: !!timing })}
        <div class="btn-row" style="margin-top:14px">
          <a class="btn btn-soft" href="${esc(c.media?.download || '#')}" download>${icon('download')} Télécharger</a>
          <button class="btn btn-soft" data-act="share">${icon('share')} Partager</button>
        </div>
        <a class="btn btn-main btn-block" style="margin-top:12px" href="#/chanson/${c.id}/clip">${icon('film')} Créer le clip vidéo</a>
        ${clips.length ? `<h2 style="margin-top:30px">Ses clips</h2><div class="library">${clips.map(itemHtml).join('')}</div>` : ''}
        ${c.lyrics ? `<h2 style="margin-top:30px">Les paroles</h2>
        ${lyricsNote ? `<p class="muted small lyrics-note" id="lyrics-note">${timing ? icon('play', 'note-icon') : ''}<span>${lyricsNote}</span></p>` : ''}
        <div class="lyrics-sheet${timing ? ' synced' : ''}" dir="${mainDir(c.lyrics)}">${lyricsHtml(c.lyrics, timing, { describedBy: timing ? 'lyrics-note' : '' })}</div>
        ${translationHtml(c)}` : ''}
        <p style="text-align:center;margin-top:24px"><button class="skip-link" data-act="delete">Supprimer cette chanson</button></p>`;
      render(html, key);
      wirePlayer();
      const audio = $('.player audio');
      if (audio && keep && keep.src === mediaPath(audio)) resumeAt(audio, keep.t);
      syncLyrics($('.lyrics-sheet.synced'), audio, timing, { onPlayError: () => toast('Lecture impossible pour le moment, réessaie.') });
    } else {
      html += `<div class="page-head"><h1 dir="auto">${esc(c.title || 'Ta chanson')}</h1></div>${errorBlock(c)}`;
      render(html, key);
    }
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
  const what = c.kind === 'clip' ? 'ce clip' : `« ${iso(c.title || 'cette chanson')} »${c.clips?.length ? ' et ses clips' : ''}`;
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

// Les liens des médias sont signés pour 12 h. Une page restée longtemps ouverte (téléphone mis en veille) les
// renouvelle sans la redessiner : lien « Télécharger » toujours ; son ou vidéo seulement à l'arrêt et s'il expire
// dans moins d'une heure (la position d'écoute est gardée).
function freshenMedia(c) {
  if (!c || c.status !== 'ready' || !c.media) return;
  // Liens de téléchargement (clip : avec et sans les paroles) ; data-media nomme le lien signé à reprendre.
  for (const a of view.querySelectorAll('a[download]')) {
    const fresh = c.media[a.dataset.media || 'download'];
    if (fresh) a.href = fresh;
  }
  const el = view.querySelector('.player audio, video.clip');
  const fresh = c.media.audio || c.media.video;
  if (!el || !fresh || !el.paused) return;
  let exp = 0;
  try { exp = Number(new URL(el.getAttribute('src') || '', location.href).searchParams.get('exp')) || 0; } catch { exp = 0; }
  if (!exp || exp * 1000 - Date.now() > 3600e3) return;
  const t = el.currentTime;
  el.setAttribute('src', fresh);
  if (t > 0) resumeAt(el, t);
}

// Même fichier son ? Les liens des médias sont signés et changent à chaque mise à jour : on compare le chemin.
function mediaPath(audio) {
  try { return new URL(audio.getAttribute('src') || '', location.href).pathname; } catch { return ''; }
}

// Remet un lecteur tout neuf (page redessinée) à l'endroit où en était l'écoute.
function resumeAt(audio, t) {
  if (audio.readyState >= 1) audio.currentTime = t;
  else audio.addEventListener('loadedmetadata', () => { audio.currentTime = t; }, { once: true });
}

// sticky : le lecteur reste en haut de l'écran pendant qu'elle suit les paroles (Pause toujours sous la main).
function playerHtml(c, { sticky = false } = {}) {
  return `
    <div class="player${sticky ? ' sticky' : ''}">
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
        <textarea id="clip-desc" maxlength="2000" dir="auto" placeholder="${esc(placeholder || 'Exemple : une grand-mère et ses petits-enfants dans un jardin fleuri, puis sur une plage bretonne au coucher du soleil.')}">${esc(d.description)}</textarea>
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
  // Même règle que le Worker (réserve gardée pour les chansons) : prévenir avant plutôt que surprendre après.
  const when = quotaTooLow(state.quota, sec) ? startsFr(state.quotaResetAt, Date.now()) : '';
  if (when) {
    return `La réserve de la semaine est presque vide&nbsp;: ton clip partira <b>${esc(when)}</b>, tout seul, et sera prêt environ ${minutes(sec).replace(/^environ /, '')} plus tard. Tu pourras fermer la page, il t'attendra dans «&nbsp;Mes créations&nbsp;».`;
  }
  return `Un clip demande beaucoup de calcul&nbsp;: il sera prêt dans <b>${minutes(sec)}</b>. Tu pourras fermer la page, il t'attendra dans «&nbsp;Mes créations&nbsp;».`;
}

function viewClipNew(songId) {
  const song = find(songId);
  if (!song || song.status !== 'ready') return go(`#/chanson/${songId}`, true);
  const d = clipDraft();
  const clipEst = clipSeconds(state.estimates, song.audio?.durationS || (song.request.duration === 'courte' ? 60 : 180));
  render(`
    <a class="back" href="#/chanson/${song.id}">${icon('back')} <bdi>${esc(song.title)}</bdi></a>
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

// Bloc « Les paroles, si tu les as » de l'import : paroles facultatives et langue chantée (facultative aussi).
function importLyricsHtml() {
  const chip = (k, label, on) => `<button type="button" class="chip" data-implang="${k}" aria-pressed="${on}">${esc(label)}</button>`;
  return `
        <details class="disclosure" id="imp-lyrics-box">
          <summary><span>Les paroles, si tu les as<small id="imp-lyrics-now">Facultatif&nbsp;: le clip pourra les afficher au bon moment.</small></span></summary>
          <div class="disclosure-body">
            <label class="field">Les paroles
              <span class="hint">Copie-les ou écris-les ici, une ligne par vers. Pas besoin qu'elles soient parfaites.</span>
              <textarea id="imp-lyrics" maxlength="4000" rows="8" dir="auto" placeholder="Exemple :&#10;Sous le ciel de Paris&#10;S'envole une chanson"></textarea>
            </label>
            <div id="imp-lang" hidden>
              <h3>Elle est chantée en…</h3>
              <div class="chips" role="group" aria-label="Langue de la chanson">${chip('', 'Je ne sais pas', true)}${LANGUAGES.map(([k, l]) => chip(k, l, false)).join('')}</div>
              <p class="hint">Facultatif&nbsp;: sinon, Vocalia la reconnaît toute seule.</p>
            </div>
          </div>
        </details>`;
}

function viewImport() {
  const d = clipDraft();
  let picked = null; // { file, type, duration, url }
  let impLang = ''; // langue chantée choisie ('' : Vocalia la reconnaît)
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
        <label class="field">Titre de la chanson<input type="text" id="imp-title" maxlength="80" dir="auto"></label>
        ${importLyricsHtml()}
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
    // Même nettoyage que le Worker : numéro de piste, « Artiste - », tirets bas…
    if (!title.value) title.value = cleanImportTitle(file.name);
    $('#imp-est').innerHTML = clipNotice(clipEst(duration));
    goBtn.disabled = false;
  };
  const lyricsArea = $('#imp-lyrics');
  const lyricsNow = () => {
    const n = lyricsArea.value.split('\n').filter((l) => l.trim()).length;
    // Le choix de la langue n'apparaît qu'avec des paroles : sans elles, Vocalia la reconnaît toute seule.
    $('#imp-lang').hidden = !n;
    const lang = importLanguage(lyricsArea.value, impLang);
    const parts = [n ? `${n} ligne${n > 1 ? 's' : ''} de paroles` : '', lang ? `chantée en ${langName(lang)}` : ''].filter(Boolean);
    $('#imp-lyrics-now').innerHTML = parts.length ? esc(cap(parts.join(', '))) : 'Facultatif&nbsp;: le clip pourra les afficher au bon moment.';
  };
  lyricsArea.oninput = lyricsNow;
  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t || clipOptionClick(t, d)) return;
    if (t.dataset.implang !== undefined) {
      impLang = t.dataset.implang;
      for (const b of view.querySelectorAll('[data-implang]')) b.setAttribute('aria-pressed', b === t);
      lyricsNow();
      return;
    }
    if (t.dataset.act !== 'go' || !picked) return;
    d.description = $('#clip-desc').value;
    // Paroles courtes : dans l'en-tête de l'envoi ; longues : envoyées juste après (voir lyricsHeader).
    const lyrics = lyricsHeader(lyricsArea.value);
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
        'x-lyrics': lyrics.header,
        'x-language': importLanguage(lyricsArea.value, impLang),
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
      if (lyrics.later) {
        $('#up-text').textContent = 'Envoi des paroles…';
        await api(`/api/songs/${song.id}`, { method: 'PUT', body: { lyrics: lyrics.later } });
      }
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
  // L'avancement (plan, heure de fin) se met à jour sans redessiner la page (voir updateClipLive).
  const key = [c.id, c.status, c.updatedAt, keysOf(c).length,
    job ? [job.status, job.machine, job.waitingCapacity, job.held, job.late, job.quotaWait, job.startsAt].join('-') : ''].join('|');
  const song = find(c.songId);
  // Même contenu qu'avant (mise à jour automatique) : on ne redessine pas, on rafraîchit seulement les liens.
  if (fromPoll && current.key === key) {
    freshenMedia(c);
    updateClipLive(c, job);
  } else {
    let html = `<a class="back" href="#/chanson/${c.songId}">${icon('back')} <bdi>${esc(song ? song.title : 'La chanson')}</bdi></a>`;
    if (c.status === 'pending') {
      html += `<div class="page-head"><p class="eyebrow">Clip · ${labelOf(VISUALS, c.request.visualStyle)}</p><h1>Ton clip <em>se tourne</em></h1></div>
        ${clipWaitBlock(c, job)}${keysSection(c, 'pending')}`;
      render(html, key);
      if (job && (job.held || job.waitingCapacity)) liveEta();
    } else if (c.status === 'ready') {
      const vertical = c.request.format === '9:16';
      const karaoke = karaokeOf(c);
      const dl = (k, label, cls) => `<a class="btn ${cls}" data-media="${k}" href="${esc(c.media?.[k] || '#')}" download>${icon('download')} ${label}</a>`;
      html += `
        <div class="page-head"><p class="eyebrow">Le clip</p><h1 dir="auto" style="font-size:clamp(2rem,8vw,3rem)">${esc(c.title)}</h1>
        <p class="muted">${labelOf(VISUALS, c.request.visualStyle)} · ${vertical ? 'vertical' : 'horizontal'} · ${dateFr(c.createdAt)}</p></div>
        <video class="clip" controls playsinline preload="metadata" ${c.media?.poster ? `poster="${esc(c.media.poster)}"` : ''} src="${esc(c.media?.video || '')}" ${vertical ? 'style="max-width:420px;margin:0 auto;display:block"' : ''}></video>
        ${karaokeNote(c) ? `<p class="notice info small kar-note">${esc(karaokeNote(c))}</p>` : ''}
        ${karaoke === 'both' ? `
        <div class="btn-stack" style="margin-top:14px">
          ${dl('download', 'Télécharger avec les paroles', 'btn-main')}
          ${dl('plainDownload', 'Télécharger sans les paroles', 'btn-soft')}
          <button class="btn btn-ghost" data-act="share">${icon('share')} Partager</button>
        </div>` : `
        <div class="btn-row" style="margin-top:14px">
          ${dl('download', 'Télécharger', 'btn-main')}
          <button class="btn btn-soft" data-act="share">${icon('share')} Partager</button>
        </div>`}
        ${keysSection(c, 'ready')}
        <p style="text-align:center;margin-top:24px"><button class="skip-link" data-act="delete">Supprimer ce clip</button></p>`;
      render(html, key);
    } else {
      html += `<div class="page-head"><h1>Ton clip</h1></div>${errorBlock(c)}${keysSection(c, 'error')}`;
      render(html, key);
    }
  }

  view.onclick = async (e) => {
    const t = e.target.closest('button');
    if (!t) return;
    if (t.dataset.key !== undefined) {
      openViewer(c, +t.dataset.key);
      return;
    }
    if (t.dataset.act === 'more-keys') {
      keysOpen.add(c.id);
      const box = t.parentElement;
      box.querySelector('.key-grid').outerHTML = keysGridHtml(c, { all: true });
      t.remove();
      const first = box.querySelectorAll('.key')[KEYS_FIRST];
      if (first) first.focus();
      return;
    }
    if (t.dataset.act === 'retry') await guard(t, async () => { await api(`/api/creations/${id}/retry`, { method: 'POST' }); await refresh(true); viewClip(id); });
    if (t.dataset.act === 'delete') await removeCreation(t, c);
    if (t.dataset.act === 'share') await share(c, t);
  };
}

// ---------- Mes créations ----------
function statusOf(c) {
  const job = jobFor(c);
  const eta = !job ? '' : job.waitingCapacity ? ' · en attente d\'une machine' : ` · ${job.late ? 'bientôt' : shortEta(job.remainingSeconds)}`;
  if (c.kind === 'clip' && c.status === 'pending') return `<span class="status wait"><span class="bars"><i></i><i></i><i></i></span>${esc(clipStatusText(c, job))}</span>`;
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
    <span><h3 dir="auto">${esc(c.kind === 'clip' ? `Clip · ${labelOf(VISUALS, c.request.visualStyle)}` : c.title || 'Nouvelle chanson')}</h3>
    <span class="meta">${dateFr(c.createdAt)}</span><br>${statusOf(c)}</span>
    ${icon('back', 'go')}
  </a>`;
}

function viewLibrary(_, fromPoll = false) {
  const items = state ? state.creations : [];
  // Clips en cours : leur statut (plan, heure de fin) fait partie de la clé, la liste se met à jour quand il change.
  // Paroles et musique en cours : leur statut (« dans 12 min », « bientôt ») aussi, sinon il reste figé.
  const clipsNow = items.filter((c) => c.status === 'pending' || c.status === 'lyrics_pending' || c.status === 'song_pending').map(statusOf).join();
  const key = `lib-${items.map((c) => c.id + c.status + c.updatedAt).join('|')}-${(state?.queue || []).map((q) => q.status + (q.waitingCapacity ? 'w' : '')).join()}-${clipsNow}`;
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
function viewHelp(_, fromPoll = false) {
  const q = state?.quota;
  const est = state?.estimates || {};
  let quota = '';
  if (q && q.totalHours) {
    const left = Math.max(0, q.totalHours - q.usedHours);
    // Comme le Worker : un clip ne part que s'il reste assez pour lui et pour les chansons de la semaine.
    const clips = clipsLeft(left * 3600, clipSeconds(est, 180));
    const reset = q.refreshAt ? new Date(q.refreshAt).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }) : 'samedi';
    const when = startsFr(state.quotaResetAt, Date.now());
    quota = `<div class="card"><h2>Ta réserve de la semaine</h2>
      <div class="meter" aria-hidden="true"><span style="width:${Math.min(100, (100 * left) / q.totalHours)}%"></span></div>
      <p style="margin-top:12px">${reserveText({ leftS: left * 3600, est, songCpu: state.songCpu, clipsReady: state.clipsReady, clips, reset, when })}</p></div>`;
  }
  // Les questions ouvertes restent ouvertes quand la page se met à jour toute seule.
  const opened = [...view.querySelectorAll('.faq details')].map((el) => el.open && !el.classList.contains('is-closing'));
  const drawn = render(`
    <div class="page-head"><p class="eyebrow">Aide</p><h1>Comment ça <em>marche</em>&nbsp;?</h1></div>
    <div class="stack">
      ${quota}
      <div class="faq">
        <details open><summary>Créer une chanson</summary><p>Va dans «&nbsp;Créer&nbsp;», raconte en quelques mots pour qui et pour quelle occasion, choisis un style et une voix si tu veux. Vocalia écrit des paroles, tu les relis, tu peux les changer, puis la musique se crée. Une chanson courte prend ${minutes(songEstimate('courte'))}, une chanson normale ${minutes(songEstimate('standard'))}${state?.songCpu?.courte && state?.songCpu?.standard ? '' : ', plus parfois l\'attente d\'une machine de calcul quand elles sont très demandées'}.</p></details>
        <details><summary>Créer un clip vidéo</summary><p>Depuis une chanson terminée, appuie sur «&nbsp;Créer le clip vidéo&nbsp;». Choisis le style des images et le format (vertical pour WhatsApp). Un clip demande beaucoup de calcul&nbsp;: compte ${minutes(clipSeconds(est, 180))} pour une chanson de 3 minutes.</p></details>
        <details><summary>Suivre un clip en cours</summary>
          <p>Un clip se fait en trois étapes&nbsp;: les images, l'animation, puis le montage. La page du clip te dit où il en est (par exemple «&nbsp;Plan 12 sur 31&nbsp;») et à quelle heure il sera prêt.</p>
          <p>Au bout d'une demi-heure environ, tu peux déjà regarder les images de ton clip, pendant que Vocalia les anime.</p>
          <p>Si la réserve de la semaine est presque vide, ton clip attend qu'elle se remplisse à nouveau&nbsp;: la page t'indique quand il partira. Tu n'as rien à faire.</p></details>
        <details><summary>Le clip avec ou sans les paroles</summary><p>Quand les paroles s'affichent dans le clip, tu peux télécharger les deux versions&nbsp;: «&nbsp;avec les paroles&nbsp;» pour chanter, «&nbsp;sans les paroles&nbsp;» si tu préfères juste les images. Si Vocalia n'arrive pas à placer les paroles au bon moment, ton clip est simplement sans paroles à l'écran.</p></details>
        <details><summary>Mettre Vocalia sur l'écran d'accueil</summary>
          <p><b>iPhone</b>&nbsp;: dans Safari, touche le bouton Partager (le carré avec une flèche), puis «&nbsp;Sur l'écran d'accueil&nbsp;».</p>
          <p><b>Android</b>&nbsp;: dans Chrome, touche le menu ⋮ puis «&nbsp;Ajouter à l'écran d'accueil&nbsp;» ou «&nbsp;Installer l'application&nbsp;».</p>
          <button class="btn btn-soft btn-sm" id="install" hidden>Installer Vocalia</button></details>
        <details><summary>Faire un clip avec ma propre chanson</summary><p>Dans «&nbsp;Créer&nbsp;», touche «&nbsp;Tu as déjà une chanson&nbsp;?&nbsp;», choisis ton fichier MP3 sur le téléphone, puis le style des images. Si tu as les paroles, colle-les dans «&nbsp;Les paroles, si tu les as&nbsp;»&nbsp;: le clip pourra les afficher au bon moment. La chanson est envoyée dans ton espace privé et le clip arrive quelques heures plus tard.</p></details>
        <details><summary>Chanter en hébreu ou mélanger les langues</summary>
          <p>À l'étape «&nbsp;Qui chante&nbsp;?&nbsp;», touche «&nbsp;Langue de la chanson&nbsp;». Tu peux faire chanter toute la chanson en hébreu, ou bien garder le français et glisser juste quelques mots d'une autre langue.</p>
          <p>Une chanson entièrement en hébreu reste un essai&nbsp;: Vocalia écrit l'hébreu moins bien que le français, et sa traduction peut être approximative. Fais relire les paroles par quelqu'un qui parle hébreu avant d'offrir la chanson. Les quelques mots d'hébreu glissés dans une chanson française, eux, viennent d'une liste vérifiée.</p>
          <p>Le plus simple&nbsp;: écris-le dans ta description, par exemple «&nbsp;une chanson sur Hanouka avec quelques mots d'hébreu&nbsp;». La chanson reste en français, avec quelques petites expressions (trois au plus) choisies selon le thème («&nbsp;'Hag 'Hanouka saméa'h&nbsp;» pour Hanouka, «&nbsp;Chana tova&nbsp;» pour Roch Hachana, «&nbsp;Mazal tov&nbsp;» pour un mariage…).</p>
          <p>Vocalia te propose aussi des idées d'expressions, avec leur sens&nbsp;: touche celles qui te plaisent, elles s'ajoutent aux phrases que tu aimerais entendre. Dans les paroles, les mots hébreux gardent leur écriture habituelle ('Hanouka, lé'haïm)&nbsp;; Vocalia explique à la voix comment les prononcer, avec le «&nbsp;'h&nbsp;» qui vient de la gorge.</p>
          <p>C'est tout nouveau&nbsp;: écoute bien le résultat. Si un mot n'est pas bien prononcé, crée une nouvelle chanson ou préviens Jonathan.</p></details>
        <details><summary>Réécouter un passage de ta chanson</summary><p>Sur la page de ta chanson, touche une ligne des paroles&nbsp;: la musique repart à cet endroit. Pendant l'écoute, la ligne chantée s'allume. Si rien ne s'allume, les paroles restent simplement affichées.</p></details>
        <details><summary>Glisser des phrases dans une chanson</summary><p>À l'étape «&nbsp;Et les paroles&nbsp;?&nbsp;», écris une ou quelques phrases que tu aimerais entendre, une par ligne (par exemple «&nbsp;Joyeux anniversaire mamie Jeanne&nbsp;»). Vocalia les place dans la chanson, souvent dans le refrain.</p></details>
        <details><summary>Envoyer une chanson sur WhatsApp</summary><p>Sur la page de la chanson ou du clip, touche «&nbsp;Partager&nbsp;» puis choisis WhatsApp. Si ton téléphone ne le propose pas, touche «&nbsp;Télécharger&nbsp;» puis envoie le fichier depuis WhatsApp.</p></details>
        <details><summary>Et si ça ne marche pas&nbsp;?</summary><p>Appuie sur «&nbsp;Réessayer&nbsp;». Pour un clip, ce qui est déjà fait est gardé&nbsp;: Vocalia reprend là où il s'était arrêté. Si le souci continue, préviens Jonathan&nbsp;: rien n'est perdu.</p></details>
        <details><summary>Mes chansons sont-elles privées&nbsp;?</summary><p>Oui. Tes descriptions, paroles et chansons restent dans ton espace personnel, protégé par ton mot de passe. Elles ne servent à entraîner aucune intelligence artificielle.</p></details>
      </div>
      <button class="btn btn-ghost" id="logout">${icon('logout')} Se déconnecter</button>
    </div>`, `help-${q ? q.checkedAt : ''}`);
  if (drawn && fromPoll && opened.length) {
    view.querySelectorAll('.faq details').forEach((el, i) => { if (i < opened.length) el.open = opened[i]; });
  }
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
// Le lecteur collé en haut (paroles synchronisées) se place juste sous l'en-tête, quelle que soit sa hauteur
// réelle (texte agrandi sur le téléphone, encoche) : sinon une bande de page défile entre les deux.
const topbar = $('#topbar');
const fitSticky = () => {
  if (topbar && topbar.offsetHeight) document.documentElement.style.setProperty('--sticky-top', `${topbar.offsetHeight}px`);
};
if (topbar && 'ResizeObserver' in window) new ResizeObserver(fitSticky).observe(topbar);
window.addEventListener('resize', fitSticky, { passive: true });
const onScroll = () => document.body.classList.toggle('scrolled', window.scrollY > 4);
window.addEventListener('scroll', onScroll, { passive: true });
onScroll();
let installEvent = null;
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  installEvent = e;
});
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
smoothDetails();
router();
