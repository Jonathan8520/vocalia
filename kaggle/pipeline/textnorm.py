"""Normalisation de paroles et taux d'erreur de mots (WER), sans dépendance externe.

Gère l'alphabet latin et l'hébreu (niqqud, lettres finales, geresh, maqaf). Les « squelettes consonantiques »
ramènent une expression hébraïque et ses translittérations aux mêmes classes de consonnes, pour retrouver
« גם זו לטובה » sous la forme « Gam zou lé-tova » ou « Gam zu letova » (et inversement)."""
import re
import unicodedata
from functools import lru_cache

_TAG = re.compile(r"\[[^\]]*\]|\([^)]*\)")
HE = "\u05d0-\u05ea\u05f0-\u05f2"  # lettres hébraïques (finales comprises) et ligatures du yiddish
HE_LETTER = re.compile(f"[{HE}]")
AR_LETTER = re.compile("[\u0621-\u064a\u0671-\u06d3]")
HE_FINALS = str.maketrans("ךםןףץ", "כמנפצ")
# Niqqud, cantillation et signes de lecture de l'hébreu (sauf le maqaf U+05BE) ; voyelles brèves de l'arabe.
_SEMITIC_MARKS = re.compile("[\u0591-\u05bd\u05bf-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
_HE_MARKS = re.compile("[\u0591-\u05bd\u05bf-\u05c7]")
# Geresh et gershayim (צ׳, ת״א), souvent tapés ' ou " : ils font partie du mot hébreu qui les précède.
_GERESH = re.compile(f"(?<=[{HE}])[\u05f3\u05f4'\"\u2019`]")
MAQAF = "\u05be"

# Classes de consonnes communes à l'hébreu et aux translittérations latines ; les lettres-voyelles
# (א ה ו י ע) et les voyelles latines sont muettes. װ = « וו » (v).
HE_SKEL = {"ב": "B", "ג": "G", "ד": "D", "ז": "S", "ח": "H", "ט": "T", "כ": "H", "ל": "L", "מ": "M", "נ": "N",
           "ס": "S", "פ": "P", "צ": "S", "ק": "H", "ר": "R", "ש": "S", "ת": "T", "װ": "B"}
LAT_DIGRAPHS = [("'h", "H"), ("kh", "H"), ("tsch", "S"), ("tch", "S"), ("sch", "S"), ("sh", "S"), ("ts", "S"),
                ("tz", "S"), ("ph", "P"), ("th", "T"), ("ck", "H"), ("qu", "H"), ("gu", "G")]
LAT_SKEL = {"b": "B", "v": "B", "w": "B", "f": "P", "p": "P", "g": "G", "d": "D", "z": "S", "s": "S", "c": "H",
            "k": "H", "q": "H", "x": "H", "t": "T", "l": "L", "m": "M", "n": "N", "r": "R", "j": "S"}
# Découpage en mots pour la recherche d'expressions : espaces et traits d'union (latins et maqaf) ;
# l'apostrophe reste dans le mot (« Lé'haïm », « l'amour »).
_TOKEN = re.compile("[^\\s\\-\u05be\u2010-\u2015]+")


def lyrics_to_text(lyrics):
    """Retire les balises de structure ([Couplet], [Refrain]...) et les indications entre parenthèses."""
    return _TAG.sub(" ", lyrics or "")


def strip_niqqud(text):
    """Hébreu sans voyelles ni cantillation, pour ACE-Step (le tokenizer Qwen3 découpe le niqqud en octets et
    casse les mots). Le maqaf devient « - ». Un texte sans lettre hébraïque est rendu tel quel."""
    if not text or not HE_LETTER.search(text):
        return text
    t = _HE_MARKS.sub("", unicodedata.normalize("NFD", text)).replace(MAQAF, "-")
    return unicodedata.normalize("NFC", t)


def strip_marks(text):
    """Retire accents, niqqud et cantillation (signes combinants)."""
    t = unicodedata.normalize("NFD", (text or "").replace("’", "'"))
    return unicodedata.normalize("NFC", "".join(c for c in t if unicodedata.category(c) != "Mn"))


def fold(text):
    """Texte comparable quelle que soit la graphie : sans accents ni niqqud, minuscules, lettres finales
    hébraïques repliées, ponctuation remplacée par des espaces (l'apostrophe est gardée)."""
    t = _GERESH.sub("", strip_marks(text)).lower().translate(HE_FINALS).replace(MAQAF, " ")
    t = t.replace("œ", "oe").replace("æ", "ae").replace("ß", "ss")
    return re.sub(r"[^\w'\s]|_", " ", t)


@lru_cache(maxsize=65536)
def words(text):
    """Mots repliés (voir fold), apostrophes comprises comme séparateurs (tuple : résultat mis en cache)."""
    return tuple(w for w in re.split(r"[\s']+", fold(text)) if w)


def text_script(text):
    """Écriture dominante d'un texte : 'hebrew', 'arabic' ou 'latin' (par défaut, aussi sans lettre)."""
    letters = [c for c in text or "" if c.isalpha()]
    he = sum(bool(HE_LETTER.match(c)) for c in letters)
    ar = sum(bool(AR_LETTER.match(c)) for c in letters)
    lat = len(letters) - he - ar
    if he > max(ar, lat):
        return "hebrew"
    if ar > max(he, lat):
        return "arabic"
    return "latin"


def hebrew_share(text):
    """Part des lettres hébraïques parmi les lettres (balises exclues)."""
    letters = [c for c in strip_marks(re.sub(r"\[[^\]]*\]", " ", text or "")) if c.isalpha()]
    return sum(bool(HE_LETTER.match(c)) for c in letters) / max(1, len(letters))


@lru_cache(maxsize=65536)
def skeleton(text, ch="S"):
    """Squelette consonantique commun à l'hébreu et à ses translittérations.
    ch : son de « ch » en lettres latines (« S » à la française : Chabbat ; « H » ailleurs : L'chaim)."""
    t = _GERESH.sub("", strip_marks(text)).lower().translate(HE_FINALS).replace("וו", "װ").replace("œ", "oe")
    out = []
    for tok in re.findall(f"[{HE}]+|[a-z']+", t):
        if HE_LETTER.match(tok):
            s = "".join(HE_SKEL.get(c, "") for c in tok)
        else:
            s = tok.replace("ch", ch)
            for a, b in LAT_DIGRAPHS:
                s = s.replace(a, b)
            s = "".join(c if c.isupper() else LAT_SKEL.get(c, "") for c in s)
        out.append(re.sub(r"(.)\1+", r"\1", s))
    return "".join(out)


@lru_cache(maxsize=65536)
def wed(a, b, soft="H"):
    """Distance d'édition ; insérer ou supprimer un « H » (h, kh, ח, כ...) ne coûte que 0,5."""
    cost = lambda c: 0.5 if c == soft else 1.0
    prev = [0.0]
    for y in b:
        prev.append(prev[-1] + cost(y))
    for x in a:
        cur = [prev[0] + cost(x)]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + cost(x), cur[j - 1] + cost(y), prev[j - 1] + (0 if x == y else 1)))
        prev = cur
    return prev[-1]


def tokens(line):
    return [(m.start(), m.end(), m.group()) for m in _TOKEN.finditer(line or "")]


def match_spans(line, phrase, tolerant=True):
    """Positions (début, fin) dans `line` des suites de mots qui correspondent à `phrase`.
    1) même texte replié (accents, niqqud, ponctuation, casse ignorés) ;
    2) si tolerant, même squelette consonantique :
       - squelette de moins de 5 consonnes : mot pour mot, même nombre de mots, squelette identique à chaque mot
         (« Ima chéli » = « אמא שלי », mais pas « mise, le ») ;
       - sinon, sur des mots consécutifs, à une petite distance près (0,5 si moins de 8 consonnes, sinon 1) et
         à ±2 mots près (« Gamzou letovah » = « Gam zou lé-tova » = « גם זו לטובה »).
       À réserver aux translittérations et aux écritures différentes : entre deux textes latins ordinaires,
       des squelettes se ressemblent trop (« Cheers » = « courais »)."""
    toks = tokens(line)
    ptoks = [t for _, _, t in tokens(phrase) if words(t)]
    if not toks or not ptoks:
        return []
    n = len(ptoks)
    target = " ".join(words(phrase))
    folded = [" ".join(words(t)) for _, _, t in toks]
    spans, i = [], 0
    while i + n <= len(toks):
        if " ".join(f for f in folded[i:i + n] if f) == target and folded[i] and folded[i + n - 1]:
            spans.append((toks[i][0], toks[i + n - 1][1]))
            i += n
        else:
            i += 1
    if spans or not tolerant:
        return spans
    for ch in ("S", "H"):
        sp = skeleton(phrase, ch)
        if len(sp) < 3:
            continue
        for ch2 in ("S", "H"):
            sks = [skeleton(t, ch2) for _, _, t in toks]
            if len(sp) < 5:
                per_word = [skeleton(t, ch) for t in ptoks]
                spans = [(toks[i][0], toks[i + n - 1][1]) for i in range(len(toks) - n + 1) if sks[i:i + n] == per_word]
            else:
                spans = _fuzzy_spans(toks, sks, sp, n)
            if spans:
                return spans
    return spans


def _fuzzy_spans(toks, sks, sp, n, slack=2):
    tol = 0.5 if len(sp) < 8 else 1.0
    spans, i = [], 0
    while i < len(toks):
        end = None
        if sks[i]:
            for j in range(i + 1, min(len(toks), i + n + slack) + 1):
                if abs((j - i) - n) > slack or not sks[j - 1]:
                    continue
                cand = "".join(sks[i:j])
                if abs(len(cand) - len(sp)) <= 2 and wed(sp, cand) <= tol:
                    end = j
                    break
        if end:
            spans.append((toks[i][0], toks[end - 1][1]))
            i = end
        else:
            i += 1
    return spans


def phrase_found(lyrics, phrase, tolerant=True):
    """La phrase est-elle dans les paroles (vers par vers, balises ignorées) ? Voir match_spans."""
    body = re.sub(r"\[[^\]]*\]", " ", lyrics or "")
    return any(match_spans(line, phrase, tolerant) for line in body.split("\n"))


def remove_phrases(text, phrases, tolerant=False):
    """Efface du texte (vers par vers) les expressions données, par exemple les mots d'une autre langue."""
    out = []
    for line in (text or "").split("\n"):
        for p in phrases or ():
            for s, e in sorted(match_spans(line, p, tolerant), reverse=True):
                line = line[:s] + " " * (e - s) + line[e:]
        out.append(line)
    return "\n".join(out)


def normalize_words(text):
    # Le niqqud et les voyelles arabes sont retirés AVANT la ponctuation : sinon « גַּם » devient « ג ם ».
    text = unicodedata.normalize("NFC", _SEMITIC_MARKS.sub("", unicodedata.normalize("NFD", text or "")))
    text = _GERESH.sub("", text).replace(MAQAF, " ").lower()
    text = text.replace("’", "'").replace("œ", "oe").replace("æ", "ae")
    text = re.sub(r"[^\w'\s-]", " ", text)
    text = re.sub(r"[-']", " ", text)  # l'amour -> l amour ; peut-être -> peut être
    words_ = text.split()
    return [w for w in words_ if not w.isdigit() or len(w) < 5]


def _strip_accents(w):
    return "".join(c for c in unicodedata.normalize("NFD", w) if unicodedata.category(c) != "Mn")


def _canon(w):
    return _strip_accents(w).translate(HE_FINALS)


def edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def lcs_len(a, b):
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1]))
        prev = cur
    return prev[-1]


def phonetic_tokens(words_):
    """Mots -> squelettes non vides (pour l'hébreu : tolère graphies pleine et défective, ט/ת, כ/ח/ק...)."""
    return [s for s in (skeleton(w) for w in words_) if s]


def compare(expected_lyrics, transcript, exclude=(), phonetic=False):
    """Compare les paroles prévues et la transcription. Accents ignorés (le chant les rend ambigus).
    exclude : expressions retirées des paroles prévues avant la comparaison (mots d'une autre langue, que
    Whisper, réglé sur la langue principale, ne peut pas écrire à l'identique).
    phonetic : ajoute le rappel sur les squelettes consonantiques (« recall_phonetic ») ; utile en hébreu,
    où l'orthographe varie (אמא/אימא) et où le rappel par mots exacts est trop sévère."""
    text = lyrics_to_text(expected_lyrics)
    if exclude:
        text = remove_phrases(text, exclude)
    ref = [_canon(w) for w in normalize_words(text)]
    hyp = [_canon(w) for w in normalize_words(transcript)]
    if not ref:
        return {"wer": None, "recall": None, "ref_words": 0, "hyp_words": len(hyp)}
    wer = edit_distance(ref, hyp) / len(ref)
    recall = lcs_len(ref, hyp) / len(ref)  # part des mots prévus retrouvés dans l'ordre
    res = {"wer": round(wer, 3), "recall": round(recall, 3), "ref_words": len(ref), "hyp_words": len(hyp)}
    if exclude:
        res["excluded_words"] = len(normalize_words(lyrics_to_text(expected_lyrics))) - len(ref)
    if phonetic:
        a, b = phonetic_tokens(ref), phonetic_tokens(hyp)
        res["recall_phonetic"] = round(lcs_len(a, b) / len(a), 3) if a else None
    return res
