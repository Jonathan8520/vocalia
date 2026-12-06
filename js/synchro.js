// Paroles synchronisées : toucher une ligne des paroles place la chanson à ce moment et lance la lecture ;
// pendant l'écoute, la ligne chantée s'allume et la page suit doucement.
// Contrat commun au pipeline, au Worker et au site : les vers chantés sont les lignes non vides des paroles, dans
// l'ordre, hors balises de section (« [Refrain] ») ; le numéro n d'un vers est sa place dans cette liste.
// song.lyricsTiming = { v: 1, lines: [{ n, t, e }], confidence } ou null. Au moindre doute, les paroles restent fixes.

const SECTION_TAG = /^\s*\[[^\]]+\]\s*$/;
export function lyricVerses(lyrics) {
  return String(lyrics ?? '').replace(/\r\n?/g, '\n').split('\n').filter((l) => l.trim() && !SECTION_TAG.test(l));
}

export const MIN_CONFIDENCE = 0.6; // même seuil que le Worker (TIMING_MIN_CONFIDENCE)
export const LEAD = 0.15; // on repart un tout petit peu avant le début du vers
const EARLY = 0.3; // la ligne s'allume un peu avant d'être chantée
const HOLD = 2.5; // pendant une pause instrumentale, plus rien n'est allumé 2,5 s après la fin du vers
const USER_SCROLL_MS = 4000; // si elle vient de faire défiler elle-même, la page ne bouge pas toute seule

// lyricsTiming -> Map(n -> { t, e }) des vers datés, ou null si quoi que ce soit cloche (mêmes règles que
// sanitizeTiming dans le Worker : forme, nombres finis, vers et temps dans l'ordre, confiance suffisante).
export function cleanTiming(timing, lyrics, durationS = null) {
  if (!timing || typeof timing !== 'object' || timing.v !== 1 || !Array.isArray(timing.lines) || !timing.lines.length) return null;
  const conf = timing.confidence;
  if (typeof conf !== 'number' || !(conf >= MIN_CONFIDENCE && conf <= 1)) return null;
  if (timing.lines.length > 2000) return null;
  const count = lyricVerses(lyrics).length;
  const end = Number(durationS) > 0 ? Number(durationS) + 1 : Infinity;
  const map = new Map();
  let lastN = -1;
  let lastT = -Infinity;
  for (const x of timing.lines) {
    if (!x || typeof x !== 'object') return null;
    const { n, t, e } = x;
    if (!Number.isInteger(n) || n < 0 || !Number.isFinite(t) || !Number.isFinite(e)) return null;
    if (t < 0 || !(t < e) || n <= lastN || t < lastT) return null;
    lastN = n;
    lastT = t;
    if (n >= count || t >= end) continue;
    map.set(n, { t, e: Math.min(e, end) });
  }
  return map.size ? map : null;
}

const reduceMotion = () => typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
let controller = null;

// Branche les lignes datées (.ln.sync[data-n] dans sheet) sur l'élément <audio>. Rappeler la fonction (nouvelle page)
// détache la précédente. timing : Map renvoyée par cleanTiming.
export function syncLyrics(sheet, audio, timing, { onPlayError } = {}) {
  if (controller) controller.abort();
  controller = null;
  if (!sheet || !audio || !timing) return;
  controller = new AbortController();
  const { signal } = controller;
  const lines = [...sheet.querySelectorAll('.ln.sync[data-n]')]
    .map((el) => ({ el, ...timing.get(Number(el.dataset.n)) }))
    .filter((l) => Number.isFinite(l.t))
    .sort((a, b) => a.t - b.t);
  if (!lines.length) return;
  const byEl = new Map(lines.map((l) => [l.el, l]));
  let active = null; // ligne allumée
  let last = null; // dernière ligne allumée (même si plus rien ne l'est pendant une pause)
  let pending = null; // saut demandé avant que le son connaisse sa durée (appliqué à loadedmetadata)
  let seekTo = null; // saut en cours : on s'y fie tant que le navigateur n'a pas fini de sauter
  let held = null; // ligne touchée : allumée jusqu'à ce que la lecture l'atteigne vraiment
  let userScrollAt = 0;
  let raf = 0;

  const time = () => {
    if (pending !== null) return pending;
    if (seekTo !== null && audio.seeking) return seekTo;
    return audio.currentTime || 0;
  };
  const lineAt = (t) => {
    if (held) {
      if (t >= held.t - EARLY - 1 && t < held.t) return held;
      held = null;
    }
    let found = null;
    for (const l of lines) {
      if (l.t - EARLY <= t) found = l;
      else break;
    }
    return found && t <= found.e + HOLD ? found : null;
  };

  // Partie de l'écran où les paroles sont visibles : sous le lecteur collé en haut, au-dessus de la barre d'onglets.
  const band = () => {
    let top = 0;
    let bottom = window.innerHeight;
    const player = audio.closest('.player');
    if (player && getComputedStyle(player).position === 'sticky') top = Math.max(top, player.getBoundingClientRect().bottom);
    const tabbar = document.getElementById('tabbar');
    if (tabbar && !tabbar.hidden && getComputedStyle(tabbar).display !== 'none') bottom = Math.min(bottom, tabbar.getBoundingClientRect().top);
    return { top, bottom };
  };
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const b = band();
    return r.bottom > b.top + 4 && r.top < b.bottom - 4;
  };

  const follow = (l) => {
    if (audio.paused || Date.now() - userScrollAt < USER_SCROLL_MS) return;
    // Elle « lit avec » : la ligne d'avant est à l'écran. Sinon (elle regarde la pochette, les clips…), on ne bouge pas.
    if (!last || last === l || !visible(last.el)) return;
    const r = l.el.getBoundingClientRect();
    const b = band();
    const margin = Math.min(140, (b.bottom - b.top) * 0.2);
    if (r.top >= b.top + 8 && r.bottom <= b.bottom - margin) return; // la ligne est bien visible : rien à faire
    l.el.scrollIntoView({ block: 'center', behavior: reduceMotion() ? 'auto' : 'smooth' });
  };

  const setActive = (l, scroll) => {
    if (l === active) return;
    if (active) active.el.removeAttribute('aria-current');
    if (l) {
      l.el.setAttribute('aria-current', 'true');
      if (scroll) follow(l);
      last = l;
    }
    active = l;
  };

  const update = () => {
    if (!audio.isConnected) return;
    setActive(lineAt(time()), true);
  };
  const tick = () => {
    raf = 0;
    if (signal.aborted || !audio.isConnected) return;
    update();
    if (!audio.paused) raf = requestAnimationFrame(tick);
  };
  const loop = () => { if (!raf) raf = requestAnimationFrame(tick); };

  const seek = (t) => {
    if (audio.readyState >= 1) {
      pending = null;
      seekTo = t;
      audio.currentTime = t;
    } else {
      pending = t;
    }
  };

  sheet.addEventListener('click', (e) => {
    const el = e.target.closest('.ln.sync');
    const l = el && byEl.get(el);
    if (!l) return;
    const target = Math.max(0, l.t - LEAD);
    seek(target);
    held = l;
    setActive(l, false); // la ligne touchée s'allume tout de suite
    last = l;
    // play() dans le geste même : sinon les téléphones refusent de lancer le son.
    const p = audio.play();
    if (p && p.catch) p.catch((err) => { if (err && err.name !== 'AbortError' && onPlayError) onPlayError(err); });
    loop();
  }, { signal });

  audio.addEventListener('loadedmetadata', () => {
    if (pending !== null) {
      const t = Math.min(pending, Number.isFinite(audio.duration) ? Math.max(0, audio.duration - 0.5) : pending);
      pending = null;
      seekTo = t;
      audio.currentTime = t;
    }
    update();
  }, { signal });
  audio.addEventListener('seeked', () => { seekTo = null; update(); }, { signal });
  audio.addEventListener('play', loop, { signal });
  audio.addEventListener('playing', loop, { signal });
  audio.addEventListener('timeupdate', update, { signal });
  audio.addEventListener('ended', () => { held = null; setActive(null, false); }, { signal });

  // Défilement fait par elle : la page ne la suit plus pendant 4 s.
  const mark = () => { userScrollAt = Date.now(); };
  window.addEventListener('touchmove', mark, { passive: true, signal });
  window.addEventListener('wheel', mark, { passive: true, signal });
  window.addEventListener('keydown', (e) => {
    if (['PageUp', 'PageDown', 'ArrowUp', 'ArrowDown', 'Home', 'End', ' '].includes(e.key)) mark();
  }, { signal });

  update();
}
