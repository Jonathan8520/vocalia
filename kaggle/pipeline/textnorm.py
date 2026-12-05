"""Normalisation de paroles et taux d'erreur de mots (WER), sans dépendance externe."""
import re
import unicodedata

_TAG = re.compile(r"\[[^\]]*\]|\([^)]*\)")


def lyrics_to_text(lyrics):
    """Retire les balises de structure ([Couplet], [Refrain]...) et les indications entre parenthèses."""
    return _TAG.sub(" ", lyrics or "")


def normalize_words(text):
    text = unicodedata.normalize("NFC", text or "").lower()
    text = text.replace("’", "'").replace("œ", "oe").replace("æ", "ae")
    text = re.sub(r"[^\w'\s-]", " ", text)
    text = re.sub(r"[-']", " ", text)  # l'amour -> l amour ; peut-être -> peut être
    words = text.split()
    return [w for w in words if not w.isdigit() or len(w) < 5]


def _strip_accents(w):
    return "".join(c for c in unicodedata.normalize("NFD", w) if unicodedata.category(c) != "Mn")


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


def compare(expected_lyrics, transcript):
    """Compare les paroles prévues et la transcription. Accents ignorés (le chant les rend ambigus)."""
    ref = [_strip_accents(w) for w in normalize_words(lyrics_to_text(expected_lyrics))]
    hyp = [_strip_accents(w) for w in normalize_words(transcript)]
    if not ref:
        return {"wer": None, "recall": None, "ref_words": 0, "hyp_words": len(hyp)}
    wer = edit_distance(ref, hyp) / len(ref)
    recall = lcs_len(ref, hyp) / len(ref)  # part des mots prévus retrouvés dans l'ordre
    return {"wer": round(wer, 3), "recall": round(recall, 3), "ref_words": len(ref), "hyp_words": len(hyp)}
