"""Langues des chansons : noms, codes Whisper, écritures, mélange de langues et idées d'expressions.

Contrat partagé avec le Worker (worker/src/engine.js : LANGUAGES, MIX_LANGUAGES) et le site (site/js/langues.js) :
- language : langue principale chantée ('fr' par défaut) ;
- mix : langue dont on glisse « de temps en temps » quelques courtes expressions ('' : aucun mélange),
  toujours différente de language.
Sans dépendance : importable sans GPU (tests locaux)."""
import hashlib
import re
import unicodedata

from . import textnorm as _tn

LANGUAGES = ("fr", "en", "es", "it", "de", "pt", "he")
MIX_LANGUAGES = ("he", "en", "es", "it", "ar", "yi")

NAMES_FR = {"fr": "français", "en": "anglais", "es": "espagnol", "it": "italien", "de": "allemand", "pt": "portugais",
            "he": "hébreu", "ar": "arabe", "yi": "yiddish"}
NAMES_EN = {"fr": "French", "en": "English", "es": "Spanish", "it": "Italian", "de": "German", "pt": "Portuguese",
            "he": "Hebrew", "ar": "Arabic", "yi": "Yiddish"}
# Noms acceptés par Whisper (transformers : generate_kwargs["language"]).
WHISPER = {"fr": "french", "en": "english", "es": "spanish", "it": "italian", "de": "german", "pt": "portuguese",
           "he": "hebrew", "ar": "arabic", "yi": "yiddish"}
# Écriture de chaque langue (le yiddish s'écrit en alphabet hébreu).
SCRIPTS = {"he": "hebrew", "yi": "hebrew", "ar": "arabic"}


def script(code):
    return SCRIPTS.get(code or "fr", "latin")


def language_of(p):
    """Langue principale d'un job (valeur inconnue -> français)."""
    lang = (p or {}).get("language") or "fr"
    return lang if lang in LANGUAGES else "fr"


def mix_of(p):
    """Langue du mélange d'un job : '' si absente, inconnue ou égale à la langue principale."""
    mix = (p or {}).get("mix") or ""
    return mix if mix in MIX_LANGUAGES and mix != language_of(p) else ""


def whisper_language(lang):
    """Code Vocalia ('he') ou nom Whisper ('hebrew') -> nom Whisper ; None -> None (détection automatique)."""
    if not lang:
        return None
    lang = str(lang).lower()
    if lang in WHISPER:
        return WHISPER[lang]
    return lang if lang in WHISPER.values() else "french"


def code_of_whisper(name):
    """Nom ou code Whisper ('hebrew', '<|he|>', 'he') -> code ('he') ; inconnu -> le nom tel quel."""
    name = (name or "").strip("<|>").lower()
    for code, n in WHISPER.items():
        if name in (code, n):
            return code
    return name


# Idées d'expressions, reprises de site/js/langues.js (même ordre, mêmes graphies).
# fr : graphie à la française (chanson en français) ; intl : graphie internationale (autre langue latine) ;
# native : écriture d'origine ; he : graphie en alphabet hébreu pour une chanson en hébreu (arabe compris,
# comme l'écrit l'hébreu courant) ; sens : traduction ; tags : occasions.
IDEAS = {
    "he": [
        {"fr": "Gam zou lé-tova", "intl": "Gam zu letova", "native": "גם זו לטובה", "sens": "tout est pour le bien", "tags": ["reconfort", "vie"]},
        {"fr": "Mazal tov", "native": "מזל טוב", "sens": "félicitations !", "tags": ["anniv", "mariage", "enfant", "fete"]},
        {"fr": "Lé'haïm", "intl": "L'chaim", "native": "לחיים", "sens": "à la vie !", "tags": ["fete", "mariage", "anniv"]},
        {"fr": "Ad méa vé-essrim", "intl": "Ad me'ah ve'esrim", "native": "עד מאה ועשרים", "sens": "jusqu'à 120 ans !", "tags": ["anniv", "maman"]},
        {"fr": "Yom houlédet saméa'h", "intl": "Yom huledet sameach", "native": "יום הולדת שמח", "sens": "joyeux anniversaire", "tags": ["anniv"]},
        {"fr": "Siman tov ou-mazal tov", "intl": "Siman tov u'mazal tov", "native": "סימן טוב ומזל טוב", "sens": "bon signe et félicitations", "tags": ["mariage", "enfant", "fete"]},
        {"fr": "Ima chéli", "intl": "Ima sheli", "native": "אמא שלי", "sens": "ma maman", "tags": ["maman"]},
        {"fr": "Néchama", "intl": "Neshama", "native": "נשמה", "sens": "mon âme, mon cœur", "tags": ["amour", "enfant"]},
        {"fr": "Motek", "native": "מותק", "sens": "mon chéri, ma chérie", "tags": ["enfant", "amour"]},
        {"fr": "Lé-dor va-dor", "intl": "L'dor vador", "native": "לדור ודור", "sens": "de génération en génération", "tags": ["maman", "enfant", "souvenir"]},
        {"fr": "Toda raba", "native": "תודה רבה", "sens": "merci beaucoup", "tags": ["maman", "souvenir"]},
        {"fr": "Chabbat chalom", "intl": "Shabbat shalom", "native": "שבת שלום", "sens": "bon chabbat", "tags": ["fete"]},
        {"fr": "Baroukh Hachem", "intl": "Baruch Hashem", "native": "ברוך השם", "sens": "Dieu merci", "tags": ["reconfort", "vie"]},
        {"fr": "Kol hakavod", "native": "כל הכבוד", "sens": "bravo !", "tags": ["anniv", "enfant"]},
        {"fr": "Bé-hatsla'ha", "intl": "B'hatzlacha", "native": "בהצלחה", "sens": "bonne chance, plein de réussite", "tags": ["vie"]},
        {"fr": "Réfoua chéléma", "intl": "Refuah shleimah", "native": "רפואה שלמה", "sens": "prompt rétablissement", "tags": ["reconfort"]},
        {"fr": "Baroukh haba", "intl": "Baruch haba", "native": "ברוך הבא", "sens": "bienvenue", "tags": ["enfant", "mariage"]},
        {"fr": "Sim'ha", "intl": "Simcha", "native": "שמחה", "sens": "la joie", "tags": ["fete", "mariage"]},
    ],
    "yi": [
        {"fr": "Mazel tov", "native": "מזל טוב", "sens": "félicitations !", "tags": ["anniv", "mariage", "enfant", "fete"]},
        {"fr": "Mamélé", "intl": "Mamele", "native": "מאמעלע", "sens": "petite maman (mot tendre)", "tags": ["maman", "enfant"]},
        {"fr": "Boubélé", "intl": "Bubbele", "native": "בובעלע", "sens": "mon petit chou", "tags": ["enfant"]},
        {"fr": "Hertsélé", "intl": "Hertsele", "native": "הערצעלע", "sens": "mon petit cœur", "tags": ["amour", "enfant"]},
        {"fr": "Zaï guézount", "intl": "Zay gezunt", "native": "זיי געזונט", "sens": "porte-toi bien", "tags": ["reconfort", "vie"]},
        {"fr": "Na'hès", "intl": "Nakhes", "native": "נחת", "sens": "la fierté que donnent les enfants", "tags": ["enfant", "maman", "anniv"]},
    ],
    "ar": [
        {"fr": "Mabrouk", "native": "مبروك", "he": "מברוק", "sens": "félicitations !", "tags": ["mariage", "enfant", "anniv", "fete"]},
        {"fr": "Inch'Allah", "intl": "Inshallah", "native": "إن شاء الله", "he": "אינשאללה", "sens": "si Dieu le veut", "tags": ["vie", "reconfort"]},
        {"fr": "Hamdoulillah", "intl": "Alhamdulillah", "native": "الحمد لله", "he": "אלחמדולילה", "sens": "Dieu merci", "tags": ["reconfort", "vie"]},
        {"fr": "Habibi", "native": "حبيبي", "he": "חביבי", "sens": "mon chéri", "tags": ["amour", "enfant"]},
        {"fr": "Yallah", "intl": "Yalla", "native": "يلا", "he": "יאללה", "sens": "allez, on y va !", "tags": ["fete"]},
        {"fr": "Ahlan wa sahlan", "native": "أهلا وسهلا", "he": "אהלן וסהלן", "sens": "bienvenue", "tags": ["enfant", "mariage"]},
    ],
    "en": [
        {"fr": "Happy birthday", "sens": "joyeux anniversaire", "tags": ["anniv"]},
        {"fr": "I love you", "sens": "je t'aime", "tags": ["amour", "maman"]},
        {"fr": "Forever and ever", "sens": "pour toujours", "tags": ["amour", "mariage"]},
        {"fr": "Love you, Mom", "sens": "je t'aime, maman", "tags": ["maman"]},
        {"fr": "Cheers!", "sens": "santé !", "tags": ["fete", "mariage"]},
        {"fr": "Home sweet home", "sens": "on est si bien chez soi", "tags": ["souvenir"]},
    ],
    "es": [
        {"fr": "Feliz cumpleaños", "sens": "joyeux anniversaire", "tags": ["anniv"]},
        {"fr": "Te quiero", "sens": "je t'aime", "tags": ["amour", "maman", "enfant"]},
        {"fr": "Mi corazón", "sens": "mon cœur", "tags": ["amour", "enfant"]},
        {"fr": "¡Salud!", "sens": "santé !", "tags": ["fete"]},
        {"fr": "Muchas gracias", "sens": "merci beaucoup", "tags": ["maman", "souvenir"]},
        {"fr": "¡Vivan los novios!", "sens": "vive les mariés !", "tags": ["mariage"]},
    ],
    "it": [
        {"fr": "Tanti auguri", "sens": "tous mes vœux, joyeux anniversaire", "tags": ["anniv", "fete"]},
        {"fr": "Ti voglio bene", "sens": "je t'aime (en famille)", "tags": ["maman", "enfant"]},
        {"fr": "Ti amo", "sens": "je t'aime (en amour)", "tags": ["amour", "mariage"]},
        {"fr": "Amore mio", "sens": "mon amour", "tags": ["amour"]},
        {"fr": "Cin cin", "sens": "tchin-tchin !", "tags": ["fete", "mariage"]},
        {"fr": "Evviva gli sposi", "sens": "vive les mariés !", "tags": ["mariage"]},
    ],
}
for _lang, _items in IDEAS.items():
    for _it in _items:
        _it["lang"] = _lang

# Mots de la description qui désignent une occasion (mêmes règles que OCCASION_WORDS du site).
OCCASION_WORDS = [
    ("anniv", r"anniversaire|\bans\b|bougie"),
    ("mariage", r"mariage|mariee|marier|maries\b|se marie|noces|fianc|epouser|epousent"),  # pas le prénom Marie
    ("enfant", r"enfant|bebe|naissance|petit|fille|fils|berceuse"),
    ("maman", r"maman|mere|mamie|grand-mere|mamy|papa|pere|parents|famille"),
    ("reconfort", r"courage|epreuve|maladie|guerison|souvenir|deuil|confiance|reconfort"),
    ("amour", r"amour|aime|cheri|coeur"),
    ("fete", r"fete|chabbat|shabbat|repas|danse|soiree"),
    ("souvenir", r"souvenir|merci|enfance|maison"),
    ("vie", r"vie|avenir|projet|depart|nouveau"),
]


def _fold(s):
    s = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower().replace("œ", "oe")


def spelling(item, language):
    """Graphie d'une expression dans une chanson en `language` :
    alphabet hébreu dans une chanson en hébreu (hébreu, yiddish, arabe), graphie à la française dans une
    chanson en français, graphie internationale dans les autres langues ; orthographe d'origine pour en, es, it."""
    if language == "he" and (item.get("he") or (item["lang"] in ("he", "yi") and item.get("native"))):
        return item.get("he") or item["native"]
    if language == "fr":
        return item["fr"]
    return item.get("intl") or item["fr"]


def forms(item):
    """Toutes les écritures connues d'une expression (pour la retrouver dans des paroles ou une transcription)."""
    return [f for f in dict.fromkeys((item["fr"], item.get("intl"), item.get("native"), item.get("he"),
                                      *(item.get("variantes") or ()))) if f]


ONLY_FOR = {"anniv", "mariage"}


def ideas(mix, language="fr", description="", n=8, salt=None):
    """Expressions de la langue `mix` à proposer au parolier, triées selon l'occasion de la description.
    À égalité, l'ordre dépend de `salt` (par défaut la description) : aucune expression n'est « toujours première »
    (demande de Jonathan : jamais d'expression fétiche). Pour l'hébreu dans une chanson en français, préférer
    pronounce.load_lexicon().ideas(), choisi selon le thème (fêtes juives comprises)."""
    desc = _fold(description)
    wanted = {tag for tag, rx in OCCASION_WORDS if re.search(rx, desc)}
    # Une expression réservée à un évènement (« Happy birthday », « vive les mariés ! ») n'est proposée que si
    # la description en parle (même règle que otherScore dans site/js/langues.js).
    items = [it for it in IDEAS.get(mix) or () if set(it["tags"]) & wanted or not set(it["tags"]) <= ONLY_FOR]
    salt = description if salt is None else salt
    tie = lambda it: hashlib.sha256(f"{salt}|{it['fr']}".encode()).hexdigest()
    scored = sorted(items, key=lambda it: (-sum(t in wanted for t in it["tags"]), tie(it)))
    return scored[:n]


def lexicon_idea(entry):
    """Entrée du lexique hébreu (pronounce) au format des idées : fr (affichage), intl, native (alphabet hébreu),
    sens, tags, lang."""
    intl = next((v for v in entry.get("variantes") or () if re.search(r"sh|ch", v, re.I) and v.isascii()), None)
    return {"fr": entry["affichage"], "intl": intl or entry["affichage"], "native": entry.get("he"),
            "sens": entry["sens"], "tags": list(entry.get("themes") or ()), "lang": "he",
            "variantes": list(entry.get("variantes") or ())}


def _lexicon():
    try:
        from .pronounce import load_lexicon
        return load_lexicon()
    except Exception:  # lexique absent : les idées du site suffisent
        return None


def lexicon_phrase(phrase):
    """Expression du lexique hébreu qui correspond à TOUTE la phrase (forme repliée exacte : affichage, variantes ou
    alphabet hébreu), au format des idées ; None sinon."""
    lex = _lexicon()
    if lex is None:
        return None
    from .pronounce import WORD, _split_token
    toks = [_split_token(m.group(), lex)[1] for m in WORD.finditer(phrase or "")]
    hits = lex.find(toks) if toks else []
    if len(hits) == 1 and hits[0][0] == 0 and hits[0][1] == len(toks):
        return lexicon_idea(hits[0][2])
    return None


def mix_ideas(mix, language="fr", description="", n=10, salt=None):
    """Expressions du mélange à proposer au parolier, choisies selon le thème de la description (aucune n'est
    imposée, aucune n'est toujours la première). Hébreu dans une chanson en lettres latines : lexique hébreu (fêtes
    juives comprises, graphie d'affichage à la française) ; autres cas : idées du site (langs.IDEAS)."""
    if mix == "he" and script(language) == "latin":
        lex = _lexicon()
        if lex is not None:
            return [lexicon_idea(e) for e in lex.ideas(description, n=n, salt=salt)]
    return ideas(mix, language, description, n=n, salt=salt)


def theme_example(mix, language, description):
    """Exemple tiré du thème de la description (Hanouka -> « 'Hag 'Hanouka saméa'h ») ; '' sans thème ni occasion :
    pas d'exemple fixe, qui deviendrait une expression fétiche."""
    themed = bool(re.search(r"\w", description or "")) and (
        any(re.search(rx, _fold(description)) for _, rx in OCCASION_WORDS)
        or (mix == "he" and _lexicon_themes(description)))
    if not themed:
        return ""
    top = mix_ideas(mix, language, description, n=1)
    return f" (par exemple « {spelling(top[0], language)}, {top[0]['sens'].rstrip(' !')} »)" if top else ""


def _lexicon_themes(description):
    lex = _lexicon()
    return lex.detect_themes(description) if lex is not None else []


# ---------- reconnaissance des expressions dans des paroles ou une transcription ----------
TRANSLITERATED = ("he", "yi", "ar")  # langues écrites en lettres latines par translittération (graphies variables)


def find_idea(phrase):
    """Expression connue (toutes langues) qui correspond à toute la phrase, quelle que soit son écriture :
    « גם זו לטובה », « Gam zou lé-tova » et « Gamzou letovah » donnent la même idée. None sinon."""
    if not _tn.words(phrase):
        return None
    for tolerant in (False, True):
        for lang, items in IDEAS.items():
            if tolerant and lang not in TRANSLITERATED:
                continue
            for it in items:
                for f in forms(it):
                    for s, e in _tn.match_spans(phrase, f, tolerant):
                        if not _tn.words(phrase[:s]) and not _tn.words(phrase[e:]):
                            return it
    return lexicon_phrase(phrase)


def _overlaps(taken, s, e):
    return any(s < b and a < e for a, b in taken)


def _foreign_runs(line, language):
    """Suites de mots écrits dans une autre écriture que celle de la langue principale."""
    main = script(language)
    runs, cur = [], None
    for s, e, tok in _tn.tokens(line):
        letters = [c for c in tok if c.isalpha()]
        if not letters:
            continue
        sc = _tn.text_script(tok)
        foreign = sc != main if main != "latin" else sc in ("hebrew", "arabic")
        if foreign and cur and cur[2] == sc:
            cur[1] = e
        elif foreign:
            cur = [s, e, sc]
            runs.append(cur)
        else:
            cur = None
    return [(s, e) for s, e, _ in runs]


def expressions_in(lyrics, language="fr", mix="", phrases=(), declared=()):
    """Expressions étrangères présentes dans les paroles, une entrée par occurrence :
    {"line": n° de vers (balises comprises), "text": texte tel qu'écrit, "forms": écritures admises, "lang": langue}.
    Sources : idées de la langue du mélange (toutes écritures), phrases imposées ou expressions déclarées par le
    parolier (ligne EXPRESSIONS) qui sont dans une autre langue, et mots écrits dans une autre écriture que la
    langue principale (hébreu dans une chanson en français, lettres latines dans une chanson en hébreu)."""
    cands = []
    for it in IDEAS.get(mix, []) if mix else []:
        cands.append((forms(it), mix, mix in TRANSLITERATED))
    lex = _lexicon() if mix == "he" and script(language) == "latin" else None
    for e in lex.entries if lex else ():
        if e.get("seul", True) or " " in e["affichage"]:
            # Mots et expressions du lexique (fêtes comprises), graphie exacte seulement : les squelettes de
            # consonnes de mots courts ressemblent trop à des mots français (Matsa / « mots »).
            it = lexicon_idea(e)
            cands.append(([f for f in forms(it) if _tn.text_script(f) == "latin"], "he", False))
    for ph in [p for p in list(phrases or ()) + list(declared or ()) if p and p.strip()]:
        it = find_idea(ph)
        if it and it["lang"] == language:
            continue  # expression de la langue principale, quelle que soit son écriture
        if it:
            cands.append(([ph] + forms(it), it["lang"], it["lang"] in TRANSLITERATED))
        elif _tn.text_script(ph) != script(language):
            cands.append(([ph], "", True))
        elif ph in (declared or ()) and mix:
            cands.append(([ph], mix, False))
    found = []
    lines = _tn.lyrics_to_text(lyrics).split("\n")
    for i, line in enumerate(lines):
        taken = []
        for fs, lang, tolerant in cands:
            for f in fs:
                for s, e in _tn.match_spans(line, f, tolerant):
                    if not _overlaps(taken, s, e):
                        taken.append((s, e))
                        found.append({"line": i, "text": line[s:e].strip(" ,.;:!?«»\"'"), "forms": fs, "lang": lang})
        for s, e in _foreign_runs(line, language):
            if not _overlaps(taken, s, e):
                taken.append((s, e))
                found.append({"line": i, "text": line[s:e].strip(" ,.;:!?«»\"'"), "forms": [line[s:e]],
                              "lang": mix if mix and script(mix) == _tn.text_script(line[s:e]) else ""})
    return found
