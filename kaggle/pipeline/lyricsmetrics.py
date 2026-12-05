"""Mesures objectives sur des paroles (sans modèle) : structure, syllabes, rimes, langue.
Sert à comparer les générateurs de paroles (M2) et à refuser une proposition ratée avant de la montrer.
Le décompte des syllabes et des rimes est une approximation graphique du français, suffisante pour comparer."""
import re
import statistics
import unicodedata

# Balises françaises (saisies par l'utilisatrice) -> balises comprises par ACE-Step.
TAG_FR_EN = {
    "couplet": "Verse", "refrain": "Chorus", "pont": "Bridge", "pre-refrain": "Pre-Chorus", "prerefrain": "Pre-Chorus",
    "intro": "Intro", "introduction": "Intro", "fin": "Outro", "final": "Outro", "outro": "Outro", "conclusion": "Outro",
    "verse": "Verse", "chorus": "Chorus", "bridge": "Bridge", "pre-chorus": "Pre-Chorus", "hook": "Chorus",
    "interlude": "Interlude", "solo": "Instrumental", "instrumental": "Instrumental",
}
TAG_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
VOWELS = "aeiouyàâäéèêëîïôöùûüœæ"
STOP_FR = set("le la les un une des de du et à au aux en dans pour sur avec que qui ne pas plus tout tous toi moi"
              " je tu il elle nous vous ils elles mon ma mes ton ta tes son sa ses notre nos votre vos est sont ce"
              " cette ces on y se te me lui leur comme mais ou où quand si".split())


def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def normalize_tags(lyrics):
    """Convertit [Couplet 2], [Refrain]... en [Verse 2], [Chorus]... ; laisse les autres balises intactes.
    Si tout le texte est en majuscules (verrouillage), le repasse en minuscules : ACE-Step chante les majuscules en criant."""
    out = []
    letters = [c for c in lyrics if c.isalpha()]
    shouting = letters and sum(c.isupper() for c in letters) / len(letters) > 0.8
    for line in lyrics.replace("\r\n", "\n").split("\n"):
        m = TAG_RE.match(line)
        if m:
            raw = m.group(1).strip()
            base, _, rest = raw.partition(" - ")
            num = re.search(r"\s*(\d+)\s*$", base)
            key = _fold(base[: num.start()] if num else base).strip().lower().replace(" ", "-")
            en = TAG_FR_EN.get(key)
            if en:
                raw = en + (f" {num.group(1)}" if num else "") + (f" - {rest}" if rest else "")
            out.append(f"[{raw}]")
        else:
            line = line.rstrip()
            if shouting:
                line = line.lower()
                line = line[:1].upper() + line[1:]
            out.append(line)
    text = "\n".join(out).strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def sections(lyrics):
    """Liste de (balise, [vers]) ; les vers avant toute balise vont dans une section « Verse »."""
    res, cur = [], None
    for line in lyrics.split("\n"):
        m = TAG_RE.match(line)
        if m:
            cur = (m.group(1).strip(), [])
            res.append(cur)
        elif line.strip():
            if cur is None:
                cur = ("Verse", [])
                res.append(cur)
            cur[1].append(line.strip())
    return res


def _words(line):
    line = re.sub(r"\([^)]*\)", " ", line)  # chœurs entre parenthèses
    line = line.lower().replace("’", "'")
    return re.findall(r"[a-zàâäéèêëîïôöùûüœæç]+", line)


def word_syllables(w, last=False):
    groups = re.findall(f"[{VOWELS}]+", w)
    n = len(groups)
    if n > 1 and re.search(r"[^aeiouyàâäéèêëîïôöùûü](e|es)$", w):
        n -= 1  # e muet final (approximation)
    if n > 1 and last and re.search(r"[^aeiouy]ent$", w) and w not in ("vent", "dent", "lent", "cent", "sent"):
        n -= 1  # « chantent » en fin de vers
    return max(n, 1) if groups else 0


def line_syllables(line):
    ws = _words(line)
    return sum(word_syllables(w, i == len(ws) - 1) for i, w in enumerate(ws))


def rhyme_key(line):
    ws = _words(line)
    if not ws:
        return ""
    w = _fold(ws[-1])
    w = re.sub(r"(es|e|ent|s|x|t|d)$", "", w) or w
    for a, b in (("eaux", "o"), ("eau", "o"), ("au", "o"), ("ai", "e"), ("ei", "e"), ("er", "e"), ("ez", "e"),
                 ("ain", "in"), ("ein", "in"), ("im", "in"), ("an", "en"), ("am", "en"), ("em", "en"),
                 ("oi", "wa"), ("y", "i"), ("ph", "f"), ("qu", "k"), ("c", "k"), ("ss", "s")):
        w = w.replace(a, b)
    m = re.search(r"[aeiouw]+[^aeiouw]*$", w)
    return m.group(0) if m else w[-2:]


def _norm(s):
    return " ".join(re.findall(r"[a-z0-9]+", _fold(s.lower().replace("’", "'"))))


def phrases_found(lyrics, phrases):
    """Phrases imposées retrouvées dans les paroles (comparaison sans accents ni ponctuation)."""
    text = _norm(re.sub(r"\[[^\]]*\]", " ", lyrics))
    return [bool(_norm(p)) and _norm(p) in text for p in phrases or []]


def analyze(lyrics, language="fr", phrases=None):
    secs = sections(lyrics)
    lines = [l for _, ls in secs for l in ls]
    syl = [line_syllables(l) for l in lines]
    choruses = [tuple(ls) for tag, ls in secs if tag.lower().startswith("chorus") or _fold(tag).lower().startswith("refrain")]
    # Rimes : part des vers dont la terminaison rime avec un autre vers (différent) de la même section.
    rhymed = total = 0
    for _, ls in secs:
        keys = [rhyme_key(l) for l in ls]
        for i, k in enumerate(keys):
            total += 1
            if k and any(j != i and keys[j] == k and ls[j].lower() != ls[i].lower() for j in range(len(ls))):
                rhymed += 1
    words = [w for l in lines for w in _words(l)]
    fr_ratio = sum(w in STOP_FR for w in words) / max(1, len(words))
    return {
        "sections": [t for t, _ in secs],
        "lines": len(lines),
        "words": len(words),
        "syllables_mean": round(statistics.mean(syl), 1) if syl else 0,
        "syllables_sd": round(statistics.pstdev(syl), 1) if syl else 0,
        "lines_over_12": sum(s > 12 for s in syl),
        "rhyme_rate": round(rhymed / total, 2) if total else 0,
        "has_chorus": bool(choruses),
        "chorus_consistent": len(set(choruses)) <= 1 if choruses else False,
        "chorus_count": len(choruses),
        "french_stopword_ratio": round(fr_ratio, 2),
        "distinct_word_ratio": round(len(set(words)) / max(1, len(words)), 2),
        "phrases_found": phrases_found(lyrics, phrases),
    }


def verdict(m, duration="standard", language="fr"):
    """Contrôle avant de montrer des paroles : structure présente, longueur adaptée, vers chantables."""
    lo, hi = (8, 26) if duration == "courte" else (18, 60)
    problems = []
    if not m["has_chorus"]:
        problems.append("pas de refrain")
    if not lo <= m["lines"] <= hi:
        problems.append(f"{m['lines']} vers (attendu {lo} à {hi})")
    if m["lines"] and m["lines_over_12"] > max(2, m["lines"] // 5):
        problems.append("trop de vers longs")
    if language == "fr" and m["french_stopword_ratio"] < 0.12:
        problems.append("ne semble pas en français")
    missing = m.get("phrases_found", []).count(False)
    if missing:
        problems.append(f"{missing} phrase(s) demandée(s) absente(s)")
    return {"pass": not problems, "problems": problems}
