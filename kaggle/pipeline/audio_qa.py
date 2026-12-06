"""Contrôles automatiques d'une chanson : durée, silences, niveau sonore, intelligibilité (Whisper).

Langues : Whisper transcrit dans la langue chantée (request.language). Pour une chanson mélangée, les expressions
de l'autre langue sont retirées des paroles attendues avant le calcul du rappel, puis cherchées à part (dans la
transcription principale et dans une seconde transcription dans la langue du mélange), à titre indicatif.
Pour une chanson importée (langue inconnue), transcribe_auto détecte la langue."""
import json
import os
import re
from collections import Counter

import numpy as np

from . import langs
from .common import TMP, find_input_dir, local_copy, log, sh
from .textnorm import compare, match_spans

WHISPER_ID = "openai/whisper-large-v3-turbo"  # licence MIT
WHISPER_CACHE = "whisper-large-v3-turbo"      # dossier du notebook de cache (cache.py, groupe « whisper »)


def whisper_source():
    """Poids de Whisper : cache Kaggle privé (sortie vocalia-poids-chanson montée en entrée) s'il est là, sinon
    Hugging Face."""
    d = find_input_dir(WHISPER_CACHE)
    return local_copy(d, os.path.join(TMP, WHISPER_CACHE)) if d else WHISPER_ID


def load_mono(path, sr=None):
    import soundfile as sf
    x, rate = sf.read(path, always_2d=True)
    x = x.mean(axis=1).astype(np.float32)
    return x, rate


def signal_checks(path):
    """Durée, part de silence, plus long silence, silence au début et à la fin, crête."""
    x, sr = load_mono(path)
    dur = len(x) / sr
    win = int(sr * 0.05)
    n = max(1, len(x) // win)
    frames = x[: n * win].reshape(n, win)
    rms_db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)
    silent = rms_db < -45
    longest, cur = 0, 0
    for s in silent:
        cur = cur + 1 if s else 0
        longest = max(longest, cur)
    lead = int(np.argmax(~silent)) if (~silent).any() else n
    trail = int(np.argmax(~silent[::-1])) if (~silent).any() else n
    return {
        "duration_s": round(dur, 2),
        "silence_ratio": round(float(silent.mean()), 3),
        "longest_silence_s": round(longest * 0.05, 2),
        "leading_silence_s": round(lead * 0.05, 2),
        "trailing_silence_s": round(trail * 0.05, 2),
        "peak_dbfs": round(float(20 * np.log10(np.abs(x).max() + 1e-9)), 2),
        "nan": bool(np.isnan(x).any()),
    }


def loudness(path):
    """Mesure EBU R128 avec ffmpeg (loudnorm, première passe)."""
    out = sh(f'ffmpeg -hide_banner -nostats -i "{path}" -af loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json -f null -',
             check=False, quiet=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", out, re.S)
    return json.loads(m.group(0)) if m else {}


def encode_mp3(src, dst, bitrate="192k"):
    """Normalise à -14 LUFS (deux passes) et encode en MP3."""
    m = loudness(src)
    if m:
        af = (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
              f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    else:
        af = "loudnorm=I=-14:TP=-1.5:LRA=11"
    sh(f'ffmpeg -hide_banner -loglevel error -y -i "{src}" -af "{af}" -ar 44100 -c:a libmp3lame -b:a {bitrate} "{dst}"')
    return m


class Transcriber:
    """Whisper large-v3-turbo en float16 sur un GPU donné, ou en float32 sur CPU (chargé une fois par job : contrôles,
    mots horodatés des paroles synchronisées, banc d'essai)."""

    def __init__(self, device="cuda:1", model_dir=None):
        import torch
        from transformers import pipeline
        path = model_dir or whisper_source()
        self.source = "huggingface" if path == WHISPER_ID else "cache"
        log("Whisper :", path)
        # float16 sur GPU ; float32 sur CPU (float16 n'y est pas accéléré, et certaines opérations y manquent).
        dtype = torch.float32 if str(device).startswith("cpu") else torch.float16
        self.pipe = pipeline("automatic-speech-recognition", model=path, torch_dtype=dtype, device=device)

    def __call__(self, path, language="french"):
        """Transcrit le fichier. language : code ('he'), nom Whisper ('hebrew') ou None (détection par Whisper,
        morceau de 30 s par morceau de 30 s ; préférer transcribe_auto pour une chanson de langue inconnue)."""
        return self.transcribe(self.load(path), language)

    @staticmethod
    def load(path):
        x, sr = load_mono(path)
        if sr != 16000:
            import librosa
            x = librosa.resample(x, orig_sr=sr, target_sr=16000)
        return x

    def transcribe(self, x, language="french"):
        kw = {"task": "transcribe"}
        lang = langs.whisper_language(language)
        if lang:
            kw["language"] = lang
        out = self.pipe({"raw": x, "sampling_rate": 16000}, chunk_length_s=30, batch_size=4,
                        return_timestamps=True, generate_kwargs=kw)
        return out["text"].strip(), out.get("chunks", [])

    def words(self, x, language=None, win=30.0, hop=25.0, batch_size=1):
        """Mots horodatés (DTW de l'attention croisée de Whisper) pour les paroles synchronisées.
        Fenêtres de `win` s avançant de `hop` s, chacune passée SEULE dans le pipeline (chemin court : l'attention est
        recadrée sur la vraie longueur), sans chunk_length_s, dont la fusion des chevauchements dégrade les
        horodatages (mesuré en local : 4,5 s d'erreur au pire contre 0,3 s). Renvoie [(début de la fenêtre en s,
        longueur en s, mots [{"text", "timestamp": (s, e)}] relatifs à la fenêtre)] ; lyricsync.merge_windows fusionne.
        batch_size=1 : cette passe garde toutes les attentions de l'encodeur (environ 2,9 Go par fenêtre en float16
        pour turbo). Elle bascule aussi le modèle en attention « eager » : l'implémentation d'avant est remise après."""
        sr = 16000
        dur = len(x) / sr
        if dur < 1.0:
            return []
        offs, o = [], 0.0
        while True:
            offs.append(o)
            if o + win >= dur:
                break
            o += hop
        kw = {"task": "transcribe"}
        lang = langs.whisper_language(language)
        if lang:
            kw["language"] = lang
        inputs = [{"raw": x[int(o * sr):int(min(dur, o + win) * sr)], "sampling_rate": sr} for o in offs]
        cfg = self.pipe.model.config
        prev = getattr(cfg, "_attn_implementation", None)
        try:
            outs = self.pipe(inputs, batch_size=batch_size, return_timestamps="word", generate_kwargs=kw)
        finally:
            if prev and getattr(cfg, "_attn_implementation", None) != prev:
                cfg._attn_implementation = prev
        if isinstance(outs, dict):
            outs = [outs]
        return [(o, min(dur, o + win) - o, out.get("chunks", [])) for o, out in zip(offs, outs)]

    def detect_language(self, x, fractions=(0.3, 0.5, 0.7)):
        """Langue chantée : vote de Whisper sur des fenêtres de 30 s prises dans la chanson (l'intro est souvent
        instrumentale). Renvoie la liste des codes détectés, un par fenêtre (ex. ['fr', 'fr', 'he'])."""
        import torch
        seg = 30 * 16000
        if len(x) < 16000:  # moins d'une seconde : rien à écouter
            return []
        starts = [0] if len(x) <= seg else sorted({int((len(x) - seg) * f) for f in fractions})
        fe, model = self.pipe.feature_extractor, self.pipe.model
        feats = fe([x[s:s + seg] for s in starts], sampling_rate=16000, return_tensors="pt").input_features
        feats = feats.to(model.device, dtype=model.dtype)
        with torch.inference_mode():
            ids = model.detect_language(input_features=feats)
        id_to_lang = {v: k for k, v in model.generation_config.lang_to_id.items()}
        return [langs.code_of_whisper(id_to_lang.get(int(i), "")) for i in ids.view(-1)]


def vote_language(codes):
    """Langue majoritaire parmi les détections (à égalité : la première détectée au milieu de la chanson)."""
    codes = [c for c in codes if c]
    if not codes:
        return None
    counts = Counter(codes)
    best = max(counts.values())
    middle = codes[len(codes) // 2]
    return middle if counts[middle] == best else next(c for c in codes if counts[c] == best)


def transcript_lyrics(chunks, max_lines=80):
    """Paroles reconnues, un segment Whisper par ligne (doublons consécutifs retirés)."""
    lines = []
    for c in chunks or []:
        t = (c.get("text") or "").strip()
        if t and (not lines or lines[-1] != t):
            lines.append(t)
    return "\n".join(lines[:max_lines])


def transcribe_auto(path, transcriber):
    """Chanson de langue inconnue (MP3 importé) : détecte la langue chantée puis transcrit dans cette langue.
    Renvoie {"language": code ('fr', 'he'...) ou None, "votes": [...], "text": ..., "lyrics": une ligne par segment}.
    Pour le pipeline de clip (paroles reconnues d'une chanson importée)."""
    x = transcriber.load(path)
    votes = transcriber.detect_language(x)
    lang = vote_language(votes)
    text, chunks = transcriber.transcribe(x, lang)
    return {"language": lang, "votes": votes, "text": text, "chunks": chunks, "lyrics": transcript_lyrics(chunks)}


# Rappel minimal des paroles reconnues par Whisper. 0,35 : mesures de docs/RESULTS.md (français).
RECALL_MIN = 0.35
# Hébreu : pas encore calibré (Whisper v3 fait environ 13 % d'erreurs par caractère sur la parole hébraïque, le
# chant sera pire) ; on mesure le rappel sur les squelettes consonantiques, avec le même seuil, mais l'avertissement
# ne bloque pas tant que les mesures sur Kaggle ne sont pas notées dans docs/RESULTS.md.
NON_BLOCKING_LANGS = ("he",)


def _mix_heard(expressions, transcripts):
    """Expressions du mélange retrouvées dans au moins une transcription (indicatif)."""
    groups = {}
    for e in expressions:
        groups.setdefault(tuple(e["forms"]), e)
    found = []
    for fs, e in groups.items():
        tolerant = e["lang"] in langs.TRANSLITERATED or not e["lang"]
        ok = any(match_spans(t, f, tolerant) for t in transcripts if t for f in dict.fromkeys([e["text"], *fs]))
        found.append({"text": e["text"], "heard": ok})
    return {"found": sum(f["heard"] for f in found), "total": len(found), "details": found}


def full_report(path, expected_lyrics, transcriber=None, language="fr", mix="", phrases=None, mix_pass=True):
    """Contrôles d'une chanson générée. language : code de la langue chantée ('fr', 'he'...) ou nom Whisper.
    mix : langue du mélange ('' : aucun) ; phrases : phrases imposées (pour reconnaître les expressions)."""
    rep = {"signal": signal_checks(path), "loudness": loudness(path)}
    code = langs.code_of_whisper(langs.whisper_language(language) or "french")
    if transcriber is not None and expected_lyrics and expected_lyrics.strip() != "[Instrumental]":
        text, _ = transcriber(path, language=code)
        rep["transcript"] = text
        rep["language"] = code
        exprs = langs.expressions_in(expected_lyrics, code, mix, phrases or ())
        intel = compare(expected_lyrics, text, exclude=[e["text"] for e in exprs], phonetic=(code == "he"))
        if code == "he" and intel.get("recall_phonetic") is not None:
            intel["recall_words"] = intel["recall"]
            intel["recall"] = intel["recall_phonetic"]  # orthographe pleine ou défective, ט/ת, כ/ח...
        intel["threshold"] = RECALL_MIN
        intel["blocking"] = code not in NON_BLOCKING_LANGS
        rep["intelligibility"] = intel
        if exprs:
            transcripts = [text]
            if mix and mix_pass:
                try:  # seconde écoute dans la langue du mélange (10 à 20 s sur T4)
                    rep["transcript_mix"], _ = transcriber(path, language=mix)
                    transcripts.append(rep["transcript_mix"])
                except Exception as e:  # indicatif : ne doit jamais faire échouer la chanson
                    log("Transcription du mélange impossible :", e)
            rep["mix_heard"] = _mix_heard(exprs, transcripts)
    rep["verdict"] = verdict(rep)
    return rep


def verdict(rep):
    """Règles simples ; les seuils viennent des mesures de docs/RESULTS.md. Les avertissements (warnings)
    n'empêchent pas de livrer la chanson."""
    s, issues, warnings = rep["signal"], [], []
    if s["nan"]:
        issues.append("audio invalide (NaN)")
    if s["silence_ratio"] > 0.35:
        issues.append("trop de silence")
    if s["longest_silence_s"] > 8:
        issues.append("long silence")
    if s["peak_dbfs"] < -30:
        issues.append("niveau très faible")
    intel = rep.get("intelligibility") or {}
    if intel.get("recall") is not None and intel["recall"] < intel.get("threshold", RECALL_MIN):
        (issues if intel.get("blocking", True) else warnings).append("paroles peu intelligibles")
    heard = rep.get("mix_heard")
    if heard and heard["total"] and not heard["found"]:
        warnings.append("expressions de l'autre langue non reconnues")
    out = {"pass": not issues, "issues": issues}
    if warnings:
        out["warnings"] = warnings
    return out
