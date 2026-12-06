"""Découpe du clip en créneaux et réutilisation des plans (étape E2), calculée avant toute génération : le nombre
d'images de chaque plan Wan en dépend.

- plan_cuts : créneaux de 2,5 à 5,0 s (cible 4,5 s) calés sur la grille des temps par programmation dynamique, coupes
  franches dans une section, fondu enchaîné court (xfade 0,5 s) aux changements de section ; en images de sortie
  (32 i/s), au total exactement round(durée x 32) images.
- plan_reuse : un plan Wan neuf par créneau, sauf les refrains suivants, qui reprennent les plans du premier refrain
  dans le même ordre avec une variation fixe (miroir, recadrage, miroir + recadrage) et la fenêtre de fin du plan.
  Jamais de zoom ni de recadrage animé, jamais d'étirement ni de ralenti (CLAUDE.md §2.3). Plafonds : un plan sert
  au plus 3 fois, jamais deux fois à moins de 20 s d'écart (sauf d'un refrain au refrain correspondant), au plus
  40 % de créneaux repris.
- frames_src : nombre d'images Wan d'un plan (4n+1, 81 au plus), arrondi par excès.

Format (storyboard.json, 3.4 du document de conception) :
    segment {"k", "f0", "f1", "xin", "xout", "need", "section", "label", "occurrence", "q", "lines",
             "shot", "var", "window", "reuse"}    (f0, f1 en images de sortie ; need = f1 - f0 + xin + xout)
    shot    {"n", "segments", "section", "label", "occurrence", "frames_src", "frames_out", "reusable", "climax"}
Les fenêtres du montage (debut : images [0, need) ; fin : [n - need, n)) se calculent avec le nombre d'images n
MESURÉ sur le MP4 du plan, pas avec frames_out. Sans dépendance (Python pur) : testable sans modèle."""
import math

FPS_SRC, INTERP = 16, 2
FPS_OUT = FPS_SRC * INTERP                     # 32 i/s
MAX_SRC = 81                                   # plafond Wan (4n+1)
MAX_OUT = (MAX_SRC - 1) * INTERP + 1           # 161 images à 32 i/s = 5,03 s
XFADE_AT = ("verse", "chorus", "bridge", "outro")
REUSE_LABELS = ("chorus",)
# Variations fixes (paramètres de montage.crop_scale) ; jamais animées.
VARIATIONS = {
    "original": {},
    "miroir": {"hflip": True},
    "recadrage": {"zoom": 0.86, "ax": 0.5, "ay": 0.35},
    "miroir+recadrage": {"hflip": True, "zoom": 0.86, "ax": 0.5, "ay": 0.6},
}
VAR_ORDER = ("miroir", "recadrage", "miroir+recadrage")   # 2e, 3e, 4e passage d'un refrain


def frames_src(need_out, interp=INTERP):
    """Images Wan (4n+1, 81 au plus) pour `need_out` images de sortie après RIFE x interp (m images donnent
    interp x (m - 1) + 1), arrondi PAR EXCÈS. Erreur si le besoin dépasse un plan entier (jamais d'étirement)."""
    max_out = (MAX_SRC - 1) * interp + 1
    if need_out > max_out:
        raise ValueError(f"{need_out} images de sortie > {max_out} : plus long qu'un plan (jamais d'étirement)")
    m = math.ceil((max(1, need_out) - 1) / interp) + 1
    return min(MAX_SRC, max(5, 4 * math.ceil((m - 1) / 4) + 1))


def frames_out(n_src, interp=INTERP):
    """Images de sortie d'un plan de n_src images Wan après RIFE."""
    return (n_src - 1) * interp + 1


# ---------------------------------------------------------------- découpe


def _sec_start(s):
    return float(s["s"] if "s" in s else s["start"])


def merge_short_sections(sections, duration, lmin):
    """Sections (dans l'ordre) -> [{"index", "label", "occurrence", "s", "e"}] sans section de moins de lmin : une
    section trop courte rejoint la précédente (la suivante si c'est la première). index = section d'origine."""
    secs = [{"index": i, "label": s.get("label", "verse"), "occurrence": s.get("occurrence", 1), "s": _sec_start(s)}
            for i, s in enumerate(sections)]
    if not secs:
        secs = [{"index": 0, "label": "verse", "occurrence": 1, "s": 0.0}]
    secs[0]["s"] = 0.0
    changed = True
    while changed and len(secs) > 1:
        changed = False
        for i, s in enumerate(secs):
            end = secs[i + 1]["s"] if i + 1 < len(secs) else duration
            if end - s["s"] < lmin:
                if i == 0:
                    secs[1]["s"] = 0.0
                del secs[i]
                changed = True
                break
    for i, s in enumerate(secs):
        s["e"] = secs[i + 1]["s"] if i + 1 < len(secs) else float(duration)
    return secs


def beat_positions(beats, downbeats, beats_per_bar=4):
    """Position de chaque temps dans sa mesure (0 = premier temps), d'après les premiers temps de mesure les plus
    proches (à 0,1 s) ; None partout sans premier temps."""
    beats = list(beats)
    idx = []
    for d in sorted(downbeats):
        if not beats:
            break
        j = min(range(len(beats)), key=lambda i: abs(beats[i] - d))
        if abs(beats[j] - d) <= 0.1 and (not idx or j > idx[-1]):
            idx.append(j)
    if not idx:
        return [None] * len(beats)
    out, k = [], 0
    for i in range(len(beats)):
        while k + 1 < len(idx) and idx[k + 1] <= i:
            k += 1
        out.append((i - idx[k]) % beats_per_bar)
    return out


def cut_nodes(beats, downbeats, beats_per_bar=4, lines=None, free=False):
    """Coupes candidates [(t, coût)] : premier temps de mesure 0, temps 3 en 4/4 (temps 4 en 6/8) 0,4, autres temps 1 ;
    +0,6 au milieu d'un vers chanté, -0,2 au début d'un vers. Tempo libre : tous les temps (attaques) à 0,5 et les
    débuts de vers à 0 (on coupe sur les vers et les attaques, pas sur la grille)."""
    beats = sorted(float(b) for b in beats)
    per_bar = beats_per_bar if beats_per_bar in (2, 3, 4, 6) else 4
    pos = beat_positions(beats, downbeats, per_bar) if not free else [None] * len(beats)
    mid = {4: 2, 6: 3}.get(per_bar)
    spans = sorted((float(ln["s"]), float(ln["e"])) for ln in (lines or []) if ln.get("e", 0) > ln.get("s", 0))
    nodes = []
    for t, p in zip(beats, pos):
        if free:
            c = 0.5
        else:
            c = 0.0 if p == 0 else (0.4 if p is not None and p == mid else 1.0)
        nodes.append([t, c])
    if free:
        nodes += [[s, 0.0] for s, _ in spans]
    for nd in nodes:
        t = nd[0]
        if any(abs(t - s) <= 0.15 for s, _ in spans):
            nd[1] -= 0.2
        elif any(s + 0.15 < t < e - 0.15 for s, e in spans):
            nd[1] += 0.6
    return sorted((t, c) for t, c in nodes)


def _regular(fa, fb, fmax, max_frames, xin, xout):
    """Découpe régulière (sans grille ou sans chemin) : le moins de morceaux égaux qui tiennent dans lmax et dans un
    plan, fondus compris. Toujours sans étirement."""
    L = fb - fa
    k = 1
    while True:
        piece = math.ceil(L / k)
        if k == 1:
            ok = piece <= fmax and piece + xin + xout <= max_frames
        else:
            ok = piece <= fmax and piece + max(xin, xout) <= max_frames
        if ok or piece <= 1:
            break
        k += 1
    return [fa + round(L * q / k) for q in range(k + 1)]


def _dp(nodes, fps, fmin, fmax, max_frames, xin, xout, target):
    """Meilleur chemin de nodes[0] à nodes[-1] ([(image, coût)]) ou None : coût 0,5 x (L - cible)^2 + coût du nœud
    d'arrivée (sauf la fin de section, imposée)."""
    n = len(nodes)
    best, back = [math.inf] * n, [-1] * n
    best[0] = 0.0
    for i in range(1, n):
        for j in range(i - 1, -1, -1):
            L = nodes[i][0] - nodes[j][0]
            if L > fmax:
                break
            if L < fmin or best[j] == math.inf:
                continue
            ext = (xin if j == 0 else 0) + (xout if i == n - 1 else 0)
            if L + ext > max_frames:
                continue
            c = best[j] + 0.5 * (L / fps - target) ** 2 + (nodes[i][1] if i < n - 1 else 0.0)
            if c < best[i]:
                best[i], back[i] = c, j
    if best[-1] == math.inf:
        return None
    idx, cuts = n - 1, []
    while idx >= 0:
        cuts.append(nodes[idx][0])
        idx = back[idx]
    return sorted(cuts)


def plan_cuts(duration, fps, beats, downbeats, sections, lines=None, max_frames=MAX_OUT, lmin=2.5, lmax=5.0,
              target=4.5, xfade_s=0.5, xfade_at=XFADE_AT, beats_per_bar=4, free=False):
    """Créneaux du montage : [{"k", "f0", "f1", "xin", "xout", "need", "section", "label", "occurrence", "q",
    "lines"}] en images de sortie (fps), contigus de 0 à round(durée x fps).
    Programmation dynamique par section sur les coupes candidates (cut_nodes) quantifiées à l'image : coût
    0,5 x (L - cible)^2 + coût du nœud ; contraintes dures lmin <= L <= lmax et L + rallonges de fondu <= max_frames.
    Fondu (xin/xout = demi-fondu de round(xfade_s x fps / 2) images de chaque côté, centré sur le temps fort) quand la
    section suivante change de libellé et que ce libellé est dans xfade_at. Sans grille ou sans chemin : découpe
    régulière. sections : sections de la chronologie ({"label", "occurrence", "s", "e"}) ; lines : vers datés."""
    total = int(round(duration * fps))
    h = int(round(xfade_s * fps / 2))
    secs = merge_short_sections(sections, duration, lmin)
    nodes_all = cut_nodes(beats, downbeats, beats_per_bar, lines, free)
    fmin, fmax = int(math.ceil(lmin * fps - 1e-9)), int(math.floor(lmax * fps + 1e-9))
    segs = []
    for si, s in enumerate(secs):
        a, b = s["s"], s["e"]
        prev_label = secs[si - 1]["label"] if si > 0 else None
        next_label = secs[si + 1]["label"] if si + 1 < len(secs) else None
        xin = h if si > 0 and s["label"] in xfade_at and s["label"] != prev_label else 0
        xout = h if next_label is not None and next_label in xfade_at and next_label != s["label"] else 0
        fa = int(round(a * fps))
        fb = total if si + 1 == len(secs) else int(round(b * fps))
        uniq = {fa: 0.0, fb: 0.0}
        for t, c in nodes_all:
            if a + 0.05 < t < b - 0.05:
                f = int(round(t * fps))
                if fa < f < fb:
                    uniq[f] = min(c, uniq.get(f, 9.0))
        nodes = sorted(uniq.items())
        cuts = _dp(nodes, fps, fmin, fmax, max_frames, xin, xout, target)
        if cuts is None:  # pas de chemin : minimum relâché à 2,0 s, puis découpe régulière
            cuts = _dp(nodes, fps, min(fmin, int(math.ceil(2.0 * fps))), fmax, max_frames, xin, xout, target)
        if cuts is None:
            cuts = _regular(fa, fb, fmax, max_frames, xin, xout)
        for q in range(len(cuts) - 1):
            segs.append({"f0": cuts[q], "f1": cuts[q + 1], "xin": xin if q == 0 else 0,
                         "xout": xout if q == len(cuts) - 2 else 0, "section": s["index"], "label": s["label"],
                         "occurrence": s["occurrence"], "q": q})
    for k, sg in enumerate(segs):
        sg["k"] = k
        sg["need"] = sg["f1"] - sg["f0"] + sg["xin"] + sg["xout"]
        t0, t1 = sg["f0"] / fps, sg["f1"] / fps
        sg["lines"] = [int(ln["n"]) for ln in (lines or []) if "n" in ln
                       and min(t1, ln["e"]) - max(t0, ln["s"]) >= min(0.25, max(0.0, (ln["e"] - ln["s"]) / 2))]
    assert segs and segs[0]["f0"] == 0 and segs[-1]["f1"] == total, (segs[:1], segs[-1:], total)
    assert all(a["f1"] == b["f0"] for a, b in zip(segs, segs[1:]))
    return segs


# ---------------------------------------------------------------- réutilisation


def _gap_s(a, b, fps):
    """Écart en s entre deux créneaux (fin du premier -> début du second)."""
    x, y = (a, b) if a["f0"] <= b["f0"] else (b, a)
    return (y["f0"] - x["f1"]) / fps


def _exempt(a, b):
    """Correspondance de refrain à refrain : même place dans deux passages de refrain différents."""
    return (a["label"] in REUSE_LABELS and b["label"] == a["label"] and a.get("q") == b.get("q")
            and a.get("occurrence") != b.get("occurrence"))


class _Plan:
    """État de la réutilisation : plans, utilisations, plafonds."""

    def __init__(self, segs, fps, max_uses, min_gap_s):
        self.segs, self.fps, self.max_uses, self.min_gap_s = segs, fps, max_uses, min_gap_s
        self.shots = []

    def new(self, sg, reusable=False, climax=False):
        n = len(self.shots)
        self.shots.append({"n": n, "segments": [sg["k"]], "section": sg["section"], "label": sg["label"],
                           "occurrence": sg["occurrence"], "reusable": reusable, "climax": climax, "done": False})
        sg.update({"shot": n, "var": "original", "window": "debut", "reuse": False})
        return n

    def uses(self, n):
        return [self.segs[k] for k in self.shots[n]["segments"]]

    def can_use(self, n, sg):
        sh = self.shots[n]
        if sh.get("dropped") or len(sh["segments"]) >= self.max_uses or sg["k"] in sh["segments"]:
            return False
        if sh.get("done") and sg["need"] > frames_out(sh["frames_src"]):
            return False
        return all(_exempt(u, sg) or _gap_s(u, sg, self.fps) >= self.min_gap_s for u in self.uses(n))

    def reuse(self, n, sg, var):
        sh = self.shots[n]
        sh["segments"] = sorted(sh["segments"] + [sg["k"]])
        sg.update({"shot": n, "var": var, "window": "fin", "reuse": True})

    def free_var(self, n):
        used = {u["var"] for u in self.uses(n)}
        return next((v for v in VAR_ORDER if v not in used), VAR_ORDER[0])


def _finish(shots, segs):
    """Nombre d'images de chaque plan : 81 pour un plan repris ou réutilisable, sinon le besoin de son créneau."""
    for sh in shots:
        if sh.get("dropped"):
            continue
        uses = [segs[k] for k in sh["segments"]]
        if sh.get("done"):
            continue
        if sh["reusable"] or len(uses) > 1:
            sh["frames_src"] = MAX_SRC
        else:
            sh["frames_src"] = frames_src(max(u["need"] for u in uses))
        sh["frames_out"] = frames_out(sh["frames_src"])


def plan_reuse(segs, sections=None, budget=None, fps=FPS_OUT, max_uses=3, min_gap_s=20.0, max_share=0.40,
               climax=None):
    """Remplit seg["shot"], seg["var"], seg["window"], seg["reuse"] et renvoie la liste des plans uniques.
    1. Premier passage d'un refrain : plans neufs générés à 81 images (repris ensuite par d'autres fenêtres).
    2. Passages suivants : mêmes plans, même ordre, variation selon le passage (2e miroir, 3e recadrage, 4e miroir +
       recadrage), fenêtre de fin ; plan neuf si un plafond l'interdit (3 utilisations, 20 s d'écart hors
       correspondance de refrain à refrain).
    3. climax (True, ou None = si le budget le permet) : le dernier créneau du dernier refrain repris reçoit un plan
       neuf.
    4. Au plus max_share de créneaux repris (les reprises les plus tardives redeviennent des plans neufs).
    5. budget (nombre maximal de plans uniques) : reuse_more convertit des créneaux tardifs en reprises, dans les
       plafonds. sections : inutilisé (libellé et passage sont copiés dans chaque créneau), gardé pour la signature."""
    st = _Plan(segs, fps, max_uses, min_gap_s)
    first_occ, pools, pos = {}, {}, {}
    for sg in segs:
        lab, occ = sg["label"], sg["occurrence"]
        if lab not in REUSE_LABELS:
            st.new(sg)
            continue
        first_occ.setdefault(lab, occ)
        q = pos.get((lab, occ), 0)
        pos[(lab, occ)] = q + 1
        sg["q"] = q
        if occ == first_occ[lab]:
            pools.setdefault(lab, []).append(st.new(sg, reusable=True))
            continue
        pool = pools[lab]
        cand = pool[q % len(pool)]
        rank = occ - first_occ[lab] + 1
        var = VAR_ORDER[(rank - 2) % len(VAR_ORDER)]
        if st.can_use(cand, sg) and var not in {u["var"] for u in st.uses(cand)}:
            st.reuse(cand, sg, var)
        else:
            st.new(sg)
    unique = len(st.shots)
    want_climax = climax if climax is not None else bool(budget and unique + 1 <= budget)
    if want_climax:
        reused = [sg for sg in segs if sg["reuse"] and sg["label"] in REUSE_LABELS]
        if reused:
            last_occ = max(sg["occurrence"] for sg in reused)
            sg = [x for x in reused if x["occurrence"] == last_occ][-1]
            old = st.shots[sg["shot"]]
            old["segments"].remove(sg["k"])
            st.new(sg, climax=True)
    limit = int(math.floor(max_share * len(segs) + 1e-9))
    for sg in reversed(segs):
        if sum(x["reuse"] for x in segs) <= limit:
            break
        if sg["reuse"]:
            st.shots[sg["shot"]]["segments"].remove(sg["k"])
            st.new(sg)
    _finish(st.shots, segs)
    if budget is not None and len(st.shots) > budget:
        reuse_more(segs, st.shots, budget, fps=fps, max_uses=max_uses, min_gap_s=min_gap_s, max_share=max_share)
    return compact(segs, st.shots)


_PRIORITY = {"bridge": 1, "instrumental": 2, "outro": 3, "intro": 4, "chorus": 6}


def reuse_more(segs, shots, max_unique, done=(), fps=FPS_OUT, max_uses=3, min_gap_s=20.0, max_share=0.40):
    """Dégradation dans les plafonds : convertit des créneaux à plan neuf en reprises d'un plan existant (de la même
    famille de préférence : même libellé), miroir ou recadrage, fenêtre de fin, jusqu'à max_unique plans uniques.
    Ordre : couplets 2 et suivants, pont, instrumental, outro, intro, couplet 1 ; les plus tardifs d'abord. Les plans
    de `done` (déjà générés) ne sont jamais supprimés et ne servent de source que s'ils sont assez longs ; un plan pas
    encore généré qui devient source passe à 81 images. Les plans supprimés restent dans la liste (dropped=True :
    numéros stables pendant le job). Renvoie le nombre de créneaux convertis."""
    st = _Plan(segs, fps, max_uses, min_gap_s)
    st.shots = shots
    done = set(done)
    for sh in shots:
        if sh["n"] in done:
            sh["done"] = True
    limit = int(math.floor(max_share * len(segs) + 1e-9))

    def alive():
        return sum(not sh.get("dropped") for sh in shots)

    def prio(sg):
        p = _PRIORITY.get(sg["label"], 0 if sg["occurrence"] > 1 else 5)
        return (p, -sg["f0"])

    cands = [sg for sg in segs if not sg["reuse"]
             and len(shots[sg["shot"]]["segments"]) == 1 and not shots[sg["shot"]].get("done")
             and not shots[sg["shot"]]["reusable"] and not shots[sg["shot"]].get("climax")]
    converted = 0
    for sg in sorted(cands, key=prio):
        if alive() <= max_unique or sum(x["reuse"] for x in segs) + 1 > limit:
            break
        own = sg["shot"]
        # Candidat revérifié : la liste est calculée avant la boucle, et un plan devenu entre-temps la source d'une
        # reprise (deux créneaux) ne peut plus être supprimé (sinon un créneau pointerait sur un plan supprimé).
        if shots[own].get("dropped") or shots[own]["segments"] != [sg["k"]]:
            continue
        best = None
        for sh in shots:
            n = sh["n"]
            if n == own or not st.can_use(n, sg):
                continue
            uses = st.uses(n)
            gap = min(_gap_s(u, sg, fps) for u in uses)
            key = (sh["label"] != sg["label"], not (sh.get("done") or sh["reusable"]), -gap)
            if best is None or key < best[0]:
                best = (key, n)
        if best is None:
            continue
        n = best[1]
        shots[own].update({"dropped": True, "segments": []})
        st.reuse(n, sg, st.free_var(n))
        if not shots[n].get("done"):
            shots[n].update({"frames_src": MAX_SRC, "frames_out": MAX_OUT})
        converted += 1
    check_links(segs, shots)
    return converted


def check_links(segs, shots):
    """Garde-fou (AssertionError) : chaque créneau désigne un plan non supprimé qui le contient, et chaque plan ne
    liste que des créneaux qui le désignent."""
    by = {sh["n"]: sh for sh in shots}
    for sg in segs:
        sh = by.get(sg["shot"])
        assert sh is not None and not sh.get("dropped") and sg["k"] in sh["segments"], \
            f"créneau {sg['k']} : plan {sg['shot']} absent, supprimé ou sans ce créneau"
    for sh in shots:
        for k in sh["segments"]:
            assert segs[k]["shot"] == sh["n"], f"plan {sh['n']} : créneau {k} attribué au plan {segs[k]['shot']}"


def compact(segs, shots):
    """Retire les plans supprimés et renumérote dans l'ordre de première utilisation (avant la génération
    seulement : pendant le job, garder les numéros)."""
    check_links(segs, shots)
    live = sorted((sh for sh in shots if not sh.get("dropped") and sh["segments"]), key=lambda s: min(s["segments"]))
    remap = {sh["n"]: i for i, sh in enumerate(live)}
    out = []
    for sh in live:
        x = {k: v for k, v in sh.items() if k not in ("done", "dropped")}
        x["n"] = remap[sh["n"]]
        out.append(x)
    for sg in segs:
        sg["shot"] = remap[sg["shot"]]
    return out


def reuse_stats(segs, fps=FPS_OUT):
    """meta.reuse : {"segments", "shots_unique", "shots_reused" (créneaux repris), "share", "uses_max", "min_gap_s"
    (plus petit écart entre deux utilisations d'un même plan hors correspondance de refrain, None s'il n'y en a
    pas)}."""
    by = {}
    for sg in segs:
        by.setdefault(sg["shot"], []).append(sg)
    gaps = []
    for uses in by.values():
        for i, a in enumerate(uses):
            for b in uses[i + 1:]:
                if not _exempt(a, b):
                    gaps.append(_gap_s(a, b, fps))
    reused = sum(bool(sg.get("reuse")) for sg in segs)
    return {"segments": len(segs), "shots_unique": len(by), "shots_reused": reused,
            "share": round(reused / len(segs), 3) if segs else 0.0,
            "uses_max": max((len(u) for u in by.values()), default=0),
            "min_gap_s": round(min(gaps), 2) if gaps else None}


def check_plan(segs, shots, total_frames=None, max_uses=3, min_gap_s=20.0, fps=FPS_OUT):
    """Garde-fous (ValueError) : créneaux contigus, aucun créneau plus long que son plan (jamais d'étirement, de
    ralenti ni d'image figée), plans en 4n+1 <= 81, plafonds d'utilisation et d'écart."""
    if not segs or segs[0]["f0"] != 0 or (total_frames is not None and segs[-1]["f1"] != total_frames):
        raise ValueError("créneaux : début ou fin incorrects")
    for a, b in zip(segs, segs[1:]):
        if a["f1"] != b["f0"]:
            raise ValueError(f"créneaux non contigus en {a['f1']}")
    by_n = {sh["n"]: sh for sh in shots}
    for sg in segs:
        sh = by_n.get(sg["shot"])
        if sh is None:
            raise ValueError(f"créneau {sg['k']} sans plan")
        fs = sh["frames_src"]
        if fs > MAX_SRC or (fs - 1) % 4:
            raise ValueError(f"plan {sh['n']} : {fs} images (attendu 4n+1 <= {MAX_SRC})")
        if sg["need"] > frames_out(fs):
            raise ValueError(f"créneau {sg['k']} : {sg['need']} images > plan {sh['n']} de {frames_out(fs)} "
                             "(jamais d'étirement)")
    for sh in shots:
        uses = [segs[k] for k in sh["segments"]]
        if len(uses) > max_uses:
            raise ValueError(f"plan {sh['n']} utilisé {len(uses)} fois")
        for i, a in enumerate(uses):
            for b in uses[i + 1:]:
                if not _exempt(a, b) and _gap_s(a, b, fps) < min_gap_s:
                    raise ValueError(f"plan {sh['n']} repris à moins de {min_gap_s} s")
    return True


def plan(timeline, budget=None, fps=FPS_OUT, lmin=2.5, lmax=5.0, target=4.5, max_share=0.40, climax=None,
         max_frames=MAX_OUT, max_uses=3, min_gap_s=20.0, xfade_s=0.5):
    """Étape E2 complète depuis la chronologie (timeline.build_timeline) : {"segments", "shots", "reuse"}.
    budget : plafond de plans uniques (4.5) ou None. S'il est dépassé dans les plafonds, on allonge les créneaux
    (cible lmax - 0,25 s, au moins 3,5 s) ; s'il l'est encore, reuse["over_budget"] = True (à l'appelant de relever
    le plafond ou la part réutilisée)."""
    D = float(timeline["duration_s"])
    total = int(round(D * fps))
    kw = dict(beats=timeline.get("beats") or [], downbeats=timeline.get("downbeats") or [],
              sections=timeline.get("sections") or [], lines=timeline.get("lines") or [], max_frames=max_frames,
              lmax=lmax, xfade_s=xfade_s, beats_per_bar=timeline.get("beats_per_bar") or 4,
              free=bool(timeline.get("free_tempo")))
    tries = [(target, lmin)]
    if budget is not None:
        tries.append((max(target, lmax - 0.25), max(lmin, 3.5)))
    best = None
    for tgt, lm in tries:
        segs = plan_cuts(D, fps, target=tgt, lmin=lm, **kw)
        shots = plan_reuse(segs, kw["sections"], budget, fps=fps, max_uses=max_uses, min_gap_s=min_gap_s,
                           max_share=max_share, climax=climax)
        if best is None or len(shots) < len(best[1]):
            best = (segs, shots, tgt, lm)
        if budget is None or len(shots) <= budget:
            break
    segs, shots, tgt, lm = best
    check_plan(segs, shots, total, max_uses, min_gap_s, fps)
    stats = reuse_stats(segs, fps)
    stats.update({"over_budget": bool(budget is not None and len(shots) > budget), "budget": budget,
                  "target_s": tgt, "lmin_s": lm})
    return {"segments": segs, "shots": shots, "reuse": stats}
