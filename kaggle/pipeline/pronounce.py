"""Couche de prononciation : graphie d'affichage (celle que voit la mère) -> graphie chantée envoyée à ACE-Step.

Pourquoi : dans une chanson en français (vocal_language « fr »), ACE-Step lit tout avec la phonétique française.
« 'Hanouka » est chanté « Anouka », « Pourim » « Pourin », « lé'haïm » « léaïm ». Les paroles montrées et
enregistrées gardent la graphie usuelle ('Hanouka, Pessa'h, lé'haïm, Baroukh, 'hag saméa'h) ; seul le texte chanté
change, et seulement dans les mots hébreux :
- le son [χ] (ח, et כ/ך sans dagesh), écrit « 'h » ou « kh », prend la graphie `het` : paramètre du job
  (pron.het), DEFAULT_HET (« kh ») par défaut, choisi par le banc d'essai pron_bench (D18) ;
- les pièges de la lecture française sont corrigés : u -> ou, sh -> ch, g dur devant e/i -> gu, s entre voyelles
  -> ss, e muet -> é (Me'hila -> Mé...ila, Le'hem -> Lé...ème), apostrophe (ע/א) -> trait d'union, nasales
  (Pourim -> Pourime, Chalom -> Chalomme, Siman -> Simane), -er final (Séder -> Sédère), e fermé devant la consonne
  finale (Mélekh -> Mélè...). Le « ch » français (ש), le « ts » (צ) et le h initial muet (ה) restent tels quels ;
- fin : 'standard' (défaut) ; 'aucune' (seulement le [χ] et les graphies) ; 'toutes' (standard + consonnes finales
  muettes : Chabbat -> Chabbate) ; le banc d'essai départage.

Mots hébreux reconnus :
1. le lexique (data/lexique_hebreu.json : 114 mots et expressions des fêtes et de la famille, graphie d'affichage,
   variantes, pluriels, alphabet hébreu, sens exact, thèmes) : toujours, l'expression la plus longue d'abord ; un mot
   seul écrit autrement (« Hannouka », « Chanoukka », « Pesah », « Simha ») est retrouvé par une clé souple (soft_key) ;
2. un « 'h » à l'intérieur d'un mot, après au moins deux lettres (sim'ha, ma'hzor) : toujours, sauf élisions et
   mots français (l'homme, jusqu'hier, aujourd'hui, prud'homme) et le c'h breton ;
3. un « 'H » en début de mot ('Hag) ou un « kh » (brakhot) : seulement si la chanson contient de l'hébreu (mélange
   he ou yi demandé, mot du lexique, phrase imposée en hébreu), jamais pour un mot français connu ; « kh » seulement
   dans un mot en minuscules (Mikhaël, Tchekhov, Khadija sont des noms propres) et jamais « ckh » (Stockholm).

Garanties : même nombre de lignes, balises de section intactes, aucun mot français modifié. Ne fait rien pour une
chanson qui n'est pas en français (vocal_language différent) : pas encore testé au banc d'essai.
Sans dépendance : importable sans GPU (tests locaux)."""
import hashlib
import json
import os
import re
import unicodedata
from functools import lru_cache

DEFAULT_HET = "kh"  # choisi par le banc pron_bench (docs/DECISIONS.md, D18) ; « r » mesuré moins bon que le témoin
DEFAULT_FIN = "standard"
FINS = ("aucune", "standard", "toutes")
HET_HEBREW = "ח"    # variante du banc : expression entière en alphabet hébreu
LEXICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "lexique_hebreu.json")

VOW = "aeiouyéèêëàâîïôûüœ"
CONS = "bcdfghjklmnpqrstvwxzç"
H_CAP, H_LOW = "\x01", "\x02"  # marqueurs internes du son [χ] (majuscule / minuscule)
TAG_LINE = re.compile(r"^\s*\[[^\]]+\]\s*$")

# Fêtes et évènements du lexique : une expression propre à une fête n'est proposée que si la description en parle.
HOLIDAYS = ("hanouka", "pessah", "roch_hachana", "kippour", "souccot", "pourim", "chabbat", "tou_bichvat",
            "chavouot", "lag_baomer")
EVENTS = ("mariage", "naissance", "bar_mitsva")
GENERIC = ("fete", "vie", "amour", "maman", "famille", "anniv", "enfant", "reconfort", "souvenir")
# Sans fête ni occasion dans la description : seulement des mots de tous les jours, sans occasion particulière
# (pas « joyeux anniversaire », « je t'aime » ou « prompt rétablissement » pour une chanson à des collègues).
NEUTRAL = ("fete", "vie", "famille")

# Mots français où « 'h » est à l'intérieur d'un mot (jamais hébreu).
FRENCH_INNER_H = {"aujourd'hui", "prud'homme", "prud'hommes", "prud'homal", "prud'homale", "prud'homaux"}
# Élisions françaises : la partie avant l'apostrophe.
ELISIONS = {"l", "d", "j", "m", "t", "n", "s", "c", "qu", "jusqu", "lorsqu", "puisqu", "quoiqu", "presqu", "entr"}
ELISION_RE = re.compile(r"^((?:[ldjmtnsc]|qu|jusqu|lorsqu|puisqu|quoiqu|presqu)['’])(.+)$", re.I)
# Mots français ou anglais courants en h : « 'Homme' » entre apostrophes n'est pas de l'hébreu.
H_WORDS = set("""habit habiter habitude haine hall hamac hameau hanche harmonie hasard hausse haut hauteur hein
hélas herbe héros hésiter heure heureux heureuse hibou hier hirondelle histoire hiver homme hommage honneur honte
hôpital horizon horloge hors hôtel huit humain humeur humour hurler hymne hello happy home hey heart hold hope
high holy hallelujah""".replace("é", "e").replace("ô", "o").split())
# Mots français (ou noms connus) écrits avec « kh » : jamais convertis.
FRENCH_KH = set("""khagne khagnes khagneux khagneuse khol khmer khmers khmere khmeres kolkhoze kolkhozes kolkhozien
khan khans cheikh cheikhs sheikh sheikhs khalife khalifes khalifat kharkiv khartoum kazakh kazakhs kazakhe
khmere khrouchtchev khamsin khediv khedive akhenaton kazakhstan blockhaus sikh sikhs ankh barkhane barkhanes""".split())
# Mots français que la clé souple rapprocherait d'un mot du lexique (vérifié sur les 60 000 mots français les plus
# courants de wordfreq : « cala » -> Kalla est le seul cas).
SOFT_SKIP = {"cala", "calas"}

# Mot d'une ligne : lettres latines (apostrophes et traits d'union compris) ou lettres hébraïques.
WORD = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿœŒ'’\-]+|[֐-׿\"״׳'\-]+")
_HE_LETTER = re.compile("[א-ת]")


def fold(s):
    """Minuscules, sans accents ni niqqud, apostrophe droite."""
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.replace("’", "'").replace("ʼ", "'").replace("œ", "oe")


def _wkey(w):
    """Clé d'un mot pour le lexique : replié, sans apostrophe ni trait d'union aux bords (« 'Hanouka' » = hanouka)."""
    return fold(w).strip("'-\"")


def _key(expr):
    return " ".join(k for k in (_wkey(w) for w in expr.split()) if k)


def clean_het(het):
    """Graphie du son [χ] acceptée : 1 à 3 lettres latines, éventuellement précédées d'une apostrophe (« 'h », « kh »,
    « r », « ch »), ou « ח » (alphabet hébreu). Toute autre valeur donne DEFAULT_HET."""
    if het in (HET_HEBREW, "he"):
        return HET_HEBREW
    if isinstance(het, str) and re.fullmatch(r"['’]?[a-z]{1,3}", het.strip().lower()):
        return het.strip().lower().replace("’", "'")
    return DEFAULT_HET


def clean_fin(fin):
    return fin if fin in FINS else DEFAULT_FIN


def render(template, het):
    """{H}/{h} -> graphie du [χ] (het='r' : {H}->R, {h}->r ; het="'h" : {H}->'H, la graphie d'affichage)."""
    i = 1 if het[:1] in "'’" else 0
    cap = het[:i] + het[i:i + 1].upper() + het[i + 1:]
    return template.replace("{H}", cap).replace("{h}", het)


def chant_word(w, fin=DEFAULT_FIN):
    """Un mot hébreu écrit à la française (sans espace) -> modèle chanté avec {H}/{h} pour le son [χ]."""
    if not w:
        return w
    if "-" in w.strip("-"):
        return "-".join(chant_word(p, fin) for p in w.split("-"))
    s = w.replace("’", "'")
    upper = s[:1].isupper() or s[:2] == "'H"
    low = s.lower()
    # 1. son [χ] : 'H/'h initial, 'h interne ou final, kh (כ/ך sans dagesh)
    if s[:2] in ("'H", "Kh", "KH"):
        low = H_CAP + low[2:]
    elif s[:2] in ("'h", "kh"):
        low = H_LOW + low[2:]
    low = low.replace("'h", H_LOW).replace("kh", H_LOW)
    # 2. graphies : sh anglais -> ch ; u isolé -> ou ; g dur devant e/i ; s sonore -> ss ; ע/א -> trait d'union
    low = low.replace("sh", "ch")
    low = re.sub(r"(?<![oqg])u", "ou", low)
    low = re.sub(r"g(?=[eéèêiïy])", "gu", low)
    low = re.sub(rf"(?<=[{VOW}])s(?=[{VOW}])", "ss", low)
    # e muet français -> é : devant une seule consonne (ch, ts compris) suivie d'une voyelle (Me'hila, Néchama), ou en
    # fin de mot après une consonne ; eu, ei, en, em gardés (en/em devant consonne : voir les nasales plus bas)
    low = re.sub(rf"(?<![{VOW.replace('y', '')}])e(?=(?:ch|ts|[{CONS}{H_LOW}])[{VOW}])", "é", low)
    low = re.sub(rf"(?<=[{CONS}{H_LOW}])e$", "é", low)
    if "'" in low:
        low = low.replace("'", "-").strip("-")
    if fin in ("standard", "toutes"):
        # 3. nasales internes : voyelle simple + n/m + consonne -> nn/mm (Sim'ha -> Simm{h}a)
        low = re.sub(rf"(?<![{VOW}])([aeiouy])([nm])(?=[{CONS}{H_LOW}])(?!\2)",
                     lambda m: m.group(1) + m.group(2) * 2, low)
        # 4. fins de mot que le français lit autrement
        if re.search(r"[aïo]m$", low):
            low += "me" if low[-2] in "ao" else "e"            # Gamme, Chalomme, lé'haïme
        elif re.search(r"[iy]m$", low):
            low += "e"                                          # Pourime, essrime
        elif re.search(r"(?<![éèêo])em$", low):
            low = low[:-2] + "ème"                              # Hachème
        elif re.search(r"(?<![éèêo])en$", low):
            low = low[:-2] + "ène"                              # Amène
        elif re.search(r"(?<![ou])[aio]n$", low):
            low += "e"                                          # Simane, Sévivone, 'Hatane
        elif re.search(r"(?<![éèêo])er$", low):
            low = low[:-2] + "ère"                              # Séder -> Sédère
        elif re.search(rf"(?<![{VOW}])e(?=[{CONS}{H_LOW}]$)", low):
            low = re.sub(rf"e(?=[{CONS}{H_LOW}]$)", "è", low)   # Mélekh -> Mélè{h}
    if fin == "toutes":
        if re.search(r"(?<![éèê])et$", low):
            low = low[:-2] + "ète"
        elif re.search(rf"[{VOW}]ts$", low):
            low += "e"                                          # Érèts -> Érètse
        elif re.search(rf"[{VOW}][tdz]$", low):
            low += "e"                                          # Chabbate
        elif re.search(rf"[{VOW}]s$", low):
            low += "s"                                          # Nès -> Nèss
    if upper and low[:1] != H_CAP:
        low = low[:1].upper() + low[1:]
    return low.replace(H_CAP, "{H}").replace(H_LOW, "{h}")


def chant_expr(expr, fin=DEFAULT_FIN):
    return " ".join(chant_word(w, fin) for w in expr.split(" "))


# ---------------------------------------------------------------- lexique


def soft_key(word):
    """Clé souple d'un mot seul, pour les graphies imprévues d'un mot du lexique : replié, sans apostrophe, ch/kh
    initial -> h (Chanoukka, Khanouka), cc/ck/kk et c devant a/o/u -> k, u -> ou, lettres doublées simplifiées
    (Hannouka). Le h final est gardé : « Pesah » (ח) ne doit pas rejoindre le verbe « pesa »."""
    t = _wkey(word).replace("'", "")
    if not re.fullmatch(r"[a-z]{3,}", t):
        return ""
    t = re.sub(r"^[ck]h(?=[aeiouy])", "h", t)
    t = re.sub(r"cc|ck|kk|c(?=[aou])", "k", t)
    t = re.sub(r"(?<!o)u", "ou", t)
    return re.sub(r"(.)\1+", r"\1", t)


class Lexicon:
    """Lexique hébreu : expressions repérées par leur forme repliée (affichage, variantes, alphabet hébreu).
    Une forme avec trait d'union est aussi reconnue écrite avec des espaces (« lé tova »). Un pluriel (« pluriel » :
    Soufganiyot, Matsot) est une entrée à part pour le chant, mais pas une idée de plus. Un mot seul (seul) écrit
    autrement que ses formes connues est retrouvé par sa clé souple, seulement si la recherche exacte échoue."""

    def __init__(self, data):
        self.entries = data["entrees"]
        self.themes = data.get("themes", {})
        self.forms = {}
        self.soft = {}
        self.plurals = []
        for base in self.entries:
            pl = base.get("pluriel")
            if pl:
                self.plurals.append({**{k: base[k] for k in ("sens", "themes", "seul") if k in base}, "idee": False,
                                     **pl, "singulier": base["affichage"]})
        for e in [*self.entries, *self.plurals]:
            e.setdefault("chant_aucune", chant_expr(e["affichage"], "aucune"))
            for f in [e["affichage"], *(e.get("variantes") or []), e.get("he") or ""]:
                if not f:
                    continue
                self.forms.setdefault(_key(f), (e, False))
                if "-" in f:
                    self.forms.setdefault(_key(f.replace("-", " ")), (e, True))
                if e.get("seul", True) and " " not in f.strip() and "-" not in f.strip("-"):
                    self.soft.setdefault(soft_key(f), e)
        self.forms.pop("", None)
        self.soft.pop("", None)
        self.maxlen = max(len(k.split()) for k in self.forms)

    def find(self, words):
        """Expressions du lexique dans une liste de mots, la plus longue d'abord : [(début, nb de mots, entrée,
        écrite avec des espaces au lieu de traits d'union)]."""
        out, i = [], 0
        keys = [_wkey(w) for w in words]
        while i < len(words):
            hit = None
            if keys[i]:
                for n in range(min(self.maxlen, len(words) - i), 0, -1):
                    if not all(keys[i:i + n]):
                        continue
                    e = self.forms.get(" ".join(keys[i:i + n]))
                    if e and (n > 1 or e[0].get("seul", True)):
                        hit = (i, n, *e)
                        break
                if not hit and keys[i] not in FRENCH_KH and keys[i] not in H_WORDS and keys[i] not in SOFT_SKIP:
                    e = self.soft.get(soft_key(words[i]))
                    if e:
                        hit = (i, 1, e, False)
            if hit:
                out.append(hit)
                i += hit[1]
            else:
                i += 1
        return out

    def chant(self, entry, fin=DEFAULT_FIN):
        if fin == "toutes":
            return entry.get("chant_toutes") or entry["chant"]
        if fin == "aucune":
            return entry["chant_aucune"]
        return entry["chant"]

    # ---- idées d'expressions selon le thème de la description

    def detect_themes(self, description):
        """Fêtes et évènements du lexique cités dans la description (mots-clés, début de mot)."""
        desc = fold(description)
        found = []
        for name, t in self.themes.items():
            if any(re.search(r"(?<![a-z])" + re.escape(fold(k)), desc) for k in t.get("mots_cles", ())):
                found.append(name)
        return found

    def ideas(self, description="", n=10, salt=None):
        """Expressions à proposer au parolier, choisies selon le THÈME de la description (jamais une expression
        fétiche) : d'abord celles de la fête ou de l'évènement cité (Hanouka -> 'Hanouka, sévivon, hanoukia...),
        puis celles de l'occasion (anniversaire, maman, enfant...). Une expression propre à une fête n'est
        proposée que si la description parle de cette fête. Sans thème ni occasion : des mots de tous les jours
        (NEUTRAL : fête, vie, famille). Les mots qui ne sont pas des idées (« idee »: false, l'adjectif Saméa'h)
        ne sont jamais proposés. À score égal, l'ordre dépend de `salt` (par défaut la description) : il change
        d'une chanson à l'autre, aucune expression n'est « toujours première »."""
        from .langs import OCCASION_WORDS, _fold
        themes = set(self.detect_themes(description))
        d = _fold(description)
        occasions = {tag for tag, rx in OCCASION_WORDS if tag != "mariage" and re.search(rx, d)}
        salt = description if salt is None else salt
        scored = []
        for idx, e in enumerate(self.entries):
            th = set(e.get("themes") or ())
            t_hit, o_hit = th & themes, th & occasions
            if not e.get("seul", True) or e.get("idee") is False or (th & set(HOLIDAYS) and not t_hit):
                continue  # homographe d'un mot français (Saba, Amen), adjectif seul ou fête précise non demandée
            if not t_hit and th & set(EVENTS) and not th & (set(GENERIC) - {"fete"}):
                continue  # propre au mariage, à la naissance, à la bar-mitsva (Kalla) : seulement pour l'occasion
            score = 3 * len(t_hit) + len(o_hit)
            if themes or occasions:
                if not score:
                    continue
            elif not th & set(NEUTRAL):
                continue
            tie = hashlib.sha256(f"{salt}|{e['affichage']}".encode()).hexdigest()
            scored.append((-score, tie, idx, e))
        scored.sort(key=lambda x: x[:3])
        return [e for *_, e in scored[:n]]


@lru_cache(maxsize=4)
def load_lexicon(path=LEXICON_PATH):
    with open(path, encoding="utf-8") as f:
        return Lexicon(json.load(f))


# ---------------------------------------------------------------- repérage des mots hébreux hors lexique


def looks_hebrew(tok, line="", context=True):
    """Mot hors lexique écrit à la française avec le son [χ] :
    - « 'h » à l'intérieur d'un mot après au moins deux lettres (sim'ha, ma'hzor, Pessa'h) : toujours ;
    - « 'H » en début de mot ('Hag) ou « kh » (Brakhot) : seulement si context (la chanson contient de l'hébreu).
    Jamais : élisions (l'homme, d'habitude, qu'hier), aujourd'hui, prud'homme, c'h breton, mot français connu."""
    t = fold(tok).strip("-\"")
    if not t or _HE_LETTER.search(t) or t in FRENCH_INNER_H or "c'h" in t:
        return False
    bare = re.sub(r"[^a-z]", "", t)
    if not re.search(r"[aeiouy]", bare):  # sigle ou lettre seule (« le Kh », « 'H ») : jamais
        return False
    if t.startswith("'h"):
        if not context or bare in H_WORDS or t.endswith("'"):
            return False
        # Apostrophes de citation dans la ligne (« Il m'a dit 'Homme de peu' ») : plus d'apostrophes que de 'h
        # et d'élisions -> c'est une citation, pas de l'hébreu.
        fl = fold(line)
        quotes = fl.count("'") - fl.count("'h") - len(re.findall(r"(?<![a-z])(?:[ldjmtnsc]|qu)'", fl))
        return quotes <= 0
    m = re.match(r"^([a-zœ]+)'h", t)
    if m and m.group(1) in ELISIONS:
        return False
    if re.search(r"[a-zœ]{2,}'h", t):
        return True
    # « kh » : mot en minuscules seulement (un mot capitalisé hors lexique est presque toujours un nom propre :
    # Mikhaël, Tchekhov, Khadija), jamais « ckh » (Stockholm, Beckham : un k suivi d'un h).
    word = tok.strip("'’-\"")
    if not word[:1].islower() or "ckh" in bare:
        return False
    return bool(context and "kh" in t.replace("'", "") and bare not in FRENCH_KH)


def _keep_case(src, new):
    first = src.lstrip("'’-")[:1]
    i = len(new) - len(new.lstrip("'’-"))
    if new[i:i + 1] and first.islower() and new[i].isupper():
        return new[:i] + new[i].lower() + new[i + 1:]
    return new


def _split_token(t, lex):
    """Mot -> (élision française collée, mot, apostrophe fermante) : « d'Hanouka » -> (« d' », « Hanouka », « »)."""
    pre, suf, w = "", "", t
    m = ELISION_RE.match(t)
    if m and _wkey(t) not in lex.forms:
        pre, w = m.group(1), m.group(2)
    while len(w) > 1 and w[-1] in "'’" and re.search(r"[A-Za-zÀ-ÿ]", w[:-1]):
        suf, w = w[-1] + suf, w[:-1]
    return pre, w, suf


def split_like(tpl, display):
    """Graphie chantée d'une expression trouvée écrite sans ses traits d'union (« ha ba'a » pour « ha-ba'a ») :
    on coupe aux traits d'union de l'affichage seulement, pas à ceux de la graphie chantée qui marquent un coup de
    glotte (« ha-ba-a » -> « ha ba-a »), pour garder le même nombre de mots."""
    d, t = display.split(" "), tpl.split(" ")
    if len(d) != len(t):
        return tpl.replace("-", " ")
    return " ".join(" ".join(st.split("-", dt.count("-"))) for dt, st in zip(d, t))


def sung_line(line, lex, het=DEFAULT_HET, fin=DEFAULT_FIN, context=True):
    """Une ligne d'affichage -> ligne chantée. Balises de section et lignes vides : inchangées."""
    if not line.strip() or TAG_LINE.match(line):
        return line
    spans = [(m.start(), m.end()) for m in WORD.finditer(line)]
    if not spans:
        return line
    core = [_split_token(line[a:b], lex) for a, b in spans]
    words = [c[1] for c in core]
    repl = {}
    for i, n, e, spaced in lex.find(words):
        tpl = lex.chant(e, fin)
        if spaced:
            tpl = split_like(tpl, e["affichage"])
        if het == HET_HEBREW:
            if "{" in tpl:  # variante « alphabet hébreu » : seulement les expressions qui ont le son [χ]
                repl[i] = e["he"].replace("״", "")
                for k in range(1, n):
                    repl[i + k] = ""
                continue
            new = tpl
        else:
            new = render(tpl, het)
        parts = new.split(" ")
        if len(parts) != n:  # sécurité : on garde l'affichage
            continue
        for k in range(n):
            repl[i + k] = _keep_case(words[i + k], parts[k])
    for i, w in enumerate(words):
        if i not in repl and looks_hebrew(w, line, context):
            repl[i] = render(chant_word(w, fin), DEFAULT_HET if het == HET_HEBREW else het)
    if not repl:
        return line
    out, last = [], 0
    for i, (a, b) in enumerate(spans):
        if i not in repl:
            continue
        pre, _, suf = core[i]
        new = repl[i]
        if new and pre and new[:1] in "'’":
            new = new[1:]  # « d'Hanouka » avec het="'h" : pas de double apostrophe
        gap = line[last:a] if new else line[last:a].rstrip(" ")  # mot absorbé par l'alphabet hébreu
        out.append(gap + (pre + new + suf if new else ""))
        last = b
    out.append(line[last:])
    return re.sub(r"(?<=\S)  +(?=\S)", " ", "".join(out))


def _is_hebrew_phrase(phrase, lex):
    """Phrase imposée en hébreu : alphabet hébreu, mot du lexique, expression hébraïque ou yiddish connue, ou mot
    écrit avec le son [χ] (« 'h », « kh »)."""
    if not phrase or not phrase.strip():
        return False
    if _HE_LETTER.search(phrase):
        return True
    toks = [m.group() for m in WORD.finditer(phrase)]
    if lex.find([_split_token(t, lex)[1] for t in toks]):
        return True
    try:
        from .langs import find_idea
        it = find_idea(phrase)
    except Exception:
        it = None
    if it and it.get("lang") in ("he", "yi"):
        return True
    return any(looks_hebrew(t, "", True) for t in toks)


def hebrew_context(lyrics, mix="", phrases=(), lexicon=None):
    """La chanson contient-elle de l'hébreu ? Mélange hébreu ou yiddish demandé, phrase imposée en hébreu, ou mot
    du lexique dans les paroles."""
    lex = lexicon or load_lexicon()
    if mix in ("he", "yi"):
        return True
    if any(_is_hebrew_phrase(p, lex) for p in (phrases or ()) if isinstance(p, str)):
        return True
    for line in (lyrics or "").split("\n"):
        if TAG_LINE.match(line):
            continue
        toks = [m.group() for m in WORD.finditer(line)]
        if toks and lex.find([_split_token(t, lex)[1] for t in toks]):
            return True
    return False


def to_singing(lyrics, language="fr", mix="", het=DEFAULT_HET, fin=DEFAULT_FIN, phrases=(), lexicon=None):
    """Paroles d'affichage -> paroles chantées pour ACE-Step (voir l'en-tête du module).
    Rien ne change si la chanson n'est pas en français ou ne contient pas de mot hébreu. Même nombre de lignes,
    dans le même ordre (le n° de vers du contrat lyrics_timing reste valable)."""
    if not lyrics or (language or "fr") != "fr":
        return lyrics
    lex = lexicon or load_lexicon()
    het, fin = clean_het(het), clean_fin(fin)
    context = hebrew_context(lyrics, mix, phrases, lex)
    lines = lyrics.split("\n")
    out = [sung_line(line, lex, het, fin, context) for line in lines]
    if len(out) != len(lines):  # garanti par sung_line ; sécurité
        return lyrics
    return "\n".join(out)


def changed_lines(display, sung):
    """Nombre de lignes modifiées par la couche de prononciation (pour le journal et meta.pron)."""
    return sum(a != b for a, b in zip((display or "").split("\n"), (sung or "").split("\n")))
