"""Banc d'essai « pron_bench » : quelle graphie fait chanter le son ח [χ] à ACE-Step 1.5 dans une chanson française ?
Et faut-il corriger les fins de mots (nasales, consonnes muettes) ?

Lancé à la main (job {"type": "pron_bench"}, notebook T4 x2 en mode batch, poids du cache vocalia-poids-chanson :
ACE-Step + Whisper), jamais par le site. ACE-Step est chargé une fois ; mêmes graines, même légende (pas de
réécriture par le LM), même tempo et même tonalité pour toutes les variantes : seules les paroles chantées changent.

Plan (par défaut, 18 générations de 48 s) :
- bras A, graphie du ח (fins « standard ») : « 'h » (témoin : lu « Anouka »), « kh », « r », « ch », « ח » (expression
  entière en alphabet hébreu), x 2 graines ;
- bras B, fins de mots (graphie DEFAULT_HET) : « aucune » et « toutes » (« standard » = la variante DEFAULT_HET du
  bras A), x 2 graines ;
- contrôles positifs (la mesure sait-elle reconnaître un vrai ח chanté ?) : la même chanson entièrement en hébreu
  (alphabet hébreu, vocal_language "he") et en hébreu romanisé à l'israélienne (« Chanuka », ch = [χ], comme
  l'exemple 14 d'ACE-Step), x 2 graines.

Mesures (Whisper large-v3-turbo, déjà chargé pour les contrôles) :
- mots horodatés de toute la chanson (lyricsync.transcribe_words : sert aussi à mesurer le temps et la qualité des
  paroles synchronisées sur de vrais chants d'ACE-Step) ; chaque mot cible est situé par alignement sur sa graphie
  d'affichage ET sa graphie chantée ;
- décodage forcé sur l'extrait du mot : log p(candidat | audio) pour ח/ר/ק/א/ה en hébreu (חנוכה, רנוכה, קנוכה...)
  et en français (Khanouka, Ranouka, Kanouka...) ; transcription libre de l'extrait en hébreu et en français ;
- métrique principale : delta APPARIÉ de log p(ח) - log Σ p(autres), variante moins témoin « 'h », même graine, même
  vers, même mot, même occurrence, avec IC95 par bootstrap (validé en local sur de la parole synthétique : la
  calibration par « audio neutre » est infirmée, et Whisper confond [k] et ח, d'où delta_vs_k et l'écoute).

Sorties (privées, dans la sortie du notebook, jamais dans le dépôt) : pron_bench/*.mp3, pron_bench/extraits/*.wav,
pron_bench/ecoute.csv (avec les variantes), pron_bench/ecoute_aveugle.csv + aveugle/*.wav (ordre mélangé, variantes
cachées ; la clé est dans aveugle_cle.csv) et result.json (meta.pron_bench). verdict() ne fait qu'une proposition
(a_confirmer_a_l_oreille) : la décision et sa justification sont dans docs/DECISIONS.md (D18, « kh » choisi le
2026-12-06 : comparaison appariée avec « r »), les mesures dans docs/RESULTS.md. Paroles de test génériques : rien de personnel.

Paramètres (tous facultatifs) : variants (graphies du ח), fins, seeds ([11, 23]), duration (48), bpm (100),
keyscale ("G major"), positive_control (true), thinking (true : comme en production), cot_caption (false : légende
figée), words_batch_sizes ([1] ; [1, 2] mesure aussi le lot de 2 sur la première chanson)."""
import csv
import math
import os
import random
import re
import shutil
import time

from . import acestep_env, lyricsync, styles
from .audio_qa import Transcriber, encode_mp3
from .common import TMP, WORK, gpu_report, log, peak_vram_gb
from .pronounce import DEFAULT_HET, clean_fin, clean_het, to_singing
from .textnorm import compare, fold, strip_niqqud

LYRICS = """[Verse]
Ce soir c'est 'Hanouka, on allume les bougies
Toute la famille chante, la maison s'illumine
On lève nos verres et on dit lé'haïm
Chabbat chalom à tous, et Mazal tov aussi

[Chorus]
'Hag saméa'h, 'hag saméa'h, la lumière danse
'Hanouka, 'Hanouka, huit soirs d'espérance
Baroukh haba, la joie, sim'ha dans nos cœurs
De Pourim à Pessa'h, Siman tov, kol hakavod"""

# Contrôle positif : même thème, chanson ENTIÈREMENT en hébreu (vocal_language "he").
LYRICS_HE = """[Verse]
הערב חנוכה, מדליקים נרות
כל המשפחה שרה, הבית מלא אור
מרימים כוסות ואומרים לחיים
חג שמח לכולם, מזל טוב לכולם

[Chorus]
חנוכה, חנוכה, שמונה לילות של אור
ברוך הבא, שמחה בלב
מפורים עד פסח, סימן טוב"""

# Second contrôle positif : hébreu romanisé à l'israélienne (ch = [χ]), comme les données d'exemple d'ACE-Step.
LYRICS_HE_LATIN = """[Verse]
Ha'erev Chanuka, madlikim nerot
Kol hamishpacha shara, habayit male or
Merimim kosot ve'omrim lechayim
Chag sameach lekulam, mazal tov lekulam

[Chorus]
Chanuka, Chanuka, shmona leilot shel or
Baruch haba, simcha balev
MiPurim ad Pesach, siman tov"""

# Classes de la consonne étudiée : ח = [χ] (but), ר = [ʁ], ק = [k], א = rien, ה = [h].
_HANOUKA = ({"ח": "חנוכה", "ר": "רנוכה", "ק": "קנוכה", "א": "אנוכה", "ה": "הנוכה"},
            {"ח": "Khanouka", "ר": "Ranouka", "ק": "Kanouka", "א": "Anouka", "ה": "Hanouka"})
_LEHAIM = ({"ח": "לחיים", "ר": "לריים", "ק": "לקיים", "א": "לאיים", "ה": "להיים"},
           {"ח": "lékhaïm", "ר": "léraïm", "ק": "lékaïm", "א": "léaïm", "ה": "léhaïm"})
_HAG_I = ({"ח": "חג שמח", "ר": "רג שמח", "ק": "קג שמח", "א": "אג שמח"},
          {"ח": "Khag saméakh", "ר": "Rag saméakh", "ק": "Kag saméakh", "א": "Ag saméakh"})
_HAG_F = ({"ח": "חג שמח", "ר": "חג שמר", "ק": "חג שמק", "א": "חג שמא"},
          {"ח": "Khag saméakh", "ר": "Khag saméar", "ק": "Khag saméak", "א": "Khag saméa"})
_BAROUKH = ({"ח": "ברוך הבא", "ר": "ברור הבא", "ק": "ברוק הבא", "א": "ברו הבא"},
            {"ח": "Baroukh haba", "ר": "Barour haba", "ק": "Barouk haba", "א": "Barou haba"})
_SIMHA = ({"ח": "שמחה", "ר": "שמרה", "ק": "שמקה", "א": "שמאה"},
          {"ח": "simkha", "ר": "simra", "ק": "simka", "א": "sima"})
_PESSAH = ({"ח": "פסח", "ר": "פסר", "ק": "פסק", "א": "פסה"},
           {"ח": "Pessakh", "ר": "Pessar", "ק": "Pessak", "א": "Pessa"})

# Mots cibles : (n° de vers selon le contrat lyrics_timing, mot ou expression tel qu'écrit, position du [χ],
# candidats hébreux, candidats français). Deux entrées identiques = deux occurrences dans le vers.
U = [(0, "'Hanouka", "initial", *_HANOUKA), (2, "lé'haïm", "medial", *_LEHAIM),
     (4, "'Hag saméa'h", "initial", *_HAG_I), (4, "'Hag saméa'h", "final", *_HAG_F),
     (5, "'Hanouka", "initial", *_HANOUKA), (5, "'Hanouka", "initial", *_HANOUKA),
     (6, "Baroukh haba", "final", *_BAROUKH), (6, "sim'ha", "medial", *_SIMHA), (7, "Pessa'h", "final", *_PESSAH)]
U_HE = [(0, "חנוכה", "initial", *_HANOUKA), (2, "לחיים", "medial", *_LEHAIM), (3, "חג שמח", "initial", *_HAG_I),
        (3, "חג שמח", "final", *_HAG_F), (4, "חנוכה", "initial", *_HANOUKA), (4, "חנוכה", "initial", *_HANOUKA),
        (5, "ברוך הבא", "final", *_BAROUKH), (5, "שמחה", "medial", *_SIMHA), (6, "פסח", "final", *_PESSAH)]
U_HE_LATIN = [(0, "Chanuka", "initial", *_HANOUKA), (2, "lechayim", "medial", *_LEHAIM),
              (3, "Chag sameach", "initial", *_HAG_I), (3, "Chag sameach", "final", *_HAG_F),
              (4, "Chanuka", "initial", *_HANOUKA), (4, "Chanuka", "initial", *_HANOUKA),
              (5, "Baruch haba", "final", *_BAROUKH), (5, "simcha", "medial", *_SIMHA), (6, "Pesach", "final", *_PESSAH)]
# Bras B (fins de mots) : écoute et transcription libre seulement (aucun score fiable).
U_FIN = [(3, "Chabbat chalom"), (7, "Pourim"), (7, "Siman tov"), (2, "lé'haïm"), (7, "kol hakavod")]

VARIANTS = ["'h", "kh", "r", "ch", "ח"]
FINS = ["aucune", "toutes"]
SEEDS = [11, 23]
CONTROL = "het_'h"
CLASSES = ("ח", "ר", "ק", "א", "ה")


# ---------------------------------------------------------------- Whisper : décodage forcé et transcription libre
class Scorer:
    """Décodage forcé avec le Whisper du Transcriber (aucun second chargement)."""

    def __init__(self, tr):
        import torch
        self.torch = torch
        self.model, self.tok, self.fe = tr.pipe.model, tr.pipe.tokenizer, tr.pipe.feature_extractor
        self.device, self.dtype = self.model.device, self.model.dtype

    def _feats(self, x):
        f = self.fe(x, sampling_rate=16000, return_tensors="pt").input_features
        return f.to(self.device, dtype=self.dtype)

    def encode(self, x):
        with self.torch.inference_mode():
            return self.model.get_encoder()(self._feats(x)).last_hidden_state

    def logp(self, enc, lang, cands):
        """log p(candidat | audio) : somme des log-probabilités des jetons du candidat et de <|endoftext|>, décodeur
        forcé avec <|startoftranscript|><|lang|><|transcribe|><|notimestamps|>."""
        torch, tok = self.torch, self.tok
        pre = [tok.convert_tokens_to_ids(t) for t in ("<|startoftranscript|>", f"<|{lang}|>", "<|transcribe|>",
                                                      "<|notimestamps|>")]
        seqs = [pre + tok(" " + c, add_special_tokens=False).input_ids + [tok.eos_token_id] for c in cands]
        L = max(map(len, seqs))
        dec = torch.tensor([s[:-1] + [tok.eos_token_id] * (L - len(s)) for s in seqs], device=self.device)
        with torch.inference_mode():
            out = self.model(encoder_outputs=(enc.expand(len(seqs), -1, -1),), decoder_input_ids=dec)
            lp = out.logits.float().log_softmax(-1)
        res = {}
        for b, s in enumerate(seqs):
            pos = torch.arange(len(pre) - 1, len(s) - 1, device=self.device)
            tgt = torch.tensor(s[len(pre):], device=self.device)
            res[cands[b]] = float(lp[b, pos, tgt].sum())
        return res

    def scores(self, enc, lang, by_class):
        """{"p": probabilités brutes normalisées sur les candidats, "logit_het": log p(ח) - log Σ p(autres), "logp"}."""
        cands = list(dict.fromkeys(by_class.values()))
        raw = self.logp(enc, lang, cands)
        m = max(raw.values())
        z = sum(math.exp(v - m) for v in raw.values())
        p = {cl: math.exp(raw[c] - m) / z for cl, c in by_class.items()}
        others = [raw[c] for cl, c in by_class.items() if cl != "ח"]
        mo = max(others)
        lse = mo + math.log(sum(math.exp(v - mo) for v in others))
        return {"p": {k: round(v, 4) for k, v in p.items()}, "logit_het": round(raw[by_class["ח"]] - lse, 3),
                "logp": {cl: round(raw[c], 3) for cl, c in by_class.items()}}

    def transcribe(self, x, lang, max_new_tokens=24):
        with self.torch.inference_mode():
            ids = self.model.generate(input_features=self._feats(x), language=lang, task="transcribe",
                                      max_new_tokens=max_new_tokens)
        return self.tok.decode(ids[0], skip_special_tokens=True).strip()


# ---------------------------------------------------------------- situer les mots cibles
def _key(w):
    return re.sub(r"[^a-zא-ת]", "", fold(w))


def window(line_words, word, nth=0, before=0.30, after=0.15, max_len=2.2):
    """Fenêtre [t0, t1] autour d'un mot (ou d'une expression) d'un vers : horodatage du mot si Whisper l'a reconnu,
    sinon entre la fin du mot reconnu précédent et le début du suivant. None si introuvable."""
    toks = [w for w, _, _ in line_words]
    parts = word.split()
    idx = [i for i, w in enumerate(toks) if _key(w) == _key(parts[0])]
    if len(idx) <= nth:
        return None
    i = idx[nth]
    j = min(i + len(parts) - 1, len(toks) - 1)
    t0, t1 = line_words[i][1], line_words[j][2]
    if t0 is None:
        prev = [e for _, _, e in line_words[:i] if e is not None]
        t0 = prev[-1] if prev else None
    if t1 is None:
        nxt = [s for _, s, _ in line_words[j + 1:] if s is not None]
        t1 = nxt[0] if nxt else None
    if t0 is None and t1 is not None:
        t0 = t1 - 0.9
    if t1 is None and t0 is not None:
        t1 = t0 + 0.9
    if t0 is None or t1 <= t0:
        return None
    t0, t1 = t0 - before, t1 + after
    if t1 - t0 > max_len:
        mid = (t0 + t1) / 2
        t0, t1 = mid - max_len / 2, mid + max_len / 2
    return max(0.0, t0), t1


# ---------------------------------------------------------------- génération
def _generate(dit, llm, lyrics, language, seeds, p, cap, out_dir, tag, meta=None):
    # Comme song.py : lots que la garde de VRAM d'ACE-Step laisse passer, sonde NaN remise à zéro à chaque génération,
    # audio vérifié fini (acestep_env.generate_candidates) ; en cas d'échec, meta["nan_first"]. Générateur de torch semé
    # à chaque appel (acestep_env.seed_torch) : bpm, tonalité, mesure et durée étant fournis, la phase 1 du LM est
    # sautée, et une graine donne les mêmes tirages du LM d'une variante à l'autre, que le lot sûr k vaille 1 ou 2.
    duration = float(p.get("duration", 48))
    kw = dict(caption=cap, lyrics=strip_niqqud(lyrics), vocal_language=language, duration=duration,
              bpm=int(p.get("bpm", 100)), keyscale=p.get("keyscale", "G major"), timesignature="4", inference_steps=8,
              shift=3.0, thinking=bool(p.get("thinking", True)), use_cot_caption=bool(p.get("cot_caption", False)))
    t0 = time.time()
    try:
        audios, batches = acestep_env.generate_candidates(dit, llm, kw, seeds, os.path.join(TMP, "pron", _safe(tag)),
                                                          guard=acestep_env.batch_guard(dit, duration))
    except acestep_env.GenerationFailed as e:
        if meta is not None:
            meta["nan_first"] = e.nan_first
        raise RuntimeError(f"generate_music ({tag}) : {str(e).removeprefix('generate_music : ')}") from e
    dt = round(time.time() - t0, 1)  # les graines ensemble, pour docs/RESULTS.md
    gens = []
    for k, a in enumerate(audios):
        lm = a.get("lm_metadata") or {}
        seed = (a.get("params") or {}).get("seed", seeds[min(k, len(seeds) - 1)])
        mp3 = os.path.join(out_dir, f"{_safe(tag)}_s{seed}.mp3")
        encode_mp3(a["path"], mp3)
        gens.append({"tag": tag, "seed": seed, "wav": a["path"], "mp3": os.path.relpath(mp3, WORK), "gen_s": dt,
                     "gen_calls": batches["calls"],
                     "lm_language": lm.get("language") if isinstance(lm, dict) else None})
    return gens


def _safe(tag):
    return {"het_'h": "het_apos-h", "het_ח": "het_hebreu"}.get(tag, re.sub(r"[^A-Za-z0-9_-]", "_", tag))


def plan_of(p):
    """Variantes à générer : [(tag, paroles chantées, langue, mots cibles, graphie d'affichage)]."""
    variants = [clean_het(v) for v in (p.get("variants") or VARIANTS)]
    fins = [clean_fin(f) for f in (p.get("fins") if p.get("fins") is not None else FINS)]
    out, seen = [], set()
    for v in dict.fromkeys(variants):
        sung = to_singing(LYRICS, "fr", "he", het=v, fin="standard")
        out.append((f"het_{v}", sung, "fr", U, LYRICS))
        seen.add(sung)
    for f in dict.fromkeys(fins):
        sung = to_singing(LYRICS, "fr", "he", het=DEFAULT_HET, fin=f)
        if sung not in seen:  # « standard » avec DEFAULT_HET : déjà dans le bras A
            out.append((f"fin_{f}", sung, "fr", [], LYRICS))
            seen.add(sung)
    if p.get("positive_control", True):
        out.append(("controle_he", LYRICS_HE, "he", U_HE, LYRICS_HE))
        out.append(("controle_he_latin", LYRICS_HE_LATIN, "he", U_HE_LATIN, LYRICS_HE_LATIN))
    return out


def run(job):
    import soundfile as sf
    import torch
    p = job.params
    seeds = [int(s) for s in (p.get("seeds") or SEEDS)]
    out_dir = os.path.join(WORK, "pron_bench")
    os.makedirs(os.path.join(out_dir, "extraits"), exist_ok=True)
    plan = plan_of(p)
    log("Banc pron_bench :", [t for t, *_ in plan], "graines", seeds)

    job.start("installation")
    acestep_env.install()
    _, src = acestep_env.checkpoints()
    job.result["meta"]["weights_source"] = src
    job.stop("installation")
    job.start("chargement_modeles")
    dit, llm = acestep_env.load()  # comme song.py : cuda (= cuda:0) ; Whisper sur l'autre T4
    tr = Transcriber(device="cuda:1" if torch.cuda.device_count() > 1 else "cuda:0")
    job.stop("chargement_modeles")
    job.result["meta"]["whisper_source"] = tr.source
    log(gpu_report())
    scorer = Scorer(tr)
    cap_fr = styles.caption("variete", "femme", language="fr", mix="he")
    cap_he = styles.caption("variete", "femme", language="he")
    batch_sizes = [int(b) for b in (p.get("words_batch_sizes") or [1])]

    gens, rows, listen = [], [], []
    bench = job.result["meta"]["pron_bench"] = {
        "version": 1, "seeds": seeds, "caption": cap_fr, "caption_he": cap_he, "default_het": DEFAULT_HET,
        "lyrics_display": LYRICS, "lyrics_sung": {t: s for t, s, *_ in plan}, "generations": gens, "rows": rows,
    }
    for tag, sung, lang, units, display in plan:
        job.start(f"generation_{_safe(tag)}")
        log("Variante", tag, "|", sung.replace("\n", " / ")[:300])
        new = _generate(dit, llm, sung, lang, seeds, p, cap_he if lang == "he" else cap_fr, out_dir, tag,
                        job.result["meta"])
        job.stop(f"generation_{_safe(tag)}")
        job.start(f"mesures_{_safe(tag)}")
        for g in new:
            _measure(g, tr, scorer, sung, lang, units, display, out_dir, rows, listen, sf,
                     batch_sizes if not gens else [1])
            gens.append({k: v for k, v in g.items() if k != "wav"})
        job.stop(f"mesures_{_safe(tag)}")
        job.result["meta"]["vram_pic_go"] = acestep_env.merge_peak_go(peak_vram_gb(), dit)  # pic du DiT gardé
        job.save()  # résultats partiels : utiles même si le notebook est coupé

    summary = summarize(rows, [t for t, *_ in plan])
    _write_listening(out_dir, listen)
    bench.update({"summary": summary, "verdict": verdict(summary, [t for t, *_ in plan]),
                  "sync": _sync_summary(gens)})
    job.result["outputs"] = {"dossier": "pron_bench", "ecoute": "pron_bench/ecoute.csv",
                             "ecoute_aveugle": "pron_bench/ecoute_aveugle.csv"}
    job.result["meta"]["vram_pic_go"] = acestep_env.merge_peak_go(peak_vram_gb(), dit)
    shutil.rmtree(os.path.join(TMP, "pron"), ignore_errors=True)


def _measure(g, tr, scorer, sung, lang, units, display, out_dir, rows, listen, sf, batch_sizes=(1,)):
    """Mesures d'une génération : mots horodatés, paroles synchronisées, puis chaque mot cible (scores et extraits)."""
    import torch
    x = tr.load(g["wav"])
    dur = len(x) / 16000
    dev = scorer.device
    for bs in batch_sizes:
        if dev.type == "cuda":
            torch.cuda.reset_peak_memory_stats(dev)
        t0 = time.time()
        words = lyricsync.transcribe_words(tr, x, lang, batch_size=bs)
        g.setdefault("words_pass", []).append({
            "batch_size": bs, "seconds": round(time.time() - t0, 2),
            "vram_pic_go": round(torch.cuda.max_memory_allocated(dev) / 1e9, 2) if dev.type == "cuda" else None})
    g["words_s"] = g["words_pass"][-1]["seconds"]
    text = " ".join(w for w, _, _ in words)
    g["transcript"] = re.sub(r"\s+", " ", text).strip()
    g["recall"] = compare(display, g["transcript"], phonetic=(lang == "he")).get("recall")
    timing, det = lyricsync.align_lyrics(display, words, duration=dur, language=lang,
                                         sung=sung if sung != display else None)
    g["sync"] = {k: det.get(k) for k in ("confidence", "cover", "dated", "singable", "sane")}
    g["sync"]["published"] = bool(timing)
    located = lyricsync.locate_words(lyricsync.sung_lines(display), lyricsync.sung_lines(sung), words, dur, lang)
    seen = {}
    for i, (n, word, pos, he_c, fr_c) in enumerate(units):
        # Repère commun pour l'écoute à l'aveugle : le mot affiché de la chanson française (« 'Hanouka » et non
        # « חנוכה » ou « Chanuka », qui trahiraient les contrôles).
        label = U[i][1] if len(units) == len(U) else word
        nth = seen.get((n, word, pos), 0)
        seen[(n, word, pos)] = nth + 1
        w = window(located.get(n, []), word, nth)
        row = {"tag": g["tag"], "seed": g["seed"], "verse": n, "word": word, "position": pos, "nth": nth,
               "found": bool(w)}
        if w:
            seg = x[int(w[0] * 16000):int(w[1] * 16000)]
            enc = scorer.encode(seg)
            he, fr = scorer.scores(enc, "he", he_c), scorer.scores(enc, "fr", fr_c)
            wav = os.path.join(out_dir, "extraits", f"{_safe(g['tag'])}_s{g['seed']}_v{n}_{_key(word)[:12]}_{pos}_{nth}.wav")
            sf.write(wav, seg, 16000)
            row.update({"t0": round(w[0], 2), "t1": round(w[1], 2), "he": he, "fr": fr, "p_het": he["p"]["ח"],
                        "logit_het": he["logit_het"], "logit_het_fr": fr["logit_het"],
                        "het_vs_k": round(he["logp"]["ח"] - he["logp"]["ק"], 3),
                        "best_he": max(he["p"], key=he["p"].get), "best_fr": max(fr["p"], key=fr["p"].get),
                        "libre_he": scorer.transcribe(seg, "he"), "libre_fr": scorer.transcribe(seg, "fr"),
                        "extrait": os.path.relpath(wav, WORK)})
            listen.append({"fichier": row["extrait"], "variante": g["tag"], "graine": g["seed"], "mot": word,
                           "repere": label, "position": pos, "debut_s": row["t0"], "fin_s": row["t1"], "p_het": row["p_het"],
                           "classe_he": row["best_he"], "transcription_he": row["libre_he"],
                           "transcription_fr": row["libre_fr"]})
        rows.append(row)
    if g["tag"].startswith("fin_") or g["tag"] == f"het_{DEFAULT_HET}":
        for n, word in U_FIN:  # bras B : extraits et transcriptions libres, à écouter
            w = window(located.get(n, []), word)
            if not w:
                continue
            seg = x[int(w[0] * 16000):int(w[1] * 16000)]
            wav = os.path.join(out_dir, "extraits", f"{_safe(g['tag'])}_s{g['seed']}_fin_{_key(word)[:12]}.wav")
            sf.write(wav, seg, 16000)
            listen.append({"fichier": os.path.relpath(wav, WORK), "variante": g["tag"], "graine": g["seed"], "mot": word,
                           "repere": word, "position": "fin", "debut_s": round(w[0], 2), "fin_s": round(w[1], 2), "p_het": "",
                           "classe_he": "", "transcription_he": scorer.transcribe(seg, "he"),
                           "transcription_fr": scorer.transcribe(seg, "fr")})


LISTEN_COLS = ["fichier", "variante", "graine", "mot", "repere", "position", "debut_s", "fin_s", "p_het", "classe_he",
               "transcription_he", "transcription_fr"]


def _write_listening(out_dir, listen, seed=0):
    """ecoute.csv (tout, variantes en clair) et écoute à l'aveugle : extraits copiés sous un numéro, ordre mélangé,
    variantes cachées (clé dans aveugle_cle.csv), pour que Jonathan juge à l'oreille sans être influencé."""
    with open(os.path.join(out_dir, "ecoute.csv"), "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=LISTEN_COLS)
        wr.writeheader()
        wr.writerows(listen)
    blind = list(listen)
    random.Random(seed).shuffle(blind)
    os.makedirs(os.path.join(out_dir, "aveugle"), exist_ok=True)
    with open(os.path.join(out_dir, "ecoute_aveugle.csv"), "w", newline="", encoding="utf-8") as f, \
            open(os.path.join(out_dir, "aveugle_cle.csv"), "w", newline="", encoding="utf-8") as k:
        wf, wk = csv.writer(f), csv.writer(k)
        wf.writerow(["fichier", "mot", "question", "note_0_a_5", "commentaire"])
        wk.writerow(["fichier", "variante", "graine", "position"])
        for i, r in enumerate(blind, 1):
            name = f"aveugle/{i:03d}.wav"
            shutil.copy(os.path.join(WORK, r["fichier"]), os.path.join(out_dir, name))
            q = ("La fin du mot sonne-t-elle juste ?" if r["position"] == "fin" else
                 "Entends-tu le son « kh » du ח (raclement de gorge) ?")
            wf.writerow([name, r["repere"], q, "", ""])
            wk.writerow([name, r["variante"], r["graine"], r["position"]])


def _sync_summary(gens):
    """Paroles synchronisées sur de vrais chants d'ACE-Step : part publiée, confiance, temps de la passe « mots »."""
    out = {}
    for g in gens:
        s = out.setdefault(g["tag"], {"n": 0, "published": 0, "confidence": [], "cover": [], "words_s": []})
        s["n"] += 1
        s["published"] += bool((g.get("sync") or {}).get("published"))
        for k in ("confidence", "cover"):
            if (g.get("sync") or {}).get(k) is not None:
                s[k].append(g["sync"][k])
        s["words_s"].append(g.get("words_s"))
    for s in out.values():
        for k in ("confidence", "cover"):
            s[k] = round(sum(s[k]) / len(s[k]), 3) if s[k] else None
    return out


def _boot(vals, rng, n_boot):
    b = sorted(sum(rng.choice(vals) for _ in vals) / len(vals) for _ in range(n_boot))
    return [round(b[int(0.025 * n_boot)], 3), round(b[min(n_boot - 1, int(0.975 * n_boot))], 3)]


def summarize(rows, tags, control=CONTROL, n_boot=2000):
    """Par variante :
    - delta : moyenne APPARIÉE de logit_het(variante) - logit_het(témoin « 'h ») sur les mêmes (graine, vers, mot,
      position, occurrence), IC95 par bootstrap sur les paires ; idem en français (delta_fr) ; part des paires
      gagnées ; delta_vs_k (ח contre ק : Whisper confond [k] et ח) ; delta par position du [χ] ;
    - p_het : P(ח) brute moyenne (biaisée vers les vrais mots : à lire relativement) ;
    - classes_he / classes_fr : part de 1re place de chaque classe.
    Les contrôles positifs n'ont pas de paire : seuls p_het et classes_he comptent."""
    rng = random.Random(0)
    key = lambda x: (x["seed"], x["verse"], x["word"], x["position"], x.get("nth", 0))
    base = {key(x): x for x in rows if x["tag"] == control and x.get("found")}
    out = {}
    for tag in dict.fromkeys(tags):
        r = [x for x in rows if x["tag"] == tag and x.get("found")]
        if not r:
            out[tag] = {"n": 0, "n_total": sum(1 for x in rows if x["tag"] == tag)}
            continue
        ps = [x["p_het"] for x in r]
        s = {"n": len(r), "n_total": sum(1 for x in rows if x["tag"] == tag),
             "p_het": round(sum(ps) / len(ps), 3), "p_het_ic95": _boot(ps, rng, n_boot),
             "classes_he": {c: round(sum(x["best_he"] == c for x in r) / len(r), 3) for c in CLASSES},
             "classes_fr": {c: round(sum(x["best_fr"] == c for x in r) / len(r), 3) for c in CLASSES},
             "par_position": {}}
        pairs = [(x, base[key(x)]) for x in r if key(x) in base] if tag != control else []
        if pairs:
            d = [x["logit_het"] - b["logit_het"] for x, b in pairs]
            dfr = [x["logit_het_fr"] - b["logit_het_fr"] for x, b in pairs]
            dk = [x["het_vs_k"] - b["het_vs_k"] for x, b in pairs]
            s.update({"n_paires": len(d), "delta": round(sum(d) / len(d), 3), "delta_ic95": _boot(d, rng, n_boot),
                      "delta_fr": round(sum(dfr) / len(dfr), 3), "delta_fr_ic95": _boot(dfr, rng, n_boot),
                      "gagne": round(sum(v > 0 for v in d) / len(d), 3),
                      "delta_vs_k": round(sum(dk) / len(dk), 3), "delta_vs_k_ic95": _boot(dk, rng, n_boot)})
            for pos in ("initial", "medial", "final"):
                dp = [x["logit_het"] - b["logit_het"] for x, b in pairs if x["position"] == pos]
                if dp:
                    s["par_position"][pos] = {"n": len(dp), "delta": round(sum(dp) / len(dp), 3)}
        out[tag] = s
    return out


def verdict(summary, tags, control=CONTROL):
    """Proposition seulement (a_confirmer_a_l_oreille) : la graphie au plus grand delta si son IC95 bas est > 0 en
    hébreu ET delta_fr > 0 (les deux juges d'accord), et si un contrôle positif montre que la mesure reconnaît un
    vrai ח (ח en 1re place pour au moins la moitié des mots). Sinon « inconclusif » : on garde DEFAULT_HET et
    Jonathan tranche à l'oreille avec ecoute_aveugle.csv."""
    controls = {t: summary.get(t) or {} for t in ("controle_he", "controle_he_latin")}
    firsts = {t: c.get("classes_he", {}).get("ח") for t, c in controls.items() if c.get("n")}
    metric_ok = any((v or 0) >= 0.5 for v in firsts.values())
    cand = [(summary[t]["delta"], t[4:]) for t in tags
            if t.startswith("het_") and t != control and "delta" in (summary.get(t) or {})]
    base = {"a_confirmer_a_l_oreille": True, "controle_positif_he_premier": firsts, "mesure_validee": metric_ok,
            "graphie_actuelle": DEFAULT_HET}
    if not cand:
        return {"proposition": None, "raison": "mesures insuffisantes", **base}
    best_d, best = max(cand)
    sb = summary[f"het_{best}"]
    res = {"meilleur": best, "delta": best_d, "delta_ic95": sb["delta_ic95"], "delta_fr": sb["delta_fr"],
           "delta_vs_k": sb.get("delta_vs_k"), **base}
    if metric_ok and sb["delta_ic95"][0] > 0 and sb["delta_fr"] > 0:
        return {"proposition": best, **res}
    return {"proposition": None, **res, "raison": "écart non significatif ou mesure non validée : écouter les extraits"}
