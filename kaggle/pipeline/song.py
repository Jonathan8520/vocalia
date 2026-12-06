"""Job « chanson » : paroles (si absentes) puis musique avec ACE-Step 1.5, contrôles, paroles synchronisées, MP3.

Langue : vocal_language d'ACE-Step = request.language (un seul code : le format d'entraînement n'en a qu'un).
Le mélange (request.mix) passe par l'écriture des paroles (expressions translittérées) et par la description
musicale (« French lyrics with a few Hebrew words ») ; Whisper transcrit dans la langue chantée et ne pénalise pas
les expressions de l'autre langue.

Prononciation : ACE-Step reçoit les paroles en graphie chantée (pronounce.to_singing : « 'Hanouka » -> « Ranouka »
pour que le ח soit chanté) ; partout ailleurs (résultat, paroles montrées, contrôles) on garde la graphie
d'affichage. Paramètre facultatif du job : "pron": {"het": "<graphie du ח>", "fin": "standard"} (banc pron_bench).

Paroles synchronisées : après les contrôles, Whisper (déjà chargé) donne les mots horodatés de la chanson retenue ;
lyricsync aligne les vers de p["lyrics"] (song.lyrics, le texte que voit la mère) -> meta.lyrics_timing (contrat
dans lyricsync.py), ou None si l'alignement est douteux. Une erreur ici ne fait jamais échouer la chanson."""
import os
import shutil

from . import acestep_env, lyricsync, styles
from .audio_qa import Transcriber, encode_mp3, full_report
from .common import TMP, WORK, gpu_report, log, peak_vram_gb
from .langs import language_of, mix_of
from .lyricsmetrics import normalize_tags
from .pronounce import DEFAULT_FIN, DEFAULT_HET, changed_lines, clean_fin, clean_het, to_singing
from .textnorm import strip_niqqud


def _title_from_lyrics(lyrics):
    for line in lyrics.splitlines():
        line = line.strip()
        if line and not line.startswith("[") and len(line) > 3:
            return line.strip(" ,.!?;:")[:60]
    return "Ma chanson"


def run(job):
    p = job.params
    n = max(1, min(int(p.get("candidates", 1)), 3))
    target = styles.DURATIONS.get(p.get("duration"), 180)

    job.start("installation")
    acestep_env.install()
    job.stop("installation")
    job.start("poids")
    _, src = acestep_env.checkpoints()
    job.result["meta"]["weights_source"] = src
    job.stop("poids")
    job.start("chargement_modeles")
    dit, llm = acestep_env.load()
    job.stop("chargement_modeles")
    log(gpu_report())

    from acestep.inference import GenerationConfig, GenerationParams, create_sample, generate_music

    language, mix = language_of(p), mix_of(p)
    lyrics = normalize_tags((p.get("lyrics") or "").strip())
    cap = p.get("caption") or ""
    bpm, keyscale = p.get("bpm"), p.get("keyscale") or ""
    if not lyrics:
        job.start("paroles_lm_acestep")
        q = styles.query(p.get("description", ""), p.get("style"), p.get("voice"), p.get("duration", "standard"),
                         language, mix)
        s = create_sample(llm, query=q, instrumental=False, vocal_language=language, temperature=0.85)
        if not s.success:
            raise RuntimeError(f"create_sample : {s.error}")
        lyrics = s.lyrics
        bpm, keyscale = bpm or s.bpm, keyscale or (s.keyscale or "")
        job.result["meta"]["lm_caption"] = s.caption
        if not cap:
            style_cap = styles.caption(p.get("style"), p.get("voice"), language=language, mix=mix)
            keep = p.get("style") or p.get("voice") or mix or language != "fr"  # garder la langue et le mélange
            cap = (style_cap + ". " + s.caption) if keep else s.caption
        job.stop("paroles_lm_acestep")
    if not cap:
        cap = styles.caption(p.get("style"), p.get("voice"), language=language, mix=mix)
    cap = styles.ensure_mix(cap, language, mix)[:512]

    # Graphie chantée (son ח, nasales...) pour ACE-Step seulement ; l'affichage garde `lyrics`.
    pron = p.get("pron") if isinstance(p.get("pron"), dict) else {}
    het, fin = clean_het(pron.get("het") or DEFAULT_HET), clean_fin(pron.get("fin") or DEFAULT_FIN)
    phrases = [x for x in (p.get("phrases") or []) if isinstance(x, str)]
    sung = to_singing(lyrics, language, mix, het=het, fin=fin, phrases=phrases)
    job.result["meta"]["pron"] = {"het": het, "fin": fin, "changed_lines": changed_lines(lyrics, sung)}
    if pron.get("het") and clean_het(pron["het"]) == DEFAULT_HET and str(pron["het"]).strip().lower() != DEFAULT_HET:
        job.result["meta"]["pron"]["het_requested"] = str(pron["het"])[:20]  # valeur refusée : défaut utilisé
    if sung != lyrics:
        job.result["meta"]["lyrics_sung"] = sung
        log("Graphie chantée :", job.result["meta"]["pron"])

    # Hébreu sans niqqud pour ACE-Step : le tokenizer Qwen3 découpe les points-voyelles en octets (sans effet ailleurs).
    params = GenerationParams(caption=cap, lyrics=strip_niqqud(sung), vocal_language=language,
                              duration=target, bpm=bpm, keyscale=keyscale, inference_steps=8, shift=3.0,
                              thinking=True, seed=int(p.get("seed", -1)))
    config = GenerationConfig(batch_size=n, audio_format="wav", use_random_seed=int(p.get("seed", -1)) < 0)
    gen_dir = os.path.join(TMP, "gen")
    job.start("generation_musique")
    res = generate_music(dit, llm, params, config, save_dir=gen_dir)
    job.stop("generation_musique")
    if not res.success or not res.audios:
        raise RuntimeError(f"generate_music : {res.error or res.status_message}")
    job.result["meta"]["vram_pic_go"] = peak_vram_gb()
    # Langue que le LM d'ACE-Step a devinée d'après les paroles (il ne reçoit pas celle de Vocalia) : à surveiller
    # pour les chansons mélangées ou en hébreu. Le DiT, lui, reçoit bien vocal_language.
    lm_meta = (getattr(res, "extra_outputs", None) or {}).get("lm_metadata") or {}
    if isinstance(lm_meta, dict) and lm_meta.get("language"):
        job.result["meta"]["lm_language"] = lm_meta.get("language")
        log("Langue devinée par le LM d'ACE-Step :", lm_meta.get("language"), "| demandée :", language)

    job.start("controles")
    tr = Transcriber(device="cuda:1" if _gpus() > 1 else "cuda:0")
    job.result["meta"]["whisper_source"] = tr.source
    reports = []
    for a in res.audios:
        r = full_report(a["path"], lyrics, tr, language=language, mix=mix, phrases=phrases)
        r["seed"] = (a.get("params") or {}).get("seed")
        reports.append(r)
        log("Contrôle :", r["verdict"], r.get("intelligibility"), r["signal"])
    job.stop("controles")

    best = max(range(len(reports)), key=lambda i: (reports[i]["verdict"]["pass"],
                                                   (reports[i].get("intelligibility") or {}).get("recall") or 0))
    job.start("paroles_synchro")
    # Vers numérotés sur le texte que voit la mère (song.lyrics = p["lyrics"]), pas sur sa version normalisée.
    display = p.get("lyrics") if isinstance(p.get("lyrics"), str) and p.get("lyrics").strip() else lyrics
    timing, sync = sync_lyrics(tr, res.audios[best]["path"], display, language,
                               sung=to_singing(display, language, mix, het=het, fin=fin, phrases=phrases))
    job.stop("paroles_synchro")
    job.start("encodage_mp3")
    out = os.path.join(WORK, "chanson.mp3")
    encode_mp3(res.audios[best]["path"], out)
    if p.get("keep_candidates"):
        for i, a in enumerate(res.audios):
            if i != best:
                encode_mp3(a["path"], os.path.join(WORK, f"candidat_{i}.mp3"))
    job.stop("encodage_mp3")

    job.result["outputs"] = {"audio": "chanson.mp3", "size_bytes": os.path.getsize(out)}
    job.result["qa"] = {"candidates": reports, "chosen": best, "lyrics_sync": sync}
    job.result["meta"].update({
        "title": p.get("title") or _title_from_lyrics(lyrics), "lyrics": lyrics, "caption": cap,
        "bpm": bpm, "keyscale": keyscale, "duration_target_s": target,
        "duration_s": reports[best]["signal"]["duration_s"], "lyrics_timing": timing,
    })
    shutil.rmtree(gen_dir, ignore_errors=True)


def sync_lyrics(tr, path, lyrics, language="fr", sung=None):
    """Paroles synchronisées d'une chanson générée : (lyrics_timing du contrat ou None, détails pour qa).
    Jamais d'exception : en cas de problème, None (le site garde alors les paroles fixes)."""
    import time
    t0 = time.time()
    try:
        x = tr.load(path)
        words = lyricsync.transcribe_words(tr, x, language)
        timing, det = lyricsync.align_lyrics(lyrics, words, duration=len(x) / 16000, language=language, sung=sung)
    except Exception as e:  # la synchro est un plus : elle ne doit jamais faire échouer la chanson
        log("Paroles synchronisées impossibles :", repr(e)[:500])
        timing, det = None, {"error": f"{type(e).__name__}: {e}"[:300]}
    det["seconds"] = round(time.time() - t0, 1)
    log("Paroles synchronisées :", "oui" if timing else "non", det)
    return timing, det


def _gpus():
    try:
        import torch
        return torch.cuda.device_count()
    except Exception:
        return 0
