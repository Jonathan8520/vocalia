"""Mesures objectives sur des paroles (sans modèle) : structure, syllabes, rimes, langue, mélange de langues.
Sert à comparer les générateurs de paroles (M2) et à refuser une proposition ratée avant de la montrer.
Le décompte des syllabes et des rimes est une approximation graphique (français ; hébreu sans voyelles),
suffisante pour comparer. En français pur, les mesures sont celles d'avant l'ajout de l'hébreu."""
import re
import statistics
import unicodedata

from . import langs
from . import textnorm as tn

# Balises françaises (saisies par l'utilisatrice) ou hébraïques -> balises comprises par ACE-Step.
TAG_FR_EN = {
    "couplet": "Verse", "refrain": "Chorus", "pont": "Bridge", "pre-refrain": "Pre-Chorus", "prerefrain": "Pre-Chorus",
    "intro": "Intro", "introduction": "Intro", "fin": "Outro", "final": "Outro", "outro": "Outro", "conclusion": "Outro",
    "verse": "Verse", "chorus": "Chorus", "bridge": "Bridge", "pre-chorus": "Pre-Chorus", "hook": "Chorus",
    "interlude": "Interlude", "solo": "Instrumental", "instrumental": "Instrumental",
    "בית": "Verse", "פזמון": "Chorus", "גשר": "Bridge", "פתיחה": "Intro", "סיום": "Outro", "מעבר": "Bridge",
}
TAG_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
VOWELS = "aeiouyàâäéèêëîïôöùûüœæáíóúãõòì"
STOP_FR = set("le la les un une des de du et à au aux en dans pour sur avec que qui ne pas plus tout tous toi moi"
              " je tu il elle nous vous ils elles mon ma mes ton ta tes son sa ses notre nos votre vos est sont ce"
              " cette ces on y se te me lui leur comme mais ou où quand si".split())
# Vers « longs » : plus de 12 syllabes chantées. En hébreu (sans voyelles écrites), he_syllables compte en moyenne
# 1,7 syllabe de trop par vers (9 vers comptés à la main, banc vocalia-dev-paroles-he-cpu du 2026-12-06) : le seuil
# sur l'estimation est donc 14.
LONG_LINE = {"he": 14}
# Mots outils propres à l'anglais (aucun n'est un mot français courant : ni « a », « on », « me », « as », « do ») : un
# vers qui en a au moins deux, et plus que de mots outils français, est compté comme écrit en anglais (vu le 2026-12-06 :
# couplets entiers en anglais dans une chanson française « avec quelques mots d'hébreu », contrôles passés).
STOP_EN = set("the and of to is are was were my your our their with for in it its this that what when where we you"
              " they he she be will at from by like into all every let's i'm you're it's don't can't".split())
# Langues pour lesquelles ce compte est fiable (en allemand, « in », « was », « will » sont des mots du pays ; en
# italien, « in » aussi).
EN_LINE_LANGS = ("fr", "he")
# Mots outils de l'hébreu (sans voyelles) ; un mot préfixé (ו, ה, ב, ל, מ, ש, כ + mot outil) compte aussi.
STOP_HE = set("""של את על עם אל לא כן גם כי אם או אבל רק עוד כבר כמו כל הכל מה מי איך למה זה זאת זו
הוא היא הם הן אני אתה אנחנו אתם יש אין היה הייתה יהיה לי לך לו לה לנו שלי שלך שלו שלה שלנו
אותי אותך אותו אותה איתי איתך פה כאן שם אז עכשיו תמיד היום הנה ככה מאוד עד אחד אחת""".split())
HE_PREFIXES = "ובהלמשכ"
# Pour la rime en hébreu : lettres finales, ט = ת, ע = א, ק = כ, ך (kh) = ח.
HE_SOUND = str.maketrans("ךםןףץטעק", "חמנפצתאכ")
_SEMITIC_MARKS = re.compile("[\u0591-\u05bd\u05bf-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")


def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def normalize_tags(lyrics):
    """Convertit [Couplet 2], [Refrain], [פזמון]... en [Verse 2], [Chorus]... ; laisse les autres balises intactes.
    Si tout le texte est en majuscules (verrouillage), le repasse en minuscules : ACE-Step chante les majuscules en criant.
    Seules les lettres à casse comptent (l'hébreu n'a pas de majuscules)."""
    out = []
    letters = [c for c in lyrics if c.isupper() or c.islower()]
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
    """Mots d'un vers, en minuscules, accents gardés (ils comptent pour les syllabes du français).
    Toutes les lettres comptent (ñ, ó, ß, hébreu...) ; niqqud et geresh sont retirés avant le découpage."""
    line = re.sub(r"\([^)]*\)", " ", line)  # chœurs entre parenthèses
    line = unicodedata.normalize("NFC", _SEMITIC_MARKS.sub("", unicodedata.normalize("NFD", line)))
    line = tn._GERESH.sub("", line).replace(tn.MAQAF, " ")
    line = line.lower().replace("’", "'")
    return re.findall(r"[^\W\d_]+", line)


def _is_hebrew(w):
    return bool(tn.HE_LETTER.match(w))


# Lettres modificatives d'une vraie écriture étrangère : comptées comme cette écriture, pas comme neutres.
_MODIFIER_SCRIPTS = ("CYRILLIC", "GREEK", "ARABIC", "HANGUL", "KATAKANA", "HIRAGANA", "CJK", "THAI", "DEVANAGARI")


def letter_script(c):
    """Écriture d'un caractère : "he" (hébreu, yiddish), "latin", "neutral" (sans écriture propre : indicateurs
    ordinaux º ª, lettres modificatives ʼ ʾ ᵉ ʳ ⁿ, µ, chiffres non décimaux ² ½ Ⅱ) ou "other" (arabe, coréen, thaï,
    cyrillique...)."""
    if tn.HE_LETTER.match(c):
        return "he"
    name = unicodedata.name(c, "")
    if name.startswith("LATIN"):
        return "latin"
    # Exposants latins « ⁿ » « ⁱ » (2ⁿᵈ : nommés SUPERSCRIPT LATIN, pas MODIFIER LETTER) et « µ » (MICRO SIGN) :
    # neutres aussi (revue du 2026-12-06).
    if (not unicodedata.category(c).startswith("L") or "ORDINAL INDICATOR" in name
            or name.startswith("SUPERSCRIPT LATIN") or name == "MICRO SIGN"
            or (name.startswith("MODIFIER LETTER") and not any(x in name for x in _MODIFIER_SCRIPTS))):
        return "neutral"
    return "other"


def stray_words(lines):
    """Mots écrits dans une écriture inattendue : lettres ni latines ni hébraïques (arabe, coréen, thaï, cyrillique...),
    ou mot qui mélange lettres hébraïques et latines (« סמingly »). Accident de génération vu sur Gemma 4 en hébreu
    (2026-12-06, 4 textes sur 6) : ACE-Step ne saurait pas le chanter et la traduction l'« embellit »."""
    out = []
    for l in lines:
        for w in _words(l):
            scripts = {letter_script(c) for c in w} - {"neutral"}  # « 80º », « 1ᵉʳ », « lʼamour », « m² »
            if "other" in scripts or scripts >= {"he", "latin"}:
                out.append(w)
    return list(dict.fromkeys(out))


def he_syllables(w):
    """Hébreu sans voyelles : ו et י hors initiale = voyelles (וו, יי = consonnes), ה et א finales = voyelles ;
    syllabes = consonnes porteuses, moins 1 si le mot finit par une consonne (syllabe fermée).
    Mesuré sur 108 mots courants : 89 % exacts (contre 81 % pour « lettres / 2 »)."""
    w = w.translate(tn.HE_FINALS).replace("וו", "V").replace("יי", "Y")
    if len(w) <= 1:
        return 1
    last = len(w) - 1
    cons = sum(1 for i, c in enumerate(w) if not ((c in "וי" and i > 0) or (c in "הא" and i == last)))
    return max(1, cons if w[-1] in "והיא" else cons - 1)


def word_syllables(w, last=False, language="fr"):
    if _is_hebrew(w):
        return he_syllables(w)
    groups = re.findall(f"[{VOWELS}]+", w)
    n = len(groups)
    if language in ("fr", "en") and n > 1 and re.search(r"[^aeiouyàâäéèêëîïôöùûü](e|es)$", w):
        n -= 1  # e muet final (approximation)
    if language == "fr" and n > 1 and last and re.search(r"[^aeiouy]ent$", w) and w not in ("vent", "dent", "lent", "cent", "sent"):
        n -= 1  # « chantent » en fin de vers
    return max(n, 1) if groups else 0


def line_syllables(line, language="fr"):
    ws = _words(line)
    return sum(word_syllables(w, i == len(ws) - 1, language) for i, w in enumerate(ws))


def he_rhyme_key(w):
    w = w.translate(HE_SOUND)
    if len(w) > 1 and w[-1] == "א":
        w = w[:-1] + "ה"  # -א final = -ה final (son « a »)
    return w[-2:]


def rhyme_key(line):
    ws = _words(line)
    if not ws:
        return ""
    if _is_hebrew(ws[-1]):
        return he_rhyme_key(ws[-1])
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


def phrases_found(lyrics, phrases, language="fr"):
    """Phrases imposées retrouvées dans les paroles : True (présente), False (absente) ou None (impossible à
    vérifier : phrase écrite dans une autre écriture que la chanson, inconnue des idées, que le parolier a dû
    translittérer lui-même).
    Comparaison sans accents, niqqud ni ponctuation. Une expression connue (« גם זו לטובה ») est acceptée sous
    toutes ses écritures (« Gam zou lé-tova », « Gam zu letova »)."""
    text = _norm(re.sub(r"\[[^\]]*\]", " ", lyrics))
    out = []
    for p in phrases or []:
        if bool(_norm(p)) and _norm(p) in text:  # règle d'origine, inchangée pour le français
            out.append(True)
            continue
        if not tn.words(p):
            out.append(False)
            continue
        it = langs.find_idea(p)
        sc = tn.text_script(p)
        # Phrase en alphabet hébreu ou arabe dans une chanson d'une autre écriture : le parolier l'a translittérée.
        converted = sc != "latin" and sc != langs.script(language)
        tolerant = converted or bool(it and it["lang"] in langs.TRANSLITERATED)
        alts = [p] + (langs.forms(it) if it else [])
        ok = any(tn.phrase_found(lyrics, a, tolerant) for a in alts)
        out.append(True if ok else (None if converted and not it else False))
    return out


def _english_line(line):
    ws = [w.replace("’", "'") for w in re.findall(r"[A-Za-z’']+", line.lower())]
    en = sum(w in STOP_EN for w in ws)
    return en >= 2 and en > sum(w in STOP_FR for w in ws)


def he_stopword_ratio(words):
    hit = sum(w in STOP_HE or (len(w) > 2 and w[0] in HE_PREFIXES and w[1:] in STOP_HE) for w in words)
    return hit / max(1, len(words))


def analyze(lyrics, language="fr", phrases=None, mix="", declared=()):
    """Mesures des paroles. mix : langue du mélange ('' : aucun) ; declared : expressions annoncées par le
    parolier (ligne EXPRESSIONS). Les clés ajoutées pour l'hébreu et le mélange n'apparaissent que si utiles."""
    secs = sections(lyrics)
    lines = [l for _, ls in secs for l in ls]
    syl = [line_syllables(l, language) for l in lines]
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
    res = {
        "sections": [t for t, _ in secs],
        "lines": len(lines),
        "words": len(words),
        "syllables_mean": round(statistics.mean(syl), 1) if syl else 0,
        "syllables_sd": round(statistics.pstdev(syl), 1) if syl else 0,
        "lines_over_12": sum(s > LONG_LINE.get(language, 12) for s in syl),
        "rhyme_rate": round(rhymed / total, 2) if total else 0,
        "has_chorus": bool(choruses),
        "chorus_consistent": len(set(choruses)) <= 1 if choruses else False,
        "chorus_count": len(choruses),
        "french_stopword_ratio": 0,
        "distinct_word_ratio": round(len(set(words)) / max(1, len(words)), 2),
        "phrases_found": phrases_found(lyrics, phrases, language),
        # Vers avec un crochet qui n'est pas une balise (« [Around a flickering… ») : description ou strophe entre
        # crochets, qu'ACE-Step lirait de travers.
        "bracket_lines": sum(1 for l in lines if "[" in l or "]" in l),
        "stray_words": stray_words(lines)[:8],
    }
    if language in EN_LINE_LANGS and mix != "en":
        res["english_lines"] = sum(1 for l in lines if _english_line(l))
    main_words = words
    exprs = langs.expressions_in(lyrics, language, mix, phrases, declared) if mix or language != "fr" else []
    if mix or exprs:
        body = "\n".join(lines)
        main_words = [w for l in tn.remove_phrases(body, [e["text"] for e in exprs]).split("\n") for w in _words(l)]
        distinct = list(dict.fromkeys(e["text"] for e in exprs))
        res.update({"mix": mix, "mix_expressions": distinct[:12], "mix_count": len(distinct),
                    "mix_word_share": round(1 - len(main_words) / max(1, len(words)), 2)})
    res["french_stopword_ratio"] = round(sum(w in STOP_FR for w in main_words) / max(1, len(main_words)), 2)
    share = tn.hebrew_share(lyrics)
    if language == "he":
        res["hebrew_share"] = round(share, 2)
        res["hebrew_stopword_ratio"] = round(he_stopword_ratio([w for w in main_words if _is_hebrew(w)]), 2)
    else:
        other = sum(1 for c in tn.strip_marks(lyrics) if tn.HE_LETTER.match(c) or tn.AR_LETTER.match(c))
        if other:
            letters = sum(1 for c in tn.strip_marks(re.sub(r"\[[^\]]*\]", " ", lyrics)) if c.isalpha())
            res["non_latin_share"] = round(other / max(1, letters), 2)
    return res


def verdict(m, duration="standard", language="fr"):
    """Contrôle avant de montrer des paroles : structure présente, longueur adaptée, vers chantables, bonne langue,
    mélange de langues raisonnable (au moins une expression, pas plus d'environ un mot sur quatre)."""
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
    # Seuils provisoires pour l'hébreu : 0,47 à 0,56 de mots outils mesurés sur des paroles hébraïques,
    # 0,09 sur du yiddish ; à recalibrer sur les propositions réelles (docs/RESULTS.md).
    if language == "he" and (m.get("hebrew_share", 1) < 0.6 or m.get("hebrew_stopword_ratio", 1) < 0.12):
        problems.append("ne semble pas en hébreu")
    if m.get("english_lines", 0) >= 2:
        problems.append(f"{m['english_lines']} vers en anglais")
    if m.get("bracket_lines", 0):
        problems.append("crochets dans les vers")
    if m.get("stray_words"):
        problems.append("mots dans une écriture inattendue : " + ", ".join(m["stray_words"][:3]))
    if language != "he" and m.get("non_latin_share", 0) > 0:
        problems.append("expression à écrire en lettres latines")
    mix = m.get("mix")
    if mix:
        name = langs.NAMES_FR.get(mix, mix)
        if not m.get("mix_count"):
            problems.append(f"aucune expression en {name}")
        elif m.get("mix_word_share", 0) > 0.3:
            problems.append(f"trop de mots en {name}")
    missing = m.get("phrases_found", []).count(False)
    if missing:
        problems.append(f"{missing} phrase(s) demandée(s) absente(s)")
    return {"pass": not problems, "problems": problems}
