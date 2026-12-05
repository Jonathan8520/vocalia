"""Job « paroles » : titre, paroles structurées et description musicale, écrits par un LLM ouvert.

Moteur par défaut : Ministral 3 8B Instruct (Apache 2.0, français natif), en float16 réparti sur les deux T4.
Moteur « acestep » : le LM 1.7B intégré à ACE-Step (mode description), gardé pour la comparaison M2.
Type « lyrics_bench » : plusieurs descriptions d'un coup, pour comparer les moteurs (aucune donnée réelle)."""
import os
import re
import time

from . import styles
from .common import find_input_dir, gpu_report, log, peak_vram_gb
from .lyricsmetrics import analyze, normalize_tags, verdict

REPO = "mistralai/Ministral-3-8B-Instruct-2512-BF16"
CACHE_NAME = "ministral-3-8b"
PATTERNS = ["model-*.safetensors", "model.safetensors.index.json", "config.json", "generation_config.json",
            "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "chat_template.jinja",
            "processor_config.json"]

LANGS = {"fr": "français", "en": "anglais", "es": "espagnol", "it": "italien", "de": "allemand", "pt": "portugais"}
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

SYSTEM = """Tu es un parolier professionnel. Tu écris des chansons personnalisées, chaleureuses et sincères, offertes à des proches (anniversaire, mariage, enfant, fête, souvenir).

Règles d'écriture :
- Des vers courts et chantables : 6 à 10 syllabes, avec un nombre de syllabes proche d'un vers à l'autre à la même place.
- Des rimes riches ou au moins des assonances en fin de vers (schéma AABB ou ABAB), sans rimes forcées qui cassent le sens.
- Un refrain simple, mémorable, qui contient l'idée principale (et le prénom s'il y en a un) ; il revient mot pour mot.
- Des images concrètes tirées des détails donnés (prénoms, lieux, passions, souvenirs). Une seule image ou métaphore principale, développée tout au long de la chanson. Pas d'accumulation d'adjectifs vagues.
- Si la description manque de détails, reste universel et touchant, sans inventer de faits précis (âges, dates, lieux).
- Un vocabulaire simple, naturel, de tous les jours. Pas de vulgarité.
- Les balises de section sont en anglais, seules sur leur ligne : [Verse 1], [Chorus], [Verse 2], [Bridge], [Outro]. Une ligne vide entre les sections.
- Pas de majuscules pour crier, pas d'émojis, pas de numéros de vers, pas de didascalies, pas de commentaire.

Réponds exactement dans ce format, sans rien d'autre :
TITRE: <titre court, 2 à 6 mots>
MUSIQUE: <description musicale en anglais, moins de 200 caractères : genre, instruments, ambiance, tempo, voix>
PAROLES:
<les paroles>"""


def brief(p):
    """Message utilisateur pour le LLM à partir des choix du site."""
    lang = LANGS.get(p.get("language") or "fr", "français")
    dur = p.get("duration") or "standard"
    lines = [f"Écris une chanson en {lang}."]
    desc = (p.get("description") or "").strip()
    lines.append(f"Ce que je veux : {desc}" if desc else "Pas de consigne particulière : une chanson joyeuse et tendre sur la famille.")
    if p.get("style") in STYLE_FR:
        lines.append(f"Style musical : {STYLE_FR[p['style']]}.")
    if p.get("voice") in VOICE_FR:
        lines.append(f"Chantée par {VOICE_FR[p['voice']]}.")
    lines.append(f"Durée : {'courte, environ 1 minute' if dur == 'courte' else 'environ 3 minutes'}.")
    lines.append(f"Structure exacte : {STRUCTURES.get(dur, STRUCTURES['standard'])}.")
    phrases = [x.strip() for x in (p.get("phrases") or []) if x and x.strip()][:6]
    if phrases:
        lines.append("Phrases imposées : place chacune de ces phrases MOT POUR MOT dans les paroles, de préférence dans le refrain, "
                     "et fais rimer les vers autour avec elles :\n" + "\n".join(f"- {x}" for x in phrases))
    avoid = [t for t in (p.get("avoid") or []) if t][:5]
    if avoid:
        lines.append("Propose quelque chose de nouveau, différent de ces versions déjà proposées : " + ", ".join(f"« {t} »" for t in avoid) + ".")
    return "\n".join(lines)


def parse(text):
    """Extrait titre, description musicale et paroles de la réponse du LLM (tolérant)."""
    text = text.replace("\r\n", "\n").strip()
    text = re.sub(r"^```[a-z]*\n|\n```$", "", text)
    title = re.search(r"^\**\s*TITRE\s*\**\s*:\s*(.+)$", text, re.M | re.I)
    music = re.search(r"^\**\s*MUSIQUE\s*\**\s*:\s*(.+)$", text, re.M | re.I)
    lyr = re.search(r"^\**\s*PAROLES\s*\**\s*:\s*\n?(.*)$", text, re.M | re.I | re.S)
    lyrics = lyr.group(1) if lyr else text
    lyrics = "\n".join(l for l in lyrics.split("\n") if not re.match(r"^\s*(TITRE|MUSIQUE)\s*:", l, re.I))
    lyrics = re.sub(r"\*\*|__", "", lyrics)
    clean = lambda s: s.strip().strip("*« »\"'").strip()
    return {
        "title": clean(title.group(1))[:80] if title else "",
        "caption": clean(music.group(1))[:300] if music else "",
        "lyrics": normalize_tags(lyrics),
    }


class Ministral:
    name = "ministral-3-8b"

    def __init__(self):
        import torch
        from transformers import AutoTokenizer, Mistral3ForConditionalGeneration
        path = find_input_dir(CACHE_NAME)
        self.source = "cache"
        if not path:
            from huggingface_hub import snapshot_download
            path = "/tmp/vocalia/" + CACHE_NAME
            self.source = "huggingface"
            snapshot_download(REPO, local_dir=path, allow_patterns=PATTERNS)
        self.tok = AutoTokenizer.from_pretrained(path)
        n = torch.cuda.device_count()
        mem = {i: "14GiB" for i in range(n)}
        mem["cpu"] = "24GiB"
        self.model = Mistral3ForConditionalGeneration.from_pretrained(path, dtype=torch.float16, device_map="auto", max_memory=mem)
        self.model.eval()

    def generate(self, system, user, temperature=0.8, max_new_tokens=900):
        import torch
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            enc = self.tok.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt", return_dict=True)
        except Exception:
            msgs = [{"role": m["role"], "content": [{"type": "text", "text": m["content"]}]} for m in msgs]
            enc = self.tok.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt", return_dict=True)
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
        text, stats = self.generate(SYSTEM, brief(p), temperature=temperature)
        r = parse(text)
        r["raw"] = text
        return r, stats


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
        q = styles.query(p.get("description", ""), p.get("style"), p.get("voice"), p.get("duration", "standard"))
        phrases = [x for x in (p.get("phrases") or []) if x]
        if phrases:
            q = (q + " Les paroles doivent contenir mot pour mot : " + " / ".join(phrases))[:1000]
        t = time.time()
        s = create_sample(self.llm, query=q, instrumental=False, vocal_language=p.get("language", "fr"), temperature=temperature)
        dt = round(time.time() - t, 1)
        if not s.success:
            raise RuntimeError(f"create_sample : {s.error}")
        lyrics = normalize_tags(s.lyrics or "")
        title = next((l.strip(" ,.!?;:") for l in lyrics.split("\n") if l.strip() and not l.startswith("[")), "")[:60]
        return {"title": title, "caption": s.caption or "", "lyrics": lyrics, "bpm": s.bpm, "keyscale": s.keyscale}, {"seconds": dt}


def _engine(name):
    return AceStepLM() if name == "acestep" else Ministral()


def write_checked(engine, p, tries=3):
    """Écrit des paroles et les contrôle ; recommence (un peu plus sage) si la structure est ratée."""
    attempts = []
    best = None
    for i in range(tries):
        r, stats = engine.write(p, temperature=max(0.5, 0.8 - 0.15 * i)) if isinstance(engine, Ministral) else engine.write(p)
        m = analyze(r["lyrics"], p.get("language", "fr"), p.get("phrases"))
        v = verdict(m, p.get("duration", "standard"), p.get("language", "fr"))
        attempts.append({"metrics": m, "verdict": v, "stats": stats})
        log("Paroles :", engine.name, v, m)
        if best is None or (v["pass"] and not best[2]["pass"]):
            best = (r, m, v)
        if v["pass"]:
            break
    return best, attempts


def run(job):
    p = job.params
    job.start("chargement_modele")
    engine = _engine(p.get("engine", "ministral"))
    job.stop("chargement_modele")
    job.result["meta"]["engine"] = engine.name
    job.result["meta"]["weights_source"] = getattr(engine, "source", None)
    log(gpu_report())

    if p.get("type") == "lyrics_bench":
        out = []
        for b in p.get("briefs", []):
            q = {k: v for k, v in p.items() if k != "briefs"}
            q.update(b)
            for i in range(int(p.get("samples", 1))):
                name = f"{b.get('name', len(out))}_{i + 1}"
                job.start(f"paroles_{name}")
                (r, m, v), attempts = write_checked(engine, q, tries=1)
                job.stop(f"paroles_{name}")
                out.append({"name": name, "brief": brief(q), **{k: r.get(k) for k in ("title", "caption", "lyrics", "raw")},
                            "metrics": m, "verdict": v, "stats": attempts[-1]["stats"]})
        job.result["meta"]["bench"] = out
        job.result["meta"]["vram_pic_go"] = peak_vram_gb()
        return

    job.start("ecriture")
    (r, m, v), attempts = write_checked(engine, p)
    job.stop("ecriture")
    if not r["lyrics"].strip():
        raise RuntimeError("Paroles vides")
    cap = styles.caption(p.get("style"), p.get("voice"), r.get("caption") or None, p.get("language", "fr"))
    job.result["qa"] = {"metrics": m, "verdict": v, "attempts": attempts}
    job.result["meta"].update({"title": r.get("title") or "", "lyrics": r["lyrics"], "caption": cap,
                               "bpm": r.get("bpm"), "keyscale": r.get("keyscale"), "vram_pic_go": peak_vram_gb()})
