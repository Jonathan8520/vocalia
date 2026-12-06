"""Job « paroles » : titre, paroles structurées et description musicale, écrits par un LLM ouvert.

Moteur par défaut : Ministral 3 8B Instruct (Apache 2.0, français natif), en float16 réparti sur les deux T4.
Moteur « ministral-cpu » : le même Ministral 3 8B quantifié (GGUF) avec llama.cpp, sur le CPU d'une session Kaggle
sans GPU, qui démarre en quelques secondes même quand les T4 sont en file d'attente (docs/BLOCKERS.md, B5).
Moteur « acestep » : le LM 1.7B intégré à ACE-Step (mode description), gardé pour la comparaison M2.
Moteur « qwen3 » : Qwen3-8B (Apache 2.0, hébreu et yiddish dans ses langues officielles), à comparer pour
les chansons en hébreu (Ministral n'annonce pas l'hébreu) ; seulement sur demande (banc d'essai).
Moteur « qwen3-cpu » : le même Qwen3-8B en GGUF Q4_K_M officiel, avec llama.cpp sur CPU, sans mode réflexion, pour
comparer l'hébreu à Ministral sur CPU dans les mêmes conditions (banc d'essai).
Moteur « gemma4-cpu » : Gemma 4 26B-A4B (Apache 2.0, mélange d'experts, ~4 milliards de paramètres actifs par jeton)
en GGUF Q4_0 officiel (QAT), avec llama.cpp sur CPU, sans réflexion ; candidat pour l'hébreu (banc d'essai).
Type « lyrics_bench » : plusieurs descriptions d'un coup, pour comparer les moteurs (aucune donnée réelle).

Langues : request.language (langue chantée, dont l'hébreu en alphabet hébreu sans nikoud) et request.mix
(langue dont on glisse quelques mots, translittérés en lettres latines dans une chanson en langue latine), choisi
sur le site ou déduit de la description par le Worker (« quelques mots d'hébreu »). Sans mix, aucun mot étranger
n'est demandé. Avec mix : 1 à 3 expressions courtes, choisies par le parolier selon le thème de la description dans
une liste fermée (lexique hébreu de pronounce.py pour l'hébreu, fêtes juives comprises) ; aucune n'est imposée.
Voir langs.py et pronounce.py (graphie chantée)."""
import os
import re
import time

from . import styles
from .common import find_input_dir, gpu_report, local_copy, log, peak_vram_gb, pip
from .langs import (NAMES_FR, TRANSLITERATED, find_idea, language_of, mix_ideas, mix_of, script, spelling,
                    theme_example)
from .lyricsmetrics import TAG_FR_EN, TAG_RE, _fold, analyze, letter_script, normalize_tags, verdict
from .textnorm import text_script

REPO = "mistralai/Ministral-3-8B-Instruct-2512-BF16"
CACHE_NAME = "ministral-3-8b"
PATTERNS = ["model-*.safetensors", "model.safetensors.index.json", "config.json", "generation_config.json",
            "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "chat_template.jinja",
            "processor_config.json"]

# Ministral sur CPU (llama.cpp) : roue précompilée de llama-cpp-python (CPU, AVX2) et poids GGUF.
LLAMA_CPP = "llama-cpp-python==0.3.38"
LLAMA_CPP_INDEX = "https://abetlen.github.io/llama-cpp-python/whl/cpu"
GGUF_CACHE = "ministral-3-8b-gguf"
GGUF_REPO = "mistralai/Ministral-3-8B-Instruct-2512-GGUF"
GGUF_FILE = "Ministral-3-8B-Instruct-2512-Q4_K_M.gguf"
GGUF_REV = "0102285ad796bd99af90f58de616092e5630e970"  # même révision que le cache (cache.py, « ministral_gguf »)
# Qwen3-8B en GGUF officiel (Apache 2.0, accès libre), vérifié le 2026-12-06 (docs/VERIFICATIONS.md).
QWEN_GGUF_CACHE = "qwen3-8b-gguf"
QWEN_GGUF_REPO = "Qwen/Qwen3-8B-GGUF"
QWEN_GGUF_FILE = "Qwen3-8B-Q4_K_M.gguf"
QWEN_GGUF_REV = "7c41481f57cb95916b40956ab2f0b139b296d974"
# Gemma 4 26B-A4B instruit, GGUF Q4_0 entraîné pour la quantification (QAT), officiel de Google (Apache 2.0, accès
# libre), vérifié le 2026-12-06 (docs/VERIFICATIONS.md). Architecture « gemma4 » connue du llama.cpp de 0.3.38.
GEMMA_GGUF_CACHE = "gemma4-26b-a4b-gguf"
GEMMA_GGUF_REPO = "google/gemma-4-26B-A4B-it-qat-q4_0-gguf"
GEMMA_GGUF_FILE = "gemma-4-26B_q4_0-it.gguf"
GEMMA_GGUF_REV = "d1c082be9cf3c8a514acf63b8761f4b41935842e"

LANGS = {k: NAMES_FR[k] for k in ("fr", "en", "es", "it", "de", "pt", "he")}  # langues chantées
VOICE_FR = {"femme": "une chanteuse", "homme": "un chanteur", "duo": "un duo homme et femme"}
STYLE_FR = {"variete": "variété française", "pop": "pop", "ballade": "ballade", "rock": "pop rock", "rap": "rap",
            "electro": "électro-pop", "jazz": "jazz", "gospel": "gospel", "enfant": "chanson pour enfant",
            "folk": "folk acoustique", "disco": "disco", "reggae": "reggae", "bossa": "bossa nova",
            "orchestral": "pop orchestrale"}
STRUCTURES = {
    "courte": "[Verse 1] (4 vers), [Chorus] (4 vers), [Verse 2] (4 vers), [Chorus] (les mêmes 4 vers, mot pour mot)",
    "standard": "[Verse 1] (8 vers), [Chorus] (4 vers), [Verse 2] (8 vers), [Chorus] (identique), "
                "[Bridge] (4 vers), [Chorus] (identique), [Outro] (2 vers)",
}

SYSTEM_HEAD = """Tu es un parolier professionnel. Tu écris des chansons personnalisées, chaleureuses et sincères, offertes à des proches (anniversaire, mariage, enfant, fête, souvenir).

Règles d'écriture :
- Des vers courts et chantables : 6 à 10 syllabes, avec un nombre de syllabes proche d'un vers à l'autre à la même place.
- Des rimes riches ou au moins des assonances en fin de vers (schéma AABB ou ABAB), sans rimes forcées qui cassent le sens.
- Un refrain simple, mémorable, qui contient l'idée principale (et le prénom s'il y en a un) ; il revient mot pour mot.
- Des images concrètes tirées des détails donnés (prénoms, lieux, passions, souvenirs). Une seule image ou métaphore principale, développée tout au long de la chanson. Pas d'accumulation d'adjectifs vagues.
- Si la description manque de détails, reste universel et touchant, sans inventer de faits précis (âges, dates, lieux).
- Un vocabulaire simple, naturel, de tous les jours. Pas de vulgarité.
- Les balises de section sont en anglais, seules sur leur ligne : [Verse 1], [Chorus], [Verse 2], [Bridge], [Outro]. Une ligne vide entre les sections.
- Pas de majuscules pour crier, pas d'émojis, pas de numéros de vers, pas de didascalies, pas de commentaire."""

SYSTEM_FORMAT = """

Réponds exactement dans ce format, sans rien d'autre :
TITRE: <titre court, 2 à 6 mots{title}>
MUSIQUE: <description musicale en anglais, moins de 200 caractères : genre, instruments, ambiance, tempo, voix>{expressions}
PAROLES:
<les paroles>{translation}"""

HEBREW_RULES = [
    "- Les paroles sont entièrement en hébreu moderne courant, celui qu'on parle aujourd'hui en Israël : simple, "
    "naturel, jamais une traduction mot à mot du français.",
    "- Écris en alphabet hébreu SANS nikoud (sans points-voyelles) ni signes de cantillation. Les balises restent en "
    "anglais. Un rare mot étranger s'écrit en lettres latines.",
    "- Soigne les accords de genre et de nombre : « tu », les verbes et les adjectifs changent selon qu'on s'adresse "
    "à un homme ou à une femme (אתה / את) et selon qui chante (אני אוהב / אני אוהבת).",
    "- Le titre est en français. Après les paroles, donne leur traduction en français, vers par vers, avec les mêmes "
    "balises, pour que la personne qui offre la chanson comprenne chaque mot.",
    "- La ligne MUSIQUE ne parle pas de la langue des paroles (elle est ajoutée automatiquement).",
]


def _mix_rules(language, mix, description=""):
    lang, name = NAMES_FR[language], NAMES_FR[mix]
    rules = [
        f"- Mélange de langues : la chanson est en {lang}, avec seulement quelques mots en {name} : 1 à 3 expressions "
        f"courtes (1 à 4 mots) ou quelques mots isolés. Jamais plus d'une expression par vers, et au plus un vers sur "
        f"quatre en contient une. Tout le reste est en {lang}.",
        "- Aucune expression n'est imposée : choisis celles qui vont avec le thème et l'occasion de la chanson (une "
        "fête, un anniversaire, un mariage...), dans la liste donnée.",
        f"- Place l'expression en début ou en fin de vers ; un vers voisin, en {lang}, en donne le sens ou le "
        f"prolonge{theme_example(mix, language, description)}, et rime avec elle quand c'est possible.",
    ]
    if script(mix) == "latin":
        rules.append("- Écris ces expressions avec leur orthographe d'origine, en lettres latines.")
    elif language == "he":
        rules.append("- Écris ces expressions en alphabet hébreu, comme on les écrit couramment en hébreu, avec la "
                     "graphie de la liste.")
    else:
        kh = " (« 'h » note le son guttural « kh » du ח)" if mix in ("he", "yi") else ""
        rules.append(f"- Écris ces expressions en lettres latines, comme elles se prononcent en {lang}, avec la graphie "
                     f"exacte de la liste, apostrophes comprises{kh} ; jamais en alphabet hébreu ou arabe (la voix ne "
                     f"saurait pas les lire).")
    return rules


def system_prompt(language="fr", mix="", description=""):
    """Prompt système du parolier. En français sans mélange : exactement le prompt mesuré en M2 (SYSTEM)."""
    rules = []
    if language == "he":
        rules += HEBREW_RULES
    elif language != "fr":
        lang = NAMES_FR.get(language, "français")
        rules += [f"- Les paroles sont entièrement en {lang} : une langue naturelle et idiomatique, comme l'écrirait un "
                  f"parolier dont c'est la langue maternelle, jamais une traduction mot à mot du français. Les rimes et "
                  f"le rythme suivent l'usage de cette langue.",
                  "- La ligne MUSIQUE ne parle pas de la langue des paroles (elle est ajoutée automatiquement)."]
    if mix:
        rules += _mix_rules(language, mix, description)
    fmt = SYSTEM_FORMAT.format(
        title=", en français" if language == "he" else "",
        expressions=(f"\nEXPRESSIONS: <les expressions en {NAMES_FR[mix]} utilisées, telles qu'écrites dans les "
                     f"paroles, séparées par « | »>") if mix else "",
        translation=("\nTRADUCTION:\n<la traduction française des paroles, vers par vers, avec les mêmes balises>"
                     if language == "he" else ""),
    )
    return SYSTEM_HEAD + "".join("\n" + r for r in rules) + fmt


SYSTEM = system_prompt("fr")


def _phrase_for_song(phrase, language):
    """Phrase imposée telle que le parolier doit l'écrire, et une consigne d'écriture éventuelle.
    Une expression connue passe dans l'écriture de la chanson (« גם זו לטובה » -> « Gam zou lé-tova » dans une
    chanson en français, et l'inverse dans une chanson en hébreu). Une phrase inconnue en alphabet hébreu ou arabe,
    dans une chanson en lettres latines, est à translittérer par le parolier."""
    target, sc = script(language), text_script(phrase)
    if sc == target:
        return phrase, ""
    it = find_idea(phrase)
    if it and text_script(spelling(it, language)) == target:
        return spelling(it, language), ""
    if sc == "latin":
        return phrase, ""  # mots en lettres latines dans une chanson en hébreu : gardés tels quels
    if target == "hebrew":
        return phrase, "écris-la en alphabet hébreu"
    return phrase, f"écris-la en lettres latines, comme elle se prononce en {NAMES_FR.get(language, 'français')}"


def brief(p):
    """Message utilisateur pour le LLM à partir des choix du site."""
    language, mix = language_of(p), mix_of(p)
    lang = LANGS.get(language, "français")
    dur = p.get("duration") or "standard"
    desc = (p.get("description") or "").strip()
    if mix:
        lines = [f"Écris une chanson en {lang}, avec quelques mots en {NAMES_FR[mix]} glissés ici ou là."]
    else:
        lines = [f"Écris une chanson en {lang}."]
    lines.append(f"Ce que je veux : {desc}" if desc else "Pas de consigne particulière : une chanson joyeuse et tendre sur la famille.")
    if p.get("style") in STYLE_FR:
        lines.append(f"Style musical : {STYLE_FR[p['style']]}.")
    if p.get("voice") in VOICE_FR:
        lines.append(f"Chantée par {VOICE_FR[p['voice']]}.")
    lines.append(f"Durée : {'courte, environ 1 minute' if dur == 'courte' else 'environ 3 minutes'}.")
    lines.append(f"Structure exacte : {STRUCTURES.get(dur, STRUCTURES['standard'])}.")
    phrases = [x.strip() for x in (p.get("phrases") or []) if x and x.strip()][:6]
    if phrases:
        items, senses = [], []
        for x in phrases:
            text, note = _phrase_for_song(x, language)
            items.append(f"- {text}" + (f" ({note})" if note else ""))
            it = find_idea(x)
            if it and it["lang"] != language:
                senses.append(f"« {text} » : {it['sens']}")
        lines.append("Phrases imposées : place chacune de ces phrases MOT POUR MOT dans les paroles, de préférence dans le refrain, "
                     "et fais rimer les vers autour avec elles :\n" + "\n".join(items))
        if senses:
            lines.append("Sens des expressions étrangères : " + " ; ".join(senses) + ".")
    if mix:
        closed = mix in TRANSLITERATED
        salt = "|".join([desc, *[str(t) for t in (p.get("avoid") or [])]])  # d'autres paroles : d'autres idées
        lines.append(f"Mots en {NAMES_FR[mix]} "
                     + ("possibles, selon le thème de la chanson (choisis-en 1 à 3, uniquement dans cette liste ou "
                        "parmi les phrases imposées, avec cette graphie exacte ; aucun en particulier n'est imposé)"
                        if closed else "possibles, selon le thème de la chanson (par exemple ; aucun en particulier n'est imposé)")
                     + " :\n" + "\n".join(f"- {spelling(it, language)} : {it['sens']}"
                                           for it in mix_ideas(mix, language, desc, salt=salt)))
    avoid = [t for t in (p.get("avoid") or []) if t][:5]
    if avoid:
        lines.append("Propose quelque chose de nouveau, différent de ces versions déjà proposées : " + ", ".join(f"« {t} »" for t in avoid) + ".")
    return "\n".join(lines)


# Indications de jeu que le parolier glisse parfois dans les paroles (vu le 2026-12-06, Ministral sur CPU : huit lignes
# « [Tune] *(guitare douce)* » en tête, refrain entre astérisques) : ACE-Step les chanterait (il chante le contenu des
# parenthèses comme des chœurs, docs/en/Tutorial.md d'ACE-Step). Une parenthèse n'est retirée que si TOUS ses mots
# sont des mots d'indication (DIRECTION_WORD) ou de simples liaisons (DIRECTION_FILLER) et qu'il y a au moins un mot
# d'indication : « (bis) », « (guitare seule) », « (voix qui s'élève doucement) », « (2 fois) » partent ; un écho
# chanté reste, même s'il contient un de ces mots : « (parle-moi) », « (ta voix) », « (solo tu) », « (dans le silence) ».
DIRECTION_WORD = re.compile(
    r"guitares?|guitars?|piano|voix|vocals?|vocal\w*|instrument\w*|musique|music|musical\w*|m[ée]lodies?|batterie|"
    r"drums?|percussions?|violons?|violoncelles?|cordes|strings|basses?|synth\w*|accords?|accord[ée]ons?|tempo|rythmes?|"
    r"solos?|reprises?|pauses?|silences?|fondu|fade\w*|intro\w*|outro|interludes?|refrains?|couplets?|ch(?:œ|oe)urs?|"
    r"suspens|r[ée]sonn\w*|parl[ée]e?s?|spoken|chuchot\w*|whisper\w*|murmur\w*|fredonn\w*|humming|cappella|crescendo|"
    r"decrescendo|applaudissements|bis|tutti|bpm|break|fois|r[ée]p[ée]t\w*|repeat\w*|x?\d+x?|[x×]\d*|\d*[x×]|"
    r"instrumental\w*|chorus|verse|bridge|pont|hook", re.I)
DIRECTION_FILLER = re.compile(
    r"douce?s?|doux|doucement|seule?s?|lente?s?|lentement|l[ée]g[eè]re?s?|l[ée]g[eè]rement|forte?s?|fortement|qui|s|"
    r"[ée]l[èe]ve|monte|et|avec|de|du|des|la|le|les|l|en|un|une|comme|plus|calme|acoustiques?|[ée]lectriques?|soft|"
    r"slow|only|and|with|a|the|deux|trois|quatre|two|three|times|puis|then|fin|end|sur|on|au", re.I)


def _is_direction(inner):
    words = [w for w in re.split(r"[\s,;:+/&’'.!?()\[\]–—-]+", inner) if w]
    return (any(DIRECTION_WORD.fullmatch(w) for w in words)
            and all(DIRECTION_WORD.fullmatch(w) or DIRECTION_FILLER.fullmatch(w) for w in words))


def _folded_words(text):
    return " ".join(re.findall(r"\w+", _fold(text).lower()))


_KNOWN_TAGS = {k for k in TAG_FR_EN} | {v.lower().replace(" ", "-") for v in TAG_FR_EN.values()}


def _tag_known(raw):
    """Balise de structure qu'ACE-Step comprend : nom connu (« Couplet 2 », « Pre-Chorus ») ou qui commence par un mot
    connu (« Instrumental Break », « Intro: Whistling »)."""
    base = re.sub(r"\s*\d+\s*$", "", raw.partition(" - ")[0])
    key = _fold(base).strip().lower()
    first = re.split(r"[\s:/–—]+", key)[0] if key else ""
    return key.replace(" ", "-") in _KNOWN_TAGS or first in _KNOWN_TAGS


def strip_directions(lyrics, keep=()):
    """Retire de paroles écrites par le parolier ce qui ne se chante pas : astérisques de mise en forme, parenthèses
    d'indications de jeu (_is_direction), marques de répétition (« x2 », « ×2 », « Bis » seul), étiquettes de chœur
    (« (Chœur : … ) » garde son texte), lignes sans lettre (« ] », « … »), balises inconnues restées sans vers
    (« [Tune] »). Une balise suivie de texte sur la même ligne est séparée de ce texte. Les balises connues sans vers
    ([Intro], [Instrumental]...) restent : ACE-Step en fait des passages instrumentaux. keep : phrases demandées et
    expressions du mélange ; une parenthèse qui en contient une n'est jamais retirée."""
    kept = [k for k in (_folded_words(x) for x in keep if isinstance(x, str)) if k]

    def par(m):
        inner = m.group(0)
        if any(k in _folded_words(inner) for k in kept):
            return inner
        return "" if _is_direction(inner) else inner

    lines = []
    for line in lyrics.replace("\r\n", "\n").replace("*", "").split("\n"):
        line = re.sub(r"(?<!\w)_+|_+(?!\w)", "", line)
        m = re.match(r"^\s*(\[[^\]\n]+\])\s*(\S.*)$", line)
        split = bool(m) and not TAG_RE.match(line)
        if split:
            lines.append(m.group(1))
            line = m.group(2)
        if not TAG_RE.match(line):
            line = re.sub(r"\((?:ch(?:œ|oe)urs?|backing vocals?|choir)\s*:\s*", "(", line, flags=re.I)
            line = re.sub(r"\s*[(\[][^()\[\]]*[)\]]", par, line)
            # Répétition en fin de ligne ou seule : « La la la x2 », « X2 », « ×2 », « 2x », « Bis ».
            line = re.sub(r"(?:^|\s+)(?:[x×]\s*\d+|\d+\s*[x×])\s*$", "", line.rstrip(), flags=re.I)
            if re.fullmatch(r"\s*bis\s*", line, re.I):
                line = ""
            if (line.strip() or split) and not re.search(r"\w", line):
                continue  # rien à chanter (ou reste vide d'une ligne « [Balise] (indication) »)
        lines.append(line)
    out = []
    for i, line in enumerate(lines):
        t = TAG_RE.match(line)
        if t and not _tag_known(t.group(1)):
            nxt = next((x for x in lines[i + 1:] if x.strip()), None)
            if nxt is None or TAG_RE.match(nxt):
                continue  # balise inconnue sans vers
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# Caractères invisibles de direction et de largeur nulle (U+200B à U+200F, U+202A à U+202E, U+2066 à U+2069, U+FEFF) :
# vus dans une réponse de Gemma 4 autour d'un mot arabe (essai local du 2026-12-06). Sans effet à l'affichage, ils
# fausseraient les comparaisons de texte et ce que reçoit ACE-Step.
INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def parse(text, keep=()):
    """Extrait titre, description musicale et paroles de la réponse du LLM (tolérant).
    Facultatif : « EXPRESSIONS: a | b » (expressions du mélange) et un bloc « TRADUCTION: » après les paroles
    (chanson en hébreu) ; clés « expressions » et « translation », absentes si vides. keep : phrases demandées, jamais
    retirées par strip_directions (les expressions annoncées non plus)."""
    text = INVISIBLE.sub("", text.replace("\r\n", "\n")).strip()
    # Réflexion de Qwen3 ou de Gemma 4, si elle s'invite malgré l'invite
    text = re.sub(r"^\s*(?:<think>.*?</think>|<\|channel>thought.*?<channel\|>)\s*", "", text, flags=re.S)
    text = re.sub(r"^```[a-z]*\n|\n```$", "", text)
    # Markdown en tête de ligne (« **TITRE:** … », « ## PAROLES ») : retiré avant tout, sinon la ligne d'en-tête
    # n'est pas reconnue et finit chantée (vu le 2026-12-06 : réponse sans « PAROLES: », en gras, avec « --- »).
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6}[ \t]*|>[ \t]*)?(?:\*\*|__)?[ \t]*(TITRE|MUSIQUE|PAROLES|EXPRESSIONS?|TRADUCTION)"
                  r"[ \t]*(?:\*\*|__)?[ \t]*:[ \t]*(?:\*\*|__)?", r"\1:", text)
    title = re.search(r"^\**\s*TITRE\s*\**\s*:\s*(.+)$", text, re.M | re.I)
    music = re.search(r"^\**\s*MUSIQUE\s*\**\s*:\s*(.+)$", text, re.M | re.I)
    expr = re.search(r"^\**\s*EXPRESSIONS?\s*\**\s*:[ \t]*(.*)$", text, re.M | re.I)
    trad = re.search(r"^\**\s*TRADUCTION\s*\**\s*:[ \t]*\n?(.*)$", text, re.M | re.I | re.S)
    translation = ""
    if trad:
        translation = trad.group(1)
        text = text[:trad.start()]
    lyr = re.search(r"^\**\s*PAROLES\s*\**\s*:\s*\n?(.*)$", text, re.M | re.I | re.S)
    lyrics = lyr.group(1) if lyr else text
    lyrics = "\n".join(l for l in lyrics.split("\n")
                       if not re.match(r"^\W*(TITRE|MUSIQUE|PAROLES)\W*:", l, re.I)
                       and not re.fullmatch(r"\s*(?:-{3,}|\*{3,}|_{3,}|={3,})\s*", l))
    if expr:
        lyrics = "\n".join(l for l in lyrics.split("\n") if not re.match(r"^\W*EXPRESSIONS?\W*:", l, re.I))
        translation = "\n".join(l for l in translation.split("\n") if not re.match(r"^\W*EXPRESSIONS?\W*:", l, re.I))
    clean = lambda s: s.strip().strip("*« »\"'").strip()
    expressions = [clean(x) for x in re.split(r"[|;]", expr.group(1))] if expr else []
    expressions = [x for x in expressions if x and len(x) <= 60 and not re.fullmatch(r"(aucune?|none|-|néant)", x, re.I)]
    keep = [*keep, *expressions]
    lyrics = strip_directions(re.sub(r"\*\*|__", "", lyrics), keep)
    out = {
        "title": clean(title.group(1))[:80] if title else "",
        "caption": clean(music.group(1).replace("*", ""))[:300] if music else "",
        "lyrics": normalize_tags(lyrics),
    }
    if expressions:
        out["expressions"] = expressions[:6]
    translation = normalize_tags(strip_directions(re.sub(r"\*\*|__", "", translation), keep)).strip()
    if translation:
        out["translation"] = translation[:4000]
    return out


def _weights(cache_name, repo, patterns):
    """Dossier des poids : cache Kaggle privé s'il est monté, sinon téléchargement depuis Hugging Face."""
    path = find_input_dir(cache_name)
    if path:
        return local_copy(path, "/tmp/vocalia/" + cache_name), "cache"
    from huggingface_hub import snapshot_download
    path = "/tmp/vocalia/" + cache_name
    snapshot_download(repo, local_dir=path, allow_patterns=patterns)
    return path, "huggingface"


def _max_memory():
    import torch
    mem = {i: "14GiB" for i in range(torch.cuda.device_count())}
    mem["cpu"] = "24GiB"
    return mem


class Ministral:
    name = "ministral-3-8b"
    template_kwargs = {}

    def __init__(self):
        import torch
        from transformers import AutoTokenizer, Mistral3ForConditionalGeneration
        path, self.source = _weights(CACHE_NAME, REPO, PATTERNS)
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = Mistral3ForConditionalGeneration.from_pretrained(path, dtype=torch.float16, device_map="auto",
                                                                      max_memory=_max_memory())
        self.model.eval()

    def generate(self, system, user, temperature=0.8, max_new_tokens=900):
        import torch
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        kw = dict(add_generation_prompt=True, return_tensors="pt", return_dict=True, **self.template_kwargs)
        try:
            enc = self.tok.apply_chat_template(msgs, **kw)
        except Exception:
            msgs = [{"role": m["role"], "content": [{"type": "text", "text": m["content"]}]} for m in msgs]
            enc = self.tok.apply_chat_template(msgs, **kw)
        enc = {k: v.to(self.model.device) for k, v in enc.items()}
        t = time.time()
        with torch.inference_mode():
            out = self.model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=True, temperature=temperature,
                                      top_p=0.95, pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id)
        new = out[0, enc["input_ids"].shape[1]:]
        dt = time.time() - t
        return self.tok.decode(new, skip_special_tokens=True), {"tokens": int(new.shape[0]), "seconds": round(dt, 1),
                                                                "tokens_per_s": round(new.shape[0] / max(dt, 1e-3), 1)}

    def write(self, p, temperature=0.8):
        language, mix = language_of(p), mix_of(p)
        system = system_prompt(language, mix, p.get("description") or "")
        # L'hébreu coûte environ deux fois plus de jetons, et la traduction française s'ajoute aux paroles.
        text, stats = self.generate(system, brief(p), temperature=temperature,
                                    max_new_tokens=1800 if language == "he" else 900)
        r = parse(text, keep=[_phrase_for_song(x.strip(), language)[0] for x in (p.get("phrases") or [])
                              if isinstance(x, str) and x.strip()])
        r["raw"] = text
        return r, stats


class Qwen3(Ministral):
    """Qwen3-8B (Apache 2.0) sans mode réflexion ; candidat pour l'hébreu, à comparer en banc d'essai."""
    name = "qwen3-8b"
    template_kwargs = {"enable_thinking": False}

    def __init__(self):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        path, self.source = _weights("qwen3-8b", "Qwen/Qwen3-8B",
                                     ["*.safetensors", "*.json", "merges.txt", "vocab.json", "LICENSE"])
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = AutoModelForCausalLM.from_pretrained(path, dtype=torch.float16, device_map="auto",
                                                          max_memory=_max_memory())
        self.model.eval()


class MinistralCpu(Ministral):
    """Ministral 3 8B quantifié (GGUF) avec llama.cpp, sur CPU. Mêmes consignes et même format que la version GPU ;
    la vitesse est mesurée à part pour la lecture du contexte et pour l'écriture (premier jeton reçu en flux)."""
    name = "ministral-3-8b-cpu"
    gguf = (GGUF_CACHE, GGUF_REPO, GGUF_FILE, GGUF_REV)  # cache Kaggle, dépôt, fichier, révision

    def __init__(self, gguf=None, threads=None):
        pip(LLAMA_CPP, "--extra-index-url", LLAMA_CPP_INDEX, "--only-binary", "llama-cpp-python")
        self.path, self.source = self.weights(gguf or self.gguf[2])
        self.load(int(threads or os.environ.get("VOCALIA_CPU_THREADS") or os.cpu_count() or 4))

    def load(self, threads):
        from llama_cpp import Llama
        self.threads = threads
        t = time.time()
        self.llm = Llama(model_path=self.path, n_ctx=8192, n_threads=threads, n_batch=512, verbose=False)
        self.load_s = round(time.time() - t, 1)
        log(f"GGUF : {os.path.basename(self.path)}, {threads} fils, chargé en {self.load_s} s")

    def probe_threads(self, options=(2, 4)):
        """Banc : vitesse de lecture et d'écriture selon le nombre de fils (2 cœurs physiques sur Kaggle ?) ; garde
        le plus rapide en écriture."""
        out = []
        for t in options:
            self.load(t)
            _, st = self.generate("Tu es un parolier.", "Écris un couplet de quatre vers sur la mer.", 0.8, 96)
            out.append(st)
            log("Fils :", st)
        best = max(out, key=lambda st: st["tokens_per_s"])
        if best["threads"] != self.threads:
            self.load(best["threads"])
        return out

    @classmethod
    def weights(cls, fname):
        cache, repo, _, rev = cls.gguf
        d = find_input_dir(cache)
        if d and os.path.isfile(os.path.join(d, fname)):
            return os.path.join(d, fname), "cache"
        from huggingface_hub import hf_hub_download
        return hf_hub_download(repo, fname, revision=rev, local_dir="/tmp/vocalia/" + cache), "huggingface"

    def stream(self, system, user, temperature, max_new_tokens, seed):
        """Morceaux de texte écrits par le modèle, au fil de l'eau (modèle de dialogue du GGUF)."""
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        self.finish = None
        for ch in self.llm.create_chat_completion(messages=msgs, temperature=temperature, top_p=0.95,
                                                   max_tokens=max_new_tokens, stream=True, seed=seed):
            self.finish = ch["choices"][0].get("finish_reason") or self.finish
            yield ch["choices"][0].get("delta", {}).get("content")

    def generate(self, system, user, temperature=0.8, max_new_tokens=900):
        t0 = time.time()
        first, parts, n = None, [], 0
        # Graine tirée à chaque appel : sans elle, llama-cpp-python part de la même graine dans chaque session (une
        # demande par session Kaggle), donc deux demandes identiques ou « Réessayer » donneraient les mêmes paroles.
        seed = int.from_bytes(os.urandom(4), "little")
        for delta in self.stream(system, user, temperature, max_new_tokens, seed):
            if delta:
                if first is None:
                    first = time.time()
                parts.append(delta)
                n += 1
        end = time.time()
        first = first or end
        prompt_tokens = len(self.llm.tokenize((system + "\n" + user).encode()))  # sans les balises du modèle
        gen_s = max(end - first, 1e-3)
        return "".join(parts), {"tokens": n, "seconds": round(end - t0, 1), "prompt_s": round(first - t0, 1),
                                "prompt_tokens_approx": prompt_tokens, "tokens_per_s": round(max(n - 1, 0) / gen_s, 2),
                                "threads": self.threads,
                                # "length" : réponse coupée à max_new_tokens (boucle de répétition, ou trop long)
                                "finish": getattr(self, "finish", None)}


def _piece(llm, i):
    """Octets du jeton i, et s'il a fallu les relire. Llama.detokenize lit chaque jeton dans un tampon fixe de 32 octets
    et rend b"" au-delà (llama-cpp-python 0.3.38, _internals.LlamaModel.detokenize) : 379 jetons de Gemma 4, presque
    tous en bengali, devanagari ou tamoul. Ils sont relus avec llama_token_to_piece et un tampon à leur taille. Un jeton
    spécial (fin de tour...) reste vide."""
    b = llm.detokenize([i])
    if b:
        return b, False
    try:
        import ctypes
        import llama_cpp
        vocab = llm._model.vocab
    except (ImportError, AttributeError):
        return b, False
    size = 64
    for _ in range(3):
        buf = ctypes.create_string_buffer(size)
        n = llama_cpp.llama_token_to_piece(vocab, i, buf, size, 0, False)
        if n >= 0:
            return buf.raw[:n], n > 0
        if -n <= size:
            break
        size = -n
    return b"", False


class ScriptGuard:
    """Garde d'écriture pour llama.cpp (Gemma 4 en hébreu, D22) : processeur de logits qui interdit
    - tout jeton contenant une lettre ni latine ni hébraïque (arabe, coréen, thaï, cyrillique...) ;
    - à la jonction de deux jetons sans espace, le passage d'une écriture à l'autre dans un mot : un jeton qui commence
      par une lettre latine juste après une lettre hébraïque (« סמingly »), et un jeton qui commence par une lettre
      hébraïque juste après une lettre latine (« selfieים »). Un mot séparé garde son espace en tête (« ␣Biscuit »)
      et reste permis.
    Vus sur Gemma 4 le 2026-12-06 : 4 textes en hébreu sur 6 avaient un tel accident. Masques calculés une fois depuis le
    vocabulaire du modèle chargé (~2 s pour 262 144 jetons, mesuré). Un jeton qui n'est qu'un morceau d'un caractère
    (octets UTF-8 incomplets) n'est jamais interdit ; un jeton long est relu en entier (_piece)."""

    def __init__(self, llm):
        import numpy as np
        t0 = time.time()
        n = int(llm.n_vocab())
        masks = [np.zeros(n, dtype=bool) for _ in range(5)]
        self.other, self.latin_start, self.latin_end, self.he_start, self.he_end = masks
        partial = reread = 0
        for i in range(n):
            b, again = _piece(llm, i)
            reread += again
            try:
                s = b.decode("utf-8")
            except UnicodeDecodeError:
                partial += 1
                continue
            self.other[i] = any(c.isalpha() and letter_script(c) == "other" for c in s)
            first = letter_script(s[0]) if s and s[0].isalpha() else None
            last = letter_script(s[-1]) if s and s[-1].isalpha() else None
            self.latin_start[i], self.he_start[i] = first == "latin", first == "he"
            self.latin_end[i], self.he_end[i] = last == "latin", last == "he"
        self.mismatch = 0  # appels où le tableau de logits n'a pas la taille du vocabulaire (garde inactive)
        self.stats = {"vocab": n, "other": int(self.other.sum()), "latin_start": int(self.latin_start.sum()),
                      "latin_end": int(self.latin_end.sum()), "he_start": int(self.he_start.sum()),
                      "he_end": int(self.he_end.sum()), "partial": partial, "long": reread,
                      "seconds": round(time.time() - t0, 1)}
        log("Garde d'écriture :", self.stats)

    def __call__(self, input_ids, scores):
        import numpy as np
        if len(scores) != len(self.other):
            self.mismatch += 1
            return scores
        scores[self.other] = -np.inf
        last = int(input_ids[-1]) if len(input_ids) else -1
        if 0 <= last < len(self.other):
            if self.he_end[last]:
                scores[self.latin_start] = -np.inf
            if self.latin_end[last]:
                scores[self.he_start] = -np.inf
        return scores
        scores[self.other] = -np.inf
        if len(input_ids) and 0 <= int(input_ids[-1]) < len(self.he_end) and self.he_end[int(input_ids[-1])]:
            scores[self.latin_start] = -np.inf
        return scores


class _PromptedCpu(MinistralCpu):
    """GGUF sur CPU dont l'invite est écrite ici (prompt), au format officiel du modèle et sans réflexion : le modèle
    de dialogue embarqué l'activerait (llama-cpp-python ne transmet pas enable_thinking). Jetons spéciaux de l'invite
    lus comme tels (create_completion sans suffixe : special=True) ; BOS ajouté par llama.cpp si le modèle le veut."""
    STOP = []
    SAMPLING = {}
    SCRIPT_GUARD = False  # ScriptGuard pendant l'écriture
    guard = None

    @staticmethod
    def prompt(system, user):
        raise NotImplementedError

    def stream(self, system, user, temperature, max_new_tokens, seed):
        kw, self.finish = {}, None
        if self.SCRIPT_GUARD:
            from llama_cpp import LogitsProcessorList
            if self.guard is None:  # le vocabulaire ne change pas quand le modèle est rechargé (probe_threads)
                self.guard = ScriptGuard(self.llm)
            kw["logits_processor"] = LogitsProcessorList([self.guard])
        for ch in self.llm.create_completion(prompt=self.prompt(system, user), temperature=temperature,
                                             max_tokens=max_new_tokens, stream=True, seed=seed, stop=self.STOP,
                                             **self.SAMPLING, **kw):
            self.finish = ch["choices"][0].get("finish_reason") or self.finish
            yield ch["choices"][0].get("text")


class Qwen3Cpu(_PromptedCpu):
    """Qwen3-8B en GGUF Q4_K_M (officiel, Apache 2.0) avec llama.cpp sur CPU, sans mode réflexion : candidat pour les
    chansons entièrement en hébreu, comparé à Ministral sur CPU dans les mêmes conditions. Invite ChatML avec le bloc
    de réflexion vide que produit enable_thinking=False dans le modèle officiel. Réglages de la carte du dépôt GGUF
    (révision épinglée, enable_thinking=False) : top_p 0,8, top_k 20, min_p 0 (llama-cpp-python mettrait 0,05). Écarts
    voulus : température de write() (0,8 puis plus sage, comme les autres moteurs ; Qwen dit 0,7) et presence_penalty
    à 0 au lieu de 1,5, pour que le refrain soit repris mot pour mot. Écarté pour l'hébreu (jury du 2026-12-06)."""
    name = "qwen3-8b-cpu"
    gguf = (QWEN_GGUF_CACHE, QWEN_GGUF_REPO, QWEN_GGUF_FILE, QWEN_GGUF_REV)
    STOP = ["<|im_end|>", "<|endoftext|>"]
    SAMPLING = {"top_p": 0.8, "top_k": 20, "min_p": 0.0}

    @staticmethod
    def prompt(system, user):
        return (f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{user}<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n\n</think>\n\n")


class Gemma4Cpu(_PromptedCpu):
    """Gemma 4 26B-A4B (Apache 2.0) en GGUF Q4_0 QAT officiel avec llama.cpp sur CPU : candidat pour l'hébreu. Invite
    au format du modèle de dialogue officiel (chat_template.jinja de google/gemma-4-26B-A4B-it, 2026-07-09) : tours
    <|turn>rôle ... <turn|>, contenu rogné, et canal de réflexion vide quand enable_thinking est faux (son défaut).
    Réglages recommandés par Google : top_p 0,95, top_k 64."""
    name = "gemma-4-26b-a4b-cpu"
    gguf = (GEMMA_GGUF_CACHE, GEMMA_GGUF_REPO, GEMMA_GGUF_FILE, GEMMA_GGUF_REV)
    STOP = ["<turn|>", "<|turn>"]
    SAMPLING = {"top_p": 0.95, "top_k": 64}
    SCRIPT_GUARD = True

    @staticmethod
    def prompt(system, user):
        return (f"<|turn>system\n{system.strip()}<turn|>\n<|turn>user\n{user.strip()}<turn|>\n"
                "<|turn>model\n<|channel>thought\n<channel|>")


class AceStepLM:
    """Le LM d'ACE-Step en mode description (create_sample)."""
    name = "acestep-lm-1.7b"

    def __init__(self):
        from . import acestep_env
        acestep_env.install()
        _, self.source = acestep_env.checkpoints()
        self.llm = acestep_env.load_lm()

    def write(self, p, temperature=0.85):
        from acestep.inference import create_sample
        language, mix = language_of(p), mix_of(p)
        q = styles.query(p.get("description", ""), p.get("style"), p.get("voice"), p.get("duration", "standard"),
                         language, mix)
        phrases = [_phrase_for_song(x.strip(), language)[0] for x in (p.get("phrases") or []) if x and x.strip()]
        if phrases:
            q = (q + " Les paroles doivent contenir mot pour mot : " + " / ".join(phrases))[:1000]
        t = time.time()
        s = create_sample(self.llm, query=q, instrumental=False, vocal_language=language, temperature=temperature)
        dt = round(time.time() - t, 1)
        if not s.success:
            raise RuntimeError(f"create_sample : {s.error}")
        lyrics = normalize_tags(s.lyrics or "")
        title = next((l.strip(" ,.!?;:") for l in lyrics.split("\n") if l.strip() and not l.startswith("[")), "")[:60]
        return {"title": title, "caption": s.caption or "", "lyrics": lyrics, "bpm": s.bpm, "keyscale": s.keyscale}, {"seconds": dt}


# Traduction littérale d'une chanson en hébreu, faite APRÈS l'écriture, par le même modèle mais sans la demande : la
# traduction écrite en même temps que les paroles « embellit » (jury à l'aveugle du 2026-12-06 : elle ajoute les
# éléments demandés absents de l'hébreu et masque les mots absurdes). La mère ne lit pas l'hébreu : elle doit savoir
# ce qui sera vraiment chanté.
LITERAL_SYSTEM = (
    "Tu es traducteur de l'hébreu vers le français. Traduis les paroles ci-dessous vers par vers, le plus "
    "littéralement possible, pour une personne qui ne lit pas l'hébreu et veut savoir ce qui sera vraiment chanté. "
    "N'embellis rien, ne corrige rien, n'ajoute rien, ne complète pas avec ce que la chanson devrait dire. "
    "Si un vers est incorrect, n'a pas de sens ou contient un mot qui n'existe pas, traduis ce que disent vraiment ses "
    "mots et termine la ligne par « (?) ». Les prénoms ne se traduisent pas : transcris-les en lettres latines "
    "(שירה → Shira, יעקב → Yaakov). Garde les balises entre crochets ([Verse 1], [Chorus]...) telles quelles et "
    "écris exactement une ligne de traduction par ligne de paroles. Réponds seulement avec la traduction.")


def _translation_lines(text):
    """Lignes non vides d'une traduction, nettoyées (réflexion, bloc de code, en-tête « TRADUCTION: », gras)."""
    text = re.sub(r"^\s*(?:<think>.*?</think>|<\|channel>thought.*?<channel\|>)\s*", "",
                  INVISIBLE.sub("", text.replace("\r\n", "\n")), flags=re.S).strip()
    text = re.sub(r"^```[a-z]*\n|\n```$", "", text).strip()
    text = re.sub(r"^\**\s*TRADUCTION\s*\**\s*:[ \t]*\n?", "", text, flags=re.I)
    text = normalize_tags(re.sub(r"\*\*|__", "", text)).strip()
    return [l.strip() for l in text.splitlines() if l.strip()]


def _align_translation(src, got):
    """Vers traduits alignés sur la source : même nombre de lignes, une balise en face de chaque balise (remise telle
    que dans la source : « [Refrain] » redevient « [Chorus] »). None si la forme ne correspond pas."""
    if len(got) != len(src):
        return None
    out = []
    for a, b in zip(src, got):
        if a.startswith("[") != b.startswith("["):
            return None
        out.append(a if a.startswith("[") else b)
    return out


def translate_literal(engine, lyrics, temperature=0.2, tries=2):
    """Traduction française littérale de paroles en hébreu (voir LITERAL_SYSTEM). Renvoie (texte, stats) ; texte vide
    si aucune réponse n'a la forme attendue (une ligne par vers, balises à leur place). Mise en page (lignes vides) de
    la source. Second essai un peu plus libre si le premier n'a pas la forme (la graine change à chaque appel) : 2
    réponses sur 12 écartées au banc du 2026-12-06 (une ligne de trop, une balise)."""
    src_lines = lyrics.strip().splitlines()
    src = [l.strip() for l in src_lines if l.strip()]
    stats = {}
    for i in range(max(1, tries)):
        text, stats = engine.generate(LITERAL_SYSTEM, lyrics.strip(), temperature=round(temperature + 0.15 * i, 2),
                                      max_new_tokens=min(2400, 60 + 30 * len(src_lines)))
        got = _translation_lines(text)
        stats = {**stats, "lines": len(got), "lines_expected": len(src), "doubtful": sum(l.endswith("(?)") for l in got),
                 "tries": i + 1}
        aligned = _align_translation(src, got)
        if aligned is not None:
            it = iter(aligned)
            return "\n".join(next(it) if l.strip() else "" for l in src_lines)[:4000], stats
        log("Traduction littérale écartée (forme) :", stats)
    return "", stats

def _engine(name):
    return {"acestep": AceStepLM, "qwen3": Qwen3, "ministral-cpu": MinistralCpu,
            "qwen3-cpu": Qwen3Cpu, "gemma4-cpu": Gemma4Cpu}.get(name, Ministral)()


def write_checked(engine, p, tries=3):
    """Écrit des paroles et les contrôle ; recommence (un peu plus sage) si la structure est ratée."""
    attempts = []
    best = None
    language, mix = language_of(p), mix_of(p)
    for i in range(tries):
        r, stats = engine.write(p, temperature=max(0.5, 0.8 - 0.15 * i)) if isinstance(engine, Ministral) else engine.write(p)
        m = analyze(r["lyrics"], language, p.get("phrases"), mix, r.get("expressions") or ())
        v = verdict(m, p.get("duration", "standard"), language)
        attempts.append({"metrics": m, "verdict": v, "stats": stats})
        log("Paroles :", engine.name, v, m)
        if best is None or (v["pass"] and not best[2]["pass"]):
            best = (r, m, v)
        if v["pass"]:
            break
    return best, attempts


def _guard_meta(job, engine):
    g = getattr(engine, "guard", None)
    if g is not None:
        job.result["meta"]["script_guard"] = {**g.stats, "mismatch": g.mismatch}


def run(job):
    p = job.params
    job.start("chargement_modele")
    engine = _engine(p.get("engine", "ministral"))
    job.stop("chargement_modele")
    job.result["meta"]["engine"] = engine.name
    job.result["meta"]["weights_source"] = getattr(engine, "source", None)
    log(gpu_report())

    if p.get("type") == "translate_bench":  # banc : traduction littérale de paroles déjà écrites
        out = []
        for t in p.get("texts", []):
            name = str(t.get("name", len(out)))
            job.start(f"traduction_{name}")
            text, stats = translate_literal(engine, t.get("lyrics") or "")
            job.stop(f"traduction_{name}")
            out.append({"name": name, "translation": text, "stats": stats})
        job.result["meta"]["bench"] = out
        _guard_meta(job, engine)
        return

    if p.get("type") == "lyrics_bench":
        if isinstance(engine, MinistralCpu):
            job.result["meta"]["cpu"] = {"threads_probe": engine.probe_threads(), "threads": engine.threads,
                                         "load_s": engine.load_s, "gguf": os.path.basename(engine.path),
                                         "nproc": os.cpu_count()}
        out = []
        for b in p.get("briefs", []):
            q = {k: v for k, v in p.items() if k != "briefs"}
            q.update(b)
            for i in range(int(p.get("samples", 1))):
                name = f"{b.get('name', len(out))}_{i + 1}"
                job.start(f"paroles_{name}")
                (r, m, v), attempts = write_checked(engine, q, tries=1)
                job.stop(f"paroles_{name}")
                out.append({"name": name, "brief": brief(q),
                            **{k: r.get(k) for k in ("title", "caption", "lyrics", "translation", "expressions", "raw")},
                            "metrics": m, "verdict": v, "stats": attempts[-1]["stats"]})
        job.result["meta"]["bench"] = out
        _guard_meta(job, engine)
        job.result["meta"]["vram_pic_go"] = peak_vram_gb()
        return

    job.start("ecriture")
    (r, m, v), attempts = write_checked(engine, p)
    job.stop("ecriture")
    if not r["lyrics"].strip():
        raise RuntimeError("Paroles vides")
    cap = styles.caption(p.get("style"), p.get("voice"), r.get("caption") or None, language_of(p), mix_of(p))
    job.result["qa"] = {"metrics": m, "verdict": v, "attempts": attempts}
    job.result["meta"].update({"title": r.get("title") or "", "lyrics": r["lyrics"], "caption": cap,
                               "bpm": r.get("bpm"), "keyscale": r.get("keyscale"), "vram_pic_go": peak_vram_gb()})
    # Chanson entièrement en hébreu : traduction littérale faite après coup, sans la demande (D22, jury à l'aveugle du
    # 2026-12-06 : 20 comparaisons gagnées sur 20 ; celle écrite avec les paroles embellit et masque les vers fautifs).
    # Celle d'origine reste en secours si la traduction littérale n'a pas la forme attendue.
    if language_of(p) == "he" and r["lyrics"].strip() and hasattr(engine, "generate"):
        job.start("traduction")
        try:
            text, tstats = translate_literal(engine, r["lyrics"])
        except Exception as e:  # la traduction est un plus : jamais une raison de perdre les paroles
            log("Traduction littérale impossible :", repr(e)[:300])
            text, tstats = "", {"error": f"{type(e).__name__}: {e}"[:300]}
        job.stop("traduction")
        job.result["meta"]["translation_kind"] = "litterale" if text else ("origine" if r.get("translation") else None)
        job.result["meta"]["translation_stats"] = tstats
        if text:
            r["translation"] = text
    # Chanson en hébreu : traduction française à montrer sous les paroles ; mélange : expressions utilisées.
    if r.get("translation"):
        job.result["meta"]["translation"] = r["translation"]
    if m.get("mix_expressions"):
        job.result["meta"]["mix_expressions"] = m["mix_expressions"]
    _guard_meta(job, engine)
