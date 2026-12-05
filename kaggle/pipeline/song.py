"""Job « chanson » : paroles (si absentes) puis musique avec ACE-Step 1.5, contrôles, MP3."""
import os
import shutil

from . import acestep_env, styles
from .audio_qa import Transcriber, encode_mp3, full_report
from .common import TMP, WORK, find_input_dir, gpu_report, log, peak_vram_gb
from .lyricsmetrics import normalize_tags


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

    lyrics = normalize_tags((p.get("lyrics") or "").strip())
    cap = p.get("caption") or ""
    bpm, keyscale = p.get("bpm"), p.get("keyscale") or ""
    if not lyrics:
        job.start("paroles_lm_acestep")
        q = styles.query(p.get("description", ""), p.get("style"), p.get("voice"), p.get("duration", "standard"))
        s = create_sample(llm, query=q, instrumental=False, vocal_language=p.get("language", "fr"), temperature=0.85)
        if not s.success:
            raise RuntimeError(f"create_sample : {s.error}")
        lyrics = s.lyrics
        bpm, keyscale = bpm or s.bpm, keyscale or (s.keyscale or "")
        job.result["meta"]["lm_caption"] = s.caption
        if not cap:
            style_cap = styles.caption(p.get("style"), p.get("voice"), language=p.get("language", "fr"))
            cap = (style_cap + ". " + s.caption) if p.get("style") or p.get("voice") else s.caption
        job.stop("paroles_lm_acestep")
    if not cap:
        cap = styles.caption(p.get("style"), p.get("voice"), language=p.get("language", "fr"))
    cap = cap[:512]

    params = GenerationParams(caption=cap, lyrics=lyrics, vocal_language=p.get("language", "fr"),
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

    job.start("controles")
    tr = Transcriber(device="cuda:1" if _gpus() > 1 else "cuda:0")
    reports = []
    for a in res.audios:
        r = full_report(a["path"], lyrics, tr)
        r["seed"] = (a.get("params") or {}).get("seed")
        reports.append(r)
        log("Contrôle :", r["verdict"], r.get("intelligibility"), r["signal"])
    job.stop("controles")

    best = max(range(len(reports)), key=lambda i: (reports[i]["verdict"]["pass"],
                                                   (reports[i].get("intelligibility") or {}).get("recall") or 0))
    job.start("encodage_mp3")
    out = os.path.join(WORK, "chanson.mp3")
    encode_mp3(res.audios[best]["path"], out)
    if p.get("keep_candidates"):
        for i, a in enumerate(res.audios):
            if i != best:
                encode_mp3(a["path"], os.path.join(WORK, f"candidat_{i}.mp3"))
    job.stop("encodage_mp3")

    job.result["outputs"] = {"audio": "chanson.mp3", "size_bytes": os.path.getsize(out)}
    job.result["qa"] = {"candidates": reports, "chosen": best}
    job.result["meta"].update({
        "title": p.get("title") or _title_from_lyrics(lyrics), "lyrics": lyrics, "caption": cap,
        "bpm": bpm, "keyscale": keyscale, "duration_target_s": target,
        "duration_s": reports[best]["signal"]["duration_s"],
    })
    shutil.rmtree(gen_dir, ignore_errors=True)


def _gpus():
    try:
        import torch
        return torch.cuda.device_count()
    except Exception:
        return 0
