"""Correspondance entre les choix du site (en français) et les descriptions musicales pour ACE-Step."""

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


LANG_EN = {"fr": "French", "en": "English", "es": "Spanish", "it": "Italian", "de": "German", "pt": "Portuguese"}


def caption(style=None, voice=None, extra=None, language="fr"):
    parts = [STYLES.get(style or "", ""), VOICES.get(voice or "", ""),
             f"{LANG_EN.get(language or 'fr', 'French')} lyrics, clear intelligible vocals"]
    if extra:
        parts.append(extra)
    return ", ".join(p for p in parts if p)[:500]


def query(description, style=None, voice=None, duration="standard"):
    """Requête en langage naturel pour le mode « description » d'ACE-Step (create_sample)."""
    bits = ["Une chanson en français"]
    if style in STYLES:
        bits.append(f"de style {STYLES[style].split(',')[0]}")
    if voice in VOICES:
        bits.append({"femme": "chantée par une femme", "homme": "chantée par un homme",
                     "duo": "en duo homme et femme"}[voice])
    bits.append("courte (environ 1 minute)" if duration == "courte" else "d'environ 3 minutes")
    q = " ".join(bits) + "."
    if description:
        q += " " + description.strip()
    return q[:1000]
