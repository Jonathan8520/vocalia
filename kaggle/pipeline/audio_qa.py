"""Contrôles automatiques d'une chanson : durée, silences, niveau sonore, intelligibilité (Whisper)."""
import json
import re

import numpy as np

from .common import log, sh
from .textnorm import compare

WHISPER_ID = "openai/whisper-large-v3-turbo"  # licence MIT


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
    """Whisper large-v3-turbo en float16 sur un GPU donné."""

    def __init__(self, device="cuda:1", model_dir=None):
        import torch
        from transformers import pipeline
        self.pipe = pipeline("automatic-speech-recognition", model=model_dir or WHISPER_ID,
                             torch_dtype=torch.float16, device=device)

    def __call__(self, path, language="french"):
        x, sr = load_mono(path)
        if sr != 16000:
            import librosa
            x = librosa.resample(x, orig_sr=sr, target_sr=16000)
        out = self.pipe({"raw": x, "sampling_rate": 16000}, chunk_length_s=30, batch_size=4,
                        return_timestamps=True,
                        generate_kwargs={"language": language, "task": "transcribe"})
        return out["text"].strip(), out.get("chunks", [])


def full_report(path, expected_lyrics, transcriber=None, language="french"):
    rep = {"signal": signal_checks(path), "loudness": loudness(path)}
    if transcriber is not None and expected_lyrics and expected_lyrics.strip() != "[Instrumental]":
        text, _ = transcriber(path, language=language)
        rep["transcript"] = text
        rep["intelligibility"] = compare(expected_lyrics, text)
    rep["verdict"] = verdict(rep)
    return rep


def verdict(rep):
    """Règles simples ; les seuils viennent des mesures de docs/RESULTS.md."""
    s, issues = rep["signal"], []
    if s["nan"]:
        issues.append("audio invalide (NaN)")
    if s["silence_ratio"] > 0.35:
        issues.append("trop de silence")
    if s["longest_silence_s"] > 8:
        issues.append("long silence")
    if s["peak_dbfs"] < -30:
        issues.append("niveau très faible")
    intel = rep.get("intelligibility") or {}
    if intel.get("recall") is not None and intel["recall"] < 0.35:
        issues.append("paroles peu intelligibles")
    return {"pass": not issues, "issues": issues}
