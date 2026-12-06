r"""Paroles synchronisées : chaque vers daté à partir des mots horodatés de Whisper.

Contrat (identique dans le pipeline, le Worker et le site) :
- vers chantés : les paroles (song.lyrics, le texte que voit la mère) découpées sur « \n » (après « \r\n » ou « \r »
  seul -> « \n » ; jamais splitlines(), qui coupe aussi sur \x0b, \x1c,  ... comme ne le fait pas le
  JavaScript) ; on garde, dans l'ordre, les lignes non vides qui ne sont pas une balise de section
  /^\s*\[[^\]]+\]\s*$/. Le n° d'un vers est sa position dans cette liste, à partir de 0. « Vide » et « \s »
  suivent le JavaScript (trim() et \s : espaces Unicode et U+FEFF compris) ;
- meta.lyrics_timing : None, ou {"v": 1, "lines": [{"n": int, "t": début en s, "e": fin en s}, ...],
  "confidence": 0..1}, t et e à 2 décimales, t < e, n croissants, t non décroissants. Les vers non datés sont
  absents.
  Publié seulement si confidence >= 0,6 et au moins 60 % des vers chantables sont datés (un vers « (x2) »,
  « bis » ou sans mot n'est pas chantable) ; sinon None : le site garde les paroles fixes, jamais de décalage.

Briques (sans GPU ni dépendance : seul transcribe_words appelle Whisper) :
1. transcribe_words : mots Whisper par fenêtres de 30 s avançant de 25 s, chacune passée seule (le découpage
   chunk_length_s du pipeline transformers dégrade les horodatages : mesuré 4,5 s d'erreur au pire contre 0,3 s),
   puis fusion (merge_windows) -> [(mot, début, fin)] ;
2. align / align_lyrics : paroles connues + mots -> vers datés (alignement global monotone, programmation
   dynamique, tolérant aux mots perdus, aux fautes de Whisper, aux refrains répétés et aux mots hébreux) ;
3. lines_from_transcript : chanson importée (paroles inconnues) -> paroles découpées en vers + horodatages.

Chanson importée, pour le futur job clip (clip.py) :
    from .lyricsync import transcribe_import
    imp = transcribe_import(chemin_audio, transcriber)   # Transcriber d'audio_qa, déjà chargé pour le clip
    meta["lyrics_transcribed"] = imp["lyrics"]          # paroles reconnues (si la chanson n'en avait pas)
    meta["lyrics_timing"] = imp["timing"]               # None si peu fiable
    # imp["text"] : texte brut pour le storyboard ; imp["language"] : langue chantée détectée.
Le Worker range les deux sur la chanson importée à la fin du clip."""
import math
import re

from .textnorm import HE_LETTER, _canon, edit_distance, normalize_words, skeleton, wed

# ---------------------------------------------------------------- vers (contrat)

# Espaces du JavaScript (\s et String.prototype.trim) : on suit le site et le Worker, pas Python.
JS_SPACES = "\t\n\v\f\r   " + "".join(chr(c) for c in range(0x2000, 0x200B)) + "    　﻿"
_JS_WS = "[" + re.escape(JS_SPACES) + "]"
TAG_LINE = re.compile(rf"^{_JS_WS}*\[[^\]]+\]{_JS_WS}*$")
# « (x2) », « x3 », « (bis) » : des vers au sens du contrat (numérotés), mais jamais chantés tels quels.
REPEAT_MARK = re.compile(r"^\W*(x\s*\d+|\d+\s*x|bis)\W*$", re.I)


def _lines(lyrics):
    return re.sub(r"\r\n?", "\n", lyrics or "").split("\n")


def verses(lyrics):
    """Vers du contrat, dans l'ordre : [(n, texte sans espaces aux bords)]."""
    out = []
    for line in _lines(lyrics):
        text = line.strip(JS_SPACES)
        if text and not TAG_LINE.match(line):
            out.append((len(out), text))
    return out


def sung_lines(lyrics):
    """Textes des vers chantés (contrat) : le vers n est sung_lines(paroles)[n]."""
    return [t for _, t in verses(lyrics)]


def section_of(lyrics):
    """Numéro de section (compté aux balises) de chaque vers : {n: section}."""
    sec, out, n = 0, {}, 0
    for line in _lines(lyrics):
        if TAG_LINE.match(line):
            sec += 1
        elif line.strip(JS_SPACES):
            out[n] = sec
            n += 1
    return out


# ---------------------------------------------------------------- mots de Whisper


def _as_raw(words):
    """[(texte, début, fin)], [{"text", "s", "e"}] ou mots Whisper [{"text", "timestamp": (s, e)}] -> [(texte, s, e)]
    (mots sans début retirés, fin manquante = début)."""
    out = []
    for w in words or ():
        if isinstance(w, dict):
            if "timestamp" in w:
                s, e = (w.get("timestamp") or (None, None))[:2]
            else:
                s, e = w.get("s"), w.get("e")
            text = w.get("text", w.get("w", ""))
        else:
            text, s, e = w[0], w[1], w[2]
        if s is None:
            continue
        e = s if e is None or e < s else e
        out.append((str(text or ""), float(s), float(e)))
    return out


def merge_windows(windows, overlap=5.0):
    """windows : [(offset_s, longueur_s, mots Whisper [{"text", "timestamp": (s, e)}])] dans l'ordre, fenêtres qui se
    chevauchent de `overlap` s. Garde, dans chaque fenêtre, les mots dont le milieu tombe dans sa zone centrale :
    chaque instant n'appartient qu'à une fenêtre, et un mot coupé au bord d'une fenêtre est entier dans la voisine.
    Renvoie [(texte brut de Whisper, début, fin)] en secondes depuis le début de la chanson."""
    out = []
    last = len(windows) - 1
    for k, (off, length, chunks) in enumerate(windows):
        lo = off + (overlap / 2 if k > 0 else 0)
        hi = off + length - overlap / 2 if k < last else float("inf")
        for text, s, e in _as_raw(chunks):
            s, e = s + off, e + off
            if lo <= (s + e) / 2 < hi:
                out.append((text, round(s, 3), round(e, 3)))
    return out


def _split_chunk(text, start, end):
    """Un mot Whisper (« l'amour, ») peut donner plusieurs mots normalisés : durée partagée au prorata des lettres."""
    ws = [w for w in (_canon(x) for x in normalize_words(text)) if w]
    if not ws:
        return []
    total = sum(len(w) for w in ws)
    out, t = [], start
    for w in ws:
        d = (end - start) * len(w) / total if total else 0
        out.append({"w": w, "s": round(t, 3), "e": round(t + d, 3)})
        t += d
    return out


def normalize(words):
    """Mots bruts -> [{"w": mot normalisé (minuscules, sans accents ni niqqud), "s", "e", "r": index du mot brut}]."""
    out = []
    for r, (text, s, e) in enumerate(_as_raw(words)):
        for x in _split_chunk(text, s, e):
            x["r"] = r
            out.append(x)
    return out


# Phrases que Whisper invente sur la musique sans voix (génériques de sous-titres...).
HALLUCINATIONS = [
    "sous titres realises par la communaute d amara org", "sous titrage st 501", "sous titrage societe radio canada",
    "merci d avoir regarde cette video", "merci d avoir regarde", "abonnez vous", "thank you for watching",
    "thanks for watching", "תודה רבה", "תודה שצפיתם", "amara org",
]
_HALLU = [h.split() for h in HALLUCINATIONS]


def _drop_indices(seq, drop_loops=False):
    """Index des mots à retirer : hallucinations connues et, si drop_loops, boucles de répétition (même suite de 2 à
    8 mots répétée plus de 3 fois de suite : on en garde 2). Les vocalises d'un mot (« oh oh oh ») restent."""
    drop = set()
    for h in _HALLU:
        n = len(h)
        for i in range(len(seq) - n + 1):
            if seq[i:i + n] == h:
                drop.update(range(i, i + n))
    i = 0
    while drop_loops and i < len(seq):
        best = None
        for n in range(2, 9):
            reps = 1
            while i + (reps + 1) * n <= len(seq) and seq[i + reps * n:i + (reps + 1) * n] == seq[i:i + n]:
                reps += 1
            if reps > 3 and (best is None or reps * n > best[0] * best[1]):
                best = (reps, n)
        if best:
            reps, n = best
            drop.update(range(i + 2 * n, i + reps * n))
            i += reps * n
        else:
            i += 1
    return drop


def _median_len(ws):
    durs = sorted(w["e"] - w["s"] for w in ws if w["e"] > w["s"])
    return min(0.7, durs[len(durs) // 2]) if durs else 0.4


def clean_words(ws, drop_loops=False):
    """Mots normalisés -> sans hallucinations (ni boucles si drop_loops : chanson importée ; avec des paroles connues,
    l'alignement ignore seul les mots en trop), et premier mot après une pause raccourci : le DTW de Whisper le fait
    souvent commencer au début de la pause (même correctif qu'openai/whisper timing.py : 2 x la médiane au plus)."""
    drop = _drop_indices([w["w"] for w in ws], drop_loops)
    ws = [dict(w) for k, w in enumerate(ws) if k not in drop]
    med = _median_len(ws)
    mx = 2 * med
    prev_end = 0.0
    for w in ws:
        if w["e"] - prev_end > 4 * med and w["e"] - w["s"] > mx:
            w["s"] = round(w["e"] - mx, 3)
        prev_end = w["e"]
    return ws


def words_sane(ws, duration=None):
    """0..1 : horodatages utilisables ? Débuts croissants, durées plausibles, mots étalés sur la chanson (bug connu
    de transformers : tous les horodatages égaux à la fin de l'audio)."""
    if len(ws) < 4:
        return 0.0
    mono = sum(b["s"] >= a["s"] - 0.05 for a, b in zip(ws, ws[1:])) / (len(ws) - 1)
    okdur = sum(0.02 <= w["e"] - w["s"] <= 8.0 for w in ws) / len(ws)
    span = ws[-1]["e"] - ws[0]["s"]
    spread = 1.0 if not duration else min(1.0, span / (0.3 * duration))
    distinct = len({round(w["s"], 1) for w in ws}) / len(ws)
    return round(min(mono, okdur, spread, min(1.0, distinct / 0.5)), 3)


# ---------------------------------------------------------------- similarité de mots


def _has_he(w):
    return bool(HE_LETTER.search(w))


_SIM_CACHE = {}


def word_sim(a, b, hebrew=False):
    """0..1. Mots courts (2 lettres ou moins) : identiques ou rien. Hébreu, ou écritures différentes : squelettes de
    consonnes (graphie pleine ou défective, ח/כ, translittération : חנוכה = Hanouka = Ranouka à peu près)."""
    if a == b:
        return 1.0
    if not a or not b or min(len(a), len(b)) <= 2:
        return 0.0
    key = (a, b, hebrew)
    if key in _SIM_CACHE:
        return _SIM_CACHE[key]
    he_a, he_b = _has_he(a), _has_he(b)
    if not (hebrew or he_a or he_b) and abs(len(a) - len(b)) > 0.4 * max(len(a), len(b)):
        sim = 0.0  # trop différents pour atteindre 0,6
    else:
        sim = 1 - edit_distance(a, b) / max(len(a), len(b))
        if hebrew or he_a or he_b:
            sa, sb = skeleton(a), skeleton(b)
            if len(sa) >= 2 and len(sb) >= 2:
                sim = max(sim, 0.9 * (1 - wed(sa, sb) / max(len(sa), len(sb))))
    if len(_SIM_CACHE) > 200000:
        _SIM_CACHE.clear()
    _SIM_CACHE[key] = sim
    return sim


# ---------------------------------------------------------------- alignement

MIN_SIM = 0.6
GAP_DEL = 0.45     # mot des paroles non entendu (fréquent dans le chant)
GAP_INS = 0.45     # mot entendu absent des paroles (erreur ou invention de Whisper)
GAP_EDGE = 0.15    # mots entendus avant le premier vers ou après le dernier (intro, outro)
PRIOR_W = 0.25     # départage des refrains répétés par la position attendue dans la chanson


def align_words(ref, hyp, duration=None, hebrew=False):
    """ref : [(n, mot, autre graphie ou None)] ; hyp : [{"w", "s", "e"}]. Alignement global monotone
    (Needleman-Wunsch) : pour chaque mot des paroles, (index dans hyp, similarité) ou None. La similarité d'un mot
    est la meilleure de ses deux graphies (affichage et texte chanté par ACE-Step)."""
    R, H = len(ref), len(hyp)
    if not R or not H:
        return [None] * R
    t0, t1 = hyp[0]["s"], hyp[-1]["e"]
    span = max(1.0, t1 - t0)
    dur = duration or t1 or 1.0
    mids = [(h["s"] + h["e"]) / 2 for h in hyp]
    hw = [h["w"] for h in hyp]
    prev = [-GAP_EDGE * j for j in range(H + 1)]
    back = [[2] * (H + 1)]
    sims = {}
    for i in range(1, R + 1):
        _, rw, alt = ref[i - 1]
        prior = t0 + (i - 1) / max(1, R - 1) * span
        ins = GAP_EDGE if i == R else GAP_INS
        row = [prev[0] - GAP_DEL]
        brow = [1]
        for j in range(1, H + 1):
            best, arg = prev[j] - GAP_DEL, 1
            v = row[j - 1] - ins
            if v > best:
                best, arg = v, 2
            s = word_sim(rw, hw[j - 1], hebrew)
            if alt and s < 1.0:
                s = max(s, word_sim(alt, hw[j - 1], hebrew))
            if s >= MIN_SIM:
                m = (1.0 if s == 1.0 else 2 * (s - 0.5)) - PRIOR_W * abs(mids[j - 1] - prior) / dur
                v = prev[j - 1] + m
                if v > best:
                    best, arg = v, 3
                    sims[(i, j)] = s
            row.append(best)
            brow.append(arg)
        back.append(brow)
        prev = row
    out = [None] * R
    i, j = R, H
    while i > 0 or j > 0:
        a = back[i][j] if i > 0 else 2
        if a == 3:
            out[i - 1] = (j - 1, sims[(i, j)])
            i, j = i - 1, j - 1
        elif a == 1:
            i -= 1
        else:
            j -= 1
    return out


def _tokens(text):
    return [w for w in (_canon(x) for x in normalize_words(text)) if w]


def _ref_words(lyrics, sung=None):
    """Mots des vers chantables : [(n, mot, graphie chantée du même mot ou None)] et nombre de mots par vers.
    La couche de prononciation garde les vers mais peut changer le découpage d'un mot (lé'haïm -> léraïme) : les
    mots sont appariés vers par vers (difflib), un bloc remplacé donne sa graphie chantée entière à chaque mot."""
    import difflib
    vs = verses(lyrics)
    alt = verses(sung) if sung else None
    if alt is not None and len(alt) != len(vs):
        alt = None  # la couche de prononciation doit garder les vers : sinon on l'ignore
    ref, counts = [], {}
    for n, text in vs:
        ws = [] if REPEAT_MARK.match(text) else _tokens(text)
        if not ws:
            continue
        alts = [None] * len(ws)
        if alt and alt[n][1] != text:
            sw = _tokens(alt[n][1])
            for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(a=ws, b=sw, autojunk=False).get_opcodes():
                if tag == "replace":
                    joined = sw[b0] if (a1 - a0) == (b1 - b0) == 1 else "".join(sw[b0:b1])
                    for k in range(a0, a1):
                        alts[k] = sw[b0 + k - a0] if (a1 - a0) == (b1 - b0) else joined
        for k, w in enumerate(ws):
            ref.append((n, w, alts[k] if alts[k] != w else None))
        counts[n] = len(ws)
    return vs, ref, counts


def _line_ok(k, m):
    """Vers daté si assez de mots retrouvés : 1 sur 1-2, 2 sur 3-5, puis 35 %."""
    if k <= 2:
        return m >= 1
    return m >= max(2, math.ceil(0.35 * k))


CLUSTER_GAP = 1.5      # écart (s) toléré entre deux mots retrouvés consécutifs d'un même vers...
CLUSTER_PER_WORD = 0.6  # ... plus tant par mot des paroles non retrouvé entre eux


def _main_cluster(idx, hyp):
    """Mots retrouvés d'un vers [(position dans le vers, (index dans hyp, similarité))] -> le plus grand groupe de mots
    proches dans le temps. Un mot isolé loin des autres (« les » d'un autre vers, refrain chanté une fois de plus
    que dans les paroles) ne doit pas fixer le début ou la fin du vers. À taille égale : None (vers ambigu)."""
    groups = [[idx[0]]]
    for a, b in zip(idx, idx[1:]):
        gap = hyp[b[1][0]]["s"] - hyp[a[1][0]]["e"]
        if gap <= CLUSTER_GAP + CLUSTER_PER_WORD * (b[0] - a[0] - 1):
            groups[-1].append(b)
        else:
            groups.append([b])
    groups.sort(key=len, reverse=True)
    if len(groups) > 1 and len(groups[1]) == len(groups[0]):
        return None
    return groups[0]


def align_lyrics(lyrics, words, duration=None, language="fr", sung=None, min_conf=0.6, min_cover=0.6,
                 interpolate=True):
    """Paroles connues + mots horodatés -> (lyrics_timing du contrat ou None, détails pour les contrôles).
    words : [(mot, début, fin)] (transcribe_words) ou mots déjà normalisés {"w", "s", "e"}.
    sung : texte réellement chanté (couche de prononciation, mêmes vers) : chaque mot prend la meilleure des deux
    graphies (« 'Hanouka » chanté « Ranouka »)."""
    hyp = words if words and isinstance(words[0], dict) and "w" in words[0] else clean_words(normalize(words))
    vs, ref, counts = _ref_words(lyrics, sung)
    details = {"verses": len(vs), "words": len(ref), "heard": len(hyp)}
    if not vs or not ref or len(hyp) < 4:
        details.update({"dated": 0, "confidence": 0.0, "reason": "rien à aligner"})
        return None, details
    res = align_words(ref, hyp, duration, hebrew=(language == "he"))
    per = {}
    for (n, w, _), r in zip(ref, res):
        per.setdefault(n, []).append((w, r))
    med = _median_len(hyp)
    first_max = max(0.6, min(1.0, 1.5 * med))
    singable = sorted(per)
    lines = []
    for n in singable:
        rs = per[n]
        k = len(rs)
        idx = [(pos, r) for pos, (_, r) in enumerate(rs) if r]
        if not _line_ok(k, len(idx)):
            continue
        vocalise = len({w for w, _ in rs}) == 1  # « oh oh oh » : on ne sait pas lequel a été entendu
        if not vocalise:
            idx = _main_cluster(idx, hyp)
            if not idx or not _line_ok(k, len(idx)):
                continue
        p0, (j0, _) = idx[0]
        p1, (j1, _) = idx[-1]
        if vocalise:
            p0, p1 = 0, k - 1
        # Le DTW de Whisper colle les mots : une pause avant le vers est souvent comptée dans son premier mot, qui
        # commence alors trop tôt. Le premier mot d'un vers est rarement tenu : 1 s au plus.
        s0 = max(hyp[j0]["s"], hyp[j0]["e"] - first_max)
        # Mots non entendus en début de vers : 0,3 s chacun (un mot normalisé est parfois une moitié de mot : l', d'),
        # 2 s au plus ; l'estimation ne remonte jamais avant la fin du vers précédent (voir plus bas).
        lead = min(2.0, 0.3 * p0)
        e = hyp[j1]["e"] + min(1.0, 0.3 * (k - 1 - p1))
        lines.append({"n": n, "t": s0 - lead, "s0": s0, "lead": lead, "e": e, "m": len(idx), "k": k})
    for a, b in zip(lines, lines[1:]):  # monotone, sans chevauchement
        if a["e"] > b["t"]:
            if b["lead"] and a["e"] <= b["s0"]:
                b["t"] = a["e"]  # début estimé : borné par la fin du vers précédent
            elif a["t"] < b["t"]:
                a["e"] = b["t"]
            else:
                b["t"] = a["e"]
    plaus = 0
    for x in lines:
        x["t"] = max(0.0, x["t"])
        x["e"] = max(x["t"] + 0.3, x["e"])
        # Vers trop long pour son nombre de mots : ses mots retrouvés viennent sans doute de deux endroits de la
        # chanson. Il n'est pas publié (raboter sa fin laisserait un début faux) et compte contre la confiance.
        x["ok"] = x["e"] - x["t"] <= 2.0 + 1.2 * x["k"]
        plaus += x["ok"]
    found = len(lines)
    matched_in = sum(x["m"] for x in lines)
    words_in = sum(x["k"] for x in lines)
    lines = [x for x in lines if x["ok"]]
    dated = len(lines)
    used_h = len({r[0] for r in res if r})
    density = matched_in / words_in if words_in else 0.0   # mots retrouvés dans les vers datés
    precision = used_h / len(hyp) if hyp else 0.0          # mots entendus qui ont servi
    plaus_r = plaus / found if found else 0.0
    sane = words_sane(hyp, duration)
    conf = math.sqrt(density * precision) * (0.5 + 0.5 * plaus_r) * min(1.0, sane / 0.9)
    cover = dated / len(singable) if singable else 0.0
    details.update({"dated": dated, "singable": len(singable), "cover": round(cover, 3), "density": round(density, 3),
                    "precision": round(precision, 3), "plausible": round(plaus_r, 3), "sane": sane,
                    "confidence": round(conf, 3)})
    out = [{"n": x["n"], "t": round(x["t"], 2), "e": round(x["e"], 2)} for x in lines]
    if interpolate and out:
        out, details["interpolated"] = _interpolate(out, singable, counts, section_of(lyrics))
    out = _sanitize(out, duration)
    if conf < min_conf or cover < min_cover:
        return None, details
    return {"v": 1, "lines": out, "confidence": round(conf, 2)}, details


def align(lyrics, words, duration=None, language="fr", sung=None):
    """Raccourci : lyrics_timing du contrat ou None (voir align_lyrics)."""
    return align_lyrics(lyrics, words, duration, language, sung)[0]


def _interpolate(lines, singable, nwords, sections, max_run=2, rate=(0.2, 0.9)):
    """Vers non datés ENTRE deux vers datés de la même section (une pause instrumentale tombe souvent entre deux
    sections), 2 vers d'affilée au plus, à un rythme plausible (0,2 à 0,9 s par mot) : répartis au prorata des mots."""
    out, added = [], 0
    pos = {n: k for k, n in enumerate(singable)}
    for a, b in zip(lines, lines[1:] + [None]):
        out.append(a)
        if b is None:
            break
        gap = singable[pos[a["n"]] + 1:pos[b["n"]]]
        if not gap or len(gap) > max_run or len({sections.get(n) for n in [a["n"], *gap, b["n"]]}) > 1:
            continue
        avail = b["t"] - a["e"]
        total = sum(nwords[n] for n in gap)
        if total and rate[0] <= avail / total <= rate[1]:
            t = a["e"]
            for n in gap:
                d = avail * nwords[n] / total
                out.append({"n": n, "t": round(t, 2), "e": round(t + d, 2)})
                added += 1
                t += d
    return out, added


def _sanitize(lines, duration=None):
    """Contrat : n croissants, t non décroissants, t < e (le Worker et le site refusent tout l'horodatage sinon),
    rien après la fin de la chanson."""
    out, last_n, last_t = [], -1, 0.0
    for x in sorted(lines, key=lambda x: x["n"]):
        t, e = round(max(0.0, x["t"]), 2), round(x["e"], 2)
        if x["n"] <= last_n or t < last_t or (duration and t >= duration):
            continue
        if duration:
            e = min(e, round(duration, 2))
        out.append({"n": int(x["n"]), "t": t, "e": max(round(t + 0.01, 2), e)})
        last_n, last_t = x["n"], t
    return out


def locate_words(display_verses, sung_verses, words, duration=None, language="fr"):
    """Pour le banc d'essai : chaque mot (découpé sur les espaces) de chaque vers -> (mot, début, fin) ou
    (mot, None, None), en cherchant sa graphie d'affichage ET sa graphie chantée (même découpage requis)."""
    hyp = words if words and isinstance(words[0], dict) and "w" in words[0] else clean_words(normalize(words))
    ref, toks = [], []
    for n, dv in enumerate(display_verses):
        dw = dv.split()
        sv = sung_verses[n].split() if sung_verses and n < len(sung_verses) else dw
        for k, w in enumerate(dw):
            key = "".join(_tokens(w))
            alt = "".join(_tokens(sv[k])) if len(sv) == len(dw) else None
            toks.append((n, w))
            if key:
                ref.append((n, key, alt if alt and alt != key else None))
            else:
                ref.append((n, "\x00", None))  # ponctuation seule : jamais appariée
    res = align_words(ref, hyp, duration, hebrew=(language == "he")) if hyp else [None] * len(ref)
    out = {}
    for (n, w), r in zip(toks, res):
        out.setdefault(n, []).append((w, hyp[r[0]]["s"], hyp[r[0]]["e"]) if r else (w, None, None))
    return out


# ---------------------------------------------------------------- Whisper


def transcribe_words(transcriber, audio, language=None, win=30.0, hop=25.0, batch_size=1):
    """Mots horodatés de toute la chanson : [(mot brut de Whisper, début, fin)].
    transcriber : audio_qa.Transcriber déjà chargé (Whisper n'est pas rechargé) ; audio : chemin ou tableau mono
    16 kHz ; language : code ('fr', 'he') ou None (détection par Whisper). Ne jamais donner les paroles en prompt :
    Whisper les recopierait et l'alignement ne vaudrait plus rien."""
    x = transcriber.load(audio) if isinstance(audio, str) else audio
    windows = transcriber.words(x, language, win=win, hop=hop, batch_size=batch_size)
    return merge_windows(windows, overlap=win - hop)


# ---------------------------------------------------------------- chanson importée

END_PUNCT = re.compile(r"[.!?…]['\")\]»]*$")
MID_PUNCT = re.compile(r"[,;:،]['\")\]»]*$")
NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)|[♪♫]")
MAX_CHARS = 3900  # le Worker garde 4 000 caractères de paroles : aucun vers daté ne doit tomber au-delà


def _line_cost(L, chars):
    c = 1.0  # chaque coupure doit être justifiée (ponctuation, majuscule, pause)
    if L < 4:
        c += 0.6 * (4 - L) ** 2
    elif L > 9:
        c += 0.5 * (L - 9) ** 2
    if chars > 48:
        c += 0.1 * (chars - 48)
    return c


def _clean_raw(words):
    """Mots bruts d'une chanson importée : bruits (« [Musique] », « (rires) », « ♪ » : une ligne « [..] » serait lue
    comme une balise et décalerait les n° de vers), hallucinations et boucles retirés."""
    raw = [(NOISE.sub(" ", t).strip(), s, e) for t, s, e in _as_raw(words)]
    raw = [(t, s, e) for t, s, e in raw if t and re.search(r"\w", t)]
    flat = normalize(raw)
    drop = _drop_indices([w["w"] for w in flat], drop_loops=True)
    keep = {w["r"] for k, w in enumerate(flat) if k not in drop}
    # Pas de raccourcissement du premier mot après une pause ici : un mot anormalement long sert d'indice de pause
    # au découpage en vers (mesuré : 95 % de coupures justes avec, 77 % sans) ; le début du vers est borné ensuite.
    return [{"text": t, "s": s, "e": e} for r, (t, s, e) in enumerate(raw) if r in keep]


def lines_from_transcript(words, duration=None, confidence=1.0, stanza_pause=3.0, max_len=16):
    """Chanson importée (paroles inconnues) : mots bruts de Whisper [(mot, début, fin)] (transcribe_words)
    -> (paroles reconstruites : un vers par ligne, ligne vide entre les strophes ; lyrics_timing du contrat ou None).
    Vers de 4 à 9 mots de préférence (programmation dynamique) ; coupures favorisées par la ponctuation de Whisper,
    une majuscule et une pause (trou entre deux mots, ou mot anormalement long : le DTW range la pause dans un
    voisin) ; une pause de 3 s ou plus commence une strophe. confidence : accord de la détection de langue (0..1),
    multiplié par la qualité des horodatages ; timing publié si le résultat vaut au moins 0,6."""
    toks = _clean_raw(words)
    N = len(toks)
    if not N:
        return "", None
    med = _median_len(toks)
    pause, hint = [], []
    for k in range(N):
        gap = toks[k + 1]["s"] - toks[k]["e"] if k + 1 < N else 0.0
        long_k = max(0.0, (toks[k]["e"] - toks[k]["s"]) - 2 * med)
        long_n = max(0.0, (toks[k + 1]["e"] - toks[k + 1]["s"]) - 2 * med) if k + 1 < N else 0.0
        pause.append(max(gap, long_k))
        hint.append(max(gap, long_k, 0.5 * long_n))
    bonus = []
    for k in range(N):
        txt = toks[k]["text"]
        b = 3.0 if END_PUNCT.search(txt) else 1.5 if MID_PUNCT.search(txt) else 0.0
        if k + 1 < N and toks[k + 1]["text"][:1].isupper():
            b += 0.8
        b += min(2.5, 2.0 * hint[k])
        bonus.append(b)
    best = [float("inf")] * (N + 1)
    prev = [0] * (N + 1)
    best[0] = 0.0
    for j in range(1, N + 1):
        chars = 0
        for i in range(j - 1, max(-1, j - 1 - max_len), -1):
            chars += len(toks[i]["text"]) + 1
            if i < j - 1 and pause[i] >= stanza_pause:
                break  # une longue pause coupe toujours
            c = best[i] + _line_cost(j - i, chars) - (bonus[j - 1] if j < N else 0.0)
            if c < best[j]:
                best[j], prev[j] = c, i
    cuts, j = [], N
    while j > 0:
        cuts.append((prev[j], j))
        j = prev[j]
    cuts.reverse()
    text_lines, timing, size = [], [], 0
    for i, j in cuts:
        txt = " ".join(t["text"] for t in toks[i:j]).strip()
        txt = re.sub(r"\s+([,;:.!?…])", r"\1", txt)
        txt = txt[:1].upper() + txt[1:]
        if TAG_LINE.match(txt):
            txt = txt.strip("[]") or "…"
        stanza = bool(timing) and pause[i - 1] >= stanza_pause
        if size + len(txt) + 2 > MAX_CHARS:
            break
        if stanza:
            text_lines.append("")
        text_lines.append(txt)
        size += len(txt) + 1 + stanza
        first = toks[i]
        t0 = max(first["s"], first["e"] - max(0.6, 1.5 * med))
        timing.append({"n": len(timing), "t": round(t0, 2), "e": round(toks[j - 1]["e"], 2)})
    lyrics = "\n".join(text_lines)
    sane = words_sane(normalize([(t["text"], t["s"], t["e"]) for t in toks]), duration)
    conf = round(max(0.0, min(1.0, sane * (1.0 if confidence is None else confidence))), 2)
    lines = _sanitize(timing, duration)
    if conf < 0.6 or not lines:
        return lyrics, None
    return lyrics, {"v": 1, "lines": lines, "confidence": conf}


def transcribe_import(path, transcriber):
    """Chanson importée (job clip) : langue chantée (vote de Whisper sur 3 fenêtres), une passe « mots » sur toute
    la chanson, puis paroles reconstruites et datées. Renvoie {"language", "votes", "text", "lyrics", "timing"}.
    Confiance du timing = qualité des horodatages x part des fenêtres d'accord avec la langue retenue."""
    from .audio_qa import vote_language
    x = transcriber.load(path)
    votes = transcriber.detect_language(x)
    lang = vote_language(votes)
    agree = (sum(v == lang for v in votes) / len(votes)) if votes and lang else 0.0
    words = transcribe_words(transcriber, x, lang)
    lyrics, timing = lines_from_transcript(words, duration=len(x) / 16000, confidence=agree)
    text = " ".join(t for t, _, _ in words).strip()
    return {"language": lang, "votes": votes, "text": re.sub(r"\s+", " ", text), "lyrics": lyrics, "timing": timing}
