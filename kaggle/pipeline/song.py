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
dans lyricsync.py), ou None si l'alignement est douteux. Une erreur ici ne fait jamais échouer la chanson.

Candidates (generate) : la garde de VRAM d'ACE-Step réduirait le lot APRÈS que le LM a produit les codes de toutes
les candidates (une seule chanson de 180 s tient sur la T4 du DiT en float32). Le lot sûr k est donc calculé avant le
LM, et les n candidates sont générées en appels de taille <= k, avec des graines distinctes (meta.batches),
reproductibles à découpage identique (acestep_env.candidate_seeds). Chaque appel refait la phase 1 du LM (CoT) :
langue devinée, bpm et tonalité s'ils manquent, légende réécrite ; meta.lm_language est donc lu sur la candidate
retenue. En cas d'échec, meta.nan_first donne le premier sous-module non fini vu par la sonde d'acestep_env.

Avancement (params.progress_url, lien signé du Worker ; common.Progress) : au début de la musique de chaque candidate
(étape « musique », done = numéro de la candidate à partir de 1, total = nombre maximal prévu), des contrôles de chaque
candidate (« controles », mêmes nombres ; sur GPU, un message pour tout le lot), des paroles synchronisées (« synchro »)
et de l'encodage MP3 (« encodage »). Rien d'autre : ni paroles ni description. Le Worker en tire l'étape affichée et le
reste annoncé (une seconde candidate n'est annoncée que si elle commence vraiment). Chacun de ces débuts est un point de
contrôle : si le Worker a répondu {"stop": true} (chanson supprimée), le job s'arrête là (common.Stopped, result.stopped
= l'étape qui n'a pas commencé), au lieu de laisser tourner la session pour rien. Une erreur réseau n'a aucun effet
(l'envoi est refait en fond ; un Worker qui ne répond plus n'est pas attendu).
La musique d'une candidate (jusqu'à ~55 min sur CPU) ne s'interrompt pas : l'arrêt vient au début des contrôles."""
import gc
import os
import shutil
import sys

from . import acestep_env, lyricsync, styles
from .audio_qa import Transcriber, encode_mp3, full_report
from .common import TMP, WORK, Progress, gpu_report, log, peak_vram_gb, post_json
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
    prog = Progress(job.params.get("progress_url"), post=post_json)
    try:
        make(job, prog)
    finally:
        prog.close()  # derniers messages envoyés (quelques secondes au plus), même après une erreur


def make(job, prog):
    """La chanson ; prog : avancement envoyé au Worker (common.Progress), points de contrôle de l'arrêt."""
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
    device = "cuda" if _gpus() else "cpu"
    if device == "cpu":
        job.result["meta"]["cpu"] = cpu_setup()
    lm = "acestep-5Hz-lm-1.7B"
    if p.get("lm_model"):  # banc d'essai seulement (le Worker ne l'envoie pas) : autre LM d'ACE-Step
        lm = acestep_env.extra_lm(p["lm_model"])
        job.result["meta"]["lm_model"] = lm
    dit, llm = acestep_env.load(lm=lm, device=device)
    if device == "cpu" and p.get("lm_quant") == "int8":  # banc d'essai seulement (le Worker ne l'envoie pas)
        job.result["meta"]["cpu"]["lm_quant"] = acestep_env.quantize_lm(llm)
    job.stop("chargement_modeles")
    log(gpu_report() if device == "cuda" else f"Sans GPU : DiT, LM et Whisper sur CPU ({job.result['meta']['cpu']})")

    from acestep.inference import create_sample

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
    kw = dict(caption=cap, lyrics=strip_niqqud(sung), vocal_language=language, duration=target, bpm=bpm,
              keyscale=keyscale, inference_steps=8, shift=3.0, thinking=p.get("thinking") is not False)
    # thinking=False (banc d'essai seulement) : le LM ne fait que la phase 1 (métadonnées), pas les codes audio ; le
    # DiT compose seul à partir de la légende et des paroles. Plus rapide, qualité à juger à l'écoute.
    gen_dir = os.path.join(TMP, "gen")
    tr = None

    def whisper():
        # Chargé à la demande : au premier contrôle, puis de nouveau après drop_whisper (CPU).
        nonlocal tr
        if tr is None:
            tr = Transcriber(device=("cuda:1" if _gpus() > 1 else "cuda:0") if device == "cuda" else "cpu")
            job.result["meta"]["whisper_source"] = tr.source
        return tr

    def check(a):
        r = full_report(a["path"], lyrics, whisper(), language=language, mix=mix, phrases=phrases)
        r["seed"] = (a.get("params") or {}).get("seed")
        r["lm_language"] = _lm_language(a)
        log("Contrôle :", r["verdict"], r.get("intelligibility"), r["signal"])
        return r

    def drop_whisper():
        # Sur CPU, avant une nouvelle candidate : Whisper (~3 Go en float32) n'attend pas à côté du DiT et du LM ; il
        # est rechargé pour contrôler la suivante (quelques dizaines de secondes, seulement si la première a échoué).
        nonlocal tr
        tr = None
        gc.collect()

    if device == "cpu" and n > 1:
        audios, reports = generate_until_pass(job, dit, llm, kw, n, target, int(p.get("seed", -1)), gen_dir, check,
                                              before_next=drop_whisper, stop_on_pass=not p.get("all_candidates"),
                                              begin=prog.begin)
    else:
        prog.begin("musique", 1, n)  # un message pour tout le lot (GPU) ou la seule candidate
        job.start("generation_musique")
        try:
            audios = generate(job, dit, llm, kw, n, target, int(p.get("seed", -1)), gen_dir)
        finally:
            job.stop("generation_musique")
        # Go (1e9), comme les autres jobs ; le GPU du DiT est corrigé des remises à zéro du pic faites à chaque appel.
        job.result["meta"]["vram_pic_go"] = acestep_env.merge_peak_go(peak_vram_gb(), dit)
        prog.begin("controles", 1, n)
        job.start("controles")
        reports = [check(a) for a in audios]
        job.stop("controles")

    best = max(range(len(reports)), key=lambda i: (reports[i]["verdict"]["pass"],
                                                   (reports[i].get("intelligibility") or {}).get("recall") or 0))
    # Langue que le LM d'ACE-Step a devinée d'après les paroles (il ne reçoit pas celle de Vocalia) pour la chanson
    # livrée : à surveiller pour les chansons mélangées ou en hébreu. Le DiT, lui, reçoit bien vocal_language.
    if reports[best]["lm_language"]:
        job.result["meta"]["lm_language"] = reports[best]["lm_language"]
        log("Langue devinée par le LM d'ACE-Step :", reports[best]["lm_language"], "| demandée :", language)
    if device == "cpu":
        # Musique faite (plus de candidate à générer) : ACE-Step libéré avant les paroles synchronisées, sinon la
        # session CPU manque de mémoire vive (tuée le 2026-12-06). Sur GPU, Whisper a son propre GPU : rien à faire.
        job.result["meta"]["cpu"]["ram_pic_gio_musique"] = ram_peak_gib()
        job.result["meta"]["cpu"]["liberes"] = acestep_env.release(dit, llm)
        job.save()  # si la session est tuée pendant la suite, ces mesures restent dans result.json (diagnostic)
    prog.begin("synchro")
    job.start("paroles_synchro")
    try:
        # Whisper a pu être libéré (drop_whisper) avant une seconde candidate qui n'a pas pu se faire : rechargé ici.
        tr_sync, sync_err = whisper(), None
    except Exception as e:  # la synchro est un plus : sans Whisper, paroles fixes, et la vraie cause dans qa
        log("Whisper indisponible pour les paroles synchronisées :", repr(e)[:300])
        tr_sync, sync_err = None, f"Whisper indisponible : {type(e).__name__}: {e}"[:300]
    # Vers numérotés sur le texte que voit la mère (song.lyrics = p["lyrics"]), pas sur sa version normalisée.
    display = p.get("lyrics") if isinstance(p.get("lyrics"), str) and p.get("lyrics").strip() else lyrics
    if tr_sync is None:
        timing, sync = None, {"error": sync_err, "seconds": 0.0}
    else:
        timing, sync = sync_lyrics(tr_sync, audios[best]["path"], display, language,
                                   sung=to_singing(display, language, mix, het=het, fin=fin, phrases=phrases))
    job.stop("paroles_synchro")
    if device == "cpu":
        job.result["meta"]["cpu"]["ram_pic_gio"] = ram_peak_gib()  # pic de toute la session (Whisper compris)
    prog.begin("encodage")
    job.start("encodage_mp3")
    out = os.path.join(WORK, "chanson.mp3")
    encode_mp3(audios[best]["path"], out)
    if p.get("keep_candidates"):
        for i, a in enumerate(audios):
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


def generate(job, dit, llm, kw, n, duration_s, seed=-1, save_dir=None, api=None):
    """n candidates sans que la garde de VRAM d'ACE-Step en jette après coup : lot sûr k calculé avant le LM (même
    formule et même mémoire libre que la garde), appels successifs de taille <= k, graines distinctes, reproductibles
    à découpage identique (acestep_env.candidate_seeds). kw : paramètres de GenerationParams sans la graine. Écrit
    meta.batches (n, k, calls, détail par appel : mémoire en Gio, temps par phase d'ACE-Step) et meta.nan_first en cas
    d'échec, ou si un appel a échoué ou rendu un audio non fini. Renvoie les audios d'ACE-Step."""
    meta = job.result["meta"]
    guard = acestep_env.batch_guard(dit, duration_s)
    seeds = acestep_env.candidate_seeds(n, seed)
    try:
        audios, batches = acestep_env.generate_candidates(dit, llm, kw, seeds, save_dir, guard=guard, api=api)
    except acestep_env.GenerationFailed as e:
        meta["batches"] = e.batches
        meta["nan_first"] = e.nan_first
        raise
    meta["batches"] = batches
    if any(d.get("error") or d.get("nonfinite") or d.get("nan_first") for d in batches["detail"]):
        meta["nan_first"] = batches.get("nan_first", [])
    return audios


def generate_until_pass(job, dit, llm, kw, n, duration_s, seed, save_dir, check, before_next=None, stop_on_pass=True,
                        begin=None):
    """Sans GPU (D21) : les n candidates une par une, chacune contrôlée (check) dès qu'elle est prête ; on s'arrête à
    la première qui passe les contrôles. Sur CPU, une candidate coûte ~20 min pour 1 min de musique (LM, diffusion
    et décodage proportionnels au nombre de candidates, mesuré) : la suivante ne sert que si la précédente échoue.
    Mêmes graines que generate() (candidate_seeds), une par appel. Si un appel échoue alors qu'une candidate est déjà
    prête, on la garde (comme generate_candidates). Renvoie (audios, reports) ; meta.batches cumule les appels
    (detail, seeds, calls) avec sequential = True ; timings generation_musique et controles = sommes des passages.
    before_next : appelé avant chaque candidate après la première (libérer de la mémoire).
    stop_on_pass=False (banc d'essai, params.all_candidates) : les n candidates sont faites quoi qu'il arrive.
    begin(step, done, total) : avancement (common.Progress.begin) au début de la musique et des contrôles de chaque
    candidate, numérotée à partir de 1 ; peut lever common.Stopped (chanson supprimée) : aucune candidate de plus."""
    meta, timings = job.result["meta"], job.result["timings"]
    seeds = acestep_env.candidate_seeds(n, seed)
    audios, reports, details, spent = [], [], [], {"generation_musique": 0.0, "controles": 0.0}
    failed = None
    try:
        for i, s in enumerate(seeds):
            if begin:
                begin("musique", i + 1, n)  # point de contrôle : avant de libérer quoi que ce soit
            if i and before_next:
                before_next()
            job.start("generation_musique")
            meta.pop("batches", None)  # journal de cet appel seulement (ajouté à details ci-dessous)
            try:
                got = generate(job, dit, llm, kw, 1, duration_s, s, save_dir)
            except acestep_env.GenerationFailed as e:
                if not audios:
                    raise
                failed = f"{type(e).__name__}: {e}"[:300]
                log("Candidate suivante impossible, on garde la précédente :", failed)
                break
            finally:
                spent["generation_musique"] += job.stop("generation_musique")
                details += (meta.get("batches") or {}).get("detail") or []
            if begin:
                begin("controles", i + 1, n)
            job.start("controles")
            try:
                for a in got:
                    reports.append(check(a))
                    audios.append(a)
            finally:
                spent["controles"] += job.stop("controles")
            if stop_on_pass and any(r["verdict"]["pass"] for r in reports):
                break
    finally:
        meta["batches"] = {**(meta.get("batches") or {}), "n": n, "calls": len(details), "planned_calls": n,
                           "seeds": [x for d in details for x in d.get("seeds", [])], "detail": details,
                           "sequential": True}
        if failed:
            meta["batches"]["stopped"] = failed
        timings.update({k: round(v, 1) for k, v in spent.items() if k in timings})
        job.save()  # le dernier save (fin des contrôles) précède ce cumul
    return audios, reports


def _lm_language(audio):
    """Langue devinée par la phase 1 du LM d'ACE-Step pour l'appel qui a produit cette candidate, ou None."""
    meta = audio.get("lm_metadata") if isinstance(audio, dict) else None
    return (meta.get("language") or None) if isinstance(meta, dict) else None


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


# Décodage VAE sur CPU : ACE-Step y prend des fenêtres de 256 trames latentes avec 64 de recouvrement de chaque côté
# (memory_utils._get_auto_decode_chunk_size, vae_decode_chunks) : 128 gardées par fenêtre, soit 1,94 à 1,99 fois le
# calcul utile pour 60 à 240 s (536 s pour 2 candidates d'une minute, banc vocalia-dev-chanson-cpu). Fenêtres de 512 :
# 1,26 à 1,32 fois (environ un tiers de décodage en moins) ; 1024 ne gagnerait que 0,2 de plus pour deux fois la
# mémoire de travail, alors que la session CPU (31 Go) est déjà près de sa limite (session tuée le 2026-12-06).
CPU_VAE_CHUNK = 512
# Délai d'ACE-Step pour la diffusion (ACESTEP_GENERATION_TIMEOUT, lu à l'import de generate_music_execute ; 600 s par
# défaut), prévu pour repérer un GPU bloqué. Sur CPU, la diffusion d'une chanson de 3 min le dépasse : banc
# vocalia-dev-chanson-cpu v3 (2026-12-06), encore en cours après 573 s, puis échec « Music generation timed out ».
# Sur CPU, le seul garde-fou utile est le délai de la session Kaggle (3 h pour une chanson sur CPU, Worker).
CPU_GENERATION_TIMEOUT_S = 3 * 3600


def cpu_setup(threads=None):
    """Session Kaggle sans GPU : calcul en float32 (le bfloat16 est émulé sur ce CPU, ~400 fois plus lent, mesuré) sur
    tous les processeurs (torch n'en prend par défaut que le nombre de cœurs physiques), fenêtres de décodage VAE plus
    grandes (CPU_VAE_CHUNK, sauf ACESTEP_VAE_DECODE_CHUNK_SIZE déjà fixé), délai de diffusion d'ACE-Step relevé
    (CPU_GENERATION_TIMEOUT_S). Renvoie ce qui est utilisé."""
    import torch
    before = torch.get_num_threads()
    n = int(threads or os.environ.get("VOCALIA_CPU_THREADS") or os.cpu_count() or before)
    torch.set_num_threads(n)
    os.environ.setdefault("ACESTEP_VAE_DECODE_CHUNK_SIZE", str(CPU_VAE_CHUNK))
    os.environ["ACESTEP_GENERATION_TIMEOUT"] = str(CPU_GENERATION_TIMEOUT_S)
    # Module déjà importé (lu à l'import) : sa constante est relue à chaque génération, on la remplace aussi.
    gme = sys.modules.get("acestep.core.generation.handler.generate_music_execute")
    if gme is not None:
        gme._DEFAULT_GENERATION_TIMEOUT = CPU_GENERATION_TIMEOUT_S
    return {"threads": torch.get_num_threads(), "threads_default": before, "nproc": os.cpu_count(),
            "vae_chunk": int(os.environ["ACESTEP_VAE_DECODE_CHUNK_SIZE"]),
            "generation_timeout_s": CPU_GENERATION_TIMEOUT_S}


def ram_peak_gib():
    """Pic de mémoire vive du processus (ru_maxrss, en Kio sous Linux), en Gio ; None si illisible."""
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2, 2)
    except Exception:
        return None


def _gpus():
    try:
        import torch
        return torch.cuda.device_count()
    except Exception:
        return 0
