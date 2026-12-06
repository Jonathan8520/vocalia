"""Correspondance entre les choix du site (en français) et les descriptions musicales pour ACE-Step."""
from .langs import NAMES_EN, NAMES_FR, mix_ideas, script, spelling, theme_example

STYLES = {
    "variete": "French variété, chanson française, warm pop arrangement, piano, acoustic guitar, melodic",
    "pop": "French pop, catchy melody, modern polished production, upbeat drums, synths",
    "ballade": "emotional ballad, piano, soft strings, slow tempo, heartfelt, intimate",
    "rock": "pop rock, electric guitars, live drums, bass, energetic, anthemic chorus",
    "rap": "French hip hop, rap vocals, boom bap beat, rhythmic flow, deep bass",
    "electro": "electro pop, synthesizers, four-on-the-floor dance beat, bright, euphoric",
    "jazz": "jazz, swing feel, upright bass, brushed drums, piano, smooth, warm",
    "gospel": "gospel, choir backing vocals, Hammond organ, handclaps, uplifting, soulful",
    "enfant": "children's song, playful, simple catchy melody, ukulele, glockenspiel, cheerful, bright",
    "folk": "acoustic folk, fingerpicked guitar, gentle percussion, warm, storytelling",
    "disco": "disco funk, groovy bassline, strings, four-on-the-floor, joyful, dance",
    "reggae": "reggae, offbeat guitar skank, warm bass, relaxed groove, sunny",
    "bossa": "bossa nova, nylon guitar, soft percussion, gentle, romantic",
    "orchestral": "cinematic orchestral pop, strings, piano, epic build, emotional",
}

VOICES = {
    "femme": "female lead vocal, clear warm voice",
    "homme": "male lead vocal, clear warm voice",
    "duo": "male and female duet vocals, harmonies",
}

DURATIONS = {"courte": 60, "standard": 180}


LANG_EN = dict(NAMES_EN)  # fr, en, es, it, de, pt, he (et ar, yi pour le mélange)


def style_text(style, language="fr"):
    """Description du style ; « French » n'y figure que pour une chanson en français (le tutoriel d'ACE-Step
    signale qu'une description qui contredit les paroles dégrade le résultat)."""
    s = STYLES.get(style or "", "")
    if s and language != "fr":
        s = s.replace("French variété, chanson française", "variété").replace("French ", "")
    return s


def lyrics_language(language="fr", mix=""):
    """« French lyrics » ou « French lyrics with a few Hebrew words »."""
    lang = LANG_EN.get(language or "fr", "French")
    if mix and mix != language and mix in LANG_EN:
        return f"{lang} lyrics with a few {LANG_EN[mix]} words"
    return f"{lang} lyrics"


def ensure_mix(cap, language="fr", mix=""):
    """Légende qui annonce le mélange (« French lyrics with a few Hebrew words ») même si elle vient d'ailleurs
    (paroles écrites par la mère, ancienne légende) ; inchangée sans mélange ou si elle le dit déjà."""
    if not mix or mix == language or mix not in LANG_EN:
        return cap
    want = lyrics_language(language, mix)
    if want.lower() in (cap or "").lower():
        return cap
    plain = lyrics_language(language)
    if plain in (cap or ""):
        return cap.replace(plain, want, 1)
    return f"{cap}, {want}" if cap else want


def caption(style=None, voice=None, extra=None, language="fr", mix=""):
    parts = [style_text(style, language), VOICES.get(voice or "", ""),
             f"{lyrics_language(language, mix)}, clear intelligible vocals"]
    if extra:
        parts.append(extra)
    return ", ".join(p for p in parts if p)[:500]


def mix_hint(language="fr", mix="", description=""):
    """Phrase sur le mélange pour la requête d'ACE-Step ('' sans mélange). Exemples seulement s'ils viennent du
    thème de la description (Hanouka, anniversaire...) : jamais une expression par défaut."""
    if not mix or mix == language or mix not in NAMES_FR:
        return ""
    if script(mix) == "latin":
        how = ""  # anglais, espagnol, italien : orthographe d'origine
    elif language == "he":
        how = " écrits en alphabet hébreu"
    else:
        how = " écrits en lettres latines"
    ex = ""
    if theme_example(mix, language, description):
        ex = " ou ".join(f"« {spelling(it, language)} »" for it in mix_ideas(mix, language, description, n=2))
    return (f"Avec quelques mots en {NAMES_FR[mix]}{how} (1 à 3 expressions courtes"
            + (f", par exemple {ex}" if ex else "") + "), le reste en " + NAMES_FR.get(language, "français") + ".")


def query(description, style=None, voice=None, duration="standard", language="fr", mix=""):
    """Requête en langage naturel pour le mode « description » d'ACE-Step (create_sample)."""
    bits = [f"Une chanson en {NAMES_FR.get(language or 'fr', 'français')}"]
    if style in STYLES:
        bits.append(f"de style {style_text(style, language).split(',')[0]}")
    if voice in VOICES:
        bits.append({"femme": "chantée par une femme", "homme": "chantée par un homme",
                     "duo": "en duo homme et femme"}[voice])
    bits.append("courte (environ 1 minute)" if duration == "courte" else "d'environ 3 minutes")
    q = " ".join(bits) + "."
    if language == "he":
        q += " Paroles en hébreu moderne, en alphabet hébreu sans nikoud."
    hint = mix_hint(language, mix, description)
    if hint:
        q += " " + hint
    if description:
        q += " " + description.strip()
    return q[:1000]
